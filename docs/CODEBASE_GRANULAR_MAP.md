# Codebase Granular Map

Generated: `2026-05-17T17:59:22.134017Z`

## Global Totals

- Python files indexed: **110**
- Total lines: **46,194**
- Top-level classes: **208**
- Top-level functions: **537**
- Class methods: **668**
- Internal import edges: **242**
- FastAPI endpoints discovered: **26**

## Package Summary

| Package | Files | LOC | Classes | Functions | Methods |
|---|---:|---:|---:|---:|---:|
| `jarvis/agents` | 43 | 17,537 | 132 | 191 | 329 |
| `jarvis/pipeline` | 12 | 5,295 | 11 | 119 | 53 |
| `jarvis_enhanced/agents` | 6 | 5,177 | 22 | 17 | 70 |
| `jarvis/output` | 3 | 5,013 | 1 | 31 | 6 |
| `jarvis/retrieval` | 12 | 3,121 | 2 | 88 | 10 |
| `jarvis/conversation` | 2 | 2,247 | 2 | 0 | 33 |
| `jarvis/memory` | 7 | 1,711 | 5 | 21 | 36 |
| `jarvis/inference` | 4 | 1,182 | 6 | 18 | 25 |
| `jarvis/generation` | 4 | 1,033 | 0 | 16 | 0 |
| `jarvis/tests` | 3 | 943 | 13 | 0 | 55 |
| `jarvis/council` | 4 | 473 | 4 | 7 | 2 |
| `nanoResearch.py` | 1 | 454 | 3 | 1 | 14 |
| `ablation_study.py` | 1 | 411 | 4 | 1 | 11 |
| `jarvis/perception` | 4 | 400 | 2 | 6 | 11 |
| `jarvis/config.py` | 1 | 384 | 0 | 0 | 0 |
| `jarvis/demo.py` | 1 | 354 | 0 | 12 | 0 |
| `jarvis/main.py` | 1 | 296 | 0 | 9 | 0 |
| `jarvis/menu_bar.py` | 1 | 163 | 1 | 0 | 13 |

## Largest Files

| File | LOC | Classes | Functions |
|---|---:|---:|---:|
| `jarvis/output/web_ui.py` | 4,888 | 0 | 29 |
| `jarvis/conversation/engine.py` | 2,247 | 2 | 0 |
| `jarvis/pipeline/sources/clients.py` | 1,953 | 0 | 66 |
| `jarvis_enhanced/agents/grand_personas.py` | 1,781 | 0 | 8 |
| `jarvis/agents/personas.py` | 1,554 | 1 | 6 |
| `jarvis/agents/loop.py` | 1,451 | 4 | 0 |
| `jarvis/agents/connectors.py` | 1,270 | 7 | 16 |
| `jarvis_enhanced/agents/strategy_engine.py` | 1,047 | 6 | 1 |
| `jarvis/tests/test_smoke.py` | 861 | 11 | 0 |
| `jarvis/agents/pantheon.py` | 852 | 9 | 2 |
| `jarvis/pipeline/sources/evidence_router.py` | 831 | 1 | 25 |
| `jarvis_enhanced/agents/pantheon_v2.py` | 808 | 5 | 5 |
| `jarvis/inference/router.py` | 772 | 3 | 13 |
| `jarvis/retrieval/evidence_audit.py` | 769 | 0 | 29 |
| `jarvis/agents/graph_intelligence.py` | 755 | 6 | 12 |
| `jarvis_enhanced/agents/relational_graph.py` | 752 | 5 | 2 |
| `jarvis/agents/sota_patterns.py` | 697 | 6 | 6 |
| `jarvis/pipeline/sources/registry.py` | 688 | 4 | 3 |
| `jarvis/retrieval/engine.py` | 644 | 0 | 12 |
| `jarvis/pipeline/nightly.py` | 565 | 1 | 2 |

## FastAPI Endpoints

| Method | Route | Handler | File:Line |
|---|---|---|---|
| `GET` | `/` | `index` | `jarvis/output/web_ui.py:4089` |
| `POST` | `/agent/pick-folder` | `agent_pick_folder` | `jarvis/output/web_ui.py:4094` |
| `GET` | `/agent/strategies` | `agent_strategies` | `jarvis/output/web_ui.py:4116` |
| `GET` | `/concepts` | `get_concepts` | `jarvis/output/web_ui.py:4815` |
| `GET` | `/export/md` | `export_session_md` | `jarvis/output/web_ui.py:4749` |
| `POST` | `/generate/podcast` | `generate_podcast_endpoint` | `jarvis/output/web_ui.py:4511` |
| `POST` | `/generate/slides` | `generate_slides_endpoint` | `jarvis/output/web_ui.py:4523` |
| `POST` | `/ingest` | `ingest_endpoint` | `jarvis/output/web_ui.py:4478` |
| `GET` | `/manifest.json` | `pwa_manifest` | `jarvis/output/web_ui.py:4848` |
| `GET` | `/media/{filename}` | `serve_media` | `jarvis/output/web_ui.py:4497` |
| `GET` | `/memory` | `memory_endpoint` | `jarvis/output/web_ui.py:4575` |
| `POST` | `/obsidian/save` | `obsidian_save` | `jarvis/output/web_ui.py:4777` |
| `GET` | `/profile` | `get_user_profile` | `jarvis/output/web_ui.py:4800` |
| `POST` | `/profile/rate` | `rate_response` | `jarvis/output/web_ui.py:4807` |
| `GET` | `/providers/health` | `providers_health` | `jarvis/output/web_ui.py:4674` |
| `GET` | `/qr` | `qr_code` | `jarvis/output/web_ui.py:4866` |
| `POST` | `/query` | `query_endpoint` | `jarvis/output/web_ui.py:4457` |
| `POST` | `/scan` | `scan_endpoint` | `jarvis/output/web_ui.py:4469` |
| `DELETE` | `/session/{sid}` | `delete_session` | `jarvis/output/web_ui.py:4733` |
| `GET` | `/session/{sid}` | `get_session` | `jarvis/output/web_ui.py:4715` |
| `GET` | `/sessions` | `list_sessions` | `jarvis/output/web_ui.py:4682` |
| `GET` | `/status` | `status_endpoint` | `jarvis/output/web_ui.py:4535` |
| `POST` | `/transcribe` | `transcribe_endpoint` | `jarvis/output/web_ui.py:4554` |
| `GET` | `/watchlist/suggest` | `watchlist_suggest` | `jarvis/output/web_ui.py:4826` |
| `WEBSOCKET` | `/ws` | `websocket_endpoint` | `jarvis/output/web_ui.py:4126` |
| `WEBSOCKET` | `/ws/agent` | `agent_websocket_endpoint` | `jarvis/output/web_ui.py:4268` |

## Import Coupling Hotspots

### Highest Fan-Out (imports many internals)

| File | Internal imports |
|---|---:|
| `jarvis/agents/__init__.py` | 34 |
| `jarvis/conversation/engine.py` | 22 |
| `jarvis/agents/connectors.py` | 17 |
| `jarvis/output/web_ui.py` | 15 |
| `jarvis/pipeline/nightly.py` | 14 |
| `jarvis/main.py` | 13 |
| `jarvis/agents/loop.py` | 12 |
| `jarvis/retrieval/engine.py` | 11 |
| `jarvis/tests/test_smoke.py` | 10 |
| `jarvis/inference/router.py` | 6 |
| `jarvis/menu_bar.py` | 6 |
| `jarvis/pipeline/sources/evidence_router.py` | 5 |
| `jarvis_enhanced/agents/pantheon_v2.py` | 5 |
| `jarvis/retrieval/source_router.py` | 4 |
| `jarvis/agents/heartbeat.py` | 3 |

### Highest Fan-In (imported by many internals)

| File | Imported by |
|---|---:|
| `jarvis/config.py` | 29 |
| `jarvis/inference/router.py` | 10 |
| `jarvis/retrieval/dense.py` | 9 |
| `jarvis/memory/semantic.py` | 8 |
| `jarvis/inference/providers.py` | 7 |
| `jarvis/agents/open_scale.py` | 6 |
| `jarvis/pipeline/sources/registry.py` | 6 |
| `jarvis/agents/sota_patterns.py` | 5 |
| `jarvis/memory/episodic.py` | 5 |
| `jarvis/agents/graph_intelligence.py` | 4 |
| `jarvis/agents/debate.py` | 4 |
| `jarvis/agents/code_intelligence.py` | 4 |
| `jarvis/agents/research_pipeline.py` | 4 |
| `jarvis/memory/lightrag.py` | 4 |
| `jarvis/inference/rate_limiter.py` | 4 |

## Folder: `.`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `ablation_study.py` | 411 | 4 | 1 | Ablation Study Framework for nanoResearch |
| `nanoResearch.py` | 454 | 3 | 1 | nanoResearch: Minimal Personal Research Assistant (400 lines) |

## Folder: `jarvis`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `config.py` | 384 | 0 | 0 | Jarvis configuration — all settings in one place. |
| `demo.py` | 354 | 0 | 12 | JARVIS Demo — Run this to test every SOTA module on the jarvis codebase itself. |
| `main.py` | 296 | 0 | 9 | Jarvis — main entry point. |
| `menu_bar.py` | 163 | 1 | 0 | macOS menu bar app — rumps. |

## Folder: `jarvis/agents`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `__init__.py` | 390 | 0 | 0 | Jarvis Agents Module - Complete API-First Coding Agent |
| `benchmark.py` | 157 | 2 | 5 | Benchmark Runner — latency, memory, and accuracy profiling. |
| `checkpoint.py` | 449 | 3 | 0 | Editing Checkpoint System - Save/Restore/Revert for File Operations |
| `cleanup.py` | 531 | 7 | 1 | Cleanup and Resource Management System |
| `code_intelligence.py` | 390 | 3 | 10 | Code Intelligence Engine — tree-sitter AST + codebase graph + repo map. |
| `config.py` | 273 | 0 | 0 | Configuration for Jarvis Code Agent |
| `connectors.py` | 1270 | 7 | 16 | Connectors — Unified orchestration hub that wires ALL Jarvis subsystems together. |
| `context.py` | 350 | 4 | 2 | Context Compression and Smart Truncation |
| `debate.py` | 418 | 4 | 1 | Multi-Agent Debate Framework |
| `diagnostics.py` | 194 | 1 | 3 | Diagnostics Agent — error diagnosis, root cause analysis, fix suggestion. |
| `environment.py` | 298 | 1 | 7 | Sandboxed Execution Environment — uv-based isolation for code execution. |
| `error_recovery.py` | 507 | 12 | 3 | Error Recovery System - Retry Logic, Circuit Breakers, Fallback Orchestration |
| `eval.py` | 452 | 5 | 0 | PromptFoo-inspired Eval Harness for Jarvis |
| `finetune.py` | 414 | 4 | 3 | MLX LoRA Fine-tuning Pipeline for Jarvis |
| `graph_intelligence.py` | 755 | 6 | 12 | Graph Intelligence Engine — RepoGraph + spectral analysis + git mining + MCTS nav. |
| `heartbeat.py` | 333 | 1 | 9 | Heartbeat — background service for self-improvement and maintenance. |
| `languages.py` | 138 | 1 | 2 | Language Selection Engine — choose the optimal language + framework per task. |
| `library_discovery.py` | 188 | 1 | 6 | Library Discovery — find SOTA libraries for any task. |
| `loop.py` | 1451 | 4 | 0 | Jarvis Code Agent - API-First Minimal Coding Agent |
| `mcp_client.py` | 319 | 5 | 3 | MCP (Model Context Protocol) Adapter — universal agent-tool interoperability. |
| `memory.py` | 282 | 4 | 0 | Memory System for Long-Running Projects |
| `open_scale.py` | 168 | 1 | 13 | Unified agent-facing wrappers for the shared evidence router. |
| `orchestration.py` | 529 | 5 | 3 | Cumulative Batch Processor for Heavy Projects |
| `pantheon.py` | 852 | 9 | 2 | Pantheon Engine — Hierarchical multi-domain epistemic simulation. |
| `personas.py` | 1554 | 1 | 6 | Persona Registry — 50+ historical thinkers with deep 5-layer definitions. |
| `planner.py` | 280 | 5 | 2 | DAG Planner — decompose goals into dependency-ordered task graphs. |
| `project_index.py` | 182 | 0 | 9 | Project-local semantic index for code and text repositories. |
| `research_pipeline.py` | 234 | 3 | 6 | Research-First Pipeline — mandatory research before any coding task. |
| `resources.py` | 324 | 4 | 0 | Free Resource Aggregator - Maximize Value from Zero-Cost APIs |
| `sota_patterns.py` | 697 | 6 | 6 | SOTA Agent Patterns — OpenHands EventStream + MoatlessTools Localization + OpenClaw Self-Improvement. |
| `strategy_registry.py` | 239 | 3 | 7 | Modular agent strategy registry. |
| `sub_agents.py` | 411 | 5 | 4 | Sub-Agent System — 7 specialist agents with code-as-action execution. |
| `templates.py` | 280 | 2 | 2 | Architecture Templates — pre-built project scaffolds per task type. |
| `verification.py` | 253 | 2 | 5 | Verification Engine — Ruff linting + BasedPyright type checking + test runner. |

## Folder: `jarvis/agents/integrations`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `__init__.py` | 12 | 0 | 0 | Integrations package for Jarvis agents. |
| `llm.py` | 426 | 2 | 8 | LLM Integration Layer - API-First for 24GB MacBook Air |
| `search.py` | 443 | 0 | 9 | Search Integrations - Free Data Sources for Code Agent |

## Folder: `jarvis/agents/optimization`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `__init__.py` | 20 | 0 | 0 | Optimization package for Jarvis agents. |
| `latency.py` | 450 | 8 | 0 | Latency Optimizer - Streaming, Caching, Prefetching, Connection Pooling |

## Folder: `jarvis/agents/tools`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `__init__.py` | 175 | 0 | 8 | Math Tools — SymPy symbolic computation for the Math Agent. |
| `browser_tools.py` | 153 | 1 | 4 | Browser Tools — web page reading for documentation and research. |
| `data_tools.py` | 135 | 0 | 9 | Data Tools — Polars + DuckDB for the Data Agent. |
| `doc_tools.py` | 161 | 0 | 5 | Document Generation Tools — Typst, Mermaid, Manim for the Doc Agent. |

## Folder: `jarvis/conversation`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `__init__.py` | 0 | 0 | 0 |  |
| `engine.py` | 2247 | 2 | 0 | Conversation Engine — the brain of Jarvis. |

## Folder: `jarvis/council`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `__init__.py` | 15 | 0 | 0 | Council of Scientists — persona-based epistemic debate. |
| `evidence_graph.py` | 198 | 3 | 5 | Evidence Graph — structured epistemic output from council deliberation. |
| `primitives.py` | 189 | 1 | 0 | Reasoning Primitive definitions — the Council of Scientists. |
| `selector.py` | 71 | 0 | 2 | Persona Selector — maps QueryIntent + QueryTier to the right council members. |

## Folder: `jarvis/generation`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `__init__.py` | 0 | 0 | 0 |  |
| `diagrams.py` | 205 | 0 | 3 | Diagram Generator — Mermaid diagrams returned as text for inline UI rendering. |
| `podcast.py` | 273 | 0 | 4 | Podcast Generator — NotebookLM-style audio podcasts. |
| `slides.py` | 555 | 0 | 9 | Slides Generator — Dark-themed PPTX presentations. |

## Folder: `jarvis/inference`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `__init__.py` | 0 | 0 | 0 |  |
| `providers.py` | 230 | 1 | 4 | LLM provider clients. |
| `rate_limiter.py` | 180 | 2 | 1 | Token-bucket rate limiter + circuit breaker + daily budget tracker. |
| `router.py` | 772 | 3 | 13 | Metabolic Router — three-tier query classification + provider routing. |

## Folder: `jarvis/memory`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `__init__.py` | 0 | 0 | 0 |  |
| `concept_tracker.py` | 342 | 1 | 1 | ConceptTracker — spaced repetition for research concepts. |
| `episodic.py` | 267 | 0 | 8 | Episodic memory — Elementary Discourse Units (EDUs). |
| `lightrag.py` | 461 | 3 | 1 | LightRAG-inspired Knowledge Graph Memory |
| `procedural.py` | 96 | 0 | 4 | Procedural memory — slowly-updating preferences YAML. |
| `semantic.py` | 141 | 0 | 6 | Semantic memory — manages the research knowledge base. |
| `user_profile.py` | 404 | 1 | 1 | UserProfileEngine — persistent, adaptive user model. |

## Folder: `jarvis/output`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `__init__.py` | 0 | 0 | 0 |  |
| `tts.py` | 125 | 1 | 2 | TTS — Kokoro-82M (50x real-time, 100MB, Mac CPU). |
| `web_ui.py` | 4888 | 0 | 29 | FastAPI web UI — serves at localhost:8765. |

## Folder: `jarvis/perception`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `__init__.py` | 0 | 0 | 0 |  |
| `stt.py` | 120 | 1 | 0 | Speech-to-Text — Groq Whisper primary, Deepgram backup, whisper.cpp offline. |
| `vad.py` | 182 | 1 | 3 | Silero VAD — Voice Activity Detection. |
| `vision.py` | 98 | 0 | 3 | Vision — Mac camera or uploaded image → Gemini 2.5 Pro → structured text. |

## Folder: `jarvis/pipeline`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `__init__.py` | 0 | 0 | 0 |  |
| `academic.py` | 231 | 0 | 6 | Academic discovery pipeline — Job 2 of the nightly pipeline. |
| `ingest_pdfs.py` | 37 | 0 | 0 | Standalone script: ingest a directory of PDFs into the Jarvis KB. |
| `ingestion.py` | 190 | 1 | 5 | Ingestion pipeline — PDF, Markdown, plain text → ChromaDB + BM25. |
| `meetings.py` | 389 | 3 | 1 | Meeting Intelligence Pipeline |
| `nightly.py` | 565 | 1 | 2 | Nightly Pipeline — 7 modular jobs run at 2 AM. |

## Folder: `jarvis/pipeline/sources`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `__init__.py` | 0 | 0 | 0 |  |
| `clients.py` | 1953 | 0 | 66 | Source client implementations. |
| `evidence_router.py` | 831 | 1 | 25 | Unified evidence router for query-time external sources. |
| `news_ingest.py` | 226 | 0 | 8 | News ingestion utilities for the nightly pipeline. |
| `nightly_ingest.py` | 185 | 1 | 3 | Nightly batch ingestion from INGEST-tier sources. |
| `registry.py` | 688 | 4 | 3 | Source Registry — the intelligence layer that decides WHICH sources answer WHICH queries. |

## Folder: `jarvis/retrieval`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `__init__.py` | 0 | 0 | 0 |  |
| `dense.py` | 358 | 0 | 10 | Dense retrieval — ChromaDB + nomic-embed-text-v1.5 with Matryoshka two-phase search. |
| `engine.py` | 644 | 0 | 12 | Retrieval Engine — orchestrates ALL retrieval blocks with the source router. |
| `evidence_audit.py` | 769 | 0 | 29 | Evidence audit helpers for citation clustering and lightweight claim validation. |
| `fusion.py` | 150 | 0 | 3 | Reciprocal Rank Fusion — merges multiple ranked lists into one. |
| `hyde.py` | 259 | 0 | 6 | HyDE — Hypothetical Document Expansion. |
| `knowledge_graph.py` | 198 | 1 | 5 | Lightweight Knowledge Graph for multi-hop retrieval. |
| `reranker.py` | 78 | 0 | 2 | Cross-encoder reranker — bge-reranker-v2-m3. |
| `semantic_scholar.py` | 216 | 0 | 2 | Semantic Scholar live retrieval. |
| `source_quality.py` | 126 | 0 | 8 | Source Quality Matrix — learned Q[source_id][domain] scores. |
| `source_router.py` | 167 | 1 | 3 | Source Router — the adaptive intelligence that decides which external sources |
| `sparse.py` | 156 | 0 | 8 | Sparse retrieval — BM25s (pure NumPy, 500x faster than rank_bm25). |

## Folder: `jarvis/tests`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `__init__.py` | 0 | 0 | 0 |  |
| `test_smoke.py` | 861 | 11 | 0 | Jarvis smoke tests — fast, dependency-light. |
| `test_source_portfolio.py` | 82 | 2 | 0 |  |

## Folder: `jarvis_enhanced/agents`

| File | LOC | C | F | Purpose |
|---|---:|---:|---:|---|
| `drift_corrector.py` | 270 | 3 | 0 | Drift Corrector — Jarvis Enhanced |
| `grand_personas.py` | 1781 | 0 | 8 | Grand Personas Library — Jarvis Enhanced |
| `pantheon_v2.py` | 808 | 5 | 5 | Pantheon V2 — Jarvis Enhanced |
| `relational_graph.py` | 752 | 5 | 2 | Historical Influence Graph — Jarvis Enhanced |
| `strategy_engine.py` | 1047 | 6 | 1 | Ancient Wisdom Strategy Engine — Jarvis Enhanced |
| `temporal_constraints.py` | 519 | 3 | 1 | Temporal Constraint Engine — Jarvis Enhanced |

## Notes

- Use `docs/CODEBASE_SYMBOL_INDEX.json` for line-level class/function signatures, decorators, and internal dependency edges.
- Use `docs/CODEBASE_AST_INDEX.json` for a lighter quick-scan inventory.
