# Codebase Runtime Atlas

Generated for: `/Users/ishaanmajumdar/Desktop/ro`  
Date: `2026-05-17`

## 1) System Topology (What Runs What)

- `jarvis/main.py` is the runtime orchestrator.
- `jarvis/output/web_ui.py` exposes the FastAPI app + browser UI + websocket protocols.
- `jarvis/conversation/engine.py` is the primary online inference loop for chat.
- `jarvis/inference/router.py` is provider routing, fallback, token fitting, and budget enforcement.
- `jarvis/retrieval/*` is retrieval/fusion/rerank/evidence-audit.
- `jarvis/memory/*` is episodic + semantic + procedural + graph memory.
- `jarvis/pipeline/*` is ingestion + nightly batch intelligence jobs.
- `jarvis/agents/*` is autonomous coding/research agent stack (tool use, strategies, evaluation, fine-tuning, orchestration).
- `jarvis_enhanced/agents/*` is an advanced parallel strategy layer (historical/persona/temporal orchestration).

## 2) Boot Sequence

Source: `jarvis/main.py`

1. Parse CLI flags (`parse_args`).
2. Initialize optional TTS (`output/tts.py`) unless `--no-voice`.
3. Initialize `ConversationEngine`.
4. Optionally warm retrieval/generation modules in background (`_start_model_warmup`).
5. Start FastAPI server thread (`start_web_server`) and inject engine via `set_engine(...)`.
6. Optionally start VAD loop (`start_vad_loop`) for always-listen / PTT speech input.
7. Optionally start Obsidian watcher (`start_obsidian_watcher`).
8. Optionally start menubar app (non-headless mode).

## 3) Chat Query Execution Path

Entry: `jarvis/output/web_ui.py`

1. Browser sends websocket message `{type:"query", text, depth}` to `/ws`.
2. `/ws` handler calls `ConversationEngine.stream_response(...)`.
3. `ConversationEngine` classifies tier/intent (`inference/router.py`).
4. Retrieval phase calls `retrieval.engine.retrieve(...)` with tier-aware `top_k`.
5. Optional multi-hop expansion for deep tier (`_multi_hop_retrieve` in conversation engine).
6. Memory recall merges episodic + focus-expanded query recalls.
7. Prompt is built with retrieval context + memory + procedural profile + domain overlay.
8. `Router.stream(...)` yields chunks from selected provider with fallback on failures.
9. Response is evidence-audited/citation-clustered and metadata is attached.
10. UI receives chunks, done-event metadata, and async follow-up question suggestions.
11. Session turn is appended to `~/.jarvis/sessions/<session_id>.jsonl`.

## 4) Agent Mode Execution Path

Entry: `jarvis/output/web_ui.py` websocket `/ws/agent`

1. Browser sends `{type:"agent_run", task, project_path, strategy}`.
2. Server validates workspace path + performs repo preflight (`git status` probe).
3. Strategy registry is loaded (`jarvis/agents/strategy_registry.py`).
4. Selected strategy builds/uses `MinimalAgentLoop` (`jarvis/agents/loop.py`).
5. `MinimalAgentLoop.run(...)` iterates:
   - choose provider
   - call LLM (tool-capable where available)
   - execute tools (read/write/edit/bash/grep/glob/web/academic/lint/type/test/etc.)
   - persist session/checkpoints + emit trace events
6. Strategy returns completion object; `/ws/agent` sends `agent_done`.
7. UI stores run history and renders final report.

## 5) Retrieval Stack (Query-Time Evidence)

Primary modules:

- `retrieval/engine.py`: orchestration, tier-aware retrieval budget and source blend.
- `retrieval/dense.py`: embedding retrieval (ChromaDB + nomic embed model).
- `retrieval/sparse.py`: BM25-style sparse retrieval.
- `retrieval/fusion.py`: RRF/adaptive fusion.
- `retrieval/reranker.py`: cross-encoder rerank.
- `retrieval/source_router.py`: source-family routing policy.
- `retrieval/evidence_audit.py`: citation clustering + claim support scoring.
- `pipeline/sources/evidence_router.py`: external evidence fan-out and quality weighting.

High-level order:

1. Query expansion/normalization.
2. Dense + sparse retrieval.
3. Fusion (RRF/adaptive weighting).
4. Rerank to final candidate window.
5. Claim/citation diagnostics for grounding transparency.

## 6) Memory Stack

- `memory/semantic.py`: persistent KB/chunk storage and stats.
- `memory/episodic.py`: EDU extraction, storage, weighted recall + decay compatibility.
- `memory/procedural.py`: durable user/assistant preference memory.
- `memory/lightrag.py`: graph memory over entities/relations for multi-hop context.
- `memory/user_profile.py`: adaptive user profile and explicit feedback effects.
- `memory/concept_tracker.py`: spaced-repetition style concept mastery tracking.

## 7) Nightly Intelligence Pipeline

Source: `jarvis/pipeline/nightly.py`

Jobs:

1. Memory consolidation and weekly procedural updates.
2. Academic discovery + ingestion + RAPTOR consolidation + optional KG build.
3. News/web corpus delta ingestion with dedup.
4. World intelligence aggregation (HF/GitHub/PwC/bioRxiv style feeds).
5. Daily digest output to Obsidian.
6. Quality metrics snapshot to SQLite.
7. SimRAG/self-improvement routines (scheduled cadence logic).

## 8) Generated Codebase Index Artifacts

- `docs/CODEBASE_AST_INDEX.json`
  - lightweight file inventory (LOC, module doc, class/function counts, top symbols, top imports).
- `docs/CODEBASE_SYMBOL_INDEX.json`
  - full symbol index with line numbers, signatures, decorators, endpoints, and internal import graph edges.
- `docs/CODEBASE_GRANULAR_MAP.md`
  - human-readable package/file map + endpoint table + coupling hotspots.

## 9) Structural Risks Discovered During Deep Pass

1. `jarvis/council/__init__.py` imports `from council.engine import run_council` but no `jarvis/council/engine.py` exists.
   - File/line: `jarvis/council/__init__.py:15`
   - Effect: importing `council` package directly can fail unless alternate module path is injected.

2. Dormant agentic re-retrieval branch in `retrieval/engine.py` appears inconsistent with current router interface.
   - `from fusion import rrf_merge` uses a bare import path.
     - File/line: `jarvis/retrieval/engine.py:564`
   - `Router.complete(...)` is called with `model_preference=...`, but router `complete` signature uses `provider_override`.
     - Call site: `jarvis/retrieval/engine.py:581`
     - Current signature: `jarvis/inference/router.py:640`
   - Note: this path appears currently unused by the main conversation flow, but should be reconciled if enabled.

