"""
Connectors — Unified orchestration hub that wires ALL Jarvis subsystems together.

Maps external tool concepts to Jarvis's existing + new capabilities:
  Agency         → sub_agents.py + planner.py (multi-agent workflows)
  PromptFoo      → eval.py + benchmark.py (prompt testing + latency profiling)
  MicroFish      → debate.py prediction type + research_pipeline.py (market/trend analysis)
  Impeccable     → templates.py + generation/ (clean UI/output scaffolding)
  OpenViking     → memory/lightrag.py + agents/memory.py + context.py (agent long-term memory)
  NanoChat       → finetune.py (MLX LoRA personal micro-LLM)
  Recall.ai      → pipeline/meetings.py (meeting bot API integration)

This module is the integration glue — it doesn't duplicate existing code,
it composes existing subsystems into higher-order workflows.

Usage (from conversation engine):
    !predict <topic>    — multi-agent prediction engine (MicroFish-style)
    !workflow <task>     — multi-agent pipeline: plan → research → code → review
    !finetune            — train personal micro-LLM on your data (NanoChat-style)
    !bench               — full benchmark suite (latency, memory, accuracy)
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import subprocess
import time
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Awaitable, Optional

log = logging.getLogger(__name__)

LLMFn = Callable[..., Awaitable[str]]


def _result_field(item, key: str, default=None):
    """Read a field from either a dict result or a dataclass/object result."""
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def _truncate(text: str, limit: int = 500) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "..."


def _resolve_project_root(project_path: str | Path | None) -> Path | None:
    """Resolve a workspace path into a usable project root."""
    if not project_path:
        return None
    try:
        root = Path(project_path).expanduser().resolve()
    except Exception:
        return None
    if root.is_file():
        root = root.parent
    if root.exists() and root.is_dir():
        return root
    return None


def _run_command_sync(command: list[str], cwd: Path, timeout: int = 45) -> dict:
    """Run a command synchronously and return a structured result."""
    pretty = " ".join(command)
    try:
        completed = subprocess.run(
            command,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        output = "\n".join(
            part.strip()
            for part in (completed.stdout, completed.stderr)
            if part and part.strip()
        ).strip()
        return {
            "command": pretty,
            "ok": completed.returncode == 0,
            "returncode": completed.returncode,
            "output": output,
        }
    except FileNotFoundError:
        return {
            "command": pretty,
            "ok": False,
            "returncode": 127,
            "output": f"Command not found: {command[0]}",
        }
    except subprocess.TimeoutExpired:
        return {
            "command": pretty,
            "ok": False,
            "returncode": 124,
            "output": f"Timed out after {timeout}s",
        }
    except Exception as exc:
        return {
            "command": pretty,
            "ok": False,
            "returncode": 1,
            "output": str(exc),
        }


async def _emit_status(status_cb: Optional[Callable], *, icon: str, label: str, detail: str = "") -> None:
    if status_cb:
        try:
            await status_cb(json.dumps({
                "type": "think_step",
                "icon": icon,
                "label": label,
                "detail": detail,
                "ms": 0,
            }))
        except Exception:
            pass


# ═══════════════════════════════════════════════════════════════════════════════
# 1. PREDICTION ENGINE  (MicroFish-style multi-agent forecasting)
#    Composes: debate.py (prediction type) + research_pipeline.py + open_scale.py
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class PredictionSignal:
    """One signal from a data source or agent."""
    source: str          # "arxiv" | "openalex" | "gdelt" | "bull" | "bear" | "bayesian"
    signal: str          # "bullish" | "bearish" | "neutral"
    confidence: float    # 0.0-1.0
    reasoning: str
    data_points: list[str] = field(default_factory=list)


@dataclass
class PredictionResult:
    """Full prediction output."""
    topic: str
    signals: list[PredictionSignal]
    consensus: str          # "bullish" | "bearish" | "mixed" | "uncertain"
    confidence: float
    synthesis: str
    time_horizon: str
    data_sources_used: int
    debate_summary: str
    duration_sec: float


class PredictionEngine:
    """
    Multi-agent prediction engine.

    Pipeline:
      1. Research sweep — gather real data (arXiv, OpenAlex, GDELT news, web)
      2. Data analysis — extract quantitative signals from research
      3. Multi-agent debate — Bull vs Bear vs Bayesian (prediction archetype)
      4. Synthesis — weighted consensus from data + debate
    """

    def __init__(self, llm_fn: LLMFn) -> None:
        self.llm_fn = llm_fn

    async def predict(
        self,
        topic: str,
        time_horizon: str = "6-12 months",
        status_cb: Optional[Callable] = None,
    ) -> PredictionResult:
        t0 = time.time()
        signals: list[PredictionSignal] = []

        async def emit(msg: str) -> None:
            if status_cb:
                try:
                    await status_cb(json.dumps({
                        "type": "think_step", "icon": "📊",
                        "label": msg, "detail": "", "ms": 0,
                    }))
                except Exception:
                    pass

        # ── Step 1: Research sweep ────────────────────────────────────────────
        await emit("gathering data signals")
        research_signals = await self._research_sweep(topic)
        signals.extend(research_signals)
        data_count = len(research_signals)

        # ── Step 2: Multi-agent debate (prediction archetype) ─────────────────
        await emit("prediction debate: bull vs bear vs bayesian")
        debate_summary, debate_signals = await self._run_prediction_debate(
            topic, time_horizon, research_signals, status_cb=status_cb,
        )
        signals.extend(debate_signals)

        # ── Step 3: Synthesis ─────────────────────────────────────────────────
        await emit("synthesizing prediction")
        consensus, confidence, synthesis = await self._synthesize(
            topic, time_horizon, signals
        )

        return PredictionResult(
            topic=topic,
            signals=signals,
            consensus=consensus,
            confidence=confidence,
            synthesis=synthesis,
            time_horizon=time_horizon,
            data_sources_used=data_count,
            debate_summary=debate_summary,
            duration_sec=time.time() - t0,
        )

    async def _research_sweep(self, topic: str) -> list[PredictionSignal]:
        """Gather real data from multiple sources."""
        signals: list[PredictionSignal] = []
        try:
            from .open_scale import route_and_search
            results = await route_and_search(topic, intent="research")
            # Extract signals from research results
            if results:
                data_points = [
                    _truncate(str(_result_field(r, "title", "")), 80)
                    for r in results[:8]
                    if _result_field(r, "title")
                ]
                signals.append(PredictionSignal(
                    source="research_data",
                    signal="neutral",
                    confidence=0.5,
                    reasoning=f"Found {len(results)} relevant sources on {topic}",
                    data_points=data_points,
                ))
        except Exception as exc:
            log.debug("Research sweep partial failure: %s", exc)

        # GDELT news signals
        try:
            from .open_scale import search_gdelt
            news = await search_gdelt(topic, max_results=5)
            if news:
                points = [
                    _truncate(str(_result_field(n, "title", "")), 80)
                    for n in news[:5]
                    if _result_field(n, "title")
                ]
                signals.append(PredictionSignal(
                    source="gdelt_news",
                    signal="neutral",
                    confidence=0.4,
                    reasoning=f"{len(news)} recent news articles on {topic}",
                    data_points=points,
                ))
        except Exception as exc:
            log.debug("GDELT sweep partial failure: %s", exc)

        return signals

    async def _run_prediction_debate(
        self,
        topic: str,
        horizon: str,
        data_signals: list[PredictionSignal],
        status_cb: Optional[Callable] = None,
    ) -> tuple[str, list[PredictionSignal]]:
        """Run the prediction-type debate and extract signals."""
        data_ctx = ""
        for s in data_signals:
            if s.data_points:
                data_ctx += f"\n[{s.source}]: {'; '.join(s.data_points[:3])}"

        enriched_topic = (
            f"{topic}\n\nTime horizon: {horizon}\n"
            f"Available data signals:{data_ctx or ' (no external data available)'}"
        )

        try:
            from .debate import get_debate_orchestrator
            orchestrator = get_debate_orchestrator(self.llm_fn)
            result = await orchestrator.debate(
                topic=enriched_topic,
                debate_type="prediction",
                rounds=2,
                status_callback=status_cb,
            )

            signals = []
            for arg in result.arguments:
                sig = "neutral"
                name_lower = arg.debater.lower()
                if "bull" in name_lower:
                    sig = "bullish"
                elif "bear" in name_lower:
                    sig = "bearish"
                signals.append(PredictionSignal(
                    source=f"debate_{arg.debater}",
                    signal=sig,
                    confidence=0.65,
                    reasoning=arg.content[:200],
                ))

            return result.synthesis or "", signals
        except Exception as exc:
            log.warning("Prediction debate failed: %s", exc)
            return f"Debate unavailable: {exc}", []

    async def _synthesize(
        self, topic: str, horizon: str, signals: list[PredictionSignal],
    ) -> tuple[str, float, str]:
        """Weighted consensus from all signals."""
        signal_text = "\n".join(
            f"- [{s.source}] {s.signal} (conf={s.confidence:.0%}): {s.reasoning[:150]}"
            for s in signals
        )
        prompt = (
            f"You are a prediction analyst. Synthesize these signals about: {topic}\n"
            f"Time horizon: {horizon}\n\n"
            f"Signals:\n{signal_text}\n\n"
            "Respond ONLY with JSON:\n"
            '{"consensus": "bullish|bearish|mixed|uncertain",'
            ' "confidence": 0.65,'
            ' "synthesis": "2-3 sentence synthesis with specific reasoning"}'
        )
        try:
            raw = await self.llm_fn(
                [{"role": "user", "content": prompt}],
                provider="gemma3_12b", max_tokens=300, temperature=0.3,
            )
            m = re.search(r'\{[\s\S]+\}', raw)
            if m:
                d = json.loads(m.group())
                return (
                    d.get("consensus", "uncertain"),
                    float(d.get("confidence", 0.5)),
                    d.get("synthesis", ""),
                )
        except Exception as exc:
            log.warning("Prediction synthesis failed: %s", exc)
        return "uncertain", 0.4, "Unable to synthesize prediction."


def format_prediction(result: PredictionResult) -> str:
    """Format prediction result as Markdown."""
    icon = {"bullish": "📈", "bearish": "📉", "mixed": "⚖️", "uncertain": "❓"}.get(
        result.consensus, "❓"
    )
    lines = [
        f"# {icon} Prediction — {result.topic}",
        f"*{result.time_horizon} · {result.data_sources_used} data sources · "
        f"{result.duration_sec:.1f}s*\n",
        f"## Consensus: **{result.consensus.upper()}** ({result.confidence:.0%} confidence)\n",
        result.synthesis, "",
        "## Signal Breakdown",
    ]
    for s in result.signals:
        sig_icon = {"bullish": "🟢", "bearish": "🔴", "neutral": "⚪"}.get(s.signal, "⚪")
        lines.append(f"- {sig_icon} **{s.source}** ({s.signal}, {s.confidence:.0%}): {s.reasoning[:200]}")
        if s.data_points:
            for dp in s.data_points[:3]:
                lines.append(f"  - {dp}")

    if result.debate_summary:
        lines += ["", "## Expert Debate Summary", result.debate_summary[:1000]]
    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════════════════════════
# 2. WORKFLOW ENGINE  (Agency-style multi-agent pipelines)
#    Composes: sub_agents.py + planner.py + templates.py + verification.py
#              + code_intelligence.py + research_pipeline.py + languages.py
# ═══════════════════════════════════════════════════════════════════════════════

@dataclass
class WorkflowStep:
    agent_type: str
    task: str
    status: str = "pending"  # pending | running | done | failed
    result: str = ""
    duration_ms: float = 0


@dataclass
class WorkflowResult:
    task: str
    steps: list[WorkflowStep]
    success: bool
    final_output: str
    total_duration_sec: float
    artifacts: list[dict] = field(default_factory=list)


class WorkflowEngine:
    """
    Multi-agent pipeline orchestrator.

    Chains specialized agents in dependency order:
      1. Research Agent — gather context, find SOTA libraries
      2. Architect Agent — design solution, select language/framework
      3. Code Agent — implement the solution
      4. Review Agent — lint + typecheck + test

    Each agent's output becomes the next agent's input (artifact mediation).
    Falls back gracefully if any step fails (skip-ahead with context).
    """

    def __init__(self, llm_fn: LLMFn) -> None:
        self.llm_fn = llm_fn
        self.memory_store = AgentMemoryStore(llm_fn)

    async def _build_repo_context(
        self,
        project_root: Path,
        task: str,
        status_cb: Optional[Callable] = None,
    ) -> dict:
        """Build a compact repo-aware context bundle for workflow prompts."""
        repo_context: dict = {"project_root": str(project_root)}

        await _emit_status(status_cb, icon="🧭", label="repo preflight", detail=str(project_root))

        def _collect() -> dict:
            bundle: dict = {"project_root": str(project_root)}

            try:
                from .code_intelligence import build_repo_map

                repo_map = build_repo_map(str(project_root), max_files=240)
                top_files = [fa.path for fa in repo_map.files[:20]]
                bundle["repo_map_summary"] = (
                    f"{len(repo_map.files)} files · {repo_map.total_symbols} symbols · {repo_map.total_lines} lines"
                )
                bundle["repo_languages"] = repo_map.languages
                bundle["repo_top_files"] = top_files
            except Exception as exc:
                bundle["repo_map_error"] = str(exc)

            try:
                from .project_index import project_index_stats, search_project_index

                stats = project_index_stats(project_root)
                bundle["project_index_stats"] = stats
                if stats.get("chunks", 0):
                    hits = search_project_index(project_root, task, top_k=6)
                    if hits:
                        bundle["semantic_hits"] = hits
            except Exception as exc:
                bundle["project_index_error"] = str(exc)

            try:
                from .sota_patterns import localize_files

                ranked = localize_files(task, str(project_root), top_n=8)
                if ranked:
                    bundle["localized_files"] = [
                        {
                            "path": item.path,
                            "score": round(item.score, 2),
                            "reasons": item.reasons[:4],
                        }
                        for item in ranked
                    ]
            except Exception as exc:
                bundle["localize_error"] = str(exc)

            try:
                git_probe = subprocess.run(
                    ["git", "-C", str(project_root), "rev-parse", "--is-inside-work-tree"],
                    capture_output=True,
                    text=True,
                    timeout=2,
                )
                if git_probe.returncode == 0 and git_probe.stdout.strip() == "true":
                    git_status = subprocess.run(
                        ["git", "-C", str(project_root), "status", "--short", "--branch"],
                        capture_output=True,
                        text=True,
                        timeout=2,
                    )
                    bundle["git_status"] = [
                        line.strip()
                        for line in git_status.stdout.splitlines()
                        if line.strip()
                    ][:12]
            except Exception as exc:
                bundle["git_status_error"] = str(exc)

            focused = []
            for item in bundle.get("localized_files", []) or []:
                path = item.get("path")
                if path and path not in focused:
                    focused.append(path)
            for item in bundle.get("semantic_hits", []) or []:
                path = item.get("path")
                if path and path not in focused:
                    focused.append(path)
            bundle["focus_files"] = focused[:10]
            bundle["focus_python_files"] = [
                path for path in focused if Path(path).suffix.lower() == ".py"
            ][:6]
            return bundle

        repo_context = await asyncio.to_thread(_collect)

        summary_parts = []
        if repo_context.get("repo_map_summary"):
            summary_parts.append(repo_context["repo_map_summary"])
        if repo_context.get("project_index_stats"):
            stats = repo_context["project_index_stats"]
            summary_parts.append(f"{stats.get('chunks', 0)} indexed chunks")
        if repo_context.get("focus_files"):
            summary_parts.append(
                "focus: " + ", ".join(repo_context["focus_files"][:5])
            )
        if repo_context.get("git_status"):
            summary_parts.append(repo_context["git_status"][0])

        repo_context["repo_context"] = "\n".join(
            [
                "Repository evidence:",
                f"- Root: {project_root}",
                *(f"- {part}" for part in summary_parts if part),
            ]
        )

        return repo_context

    async def _verify_repo(
        self,
        project_root: Path,
        repo_context: dict,
        status_cb: Optional[Callable] = None,
    ) -> dict:
        """Run lightweight repo-backed verification when a workspace is available."""
        await _emit_status(status_cb, icon="🔎", label="verification", detail=str(project_root))

        def _collect_targets() -> dict:
            targets = {
                "python_files": [],
                "test_files": [],
            }

            for rel in repo_context.get("focus_python_files", []) or []:
                full = project_root / rel
                if full.exists():
                    targets["python_files"].append(rel)

            if not targets["python_files"]:
                for rel in repo_context.get("repo_top_files", []) or []:
                    if Path(rel).suffix.lower() == ".py":
                        targets["python_files"].append(rel)

            test_root = project_root / "tests"
            if test_root.exists():
                for candidate in sorted(test_root.glob("test_*.py"))[:4]:
                    try:
                        targets["test_files"].append(str(candidate.relative_to(project_root)))
                    except Exception:
                        targets["test_files"].append(str(candidate))
            return targets

        targets = await asyncio.to_thread(_collect_targets)
        verification: dict = {"targets": targets, "commands": []}

        python_files = targets.get("python_files", [])
        test_files = targets.get("test_files", [])

        commands: list[tuple[list[str], int, str]] = []
        if python_files:
            if shutil.which("ruff"):
                commands.append((["ruff", "check", *python_files[:5]], 45, "ruff"))
            if shutil.which("basedpyright"):
                commands.append((["basedpyright", *python_files[:5]], 60, "basedpyright"))
        if test_files:
            commands.append(([sys.executable, "-m", "pytest", "-q", *test_files[:3]], 90, "pytest"))

        if not commands and python_files:
            commands.append(([sys.executable, "-m", "pytest", "-q"], 90, "pytest"))

        if not commands:
            verification["report"] = "No verification targets could be inferred."
            return verification

        command_reports = []
        for command, timeout, label in commands:
            await _emit_status(status_cb, icon="🧪", label=f"running {label}", detail=" ".join(command))
            result = await asyncio.to_thread(_run_command_sync, command, project_root, timeout)
            command_reports.append(result)

        verification["commands"] = command_reports
        verification["report"] = "\n".join(
            [
                f"- {item['command']}: {'ok' if item['ok'] else 'failed'}"
                + (f" ({item['output'][:220]})" if item.get("output") else "")
                for item in command_reports
            ]
        )
        return verification

    async def execute(
        self,
        task: str,
        project_path: str | None = None,
        status_cb: Optional[Callable] = None,
    ) -> WorkflowResult:
        t0 = time.time()
        steps: list[WorkflowStep] = []
        artifacts: list[dict] = []
        context: dict = {"original_task": task}
        project_root = _resolve_project_root(project_path)

        if project_root:
            repo_context = await self._build_repo_context(project_root, task, status_cb=status_cb)
            context.update(repo_context)
            for key, value in repo_context.items():
                if key == "project_root":
                    continue
                if isinstance(value, (str, int, float, bool)):
                    artifacts.append({"type": key, "content": str(value)})
                else:
                    artifacts.append({"type": key, "content": _truncate(json.dumps(value, ensure_ascii=False, default=str), 1200)})

        async def run_step(
            step: WorkflowStep,
            label: str,
            fn: Callable[[], Awaitable[tuple[str, dict]]],
        ) -> None:
            await _emit_status(status_cb, icon="⚡", label=label)
            start = time.monotonic()
            step.status = "running"
            try:
                result_text, updates = await fn()
                step.result = _truncate(result_text, 3000)
                step.status = "done"
                context.update(updates or {})
                for key, value in (updates or {}).items():
                    if isinstance(value, str) and value.strip():
                        artifact_text = value
                    elif value not in (None, "", [], {}, ()):
                        artifact_text = json.dumps(value, ensure_ascii=False, default=str)
                    else:
                        continue
                    artifacts.append({"type": key, "content": _truncate(artifact_text, 1200)})
                await _emit_status(
                    status_cb,
                    icon="✅",
                    label=f"{step.agent_type} complete",
                    detail=_truncate(step.result, 180),
                )
            except Exception as exc:
                step.status = "failed"
                step.result = f"{step.agent_type.title()} step failed: {exc}"
                log.debug("Workflow %s step failed: %s", step.agent_type, exc)
                await _emit_status(
                    status_cb,
                    icon="⚠️",
                    label=f"{step.agent_type} failed",
                    detail=_truncate(str(exc), 180),
                )
            finally:
                step.duration_ms = (time.monotonic() - start) * 1000
                steps.append(step)

        async def do_research() -> tuple[str, dict]:
            from .languages import recommend_language
            from .research_pipeline import pre_code_research

            lang_rec = recommend_language(task)
            memory_ctx = await self.memory_store.retrieve_context(task, max_tokens=1200)
            research = await pre_code_research(task, lang_rec.language)
            libraries = research.get("libraries", [])
            library_lines = [
                f"- {lib['name']}=={lib.get('version', 'latest')}: {lib.get('description', '')[:120]}"
                for lib in libraries[:5]
            ]

            parts = [
                f"Recommended language: {lang_rec.language}",
                f"Framework: {lang_rec.framework or 'none'}",
                "",
                "[Research summary]",
                research.get("research", {}).get("summary", "No research summary available."),
            ]
            if context.get("repo_context"):
                parts += ["", "[Repository evidence]", context["repo_context"]]
            if context.get("localized_files"):
                localized_lines = [
                    f"- {item['path']} ({item['score']})"
                    for item in context["localized_files"][:6]
                ]
                parts += ["", "[Localized files]", *localized_lines]
            if context.get("semantic_hits"):
                semantic_lines = [
                    f"- {item.get('path', '')} ({item.get('score', 0)})"
                    for item in context["semantic_hits"][:6]
                ]
                parts += ["", "[Semantic hits]", *semantic_lines]
            if library_lines:
                parts += ["", "[Candidate libraries]", *library_lines]
            if memory_ctx:
                parts += ["", "[Relevant prior context]", memory_ctx]

            return "\n".join(parts), {
                "research": research.get("research", {}).get("summary", ""),
                "research_bundle": research,
                "language": lang_rec.language,
                "framework": lang_rec.framework,
                "memory_context": memory_ctx,
                "repo_focus_files": context.get("focus_files", []),
            }

        async def do_architecture() -> tuple[str, dict]:
            from .languages import recommend_language
            from .planner import build_coding_plan
            from .templates import match_template

            lang_rec = recommend_language(task)
            template = match_template(task)
            plan = build_coding_plan(task, lang_rec.language)
            ordered = list(plan.tasks.values())
            plan_lines = [
                f"{i + 1}. [{node.task_type.value}] {node.description}"
                for i, node in enumerate(ordered)
            ]

            template_lines = []
            if template:
                template_lines.append(f"Template: {template.name}")
                template_lines.append(f"Files: {', '.join(f.path for f in template.files[:8])}")
                if template.deps:
                    template_lines.append(f"Deps: {', '.join(template.deps[:10])}")

            architecture_prompt = (
                f"Goal: {task}\n\n"
                f"Research:\n{_truncate(context.get('research', ''), 1200)}\n\n"
                f"Memory context:\n{_truncate(context.get('memory_context', ''), 800)}\n\n"
                f"Repository evidence:\n{_truncate(context.get('repo_context', ''), 1200)}\n\n"
                f"Focused files:\n{_truncate(json.dumps(context.get('focus_files', []), ensure_ascii=False), 600)}\n\n"
                f"Planner DAG:\n" + "\n".join(plan_lines[:10]) + "\n\n"
                + ("\n".join(template_lines) + "\n\n" if template_lines else "")
                + "Write a concrete implementation plan with sections:\n"
                "1. Architecture\n2. File layout\n3. Execution order\n4. Verification strategy\n"
                "Keep it practical and directly actionable."
            )
            architecture = await self.llm_fn(
                [{"role": "user", "content": architecture_prompt}],
                provider="gemma3_27b",
                max_tokens=1200,
                temperature=0.35,
            )
            return architecture, {
                "architecture": architecture,
                "plan_lines": "\n".join(plan_lines),
                "template_name": template.name if template else "",
                "template_files": "\n".join(f.path for f in template.files[:12]) if template else "",
                "focus_files": context.get("focus_files", []),
            }

        async def do_implementation() -> tuple[str, dict]:
            implementation_prompt = (
                f"Task: {task}\n\n"
                f"Research summary:\n{_truncate(context.get('research', ''), 1200)}\n\n"
                f"Architecture:\n{_truncate(context.get('architecture', ''), 1500)}\n\n"
                f"Repository evidence:\n{_truncate(context.get('repo_context', ''), 1200)}\n\n"
                f"Focused files:\n{_truncate(json.dumps(context.get('focus_files', []), ensure_ascii=False), 600)}\n\n"
                f"Template files:\n{context.get('template_files', 'None')}\n\n"
                "Produce the highest-leverage implementation output for this task. "
                "If multiple files are implied, separate them clearly with headings and fenced code blocks. "
                "Prefer production-quality scaffolding over vague prose. "
                "If repo evidence is available, ground the output in those file paths."
            )
            code_result = await self.llm_fn(
                [{"role": "user", "content": implementation_prompt}],
                provider="groq_kimi",
                max_tokens=2400,
                temperature=0.25,
            )
            return code_result, {"code": code_result}

        async def do_review() -> tuple[str, dict]:
            review_prompt = (
                "Review this workflow output for correctness, scientific rigor, testing gaps, and operational risk.\n\n"
                f"Task: {task}\n\n"
                f"Architecture:\n{_truncate(context.get('architecture', ''), 1200)}\n\n"
                f"Implementation:\n{_truncate(context.get('code', ''), 2200)}\n\n"
                f"Repository evidence:\n{_truncate(context.get('repo_context', ''), 1200)}\n\n"
                "Respond with sections: Strengths, Findings, Missing Verification, Stress-Test Ideas."
            )
            review = await self.llm_fn(
                [{"role": "user", "content": review_prompt}],
                provider="gemma3_12b",
                max_tokens=1000,
                temperature=0.2,
            )
            return review, {"review": review}

        async def do_verification() -> tuple[str, dict]:
            if not project_root:
                return "Verification skipped: no project path provided.", {"verification": "skipped"}
            verification = await self._verify_repo(project_root, context, status_cb=status_cb)
            return verification.get("report", "Verification completed."), {
                "verification": verification,
            }

        await run_step(
            WorkflowStep(agent_type="research", task="research the task"),
            "workflow · researching task",
            do_research,
        )
        await run_step(
            WorkflowStep(agent_type="architect", task="design solution"),
            "workflow · designing architecture",
            do_architecture,
        )
        await run_step(
            WorkflowStep(agent_type="code", task="implement solution"),
            "workflow · implementing solution",
            do_implementation,
        )
        await run_step(
            WorkflowStep(agent_type="review", task="review code quality"),
            "workflow · reviewing code quality",
            do_review,
        )
        await run_step(
            WorkflowStep(agent_type="verification", task="repo-backed verification"),
            "workflow · verifying repo",
            do_verification,
        )

        success = any(s.agent_type == "code" and s.status == "done" for s in steps)
        if project_root and context.get("verification"):
            commands = context["verification"].get("commands") or []
            if commands:
                success = success and all(item.get("ok") for item in commands)
        final_output = context.get("code", "Workflow completed but no implementation output was generated.")

        return WorkflowResult(
            task=task,
            steps=steps,
            success=success,
            final_output=final_output,
            total_duration_sec=time.time() - t0,
            artifacts=artifacts,
        )


def format_workflow(result: WorkflowResult) -> str:
    """Format workflow result as Markdown."""
    status = "✅" if result.success else "❌"
    lines = [
        f"# {status} Workflow — {result.task}",
        f"*{len(result.steps)} steps · {result.total_duration_sec:.1f}s*\n",
        "## Pipeline Steps",
    ]
    for i, step in enumerate(result.steps, 1):
        icon = {"done": "✅", "failed": "⚠️", "pending": "⏳", "running": "🔄"}.get(
            step.status, "⏳"
        )
        lines.append(f"### {i}. {icon} {step.agent_type.title()}")
        if step.result:
            # Truncate long outputs in the summary
            preview = step.result[:500]
            if len(step.result) > 500:
                preview += "..."
            lines.append(f"```\n{preview}\n```")
        lines.append("")

    if result.artifacts:
        lines += ["## Repo Evidence"]
        for artifact in result.artifacts[:12]:
            content = artifact.get("content", "")
            lines.append(f"- **{artifact.get('type', 'artifact')}**: {content[:220]}")

    if result.artifacts:
        verification_artifacts = [a for a in result.artifacts if a.get("type") == "verification"]
        if verification_artifacts:
            lines += ["## Verification", verification_artifacts[-1].get("content", "")[:4000]]

    if result.final_output:
        lines += ["## Final Output", result.final_output[:4000]]
    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════════════════════════
# 3. BENCHMARK CONNECTOR  (PromptFoo + latency profiling)
#    Composes: eval.py + benchmark.py + optimization/latency.py
# ═══════════════════════════════════════════════════════════════════════════════

async def run_full_bench(engine, llm_fn: LLMFn, status_cb=None) -> str:
    """
    Run combined eval + benchmark suite.

    Combines:
      - PromptFoo-style eval (answer quality, security probes)
      - Latency benchmarks (tier response times)
      - Memory profiling
    """
    parts: list[str] = ["# 🧪 Full Benchmark Suite\n"]

    async def emit(msg: str) -> None:
        if status_cb:
            try:
                await status_cb(json.dumps({
                    "type": "think_step", "icon": "🧪",
                    "label": msg, "detail": "", "ms": 0,
                }))
            except Exception:
                pass

    # ── Part 1: Eval suite ────────────────────────────────────────────────────
    await emit("running eval suite (quality + security)")
    try:
        from .eval import EvalRunner
        runner = EvalRunner(engine, llm_fn)
        eval_result = await runner.run_suite(max_concurrent=1)
        parts.append("## Eval Results")
        parts.append(runner.format_report(eval_result))
    except Exception as exc:
        parts.append(f"## Eval Results\n⚠️ Eval failed: {exc}")

    # ── Part 2: Latency benchmarks ────────────────────────────────────────────
    await emit("running latency benchmarks")
    try:
        from .benchmark import run_tier_benchmarks
        bench_result = await run_tier_benchmarks()
        parts.append("\n## Latency Benchmarks")
        for b in bench_result.results if hasattr(bench_result, 'results') else []:
            status = "✅" if b.passed else "❌"
            parts.append(f"- {status} **{b.name}**: {b.value:.0f}ms (target: {b.target}ms)")
    except Exception as exc:
        parts.append(f"\n## Latency Benchmarks\n⚠️ Benchmark failed: {exc}")

    # ── Part 3: Memory profiling ──────────────────────────────────────────────
    await emit("memory profiling")
    try:
        from .benchmark import get_process_memory_mb
        mem = get_process_memory_mb()
        parts.append(f"\n## Memory Usage\n- Current process: **{mem:.1f} MB**")
    except Exception as exc:
        parts.append(f"\n## Memory Usage\n⚠️ Memory check failed: {exc}")

    return "\n".join(parts)


# ═══════════════════════════════════════════════════════════════════════════════
# 4. MEETING BOT CONNECTOR  (Recall.ai API integration for meetings.py)
#    Extends: pipeline/meetings.py with bot-based capture
# ═══════════════════════════════════════════════════════════════════════════════

RECALL_API_BASE = "https://api.recall.ai/api/v1"


async def recall_create_bot(
    meeting_url: str,
    *,
    bot_name: str = "Jarvis Notes",
    api_key: str = "",
) -> dict:
    """
    Create a Recall.ai meeting bot that joins a meeting URL.

    Returns bot metadata including bot_id for status polling.
    Requires RECALL_API_KEY env var or explicit api_key.
    """
    import os
    key = api_key or os.environ.get("RECALL_API_KEY", "")
    if not key:
        return {"error": "Set RECALL_API_KEY environment variable for meeting bot integration"}

    try:
        import httpx
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{RECALL_API_BASE}/bot",
                headers={"Authorization": f"Token {key}"},
                json={
                    "meeting_url": meeting_url,
                    "bot_name": bot_name,
                    "transcription_options": {"provider": "default"},
                    "real_time_transcription": {
                        "destination_url": "",  # webhook URL if needed
                        "partial_results": False,
                    },
                },
            )
            resp.raise_for_status()
            return resp.json()
    except Exception as exc:
        return {"error": f"Recall.ai bot creation failed: {exc}"}


async def recall_get_transcript(bot_id: str, *, api_key: str = "") -> str:
    """Fetch transcript from a Recall.ai bot after meeting ends."""
    import os
    key = api_key or os.environ.get("RECALL_API_KEY", "")
    if not key:
        return ""
    try:
        import httpx
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                f"{RECALL_API_BASE}/bot/{bot_id}/transcript",
                headers={"Authorization": f"Token {key}"},
            )
            resp.raise_for_status()
            data = resp.json()
            # Recall returns list of segments with speaker + text
            lines = []
            for seg in data if isinstance(data, list) else data.get("results", []):
                speaker = seg.get("speaker", "Unknown")
                text = seg.get("words", seg.get("text", ""))
                if isinstance(text, list):
                    text = " ".join(w.get("text", "") for w in text)
                lines.append(f"[{speaker}] {text}")
            return "\n".join(lines)
    except Exception as exc:
        log.warning("Recall.ai transcript fetch failed: %s", exc)
        return ""


# ═══════════════════════════════════════════════════════════════════════════════
# 5. AGENT MEMORY CONTEXT STORE  (OpenViking-style persistent agent memory)
#    Composes: memory/lightrag.py + agents/memory.py + agents/context.py
# ═══════════════════════════════════════════════════════════════════════════════

class AgentMemoryStore:
    """
    Long-term agent context store.

    Combines:
      - LightRAG knowledge graph (entity-relation memory)
      - ProjectMemory (per-project facts)
      - Context compression (sliding window + importance scoring)

    Reduces token consumption by:
      1. Storing agent state in KG rather than re-sending full history
      2. Compressing long conversations with importance-based pruning
      3. Retrieving only relevant memory for each query
    """

    def __init__(self, llm_fn: Optional[LLMFn] = None) -> None:
        self.llm_fn = llm_fn
        self._kg = None
        self._project_mem = None
        self._context = None

    def _ensure_kg(self):
        if self._kg is None:
            try:
                from memory.lightrag import get_lightrag
                self._kg = get_lightrag()
            except Exception:
                pass

    def _ensure_project_mem(self):
        if self._project_mem is None:
            try:
                from .memory import ProjectMemory
                self._project_mem = ProjectMemory("shared_context")
            except Exception:
                pass

    def _ensure_context(self):
        if self._context is None:
            try:
                from .context import ContextCompressor
                self._context = ContextCompressor(max_tokens=8000)
            except Exception:
                pass

    async def store_agent_state(self, agent_id: str, state: dict) -> None:
        """Store agent state as entities+relations in the knowledge graph."""
        self._ensure_kg()
        if not self._kg:
            return
        text = (
            f"Agent {agent_id} state: "
            + "; ".join(f"{k}={v}" for k, v in state.items() if v)
        )
        self._kg.add_text(text)

    async def retrieve_context(
        self, query: str, agent_id: str = "", max_tokens: int = 2000
    ) -> str:
        """Retrieve relevant context combining KG + project memory."""
        parts: list[str] = []

        # KG context
        self._ensure_kg()
        if self._kg:
            try:
                kg_ctx = self._kg.format_for_prompt(query)
                if kg_ctx:
                    parts.append(kg_ctx[:max_tokens // 2])
            except Exception:
                pass

        # Project memory
        self._ensure_project_mem()
        if self._project_mem:
            try:
                facts = self._project_mem.search(query, limit=5)
                if facts:
                    fact_text = "\n".join(
                        f"- {getattr(f, 'content', '')[:200]}" for f in facts[:5]
                    )
                    parts.append(f"[Project memory]\n{fact_text}")
            except Exception:
                pass

        return "\n\n".join(parts)[:max_tokens]

    def compress_messages(self, messages: list[dict], max_tokens: int = 8000) -> list[dict]:
        """Compress conversation history using sliding window + importance."""
        self._ensure_context()
        if self._context:
            try:
                self._context.max_tokens = max_tokens
                return self._context.compress(messages).messages
            except Exception:
                pass
        # Fallback: keep system + last N messages
        if len(messages) <= 10:
            return messages
        return [messages[0]] + messages[-9:]


# ═══════════════════════════════════════════════════════════════════════════════
# 6. FINETUNE CONNECTOR  (NanoChat-style — wires finetune.py into engine)
# ═══════════════════════════════════════════════════════════════════════════════

async def run_finetune(status_cb=None) -> str:
    """
    Run the full finetune pipeline and return a formatted report.

    Steps:
      1. Collect training data from memory + sessions
      2. Prepare JSONL dataset
      3. Run MLX LoRA training
      4. Register adapter
    """
    parts: list[str] = ["# 🧠 Personal Micro-LLM Training\n"]

    async def emit(msg: str) -> None:
        if status_cb:
            try:
                await status_cb(json.dumps({
                    "type": "think_step", "icon": "🧠",
                    "label": msg, "detail": "", "ms": 0,
                }))
            except Exception:
                pass

    try:
        from .finetune import MLXFineTuner, get_registry_info

        finetuner = MLXFineTuner()
        if not finetuner.mlx_available():
            return (
                "# 🧠 Personal Micro-LLM Training\n\n"
                "⚠️ MLX is not installed. Run: `pip install mlx-lm`\n"
                "Requires Apple Silicon (M1/M2/M3/M4)."
            )

        await emit("preparing training dataset from your memory + conversations")
        train_path, val_path = await finetuner.prepare_dataset()
        n_train = sum(1 for _ in open(train_path, encoding="utf-8"))
        n_val = sum(1 for _ in open(val_path, encoding="utf-8"))
        parts.append(f"**Dataset:** {n_train} train + {n_val} val examples\n")

        def sync_status(msg: str):
            log.info(msg)
        await emit(f"training LoRA adapter ({n_train} examples)")
        adapter = await finetuner.train(status_callback=sync_status)

        if adapter:
            parts.append(f"**Adapter saved:** `{adapter}`\n")
            info = get_registry_info()
            if info.get("latest"):
                parts.append(f"**Base model:** {info['latest'].get('base_model', 'N/A')}")
                parts.append(f"**Trained at:** {info['latest'].get('trained_at', 'N/A')}")
            parts.append(
                "\n✅ Your personal micro-LLM is ready! "
                "It will be used for fast reflex-tier responses."
            )
        else:
            parts.append("⚠️ Training did not produce an adapter. Check logs for details.")

    except Exception as exc:
        parts.append(f"⚠️ Fine-tuning failed: {exc}")

    return "\n".join(parts)


# ═══════════════════════════════════════════════════════════════════════════════
# 7. LIBRARY DISCOVERY CONNECTOR  (for workflow + research integration)
# ═══════════════════════════════════════════════════════════════════════════════

async def discover_libraries(task: str) -> str:
    """Find SOTA libraries for a task. Used by workflow engine and research."""
    try:
        from .library_discovery import discover_for_task
        results = await discover_for_task(task)
        if not results:
            return "No libraries found."
        lines = ["**Recommended Libraries:**"]
        for lib in results[:5]:
            name = lib.name if hasattr(lib, 'name') else str(lib)
            desc = (lib.description if hasattr(lib, 'description') else "")[:100]
            lines.append(f"- **{name}**: {desc}")
        return "\n".join(lines)
    except Exception as exc:
        return f"Library discovery unavailable: {exc}"


# ═══════════════════════════════════════════════════════════════════════════════
# 8. DIAGNOSTICS CONNECTOR  (error analysis for workflow + agent loop)
# ═══════════════════════════════════════════════════════════════════════════════

def diagnose_error(traceback_text: str) -> str:
    """Analyze an error traceback and return diagnosis."""
    try:
        from .diagnostics import diagnose_traceback
        d = diagnose_traceback(traceback_text)
        parts = [f"**Error:** {d.error_type}" if hasattr(d, 'error_type') else "**Diagnosis:**"]
        if hasattr(d, 'root_cause') and d.root_cause:
            parts.append(f"**Root cause:** {d.root_cause}")
        if hasattr(d, 'suggestion') and d.suggestion:
            parts.append(f"**Fix:** {d.suggestion}")
        return "\n".join(parts)
    except Exception:
        return "Diagnostics unavailable."


# ═══════════════════════════════════════════════════════════════════════════════
# Singleton accessors
# ═══════════════════════════════════════════════════════════════════════════════

_prediction_engine: Optional[PredictionEngine] = None
_workflow_engine: Optional[WorkflowEngine] = None
_memory_store: Optional[AgentMemoryStore] = None


def get_prediction_engine(llm_fn: LLMFn) -> PredictionEngine:
    global _prediction_engine
    if _prediction_engine is None:
        _prediction_engine = PredictionEngine(llm_fn)
    return _prediction_engine


def get_workflow_engine(llm_fn: LLMFn) -> WorkflowEngine:
    global _workflow_engine
    if _workflow_engine is None:
        _workflow_engine = WorkflowEngine(llm_fn)
    return _workflow_engine


def get_memory_store(llm_fn: Optional[LLMFn] = None) -> AgentMemoryStore:
    global _memory_store
    if _memory_store is None:
        _memory_store = AgentMemoryStore(llm_fn)
    return _memory_store
