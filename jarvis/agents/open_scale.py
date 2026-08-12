"""
Unified agent-facing wrappers for the shared evidence router.

Historically this module maintained a second parallel source-routing stack.
Now it delegates to pipeline/sources/evidence_router.py so agent search,
retrieval, and source registration all use the same query-time plane.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pipeline.sources.evidence_router import (
    get_evidence_router,
    intent_to_domains,
    intent_to_source_ids,
)


@dataclass(slots=True)
class SourceResult:
    """A single evidence hit normalized for agent workflows."""

    title: str
    content: str = ""
    url: str = ""
    source: str = ""
    year: int | None = None
    authors: list[str] = field(default_factory=list)
    citations: int = 0
    score: float = 0.0
    metadata: dict = field(default_factory=dict)


def _as_int(value: Any) -> int:
    try:
        if value in (None, ""):
            return 0
        return int(value)
    except Exception:
        return 0


def _extract_year(value: Any) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        digits = "".join(ch for ch in value[:4] if ch.isdigit())
        return int(digits) if len(digits) == 4 else None
    return None


def _extract_authors(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    authors = [str(item).strip() for item in value if str(item).strip()]
    return authors[:5]


def _doc_to_source_result(doc: dict) -> SourceResult:
    metadata = dict(doc.get("metadata") or {})
    title = str(doc.get("title") or metadata.get("title") or "").strip()
    text = str(doc.get("text") or "")
    if not title and text:
        title = text.split(". ", 1)[0][:300].strip()
    content = text
    title_prefix = f"{title}. " if title else ""
    if title_prefix and content.startswith(title_prefix):
        content = content[len(title_prefix):]

    citations = _as_int(
        metadata.get("citations")
        or metadata.get("citation_count")
        or metadata.get("cited_by_count")
    )
    score = doc.get("rrf_score", doc.get("score", metadata.get("score", 0.0)))
    try:
        score = float(score or 0.0)
    except Exception:
        score = 0.0

    return SourceResult(
        title=title or metadata.get("source", "result"),
        content=content[:2000],
        url=str(metadata.get("url") or ""),
        source=str(metadata.get("source") or ""),
        year=_extract_year(metadata.get("year") or metadata.get("date")),
        authors=_extract_authors(metadata.get("authors")),
        citations=citations,
        score=score,
        metadata=metadata,
    )


async def _search_registry_source(source_id: str, query: str, *, max_results: int = 10) -> list[SourceResult]:
    docs = await get_evidence_router().search(
        query,
        source_ids=[source_id],
        max_sources=1,
        max_results=max_results,
        per_source_limit=max_results,
        budget_ms=5000,
    )
    return [_doc_to_source_result(doc) for doc in docs]


async def search_openalex(query: str, *, max_results: int = 10, email: str = "jarvis@local.dev") -> list[SourceResult]:
    del email
    return await _search_registry_source("openalex", query, max_results=max_results)


async def search_arxiv(query: str, *, max_results: int = 10) -> list[SourceResult]:
    return await _search_registry_source("arxiv", query, max_results=max_results)


async def search_crossref(query: str, *, max_results: int = 10) -> list[SourceResult]:
    return await _search_registry_source("crossref", query, max_results=max_results)


async def search_gdelt(query: str, *, max_results: int = 10) -> list[SourceResult]:
    return await _search_registry_source("gdelt", query, max_results=max_results)


async def search_software_heritage(query: str, *, max_results: int = 5) -> list[SourceResult]:
    return await _search_registry_source("software_heritage", query, max_results=max_results)


async def search_wikipedia(query: str, *, max_results: int = 5) -> list[SourceResult]:
    return await _search_registry_source("wikipedia", query, max_results=max_results)


async def search_huggingface(query: str, *, max_results: int = 5) -> list[SourceResult]:
    return await _search_registry_source("huggingface", query, max_results=max_results)


async def route_and_search(
    query: str,
    intent: str = "default",
    *,
    max_results: int = 10,
    max_sources: int = 3,
) -> list[SourceResult]:
    """Route a query through the shared evidence router and normalize hits."""
    router = get_evidence_router()
    domains = intent_to_domains(intent, query)
    source_ids = intent_to_source_ids(intent)

    docs = await router.search(
        query,
        domains=domains,
        source_ids=source_ids,
        budget_ms=3000,
        max_sources=max_sources,
        max_results=max_results,
        per_source_limit=max_results,
    )
    if not docs:
        docs = await router.search(
            query,
            domains=domains,
            budget_ms=3000,
            max_sources=max_sources,
            max_results=max_results,
            per_source_limit=max_results,
        )
    return [_doc_to_source_result(doc) for doc in docs]
