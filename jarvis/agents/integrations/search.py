"""
Search Integrations - Free Data Sources for Code Agent

SOTA Stack (March 2026):
- OpenAlex: 250M+ papers, no API key, 100K calls/day
- Tavily: 1K searches/month free, real-time web search
- Exa: Neural search, code search, 1K/month free
- Semantic Scholar: 200M papers, no key required
- Crossref: 150M papers, no key, polite pool
- GitHub: 5K requests/hour, code search

pi-agent uses: web search, grep, read - we add academic depth
"""
import asyncio
import httpx
import json
from typing import Optional
from urllib.parse import quote

# ═══════════════════════════════════════════════════════════════════
# OPENALEX - Free Academic Search (250M+ papers)
# ═══════════════════════════════════════════════════════════════════

async def search_academic(
    query: str,
    max_results: int = 10,
    email: str = "jarvis@local.dev"
) -> list[dict]:
    """
    Search OpenAlex for academic papers.
    Free, no API key, unlimited (100K/day polite pool).

    OpenAlex aggregates from:
    - Microsoft Academic Graph (MAG)
    - Crossref
    - ORCID
    - Unpaywall
    - Institutional repositories
    """
    results = []

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            # Search works
            url = f"https://api.openalex.org/works"
            params = {
                "search": query,
                "per_page": max_results,
                "mailto": email,
                "filter": "open_access:true",  # Free full-text when possible
                "sort": "cited_by_count:desc"
            }

            response = await client.get(url, params=params)
            response.raise_for_status()
            data = response.json()

            for work in data.get("results", []):
                authors = [
                    {"name": a.get("display_name"), "id": a.get("id")}
                    for a in work.get("authorships", [])[:5]
                ]

                results.append({
                    "title": work.get("title"),
                    "abstract": work.get("abstract_inverted_index"),
                    "authors": authors,
                    "venue": work.get("primary_location", {}).get("source", {}).get("display_name"),
                    "year": work.get("publication_year"),
                    "doi": work.get("doi"),
                    "cited_by_count": work.get("cited_by_count"),
                    "open_access": work.get("open_access", {}).get("is_oa"),
                    "url": work.get("doi"),
                    "source": "openalex"
                })

    except Exception as e:
        pass

    # Fallback: Semantic Scholar
    if not results:
        results = await search_semantic_scholar(query, max_results)

    return results

async def search_semantic_scholar(
    query: str,
    max_results: int = 10
) -> list[dict]:
    """
    Search Semantic Scholar for academic papers.
    Free API, no key required, 200M+ papers.
    """
    results = []

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            url = "https://api.semanticscholar.org/graph/v1/paper/search"
            params = {
                "query": query,
                "limit": max_results,
                "fields": "title,abstract,authors,year,citationCount,openAccessPdf,externalIds"
            }

            response = await client.get(url, params=params)
            response.raise_for_status()
            data = response.json()

            for paper in data.get("data", []):
                authors = [
                    {"name": a.get("name"), "id": a.get("authorId")}
                    for a in paper.get("authors", [])[:5]
                ]

                results.append({
                    "title": paper.get("title"),
                    "abstract": paper.get("abstract"),
                    "authors": authors,
                    "year": paper.get("year"),
                    "cited_by_count": paper.get("citationCount"),
                    "pdf_url": paper.get("openAccessPdf", {}).get("url") if paper.get("openAccessPdf") else None,
                    "doi": paper.get("externalIds", {}).get("DOI"),
                    "source": "semantic_scholar"
                })

    except Exception as e:
        pass

    return results

# ═══════════════════════════════════════════════════════════════════
# TAVILY - Real-time Web Search
# ═══════════════════════════════════════════════════════════════════

async def search_web(
    query: str,
    max_results: int = 10,
    api_key: Optional[str] = None
) -> list[dict]:
    """
    Search the web using Tavily AI.
    Free tier: 1K searches/month.

    Tavily is optimized for AI agents:
    - Real-time data
    - Clean HTML parsing
    - Source attribution
    """
    if not api_key:
        from config import TAVILY_API_KEY
        api_key = TAVILY_API_KEY

    if not api_key:
        return await search_web_fallback(query, max_results)

    results = []

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                "https://api.tavily.com/search",
                json={
                    "query": query,
                    "search_depth": "basic",
                    "max_results": max_results,
                    "include_answer": True,
                    "include_raw_content": False
                },
                headers={"Authorization": f"Bearer {api_key}"}
            )
            response.raise_for_status()
            data = response.json()

            for result in data.get("results", []):
                results.append({
                    "title": result.get("title"),
                    "url": result.get("url"),
                    "content": result.get("content", "")[:500],
                    "score": result.get("score"),
                    "source": "tavily"
                })

            # Add AI answer if available
            if data.get("answer"):
                results.insert(0, {
                    "title": "AI Answer",
                    "url": "",
                    "content": data["answer"],
                    "score": 1.0,
                    "source": "tavily"
                })

    except Exception as e:
        results = await search_web_fallback(query, max_results)

    return results

async def search_web_fallback(
    query: str,
    max_results: int = 5
) -> list[dict]:
    """
    Fallback web search using Exa (free tier).
    Exa provides neural search optimized for AI.
    """
    from config import EXA_API_KEY

    if not EXA_API_KEY:
        # Last resort: DuckDuckGo (limited)
        return await search_duckduckgo(query, max_results)

    results = []

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                "https://api.exa.ai/search",
                json={
                    "query": query,
                    "num_results": max_results,
                    "contents": {"text": True}
                },
                headers={"Authorization": f"Bearer {EXA_API_KEY}"}
            )
            response.raise_for_status()
            data = response.json()

            for result in data.get("results", []):
                results.append({
                    "title": result.get("title"),
                    "url": result.get("url"),
                    "content": result.get("text", "")[:500],
                    "score": result.get("score"),
                    "source": "exa"
                })

    except Exception as e:
        pass

    return results

async def search_duckduckgo(
    query: str,
    max_results: int = 5
) -> list[dict]:
    """Last resort: DuckDuckGo instant answer API."""
    results = []

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            url = "https://duckduckgo.com/"
            params = {"q": query, "format": "json"}

            response = await client.get(url, params=params)
            # DuckDuckGo doesn't have a clean free API
            # This is a placeholder
    except:
        pass

    return results


# ═══════════════════════════════════════════════════════════════════
# OPEN SCALE — Unified access to free data sources
# ═══════════════════════════════════════════════════════════════════

async def search_open_scale(
    query: str,
    intent: str = "default",
    max_results: int = 10,
) -> list[dict]:
    """
    Route search across Open Scale sources:
    OpenAlex, arXiv, Crossref, Wikipedia, HuggingFace, Software Heritage, etc.

    Uses agents/open_scale.py for intelligent source routing.
    Falls back to OpenAlex + Semantic Scholar if module unavailable.
    """
    try:
        from agents.open_scale import route_and_search
        results = await route_and_search(query, intent, max_results=max_results)
        return [
            {
                "title": r.title,
                "url": r.url,
                "content": r.content[:500] if r.content else "",
                "year": r.year,
                "citations": r.citations,
                "source": r.source,
            }
            for r in results
        ]
    except ImportError:
        # Fallback: just use OpenAlex + Semantic Scholar
        results = await search_academic(query, max_results=max_results)
        return results

# ═══════════════════════════════════════════════════════════════════
# GITHUB - Code Search
# ═══════════════════════════════════════════════════════════════════

async def search_code(
    query: str,
    max_results: int = 10,
    language: Optional[str] = None,
    token: Optional[str] = None
) -> list[dict]:
    """
    Search GitHub for code.
    Free tier: 5K requests/hour.
    """
    if not token:
        from config import GITHUB_TOKEN
        token = GITHUB_TOKEN

    if not token:
        return []

    results = []

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github.v3+json"
            }

            params = {
                "q": query + (f" language:{language}" if language else ""),
                "per_page": max_results,
                "sort": "indexed",
                "order": "desc"
            }

            response = await client.get(
                "https://api.github.com/search/code",
                headers=headers,
                params=params
            )
            response.raise_for_status()
            data = response.json()

            for item in data.get("items", []):
                results.append({
                    "name": item.get("name"),
                    "path": item.get("path"),
                    "repository": item.get("repository", {}).get("full_name"),
                    "url": item.get("html_url"),
                    "score": item.get("score"),
                    "source": "github"
                })

    except Exception as e:
        pass

    return results

# ═══════════════════════════════════════════════════════════════════
# CROSSREF - Bibliographic Data
# ═══════════════════════════════════════════════════════════════════

async def search_crossref(
    query: str,
    max_results: int = 10,
    email: str = "jarvis@local.dev"
) -> list[dict]:
    """
    Search Crossref for bibliographic data.
    Free, no key, polite pool with email.
    """
    results = []

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            url = "https://api.crossref.org/works"
            params = {
                "query": query,
                "rows": max_results,
                "mailto": email,
                "select": "DOI,title,author,published-print,container-title,abstract"
            }

            response = await client.get(url, params=params)
            response.raise_for_status()
            data = response.json()

            for work in data.get("message", {}).get("items", []):
                authors = [
                    {"name": f"{a.get('given', '')} {a.get('family', '')}".strip()}
                    for a in work.get("author", [])[:5]
                ]

                results.append({
                    "title": work.get("title", [""])[0] if work.get("title") else None,
                    "authors": authors,
                    "doi": work.get("DOI"),
                    "year": work.get("published-print", {}).get("date-parts", [[]])[0][0] if work.get("published-print") else None,
                    "venue": work.get("container-title", [""])[0] if work.get("container-title") else None,
                    "source": "crossref"
                })

    except Exception as e:
        pass

    return results

# ═══════════════════════════════════════════════════════════════════
# UNIFIED SEARCH INTERFACE
# ═══════════════════════════════════════════════════════════════════

async def comprehensive_search(
    query: str,
    max_results: int = 10,
    include: Optional[list] = None
) -> dict:
    """
    Run multiple searches in parallel.
    Returns categorized results.
    """
    include = include or ["web", "academic"]

    tasks = []

    if "web" in include:
        tasks.append(("web", search_web(query, max_results)))

    if "academic" in include:
        tasks.append(("academic", search_academic(query, max_results)))

    if "code" in include:
        tasks.append(("code", search_code(query, max_results)))

    results = {}
    completed = await asyncio.gather(*[t[1] for t in tasks], return_exceptions=True)

    for i, (name, _) in enumerate(tasks):
        result = completed[i]
        if isinstance(result, Exception):
            results[name] = []
        else:
            results[name] = result

    return results