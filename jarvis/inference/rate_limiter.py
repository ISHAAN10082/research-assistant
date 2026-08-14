"""
Token-bucket rate limiter + circuit breaker + daily budget tracker.

Each LLM provider has:
  - RPM limit (requests per minute)
  - TPM limit (tokens per minute)
  - Daily token budget
  - Circuit breaker (3 consecutive failures → skip 5 min)
"""
import asyncio
import logging
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import RATE_LIMITS, DAILY_TOKEN_BUDGETS, BUDGET_REDUCE_CTX_PCT, BUDGET_REFLEX_ONLY_PCT

log = logging.getLogger(__name__)


@dataclass
class ProviderState:
    name: str

    # Token bucket (refills over 1-minute window)
    tpm_limit: int = 0
    rpm_limit: int = 0
    _request_times: deque = field(default_factory=deque)
    _token_times: deque   = field(default_factory=deque)   # (timestamp, token_count)

    # Daily budget
    daily_budget: int = 0
    daily_used:   int = 0
    budget_reset_ts: float = field(default_factory=time.time)

    # Circuit breaker
    consecutive_failures: int = 0
    open_until:           float = 0.0    # timestamp when circuit re-closes

    def reset_daily_if_needed(self):
        if time.time() - self.budget_reset_ts > 86_400:
            self.daily_used      = 0
            self.budget_reset_ts = time.time()

    def budget_fraction(self) -> float:
        self.reset_daily_if_needed()
        if self.daily_budget == 0:
            return 0.0
        return self.daily_used / self.daily_budget

    def is_circuit_open(self) -> bool:
        if self.open_until > time.time():
            return True
        if self.open_until > 0:
            # Circuit re-closed
            log.info("Circuit breaker CLOSED for %s", self.name)
            self.open_until           = 0.0
            self.consecutive_failures = 0
        return False

    def can_request(self) -> bool:
        if self.is_circuit_open():
            return False
        now = time.time()
        window = 60.0

        # Prune old request timestamps
        while self._request_times and self._request_times[0] < now - window:
            self._request_times.popleft()
        while self._token_times and self._token_times[0][0] < now - window:
            self._token_times.popleft()

        recent_requests = len(self._request_times)
        recent_tokens   = sum(t for _, t in self._token_times)

        if recent_requests >= self.rpm_limit:
            log.debug("%s RPM limit reached (%d/%d)", self.name, recent_requests, self.rpm_limit)
            return False
        if recent_tokens >= self.tpm_limit:
            log.debug("%s TPM limit reached (%d/%d)", self.name, recent_tokens, self.tpm_limit)
            return False

        budget_frac = self.budget_fraction()
        if budget_frac >= BUDGET_REFLEX_ONLY_PCT:
            log.warning("%s daily budget at %.0f%% — reflex only", self.name, budget_frac * 100)
            return False

        return True

    def record_request(self, tokens_used: int = 0, *, count_request: bool = True):
        now = time.time()
        if count_request:
            self._request_times.append(now)
        if tokens_used:
            self._token_times.append((now, tokens_used))
        self.daily_used += tokens_used
        self.reset_daily_if_needed()

    def record_success(self):
        self.consecutive_failures = 0

    def record_failure(self, *, permanent: bool = False):
        self.consecutive_failures += 1
        if permanent:
            # Auth/permission failure (dead or revoked key) — won't self-heal by
            # waiting, so don't burn 5 more requests rediscovering that every
            # query. Park it far longer than a transient rate-limit/timeout.
            self.open_until = time.time() + 1800   # 30-minute cooldown
            log.warning(
                "Circuit breaker OPEN for %s — auth failure (dead key). Retry at +30min",
                self.name,
            )
            return
        if self.consecutive_failures >= 6:
            self.open_until = time.time() + 60   # 1-minute cooldown (was 5 min, 3 failures)
            log.warning(
                "Circuit breaker OPEN for %s (%d failures). Retry at +60s",
                self.name, self.consecutive_failures,
            )


class RateLimiter:
    """Global singleton rate limiter for all providers."""

    def __init__(self):
        self._states: dict[str, ProviderState] = {}
        for name, limits in RATE_LIMITS.items():
            self._states[name] = ProviderState(
                name         = name,
                tpm_limit    = limits["tpm"],
                rpm_limit    = limits["rpm"],
                daily_budget = DAILY_TOKEN_BUDGETS.get(name, 999_999),
            )

    def can_consume(self, provider: str) -> bool:
        state = self._states.get(provider)
        return state.can_request() if state else True

    def consume(self, provider: str, tokens: int = 0, *, count_request: bool = True):
        state = self._states.get(provider)
        if state:
            state.record_request(tokens, count_request=count_request)

    def success(self, provider: str):
        state = self._states.get(provider)
        if state:
            state.record_success()

    def failure(self, provider: str, *, permanent: bool = False):
        state = self._states.get(provider)
        if state:
            state.record_failure(permanent=permanent)

    def is_healthy(self, provider: str) -> bool:
        state = self._states.get(provider)
        return not state.is_circuit_open() if state else True

    def budget_fraction(self, provider: str) -> float:
        state = self._states.get(provider)
        return state.budget_fraction() if state else 0.0

    def status(self) -> dict:
        return {
            name: {
                "budget_pct":       f"{s.budget_fraction()*100:.1f}%",
                "budget_used_pct":  round(s.budget_fraction() * 100, 1),
                "daily_used":       s.daily_used,
                "daily_budget":     s.daily_budget,
                "circuit_open":     s.is_circuit_open(),
                "healthy":          not s.is_circuit_open(),
                "failures":         s.consecutive_failures,
                "state":            "open" if s.is_circuit_open() else ("warning" if s.consecutive_failures else "closed"),
                "open_for_sec":     max(0, int(s.open_until - time.time())) if s.open_until else 0,
                "rpm_limit":        s.rpm_limit,
                "tpm_limit":        s.tpm_limit,
            }
            for name, s in self._states.items()
        }


# Global singleton
_limiter: RateLimiter | None = None

def get_limiter() -> RateLimiter:
    global _limiter
    if _limiter is None:
        _limiter = RateLimiter()
    return _limiter
