"""
Source Router — the adaptive intelligence that decides which external sources
to query for each request, enforcing strict latency budgets per tier.

Core design principles:
  1. REFLEX tier     → zero external calls, local DB only
  2. COGNITION tier  → fast enrich pass (≤400ms parallel window)
                       only sources with p95 < 400ms and domain match
  3. DEEP_RESEARCH   → full parallel fan-out (≤3000ms window)
                       all relevant sources with 3s per-source timeout
  4. Circuit breaker integration → skip broken sources immediately
  5. Adaptive priority → sources that returned useful results get boosted
  6. Result normalization → all outputs → {id, text, metadata, rrf_score}

Latency enforcement is hard (not soft):
  asyncio.wait_for with timeout = source.timeout_s
  Sources that miss their deadline are silently dropped from RRF.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Callable

from inference.router import QueryTier
from pipeline.sources.registry import (
    Domain,
    detect_domains,
)
from pipeline.sources.evidence_router import build_query_profile, get_evidence_router

log = logging.getLogger(__name__)

# Per-tier latency budgets (ms) for the PARALLEL fetch window
TIER_BUDGETS = {
    QueryTier.REFLEX:        0,      # no external calls
    QueryTier.COGNITION:     400,    # fast enrichment only
    QueryTier.DEEP_RESEARCH: 3000,   # full fan-out
}

# How many top sources to pick per domain per tier
MAX_SOURCES_COGNITION    = 3   # only highest-priority fast sources
MAX_SOURCES_DEEP         = 12  # all relevant sources, capped

class SourceRouter:
    """
    Tier-aware, domain-filtered, latency-bounded external source router.
    """

    def __init__(self):
        self._router = get_evidence_router()

    async def fetch(
        self,
        query:   str,
        tier:    QueryTier,
        domains: list[Domain] | None = None,
        diagnostics: dict | None = None,
    ) -> list[dict]:
        """
        Main entry point. Returns normalized, RRF-merged results from all
        relevant external sources within the tier's latency budget.
        """
        if tier == QueryTier.REFLEX:
            return []   # hard rule — no external calls on reflex

        detected_domains = domains or detect_domains(query)
        budget_ms        = TIER_BUDGETS[tier]
        max_sources      = (MAX_SOURCES_COGNITION if tier == QueryTier.COGNITION
                            else MAX_SOURCES_DEEP)
        query_profile    = build_query_profile(query, detected_domains)

        log.info(
            "External fetch: tier=%s | domains=%s | budget=%dms | max_sources=%d",
            tier.value,
            [d.value for d in detected_domains],
            budget_ms,
            max_sources,
        )
        return await self._router.search(
            query,
            domains=detected_domains,
            budget_ms=budget_ms,
            max_sources=max_sources,
            max_results=50,
            per_source_limit=8,
            diagnostics=diagnostics,
            query_profile=query_profile,
        )

    def reset_failures(self, source_id: str):
        self._router.reset_failures(source_id)

    def get_quality_report(self) -> dict:
        return self._router.get_quality_report()


# ── Global singleton ──────────────────────────────────────────────────────────
_router: SourceRouter | None = None

def get_source_router() -> SourceRouter:
    global _router
    if _router is None:
        _router = SourceRouter()
    return _router


# ── iCite enrichment pass (cognition tier only) ────────────────────────────────

async def icite_enrich(docs: list[dict]) -> list[dict]:
    """
    Given already-retrieved docs, extract PMIDs and fetch iCite RCR scores.
    Enriches metadata in-place. Used in COGNITION tier as a <300ms pass.
    """
    from pipeline.sources.clients import fetch_icite

    pmids = []
    for doc in docs:
        meta = doc.get("metadata", {})
        uid  = doc.get("id", "")
        # Try to extract a PMID from the doc ID or metadata
        if "pubmed" in uid.lower() or "ncbi" in uid.lower():
            pmid = uid.split("::")[-1].strip()
            if pmid.isdigit():
                pmids.append(pmid)

    if not pmids:
        return docs

    try:
        enriched_docs = await asyncio.wait_for(
            fetch_icite(query="", pmids=pmids[:10]),
            timeout=0.5,
        )
        # Build RCR lookup
        rcr_map = {
            d["id"].split("::")[-1]: d["metadata"].get("rcr")
            for d in enriched_docs
        }
        for doc in docs:
            pmid = doc.get("id", "").split("::")[-1]
            if pmid in rcr_map and rcr_map[pmid]:
                doc.setdefault("metadata", {})["rcr"] = rcr_map[pmid]
    except asyncio.TimeoutError:
        pass
    except Exception as e:
        log.debug("iCite enrichment error: %s", e)

    return docs


# ── ConceptNet enrichment (cognition tier) ─────────────────────────────────────

async def conceptnet_enrich(query: str, docs: list[dict]) -> str:
    """
    Fetch ConceptNet relations for the query.
    Returns a compact ontology string for injection into system prompt.
    Used as a sub-300ms enrichment for cognition tier.
    """
    from pipeline.sources.clients import fetch_conceptnet
    try:
        results = await asyncio.wait_for(fetch_conceptnet(query, limit=10), timeout=0.4)
        if results:
            return f"\n[Concept relations for '{query}']: {results[0].get('text','')[:400]}"
    except (asyncio.TimeoutError, Exception):
        pass
    return ""
