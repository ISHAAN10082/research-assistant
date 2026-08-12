"""
LLM Integration Layer - API-First for 24GB MacBook Air
All inference via APIs, no local models

SOTA Providers (March 2026):
- Groq Kimi K2: 30 RPM free, best code model (SWE-bench verified)
- Cerebras: 2200+ tok/s, free tier
- SambaNova: 750K tokens/day free, Llama 3.3-70B
- Gemini: Gemma 3 27B, 14.4K RPD (same key, 4 models)

Key insights from research:
- Kimi K2 Thinking outperforms Kimi K2.5 (43.8% vs 37.9%)
- Qwen3-Coder-Next: 3B params, top 2 by pass@5
- MiniMax M2.5: $0.09/problem (excellent value)
- Gemini 3 Flash Preview: 76.2%, outperforms Pro on SWE-bench
"""
import os
import json
import time
import asyncio
from typing import AsyncIterator, Optional
from dataclasses import dataclass

# ═══════════════════════════════════════════════════════════════════
# PROVIDER CONFIGS
# ═══════════════════════════════════════════════════════════════════

PROVIDERS = {
    "groq_kimi": {
        "name": "Groq Kimi K2",
        "model": "moonshotai/kimi-k2-instruct",
        "api_key": os.getenv("GROQ_API_KEY", ""),
        "base_url": "https://api.groq.com/openai/v1",
        "strength": ["code", "reasoning", "debugging"],
        "rpm": 30,
        "tpm": 30_000,
        "daily_budget": 500_000,
        "context_window": 262_144,
        "supports_streaming": True,
        "supports_function_calling": True,
    },
    "groq_llama": {
        "name": "Groq Llama 3.3-70B",
        "model": "llama-3.3-70b-versatile",
        "api_key": os.getenv("GROQ_API_KEY", ""),
        "base_url": "https://api.groq.com/openai/v1",
        "strength": ["general", "reasoning"],
        "rpm": 30,
        "tpm": 30_000,
        "daily_budget": 500_000,
        "context_window": 128_000,
        "supports_streaming": True,
        "supports_function_calling": True,
    },
    "cerebras_qwen": {
        "name": "Cerebras Qwen 3.1-8B",
        "model": "llama3.1-8b",
        "api_key": os.getenv("CEREBRAS_API_KEY", ""),
        "base_url": "https://api.cerebras.ai/v1",
        "strength": ["fast_inference", "simple_tasks"],
        "rpm": 30,
        "tpm": 60_000,
        "daily_budget": 1_000_000,
        "context_window": 8_192,
        "supports_streaming": True,
        "supports_function_calling": True,
    },
    "sambanova": {
        "name": "SambaNova Llama 3.3-70B",
        "model": "Meta-Llama-3.3-70B-Instruct",
        "api_key": os.getenv("SAMBANOVA_API_KEY", ""),
        "base_url": "https://api.sambanova.ai/v1",
        "strength": ["large_context", "complex_reasoning", "science"],
        "rpm": 30,
        "tpm": 40_000,
        "daily_budget": 750_000,
        "context_window": 131_072,
        "supports_streaming": True,
        "supports_function_calling": True,
    },
    "gemma3_27b": {
        "name": "Gemma 3 27B (Gemini API)",
        "model": "gemma-3-27b-it",
        "api_key": os.getenv("GEMINI_API_KEY", ""),
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "api_type": "gemini",
        "strength": ["reasoning", "analysis", "science"],
        "rpm": 30,
        "tpm": 15_000,
        "daily_budget": 999_999,
        "context_window": 131_072,
        "supports_streaming": True,
        "supports_function_calling": False,
    },
    "gemma3_12b": {
        "name": "Gemma 3 12B (Gemini API)",
        "model": "gemma-3-12b-it",
        "api_key": os.getenv("GEMINI_API_KEY", ""),
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "api_type": "gemini",
        "strength": ["fast_reasoning", "general"],
        "rpm": 30,
        "tpm": 15_000,
        "daily_budget": 999_999,
        "context_window": 131_072,
        "supports_streaming": True,
        "supports_function_calling": False,
    },
    "gemma3_4b": {
        "name": "Gemma 3 4B (Gemini API)",
        "model": "gemma-3-4b-it",
        "api_key": os.getenv("GEMINI_API_KEY", ""),
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "api_type": "gemini",
        "strength": ["reflex", "fast_response"],
        "rpm": 30,
        "tpm": 15_000,
        "daily_budget": 999_999,
        "context_window": 131_072,
        "supports_streaming": True,
        "supports_function_calling": False,
    },
}

# ═══════════════════════════════════════════════════════════════════
# RATE LIMITING
# ═══════════════════════════════════════════════════════════════════

@dataclass
class RateLimitState:
    requests_this_minute: int = 0
    tokens_this_minute: int = 0
    daily_used: int = 0
    last_minute_reset: float = 0
    consecutive_failures: int = 0
    is_healthy: bool = True

class RateLimiter:
    """Token bucket + circuit breaker rate limiting."""

    def __init__(self):
        self.states = {p: RateLimitState() for p in PROVIDERS}

    def check(self, provider: str, estimated_tokens: int = 1000) -> tuple[bool, str]:
        """Check if request is allowed. Returns (allowed, reason)."""
        state = self.states.get(provider)
        if not state:
            return True, "unknown provider"

        config = PROVIDERS[provider]
        now = time.time()

        # Reset per-minute counters
        if now - state.last_minute_reset > 60:
            state.requests_this_minute = 0
            state.tokens_this_minute = 0
            state.last_minute_reset = now

        # Check circuit breaker
        if not state.is_healthy:
            if now - state.last_minute_reset < 300:  # 5 min cooldown
                return False, f"circuit_open"

        # Check RPM
        if state.requests_this_minute >= config.get("rpm", 30):
            return False, f"rpm_limit"

        # Check TPM
        if state.tokens_this_minute + estimated_tokens > config.get("tpm", 15000):
            return False, f"tpm_limit"

        # Check daily budget
        if state.daily_used >= config.get("daily_budget", 500000):
            return False, f"daily_budget_exceeded"

        return True, "allowed"

    def record(self, provider: str, tokens_used: int, success: bool = True):
        """Record a request."""
        state = self.states[provider]
        state.requests_this_minute += 1
        state.tokens_this_minute += tokens_used
        state.daily_used += tokens_used

        if not success:
            state.consecutive_failures += 1
            if state.consecutive_failures >= 3:
                state.is_healthy = False
        else:
            state.consecutive_failures = 0

    def get_fallback(self, provider: str) -> str:
        """Get fallback provider chain."""
        chains = {
            "groq_kimi": ["sambanova", "gemma3_27b", "cerebras_qwen"],
            "sambanova": ["groq_kimi", "gemma3_27b"],
            "gemma3_27b": ["sambanova", "groq_llama"],
            "cerebras_qwen": ["groq_kimi", "sambanova"],
        }
        return chains.get(provider, ["groq_kimi"])[0]

rate_limiter = RateLimiter()

# ═══════════════════════════════════════════════════════════════════
# LLM CLIENTS
# ═══════════════════════════════════════════════════════════════════

async def chat_completion(
    provider: str,
    messages: list[dict],
    tools: Optional[list] = None,
    temperature: float = 0.3,
    max_tokens: int = 8192,
    stream: bool = True
) -> AsyncIterator[dict]:
    """
    Unified chat completion interface for all providers.
    Yields chunks for streaming responses.
    """
    config = PROVIDERS.get(provider, PROVIDERS["groq_kimi"])

    # Check rate limits
    allowed, reason = rate_limiter.check(provider, estimated_tokens=max_tokens)
    if not allowed:
        fallback = rate_limiter.get_fallback(provider)
        async for chunk in chat_completion(fallback, messages, tools, temperature, max_tokens, stream):
            yield chunk
        return

    # Route to appropriate client
    if config.get("api_type") == "gemini":
        async for chunk in _gemini_completion(config, messages, tools, temperature, max_tokens, stream):
            yield chunk
    else:
        async for chunk in _openai_completion(config, messages, tools, temperature, max_tokens, stream):
            yield chunk

async def _openai_completion(
    config: dict,
    messages: list[dict],
    tools: Optional[list],
    temperature: float,
    max_tokens: int,
    stream: bool
) -> AsyncIterator[dict]:
    """OpenAI-compatible API completion (Groq, Cerebras, SambaNova)."""
    import httpx

    headers = {
        "Authorization": f"Bearer {config['api_key']}",
        "Content-Type": "application/json"
    }

    payload = {
        "model": config["model"],
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": stream
    }

    if tools:
        payload["tools"] = tools

    async with httpx.AsyncClient(timeout=60.0) as client:
        try:
            async with client.stream("POST", f"{config['base_url']}/chat/completions", headers=headers, json=payload) as resp:
                async for line in resp.aiter_lines():
                    if line.startswith("data: "):
                        if line == "data: [DONE]":
                            break
                        data = json.loads(line[6:])
                        delta = data.get("choices", [{}])[0].get("delta", {})

                        if delta.get("content"):
                            yield {"content": delta["content"]}

                        if delta.get("tool_calls"):
                            yield {"tool_calls": delta["tool_calls"]}

                        if data.get("usage"):
                            rate_limiter.record(
                                _get_provider_from_config(config),
                                data["usage"].get("total_tokens", 0),
                                True
                            )
        except Exception as e:
            rate_limiter.record(_get_provider_from_config(config), 0, False)
            raise

async def _gemini_completion(
    config: dict,
    messages: list[dict],
    tools: Optional[list],
    temperature: float,
    max_tokens: int,
    stream: bool
) -> AsyncIterator[dict]:
    """Google Gemini API completion."""
    import httpx

    # Convert messages to Gemini format
    contents = []
    for msg in messages:
        if msg["role"] == "system":
            continue  # Gemini handles system differently
        parts = [{"text": msg["content"]}]
        role = "user" if msg["role"] == "user" else "model"
        contents.append({"role": role, "parts": parts})

    payload = {
        "contents": contents,
        "generation_config": {
            "temperature": temperature,
            "max_output_tokens": max_tokens,
        }
    }

    if tools:
        # Convert OpenAI tools to Gemini function declarations
        payload["tools"] = [{"function_declarations": _convert_tools(tools)}]

    api_url = f"{config['base_url']}/models/{config['model']}:generateContent?key={config['api_key']}"

    async with httpx.AsyncClient(timeout=60.0) as client:
        try:
            async with client.stream("POST", api_url, json=payload) as resp:
                async for line in resp.aiter_lines():
                    if line:
                        data = json.loads(line)
                        candidate = data.get("candidates", [{}])[0]
                        content = candidate.get("content", {})
                        parts = content.get("parts", [])

                        for part in parts:
                            if part.get("text"):
                                yield {"content": part["text"]}
                            if part.get("function_call"):
                                yield {"tool_calls": [_gemini_to_openai_tool(part["function_call"])]}
        except Exception as e:
            raise

def _convert_tools(tools: list) -> list:
    """Convert OpenAI tools to Gemini format."""
    declarations = []
    for tool in tools:
        func = tool.get("function", {})
        declarations.append({
            "name": func.get("name"),
            "description": func.get("description"),
            "parameters": func.get("parameters", {})
        })
    return declarations

def _gemini_to_openai_tool(func_call: dict) -> dict:
    """Convert Gemini function call to OpenAI format."""
    return {
        "id": f"call_{int(time.time()*1000)}",
        "type": "function",
        "function": {
            "name": func_call.get("name"),
            "arguments": json.dumps(func_call.get("args", {}))
        }
    }

def _get_provider_from_config(config: dict) -> str:
    """Get provider name from config."""
    for name, c in PROVIDERS.items():
        if c.get("model") == config.get("model"):
            return name


# ═══════════════════════════════════════════════════════════════════
# STRUCTURED OUTPUT (Instructor integration — lazy-loaded)
# ═══════════════════════════════════════════════════════════════════

_instructor_client = None

def get_instructor_client(provider: str = "groq_kimi"):
    """
    Get an Instructor-patched OpenAI client for structured output.
    Lazy-loaded — Instructor is ~2MB, only imported when needed.

    Usage:
        client = get_instructor_client("groq_kimi")
        result = client.chat.completions.create(
            model="moonshotai/kimi-k2-instruct",
            response_model=MyPydanticModel,
            messages=[...],
        )
    """
    global _instructor_client

    config = PROVIDERS.get(provider, PROVIDERS["groq_kimi"])

    try:
        import instructor
        from openai import OpenAI

        base_client = OpenAI(
            api_key=config["api_key"],
            base_url=config["base_url"],
        )
        _instructor_client = instructor.from_openai(base_client)
        return _instructor_client
    except ImportError:
        return None
    return "unknown"

# ═══════════════════════════════════════════════════════════════════
# NON-STREAMING COMPLETION
# ═══════════════════════════════════════════════════════════════════

async def complete(
    provider: str,
    messages: list[dict],
    tools: Optional[list] = None,
    temperature: float = 0.3,
    max_tokens: int = 8192
) -> str:
    """Non-streaming completion, returns full response."""
    response = ""
    async for chunk in chat_completion(provider, messages, tools, temperature, max_tokens, stream=True):
        if chunk.get("content"):
            response += chunk["content"]
    return response