"""
Semantic Scholar live retrieval.

Uses the free Semantic Scholar Graph API (no auth needed, 100 req/5 min).
Returns richly-structured paper metadata including:
  - title, abstract, year, authors, citation count
  - open-access PDF URL where available
  - tldr (auto-generated summary from S2)
  - influential citation count
  - fields of study

This runs in parallel with local retrieval for COGNITION and DEEP_RESEARCH
tiers — adding live, up-to-date papers to the context window even when the
local knowledge base is empty or outdated.

API docs: https://api.semanticscholar.org/graph/v1
Rate limit: 100 requests per 5 minutes (unauthenticated)
           1000 requests per 5 minutes (with API key: S2_API_KEY env var)
"""
import asyncio
import logging
import os
import sys
from typing import Optional

import aiohttp

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from retrieval.http_pool import pooled_session

log = logging.getLogger(__name__)

S2_BASE   = "https://api.semanticscholar.org/graph/v1"
S2_APIKEY = os.getenv("S2_API_KEY", "")    # optional — raises rate limit to 1000/5min

_FIELDS = (
    "title,year,abstract,authors,citationCount,influentialCitationCount,"
    "openAccessPdf,fieldsOfStudy,tldr,externalIds"
)

_TIMEOUT = aiohttp.ClientTimeout(total=4.0)   # hard cap — won't block the pipeline


async def search_papers(
    query: str,
    limit: int = 8,
    year_min: Optional[int] = None,
    open_access_only: bool = False,
) -> list[dict]:
    """
    Full-text search the Semantic Scholar corpus.
    Returns a list of normalised chunk dicts compatible with the RRF pipeline.

    Args:
        query: Research question / keywords.
        limit: Max papers to retrieve (capped at 10 by the API in basic tier).
        year_min: Filter to papers published after this year (inclusive).
        open_access_only: Only return papers with a free PDF.

    Returns:
        List of dicts: {id, text, metadata: {source, title, year, url, authors,
                       citations, abstract, tldr, fields}}
    """
    params = {
        "query":  query,
        "limit":  min(limit, 10),
        "fields": _FIELDS,
    }
    if year_min:
        params["year"] = f"{year_min}-"

    headers = {}
    if S2_APIKEY:
        headers["x-api-key"] = S2_APIKEY

    try:
        async with pooled_session() as session:
            async with session.get(
                f"{S2_BASE}/paper/search",
                params=params,
                headers=headers,
                timeout=_TIMEOUT,
            ) as resp:
                if resp.status != 200:
                    if resp.status == 429:
                        log.debug("Semantic Scholar rate-limited (429) — skipping")
                    else:
                        log.warning("Semantic Scholar search error %d", resp.status)
                    return []
                data = await resp.json()
    except asyncio.TimeoutError:
        log.debug("Semantic Scholar timeout for: %s", query[:60])
        return []
    except Exception as e:
        log.debug("Semantic Scholar error: %s", e)
        return []

    papers = data.get("data", [])
    results = []

    for paper in papers:
        title    = paper.get("title") or ""
        abstract = paper.get("abstract") or ""
        year     = str(paper.get("year") or "")
        tldr     = (paper.get("tldr") or {}).get("text") or ""
        authors  = ", ".join(
            a.get("name", "") for a in (paper.get("authors") or [])[:3]
        )
        citations     = paper.get("citationCount") or 0
        inf_citations = paper.get("influentialCitationCount") or 0
        fields        = ", ".join(paper.get("fieldsOfStudy") or [])
        pdf_url       = (paper.get("openAccessPdf") or {}).get("url") or ""
        doi           = (paper.get("externalIds") or {}).get("DOI") or ""
        url           = pdf_url or (f"https://doi.org/{doi}" if doi else "")
        paper_id      = paper.get("paperId") or ""

        if open_access_only and not pdf_url:
            continue

        # Build a rich text blob for embedding / LLM context
        text_parts = [f"{title}"]
        if authors:
            text_parts.append(f"Authors: {authors} ({year})")
        if tldr:
            text_parts.append(f"Summary: {tldr}")
        elif abstract:
            text_parts.append(abstract[:600])
        if inf_citations > 5:
            text_parts.append(f"Highly cited: {inf_citations} influential citations")

        text = "\n".join(text_parts)

        # Relevance score heuristic: boost recent, highly-cited papers
        score = 0.5
        try:
            yr_int = int(year)
            recency_boost = max(0.0, (yr_int - 2015) / 10.0) * 0.3
            citation_boost = min(0.2, inf_citations / 100.0)
            score = 0.5 + recency_boost + citation_boost
        except (ValueError, TypeError):
            pass

        results.append({
            "id":    f"s2::{paper_id}",
            "text":  text,
            "score": min(1.0, score),
            "metadata": {
                "source":    "semantic_scholar",
                "title":     title,
                "year":      year,
                "url":       url,
                "authors":   authors,
                "citations": citations,
                "abstract":  abstract[:400],
                "tldr":      tldr,
                "fields":    fields,
            },
        })

    log.debug("Semantic Scholar: %d papers for '%s…'", len(results), query[:50])
    return results


async def get_paper_recommendations(
    paper_ids: list[str],
    limit: int = 5,
) -> list[dict]:
    """
    Get paper recommendations from Semantic Scholar based on seed papers.
    Useful for 'find more like this' after identifying key papers in a session.
    """
    if not paper_ids:
        return []

    payload = {"positivePaperIds": paper_ids[:5]}
    headers = {"x-api-key": S2_APIKEY} if S2_APIKEY else {}

    try:
        async with pooled_session() as session:
            async with session.post(
                f"{S2_BASE}/recommendations/v1/papers/",
                json=payload,
                headers=headers,
                params={"fields": _FIELDS, "limit": limit},
                timeout=_TIMEOUT,
            ) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json()
    except Exception as e:
        log.debug("S2 recommendations error: %s", e)
        return []

    # Re-use the same normalisation logic
    papers = data.get("recommendedPapers", [])
    results = []
    for paper in papers:
        title    = paper.get("title") or ""
        abstract = paper.get("abstract") or ""
        year     = str(paper.get("year") or "")
        tldr     = (paper.get("tldr") or {}).get("text") or ""
        authors  = ", ".join(a.get("name", "") for a in (paper.get("authors") or [])[:3])
        pdf_url  = (paper.get("openAccessPdf") or {}).get("url") or ""
        doi      = (paper.get("externalIds") or {}).get("DOI") or ""
        url      = pdf_url or (f"https://doi.org/{doi}" if doi else "")
        paper_id = paper.get("paperId") or ""
        text     = f"{title}\n{tldr or abstract[:400]}"
        results.append({
            "id":    f"s2rec::{paper_id}",
            "text":  text,
            "score": 0.6,
            "metadata": {
                "source": "semantic_scholar_rec",
                "title": title, "year": year,
                "url": url, "authors": authors,
                "abstract": abstract[:400], "tldr": tldr,
            },
        })
    return results
