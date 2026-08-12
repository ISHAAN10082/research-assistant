# Jarvis — Interview Defense Guide

Generated 2026-07-05 by direct code inspection (not from memory/notes). Every number below was
read out of the actual files, with file:line pointers where the source agent captured them —
verify against the live file if a line number looks off after future edits. Purpose: survive
deep technical grilling on this project without hand-waving.

Companion docs: `docs/CODEBASE_GRANULAR_MAP.md` (symbol index), `docs/CODEBASE_RUNTIME_ATLAS.md`
(older structural map). This doc is different in kind — it's runtime mechanics + numbers +
rehearsed answers, not a symbol table.

---

## 0. The one-paragraph pitch

Jarvis is a personal, always-on cognitive assistant: voice in (VAD → STT), a cost-aware LLM
router that picks cheap-fast vs. expensive-slow models per query, a hybrid retrieval stack
(dense + sparse + fusion + rerank + knowledge graph) grounding answers in your own notes and
live web sources, a multi-layer memory system (episodic facts, semantic KB, procedural
preferences, spaced-repetition concept tracking, a rolling user model), optional multi-agent
deliberation for hard questions, and voice out (TTS). It runs on your machine continuously,
not as a demo you spin up once.

---

## 1. Request lifecycle (say this fluently, in order, no notes)

1. **Perception**: mic → Silero VAD (32ms frames @ 16kHz, threshold 0.5) buffers speech until
   1.5s of silence or a 30s hard cap → STT fallback chain (Groq Whisper large-v3-turbo →
   Deepgram Nova-3 → local whisper.cpp base.en), exception-driven, no explicit offline flag.
2. **Classification** (`inference/router.py`): estimate tokens (`len(text)/4` + 4/message
   overhead), classify **intent** (CODE/SCIENCE/MATH/ANALYSIS/BRAINSTORM/CONVERSATION/VISION/
   DEFAULT) and **tier** (REFLEX ≤8 words or ≤50 tokens → memory-only, no LLM if cache hits;
   COGNITION 9–149 tokens → single LLM + retrieval; DEEP_RESEARCH ≥150 tokens or keywords like
   "compare/analyze/literature/recent papers" or has_image → full pipeline).
3. **Conversation engine** (`conversation/engine.py`) checks for slash-style commands first
   (`!debate`, `!council`, `!workflow`, `!finetune`, `!eval`, `!bench`, `!meeting`, `!podcast`,
   `!slides`, `!diagram`); otherwise proceeds with tier/intent routing.
4. **Retrieval** (`retrieval/engine.py`), scaled by tier:
   - REFLEX: dense search over episodic memory only, no external calls.
   - COGNITION: parallel dense+sparse local search (top-50 each), HyDE (answer-only, 3s
     timeout), 400ms external-source budget (max 3 sources), knowledge-graph expansion,
     CRAG scoring, adaptive RRF merge (k=60) over ~100 candidates, rerank top-15→final k.
   - DEEP_RESEARCH: same but 3x scaled, full 4-pronged HyDE (title+answer+step-back+
     query2doc), 3000ms external budget (up to 12 sources: SearXNG, Tavily, Exa, Semantic
     Scholar, NewsAPI), rerank top-50→final k.
5. **Generation**: router picks a provider from an intent-specific fallback chain, respecting
   per-provider rate limits + circuit breaker state, streams the response.
6. **Memory write-back**: EDUs (episodic distillation units) extracted from the response via
   an `<!--EDU_JSON...EDU_JSON-->` block, stored to Chroma; concept tracker updates SM-2
   spaced-repetition state; user profile nudged from linguistic signals in the query.
7. **Output**: TTS (Kokoro-82M, 24kHz, sentence-chunked) plays back, or streams to the web UI /
   iPhone client over WebSocket.

---

## 2. Inference & routing — exact numbers

**Tier thresholds** (`config.py`): `REFLEX_MAX_TOKENS=50`, `DEEP_MIN_TOKENS=150`.
Token estimate: `len(text)/4` chars-per-token heuristic, +4 tokens/message overhead.

**Provider fallback is intent-specific**, not one global chain. Examples:
- CODE → Together Qwen2.5-Coder-32B → Cerebras Large → Groq Kimi (262K ctx) → DeepSeek V3
- MATH → DeepSeek R1 → SambaNova R1-Distill-70B → Hyperbolic QwQ-32B → OpenRouter Qwen3-30B
  (reasoning/CoT models prioritized — formal math needs chain-of-thought, not just a big model)
- VISION → Gemini only (1M context, 5 RPM — deliberately reserved, not general-purpose)

**Context fitting**: `max_input = provider_ctx_limit - desired_output - headroom`, where
`headroom = clamp(0.05 * limit, 256, 4000)`.

**Rate limiter** (`inference/rate_limiter.py`) — per-provider, sliding 60s window for RPM/TPM,
daily token budget resets every 86,400s of wall-clock (not UTC midnight — a real gotcha if the
process restarts near a boundary). Budget gates: at **70%** daily spend, signal to shorten
context; at **90%**, that provider is locked to reflex-only (refuses further requests that day).

**Circuit breaker #1 — per-LLM-provider** (`inference/rate_limiter.py:106-107`): opens after
**6 consecutive failures**, 60-second cooldown. Note: the docstring at line 8 still says "3
failures → 5 min" — that's stale; the code was tightened and the comment wasn't updated. If
asked "why did you loosen it from 3 to 6," the honest answer is the threshold got tuned upward
over time (fewer false-positive opens on transient blips) and nobody went back to fix the
comment — a small real documentation-drift bug, worth admitting rather than inventing a
rationale for the stale number.

**Circuit breaker #2 — generic agent resilience** (`agents/error_recovery.py:66-68`): a
textbook three-state breaker (CLOSED→OPEN→HALF_OPEN), `failure_threshold=5`,
`success_threshold=3`, `timeout_seconds=60`. **This is a genuinely different breaker** guarding
agent task execution (sub-agents, orchestration), not LLM provider calls. If asked "you have
two circuit breakers, why," the answer is: one gates *which LLM provider to call next*
(rate_limiter.py, keyed by provider), the other gates *whether to keep retrying a failing agent
task* (error_recovery.py, keyed by operation). Different failure domains, correctly separated.

**No automatic retry within a provider** — a failure immediately falls through to the next
candidate in the chain; there's no exponential backoff *within* a single provider before moving
on (that only exists in the agent-level error_recovery breaker).

**Streaming timeouts**: first-token target 12s, idle-chunk timeout 30s (45s if `max_tokens ≥
6000`, 35s if context ≥ 32K).

---

## 3. Retrieval stack — exact numbers

**Embedding model**: `nomic-ai/nomic-embed-text-v1.5`, 768-d. Matryoshka truncation to 256-d
**is implemented as a utility function** (`embed_matryoshka()`) but **is not wired into the
main dense-search path** — the real flow is single-phase full-768-d HNSW search via ChromaDB,
then a re-scoring pass on the top candidates with dot-product similarity. If asked "so you do
Matryoshka two-phase retrieval" — the honest answer is "the utility exists, the main path
doesn't call it yet; that's a real gap, not a misrepresentation I'd want to get caught in."

**RRF fusion**: `score(d) = Σ w_s / (k + rank_s(d))`, **k = 60** (a value taken directly from
the original RRF paper's empirically-best default, not tuned in-house — good to say plainly).
Weights are intent-adaptive (e.g. code queries upweight `kb_dense`, science queries upweight
`s2`/`kb_dense`), base weights range 0.60 (memory) to 1.10 (Semantic Scholar).

**Reranker**: `BAAI/bge-reranker-v2-m3`, cross-encoder, scores up to 1024 tokens / 1024 chars
per doc. COGNITION reranks top-15→k; DEEP_RESEARCH reranks top-50→k.

**HyDE** (`retrieval/hyde.py`) is actually four distinct techniques, not one:
1. Title HyDE — hypothetical paper title (Cerebras Qwen, 40 tok)
2. Answer HyDE — hypothetical expert answer (Cerebras Qwen, 150 tok)
3. Step-back prompting — one abstracted question (Gemma3-4B, 60 tok)
4. Query2Doc — a dense reference passage (Gemma3-4B, 300 tok)

COGNITION only uses #2. DEEP_RESEARCH uses all four plus 2 query rephrasings. All run in
parallel with a hard 3s timeout per task.

**CRAG** (corrective RAG) — mean cosine similarity of query embedding vs. top-5 retrieved
chunks. Below **0.25**: boost external sources 1.1–1.3x. Below **0.15**: local KB is "very
weak," flip to web-first fusion (external boosted 1.2–1.4x, local cut to 0.2–0.6x). Below
**0.18** *and* fewer than 4 chunks: trigger **agentic re-retrieval** — decompose the query into
2-3 sub-questions via LLM, retrieve each in parallel, RRF-merge, rerank. Caveat to know cold:
this agentic re-retrieval function is implemented but **the call site is not hooked into the
main `retrieve()` path** — it must be explicitly invoked. Another real, sayable gap.

**Evidence audit** (`retrieval/evidence_audit.py`) is not academic citation-checking — it's
claim-grounding: extracts ~8 candidate claims from a generated response, finds best-matching
source chunks by token overlap, and computes a confidence score
`0.10 + 0.48·lexical_support + 0.24·provenance + 0.10·grounding_strength + consensus_bonus`.
Claims ≥0.70 are "supported," 0.42–0.70 "weak," below that "unverified." Source provenance
score: academic sources 0.95, external web 0.78, internal notes 0.55, with bonuses for
DOI/arXiv identifiers.

**LightRAG** (`memory/lightrag.py`) is a **custom reimplementation**, not the published
library — regex/heuristic entity extraction (proper nouns, CamelCase, quoted/backtick terms,
capped at 40 entities/doc), NetworkX DiGraph backend, weighted co-occurrence edges
(+0.5/co-occurrence), persisted to `~/.jarvis/knowledge_graph.json`. Three query modes mirror
the LightRAG paper: LOCAL (2-hop BFS from keyword-matched seed entities), GLOBAL (greedy
modularity community detection), HYBRID (default, 60% LOCAL + 40% GLOBAL, RRF-style merge). If
asked "did you reimplement LightRAG or use the library" — say reimplemented, and be ready to
say why (tighter integration with the rest of the retrieval stack, no extra dependency surface).

---

## 4. Memory system — exact numbers

**Episodic (EDU) extraction**: an EDU is `{text, type ∈ [fact|decision|preference|question|
contradiction|plan], entities[], confidence, supersedes}`. Parsed from an
`<!--EDU_JSON ... EDU_JSON-->` HTML-comment block in the LLM's own response. **On malformed
JSON, the parser logs at debug level and returns an empty list — silently, no retry, no user
notification.** That's a real fragility: a single bad generation loses that turn's memory
writes with no visible signal. Worth naming unprompted if asked about failure modes.

**Temporal decay**: `recency = exp(-λ · age_days)`, `λ = EDU_DECAY_LAMBDA = 0.01/day`
(config.py:303). Composite weight blends recency with access frequency:
`weight = α·recency + (1-α)·min(access_count/10, 1.0)`, `α = EDU_DECAY_ALPHA = 0.7`
(config.py:304) — i.e., recency is weighted 70%, "have I actually used this fact" 30%. Final
recall score: `base_score · (0.5 + 0.5·weight) · entity_boost` (entity match → 1.35x boost,
requested-but-absent entity → 0.92x penalty).

**Semantic (KB) chunking**: 512-token chunks, 64-token overlap, paragraph-boundary splitting
(accumulate paragraphs until the 512 threshold, then slide the window using the tail of the
previous chunk — not naive fixed-token slicing). "Late chunking" (embed using full-document
context, then mean-pool per-chunk spans) applies automatically to docs >500 chars with >1
chunk. **No explicit dedup** — re-ingesting a source relies on upsert-by-deterministic-ID
(MD5 of source+index), not embedding-similarity dedup.

**Procedural memory**: a YAML file with `preferences` (citation style, response length,
formalism 0–1, code language), a `vocabulary.preferred` list, and time-of-day `patterns`
(morning/afternoon/evening mode hints). Updated weekly from EDU keyword counts — genuinely
just keyword heuristics (`"code"/"implement"` vs `"paper"/"research"`), no LLM call for this
particular update. Be ready to say this one is deliberately cheap/heuristic, not a design
oversight — it runs weekly, on a low-value signal, and doesn't need model-grade precision.

**Concept tracker** — real **SM-2 spaced repetition** (the Anki algorithm), not a toy: fields
`repetitions, easiness_factor (init 2.5, floor 1.3), interval_days, next_review`. Quality
(0–5) inferred heuristically from how the concept was used in-query (used correctly → 4,
explicitly asked "what is X" → 2, passive mention → 3). EF update on success:
`ef = max(1.3, ef + 0.1 - (5-q)(0.08 + (5-q)·0.02))`; on failure (q<3): reset repetitions,
`ef -= 0.2`. Mastery: `mastery += 0.05 · q/5 · (1 - mastery·0.5)` — diminishing returns near 1.0.
Mastery bands: novice <0.30, familiar <0.60, expert ≥0.85.

**User profile**: four rolling 0–1 traits (`expertise, verbosity, formalism, satisfaction`),
each seeded at 0.5, updated via exponential-moving-average "nudges" after every query — keyword
signals (`_VERBOSITY_UP/DOWN`, `_FORMAL_UP/DOWN` word lists), sentence length/word length as an
expertise proxy, explicit thumbs up/down (strength 0.25–0.3). Thumbs-down additionally nudges
verbosity down 0.5·0.1 — "if they disliked it, assume it was too long" is the modeled
assumption; be ready to defend or critique that assumption if pushed (it's a real, arguable
design choice: dislikes could mean wrong, not long).

---

## 5. Conversation engine + the agent/council/pantheon cluster (the part most likely to get you accused of scope creep)

This is where a sharp interviewer will push hardest — you have four things that all sound like
"multi-agent reasoning." Here's the actual differentiation, verified in code, not just claimed:

| Subsystem | Retrieval grounded? | Personas | Structure | Triggered by |
|---|---|---|---|---|
| `agents/sub_agents.py` | N/A — it *executes*, doesn't deliberate | 7 specialist roles (research/architect/code/review/math/data/doc) | Code-as-action loop: LLM writes Python, sandbox runs it, result feeds back, ≤20-50 iterations | Task decomposition inside `orchestration.py`/`planner.py` |
| `agents/debate.py` | **No** — pure LLM reasoning, no retrieval | Built-in roles per archetype (Advocate/Skeptic/Pragmatist, etc.) | 2-3 rounds, opening→rebuttal, Gemma3-27B moderator synthesizes a verdict + confidence | `!debate <topic>` |
| `council/deliberation.py` | **Yes** — retrieved chunks passed to every persona | 6 fixed epistemic *primitives* (Einstein=thought experiment, Gauss=proof, Euler=algorithm, Pythagoras=geometry, Feynman=simplification/critic, Domain Expert) | Round 0 independent drafts → Round 1 cross-exam **with citations masked** (agents see peers' reasoning, not sources, to prevent anchoring) → Feynman pass flags jargon/unknowns → structured as an evidence graph (agreed/contested/unknown claims) | `!council <topic>`, DEEP_RESEARCH tier only |
| `agents/pantheon.py` | Yes, hierarchically | 50+ historical-thinker personas across 12 domains | 3 tiers: leaf personas (Gemma3-4B, 22+ parallel) → domain synthesis (12B) → global cross-domain emergence detection via an O-information-style synergy metric (27B, single call) | Heavier `!council` mode when cross-domain synthesis is warranted |

**The one-sentence defense, memorize this**: *debate reasons without retrieval — it's testing
argument quality; council reasons with retrieval and masks citations — it's testing epistemic
convergence while preventing anchoring bias; pantheon is council generalized to multiple
domains with an explicit cross-domain emergence-detection tier on top. They solve different
problems and none of them call each other.*

`agents/orchestration.py` (phase-based batch: PLANNING→FOUNDATION→IMPLEMENTATION→
INTEGRATION→TESTING→VERIFICATION, cumulative context injection between phases) vs.
`agents/planner.py` (arbitrary-dependency DAG, Kahn's-algorithm topological execution,
artifact-passing between tasks) are **two different task-scheduling models**, not duplicates —
phase batching assumes a linear pipeline shape; the DAG planner assumes arbitrary dependencies.
Code falls back from DAG to batch orchestration if the planner path isn't available for a task.

`agents/error_recovery.py` and `agents/checkpoint.py` are cross-cutting infrastructure (used by
everything above), not peer subsystems: error_recovery is the generic retry/circuit-breaker/
dead-letter-queue layer; checkpoint is an atomic-write-with-undo layer for any code-agent file
edit (gzip-compresses checkpoints >10KB, auto-prunes after 7 days or 1000 checkpoints/file).

**`conversation/engine.py` is the actual switchboard** — it's the only thing that decides
*which* of these gets invoked (via slash-command detection first, then tier/intent
classification), and none of the subsystems call each other directly. If you can say that one
sentence with total confidence, you've defused the single scariest question in this whole
project.

---

## 6. Perception, output, pipeline — exact numbers

- **VAD**: Silero VAD via `torch.hub`, 16kHz, **exactly 32ms/512-sample frames** (comment in
  code notes 64/96ms frame sizes fail — `VADIterator` requires exactly 512 samples), threshold
  0.5, 1.5s silence → end of utterance, 30s hard cap, requires >3 buffered chunks before
  emitting (filters out noise blips).
- **STT chain**: Groq Whisper-large-v3-turbo (~3% WER, <500ms) → Deepgram Nova-3 (~3% WER) →
  local whisper.cpp base.en (~4% WER, CPU). Pure exception-driven fallthrough — no explicit
  offline toggle drives this chain; a missing API key or a raised exception is what triggers
  the next tier.
- **Vision**: Gemini 2.5 Flash (config key is misleadingly named `gemini_pro` but maps to
  `gemini-2.5-flash` — know this if asked "which model," don't just repeat the config key name),
  temperature 0.1, 4096 max tokens, triggered by ⌥S hotkey → `imagesnap` camera capture (0.5s
  warmup, 10s timeout) → Markdown+LaTeX extraction → saved to Obsidian with frontmatter.
- **TTS**: Kokoro-82M, 24kHz output, voice `af_heart`, sentence-boundary chunking via
  punctuation regex, macOS `say` as a fallback if Kokoro fails to load.
- **Web UI**: 27 distinct FastAPI routes (chat page, `/ws` bidirectional stream, `/ws/agent`,
  query/scan/ingest/transcribe endpoints, podcast/slides generation, session
  list/get/delete/export, Obsidian save, user profile + rating, concept lookup, provider
  health, PWA manifest + QR code for phone pairing). No separate iPhone API layer — the phone
  shares `/ws` and a dedicated `/scan` upload endpoint; **the `/scan` endpoint trusts the
  origin implicitly with no auth layer** — a real gap to name if asked about security posture,
  since this is only safe because it's bound to a private Tailscale network, not because it's
  actually authenticated.
- **Nightly pipeline** (2 AM daily): 7 jobs — (1) memory consolidation + procedural update,
  Sundays only; (2) academic discovery (Semantic Scholar + OpenAlex + CrossRef + Unpaywall,
  RAPTOR consolidation, KG rebuild); (3) web corpus delta (GDELT + Common Crawl, MinHash dedup);
  (4) world intelligence (HF datasets, GitHub trending, Papers-with-Code, bioRxiv); (5) daily
  digest note to Obsidian; (6) quality metrics to SQLite; (7) SimRAG self-test — re-runs 10
  sampled EDUs as retrieval queries, alerts if **failure rate > 15%**, Sundays only. Known
  stub: the `new_papers` metric in job 6 is hardcoded to 0 with a comment "filled by job 2" —
  it isn't actually wired up. Say this plainly if asked to walk through the metrics job.
- **Academic pipeline**: 4 real, live API integrations (Semantic Scholar keyword search 30-day
  window; OpenAlex concept-based search via Wikidata IDs, 7-day window, open-access filter;
  CrossRef retraction-flag lookup by DOI; Unpaywall OA-PDF resolution). Dedup by
  paperId→DOI→title-prefix. No ranking here — ranking happens downstream at retrieval time via
  the shared reranker.
- **`pipeline/sources/` is a newer, general-purpose layer** (15-domain registry, tiered
  INGEST/REALTIME/ONDEMAND sourcing, health-gated adaptive source-quality tracking, 20+ fetch
  clients from arXiv to Wolfram Alpha to Reddit/HN) that **supersedes** the narrower,
  paper-only `pipeline/academic.py` for query-time use — academic.py still exists because
  nightly job 2 was written first and never migrated. That's a legitimate, sayable answer to
  "why do you have two source-fetching systems": one predates the other and the newer one
  hasn't fully replaced it yet.

---

## 7. The hardest questions — rehearsed answers

**"How much of this did an AI write?"**
Most of the code was written with heavy AI assistance — at this pace and volume, claiming
otherwise wouldn't survive five minutes of questions. My contribution was the architecture
decisions (why tiered routing, why hybrid retrieval, why masked-citation deliberation instead
of open debate), reviewing and rejecting generated code that didn't fit, diagnosing failures in
a live system that ran for months, and the judgment calls behind every number in this document.
Ask me to justify any specific constant and I can.

**"Why no git history for 42,000 lines of code?"**
Fair criticism, no defense — I iterated by overwriting files directly instead of committing.
It's the single thing I'd fix first; I should have had real commit history from day one, and
I'm initializing it now going forward.

**"Why does a personal assistant need a council, a pantheon, AND a debate system?"**
Give the one-sentence answer from Section 5 verbatim, then optionally the specific case each
one covers (debate = adversarial stress-test with no retrieval; council = grounded epistemic
synthesis with anti-anchoring citation masking; pantheon = the same thing generalized across
domains, with an explicit synergy-detection layer). If pressed further: "is this overbuilt for
what it needs to do" is a fair challenge — the honest answer is these were built to explore the
idea, not because daily usage demands all three; REFLEX/COGNITION tiers never touch any of them,
only DEEP_RESEARCH does, so the cost/complexity is gated behind the rare, expensive tier.

**"Your own April analysis said you needed more simplicity and published ablations. What
happened?"**
I diagnosed it correctly and then didn't act on it — `agents/` grew from a plan into 40 files
in the four months after that analysis, in the opposite direction. That's a real inconsistency
in my own discipline, not something I'd try to spin. If asked what I'd do differently: freeze
feature growth, actually run the ablation harness that already exists (`ablation_study.py`),
and get real before/after numbers before adding the next subsystem.

**"Walk me through a bug you actually hit in production."**
Prepare one real, specific incident before the interview — ideally: the EDU silent-parse-failure
behavior (Section 4) is a good candidate since it's a genuine, nameable bug class that's easy to
reason about live: "a malformed EDU JSON block silently drops that turn's memory writes with no
error surfaced — I found this because sessions occasionally 'forgot' something I'd just told it,
traced it to the regex parser swallowing a JSONDecodeError at debug level." Have your own real
war story ready in the same shape — this document can't fabricate one for you.

**"What's actually measured vs. claimed?"**
Be honest about the gap: source-quality EMA tracking exists (`source_quality.py`) but isn't
wired into fusion scoring yet; the SimRAG nightly self-test gives one real, running quality
signal (retrieval failure rate, alert at >15%); the ablation framework exists but was never
executed. Don't claim more rigor than the 15%-threshold SimRAG number and the EMA-tracked
per-domain source quality scores — those are the two real, running measurements you have.

---

## 8. Known gaps to volunteer, not hide (all verified in code, not guessed)

- Zero version control on the whole project.
- Matryoshka embeddings: utility exists, not on the main retrieval path.
- Agentic re-retrieval: implemented, not wired into the default `retrieve()` call.
- Source-quality EMA matrix: tracked, not yet used to boost fusion scores.
- `new_papers` nightly metric: hardcoded 0, never actually populated.
- `/scan` endpoint: no auth layer, safe only because it's Tailscale-private.
- EDU extraction: silent failure on malformed JSON, no retry or user-visible signal.
- Stale docstring in `rate_limiter.py` (says 3 failures/5min, code says 6 failures/60s).
- Semantic KB dedup: upsert-by-ID only, no embedding-similarity dedup for near-duplicate content.
- The April ablation/manifesto plan was written once and never executed or revisited.

Naming these unprompted, once, early, reads as engineering maturity. Being caught not knowing
them reads as the opposite. Pick two or three to mention proactively if asked "what would you
improve" — don't dump the whole list unprompted, that reads as apologizing rather than knowing.
