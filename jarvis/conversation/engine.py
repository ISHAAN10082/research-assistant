"""
Conversation Engine — the brain of Jarvis.

State machine:
  IDLE → LISTENING → PROCESSING → SPEAKING → INTERRUPTED → IDLE

Responsibilities:
  - Maintains conversation history (sliding window)
  - Classifies query tier + intent
  - Runs retrieval pipeline
  - Builds system prompt (memory + context + procedural)
  - Streams LLM response
  - Extracts EDUs from response
  - Stores EDUs in memory
"""
import asyncio
import json
import logging
import os
import re
import sys
from datetime import datetime
import time
from enum import Enum
from typing import AsyncGenerator, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import (
    FOCUS_STACK_SIZE,
    LONG_QUERY_CHAR_LIMIT,
    LONG_QUERY_MAX_PARAS,
    LONG_QUERY_MAX_PARA_CHARS,
)
from inference.router import (
    Router, classify_tier, classify_intent, QueryTier, QueryIntent,
    estimate_messages_tokens, estimate_tokens,
)
from retrieval.evidence_audit import (
    audit_response_claims,
    build_retrieval_diagnostics,
    cluster_citations,
    extract_response_sources,
    source_cluster_key,
)
from retrieval.knowledge_graph import expand_query_with_graph
from memory.episodic  import (
    recall, store_edus, extract_edus_from_response,
    format_for_context, EDU_SUFFIX,
)
from memory.procedural   import format_for_prompt
from memory.user_profile import get_profile
from memory.concept_tracker import get_tracker

log = logging.getLogger(__name__)


class State(Enum):
    IDLE         = "idle"
    LISTENING    = "listening"
    PROCESSING   = "processing"
    SPEAKING     = "speaking"
    INTERRUPTED  = "interrupted"


class ConversationEngine:
    """
    Core conversation orchestrator.
    One instance per Jarvis session.
    """

    def __init__(self, tts_player=None, force_offline: bool = False):
        self._router    = Router(force_offline=force_offline)
        self._stt       = None
        self._tts       = tts_player
        self._state     = State.IDLE
        self._history:  list[dict] = []    # OpenAI-format messages
        self._focus_stack: list[str] = []  # recent entities
        self._mode      = "research"       # current session mode
        self._session_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        # Hyperpersonalization: persistent user profile + concept tracker
        self._profile   = get_profile()
        self._tracker   = get_tracker()

    # ── State management ─────────────────────────────────────────────────────
    @property
    def state(self) -> State:
        return self._state

    def set_mode(self, mode: str):
        """Switch session mode: research | code | brainstorm | review | brief"""
        self._mode = mode
        log.info("Mode switched to: %s", mode)

    def interrupt(self):
        """Stop current TTS and cancel processing."""
        if self._tts:
            self._tts.interrupt()
        self._state = State.INTERRUPTED
        log.debug("Interrupted")

    def _make_llm_fn(self, default_max_tokens: int = 700, default_temperature: float = 0.7):
        """
        Return a resilient async llm_fn for multi-agent features (debate, council, etc.).

        Tries the preferred provider first; if the router returns a rate-limit sentinel,
        retries with no override so the router picks the next healthy provider.
        Raises RuntimeError if both attempts return the sentinel.
        """
        _SENTINEL = "All AI providers are currently unavailable"

        async def _llm_fn(messages, *, provider="gemma3_12b",
                          max_tokens=default_max_tokens, temperature=default_temperature):
            for override in [provider, None]:
                text = ""
                async for chunk in self._router.stream(
                    messages[-1].get("content", ""), messages,
                    context_len=len(str(messages)),
                    max_tokens=max_tokens,
                    provider_override=override,
                    temperature=temperature,
                ):
                    text += chunk
                if _SENTINEL not in text:
                    return text
                log.warning("Provider %s rate-limited, retrying with auto-routing", override)
            raise RuntimeError("All providers rate-limited — try again in 60s")

        return _llm_fn

    @staticmethod
    def _source_identity(metadata: dict) -> tuple[str, str]:
        source = str(metadata.get("title") or metadata.get("source") or metadata.get("id") or "").strip()
        url = str(metadata.get("url") or metadata.get("link") or "").strip()
        return source, url

    @classmethod
    def _source_kind(cls, metadata: dict) -> str:
        source, url = cls._source_identity(metadata)
        raw_source = str(metadata.get("source") or "").strip().lower()
        source_lower = raw_source or source.lower()
        url_lower = url.lower()
        if (
            source_lower == "conversation"
            or source_lower.startswith(("edu_", "md:", "obsidian:", "vault:"))
            or url_lower.startswith(("obsidian://", "file://"))
            or (source_lower.endswith(".md") and not url_lower)
        ):
            return "internal"
        return "external" if (source or url) else "unknown"

    @staticmethod
    def _merge_memory_hits(*hit_lists: list[dict], limit: int = 8) -> list[dict]:
        """Merge recall results, keeping the strongest version of each EDU id."""
        by_id: dict[str, dict] = {}
        for hits in hit_lists:
            for hit in hits or []:
                key = str(hit.get("id") or hit.get("metadata", {}).get("edu_id") or "").strip()
                if not key:
                    key = f"anon:{id(hit)}"
                score = float(hit.get("weighted_score", hit.get("score", 0.0)) or 0.0)
                prev = by_id.get(key)
                prev_score = float(prev.get("weighted_score", prev.get("score", 0.0)) or 0.0) if prev else -1.0
                if prev is None or score > prev_score:
                    by_id[key] = hit
        merged = list(by_id.values())
        merged.sort(
            key=lambda item: float(item.get("weighted_score", item.get("score", 0.0)) or 0.0),
            reverse=True,
        )
        return merged[:limit]

    def _memory_recall_bundle(self, raw_query: str, top_k: int = 8) -> tuple[list[dict], list[str]]:
        """
        Recall episodic memory with a second pass that uses focus history and
        KG expansion to surface prior interactions more reliably.
        """
        min_mem_score = 0.28 if len(raw_query.split()) <= 4 else 0.2
        focus_terms = [term for term in self._focus_stack[-FOCUS_STACK_SIZE:] if term]
        graph_terms = expand_query_with_graph(raw_query, top_n=4)
        entity_filter = list(dict.fromkeys(focus_terms[-6:] + graph_terms))

        primary_hits = recall(raw_query, top_k=top_k, min_score=min_mem_score)
        if len(primary_hits) >= min(6, top_k) or not entity_filter:
            return primary_hits, graph_terms

        augmented_parts = [raw_query] + focus_terms[-4:] + graph_terms[:4]
        augmented_query = " ".join(
            part.strip()
            for part in dict.fromkeys(augmented_parts)
            if part and part.strip()
        )
        secondary_hits = recall(
            augmented_query,
            top_k=top_k,
            min_score=max(0.12, min_mem_score - 0.05),
            entity_filter=entity_filter,
        )
        return self._merge_memory_hits(primary_hits, secondary_hits, limit=top_k), graph_terms

    @classmethod
    def _prioritize_context_chunks(cls, chunks: list[dict], intent) -> list[dict]:
        if intent not in (QueryIntent.SCIENCE, QueryIntent.ANALYSIS, QueryIntent.MATH, QueryIntent.CODE):
            return chunks

        ranked: list[tuple[int, int, dict]] = []
        has_external = False
        for idx, chunk in enumerate(chunks):
            kind = cls._source_kind(chunk.get("metadata", {}))
            if kind == "external":
                has_external = True
            priority = {"external": 0, "unknown": 1, "internal": 2}.get(kind, 1)
            ranked.append((priority, idx, chunk))

        if not has_external:
            return chunks

        ranked.sort(key=lambda item: (item[0], item[1]))
        return [chunk for _, _, chunk in ranked]

    # ── Main interface ────────────────────────────────────────────────────────

    async def transcribe(self, wav_bytes: bytes) -> str:
        """Transcribe audio to text."""
        if self._stt is None:
            from perception.stt import STTClient

            self._stt = STTClient()
        return await self._stt.transcribe(wav_bytes)

    async def process_utterance(self, text: str) -> str:
        """
        Full pipeline: text → response.
        Speaks the response via TTS.
        Returns the full response text.
        """
        self._state = State.PROCESSING

        response = ""
        async for chunk in self.stream_response(text, self._session_id):
            response += chunk

        # Speak
        if self._tts and response and self._state != State.INTERRUPTED:
            self._state = State.SPEAKING
            await self._tts.speak(response)

        self._state = State.IDLE
        return response

    async def stream_response(
        self,
        query: str,
        session_id: str = "",
        status_callback=None,
        meta: dict = None,
        depth_override: str = "",   # "reflex" | "cognition" | "deep_research" — from UI depth slider
        prefetched: dict | None = None,  # {"tier": QueryTier, "chunks": [...], "diagnostics": {...}} — step 03 typing-time prefetch
    ) -> AsyncGenerator[str, None]:
        """
        Stream response for a query.

        prefetched: retrieval already run against an earlier partial version of
        this query (typing-time prefetch, output/web_ui.py's /ws handler). Only
        honoured if its tier matches this query's classified tier — otherwise
        retrieval runs normally. Caller is responsible for the similarity check
        that decided this was close enough to reuse.
        Yields text chunks. Also stores EDUs and updates memory.

        status_callback: optional async callable(str) — called with progress updates.
        meta: optional dict — populated with tier, intent, chunks, memories, latency_ms.
        """
        t0 = time.monotonic()
        self._state = State.PROCESSING
        think_t0 = time.monotonic()

        async def emit_think_start():
            if status_callback:
                try:
                    await status_callback(json.dumps({"type": "think_start"}))
                except Exception:
                    pass

        async def emit_think_step(icon: str, label: str, detail: str = ""):
            elapsed = int((time.monotonic() - think_t0) * 1000)
            if status_callback:
                try:
                    await status_callback(json.dumps({
                        "type": "think_step",
                        "icon": icon,
                        "label": label,
                        "detail": detail,
                        "ms": elapsed
                    }))
                except Exception:
                    pass

        async def emit_think_end():
            total = int((time.monotonic() - think_t0) * 1000)
            if status_callback:
                try:
                    await status_callback(json.dumps({"type": "think_end", "total_ms": total}))
                except Exception:
                    pass

        # ── Raw query capture (condensation happens later, after tier/intent) ─
        raw_query = query

        # ── Notebook command shortcut  (!study, !brief, !outline, !faq, !mindmap) ──
        stripped = raw_query.strip()
        first_word = stripped.split()[0].lower() if stripped else ""
        if first_word in self._NOTEBOOK_MODES:
            topic = stripped[len(first_word):].strip() or (
                ", ".join(self._focus_stack[-3:]) or "the current topic"
            )
            mode = self._NOTEBOOK_MODES[first_word]
            log.info("Notebook command: %s → topic='%s'", mode, topic[:60])
            full_response = ""
            async for chunk in self._notebook_artifact(mode, topic, status_callback):
                full_response += chunk
                yield chunk
            if full_response:
                clean = re.sub(r"<!--EDU_JSON.*?EDU_JSON-->", "", full_response, flags=re.DOTALL).strip()
                self._history.append({"role": "user",      "content": query})
                self._history.append({"role": "assistant", "content": clean})
                if len(self._history) > 20:
                    self._history = self._history[-20:]
                asyncio.create_task(self._store_edus_async(full_response, query))
            self._state = State.IDLE
            if meta is not None:
                meta["tier"] = "notebook"
                meta["intent"] = mode
                meta["latency_ms"] = int((time.monotonic() - t0) * 1000)
            return

        # ── Generation commands (!podcast, !slides, !diagram) ───────────────
        if first_word in ("!podcast", "!slides", "!diagram", "!flowchart"):
            topic = stripped[len(first_word):].strip() or (
                ", ".join(self._focus_stack[-3:]) or "the current topic"
            )
            log.info("Generation command: %s → topic='%s'", first_word, topic[:60])
            if status_callback:
                await status_callback(json.dumps({"type": "think_start"}))
                await status_callback(json.dumps({
                    "type": "think_step", "icon": "→", "label": "generating",
                    "detail": f"{first_word[1:]} · {topic[:50]}", "ms": 0
                }))

            result: dict = {}
            try:
                if first_word == "!podcast":
                    from generation.podcast import generate_podcast
                    result = await generate_podcast(topic, self._router, status_callback=status_callback)
                elif first_word == "!slides":
                    from generation.slides import generate_slides
                    result = await generate_slides(topic, self._router, status_callback=status_callback)
                elif first_word in ("!diagram", "!flowchart"):
                    from generation.diagrams import generate_diagram
                    dtype = "flowchart" if first_word == "!flowchart" else "graph"
                    result = await generate_diagram(topic, dtype, self._router, status_callback=status_callback)
            except Exception as exc:
                log.warning("Generation error for %s: %s", first_word, exc)
                result = {"error": str(exc)}

            if status_callback:
                total_ms = int((time.monotonic() - t0) * 1000)
                await status_callback(json.dumps({"type": "think_end", "total_ms": total_ms}))

            # Emit media message or error text
            if "error" in result and not result.get("url"):
                yield f"Generation failed: {result['error']}"
            elif first_word == "!diagram" and result.get("mermaid_code"):
                # Inline mermaid rendering
                yield f"\n```mermaid\n{result['mermaid_code']}\n```\n"
            elif result.get("url"):
                # Send media event + a text description
                if status_callback:
                    m_type = "audio" if first_word == "!podcast" else "slides"
                    await status_callback(json.dumps({
                        "type": "media",
                        "media_type": m_type,
                        "url": result["url"],
                        "title": result.get("title", topic),
                    }))
                yield f"**{result.get('title', topic)}** — ready."

            self._state = State.IDLE
            if meta is not None:
                meta["tier"] = "generation"
                meta["intent"] = first_word[1:]
                meta["latency_ms"] = int((time.monotonic() - t0) * 1000)
            return

        # ── Debate command (!debate <topic>) ─────────────────────────────────
        if first_word == "!debate":
            topic = stripped[len("!debate"):].strip()
            if not topic:
                yield "Usage: `!debate <topic>` — e.g. `!debate PostgreSQL vs MongoDB for this project`"
                return
            debate_type = "technical"
            # Allow sub-type override: !debate research <topic>
            words = topic.split()
            if words[0] in ("technical", "research", "business", "prediction"):
                debate_type = words[0]
                topic = " ".join(words[1:]) or topic
            log.info("Debate command: type=%s topic='%s'", debate_type, topic[:60])
            if status_callback:
                await status_callback(json.dumps({"type": "think_start"}))

            try:
                from agents.debate import get_debate_orchestrator

                _llm_fn = self._make_llm_fn()
                orchestrator = get_debate_orchestrator(_llm_fn)
                result = await orchestrator.debate(
                    topic=topic,
                    debate_type=debate_type,
                    rounds=2,
                    status_callback=status_callback,
                )
                yield orchestrator.format_markdown(result)
            except Exception as exc:
                log.error("Debate error: %s", exc, exc_info=True)
                yield f"Debate failed: {exc}"

            if status_callback:
                await status_callback(json.dumps({"type": "think_end", "total_ms": 0}))
            self._state = State.IDLE
            if meta is not None:
                meta["tier"] = "debate"
                meta["latency_ms"] = int((time.monotonic() - t0) * 1000)
            return

        # ── Eval command (!eval) ──────────────────────────────────────────────
        if first_word == "!eval":
            suite_name = stripped[len("!eval"):].strip() or "default"
            log.info("Eval command: suite='%s'", suite_name)
            if status_callback:
                await status_callback(json.dumps({"type": "think_start"}))
                await status_callback(json.dumps({
                    "type": "think_step", "icon": "⚙", "label": "running eval suite",
                    "detail": suite_name, "ms": 0,
                }))
            try:
                from agents.eval import EvalRunner

                _eval_llm_fn = self._make_llm_fn(default_max_tokens=400, default_temperature=0.1)
                runner = EvalRunner(self, _eval_llm_fn)
                suite_result = await runner.run_suite(suite_name=suite_name, max_concurrent=1)
                yield runner.format_report(suite_result)
            except Exception as exc:
                log.error("Eval error: %s", exc, exc_info=True)
                yield f"Eval failed: {exc}"

            if status_callback:
                await status_callback(json.dumps({"type": "think_end", "total_ms": 0}))
            self._state = State.IDLE
            if meta is not None:
                meta["tier"] = "eval"
                meta["latency_ms"] = int((time.monotonic() - t0) * 1000)
            return

        # ── Meeting scan command (!meeting) ───────────────────────────────────
        if first_word in ("!meeting", "!meetings"):
            log.info("Meeting scan triggered via chat")
            if status_callback:
                await status_callback(json.dumps({"type": "think_start"}))
                await status_callback(json.dumps({
                    "type": "think_step", "icon": "🎤", "label": "scanning for audio files",
                    "detail": "~/Downloads, ~/Desktop", "ms": 0,
                }))
            try:
                from pipeline.meetings import get_meeting_transcriber

                _meet_llm_fn = self._make_llm_fn(default_temperature=0.2)
                transcriber = get_meeting_transcriber(_meet_llm_fn)
                notes = await transcriber.scan_and_process()
                if notes:
                    lines = [f"Processed **{len(notes)}** meeting(s):", ""]
                    for n in notes:
                        lines.append(f"- **{n.title}** ({n.date})")
                        if n.action_items:
                            lines.append(f"  - {len(n.action_items)} action item(s)")
                    yield "\n".join(lines)
                else:
                    yield "No new audio files found in ~/Downloads or ~/Desktop."
            except Exception as exc:
                log.error("Meeting scan error: %s", exc, exc_info=True)
                yield f"Meeting scan failed: {exc}"

            if status_callback:
                await status_callback(json.dumps({"type": "think_end", "total_ms": 0}))
            self._state = State.IDLE
            if meta is not None:
                meta["tier"] = "meetings"
                meta["latency_ms"] = int((time.monotonic() - t0) * 1000)
            return

        # ── Council command (!council <topic>) ────────────────────────────────
        if first_word == "!council":
            topic = stripped[len("!council"):].strip()
            if not topic:
                yield (
                    "Usage: `!council <topic>` — convene history's greatest minds\n\n"
                    "Optionally specify domains: "
                    "`!council [math,physics] Is infinity real?`\n\n"
                    "Available domains: mathematics, physics, philosophy, "
                    "eastern_philosophy, biology, chemistry, cs_logic, "
                    "economics, medicine, astronomy, psychology, sociology"
                )
                return
            # Parse optional domain override: !council [math,physics] topic
            explicit_domains = None
            if topic.startswith("["):
                bracket_end = topic.find("]")
                if bracket_end > 0:
                    domain_str = topic[1:bracket_end]
                    explicit_domains = [
                        d.strip() for d in domain_str.split(",") if d.strip()
                    ]
                    topic = topic[bracket_end + 1:].strip() or topic

            log.info("Council command: domains=%s topic='%s'",
                     explicit_domains, topic[:60])
            if status_callback:
                await status_callback(json.dumps({"type": "think_start"}))

            try:
                from agents.pantheon import get_pantheon_engine, format_report

                _council_llm_fn = self._make_llm_fn(default_max_tokens=1200)
                engine = get_pantheon_engine(_council_llm_fn)
                result = await engine.convene(
                    topic=topic,
                    domains=explicit_domains,
                    status_cb=status_callback,
                )
                yield format_report(result)
            except Exception as exc:
                log.error("Council error: %s", exc, exc_info=True)
                yield f"Council failed: {exc}"

            if status_callback:
                await status_callback(json.dumps({"type": "think_end", "total_ms": 0}))
            self._state = State.IDLE
            if meta is not None:
                meta["tier"] = "council"
                meta["latency_ms"] = int((time.monotonic() - t0) * 1000)
            return

        # ── Predict command (!predict <topic>) ───────────────────────────────
        if first_word == "!predict":
            topic = stripped[len("!predict"):].strip()
            if not topic:
                yield "Usage: `!predict <topic>` — e.g. `!predict AI chip market 2026`"
                return
            log.info("Predict command: topic='%s'", topic[:60])
            if status_callback:
                await status_callback(json.dumps({"type": "think_start"}))

            try:
                from agents.connectors import get_prediction_engine, format_prediction

                _predict_llm_fn = self._make_llm_fn()
                engine = get_prediction_engine(_predict_llm_fn)
                result = await engine.predict(
                    topic=topic,
                    status_cb=status_callback,
                )
                yield format_prediction(result)
            except Exception as exc:
                log.error("Predict error: %s", exc, exc_info=True)
                yield f"Prediction failed: {exc}"

            if status_callback:
                await status_callback(json.dumps({"type": "think_end", "total_ms": 0}))
            self._state = State.IDLE
            if meta is not None:
                meta["tier"] = "predict"
                meta["latency_ms"] = int((time.monotonic() - t0) * 1000)
            return

        # ── Workflow command (!workflow <task>) ───────────────────────────────
        if first_word == "!workflow":
            task = stripped[len("!workflow"):].strip()
            if not task:
                yield "Usage: `!workflow <task>` — e.g. `!workflow build a FastAPI app with JWT auth`"
                return
            log.info("Workflow command: task='%s'", task[:60])
            if status_callback:
                await status_callback(json.dumps({"type": "think_start"}))

            try:
                from agents.connectors import get_workflow_engine, format_workflow

                _workflow_llm_fn = self._make_llm_fn(default_max_tokens=1200, default_temperature=0.5)
                engine = get_workflow_engine(_workflow_llm_fn)
                result = await engine.execute(
                    task=task,
                    status_cb=status_callback,
                )
                yield format_workflow(result)
            except Exception as exc:
                log.error("Workflow error: %s", exc, exc_info=True)
                yield f"Workflow failed: {exc}"

            if status_callback:
                await status_callback(json.dumps({"type": "think_end", "total_ms": 0}))
            self._state = State.IDLE
            if meta is not None:
                meta["tier"] = "workflow"
                meta["latency_ms"] = int((time.monotonic() - t0) * 1000)
            return

        # ── Finetune command (!finetune) ──────────────────────────────────────
        if first_word == "!finetune":
            log.info("Finetune command triggered")
            if status_callback:
                await status_callback(json.dumps({"type": "think_start"}))

            try:
                from agents.connectors import run_finetune
                report = await run_finetune(status_cb=status_callback)
                yield report
            except Exception as exc:
                log.error("Finetune error: %s", exc, exc_info=True)
                yield f"Fine-tuning failed: {exc}"

            if status_callback:
                await status_callback(json.dumps({"type": "think_end", "total_ms": 0}))
            self._state = State.IDLE
            if meta is not None:
                meta["tier"] = "finetune"
                meta["latency_ms"] = int((time.monotonic() - t0) * 1000)
            return

        # ── Bench command (!bench) ────────────────────────────────────────────
        if first_word == "!bench":
            log.info("Bench command triggered")
            if status_callback:
                await status_callback(json.dumps({"type": "think_start"}))

            try:
                from agents.connectors import run_full_bench

                _bench_llm_fn = self._make_llm_fn(default_max_tokens=300, default_temperature=0.1)
                report = await run_full_bench(self, _bench_llm_fn, status_cb=status_callback)
                yield report
            except Exception as exc:
                log.error("Bench error: %s", exc, exc_info=True)
                yield f"Benchmark failed: {exc}"

            if status_callback:
                await status_callback(json.dumps({"type": "think_end", "total_ms": 0}))
            self._state = State.IDLE
            if meta is not None:
                meta["tier"] = "bench"
                meta["latency_ms"] = int((time.monotonic() - t0) * 1000)
            return

        # ── MCP command (!mcp [server] [tool] [json_args]) ────────────────────
        # The MCP client (agents/mcp_client.py) already exists and is wired
        # into the coding agent loop as a tool the LLM can call autonomously.
        # It was never reachable from regular chat. A full provider-agnostic
        # autonomous tool-calling loop for the main engine (parse a tool-call
        # intent out of the model's own text, across ~20 backends with
        # inconsistent native function-calling support) is a much bigger,
        # riskier change than this pass should take on. This gives explicit
        # user-invoked access instead — same shape as !debate/!council/etc —
        # so any server configured in ~/.jarvis/mcp.json (Claude Desktop's
        # own config format) is usable today without waiting on that.
        if first_word == "!mcp":
            args_str = stripped[len("!mcp"):].strip()
            log.info("MCP command: args='%s'", args_str[:80])
            if status_callback:
                await status_callback(json.dumps({"type": "think_start"}))

            try:
                from agents.mcp_client import MCPRegistry
                from pathlib import Path as _Path
                if not hasattr(self, "_mcp_registry"):
                    self._mcp_registry = MCPRegistry()
                    mcp_config = _Path.home() / ".jarvis" / "mcp.json"
                    if mcp_config.exists():
                        self._mcp_registry.load_config(str(mcp_config))

                parts = args_str.split(maxsplit=2)

                if not parts:
                    if not self._mcp_registry.available_servers:
                        yield (
                            "No MCP servers configured. Add one to `~/.jarvis/mcp.json` "
                            "(same format as Claude Desktop):\n"
                            "```json\n"
                            '{"mcpServers": {"filesystem": {"command": "npx", '
                            '"args": ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"]}}}\n'
                            "```"
                        )
                    else:
                        await self._mcp_registry.connect_all()
                        tools = await self._mcp_registry.list_all_tools()
                        if not tools:
                            yield (
                                f"Configured servers ({', '.join(self._mcp_registry.available_servers)}) "
                                "— no tools discovered (check they started correctly)."
                            )
                        else:
                            lines = [f"**{len(tools)} tool(s)** across {len(self._mcp_registry.connected_servers)} server(s):\n"]
                            for t in tools:
                                lines.append(f"- `{t.server_name}.{t.name}` — {t.description or 'no description'}")
                            lines.append('\nCall one: `!mcp <server> <tool> {"arg": "value"}`')
                            yield "\n".join(lines)
                elif len(parts) == 1:
                    yield "Usage: `!mcp <server> <tool> [json_args]` — run `!mcp` alone to list available tools."
                else:
                    server, tool = parts[0], parts[1]
                    raw_args = parts[2] if len(parts) > 2 else ""
                    try:
                        call_args = json.loads(raw_args) if raw_args.strip() else {}
                    except json.JSONDecodeError as je:
                        yield f"Couldn't parse args as JSON: {je}"
                        call_args = None
                    if call_args is not None:
                        result = await self._mcp_registry.call_tool(server, tool, call_args)
                        result_text = result if isinstance(result, str) else json.dumps(result, indent=2)
                        yield f"**{server}.{tool}** →\n```\n{result_text[:4000]}\n```"
            except Exception as exc:
                log.error("MCP command error: %s", exc, exc_info=True)
                yield f"MCP call failed: {exc}"

            if status_callback:
                await status_callback(json.dumps({"type": "think_end", "total_ms": 0}))
            self._state = State.IDLE
            if meta is not None:
                meta["tier"] = "mcp"
                meta["latency_ms"] = int((time.monotonic() - t0) * 1000)
            return

        # ── Classify ────────────────────────────────────────────────────────
        await emit_think_start()
        await emit_think_step("→", "classify", "analyzing query complexity and intent")
        tier   = classify_tier(raw_query)
        intent = classify_intent(raw_query)

        # ── Direct-reply shortcut for one-word social tokens ─────────────────
        # "thanks", "ok", "cool", etc. — no LLM needed, instant response
        _DIRECT_REPLIES: dict[str, str] = {
            "thanks":     "You're welcome!",
            "thank you":  "You're welcome!",
            "thx":        "You're welcome!",
            "ok":         "Got it.",
            "okay":       "Got it.",
            "k":          "Got it.",
            "cool":       "Great!",
            "nice":       "Glad to help!",
            "great":      "Glad to help!",
            "got it":     "Perfect.",
            "sure":       "Of course.",
            "sounds good":"Happy to help!",
            "good":       "Great!",
            "perfect":    "Excellent!",
        }
        _q_stripped = raw_query.strip().lower().rstrip("!.?")
        if _q_stripped in _DIRECT_REPLIES:
            reply = _DIRECT_REPLIES[_q_stripped]
            await emit_think_end()
            yield reply
            self._state = State.IDLE
            if meta is not None:
                meta["tier"] = "reflex"
                meta["intent"] = "conversation"
                meta["latency_ms"] = int((time.monotonic() - t0) * 1000)
                meta["response_text"] = reply
            return

        # ── Self-description shortcut ────────────────────────────────────────
        # "what can you do", "what are you", "what is jarvis" etc.
        # Retrieval only surfaces stale conversation chunks here — skip it and
        # answer directly from the system prompt.
        _q_lower = raw_query.lower().strip()
        _self_desc_triggers = (
            "what can you do", "what can u do", "what are you", "what is jarvis",
            "what are your capabilities", "what do you do", "what can jarvis do",
            "tell me what you can do", "list your capabilities", "what are you capable",
            "your capabilities", "what are you able", "who are you",
        )
        if any(_q_lower.startswith(t) or t in _q_lower for t in _self_desc_triggers):
            await emit_think_step("→", "self-describe", "answering from capabilities")
            response = (
                "Here's what I can do:\n\n"
                "**Code & Engineering**\n"
                "- Write, debug, and refactor code in any language — Python, TypeScript, Rust, Go, C++, Julia, Fortran, LEAN, SQL, Bash, and more\n"
                "- Read and edit files in your codebase (`/Users/ishaanmajumdar/Desktop/ro`)\n"
                "- Run a full coding agent loop: localize → edit → test → fix\n\n"
                "**Research & Knowledge**\n"
                "- Search the web live (Tavily), arXiv, Semantic Scholar, Core (291M papers), NASA ADS, Wolfram Alpha, PubMed\n"
                "- Answer questions across physics, math, biology, chemistry, economics, CS — at research depth\n"
                "- Ingest and reason about PDFs, URLs, and documents you paste\n\n"
                "**Memory**\n"
                "- Remembers every conversation and builds a persistent knowledge graph\n"
                "- Syncs notes to your Obsidian vault\n\n"
                "**Generation**\n"
                "- `!podcast topic` — generate a spoken podcast\n"
                "- `!slides topic` — generate a slide deck\n"
                "- `!diagram topic` — generate a Mermaid diagram\n\n"
                "**Agent Mode**\n"
                "- Click the 🔒 button (or press ⌘A) to open the Agent Panel\n"
                "- Point it at a project folder and give it a task — it runs autonomously\n\n"
                "**New Commands**\n"
                "- `!debate [type] topic` — run a multi-agent expert debate (types: technical / research / business / prediction)\n"
                "- `!council topic` — convene history's greatest minds (50+ personas across 12 domains) for multi-domain epistemic deliberation\n"
                "- `!predict topic` — multi-agent prediction engine: research sweep + bull/bear/bayesian debate + synthesis\n"
                "- `!workflow task` — full agent pipeline: research → architecture → code → review\n"
                "- `!finetune` — train a personal micro-LLM on your conversation history (MLX LoRA, Apple Silicon)\n"
                "- `!bench` — full benchmark suite: eval quality + latency profiling + memory usage\n"
                "- `!eval` — run the quality + security eval suite against Jarvis\n"
                "- `!meeting` — scan ~/Downloads for audio recordings and transcribe them\n"
                "- `!mcp [server] [tool] [json_args]` — call any MCP-compatible tool server (configure in ~/.jarvis/mcp.json); run `!mcp` alone to list what's available\n\n"
                "**Voice**\n"
                "- Full voice mode with Deepgram STT — start with `python main.py` (without `--no-voice`)\n\n"
                "**What to try:**\n"
                "> *Write a Rust function that parses JSON without serde*\n"
                "> *Explain the Fiedler vector and its use in spectral graph clustering*\n"
                "> *Find recent papers on MoE scaling laws*\n"
                "> !debate technical PostgreSQL vs MongoDB for a high-write IoT app\n"
                "> !council Is consciousness computable?\n"
                "> !predict quantum computing market 2027\n"
                "> !workflow build a CLI tool that converts CSV to Parquet in Rust\n"
                "> !bench\n"
                "> !meeting"
            )
            await emit_think_end()
            yield response
            self._state = State.IDLE
            if meta is not None:
                meta["tier"] = "reflex"
                meta["intent"] = "conversation"
                meta["latency_ms"] = int((time.monotonic() - t0) * 1000)
                meta["response_text"] = response
            return

        # Respect UI depth-slider override
        if depth_override:
            _depth_map = {
                "reflex":        QueryTier.REFLEX,
                "cognition":     QueryTier.COGNITION,
                "deep_research": QueryTier.DEEP_RESEARCH,
            }
            if depth_override in _depth_map:
                tier = _depth_map[depth_override]
        # Detect optimal response format from query text + intent
        format_hint = self._detect_format_hint(raw_query, intent, tier)
        log.info("Query: '%s...' | tier=%s | intent=%s | format=%s",
                 raw_query[:60], tier.value, intent.value, format_hint)
        await emit_think_step("→", "classified", f"{tier.value} · {intent.value} · {format_hint}")

        # ── Pre-code research (CODE/SCIENCE intents, COGNITION+ tier) ─────────
        # Mandatory research before generating code — avoids hallucinated APIs.
        research_ctx = ""
        research_task = None
        if intent in (QueryIntent.CODE, QueryIntent.SCIENCE) and tier == QueryTier.DEEP_RESEARCH:
            try:
                await emit_think_step("→", "research", "pre-code research across Open Scale sources")
                research_task = asyncio.create_task(
                    asyncio.wait_for(
                        self._router.research_before_code(raw_query),
                        timeout=8.0,
                    )
                )
            except Exception as _re:
                log.debug("Pre-code research skipped: %s", _re)

        # ── Tier-aware retrieval timeouts ─────────────────────────────────────
        _RETRIEVAL_TIMEOUT = {
            QueryTier.REFLEX:        0.8,
            QueryTier.COGNITION:     3.0,
            QueryTier.DEEP_RESEARCH: 6.0,   # was 12s — external sources fail fast anyway
        }
        retrieval_budget = _RETRIEVAL_TIMEOUT.get(tier, 3.0)

        # ── Compact retrieval query for long inline-paste messages ────────────
        # When a user pastes 500+ words (e.g. "explain this <report>"), the real
        # search intent is the first ~80 words. Sending 1500 words to Semantic Scholar
        # causes 400 errors and wastes the full retrieval budget. Trim it.
        _RETRIEVAL_QUERY_MAX_WORDS = 80
        query_words = raw_query.split()
        retrieval_query = (
            " ".join(query_words[:_RETRIEVAL_QUERY_MAX_WORDS])
            if len(query_words) > _RETRIEVAL_QUERY_MAX_WORDS
            else raw_query
        )

        # ── Warmup gate — brief check for the embed model, then move on ──────
        # Was an 18s block racing main.py's warmup thread. dense_search() now
        # degrades to [] on its own when the model isn't ready (see dense.py),
        # so there's no need to stall the whole pipeline waiting for it — a
        # short check just avoids paying a doomed dense_search call while the
        # model is *this* close to ready, without blocking the 500ms+ cases.
        MODEL_WAIT_S = 0.5
        try:
            from retrieval.dense import embed_model_ready
            if not embed_model_ready.is_set():
                await emit_think_step("→", "loading", "initializing retrieval models…")
                ready = await asyncio.get_event_loop().run_in_executor(
                    None, lambda: embed_model_ready.wait(timeout=MODEL_WAIT_S)
                )
                if not ready:
                    log.info("Embed model not ready after %.1fs — retrieval degrades to sparse/external only", MODEL_WAIT_S)
        except Exception as _we:
            log.debug("Warmup gate skipped: %s", _we)

        # Tier-aware retrieval depth: more chunks for deeper tiers
        _TIER_TOP_K = {
            QueryTier.REFLEX:        5,
            QueryTier.COGNITION:     12,
            QueryTier.DEEP_RESEARCH: 20,
        }
        tier_top_k = _TIER_TOP_K.get(tier, 12)

        # Tier-aware memory/KG context budget — mirrors _TIER_TOP_K above.
        # Previously memory recall (top_k=8) and KG lookup (1200 chars) ran at
        # full cost on every tier, including REFLEX. Measured directly: a
        # REFLEX "what is 9+9" query built a ~1574-token prompt purely from
        # this always-on context, and the local MLX model's prefill cost for
        # that (confirmed independently: ~7s for a 1039-token prompt vs ~2s
        # for 19 tokens) is what made an arithmetic question take 13s+ instead
        # of the near-instant response REFLEX tier exists to provide.
        _MEMORY_TOP_K = {
            QueryTier.REFLEX:        3,
            QueryTier.COGNITION:     8,
            QueryTier.DEEP_RESEARCH: 8,
        }
        _MEMORY_CTX_CHARS = {
            QueryTier.REFLEX:        600,
            QueryTier.COGNITION:     2000,
            QueryTier.DEEP_RESEARCH: 2000,
        }
        _KG_CTX_CHARS = {
            QueryTier.REFLEX:        400,
            QueryTier.COGNITION:     1200,
            QueryTier.DEEP_RESEARCH: 1200,
        }
        memory_top_k  = _MEMORY_TOP_K.get(tier, 8)
        memory_chars  = _MEMORY_CTX_CHARS.get(tier, 2000)
        kg_chars      = _KG_CTX_CHARS.get(tier, 1200)

        await emit_think_step("→", "retrieve",
                              f"budget {retrieval_budget:.0f}s · 80+ sources · top {tier_top_k}")
        retrieval_probe: dict = {}

        # ── Retrieval runs concurrently with memory recall + LightRAG lookup.
        # They're independent of each other (LightRAG's query enrichment uses
        # memory's graph terms, so that pair stays chained internally, but the
        # whole memory→LightRAG chain now overlaps with the multi-second
        # retrieval call instead of running serially after it). ─────────────
        loop = asyncio.get_event_loop()

        async def _run_retrieval() -> list:
            if prefetched is not None and prefetched.get("tier") == tier:
                retrieval_probe.update(prefetched.get("diagnostics") or {})
                retrieval_probe["prefetched"] = True
                return prefetched.get("chunks") or []

            from retrieval.engine import retrieve
            try:
                return await asyncio.wait_for(
                    retrieve(
                        retrieval_query,
                        tier,
                        top_k=tier_top_k,
                        diagnostics=retrieval_probe,
                    ),
                    timeout=retrieval_budget,
                )
            except asyncio.TimeoutError:
                log.warning("Retrieval hit %.0fs budget for tier=%s — continuing with partial results",
                            retrieval_budget, tier.value)
                retrieval_probe["timeout_budget_s"] = retrieval_budget
                return []

        async def _run_memory_and_kg() -> tuple[list, list, str]:
            await emit_think_step("→", "memory", "searching episodic store")
            memory_edus, memory_graph_terms = await loop.run_in_executor(
                None, self._memory_recall_bundle, raw_query
            )
            await emit_think_step("→", "recalled", f"{len(memory_edus)} relevant memories")

            kg_ctx = ""
            try:
                from memory.lightrag import get_lightrag
                kg = await loop.run_in_executor(None, get_lightrag)
                if kg.stats()["entities"] > 10:
                    kg_query = raw_query
                    if memory_graph_terms:
                        kg_query = " ".join([raw_query] + memory_graph_terms[:4])
                    kg_ctx = await asyncio.wait_for(
                        loop.run_in_executor(None, kg.format_for_prompt, kg_query, 1200),
                        timeout=2.0,
                    )
            except Exception:
                pass
            return memory_edus, memory_graph_terms, kg_ctx

        chunks, (memory_edus, memory_graph_terms, kg_ctx) = await asyncio.gather(
            _run_retrieval(), _run_memory_and_kg()
        )

        # ── Multi-hop: for DEEP_RESEARCH, decompose into sub-questions and
        # retrieve again — dramatically improves coverage for complex queries ─
        if tier == QueryTier.DEEP_RESEARCH and chunks:
            try:
                await emit_think_step("→", "multi-hop", "decomposing into sub-questions for wider coverage")
                chunks = await asyncio.wait_for(
                    self._multi_hop_retrieve(retrieval_query, chunks, status_callback),
                    timeout=10.0,
                )
            except Exception as _mhe:
                log.debug("Multi-hop skipped: %s", _mhe)

        chunks = self._prioritize_context_chunks(chunks, intent)

        # ── Council of Scientists (DEEP_RESEARCH only, gated by FEATURE_COUNCIL) ─
        council_ctx = ""
        if tier == QueryTier.DEEP_RESEARCH:
            try:
                from council.engine import run_council
                from config import FEATURE_COUNCIL
                if FEATURE_COUNCIL:
                    await emit_think_step("⚗", "council", "assembling expert panel")
                    council_graph = await run_council(
                        query=raw_query,
                        chunks=chunks,
                        intent=intent.value if hasattr(intent, "value") else str(intent),
                        tier=tier.value if hasattr(tier, "value") else str(tier),
                        status_callback=status_callback,
                    )
                    if council_graph and not council_graph.is_empty():
                        council_ctx = council_graph.to_synthesis_prompt()
            except Exception as _ce:
                log.warning("Council skipped: %s", _ce)

        n_chunks = len(chunks)
        source_clusters = cluster_citations(chunks)
        linked_source_meta = [
            {
                "index": cluster.get("index"),
                "title": cluster.get("title"),
                "url": cluster.get("url"),
                "year": cluster.get("year"),
                "kind": cluster.get("kind"),
                "count": cluster.get("chunk_count"),
                "excerpt": cluster.get("excerpt"),
            }
            for cluster in source_clusters
            if cluster.get("url")
        ]
        retrieval_diagnostics = build_retrieval_diagnostics(
            chunks,
            source_clusters,
            retrieval_meta=retrieval_probe,
        )
        linked_count = len(linked_source_meta)
        external_chunks = sum(
            count
            for kind, count in retrieval_diagnostics.get("kind_counts", {}).items()
            if kind != "internal"
        )
        await emit_think_step(
            "→",
            "retrieved",
            f"{n_chunks} chunks · {linked_count} linked sources · {external_chunks} external chunks",
        )

        # ── Memory (recalled concurrently with retrieval, above) ────────────
        n_mem = len(memory_edus)
        memory_ctx = format_for_context(memory_edus)
        if not linked_source_meta and n_mem:
            retrieval_diagnostics.setdefault("notes", []).append(
                "No public sources were retained; the answer leaned on episodic memory fallback."
            )

        # ── User profile ─────────────────────────────────────────────────────
        # Infer domain with current query as primary signal (avoid stale domain lock-in)
        domain       = self._infer_domain(self._focus_stack[-FOCUS_STACK_SIZE:], raw_query)
        profile_ctx  = self._profile.to_system_prompt_block(current_domain=domain)

        # Familiar concepts → tell LLM not to over-explain them
        familiar     = self._tracker.get_familiar_concepts(limit=15)
        familiar_ctx = (
            "Concepts the user knows well (skip basic explanations): "
            + ", ".join(familiar)
            if familiar else ""
        )

        if research_task is not None:
            try:
                research_result = await research_task
                if research_result.get("research", {}).get("summary"):
                    research_ctx = f"\n\nResearch findings:\n{research_result['research']['summary']}"
                if research_result.get("libraries"):
                    libs = ", ".join(
                        f"{lib['name']}=={lib.get('version', 'latest')}"
                        for lib in research_result["libraries"][:5]
                    )
                    research_ctx += f"\nRecommended libraries: {libs}"
                await emit_think_step(
                    "→",
                    "researched",
                    f"{research_result.get('research', {}).get('findings_count', 0)} findings",
                )
            except Exception as _re:
                log.debug("Pre-code research skipped: %s", _re)

        # ── Build system prompt ──────────────────────────────────────────────
        proc_ctx = format_for_prompt()
        system   = self._build_system_prompt(
            chunks, memory_ctx, proc_ctx, tier, intent, format_hint,
            profile_ctx=profile_ctx,
            familiar_ctx=familiar_ctx,
            research_ctx=research_ctx,
            kg_ctx=kg_ctx,
            query_text=raw_query,
            source_clusters=source_clusters,
            council_ctx=council_ctx,
        )

        # ── Reasoning + output length budget per tier ────────────────────────
        # thinking_budget: Qwen3 /no_think / /think control tokens
        # max_tokens: output length cap — deep research gets 10K, others 6K/1K
        _tier_budget = {
            QueryTier.REFLEX:        0,     # /no_think — skip chain-of-thought
            QueryTier.COGNITION:     None,  # model default
            QueryTier.DEEP_RESEARCH: -1,    # /think — force full reasoning
        }
        _tier_max_tokens = {
            QueryTier.REFLEX:        1024,
            QueryTier.COGNITION:     6000,
            QueryTier.DEEP_RESEARCH: 10000,   # ~36s Groq / ~5s Cerebras
        }
        # REFLEX responses get cached (router.py's exact-match SemanticCache) —
        # now that REFLEX prompts are static (see _build_system_prompt above),
        # identical queries actually hit that cache instead of missing on
        # volatile context every time. Caching implicitly assumes the model's
        # output is deterministic for a given prompt; at temperature=0.7 it
        # isn't. Measured directly: a quantized local model that answers
        # "what is 9+9" correctly ~19/20 times will still occasionally sample
        # a wrong token sequence — and with caching now actually active, that
        # one wrong answer gets frozen and served to every identical query
        # for the rest of its TTL instead of being independently re-rolled.
        # Low temperature for REFLEX only — COGNITION/DEEP_RESEARCH respond
        # fresh each time (no caching there) and want normal variability.
        _tier_temperature = {
            QueryTier.REFLEX: 0.15,
        }
        thinking_budget = _tier_budget.get(tier, None)
        max_tokens      = _tier_max_tokens.get(tier, 8192)
        temperature     = _tier_temperature.get(tier, 0.7)

        # ── Build message list (fit to provider request limits) ─────────────
        history = self._history[-12:]   # last 6 turns
        query_llm = raw_query
        fit_meta = {}
        try:
            max_input_tokens = self._router.max_request_capacity(intent, max_tokens)
            messages, fit_meta, query_llm, history = self._fit_messages_to_budget(
                system, history, query_llm, max_input_tokens
            )
        except Exception as _fe:
            log.debug("Message fitting skipped: %s", _fe)
            messages = [{"role": "system", "content": system}]
            messages.extend(history)
            messages.append({"role": "user", "content": query_llm})

        if meta is not None and fit_meta:
            meta.update(fit_meta)

        # ── Stream LLM ───────────────────────────────────────────────────────
        # REFLEX tier prefers the warm local MLX model (step 05, REFACTOR_PLAN.md)
        # over the router's usual intent-based cloud selection — never cold-starts,
        # never touches the network, and prefix-caches the (mostly-static) system
        # prompt so TTFT stops being bounded by network RTT. select_provider()
        # never includes this provider in any candidate list on its own (it's
        # intent-based, not tier-based), so it has to be requested explicitly here.
        # provider_override degrades gracefully if the local server isn't running
        # (measured: falls back to normal selection within milliseconds, not the
        # full request timeout, on a fast connection-refused failure) — cloud
        # providers work exactly as before if this isn't started.
        _reflex_provider = "mlx_phi4" if tier == QueryTier.REFLEX else None

        await emit_think_step("→", "generating", f"{tier.value} · {intent.value}")
        full_response = ""
        # The model appends an <!--EDU_JSON...EDU_JSON--> block for the memory
        # layer to harvest (see EDU_SUFFIX / _store_edus_async below). That's
        # internal bookkeeping, not part of the answer — every caller of this
        # generator (WS chat, /query, OpenClaw) just forwards yielded chunks
        # straight to the user, and nothing re-sends a cleaned copy afterward,
        # so previously the raw JSON blob streamed straight into the chat and
        # sat there permanently. Withhold it here instead of relying on each
        # caller to strip it — a rolling lookback buffer catches the marker
        # even if it's split across two streamed chunks.
        _EDU_MARKER = "<!--EDU_JSON"
        edu_started = False
        pending = ""
        async for chunk in self._router.stream(
            raw_query,
            messages,
            context_len=estimate_messages_tokens(messages),
            thinking_budget=thinking_budget,
            max_tokens=max_tokens,
            provider_override=_reflex_provider,
            temperature=temperature,
        ):
            if self._state == State.INTERRUPTED:
                break
            full_response += chunk
            if edu_started:
                continue
            pending += chunk
            marker_pos = pending.find(_EDU_MARKER)
            if marker_pos != -1:
                if marker_pos > 0:
                    yield pending[:marker_pos]
                edu_started = True
                pending = ""
                continue
            safe_len = len(pending) - (len(_EDU_MARKER) - 1)
            if safe_len > 0:
                yield pending[:safe_len]
                pending = pending[safe_len:]
        if pending and not edu_started:
            yield pending

        response_sources: list[dict] = []
        if full_response:
            try:
                response_sources = extract_response_sources(full_response)
            except Exception as _se:
                log.debug("Response source extraction skipped: %s", _se)

        display_linked_sources = list(linked_source_meta)
        if response_sources:
            seen_display_keys = {
                f"{str(item.get('title') or '').strip().lower()}|{str(item.get('url') or '').strip().lower()}"
                for item in display_linked_sources
            }
            for source in response_sources:
                key = f"{str(source.get('title') or '').strip().lower()}|{str(source.get('url') or '').strip().lower()}"
                if key in seen_display_keys:
                    continue
                seen_display_keys.add(key)
                display_linked_sources.append(source)
            if not linked_source_meta:
                retrieval_diagnostics["linked_sources"] = len(display_linked_sources)
                retrieval_diagnostics.setdefault("notes", [])
                retrieval_diagnostics["notes"] = [
                    note for note in retrieval_diagnostics["notes"]
                    if "No public, clickable sources" not in note
                ]
                retrieval_diagnostics["notes"].append(
                    "Direct retrieval URLs were missing, so Jarvis generated verification search links from the response bibliography."
                )

        citation_sources = source_clusters
        if response_sources and not linked_source_meta:
            citation_sources = response_sources

        claim_validation = {"summary": {"total_claims": 0, "supported": 0, "weak": 0, "unverified": 0}, "claims": []}
        citation_coverage = {
            "summary": {
                "total_paragraphs": 0,
                "factual_paragraphs": 0,
                "cited_factual_paragraphs": 0,
                "uncited_factual_paragraphs": 0,
                "coverage_ratio": 1.0,
            },
            "paragraphs": [],
            "gaps": [],
        }
        if full_response:
            try:
                await emit_think_step("→", "validate", "auditing claims against retrieved evidence")
                claim_validation = audit_response_claims(
                    full_response,
                    chunks,
                    source_clusters=source_clusters,
                )
                _summary = claim_validation.get("summary", {})
                await emit_think_step(
                    "→",
                    "validated",
                    f"{_summary.get('supported', 0)}/{_summary.get('total_claims', 0)} supported · "
                    f"{_summary.get('weak', 0)} weak · {_summary.get('unverified', 0)} unverified",
                )
                claim_validation, citation_coverage = self._build_grounding_audit(
                    full_response,
                    chunks,
                    source_clusters,
                    claim_validation,
                )
            except Exception as _va:
                log.debug("Claim validation skipped: %s", _va)
        if citation_coverage["summary"].get("uncited_factual_paragraphs", 0):
            retrieval_diagnostics.setdefault("notes", []).append(
                f"{citation_coverage['summary']['uncited_factual_paragraphs']} factual paragraph(s) lacked inline citations."
            )
        await emit_think_end()

        # ── Write metadata (including sources for UI citation display) ──────────
        if meta is not None:
            meta["tier"]        = tier.value
            meta["intent"]      = intent.value
            meta["chunks"]      = n_chunks
            meta["memories"]    = n_mem
            meta["latency_ms"]  = int((time.monotonic() - t0) * 1000)
            meta["sources"]     = citation_sources
            meta["linked_sources"] = display_linked_sources
            meta["source_clusters"] = source_clusters
            meta["response_sources"] = response_sources
            meta["retrieval_diagnostics"] = retrieval_diagnostics
            meta["claim_validation"] = claim_validation
            meta["citation_coverage"] = citation_coverage
            meta["format_hint"] = format_hint   # adaptive UI rendering hint
            meta["response_text"] = full_response   # for follow-up generation
            meta["visualize"]   = getattr(self._router, "suggest_visualization", False)

        # ── Post-process ─────────────────────────────────────────────────────
        if full_response:
            # Strip EDU JSON from displayed response
            clean_response = re.sub(r"<!--EDU_JSON.*?EDU_JSON-->", "", full_response, flags=re.DOTALL).strip()

            # Update conversation history
            self._history.append({"role": "user",      "content": query_llm})
            self._history.append({"role": "assistant",  "content": clean_response})

            # Trim history to 20 messages
            if len(self._history) > 20:
                self._history = self._history[-20:]

            # Extract and store EDUs (non-blocking)
            asyncio.create_task(self._store_edus_async(full_response, raw_query))

            # Update focus stack (avoid contaminating with unrelated response content)
            focus_text = raw_query if domain == "general" else (raw_query + " " + clean_response)
            self._update_focus_stack(focus_text)

            # ── Hyperpersonalization background tasks ─────────────────────
            # Update user profile preferences from this interaction (sync SQLite
            # work — backgrounded off the shared event loop, same pattern as
            # agents/heartbeat.py's apply_temporal_decay call)
            asyncio.create_task(
                asyncio.to_thread(
                    self._profile.update_from_query,
                    raw_query,
                    response_length=len(clean_response),
                    tier=tier.value,
                    domain=domain,
                )
            )
            # Extract semantic facts about the user (async, fast model)
            asyncio.create_task(
                self._profile.extract_and_store_facts(raw_query, clean_response)
            )
            # Update concept tracker with concepts from this exchange
            asyncio.create_task(
                self._tracker.update_from_exchange(raw_query, clean_response, domain=domain)
            )

        self._state = State.IDLE

    # ── Multi-hop retrieval ───────────────────────────────────────────────────

    async def _multi_hop_retrieve(
        self,
        query: str,
        initial_chunks: list[dict],
        status_callback=None,
    ) -> list[dict]:
        """
        DEEP_RESEARCH: decompose query into 2-3 sub-questions, retrieve for each
        concurrently, merge with initial chunks, re-rank against original query.

        This dramatically improves coverage for multi-faceted research questions
        where the initial embedding query only activates one angle of the topic.
        """
        import re as _re
        from inference.providers import Provider, chat_completion
        from retrieval.engine import retrieve as _retrieve
        from retrieval.reranker import rerank as _rerank

        # Use a fast cheap model to decompose the query
        decompose_msgs = [
            {
                "role": "system",
                "content": (
                    "You are a research analyst. Given a query, output 2-3 focused sub-questions "
                    "that together cover the distinct angles of the original query. "
                    'Output ONLY a JSON array of strings. Example: ["sub-question 1", "sub-question 2"]'
                ),
            },
            {
                "role": "user",
                "content": f"Query: {query[:600]}\n\nSub-questions (JSON array only):",
            },
        ]

        try:
            raw = ""
            async for tok in chat_completion(
                Provider.GEMMA3_4B, decompose_msgs, max_tokens=300, temperature=0.3, stream=False
            ):
                raw += tok

            match = _re.search(r'\[.*?\]', raw, _re.DOTALL)
            if not match:
                return initial_chunks
            sub_questions: list[str] = json.loads(match.group())
            if not isinstance(sub_questions, list):
                return initial_chunks
            sub_questions = [str(q).strip() for q in sub_questions[:3] if str(q).strip()]
            if not sub_questions:
                return initial_chunks

        except Exception as e:
            log.debug("Multi-hop decomposition failed: %s", e)
            return initial_chunks

        log.info("Multi-hop sub-questions: %s", sub_questions)

        # Retrieve for each sub-question concurrently (COGNITION tier, 3s budget each)
        sub_tasks = [
            asyncio.create_task(
                asyncio.wait_for(_retrieve(sq, QueryTier.COGNITION, top_k=8), timeout=3.5)
            )
            for sq in sub_questions
        ]
        sub_results = await asyncio.gather(*sub_tasks, return_exceptions=True)

        # Merge: keep initial chunks, append non-duplicate sub-question chunks
        seen_ids: set[str] = {c.get("id", c.get("text", "")[:60]) for c in initial_chunks}
        merged = list(initial_chunks)
        added = 0
        for result in sub_results:
            if isinstance(result, Exception):
                log.debug("Sub-question retrieval failed: %s", result)
                continue
            for chunk in result:
                cid = chunk.get("id", chunk.get("text", "")[:60])
                if cid not in seen_ids:
                    seen_ids.add(cid)
                    merged.append(chunk)
                    added += 1

        if not added:
            return initial_chunks

        # Re-rank the merged pool against the original query
        try:
            final = _rerank(query, merged, top_k=20)
            log.info(
                "Multi-hop: %d initial + %d new = %d merged → %d after rerank",
                len(initial_chunks), added, len(merged), len(final),
            )
            return final
        except Exception as e:
            log.debug("Multi-hop rerank failed: %s — returning merged", e)
            return merged[:20]

    # ── System prompt builder ─────────────────────────────────────────────────

    @staticmethod
    def _detect_format_hint(query: str, intent, tier) -> str:
        """
        Determine the optimal response format from query text + intent + tier.
        Returns one of: comparison | timeline | code | math | data | research | concept | prose
        """
        from inference.router import QueryIntent, QueryTier as QT
        q = query.lower()
        if any(kw in q for kw in [" vs ", " versus ", "compare ", "difference between",
                                    "contrast ", "pros and cons", "tradeoffs", "trade-offs",
                                    "better: ", "which is better"]):
            return "comparison"
        if any(kw in q for kw in ["timeline", "history of", "chronolog", "when did", "evolution of",
                                    "milestones", "over time", "historical", "progression"]):
            return "timeline"
        if intent == QueryIntent.CODE or any(kw in q for kw in ["implement ", "write code", "write a function",
                                                                   "write a script", "debug ", "refactor "]):
            return "code"
        if intent == QueryIntent.MATH or any(kw in q for kw in ["derive ", "prove ", "proof of",
                                                                   "equation for", "formula for",
                                                                   "integral ", "differential "]):
            return "math"
        if any(kw in q for kw in [
            "what is", "what are", "why is", "why are", "explain", "define",
            "help me understand", "walk me through", "significance of", "meaning of",
        ]):
            return "concept"
        if any(kw in q for kw in ["data shows", "statistics", "how many", "percentage", "distribution",
                                    "breakdown of", "numbers on", "quantify"]):
            return "data"
        if tier == QT.DEEP_RESEARCH:
            return "research"
        return "prose"

    def _condense_long_query(self, query: str) -> tuple[str, dict]:
        """
        Condense very long user inputs into a compact excerpt to avoid
        context overflows and slow inference. Returns (condensed_text, meta).
        """
        if not query or len(query) <= LONG_QUERY_CHAR_LIMIT:
            return query, {}

        text = query.strip()
        # Instruction hint: first non-empty line or first 80 words
        first_line = ""
        for line in text.splitlines():
            if line.strip():
                first_line = line.strip()
                break
        if not first_line or len(first_line) < 20:
            first_line = " ".join(text.split()[:80]).strip()

        # Keywords from instruction
        keywords = set(re.findall(r"[A-Za-z]{4,}", first_line.lower()))

        # Split into paragraphs
        paras_raw = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        if not paras_raw:
            return query, {}

        # Score paragraphs
        scored = []
        trimmed_paras: dict[int, str] = {}
        for idx, p in enumerate(paras_raw):
            p_trim = p
            if len(p_trim) > LONG_QUERY_MAX_PARA_CHARS:
                p_trim = p_trim[:LONG_QUERY_MAX_PARA_CHARS].rstrip() + "…"
            trimmed_paras[idx] = p_trim

            p_lower = p.lower()
            score = sum(1 for kw in keywords if kw in p_lower)
            # Heading-like boosts
            if re.match(r"^#{1,3}\s", p) or (p.endswith(":") and len(p) < 120):
                score += 3
            # Structural boosts
            if "```" in p:
                score += 2
            if any(sym in p for sym in ("=", "->", "⇒", "∑", "∫", "μ", "ν", "λ")):
                score += 1
            if any(p.lstrip().startswith(b) for b in ("- ", "* ", "• ")):
                score += 1
            scored.append((score, idx))

        # Always keep first + last paragraph
        keep = {0, len(paras_raw) - 1}
        # Top scoring paragraphs
        scored.sort(key=lambda x: (-x[0], x[1]))
        for _, idx in scored[:LONG_QUERY_MAX_PARAS]:
            keep.add(idx)

        # Preserve original order
        selected = [trimmed_paras[i] for i in sorted(keep) if i in trimmed_paras]
        excerpt = "\n\n".join(selected)

        condensed = (
            first_line.strip()
            + "\n\n[Condensed excerpt of attached text]\n"
            + excerpt
            + f"\n\n[Original length: {len(text)} chars → condensed to {len(excerpt)} chars]"
        )
        meta = {
            "condensed": True,
            "orig_chars": len(text),
            "condensed_chars": len(excerpt),
        }
        return condensed, meta

    @staticmethod
    def _truncate_to_tokens(text: str, max_tokens: int) -> str:
        """Hard truncate a string to an approximate token budget."""
        if max_tokens <= 0:
            return ""
        max_chars = max(64, int(max_tokens * 4))
        if len(text) <= max_chars:
            return text
        return text[:max_chars].rstrip() + "\n\n[Truncated to fit context budget]"

    @staticmethod
    def _strip_sources_block(text: str) -> str:
        if not text:
            return ""
        pattern = re.compile(r"(?ims)(?:^|\n)\s*(?:\*\*)?sources(?:\*\*)?\s*:.*$")
        match = pattern.search(text)
        if match:
            return text[:match.start()].strip()
        bracket_match = re.search(r"(?ims)(?:^|\n)\s*\[sources\].*$", text)
        if bracket_match:
            return text[:bracket_match.start()].strip()
        return text.strip()

    @staticmethod
    def _grounding_tokens(text: str) -> set[str]:
        return {
            token
            for token in re.findall(r"[a-z0-9]+", (text or "").lower())
            if len(token) > 2
        }

    @classmethod
    def _claim_support_score(cls, claim: str, chunk_text: str) -> float:
        claim_tokens = cls._grounding_tokens(claim)
        if not claim_tokens:
            return 0.0
        chunk_tokens = cls._grounding_tokens(chunk_text)
        if not chunk_tokens:
            return 0.0
        overlap = len(claim_tokens & chunk_tokens)
        if overlap == 0:
            return 0.0
        recall = overlap / max(1, len(claim_tokens))
        jaccard = overlap / max(1, len(claim_tokens | chunk_tokens))
        substring_bonus = 0.1 if cls._strip_sources_block(claim).lower() in cls._strip_sources_block(chunk_text).lower() else 0.0
        return min(1.0, (0.65 * recall) + (0.25 * jaccard) + substring_bonus)

    @staticmethod
    def _paragraph_needs_citation(paragraph: str) -> bool:
        cleaned = re.sub(r"\s+", " ", paragraph or "").strip()
        if not cleaned or len(cleaned.split()) < 12:
            return False
        if cleaned.startswith(("```", "#")):
            return False
        if re.search(r"\b(19|20)\d{2}\b", cleaned):
            return True
        if re.search(r"\b\d+(?:\.\d+)?(?:%|x|ms|s|sec|secs|day|days|week|weeks|month|months|year|years|rpm|rpd)\b", cleaned, flags=re.I):
            return True
        if re.search(r"\b(according to|study|studies|research|reported|measured|published|dataset|source|evidence|benchmark|latency|confidence|citation|model|models|result|results|analysis|findings)\b", cleaned, flags=re.I):
            return True
        proper_nouns = re.findall(r"\b[A-Z][a-z]{2,}\b", cleaned)
        return len(proper_nouns) >= 3

    @classmethod
    def _best_sentence_excerpt(cls, claim_tokens: set[str], text: str, *, limit: int = 220) -> str:
        cleaned = re.sub(r"\s+", " ", text or "").strip()
        if not cleaned:
            return ""
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
        if not sentences:
            return cleaned[:limit]

        def _score(sentence: str) -> float:
            sentence_tokens = cls._grounding_tokens(sentence)
            if not sentence_tokens:
                return 0.0
            overlap = len(claim_tokens & sentence_tokens)
            if overlap == 0:
                return 0.0
            recall = overlap / max(1, len(claim_tokens))
            jaccard = overlap / max(1, len(claim_tokens | sentence_tokens))
            return (0.7 * recall) + (0.3 * jaccard)

        best = max(sentences, key=_score)
        if _score(best) <= 0:
            return cleaned[:limit]
        return best if len(best) <= limit else best[: max(0, limit - 1)].rstrip() + "…"

    @classmethod
    def _supporting_spans_for_claim(
        cls,
        claim: str,
        chunks: list[dict],
        source_clusters: list[dict] | None = None,
        *,
        max_spans: int = 2,
    ) -> list[dict]:
        if not claim or not chunks:
            return []

        cluster_index_by_key = {
            str(cluster.get("source_key") or ""): int(cluster.get("index") or 0)
            for cluster in (source_clusters or [])
            if cluster.get("source_key")
        }
        claim_tokens = cls._grounding_tokens(claim)
        spans: list[dict] = []
        seen: set[tuple[int, str]] = set()

        for chunk in chunks:
            metadata = chunk.get("metadata", {}) or {}
            chunk_text = " ".join(
                part for part in (
                    str(chunk.get("text") or chunk.get("content") or ""),
                    str(metadata.get("title") or ""),
                    str(metadata.get("source") or ""),
                )
                if part
            ).strip()
            score = cls._claim_support_score(claim, chunk_text)
            if score <= 0.12:
                continue
            source_key = str(source_cluster_key(metadata) or "")
            citation_index = cluster_index_by_key.get(source_key) or 0
            excerpt = cls._best_sentence_excerpt(claim_tokens, chunk_text, limit=240)
            key = (citation_index, excerpt.lower())
            if key in seen:
                continue
            seen.add(key)
            spans.append({
                "citation_index": citation_index or None,
                "title": str(metadata.get("title") or metadata.get("source") or "Source").strip()[:180],
                "url": str(metadata.get("url") or metadata.get("link") or "").strip(),
                "kind": str(metadata.get("source") or metadata.get("kind") or "external").strip() or "external",
                "excerpt": excerpt,
                "score": round(score, 3),
            })

        spans.sort(key=lambda item: (-float(item.get("score") or 0.0), int(item.get("citation_index") or 999), item.get("title") or ""))
        return spans[:max_spans]

    @classmethod
    def _calibrate_claim_validation(
        cls,
        claim_validation: dict,
        chunks: list[dict],
        source_clusters: list[dict] | None,
    ) -> dict:
        claims = list(claim_validation.get("claims", []))
        total_confidence = 0.0
        source_kind_weight = {
            "academic": 1.0,
            "external": 0.82,
            "internal": 0.58,
            "response_citation": 0.75,
        }

        for claim in claims:
            base_score = float(claim.get("score") or 0.0)
            citations = list(claim.get("citations") or [])
            if citations:
                weights = [
                    source_kind_weight.get(str(citation.get("kind") or "external"), 0.82)
                    for citation in citations
                ]
                kind_weight = sum(weights) / len(weights)
            else:
                kind_weight = 0.45
            calibrated = min(1.0, base_score * (0.7 + 0.3 * kind_weight))
            if len(citations) >= 2:
                calibrated = min(1.0, calibrated + 0.04)
            claim["calibrated_confidence"] = round(calibrated, 3)
            claim["source_calibration"] = {
                "base_score": round(base_score, 3),
                "kind_weight": round(kind_weight, 3),
                "citation_count": len(citations),
            }
            claim["supporting_spans"] = cls._supporting_spans_for_claim(
                str(claim.get("claim") or ""),
                chunks,
                source_clusters,
            )
            total_confidence += calibrated

        if claims:
            claim_validation.setdefault("summary", {})
            claim_validation["summary"]["average_calibrated_confidence"] = round(total_confidence / len(claims), 3)
        return claim_validation

    @classmethod
    def _build_citation_coverage(
        cls,
        response_text: str,
        chunks: list[dict],
        source_clusters: list[dict] | None,
        claim_validation: dict | None,
    ) -> dict:
        body = cls._strip_sources_block(response_text)
        paragraphs = [part.strip() for part in re.split(r"\n\s*\n", body) if part.strip()]
        claim_entries = list((claim_validation or {}).get("claims", []))
        coverage_rows: list[dict] = []
        gaps: list[dict] = []
        cite_pattern = re.compile(r"\[(\d+)\]")
        factual_paragraphs = 0
        cited_factual_paragraphs = 0

        for idx, paragraph in enumerate(paragraphs, start=1):
            inline_citations = sorted({int(num) for num in cite_pattern.findall(paragraph)})
            needs_citation = cls._paragraph_needs_citation(paragraph)
            if needs_citation:
                factual_paragraphs += 1

            best_claim_index = None
            best_claim_status = ""
            best_claim_score = 0.0
            best_claim_has_citations = False
            for claim_index, claim in enumerate(claim_entries, start=1):
                claim_text = str(claim.get("claim") or "")
                score = cls._claim_support_score(claim_text, paragraph)
                if score > best_claim_score:
                    best_claim_score = score
                    best_claim_index = claim_index
                    best_claim_status = str(claim.get("status") or "")
                    best_claim_has_citations = bool(claim.get("citation_indices"))

            has_citation = bool(inline_citations)
            if not has_citation and best_claim_has_citations and best_claim_status in {"supported", "weak"}:
                has_citation = True
            if needs_citation and has_citation:
                cited_factual_paragraphs += 1

            status = "cited" if has_citation else ("needs_citation" if needs_citation else "optional")
            paragraph_entry = {
                "index": idx,
                "status": status,
                "needs_citation": needs_citation,
                "inline_citations": inline_citations,
                "claim_index": best_claim_index,
                "claim_status": best_claim_status,
                "claim_score": round(best_claim_score, 3),
                "excerpt": cls._best_sentence_excerpt(cls._grounding_tokens(paragraph), paragraph, limit=260),
            }
            coverage_rows.append(paragraph_entry)
            if needs_citation and not has_citation:
                gaps.append(paragraph_entry)

        coverage_ratio = (
            cited_factual_paragraphs / factual_paragraphs
            if factual_paragraphs
            else 1.0
        )
        summary = {
            "total_paragraphs": len(paragraphs),
            "factual_paragraphs": factual_paragraphs,
            "cited_factual_paragraphs": cited_factual_paragraphs,
            "uncited_factual_paragraphs": max(0, factual_paragraphs - cited_factual_paragraphs),
            "coverage_ratio": round(coverage_ratio, 3),
        }
        return {
            "summary": summary,
            "paragraphs": coverage_rows[:12],
            "gaps": gaps[:6],
        }

    @classmethod
    def _build_grounding_audit(
        cls,
        response_text: str,
        chunks: list[dict],
        source_clusters: list[dict] | None,
        claim_validation: dict | None,
    ) -> tuple[dict, dict]:
        calibrated_claims = cls._calibrate_claim_validation(
            dict(claim_validation or {}),
            chunks,
            source_clusters,
        )
        citation_coverage = cls._build_citation_coverage(
            response_text,
            chunks,
            source_clusters,
            calibrated_claims,
        )
        calibrated_claims["paragraph_coverage"] = citation_coverage
        calibrated_claims.setdefault("summary", {})
        calibrated_claims["summary"]["citation_coverage_ratio"] = citation_coverage["summary"]["coverage_ratio"]
        return calibrated_claims, citation_coverage

    def _fit_messages_to_budget(
        self,
        system: str,
        history: list[dict],
        query: str,
        max_input_tokens: int,
    ) -> tuple[list[dict], dict, str, list[dict]]:
        """
        Trim history and condense/truncate query so total input fits max_input_tokens.
        Returns (messages, meta, final_query, trimmed_history).
        """
        meta: dict = {}
        trimmed_history = list(history)
        query_final = query

        def _build_msgs(hist: list[dict], q: str) -> list[dict]:
            msgs = [{"role": "system", "content": system}]
            msgs.extend(hist)
            msgs.append({"role": "user", "content": q})
            return msgs

        messages = _build_msgs(trimmed_history, query_final)
        if max_input_tokens <= 0:
            return messages, meta, query_final, trimmed_history

        # Trim history oldest-first (drop in user/assistant pairs)
        while trimmed_history and estimate_messages_tokens(messages) > max_input_tokens:
            drop = 2 if len(trimmed_history) >= 2 else 1
            trimmed_history = trimmed_history[drop:]
            messages = _build_msgs(trimmed_history, query_final)

        if len(trimmed_history) != len(history):
            meta["history_trimmed"] = len(history) - len(trimmed_history)

        # Condense query if still too big
        if estimate_messages_tokens(messages) > max_input_tokens:
            condensed, cmeta = self._condense_long_query(query_final)
            if condensed != query_final:
                query_final = condensed
                meta.update(cmeta)
                meta["condensed"] = True
                messages = _build_msgs(trimmed_history, query_final)

        # Hard truncate query if still too big
        if estimate_messages_tokens(messages) > max_input_tokens:
            base_tokens = estimate_messages_tokens([{"role": "system", "content": system}] + trimmed_history)
            allowed = max_input_tokens - base_tokens
            if allowed > 64:
                query_final = self._truncate_to_tokens(query_final, allowed)
                meta["query_truncated"] = True
            else:
                if trimmed_history:
                    trimmed_history = []
                    meta["history_trimmed"] = len(history)
                base_tokens = estimate_messages_tokens([{"role": "system", "content": system}])
                allowed = max_input_tokens - base_tokens
                if allowed > 64:
                    query_final = self._truncate_to_tokens(query_final, allowed)
                    meta["query_truncated"] = True
            messages = _build_msgs(trimmed_history, query_final)

        return messages, meta, query_final, trimmed_history

    def _build_system_prompt(
        self,
        chunks:       list[dict],
        memory_ctx:   str,
        proc_ctx:     str,
        tier:         QueryTier,
        intent=None,
        format_hint:  str = "prose",
        profile_ctx:  str = "",
        familiar_ctx: str = "",
        research_ctx: str = "",
        kg_ctx:       str = "",
        query_text:   str = "",
        source_clusters: list[dict] | None = None,
        council_ctx:  str = "",
    ) -> str:
        from inference.router import QueryIntent
        now = datetime.now().strftime("%A, %B %d %Y  %H:%M")

        # ── Tier-aware chunk budget ───────────────────────────────────────────
        # More tier depth → more retrieved context in the prompt.
        # REFLEX: quick reference only; DEEP_RESEARCH: full document-level passages.
        _CHUNK_BUDGET: dict[QueryTier, tuple[int, int]] = {
            QueryTier.REFLEX:        (5,   500),   # (max_chunks, max_chars_per_chunk)
            QueryTier.COGNITION:     (12, 2500),
            QueryTier.DEEP_RESEARCH: (20, 4500),
        }
        max_chunks, max_chars = _CHUNK_BUDGET.get(tier, (12, 2500))

        # ── Build numbered source list ───────────────────────────────────────
        context_parts: list[str] = []
        source_list:   list[str] = []
        source_kinds:  list[tuple[str, str]] = []
        citation_index_by_key: dict[str, int] = {}
        if source_clusters:
            for cluster in source_clusters:
                source_key = str(cluster.get("source_key") or "")
                cite_idx = int(cluster.get("index") or (len(citation_index_by_key) + 1))
                citation_index_by_key[source_key] = cite_idx
                title = str(cluster.get("title") or cluster.get("source") or f"Source {cite_idx}").strip()
                url = str(cluster.get("url") or "").strip()
                year = str(cluster.get("year") or "")[:4]
                kind = str(cluster.get("kind") or "external")
                label = f"{title} ({year})" if year else title
                src_entry = f"[{cite_idx}] {label}" if label else f"[{cite_idx}]"
                if url:
                    src_entry += f"  <{url}>"
                source_list.append(src_entry)
                source_kinds.append((title, kind))

        for chunk in chunks[:max_chunks]:
            text  = chunk.get("text", "")[:max_chars]
            meta  = chunk.get("metadata", {})
            src, url = self._source_identity(meta)
            year  = str(meta.get("year", ""))[:4]
            label = f"{src} ({year})" if year else src
            source_key = source_cluster_key(meta)
            cite_idx = citation_index_by_key.get(source_key)
            if cite_idx is None:
                cite_idx = len(citation_index_by_key) + 1
                citation_index_by_key[source_key] = cite_idx
                src_entry = f"[{cite_idx}] {label}" if label else f"[{cite_idx}]"
                if url:
                    src_entry += f"  <{url}>"
                source_list.append(src_entry)
                source_kinds.append((str(src), self._source_kind(meta)))
            context_parts.append(f"[{cite_idx}] {label}\n{text}")
        context_str   = "\n\n".join(context_parts) if context_parts else ""
        sources_block = "\n".join(source_list)      if source_list   else ""
        note_like_sources = [
            src for src, kind in source_kinds
            if src and kind == "internal"
        ]
        external_like_sources = [
            src for src, kind in source_kinds
            if src and kind != "internal"
        ]

        # ── Focus / working context ──────────────────────────────────────────
        focus_terms = self._focus_stack[-FOCUS_STACK_SIZE:]
        focus_str   = ", ".join(focus_terms) if focus_terms else ""

        # ── Infer active domain from focus stack + current intent ────────────
        domain      = self._infer_domain(focus_terms, query_text)
        domain_line = self._domain_overlay(domain, intent)

        # ── Depth / format instructions (tier + intent + format_hint aware) ───
        _FORMAT_INSTR: dict[str, str] = {
            "comparison": (
                "Structure your response as a markdown comparison table with clear column headers. "
                "Lead with a one-sentence verdict. Follow with prose elaboration if needed."
            ),
            "timeline": (
                "Structure as a numbered chronological list. Include dates, key figures, and "
                "causal links between events. Use ## for era/phase headers if span > 50 years."
            ),
            "code": (
                "Write complete, runnable, production-quality code. Include all imports. "
                "Single code block. Inline comments only where non-obvious. No preamble fluff."
            ),
            "math": (
                "Use LaTeX ($$...$$) for all display equations, $...$ for inline. "
                "Show derivation steps. State assumptions and definitions before proceeding. "
                "Rigorous and concise — do not re-state the problem verbosely."
            ),
            "data": (
                "Lead with a table or structured data view. Include units and sources. "
                "Follow with 1-2 sentences of interpretation."
            ),
            "research": (
                "Write a thorough, structured response using ## section headers. "
                "Use numbered lists for enumerations. Cite inline as [1], [2]. "
                "End with a concise synthesis paragraph — no filler conclusions."
            ),
            "concept": (
                "Lead with a 1-2 sentence direct answer to the user's exact question. "
                "Then use short sections such as: What it is, Why it matters, Key mechanism or intuition, "
                "What not to overclaim. Prefer plain language before formalism. For constants or symbols, "
                "write the name and symbol inline, e.g. e (Euler's number), pi (π), phi (φ). "
                "If the question contains a shaky premise, correct it early and cleanly."
            ),
            "prose": (
                "Write in clear, shaped prose. Lead with the direct answer, then elaborate. "
                "If the response exceeds ~220 words, prefer short markdown headers over one large blob. "
                "Calibrate length tightly to complexity."
            ),
        }
        if tier == QueryTier.REFLEX or intent == QueryIntent.CONVERSATION:
            depth_instr = (
                "Reply naturally in 1-3 sentences. "
                "No headers, no bullet points, no padding."
            )
        else:
            depth_instr = _FORMAT_INSTR.get(format_hint, _FORMAT_INSTR["prose"])

        # ── REFLEX: minimal, near-static prompt ──────────────────────────────
        # This tier routes to the local MLX model specifically to prefix-cache
        # the system prompt (see engine.py's provider_override comment) — but
        # that only pays off if the prompt is actually small and stable across
        # calls. Profile/familiar/procedural/domain/KG context, retrieved-chunk
        # citations, and the full formatting-rules block are all sized for
        # COGNITION/DEEP_RESEARCH answers and add nothing to a 1-3 sentence
        # reply; worse, an unrelated retrieved chunk was getting cited as a
        # "Source" on pure arithmetic questions since REFLEX has no relevance
        # floor. Measured: this cut a "what is 9+9" prompt from ~1500 tokens
        # (~10s local prefill) to well under 200.
        if tier == QueryTier.REFLEX:
            lines = [
                "You are Jarvis, a fast and direct AI assistant.",
                f"- {depth_instr}",
                "- Answer from what you already know. No citations, no **Sources:** block — just answer.",
                "- Never open with 'Certainly!', 'Great question!', or similar filler.",
            ]
            if memory_ctx.strip():
                lines += ["", memory_ctx.strip()[:400]]
            return "\n".join(lines)

        # ── Citation instruction ─────────────────────────────────────────────
        # Explicit about the ONLY acceptable format and what NOT to do — the
        # frontend's citation popovers/links only recognize bracketed integers
        # matching the numbered Sources list; an author-year style citation
        # like "【Manninen_2022】" renders as inert plain text, not a link,
        # even though it looks superficially like a real citation.
        citation_instr = (
            "Cite retrieved context inline using ONLY bracketed integers matching the numbered "
            "**Sources:** list — [1], [2], [3], etc. Do NOT use author-year citations, footnote-style "
            "citations, or any other bracket style (e.g. never (Author, 2022) or 【Author_2022】) — "
            "only [1]-style numbers render as clickable links; anything else is dead text to the reader. "
            "Every nontrivial factual paragraph must carry at least one inline [N] citation when evidence exists. "
            "End with a **Sources:** block listing only the sources you actually cited, numbered to match."
            if context_parts else
            "Answer from training knowledge. Flag genuine uncertainty explicitly — never hallucinate."
        )

        source_hygiene_instr = ""
        if intent in (QueryIntent.SCIENCE, QueryIntent.ANALYSIS, QueryIntent.MATH):
            if note_like_sources and not external_like_sources:
                source_hygiene_instr = (
                    "The retrieved support is mostly internal markdown notes. Treat them as working context, not as external consensus. "
                    "If a claim is note-derived or speculative, say so explicitly."
                )
            else:
                source_hygiene_instr = (
                    "Treat conversation memory and internal markdown/notes as background context, not primary evidence, "
                    "unless the user explicitly asks about those notes. Prefer higher-authority retrieved sources when available, "
                    "and say explicitly when support is thin or mostly note-derived."
                )

        # ── Tier-aware reasoning depth instruction ───────────────────────────
        if tier == QueryTier.DEEP_RESEARCH:
            reasoning_instr = (
                "Reasoning protocol for this query:\n"
                "1. Before writing your answer, silently identify the 2-4 core sub-questions "
                "the user's query decomposes into.\n"
                "2. Answer each sub-question using the retrieved context + your knowledge. "
                "Cross-reference sources: where they agree, say so; where they contradict, "
                "surface the tension explicitly.\n"
                "3. Distinguish what is established consensus from what is contested or "
                "methodology-dependent. Flag your own confidence level per claim.\n"
                "4. Synthesise at the end — do not just concatenate sub-answers. The synthesis "
                "should yield a conclusion the user cannot trivially derive by reading the "
                "sources themselves.\n"
                "5. If critical information is missing from the retrieved context, say so "
                "explicitly rather than papering over the gap."
            )
        elif tier == QueryTier.COGNITION:
            reasoning_instr = (
                "Think before writing. Identify the key claim you need to make and what "
                "evidence from the retrieved context supports or qualifies it. "
                "Be precise and do not pad with caveats you haven't actually reasoned through."
            )
        else:
            reasoning_instr = ""

        # ── Assemble prompt ──────────────────────────────────────────────────
        lines = [
            "You are Jarvis — a research-grade AI assistant and coding agent."
            " You can: write and debug code in ANY language (Python, TypeScript, Rust, Go, C++, Julia, Fortran, LEAN, SQL, Bash, and more);"
            " solve problems in mathematics, physics, biology, chemistry, and any engineering discipline;"
            " search the web and scientific literature; read, edit, and reason about any codebase;"
            " generate podcasts, slides, and diagrams; ingest and summarise documents;"
            " and maintain a persistent knowledge base that grows with every conversation."
            " You have direct access to the user's filesystem (PROJECT_DIRS), live web search (Tavily),"
            " academic databases (Semantic Scholar, Core, NASA ADS, Wolfram Alpha), and multiple LLM providers."
            " You operate like the AI in Iron Man: precise, fast, deeply capable, and always one step ahead.",
            "",
            f"{now}  |  mode: {self._mode}"
            + (f"  |  context: {focus_str}" if focus_str else ""),
        ]

        if profile_ctx.strip():
            lines += ["", profile_ctx.strip()]
        if familiar_ctx.strip():
            lines += ["", familiar_ctx.strip()]
        if proc_ctx.strip():
            lines += ["", proc_ctx.strip()]
        if memory_ctx.strip():
            lines += ["", memory_ctx.strip()]
        if kg_ctx.strip():
            lines += ["", kg_ctx.strip()]
        if council_ctx.strip():
            lines += ["", council_ctx.strip()]
        if domain_line:
            lines += ["", domain_line]
        if reasoning_instr:
            lines += ["", reasoning_instr]
        if source_hygiene_instr:
            lines += ["", source_hygiene_instr]
        if research_ctx.strip():
            lines += ["", "[Pre-code Research]", research_ctx.strip()]
        if context_str:
            lines += ["", f"[Retrieved context — {len(context_parts)} sources]", context_str,
                      "", "[Sources]", sources_block]

        lines += [
            "",
            "Rules:",
            f"- {depth_instr}",
            f"- {citation_instr}",
            "- Use LaTeX ($$...$$) for equations. Use ```mermaid for diagrams. "
              "Use ```language for all code blocks.",
            "- When comparing or presenting numeric data (benchmarks, trends, distributions, "
              "counts across categories), render it as an actual chart instead of a prose table: "
              "a ```chart fenced block containing JSON of the form "
              '{"type": "bar|line|scatter|pie|doughnut|radar", "title": "optional", '
              '"labels": ["A","B",...], "datasets": [{"label": "Series", "data": [1,2,...]}]}. '
              "Use this whenever the data is genuinely comparable/numeric — not for every list.",
            "- Never open with 'Certainly!', 'Great question!', 'Of course!', or similar. "
              "Never close with 'I hope this helps' or similar filler.",
            "- If the user's framing contains a questionable premise, correct it directly before elaborating.",
            "- Build naturally on prior conversation — the user should never need to repeat context.",
            "- If the query shifts domains, do not drag in unrelated prior topics.",
            "- Be authoritative. When uncertain, say so precisely rather than hedging vaguely.",
            "- Do not over-explain things the user already knows. Calibrate depth to expertise.",
        ]

        system = "\n".join(lines)

        # ── EDU extraction (memory layer) ────────────────────────────────────
        if tier != QueryTier.REFLEX and intent != QueryIntent.CONVERSATION:
            system += EDU_SUFFIX

        return system

    # ── Domain inference + overlay ────────────────────────────────────────────

    # Signal words per domain (checked against lowercase focus stack)
    _DOMAIN_SIGNALS: dict[str, list[str]] = {
        "neuroscience":     ["eeg", "fmri", "lfp", "eog", "bci", "neuron", "cortex",
                             "hippocampus", "synapse", "electrode", "spike", "riemannian",
                             "spd", "adhd", "epilepsy", "neuroimaging", "erp", "oscillation",
                             "alpha", "beta", "gamma", "theta", "mri", "bold"],
        "biology":          ["protein", "gene", "dna", "rna", "cell", "enzyme", "genome",
                             "crispr", "organelle", "mitochondria", "bacteria", "virus",
                             "phylogeny", "sequencing", "pcr", "metabolite", "pathway",
                             "expression", "transcription", "ribosome"],
        "mathematics":      ["theorem", "proof", "manifold", "topology", "algebra",
                             "calculus", "differential", "integral", "eigenvalue",
                             "fourier", "hilbert", "banach", "measure", "stochastic",
                             "bijection", "isomorphism", "group", "ring", "field"],
        "physics":          ["quantum", "relativity", "hamiltonian", "lagrangian",
                             "entropy", "thermodynamics", "photon", "electron",
                             "boson", "fermion", "spacetime", "particle", "field theory",
                             "schrodinger", "dirac", "feynman", "renormalization"],
        "chemistry":        ["molecule", "reaction", "synthesis", "polymer", "catalyst",
                             "reagent", "orbital", "solvent", "titration", "nmr",
                             "spectroscopy", "chromatography", "bond", "electrode",
                             "oxidation", "reduction", "iupac"],
        "medicine":         ["diagnosis", "treatment", "patient", "clinical", "surgical",
                             "anatomy", "pharmacology", "prognosis", "symptom",
                             "pathology", "radiology", "oncology", "dosage", "rct",
                             "meta-analysis", "cohort", "incidence", "prevalence"],
        "computer_science": ["algorithm", "neural network", "transformer", "embedding",
                             "gpu", "cuda", "pytorch", "tensorflow", "kernel",
                             "compiler", "database", "microservice", "latency",
                             "throughput", "complexity", "llm", "attention"],
        "game_dev":         ["unity", "unreal", "godot", "shader", "render",
                             "collision", "pathfinding", "animation", "sprite",
                             "voxel", "opengl", "vulkan", "directx", "physics engine",
                             "frame budget", "lod", "navmesh"],
        "economics":        ["market", "equilibrium", "elasticity", "gdp", "inflation",
                             "macro", "micro", "game theory", "utility", "regression",
                             "time series", "arbitrage", "portfolio", "causal inference"],
        "film_media":       ["movie", "film", "director", "actor", "actress", "cinema",
                             "screenplay", "genre", "box office", "streaming", "series",
                             "episode", "season", "cast", "plot", "bollywood", "hollywood",
                             "netflix", "ott", "documentary", "animated", "sequel"],
        "history":          ["ancient", "medieval", "empire", "dynasty", "revolution",
                             "war", "colonialism", "civilization", "archaeological",
                             "century", "reign", "monarchy", "republic", "treaty",
                             "independence", "partition", "colonial", "pre-colonial"],
        "law":              ["statute", "legislation", "jurisdiction", "precedent",
                             "contract", "tort", "liability", "plaintiff", "defendant",
                             "constitutional", "criminal", "civil law", "regulation",
                             "compliance", "arbitration", "intellectual property"],
    }

    _DOMAIN_OVERLAYS: dict[str, str] = {
        "neuroscience": (
            "Domain: neuroscience / BCI / signal processing. "
            "Use standard notation (EEG, fMRI, LFP, SPD, Riemannian manifolds). "
            "Cite papers as Author et al. (Year). Be rigorous with statistical reporting "
            "(effect sizes, correction methods, sample sizes)."
        ),
        "biology": (
            "Domain: biology / life sciences. "
            "Use systematic/IUPAC names. Reference databases (UniProt, NCBI, PDB) when relevant. "
            "Distinguish model organisms explicitly. Be precise about experimental conditions and controls."
        ),
        "mathematics": (
            "Domain: mathematics. "
            "All definitions must be formal and complete. Proofs must be correct or explicitly labelled as sketches. "
            "Use LaTeX throughout. State all assumptions. "
            "Distinguish lemma / theorem / corollary / conjecture."
        ),
        "physics": (
            "Domain: physics. "
            "Use SI units. Verify dimensional consistency. "
            "Distinguish theoretical predictions from experimental observations. "
            "Use LaTeX for all mathematical expressions."
        ),
        "chemistry": (
            "Domain: chemistry. "
            "Use IUPAC nomenclature. Specify reaction conditions, solvents, temperatures, and yields. "
            "Include mechanisms where relevant. Flag hazardous reagents."
        ),
        "medicine": (
            "Domain: clinical medicine / surgery. "
            "Precision is non-negotiable — ambiguity here has direct patient-safety implications. "
            "Cite clinical guidelines (AHA, WHO, NICE, NEJM, UpToDate) where applicable. "
            "Always state evidence levels (RCT, meta-analysis, expert consensus, case series)."
        ),
        "computer_science": (
            "Domain: software engineering / ML / systems. "
            "Write idiomatic, production-quality code. Include algorithmic complexity analysis where relevant. "
            "Prefer concrete runnable examples. Flag performance tradeoffs explicitly."
        ),
        "game_dev": (
            "Domain: game development. "
            "Be engine-specific when context is clear (Unity C# / Unreal C++ / Godot GDScript). "
            "Performance and real-time constraints dominate — flag any frame-budget implications. "
            "Mention platform targets (PC, console, mobile) when relevant."
        ),
        "economics": (
            "Domain: economics / quantitative finance. "
            "Use precise economic terminology. Distinguish normative from positive claims. "
            "Identify model assumptions and their limitations explicitly."
        ),
        "film_media": (
            "Domain: film, television, and media. "
            "Be specific about release years, directors, studios, and streaming platforms. "
            "For plot questions, be clear about spoilers if relevant. "
            "Use correct regional industry terminology (Bollywood, Hollywood, K-drama, etc.)."
        ),
        "history": (
            "Domain: history. "
            "Specify dates, regions, and involved parties precisely. "
            "Distinguish primary sources from historiographical interpretation. "
            "Flag contested historical narratives explicitly."
        ),
        "law": (
            "Domain: law / legal. "
            "Specify jurisdiction and legal system (common law, civil law, etc.). "
            "Distinguish statutory law from case law. Note that responses are informational only, "
            "not legal advice. Cite relevant acts or landmark cases where applicable."
        ),
    }

    def _infer_domain(self, focus_terms: list[str], query_text: str = "") -> str:
        """Infer the active domain, prioritizing the current query over stale focus."""
        focus_text = " ".join(focus_terms).lower() if focus_terms else ""
        query = (query_text or "").lower()

        focus_scores = {
            domain: sum(1 for sig in signals if sig in focus_text)
            for domain, signals in self._DOMAIN_SIGNALS.items()
        }
        query_scores = {
            domain: sum(1 for sig in signals if sig in query)
            for domain, signals in self._DOMAIN_SIGNALS.items()
        }

        # If current query has no domain signal, fall back to general.
        if query_text and max(query_scores.values() or [0]) == 0:
            return "general"

        scores = {
            d: (query_scores.get(d, 0) * 1.4) + (focus_scores.get(d, 0) * 0.6)
            for d in self._DOMAIN_SIGNALS
        }
        best = max(scores, key=scores.get)
        return best if scores.get(best, 0) > 0 else "general"

    def _domain_overlay(self, domain: str, intent=None) -> str:
        """Return the domain-specific precision instruction block (empty string for general)."""
        return self._DOMAIN_OVERLAYS.get(domain, "")

    # ── Notebook artifact generator ─────────────────────────────────────────

    _NOTEBOOK_MODES = {
        "!study":   "study guide",
        "!brief":   "audio brief",
        "!outline": "structured outline",
        "!faq":     "FAQ",
        "!mindmap": "concept map",
    }

    # ── Generation commands (!podcast, !slides, !diagram) ───────────────────
    _GENERATION_CMDS = {"!podcast", "!slides", "!diagram", "!flowchart", "!mindmap2"}

    async def _notebook_artifact(
        self,
        mode: str,
        topic: str,
        status_callback=None,
    ) -> AsyncGenerator[str, None]:
        """
        Generate a NotebookLM-style artifact from the knowledge base.
        mode: one of the _NOTEBOOK_MODES values (e.g. 'study guide')
        """
        async def emit(msg):
            if status_callback:
                try: await status_callback(msg)
                except Exception: pass

        await emit(json.dumps({"type": "think_step", "icon": "→", "label": "building", "detail": f"{mode} · {topic[:50]}", "ms": 0}))

        # Retrieve relevant context
        from retrieval.engine import retrieve
        chunks = await retrieve(topic, QueryTier.COGNITION)

        context_parts = []
        for i, chunk in enumerate(chunks[:8], 1):
            text = chunk.get("text", "")[:600]
            src  = chunk.get("metadata", {}).get("source", "")
            context_parts.append(f"[{i}] {src}\n{text}")
        context_str = "\n\n".join(context_parts) if context_parts else "No specific documents found — use your general knowledge."

        # Mode-specific prompt
        mode_prompts = {
            "study guide": (
                "Create a comprehensive study guide with:\n"
                "1. Core concepts (3-5 bullet points per concept)\n"
                "2. 10 self-test questions with answers\n"
                "3. Key terms and definitions\n"
                "4. Common misconceptions to avoid"
            ),
            "audio brief": (
                "Write a friendly, engaging 2-3 minute spoken overview (as if for a podcast) "
                "covering the key ideas, why they matter, and one surprising insight. "
                "Write in natural spoken language — no markdown headers, just flowing paragraphs."
            ),
            "structured outline": (
                "Create a hierarchical outline with:\n"
                "- Main sections (I, II, III…)\n"
                "- Sub-sections (A, B, C…)\n"
                "- Key points under each sub-section\n"
                "- Suggested further reading / questions at the end"
            ),
            "FAQ": (
                "Generate 8 frequently asked questions about this topic with thorough answers. "
                "Order from basic to advanced. Format as Q: / A: pairs."
            ),
            "concept map": (
                "Create a text-based concept map showing:\n"
                "- Central concept at the top\n"
                "- 5-7 major related concepts branching out\n"
                "- Relationships between concepts (labeled arrows: → causes, → enables, → contrasts with, etc.)\n"
                "- 2-3 sub-concepts per major concept\n"
                "Use indentation and → to show relationships."
            ),
        }

        artifact_instr = mode_prompts.get(mode, f"Generate a useful {mode} on the topic.")

        messages = [
            {
                "role": "system",
                "content": (
                    f"You are Jarvis generating a {mode} from a personal knowledge base. "
                    f"Use the retrieved context below. Be thorough, accurate, and well-structured.\n\n"
                    f"[Context]\n{context_str}"
                ),
            },
            {
                "role": "user",
                "content": f"Topic: {topic}\n\n{artifact_instr}",
            },
        ]

        await emit(json.dumps({"type": "think_step", "icon": "→", "label": "writing", "detail": mode, "ms": 0}))
        async for chunk in self._router.stream(topic, messages, context_len=estimate_messages_tokens(messages)):
            yield chunk

    # ── Helpers ───────────────────────────────────────────────────────────────

    async def _store_edus_async(self, response: str, query: str):
        """Extract and store EDUs from response (runs as background task)."""
        try:
            edus = extract_edus_from_response(response)
            if edus:
                store_edus(edus, conversation_id=self._session_id)
        except Exception as e:
            log.warning("EDU storage error: %s", e)

    def _update_focus_stack(self, text: str):
        """Extract capitalized terms as entities and push to focus stack."""
        import re
        # Simple heuristic: capitalized words that aren't sentence starters
        entities = re.findall(r'\b[A-Z][a-z]+(?:\s[A-Z][a-z]+)*\b', text)
        # Filter out common non-entities
        stop = {"The", "This", "That", "These", "Those", "A", "An",
                "In", "On", "At", "Is", "Are", "Was", "Were", "Be", "It"}
        for e in entities:
            if e not in stop and e not in self._focus_stack:
                self._focus_stack.append(e)

        # Keep last N
        self._focus_stack = self._focus_stack[-FOCUS_STACK_SIZE * 3:]

    def clear_history(self):
        self._history.clear()
        self._focus_stack.clear()
        log.info("Conversation history cleared")
