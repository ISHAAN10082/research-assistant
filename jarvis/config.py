"""
Jarvis configuration — all settings in one place.
API keys loaded from ~/.jarvis/.env or environment variables.
"""
import os
from pathlib import Path
from dotenv import load_dotenv

# Load from ~/.jarvis/.env
_env_path = Path.home() / ".jarvis" / ".env"
load_dotenv(_env_path)

# ─── Paths ────────────────────────────────────────────────────────────────────
JARVIS_DIR = Path.home() / ".jarvis"
CHROMA_DIR = JARVIS_DIR / "chroma"
LOGS_DIR   = JARVIS_DIR / "logs"
METRICS_DB = JARVIS_DIR / "metrics.db"
PROC_MEM   = JARVIS_DIR / "procedural_memory.yaml"
BM25_INDEX = JARVIS_DIR / "bm25_index.pkl"

for _d in [JARVIS_DIR, CHROMA_DIR, LOGS_DIR]:
    _d.mkdir(parents=True, exist_ok=True)

# ─── Obsidian ──────────────────────────────────────────────────────────────────
OBSIDIAN_VAULT = Path(os.getenv("OBSIDIAN_VAULT", str(Path.home() / "Documents/Obsidian")))
OBSIDIAN_INBOX = OBSIDIAN_VAULT / "Jarvis" / "Inbox"
OBSIDIAN_DAILY = OBSIDIAN_VAULT / "Jarvis" / "Daily"
OBSIDIAN_SCANS = OBSIDIAN_VAULT / "Jarvis" / "Scans"

# ─── API Keys ─────────────────────────────────────────────────────────────────
CEREBRAS_API_KEY   = os.getenv("CEREBRAS_API_KEY", "")
GROQ_API_KEY       = os.getenv("GROQ_API_KEY", "")
SAMBANOVA_API_KEY  = os.getenv("SAMBANOVA_API_KEY", "")   # cloud.sambanova.ai — free, fast silicon
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")  # openrouter.ai — many free models
GEMINI_API_KEY     = os.getenv("GEMINI_API_KEY", "")
TOGETHER_API_KEY   = os.getenv("TOGETHER_API_KEY", "")    # api.together.xyz — $25 free credit
FIREWORKS_API_KEY  = os.getenv("FIREWORKS_API_KEY", "")   # api.fireworks.ai — fast inference
MISTRAL_API_KEY    = os.getenv("MISTRAL_API_KEY", "")     # api.mistral.ai — free tier
DEEPSEEK_API_KEY   = os.getenv("DEEPSEEK_API_KEY", "")    # api.deepseek.com — $0.07/MTok, DeepSeek-V3/R1
HYPERBOLIC_API_KEY = os.getenv("HYPERBOLIC_API_KEY", "")  # api.hyperbolic.xyz — free $10 credits, fast
CHUTES_API_KEY     = os.getenv("CHUTES_API_KEY", "")      # llm.chutes.ai — free tier, many models
NOVITA_API_KEY     = os.getenv("NOVITA_API_KEY", "")      # api.novita.ai — fast, free credits
TAVILY_API_KEY     = os.getenv("TAVILY_API_KEY", "")      # app.tavily.com — 1K searches/month free
DEEPGRAM_API_KEY   = os.getenv("DEEPGRAM_API_KEY", "")    # deepgram.com — 45K min/month free
EXA_API_KEY        = os.getenv("EXA_API_KEY", "")
UNPAYWALL_EMAIL    = os.getenv("UNPAYWALL_EMAIL", "jarvis@local.dev")

# ─── Extended source API keys (all optional — sources degrade gracefully) ─────
CORE_API_KEY     = os.getenv("CORE_API_KEY", "")       # core.ac.uk — 291M OA papers
IEEE_API_KEY     = os.getenv("IEEE_API_KEY", "")        # ieee.org
SCITE_API_KEY    = os.getenv("SCITE_API_KEY", "")       # scite.ai — citation context
NASA_ADS_KEY     = os.getenv("NASA_ADS_KEY", "")        # ui.adsabs.harvard.edu
WOLFRAM_APP_ID   = os.getenv("WOLFRAM_APP_ID", "")      # wolframalpha.com — 2K/month free
FRED_API_KEY     = os.getenv("FRED_API_KEY", "")        # fred.stlouisfed.org — macro data
NEWSAPI_KEY      = os.getenv("NEWSAPI_KEY", "")         # newsapi.org — 100/day free
BIOONTOLOGY_KEY  = os.getenv("BIOONTOLOGY_KEY", "")     # bioportal.bioontology.org
LIBRARIES_IO_KEY = os.getenv("LIBRARIES_IO_KEY", "")    # libraries.io — dep graphs
GITHUB_TOKEN     = os.getenv("GITHUB_TOKEN", "")        # github.com — 5K→15K req/hr
DISGENET_KEY     = os.getenv("DISGENET_KEY", "")        # disgenet.com — gene-disease
ALPHA_VANTAGE_API_KEY = os.getenv("ALPHA_VANTAGE_API_KEY", "")  # alphavantage.co — finance data

# ─── LLM Provider endpoints ───────────────────────────────────────────────────
CEREBRAS_BASE_URL   = "https://api.cerebras.ai/v1"
GROQ_BASE_URL       = "https://api.groq.com/openai/v1"
SAMBANOVA_BASE_URL  = "https://api.sambanova.ai/v1"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
GEMINI_BASE_URL     = "https://generativelanguage.googleapis.com/v1beta"
TOGETHER_BASE_URL   = "https://api.together.xyz/v1"
FIREWORKS_BASE_URL  = "https://api.fireworks.ai/inference/v1"
MISTRAL_BASE_URL    = "https://api.mistral.ai/v1"
DEEPSEEK_BASE_URL   = "https://api.deepseek.com/v1"
HYPERBOLIC_BASE_URL = "https://api.hyperbolic.xyz/v1"
CHUTES_BASE_URL     = "https://llm.chutes.ai/v1"
NOVITA_BASE_URL     = "https://api.novita.ai/v3/openai"

# ─── Model IDs ────────────────────────────────────────────────────────────────
MODELS = {
    # ── Cerebras — ~2000 tok/s, fastest inference available ─────────────────
    "cerebras_qwen":      "zai-glm-4.7",     # GLM-4.7 — fast, available
    "cerebras_large":     "gpt-oss-120b",    # 120B — highest quality on Cerebras
    # ── Together AI — fast OSS inference, $25 free credit ───────────────────
    "together_fast":      "meta-llama/Llama-3.3-70B-Instruct-Turbo",  # 800 tok/s
    "together_large":     "meta-llama/Llama-4-Maverick-17B-128E-Instruct-FP8",  # Llama 4
    "together_code":      "Qwen/Qwen2.5-Coder-32B-Instruct",
    # ── Fireworks AI — ultra-fast inference ──────────────────────────────────
    "fireworks_fast":     "accounts/fireworks/models/llama-v3p3-70b-instruct",
    "fireworks_large":    "accounts/fireworks/models/llama-v3p1-405b-instruct",
    # ── Mistral — fast, free tier available ──────────────────────────────────
    "mistral_small":      "mistral-small-latest",   # free tier
    "mistral_large":      "mistral-large-latest",
    # ── Groq (API key required — KEY EXPIRED, update GROQ_API_KEY) ──────────
    "groq_kimi":          "moonshotai/kimi-k2-instruct",
    "groq_llama":         "llama-3.3-70b-versatile",
    "groq_whisper":       "whisper-large-v3-turbo",
    "groq_llama_8b":      "llama-3.1-8b-instant",
    # ── SambaNova (cloud.sambanova.ai — free, dedicated silicon) ────────────
    "sambanova_llama":    "Meta-Llama-3.3-70B-Instruct",
    "sambanova_qwen":     "Qwen2.5-72B-Instruct",            # 72B, fast on SambaNova
    "sambanova_deepseek": "DeepSeek-R1-Distill-Llama-70B",   # R1 distill, reasoning
    # ── OpenRouter (free models — :free suffix) ──────────────────────────────
    "openrouter_glm":     "google/gemma-4-26b-a4b-it:free",  # Gemma 4 MoE, free
    "openrouter_llama":   "meta-llama/llama-3.3-70b-instruct:free",  # Llama 3.3 70B, free
    "openrouter_qwen":    "qwen/qwen3-30b-a3b:free",         # Qwen3 MoE, free, thinking
    # ── DeepSeek (api.deepseek.com — $0.07/MTok input, reasoning models) ────
    "deepseek_v3":        "deepseek-chat",                   # DeepSeek-V3, cheap + smart
    "deepseek_r1":        "deepseek-reasoner",               # DeepSeek-R1, chain-of-thought
    # ── Hyperbolic (api.hyperbolic.xyz — free $10 credits, fast) ────────────
    "hyperbolic_llama":   "meta-llama/Llama-3.3-70B-Instruct",
    "hyperbolic_qwq":     "Qwen/QwQ-32B",                    # QwQ reasoning model
    # ── Chutes AI (llm.chutes.ai — free tier, diverse models) ───────────────
    "chutes_llama":       "meta-llama/Llama-3.3-70B-Instruct",
    "chutes_deepseek":    "deepseek-ai/DeepSeek-V3-0324",
    # ── NovitaAI (api.novita.ai — fast, free credits) ────────────────────────
    "novita_llama":       "meta-llama/llama-3.3-70b-instruct",
    "novita_qwen":        "qwen/qwen2.5-72b-instruct",
    # ── Gemini (GEMINI_API_KEY, generativelanguage.googleapis.com) ──────────
    "gemini_pro":         "gemini-2.5-flash",        # 5 RPM, 20 RPD — use sparingly
    "gemini_flash_lite":  "gemini-3.1-flash-lite",   # 15 RPM — primary workhorse
    # ── Gemma 4 via Gemini API (same key) ───────────────────────────────────
    # Gemma 3's four-tier lineup (1b/4b/12b/27b, genuinely different sizes)
    # was retired June 2025. Gemma 4 ships only two real sizes upstream, so
    # gemma3_1b/4b/12b below are INTENTIONALLY the same model, not a bug —
    # there is no upstream model to give them distinct speed/quality. They
    # exist as call-site-compatible aliases for the dozens of places across
    # agents/, council/, etc. that pick between them expecting a 4-way speed
    # dial; that dial is currently a 2-way one (this tier vs. gemma3_27b).
    # If you're calling one of these three expecting it to be faster or
    # cheaper than the others, it isn't — they're the same request.
    "gemma3_1b":          "gemma-4-26b-a4b-it",   # MoE, ~4B active params, very fast, 30 RPM
    "gemma3_4b":          "gemma-4-26b-a4b-it",   # identical to gemma3_1b — see note above
    "gemma3_12b":         "gemma-4-26b-a4b-it",   # identical to gemma3_1b — see note above
    "gemma3_27b":         "gemma-4-31b-it",        # dense 31B, best quality, 30 RPM — the only real second tier
    # ── Offline ─────────────────────────────────────────────────────────────
    "offline_qwen":       "qwen2.5:1.5b",
}

# ─── Rate limits (tokens/minute, requests/minute) ─────────────────────────────
RATE_LIMITS = {
    # ── Fastest providers — should be hit first ──────────────────────────────
    "cerebras_qwen":    {"tpm": 60_000,  "rpm": 30},   # ~2000 tok/s
    "cerebras_large":   {"tpm": 60_000,  "rpm": 30},   # 120B
    "together_fast":    {"tpm": 200_000, "rpm": 60},   # Llama 3.3 70B turbo
    "together_large":   {"tpm": 200_000, "rpm": 60},   # Llama 4 Maverick
    "together_code":    {"tpm": 200_000, "rpm": 60},   # Qwen Coder
    "fireworks_fast":   {"tpm": 200_000, "rpm": 60},   # fast OSS
    "fireworks_large":  {"tpm": 100_000, "rpm": 30},   # 405B
    "mistral_small":    {"tpm": 200_000, "rpm": 60},   # free tier
    "mistral_large":    {"tpm": 100_000, "rpm": 30},
    # ── Groq (needs fresh key) ────────────────────────────────────────────────
    "groq_kimi":        {"tpm": 30_000,  "rpm": 30},
    "groq_llama":       {"tpm": 30_000,  "rpm": 30},
    "groq_llama_8b":    {"tpm": 30_000,  "rpm": 30},
    # ── SambaNova (cloud.sambanova.ai — 60 RPM free) ─────────────────────────
    "sambanova_llama":  {"tpm": 100_000, "rpm": 60},
    "sambanova_qwen":   {"tpm": 100_000, "rpm": 60},
    "sambanova_deepseek":{"tpm": 60_000, "rpm": 30},
    # ── OpenRouter (free models: variable, ~60 RPM) ───────────────────────────
    "openrouter_glm":   {"tpm": 40_000,  "rpm": 50},
    "openrouter_llama": {"tpm": 40_000,  "rpm": 20},   # free tier stricter
    "openrouter_qwen":  {"tpm": 40_000,  "rpm": 20},
    # ── DeepSeek (paid but cheap — no strict RPM) ─────────────────────────────
    "deepseek_v3":      {"tpm": 500_000, "rpm": 200},
    "deepseek_r1":      {"tpm": 500_000, "rpm": 60},
    # ── Hyperbolic (fast, generous limits) ────────────────────────────────────
    "hyperbolic_llama": {"tpm": 200_000, "rpm": 60},
    "hyperbolic_qwq":   {"tpm": 100_000, "rpm": 30},
    # ── Chutes AI ─────────────────────────────────────────────────────────────
    "chutes_llama":     {"tpm": 100_000, "rpm": 30},
    "chutes_deepseek":  {"tpm": 100_000, "rpm": 30},
    # ── NovitaAI ──────────────────────────────────────────────────────────────
    "novita_llama":     {"tpm": 200_000, "rpm": 60},
    "novita_qwen":      {"tpm": 200_000, "rpm": 60},
    # ── Gemini ───────────────────────────────────────────────────────────────
    "gemini_pro":        {"tpm": 250_000, "rpm": 5},    # 2.5-flash: 5 RPM (save for vision)
    "gemini_flash_lite": {"tpm": 250_000, "rpm": 15},  # 3.1-flash-lite: 15 RPM
    "gemma3_1b":         {"tpm": 100_000, "rpm": 30},
    "gemma3_4b":         {"tpm": 100_000, "rpm": 30},
    "gemma3_12b":        {"tpm": 100_000, "rpm": 30},
    "gemma3_27b":        {"tpm": 100_000, "rpm": 30},
    "offline_qwen":      {"tpm": 999_999, "rpm": 999},
}

DAILY_TOKEN_BUDGETS = {
    "cerebras_qwen":    1_000_000,
    "cerebras_large":   1_000_000,
    "together_fast":    5_000_000,
    "together_large":   5_000_000,
    "together_code":    5_000_000,
    "fireworks_fast":   5_000_000,
    "fireworks_large":  2_000_000,
    "mistral_small":    5_000_000,
    "mistral_large":    2_000_000,
    "groq_kimi":        500_000,
    "groq_llama":       500_000,
    "groq_llama_8b":    500_000,
    "sambanova_llama":  2_000_000,
    "sambanova_qwen":   2_000_000,
    "sambanova_deepseek": 1_000_000,
    "openrouter_glm":   500_000,
    "openrouter_llama": 500_000,
    "openrouter_qwen":  500_000,
    "deepseek_v3":      10_000_000,  # cheap per-token, not per-day
    "deepseek_r1":      5_000_000,
    "hyperbolic_llama": 2_000_000,
    "hyperbolic_qwq":   1_000_000,
    "chutes_llama":     2_000_000,
    "chutes_deepseek":  2_000_000,
    "novita_llama":     2_000_000,
    "novita_qwen":      2_000_000,
    "gemini_pro":        999_999,
    "gemini_flash_lite": 999_999,
    "gemma3_1b":         999_999,
    "gemma3_4b":         999_999,
    "gemma3_12b":        999_999,
    "gemma3_27b":        999_999,
    "offline_qwen":      999_999,
}

# Budget thresholds
BUDGET_REDUCE_CTX_PCT  = 0.70   # at 70% daily budget: shorten context
BUDGET_REFLEX_ONLY_PCT = 0.90   # at 90%: reflex queries only

# ─── Retrieval ────────────────────────────────────────────────────────────────
# Embedding model hierarchy (set EMBED_MODEL env var to upgrade):
#
#   Level 0 (default, no GPU needed):
#     nomic-ai/nomic-embed-text-v1.5  — 768-d, fast, MIT licence
#
#   Level 1 (recommended upgrade, ~13% better retrieval accuracy):
#     Qwen/Qwen3-Embedding-0.6B       — 1024-d (measured directly, not 1536-d), Apache 2.0.
#     Runs well on MPS once warm (~35-45ms measured vs. nomic's ~45-50ms on
#     CPU) — see _embed_device() in retrieval/dense.py.
#     Set: EMBED_MODEL=Qwen/Qwen3-Embedding-0.6B
#
#   Level 2 (state-of-the-art, higher memory):
#     BAAI/bge-m3                     — 1024-d, multilingual, MIT
#     Set: EMBED_MODEL=BAAI/bge-m3
#
# The embedding model is loaded once at startup.  Changing it requires
# re-embedding the entire KB (run: python -m jarvis.pipeline.reembed).
EMBED_MODEL       = os.getenv("EMBED_MODEL", "nomic-ai/nomic-embed-text-v1.5")

# Reranker model (set RERANKER_MODEL env var to switch):
#   Default: BAAI/bge-reranker-v2-m3 — stable, transformers 5.x compatible
#   Upgrade: cross-encoder/ms-marco-MiniLM-L-12-v2 — 15x faster (smaller model)
RERANKER_MODEL    = os.getenv("RERANKER_MODEL", "BAAI/bge-reranker-v2-m3")
RERANK_MAX_LENGTH = int(os.getenv("RERANK_MAX_LENGTH", "1024"))
RERANK_CHAR_LIMIT = int(os.getenv("RERANK_CHAR_LIMIT", "1024"))
RRF_K             = 60
DENSE_TOP_N       = 50
SPARSE_TOP_N      = 50
RERANK_INPUT_N    = 50
RERANK_OUTPUT_N   = 20   # reranker surfaces up to 20; prompt builder picks per-tier

# ─── VAD / Audio ──────────────────────────────────────────────────────────────
SAMPLE_RATE        = 16_000
VAD_CHUNK_MS       = 32          # Silero VAD chunk — MUST be exactly 32ms @ 16kHz = 512 samples
                                 # (64ms and 96ms look valid but fail: VADIterator requires exactly 512)
VAD_THRESHOLD      = 0.5
SILENCE_TIMEOUT_S  = 1.5         # seconds of silence → end of utterance
MAX_SPEECH_S       = 30          # max recording before forced flush

# ─── Nightly pipeline ─────────────────────────────────────────────────────────
NIGHTLY_HOUR = 2       # 2 AM

# Academic keyword watchlist (extend or override via ~/.jarvis/watchlist.txt)
# These are the *default* broad research topics — edit watchlist.txt to personalise.
WATCHLIST_DEFAULT = [
    # AI / ML
    "large language model reasoning",
    "retrieval-augmented generation",
    "multimodal foundation models",
    "reinforcement learning from human feedback",
    "mixture of experts neural network",
    # Science & Engineering
    "quantum computing error correction",
    "protein structure prediction",
    "climate model uncertainty",
    "CRISPR gene therapy clinical",
    "solid-state battery energy density",
    # Mathematics & Computation
    "topological data analysis applications",
    "differential privacy machine learning",
    "causal inference observational study",
    # Society & Economics
    "AI alignment interpretability",
    "algorithmic bias fairness",
    "central bank digital currency",
]
_watchlist_path = JARVIS_DIR / "watchlist.txt"
if _watchlist_path.exists():
    ACADEMIC_WATCHLIST = [l.strip() for l in _watchlist_path.read_text().splitlines() if l.strip()]
else:
    ACADEMIC_WATCHLIST = WATCHLIST_DEFAULT

# OpenAlex domain concept Wikidata IDs — broad, general-purpose
OPENALEX_CONCEPTS = [
    "Q11660",     # artificial intelligence
    "Q58778",     # machine learning
    "Q2539",      # software engineering
    "Q7048",      # biology
    "Q413",       # physics
    "Q11471",     # chemistry
    "Q395",       # mathematics
    "Q11200",     # computer science
    "Q8",         # economics
    "Q1069",      # geology / earth science
]

# ─── Memory ───────────────────────────────────────────────────────────────────
EDU_DECAY_LAMBDA = 0.01    # daily decay rate (higher = faster forgetting)
EDU_DECAY_ALPHA  = 0.7     # weight of recency vs access frequency
FOCUS_STACK_SIZE = 5       # number of recent entities to track

# ─── Web search ───────────────────────────────────────────────────────────────
SEARXNG_URL    = os.getenv("SEARXNG_URL", "http://localhost:8080")
SEARXNG_ENGINE = ["duckduckgo", "brave", "google scholar", "pubmed"]

# ─── Metabolic router thresholds ─────────────────────────────────────────────
REFLEX_MAX_TOKENS    = 50    # query shorter than this → reflex
DEEP_MIN_TOKENS      = 150   # query longer than this → deep research

# keywords that force deep research regardless of length
DEEP_KEYWORDS = [
    "compare", "analyze", "literature", "survey", "review",
    "recent papers", "all papers", "find papers", "summarize",
    "what does the research say", "contradicts",
]

# keywords that signal code intent
CODE_KEYWORDS = [
    "code", "implement", " class ", "class:", "write a class",
    "script", "debug", "traceback", "pip install", "import ",
    "def ", "syntax error", "runtime error", "compile",
]

# ─── Web UI ───────────────────────────────────────────────────────────────────
WEB_HOST = "0.0.0.0"
WEB_PORT = 8765

# ─── Common Crawl / SearXNG domains to index ─────────────────────────────────
# Broad, high-quality sources covering science, tech, and knowledge — not domain-specific.
# Add specialist domains by appending to ~/.jarvis/cc_domains.txt (one domain per line).
_CC_DOMAINS_DEFAULT = [
    # Science & preprints
    "arxiv.org", "biorxiv.org", "medrxiv.org", "frontiersin.org",
    # Reference & encyclopaedia
    "en.wikipedia.org", "scholarpedia.org", "plato.stanford.edu",
    # ML / AI / CS
    "pytorch.org", "scikit-learn.org", "huggingface.co", "paperswithcode.com",
    # General science
    "nature.com", "science.org", "plos.org", "ncbi.nlm.nih.gov",
    # Math / stats
    "mathworld.wolfram.com", "numpy.org", "scipy.org",
    # Dev docs
    "docs.python.org", "developer.mozilla.org",
]
_cc_domains_path = JARVIS_DIR / "cc_domains.txt"
if _cc_domains_path.exists():
    _extra = [l.strip() for l in _cc_domains_path.read_text().splitlines() if l.strip()]
    CC_DOMAINS = list(dict.fromkeys(_CC_DOMAINS_DEFAULT + _extra))  # deduplicate, preserve order
else:
    CC_DOMAINS = _CC_DOMAINS_DEFAULT

# ── MLX (Apple Silicon, 2x faster local inference) ───────────────────────────
# REFACTOR_PLAN.md step 05: local warm reflex model via Rapid-MLX
# (rapid-mlx serve qwen3.5-4b-4bit --port 8001), replacing Phi-4-4bit
# (too large for a sub-200ms reflex tier; Qwen3.5-4B is also a real Qwen
# model, which fixes a latent bug -- inference/router.py's _QWEN_PROVIDERS
# already grouped Provider.MLX_PHI4 with Qwen-family models for /no_think
# and /think control tokens, which was previously wrong for Phi-4 and is
# now actually correct).
MLX_BASE_URL  = os.getenv("MLX_BASE_URL", "http://localhost:8001/v1")
MLX_MODEL     = os.getenv("MLX_MODEL",    "qwen3.5-4b-4bit")
# "mlx_phi4" (kept for backward compat with the Provider enum / existing
# call sites — see gemma3_* aliases above for why renaming isn't free) was
# missing from MODELS entirely, so every MLX_PHI4 request unconditionally
# returned "[model not configured]" (providers.py:185-189) regardless of
# whether a server was running at MLX_BASE_URL. Genuinely dead before this.
MODELS["mlx_phi4"] = MLX_MODEL

# ── Feature Flags ─────────────────────────────────────────────────────────────
# Toggle major subsystems on/off. Set via env or .env.
FEATURE_CODE_INTELLIGENCE = os.getenv("FEATURE_CODE_INTELLIGENCE", "1") == "1"
FEATURE_VERIFICATION      = os.getenv("FEATURE_VERIFICATION", "1") == "1"
FEATURE_SUB_AGENTS        = os.getenv("FEATURE_SUB_AGENTS", "1") == "1"
FEATURE_DAG_PLANNER       = os.getenv("FEATURE_DAG_PLANNER", "1") == "1"
FEATURE_OPEN_SCALE        = os.getenv("FEATURE_OPEN_SCALE", "1") == "1"
FEATURE_RESEARCH_PIPELINE = os.getenv("FEATURE_RESEARCH_PIPELINE", "1") == "1"
FEATURE_HEARTBEAT         = os.getenv("FEATURE_HEARTBEAT", "1") == "1"
FEATURE_LIBRARY_DISCOVERY = os.getenv("FEATURE_LIBRARY_DISCOVERY", "1") == "1"
# Council of Scientists — persona-based epistemic debate (DEEP_RESEARCH only)
FEATURE_COUNCIL           = os.getenv("FEATURE_COUNCIL", "1") == "1"
# Source quality matrix — learned Q[source][domain] scores
FEATURE_SOURCE_QUALITY    = os.getenv("FEATURE_SOURCE_QUALITY", "1") == "1"
# Contextual chunk preparation — prepend doc context before embedding (-49% retrieval failures)
FEATURE_CONTEXTUAL_INGEST = os.getenv("FEATURE_CONTEXTUAL_INGEST", "0") == "1"  # off by default, opt-in

# ── Council settings ───────────────────────────────────────────────────────────
# Max personas active per DEEP_RESEARCH query (2 = fast council, 5 = full)
COUNCIL_MAX_PERSONAS      = int(os.getenv("COUNCIL_MAX_PERSONAS", "3"))
# Max LLM tokens per persona per deliberation round
COUNCIL_PERSONA_MAX_TOKENS = int(os.getenv("COUNCIL_PERSONA_MAX_TOKENS", "400"))
# Rounds of cross-examination (1 = fast, 2 = thorough)
COUNCIL_ROUNDS            = int(os.getenv("COUNCIL_ROUNDS", "1"))
# Provider used for persona generation (fast + generous quota)
COUNCIL_PROVIDER          = os.getenv("COUNCIL_PROVIDER", "gemma3_12b")

# ── Source Quality Matrix paths ────────────────────────────────────────────────
SOURCE_QUALITY_PATH = JARVIS_DIR / "source_quality.json"

# ── OpenCitations (free, no key) ───────────────────────────────────────────────
OPENCITATIONS_BASE = "https://api.opencitations.net/index/v2"

# ── Jina AI (free, no key, 10M tokens/month) ──────────────────────────────────
JINA_READER_BASE  = "https://r.jina.ai"
JINA_SEARCH_BASE  = "https://s.jina.ai"
JINA_API_KEY      = os.getenv("JINA_API_KEY", "")  # optional — higher rate limits with key

# ── M4 Air Memory Budget (16GB unified, 8GB for JARVIS) ──────────────────────
MEMORY_BUDGET_MB        = int(os.getenv("MEMORY_BUDGET_MB", "8192"))   # total process budget
MEMORY_WARN_THRESHOLD   = 0.75    # warn at 75% of budget
MEMORY_CRITICAL_THRESHOLD = 0.90  # force GC at 90%
# Per-subsystem budgets (approximate, lazy-loaded)
MEMORY_EMBED_MODEL_MB   = 1500   # Qwen3-Embedding-0.6B
MEMORY_CHROMADB_MB      = 300
MEMORY_TREE_SITTER_MB   = 5
MEMORY_SYMPY_MB         = 50
MEMORY_POLARS_MB        = 100
MEMORY_DUCKDB_MB        = 30

# ── Code Agent Defaults ───────────────────────────────────────────────────────
CODE_AGENT_MAX_ITERATIONS = int(os.getenv("CODE_AGENT_MAX_ITERATIONS", "50"))
CODE_AGENT_MAX_EXEC_TIME  = int(os.getenv("CODE_AGENT_MAX_EXEC_TIME", "120"))
CODE_AGENT_MAX_OUTPUT_BYTES = int(os.getenv("CODE_AGENT_MAX_OUTPUT_BYTES", "500000"))
CODE_AGENT_SANDBOX_MODE   = os.getenv("CODE_AGENT_SANDBOX_MODE", "subprocess")  # subprocess | uv

# ── Project Directories (codebases JARVIS can read/edit) ─────────────────────
# Space-separated list of absolute paths. JARVIS can freely read and edit files
# within these directories. Add your projects here via PROJECT_DIRS in .env.
_project_dirs_raw = os.getenv("PROJECT_DIRS", "")
PROJECT_DIRS: list[Path] = [
    Path(p.strip()).expanduser().resolve()
    for p in _project_dirs_raw.split(":")
    if p.strip()
]

# ── Generation output directory ───────────────────────────────────────────────
MEDIA_DIR = JARVIS_DIR / "media"
MEDIA_DIR.mkdir(parents=True, exist_ok=True)

# ── Latency targets ───────────────────────────────────────────────────────────
RETRIEVAL_TIMEOUT_S   = float(os.getenv("RETRIEVAL_TIMEOUT_S", "3.0"))
FIRST_TOKEN_TARGET_S  = float(os.getenv("FIRST_TOKEN_TARGET_S", "12.0"))
STREAM_IDLE_TIMEOUT_S = float(os.getenv("STREAM_IDLE_TIMEOUT_S", "30.0"))

# ─── Long-context handling ────────────────────────────────────────────────────
CONTEXT_HEADROOM_TOKENS  = int(os.getenv("CONTEXT_HEADROOM_TOKENS", "4000"))
LONG_QUERY_CHAR_LIMIT    = int(os.getenv("LONG_QUERY_CHAR_LIMIT", "12000"))
LONG_QUERY_MAX_PARAS     = int(os.getenv("LONG_QUERY_MAX_PARAS", "8"))
LONG_QUERY_MAX_PARA_CHARS = int(os.getenv("LONG_QUERY_MAX_PARA_CHARS", "900"))

# Provider context limits (tokens). Override via env if needed.
PROVIDER_CTX_LIMITS = {
    # Gemini
    "gemini_pro":         int(os.getenv("CTX_GEMINI_PRO",       "1048576")),
    "gemini_flash_lite":  int(os.getenv("CTX_GEMINI_FLASH_LITE", "1048576")),
    "gemma3_1b":          int(os.getenv("CTX_GEMMA3_1B",         "32768")),
    "gemma3_4b":          int(os.getenv("CTX_GEMMA3_4B",         "131072")),
    "gemma3_12b":         int(os.getenv("CTX_GEMMA3_12B",        "131072")),
    "gemma3_27b":         int(os.getenv("CTX_GEMMA3_27B",        "131072")),
    # Groq
    "groq_llama_8b":      int(os.getenv("CTX_GROQ_LLAMA_8B",     "131072")),
    "groq_kimi":          int(os.getenv("CTX_GROQ_KIMI",         "262144")),
    "groq_llama":         int(os.getenv("CTX_GROQ_LLAMA",        "131072")),
    # SambaNova
    "sambanova_llama":    int(os.getenv("CTX_SAMBANOVA_LLAMA",   "131072")),
    # Cerebras
    "cerebras_qwen":      int(os.getenv("CTX_CEREBRAS_QWEN",     "32768")),
    "cerebras_large":     int(os.getenv("CTX_CEREBRAS_LARGE",    "32768")),
    # Together AI
    "together_fast":      int(os.getenv("CTX_TOGETHER_FAST",     "131072")),
    "together_large":     int(os.getenv("CTX_TOGETHER_LARGE",    "131072")),
    "together_code":      int(os.getenv("CTX_TOGETHER_CODE",     "32768")),
    # Fireworks
    "fireworks_fast":     int(os.getenv("CTX_FIREWORKS_FAST",    "131072")),
    "fireworks_large":    int(os.getenv("CTX_FIREWORKS_LARGE",   "131072")),
    # Mistral
    "mistral_small":      int(os.getenv("CTX_MISTRAL_SMALL",     "131072")),
    "mistral_large":      int(os.getenv("CTX_MISTRAL_LARGE",     "131072")),
    # OpenRouter
    "openrouter_glm":     int(os.getenv("CTX_OPENROUTER_GLM",    "32768")),
    "openrouter_llama":   int(os.getenv("CTX_OPENROUTER_LLAMA",  "131072")),
    "openrouter_qwen":    int(os.getenv("CTX_OPENROUTER_QWEN",   "32768")),
    # SambaNova
    "sambanova_qwen":     int(os.getenv("CTX_SAMBANOVA_QWEN",    "131072")),
    "sambanova_deepseek": int(os.getenv("CTX_SAMBANOVA_DEEPSEEK","131072")),
    # DeepSeek
    "deepseek_v3":        int(os.getenv("CTX_DEEPSEEK_V3",       "128000")),
    "deepseek_r1":        int(os.getenv("CTX_DEEPSEEK_R1",       "128000")),
    # Hyperbolic
    "hyperbolic_llama":   int(os.getenv("CTX_HYPERBOLIC_LLAMA",  "131072")),
    "hyperbolic_qwq":     int(os.getenv("CTX_HYPERBOLIC_QWQ",    "32768")),
    # Chutes
    "chutes_llama":       int(os.getenv("CTX_CHUTES_LLAMA",      "131072")),
    "chutes_deepseek":    int(os.getenv("CTX_CHUTES_DEEPSEEK",   "131072")),
    # NovitaAI
    "novita_llama":       int(os.getenv("CTX_NOVITA_LLAMA",      "131072")),
    "novita_qwen":        int(os.getenv("CTX_NOVITA_QWEN",       "131072")),
    # Offline
    "offline_qwen":       int(os.getenv("CTX_OFFLINE_QWEN",      "8192")),
    "mlx_phi4":           int(os.getenv("CTX_MLX_PHI4",          "8192")),
}

# Provider per-request token limits (input + output, tokens/minute caps)
PROVIDER_TPM_LIMITS = {
    "cerebras_qwen":    int(os.getenv("TPM_CEREBRAS_QWEN",   "60000")),
    "cerebras_large":   int(os.getenv("TPM_CEREBRAS_LARGE",  "60000")),
    "together_fast":    int(os.getenv("TPM_TOGETHER_FAST",   "200000")),
    "together_large":   int(os.getenv("TPM_TOGETHER_LARGE",  "200000")),
    "together_code":    int(os.getenv("TPM_TOGETHER_CODE",   "200000")),
    "fireworks_fast":   int(os.getenv("TPM_FIREWORKS_FAST",  "200000")),
    "fireworks_large":  int(os.getenv("TPM_FIREWORKS_LARGE", "100000")),
    "mistral_small":    int(os.getenv("TPM_MISTRAL_SMALL",   "200000")),
    "mistral_large":    int(os.getenv("TPM_MISTRAL_LARGE",   "100000")),
    "groq_kimi":        int(os.getenv("TPM_GROQ_KIMI",       "30000")),
    "groq_llama":       int(os.getenv("TPM_GROQ_LLAMA",      "30000")),
    "groq_llama_8b":    int(os.getenv("TPM_GROQ_LLAMA_8B",   "30000")),
    "sambanova_llama":  int(os.getenv("TPM_SAMBANOVA_LLAMA", "40000")),
    "openrouter_glm":   int(os.getenv("TPM_OPENROUTER_GLM",    "40000")),
    "openrouter_llama": int(os.getenv("TPM_OPENROUTER_LLAMA",  "40000")),
    "openrouter_qwen":  int(os.getenv("TPM_OPENROUTER_QWEN",   "40000")),
    "sambanova_qwen":   int(os.getenv("TPM_SAMBANOVA_QWEN",   "100000")),
    "sambanova_deepseek": int(os.getenv("TPM_SAMBANOVA_DEEPSEEK","60000")),
    "deepseek_v3":      int(os.getenv("TPM_DEEPSEEK_V3",      "500000")),
    "deepseek_r1":      int(os.getenv("TPM_DEEPSEEK_R1",      "500000")),
    "hyperbolic_llama": int(os.getenv("TPM_HYPERBOLIC_LLAMA", "200000")),
    "hyperbolic_qwq":   int(os.getenv("TPM_HYPERBOLIC_QWQ",   "100000")),
    "chutes_llama":     int(os.getenv("TPM_CHUTES_LLAMA",     "100000")),
    "chutes_deepseek":  int(os.getenv("TPM_CHUTES_DEEPSEEK",  "100000")),
    "novita_llama":     int(os.getenv("TPM_NOVITA_LLAMA",     "200000")),
    "novita_qwen":      int(os.getenv("TPM_NOVITA_QWEN",      "200000")),
    "gemini_pro":         int(os.getenv("TPM_GEMINI_PRO",       "250000")),
    "gemini_flash_lite":  int(os.getenv("TPM_GEMINI_FLASH_LITE","250000")),
    "gemma3_1b":          int(os.getenv("TPM_GEMMA3_1B",        "100000")),
    "gemma3_4b":          int(os.getenv("TPM_GEMMA3_4B",        "100000")),
    "gemma3_12b":         int(os.getenv("TPM_GEMMA3_12B",       "100000")),
    "gemma3_27b":         int(os.getenv("TPM_GEMMA3_27B",       "100000")),
    "offline_qwen":     int(os.getenv("TPM_OFFLINE_QWEN",   "999999")),
    "mlx_phi4":         int(os.getenv("TPM_MLX_PHI4",       "999999")),
}
