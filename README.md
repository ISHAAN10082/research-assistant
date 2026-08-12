# Jarvis — Cognitive Research Assistant

A voice-first AI research assistant with **metabolic query routing**, **episodic memory with temporal decay**, and **multi-agent debate** for zero-hallucination citations.

Built for researchers who need a system that *knows what it doesn't know*.

---

## Core Design

Three ideas drive everything:

**1. Metabolic routing** — queries are classified into computational tiers before any model is called, the same way a brain allocates glucose by demand.

```
REFLEX        → memory cache only          <10ms    no LLM call if hit
COGNITION     → KB retrieval + one model   300ms    single smart call
DEEP_RESEARCH → full pipeline + web        2–15s    verified, multi-source
```

80%+ of conversational queries are served at REFLEX cost. Complex research queries get the full pipeline. The router is a measurable component, not a heuristic.

**2. EDU episodic memory** — instead of summarizing conversations, every response is parsed into Elementary Discourse Units (atomic facts) with explicit decay:

```
weight(t) = confidence × e^(−λ × age_days)
```

The system's beliefs are auditable. You can inspect every stored fact, its age, its confidence, how many times it's been recalled. Facts can supersede each other. Contradictions are flagged.

**3. Multi-agent debate** — critical claims go through a structured debate before being surfaced, with a neutral moderator synthesizing a confidence-weighted verdict.

---

## Architecture

```
perception/     VAD (Silero) → STT (Groq Whisper / Deepgram) → vision (Gemini 2.5)
inference/      Metabolic router → 9 LLM providers → circuit breakers + rate limits
retrieval/      HyDE expansion → dense (ChromaDB) + sparse (BM25) → RRF fusion
                → cross-encoder rerank → CRAG verification → citation grounding
memory/         Episodic (EDU + decay) · Semantic (KB) · Procedural (preferences)
                · Knowledge graph (NetworkX, Fiedler clustering)
agents/         6 specialist agents · structured debate orchestrator · code-as-action loops
pipeline/       PDF/MD ingestion · Obsidian watcher · nightly academic discovery (7 jobs)
output/         Kokoro-82M TTS · FastAPI web UI (WebSocket) · macOS menu bar
```

97 Python files, ~25K LOC. All async. Runs at **$0/month** on free API tiers.

---

## Retrieval Pipeline

Every COGNITION/DEEP_RESEARCH query goes through:

1. **HyDE** — generate a hypothetical document title to anchor dense retrieval
2. **Dense search** — nomic-embed-text-v1.5 (Matryoshka 2-phase: 768D → 64D for speed)
3. **Sparse search** — BM25 for exact-match recall
4. **RRF fusion** — Reciprocal Rank Fusion (k=60) merges dense + sparse rankings
5. **Cross-encoder rerank** — bge-reranker-v2-m3 surfaces top-5 from top-50
6. **CRAG verification** — if confidence < 0.25, fires parallel web search + query decomposition
7. **Citation grounding** — triple-check via Semantic Scholar + CrossRef + content match

13+ academic connectors: arXiv, PubMed, Semantic Scholar, OpenAlex, CORE, Unpaywall, CrossRef, NASA ADS, IEEE Xplore, BioPortal, Wolfram Alpha, FRED, NewsAPI.

---

## Multi-Agent Debate

```python
# Built-in debate archetypes
"technical"  → Advocate + Skeptic + Pragmatist
"research"   → Theorist + Empiricist + Critic
"business"   → Optimist + Pessimist + Analyst
"prediction" → Bull + Bear + Bayesian
```

Agents argue in parallel rounds. A moderator (Gemma 3-27B at temperature 0.25) extracts the strongest arguments, names key tensions, and produces a confidence-weighted verdict. Triggered via `!debate <topic>`.

---

## Provider Routing

9 providers unified under a single OpenAI-compatible interface. Provider selection is automatic and falls back gracefully:

| Intent | Primary | Fallback |
|--------|---------|---------|
| Code | Groq Kimi K2 | Gemma 3-27B → Groq Llama |
| Science/Math | Gemma 3-27B | Groq Llama-70B → SambaNova |
| Analysis | Gemma 3-12B | Gemma 3-27B → Groq |
| Conversation | Gemma 3-1B/4B | Cerebras → Groq 8B |
| Vision/Long | Gemini 2.5 Flash | — |
| Offline | Ollama Qwen 2.5-1.5B | MLX Phi-4 |

Rate limiting uses **token buckets** (sliding 60s window) + **circuit breakers** (3 failures → 5min cooldown) + **daily budget caps**. All provider state is inspectable.

---

## Memory System

| Layer | Storage | Purpose |
|-------|---------|---------|
| Episodic | ChromaDB | Atomic facts per conversation, temporal decay |
| Semantic | ChromaDB + BM25 | Research knowledge base (papers, notes) |
| Procedural | YAML | User preferences, learned from interaction |
| Knowledge Graph | NetworkX | Entity relationships, Fiedler spectral clustering |
| Concept Tracker | SQLite | Spaced repetition (SM-2 scheduler) |

---

## Nightly Pipeline

Runs at 2AM via launchd. 7 jobs:
1. Semantic Scholar keyword search (from `~/.jarvis/watchlist.txt`)
2. OpenAlex concept search
3. NewsAPI ingestion
4. PDF processing (uploaded files)
5. Obsidian vault watcher (new notes)
6. Unpaywall OA PDF retrieval
7. Contradiction detection across new papers

The knowledge base stays current without manual curation.

---

## Setup

```bash
git clone https://github.com/ISHAAN10082/jarvis
cd jarvis

# One-command setup (macOS, ~5 minutes)
bash setup.sh

# Fill in API keys (GROQ_API_KEY + GEMINI_API_KEY minimum)
nano ~/.jarvis/.env

# Start (text-only mode, no microphone required)
python main.py --no-voice

# Open web UI
open http://localhost:8765
```

See [`.env.example`](.env.example) for all API keys (all free tier).

---

## Usage

```bash
python main.py                    # full mode (voice + web UI)
python main.py --no-voice         # text-only (web UI at :8765)
python main.py --offline          # local models only (Ollama/MLX)
python main.py --ingest /path     # ingest a directory of PDFs/markdown
python main.py --ptt              # push-to-talk instead of always-listen
```

**Web UI commands:**
```
!debate <topic>         structured multi-agent debate
!podcast <topic>        generate audio summary
!slides <topic>         generate presentation
!ingest <url/path>      add to knowledge base
```

---

## Requirements

- Python 3.10+
- macOS (for VAD/TTS/menu bar; web UI works cross-platform with `--no-voice`)
- Apple Silicon M-series recommended for local inference (MLX)
- Free API keys: at minimum Groq + Google AI Studio (2 min to set up)

```bash
pip install -r requirements.txt
```

---

## Design Principles

1. **Measure before adding** — every component has a measurable contribution
2. **Transparent beliefs** — EDU memory is inspectable; the system can't hide what it knows
3. **Hard rejection > graceful hallucination** — CRAG fails loudly rather than confabulating
4. **Metabolic budget** — compute proportional to query complexity, not uniform
5. **Zero-cost operation** — all providers have free tiers; no credit card required to run full system
6. **Graceful degradation** — every subsystem falls back to a working state

See [`docs/DESIGN_MANIFESTO.md`](docs/DESIGN_MANIFESTO.md) for the full design philosophy.

---

## Project Structure

```
jarvis/
├── config.py              # all settings, model IDs, rate limits
├── main.py                # entry point
├── inference/
│   ├── router.py          # metabolic tier classification + provider routing
│   ├── providers.py       # 9 LLM providers, unified interface
│   └── rate_limiter.py    # token buckets + circuit breaker
├── retrieval/
│   ├── engine.py          # retrieval orchestrator
│   ├── dense.py           # ChromaDB + nomic-embed-text-v1.5
│   ├── sparse.py          # BM25 index
│   ├── fusion.py          # RRF merger
│   ├── reranker.py        # bge-reranker-v2-m3
│   ├── hyde.py            # HyDE + Step-Back + Query2Doc
│   └── evidence_audit.py  # CRAG scoring + claim verification
├── memory/
│   ├── episodic.py        # EDU extraction + decay + recall
│   ├── semantic.py        # KB chunking + dedup
│   └── knowledge_graph.py # entity graph + spectral clustering
├── agents/
│   ├── debate.py          # structured multi-agent debate
│   ├── sub_agents.py      # 6 specialist agents
│   └── orchestration.py   # multi-agent consensus
├── perception/
│   ├── vad.py             # Silero VAD
│   ├── stt.py             # Groq Whisper → Deepgram → whisper.cpp
│   └── vision.py          # Gemini 2.5 Pro vision
├── pipeline/
│   ├── academic.py        # Semantic Scholar + OpenAlex + Unpaywall
│   ├── ingestion.py       # PDF/MD + Obsidian watcher
│   └── nightly.py         # 7-job nightly pipeline
└── output/
    ├── tts.py             # Kokoro-82M TTS
    └── web_ui.py          # FastAPI + WebSocket
```

---

## Technical Stack

`Python 3.10+` · `FastAPI` · `ChromaDB` · `BM25s` · `sentence-transformers` · `Silero VAD` · `Kokoro TTS` · `NetworkX` · `asyncio` · `MLX` (Apple Silicon)

---

*Built on Apple M4 Air, 16GB. Designed for researchers who want a system that amplifies thinking, not replaces it.*
