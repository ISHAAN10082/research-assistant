"""
Error Recovery System - Retry Logic, Circuit Breakers, Fallback Orchestration
Built for: Robust agent operations with automatic recovery

Features:
1. Exponential backoff with jitter
2. Circuit breaker pattern
3. Multiple retry strategies
4. Error categorization and recovery
5. Fallback chaining
6. Dead letter queue for failed operations
"""
import asyncio
import time
import traceback
from dataclasses import dataclass, field
from typing import Callable, Optional, Any, TypeVar, Union
from datetime import datetime, timedelta
from enum import Enum
from collections import defaultdict
import random

T = TypeVar('T')

# ═══════════════════════════════════════════════════════════════════
# ERROR CATEGORIES
# ═══════════════════════════════════════════════════════════════════

class ErrorCategory(Enum):
    """Error categorization for smart recovery."""
    TRANSIENT = "transient"          # Network timeouts, rate limits
    RATE_LIMIT = "rate_limit"       # API throttling
    AUTH = "auth"                   # Authentication issues
    RESOURCE = "resource"            # Out of memory, disk space
    TIMEOUT = "timeout"             # Operation timeout
    VALIDATION = "validation"       # Invalid input
    INTERNAL = "internal"           # Server errors
    UNKNOWN = "unknown"

@dataclass
class AgentError:
    """Structured error with recovery information."""
    category: ErrorCategory
    message: str
    original_error: Optional[Exception]
    timestamp: float = field(default_factory=time.time)
    context: dict = field(default_factory=dict)
    retryable: bool = True
    suggested_recovery: str = ""

    def __str__(self):
        return f"[{self.category.value}] {self.message}"

# ═══════════════════════════════════════════════════════════════════
# CIRCUIT BREAKER
# ═══════════════════════════════════════════════════════════════════

class CircuitState(Enum):
    CLOSED = "closed"      # Normal operation
    OPEN = "open"          # Failing, reject immediately
    HALF_OPEN = "half_open"  # Testing if recovered

@dataclass
class CircuitBreakerConfig:
    """Configuration for circuit breaker."""
    failure_threshold: int = 5        # Failures before opening
    success_threshold: int = 3        # Successes before closing
    timeout_seconds: float = 60.0     # Time before half-open
    half_open_max_calls: int = 3      # Max calls in half-open

class CircuitBreaker:
    """
    Circuit breaker for provider protection.
    Prevents cascading failures by failing fast.
    """

    def __init__(self, name: str, config: CircuitBreakerConfig = None):
        self.name = name
        self.config = config or CircuitBreakerConfig()
        self.state = CircuitState.CLOSED
        self.failure_count = 0
        self.success_count = 0
        self.last_failure_time: Optional[float] = None
        self.half_open_calls = 0
        self._lock = asyncio.Lock()

    async def call(self, func: Callable, *args, **kwargs) -> Any:
        """Execute function with circuit breaker protection."""
        async with self._lock:
            if self.state == CircuitState.OPEN:
                if time.time() - self.last_failure_time >= self.config.timeout_seconds:
                    self.state = CircuitState.HALF_OPEN
                    self.half_open_calls = 0
                else:
                    raise AgentError(
                        category=ErrorCategory.TRANSIENT,
                        message=f"Circuit breaker OPEN for {self.name}",
                        retryable=False,
                        suggested_recovery="Wait for circuit to close"
                    )

            if self.state == CircuitState.HALF_OPEN:
                if self.half_open_calls >= self.config.half_open_max_calls:
                    raise AgentError(
                        category=ErrorCategory.TRANSIENT,
                        message=f"Circuit breaker HALF-OPEN limit reached for {self.name}",
                        retryable=False
                    )
                self.half_open_calls += 1

        # Execute
        try:
            if asyncio.iscoroutinefunction(func):
                result = await func(*args, **kwargs)
            else:
                result = func(*args, **kwargs)

            await self._on_success()
            return result

        except Exception as e:
            await self._on_failure()
            raise

    async def _on_success(self):
        """Handle successful call."""
        async with self._lock:
            if self.state == CircuitState.HALF_OPEN:
                self.success_count += 1
                if self.success_count >= self.config.success_threshold:
                    self.state = CircuitState.CLOSED
                    self.failure_count = 0
                    self.success_count = 0
            elif self.state == CircuitState.CLOSED:
                self.failure_count = 0

    async def _on_failure(self):
        """Handle failed call."""
        async with self._lock:
            self.failure_count += 1
            self.last_failure_time = time.time()

            if self.state == CircuitState.HALF_OPEN:
                self.state = CircuitState.OPEN
                self.success_count = 0
            elif self.failure_count >= self.config.failure_threshold:
                self.state = CircuitState.OPEN

    def get_state(self) -> str:
        return self.state.value

class CircuitBreakerRegistry:
    """Registry of all circuit breakers."""

    def __init__(self):
        self.breakers: dict[str, CircuitBreaker] = {}
        self._lock = asyncio.Lock()

    def get(self, name: str) -> CircuitBreaker:
        if name not in self.breakers:
            self.breakers[name] = CircuitBreaker(name)
        return self.breakers[name]

    def get_stats(self) -> dict:
        return {
            name: {
                "state": cb.get_state(),
                "failures": cb.failure_count,
                "last_failure": cb.last_failure_time
            }
            for name, cb in self.breakers.items()
        }

_registry = CircuitBreakerRegistry()

# ═══════════════════════════════════════════════════════════════════
# RETRY STRATEGIES
# ═══════════════════════════════════════════════════════════════════

@dataclass
class RetryConfig:
    """Configuration for retry behavior."""
    max_attempts: int = 3
    base_delay: float = 1.0
    max_delay: float = 60.0
    exponential_base: float = 2.0
    jitter: bool = True
    retryable_categories: list[ErrorCategory] = field(default_factory=lambda: [
        ErrorCategory.TRANSIENT,
        ErrorCategory.RATE_LIMIT,
        ErrorCategory.TIMEOUT
    ])

def categorize_error(e: Exception) -> ErrorCategory:
    """Categorize an exception for smart retry."""
    msg = str(e).lower()

    if "rate limit" in msg or "429" in msg or "too many requests" in msg:
        return ErrorCategory.RATE_LIMIT
    if "timeout" in msg or "timed out" in msg or "504" in msg:
        return ErrorCategory.TIMEOUT
    if "401" in msg or "403" in msg or "auth" in msg or "unauthorized" in msg:
        return ErrorCategory.AUTH
    if "500" in msg or "502" in msg or "503" in msg or "server error" in msg:
        return ErrorCategory.INTERNAL
    if "memory" in msg or "disk" in msg or "space" in msg:
        return ErrorCategory.RESOURCE
    if "validation" in msg or "invalid" in msg:
        return ErrorCategory.VALIDATION
    if "connection" in msg or "network" in msg or "timeout" in msg:
        return ErrorCategory.TRANSIENT

    return ErrorCategory.UNKNOWN

def calculate_delay(attempt: int, config: RetryConfig) -> float:
    """Calculate delay with exponential backoff and jitter."""
    delay = min(
        config.base_delay * (config.exponential_base ** attempt),
        config.max_delay
    )

    if config.jitter:
        delay = delay * (0.5 + random.random() * 0.5)

    return delay

async def retry_with_backoff(
    func: Callable[..., T],
    *args,
    config: RetryConfig = None,
    circuit_breaker: str = None,
    **kwargs
) -> T:
    """
    Retry a function with exponential backoff.

    Args:
        func: Function to retry
        *args: Function arguments
        config: Retry configuration
        circuit_breaker: Name of circuit breaker to use
        **kwargs: Function keyword arguments

    Returns:
        Function result

    Raises:
        Last AgentError if all retries fail
    """
    config = config or RetryConfig()
    last_error: Optional[AgentError] = None

    # Get circuit breaker if specified
    cb = _registry.get(circuit_breaker) if circuit_breaker else None

    for attempt in range(config.max_attempts):
        try:
            # Execute with circuit breaker if specified
            if cb:
                return await cb.call(func, *args, **kwargs)
            elif asyncio.iscoroutinefunction(func):
                return await func(*args, **kwargs)
            else:
                return func(*args, **kwargs)

        except Exception as e:
            last_error = AgentError(
                category=categorize_error(e),
                message=str(e),
                original_error=e,
                retryable=e.__class__.__name__ in [
                    "TimeoutError", "ConnectionError", "HTTPStatusError"
                ]
            )

            # Check if retryable
            if last_error.category not in config.retryable_categories:
                raise last_error

            # Check if more retries left
            if attempt < config.max_attempts - 1:
                delay = calculate_delay(attempt, config)
                await asyncio.sleep(delay)
            else:
                raise last_error

    raise last_error or AgentError(
        category=ErrorCategory.UNKNOWN,
        message="All retries failed"
    )

# ═══════════════════════════════════════════════════════════════════
# FALLBACK CHAIN
# ═══════════════════════════════════════════════════════════════════

@dataclass
class FallbackStep:
    """A single step in a fallback chain."""
    name: str
    func: Callable
    required: bool = False
    error_handler: Optional[Callable] = None

class FallbackChain:
    """
    Chain of fallback functions.
    Tries each in sequence until one succeeds.
    """

    def __init__(self, steps: list[FallbackStep] = None):
        self.steps: list[FallbackStep] = steps or []

    def add_step(self, step: FallbackStep):
        self.steps.append(step)

    async def execute(self, *args, **kwargs) -> tuple[bool, Any, list[AgentError]]:
        """
        Execute fallback chain.
        Returns (success, result, errors).
        """
        errors = []

        for step in self.steps:
            try:
                if asyncio.iscoroutinefunction(step.func):
                    result = await step.func(*args, **kwargs)
                else:
                    result = step.func(*args, **kwargs)

                return True, result, errors

            except Exception as e:
                error = AgentError(
                    category=categorize_error(e),
                    message=str(e),
                    original_error=e
                )
                errors.append(error)

                if step.error_handler:
                    try:
                        await step.error_handler(error)
                    except:
                        pass

                if step.required:
                    continue

        return False, None, errors

# ═══════════════════════════════════════════════════════════════════
# DEAD LETTER QUEUE
# ═══════════════════════════════════════════════════════════════════

@dataclass
class DeadLetterEntry:
    """Entry in dead letter queue."""
    id: str
    original_func: str
    args: str
    kwargs: str
    error: str
    error_category: str
    attempts: int
    created_at: float
    last_attempt: float
    resolved: bool = False

class DeadLetterQueue:
    """
    Queue for failed operations that need manual review.
    """

    def __init__(self, max_size: int = 1000):
        self.max_size = max_size
        self.queue: list[DeadLetterEntry] = []
        self._lock = asyncio.Lock()

    async def add(
        self,
        func_name: str,
        args: tuple,
        kwargs: dict,
        error: AgentError
    ) -> str:
        """Add a failed operation to the queue."""
        import json

        async with self._lock:
            entry = DeadLetterEntry(
                id=f"dlq_{int(time.time()*1000)}",
                original_func=func_name,
                args=json.dumps(args, default=str),
                kwargs=json.dumps(kwargs, default=str),
                error=str(error),
                error_category=error.category.value,
                attempts=1,
                created_at=time.time(),
                last_attempt=time.time()
            )

            self.queue.append(entry)

            # Evict oldest if at capacity
            if len(self.queue) > self.max_size:
                self.queue = self.queue[-self.max_size:]

            return entry.id

    async def get_pending(self) -> list[DeadLetterEntry]:
        """Get all pending entries."""
        return [e for e in self.queue if not e.resolved]

    async def resolve(self, entry_id: str) -> bool:
        """Mark an entry as resolved."""
        for entry in self.queue:
            if entry.id == entry_id:
                entry.resolved = True
                return True
        return False

    async def retry(self, entry_id: str) -> bool:
        """Mark for retry."""
        for entry in self.queue:
            if entry.id == entry_id:
                entry.attempts += 1
                entry.last_attempt = time.time()
                entry.resolved = False
                return True
        return False

# Global dead letter queue
_dead_letter_queue = DeadLetterQueue()

# ═══════════════════════════════════════════════════════════════════
# ERROR RECOVERY ORCHESTRATOR
# ═══════════════════════════════════════════════════════════════════

class ErrorRecoveryOrchestrator:
    """
    Main error recovery coordinator.
    Orchestrates retries, circuit breakers, fallbacks, and DLQ.
    """

    def __init__(self):
        self.circuit_breakers = _registry
        self.dlq = _dead_letter_queue
        self.retry_config = RetryConfig()
        self.fallback_chains: dict[str, FallbackChain] = {}

    def register_fallback(self, name: str, chain: FallbackChain):
        """Register a fallback chain."""
        self.fallback_chains[name] = chain

    async def execute_with_recovery(
        self,
        func: Callable,
        func_name: str,
        *args,
        use_fallback: bool = True,
        use_dlq: bool = True,
        **kwargs
    ) -> tuple[bool, Any, Optional[AgentError]]:
        """
        Execute function with full error recovery.

        Returns:
            (success, result, error_if_any)
        """
        # Try with retry and circuit breaker
        try:
            result = await retry_with_backoff(
                func,
                *args,
                config=self.retry_config,
                circuit_breaker=func_name,
                **kwargs
            )
            return True, result, None

        except AgentError as e:
            # Try fallback if available
            if use_fallback and func_name in self.fallback_chains:
                success, result, errors = await self.fallback_chains[func_name].execute(*args, **kwargs)
                if success:
                    return True, result, None
                # Fallback errors become the new error
                e = errors[-1] if errors else e

            # Add to DLQ if enabled
            if use_dlq:
                await self.dlq.add(func_name, args, kwargs, e)

            return False, None, e

    def get_stats(self) -> dict:
        """Get recovery statistics."""
        return {
            "circuit_breakers": self.circuit_breakers.get_stats(),
            "dead_letter_queue": {
                "pending": len(self.dlq.queue),
                "resolved": len([e for e in self.dlq.queue if e.resolved])
            }
        }

# Global orchestrator
error_recovery = ErrorRecoveryOrchestrator()