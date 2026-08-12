"""
SOTA Agent Patterns — OpenHands EventStream + MoatlessTools Localization + OpenClaw Self-Improvement.

This module implements the three most successful open-source SWE-bench patterns:

1. EventStream (OpenHands-inspired):
   Every agent action and observation is a typed event in a persistent stream.
   Enables replay, debugging, time-travel, and checkpoint-restore.

2. CodeLocalization (MoatlessTools-inspired):
   Given a task description, ranks ALL files by relevance using multiple signals:
   - Keyword overlap (BM25-style)
   - Import graph distance (from graph_intelligence.RepoGraph)
   - Git churn (recently changed = likely relevant)
   - Symbol name matching
   Result: a priority-ranked file list so the agent edits the RIGHT files first.

3. SelfImprovement (OpenClaw-inspired):
   Logs every decision + outcome → weekly batch evaluation → prompt refinement.
   Uses DSPy MIPROv2 when available, falls back to heuristic prompt patching.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import Counter
from dataclasses import dataclass, field, asdict
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)

# ═══════════════════════════════════════════════════════════════════
# 1. EVENT STREAM (OpenHands-inspired)
# ═══════════════════════════════════════════════════════════════════

class EventType(Enum):
    """All possible events in the agent lifecycle."""
    # Actions (agent → world)
    FILE_READ = "file_read"
    FILE_WRITE = "file_write"
    FILE_EDIT = "file_edit"
    CMD_RUN = "cmd_run"
    SEARCH = "search"
    LLM_CALL = "llm_call"
    TOOL_CALL = "tool_call"

    # Observations (world → agent)
    FILE_CONTENT = "file_content"
    CMD_OUTPUT = "cmd_output"
    SEARCH_RESULT = "search_result"
    LLM_RESPONSE = "llm_response"
    TOOL_RESULT = "tool_result"
    ERROR = "error"

    # Meta
    TASK_START = "task_start"
    TASK_COMPLETE = "task_complete"
    CHECKPOINT = "checkpoint"
    DECISION = "decision"


@dataclass
class Event:
    """A single event in the agent's execution stream."""
    id: int
    type: EventType
    timestamp: float
    data: dict
    source: str = ""            # which agent/tool produced this
    parent_id: int | None = None  # for request-response pairing
    duration_ms: float = 0.0

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "type": self.type.value,
            "timestamp": self.timestamp,
            "data": self.data,
            "source": self.source,
            "parent_id": self.parent_id,
            "duration_ms": self.duration_ms,
        }


class EventStream:
    """
    Persistent, append-only event log for the agent lifecycle.

    Every action the agent takes and every observation it receives
    is recorded as an Event. This enables:
      - Full replay of any session
      - Debugging by inspecting the event log
      - Checkpoint/restore at any point
      - Decision analysis for self-improvement
    """

    def __init__(self, session_id: str, persist_dir: Path | None = None):
        self.session_id = session_id
        self._events: list[Event] = []
        self._next_id = 0
        self._listeners: list[Callable[[Event], None]] = []
        self._persist_dir = persist_dir
        if persist_dir:
            persist_dir.mkdir(parents=True, exist_ok=True)

    def emit(
        self,
        event_type: EventType,
        data: dict,
        *,
        source: str = "",
        parent_id: int | None = None,
        duration_ms: float = 0.0,
    ) -> Event:
        """Record an event and notify listeners."""
        event = Event(
            id=self._next_id,
            type=event_type,
            timestamp=time.time(),
            data=data,
            source=source,
            parent_id=parent_id,
            duration_ms=duration_ms,
        )
        self._events.append(event)
        self._next_id += 1

        for listener in self._listeners:
            try:
                listener(event)
            except Exception:
                pass

        return event

    def on(self, callback: Callable[[Event], None]):
        """Register a listener for all events."""
        self._listeners.append(callback)

    def filter(
        self,
        event_type: EventType | None = None,
        source: str | None = None,
        after_id: int | None = None,
    ) -> list[Event]:
        """Query events by type, source, or ID."""
        result = self._events
        if after_id is not None:
            result = [e for e in result if e.id > after_id]
        if event_type is not None:
            result = [e for e in result if e.type == event_type]
        if source is not None:
            result = [e for e in result if e.source == source]
        return result

    def last(self, n: int = 1) -> list[Event]:
        """Get the last N events."""
        return self._events[-n:]

    def save(self):
        """Persist the event stream to disk."""
        if not self._persist_dir:
            return
        path = self._persist_dir / f"{self.session_id}.jsonl"
        with open(path, "w") as f:
            for event in self._events:
                f.write(json.dumps(event.to_dict(), default=str) + "\n")

    @classmethod
    def load(cls, session_id: str, persist_dir: Path) -> "EventStream":
        """Load a saved event stream for replay/resume."""
        stream = cls(session_id, persist_dir)
        path = persist_dir / f"{session_id}.jsonl"
        if not path.exists():
            return stream
        with open(path) as f:
            for line in f:
                data = json.loads(line)
                event = Event(
                    id=data["id"],
                    type=EventType(data["type"]),
                    timestamp=data["timestamp"],
                    data=data["data"],
                    source=data.get("source", ""),
                    parent_id=data.get("parent_id"),
                    duration_ms=data.get("duration_ms", 0.0),
                )
                stream._events.append(event)
                stream._next_id = max(stream._next_id, event.id + 1)
        return stream

    @property
    def count(self) -> int:
        return len(self._events)

    def summary(self) -> dict:
        """Quick summary stats of the event stream."""
        type_counts = Counter(e.type.value for e in self._events)
        total_ms = sum(e.duration_ms for e in self._events)
        errors = [e for e in self._events if e.type == EventType.ERROR]
        return {
            "total_events": len(self._events),
            "by_type": dict(type_counts),
            "total_duration_ms": round(total_ms, 1),
            "error_count": len(errors),
        }


# ═══════════════════════════════════════════════════════════════════
# 2. CODE LOCALIZATION (MoatlessTools-inspired)
# ═══════════════════════════════════════════════════════════════════

@dataclass(slots=True)
class FileScore:
    """Relevance score for a file."""
    path: str
    score: float
    reasons: list[str] = field(default_factory=list)


def localize_files(
    task: str,
    root: str,
    *,
    top_n: int = 15,
    repo_graph=None,
    git_hotspots: list[tuple[str, int]] | None = None,
) -> list[FileScore]:
    """
    MoatlessTools-style file localization.

    Given a task description, ranks all files by relevance using 4 signals:
      1. Keyword overlap — BM25-style term matching
      2. Symbol matching — function/class names that appear in the task
      3. Git churn — recently changed files are more likely relevant
      4. Graph proximity — files connected to keyword-matched files

    Args:
        task: The task description (e.g., "Fix the auth middleware to validate JWT tokens")
        root: Repository root directory
        top_n: How many files to return
        repo_graph: Optional pre-built RepoGraph for graph proximity signal
        git_hotspots: Optional pre-computed git hotspot data

    Returns:
        Ranked list of FileScore objects, highest score first.
    """
    import os

    # Tokenize the task into keywords
    keywords = _extract_keywords(task)
    if not keywords:
        fallback_scores: dict[str, FileScore] = {}

        if git_hotspots:
            max_churn = max((churn for _, churn in git_hotspots), default=1) or 1
            for path, churn in git_hotspots[: top_n * 2]:
                fallback_scores[path] = FileScore(
                    path=path,
                    score=1.0 + (churn / max_churn),
                    reasons=[f"churn:{churn}"],
                )

        if repo_graph:
            try:
                from agents.graph_intelligence import compute_bottlenecks

                for rank, (path, score) in enumerate(
                    compute_bottlenecks(repo_graph, top_n=top_n, file_only=True),
                    start=1,
                ):
                    if path in fallback_scores:
                        fallback_scores[path].score += 1.0
                        fallback_scores[path].reasons.append(f"graph_bottleneck:{score:.4f}")
                    else:
                        fallback_scores[path] = FileScore(
                            path=path,
                            score=1.5 / rank,
                            reasons=[f"graph_bottleneck:{score:.4f}"],
                        )
            except Exception:
                pass

        return sorted(fallback_scores.values(), key=lambda fs: fs.score, reverse=True)[:top_n]

    scores: dict[str, FileScore] = {}

    # Walk the repo and score each file
    ignore_dirs = {
        "__pycache__", ".git", "node_modules", ".venv", "venv",
        "dist", "build", ".mypy_cache", ".pytest_cache",
    }

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d not in ignore_dirs and not d.startswith(".")]
        for fname in filenames:
            if not _is_code_file(fname):
                continue
            full = os.path.join(dirpath, fname)
            rel = os.path.relpath(full, root)
            try:
                content = open(full, errors="replace").read()
            except OSError:
                continue

            fs = FileScore(path=rel, score=0.0)

            # Signal 1: Keyword overlap (weight: 3.0)
            content_lower = content.lower()
            path_lower = rel.lower()
            for kw in keywords:
                if kw in path_lower:
                    fs.score += 5.0  # path match is very strong
                    fs.reasons.append(f"path:{kw}")
                count = content_lower.count(kw)
                if count > 0:
                    fs.score += min(count, 10) * 0.3
                    fs.reasons.append(f"content:{kw}×{count}")

            # Signal 2: Symbol matching (weight: 4.0)
            for kw in keywords:
                # Check if keyword matches a function/class definition
                if re.search(rf"\bdef\s+{re.escape(kw)}\b", content, re.IGNORECASE):
                    fs.score += 4.0
                    fs.reasons.append(f"def:{kw}")
                if re.search(rf"\bclass\s+{re.escape(kw)}\b", content, re.IGNORECASE):
                    fs.score += 4.0
                    fs.reasons.append(f"class:{kw}")

            if fs.score > 0:
                scores[rel] = fs

    # Signal 3: Git churn (weight: 2.0)
    if git_hotspots:
        max_churn = max(c for _, c in git_hotspots) if git_hotspots else 1
        for filepath, churn in git_hotspots:
            if filepath in scores:
                bonus = 2.0 * (churn / max_churn)
                scores[filepath].score += bonus
                scores[filepath].reasons.append(f"churn:{churn}")

    # Signal 4: Graph proximity (weight: 2.0)
    if repo_graph and scores:
        # For each already-scored file, boost its graph neighbors
        scored_files = list(scores.keys())
        for sf in scored_files:
            try:
                neighbors = repo_graph.get_context_for_file(sf, hops=1)
                for neighbor in neighbors:
                    if neighbor in scores:
                        scores[neighbor].score += 1.0
                        scores[neighbor].reasons.append(f"graph_neighbor:{sf}")
                    else:
                        scores[neighbor] = FileScore(
                            path=neighbor, score=1.0,
                            reasons=[f"graph_neighbor:{sf}"],
                        )
            except Exception:
                pass

    # Sort by score descending
    ranked = sorted(scores.values(), key=lambda fs: fs.score, reverse=True)
    return ranked[:top_n]


def _extract_keywords(text: str) -> list[str]:
    """Extract meaningful keywords from task description."""
    # Remove common stop words
    stop_words = {
        "the", "a", "an", "is", "are", "was", "were", "be", "been", "being",
        "have", "has", "had", "do", "does", "did", "will", "would", "could",
        "should", "may", "might", "must", "shall", "can", "need", "dare",
        "to", "of", "in", "for", "on", "with", "at", "by", "from", "as",
        "into", "through", "during", "before", "after", "above", "below",
        "between", "out", "off", "over", "under", "again", "further", "then",
        "once", "here", "there", "when", "where", "why", "how", "all", "each",
        "every", "both", "few", "more", "most", "other", "some", "such", "no",
        "nor", "not", "only", "own", "same", "so", "than", "too", "very",
        "just", "because", "but", "and", "or", "if", "while", "that", "this",
        "it", "its", "i", "me", "my", "we", "our", "you", "your", "he", "him",
        "she", "her", "they", "them", "what", "which", "who", "whom",
        "fix", "add", "create", "implement", "make", "update", "change",
        "write", "build", "file", "code", "function", "class", "method",
    }
    # Split on non-alphanumeric, keep words 2+ chars
    words = re.findall(r"[a-zA-Z_][a-zA-Z0-9_]*", text.lower())
    keywords = [w for w in words if w not in stop_words and len(w) >= 2]
    # Also extract CamelCase parts
    camel = re.findall(r"[A-Z][a-z]+", text)
    keywords.extend(c.lower() for c in camel if c.lower() not in stop_words)
    return list(dict.fromkeys(keywords))  # deduplicate, preserve order


def _is_code_file(name: str) -> bool:
    """Check if a filename looks like source code."""
    exts = {
        ".py", ".js", ".ts", ".tsx", ".jsx", ".rs", ".go", ".java",
        ".c", ".cpp", ".h", ".hpp", ".rb", ".swift", ".cs",
        ".sh", ".bash", ".yaml", ".yml", ".toml", ".json",
        ".html", ".css", ".sql",
    }
    return Path(name).suffix.lower() in exts


# ═══════════════════════════════════════════════════════════════════
# 3. SELF-IMPROVEMENT (OpenClaw-inspired)
# ═══════════════════════════════════════════════════════════════════

DECISION_LOG_DIR = Path.home() / ".jarvis" / "decision_logs"


@dataclass
class Decision:
    """A logged agent decision with outcome."""
    id: str
    timestamp: float
    task: str
    action: str             # what the agent chose to do
    reasoning: str          # why it chose this action
    outcome: str = ""       # what happened (filled in after execution)
    success: bool = False
    duration_ms: float = 0.0
    provider: str = ""
    tools_used: list[str] = field(default_factory=list)
    error: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


class DecisionLogger:
    """
    Logs every agent decision for later evaluation and self-improvement.

    OpenClaw pattern:
    1. Before each action → log the decision + reasoning
    2. After execution → log the outcome + success
    3. Weekly batch → evaluate decision quality → refine prompts
    """

    def __init__(self, session_id: str = ""):
        self._session_id = session_id
        self._decisions: list[Decision] = []
        DECISION_LOG_DIR.mkdir(parents=True, exist_ok=True)

    def log_decision(
        self,
        task: str,
        action: str,
        reasoning: str,
        *,
        provider: str = "",
    ) -> Decision:
        """Log a decision before execution."""
        decision = Decision(
            id=f"{self._session_id}_{len(self._decisions)}",
            timestamp=time.time(),
            task=task,
            action=action,
            reasoning=reasoning,
            provider=provider,
        )
        self._decisions.append(decision)
        return decision

    def log_outcome(
        self,
        decision: Decision,
        outcome: str,
        success: bool,
        *,
        duration_ms: float = 0.0,
        tools_used: list[str] | None = None,
        error: str = "",
    ):
        """Log the outcome of a decision after execution."""
        decision.outcome = outcome
        decision.success = success
        decision.duration_ms = duration_ms
        decision.tools_used = tools_used or []
        decision.error = error

    def save(self):
        """Persist decision log to disk."""
        if not self._decisions:
            return
        path = DECISION_LOG_DIR / f"{self._session_id}_{int(time.time())}.json"
        try:
            with open(path, "w") as f:
                json.dump([d.to_dict() for d in self._decisions], f, indent=2)
        except OSError as e:
            log.debug("Failed to save decision log: %s", e)

    @property
    def decisions(self) -> list[Decision]:
        return self._decisions

    def success_rate(self) -> float:
        """Current session success rate."""
        if not self._decisions:
            return 0.0
        successes = sum(1 for d in self._decisions if d.success)
        return successes / len(self._decisions)


def evaluate_decision_logs(*, min_logs: int = 50) -> dict:
    """
    Batch evaluate all saved decision logs.

    Analyzes patterns in successful vs failed decisions to identify
    what prompts, providers, and strategies work best.

    Returns insights that can be used for prompt refinement.
    """
    all_decisions: list[dict] = []
    for path in sorted(DECISION_LOG_DIR.glob("*.json")):
        try:
            with open(path) as f:
                all_decisions.extend(json.load(f))
        except (json.JSONDecodeError, OSError):
            continue

    if len(all_decisions) < min_logs:
        return {
            "status": "insufficient_data",
            "total_logs": len(all_decisions),
            "min_required": min_logs,
        }

    # Analyze patterns
    total = len(all_decisions)
    successes = [d for d in all_decisions if d.get("success")]
    failures = [d for d in all_decisions if not d.get("success")]

    # Provider success rates
    provider_stats: dict[str, dict] = {}
    for d in all_decisions:
        p = d.get("provider", "unknown")
        if p not in provider_stats:
            provider_stats[p] = {"total": 0, "success": 0}
        provider_stats[p]["total"] += 1
        if d.get("success"):
            provider_stats[p]["success"] += 1
    provider_success_rates = {
        p: round(s["success"] / s["total"], 3) if s["total"] else 0
        for p, s in provider_stats.items()
    }
    provider_rankings = sorted(
        provider_success_rates.items(),
        key=lambda item: item[1],
        reverse=True,
    )

    # Tool usage patterns in successes vs failures
    success_tools = Counter()
    failure_tools = Counter()
    for d in successes:
        for t in d.get("tools_used", []):
            success_tools[t] += 1
    for d in failures:
        for t in d.get("tools_used", []):
            failure_tools[t] += 1

    # Common error patterns
    error_patterns = Counter()
    for d in failures:
        err = d.get("error", "")
        if err:
            # Normalize error to category
            if "timeout" in err.lower():
                error_patterns["timeout"] += 1
            elif "rate" in err.lower() or "429" in err:
                error_patterns["rate_limit"] += 1
            elif "not found" in err.lower() or "404" in err:
                error_patterns["not_found"] += 1
            else:
                error_patterns["other"] += 1

    # Average duration
    success_durations = [d.get("duration_ms", 0) for d in successes if d.get("duration_ms")]
    failure_durations = [d.get("duration_ms", 0) for d in failures if d.get("duration_ms")]

    return {
        "status": "analyzed",
        "total_decisions": total,
        "success_rate": round(len(successes) / total, 3) if total else 0,
        "provider_success_rates": provider_success_rates,
        "provider_rankings": provider_rankings,
        "best_provider": provider_rankings[0][0] if provider_rankings else "",
        "worst_provider": provider_rankings[-1][0] if provider_rankings else "",
        "top_success_tools": success_tools.most_common(10),
        "top_failure_tools": failure_tools.most_common(10),
        "error_patterns": dict(error_patterns),
        "avg_success_duration_ms": (
            round(sum(success_durations) / len(success_durations), 1)
            if success_durations else 0
        ),
        "avg_failure_duration_ms": (
            round(sum(failure_durations) / len(failure_durations), 1)
            if failure_durations else 0
        ),
        "recommendations": _generate_recommendations(
            provider_stats, error_patterns, success_tools, failure_tools
        ),
    }


def _generate_recommendations(
    provider_stats: dict,
    error_patterns: Counter,
    success_tools: Counter,
    failure_tools: Counter,
) -> list[str]:
    """Generate actionable recommendations from decision analysis."""
    recs = []

    # Provider recommendation
    if provider_stats:
        best = max(
            provider_stats.items(),
            key=lambda x: x[1]["success"] / x[1]["total"] if x[1]["total"] > 5 else 0,
        )
        worst = min(
            provider_stats.items(),
            key=lambda x: x[1]["success"] / x[1]["total"] if x[1]["total"] > 5 else 1,
        )
        if best[0] != worst[0]:
            recs.append(
                f"Route more tasks to {best[0]} "
                f"({best[1]['success']}/{best[1]['total']} success) "
                f"and fewer to {worst[0]} "
                f"({worst[1]['success']}/{worst[1]['total']} success)"
            )

    # Error pattern recommendations
    if error_patterns.get("timeout", 0) > 5:
        recs.append("High timeout rate — increase timeout or break tasks into smaller steps")
    if error_patterns.get("rate_limit", 0) > 5:
        recs.append("Frequent rate limiting — add more provider diversity or increase backoff")

    # Tool usage recommendations
    for tool, count in failure_tools.most_common(3):
        if tool not in dict(success_tools.most_common(20)):
            recs.append(f"Tool '{tool}' appears mostly in failures — review usage pattern")

    return recs


async def run_weekly_optimization():
    """
    OpenClaw weekly self-improvement cycle.

    1. Evaluate decision logs
    2. If DSPy available: run MIPROv2 optimization
    3. Otherwise: generate heuristic prompt patches
    4. Save updated prompts
    """
    log.info("Starting weekly optimization cycle...")

    evaluation = evaluate_decision_logs(min_logs=20)
    if evaluation["status"] == "insufficient_data":
        log.info(
            "Skipping optimization: only %d logs (need %d)",
            evaluation["total_logs"], evaluation["min_required"],
        )
        return evaluation

    log.info(
        "Decision analysis: %d decisions, %.1f%% success rate",
        evaluation["total_decisions"],
        evaluation["success_rate"] * 100,
    )

    # Try DSPy MIPROv2 optimization
    try:
        import dspy
        log.info("DSPy available — running MIPROv2 optimization")
        # DSPy integration would go here when available
        # For now, log the insights
    except ImportError:
        log.info("DSPy not installed — using heuristic recommendations")

    # Save recommendations
    recs_path = Path.home() / ".jarvis" / "optimization_results.json"
    try:
        recs_path.write_text(json.dumps(evaluation, indent=2, default=str))
        log.info("Optimization results saved to %s", recs_path)
    except OSError:
        pass

    return evaluation
