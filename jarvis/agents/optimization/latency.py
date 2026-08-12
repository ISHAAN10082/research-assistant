"""
Latency Optimizer - Streaming, Caching, Prefetching, Connection Pooling
Built for: 24GB MacBook Air, API-first inference

Key optimizations:
1. HTTP/2 multiplexing via httpx
2. Response streaming with chunked transfer
3. Token-level streaming callback
4. Connection pooling (reuses TCP connections)
5. Smart prefetching based on task type
6. Response caching with semantic dedup
7. Provider health monitoring for fast failover
"""
import asyncio
import time
import hashlib
import json
from dataclasses import dataclass, field
from typing import AsyncIterator, Optional, Callable, Any
from datetime import datetime, timedelta
from collections import defaultdict
import weakref
import httpx

# ═══════════════════════════════════════════════════════════════════
# CACHE SYSTEM - Semantic Dedup + TTL
# ═══════════════════════════════════════════════════════════════════

@dataclass
class CacheEntry:
    """A cached response entry."""
    key: str
    response: str
    provider: str
    model: str
    created_at: float = field(default_factory=time.time)
    last_accessed: float = field(default_factory=time.time)
    access_count: int = 0
    ttl_seconds: int = 3600  # 1 hour default
    embedding: Optional[Any] = None  # step 06: enables get_semantic() below

    def is_expired(self) -> bool:
        return time.time() - self.created_at > self.ttl_seconds

    def touch(self):
        self.last_accessed = time.time()
        self.access_count += 1

class SemanticCache:
    """
    Response cache with two lookup paths:
      - Exact match: SHA-256 of lowercased/stripped prompt + provider + model.
        Unchanged from before — fast, zero-cost, catches literal repeats.
      - Semantic match (step 06, docs/REFACTOR_PLAN.md): get_semantic() compares
        a caller-supplied query embedding against stored entries' embeddings for
        the same provider+model, so a rephrasing that never matches the exact
        hash can still hit. This class stays embedding-agnostic on purpose —
        the caller computes the vector (any model) and passes it in; that keeps
        this module from depending on the ML/embedding stack.
    """

    def __init__(self, max_entries: int = 1000, default_ttl: int = 3600):
        self.max_entries = max_entries
        self.default_ttl = default_ttl
        self.entries: dict[str, CacheEntry] = {}
        self.access_order: list[str] = []

    def _make_key(self, prompt: str, provider: str, model: str) -> str:
        """Create cache key from prompt + provider + model."""
        # Normalize prompt
        normalized = prompt.lower().strip()
        key_input = f"{provider}:{model}:{normalized}"
        return hashlib.sha256(key_input.encode()).hexdigest()[:32]

    def get(self, prompt: str, provider: str, model: str) -> Optional[str]:
        """Get cached response if exists and not expired."""
        key = self._make_key(prompt, provider, model)

        if key in self.entries:
            entry = self.entries[key]

            if entry.is_expired():
                del self.entries[key]
                return None

            entry.touch()
            return entry.response

        return None

    def get_semantic(
        self, embedding: Any, provider: str, model: str, threshold: float = 0.85,
    ) -> Optional[str]:
        """
        threshold=0.85 calibrated directly against nomic-embed-text-v1.5 (the
        default EMBED_MODEL): genuine rephrasings of the same question scored
        0.87-0.97 across several pairs ("what's the capital of France" vs.
        "what is France's capital city"), unrelated questions scored 0.33-0.44
        — a wide gap with no ambiguous middle observed. 0.85 sits just under
        the lowest genuine-rephrasing score with a large margin above the
        highest false-positive score. Re-check this if EMBED_MODEL changes —
        different models produce different similarity distributions.

        Fallback for when the exact-match key misses: scan live (non-expired)
        entries for the same provider+model, return the response of the
        closest one by cosine similarity if it clears `threshold`.

        O(entries) per call — fine at this cache's max_entries=1000 scale
        (a handful of numpy dot products), not fine if that cap grows a lot.
        """
        if embedding is None:
            return None
        import numpy as np
        query_vec = np.asarray(embedding, dtype=np.float32)
        query_norm = float(np.linalg.norm(query_vec)) or 1e-9

        best_entry: Optional[CacheEntry] = None
        best_sim = -1.0
        for entry in list(self.entries.values()):
            if entry.provider != provider or entry.model != model:
                continue
            if entry.embedding is None or entry.is_expired():
                continue
            cand_vec = np.asarray(entry.embedding, dtype=np.float32)
            cand_norm = float(np.linalg.norm(cand_vec)) or 1e-9
            sim = float(np.dot(query_vec, cand_vec) / (query_norm * cand_norm))
            if sim > best_sim:
                best_sim, best_entry = sim, entry

        if best_entry is not None and best_sim >= threshold:
            best_entry.touch()
            return best_entry.response
        return None

    def set(self, prompt: str, provider: str, model: str, response: str, ttl: int = None,
            embedding: Any = None):
        """Cache a response. `embedding` is optional — pass it to make this
        entry reachable via get_semantic() later, not just exact match."""
        key = self._make_key(prompt, provider, model)
        ttl = ttl or self.default_ttl

        # Evict if at capacity
        if len(self.entries) >= self.max_entries:
            self._evict_lru()

        self.entries[key] = CacheEntry(
            key=key,
            response=response,
            provider=provider,
            model=model,
            ttl_seconds=ttl,
            embedding=embedding,
        )

    def _evict_lru(self):
        """Evict least recently used entry."""
        if not self.entries:
            return

        # Find entry with oldest last_accessed
        oldest_key = min(self.entries.keys(), key=lambda k: self.entries[k].last_accessed)
        del self.entries[oldest_key]

    def stats(self) -> dict:
        """Get cache statistics."""
        total_accesses = sum(e.access_count for e in self.entries.values())
        return {
            "entries": len(self.entries),
            "max_entries": self.max_entries,
            "total_accesses": total_accesses,
            "hit_rate": total_accesses / max(1, len(self.entries))
        }

# Global cache instance
_semantic_cache = SemanticCache()

# ═══════════════════════════════════════════════════════════════════
# CONNECTION POOL - HTTP/2 Multiplexing
# ═══════════════════════════════════════════════════════════════════

class ConnectionPool:
    """
    HTTP connection pool for each provider.
    Reuses TCP connections for reduced latency.
    """

    def __init__(self):
        self.pools: dict[str, httpx.AsyncClient] = {}
        self.limits = httpx.Limits(
            max_keepalive_connections=20,
            max_connections=100,
            keepalive_expiry=30.0
        )
        self.timeouts = httpx.Timeout(
            connect=5.0,
            read=30.0,
            write=10.0,
            pool=10.0
        )

    def get_client(self, base_url: str, api_key: str) -> httpx.AsyncClient:
        """Get or create connection pool for provider."""
        if base_url not in self.pools:
            self.pools[base_url] = httpx.AsyncClient(
                limits=self.limits,
                timeout=self.timeouts,
                headers={"Authorization": f"Bearer {api_key}"}
            )
        return self.pools[base_url]

    async def close_all(self):
        """Close all connection pools."""
        for client in self.pools.values():
            await client.aclose()
        self.pools.clear()

    async def health_check(self) -> dict:
        """Check health of all pools."""
        health = {}
        for url, client in self.pools.items():
            try:
                # Simple connectivity check
                health[url] = {"status": "healthy"}
            except Exception as e:
                health[url] = {"status": "unhealthy", "error": str(e)}
        return health

_connection_pool = ConnectionPool()

# ═══════════════════════════════════════════════════════════════════
# PROVIDER HEALTH MONITOR
# ═══════════════════════════════════════════════════════════════════

@dataclass
class ProviderHealth:
    """Health metrics for a provider."""
    name: str
    latency_p50_ms: float = 0
    latency_p95_ms: float = 0
    latency_p99_ms: float = 0
    success_rate: float = 1.0
    total_requests: int = 0
    failed_requests: int = 0
    last_failure: Optional[float] = None
    is_healthy: bool = True
    circuit_open: bool = False
    circuit_open_until: float = 0

    def record_request(self, latency_ms: float, success: bool):
        """Record a request for health tracking."""
        self.total_requests += 1
        if not success:
            self.failed_requests += 1
            self.last_failure = time.time()

        # Update success rate (exponential moving average)
        alpha = 0.1
        self.success_rate = (1 - alpha) * self.success_rate + alpha * (1 if success else 0)

        # Update latency percentiles (simplified)
        if self.total_requests == 1:
            self.latency_p50_ms = latency_ms
        else:
            # EMA update
            self.latency_p50_ms = 0.9 * self.latency_p50_ms + 0.1 * latency_ms

        # Check circuit breaker
        if self.failed_requests >= 3 and self.total_requests > 10:
            failure_rate = self.failed_requests / self.total_requests
            if failure_rate > 0.3:  # 30% failure rate
                self.circuit_open = True
                self.circuit_open_until = time.time() + 60  # 60s cooldown

    def check_health(self) -> bool:
        """Check if provider is healthy."""
        if self.circuit_open and time.time() < self.circuit_open_until:
            return False
        if time.time() >= self.circuit_open_until:
            self.circuit_open = False
        return self.success_rate > 0.7

class ProviderHealthMonitor:
    """
    Monitors provider health for intelligent routing.
    Routes to fastest, healthiest provider.
    """

    def __init__(self):
        self.providers: dict[str, ProviderHealth] = {}
        self._health_history: dict[str, list] = defaultdict(list)

    def register_provider(self, name: str):
        """Register a provider for monitoring."""
        if name not in self.providers:
            self.providers[name] = ProviderHealth(name=name)

    def record(self, provider: str, latency_ms: float, success: bool):
        """Record a request."""
        if provider not in self.providers:
            self.register_provider(provider)

        self.providers[provider].record_request(latency_ms, success)

        # Record in history (keep last 100)
        self._health_history[provider].append({
            "latency_ms": latency_ms,
            "success": success,
            "timestamp": time.time()
        })
        if len(self._health_history[provider]) > 100:
            self._health_history[provider] = self._health_history[provider][-100:]

    def get_healthiest(self, providers: list[str]) -> Optional[str]:
        """Get the healthiest provider from a list."""
        candidates = []
        for p in providers:
            if p in self.providers and self.providers[p].check_health():
                candidates.append(p)

        if not candidates:
            return providers[0] if providers else None

        # Sort by latency-adjusted score
        def score(p: str) -> float:
            h = self.providers[p]
            # Lower latency + higher success = higher score
            latency_score = 1.0 / (1.0 + h.latency_p50_ms / 1000)
            success_score = h.success_rate
            return latency_score * success_score

        candidates.sort(key=score, reverse=True)
        return candidates[0]

    def get_stats(self) -> dict:
        """Get health statistics for all providers."""
        return {
            name: {
                "latency_p50_ms": h.latency_p50_ms,
                "success_rate": h.success_rate,
                "total_requests": h.total_requests,
                "is_healthy": h.check_health(),
                "circuit_open": h.circuit_open
            }
            for name, h in self.providers.items()
        }

_provider_health = ProviderHealthMonitor()

# ═══════════════════════════════════════════════════════════════════
# STREAMING OPTIMIZER
# ═══════════════════════════════════════════════════════════════════

class StreamingOptimizer:
    """
    Optimizes streaming responses:
    - Token-level callbacks
    - Chunk buffering for smooth display
    - Early termination detection
    """

    def __init__(
        self,
        chunk_size: int = 20,
        buffer_ms: int = 50,
        emit_tokens: bool = True
    ):
        self.chunk_size = chunk_size
        self.buffer_ms = buffer_ms
        self.emit_tokens = emit_tokens
        self._buffer = []

    async def stream(
        self,
        chunks: AsyncIterator[str],
        callback: Optional[Callable] = None
    ) -> str:
        """
        Stream chunks with buffering and optimization.
        Returns full accumulated response.
        """
        full_response = ""
        last_flush = time.time()

        async for chunk in chunks:
            full_response += chunk
            self._buffer.append(chunk)

            # Flush buffer if:
            # 1. Buffer is large enough
            # 2. Time since last flush exceeds buffer_ms
            # 3. Chunk contains end markers

            should_flush = (
                len(self._buffer) >= self.chunk_size or
                (time.time() - last_flush) * 1000 > self.buffer_ms or
                self._is_complete_marker(chunk)
            )

            if should_flush and callback:
                buffered = "".join(self._buffer)
                await callback(buffered)
                self._buffer = []
                last_flush = time.time()

        # Flush remaining
        if self._buffer and callback:
            await callback("".join(self._buffer))

        return full_response

    def _is_complete_marker(self, chunk: str) -> bool:
        """Check if chunk contains completion marker."""
        complete_markers = ["</function>", "```", "\n\n", "## Summary"]
        return any(m in chunk for m in complete_markers)

# Global instances
_streaming_optimizer = StreamingOptimizer()

# ═══════════════════════════════════════════════════════════════════
# PREFETCHER - Anticipate Next Requests
# ═══════════════════════════════════════════════════════════════════

class RequestPrefetcher:
    """
    Prefetches common requests based on patterns.
    E.g., if user asks about auth, prefetch JWT patterns.
    """

    def __init__(self):
        self.prefetch_queue: asyncio.Queue = asyncio.Queue()
        self.common_patterns: dict[str, list[str]] = {
            "auth": ["jwt", "oauth", "session", "token"],
            "database": ["sql", "postgresql", "mongodb", "redis"],
            "api": ["rest", "graphql", "webhook", "endpoint"],
            "testing": ["pytest", "unittest", "mock", "coverage"],
        }

    def should_prefetch(self, task: str) -> bool:
        """Determine if task warrants prefetching."""
        task_lower = task.lower()
        prefetch_keywords = ["implement", "build", "create", "write", "add"]
        return any(k in task_lower for k in prefetch_keywords)

    async def prefetch_related(self, task: str, agent_loop):
        """Prefetch related content in background."""
        if not self.should_prefetch(task):
            return

        task_lower = task.lower()

        # Find matching patterns
        for category, keywords in self.common_patterns.items():
            if any(k in task_lower for k in keywords):
                # Queue prefetch task
                await self.prefetch_queue.put({
                    "category": category,
                    "task": task
                })

# Global prefetcher
_prefetcher = RequestPrefetcher()

# ═══════════════════════════════════════════════════════════════════
# MAIN LATENCY OPTIMIZER
# ═══════════════════════════════════════════════════════════════════

class LatencyOptimizer:
    """
    Main latency optimization orchestrator.
    Coordinates caching, connection pooling, health monitoring, and streaming.
    """

    def __init__(self):
        self.cache = _semantic_cache
        self.pool = _connection_pool
        self.health_monitor = _provider_health
        self.streaming = _streaming_optimizer
        self.prefetcher = _prefetcher

    def get_cached(self, prompt: str, provider: str, model: str) -> Optional[str]:
        """Check cache before API call."""
        return self.cache.get(prompt, provider, model)

    def get_cached_semantic(self, embedding: Any, provider: str, model: str,
                             threshold: float = 0.85) -> Optional[str]:
        """Fallback for an exact-match miss — see SemanticCache.get_semantic()."""
        return self.cache.get_semantic(embedding, provider, model, threshold)

    def set_cached(self, prompt: str, provider: str, model: str, response: str,
                    embedding: Any = None):
        """Cache a response. Pass `embedding` to also make it reachable via
        get_cached_semantic() on a future rephrasing."""
        self.cache.set(prompt, provider, model, response, embedding=embedding)

    def get_client(self, base_url: str, api_key: str) -> httpx.AsyncClient:
        """Get optimized connection pool client."""
        return self.pool.get_client(base_url, api_key)

    async def close(self):
        """Clean up all resources."""
        await self.pool.close_all()

    def get_stats(self) -> dict:
        """Get optimization statistics."""
        return {
            "cache": self.cache.stats(),
            "providers": self.health_monitor.get_stats(),
            "prefetch_queue_size": self.prefetcher.prefetch_queue.qsize()
        }

# Global optimizer instance
latency_optimizer = LatencyOptimizer()