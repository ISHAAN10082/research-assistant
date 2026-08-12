"""
LLM provider clients.
All use OpenAI-compatible /chat/completions with different base_url.
Gemini uses its own REST format.
"""
import asyncio
import logging
from enum import Enum
from typing import AsyncGenerator

import aiohttp
from openai import AsyncOpenAI

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import (
    CEREBRAS_API_KEY, CEREBRAS_BASE_URL,
    GROQ_API_KEY, GROQ_BASE_URL,
    SAMBANOVA_API_KEY, SAMBANOVA_BASE_URL,
    OPENROUTER_API_KEY, OPENROUTER_BASE_URL,
    GEMINI_API_KEY, GEMINI_BASE_URL,
    TOGETHER_API_KEY, TOGETHER_BASE_URL,
    FIREWORKS_API_KEY, FIREWORKS_BASE_URL,
    MISTRAL_API_KEY, MISTRAL_BASE_URL,
    DEEPSEEK_API_KEY, DEEPSEEK_BASE_URL,
    HYPERBOLIC_API_KEY, HYPERBOLIC_BASE_URL,
    CHUTES_API_KEY, CHUTES_BASE_URL,
    NOVITA_API_KEY, NOVITA_BASE_URL,
    MLX_BASE_URL, MLX_MODEL,
    MODELS,
)

log = logging.getLogger(__name__)

# Limit concurrent Gemini API calls to avoid 429 rate-limit cascades
_GEMINI_SEMAPHORE = asyncio.Semaphore(4)


class Provider(str, Enum):
    # ── Cerebras (~2000 tok/s, fastest available) ─────────────────────────────
    CEREBRAS_QWEN    = "cerebras_qwen"    # GLM-4.7, 32K ctx
    CEREBRAS_LARGE   = "cerebras_large"   # 120B, 32K ctx
    # ── Together AI ($25 free credit) ────────────────────────────────────────
    TOGETHER_FAST    = "together_fast"    # Llama 3.3-70B Turbo, 800 tok/s
    TOGETHER_LARGE   = "together_large"   # Llama 4 Maverick 17B MoE
    TOGETHER_CODE    = "together_code"    # Qwen 2.5 Coder 32B
    # ── Fireworks AI (fast inference) ────────────────────────────────────────
    FIREWORKS_FAST   = "fireworks_fast"   # Llama 3.3-70B
    FIREWORKS_LARGE  = "fireworks_large"  # Llama 3.1-405B
    # ── Mistral (free tier) ───────────────────────────────────────────────────
    MISTRAL_SMALL    = "mistral_small"
    MISTRAL_LARGE    = "mistral_large"
    # ── Groq (refresh key at console.groq.com — free) ────────────────────────
    GROQ_KIMI        = "groq_kimi"        # Kimi K2 — 262K ctx, great for code
    GROQ_LLAMA       = "groq_llama"       # Llama 3.3-70B versatile
    GROQ_LLAMA_8B    = "groq_llama_8b"    # Llama 3.1-8B instant — fastest
    # ── SambaNova (cloud.sambanova.ai — free, dedicated silicon, 60 RPM) ─────
    SAMBANOVA_LLAMA  = "sambanova_llama"  # Llama 3.3-70B
    SAMBANOVA_QWEN   = "sambanova_qwen"   # Qwen 2.5-72B — great for science/math
    SAMBANOVA_DEEPSEEK = "sambanova_deepseek"  # DeepSeek-R1-Distill 70B reasoning
    # ── OpenRouter (many :free models) ───────────────────────────────────────
    OPENROUTER_GLM   = "openrouter_glm"   # Gemma 4 MoE free
    OPENROUTER_LLAMA = "openrouter_llama" # Llama 3.3-70B free
    OPENROUTER_QWEN  = "openrouter_qwen"  # Qwen3-30B MoE free (has thinking)
    # ── DeepSeek ($0.07/MTok input — smartest per dollar) ────────────────────
    DEEPSEEK_V3      = "deepseek_v3"      # DeepSeek-V3, massive context, very smart
    DEEPSEEK_R1      = "deepseek_r1"      # DeepSeek-R1, chain-of-thought reasoning
    # ── Hyperbolic (free $10 credits — fast dedicated GPU) ───────────────────
    HYPERBOLIC_LLAMA = "hyperbolic_llama" # Llama 3.3-70B fast
    HYPERBOLIC_QWQ   = "hyperbolic_qwq"   # QwQ-32B reasoning
    # ── Chutes AI (free tier, many models) ───────────────────────────────────
    CHUTES_LLAMA     = "chutes_llama"
    CHUTES_DEEPSEEK  = "chutes_deepseek"  # DeepSeek-V3-0324
    # ── NovitaAI (fast inference, free credits) ───────────────────────────────
    NOVITA_LLAMA     = "novita_llama"
    NOVITA_QWEN      = "novita_qwen"
    # ── Gemini (save for vision / long-context) ───────────────────────────────
    GEMINI_VISION    = "gemini_pro"         # gemini-2.5-flash — vision + 1M ctx (5 RPM)
    GEMINI_FLASH     = "gemini_flash_lite"  # gemini-3.1-flash-lite — 15 RPM fallback
    GEMMA3_1B        = "gemma3_1b"
    GEMMA3_4B        = "gemma3_4b"
    GEMMA3_12B       = "gemma3_12b"
    GEMMA3_27B       = "gemma3_27b"
    OFFLINE_QWEN     = "offline_qwen"
    MLX_PHI4         = "mlx_phi4"


# Providers that use the Gemini REST API (not OpenAI-compatible)
_GEMINI_API_PROVIDERS = frozenset({
    "gemini_pro", "gemini_flash_lite",
    "gemma3_1b", "gemma3_4b", "gemma3_12b", "gemma3_27b",
})

# Gemma models do NOT support systemInstruction — must be merged into user message
_GEMMA_PROVIDERS = frozenset({
    "gemma3_1b", "gemma3_4b", "gemma3_12b", "gemma3_27b",
})


# OpenAI-compatible clients
_clients: dict[str, AsyncOpenAI] = {}

# Providers that should NOT auto-retry on 429 (we handle fallback ourselves)
_NO_RETRY_PROVIDERS = frozenset({
    "cerebras_qwen", "cerebras_large",
    "together_fast", "together_large", "together_code",
    "fireworks_fast", "fireworks_large",
    "mistral_small", "mistral_large",
    "groq_kimi", "groq_llama", "groq_llama_8b",
    "sambanova_llama", "sambanova_qwen", "sambanova_deepseek",
    "openrouter_glm", "openrouter_llama", "openrouter_qwen",
    "deepseek_v3", "deepseek_r1",
    "hyperbolic_llama", "hyperbolic_qwq",
    "chutes_llama", "chutes_deepseek",
    "novita_llama", "novita_qwen",
})

def _get_client(provider: Provider) -> AsyncOpenAI:
    key = provider.value
    if key not in _clients:
        cfg = {
            Provider.CEREBRAS_QWEN:      (CEREBRAS_API_KEY,   CEREBRAS_BASE_URL),
            Provider.CEREBRAS_LARGE:     (CEREBRAS_API_KEY,   CEREBRAS_BASE_URL),
            Provider.TOGETHER_FAST:      (TOGETHER_API_KEY,   TOGETHER_BASE_URL),
            Provider.TOGETHER_LARGE:     (TOGETHER_API_KEY,   TOGETHER_BASE_URL),
            Provider.TOGETHER_CODE:      (TOGETHER_API_KEY,   TOGETHER_BASE_URL),
            Provider.FIREWORKS_FAST:     (FIREWORKS_API_KEY,  FIREWORKS_BASE_URL),
            Provider.FIREWORKS_LARGE:    (FIREWORKS_API_KEY,  FIREWORKS_BASE_URL),
            Provider.MISTRAL_SMALL:      (MISTRAL_API_KEY,    MISTRAL_BASE_URL),
            Provider.MISTRAL_LARGE:      (MISTRAL_API_KEY,    MISTRAL_BASE_URL),
            Provider.GROQ_KIMI:          (GROQ_API_KEY,        GROQ_BASE_URL),
            Provider.GROQ_LLAMA:         (GROQ_API_KEY,        GROQ_BASE_URL),
            Provider.GROQ_LLAMA_8B:      (GROQ_API_KEY,        GROQ_BASE_URL),
            Provider.SAMBANOVA_LLAMA:    (SAMBANOVA_API_KEY,   SAMBANOVA_BASE_URL),
            Provider.SAMBANOVA_QWEN:     (SAMBANOVA_API_KEY,   SAMBANOVA_BASE_URL),
            Provider.SAMBANOVA_DEEPSEEK: (SAMBANOVA_API_KEY,   SAMBANOVA_BASE_URL),
            Provider.OPENROUTER_GLM:     (OPENROUTER_API_KEY,  OPENROUTER_BASE_URL),
            Provider.OPENROUTER_LLAMA:   (OPENROUTER_API_KEY,  OPENROUTER_BASE_URL),
            Provider.OPENROUTER_QWEN:    (OPENROUTER_API_KEY,  OPENROUTER_BASE_URL),
            Provider.DEEPSEEK_V3:        (DEEPSEEK_API_KEY,    DEEPSEEK_BASE_URL),
            Provider.DEEPSEEK_R1:        (DEEPSEEK_API_KEY,    DEEPSEEK_BASE_URL),
            Provider.HYPERBOLIC_LLAMA:   (HYPERBOLIC_API_KEY,  HYPERBOLIC_BASE_URL),
            Provider.HYPERBOLIC_QWQ:     (HYPERBOLIC_API_KEY,  HYPERBOLIC_BASE_URL),
            Provider.CHUTES_LLAMA:       (CHUTES_API_KEY,      CHUTES_BASE_URL),
            Provider.CHUTES_DEEPSEEK:    (CHUTES_API_KEY,      CHUTES_BASE_URL),
            Provider.NOVITA_LLAMA:       (NOVITA_API_KEY,      NOVITA_BASE_URL),
            Provider.NOVITA_QWEN:        (NOVITA_API_KEY,      NOVITA_BASE_URL),
            Provider.OFFLINE_QWEN:       ("ollama",            "http://localhost:11434/v1"),
            Provider.MLX_PHI4:           ("mlx-local",         MLX_BASE_URL),
        }.get(provider)
        if cfg:
            api_key, base_url = cfg
            max_retries = 0 if key in _NO_RETRY_PROVIDERS else 2
            _clients[key] = AsyncOpenAI(
                api_key=api_key or "dummy",
                base_url=base_url,
                max_retries=max_retries,
                timeout=30.0,
            )
    return _clients.get(key)


async def chat_completion(
    provider: Provider,
    messages: list[dict],
    max_tokens: int = 8192,
    temperature: float = 0.7,
    stream: bool = True,
) -> AsyncGenerator[str, None]:
    """
    Yield text chunks from an LLM provider.
    Handles both OpenAI-compatible and Gemini APIs.
    """
    if provider.value in _GEMINI_API_PROVIDERS:
        async for chunk in _gemini_chat(messages, max_tokens, temperature, provider=provider):
            yield chunk
        return

    client = _get_client(provider)
    if client is None:
        log.error("No client configured for %s", provider)
        yield "[provider unavailable]"
        return

    model = MODELS.get(provider.value, "")
    if not model:
        log.error("No model ID for %s", provider)
        yield "[model not configured]"
        return

    try:
        if stream:
            response = await client.chat.completions.create(
                model=model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                stream=True,
            )
            async for chunk in response:
                choice = chunk.choices[0]
                delta = choice.delta
                # Standard content first; fall back to reasoning_content (o-series models)
                text = delta.content or getattr(delta, "reasoning_content", None) or ""
                if text:
                    yield text
        else:
            response = await client.chat.completions.create(
                model=model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                stream=False,
            )
            msg = response.choices[0].message
            # Standard content first; fall back to reasoning_content (o-series models)
            text = msg.content or getattr(msg, "reasoning_content", None) or ""
            yield text

    except Exception as e:
        log.error("Provider %s error: %s", provider, e)
        raise


async def _gemini_chat(
    messages: list[dict],
    max_tokens: int,
    temperature: float,
    provider: "Provider | None" = None,
) -> AsyncGenerator[str, None]:
    """Gemini REST API with true SSE streaming (alt=sse)."""
    import json as _json

    if not GEMINI_API_KEY:
        raise RuntimeError("Gemini API key not set")

    model_key = provider.value if provider else "gemini_pro"
    model_id = MODELS.get(model_key) or MODELS["gemini_pro"]

    # Convert OpenAI messages → Gemini format
    contents = []
    system_text = ""
    for msg in messages:
        role = msg["role"]
        content = msg["content"]
        if role == "system":
            system_text = content
        elif role == "user":
            contents.append({"role": "user", "parts": [{"text": content}]})
        elif role == "assistant":
            contents.append({"role": "model", "parts": [{"text": content}]})

    payload = {
        "contents": contents,
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        },
    }
    if system_text:
        if model_key in _GEMMA_PROVIDERS:
            # Gemma models reject systemInstruction — prepend to first user turn instead
            if contents and contents[0]["role"] == "user":
                orig = contents[0]["parts"][0]["text"]
                contents[0]["parts"][0]["text"] = (
                    f"[System]\n{system_text}\n[/System]\n\n{orig}"
                )
            else:
                contents.insert(0, {
                    "role": "user",
                    "parts": [{"text": f"[System]\n{system_text}\n[/System]"}],
                })
        else:
            payload["systemInstruction"] = {"parts": [{"text": system_text}]}

    # alt=sse → true Server-Sent Events, each chunk arrives as it's generated
    url = (
        f"{GEMINI_BASE_URL}/models/{model_id}:streamGenerateContent"
        f"?alt=sse&key={GEMINI_API_KEY}"
    )

    timeout = aiohttp.ClientTimeout(total=180, connect=10)
    async with _GEMINI_SEMAPHORE:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=payload, timeout=timeout) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    log.error("Gemini error %s: %s", resp.status, body[:300])
                    raise RuntimeError(f"Gemini error {resp.status}: {body[:300]}")

                # Parse SSE stream: each line is "data: {JSON}" or blank
                line_buf = ""
                async for raw in resp.content.iter_any():
                    line_buf += raw.decode("utf-8", errors="replace")
                    while "\n" in line_buf:
                        line, line_buf = line_buf.split("\n", 1)
                        line = line.rstrip("\r")
                        if not line.startswith("data: "):
                            continue
                        payload_str = line[6:]
                        if payload_str.strip() in ("[DONE]", ""):
                            continue
                        try:
                            item = _json.loads(payload_str)
                            for candidate in item.get("candidates", []):
                                for part in candidate.get("content", {}).get("parts", []):
                                    text = part.get("text", "")
                                    if not text:
                                        continue
                                    if part.get("thought"):
                                        # Yield with \x01 prefix: keeps stream alive,
                                        # caller strips before display
                                        yield "\x01" + text
                                    else:
                                        yield text
                        except Exception as e:
                            log.debug("Gemini SSE parse: %s — line: %s", e, line[:100])


async def get_embedding(text: str, model_name: str) -> list[float]:
    """
    Get embedding via sentence-transformers (local).
    model_name is the HuggingFace model ID.
    """
    # Embeddings are computed locally — see retrieval/dense.py
    raise NotImplementedError("Use retrieval.dense.EmbeddingModel directly")
