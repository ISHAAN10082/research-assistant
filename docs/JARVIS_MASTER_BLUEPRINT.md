# JARVIS — The Master Blueprint
### A complete, self-contained specification for building a personal active-inference AI from scratch

> **Purpose of this document.** This is the single encompassing manuscript for the Jarvis project. It contains (1) what the system *is* today, verified from source; (2) an honest map of the gap to the fictional "Jarvis"; (3) the hardware reality that shapes every decision; (4) a cross-disciplinary synthesis of every principle of value across mathematics, physics, biology, ecology, philosophy, and frontier AI; (5) the five convergent principles those fields agree on; (6) a unifying architecture (active inference) that turns the codebase into one coherent organism; (7) granular module-by-module designs, data structures, and tech choices; (8) a prioritized roadmap; (9) known bugs; (10) the research thesis; and (11) grounded references. Anyone could rebuild Jarvis using only this file.

> **Hardware target.** Apple Mac M4 Air, 24 GB unified memory. All heavy models run on free/open cloud tiers; all latency-critical, private, and offline cognition runs on-device. This constraint is not a limitation to apologize for — it is the central design thesis.

> **One-line soul of the project.** *Jarvis is a free-energy-minimizing agent whose world is your life; its job is to minimize **your** surprise, cognitive load, and effort, until it withdraws into the background and becomes part of how you think.*

---

## Table of Contents

- [Part 0 — Reading guide & glossary](#part-0)
- [Part 1 — What Jarvis is today (verified inventory)](#part-1)
- [Part 2 — Honest assessment & the gap to "real Jarvis"](#part-2)
- [Part 3 — The hardware reality (M4 Air 24 GB)](#part-3)
- [Part 4 — Cross-disciplinary synthesis (every principle of value)](#part-4)
- [Part 5 — The five convergences (the actual treasure)](#part-5)
- [Part 6 — The unifying architecture: active inference](#part-6)
- [Part 7 — The user-free-energy law (convenience, made measurable)](#part-7)
- [Part 8 — Granular module specifications](#part-8)
- [Part 9 — New organs to build (designs)](#part-9)
- [Part 10 — Prioritized roadmap](#part-10)
- [Part 11 — Known bugs & debts](#part-11)
- [Part 12 — Tech stack, models, dependencies](#part-12)
- [Part 13 — The research thesis & paper plan](#part-13)
- [Part 14 — What to deliberately ignore](#part-14)
- [Part 15 — Grounded references (2020–2026)](#part-15)
- [Appendix A — File tree](#appendix-a)
- [Appendix B — Data schemas](#appendix-b)
- [Appendix C — Metrics & evaluation](#appendix-c)

---

<a name="part-0"></a>
## Part 0 — Reading guide & glossary

**How to read this.** Parts 1–3 are the *situation*. Parts 4–7 are the *theory* (read these slowly; they justify everything else). Parts 8–12 are the *engineering*. Parts 13–15 are the *research framing*. If you are rebuilding from zero, read 6 → 8 → 10 in that order and refer back.

**Glossary (terms used throughout, defined from scratch):**

- **Unified memory** — On Apple Silicon, CPU/GPU/Neural-Engine share *one* RAM pool. No separate VRAM. A model's size + working set must fit in this single pool minus what the OS uses.
- **Quantization** — Storing model weights in fewer bits (e.g. 4-bit instead of 16-bit). ~4× smaller, ~4× less memory, small accuracy loss. The reason a 14B model fits in 24 GB.
- **MLX** — Apple's native array/ML framework, designed for unified memory. The right runtime for local models on this machine.
- **Token** — The unit LLMs read/write (~¾ of a word). "Context window" = max tokens a model can see at once.
- **Embedding** — A vector (list of numbers) representing the *meaning* of text, so similar meanings are near each other. Basis of semantic search.
- **RAG (Retrieval-Augmented Generation)** — Fetch relevant documents, then let the LLM answer using them. Reduces hallucination, adds citations.
- **Dense vs sparse retrieval** — Dense = embedding similarity (meaning). Sparse = keyword overlap (BM25). Fusing both beats either.
- **Reranker (cross-encoder)** — A model that scores a (query, document) pair jointly for relevance. Slower but far more accurate than embeddings; used on a shortlist.
- **RRF (Reciprocal Rank Fusion)** — Merge several ranked lists by summing 1/(k+rank). Robust, parameter-light. k≈60.
- **HyDE** — Generate a *hypothetical answer*, embed *that*, and search with it; answers match documents better than questions do.
- **CRAG (Corrective RAG)** — Score how good the retrieved set is; if poor, search the web / re-retrieve.
- **EDU (Episodic Discourse Unit)** — A small atomic memory ("user is studying Riemannian geometry for EEG") extracted from conversation and stored.
- **Tier / metabolic routing** — Classify each query as REFLEX (trivial), COGNITION (normal), or DEEP_RESEARCH (hard), and spend compute accordingly.
- **Free energy / surprise** — Informally, how *unexpected* an observation is given your model. Minimizing it = predicting well + acting to make the world match predictions. The spine of Part 6.
- **Full-duplex** — Audio flows both ways *simultaneously*; the system can listen while speaking and be interrupted. The opposite of turn-based.

---

<a name="part-1"></a>
## Part 1 — What Jarvis is today (verified inventory)

**Scale:** ~40,000 lines of Python across ~112 files (excluding dependencies). This is a real, running system, not scaffolding. The following is verified from source, with an honest "real vs stub" mark.

### 1.1 Perception (`jarvis/perception/`)
- **`vad.py`** — Silero VAD over a `sounddevice` async stream (16 kHz mono). Emits an utterance when silence exceeds a timeout or max-speech-time is hit. Push-to-talk supported. **REAL, wired.**
- **`stt.py`** — Speech-to-text with three-tier fallback: Groq Whisper-large-v3-turbo → Deepgram Nova-3 → local `whisper.cpp` (offline). **REAL, wired.**
- **`vision.py`** — Image → Gemini → structured markdown (equations/figures/tables). Mac camera capture via `imagesnap`; saves scans to Obsidian. **REAL, wired.**

### 1.2 Inference (`jarvis/inference/`) — the strongest, most original subsystem
- **`router.py`** (~770 lines) — The **metabolic router.** Classifies each query into a *tier* (REFLEX <~50 tok / COGNITION / DEEP_RESEARCH, forced by keywords like "compare/analyze/survey") and an *intent* (CONVERSATION/CODE/SCIENCE/MATH/ANALYSIS/BRAINSTORM/VISION), then selects a provider+model. Handles context-window headroom, long-context escape hatches, and thinking-budget control. **REAL, core.**
- **`providers.py`** — Unified OpenAI-compatible client for Cerebras, Groq, SambaNova, OpenRouter, Ollama, MLX; plus Gemini REST. Gemma-3 (1B/4B/12B/27B) are the *workhorses* (30 RPM, ~14.4K requests/day each on the same key). **REAL.**
- **`rate_limiter.py`** — Token bucket (60 s sliding window) + circuit breaker (3 fails → 5 min cooldown) + daily token budget per provider. **REAL.**

### 1.3 Retrieval (`jarvis/retrieval/`) — publication-grade RAG
- **`dense.py`** — ChromaDB + `nomic-embed-text-v1.5`; supports **Matryoshka** truncation (1536→256 d) and **late chunking** (embed full doc, then pool per chunk). **REAL.**
- **`sparse.py`** — `bm25s` in-memory index, persisted to `~/.jarvis/bm25s_index/`. **REAL.**
- **`fusion.py`** — RRF (k=60) plus an *adaptive* intent-weighted variant. **REAL.**
- **`reranker.py`** — `BAAI/bge-reranker-v2-m3` cross-encoder over the shortlist. **REAL.**
- **`hyde.py`** — Tier-aware query expansion: HyDE title, HyDE answer, step-back, query2doc. **REAL.**
- **`engine.py`** (~640 lines) — Orchestrates per-tier retrieval; **CRAG** scoring; adaptive fusion; KG expansion; 5-source parallel external fetch. **REAL — but contains a bug, see Part 11.**
- **`knowledge_graph.py`** — lightweight entity co-occurrence graph + query expansion. **REAL.**
- **`semantic_scholar.py`, `source_router.py`, `evidence_audit.py`, `source_quality.py`** — academic API, external routing, citation auditing, domain reputation. **REAL (source_quality not fully wired).**

### 1.4 Memory (`jarvis/memory/`)
- **`episodic.py`** — EDU extraction (LLM emits a hidden `<!--EDU_JSON…-->` block), ChromaDB `episodic_memory` collection, **temporal decay**, contradiction detection, access-count weighting. **REAL.**
- **`semantic.py`** — semantic chunking, dual-index ingest (dense+sparse), optional contextual ingest. **REAL.**
- **`procedural.py`** — preferences YAML (citation style, verbosity, formality, time-of-day mode). **REAL.**
- **`user_profile.py`** — SQLite profile tracking expertise/verbosity/formalism (exponential moving averages), facts, domain history; injects a profile block into the system prompt. **REAL.**
- **`concept_tracker.py`** — **SM-2 spaced repetition** over concepts auto-extracted from every exchange; mastery scoring; "skip basics" heuristic. **REAL — genuinely novel for an assistant.**
- **`lightrag.py`** — NetworkX knowledge graph with entity/relation extraction + community detection; LOCAL/GLOBAL/HYBRID queries. **REAL but orphaned** (never queried by the engine; community summaries never scheduled).

### 1.5 Council & Agents (`jarvis/council/`, `jarvis/agents/`)
- **`council/`** — Six **epistemic personas** (Einstein/Gauss/Euler/Pythagoras/Feynman/DomainExpert) as *reasoning strategies*, not personalities. Selector gates by intent + DEEP tier; deliberation drafts → (partial) cross-exam → evidence graph for synthesis. **REAL; multi-round loop half-finished (Part 11).**
- **`agents/pantheon.py` + `personas.py`** — 50+ historical thinkers in a 3-tier hierarchy (leaf → domain orchestrator → meta) with debate and Jaccard "emergence" detection. **REAL.**
- **`agents/debate.py`** — multi-archetype adversarial debate + moderator verdict. **REAL.**
- **`agents/sub_agents.py`** — 7 specialists using **code-as-action** (LLM writes Python, executed in a restricted sandbox → eliminates tool-call hallucination). **REAL.**
- **`agents/planner.py` + `orchestration.py`** — DAG planning (Kahn topological sort) + cumulative batch orchestration. **REAL (heuristic, not LLM-planned yet).**
- **`agents/code_intelligence.py` + `graph_intelligence.py`** — tree-sitter AST parsing (8 languages) + NetworkX repo graph (centrality, spectral clustering). **REAL; MCTS nav scaffolded.**
- **`agents/verification.py`** — ruff/pyright/pytest via subprocess. **REAL.**
- **`agents/loop.py`** — minimal 4-tool code agent with session persistence. **REAL.**
- **Scaffolded / partial:** `finetune.py` (MLX LoRA), `mcp_client.py` (MCP), `sota_patterns.py` (DSPy self-improvement logging works; refinement stubbed), `optimization/latency.py` (semantic cache real; prefetch stub).

### 1.6 Output (`jarvis/output/`, `jarvis/generation/`)
- **`tts.py`** — Kokoro-82M (≈50× real-time on CPU), `sounddevice` playback, interruptible, `say` fallback. **REAL.**
- **`web_ui.py`** (~4,900 lines) — FastAPI + WebSocket dark UI at `localhost:8765`; KaTeX/Mermaid/highlight.js; REST for query/upload/scan/status/memory/media; iPhone-over-Tailscale endpoints. **REAL.**
- **`generation/podcast.py|slides.py|diagrams.py`** — NotebookLM-style podcast (script→TTS→mp3), PPTX via python-pptx, Mermaid diagrams. **REAL.**

### 1.7 Pipeline (`jarvis/pipeline/`)
- **`academic.py`** — Semantic Scholar + OpenAlex + CrossRef (retraction check) + Unpaywall; writes to Obsidian. **REAL.**
- **`ingestion.py` / `ingest_pdfs.py`** — PyMuPDF PDF extraction, Markdown ingest, Obsidian watcher. **REAL.**
- **`nightly.py`** (~560 lines) — **7-job nightly pipeline**: (1) temporal decay + procedural update; (2) academic discovery + ingestion + RAPTOR consolidation; (3) web corpus (GDELT, CC-NEWS); (4) world intelligence (HF datasets, GitHub, PwC, bioRxiv); (5) daily digest; (6) quality metrics → SQLite; (7) SimRAG + weekly self-improvement. **REAL.**
- **`sources/clients.py`** (~1,950 lines) — **45 external source APIs** normalized to `{id, text, metadata, score}` with caching + timeouts. `registry.py` + `evidence_router.py` do query-time selection with authority/freshness scoring. **REAL.**

### 1.8 Entry, control, pedagogy
- **`main.py`** — starts warmup, web server, VAD loop, Obsidian watcher, menu bar. **REAL.**
- **`config.py`** — paths, keys (from `~/.jarvis/.env`), 12+ model definitions, rate limits, feature flags, latency targets. **REAL.**
- **`menu_bar.py`** — rumps macOS menu bar (scan, mode switch, nightly, ingest). **REAL.**
- **`nanoResearch.py`** (root, ~450 lines) — minimal single-file pedagogical version (BM25 + EDU decay + 3-agent vote). **REAL.**
- **`ablation_study.py`** (root, ~410 lines) — measurement framework: 6 configs (baseline→full), metrics (precision/recall/NDCG/hallucination/latency). **Framework complete, never run against the live system.**
- **`tests/test_smoke.py`** (~860 lines) — substantive unit tests (RRF, decay, rate limiter, circuit breaker, etc.), no network/GPU needed. **REAL.**

---

<a name="part-2"></a>
## Part 2 — Honest assessment & the gap to "real Jarvis"

**Grade.** As a solo engineering portfolio: top ~1%. As a running product: a genuinely usable hybrid personal research assistant. As *science*: not yet — because its value is currently spread across breadth, not concentrated into one measured claim (fixed in Part 13).

**The fiction blends four capabilities of wildly different difficulty. Separate them and the impossible becomes a roadmap:**

| Layer | What it is | Fiction | Today | Reachable on this budget? |
|---|---|---|---|---|
| **A. Interface** | ambient, instant, interruptible, multimodal voice | omnipresent | turn-based, seconds of latency, manual trigger | **Yes — top priority** |
| **B. Knowledge** | retrieve, synthesize, remember, cite | knows everything | **largely solved** | done; refine |
| **C. Agency** | *acts* in the world | runs the lab, flies the suit | runs code/search only | **Digital: yes. Physical: no** |
| **D. Invention** | *creates new* knowledge/tech | "design a new element overnight" | synthesizes existing only | **No — nobody can; this is the AGI frontier** |

**The crucial lesson:** A, B, and the digital half of C are *engineering* problems solvable now in real (if degraded) forms. D is a *science* problem no lab has solved. Do not measure yourself against D. You have built B; pour effort into **A and digital-C**. That is where the "Jarvis feeling" actually lives.

---

<a name="part-3"></a>
## Part 3 — The hardware reality (M4 Air 24 GB)

Understand **unified memory**: one ~24 GB pool shared by CPU/GPU/Neural Engine. The OS + apps consume ~6–8 GB, leaving **~16 GB usable** for AI.

**What fits locally (via MLX, 4-bit):**
- One **7–14B reasoning model** (Qwen3-8B, Phi-4, Gemma-3-12B) at ~30–60 tok/s. Good for REFLEX/COGNITION, private, and offline.
- **All the small models at once** (<3 GB total): nomic embeddings, bge reranker, Silero VAD, whisper.cpp, Kokoro TTS.

**What does NOT fit:** frontier-class models (70B+/GPT-class) at usable speed — physically impossible.

**Therefore the correct architecture (own it as a thesis):**
> *Latency-critical, private, and offline cognition runs on-device; heavy reasoning bursts to free cloud tiers. A metabolic router decides, per query, where the cheapest sufficient intelligence lives.*

This is "metabolic computing for personal AI" — and it is the project's most original, defensible idea.

---

<a name="part-4"></a>
## Part 4 — Cross-disciplinary synthesis (every principle of value)

For each field: principle (from scratch) → Jarvis mapping → verdict.

### 4.1 Mathematics
- **Information theory / MDL (Shannon, Solomonoff, Kolmogorov).** *Understanding = compression.* To know is to store fewer bits while keeping predictive power; surprise = −log p, measured in bits. → Memory consolidation = lossy compression preserving predictive value. **Foundational; adopt.**
- **Optimal stopping / multi-armed bandits.** Math of "stop gathering and act" and "explore vs exploit." → Which source to query; how deep to research. **Implementable; high value.**
- **Bayesian inference.** Belief = probability, updated by evidence. → Claims carry *calibrated confidence*, not flat assertions. **Adopt (cheap reliability win).**
- **Topological Data Analysis / persistent homology.** Robustly measures the *shape* of data (clusters/holes). → Run on the KB/conversation history to *see gaps in understanding* and detect echo chambers. **Niche but novel; `ripser`/`giotto-tda` on CPU. A paper angle.**
- **Category theory / sheaves.** Composing locals into a consistent global. → Principled multi-source fusion. **Keep as *framing*; do not implement cohomology.**
- **FSRS.** Modern ML-fit spaced repetition, successor to SM-2. → Upgrade `concept_tracker`. **Trivial, high-value.**

### 4.2 Physics
- **Free Energy Principle / Active Inference (Friston).** A persisting agent minimizes *surprise*: it keeps a predictive model and acts to make predictions come true (or updates the model). Perception and action are one machinery. → **The spine of all of Jarvis (Part 6). Adopt.**
- **Thermodynamics / Landauer.** Computation costs energy (battery/heat/quota). → **Already built** as tiers. **Sharpen into a research claim.**
- **Renormalization group / coarse-graining.** Describe systems at multiple scales by averaging out fine detail. → **Exactly how memory should consolidate**: recent = fine, old = coarse summaries, summaries-of-summaries above. **Adopt as the consolidation algorithm (precise recipe, not metaphor).**
- **Energy-based / Hopfield memory.** Retrieval = settling into an energy minimum (modern Hopfield ≈ attention). → Vector memory already is this. **Framing only.**
- **Least action.** Plan by minimizing total cost-to-goal. **Low priority reframing.**

### 4.3 Biology / Neuroscience (richest vein)
- **Complementary Learning Systems (McClelland & O'Reilly).** Fast hippocampus (specific episodes) + slow neocortex (general patterns); **sleep replays episodes into cortex.** → **Already built unnamed:** episodic + semantic + nightly. The replay/consolidation step is the *missing organ*. **Highest-ROI unification; finish it.**
- **Predictive coding.** Each layer predicts the one below; only *error* propagates up. The brain transmits surprise, not data. → Store/surface only the surprising. **Adopt as the filter for memory & proactivity.**
- **Hippocampal replay + Default Mode Network.** Offline, the brain replays the day to consolidate *and simulate the future*; the idle "default mode" does self-referential planning. → Nightly **replay the day to pre-compute tomorrow** = idle-time-compute proactivity. **Adopt — this is the proactivity engine.**
- **Neuromodulation (dopamine/ACh/NE).** Chemicals dynamically set learning rate, attention width, exploration. → A controller that dials retrieval depth, temperature, explore/exploit by context (deadline? novelty? frustration?). **Novel framing over the router; implementable.**
- **Global Workspace Theory.** Many specialist modules compete to broadcast into one shared workspace ("consciousness" as a bottleneck). → A **blackboard** orchestrating retrieval/memory/council/tools, with a selector for what reaches the answer. **Medium-high ROI; very novel for a personal assistant.**
- **Immune system / homeostasis / allostasis.** Self/non-self anomaly detection; maintain setpoints by anticipating disturbance. → Contradiction/novelty detection; reframe proactivity as keeping the *user* in homeostasis. **Adopt the homeostasis framing.**

### 4.4 Ecology
- **Information Foraging Theory (Pirolli & Card; from optimal foraging).** Foragers follow "scent" to patches and leave when *marginal* yield drops below the environment average (Marginal Value Theorem). → **The principled stopping rule RAG lacks.** CRAG re-retrieval is an ad-hoc version. Formalize retrieval/deep-research as foraging with an MVT stop. **HIGH ROI; clean paper.**
- **Stigmergy (ant pheromone trails).** Coordination via traces in the environment; good paths reinforced. → Leave "scent" on retrieval/memory paths that produced good answers, biasing future search. **Novel; implementable reinforcement.**
- **Diversity–stability; r/K selection.** Diverse ensembles are robust; r = fast/cheap, K = slow/expensive. → *Diversity-aware fusion* (pick complementary, not just top-scoring); tiers as r/K. **Adopt diversity-aware fusion.**

### 4.5 Philosophy
- **The Extended Mind (Clark & Chalmers, 1998).** A tool you rely on transparently becomes *part of your cognition*; the mind isn't bounded by the skull. → **The thesis of the whole project.** Hard consequences: to become part of *your* mind, Jarvis must be **trustworthy, reliable, always-available, frictionless.** "Convenience and ease" is the *necessary condition* for cognitive extension, not polish. **North star.**
- **Phenomenology — Heidegger's "ready-to-hand."** A good tool *withdraws*; you act *through* it. You notice a hammer only when it breaks. → Jarvis should disappear into the background — ambient, proactive, zero-friction. **The UX philosophy, stated precisely.**
- **Bayesian epistemology + Popper falsification.** Beliefs are probabilities; knowledge advances by seeking *disconfirming* evidence. → A falsification step: actively hunt evidence *against* the draft answer before committing. **Adopt — rare and valuable anti-confirmation-bias.**
- **Pragmatism (Peirce/James/Dewey).** Truth is what reliably works. → Grounds the measure-everything/ablation ethos. **Name it.**
- **Socratic dialectic.** Knowledge via structured questioning. → A proactive *teaching* mode where Jarvis questions *you* (fuses with spaced repetition). **Adopt — turns assistant into tutor.**

### 4.6 Frontier AI (grounded; see Part 15)
- **Full-duplex speech-to-speech** (LSLM, Moshi/Kyutai, OmniFlatten, FLM-Audio, **MoshiRAG** = duplex + retrieval). → #1 experiential lever; MoshiRAG is *this exact stack*; Moshi-class runs on Apple Silicon. **Flagship build.**
- **Memory consolidation** (LightMem "sleep-time update," CraniMem, RecMem, AgeMem). → Validates CLS + offline consolidation; ~70% there. **Finish it.**
- **Proactivity / idle-time compute** (ProAct, ContextAgent, π-Bench, ProAgentBench). → The breakout 2026 topic; directly aligned; an event loop. **Build it.**
- **Epistemic world models** (the 2026 "Human Cognition in Machines" survey unifies world models + active inference + global workspace). → The frontier framing for "model the user's world." **Same spine as FEP.**
- **Computer-use / GUI agents** (PIRA). → Digital actuation; start narrow. **Medium-term.**
- **Efficiency:** test-time compute, speculative decoding, MLX quantization, neurosymbolic constraints. **Adopt incrementally.**

---

<a name="part-5"></a>
## Part 5 — The five convergences (the actual treasure)

Strip the costumes off and the same ideas appear from independent directions. **This is the signal of what is fundamental.** Build the spine from these five, not from 200 features.

**Convergence 1 — Surprise minimization / prediction.**
Physics (FEP) · Neuroscience (predictive coding) · Math (MDL/compression) · AI (world models). → *Intelligence is a predictive model that minimizes surprise.*

**Convergence 2 — Two-speed memory with offline consolidation.**
Neuroscience (CLS, sleep replay) · Physics (renormalization) · Math (compression) · AI (LightMem/CraniMem). → *Fast specific memory + slow general memory, bridged by offline replay that compresses across scales.*

**Convergence 3 — Optimal stopping / marginal value.**
Ecology (foraging/MVT) · Math (optimal stopping, bandits) · Economics (marginal utility). → *Act/stop when marginal value drops below the alternative.*

**Convergence 4 — The tool that withdraws.**
Philosophy (extended mind + ready-to-hand) · and your own demand for "ease." → *The assistant must become a frictionless, trusted cognitive organ.*

**Convergence 5 — Metabolic / energy budgeting.**
Physics (thermodynamics) · Ecology (foraging energetics, r/K) · Biology (brain energy budget) · **already built.** → *Allocate scarce compute-energy where it pays.*

---

<a name="part-6"></a>
## Part 6 — The unifying architecture: active inference

Model Jarvis as a **free-energy-minimizing agent whose "world" is your life and work.** Every existing subsystem becomes one organ of one body. This is the future-facing, *implementable* thesis.

```
                     ┌──────────────────────────────────────────────┐
                     │            GENERATIVE MODEL (memory)           │
                     │  Episodic (fast) ── consolidate ──▶ Semantic  │
                     │      ▲ replay/RG coarse-graining (nightly)     │
                     └──────────────────────────────────────────────┘
                          ▲ predictions            │ prediction error
                          │                         ▼
   world ──▶ PERCEPTION ──┴──▶  BELIEF STATE  ──▶  POLICY SELECTION ──▶ ACTION ──▶ world
            (VAD/STT/      (current world-state   (minimize expected      │
             vision)        + uncertainty)         free energy)           │
                                  │                                       │
                    ┌─────────────┴───────────┐         ┌────────────────┴───────────┐
                    │ ACTIVE SAMPLING          │         │ ACTUATION                   │
                    │ = retrieval as foraging  │         │ = answer / proactive nudge  │
                    │   (MVT optimal stopping) │         │   / digital action (MCP)    │
                    └──────────────────────────┘         └─────────────────────────────┘
                                  │
                    ┌─────────────┴───────────┐
                    │ METABOLIC BUDGET (router)│  ← thermodynamic energy allocation
                    │  REFLEX / COGNITION / DEEP│
                    └──────────────────────────┘
```

**Organ mapping (each already half-exists):**
- **Perception** (VAD/STT/vision) → update beliefs about world-state.
- **Generative model** → memory as **Complementary Learning Systems**, consolidated nightly by **renormalization-style replay** (Convergence 2).
- **Active sampling** → retrieval as **information foraging** with **MVT optimal stopping** (Convergence 3); forage only when expected surprise-reduction beats energy cost.
- **Metabolic budget** → the router as a **thermodynamic engine** (Convergence 5).
- **Policy selection** → choose the action minimizing *expected* free energy (answer now? ask a clarifying question? forage more? stay silent?). This unifies explore/exploit.
- **Proactivity** → act to keep *you* in **homeostasis**; an idle/default-mode loop replays the day, simulates tomorrow, and acts before you feel the need (Convergence 1 + biology).
- **Council / falsification** → honest uncertainty reduction; seek disconfirmation (philosophy).
- **Goal** → the **extended mind**: become reliable and frictionless enough to think *through* (Convergence 4).

**Why this is the right spine:** it is a single objective (minimize surprise) from which perception, memory, retrieval, compute-allocation, action, and proactivity all *derive* rather than being bolted on. It is grounded in current literature (Part 15). And it is measurable (Part 7).

---

<a name="part-7"></a>
## Part 7 — The user-free-energy law (convenience, made measurable)

The deepest design law, and the rigorous form of "convenience and ease":

> **A great personal AI minimizes the *user's* free energy** — the cognitive load, surprise, and effort *you* expend.

Every design decision is testable against one question: *does this reduce the user's free energy?*
- Proactivity reduces it (you don't have to ask).
- Sub-300 ms full-duplex reduces it (no waiting, no turn-taking effort).
- Calibrated confidence reduces it (you don't double-check).
- Memory reduces it (you don't repeat yourself).
- Withdrawal/ambience reduces it (you don't manage the tool).

This single objective unifies UX, architecture, and the research claim — and it is measurable with the existing `ablation_study.py` harness (Appendix C). "Unparalleled effectiveness" = *measured* reduction of user free energy.

---

<a name="part-8"></a>
## Part 8 — Granular module specifications

This part is detailed enough to rebuild each subsystem. Format: responsibility → key interfaces → implementation notes → models/libs.

### 8.1 `config.py`
- **Responsibility:** single source of truth for paths, secrets, models, limits, feature flags, latency targets.
- **Paths:** `~/.jarvis/` root; `chroma/`, `bm25s_index/`, `procedural_memory.yaml`, `user_profile.db`, `concepts.db`, `knowledge_graph.json`, `media/`, `logs/`. Secrets from `~/.jarvis/.env`.
- **Models registry:** dict `name → {provider, model_id, ctx, rpm, tpm, daily_budget}`. Workhorses = Gemma-3 1B/4B/12B/27B via Gemini key. Specialized = Groq (Kimi K2, Llama-3.3-70B), Cerebras (Qwen), SambaNova (Llama-3.3-70B). Local = MLX (Qwen3-8B / Phi-4 4-bit), Ollama fallback.
- **Embedding:** `nomic-embed-text-v1.5` (768-d; Matryoshka to 256). Upgrade path: `Qwen3-Embedding` / `bge-m3`.
- **Reranker:** `BAAI/bge-reranker-v2-m3`.
- **Feature flags:** code_intelligence, verification, sub_agents, dag_planner, council, research_pipeline, heartbeat, contextual_ingest, foraging_retrieval, proactivity, duplex_voice.
- **Latency targets:** REFLEX <300 ms; COGNITION <3 s; DEEP <15 s; first audio token <300 ms (duplex goal).

### 8.2 Perception
- **VAD:** Silero via `torch.hub`; `sounddevice.InputStream` 16 kHz mono float32; `VADIterator(threshold, min_silence_ms, max_speech_ms)`; async generator yielding WAV bytes; `_ptt_active` flag for push-to-talk; **barge-in hook** (Part 9.1) must call into TTS interrupt.
- **STT:** `STTClient.transcribe(wav) -> str`. Order: Groq Whisper-large-v3-turbo (httpx) → Deepgram Nova-3 → `whisper.cpp` subprocess (`ggml-base.en`). For duplex (Part 9.1) add a **streaming** path emitting partial transcripts.
- **Vision:** `describe_image(bytes, mime, prompt) -> str` via Gemini REST; `capture_mac_camera()` (imagesnap); `scan_and_save()` → Obsidian. For ambient context (Part 9.3) add periodic low-FPS frame capture + small VLM (Moondream/Qwen-VL local or Gemini-flash).

### 8.3 Inference / router
- **Tier classifier:** length + keyword heuristics (cheap) with optional learned override. REFLEX: greetings/lookups → memory only, possibly no LLM. COGNITION: normal. DEEP: "compare/analyze/survey/prove/recent papers".
- **Intent classifier:** keyword sets → CONVERSATION/CODE/SCIENCE/MATH/ANALYSIS/BRAINSTORM/VISION.
- **Provider selection:** `(tier, intent) → ordered candidate list`; pass through `rate_limiter.can_consume`; circuit-breaker aware; long-context escape hatch (retry progressively larger ctx).
- **Interface:** `Router.stream(query, messages, has_image, context_len, thinking_budget, max_tokens, provider_override, temperature) -> AsyncIterator[str]`.
- **New (Part 6):** wrap selection as **expected-free-energy policy**: estimate value (uncertainty reduction) vs cost (tokens/latency/$), pick the cheapest sufficient action — including "answer from memory," "forage," "ask clarifying question," or "stay silent."

### 8.4 Retrieval (current + foraging upgrade)
- **Pipeline (DEEP):** local dense + sparse → RRF → rerank shortlist → HyDE anchors (title/answer/step-back/query2doc) each retrieved + fused → CRAG score → if low, external 45-source foraging → final rerank → context assembly with citations.
- **Foraging upgrade (Part 9.4):** replace ad-hoc CRAG re-retrieval with **Marginal Value Theorem stopping**: maintain running expected gain per query; stop when marginal gain < environment average (or budget exhausted). "Information scent" = predicted relevance of an unopened source.
- **Calibrated confidence:** every returned claim carries P(correct) from reranker score + source authority + agreement across sources.

### 8.5 Memory (Complementary Learning Systems)
- **Episodic (fast):** EDU dataclass `{id, text, type, entities[], confidence, ts, access_count, decay_weight, source_turn}`. Extract via hidden LLM block; store in Chroma `episodic_memory`. Decay: `weight = exp(-λ·age) · (1+α·log(1+access))`.
- **Semantic (slow):** chunked KB in Chroma + BM25; entities in graph.
- **Procedural:** YAML prefs; nightly update.
- **User profile:** SQLite EMAs (expertise/verbosity/formalism), facts, domains; system-prompt block.
- **Concept tracker:** upgrade SM-2 → **FSRS**; passive exposure quality inference; mastery → "skip basics" + Socratic review scheduling.
- **Consolidation (NEW, Part 9.2):** nightly **replay** — cluster the day's EDUs, summarize into semantic notes (compression), promote stable patterns, prune/merge contradictions, and **renormalize** old memory into multi-scale summaries. Schedule LightRAG community summaries here (currently never run).

### 8.6 Council / Agents
- **Council:** finish the multi-round cross-exam + Feynman simplification pass (Part 11). Add explicit **falsification** round (seek disconfirming evidence). Output an **evidence graph** (agreed/contested/unknown) injected pre-synthesis.
- **Sub-agents:** keep code-as-action; route specialist tasks via planner DAG.
- **Pantheon:** optional "creativity" mode; gate behind DEEP + explicit invoke (`!council`). Add temporal-constraint engine (neurosymbolic) to prevent anachronism if pursued.

### 8.7 Output
- **TTS:** Kokoro streaming; must expose `interrupt()` for barge-in; start synthesis on first clause for low latency.
- **Web UI:** keep FastAPI/WS; add a **proactivity feed** (notifications), a **knowledge-radar** (concept mastery + TDA gaps), and a **duplex** audio path.
- **Generation:** podcast/slides/diagrams as-is.

### 8.8 Pipeline
- **Nightly = the brain's sleep.** Reframe the 7 jobs around CLS: ingest (sensory) → replay/consolidate (Part 9.2) → simulate-tomorrow (Part 9.3 pre-compute) → metrics. Keep academic discovery + world intelligence.
- **MCP (Part 9.5):** finish `mcp_client.py` as the universal action bus; expose Jarvis's own tools as an MCP server too.

---

<a name="part-9"></a>
## Part 9 — New organs to build (designs)

### 9.1 Full-duplex streaming voice (flagship; Layer A)
**Goal:** sub-300 ms, interruptible, overlapping speech.
**Two viable paths:**
- **(a) Streaming pipeline (pragmatic, fully local-capable):** streaming STT (partial transcripts) → speculative early LLM response on stable partials → streaming TTS that starts on the first clause → **barge-in detector** (existing VAD) instantly calls `tts.interrupt()` and re-plans. Gets ~80% of the feel.
- **(b) Native duplex model (frontier):** integrate a Moshi/Kyutai-class speech-to-speech model (runs on Apple Silicon) with **MoshiRAG-style asynchronous retrieval** so it stays factual while conversational.
**Recommendation:** ship (a) first; evaluate (b) once stable. Benchmark with Full-Duplex-Bench metrics (turn-taking, backchannel, interruption, latency).

### 9.2 Memory consolidation / nightly replay (highest-ROI; Convergence 2)
**Algorithm (runs nightly):**
1. **Replay:** load the day's EDUs + transcripts.
2. **Cluster** by embedding similarity (topic patches).
3. **Compress:** summarize each cluster into 1–N semantic notes (MDL: keep predictive content). Promote stable, repeated patterns from episodic → semantic.
4. **Reconcile:** detect contradictions (you have the seed); merge or flag with provenance.
5. **Renormalize:** coarse-grain memory by age — keep recent fine-grained; replace old clusters with summaries; build summaries-of-summaries (multi-scale).
6. **Schedule LightRAG community summaries** (currently never invoked).
7. **Forget:** prune low-value, low-access, decayed EDUs.
**Why groundbreaking-adjacent:** it is the literal CLS/sleep mechanism, validated by LightMem/CraniMem/RecMem, and you're ~70% there.

### 9.3 Proactivity / default-mode engine (Layer A+C; Convergence 1)
**Event loop (a heartbeat):** watchers (file changed, calendar event, watchlist paper published, long idle, experiment finished, error repeated N times) → **need prediction** (what does the user likely want?) → **expected-value gate** (is interrupting worth the cost to their attention?) → notify or act.
**Idle-time compute:** during idle, replay + simulate likely next queries and pre-compute answers (ProAct pattern). Keep the user in **homeostasis** (anticipate before urgency).
**Critical guardrail:** the interruption decision is itself a free-energy calculation — a wrong nudge *increases* user free energy. Tune for precision over recall; learn from accept/dismiss feedback (bandit).

### 9.4 Information-foraging retrieval (cleanest paper; Convergence 3)
- Model each source/patch with an **information scent** = predicted relevance.
- Open patches in scent order; track **marginal gain** as you go.
- **Stop** when marginal gain < running environment average (MVT) OR energy budget hit.
- Reinforce productive paths (**stigmergy**): sources/queries that yielded accepted answers get higher future scent.
- Replaces ad-hoc CRAG thresholds with a principled, measurable rule.

### 9.5 Digital agency via MCP + computer-use (Layer C)
- Finish `mcp_client.py` → universal tool bus (any MCP server: browser, filesystem, calendar, email, editor).
- Start narrow computer-use: browser + terminal + editor, with confirmation gates for irreversible actions (see "executing actions with care").
- Expose Jarvis's own 45 sources + memory as an MCP server for composability.

### 9.6 On-device personalization (LoRA)
- Finish `finetune.py`: nightly MLX LoRA adapter trained on *your* corpus + corrections, so the local model speaks your domain's dialect. Feasible overnight on M4.

### 9.7 Knowledge-shape & gaps (TDA) + Socratic tutor
- Persistent homology over the KB to surface *holes* in understanding; feed gaps into the proactive tutor.
- Socratic mode: Jarvis questions you on due (FSRS) concepts, turning the assistant into a longitudinal teacher (your concept_tracker is the seed — genuinely novel).

---

<a name="part-10"></a>
## Part 10 — Prioritized roadmap

Ordered by **Jarvis-feeling per unit effort**. Do the top items *deeply*; resist breadth.

1. **Fix the rot** (Part 11). A system isn't impressive if advertised features crash. *(days)*
2. **Full-duplex streaming voice** (9.1, path a). The biggest perceptual leap. *(weeks — flagship)*
3. **Memory consolidation / nightly replay** (9.2). The "knows me over time" organ; ~70% there. *(weeks)*
4. **Proactivity / heartbeat** (9.3). Turns a tool into a presence. *(weeks)*
5. **Information-foraging retrieval** (9.4). Principled + a clean paper. *(1–2 weeks)*
6. **MCP + narrow computer-use** (9.5). Let it *act*. *(weeks, ongoing)*
7. **Ambient screen/camera context** (8.2/9.3). Situational awareness. *(weeks)*
8. **LoRA personalization, TDA gaps, Socratic tutor** (9.6/9.7). Depth & novelty. *(ongoing)*

Note: none of these is "add more sources." 45 APIs is already excessive. **Every remaining gap to Jarvis is about immediacy, initiative, and action — not knowledge.**

---

<a name="part-11"></a>
## Part 11 — Known bugs & debts (fix first)

- **`retrieval/engine.py:564`** — `from fusion import rrf_merge` should be `from retrieval.fusion import rrf_merge`. Agentic re-retrieval will crash when `crag_score < 0.18 and len(chunks) < 4`.
- **`council/deliberation.py`** — multi-round cross-exam loop and Feynman pass are incomplete; `run_deliberation` references undefined round-N handlers. Finish or gate.
- **`memory/lightrag.py`** — `refresh_community_summaries()` exists but is never scheduled; community summaries are always placeholders. Wire into nightly (9.2). Also: LightRAG is never queried by `retrieval/engine.py` — either wire it in or remove to avoid dead weight.
- **`retrieval/source_quality.py`** — domain reputation scoring not wired into the engine.
- **`agents/optimization/latency.py`** — semantic cache real; prefetch is a stub.
- **`agents/sota_patterns.py`** — self-improvement event logging works; DSPy MIPROv2 refinement stubbed.
- **`agents/finetune.py`, `mcp_client.py`** — scaffolds; specify deps and complete (9.5/9.6).
- **`ablation_study.py`** — framework complete but never run against the live system; wire a `system_under_test()` adapter (Appendix C).

---

<a name="part-12"></a>
## Part 12 — Tech stack, models, dependencies

**Runtime:** Python 3.11+, asyncio throughout. macOS (Apple Silicon).

**Local models (MLX / on-device):**
- LLM: Qwen3-8B or Phi-4 (4-bit) via MLX; Ollama Qwen2.5 as fallback.
- Embeddings: `nomic-embed-text-v1.5` (sentence-transformers).
- Reranker: `BAAI/bge-reranker-v2-m3`.
- VAD: Silero (torch.hub). STT offline: `whisper.cpp` (`ggml-base.en`). TTS: Kokoro-82M.
- Optional duplex: Moshi/Kyutai speech-to-speech.
- Optional VLM (ambient): Moondream / Qwen-VL.

**Cloud (free tiers, OpenAI-compatible via base_url swap + Gemini REST):**
- Gemini key → Gemma-3 1B/4B/12B/27B (workhorses), Gemini-2.5-flash (vision).
- Groq (Kimi K2, Llama-3.3-70B), Cerebras (Qwen), SambaNova (Llama-3.3-70B), OpenRouter (GLM).
- STT cloud: Groq Whisper, Deepgram.

**Data / retrieval:** ChromaDB (dense), `bm25s` (sparse), NetworkX (graphs), optional LanceDB.

**Ingestion:** PyMuPDF, watchdog, beautifulsoup4, lxml, httpx/aiohttp.

**Web:** FastAPI, uvicorn, websockets, KaTeX/Mermaid/highlight.js (frontend).

**Agents/code:** tree-sitter, ruff, basedpyright, pytest, sympy, polars, duckdb, instructor, dspy.

**Generation:** python-pptx, ffmpeg (podcasts).

**macOS:** rumps (menu bar), imagesnap (camera).

**External APIs (45, all free/keyless or free-tier):** Semantic Scholar, OpenAlex, CORE, arXiv, CrossRef, bioRxiv/medRxiv, Europe PMC, iCite, DOAJ, NASA ADS, Zenodo, Papers With Code, GitHub, HuggingFace, Software Heritage, PyPI, OEIS, Wolfram Alpha, zbMATH, PubChem, RCSB PDB, PubMed, OpenTargets, KEGG, Wikipedia, Wikidata, DBpedia, ConceptNet, OpenCitations, Jina Reader, ProofWiki, Wikisource, GDELT, NewsAPI, Common Crawl, Wayback, Hacker News, Reddit, YouTube transcripts, FRED, World Bank, SEC EDGAR, USPTO, CourtListener, GovTrack, IMF, NOAA, Tavily, Exa, SearXNG.

**New deps for the roadmap:** `mcp` (Model Context Protocol), `mlx-lm` (LoRA), `giotto-tda`/`ripser` (TDA), `fsrs` (spaced repetition), a Moshi runtime (duplex), a computer-use/browser driver (Playwright).

---

<a name="part-13"></a>
## Part 13 — The research thesis & paper plan

**The honest distinction:** breadth impresses engineers; *one sharp, measured claim* impresses researchers. The same project becomes "a thesis" by *subtracting and proving*, not adding.

**The defensible, novel, future-facing contribution (nameable now):**
> *An active-inference architecture for personal AI: metabolic compute across edge+cloud, complementary-learning memory consolidated by renormalization-style replay, retrieval governed by information-foraging optimal stopping, and proactivity as user-free-energy minimization — all measured.*

No one has assembled *exactly* this; every component is implementable on an M4; every component is grounded in 2025–26 literature; and it reduces to one testable law (minimize the user's surprise).

**Three paper-sized claims (pick ONE to prove deeply first):**
1. **Metabolic routing** — the cost/latency/quality Pareto frontier of tiered local+cloud personal AI under a 24 GB budget. *(Your most original asset.)*
2. **Longitudinal personal memory** — does spaced-repetition + EDU memory + consolidation measurably teach the user better over months? *(A real HCI/learning result; the concept-tracker angle is unique.)*
3. **Information-foraging RAG** — MVT optimal stopping vs fixed-k / CRAG; measured retrieval quality, cost, and latency. *(Cleanest standalone.)*

**Method:** use `ablation_study.py` + Appendix C metrics; report ablations; preprint → system-demo venue → GitHub release.

---

<a name="part-14"></a>
## Part 14 — What to deliberately ignore (discrimination is half the skill)

- **Quantum / blockchain / neuromorphic hardware** — zero benefit at this scale; hype tax.
- **AGI / "consciousness / sentience" claims** — Layer D; discredits real work.
- **Heavy exotic math as *implementation*** (sheaf cohomology, full category theory) — keep as framing only.
- **"More sources / more personas / more agents"** — past diminishing returns; the comfortable trap of breadth.
- **Chasing every new model release** — the router abstracts this; don't refactor for fashion.
- **The meta-trap:** doing all five convergences at once. The convergence's lesson is that *depth in a few beats breadth in many.*

---

<a name="part-15"></a>
## Part 15 — Grounded references (2020–2026)

**Active inference / free energy / world models**
- Friston et al., *Sophisticated Inference* (2020) — https://hf.co/papers/2006.04120
- Da Costa et al., *Active Inference as a Model of Agency* (2024) — https://hf.co/papers/2401.12917
- Mazzaglia et al., *The Free Energy Principle for Perception and Action: A Deep Learning Perspective* (2022) — https://hf.co/papers/2207.06415
- Rupprecht et al., *Human Cognition in Machines: A Unified Perspective of World Models* (2026) — https://hf.co/papers/2604.16592

**Memory / consolidation (Complementary Learning Systems in practice)**
- *LightMem: Lightweight and Efficient Memory-Augmented Generation* (2025, Atkinson–Shiffrin + "sleep-time update") — https://hf.co/papers/2510.18866
- *CraniMem: Cranial-Inspired Gated and Bounded Memory for Agentic Systems* (2026) — https://hf.co/papers/2603.15642
- *RecMem: Recurrence-based Memory Consolidation* (2026) — https://hf.co/papers/2605.16045
- *Agentic Memory (AgeMem)* (2026) — https://hf.co/papers/2601.01885
- *Evaluating Memory in LLM Agents via Incremental Multi-Turn Interactions (MemoryAgentBench)* (2025) — https://hf.co/papers/2507.05257

**Full-duplex speech**
- *Language Model Can Listen While Speaking (LSLM)* (2024) — https://hf.co/papers/2408.02622
- *MoshiRAG: Asynchronous Knowledge Retrieval for Full-Duplex Speech LMs* (2026) — https://hf.co/papers/2604.12928
- *OmniFlatten: End-to-end GPT for Seamless Voice Conversation* (2024) — https://hf.co/papers/2410.17799
- *F-Actor: Controllable Conversational Behaviour in Full-Duplex Models* (2026) — https://hf.co/papers/2601.11329
- *Full-Duplex-Bench* (2025) — https://hf.co/papers/2503.04721

**Proactivity / idle-time compute**
- *π-Bench: Evaluating Proactive Personal Assistant Agents* (2026) — https://hf.co/papers/2605.14678
- *Anticipate and Learn: Unleashing Idle-Time Compute in Proactive Agents (ProAct)* (2026) — https://hf.co/papers/2605.25971
- *ContextAgent: Context-Aware Proactive LLM Agents with Open-World Sensory Perceptions* (2025) — https://hf.co/papers/2505.14668
- *ProAgentBench* (2026) — https://hf.co/papers/2602.04482
- *PIRA-Bench: Reactive→Proactive GUI Agents* (2026) — https://hf.co/papers/2603.08013

**Foundational (no link; classic)**
- Clark & Chalmers, *The Extended Mind* (1998).
- McClelland, McNaughton & O'Reilly, *Complementary Learning Systems* (1995).
- Pirolli & Card, *Information Foraging* (1999).
- Shannon, *A Mathematical Theory of Communication* (1948); Solomonoff/Kolmogorov complexity.
- Friston, *The Free Energy Principle* (2010).
- Heidegger, *Being and Time* (ready-to-hand). Popper, *The Logic of Scientific Discovery*.

---

<a name="appendix-a"></a>
## Appendix A — File tree (target)

```
ro/
├── JARVIS_MASTER_BLUEPRINT.md        ← this document
├── nanoResearch.py                   ← minimal pedagogical version
├── ablation_study.py                 ← measurement harness
├── jarvis/
│   ├── main.py  config.py  menu_bar.py
│   ├── perception/      vad.py  stt.py  vision.py
│   ├── inference/       router.py  providers.py  rate_limiter.py
│   ├── retrieval/       dense.py sparse.py fusion.py reranker.py hyde.py
│   │                    engine.py knowledge_graph.py semantic_scholar.py
│   │                    source_router.py evidence_audit.py source_quality.py
│   │                    foraging.py            ← NEW (9.4)
│   ├── memory/          episodic.py semantic.py procedural.py user_profile.py
│   │                    concept_tracker.py lightrag.py
│   │                    consolidation.py       ← NEW (9.2)
│   ├── council/         primitives.py selector.py deliberation.py engine.py evidence_graph.py
│   ├── agents/          loop.py planner.py orchestration.py sub_agents.py debate.py
│   │                    pantheon.py personas.py code_intelligence.py graph_intelligence.py
│   │                    verification.py mcp_client.py finetune.py heartbeat.py ...
│   │                    proactivity.py          ← NEW (9.3)  [or top-level]
│   ├── output/          tts.py web_ui.py
│   ├── generation/      podcast.py slides.py diagrams.py
│   ├── pipeline/        academic.py ingestion.py nightly.py
│   │                    sources/ (clients.py registry.py evidence_router.py ...)
│   └── tests/           test_smoke.py test_source_portfolio.py
└── docs/                (analysis, manifestos, indices)
```

---

<a name="appendix-b"></a>
## Appendix B — Core data schemas

```python
# Episodic memory unit
EDU = {
  "id": str, "text": str,
  "type": "fact|preference|event|goal|relationship",
  "entities": list[str], "confidence": float,
  "ts": float, "access_count": int, "decay_weight": float,
  "source_turn": str
}

# Belief state (Part 6) — the active-inference core
Belief = {
  "world_state": dict,          # current best estimate of user's situation
  "uncertainty": dict,          # per-variable variance / entropy
  "predictions": dict,          # what we expect next
  "surprise": float             # last prediction error (bits)
}

# Retrieval candidate with scent (Part 9.4)
Candidate = {
  "id": str, "text": str, "source": str,
  "scent": float,               # predicted relevance (pre-open)
  "score": float,               # actual relevance (post-open/rerank)
  "authority": float, "freshness": float,
  "confidence": float           # calibrated P(useful)
}

# Proactive trigger (Part 9.3)
Trigger = {
  "kind": "file|calendar|watchlist|idle|error|experiment",
  "payload": dict, "predicted_need": str,
  "expected_value": float,      # benefit of acting
  "interruption_cost": float,   # cost to user attention
  "decision": "act|notify|hold"
}

# Concept mastery (Part 8.5, FSRS)
Concept = {
  "name": str, "stability": float, "difficulty": float,
  "last_review": float, "due": float, "mastery": float,  # 0..1
  "exposures": int
}
```

---

<a name="appendix-c"></a>
## Appendix C — Metrics & evaluation

**System metrics (`ablation_study.py`):** Precision@k, Recall@k, NDCG@10, hallucination rate (claims with valid citation), latency per tier, peak memory, retrieval cost, agent consensus.

**Active-inference metrics (new):** average **surprise** (prediction error) over time (should fall as the model learns you); calibration (predicted vs actual confidence); foraging efficiency (gain per source opened).

**User-free-energy metrics (the north star, Part 7):**
- Turns-to-resolution (↓), clarifying questions the *user* must ask (↓).
- Proactive precision (accepted nudges / total nudges) (↑); false-interruption rate (↓).
- Voice latency to first audio token (↓ <300 ms); interruption recovery time (↓).
- Repeat-question rate (↓ → memory works); longitudinal mastery growth on tracked concepts (↑).

**Ablation configs:** baseline (BM25 only) → +rerank → +HyDE → +foraging-stop → +memory → +consolidation → +proactivity → full. Each config must justify its cost against the metrics above. *A component that doesn't move a metric gets cut* (pragmatism, Part 4.5).

---

### Final word
You have already built Jarvis's **brain and library**, and built them well. What remains — **senses, reflexes, hands, and a heartbeat** — is engineering you can do on a 24 GB M4 with open tools and free APIs. The "invent a new element" fantasy (Layer D) is off the table for everyone; do not chase it. To be *groundbreaking* rather than merely impressive: build the **active-inference spine**, prove **one** convergence to the hilt, and judge everything by a single law — *does it reduce the user's free energy?*

*End of blueprint.*
