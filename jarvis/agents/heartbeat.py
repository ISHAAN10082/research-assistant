"""
Heartbeat — background service for self-improvement and maintenance.

OpenClaw-inspired:
  - Nightly research sweep on watchlist topics
  - DSPy prompt optimization (weekly)
  - Memory cleanup (decay old EDUs)
  - Health monitoring (memory, disk, provider quotas)
"""
import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)

OPTIMIZATION_STATE_PATH = Path.home() / ".jarvis" / "optimization_state.json"
_DIAGNOSTIC_MIN_LOGS = 10
_FULL_OPTIMIZATION_MIN_LOGS = 20


@dataclass(slots=True)
class HealthStatus:
    """System health snapshot."""
    timestamp: float
    memory_mb: float
    disk_free_gb: float
    providers_healthy: dict[str, bool] = field(default_factory=dict)
    errors_last_hour: int = 0
    ok: bool = True


def check_health() -> HealthStatus:
    """Quick health check — runs in <10ms."""
    import shutil

    # Memory
    mem_mb = 0
    try:
        import resource
        usage = resource.getrusage(resource.RUSAGE_SELF)
        mem_mb = usage.ru_maxrss / (1024 * 1024)
    except Exception:
        pass

    # Disk
    disk = shutil.disk_usage(Path.home())
    disk_free_gb = disk.free / (1024**3)

    return HealthStatus(
        timestamp=time.time(),
        memory_mb=mem_mb,
        disk_free_gb=disk_free_gb,
        ok=mem_mb < 10_000 and disk_free_gb > 1,
    )


def _current_week_stamp(now: datetime | None = None) -> str:
    """Return a stable week key so background jobs run at most once per week."""
    current = now or datetime.now()
    iso = current.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _load_optimization_state() -> dict:
    """Load the lightweight local throttle/state file for prompt optimization."""
    try:
        if OPTIMIZATION_STATE_PATH.exists():
            return json.loads(OPTIMIZATION_STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        log.debug("Optimization state unavailable: %s", e)
    return {}


def _save_optimization_state(state: dict) -> None:
    """Persist the optimization throttle/state file."""
    try:
        OPTIMIZATION_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        OPTIMIZATION_STATE_PATH.write_text(
            json.dumps(state, indent=2, default=str),
            encoding="utf-8",
        )
    except OSError as e:
        log.debug("Failed to save optimization state: %s", e)


def _count_decision_logs() -> int:
    """Count saved decision logs without loading them all into memory."""
    log_dir = Path.home() / ".jarvis" / "decision_logs"
    if not log_dir.exists():
        return 0
    try:
        return sum(1 for _ in log_dir.glob("*.json"))
    except OSError as e:
        log.debug("Decision log count unavailable: %s", e)
        return 0


async def nightly_research_sweep(watchlist: list[str]) -> dict:
    """
    Run research on watchlist topics. Saves new findings to KB.
    Called by the nightly pipeline (2 AM).
    """
    if not watchlist or not isinstance(watchlist, list):
        return {"error": "watchlist must be a non-empty list of strings"}

    from agents.research_pipeline import research, ResearchTier

    results = {}
    for topic in watchlist[:10]:  # Cap at 10 to stay within rate limits
        try:
            report = await research(topic, ResearchTier.STANDARD, intent="science")
            results[topic] = {
                "findings": len(report.findings),
                "verified": len([f for f in report.findings if f.verified]),
                "summary": report.summary[:200],
            }
            # Rate limit: 2s between topics
            await asyncio.sleep(2)
        except Exception as e:
            results[topic] = {"error": str(e)}

    return results


async def cleanup_memory():
    """
    Decay old episodic memories and clean up stale data.
    EDU temporal decay: older = less relevant.
    """
    try:
        from memory.episodic import apply_temporal_decay

        await asyncio.to_thread(apply_temporal_decay)
        log.info("Memory cleanup: temporal decay applied")
    except (ImportError, Exception) as e:
        log.debug("Memory cleanup skipped: %s", e)


async def optimize_prompts() -> dict:
    """
    OpenClaw-style weekly prompt optimization.

    Behavior:
      - Runs a lightweight diagnostic pass once enough decisions exist.
      - Runs the full optimization path once the log corpus is large enough.
      - Throttles itself to at most once per week for each mode.
    """
    now = datetime.now()
    week_stamp = _current_week_stamp(now)
    state = _load_optimization_state()
    total_logs = _count_decision_logs()

    if (
        state.get("last_check_week") == week_stamp
        and state.get("last_check_logs") == total_logs
        and state.get("last_check_status") == "insufficient_data"
    ):
        result = {
            "status": "skipped",
            "mode": "diagnostic",
            "week": week_stamp,
            "total_logs": total_logs,
            "message": "Insufficient-data check already ran for this log set.",
        }
        log.info("Prompt optimization skipped: still waiting on more data")
        return result

    if total_logs == 0:
        result = {
            "status": "insufficient_data",
            "mode": "none",
            "week": week_stamp,
            "total_logs": 0,
            "message": "No decision logs found yet.",
        }
        log.info("Prompt optimization skipped: no decision logs yet")
        state.update(
            {
                "last_check_week": week_stamp,
                "last_check_logs": total_logs,
                "last_check_status": result["status"],
                "last_check_at": now.isoformat(),
            }
        )
        _save_optimization_state(state)
        return result

    if total_logs >= _FULL_OPTIMIZATION_MIN_LOGS:
        if (
            state.get("last_run_mode") == "optimized"
            and state.get("last_run_week") == week_stamp
            and state.get("last_run_logs") == total_logs
        ):
            result = {
                "status": "skipped",
                "mode": "optimized",
                "week": week_stamp,
                "total_logs": total_logs,
                "message": "Full optimization already ran for this log set.",
            }
            log.info("Prompt optimization skipped: already ran this week")
            return result

        from agents.sota_patterns import run_weekly_optimization

        evaluation = await run_weekly_optimization()
        state.update(
            {
                "last_run_mode": "optimized",
                "last_run_week": week_stamp,
                "last_run_logs": total_logs,
                "last_run_at": now.isoformat(),
                "last_run_status": evaluation.get("status", "unknown"),
                "last_run_success_rate": evaluation.get("success_rate", 0),
            }
        )
        _save_optimization_state(state)
        log.info(
            "Prompt optimization complete: %d decisions, %s",
            evaluation.get("total_decisions", total_logs),
            evaluation.get("status", "unknown"),
        )
        return {
            "status": "optimized",
            "mode": "full",
            "week": week_stamp,
            "total_logs": total_logs,
            "evaluation": evaluation,
        }

    if total_logs < _DIAGNOSTIC_MIN_LOGS:
        result = {
            "status": "insufficient_data",
            "mode": "diagnostic",
            "week": week_stamp,
            "total_logs": total_logs,
            "message": f"Need at least {_DIAGNOSTIC_MIN_LOGS} decision logs for diagnostics.",
        }
        log.info(
            "Prompt optimization deferred: %d logs (%d minimum for diagnostics)",
            total_logs,
            _DIAGNOSTIC_MIN_LOGS,
        )
        state.update(
            {
                "last_check_week": week_stamp,
                "last_check_logs": total_logs,
                "last_check_status": result["status"],
                "last_check_at": now.isoformat(),
            }
        )
        _save_optimization_state(state)
        return result

    if (
        state.get("last_run_mode") == "diagnostic"
        and state.get("last_run_week") == week_stamp
        and state.get("last_run_logs") == total_logs
    ):
        result = {
            "status": "skipped",
            "mode": "diagnostic",
            "week": week_stamp,
            "total_logs": total_logs,
            "message": "Diagnostic evaluation already ran for this log set.",
        }
        log.info("Prompt diagnostics skipped: already ran this week")
        return result

    from agents.sota_patterns import evaluate_decision_logs

    evaluation = evaluate_decision_logs(min_logs=_DIAGNOSTIC_MIN_LOGS)
    state.update(
        {
            "last_run_mode": "diagnostic",
            "last_run_week": week_stamp,
            "last_run_logs": total_logs,
            "last_run_at": now.isoformat(),
            "last_run_status": evaluation.get("status", "unknown"),
            "last_run_success_rate": evaluation.get("success_rate", 0),
        }
    )
    _save_optimization_state(state)
    log.info(
        "Prompt diagnostics complete: %d decisions, %s",
        evaluation.get("total_decisions", total_logs),
        evaluation.get("status", "unknown"),
    )
    return {
        "status": "diagnostic",
        "mode": "diagnostic",
        "week": week_stamp,
        "total_logs": total_logs,
        "evaluation": evaluation,
    }


async def run_heartbeat():
    """
    Run the full heartbeat cycle.
    Called periodically (every 6 hours) or on-demand.
    """
    log.info("Heartbeat starting...")

    # Health check
    health = check_health()
    if not health.ok:
        log.warning("Health check FAILED: memory=%.0fMB, disk=%.1fGB",
                     health.memory_mb, health.disk_free_gb)

    # Memory cleanup
    await cleanup_memory()

    # Weekly self-improvement: cheap local diagnostics most weeks, full optimization when ready.
    try:
        optimization = await optimize_prompts()
        log.info(
            "Prompt optimization cycle: %s (%s, %d logs)",
            optimization.get("status", "unknown"),
            optimization.get("mode", "unknown"),
            optimization.get("total_logs", 0),
        )
    except Exception as e:
        log.debug("Prompt optimization skipped: %s", e)

    log.info("Heartbeat complete: memory=%.0fMB, disk=%.1fGB",
             health.memory_mb, health.disk_free_gb)

    return health
