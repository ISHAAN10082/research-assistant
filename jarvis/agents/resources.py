"""
Free Resource Aggregator - Maximize Value from Zero-Cost APIs
Built for: 24GB MacBook Air, unlimited usage on free tiers

Strategic resource utilization:
1. Multi-provider load balancing
2. Tier-based routing (free → paid fallback)
3. Usage optimization (batching, caching, dedup)
4. Quota management across providers
5. Automatic failover
"""
import asyncio
import time
from dataclasses import dataclass, field
from typing import Optional, Callable, Any
from datetime import datetime, timedelta
from collections import defaultdict
import logging

# ═══════════════════════════════════════════════════════════════════
# QUOTA TRACKER
# ═══════════════════════════════════════════════════════════════════

@dataclass
class ProviderQuota:
    """Quota tracking for a provider."""
    name: str
    requests_per_minute: int
    requests_per_day: int
    tokens_per_minute: int
    tokens_per_day: int

    used_this_minute: int = 0
    used_this_day: int = 0
    tokens_used_this_minute: int = 0
    tokens_used_this_day: int = 0

    last_minute_reset: float = 0
    last_day_reset: float = 0

    def check(self, tokens_needed: int = 0) -> bool:
        """Check if quota is available."""
        now = time.time()

        # Reset minute counter
        if now - self.last_minute_reset > 60:
            self.used_this_minute = 0
            self.tokens_used_this_minute = 0
            self.last_minute_reset = now

        # Reset day counter
        if now - self.last_day_reset > 86400:
            self.used_this_day = 0
            self.tokens_used_this_day = 0
            self.last_day_reset = now

        # Check limits
        if self.used_this_minute >= self.requests_per_minute:
            return False
        if self.used_this_day >= self.requests_per_day:
            return False
        if self.tokens_used_this_minute + tokens_needed > self.tokens_per_minute:
            return False
        if self.tokens_used_this_day + tokens_needed > self.tokens_per_day:
            return False

        return True

    def record(self, tokens_used: int = 0):
        """Record usage."""
        self.used_this_minute += 1
        self.used_this_day += 1
        self.tokens_used_this_minute += tokens_used
        self.tokens_used_this_day += tokens_used

class QuotaManager:
    """
    Manages quotas across all free providers.
    Optimizes usage to maximize free tier value.
    """

    def __init__(self):
        self.quotas: dict[str, ProviderQuota] = {}
        self._init_quotas()

    def _init_quotas(self):
        """Initialize quotas from known free tiers."""
        # Groq
        self.quotas["groq_kimi"] = ProviderQuota(
            name="groq_kimi",
            requests_per_minute=30,
            requests_per_day=1440,  # 1K/day for Kimi K2
            tokens_per_minute=30000,
            tokens_per_day=500000
        )

        self.quotas["groq_llama"] = ProviderQuota(
            name="groq_llama",
            requests_per_minute=30,
            requests_per_day=1440,
            tokens_per_minute=30000,
            tokens_per_day=500000
        )

        # Cerebras
        self.quotas["cerebras"] = ProviderQuota(
            name="cerebras",
            requests_per_minute=30,
            requests_per_day=1440,
            tokens_per_minute=60000,
            tokens_per_day=1000000
        )

        # SambaNova
        self.quotas["sambanova"] = ProviderQuota(
            name="sambanova",
            requests_per_minute=20,
            requests_per_day=1000,
            tokens_per_minute=40000,
            tokens_per_day=750000
        )

        # Gemini (unlimited but RPM limited)
        for model in ["gemma3_1b", "gemma3_4b", "gemma3_12b", "gemma3_27b"]:
            self.quotas[model] = ProviderQuota(
                name=model,
                requests_per_minute=30,
                requests_per_day=999999,  # Effectively unlimited
                tokens_per_minute=15000,
                tokens_per_day=999999999
            )

        # OpenAlex (100K/day polite pool)
        self.quotas["openalex"] = ProviderQuota(
            name="openalex",
            requests_per_minute=100,
            requests_per_day=100000,
            tokens_per_minute=0,
            tokens_per_day=0
        )

        # Tavily (1K/month)
        self.quotas["tavily"] = ProviderQuota(
            name="tavily",
            requests_per_minute=10,
            requests_per_day=1000,
            tokens_per_minute=0,
            tokens_per_day=0
        )

    def get_available(self, provider: str, tokens_needed: int = 0) -> bool:
        """Check if provider has quota available."""
        if provider not in self.quotas:
            return True  # Unknown provider, allow
        return self.quotas[provider].check(tokens_needed)

    def record(self, provider: str, tokens_used: int = 0):
        """Record usage."""
        if provider in self.quotas:
            self.quotas[provider].record(tokens_used)

    def get_stats(self) -> dict:
        """Get quota statistics."""
        return {
            name: {
                "rpm_used": q.used_this_minute,
                "rpm_limit": q.requests_per_minute,
                "daily_used": q.used_this_day,
                "daily_limit": q.requests_per_day,
                "available": q.check()
            }
            for name, q in self.quotas.items()
        }

# Global quota manager
_quota_manager = QuotaManager()

# ═══════════════════════════════════════════════════════════════════
# PROVIDER SELECTOR
# ═══════════════════════════════════════════════════════════════════

class SmartProviderSelector:
    """
    Intelligently selects providers based on:
    1. Task type
    2. Current load
    3. Quota availability
    4. Historical performance
    """

    def __init__(self, quota_manager: QuotaManager):
        self.quota_manager = quota_manager
        self.task_type_providers: dict[str, list[str]] = {
            "code_generation": ["groq_kimi", "sambanova", "gemma3_27b"],
            "code_review": ["groq_kimi", "gemma3_27b"],
            "debugging": ["groq_kimi", "cerebras"],
            "reasoning": ["sambanova", "gemma3_27b", "groq_llama"],
            "fast_response": ["cerebras", "gemma3_4b", "gemma3_1b"],
            "research": ["gemma3_27b", "sambanova"],
            "simple": ["cerebras", "gemma3_4b"],
        }
        self.provider_weights: dict[str, float] = defaultdict(lambda: 1.0)
        self.last_used: dict[str, float] = {}

    def select(
        self,
        task_type: str,
        required_capabilities: list[str] = None
    ) -> Optional[str]:
        """
        Select best provider for task.

        Returns provider name or None if all unavailable.
        """
        # Get candidate providers for task type
        candidates = self.task_type_providers.get(task_type, ["groq_kimi"])

        # Filter by capabilities if specified
        # (placeholder - would check provider capabilities)

        # Sort by:
        # 1. Quota available
        # 2. Weight (favor underutilized)
        # 3. Time since last use (spread load)

        scored = []
        for provider in candidates:
            quota = self.quota_manager.quotas.get(provider)
            if quota and not quota.check():
                continue  # Skip if quota exhausted

            # Calculate score
            weight = self.provider_weights.get(provider, 1.0)
            time_penalty = 0
            if provider in self.last_used:
                time_penalty = (time.time() - self.last_used[provider]) / 60

            score = weight - time_penalty
            scored.append((provider, score))

        if not scored:
            return None

        # Sort by score descending
        scored.sort(key=lambda x: x[1], reverse=True)
        selected = scored[0][0]

        # Record selection
        self.last_used[selected] = time.time()
        self.provider_weights[selected] *= 0.95  # Decay weight

        return selected

    def select_with_fallback(self, task_type: str) -> list[str]:
        """Get provider with fallback chain."""
        primary = self.select(task_type)
        if not primary:
            return ["cerebras", "gemma3_4b"]  # Emergency fallback

        # Get fallbacks from task type
        candidates = self.task_type_providers.get(task_type, ["groq_kimi"])

        # Build fallback chain
        chain = [primary]
        for p in candidates:
            if p != primary and self.quota_manager.get_available(p):
                chain.append(p)

        # Add emergency fallbacks
        for p in ["cerebras", "gemma3_4b"]:
            if p not in chain:
                chain.append(p)

        return chain[:3]  # Max 3 in chain

# Global provider selector
_provider_selector = SmartProviderSelector(_quota_manager)

# ═══════════════════════════════════════════════════════════════════
# FREE RESOURCE AGGREGATOR
# ═══════════════════════════════════════════════════════════════════

class FreeResourceAggregator:
    """
    Main aggregator for all free resources.
    Coordinates quota management, provider selection, and usage optimization.
    """

    def __init__(self):
        self.quota_manager = _quota_manager
        self.provider_selector = _provider_selector

    async def get_provider(
        self,
        task_type: str,
        required_capabilities: list[str] = None
    ) -> tuple[Optional[str], list[str]]:
        """
        Get best provider with fallback chain.
        Returns (provider, fallback_chain).
        """
        provider = self.provider_selector.select(task_type, required_capabilities)
        fallbacks = self.provider_selector.select_with_fallback(task_type)

        return provider, fallbacks

    def record_usage(self, provider: str, tokens_used: int = 0):
        """Record usage for quota tracking."""
        self.quota_manager.record(provider, tokens_used)

    def get_available_providers(self, task_type: str) -> list[str]:
        """Get all available providers for task type."""
        candidates = self.provider_selector.task_type_providers.get(task_type, ["groq_kimi"])
        return [p for p in candidates if self.quota_manager.get_available(p)]

    def get_all_stats(self) -> dict:
        """Get comprehensive stats."""
        return {
            "quotas": self.quota_manager.get_stats(),
            "providers": self.provider_selector.provider_weights.copy()
        }

# Global aggregator
resource_aggregator = FreeResourceAggregator()