"""
Academic discovery pipeline — Job 2 of the nightly pipeline.

Sources:
  - Semantic Scholar keyword search
  - OpenAlex concept-based search
  - CrossRef retraction check
  - Unpaywall OA PDF retrieval
"""
import asyncio
import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import (
    ACADEMIC_WATCHLIST, OPENALEX_CONCEPTS,
    UNPAYWALL_EMAIL, OBSIDIAN_INBOX,
)

log = logging.getLogger(__name__)


async def run_academic_discovery(llm_fn=None) -> list[dict]:
    """
    Run full academic discovery pipeline.
    Returns list of new paper dicts.
    llm_fn: optional async fn(text) → summary str
    """
    log.info("Starting academic discovery...")

    tasks = []
    for keyword in ACADEMIC_WATCHLIST[:5]:   # limit API calls
        tasks.append(_search_semantic_scholar(keyword))
    for concept_id in OPENALEX_CONCEPTS[:3]:
        tasks.append(_search_openalex(concept_id))

    results = await asyncio.gather(*tasks, return_exceptions=True)
    all_papers = []
    for r in results:
        if isinstance(r, list):
            all_papers.extend(r)
        elif isinstance(r, Exception):
            log.warning("Academic search error: %s", r)

    # Deduplicate by paper ID / title
    seen  = set()
    unique = []
    for p in all_papers:
        key = p.get("paperId") or p.get("doi") or p.get("title", "")[:60]
        if key and key not in seen:
            seen.add(key)
            unique.append(p)

    log.info("Found %d unique papers", len(unique))

    # Retraction check + OA PDF lookup
    checked = await asyncio.gather(
        *[_enrich_paper(p, llm_fn) for p in unique[:30]],
        return_exceptions=True,
    )
    enriched = [p for p in checked if isinstance(p, dict) and not p.get("retracted")]

    # Write to Obsidian inbox
    if enriched:
        await _write_obsidian_inbox(enriched)

    return enriched


async def _search_semantic_scholar(query: str) -> list[dict]:
    """Search Semantic Scholar for recent papers."""
    url = "https://api.semanticscholar.org/graph/v1/paper/search"
    params = {
        "query":  query,
        "limit":  10,
        "fields": "paperId,title,abstract,tldr,citationCount,openAccessPdf,"
                  "publicationDate,authors,journal,externalIds",
        "publicationDateOrYear": f"{(datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d')}:",
    }
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url, params=params, timeout=aiohttp.ClientTimeout(total=10)) as r:
                data = await r.json()
        papers = data.get("data", [])
        for p in papers:
            p["_source"] = "semantic_scholar"
            p["_query"]  = query
            p["doi"] = (p.get("externalIds") or {}).get("DOI", "")
        return papers
    except Exception as e:
        log.debug("SemanticScholar error for '%s': %s", query, e)
        return []


async def _search_openalex(concept_id: str) -> list[dict]:
    """Search OpenAlex for recent OA papers on a concept."""
    week_ago = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
    url = "https://api.openalex.org/works"
    params = {
        "filter":   f"concepts.wikidata:{concept_id},"
                    f"from_publication_date:{week_ago},"
                    f"open_access.is_oa:true",
        "select":   "id,title,doi,abstract_inverted_index,cited_by_count,"
                    "concepts,publication_date,authorships,open_access",
        "sort":     "cited_by_count:desc",
        "per-page": 10,
    }
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(url, params=params, timeout=aiohttp.ClientTimeout(total=10)) as r:
                data = await r.json()
        papers = []
        for work in data.get("results", []):
            # Reconstruct abstract from inverted index
            abstract = _reconstruct_abstract(work.get("abstract_inverted_index") or {})
            papers.append({
                "paperId":        work.get("id", ""),
                "title":          work.get("title", ""),
                "abstract":       abstract,
                "doi":            work.get("doi", "").replace("https://doi.org/", ""),
                "citationCount":  work.get("cited_by_count", 0),
                "publicationDate": work.get("publication_date", ""),
                "openAccessPdf":  work.get("open_access", {}).get("oa_url"),
                "_source":        "openalex",
                "_concept":       concept_id,
            })
        return papers
    except Exception as e:
        log.debug("OpenAlex error for concept %s: %s", concept_id, e)
        return []


def _reconstruct_abstract(inverted_index: dict) -> str:
    if not inverted_index:
        return ""
    positions = {}
    for word, indices in inverted_index.items():
        for idx in indices:
            positions[idx] = word
    return " ".join(positions[i] for i in sorted(positions.keys()))


async def _enrich_paper(paper: dict, llm_fn=None) -> dict:
    """Add retraction status, OA PDF URL, and optional summary."""
    doi = paper.get("doi", "")

    # CrossRef retraction check
    paper["retracted"] = False
    if doi:
        try:
            async with aiohttp.ClientSession() as s:
                async with s.get(
                    f"https://api.crossref.org/works/{doi}",
                    timeout=aiohttp.ClientTimeout(total=5),
                ) as r:
                    if r.status == 200:
                        data = await r.json()
                        update_to = data.get("message", {}).get("update-to", [])
                        if any(u.get("type") == "retraction" for u in update_to):
                            paper["retracted"] = True
                            log.warning("RETRACTED: %s", paper.get("title", ""))
                            return paper
        except Exception:
            pass

    # Unpaywall OA PDF
    if doi and not paper.get("openAccessPdf"):
        try:
            async with aiohttp.ClientSession() as s:
                async with s.get(
                    f"https://api.unpaywall.org/v2/{doi}",
                    params={"email": UNPAYWALL_EMAIL},
                    timeout=aiohttp.ClientTimeout(total=5),
                ) as r:
                    if r.status == 200:
                        data = await r.json()
                        oa = data.get("best_oa_location", {}) or {}
                        paper["openAccessPdf"] = oa.get("url_for_pdf") or oa.get("url")
        except Exception:
            pass

    # Optional LLM summary
    if llm_fn and paper.get("abstract"):
        try:
            abstract = paper["abstract"][:1500]
            paper["jarvis_summary"] = await llm_fn(
                f"Summarize this paper in 2 sentences for an EEG/ML researcher:\n\n{abstract}"
            )
        except Exception:
            pass

    return paper


async def _write_obsidian_inbox(papers: list[dict]):
    """Write discovered papers to Obsidian inbox as a Markdown note."""
    OBSIDIAN_INBOX.mkdir(parents=True, exist_ok=True)
    today = datetime.now().strftime("%Y-%m-%d")
    path  = OBSIDIAN_INBOX / f"new_papers_{today}.md"

    lines = [
        f"# New Papers — {today}",
        f"*Discovered: {len(papers)} papers*\n",
    ]

    for p in papers:
        title   = p.get("title", "Untitled")
        date    = (p.get("publicationDate") or "")[:10]
        cites   = p.get("citationCount", 0)
        doi     = p.get("doi", "")
        tldr    = p.get("tldr") or {}
        tldr_text = tldr.get("text", "") if isinstance(tldr, dict) else ""
        summary = p.get("jarvis_summary", "") or tldr_text or (p.get("abstract", "")[:200] + "...")
        pdf     = p.get("openAccessPdf", "")
        source  = p.get("_source", "")

        lines.append(f"## {title}")
        lines.append(f"- **Date**: {date}  **Citations**: {cites}  **Source**: {source}")
        if doi:
            lines.append(f"- **DOI**: [{doi}](https://doi.org/{doi})")
        if pdf:
            lines.append(f"- **PDF**: [Open]({pdf})")
        lines.append(f"\n{summary}\n")

    path.write_text("\n".join(lines), encoding="utf-8")
    log.info("Wrote %d papers to %s", len(papers), path)
