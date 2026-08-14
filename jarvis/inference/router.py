"""
Metabolic Router — three-tier query classification + provider routing.

Tiers:
  REFLEX        (<300ms) — memory lookup only, no LLM if cache hit
  COGNITION     (300ms–2s) — dense+sparse+rerank, HyDE, single LLM call
  DEEP_RESEARCH (2s–15s) — full retrieval, live web, dual-model verify

Provider routing by cognitive function:
  conversation  → Gemma 3 1B/4B (30 RPM, 14.4K RPD — workhorse)
  analysis      → Gemma 3 12B/27B (30 RPM, 14.4K RPD — workhorse)
  science/math  → Gemma 3 27B → Groq Llama 70B → SambaNova
  code          → Groq Kimi K2 → Gemma 3 27B → Groq Llama 70B
  vision/long   → Gemini 2.5 Flash (5 RPM, 20 RPD — reserved, do not waste)
  offline       → Ollama Qwen2.5 1.5B
"""
import asyncio
import json
import logging
from enum import Enum
from typing import AsyncGenerator, Any

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import (
    REFLEX_MAX_TOKENS, DEEP_MIN_TOKENS,
    DEEP_KEYWORDS, CODE_KEYWORDS,
    BUDGET_REDUCE_CTX_PCT,
    FIRST_TOKEN_TARGET_S,
    STREAM_IDLE_TIMEOUT_S,
    PROVIDER_CTX_LIMITS, PROVIDER_TPM_LIMITS,
    CONTEXT_HEADROOM_TOKENS,
    GROQ_API_KEY, CEREBRAS_API_KEY, SAMBANOVA_API_KEY,
    OPENROUTER_API_KEY, GEMINI_API_KEY,
    TOGETHER_API_KEY, FIREWORKS_API_KEY, MISTRAL_API_KEY,
    DEEPSEEK_API_KEY, HYPERBOLIC_API_KEY, CHUTES_API_KEY, NOVITA_API_KEY,
    MODELS,
)
from inference.providers import Provider, chat_completion
from inference.rate_limiter import get_limiter

log = logging.getLogger(__name__)

try:
    from agents.optimization.latency import latency_optimizer
except Exception:
    latency_optimizer = None


def estimate_tokens(text: str) -> int:
    """Rough token estimator: ~4 chars/token average."""
    if not text:
        return 0
    return max(1, int(len(text) / 4))


def estimate_messages_tokens(messages: list[dict]) -> int:
    # Add small per-message overhead to better approximate real tokenization
    return sum(estimate_tokens(m.get("content", "")) for m in messages) + max(0, len(messages) * 4)


def _provider_ctx_limit(provider: Provider) -> int:
    return int(PROVIDER_CTX_LIMITS.get(provider.value, 8192))


def _provider_tpm_limit(provider: Provider) -> int:
    return int(PROVIDER_TPM_LIMITS.get(provider.value, 999_999))


def _limit_headroom(limit: int) -> int:
    """Dynamic headroom: 5% of limit, clamped to [256, CONTEXT_HEADROOM_TOKENS]."""
    if limit <= 0:
        return 0
    return min(CONTEXT_HEADROOM_TOKENS, max(256, int(limit * 0.05)))


def _provider_request_limit(provider: Provider) -> int:
    """Max tokens per request (input+output), bounded by context + TPM."""
    return min(_provider_ctx_limit(provider), _provider_tpm_limit(provider))


def _provider_max_input_tokens(provider: Provider, max_tokens: int) -> int:
    """Max input tokens for this provider given desired output tokens."""
    limit = _provider_request_limit(provider)
    headroom = _limit_headroom(limit)
    return max(0, int(limit - max_tokens - headroom))


def _is_auth_failure(exc: BaseException) -> bool:
    """
    Auth/permission failures (revoked or invalid key) won't self-heal by
    waiting, unlike a rate-limit or timeout — confirmed live against Groq's
    401 invalid_api_key (openai-python surfaces this as AuthenticationError /
    PermissionDeniedError with .status_code set). Callers use this to park
    the provider far longer than a transient failure instead of re-entering
    rotation every ~60s to rediscover the same dead key.
    """
    return getattr(exc, "status_code", None) in (401, 403)


def _provider_has_key(provider: Provider) -> bool:
    if provider in (Provider.GROQ_KIMI, Provider.GROQ_LLAMA, Provider.GROQ_LLAMA_8B):
        return bool(GROQ_API_KEY)
    if provider in (Provider.CEREBRAS_QWEN, Provider.CEREBRAS_LARGE):
        return bool(CEREBRAS_API_KEY)
    if provider == Provider.SAMBANOVA_LLAMA:
        return bool(SAMBANOVA_API_KEY)
    if provider == Provider.OPENROUTER_GLM:
        return bool(OPENROUTER_API_KEY)
    if provider in (Provider.TOGETHER_FAST, Provider.TOGETHER_LARGE, Provider.TOGETHER_CODE):
        return bool(TOGETHER_API_KEY)
    if provider in (Provider.FIREWORKS_FAST, Provider.FIREWORKS_LARGE):
        return bool(FIREWORKS_API_KEY)
    if provider in (Provider.MISTRAL_SMALL, Provider.MISTRAL_LARGE):
        return bool(MISTRAL_API_KEY)
    if provider in (Provider.SAMBANOVA_QWEN, Provider.SAMBANOVA_DEEPSEEK):
        return bool(SAMBANOVA_API_KEY)
    if provider in (Provider.OPENROUTER_LLAMA, Provider.OPENROUTER_QWEN):
        return bool(OPENROUTER_API_KEY)
    if provider in (Provider.DEEPSEEK_V3, Provider.DEEPSEEK_R1):
        return bool(DEEPSEEK_API_KEY)
    if provider in (Provider.HYPERBOLIC_LLAMA, Provider.HYPERBOLIC_QWQ):
        return bool(HYPERBOLIC_API_KEY)
    if provider in (Provider.CHUTES_LLAMA, Provider.CHUTES_DEEPSEEK):
        return bool(CHUTES_API_KEY)
    if provider in (Provider.NOVITA_LLAMA, Provider.NOVITA_QWEN):
        return bool(NOVITA_API_KEY)
    if provider in (Provider.GEMINI_VISION, Provider.GEMINI_FLASH,
                    Provider.GEMMA3_1B, Provider.GEMMA3_4B,
                    Provider.GEMMA3_12B, Provider.GEMMA3_27B):
        return bool(GEMINI_API_KEY)
    if provider in (Provider.OFFLINE_QWEN, Provider.MLX_PHI4):
        return True
    return True


class QueryTier(Enum):
    REFLEX        = "reflex"
    COGNITION     = "cognition"
    DEEP_RESEARCH = "deep_research"


class QueryIntent(Enum):
    CODE         = "code"
    SCIENCE      = "science"
    ANALYSIS     = "analysis"
    BRAINSTORM   = "brainstorm"
    MATH         = "math"        # pure math/proofs/equations — Wolfram + reasoning model
    VISION       = "vision"
    CONVERSATION = "conversation"   # casual chat / greetings / follow-ups
    DEFAULT      = "default"


# ── Tier constants ─────────────────────────────────────────────────────────────
_EXPLANATORY = (
    "explain", "what is", "what are", "what's", "how does", "how do",
    "how can", "how would", "why is", "why are", "why does", "why do",
    "tell me about", "describe", "walk me through", "help me understand",
    "what's the difference", "what are the", "give me an overview",
    "can you explain", "could you explain",
)

_CONVERSATIONAL_STARTS = (
    "hi", "hello", "hey", "thanks", "thank you", "ok ", "okay",
    "great", "nice", "cool", "got it", "sure", "sounds good",
    "good morning", "good evening", "good afternoon",
    "who are you", "what are you", "what can you",
)


_BREVITY_SIGNALS = (
    "briefly", "quickly", "quick", "shortly", "in short", "in brief",
    "simple", "simply", "in one line", "in a word", "tldr", "tl;dr",
    "eli5", "just tell me", "in a sentence",
)

_MATH_KEYWORDS = (
    "prove", "proof", "theorem", "lemma", "corollary", "conjecture",
    "integral", "derivative", "differential equation", "gradient",
    "eigenvalue", "eigenvector", "matrix multiplication", "determinant",
    "fourier transform", "laplace transform", "z-transform",
    "limit", "convergence", "divergence", "series expansion",
    "taylor series", "maclaurin", "lagrangian", "hamiltonian",
    "group theory", "ring theory", "field theory", "topology",
    "manifold", "homeomorphism", "isomorphism", "bijection",
    "optimization", "convex", "gradient descent", "lagrange multiplier",
    "probability distribution", "expected value", "variance", "covariance",
    "bayes theorem", "markov chain", "monte carlo",
    "graph theory", "combinatorics", "permutation", "combination",
    "number theory", "prime", "modular arithmetic",
)

_SCIENCE_KEYWORDS = (
    "equation", "formula", "proof", "theorem", "neural", "eeg",
    "classification", "riemannian", "manifold", "statistical",
    "signal processing", "wavelet", "fourier", "adhd",
    "quantum", "relativity", "calculus", "derivative", "integral",
    "matrix", "vector", "probability", "entropy", "thermodynamics",
    "electromagnetism", "genetics", "protein", "dna", "rna",
    "neuroscience", "cognition", "pharmacology", "biochemistry",
    "topology", "algebra", "geometry", "physics", "chemistry",
    "biology", "ecology", "evolution", "climate", "astronomy",
)

# Topics where depth matters more than word count — a 3-word "explain X" about
# one of these deserves real structure/citations, not the REFLEX 1-3-sentence
# treatment. Checked before the short-query shortcut below.
_SUBSTANTIVE_TOPIC_KEYWORDS = frozenset(_MATH_KEYWORDS) | frozenset(_SCIENCE_KEYWORDS)


def classify_tier(query: str, has_image: bool = False) -> QueryTier:
    """Heuristic classification into metabolic tier."""
    if has_image:
        return QueryTier.DEEP_RESEARCH

    words = query.lower().split()
    token_count = len(words)
    q = query.lower()

    # Force deep research
    if any(kw in q for kw in DEEP_KEYWORDS):
        return QueryTier.DEEP_RESEARCH
    if token_count >= DEEP_MIN_TOKENS:
        return QueryTier.DEEP_RESEARCH

    # Explicit brevity signals → REFLEX regardless of prefix (user wants a fast answer)
    if any(s in q for s in _BREVITY_SIGNALS):
        return QueryTier.REFLEX

    # A short query about a substantive technical topic ("explain riemannian
    # manifolds" is 3 words) still needs real retrieval + structure — word
    # count alone doesn't capture how much a question deserves.
    if any(kw in q for kw in _SUBSTANTIVE_TOPIC_KEYWORDS) or any(kw in q for kw in CODE_KEYWORDS):
        return QueryTier.COGNITION

    # Short queries (≤ 8 words): even with an explanatory prefix ("what is X?"),
    # there's not enough substance to justify full retrieval.
    if token_count <= 8:
        return QueryTier.REFLEX

    # Explanatory questions need at least cognition (retrieval helps a lot)
    if any(p in q for p in _EXPLANATORY):
        return QueryTier.COGNITION

    # Math derivation/proof always needs full retrieval budget
    math_tier_kw = ["prove", "derive", "calculate", "compute", "solve", "integrate", "differentiate"]
    if any(kw in q for kw in math_tier_kw) and token_count > 10:
        return QueryTier.DEEP_RESEARCH

    # Reflex: very short / conversational
    if token_count <= REFLEX_MAX_TOKENS:
        return QueryTier.REFLEX

    return QueryTier.COGNITION


def classify_intent(query: str, has_image: bool = False) -> QueryIntent:
    """Classify query intent for provider routing."""
    if has_image:
        return QueryIntent.VISION

    q = query.lower().strip()
    words = q.split()

    # Pure conversational messages → fastest / friendliest provider
    if len(words) <= 6 and any(q.startswith(s) for s in _CONVERSATIONAL_STARTS):
        return QueryIntent.CONVERSATION
    if q in ("hi", "hello", "hey", "thanks", "thank you", "ok", "okay", "yes", "no"):
        return QueryIntent.CONVERSATION

    if any(kw in q for kw in CODE_KEYWORDS):
        return QueryIntent.CODE

    if any(kw in q for kw in _MATH_KEYWORDS):
        return QueryIntent.MATH

    if any(kw in q for kw in _SCIENCE_KEYWORDS):
        return QueryIntent.SCIENCE

    # Explanatory questions that need a deep, accurate answer
    if any(p in q for p in _EXPLANATORY):
        return QueryIntent.ANALYSIS

    analysis_kw = [
        "compare", "analyze", "difference", "versus", "pros and cons",
        "evaluate", "review", "summarize", "contrast", "impact of",
        "relationship between", "tradeoffs", "advantages", "disadvantages",
    ]
    if any(kw in q for kw in analysis_kw):
        return QueryIntent.ANALYSIS

    brainstorm_kw = ["brainstorm", "ideas", "creative", "what if", "imagine", "suggest"]
    if any(kw in q for kw in brainstorm_kw):
        return QueryIntent.BRAINSTORM

    return QueryIntent.DEFAULT


def _candidates_for_intent(intent: QueryIntent) -> list[Provider]:
    # Routing philosophy (June 2026 — speed-first):
    #   Tier 1 FAST  (~0.5s TTFT): Cerebras, Together AI, Fireworks, Mistral, Groq
    #   Tier 2 SOLID (~1s TTFT):   gemini-3.1-flash-lite, OpenRouter
    #   Tier 3 DEEP  (5-30s):      Gemma 4 — only when deep reasoning beats speed
    #
    # Intent routing picks the best model for the task, all within fast tier first.
    # Keys with None/empty are silently skipped by _provider_has_key.
    if intent == QueryIntent.VISION:
        return [Provider.GEMINI_VISION]

    # ── Routing philosophy (June 2026) ──────────────────────────────────────
    # Speed tier 1 (sub-1s TTFT):  Cerebras, Groq-8B, SambaNova, Hyperbolic
    # Speed tier 2 (1-2s TTFT):    Together, Fireworks, Mistral, Novita
    # Quality tier (3-5s TTFT):    DeepSeek-V3, Gemini Flash, Qwen 72B
    # Reasoning tier (5-10s TTFT): DeepSeek-R1, Hyperbolic-QwQ, SAMBANOVA-DSR1
    # Gemini API reserved for: vision, long-context overflow, quality fallback

    if intent == QueryIntent.CONVERSATION:
        # Fast & friendly — smallest capable model first
        return [
            Provider.CEREBRAS_QWEN,      # 2000 tok/s, GLM-4.7
            Provider.GROQ_LLAMA_8B,      # 800 tok/s, Llama 8B instant
            Provider.TOGETHER_FAST,      # 800 tok/s, Llama 70B
            Provider.HYPERBOLIC_LLAMA,   # fast GPU inference
            Provider.NOVITA_LLAMA,       # fast, free credits
            Provider.FIREWORKS_FAST,     # fast OSS
            Provider.MISTRAL_SMALL,      # free tier, reliable
            Provider.CHUTES_LLAMA,       # free tier
            Provider.GEMINI_FLASH,       # reliable fallback
            Provider.OFFLINE_QWEN,
        ]

    if intent == QueryIntent.CODE:
        # Code-optimized models first, then general large models
        return [
            Provider.TOGETHER_CODE,      # Qwen 2.5 Coder 32B — best dedicated code model
            Provider.CEREBRAS_LARGE,     # 120B for complex code
            Provider.GROQ_KIMI,          # Kimi K2 — excellent for code, 262K ctx
            Provider.DEEPSEEK_V3,        # DeepSeek-V3 — exceptional at code + math
            Provider.HYPERBOLIC_LLAMA,   # fast, good for code
            Provider.FIREWORKS_FAST,     # Llama 70B fast
            Provider.MISTRAL_SMALL,      # free tier
            Provider.NOVITA_LLAMA,
            Provider.GEMINI_FLASH,
            Provider.GEMMA3_27B,         # deep reasoning fallback
            Provider.OFFLINE_QWEN,
        ]

    if intent == QueryIntent.SCIENCE:
        # Largest, smartest models for science — accuracy > speed
        return [
            Provider.CEREBRAS_LARGE,     # 120B, 2000 tok/s — fast + smart
            Provider.SAMBANOVA_QWEN,     # Qwen 2.5-72B — strong scientific reasoning
            Provider.DEEPSEEK_V3,        # exceptional at science/math
            Provider.TOGETHER_LARGE,     # Llama 4 Maverick
            Provider.FIREWORKS_LARGE,    # 405B — highest quality OSS
            Provider.HYPERBOLIC_LLAMA,
            Provider.MISTRAL_LARGE,
            Provider.GROQ_LLAMA,
            Provider.NOVITA_QWEN,
            Provider.GEMINI_FLASH,
            Provider.GEMMA3_27B,
            Provider.OFFLINE_QWEN,
        ]

    if intent == QueryIntent.MATH:
        # Reasoning models first for formal math — CoT is crucial
        return [
            Provider.DEEPSEEK_R1,        # best chain-of-thought reasoning model free/cheap
            Provider.SAMBANOVA_DEEPSEEK, # DeepSeek-R1-Distill-70B on fast silicon
            Provider.HYPERBOLIC_QWQ,     # QwQ-32B — strong mathematical reasoning
            Provider.OPENROUTER_QWEN,    # Qwen3-30B MoE thinking (free)
            Provider.CEREBRAS_LARGE,     # 120B for direct computation
            Provider.DEEPSEEK_V3,        # V3 is also excellent at math
            Provider.TOGETHER_LARGE,
            Provider.FIREWORKS_LARGE,
            Provider.MISTRAL_LARGE,
            Provider.GEMINI_FLASH,
            Provider.GEMMA3_27B,
            Provider.GEMINI_VISION,      # last resort 1M ctx
            Provider.OFFLINE_QWEN,
        ]

    if intent == QueryIntent.ANALYSIS:
        # Smart models with good reasoning — balanced speed vs quality
        return [
            Provider.CEREBRAS_LARGE,
            Provider.DEEPSEEK_V3,        # excellent analyst
            Provider.SAMBANOVA_QWEN,     # Qwen 2.5-72B
            Provider.TOGETHER_FAST,
            Provider.HYPERBOLIC_LLAMA,
            Provider.FIREWORKS_FAST,
            Provider.MISTRAL_LARGE,
            Provider.GROQ_LLAMA,
            Provider.NOVITA_QWEN,
            Provider.GEMINI_FLASH,
            Provider.GEMMA3_12B,
            Provider.OFFLINE_QWEN,
        ]

    if intent == QueryIntent.BRAINSTORM:
        # Creative + fast — temperature can be higher
        return [
            Provider.CEREBRAS_QWEN,
            Provider.TOGETHER_FAST,
            Provider.HYPERBOLIC_LLAMA,
            Provider.MISTRAL_SMALL,
            Provider.FIREWORKS_FAST,
            Provider.NOVITA_LLAMA,
            Provider.OPENROUTER_LLAMA,
            Provider.GEMINI_FLASH,
            Provider.OFFLINE_QWEN,
        ]

    # Default — all fast providers in speed order
    return [
        Provider.CEREBRAS_QWEN,
        Provider.CEREBRAS_LARGE,
        Provider.GROQ_LLAMA_8B,
        Provider.TOGETHER_FAST,
        Provider.HYPERBOLIC_LLAMA,
        Provider.FIREWORKS_FAST,
        Provider.MISTRAL_SMALL,
        Provider.NOVITA_LLAMA,
        Provider.CHUTES_LLAMA,
        Provider.GROQ_LLAMA,
        Provider.GEMINI_FLASH,
        Provider.GEMMA3_12B,
        Provider.OFFLINE_QWEN,
    ]


def _long_candidates() -> list[Provider]:
    """Providers ordered by context window size — used when context overflows primary candidates."""
    return [
        Provider.DEEPSEEK_V3,      # 128K — smart + cheap
        Provider.DEEPSEEK_R1,      # 128K — reasoning
        Provider.GROQ_KIMI,        # 262K
        Provider.GROQ_LLAMA,       # 131K
        Provider.GROQ_LLAMA_8B,    # 131K
        Provider.SAMBANOVA_LLAMA,  # 131K
        Provider.SAMBANOVA_QWEN,   # 131K
        Provider.TOGETHER_FAST,    # 131K
        Provider.FIREWORKS_FAST,   # 131K
        Provider.NOVITA_LLAMA,     # 131K
        Provider.CHUTES_LLAMA,     # 131K
        Provider.HYPERBOLIC_LLAMA, # 131K
        Provider.MISTRAL_SMALL,    # 131K
        Provider.OPENROUTER_LLAMA, # 131K
        Provider.GEMMA3_4B,        # 131K, Gemini API
        Provider.GEMMA3_12B,       # 131K, Gemini API
        Provider.GEMMA3_27B,       # 131K, Gemini API
        Provider.GEMINI_FLASH,     # 1M ctx
        Provider.GEMINI_VISION,    # 1M ctx (last resort — rate-limited)
        Provider.CEREBRAS_QWEN,    # 8K (small, emergency only)
        Provider.OFFLINE_QWEN,
    ]


async def select_provider(
    intent: QueryIntent,
    context_len: int = 0,
    max_tokens: int = 8192,
    force_offline: bool = False,
) -> Provider:
    """Select best available provider for given intent."""
    limiter = get_limiter()

    def try_providers(candidates: list[Provider], require_ctx: bool = False) -> Provider | None:
        for p in candidates:
            if require_ctx:
                max_input = _provider_max_input_tokens(p, max_tokens)
                if context_tokens > max_input:
                    continue
            if not _provider_has_key(p):
                continue
            if limiter.can_consume(p.value) and limiter.is_healthy(p.value):
                return p
        return None

    if force_offline:
        return Provider.OFFLINE_QWEN

    context_tokens = max(0, int(context_len))

    if intent == QueryIntent.VISION:
        return try_providers([Provider.GEMINI_VISION], require_ctx=True) or Provider.GEMINI_VISION

    preferred = _candidates_for_intent(intent)
    chosen = try_providers(preferred, require_ctx=True) or try_providers(preferred, require_ctx=False)
    if chosen:
        return chosen

    # Long-context escape hatch: pick any provider that can fit the context
    return try_providers(_long_candidates(), require_ctx=True) or Provider.OFFLINE_QWEN


class Router:
    """
    Main entry point for LLM inference.
    Handles classification, provider selection, streaming, and rate tracking.
    """

    def __init__(self, force_offline: bool = False):
        self._force_offline = force_offline
        self._limiter = get_limiter()
        self._last_visualize_hint = False

    # Qwen3 thinking-budget control tokens
    # Appending /no_think to the last user message skips chain-of-thought (~2x faster).
    # Appending /think forces reasoning even for simple queries.
    # Only applied to Qwen-based providers — safe to ignore for others.
    _QWEN_PROVIDERS = {Provider.CEREBRAS_QWEN, Provider.OFFLINE_QWEN, Provider.MLX_PHI4}

    @staticmethod
    def _apply_thinking_budget(
        messages: list[dict],
        provider: Provider,
        thinking_budget: int,
    ) -> list[dict]:
        """
        Inject Qwen3 reasoning-budget control token into the last user message.
          thinking_budget == 0  → append ' /no_think'  (skip CoT, fastest)
          thinking_budget == -1 → append ' /think'     (force full CoT)
          thinking_budget > 0   → append ' /think'     (explicit budget hint; model decides depth)
          thinking_budget is None → no modification (model default)

        Non-destructive: returns a shallow copy of messages list with only the
        last user message content modified. Other providers receive unmodified messages.
        """
        # Only Qwen-family models understand these tokens
        qwen_providers = {Provider.CEREBRAS_QWEN, Provider.OFFLINE_QWEN, Provider.MLX_PHI4}
        if provider not in qwen_providers or thinking_budget is None:
            return messages

        # Find last user message
        last_user_idx = None
        for i in range(len(messages) - 1, -1, -1):
            if messages[i].get("role") == "user":
                last_user_idx = i
                break

        if last_user_idx is None:
            return messages

        token = "/no_think" if thinking_budget == 0 else "/think"

        # Shallow copy — only modify the target message
        msgs = list(messages)
        msgs[last_user_idx] = dict(msgs[last_user_idx])
        content = msgs[last_user_idx].get("content", "")
        # Avoid double-injection
        if "/no_think" not in content and "/think" not in content:
            msgs[last_user_idx]["content"] = content + f" {token}"

        log.debug("Thinking budget %d → %s injected for %s", thinking_budget, token, provider.value)
        return msgs

    async def stream(
        self,
        query: str,
        messages: list[dict],
        has_image: bool = False,
        context_len: int = 0,
        thinking_budget: int = None,
        max_tokens: int = 8192,
        provider_override: Provider | str | None = None,
        temperature: float = 0.7,
    ) -> AsyncGenerator[str, None]:
        """
        Route query to appropriate provider and stream response.
        Yields text chunks.

        thinking_budget:
          None  — model default (normal behaviour, no CoT control token)
          0     — /no_think  → skip chain-of-thought (REFLEX tier, ~2x faster)
          -1    — /think     → force full reasoning (DEEP_RESEARCH tier)
          > 0   — /think     → request reasoning (COGNITION tier)
        """
        intent = classify_intent(query, has_image)
        provider: Provider | None = None
        if provider_override:
            try:
                provider = (
                    provider_override
                    if isinstance(provider_override, Provider)
                    else Provider(str(provider_override))
                )
            except ValueError:
                log.warning("Unknown provider override '%s' — falling back to router selection",
                            provider_override)
                provider = None

        if provider and (not _provider_has_key(provider) or not self._limiter.is_healthy(provider.value)):
            log.info("Provider override %s unavailable — falling back to router selection", provider.value)
            provider = None

        if provider is None:
            provider = await select_provider(
                intent,
                context_len=context_len,
                max_tokens=max_tokens,
                force_offline=self._force_offline,
            )

        log.info("Routing query (intent=%s) → provider=%s thinking_budget=%s max_tokens=%d temp=%.2f context_len=%d",
                 intent.value, provider.value, thinking_budget, max_tokens, temperature, context_len)
        # Signal to UI that a diagram visualization would be helpful
        self._last_visualize_hint = intent in (QueryIntent.SCIENCE, QueryIntent.MATH)

        # Apply thinking budget control (Qwen3 /no_think / /think tokens)
        effective_messages = self._apply_thinking_budget(messages, provider, thinking_budget)

        def _cache_prompt(msgs: list[dict], selected_provider: Provider) -> tuple[str, str] | None:
            if latency_optimizer is None or has_image:
                return None
            try:
                prompt = json.dumps(
                    {
                        "query": query.strip(),
                        "messages": msgs,
                        "max_tokens": max_tokens,
                        "temperature": round(float(temperature), 3),
                    },
                    sort_keys=True,
                    ensure_ascii=False,
                )
                return prompt, MODELS.get(selected_provider.value, selected_provider.value)
            except Exception:
                return None

        async def _query_embedding() -> Any:
            """Off the event loop — embed() is a blocking call (~40-50ms on
            CPU). Only invoked on an exact-match cache miss/write, not on
            every request, so this is not on the hot path for cache hits."""
            try:
                from retrieval.dense import embed
                loop = asyncio.get_event_loop()
                vec = await loop.run_in_executor(None, embed, [query.strip()], "query")
                return vec[0]
            except Exception as embed_err:
                log.debug("Cache embedding skipped: %s", embed_err)
                return None

        async def _get_cached_response(selected_provider: Provider, msgs: list[dict]) -> str | None:
            cache_args = _cache_prompt(msgs, selected_provider)
            if cache_args is None:
                return None
            prompt_cache, model_name = cache_args
            try:
                exact = latency_optimizer.get_cached(prompt_cache, selected_provider.value, model_name)
                if exact is not None:
                    return exact
                # step 06: exact match missed (the cache key includes the full
                # message/context blob, which is volatile turn-to-turn) --
                # fall back to embedding-similarity match on the bare query,
                # scoped to the same provider+model so a stale-context hit
                # can't cross providers.
                vec = await _query_embedding()
                if vec is None:
                    return None
                return latency_optimizer.get_cached_semantic(vec, selected_provider.value, model_name)
            except Exception as cache_err:
                log.debug("Latency cache read skipped: %s", cache_err)
                return None

        async def _set_cached_response(selected_provider: Provider, msgs: list[dict], response_text: str) -> None:
            if not response_text or latency_optimizer is None:
                return
            cache_args = _cache_prompt(msgs, selected_provider)
            if cache_args is None:
                return
            prompt_cache, model_name = cache_args
            try:
                vec = await _query_embedding()
                latency_optimizer.set_cached(prompt_cache, selected_provider.value, model_name, response_text,
                                              embedding=vec)
            except Exception as cache_err:
                log.debug("Latency cache write skipped: %s", cache_err)

        def _fit_max_tokens(p: Provider, msgs: list[dict], desired: int) -> int:
            """Clamp output tokens to fit provider request limits; return 0 if impossible."""
            limit = _provider_request_limit(p)
            headroom = _limit_headroom(limit)
            input_tokens = estimate_messages_tokens(msgs)
            max_out = int(limit - headroom - input_tokens)
            if max_out <= 0:
                return 0
            return min(desired, max_out)

        # General fallback chain — fastest/most reliable first
        _fallback_chain = [
            # Cerebras tier (~2000 tok/s)
            Provider.CEREBRAS_QWEN,
            Provider.CEREBRAS_LARGE,
            # Fast GPU inference
            Provider.GROQ_LLAMA_8B,
            Provider.HYPERBOLIC_LLAMA,
            Provider.NOVITA_LLAMA,
            Provider.NOVITA_QWEN,
            # Standard fast tier
            Provider.TOGETHER_FAST,
            Provider.TOGETHER_LARGE,
            Provider.FIREWORKS_FAST,
            Provider.MISTRAL_SMALL,
            Provider.MISTRAL_LARGE,
            Provider.GROQ_LLAMA,
            Provider.GROQ_KIMI,
            # Quality + cheap
            Provider.DEEPSEEK_V3,
            Provider.CHUTES_LLAMA,
            Provider.CHUTES_DEEPSEEK,
            Provider.SAMBANOVA_LLAMA,
            Provider.SAMBANOVA_QWEN,
            # OpenRouter free
            Provider.OPENROUTER_LLAMA,
            Provider.OPENROUTER_GLM,
            Provider.OPENROUTER_QWEN,
            # Gemini solid fallbacks
            Provider.GEMINI_FLASH,
            # Reasoning models (slower, last resort for fallback)
            Provider.DEEPSEEK_R1,
            Provider.HYPERBOLIC_QWQ,
            Provider.SAMBANOVA_DEEPSEEK,
            Provider.GEMMA3_12B,
            Provider.GEMMA3_27B,
            Provider.GEMMA3_4B,
            Provider.GEMINI_VISION,
            Provider.OFFLINE_QWEN,
        ]

        def _unique_available(providers: list[Provider]) -> list[Provider]:
            seen: set[Provider] = set()
            usable: list[Provider] = []
            for candidate in providers:
                if candidate in seen or candidate == provider:
                    continue
                seen.add(candidate)
                if not _provider_has_key(candidate):
                    continue
                if not self._limiter.is_healthy(candidate.value):
                    continue
                usable.append(candidate)
            return usable

        def _next_chunk_timeout(emitted_any: bool) -> float:
            if not emitted_any:
                return max(6.0, min(STREAM_IDLE_TIMEOUT_S, FIRST_TOKEN_TARGET_S + 3.0))
            stream_timeout = STREAM_IDLE_TIMEOUT_S
            if max_tokens >= 6000:
                stream_timeout = max(stream_timeout, 45.0)
            if context_len >= 32000:
                stream_timeout = max(stream_timeout, 35.0)
            return stream_timeout

        async def _iter_with_idle_timeout(gen, selected_provider: Provider):
            """Yield from async generator, aborting if idle for too long."""
            emitted_any = False
            while True:
                try:
                    chunk = await asyncio.wait_for(gen.__anext__(), timeout=_next_chunk_timeout(emitted_any))
                except asyncio.TimeoutError:
                    log.warning("LLM stream idle too long for %s — aborting", selected_provider.value)
                    try:
                        await gen.aclose()
                    except Exception:
                        pass
                    break
                except StopAsyncIteration:
                    break
                if chunk:
                    emitted_any = True
                yield chunk

        try:
            full_text = ""
            adj_max_tokens = _fit_max_tokens(provider, effective_messages, max_tokens)
            if adj_max_tokens <= 0:
                raise ValueError(f"Request too large for provider {provider.value}")
            if adj_max_tokens != max_tokens:
                log.info("Adjusting max_tokens %d → %d for %s", max_tokens, adj_max_tokens, provider.value)
            cached = await _get_cached_response(provider, effective_messages)
            if cached:
                log.info("Latency cache hit for %s", provider.value)
                for start in range(0, len(cached), 192):
                    yield cached[start:start + 192]
                return
            self._limiter.consume(provider.value)   # pessimistic request count
            gen = chat_completion(
                provider,
                effective_messages,
                stream=True,
                max_tokens=adj_max_tokens,
                temperature=temperature,
            )
            async for chunk in _iter_with_idle_timeout(gen, provider):
                if chunk:
                    if chunk.startswith("\x01"):
                        # Thought token — keeps stream alive, not included in response
                        continue
                    full_text += chunk
                    yield chunk
            # If we timed out before any content, force fallback
            if not full_text.strip():
                raise TimeoutError(f"Provider {provider.value} produced no output (stream idle)")

            if not full_text.strip():
                raise ValueError(f"Provider {provider.value} returned empty response")

            # Estimate tokens for budget tracking
            approx_tokens = len(full_text.split()) * 1.3
            self._limiter.consume(provider.value, int(approx_tokens), count_request=False)
            self._limiter.success(provider.value)
            await _set_cached_response(provider, effective_messages, full_text)
            return

        except Exception as e:
            log.error("Provider %s failed: %s", provider, e)
            self._limiter.failure(provider.value, permanent=_is_auth_failure(e))

            fallback_candidates = _unique_available(
                _candidates_for_intent(intent) + _fallback_chain + _long_candidates()
            )

            for fallback in fallback_candidates:
                log.info("Falling back to %s", fallback.value)
                try:
                    full_text = ""
                    adj_max_tokens = _fit_max_tokens(fallback, effective_messages, max_tokens)
                    if adj_max_tokens <= 0:
                        raise ValueError(f"Request too large for fallback {fallback.value}")
                    if adj_max_tokens != max_tokens:
                        log.info("Adjusting max_tokens %d → %d for %s", max_tokens, adj_max_tokens, fallback.value)
                    cached = await _get_cached_response(fallback, effective_messages)
                    if cached:
                        log.info("Latency cache hit for fallback %s", fallback.value)
                        for start in range(0, len(cached), 192):
                            yield cached[start:start + 192]
                        return
                    self._limiter.consume(fallback.value)
                    gen = chat_completion(
                        fallback,
                        effective_messages,
                        stream=True,
                        max_tokens=adj_max_tokens,
                        temperature=temperature,
                    )
                    async for chunk in _iter_with_idle_timeout(gen, fallback):
                        if chunk:
                            if chunk.startswith("\x01"):
                                continue
                            full_text += chunk
                            yield chunk
                    if not full_text.strip():
                        raise ValueError(f"Fallback {fallback.value} returned empty response")
                    approx_tokens = len(full_text.split()) * 1.3
                    self._limiter.consume(fallback.value, int(approx_tokens), count_request=False)
                    self._limiter.success(fallback.value)
                    await _set_cached_response(fallback, effective_messages, full_text)
                    return
                except Exception as fb_err:
                    log.warning("Fallback %s also failed: %s", fallback.value, fb_err)
                    self._limiter.failure(fallback.value, permanent=_is_auth_failure(fb_err))
                    continue

        # All providers exhausted — yield a visible error so UI doesn't go blank
        log.error("All providers failed — sending error message to UI")
        yield "\n\n⚠️ All AI providers are currently unavailable or rate-limited. Please wait 60 seconds and try again."

    async def complete(
        self,
        query: str,
        messages: list[dict],
        has_image: bool = False,
        context_len: int = 0,
        thinking_budget: int = None,
        max_tokens: int = 8192,
        provider_override: Provider | str | None = None,
        temperature: float = 0.7,
    ) -> str:
        """Non-streaming version — collects full response."""
        text = ""
        async for chunk in self.stream(
            query,
            messages,
            has_image=has_image,
            context_len=context_len,
            thinking_budget=thinking_budget,
            max_tokens=max_tokens,
            provider_override=provider_override,
            temperature=temperature,
        ):
            text += chunk
        return text

    async def dual_verify(
        self,
        messages: list[dict],
    ) -> tuple[str, float]:
        """
        Run two providers in parallel, compute agreement score.
        Returns (best_response, agreement_score 0-1).
        Used for deep research critical claims.
        """
        import numpy as np
        from sentence_transformers import SentenceTransformer

        async def get_response(provider: Provider) -> str:
            text = ""
            async for chunk in chat_completion(provider, messages, stream=False):
                text += chunk
            return text

        # Run two providers concurrently
        r1, r2 = await asyncio.gather(
            get_response(Provider.CEREBRAS_QWEN),
            get_response(Provider.GROQ_KIMI),
            return_exceptions=True,
        )

        if isinstance(r1, Exception):
            return str(r2), 0.5
        if isinstance(r2, Exception):
            return str(r1), 0.5

        # Compute embedding similarity as agreement score
        try:
            from retrieval.dense import get_embed_model
            model = get_embed_model()
            embs  = model.encode([r1, r2])
            score = float(np.dot(embs[0], embs[1]) /
                          (np.linalg.norm(embs[0]) * np.linalg.norm(embs[1])))
            log.info("Dual verify agreement: %.2f", score)
            # Return the longer (more detailed) response if agreement is high
            best = r1 if len(r1) >= len(r2) else r2
            return best, score
        except Exception as e:
            log.warning("Dual verify embedding failed: %s", e)
            return r1, 0.5

    @property
    def suggest_visualization(self) -> bool:
        """True if the last query was science/math and a diagram would help."""
        return self._last_visualize_hint

    def set_offline(self, offline: bool):
        self._force_offline = offline

    def max_context_capacity(self) -> int:
        """Max usable context among available providers, minus safety headroom."""
        caps = []
        for p in Provider:
            if _provider_has_key(p):
                caps.append(_provider_ctx_limit(p))
        if not caps:
            return 8192
        return max(1024, max(caps) - CONTEXT_HEADROOM_TOKENS)

    def max_request_capacity(self, intent: QueryIntent, max_tokens: int) -> int:
        """
        Max input tokens we can safely send for a given intent/output size,
        considering provider request limits and health.
        """
        caps: list[int] = []
        candidates = _candidates_for_intent(intent) + _long_candidates()
        for p in candidates:
            if not _provider_has_key(p):
                continue
            if not self._limiter.is_healthy(p.value):
                continue
            cap = _provider_max_input_tokens(p, max_tokens)
            if cap > 0:
                caps.append(cap)
        if not caps:
            for p in Provider:
                if _provider_has_key(p):
                    caps.append(_provider_max_input_tokens(p, max_tokens))
        if not caps:
            return 8192
        return max(1024, max(caps))

    async def research_before_code(self, task: str, language: str = "python") -> dict:
        """
        Mandatory pre-code research: search for best approaches, libraries,
        and relevant papers before generating code. Returns research context
        that should be injected into the coding prompt.

        Integrates with agents/research_pipeline.py.
        """
        try:
            from agents.research_pipeline import pre_code_research
            research = await pre_code_research(task, language)
            log.info("Pre-code research: %d findings, %d libraries",
                     research["research"]["findings_count"],
                     len(research["libraries"]))
            return research
        except ImportError:
            log.debug("Research pipeline not available — skipping pre-code research")
            return {"research": {"summary": "", "findings_count": 0}, "libraries": [], "ready_to_code": True}
        except Exception as e:
            log.warning("Pre-code research failed: %s", e)
            return {"research": {"summary": "", "findings_count": 0}, "libraries": [], "ready_to_code": True}
