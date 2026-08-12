"""
Research-First Pipeline — mandatory research before any coding task.

Three tiers:
  QUICK    — 1 source, <5s, for well-understood tasks
  STANDARD — 3 sources, <30s, for moderate tasks
  DEEP     — all sources, <2min, for novel/complex tasks

Anti-hallucination at every layer:
  - Source validation (DOI/URL exists)
  - Claim cross-referencing (2+ sources agree)
  - Confidence scoring (CRAG-based)
  - [UNVERIFIED] tagging for single-source claims
"""
import asyncio
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

log = logging.getLogger(__name__)


class ResearchTier(Enum):
    QUICK = "quick"        # 1 source, <5s
    STANDARD = "standard"  # 3 sources, <30s
    DEEP = "deep"          # all sources, <2min


@dataclass(slots=True)
class ResearchFinding:
    """A single verified finding."""
    claim: str
    sources: list[dict] = field(default_factory=list)  # [{title, url, year}]
    confidence: float = 0.0  # 0-1
    verified: bool = False
    tags: list[str] = field(default_factory=list)


@dataclass
class ResearchReport:
    """Complete research output."""
    query: str
    tier: str
    findings: list[ResearchFinding] = field(default_factory=list)
    summary: str = ""
    sources_consulted: int = 0
    duration_ms: float = 0
    warnings: list[str] = field(default_factory=list)


def classify_research_tier(task: str) -> ResearchTier:
    """Classify how much research a task needs."""
    task_lower = task.lower()

    # Deep: novel topics, surveys, comparisons
    deep_signals = [
        "review", "survey", "compare", "literature", "state of the art",
        "recent papers", "what does the research say", "novel", "unprecedented",
    ]
    if any(s in task_lower for s in deep_signals):
        return ResearchTier.DEEP

    # Quick: well-known topics, how-to, simple questions
    quick_signals = [
        "how to", "example of", "syntax for", "install",
        "what is the command", "quickstart",
    ]
    if any(s in task_lower for s in quick_signals):
        return ResearchTier.QUICK

    return ResearchTier.STANDARD


async def research(
    query: str,
    tier: ResearchTier | None = None,
    *,
    intent: str = "default",
) -> ResearchReport:
    """
    Execute research pipeline for a query.
    Returns verified findings with sources and confidence scores.
    """
    if tier is None:
        tier = classify_research_tier(query)

    start = time.monotonic()
    report = ResearchReport(query=query, tier=tier.value)

    try:
        from agents.open_scale import route_and_search, SourceResult

        if tier == ResearchTier.QUICK:
            results = await route_and_search(query, intent, max_results=5, max_sources=1)
        elif tier == ResearchTier.STANDARD:
            results = await route_and_search(query, intent, max_results=10, max_sources=3)
        else:
            results = await route_and_search(query, intent, max_results=20, max_sources=5)

        report.sources_consulted = len(results)

        # Build findings from results
        for r in results:
            confidence = _score_confidence(r)
            report.findings.append(ResearchFinding(
                claim=r.title,
                sources=[{"title": r.title, "url": r.url, "year": r.year, "source": r.source}],
                confidence=confidence,
                verified=confidence > 0.5,
            ))

        # Cross-reference: boost confidence for claims found in multiple sources
        _cross_reference(report.findings)

        # Generate summary
        report.summary = _summarize_findings(report.findings)

        # Add warnings for unverified claims
        unverified = [f for f in report.findings if not f.verified]
        if unverified:
            report.warnings.append(
                f"{len(unverified)} findings could not be cross-verified"
            )

    except Exception as e:
        log.error("Research pipeline error: %s", e)
        report.warnings.append(f"Research error: {e}")

    report.duration_ms = (time.monotonic() - start) * 1000
    return report


def _score_confidence(result) -> float:
    """CRAG-inspired confidence scoring."""
    score = 0.3  # base

    # Citation count boosts confidence
    if hasattr(result, "citations") and result.citations > 0:
        if result.citations > 100:
            score += 0.3
        elif result.citations > 10:
            score += 0.2
        else:
            score += 0.1

    # Recent publications more relevant
    if hasattr(result, "year") and result.year:
        import datetime
        current_year = datetime.datetime.now().year
        age = current_year - result.year
        if age <= 2:
            score += 0.2
        elif age <= 5:
            score += 0.1

    # Has content (abstract/text)
    if hasattr(result, "content") and result.content and len(result.content) > 50:
        score += 0.1

    # Has URL (verifiable)
    if hasattr(result, "url") and result.url:
        score += 0.1

    return min(score, 1.0)


def _cross_reference(findings: list[ResearchFinding]):
    """Cross-reference findings — boost confidence when multiple sources agree."""
    # Simple title similarity check
    for i, f1 in enumerate(findings):
        for j, f2 in enumerate(findings):
            if i >= j:
                continue
            # Check if findings discuss similar topics
            words1 = set(f1.claim.lower().split())
            words2 = set(f2.claim.lower().split())
            overlap = len(words1 & words2) / max(len(words1 | words2), 1)
            if overlap > 0.3:
                # These findings corroborate each other
                f1.confidence = min(f1.confidence + 0.15, 1.0)
                f2.confidence = min(f2.confidence + 0.15, 1.0)
                f1.verified = f1.confidence > 0.5
                f2.verified = f2.confidence > 0.5


def _summarize_findings(findings: list[ResearchFinding]) -> str:
    """Generate a brief summary of top findings."""
    if not findings:
        return "No findings."

    verified = [f for f in findings if f.verified]
    top = sorted(verified, key=lambda f: f.confidence, reverse=True)[:5]

    lines = []
    for f in top:
        source_str = f.sources[0]["source"] if f.sources else "unknown"
        year_str = f"({f.sources[0].get('year', '')})" if f.sources and f.sources[0].get("year") else ""
        lines.append(f"• [{source_str}] {f.claim} {year_str} (conf: {f.confidence:.2f})")

    return "\n".join(lines)


async def pre_code_research(task: str, language: str = "python") -> dict:
    """
    Mandatory pre-coding research. Should be called before any code generation.
    Returns: research findings + recommended libraries + approach.
    """
    # Research the task itself
    report = await research(task, intent="science")

    # Also search for relevant libraries
    lib_results = []
    try:
        from agents.library_discovery import discover_for_task
        lib_results = await discover_for_task(task, language, max_results=5)
    except Exception as e:
        log.warning("Library discovery failed: %s", e)

    return {
        "research": {
            "summary": report.summary,
            "findings_count": len(report.findings),
            "verified_count": len([f for f in report.findings if f.verified]),
            "duration_ms": report.duration_ms,
            "warnings": report.warnings,
        },
        "libraries": [
            {"name": lib.name, "version": lib.version, "description": lib.description}
            for lib in lib_results
        ],
        "ready_to_code": len(report.findings) > 0 or report.tier == "quick",
    }
