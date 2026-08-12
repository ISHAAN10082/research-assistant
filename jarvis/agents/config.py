"""
Configuration for Jarvis Code Agent
All free API keys loaded from ~/.jarvis/.env
"""
import os
from pathlib import Path
from dotenv import load_dotenv

_env_path = Path.home() / ".jarvis" / ".env"
load_dotenv(_env_path)

JARVIS_DIR = Path.home() / ".jarvis"
AGENT_DIR = JARVIS_DIR / "code_agent"

WORKSPACE_DIR = AGENT_DIR / "workspace"
SESSIONS_DIR = AGENT_DIR / "sessions"
MEMORY_DIR = AGENT_DIR / "memory"

for _d in [AGENT_DIR, WORKSPACE_DIR, SESSIONS_DIR, MEMORY_DIR]:
    _d.mkdir(parents=True, exist_ok=True)

# ═══════════════════════════════════════════════════════════════
# API KEYS - All free tiers
# ═══════════════════════════════════════════════════════════════

# Core LLM Providers
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
CEREBRAS_API_KEY = os.getenv("CEREBRAS_API_KEY", "")
SAMBANOVA_API_KEY = os.getenv("SAMBANOVA_API_KEY", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

# Search & Data Sources
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")
EXA_API_KEY = os.getenv("EXA_API_KEY", "")

# Academic Sources (free)
UNPAYWALL_EMAIL = os.getenv("UNPAYWALL_EMAIL", "jarvis@local.dev")

# GitHub (for code search)
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")

# ═══════════════════════════════════════════════════════════════
# PROVIDER CONFIGS - Sorted by: quality for code + token efficiency
# ═══════════════════════════════════════════════════════════════

PROVIDERS = {
    # PRIMARY: Code generation (Kimi K2 is exceptional for code)
    "groq_kimi": {
        "name": "Groq Kimi K2",
        "model": "moonshotai/kimi-k2-instruct",
        "api_key": GROQ_API_KEY,
        "base_url": "https://api.groq.com/openai/v1",
        "strength": ["code", "reasoning", "debugging"],
        "rpm": 30,
        "tpm": 30_000,
        "daily_budget": 500_000,
        "context_window": 262_144,
        "supports_streaming": True,
        "supports_function_calling": True,
    },

    # FAST FALLBACK: Cerebras (fastest inference, free)
    "cerebras_qwen": {
        "name": "Cerebras Qwen 3.1-8B",
        "model": "llama3.1-8b",
        "api_key": CEREBRAS_API_KEY,
        "base_url": "https://api.cerebras.ai/v1",
        "strength": ["fast_inference", "simple_tasks"],
        "rpm": 30,
        "tpm": 60_000,
        "daily_budget": 1_000_000,
        "context_window": 8_192,
        "supports_streaming": True,
        "supports_function_calling": True,
    },

    # QUALITY FALLBACK: SambaNova (70B, free, no card)
    "sambanova": {
        "name": "SambaNova Llama 3.3-70B",
        "model": "Meta-Llama-3.3-70B-Instruct",
        "api_key": SAMBANOVA_API_KEY,
        "base_url": "https://api.sambanova.ai/v1",
        "strength": ["large_context", "complex_reasoning", "science"],
        "rpm": 30,
        "tpm": 40_000,
        "daily_budget": 750_000,
        "context_window": 131_072,
        "supports_streaming": True,
        "supports_function_calling": True,
    },

    # GEMMA STACK: 4 models, same API key, 14.4K RPD each
    "gemma3_27b": {
        "name": "Gemma 3 27B (Gemini API)",
        "model": "gemma-3-27b-it",
        "api_key": GEMINI_API_KEY,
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
        "api_key": GEMINI_API_KEY,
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
        "api_key": GEMINI_API_KEY,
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

    "gemma3_1b": {
        "name": "Gemma 3 1B (Gemini API)",
        "model": "gemma-3-1b-it",
        "api_key": GEMINI_API_KEY,
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "api_type": "gemini",
        "strength": ["ultra_fast", "simple_tasks"],
        "rpm": 30,
        "tpm": 15_000,
        "daily_budget": 999_999,
        "context_window": 32_768,
        "supports_streaming": True,
        "supports_function_calling": False,
    },
}

# Routing rules for different task types
TASK_ROUTING = {
    "code_generation": ["groq_kimi", "sambanova", "gemma3_27b"],
    "code_review": ["groq_kimi", "gemma3_27b", "sambanova"],
    "debugging": ["groq_kimi", "cerebras_qwen"],
    "refactoring": ["groq_kimi", "gemma3_27b"],
    "explanation": ["gemma3_12b", "groq_kimi"],
    "simple": ["cerebras_qwen", "gemma3_4b"],
    "complex_reasoning": ["sambanova", "gemma3_27b", "groq_kimi"],
}

# ═══════════════════════════════════════════════════════════════
# SEARCH PROVIDERS - Free tiers
# ═══════════════════════════════════════════════════════════════

SEARCH_PROVIDERS = {
    "tavily": {
        "name": "Tavily AI Search",
        "api_key": TAVILY_API_KEY,
        "endpoint": "https://api.tavily.com/search",
        "free_tier": 1000,  # searches per month
        "strengths": ["real_time", "web_search", "news"],
    },
    "exa": {
        "name": "Exa Neural Search",
        "api_key": EXA_API_KEY,
        "endpoint": "https://api.exa.ai/search",
        "free_tier": 1000,  # searches per month
        "strengths": ["neural_search", "code_search", "scholarly"],
    },
    "openalex": {
        "name": "OpenAlex",
        "api_key": None,  # No key required
        "endpoint": "https://api.openalex.org",
        "free_tier": "unlimited",
        "strengths": ["academic_papers", "citations", "concepts"],
    },
    "semantic_scholar": {
        "name": "Semantic Scholar",
        "api_key": None,  # No key required
        "endpoint": "https://api.semanticscholar.org/graph/v1",
        "free_tier": "unlimited",
        "strengths": ["academic_search", "paper_recommendations"],
    },
    "github": {
        "name": "GitHub API",
        "api_key": GITHUB_TOKEN,
        "endpoint": "https://api.github.com",
        "free_tier": "5000/hr",
        "strengths": ["code_search", "repos", "issues", "PRs"],
    },
}

# ═══════════════════════════════════════════════════════════════
# TOOL CONFIGURATION
# ═══════════════════════════════════════════════════════════════

TOOL_CONFIG = {
    "filesystem": {
        "enabled": True,
        "workspace_root": str(WORKSPACE_DIR),
        "allowed_paths": [str(WORKSPACE_DIR), str(Path.home() / "Documents")],
        "denied_paths": ["/System", "/Applications", str(Path.home() / ".ssh")],
    },
    "shell": {
        "enabled": True,
        "timeout_seconds": 30,
        "max_output_bytes": 100_000,
        "allowed_commands": ["git", "npm", "pip", "python3", "node", "cargo", "make"],
        "denied_patterns": ["rm -rf /", "dd if=", ":(){:|:&};:", "mkfs"],
    },
    "python": {
        "enabled": True,
        "timeout_seconds": 60,
        "max_output_bytes": 500_000,
        "sandboxed": True,
    },
}

# ═══════════════════════════════════════════════════════════════
# AGENT CONFIGURATION
# ═══════════════════════════════════════════════════════════════

AGENT_CONFIG = {
    "max_iterations": 50,
    "max_tokens_per_response": 8192,
    "temperature": 0.3,  # Lower for code, higher for creativity
    "thinking_budget": None,  # None = model default, 0 = no thinking, -1 = full thinking

    # Context management
    "context_window": 128_000,
    "max_context_injection": 60_000,
    "chunk_overlap_tokens": 500,

    # Batching for heavy projects
    "batch_size": 5,  # Files per batch
    "parallel_agents": 3,  # Max parallel sub-agents

    # Memory
    "memory_enabled": True,
    "memory_decay_days": 14,
    "max_memory_items": 1000,

    # Streaming
    "stream_chunk_size": 20,  # chars per chunk
    "emit_think_steps": True,
}

# ═══════════════════════════════════════════════════════════════
# PROJECT MANAGEMENT
# ═══════════════════════════════════════════════════════════════

PROJECT_DEFAULTS = {
    "language": "python",
    "framework": None,
    "test_framework": "pytest",
    "linter": "ruff",
    "type_checker": "pyright",
    "build_system": "pip",
}