"""
Source Quality Matrix — learned Q[source_id][domain] scores.

Tracks which sources reliably answer queries in each domain.
Updated after every DEEP_RESEARCH query via EMA(alpha=0.1).
Signal: was this source's content cited in the final answer?

Persisted to ~/.jarvis/source_quality.json — survives restarts.
After ~50 queries per domain, the matrix learns your source portfolio.
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from threading import Lock

log = logging.getLogger(__name__)

_QUALITY_FILE: Path | None = None
_matrix: dict[str, dict[str, float]] = {}   # {source_id: {domain: score}}
_lock = Lock()
_EMA_ALPHA = 0.10     # learning rate — higher = faster adaptation
_DEFAULT_SCORE = 0.50  # prior: assume 50% quality for unknown sources


def _get_path() -> Path:
    global _QUALITY_FILE
    if _QUALITY_FILE is None:
        try:
            from config import SOURCE_QUALITY_PATH
            _QUALITY_FILE = Path(SOURCE_QUALITY_PATH)
        except Exception:
            _QUALITY_FILE = Path.home() / ".jarvis" / "source_quality.json"
    return _QUALITY_FILE


def load() -> None:
    """Load quality matrix from disk. Called once at startup."""
    path = _get_path()
    global _matrix
    if path.exists():
        try:
            with path.open() as f:
                _matrix = json.load(f)
            log.info("Source quality matrix loaded: %d sources", len(_matrix))
        except Exception as e:
            log.warning("Could not load source quality matrix: %s", e)
            _matrix = {}


def save() -> None:
    """Persist quality matrix to disk."""
    path = _get_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with _lock:
            with path.open("w") as f:
                json.dump(_matrix, f, indent=2)
    except Exception as e:
        log.warning("Could not save source quality matrix: %s", e)


def get_score(source_id: str, domain: str) -> float:
    """Return learned quality score for (source, domain). Default 0.5."""
    with _lock:
        return _matrix.get(source_id, {}).get(domain, _DEFAULT_SCORE)


def update(source_id: str, domain: str, signal: float) -> None:
    """
    Update quality score via EMA.
    signal: 1.0 = source produced cited content, 0.0 = source was useless.
    """
    with _lock:
        if source_id not in _matrix:
            _matrix[source_id] = {}
        prev = _matrix[source_id].get(domain, _DEFAULT_SCORE)
        _matrix[source_id][domain] = (1 - _EMA_ALPHA) * prev + _EMA_ALPHA * signal


def update_from_query(
    sources_used: list[str],
    sources_cited: list[str],
    domain: str,
) -> None:
    """
    After a query: update all sources that were queried.
    sources_used: all source IDs that returned results
    sources_cited: source IDs whose content appeared in final answer
    domain: detected domain for this query
    """
    cited_set = set(sources_cited)
    for src in sources_used:
        signal = 1.0 if src in cited_set else 0.0
        update(src, domain, signal)
    # Persist after each query (cheap: small JSON file)
    save()


def top_sources(domain: str, n: int = 8) -> list[str]:
    """Return top-n source IDs for a domain, sorted by learned quality score."""
    with _lock:
        scored = [
            (src, scores.get(domain, _DEFAULT_SCORE))
            for src, scores in _matrix.items()
        ]
    scored.sort(key=lambda x: x[1], reverse=True)
    return [src for src, _ in scored[:n]]


def report(domain: str | None = None) -> dict:
    """Return quality scores, optionally filtered by domain."""
    with _lock:
        if domain:
            return {
                src: scores.get(domain, _DEFAULT_SCORE)
                for src, scores in _matrix.items()
                if domain in scores
            }
        return {src: dict(scores) for src, scores in _matrix.items()}


# Load on import
load()
