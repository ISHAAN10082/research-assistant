# 🔬 Jarvis — Forensic Architectural Audit

> **Scope**: Every file, every algorithm, every data path, every design tradeoff.
> **Codebase**: `~/Desktop/ro/jarvis/` · ~60 files · ~25,000 LOC Python

---

## Table of Contents

1. [System Identity](#1-system-identity)
2. [Boot Sequence &amp; Orchestration](#2-boot-sequence--orchestration)
3. [Configuration Layer](#3-configuration-layer)
4. [Conversation Engine — The Brain](#4-conversation-engine--the-brain)
5. [Perception Pipeline](#5-perception-pipeline)
6. [Output Pipeline](#6-output-pipeline)
7. [Inference Layer](#7-inference-layer)
8. [Memory Architecture](#8-memory-architecture)
9. [Retrieval Engine](#9-retrieval-engine)
10. [Pipeline — Autonomous Knowledge Growth](#10-pipeline--autonomous-knowledge-growth)
11. [Generation Module](#11-generation-module)
12. [Agentic Framework](#12-agentic-framework)
13. [Supporting Infrastructure](#13-supporting-infrastructure)
14. [Cross-Cutting Concerns](#14-cross-cutting-concerns)
15. [Known Limitations &amp; Failure Modes](#15-known-limitations--failure-modes)

---

## 1. System Identity

Jarvis is a **voice-first, research-grade AI assistant** optimized for Apple Silicon (M-series Macs). It is not a chatbot wrapper — it is a full cognitive architecture with:

- **Voice I/O**: always-on microphone → VAD → STT → LLM → TTS → speaker
- **Tiered inference**: routes queries to different LLM providers based on complexity
- **Persistent memory**: episodic (conversations), semantic (research KB), procedural (preferences), graph (entity-relations), and spaced-repetition concept tracking
- **Autonomous knowledge growth**: nightly pipeline that discovers papers, ingests web content, and self-improves retrieval
- **Agentic coding**: a full agent loop with filesystem tools, code intelligence, MCTS navigation, multi-agent debate, and a "council of minds"
- **Multi-modal generation**: podcasts, slide decks, Mermaid diagrams, study guides

The system runs as a **macOS menu bar app** (via `rumps`) with a FastAPI web UI for rich interaction.

---

## 2. Boot Sequence & Orchestration

### [main.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/main.py) — 297 lines

The entry point. Orchestrates startup of all subsystems.

**Boot sequence** (in order):

1. Parse CLI args (`--no-voice`, `--web-only`, `--warm-up`)
2. Load `.env` from `~/.jarvis/.env`
3. Initialize `ConversationEngine` (the brain)
4. Optionally warm up models (embedding model, TTS, VAD)
5. Start background tasks as `asyncio.Task`s:
   - **VAD loop** — continuously listens for speech via `perception.vad`
   - **FastAPI server** — `uvicorn` on port 8765, serves the web UI + API
   - **Obsidian watcher** — `watchdog` filesystem observer for vault sync
6. Launch **macOS menu bar app** via `rumps` (blocks the main thread)

**Key design choice**: The menu bar app runs on the main thread (required by macOS AppKit), while all async work runs in an `asyncio` event loop on a background thread. This is the only viable pattern for `rumps` + `asyncio` coexistence.

**FastAPI endpoints** (served from main.py):

- `POST /chat` — text query → streamed response (SSE)
- `POST /voice` — audio upload → STT → response
- `POST /ingest` — document upload → KB ingestion
- `GET /status` — system health check
- `GET /media/{filename}` — serve generated media (podcasts, slides)
- `POST /scan` — trigger vision/screen capture
- `WebSocket /ws` — real-time bidirectional communication

### [menu_bar.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/menu_bar.py) — 164 lines

macOS-native menu bar using `rumps`. Provides:

- **Mode switching**: REFLEX / COGNITION / DEEP_RESEARCH
- **Screen scan**: captures screen via `screencapture` → Gemini Vision
- **Pipeline trigger**: manually run the nightly pipeline
- **Status display**: current mode, last query, error state

---

## 3. Configuration Layer

### [config.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/config.py) — 358 lines

The single source of truth for all system parameters. Loads from `~/.jarvis/.env`.

**API Keys managed**: `GROQ_API_KEY`, `DEEPGRAM_API_KEY`, `GEMINI_API_KEY`, `CEREBRAS_API_KEY`, `SAMBANOVA_API_KEY`, `OPENROUTER_API_KEY`, `TAVILY_API_KEY`, `SEMANTIC_SCHOLAR_API_KEY`

**Key configuration groups**:

| Group                   | Examples                                                                   | Purpose                             |
| ----------------------- | -------------------------------------------------------------------------- | ----------------------------------- |
| **Paths**         | `JARVIS_DIR`, `KB_DIR`, `CHROMA_DIR`, `BM25_INDEX`                 | All state lives under`~/.jarvis/` |
| **Model IDs**     | `WHISPER_MODEL`, `EMBEDDING_MODEL`, `RERANKER_MODEL`                 | Pin exact model versions            |
| **Rate Limits**   | `PROVIDER_LIMITS` dict: RPM, TPM per provider                            | Token-bucket parameters             |
| **Tier Budgets**  | `DAILY_TOKEN_BUDGET` per provider                                        | Hard daily caps                     |
| **Retrieval**     | `DENSE_TOP_N`, `SPARSE_TOP_N`, `RERANK_INPUT_N`, `RERANK_OUTPUT_N` | Retrieval pipeline tuning           |
| **Feature Flags** | `ENABLE_VISION`, `ENABLE_TTS`, `ENABLE_MEETINGS`                     | Toggle subsystems                   |

### [.env](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/.env) — 18 lines

Contains API keys and `PROJECT_DIRS` (comma-separated paths the agent can access).

---

## 4. Conversation Engine — The Brain

### [conversation/engine.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/conversation/engine.py) — 2,248 lines

The largest and most critical file. Implements a **finite state machine** that orchestrates the entire query lifecycle.

#### State Machine

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> LISTENING: VAD speech detected
    LISTENING --> PROCESSING: silence detected (end of utterance)
    PROCESSING --> SPEAKING: first TTS chunk ready
    SPEAKING --> IDLE: playback complete
    SPEAKING --> INTERRUPTED: user speaks during playback
    INTERRUPTED --> LISTENING: TTS stopped, re-listening
    PROCESSING --> IDLE: error / empty response
```

#### Query Lifecycle (inside PROCESSING)

1. **STT**: Audio bytes → text via `perception.stt`
2. **Intent Classification**: Classifies into `QueryIntent` enum:
   - `CONVERSATION` — casual chat
   - `SCIENCE` — research/technical
   - `CODE` — programming
   - `ANALYSIS` — data/comparison
   - `MATH` — equations/proofs
   - `CREATIVE` — writing/brainstorming
3. **Tier Assignment** (`QueryTier`):
   - `REFLEX` — fast, 1-3 sentence answers (Cerebras/Groq)
   - `COGNITION` — structured, multi-paragraph (Groq/SambaNova)
   - `DEEP_RESEARCH` — full retrieval + reasoning (Gemini/OpenRouter)
4. **Format Hint Detection**: Infers output format — `prose`, `code`, `math`, `comparison`, `timeline`, `data`, `research`, `concept`
5. **Command Parsing**: Intercepts special commands:
   - `!podcast <topic>` → podcast generation
   - `!slides <topic>` → slide deck generation
   - `!diagram <topic>` → Mermaid diagram
   - `!debate <topic>` → multi-agent debate
   - `!council <topic>` → Pantheon council
   - `!study`, `!brief`, `!outline`, `!faq`, `!mindmap` → notebook artifacts
   - `!agent <task>` → agentic coding loop
   - `!finetune` → MLX LoRA fine-tuning
6. **Memory Recall** (parallel async):
   - Episodic memory → recent conversation context
   - Procedural memory → user preferences
   - User profile → expertise level, verbosity
   - Concept tracker → familiar concepts
   - Knowledge graph → entity-relation context
7. **Retrieval** (for COGNITION and DEEP_RESEARCH):
   - Full retrieval pipeline (§9) → ranked chunks
   - Source clustering → citation numbering
8. **System Prompt Construction** (`_build_system_prompt`):
   - Identity block ("You are Jarvis — a research-grade AI assistant...")
   - Tier-aware chunk budget (REFLEX: 5 chunks/500 chars, COGNITION: 12/2500, DEEP: 20/4500)
   - Domain overlay — auto-detected from focus stack + query (13 domains: neuroscience, biology, mathematics, physics, chemistry, medicine, CS, game dev, economics, film/media, history, law)
   - Format instructions — per-format rendering rules
   - Citation instructions — inline `[1]`, `[2]` with Sources block
   - Reasoning depth — DEEP_RESEARCH gets a 5-step reasoning protocol
   - Source hygiene — distinguishes internal notes from external evidence
9. **Streaming Response**: Tokens streamed via `router.stream()`, yielded to UI
10. **Post-Generation**:
    - EDU extraction → episodic memory storage
    - Focus stack update → entity tracking
    - Evidence audit → claim validation + citation coverage
    - Grounding audit → calibrated confidence scores

#### Focus Stack & Domain Inference

The engine maintains a **rolling focus stack** of extracted entities (capitalized terms). Domain inference uses signal-word matching across 13 domain vocabularies, with the *current query weighted 1.4×* vs. focus stack 0.6× — ensuring domain shifts are detected immediately rather than dragged by stale context.

#### Budget Fitting

`_fit_messages_to_budget()` implements a 3-stage trimming strategy:

1. Drop oldest history pairs (user+assistant) until under budget
2. Condense the query via LLM summarization if still over
3. Hard-truncate the query as last resort

---

## 5. Perception Pipeline

### [perception/vad.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/perception/vad.py) — 183 lines

**Voice Activity Detection** using [Silero VAD](https://github.com/snakers4/silero-vad).

- Captures audio via `sounddevice` at 16kHz mono
- Runs Silero's ONNX model on each 512-sample frame (~32ms)
- Implements a **state machine**: SILENCE → SPEECH → TRAILING_SILENCE
- Configurable thresholds: `speech_threshold=0.5`, `min_speech_ms=250`, `trailing_silence_ms=1200`
- Emits complete utterances as WAV bytes

**Design nuance**: The trailing silence window (1.2s) is carefully tuned — too short clips mid-sentence pauses, too long adds latency. This is the single most user-experience-critical parameter in the system.

### [perception/stt.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/perception/stt.py) — 121 lines

**Speech-to-Text** with automatic 3-tier fallback:

1. **Groq Whisper** (`whisper-large-v3-turbo`) — fastest, API-based
2. **Deepgram** (`nova-2`) — fallback if Groq is down
3. **whisper.cpp** — local fallback, no API needed

Each provider is tried in order; on failure, the next is attempted. This ensures STT never completely fails even if all APIs are down.

### [perception/vision.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/perception/vision.py) — 99 lines

**Vision** via Gemini Vision API:

- Captures frames from Mac camera using `ImageCapture` framework
- Also supports screen capture via macOS `screencapture` CLI
- Sends image to `gemini-2.5-flash` with a structured extraction prompt
- Returns Markdown-formatted description of visual content

---

## 6. Output Pipeline

### [output/tts.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/output/tts.py) — 126 lines

**Text-to-Speech** using [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M):

- Local model, runs on CPU/MPS — no API needed
- Async synthesis: text → audio tensor → `sounddevice` playback
- **Interruption support**: playback can be stopped mid-utterance when the user starts speaking (SPEAKING → INTERRUPTED transition)
- Chunked synthesis: long responses are split into sentences and synthesized incrementally for lower time-to-first-audio

---

## 7. Inference Layer

### [inference/providers.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/inference/providers.py) — 231 lines

Manages LLM provider clients. Two codepaths:

1. **OpenAI-compatible providers** (Cerebras, Groq, SambaNova, OpenRouter, local MLX):

   - Uses `openai.AsyncOpenAI` with custom `base_url`
   - Streaming via `client.chat.completions.create(stream=True)`
2. **Gemini REST API**:

   - Direct HTTP via `aiohttp` to `generativelanguage.googleapis.com`
   - Custom streaming parser for Gemini's SSE format
   - Handles Gemini-specific parameters (`safetySettings`, `generationConfig`)

**`chat_completion()`** — the unified interface. Accepts messages, provider key, and generation params. Returns an async generator of text chunks.

### [inference/router.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/inference/router.py) — 773 lines

The **routing brain** of the inference layer. Key responsibilities:

#### Tier → Provider Mapping

| Tier              | Primary Providers         | Fallback Chain                         |
| ----------------- | ------------------------- | -------------------------------------- |
| `REFLEX`        | Cerebras (llama-3.3-70b)  | → Groq → SambaNova → MLX local      |
| `COGNITION`     | Groq (llama-3.3-70b)      | → SambaNova → Cerebras → OpenRouter |
| `DEEP_RESEARCH` | Gemini (gemini-2.5-flash) | → OpenRouter (deepseek-r1) → Groq    |

#### `stream()` Method — The Core API

```
async for chunk in router.stream(query, messages, context_len=...):
    # chunk is a string token
```

Internally:

1. Check rate limiter for each candidate provider
2. Try primary provider
3. On failure (timeout, rate limit, circuit breaker open), try next in fallback chain
4. Track token usage per provider per day
5. Yield text chunks as they arrive

#### Token Estimation

`estimate_messages_tokens()` — fast heuristic: `len(text) / 3.8` (calibrated against tiktoken, avoids the import overhead).

### [inference/rate_limiter.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/inference/rate_limiter.py) — 181 lines

Three independent mechanisms:

1. **Token Bucket** — classic algorithm. Each provider gets a bucket with `capacity` (RPM) that refills at a steady rate. `try_acquire()` returns `True` if tokens available.
2. **Circuit Breaker** — tracks consecutive failures per provider. After N failures (default 5), the circuit "opens" and the provider is skipped for a cooldown period (default 60s). Auto-resets after cooldown.
3. **Daily Budget Tracker** — hard cap on tokens per provider per day. Resets at midnight UTC. When exceeded, the provider is unavailable until reset.

---

## 8. Memory Architecture

Jarvis implements a **5-system memory model** inspired by cognitive science:

### [memory/episodic.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/memory/episodic.py) — 268 lines

**What**: Stores atomic facts (Elementary Discourse Units / EDUs) from every conversation.

**How**: ChromaDB vector store. Each EDU is embedded and stored with metadata (timestamp, conversation ID, entities, type).

**EDU Extraction**: After each response, the engine extracts factual statements using regex + heuristics (not LLM-based — too slow for real-time). Each EDU is tagged with:

- `type`: fact, preference, decision, insight
- `entities`: extracted proper nouns
- `confidence`: weighted score

**Recall**: `recall(query, top_k=10)` → cosine similarity search over EDU embeddings. Returns the most relevant past conversation fragments.

### [memory/semantic.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/memory/semantic.py) — 142 lines

**What**: The research knowledge base — ingested PDFs, papers, web content.

**How**: ChromaDB collection separate from episodic memory. Documents are chunked (late-chunking strategy from `retrieval/dense.py`), embedded, and stored.

**Key operations**:

- `ingest_text(text, source, metadata)` → chunk + embed + store
- `search(query, top_k)` → vector similarity search
- `sync()` → re-index all documents (used after nightly pipeline)

### [memory/procedural.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/memory/procedural.py) — 97 lines

**What**: User preferences and behavioral patterns.

**How**: YAML file (`~/.jarvis/preferences.yaml`). Simple key-value store.

**Used for**: System prompt customization — verbosity level, preferred code style, domain expertise declarations, formatting preferences.

### [memory/user_profile.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/memory/user_profile.py) — 405 lines

**What**: Adaptive user model that evolves over time.

**Tracks**:

- **Expertise levels** per domain (beginner → intermediate → expert) — inferred from query complexity
- **Verbosity preference** — calibrated from user feedback signals
- **Domain history** — which topics the user engages with most
- **Session patterns** — time-of-day preferences, session length distributions

**Used for**: Calibrating response depth ("Do not over-explain things the user already knows").

### [memory/concept_tracker.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/memory/concept_tracker.py) — 343 lines

**What**: Spaced-repetition system for research concepts.

**Algorithm**: **SM-2** (SuperMemo 2) — the same algorithm used by Anki:

- Each concept has: `easiness_factor`, `interval`, `repetitions`, `next_review`
- When a concept appears in conversation, its schedule updates
- Concepts due for review are surfaced proactively in the system prompt

**Purpose**: Passive learning. If Jarvis discussed "Riemannian geometry" 3 days ago, and SM-2 says it's due for review, the concept tracker will mention it in the `familiar_ctx` section of the system prompt, reinforcing retention.

### [memory/lightrag.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/memory/lightrag.py) — 462 lines

**What**: Entity-relation knowledge graph.

**Implementation**: `NetworkX` directed graph. Nodes are entities, edges are typed relations (e.g., `"ADHD" --treats--> "methylphenidate"`).

**Operations**:

- `add_text(text, source)` → LLM-based entity/relation extraction → graph update
- `query(query, mode)` → three retrieval modes:
  - **LOCAL**: BFS from query entities, return immediate neighborhood
  - **GLOBAL**: Community detection → summarize relevant communities
  - **HYBRID**: Both, merged via RRF
- `save_if_dirty()` → persist to disk (JSON serialization of NetworkX graph)

**Design choice**: NetworkX over Neo4j — zero infrastructure, runs in-process, sufficient for personal KB scale (<100K nodes).

---

## 9. Retrieval Engine

The retrieval pipeline is the most algorithmically dense part of the system.

### [retrieval/engine.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/retrieval/engine.py) — 645 lines

The **orchestrator**. For each query:

1. **HyDE expansion** (§9.3) → generate hypothetical documents
2. **Parallel retrieval** across multiple sources:
   - Dense (ChromaDB vector search)
   - Sparse (BM25)
   - Knowledge graph (LightRAG)
   - External (web search, Semantic Scholar)
3. **Fusion** (§9.5) → merge ranked lists via RRF
4. **Reranking** (§9.6) → cross-encoder re-scoring
5. **CRAG validation** — Corrective RAG: check if retrieved chunks actually answer the query. If relevance score < threshold, trigger **agentic re-retrieval** (reformulate query, search again).

### [retrieval/dense.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/retrieval/dense.py) — 359 lines

**Dense vector retrieval** via ChromaDB + sentence-transformers.

**Late Chunking**: Instead of chunking *then* embedding (which loses inter-chunk context), this module:

1. Embeds the full document
2. Chunks the document
3. Each chunk's embedding is derived from the *full-document embedding* at the chunk's token positions

This preserves cross-chunk coherence. A chunk mentioning "it" retains the embedding context of what "it" refers to from a previous chunk.

**Matryoshka Embeddings**: Uses models that support variable-dimension embeddings. First-pass retrieval uses low-dimensional (256d) for speed, then re-scores candidates at full dimension (768d). This is a 2-stage funnel that's 3-5× faster than full-dimension search.

### [retrieval/sparse.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/retrieval/sparse.py) — 157 lines

**BM25** via `bm25s` (pure NumPy, 500× faster than `rank_bm25`).

- Index persisted to disk (`~/.jarvis/bm25s_index/`)
- Incremental updates: new docs → full rebuild (fast for <100K docs)
- Stopword removal, English tokenization

**Why both dense AND sparse?** Dense excels at semantic similarity ("What causes neurodegeneration?" matches "protein misfolding"). Sparse excels at exact terms ("BRCA1 mutation" must match "BRCA1", not just "cancer gene"). The fusion step (§9.5) combines both.

### [retrieval/hyde.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/retrieval/hyde.py) — 260 lines

**Hypothetical Document Expansion** — 4 strategies:

| Strategy            | What it generates                   | When used                  |
| ------------------- | ----------------------------------- | -------------------------- |
| **Title**     | A hypothetical paper title          | Academic queries           |
| **Answer**    | A hypothetical answer paragraph     | General knowledge          |
| **Step-Back** | A more general version of the query | Overly specific queries    |
| **Query2Doc** | A hypothetical document excerpt     | Complex multi-part queries |

Each strategy generates a synthetic document that is then used as the *search query* for dense retrieval. This bridges the vocabulary gap between user queries and stored documents.

### [retrieval/fusion.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/retrieval/fusion.py) — 151 lines

**Reciprocal Rank Fusion (RRF)** — merges ranked lists from different sources:

$$
\text{RRF}(d) = \sum_{r \in \text{rankers}} \frac{w_r}{k + \text{rank}_r(d)}
$$

Where $k = 60$ (standard constant) and $w_r$ is the source weight.

**Adaptive weighting**: Source weights are adjusted based on query intent:

- Science queries → boost academic sources, reduce web
- Code queries → boost KB, reduce academic
- General queries → equal weights

### [retrieval/reranker.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/retrieval/reranker.py) — 79 lines

**Cross-encoder reranking** using `BAAI/bge-reranker-v2-m3`:

- Takes top-N candidates from fusion (configurable, default 25)
- Scores each (query, document) pair with full cross-attention
- Returns top-K (default 8)

**Why not Jina?** Jina v2 reranker requires `create_position_ids_from_input_ids` which was removed in transformers 5.x. BAAI is equally accurate and stable.

### [retrieval/evidence_audit.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/retrieval/evidence_audit.py) — 770 lines

The **post-generation verification system**. After every response:

1. **Source Clustering**: Groups retrieved chunks by source identity (URL, title, DOI). Assigns stable citation indices `[1]`, `[2]`, etc.
2. **Claim Extraction**: Identifies factual claims in the response using heuristics:

   - Sentences > 48 chars with assertive verbs
   - Excludes code blocks, headers, reference lines
   - Max 8 claims per response
3. **Claim Validation**: For each claim:

   - Compute lexical support score (Jaccard + recall against chunk tokens)
   - Find best quote span (exact contiguous match → sentence overlap → excerpt)
   - Calculate **calibrated confidence**: `0.10 + 0.48×lexical + 0.24×provenance + 0.10×grounding + consensus_bonus`
   - Classify: `supported` (≥0.70 conf) | `weak` (≥0.42) | `unverified` (<0.42)
4. **Citation Coverage**: Analyzes each response paragraph:

   - Is it factual? (word count ≥ 10, contains assertive verbs, numbers/dates)
   - Does it have inline citations?
   - Coverage ratio = cited_factual / total_factual
5. **Provenance Scoring**: Sources scored by authority:

   - Academic (arxiv, doi.org, pubmed): 0.95
   - External (any URL): 0.78
   - Internal (notes, conversation): 0.55
   - Bonuses for: DOI (+0.05), verifiable URL (+0.04), year present (+0.02)

### [retrieval/source_router.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/retrieval/source_router.py) — ~6KB

Routes retrieval to the appropriate external sources based on query intent. Manages Tavily web search, Semantic Scholar API, and other connectors.

### [retrieval/semantic_scholar.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/retrieval/semantic_scholar.py) — ~7.5KB

Dedicated Semantic Scholar API client. Searches papers, fetches abstracts, citation counts, and influence metrics. Used by the nightly pipeline for academic discovery.

### [retrieval/knowledge_graph.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/retrieval/knowledge_graph.py) — ~6KB

Bridge between the retrieval engine and LightRAG. Translates retrieval queries into graph traversals.

---

## 10. Pipeline — Autonomous Knowledge Growth

### [pipeline/nightly.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/pipeline/nightly.py) — 566 lines

The **autonomous research pipeline**, triggered nightly via `launchd` or manually from the menu bar.

**5-stage pipeline**:

| Stage | Name                              | What it does                                                                                                                   |
| ----- | --------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| 1     | **Academic Discovery**      | Queries Semantic Scholar for new papers matching watchlist topics. Fetches abstracts, scores relevance, ingests top-K into KB. |
| 2     | **Web Corpus Delta**        | Crawls configured domains (`cc_domains.txt`) for new content. Fetches, chunks, embeds, stores.                               |
| 3     | **World Intelligence**      | Tavily web search for current events on watchlist topics. Ingests summaries.                                                   |
| 4     | **Obsidian Digest**         | Scans Obsidian vault for new/modified notes. Ingests into KB + knowledge graph.                                                |
| 5     | **SimRAG Self-Improvement** | Generates synthetic Q&A pairs from KB, tests retrieval, identifies failure cases (target < 15% failure rate).                  |

**RAPTOR Summarization**: Stage 2 uses recursive abstractive summarization — chunks are summarized, summaries are clustered, clusters are summarized again. This creates a hierarchical index from raw documents to high-level concepts.

**Memory Consolidation**: After all stages, the pipeline:

- Merges duplicate EDUs (cosine similarity > 0.92)
- Prunes low-confidence EDUs older than 90 days
- Updates concept tracker schedules
- Saves knowledge graph

### [pipeline/ingestion.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/pipeline/ingestion.py) — 191 lines

Document ingestion for PDFs and Markdown:

- PDF: `pymupdf` extraction → chunking → embedding → ChromaDB + BM25
- Markdown: direct chunking
- Both: entity extraction → knowledge graph update
- **Obsidian watcher**: `watchdog.FileSystemEventHandler` that auto-ingests vault changes

### [pipeline/academic.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/pipeline/academic.py) — ~8KB

Academic paper discovery. Queries multiple sources:

- Semantic Scholar API
- arXiv API
- CORE API (open access)

Filters by: recency, citation count, relevance score. Deduplicates by DOI/title.

### [pipeline/meetings.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/pipeline/meetings.py) — 390 lines

**Meeting Intelligence Pipeline** (Recall.ai-inspired):

1. **Watch** configured folders (~/Downloads, ~/Desktop) for audio files
2. **Transcribe** via Groq Whisper (`whisper-large-v3-turbo`)
3. **Extract** structured notes via LLM:
   - Title, participants, summary
   - Action items (with owners and deadlines)
   - Decisions made
   - Open questions
4. **Save** as Obsidian Markdown note (with YAML frontmatter)
5. **Ingest** transcript into KB + knowledge graph

Supports: `.m4a`, `.mp3`, `.mp4`, `.wav`, `.webm`, `.ogg`, `.aac`, `.flac` (max 500MB).

---

## 11. Generation Module

### [generation/podcast.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/generation/podcast.py) — 274 lines

**NotebookLM-style podcast generation**:

1. LLM generates a HOST/EXPERT dialogue script (15-25 segments)
2. Each segment synthesized via Kokoro TTS (different voice params per speaker)
3. WAV segments concatenated (with resampling if needed)
4. Final audio saved to `~/.jarvis/media/`

### [generation/slides.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/generation/slides.py) — 556 lines

**PPTX slide deck generation**:

1. LLM generates structured outline (JSON: title/content/two_col/quote/summary slide types)
2. `python-pptx` renders dark-themed slides (Jarvis brand colors: indigo #6366F1, cyan #22D3EE on dark #050709)
3. Fallback: Markdown outline if `python-pptx` not available
4. JSON backup always saved

### [generation/diagrams.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/generation/diagrams.py) — 206 lines

**Mermaid diagram generation**:

- 5 types: flowchart, mindmap, sequence, timeline, graph
- LLM generates raw Mermaid code (prompted to avoid markdown fences)
- `generate_all_diagrams()` runs flowchart + mindmap in parallel
- Returns Mermaid code for client-side rendering

---

## 12. Agentic Framework

The largest module by file count (~34 files, ~500KB). Implements a full coding agent.

### [agents/\_\_init\_\_.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/__init__.py) — 390 lines

Entry point. Exposes the tool registry:

- `read_file`, `write_file`, `run_command`, `search_files`
- `web_search`, `academic_search`
- `analyze_repo` (RepoGraph)
- `navigate_repo` (MCTS)
- `debate`, `council`

### [agents/loop.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/loop.py) — ~800 lines (61KB)

The **MinimalAgentLoop** — pi-agent / SWE-agent inspired:

- **Event Stream**: All agent actions logged as typed events (`ToolCall`, `ToolResult`, `Thought`, `Error`)
- **Tool execution**: sandboxed subprocess with timeout
- **Decision logging** (OpenClaw-inspired): every tool call logs rationale, alternatives considered, and outcome
- **Multi-turn**: agent can call tools iteratively until task complete or budget exhausted
- **Context management**: sliding window over event stream, prioritizing recent + high-value events

### [agents/graph_intelligence.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/graph_intelligence.py) — 756 lines

**8 capabilities in one file**:

1. **RepoGraph** — NetworkX DAG of code structure:

   - Nodes: files, classes, functions, methods
   - Edges: `contains`, `has_method`, `imports`
   - `get_context_for_file(path, hops=2)` — BFS for SWE-bench-style context selection (+32.8% resolve rate)
2. **Bottleneck Detection** — betweenness centrality:

   - High centrality = many shortest paths flow through this node
   - Identifies architectural hotspots and refactoring targets
3. **Spectral Analysis** — Laplacian eigenvalues:

   - Fiedler vector (2nd smallest eigenvalue) → natural module boundaries
   - K-way spectral clustering via first k eigenvectors
   - `algebraic_connectivity()` — low = loosely coupled modules (good!), high = monolith
4. **Git Trajectory Mining**:

   - `mine_git_history()` — parse `git log` output
   - `co_change_graph()` — files that change together (coupling detection)
   - `hotspots()` — most frequently changed files
   - `author_ownership()` — who owns which files
5. **MCTS Navigator** — UCB1-guided file exploration:

   - Tree of files/directories
   - `UCB1(node) = exploitation + c × √(ln(N) / n_i)` where c = 1.41
   - Select → Expand → Simulate (score file) → Backpropagate
   - For large repos: finds relevant files without reading everything
6. **Test Generation** — SWE-Tester style:

   - Parses source file for public symbols
   - Generates pytest skeleton with test stubs
7. **DARS-Lite** — Dynamic Action Re-Sampling:

   - Generate N candidate trajectories in parallel
   - Score each, keep top-K
   - Optionally refine with another round
8. **`analyze_codebase()`** — one-shot: builds graph, detects bottlenecks, mines git, returns structured dict.

### [agents/pantheon.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/pantheon.py) — 853 lines

**Hierarchical Multi-Domain Epistemic Simulation** — the "Council of Minds":

**Architecture (3 tiers)**:

```mermaid
graph TD
    A[Global Meta-Orchestrator<br/>Gemma 3-27B] --> B[Domain Orchestrator 1<br/>Gemma 3-12B]
    A --> C[Domain Orchestrator 2<br/>Gemma 3-12B]
    A --> D[Domain Orchestrator N<br/>Gemma 3-12B]
    B --> E[Thinker 1<br/>Gemma 3-4B]
    B --> F[Thinker 2<br/>Gemma 3-4B]
    B --> G[Thinker 3<br/>Gemma 3-4B]
    C --> H[Thinker 4]
    C --> I[Thinker 5]
    D --> J[Thinker 6]
    D --> K[Thinker 7]
```

**Flow**:

1. **Domain detection** — auto-select relevant domains from topic
2. **Intra-domain debate** — 5 persona agents per domain, 2 rounds, concurrent
3. **Belief updating** — each agent reflects and updates their position (JSON: hypothesis, concessions, open questions)
4. **Domain synthesis** — orchestrator summarizes (insights + tensions)
5. **Emergence detection** — Jaccard similarity across cross-domain agent outputs. Shared concepts > threshold = synergy signal
6. **Bridge conversations** — synergistic agents from different domains dialogue directly
7. **Global synthesis** — meta-orchestrator produces: cross-domain synthesis, emergent insights, verdict, confidence

**SOTA grounding**: MoA (Mixture of Agents), MAD (Multi-Agent Debate), Global Workspace Theory (Baars), Generative Agents (Park et al.).

### [agents/debate.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/debate.py) — 419 lines

**Structured Multi-Agent Debate** — 4 archetypes:

| Type           | Agents                        | Use case              |
| -------------- | ----------------------------- | --------------------- |
| `technical`  | Advocate, Skeptic, Pragmatist | Engineering decisions |
| `research`   | Theorist, Empiricist, Critic  | Scientific questions  |
| `business`   | Optimist, Pessimist, Analyst  | Business strategy     |
| `prediction` | Bull, Bear, Bayesian          | Forecasting           |

**Round structure**: Opening positions → Rebuttals → Moderator synthesis (Gemma 27B) → Verdict with confidence score.

### [agents/finetune.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/finetune.py) — 415 lines

**MLX LoRA Fine-tuning Pipeline**:

- Base model: `Qwen2.5-1.5B-Instruct`
- Training data: EDUs from episodic memory + high-rated conversation Q&A pairs
- LoRA config: rank=8, alpha=16, last 8 layers, lr=1e-4
- Output: ~60MB adapter, ~25 tok/s inference on M4
- Registry system tracks trained adapters with metadata

**Purpose**: Personal micro-LLM for the REFLEX tier — answers YOUR domain questions with YOUR vocabulary, zero API calls.

### [agents/connectors.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/connectors.py) — ~53KB

**OpenScale** — 13+ research source connectors:

- Semantic Scholar, arXiv, CORE, NASA ADS
- Tavily (web search), Wolfram Alpha
- Wikipedia, PubMed
- Each connector: search → parse → normalize to common schema

### [agents/personas.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/personas.py) — ~67KB

**Persona definitions** for the Pantheon engine. ~50+ historical thinkers across domains:

- 5-layer prompt per persona: identity, epistemic framework, key works, argumentation style, known positions
- Domain rosters, bridge nodes (thinkers who span domains)
- `detect_relevant_domains(topic)` — signal-word matching

### Other Agent Modules

| File                                                                                              | Size | Purpose                                             |
| ------------------------------------------------------------------------------------------------- | ---- | --------------------------------------------------- |
| [orchestration.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/orchestration.py)         | 18KB | Multi-agent task orchestration                      |
| [context.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/context.py)                     | 12KB | Context window management for agent loop            |
| [code_intelligence.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/code_intelligence.py) | 14KB | AST parsing, symbol extraction, repo mapping        |
| [checkpoint.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/checkpoint.py)               | 15KB | Agent state checkpointing/resume                    |
| [error_recovery.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/error_recovery.py)       | 18KB | Error classification + recovery strategies          |
| [cleanup.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/cleanup.py)                     | 18KB | Post-agent cleanup and artifact management          |
| [eval.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/eval.py)                           | 17KB | Agent performance evaluation                        |
| [sota_patterns.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/sota_patterns.py)         | 25KB | SOTA coding patterns (MoatlessTools, etc.)          |
| [planner.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/planner.py)                     | 10KB | Task decomposition and planning                     |
| [sub_agents.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/sub_agents.py)               | 15KB | Spawnable sub-agent definitions                     |
| [verification.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/verification.py)           | 7KB  | Output verification (tests, linting)                |
| [mcp_client.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/mcp_client.py)               | 12KB | Model Context Protocol client                       |
| [heartbeat.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/heartbeat.py)                 | 11KB | Agent liveness monitoring                           |
| [memory.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/memory.py)                       | 9KB  | Agent-specific memory (separate from system memory) |
| [resources.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/resources.py)                 | 11KB | Resource management (CPU, memory budgets)           |
| [templates.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/templates.py)                 | 8KB  | Prompt templates for agent tools                    |
| [config.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/config.py)                       | 10KB | Agent-specific configuration                        |
| [diagnostics.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/diagnostics.py)             | 7KB  | Runtime diagnostics and logging                     |
| [benchmark.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/benchmark.py)                 | 5KB  | SWE-bench style benchmarking                        |
| [languages.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/languages.py)                 | 5KB  | Language-specific tool configs                      |
| [library_discovery.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/library_discovery.py) | 7KB  | Auto-discover relevant libraries                    |
| [strategy_registry.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/strategy_registry.py) | 8KB  | Strategy selection for different task types         |
| [research_pipeline.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/research_pipeline.py) | 8KB  | Agent-driven research workflows                     |
| [project_index.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/project_index.py)         | 6KB  | Project structure indexing                          |
| [open_scale.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/agents/open_scale.py)               | 5KB  | OpenScale research tool interface                   |

---

## 13. Supporting Infrastructure

### [setup.sh](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/setup.sh) — 278 lines

Automated setup:

- Creates `~/.jarvis/` directory structure
- Sets up Python venv with all dependencies
- Configures Ollama/MLX for local inference
- Prompts for API keys → writes `.env`
- Optionally sets up SearXNG (local search engine)
- Installs `launchd` plists for auto-start + nightly pipeline

### [launchd/](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/launchd/) directory

macOS launch agents:

- `com.jarvis.main.plist` — auto-start on login
- `com.jarvis.nightly.plist` — run nightly pipeline at 3 AM

### [demo.py](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/demo.py) — 355 lines

Integration test / demonstration script. Exercises:

- RepoGraph construction + bottleneck detection
- Spectral module analysis
- Git trajectory mining
- MCTS navigation
- Event stream logging

### Documentation

- [RUNNING.md](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/RUNNING.md) — startup modes, web UI, document ingestion, API keys
- [IPHONE_SHORTCUTS.md](file:///Users/ishaanmajumdar/Desktop/ro/jarvis/IPHONE_SHORTCUTS.md) — iOS Shortcuts for remote queries via Tailscale

---

## 14. Cross-Cutting Concerns

### Data Flow: Query → Response

```mermaid
graph LR
    A[Mic] --> B[VAD<br/>Silero]
    B --> C[STT<br/>Groq/Deepgram/whisper.cpp]
    C --> D[Engine<br/>Intent + Tier]
    D --> E[Memory<br/>Recall]
    D --> F[Retrieval<br/>Dense+Sparse+Web]
    E --> G[System Prompt<br/>Builder]
    F --> G
    G --> H[Router<br/>Provider Selection]
    H --> I[LLM<br/>Stream]
    I --> J[TTS<br/>Kokoro]
    I --> K[Evidence<br/>Audit]
    I --> L[EDU<br/>Extraction]
    J --> M[Speaker]
```

### Error Resilience Philosophy

Every external dependency has a fallback:

- STT: Groq → Deepgram → whisper.cpp (local)
- LLM: Primary provider → fallback chain (3-4 deep)
- Retrieval: Dense + Sparse + Web (any subset can fail)
- TTS: Kokoro (local, no API dependency)

Circuit breakers prevent cascading failures. Rate limiters prevent quota exhaustion. Daily budgets prevent cost overruns.

### Token Economics

The tiered system is fundamentally a **token optimization strategy**:

- "What time is it?" → REFLEX → Cerebras Llama-70B → ~50 tokens, ~100ms
- "Explain attention mechanisms" → COGNITION → Groq Llama-70B → ~500 tokens, ~2s
- "Review the literature on SPD manifold learning for BCI" → DEEP_RESEARCH → Gemini 2.5 Flash → ~3000 tokens, ~8s

Without tiering, every query would cost DEEP_RESEARCH tokens. The system estimates 80%+ of queries are REFLEX, saving ~10× on token usage.

---

## 15. Known Limitations & Failure Modes

> [!WARNING]
> These are architectural limitations, not bugs.

| Issue                                      | Impact                                                        | Root Cause                                                   |
| ------------------------------------------ | ------------------------------------------------------------- | ------------------------------------------------------------ |
| **VAD sensitivity**                  | Clips short utterances or triggers on ambient noise           | Silero threshold is a single float; room acoustics vary      |
| **EDU extraction quality**           | Some extracted facts are noisy or trivial                     | Regex-based extraction, not LLM-based (latency tradeoff)     |
| **BM25 rebuild on add**              | Slight latency on document ingestion                          | `bm25s` doesn't support true incremental updates           |
| **Knowledge graph cold start**       | Graph is empty until enough text is ingested                  | Entity extraction requires LLM calls (slow for bulk)         |
| **Gemini quota limits**              | DEEP_RESEARCH may fail during heavy usage                     | Free tier has low RPM;`gemini-2.5-flash` is the bottleneck |
| **Meeting transcription 130min/day** | Groq Whisper free tier cap                                    | No local Whisper fallback for long audio (too slow on CPU)   |
| **No GPU PyAnnote**                  | Speaker labels are heuristic, not diarization                 | M-series lacks CUDA for PyAnnote                             |
| **Pantheon latency**                 | Council sessions take 15-60s                                  | N agents × M rounds × LLM calls = multiplicative latency   |
| **Single-user design**               | No auth, no multi-tenancy                                     | Designed as personal assistant, not SaaS                     |
| **NetworkX graph scale**             | Knowledge graph slows past ~100K nodes                        | In-memory graph; no distributed backend                      |
| **Late chunking memory**             | Full-document embedding requires holding entire doc in memory | Tradeoff for better retrieval quality                        |

---

> **Total files audited**: 60+ across 9 modules
> **Total LOC**: ~25,000 Python
> **Key algorithms**: SM-2, UCB1/MCTS, RRF, HyDE, CRAG, DARS, Fiedler spectral clustering, betweenness centrality, token-bucket rate limiting, circuit breaking, Matryoshka 2-stage retrieval, late chunking
> **Zero-infrastructure dependencies**: Everything runs locally except LLM API calls. No Docker, no Kubernetes, no database servers.
