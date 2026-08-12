# Jarvis: Making the Chat Path Impeccable

**Working plan — August 2026**

Consolidated from a code audit of the live system, two external critiques (partly wrong), and cross-domain research. The goal for this pass is one thing: **beat frontier chat models on time-to-first-token while doing strictly more work than they do.** Voice is deferred.

> Every line number in this document was verified against the code on 2026-08-11. Timings are configured ceilings read from source, **not measured medians** — step 00 replaces them with real numbers.

| | |
|---|---|
| TTFT today · COGNITION | **4–6 s** |
| TTFT today · cold start | **+ up to 18 s** (race, see step 02) |
| Target | **150–500 ms** |
| Bar to beat (ChatGPT/Claude) | 300–800 ms |

---

## 0. The real diagnosis: unconnected engineering

Before the details — this is the pattern that actually explains the codebase, and it is not "over-engineering."

**Working subsystems are repeatedly built, exported, and never called.**

| Subsystem | LOC | Status |
|---|---|---|
| `ConnectionPool` (`agents/optimization/latency.py:126`) | ~48 | Fully implemented, instantiated at `:173`, exported — **never called anywhere** |
| `RequestPrefetcher` (`latency.py:368`) | ~38 | Instantiated at `:406`, exported — **never called** |
| `StreamingOptimizer` (`latency.py:298`) | ~64 | Instantiated at `:362`, exported — **never called** |
| `ProviderHealthMonitor` (`latency.py:227`) | ~70 | Exported — **never called** (duplicates `rate_limiter.py`'s circuit breaker) |
| `jarvis_enhanced/` | 5,177 | Compiles, three modules smoke-tested — **zero references from live code** |
| `rrf_merge` in agentic re-retrieval | — | Broken import, **has never run** |
| `analyze_async` in strategy layer | — | Method doesn't exist, **has never run** |

That's roughly 5,400 LOC of built-and-disconnected work, plus two dead code paths. **The system's problem is not that it does too much — it is that a large fraction of what it does was never plugged in, and nothing measures whether it is.**

This directly changes the plan: **before building anything, check whether it already exists unwired.** Two steps below were rewritten after discovering exactly that.

---

## 1. Correct the record first

Both critique documents contained confident, specific claims that are false. Acting on them literally would break the running system.

### ⛔ DO NOT EXECUTE

**Deleting `memory/lightrag.py` as "orphaned dead code" breaks startup and ingestion.**

It is read at query time — `conversation/engine.py:939` calls `kg.format_for_prompt()` and injects the result into the prompt — and it is also called from `main.py:85`, `pipeline/ingestion.py:66,105`, `pipeline/meetings.py:298`, and `agents/connectors.py:1058`. The claim appeared in **both** documents. It is wrong.

### Verified claims

| Claim | Status | Ground truth |
|---|---|---|
| `from fusion import rrf_merge` crash bug | **CONFIRMED** | `retrieval/engine.py:571`. Reproduced. |
| Confidence formula is hand-tuned magic numbers | **CONFIRMED** | `retrieval/evidence_audit.py:260–266`. Constants match exactly. |
| Router is keyword + length only | **CONFIRMED** | `inference/router.py:165` (`classify_tier`). |
| God objects | **CONFIRMED** | `web_ui.py` 6,008 LOC · `conversation/engine.py` 2,256 · `agents/` 34 flat files · 42,260 total. |
| SM-2 spaced repetition in use | **CONFIRMED** | `memory/concept_tracker.py:4,34–38`. FSRS is a drop-in replacement. |
| No CI anywhere | **CONFIRMED** | No `.github/` at repo root or in `jarvis/`. Only `tests/test_smoke.py` (861 LOC, has run). |
| LightRAG is orphaned | **REFUTED** | Read at query time, called from five modules. |
| Providers are hardcoded; build a pool | **REFUTED** | ~24 provider configs, token buckets, circuit breaker, daily budget, dynamic fallback chains. |
| HyDE is always-on | **REFUTED** | Tier-adaptive. COGNITION uses 1 of 4 (`retrieval/engine.py:118`); all 4 only at DEEP (`:237`). |
| `jarvis_enhanced` has "198+ personas" | **DIFFERS** | **45.** Live has **52**. 28 overlap; a straight swap loses **24** (Euler, Gauss, Riemann, Hilbert, Ramanujan, Dirac, Planck, Kahneman, Curie, Kepler…). Net new: 17. |
| 45 source connectors | **DIFFERS** | **51** `async def fetch_*` in `pipeline/sources/clients.py`. |
| Ablation harness exists but unrun | **DIFFERS** | True, but at repo root beside `jarvis/`, not inside. 411 LOC, zero results on disk. |
| `test_day1.py` smoke test | **DIFFERS** | Does not exist anywhere. |

---

## 2. Latent bugs — fix before anything else

### Bug 1 — Broken import in agentic re-retrieval
`retrieval/engine.py:571`
```python
from fusion import rrf_merge            # ✗ ModuleNotFoundError
from retrieval.fusion import rrf_merge  # ✓
```
Only `jarvis/` is on `sys.path`. Raises at *call* time, not import time. Verified by reproduction.

### Bug 2 — Missing method in the enhanced strategy layer
`jarvis_enhanced/agents/pantheon_v2.py:654` calls `self.strategy.analyze_async(...)` — **not defined anywhere**. `AncientWisdomStrategyEngine` exposes only sync methods. Fires when `include_strategy=True`.

### Bug 3 — Silent-stub fallback (fix on integration)
Every dependency in `pantheon_v2.py` loads behind `except ImportError: return stub`, returning empty dicts and no-op lambdas. A botched integration yields an empty pantheon producing plausible garbage. **Make it fail loud before wiring.**

### Bug 4 — `SemanticCache` is not semantic
`agents/optimization/latency.py:48` — class name and docstring both claim "semantic similarity, not exact match." The actual key (`:61–65`) is `sha256(lowercased.strip())`. **It is an exact-match cache.** No embeddings, no threshold. It *is* live (wired at `inference/router.py:611,624`), so behaviour is correct — only the name lies. Renaming it, or making it real, is step 06.

---

## 3. Where the time actually goes

Everything from `conversation/engine.py:654` to the LLM stream call at **line 1027** is **strictly serial**. (Line 1025 is the `emit_think_step("→","generating")` status emit; the real call is `async for chunk in self._router.stream(...)` at 1027.)

```
COGNITION time-to-first-token (worst case, warm)

├──────── retrieval 3.0s ────────┤─0.4─┤──── LightRAG 2.0s ────┤─ LLM 0.5s ─┤
                                  mem
0s                              3.0s  3.4s                   5.4s        5.9s
```

| Stage | Budget | Location |
|---|---|---|
| Cold-start warmup gate | up to **18.0 s** | `engine.py:807` (`MODEL_WAIT_S`) |
| Retrieval — COGNITION | 3.0 s | `engine.py:787` (`_RETRIEVAL_TIMEOUT`) |
| ↳ HyDE (remote LLM round trip) | cap 3.0 s | `retrieval/engine.py:118` |
| ↳ Cross-encoder rerank (`input_n=15`) | 100–300 ms | `retrieval/engine.py:192` |
| ↳ External source fan-out | inside budget | **new TLS handshake per source — see step 01b** |
| Memory recall — **blocks event loop** | 200–400 ms | `engine.py:919` |
| LightRAG | 2.0 s | `engine.py:939` |
| Multi-hop — DEEP only | 10.0 s | `engine.py:858` |
| LLM stream call | 300–800 ms | `engine.py:1027` |

Retrieval query is truncated to **80 words** (`engine.py:798`, `_RETRIEVAL_QUERY_MAX_WORDS`) — relevant to the prefetch cache key in step 03.

### Six structural problems

1. **Retrieval is a hard barrier before token 1.** Everything else is detail.
2. **Independent work runs serially.** Retrieval → memory → LightRAG don't depend on each other. `gather` turns `3.0 + 0.4 + 2.0` into `max(...)`. **~2.4 s free.**
3. **The parallelism is partly fake.** `dense_search`/`sparse_search` at `retrieval/engine.py:132–134` and `_memory_recall_bundle` at `engine.py:919` (plain `def`, called bare) are **sync calls inside async functions**. While they hold the loop, the `create_task`'d HyDE/external/S2 work *cannot progress*.
4. **No HTTP connection reuse.** 64 `aiohttp.ClientSession()` instantiations, **48 in `clients.py` alone**, each created per-request inside `async with`. Every external source fetch pays a fresh TCP + TLS handshake. aiohttp's own docs advise one session per application.
5. **HyDE is a remote LLM call on the critical path** — to improve a query, before retrieval, in order to call another LLM. RAGSmith (arXiv:2511.01386) finds its value mixed and domain-dependent.
6. **Cold-start gate can block 18 s** — a race, not a missing warm-up. See step 02.

### Verified clean (checked, no action needed)

- **Streaming is genuinely incremental.** `router.stream` yields at `:720, :749, :800`; cached replay chunks at 192 chars (`:733, :785`). Not buffered.
- **No blocking sleeps in async paths.** `time.sleep` appears only at `main.py:168, 260`, both inside dedicated daemon threads.
- **Dead-key sources short-circuit cleanly.** Pattern is `if not api_key: return []` — no wasted latency on unconfigured connectors.

---

## 4. Config and model problems

### Dead / missing keys
`GEMINI_API_KEY` is **EMPTY**. That kills six `MODELS` entries: `gemini_pro`, `gemini_flash_lite`, and all four `gemma3_*`. Config comments describe Gemma as the *"fast reflex"* tier and *"primary workhorse"* — **that entire tier is non-functional.**

`GROQ_API_KEY` is **SET**, but `config.py:91` comments `# KEY EXPIRED, update GROQ_API_KEY`. Either the comment is stale or the key is invalid. Needs a live probe — Groq matters because its TTFT is among the best available.

Also empty (all optional source keys, all guarded): `CORE_API_KEY`, `GITHUB_TOKEN`, `WOLFRAM_APP_ID`, `FRED_API_KEY`, `NEWSAPI_KEY`, `NASA_ADS_KEY`, `BIOONTOLOGY_KEY`, `LIBRARIES_IO_KEY`, `ALPHA_VANTAGE_API_KEY`, `DISGENET_KEY`, `SCITE_API_KEY`, `IEEE_API_KEY`.

### Model aliases that lie
```python
"gemma3_1b":   "gemma-4-26b-a4b-it",   # comment: "(fast reflex)"
"gemma3_4b":   "gemma-4-26b-a4b-it",   # comment: "(fast)"
"gemma3_12b":  "gemma-4-26b-a4b-it",   # comment: "(general)"
"gemini_pro":  "gemini-2.5-flash",     # not a Pro model
```
Three "different" tiers resolve to **the same 26B MoE**. If the router selects `gemma3_1b` expecting a reflex-speed model, it gets the identical model as `gemma3_12b`. The tier distinction is fictional. Either point them at genuinely different models or collapse the aliases — but don't leave the router believing it has a speed dial that isn't connected.

### Device placement (measure, don't assume)
- Embedding is pinned to **CPU** (`retrieval/dense.py:42`, deliberate: *"MPS causes issues with nomic"*). On the critical path for every query.
- Reranker (`retrieval/reranker.py:28`) specifies **no device** — `CrossEncoder` auto-selects. Unknown whether it lands on MPS or CPU. Measure in step 00.

### Local model for step 05
`MLX_MODEL = mlx-community/Phi-4-4bit` — Phi-4 is ~14B, ≈8 GB at 4-bit. Serviceable, but heavy for a *reflex* tier where the whole point is sub-200 ms.

⚠️ **Unresolved conflict:** `MEMORY.md` records the machine as **M4 Air, 16 GB**; the blueprint document says **24 GB**. This changes the step-05 model choice completely. Confirm before picking.

---

## 4b. Model upgrades — all env-var swaps

**The upgrade mechanism is already built.** `config.py:218–239` documents an embedding/reranker hierarchy driven by env vars, and `MLX_MODEL` / `MLX_BASE_URL` are env-driven too. Almost nothing below requires code changes — which is exactly what makes it worth doing in this iteration.

| Slot | Current | Upgrade to | Why | Mechanism |
|---|---|---|---|---|
| **Embedding** | `nomic-embed-text-v1.5` (~62 MTEB, 768-d, pinned to **CPU**) | `EmbeddingGemma` (68.76 MTEB, 622 MB) or `Qwen3-Embedding-0.6B` | Config's own comment claims Qwen3-Embedding gives **~13% better retrieval**. EmbeddingGemma is tiny and beats nomic outright. | `EMBED_MODEL=` env var |
| **Reranker** | `bge-reranker-v2-m3` | **`jina-reranker-v3`** | Listwise, 64 docs at once, built on Qwen3-0.6B. **81.33% Hit@1 at 188 ms** — reportedly the only top-tier reranker that hits sub-200 ms. Sits directly on your critical path. | `RERANKER_MODEL=` env var |
| **Local MLX** | `Phi-4-4bit` (~14 B, ≈8 GB) | `LFM2.5-2.6B-4bit` (8–15 GB Macs) or `Qwen3.5-4B` (256 K ctx) | Phi-4 is 3–5× too large for a reflex tier. | `MLX_MODEL=` env var |
| **MLX server** | unspecified at `localhost:8001/v1` | **Rapid-MLX** | Claims **0.08 s cached TTFT**, 4.2× faster cold start than Ollama, drop-in OpenAI-compatible. Your `MLX_BASE_URL` already points at an OpenAI-shaped local endpoint — this is a server swap, not a code change. | `MLX_BASE_URL=` env var |
| **Provider** | 13 vendors, no NVIDIA | **add NVIDIA NIM** | 40 RPM free, 100+ models (DeepSeek V4 Pro, Nemotron, Llama, Qwen), OpenAI-compatible, no credit card. Your provider layer is already a base-url-swap pool. | new `MODELS` + `RATE_LIMITS` entry |

### Ranked by impact on *this* refactor's goal

1. **Resolve the Groq key.** Groq benchmarks at **~120 ms median TTFT** — the fastest measured provider in 2026. `GROQ_API_KEY` is SET but `config.py:91` says `# KEY EXPIRED`. If it works, it is your default fast tier. If it doesn't, fixing it is the single highest-leverage action for TTFT in the entire plan.
2. **Swap the reranker to jina-reranker-v3.** On the critical path, sub-200 ms, one env var.
3. **Shrink `MLX_MODEL` + try Rapid-MLX.** This *is* step 05, and it's mostly config.
4. **Fix `GEMINI_API_KEY`** — restores six dead `MODELS` entries.
5. **Add NVIDIA NIM** — free breadth, ~20 lines of config.
6. **Upgrade the embedding model** — best quality gain, but the only item with real cost: changing `EMBED_MODEL` **requires re-embedding the whole KB** (`python -m jarvis.pipeline.reembed`). One-time batch job, off the critical path. Do it last, and only after step 00 gives you a retrieval baseline to compare against.

### Side benefit worth testing
Embedding is pinned to CPU at `retrieval/dense.py:42` with the comment *"MPS causes issues with nomic."* That constraint is **nomic-specific**. A different embedding model may run fine on MPS — which would turn a quality upgrade into a latency win at the same time. Worth a 20-minute test.

### Config bug found while checking this
`config.py:245` sets `RERANK_INPUT_N = 50`, but `retrieval/engine.py:192` hardcodes `input_n=15` on the COGNITION path. **The config value is ignored.** Whoever tunes `RERANK_INPUT_N` expecting it to apply will be confused. Either honour the config or delete the constant.

---

## 5. The idea that wins

You can't beat ChatGPT by doing the same work faster — you're doing strictly more work. You beat it by **starting before it does.**

ChatGPT begins working when you press Enter. **Jarvis should begin on your third word.**

You type for 2–5 seconds. That is dead server time, and it happens to be almost exactly the retrieval budget you need to hide. Debounce keystrokes over the WebSocket already at `/ws` (`output/web_ui.py:2742`), fire retrieval on the partial, cache by prefix. On Enter, check whether the final query is close enough to the prefetched one — nomic embeddings are already in-process. If yes, **context is already assembled.**

Time-to-first-token collapses to the LLM call alone.

The second-order effect matters more: **once work is off the critical path, speed and quality stop trading against each other.** Today every quality improvement costs latency. After this, retrieval can get slower and better for free.

---

## 6. The plan

### Phase A — Instrument and de-risk

#### 00 · Baseline timings — ✅ DONE (2026-08-12)
~20 real end-to-end timings, broken out per stage. Include: reranker device, embed latency, external fan-out tail, and whether `GROQ_API_KEY` actually authenticates. Everything below is measured against this.
- **Effort:** 1 hour · **Delta:** none — this is the ruler

**Results — measured against live `~/.jarvis` KB (1265 KG entities, real Chroma+BM25 index), real venv:**

| Stage | Assumed (ceiling) | Measured (median, n=5) | Verdict |
|---|---|---|---|
| `GROQ_API_KEY` | "ambiguous" | **Dead.** Live probe → `401 invalid_api_key`. | Comment was correct, not stale. |
| Embed (CPU pin) | — | **49 ms** / query, warm | Not a bottleneck. CPU pin is fine as-is. |
| Reranker device | "unknown" | **`mps:0`** (auto-selected onto GPU) | Resolved — it's on GPU already. |
| Reranker latency, `input_n=15` | 100–300 ms | **507 ms** (range 420–917) | **2–3× over the assumed budget.** |
| `retrieve()` full COGNITION run | 3.0 s (the *timeout*, not a measurement) | **6.14 s** (range 5.0–8.3 s) | **Retrieval overruns its own timeout by >2×, every call.** In production this is silently cut at `asyncio.wait_for(timeout=3.0)` and returns partial results on every single COGNITION query — not an edge case. |
| Memory recall | 200–400 ms | **222 ms** | Matches assumption. |
| LightRAG `format_for_prompt` | 2.0 s (ceiling) | **2.4 ms** warm (one cold call at 66 ms) | **~1000× faster than the assumed ceiling. Not a bottleneck at all** — the 2.0s budget in the timing diagram is pure headroom, never spent. |
| HyDE (Cerebras) | mixed value (RAGSmith) | **0 hits, 429 rate-limit errors** under back-to-back queries | Confirms fragility; supports demoting to DEEP_RESEARCH-only (step 04). |
| External source fan-out | inside budget | **0 hits** across all 5 test queries despite sources being selected | Unresolved — plausibly an artifact of the Cerebras 429s cascading (HyDE failure → degraded query) or of rapid-fire test queries tripping other providers' rate limits too. Needs a slower, isolated re-run before treating as a real bug. |

**Revised mental model for the rest of this plan:** the timing diagram in §3 (`retrieval 3.0s │ mem 0.4 │ LightRAG 2.0s │ LLM 0.5s`) used *ceilings*, and the ceilings were misleading in both directions — retrieval is actually the whole story (6.1s, capped to 3.0s in practice) and LightRAG is noise (2ms, not 2s). Step 01's `gather()` win is smaller than `2.4s` on paper suggested, because LightRAG was never actually costing 2.0s to overlap. **The real lever is retrieval's internal 6.1s, not the serial layering.** Steps 01b (connection pooling) and 04 (drop HyDE) both attack pieces of that 6.1s directly and now look higher-leverage than the gather() alone.

#### 01 · Parallelize the independent stages — ✅ DONE (2026-08-12)
One `asyncio.gather` across retrieval + memory + LightRAG at `engine.py:829–945`. Pushed `_memory_recall_bundle` and the three sync searches (`retrieval/engine.py:132–134`) into `run_in_executor`. (`profile` was scoped out — see note below.)
- **Effort:** half day · **Delta:** −2.4 s (plan estimate) → **corrected to ~−0.2s** after step 00's real numbers (LightRAG was never 2.0s) · **Risk:** low, no behavior change — **revised: not risk-free, see finding below**

**Implementation notes:**
- `profile` context (`_infer_domain` + `to_system_prompt_block`) was **not** added to the gather — it's pure in-memory logic (µs-scale), so wrapping it in `run_in_executor` would add thread-handoff overhead for zero benefit. Left as a plain synchronous call.
- LightRAG stays chained *after* memory inside one combined closure (`_run_memory_and_kg`) rather than joining the top-level gather directly, because it depends on `memory_graph_terms` for query enrichment. That chain then overlaps with the separate multi-second retrieval call — same net effect the plan wanted, without dropping the enrichment.

**⚠️ Finding — not in the original risk assessment:** parallelizing the three local searches exposed a real thread-safety bug, not just theoretical risk. `retrieval/dense.py`'s `get_chroma()` and `get_embed_model()` singletons were guarded with `@lru_cache(maxsize=1)`, whose CPython implementation calls the wrapped function *outside* its lock on a cache miss — it only serializes the cache read/write, not the call itself. Once two of the three local searches could run concurrently (via `run_in_executor`), two threads could race `chromadb.PersistentClient()` for the same path on first access. **Reproduced directly** (5/5 fresh-process runs): `SharedSystemClient._create_system_if_not_exists` raises `KeyError` on the losing thread. That exception was getting caught by this step's own `return_exceptions=True` and silently turned into `local_dense_hits: 0, memory_hits: 0` — i.e., **the fix as literally specified would have made the first query after every cold start silently retrieve nothing, with no error surfaced.** Fixed by replacing both `lru_cache` singletons with explicit double-checked locking (`retrieval/dense.py`). Re-verified 5/5 clean after the fix.

**Lesson for the rest of this plan:** any step that increases concurrency around a lazily-initialized singleton (embedding model, reranker, DB client, HTTP session pool in 01b) needs to check whether that singleton's init is actually safe under concurrent first call — `@lru_cache` alone does not guarantee it.

#### 01b · HTTP connection pooling — ✅ DONE (2026-08-12)
Replace per-request `aiohttp.ClientSession()` with one shared session, using `TCPConnector(limit=100, ttl_dns_cache=300)`.

**Note:** `ConnectionPool` at `latency.py:126` is `httpx`-based and targets LLM provider calls with bearer auth — confirmed not a drop-in fit, left untouched. Built a small aiohttp sibling instead: **`retrieval/http_pool.py`** — a double-checked-locked shared session (`get_shared_session()` / `close_shared_session()`) plus `pooled_session()`, a context-manager shim that's a textual drop-in for `async with aiohttp.ClientSession(...) as s:` wherever the constructor took no session-specific kwargs.

**Scope:** the codebase grew since this plan was verified — 72 `aiohttp.ClientSession()` sites exist now, not 64. Wired the pool into the three files actually on the interactive retrieval critical path: `pipeline/sources/clients.py` (54 sites), `retrieval/semantic_scholar.py` (2), `retrieval/engine.py` (4). **Deliberately left out:** `pipeline/nightly.py`, `pipeline/meetings.py`, `pipeline/academic.py`, `pipeline/sources/{news,nightly}_ingest.py` (batch/nightly jobs, not on the interactive path) and `perception/vision.py`, `perception/stt.py` (voice — deferred per this plan's own scope). `inference/providers.py`'s one site is LLM-provider traffic, same category `ConnectionPool` already targets — left alone.

**Six sites needed care, not a blind replace:** 2 passed `headers=` at session-construction time (`fetch_nasa_ads`, `fetch_sec_edgar`) and 4 passed `timeout=` at session level (`fetch_opencitations_citing/references`, `fetch_jina_url/search`) — both must move from the session constructor to the individual `.get()`/`.post()` call, since the shared session can't carry per-caller headers or a per-caller timeout. Handled each individually; the remaining 48 bare `ClientSession()` sites in `clients.py` (plus semantic_scholar's 2 and engine.py's 4) were a pure mechanical swap.

**Verified:** diffed against the pre-change version to separate real regressions from pre-existing/flaky external-API behavior — `fetch_opencitations_citing` returns 0 both before and after (its URL 404s against the current OpenCitations API, unrelated to this change); `fetch_jina_search` returns 0 both before and after (needs `JINA_API_KEY`, unset); `fetch_sec_edgar` briefly showed 0 post-change but reproduced the same 0 on a bare retry against SEC's live endpoint — transient rate-limiting from repeated test calls, not a regression (confirmed by re-running seconds later: 2/1 results). Full retrieval pipeline re-run 5x post-change: identical hit counts to pre-change (50/50/20), no crashes.
- **Effort:** half–1 day · **Delta:** removes a TLS handshake per source, inside the retrieval budget · **Risk:** low

#### 02 · Fix the cold-start race — ✅ DONE (2026-08-12)
**Warm-up already exists.** `_start_model_warmup()` (`main.py:70–106`) runs at startup (invoked `:217`) in a daemon thread and pre-loads LightRAG (`:85–87`). The 18 s gate at `engine.py:807` exists because that thread **races the first query.** So:
- Replace the 18 s block with a ~500 ms check that degrades to sparse-only rather than stalling. — **Done.** `engine.py`'s gate now waits at most 0.5s.
- Mind the escape hatches: `--no-warmup` and `JARVIS_SKIP_WARMUP` (`main.py:215`) make the gate fire far more often. — **Caught a real regression here**, see below.
- **Effort:** 1 hour · **Delta:** −18 s worst case · **Risk:** low

**Implementation:** shrinking the wait alone isn't the fix — after 0.5s, the code still calls `retrieve()`, which calls `dense_search()`, which would just block on the model-load lock added in step 01 anyway, silently reintroducing the stall one level down. The actual degrade-to-sparse-only mechanism lives in `retrieval/dense.py::dense_search()`: it now checks `embed_model_ready` at the top and returns `[]` instantly if the model isn't loaded, instead of blocking. Everything downstream (RRF merge in `retrieve()`, the memory-recall fallback) already tolerates an empty dense result and falls back to sparse/external/memory sources — so this one check is sufficient to make the whole pipeline degrade gracefully, not just the gate.

**⚠️ Regression caught before landing:** the first version of this fix made degradation *permanent* under `--no-warmup`/`JARVIS_SKIP_WARMUP` — with no warmup thread, nothing else ever calls `get_embed_model()`, so `embed_model_ready` would simply never be set and dense retrieval would stay disabled for the entire process lifetime, silently. Fixed by having `dense_search()` itself trigger a one-time background load (`_trigger_background_load()`) the first time it finds the model not ready, regardless of whether startup warmup ran. Verified directly: with `embed_model_ready` never pre-set (simulating `--no-warmup`), a cold call returns `[]` in 0.27ms and triggers the background load; polling shows the model becomes ready ~20s later on its own, and the next call returns real hits (5/5) — confirms the escape hatches self-heal instead of permanently breaking retrieval, which is what this plan's own warning was flagging as the risk.

#### 02b · Fix keys, aliases, and swap models ← *expanded, see §4b* — ⚠️ PARTIALLY DONE (2026-08-12)
Split cleanly into what's actually a config/code change I could do vs. what requires the user's own accounts/credentials:

- **Probe the Groq key** — ✅ done in step 00: **confirmed dead**, `401 invalid_api_key`. Fixing it requires logging into console.groq.com and rotating the key — **action item for the user**, not something fixable from inside the repo.
- `RERANKER_MODEL=jinaai/jina-reranker-v3` — ❌ **tested and rejected.** Turned up a bug on the way: `RERANKER_MODEL` was imported into `reranker.py` but never actually used — `_PRIMARY_MODEL` was a hardcoded literal, so this "pure env-var swap" the plan describes was **dead on arrival**, not just untested. Fixed the wiring (`retrieval/reranker.py`: `_PRIMARY_MODEL = RERANKER_MODEL`). But jina-reranker-v3 itself fails once actually loaded: sentence-transformers' `CrossEncoder` reports `score.weight` **MISSING** (randomly initialized — it would rank on an untrained head) and `model.predict()` then raises `Cannot handle batch sizes > 1 if no padding token is defined`. It's also a *listwise* reranker (64 docs at once) — architecturally incompatible with the pairwise `model.predict([(query, doc), ...])` pattern `rerank()` uses, independent of the loading failure. Took 107s just to load standalone. Not a drop-in; would need a different reranker interface, not a model-string swap. Default stays `BAAI/bge-reranker-v2-m3`, confirmed still working post-fix (mps:0, correct relative scoring on a real query).
- `MLX_MODEL=` / **Rapid-MLX** — deferred to step 05, where the RAM question below actually matters for the choice.
- Populate `GEMINI_API_KEY` — needs the user's own Google AI Studio key. **Action item for the user.**
- Collapse or repoint the three identical `gemma3_*` aliases — **kept the aliases** (renaming would touch 10+ files: `agents/config.py`, `agents/debate.py`, `agents/loop.py`, `agents/pantheon.py`, `agents/resources.py`, `agents/sub_agents.py`, `council/deliberation.py`, the `Provider` enum — all pick between `gemma3_1b/4b/12b` expecting a 4-way speed dial). There's no functional bug — Gemma 3's four real sizes were retired June 2025 and Gemma 4 only ships two, so the identical aliases are the correct mapping, not a mistake. Rewrote the misleading comments in `config.py` to say so explicitly, so nobody "fixes" the duplication later without understanding there's no distinct model to point it at.
- Add **NVIDIA NIM** — **not added.** Needs the user's own account/key, and I don't trust my knowledge of NVIDIA NIM's *current* (Aug 2026) exact model-ID strings enough to write speculative config that might silently 404 later. **Action item for the user** if they want this tier; happy to wire the config once they have a key and the model IDs from NVIDIA's current docs.
- `RERANK_INPUT_N` — ✅ fixed. COGNITION's hardcoded `input_n=15` is now a named constant (`_COGNITION_RERANK_INPUT_N`) with a comment explaining it's a deliberate latency override, not a bug; DEEP_RESEARCH's hardcoded `input_n=50` now references `config.RERANK_INPUT_N` directly instead of duplicating the number.
- **Effort:** 2–3 hours · **Delta:** restores a provider tier, cuts rerank latency, real reflex model · **Risk:** low — **revised: two of the three "just an env var" claims in this step didn't hold up** (reranker wiring was dead, and the recommended replacement doesn't work here)

**Action items for the user (not fixable from inside the repo):** rotate the Groq key at console.groq.com; get a `GEMINI_API_KEY` from Google AI Studio if the six dead `gemini_*`/`gemma3_*` entries matter; sign up for NVIDIA NIM if that tier is wanted.

#### 02c · Embedding upgrade — ⚠️ ATTEMPTED, REVERTED (2026-08-12)
`EMBED_MODEL=` EmbeddingGemma or Qwen3-Embedding-0.6B. Config's own note claims ~13% better retrieval. **Requires a full KB re-embed** — one-time, off the critical path. Also test whether the new model runs on MPS, since the CPU pin at `dense.py:42` is nomic-specific.
- **Effort:** 1 hour + re-embed runtime · **Delta:** retrieval quality, possibly latency too · **Risk:** low, but needs a step-00 baseline to prove — **revised: real risk, see incident below**

**What actually happened, in order:**
1. `python -m jarvis.pipeline.reembed` **didn't exist** (same species of gap as the missing `test_day1.py` noted in §1) — wrote it (`pipeline/reembed.py`).
2. `EmbeddingGemma` is a **gated** HuggingFace repo — needs the user's own access request + HF token. Couldn't test it. `Qwen/Qwen3-Embedding-0.6B` tested clean: loads on MPS, and once warm runs at **~35-45ms**, on par with nomic's ~45-50ms on CPU (the "side benefit" the plan hoped for is real for this candidate) — made `retrieval/dense.py`'s device selection model-aware (`_embed_device()`) instead of hardcoded CPU.
3. Set `EMBED_MODEL` in the real `~/.jarvis/.env`, backed up the live Chroma store, ran the re-embed for real.
4. **First run crashed**: MPS OOM'd trying to allocate a ~14.6GB buffer on one batch — traced to a small number of unusually long documents (`research_kb`'s longest chunk is 13,199 chars) blowing up attention memory when padded into a batch. Forced CPU for the batch job specifically (kept MPS for runtime query embedding, which is fine at query-length).
5. **Second run hung** — not slow, *hung*: 150+ minutes, 385% CPU, zero progress past the first batch of 64. Root cause not fully isolated (plausibly the same long-document padding problem manifesting as pathological rather than infinite compute on CPU's attention path for `trust_remote_code=True` Qwen3 at ~4K-token sequences), but conclusively **stuck**, not merely slow.
6. **This produced a live incident**: since `EMBED_MODEL` was already pointed at Qwen3 (1024-d) in the real `.env` while the actual stored vectors were still nomic (768-d) — the re-embed never got far enough to replace them — every dense-retrieval query during this window was silently comparing incompatible vector spaces. Directly measured `local_dense_hits: 0` and `crag_score: 0.0` on every query during the affected window. **Caught, killed the hung process, reverted `EMBED_MODEL` to nomic, verified restored** (5/5 hits on a fresh query). No data was lost — the reembed script deletes and rebuilds a collection only *after* its embedding loop fully succeeds, so the hang left `research_kb`/`episodic_memory` untouched throughout.

**Left in place:** `pipeline/reembed.py` (now exists, for whenever this is retried), `_embed_device()`'s model-aware MPS/CPU selection, a fixed `(0, 768)`-hardcoded dimension bug in `late_chunk_embed()`'s empty-input path (now reads the live model's real dimension instead of assuming nomic's). **Reverted:** `EMBED_MODEL` back to `nomic-ai/nomic-embed-text-v1.5`; the KB itself was never actually touched.

**Before retrying:** the batching needs to be redesigned, not just retried — sort documents by length before batching (avoid mixing a 13K-char outlier with short chunks in the same padded batch), and/or cap the text actually fed to the embedder at a few thousand characters (a 13K-char single "chunk" is unusually large for RAG anyway). Don't attempt this again with naive fixed-size batching.

### Phase B — The architectural win

#### 03 · Typing-time prefetch — ⚠️ BUILT, GATE FAILED FOR TYPICAL QUERIES (2026-08-12)
Debounced partial-query endpoint on `/ws`. Fire at ≥4 words after 300 ms idle; cache keyed by normalized prefix (mind the 80-word truncation at `engine.py:798`); on Enter reuse if embedding cosine clears threshold, else re-fire against a warm index.

**Check first:** `RequestPrefetcher` already exists at `latency.py:368` and is never called. — **Checked. Confirmed dead end for this use case**, not a starting point: it's built for coding-agent keyword-category matching (`"auth" → ["jwt","oauth",...]`), its `prefetch_queue` has no consumer at all, and it has nothing to do with embeddings or semantic similarity. Built the real mechanism from scratch instead.

⚠️ **Scope warning:** the WebSocket *client* JS is inlined inside `output/web_ui.py` — confirmed, touched both server and embedded frontend, verified the JS with `node --check` on the extracted `<script>` block (no way to run it in a browser here).
- **Effort:** 2–3 days · **Delta:** TTFT → LLM-call only · **Risk:** medium
- **GATE:** measure prefetch hit-rate. Under ~60%, tune debounce and threshold before building on it. — **Measured for real, and it fails the gate for typical queries. See below — this is the finding, not a placeholder.**

**Built:** server-side debounced partial handling, embedding-cosine reuse check, tier-matching, and a `stream_response(prefetched=...)` path in `conversation/engine.py` that skips its own `retrieve()` call on a hit. Verified end-to-end against the live server (real WebSocket client, real retrieval, real embeddings) — not simulated in isolation.

**Two real bugs found while measuring, not while writing:**
1. `classify_tier()` force-classifies any query ≤8 words as REFLEX *before* it checks explanatory intent (`inference/router.py:186`) — a short partial reliably gets a different tier than the eventual longer query. The original ≥4-word firing threshold guaranteed a tier mismatch on every short-to-medium query. Raised to ≥9 words (clears that boundary) on both client and server.
2. The original design cancelled and restarted the in-flight prefetch task every time a new partial arrived. Since retrieval takes ~6s median (step 00) and partials can arrive faster than that near the end of typing, the prefetch was perpetually restarted and never got a chance to finish. Now only starts a new prefetch if none is already running.

**Measured hit-rate (the actual gate) after both fixes:** ran a WebSocket client that types real queries character-by-character with a genuine cancel/reset debounce timer (mirrors the client JS) and realistic mid-sentence pauses, then measures whether the real query got `prefetch_hit: true`.
- **8 realistic 9-14 word queries (the kind actually asked in step 00's baseline): 0/8 = 0% hit rate.**
- **1 deliberately long 40-word query: 1/1 = 100% hit rate**, confirming the mechanism itself works correctly once given enough lead time.

**Root cause is not a bug, it's arithmetic:** retrieval's ~6s median latency (step 00) exceeds the typing time remaining after the earliest tier-safe firing point (9 words) for any query under roughly 30 words — and the vast majority of real chat queries are shorter than that. The debounce/threshold tuning the gate calls for **can't fix this**: lowering the similarity threshold doesn't help when the bottleneck is that the prefetch simply isn't *finished* yet, not that it's a poor semantic match. The only real lever is retrieval latency itself — which is exactly what steps 01/01b/04 already attack, and exactly the "revised mental model" step 00 flagged (retrieval's 6.1s dominates everything else in this pipeline).

**Disposition:** shipped as-is — it's strictly non-negative (adds a background retrieval call keyed off text that's discarded on a miss, degrades to the exact original behavior) and it *will* help the minority of long, deliberative queries today, with the payoff widening automatically as retrieval gets faster from other steps in this plan. `meta["prefetch_hit"]` is recorded in session logs going forward, so the real hit-rate under actual usage (not 8 synthetic queries) is observable without more instrumentation work. Not claiming this as a TTFT win for typical queries — that would require retrieval itself to get meaningfully faster first.

#### 04 · Demote HyDE to DEEP_RESEARCH — ✅ DONE (2026-08-12)
Removed from `_cognition_retrieve`. Measured before/after on this corpus — RAGSmith says domain-dependent, so this is a measurement for *this* KB, not a general verdict.
- **Effort:** hours + measurement · **Delta:** −400–900 ms in-window (estimate) → **measured ~150-300ms, within run-to-run noise** · **Risk:** quality — measured, no regression found

**No formal recall@k** — no labeled relevance judgments exist for this corpus (matches Appendix A: the ablation harness exists but has never produced results). Used step 00's baseline queries as a before/after proxy instead: same `final_hits=12` on every query, CRAG scores in the same 0.47–0.61 band before and after, same chunk-count pattern. Quality unchanged on this sample. Latency effect was smaller than the plan's estimate — mostly because HyDE was already contributing **0 hits** on every COGNITION test query in step 00's baseline (Cerebras 429 rate limits under load), so removing it mostly removes a call that was already failing, not a call that was succeeding slowly. `hyde_hits` stays in the diagnostics dict, hardcoded to 0, so nothing downstream that reads that key breaks. HyDE is untouched for DEEP_RESEARCH, where the larger latency budget can absorb it.

#### 05 · Warm local reflex model — ✅ DONE (2026-08-12)
A 3–4 B MLX model resident with system-prompt KV cache precomputed. Never cold-starts, never touches the network — the floor stops being network RTT. **Resolve the 16 GB / 24 GB question first** — ✅ **confirmed 24 GB** (`system_profiler`), so the blueprint doc was right and `MEMORY.md` was stale. Consider replacing Phi-4-4bit with something genuinely small — ✅ done.
- **Effort:** 2–3 days · **Delta:** ~150 ms on short turns → **measured ~555-596ms TTFT warm** (still far below cloud REFLEX routing, see below) · **Risk:** medium

**Installed Rapid-MLX** (verified real first — matches the plan's exact performance claims): `pip install rapid-mlx`, serving **Qwen3.5-4B-4bit** (the plan's own recommendation) on port 8001, matching the existing `MLX_BASE_URL` default. Prefix caching is **on by default** in Rapid-MLX — this directly satisfies "system-prompt KV cache precomputed" with zero extra code.

**Found and fixed two more instances of the plan's own "built and never wired" pattern (§0), independent of anything Rapid-MLX-specific:**
1. `"mlx_phi4"` was **completely missing from the `MODELS` dict** — `MLX_MODEL`/`MLX_BASE_URL` were defined, the `Provider` enum entry existed, the client config existed, but the model-ID lookup itself was never added. Every request to this provider unconditionally returned `"[model not configured]"` (`providers.py:185-189`) regardless of whether any server was running at `MLX_BASE_URL` — this path was dead from day one, before Rapid-MLX even entered the picture. Fixed: `MODELS["mlx_phi4"] = MLX_MODEL`.
2. `select_provider()` is intent-based only and **never included `Provider.MLX_PHI4` in any candidate list** — REFLEX tier didn't map to this provider anywhere. Wired it in: `conversation/engine.py`'s generation call now passes `provider_override="mlx_phi4"` specifically when `tier == QueryTier.REFLEX`.

**Side benefit confirmed:** `inference/router.py`'s `_QWEN_PROVIDERS` set already grouped `Provider.MLX_PHI4` with Qwen-family models for `/no_think`/`/think` control tokens — previously wrong (it was serving Phi-4, which doesn't understand those tokens), now correct, for free, since Qwen3.5-4B is an actual Qwen model.

**Measured, not assumed:**
- Cold system prompt (first time seeing it): **~1922ms** TTFT.
- Warm system prompt (prefix cache hit, different user message): **~385-400ms** TTFT via raw Rapid-MLX — inside the plan's 150-500ms target.
- Through the real `Router.stream()` path (message-fitting overhead included): **~555-596ms** TTFT across 4 varied queries — just outside the target band, but still a large win over cloud routing.
- **Fallback safety, verified not just assumed:** killed the server and re-ran the same call — `provider_override` fails fast on connection-refused (milliseconds) and falls through to normal provider selection, exactly as designed. The 8.4s and 18.3s totals seen in that test were **not caused by this change** — confirmed by re-running the *pre-existing* REFLEX path (no override at all) and hitting the identical delay, traced to unrelated dead keys already in this environment (see below). Users who never start Rapid-MLX see no regression.

**⚠️ Found while verifying, not in scope to fix here:** the provider fallback chain is currently unreliable independent of this step. `cerebras_large` intermittently returns empty/idle streams, and **`sambanova_qwen`'s key is also invalid (401)** — a *second* dead key beyond the already-known Groq. A REFLEX query that falls through past a stopped local model can currently take 8-18s working through this chain before landing on a provider that actually works. **Action item for the user:** rotate the SambaNova key alongside Groq/Gemini (§4b's action items).

**Manual step required:** Rapid-MLX is not auto-started by `main.py` — matches the existing convention (Ollama/`offline_qwen` isn't auto-started either). Run `rapid-mlx serve qwen3.5-4b-4bit --port 8001` before this provides any benefit; without it, REFLEX queries behave exactly as before (graceful fallback, verified above).

#### 06 · Make the cache actually semantic — ✅ DONE (2026-08-12)
**Rewritten:** a response cache already exists and is wired (`router.py:611,624`). But `SemanticCache._make_key` is a SHA-256 of the lowercased prompt — **exact match only**. The work is not "build a cache," it is "add embedding-similarity lookup to the existing one," or rename the class so it stops misleading.
- **Effort:** half day · **Delta:** cache hits on rephrasings, not just repeats · **Risk:** low

**Found one thing the plan's framing didn't flag:** the exact-match key isn't hashing the bare query — it's hashing a JSON blob of `{query, messages, max_tokens, temperature}`, i.e. the *entire* conversation history and system prompt. That's volatile turn-to-turn (retrieved context changes, history grows), which is exactly why exact-match was rarely firing in the first place — not just because it can't handle rephrasings. Kept the exact-match path hashing the full blob unchanged (it's the safe, zero-risk literal-repeat case); added the semantic path keyed on the **bare user query** specifically, scoped to the same provider+model so a hit can't cross a context that would produce a different answer.

**Implementation:** `CacheEntry` gained an optional `embedding` field; `SemanticCache.get_semantic()` scans live (non-expired) same-provider+model entries by cosine similarity. Kept `SemanticCache` itself embedding-agnostic — no ML imports in `agents/optimization/latency.py` — the caller computes the vector and passes it in. `router.py`'s `_get_cached_response`/`_set_cached_response` are now `async def`; the query embedding is computed via `run_in_executor` (embed() is a blocking ~40-50ms call) **only on an exact-match miss**, not on every request, so cache *hits* pay zero extra cost — only misses pay ~50ms to check the semantic path, in exchange for a chance at skipping a multi-second LLM call entirely.

**Threshold calibrated against real data, not guessed:** tested nomic-embed-text-v1.5 (this repo's default `EMBED_MODEL`) on genuine rephrasings vs. unrelated questions. Rephrasings scored 0.87-0.97 cosine; unrelated questions scored 0.33-0.44 — a wide gap with no ambiguous middle in the sample. Set `threshold=0.85`, comfortably under the lowest genuine match with a large margin above the highest false positive. (Initially tried 0.92 per a common rule-of-thumb default — measured a real rephrasing at 0.9089, just under it, a miss. Recalibrated from actual scores instead of assuming a number.)

**Verified end-to-end**, not just unit-level: "What is the boiling point of water at sea level?" then "At what temperature does water boil when you're at sea level?" — second call returned the identical cached response in **87ms** vs. a multi-second generation. A genuinely unrelated third query ("What's the capital of Mongolia?") correctly fell through to a real, distinct generation — no false-positive cache pollution.

---

## 7. Quality moves that cost zero latency

- **Contextual retrieval.** Index-time preprocessing, zero runtime cost. Anthropic reports ~35–49% fewer failed retrievals, ~67% with reranking.
- **Raise COGNITION rerank depth.** `retrieval/engine.py:192` caps `input_n=15` purely for latency. Note DEEP already uses `input_n=50` (`:324`) — this is a COGNITION-only change.
- **Groq prompt caching.** Free, doesn't count against rate limits — *contingent on the Groq key actually working.*
- **MiniCheck NLI for grounding.** Replaces the lexical term in the confidence formula. Runs after generation, never touches TTFT.

---

## 8. Explicitly deferred

- **Voice.** Kyutai streaming STT + TTS on MLX, semantic VAD, speculation on partial transcript. Step 03 is the same architecture, so this gets cheaper after.
- **The contradiction-catcher.** Pointing the evidence audit at your own past claims instead of retrieved documents. Structurally unavailable to any hosted model; the strongest demo in the system.
- **`jarvis_enhanced` integration.** **Merge, never swap** — keep all 52 live personas, add the 17 net-new, upgrade the 28 overlapping to the 4-layer schema, generate `l4_constraints` mechanically for the rest. Its real value is *ideation* (forced perspective diversity), not historical accuracy.
- **The other unwired subsystems.** `StreamingOptimizer`, `ProviderHealthMonitor` — decide wire-or-delete once step 00 can measure whether they'd help. `ProviderHealthMonitor` likely duplicates `rate_limiter.py`.
- **God-object splits.** No behavioral win; needs tests first. Step 03 will force you into `web_ui.py` regardless.
- **Pantheon vs. self-consistency, ChromaDB migration, FSRS, connector pruning.** Defensible, not urgent, decidable with data once step 00 exists.

---

## Appendix A — Research grounding

| Finding | Source | Relevance |
|---|---|---|
| Context rot: all 18 frontier models degrade as input grows, 30–50% loss well before the window limit; coherent input degrades attention *more* than shuffled | Chroma | Your stack is recall-maximizing. The binding constraint is keeping irrelevant material **out**. |
| Optimal RAG composition varies by domain; no universal config wins; HyDE mixed | RAGSmith, arXiv:2511.01386 | Invalidates universal prescriptions in both critiques. |
| Context as self-improving playbook; +10.6% agent tasks; adapts without labeled supervision | ACE, arXiv:2510.04618 | The "gets better over time" mechanism. Watch for brevity bias and context collapse. |
| Human conversational gap ~200 ms; sub-250–300 ms is the threshold | voice-latency benchmarks 2026 | Target for step 05. |
| Kyutai stt-1b: 0.5 s delay, semantic VAD, native MLX; TTS streams *in text* | kyutai-labs/delayed-streams-modeling | Deferred voice path. |
| Skills: 3-tier progressive disclosure, ~30–50 tokens/skill at rest | Anthropic Agent Skills | How 51 connectors stop costing context. |

**Strategic frame:** frontier models will always out-think anything local. The moat is **continuity + latency + privacy**. Stop competing on smart.

---

## Appendix B — What is NOT verified

- **All timings are configured ceilings** read from constants. No stage measured end-to-end. `MODEL_WAIT_S = 18.0` is a maximum, not a typical.
- **The 4–6 s COGNITION TTFT is arithmetic on those ceilings**, not an observation.
- **Expected deltas in section 6 are estimates.**
- **Prefetch hit-rate is unknown.** The entire case for step 03 rests on it.
- **Step 04 is a hypothesis.** HyDE may help your corpus.
- **The TLS-handshake cost of no pooling is unquantified** — the anti-pattern is certain, the millisecond figure is not.
- **`GROQ_API_KEY` status is ambiguous** — key present, code comment says expired. Not probed live.
- **Reranker device unknown** — no explicit placement; auto-selection not observed.
- **Persona overlap (28) is computed on normalized name strings** with at least one encoding difference (Gödel / godel). ±1.
- **`jarvis_enhanced` modules compile; three were smoke-tested** (`InfluenceGraph` 74 nodes, 13 rivalry pairs; `TemporalConstraintEngine` instantiates). The rest were not executed.
- **RAM is 16 GB or 24 GB — unresolved.** Materially affects step 05.

Step 00 exists to convert the first three bullets into numbers.

---

*Verified against `jarvis/` at 42,260 LOC on 2026-08-11.*
