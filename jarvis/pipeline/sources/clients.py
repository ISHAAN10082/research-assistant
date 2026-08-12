"""
Source client implementations.

Every function has the same contract:
  async def fetch_X(query: str, **kwargs) -> list[dict]

Each returned dict is normalized to:
  {id, text, metadata: {source, url, type, ...}, score}

All functions enforce their own timeout via aiohttp.ClientTimeout.
Failures are caught and return [] — never propagate.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from typing import Any
from urllib.parse import quote
import xml.etree.ElementTree as ET

import aiohttp

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
from config import JARVIS_DIR

log = logging.getLogger(__name__)

_CACHE_TTL_S = 900.0
_CC_RESULT_CACHE: dict[str, tuple[float, list[dict]]] = {}

# ─── Key loader ───────────────────────────────────────────────────────────────
def _key(env_var: str, default: str = "") -> str:
    return os.getenv(env_var, default)

def _timeout(ms: int) -> aiohttp.ClientTimeout:
    return aiohttp.ClientTimeout(total=ms / 1000)


def _cache_key(*parts: object) -> str:
    return "|".join(str(part).strip().lower() for part in parts)


def _cache_get(store: dict[str, tuple[float, Any]], key: str) -> Any | None:
    entry = store.get(key)
    if not entry:
        return None
    expires_at, value = entry
    if expires_at < time.monotonic():
        store.pop(key, None)
        return None
    return value


def _cache_set(store: dict[str, tuple[float, Any]], key: str, value: Any, *, ttl_s: float = _CACHE_TTL_S) -> None:
    store[key] = (time.monotonic() + ttl_s, value)


# ─── Result normalizer ────────────────────────────────────────────────────────
def _doc(source_id: str, uid: str, title: str, text: str,
         url: str = "", extra: dict | None = None) -> dict:
    return {
        "id":       f"{source_id}::{uid}"[:128],
        "title":    title[:500],
        "text":     f"{title}. {text}"[:3000] if title else text[:3000],
        "metadata": {
            "source": source_id,
            "url":    url,
            "type":   "external",
            "title":  title[:500],
            **(extra or {}),
        },
    }


def _query_terms(query: str, *, min_len: int = 3) -> list[str]:
    terms = [
        token
        for token in re.findall(r"[a-z0-9]+", (query or "").lower())
        if len(token) >= min_len
    ]
    seen: set[str] = set()
    ordered: list[str] = []
    for term in terms:
        if term in seen:
            continue
        seen.add(term)
        ordered.append(term)
    return ordered


def _query_overlap_score(query: str, text: str) -> float:
    query_terms = set(_query_terms(query))
    if not query_terms:
        return 0.0
    text_terms = set(_query_terms(text))
    if not text_terms:
        return 0.0
    overlap = len(query_terms & text_terms)
    if overlap == 0:
        return 0.0
    return overlap / max(1, len(query_terms))


# ═══════════════════════════════════════════════════════════════════════════════
# ACADEMIC
# ═══════════════════════════════════════════════════════════════════════════════

async def fetch_semantic_scholar(query: str, limit: int = 8, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://api.semanticscholar.org/graph/v1/paper/search",
                params={
                    "query": query, "limit": limit,
                    "fields": "paperId,title,abstract,tldr,citationCount,"
                              "openAccessPdf,publicationDate,authors",
                },
                timeout=_timeout(600),
            ) as r:
                data = await r.json()
        results = []
        for p in data.get("data", []):
            tldr = (p.get("tldr") or {})
            body = tldr.get("text") if isinstance(tldr, dict) else ""
            body = body or p.get("abstract", "")[:500]
            pdf  = (p.get("openAccessPdf") or {}).get("url", "")
            results.append(_doc(
                "semantic_scholar", p.get("paperId", ""),
                p.get("title", ""), body, pdf,
                {"citations": p.get("citationCount", 0),
                 "date": (p.get("publicationDate") or "")[:10]},
            ))
        return results
    except Exception as e:
        log.debug("semantic_scholar error: %s", e)
        return []


async def fetch_openalex(query: str, limit: int = 8, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://api.openalex.org/works",
                params={
                    "search": query, "per-page": limit,
                    "select": "id,title,abstract_inverted_index,doi,"
                              "cited_by_count,publication_date,open_access",
                    "sort": "cited_by_count:desc",
                },
                timeout=_timeout(700),
            ) as r:
                data = await r.json()
        results = []
        for w in data.get("results", []):
            abstract = _reconstruct_abstract(w.get("abstract_inverted_index") or {})
            doi      = (w.get("doi") or "").replace("https://doi.org/", "")
            oa_url   = (w.get("open_access") or {}).get("oa_url", "")
            results.append(_doc(
                "openalex", w.get("id", ""),
                w.get("title", ""), abstract, oa_url,
                {"doi": doi, "citations": w.get("cited_by_count", 0)},
            ))
        return results
    except Exception as e:
        log.debug("openalex error: %s", e)
        return []


async def fetch_core(query: str, limit: int = 8, **_) -> list[dict]:
    api_key = _key("CORE_API_KEY")
    if not api_key:
        return []
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://api.core.ac.uk/v3/search/works",
                params={"q": query, "limit": limit, "fulltext": "false"},
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=_timeout(800),
            ) as r:
                data = await r.json()
        results = []
        for p in data.get("results", []):
            results.append(_doc(
                "core", p.get("id", ""), p.get("title", ""),
                p.get("abstract", "")[:600],
                p.get("downloadUrl", "") or p.get("sourceFulltextUrls", [""])[0],
                {"year": p.get("yearPublished"), "publisher": p.get("publisher", "")},
            ))
        return results
    except Exception as e:
        log.debug("core error: %s", e)
        return []


async def fetch_arxiv(query: str, limit: int = 8, **_) -> list[dict]:
    """arXiv Atom API search."""
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://export.arxiv.org/api/query",
                params={
                    "search_query": f"all:{query}",
                    "max_results": limit,
                    "sortBy": "relevance",
                    "sortOrder": "descending",
                },
                timeout=_timeout(800),
            ) as r:
                text = await r.text()
        root = ET.fromstring(text)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        results = []
        for entry in root.findall("atom:entry", ns):
            title = (entry.findtext("atom:title", "", ns) or "").strip()
            summary = (entry.findtext("atom:summary", "", ns) or "").strip()
            link = ""
            for item in entry.findall("atom:link", ns):
                if item.get("rel") == "alternate" or item.get("type") == "text/html":
                    link = item.get("href", "")
                    break
            authors = [
                (author.findtext("atom:name", "", ns) or "").strip()
                for author in entry.findall("atom:author", ns)
            ]
            arxiv_id = (entry.findtext("atom:id", "", ns) or "").rsplit("/", 1)[-1]
            results.append(_doc(
                "arxiv",
                arxiv_id,
                title,
                summary[:800],
                link,
                {"authors": authors[:5], "source_type": "preprint"},
            ))
        return results
    except Exception as e:
        log.debug("arxiv error: %s", e)
        return []


async def fetch_crossref(query: str, limit: int = 8, **_) -> list[dict]:
    """Crossref bibliographic search."""
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://api.crossref.org/works",
                params={
                    "query": query,
                    "rows": limit,
                    "sort": "relevance",
                    "mailto": "jarvis@local.dev",
                },
                timeout=_timeout(800),
            ) as r:
                data = await r.json()
        results = []
        for item in data.get("message", {}).get("items", []):
            title = " ".join(item.get("title", []))
            abstract = (item.get("abstract") or "")[:700]
            doi = item.get("DOI", "")
            authors = [
                " ".join(filter(None, [a.get("given", ""), a.get("family", "")])).strip()
                for a in item.get("author", [])[:5]
            ]
            year = None
            for field in ("published-print", "published-online", "created"):
                payload = item.get(field, {})
                date_parts = payload.get("date-parts", [])
                if date_parts and date_parts[0]:
                    year = date_parts[0][0]
                    break
            results.append(_doc(
                "crossref",
                doi or str(item.get("indexed", {}).get("date-time", "")),
                title,
                abstract,
                f"https://doi.org/{doi}" if doi else "",
                {
                    "doi": doi,
                    "year": year,
                    "citations": item.get("is-referenced-by-count", 0),
                    "authors": authors,
                },
            ))
        return results
    except Exception as e:
        log.debug("crossref error: %s", e)
        return []


async def fetch_biorxiv(query: str, limit: int = 8, **_) -> list[dict]:
    """bioRxiv/medRxiv API — no key needed."""
    try:
        from datetime import datetime, timedelta
        date_from = (datetime.now() - timedelta(days=90)).strftime("%Y-%m-%d")
        date_to   = datetime.now().strftime("%Y-%m-%d")
        for server in ["biorxiv", "medrxiv"]:
            async with aiohttp.ClientSession() as s:
                async with s.get(
                    f"https://api.biorxiv.org/details/{server}/{date_from}/{date_to}/0/json",
                    timeout=_timeout(600),
                ) as r:
                    data = await r.json()
            results = []
            for p in data.get("collection", []):
                title    = p.get("title", "")
                abstract = p.get("abstract", "")[:600]
                # Filter by keyword
                if not any(kw.lower() in (title + abstract).lower()
                           for kw in query.split()[:4]):
                    continue
                results.append(_doc(
                    "biorxiv", p.get("doi", ""),
                    title, abstract,
                    f"https://doi.org/{p.get('doi', '')}",
                    {"server": server, "date": p.get("date", "")},
                ))
                if len(results) >= limit:
                    break
            if results:
                return results
        return []
    except Exception as e:
        log.debug("biorxiv error: %s", e)
        return []


async def fetch_europe_pmc(query: str, limit: int = 8, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                params={
                    "query": query, "resultType": "lite",
                    "pageSize": limit, "format": "json",
                },
                timeout=_timeout(600),
            ) as r:
                data = await r.json()
        results = []
        for p in data.get("resultList", {}).get("result", []):
            results.append(_doc(
                "europe_pmc", p.get("id", ""),
                p.get("title", ""), p.get("abstractText", "")[:600],
                f"https://europepmc.org/article/{p.get('source','')}/{p.get('id','')}",
                {"citations": p.get("citedByCount", 0),
                 "date": p.get("firstPublicationDate", "")},
            ))
        return results
    except Exception as e:
        log.debug("europe_pmc error: %s", e)
        return []


async def fetch_icite(query: str, pmids: list[str] | None = None, **_) -> list[dict]:
    """
    iCite — NIH relative citation ratio.
    When called with pmids: enriches existing papers with citation influence scores.
    When called with query: searches PubMed first, then fetches iCite scores.
    """
    if not pmids:
        # Search PubMed for PMIDs
        pmids = await _pubmed_search(query, max_results=5)
    if not pmids:
        return []
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://icite.od.nih.gov/api/pubs",
                params={"pmids": ",".join(pmids[:20])},
                timeout=_timeout(400),
            ) as r:
                data = await r.json()
        results = []
        for p in data.get("data", []):
            results.append(_doc(
                "icite", str(p.get("pmid", "")),
                p.get("title", ""), p.get("abstract", "")[:600],
                f"https://pubmed.ncbi.nlm.nih.gov/{p.get('pmid','')}",
                {
                    "rcr":      p.get("relative_citation_ratio"),
                    "citation_count": p.get("citation_count"),
                    "field_citation_rate": p.get("field_citation_rate"),
                },
            ))
        return results
    except Exception as e:
        log.debug("icite error: %s", e)
        return []


async def _pubmed_search(query: str, max_results: int = 10) -> list[str]:
    """Search PubMed, return list of PMIDs."""
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
                params={
                    "db": "pubmed", "term": query,
                    "retmax": max_results, "retmode": "json",
                },
                timeout=_timeout(400),
            ) as r:
                data = await r.json()
        return data.get("esearchresult", {}).get("idlist", [])
    except Exception:
        return []


async def fetch_doaj(query: str, limit: int = 8, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://doaj.org/api/search/articles/" + query.replace(" ", "%20"),
                params={"pageSize": limit},
                timeout=_timeout(600),
            ) as r:
                data = await r.json()
        results = []
        for item in data.get("results", []):
            bib = item.get("bibjson", {})
            abstract = bib.get("abstract", "")[:600]
            title = bib.get("title", "")
            doi   = ""
            for identifier in bib.get("identifier", []):
                if identifier.get("type") == "doi":
                    doi = identifier.get("id", "")
            results.append(_doc(
                "doaj", item.get("id", ""), title, abstract,
                f"https://doi.org/{doi}" if doi else "",
                {"journal": (bib.get("journal") or {}).get("title", "")},
            ))
        return results
    except Exception as e:
        log.debug("doaj error: %s", e)
        return []


# ═══════════════════════════════════════════════════════════════════════════════
# CODE
# ═══════════════════════════════════════════════════════════════════════════════

async def fetch_papers_with_code(query: str, limit: int = 8, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://paperswithcode.com/api/v1/papers/",
                params={"q": query, "items_per_page": limit},
                timeout=_timeout(500),
            ) as r:
                data = await r.json()
        results = []
        for p in data.get("results", []):
            results.append(_doc(
                "papers_with_code", p.get("id", ""),
                p.get("title", ""), p.get("abstract", "")[:600],
                p.get("url_abs", ""),
                {"stars": p.get("github_stars", 0), "tasks": p.get("tasks", [])[:3]},
            ))
        return results
    except Exception as e:
        log.debug("papers_with_code error: %s", e)
        return []


async def fetch_github(query: str, limit: int = 6, **_) -> list[dict]:
    token = _key("GITHUB_TOKEN")
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://api.github.com/search/repositories",
                params={"q": f"{query} language:python", "sort": "stars",
                        "order": "desc", "per_page": limit},
                headers=headers,
                timeout=_timeout(500),
            ) as r:
                data = await r.json()
        results = []
        for repo in data.get("items", []):
            desc = repo.get("description", "") or ""
            results.append(_doc(
                "github", str(repo.get("id", "")),
                repo.get("full_name", ""), desc[:400],
                repo.get("html_url", ""),
                {"stars": repo.get("stargazers_count", 0),
                 "language": repo.get("language", ""),
                 "topics": repo.get("topics", [])[:5]},
            ))
        return results
    except Exception as e:
        log.debug("github error: %s", e)
        return []


async def fetch_huggingface(query: str, limit: int = 5, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://huggingface.co/api/datasets",
                params={
                    "search": query,
                    "limit": limit,
                    "sort": "downloads",
                    "direction": "-1",
                },
                timeout=_timeout(700),
            ) as r:
                data = await r.json()
        results = []
        for ds in data or []:
            dataset_id = ds.get("id", "")
            results.append(_doc(
                "huggingface",
                dataset_id,
                dataset_id,
                (ds.get("description") or "")[:500],
                f"https://huggingface.co/datasets/{dataset_id}" if dataset_id else "",
                {"downloads": ds.get("downloads", 0)},
            ))
        return results
    except Exception as e:
        log.debug("huggingface error: %s", e)
        return []


async def fetch_software_heritage(query: str, limit: int = 5, **_) -> list[dict]:
    """Search archived code origins in Software Heritage."""
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://archive.softwareheritage.org/api/1/origin/search/" + quote(query) + "/",
                params={"limit": limit},
                timeout=_timeout(900),
            ) as r:
                data = await r.json()
        results = []
        for item in data:
            url = item.get("url", "")
            results.append(_doc(
                "software_heritage",
                url or item.get("origin_visits_url", ""),
                url,
                "Archived software origin indexed by Software Heritage.",
                item.get("origin_visits_url", "") or url,
                {"visit_url": item.get("origin_visits_url", "")},
            ))
        return results
    except Exception as e:
        log.debug("software_heritage error: %s", e)
        return []


async def fetch_pypi(query: str, limit: int = 5, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                f"https://pypi.org/search/",
                params={"q": query, "o": "", "c": ""},
                timeout=_timeout(400),
            ) as r:
                html = await r.text()
        # Simple HTML scrape — PyPI doesn't have a search JSON API
        import re
        packages = re.findall(
            r'<a class="package-snippet"[^>]*href="(/project/[^/"]+/)"',
            html,
        )[:limit]
        results = []
        for pkg_path in packages:
            pkg_name = pkg_path.strip("/").split("/")[-1]
            async with aiohttp.ClientSession() as s:
                async with s.get(
                    f"https://pypi.org/pypi/{pkg_name}/json",
                    timeout=_timeout(300),
                ) as r:
                    if r.status == 200:
                        pkg_data = await r.json()
                        info = pkg_data.get("info", {})
                        results.append(_doc(
                            "pypi", pkg_name,
                            f"{pkg_name} (PyPI package)",
                            info.get("summary", "")[:400],
                            f"https://pypi.org/project/{pkg_name}/",
                            {"version": info.get("version", ""),
                             "downloads": "see stats.pepy.tech"},
                        ))
        return results
    except Exception as e:
        log.debug("pypi error: %s", e)
        return []


# ═══════════════════════════════════════════════════════════════════════════════
# MATH
# ═══════════════════════════════════════════════════════════════════════════════

async def fetch_oeis(query: str, limit: int = 5, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://oeis.org/search",
                params={"q": query, "fmt": "json", "n": limit},
                timeout=_timeout(600),
            ) as r:
                data = await r.json()
        results = []
        for seq in (data.get("results") or []):
            name   = (seq.get("name") or [seq.get("id", "")])[0]
            seqnum = seq.get("number", "")
            values = ", ".join(str(v) for v in (seq.get("values") or [])[:10])
            body   = f"Sequence: {values}\n{name}"
            results.append(_doc(
                "oeis", str(seqnum), f"OEIS A{seqnum:06d}", body,
                f"https://oeis.org/A{seqnum:06d}",
                {"formula": str((seq.get("formula") or [""])[0])[:200]},
            ))
        return results
    except Exception as e:
        log.debug("oeis error: %s", e)
        return []


async def fetch_wolfram(query: str, **_) -> list[dict]:
    app_id = _key("WOLFRAM_APP_ID")
    if not app_id:
        return []
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://api.wolframalpha.com/v2/query",
                params={
                    "input": query, "appid": app_id,
                    "output": "JSON", "format": "plaintext",
                    "units": "metric",
                },
                timeout=_timeout(1000),
            ) as r:
                data = await r.json()
        pods   = data.get("queryresult", {}).get("pods", [])
        parts  = []
        for pod in pods[:4]:
            title   = pod.get("title", "")
            subpods = pod.get("subpods", [])
            for sp in subpods:
                text = sp.get("plaintext", "").strip()
                if text:
                    parts.append(f"**{title}**: {text}")
        if not parts:
            return []
        return [_doc(
            "wolfram", query[:60], "Wolfram Alpha",
            "\n".join(parts), f"https://www.wolframalpha.com/input?i={query[:60]}",
        )]
    except Exception as e:
        log.debug("wolfram error: %s", e)
        return []


async def fetch_zbmath(query: str, limit: int = 5, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://api.zbmath.org/v1/document/_search",
                params={"q": query, "limit": limit},
                timeout=_timeout(600),
            ) as r:
                data = await r.json()
        results = []
        for doc in data.get("result", {}).get("hits", []):
            results.append(_doc(
                "zbmath", str(doc.get("id", "")),
                doc.get("title", {}).get("text", ""),
                doc.get("abstract", "")[:600],
                f"https://zbmath.org/{doc.get('id','')}",
                {"msc": doc.get("msc_classification", [])[:3]},
            ))
        return results
    except Exception as e:
        log.debug("zbmath error: %s", e)
        return []


# ═══════════════════════════════════════════════════════════════════════════════
# SCIENCE DATA
# ═══════════════════════════════════════════════════════════════════════════════

async def fetch_zenodo(query: str, limit: int = 6, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://zenodo.org/api/records",
                params={"q": query, "sort": "mostrecent",
                        "size": limit, "type": "dataset,software,publication"},
                timeout=_timeout(600),
            ) as r:
                data = await r.json()
        results = []
        for hit in data.get("hits", {}).get("hits", []):
            meta    = hit.get("metadata", {})
            doi     = hit.get("doi", "")
            desc    = meta.get("description", "")[:500]
            # strip HTML tags
            import re
            desc = re.sub(r"<[^>]+>", "", desc)
            results.append(_doc(
                "zenodo", str(hit.get("id", "")),
                meta.get("title", ""), desc,
                f"https://doi.org/{doi}" if doi else f"https://zenodo.org/record/{hit.get('id','')}",
                {"resource_type": meta.get("resource_type", {}).get("type", ""),
                 "doi": doi},
            ))
        return results
    except Exception as e:
        log.debug("zenodo error: %s", e)
        return []


async def fetch_pubchem(query: str, limit: int = 5, **_) -> list[dict]:
    try:
        # First: name → CID
        async with aiohttp.ClientSession() as s:
            async with s.get(
                f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/{query}/JSON",
                timeout=_timeout(500),
            ) as r:
                if r.status != 200:
                    return []
                data = await r.json()
        compounds = data.get("PC_Compounds", [])[:limit]
        results = []
        for c in compounds:
            cid  = c.get("id", {}).get("id", {}).get("cid", "")
            # Get description
            iupac = next(
                (p.get("value", {}).get("sval", "")
                 for p in c.get("props", [])
                 if p.get("urn", {}).get("label") == "IUPAC Name"),
                str(cid),
            )
            results.append(_doc(
                "pubchem", str(cid), f"PubChem CID {cid}",
                f"IUPAC: {iupac}",
                f"https://pubchem.ncbi.nlm.nih.gov/compound/{cid}",
                {"cid": cid},
            ))
        return results
    except Exception as e:
        log.debug("pubchem error: %s", e)
        return []


async def fetch_ncbi(query: str, db: str = "pubmed", limit: int = 6, **_) -> list[dict]:
    """NCBI Entrez E-utilities."""
    try:
        pmids = await _pubmed_search(query, max_results=limit)
        if not pmids:
            return []
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
                params={"db": db, "id": ",".join(pmids), "retmode": "json"},
                timeout=_timeout(600),
            ) as r:
                data = await r.json()
        results = []
        uids = data.get("result", {}).get("uids", [])
        for uid in uids:
            paper = data.get("result", {}).get(uid, {})
            results.append(_doc(
                "ncbi", uid,
                paper.get("title", ""),
                paper.get("source", "") + " " + paper.get("pubdate", ""),
                f"https://pubmed.ncbi.nlm.nih.gov/{uid}/",
                {"source": paper.get("source", ""), "date": paper.get("pubdate", "")},
            ))
        return results
    except Exception as e:
        log.debug("ncbi error: %s", e)
        return []


# ═══════════════════════════════════════════════════════════════════════════════
# ONTOLOGY / KNOWLEDGE GRAPH
# ═══════════════════════════════════════════════════════════════════════════════

async def fetch_conceptnet(query: str, limit: int = 15, **_) -> list[dict]:
    """
    ConceptNet — 21M commonsense relations.
    Returns structured relations: X → [relation] → Y.
    """
    node = "/c/en/" + query.lower().replace(" ", "_").split("?")[0][:60]
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                f"https://api.conceptnet.io{node}",
                params={"limit": limit},
                timeout=_timeout(400),
            ) as r:
                data = await r.json()
        edges = data.get("edges", [])
        if not edges:
            return []
        relations = []
        for edge in edges:
            start  = edge.get("start", {}).get("label", "")
            rel    = edge.get("rel", {}).get("label", "")
            end    = edge.get("end", {}).get("label", "")
            weight = edge.get("weight", 0)
            if weight > 0.5 and start and end:
                relations.append(f"[{rel}] {start} → {end}")
        if not relations:
            return []
        return [_doc(
            "conceptnet", node,
            f"ConceptNet: {query}",
            "\n".join(relations[:20]),
            f"https://conceptnet.io{node}",
        )]
    except Exception as e:
        log.debug("conceptnet error: %s", e)
        return []


async def fetch_dbpedia(query: str, limit: int = 5, **_) -> list[dict]:
    """DBpedia SPARQL — structured Wikipedia as RDF."""
    sparql = f"""
    SELECT DISTINCT ?entity ?label ?abstract WHERE {{
      ?entity a owl:Thing ;
              rdfs:label ?label ;
              dbo:abstract ?abstract .
      FILTER(LANG(?label) = 'en' && LANG(?abstract) = 'en')
      FILTER(CONTAINS(LCASE(?label), "{query.lower()[:40]}"))
    }} LIMIT {limit}
    """
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://dbpedia.org/sparql",
                params={"query": sparql, "format": "application/json"},
                headers={"Accept": "application/json"},
                timeout=_timeout(800),
            ) as r:
                data = await r.json()
        results = []
        for binding in data.get("results", {}).get("bindings", []):
            entity   = binding.get("entity",   {}).get("value", "")
            label    = binding.get("label",    {}).get("value", "")
            abstract = binding.get("abstract", {}).get("value", "")[:600]
            results.append(_doc(
                "dbpedia", entity, label, abstract, entity,
                {"entity_uri": entity},
            ))
        return results
    except Exception as e:
        log.debug("dbpedia error: %s", e)
        return []


# ═══════════════════════════════════════════════════════════════════════════════
# ECONOMICS
# ═══════════════════════════════════════════════════════════════════════════════

async def fetch_fred(query: str, limit: int = 5, **_) -> list[dict]:
    api_key = _key("FRED_API_KEY")
    if not api_key:
        return []
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://api.stlouisfed.org/fred/series/search",
                params={
                    "search_text": query, "api_key": api_key,
                    "file_type": "json", "limit": limit,
                    "order_by": "popularity",
                },
                timeout=_timeout(500),
            ) as r:
                data = await r.json()
        results = []
        for series in data.get("seriess", []):
            results.append(_doc(
                "fred", series.get("id", ""),
                series.get("title", ""),
                f"{series.get('notes', '')[:400]} | Units: {series.get('units_short','')} | Freq: {series.get('frequency_short','')}",
                f"https://fred.stlouisfed.org/series/{series.get('id','')}",
                {"series_id": series.get("id", ""),
                 "frequency": series.get("frequency_short", ""),
                 "last_updated": series.get("last_updated", "")},
            ))
        return results
    except Exception as e:
        log.debug("fred error: %s", e)
        return []


async def fetch_world_bank(query: str, limit: int = 5, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://api.worldbank.org/v2/indicator",
                params={
                    "format": "json", "per_page": limit,
                    "source": "2", "mrv": "5",  # most recent 5 values
                    # World Bank doesn't support text search in indicator endpoint
                    # Use the topic search instead
                },
                timeout=_timeout(600),
            ) as r:
                data = await r.json()
        # Fallback: search indicator descriptions
        async with aiohttp.ClientSession() as s:
            async with s.get(
                f"https://search.worldbank.org/api/v2/wds",
                params={
                    "format": "json", "qterm": query,
                    "rows": limit, "fl": "id,strdate,docdt,count,display_title,abstracts",
                },
                timeout=_timeout(600),
            ) as r:
                data = await r.json()
        results = []
        for doc in data.get("documents", {}).get("rows", []):
            results.append(_doc(
                "world_bank", doc.get("id", ""),
                doc.get("display_title", ""),
                doc.get("abstracts", {}).get("cdata", "")[:500],
                f"https://documents.worldbank.org/en/publication/documents-reports/documentdetail/{doc.get('id','')}",
            ))
        return results
    except Exception as e:
        log.debug("world_bank error: %s", e)
        return []


async def fetch_nasa_ads(query: str, limit: int = 8, **_) -> list[dict]:
    api_key = _key("NASA_ADS_KEY")
    if not api_key:
        return []
    try:
        async with aiohttp.ClientSession(headers={
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "Jarvis/1.0 (research assistant)",
        }) as s:
            async with s.get(
                "https://api.adsabs.harvard.edu/v1/search/query",
                params={
                    "q": query,
                    "rows": limit,
                    "fl": "bibcode,title,abstract,year,author,citation_count",
                    "sort": "score desc",
                },
                timeout=_timeout(700),
            ) as r:
                data = await r.json(content_type=None)
        results = []
        for item in data.get("response", {}).get("docs", []) or []:
            title_field = item.get("title", [])
            title = " ".join(title_field[:1]) if isinstance(title_field, list) else str(title_field or "")
            bibcode = str(item.get("bibcode", ""))
            results.append(_doc(
                "nasa_ads",
                bibcode,
                title,
                str(item.get("abstract", ""))[:700],
                f"https://ui.adsabs.harvard.edu/abs/{quote(bibcode)}/abstract" if bibcode else "",
                {
                    "year": item.get("year"),
                    "authors": item.get("author", [])[:5] if isinstance(item.get("author"), list) else [],
                    "citations": item.get("citation_count", 0),
                },
            ))
        return results
    except Exception as e:
        log.debug("nasa_ads error: %s", e)
        return []


def _sec_headers() -> dict[str, str]:
    return {
        "User-Agent": "Jarvis/1.0 research assistant (local@jarvis.invalid)",
        "Accept-Encoding": "gzip, deflate",
    }


async def fetch_sec_edgar(query: str, limit: int = 5, **_) -> list[dict]:
    q = query.lower().strip()
    if not q:
        return []
    try:
        async with aiohttp.ClientSession(headers=_sec_headers()) as s:
            async with s.get(
                "https://www.sec.gov/files/company_tickers.json",
                timeout=_timeout(1200),
            ) as r:
                companies = await r.json(content_type=None)

            matches = []
            for item in (companies or {}).values():
                company = str(item.get("title", ""))
                ticker = str(item.get("ticker", ""))
                if not company or not ticker:
                    continue
                company_l = company.lower()
                ticker_l = ticker.lower()
                if q == ticker_l:
                    score = 0
                elif q in company_l:
                    score = 1
                elif ticker_l in q.split():
                    score = 2
                else:
                    continue
                matches.append((score, company, ticker, int(item.get("cik_str", 0) or 0)))

            matches.sort(key=lambda row: (row[0], len(row[1])))
            results = []
            for _, company, ticker, cik in matches[:3]:
                cik_padded = f"{cik:010d}"
                async with s.get(
                    f"https://data.sec.gov/submissions/CIK{cik_padded}.json",
                    timeout=_timeout(1200),
                ) as r:
                    submission = await r.json(content_type=None)

                recent = submission.get("filings", {}).get("recent", {})
                forms = recent.get("form", []) or []
                dates = recent.get("filingDate", []) or []
                accessions = recent.get("accessionNumber", []) or []
                primary_docs = recent.get("primaryDocument", []) or []
                descriptions = recent.get("primaryDocDescription", []) or []

                for idx, form in enumerate(forms[:limit]):
                    accession = str(accessions[idx]) if idx < len(accessions) else ""
                    primary_doc = str(primary_docs[idx]) if idx < len(primary_docs) else ""
                    filing_date = str(dates[idx]) if idx < len(dates) else ""
                    description = str(descriptions[idx]) if idx < len(descriptions) else ""
                    accession_clean = accession.replace("-", "")
                    filing_url = ""
                    if accession_clean and primary_doc:
                        filing_url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession_clean}/{primary_doc}"
                    results.append(_doc(
                        "sec_edgar",
                        accession or f"{ticker}-{idx}",
                        f"{company} {form}",
                        f"{description[:400]} Filed {filing_date}. Ticker {ticker}.",
                        filing_url,
                        {
                            "ticker": ticker,
                            "form": form,
                            "year": filing_date[:4] if filing_date else "",
                            "filing_date": filing_date,
                        },
                    ))
                    if len(results) >= limit:
                        return results[:limit]
            return results[:limit]
    except Exception as e:
        log.debug("sec_edgar error: %s", e)
        return []


# ═══════════════════════════════════════════════════════════════════════════════
# BOOKS / REFERENCE
# ═══════════════════════════════════════════════════════════════════════════════

async def fetch_wikipedia(query: str, limit: int = 3, **_) -> list[dict]:
    """Wikipedia summary API — fast, always available."""
    try:
        results = []
        # Search first
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://en.wikipedia.org/api/rest_v1/page/summary/" +
                query.replace(" ", "_")[:100],
                timeout=_timeout(400),
            ) as r:
                if r.status == 200:
                    data = await r.json()
                    results.append(_doc(
                        "wikipedia", data.get("pageid", query),
                        data.get("title", ""),
                        data.get("extract", "")[:800],
                        data.get("content_urls", {}).get("desktop", {}).get("page", ""),
                    ))
        if not results:
            # Fallback: search API
            async with aiohttp.ClientSession() as s:
                async with s.get(
                    "https://en.wikipedia.org/w/api.php",
                    params={"action": "query", "list": "search", "srsearch": query,
                            "srlimit": limit, "format": "json"},
                    timeout=_timeout(400),
                ) as r:
                    data = await r.json()
            for item in data.get("query", {}).get("search", []):
                title   = item.get("title", "")
                snippet = item.get("snippet", "").replace("<span class=\"searchmatch\">", "").replace("</span>", "")
                results.append(_doc(
                    "wikipedia", str(item.get("pageid", "")),
                    title, snippet[:400],
                    f"https://en.wikipedia.org/wiki/{title.replace(' ','_')}",
                ))
        return results
    except Exception as e:
        log.debug("wikipedia error: %s", e)
        return []


async def fetch_newsapi(query: str, limit: int = 5, **_) -> list[dict]:
    api_key = _key("NEWSAPI_KEY")
    if not api_key:
        return []
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://newsapi.org/v2/everything",
                params={
                    "q": query, "pageSize": limit,
                    "sortBy": "publishedAt", "language": "en",
                },
                headers={"X-Api-Key": api_key},
                timeout=_timeout(500),
            ) as r:
                data = await r.json()
        results = []
        for article in data.get("articles", []):
            results.append(_doc(
                "newsapi", article.get("url", "")[:80],
                article.get("title", ""),
                article.get("description", "")[:400] or article.get("content", "")[:400],
                article.get("url", ""),
                {"source": article.get("source", {}).get("name", ""),
                 "published": article.get("publishedAt", "")[:10]},
            ))
        return results
    except Exception as e:
        log.debug("newsapi error: %s", e)
        return []


async def fetch_gdelt(query: str, limit: int = 8, **_) -> list[dict]:
    """GDELT Doc 2.0 search for recent news/event coverage."""
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://api.gdeltproject.org/api/v2/doc/doc",
                params={
                    "query": query,
                    "mode": "ArtList",
                    "maxrecords": limit,
                    "sort": "DateDesc",
                    "format": "json",
                },
                timeout=_timeout(900),
            ) as r:
                data = await r.json(content_type=None)
        results = []
        for article in data.get("articles", []) or []:
            results.append(_doc(
                "gdelt",
                article.get("url", "")[:100],
                article.get("title", ""),
                (article.get("seendate", "") or "")[:64],
                article.get("url", ""),
                {
                    "domain": article.get("domain", ""),
                    "language": article.get("language", ""),
                    "source_country": article.get("sourcecountry", ""),
                },
            ))
        return results
    except Exception as e:
        log.debug("gdelt error: %s", e)
        return []


async def fetch_uspto(query: str, limit: int = 5, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://developer.uspto.gov/ibd-api/v1/application/publications",
                params={
                    "searchText": query, "start": 0,
                    "rows": limit, "dateRangeFilter": "patentApplicationDate",
                },
                timeout=_timeout(700),
            ) as r:
                data = await r.json()
        results = []
        for patent in data.get("results", {}).get("patentBiblio", []):
            results.append(_doc(
                "uspto",
                patent.get("patentApplicationNumber", ""),
                patent.get("inventionTitle", ""),
                patent.get("abstractText", "")[:600],
                f"https://patents.google.com/patent/US{patent.get('patentNumber','')}",
                {"app_num": patent.get("patentApplicationNumber", ""),
                 "filing_date": patent.get("filingDate", "")},
            ))
        return results
    except Exception as e:
        log.debug("uspto error: %s", e)
        return []


async def fetch_courtlistener(query: str, limit: int = 5, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://www.courtlistener.com/api/rest/v3/search/",
                params={
                    "q": query,
                    "type": "o",
                    "page_size": limit,
                    "order_by": "score desc",
                },
                timeout=_timeout(900),
            ) as r:
                data = await r.json(content_type=None)
        results = []
        for item in data.get("results", []) or []:
            title = (
                item.get("caseName")
                or item.get("case_name")
                or item.get("caseNameFull")
                or item.get("absolute_url")
                or "CourtListener result"
            )
            absolute_url = str(item.get("absolute_url", "") or "")
            url = absolute_url if absolute_url.startswith("http") else f"https://www.courtlistener.com{absolute_url}" if absolute_url else ""
            snippet = item.get("snippet") or item.get("text") or item.get("plain_text") or ""
            filed = str(item.get("dateFiled", "") or item.get("date_filed", ""))
            results.append(_doc(
                "courtlistener",
                str(item.get("cluster_id") or item.get("id") or url),
                str(title),
                str(snippet)[:700],
                url,
                {
                    "court": item.get("court", ""),
                    "year": filed[:4],
                    "date": filed[:10],
                    "citations": item.get("citeCount", 0) or item.get("cite_count", 0),
                },
            ))
        return results
    except Exception as e:
        log.debug("courtlistener error: %s", e)
        return []


def _extract_archive_pattern(query: str) -> str:
    token = query.strip()
    if token.startswith("http://") or token.startswith("https://"):
        return token
    match = re.search(r"([a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(?:/[^\s]*)?)", token)
    if not match:
        return ""
    return match.group(1)


async def fetch_wayback_cdx(query: str, limit: int = 5, **_) -> list[dict]:
    pattern = _extract_archive_pattern(query)
    if not pattern:
        return []
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://web.archive.org/cdx/search/cdx",
                params={
                    "url": pattern,
                    "output": "json",
                    "limit": limit,
                    "fl": "timestamp,original,statuscode,mimetype",
                    "filter": "statuscode:200",
                },
                timeout=_timeout(900),
            ) as r:
                data = await r.json(content_type=None)
        rows = data[1:] if isinstance(data, list) and data else []
        results = []
        for row in rows[:limit]:
            if not isinstance(row, list) or len(row) < 4:
                continue
            timestamp, original, status, mimetype = row[:4]
            results.append(_doc(
                "wayback_cdx",
                f"{timestamp}:{original}",
                str(original),
                f"Archived snapshot {timestamp} · status {status} · {mimetype}",
                f"https://web.archive.org/web/{timestamp}/{original}",
                {
                    "timestamp": timestamp,
                    "status": status,
                    "mimetype": mimetype,
                    "year": str(timestamp)[:4],
                },
            ))
        return results
    except Exception as e:
        log.debug("wayback_cdx error: %s", e)
        return []


# ═══════════════════════════════════════════════════════════════════════════════
# INGEST (nightly batch)
# ═══════════════════════════════════════════════════════════════════════════════

async def ingest_biorxiv_feed(query: str = "", **_) -> list[dict]:
    """Fetch recent bioRxiv papers for ingestion."""
    return await fetch_biorxiv(query or "neuroscience EEG brain", limit=20)


async def ingest_common_crawl(query: str = "", **_) -> list[dict]:
    """Targeted Common Crawl ingest via the shared news ingest helper."""
    del query
    from pipeline.sources.news_ingest import fetch_cc_news_docs

    return await fetch_cc_news_docs(fetch_full_text=True)


async def fetch_common_crawl(query: str, limit: int = 8, domains: list[str] | None = None, **kwargs) -> list[dict]:
    """
    Query-time Common Crawl / web-index style retrieval.

    The underlying Common Crawl helper is domain-oriented, so we keep this
    source free-tier friendly by sampling a small, relevant domain set and
    re-ranking by query overlap.
    """
    try:
        from config import CC_DOMAINS
        from pipeline.sources.news_ingest import fetch_cc_news_docs

        cache_key = _cache_key("common_crawl", query, tuple(domains or []), limit)
        cached = _cache_get(_CC_RESULT_CACHE, cache_key)
        if isinstance(cached, list):
            return [dict(doc, metadata=dict(doc.get("metadata", {}) or {})) for doc in cached]

        query_profile = kwargs.get("query_profile") or {}
        target_domains = list(domains or query_profile.get("crawl_domains", []) or query_profile.get("domains", []) or [])
        normalized_domains: list[str] = []
        for domain in target_domains:
            text = str(getattr(domain, "value", domain) or "").strip()
            if not text:
                continue
            if text.startswith("Domain."):
                text = text.split(".", 1)[-1].lower()
            normalized_domains.append(text)
        target_domains = normalized_domains
        if not target_domains:
            target_domains = list(CC_DOMAINS[:4])

        per_domain = max(1, min(4, limit // max(1, len(target_domains)) + 1))
        docs = await fetch_cc_news_docs(
            domains=target_domains,
            max_per_domain=per_domain,
            fetch_full_text=True,
        )
        if query:
            docs = [
                doc
                for doc in docs
                if _query_overlap_score(query, f"{doc.get('title', '')} {doc.get('text', '')}") > 0.0
            ]
        if not docs:
            return []

        docs.sort(
            key=lambda doc: (
                -_query_overlap_score(query, f"{doc.get('title', '')} {doc.get('text', '')}"),
                -len(str(doc.get("text", ""))),
            )
        )
        ranked = docs[:limit]
        _cache_set(_CC_RESULT_CACHE, cache_key, ranked, ttl_s=600.0)
        return [dict(doc, metadata=dict(doc.get("metadata", {}) or {})) for doc in ranked]
    except Exception as e:
        log.debug("common_crawl_web error: %s", e)
        return []


async def ingest_pwc_bulk(query: str = "", **_) -> list[dict]:
    """
    Papers With Code daily JSON bulk download.
    Returns list of paper dicts for KB ingestion.
    """
    try:
        # PWC provides a bulk JSON — we fetch metadata (not full text)
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://paperswithcode.com/api/v1/papers/",
                params={"items_per_page": 50, "ordering": "-published"},
                timeout=_timeout(2000),
            ) as r:
                data = await r.json()
        results = []
        for p in data.get("results", []):
            abstract = p.get("abstract", "")[:800]
            if not abstract:
                continue
            results.append(_doc(
                "pwc_bulk", p.get("id", ""),
                p.get("title", ""), abstract,
                p.get("url_abs", ""),
                {"github": p.get("repository", {}).get("url", "") if p.get("repository") else "",
                 "tasks": [t.get("name", "") for t in (p.get("tasks") or [])[:3]]},
            ))
        return results
    except Exception as e:
        log.debug("pwc_bulk error: %s", e)
        return []


# ── Helper ─────────────────────────────────────────────────────────────────────

def _reconstruct_abstract(inverted_index: dict) -> str:
    if not inverted_index:
        return ""
    positions: dict[int, str] = {}
    for word, indices in inverted_index.items():
        for idx in indices:
            positions[idx] = word
    return " ".join(positions[i] for i in sorted(positions.keys()))[:600]


# ══════════════════════════════════════════════════════════════════════════════
# NEW SOURCES — Phase 2 expansion
# ══════════════════════════════════════════════════════════════════════════════

# ── Hacker News (Algolia API — free, no key) ──────────────────────────────────
async def fetch_hacker_news(query: str, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://hn.algolia.com/api/v1/search",
                params={"query": query, "tags": "story", "hitsPerPage": 10},
                timeout=_timeout(1500),
            ) as r:
                data = await r.json()
        results = []
        for hit in data.get("hits", []):
            title = hit.get("title", "")
            url   = hit.get("url", f"https://news.ycombinator.com/item?id={hit.get('objectID','')}")
            text  = hit.get("story_text") or title
            if text:
                results.append(_doc("hacker_news", hit.get("objectID", ""), title,
                                    text[:600], url, {"points": hit.get("points", 0),
                                                      "year": str(hit.get("created_at",""))[:4]}))
        return results
    except Exception as e:
        log.debug("hacker_news error: %s", e); return []


# ── Wikidata (SPARQL — free, no key) ─────────────────────────────────────────
async def fetch_wikidata(query: str, **_) -> list[dict]:
    """Search Wikidata entities using the full-text search API."""
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://www.wikidata.org/w/api.php",
                params={"action": "wbsearchentities", "search": query,
                        "language": "en", "limit": 10, "format": "json",
                        "type": "item"},
                headers={"User-Agent": "Jarvis/1.0 (personal research assistant)"},
                timeout=_timeout(2000),
            ) as r:
                data = await r.json()
        results = []
        for item in data.get("search", []):
            qid   = item.get("id", "")
            label = item.get("label", "")
            desc  = item.get("description", "")
            url   = f"https://www.wikidata.org/wiki/{qid}"
            if label and desc:
                results.append(_doc("wikidata", qid, label, desc, url, {"qid": qid}))
        return results
    except Exception as e:
        log.debug("wikidata error: %s", e); return []


# ── Stack Overflow (Stack Exchange API — free, no key needed) ─────────────────
async def fetch_stack_overflow(query: str, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://api.stackexchange.com/2.3/search/advanced",
                params={"q": query, "site": "stackoverflow", "pagesize": 8,
                        "order": "desc", "sort": "relevance",
                        "filter": "withbody"},
                timeout=_timeout(2000),
            ) as r:
                data = await r.json()
        results = []
        for item in data.get("items", []):
            if not item.get("is_answered"):
                continue
            title = item.get("title", "")
            body  = item.get("body", "")[:600]
            link  = item.get("link", "")
            score = item.get("score", 0)
            results.append(_doc("stack_overflow", str(item.get("question_id", "")),
                                title, body, link, {"score": score, "source": "Stack Overflow"}))
        return results
    except Exception as e:
        log.debug("stack_overflow error: %s", e); return []


# ── OpenTargets (GraphQL — free, no key) ──────────────────────────────────────
async def fetch_opentargets(query: str, **_) -> list[dict]:
    """Search OpenTargets for drug targets and disease associations."""
    gql = """
    query targetSearch($q: String!) {
      search(queryString: $q, entityNames: ["target", "disease"], page: {index: 0, size: 6}) {
        hits { id name entity highlights }
      }
    }
    """
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(
                "https://api.platform.opentargets.org/api/v4/graphql",
                json={"query": gql, "variables": {"q": query}},
                timeout=_timeout(2500),
            ) as r:
                data = await r.json()
        results = []
        for hit in (data.get("data", {}).get("search", {}).get("hits") or []):
            eid    = hit.get("id", "")
            name   = hit.get("name", "")
            entity = hit.get("entity", "")
            desc   = "; ".join(hit.get("highlights", []))[:400] or name
            url    = f"https://platform.opentargets.org/{entity}/{eid}"
            if name:
                results.append(_doc("opentargets", eid, name, desc, url,
                                    {"entity_type": entity}))
        return results
    except Exception as e:
        log.debug("opentargets error: %s", e); return []


# ── KEGG Pathways (REST — free) ───────────────────────────────────────────────
async def fetch_kegg(query: str, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                f"https://rest.kegg.jp/find/pathway/{query.replace(' ', '%20')}",
                timeout=_timeout(2000),
            ) as r:
                text = await r.text()
        results = []
        for line in text.strip().split("\n")[:10]:
            if "\t" not in line:
                continue
            pid, name = line.split("\t", 1)
            url = f"https://www.kegg.jp/pathway/{pid.split(':')[-1]}"
            results.append(_doc("kegg", pid, name, f"KEGG Pathway: {name}", url,
                                {"pathway_id": pid}))
        return results
    except Exception as e:
        log.debug("kegg error: %s", e); return []


# ── RCSB PDB (REST — free) ────────────────────────────────────────────────────
async def fetch_rcsb_pdb(query: str, **_) -> list[dict]:
    try:
        payload = {
            "query": {"type": "terminal", "service": "full_text",
                      "parameters": {"value": query}},
            "return_type": "entry",
            "request_options": {"paginate": {"start": 0, "rows": 8}},
        }
        async with aiohttp.ClientSession() as s:
            async with s.post(
                "https://search.rcsb.org/rcsbsearch/v2/query",
                json=payload, timeout=_timeout(2000),
            ) as r:
                data = await r.json()
        results = []
        for entry in (data.get("result_set") or []):
            pdb_id = entry.get("identifier", "")
            if pdb_id:
                results.append(_doc("rcsb_pdb", pdb_id,
                                    f"PDB: {pdb_id}",
                                    f"Protein structure {pdb_id} from RCSB PDB",
                                    f"https://www.rcsb.org/structure/{pdb_id}",
                                    {"pdb_id": pdb_id}))
        return results
    except Exception as e:
        log.debug("rcsb_pdb error: %s", e); return []


# ── IMF Data API (free, no key) ───────────────────────────────────────────────
async def fetch_imf_data(query: str, **_) -> list[dict]:
    """Fetch IMF DataMapper data series relevant to the query."""
    try:
        # IMF DataMapper metadata endpoint
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://www.imf.org/external/datamapper/api/v1/indicators",
                timeout=_timeout(2500),
            ) as r:
                data = await r.json()
        q_lower = query.lower()
        results = []
        for indicator_id, meta in list(data.get("indicators", {}).items())[:50]:
            label = meta.get("label", "")
            desc  = meta.get("description", label)
            if any(word in label.lower() or word in desc.lower()
                   for word in q_lower.split()[:4]):
                url = f"https://www.imf.org/external/datamapper/{indicator_id}"
                results.append(_doc("imf_data", indicator_id, label, desc[:400], url,
                                    {"source": "IMF"}))
                if len(results) >= 6:
                    break
        return results
    except Exception as e:
        log.debug("imf_data error: %s", e); return []


# ── NOAA Climate Data (CDO API — free, key from environment) ──────────────────
async def fetch_noaa_climate(query: str, **_) -> list[dict]:
    key = _key("NOAA_KEY")
    if not key:
        return []
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://www.ncdc.noaa.gov/cdo-web/api/v2/datasets",
                params={"limit": 8},
                headers={"token": key},
                timeout=_timeout(2000),
            ) as r:
                data = await r.json()
        results = []
        for ds in data.get("results", []):
            name = ds.get("name", "")
            uid  = ds.get("id", "")
            if any(w in name.lower() for w in query.lower().split()[:3]):
                results.append(_doc("noaa_climate", uid, name,
                                    f"NOAA dataset: {name} (minDate: {ds.get('mindate','')}, maxDate: {ds.get('maxdate','')})",
                                    f"https://www.ncdc.noaa.gov/cdo-web/datasets/{uid}/locations",
                                    {"source": "NOAA"}))
        return results
    except Exception as e:
        log.debug("noaa_climate error: %s", e); return []


# ── GovTrack (Congress tracker — free, no key) ───────────────────────────────
async def fetch_govtrack(query: str, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://www.govtrack.us/api/v2/bill",
                params={"q": query, "limit": 8, "order_by": "-current_status_date"},
                timeout=_timeout(2000),
            ) as r:
                data = await r.json()
        results = []
        for bill in data.get("objects", []):
            title = bill.get("title_without_number", bill.get("title", ""))
            uid   = str(bill.get("id", ""))
            link  = f"https://www.govtrack.us/congress/bills/{bill.get('congress','')}/{bill.get('bill_type','')}{bill.get('number','')}"
            status = bill.get("current_status_label", "")
            results.append(_doc("govtrack", uid, title,
                                f"{title}. Status: {status}", link,
                                {"congress": bill.get("congress"), "source": "GovTrack"}))
        return results
    except Exception as e:
        log.debug("govtrack error: %s", e); return []


# ── YouTube Transcripts (yt-dlp / youtube-transcript-api — optional) ─────────
async def fetch_youtube_transcripts(query: str, **_) -> list[dict]:
    """
    Requires: pip install youtube-search-python youtube-transcript-api
    Falls back silently if not installed.
    """
    try:
        from youtubesearchpython import VideosSearch          # type: ignore
        from youtube_transcript_api import YouTubeTranscriptApi  # type: ignore
        import asyncio

        loop = asyncio.get_event_loop()
        search = VideosSearch(query, limit=5)
        res_data = await loop.run_in_executor(None, search.getNextPage)
        results = []
        for vid in (res_data or {}).get("result", []):
            vid_id   = vid.get("id", "")
            title    = vid.get("title", "")
            channel  = vid.get("channel", {}).get("name", "")
            pub_date = vid.get("publishedTime", "")
            try:
                transcript = await loop.run_in_executor(
                    None, YouTubeTranscriptApi.get_transcript, vid_id)
                text = " ".join(seg["text"] for seg in transcript[:60])[:1200]
            except Exception:
                text = title
            results.append(_doc("youtube_transcripts", vid_id, title, text,
                                f"https://youtube.com/watch?v={vid_id}",
                                {"channel": channel, "published": pub_date}))
        return results
    except ImportError:
        return []
    except Exception as e:
        log.debug("youtube_transcripts error: %s", e); return []


# ── Wikisource (MediaWiki API — free, no key) ─────────────────────────────────
async def fetch_wikisource(query: str, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://en.wikisource.org/w/api.php",
                params={"action": "query", "list": "search", "srsearch": query,
                        "srlimit": 6, "format": "json",
                        "srprop": "snippet|titlesnippet"},
                headers={"User-Agent": "Jarvis/1.0"},
                timeout=_timeout(2000),
            ) as r:
                data = await r.json()
        results = []
        for item in data.get("query", {}).get("search", []):
            title   = item.get("title", "")
            snippet = item.get("snippet", "").replace("<span class=\"searchmatch\">", "").replace("</span>", "")
            page_id = str(item.get("pageid", ""))
            url     = f"https://en.wikisource.org/wiki/{title.replace(' ', '_')}"
            results.append(_doc("wikisource", page_id, title, snippet[:600], url, {}))
        return results
    except Exception as e:
        log.debug("wikisource error: %s", e); return []


# ── Library of Congress (free, key from environment) ─────────────────────────
async def fetch_library_of_congress(query: str, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://www.loc.gov/search/",
                params={"q": query, "fo": "json", "c": 8},
                headers={"User-Agent": "Jarvis/1.0"},
                timeout=_timeout(2500),
            ) as r:
                data = await r.json()
        results = []
        for item in data.get("results", []):
            title  = item.get("title", "")
            desc   = item.get("description", [""])[0] if item.get("description") else ""
            url    = item.get("url", "")
            uid    = item.get("id", url)
            date   = item.get("date", "")
            if title:
                results.append(_doc("library_of_congress", uid, title,
                                    desc[:600] or title, url,
                                    {"year": date[:4], "source": "Library of Congress"}))
        return results
    except Exception as e:
        log.debug("library_of_congress error: %s", e); return []


# ── ProofWiki (MediaWiki scrape — free) ───────────────────────────────────────
async def fetch_proofwiki(query: str, **_) -> list[dict]:
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://proofwiki.org/w/api.php",
                params={"action": "query", "list": "search", "srsearch": query,
                        "srlimit": 6, "format": "json"},
                headers={"User-Agent": "Jarvis/1.0"},
                timeout=_timeout(2000),
            ) as r:
                data = await r.json()
        results = []
        for item in data.get("query", {}).get("search", []):
            title   = item.get("title", "")
            snippet = item.get("snippet", "").replace("<span class=\"searchmatch\">", "").replace("</span>", "")
            url     = f"https://proofwiki.org/wiki/{title.replace(' ', '_')}"
            results.append(_doc("proofwiki", str(item.get("pageid","")),
                                title, snippet[:600] or title, url, {}))
        return results
    except Exception as e:
        log.debug("proofwiki error: %s", e); return []


# ── Reddit (PRAW / JSON API — optional auth) ──────────────────────────────────
async def fetch_reddit(query: str, **_) -> list[dict]:
    """Uses Reddit's public JSON search (no key needed for public posts)."""
    try:
        async with aiohttp.ClientSession() as s:
            async with s.get(
                "https://www.reddit.com/search.json",
                params={"q": query, "limit": 8, "sort": "relevance", "type": "link"},
                headers={"User-Agent": "Jarvis/1.0 research-assistant"},
                timeout=_timeout(2500),
            ) as r:
                data = await r.json()
        results = []
        for post in data.get("data", {}).get("children", []):
            p     = post.get("data", {})
            title = p.get("title", "")
            body  = p.get("selftext", "")[:600]
            url   = f"https://www.reddit.com{p.get('permalink','')}"
            score = p.get("score", 0)
            sub   = p.get("subreddit", "")
            if title and score > 5:
                results.append(_doc("reddit", p.get("id",""), title,
                                    body or title, url,
                                    {"subreddit": sub, "score": score, "source": "Reddit"}))
        return results
    except Exception as e:
        log.debug("reddit error: %s", e); return []


# ─── OpenCitations COCI — 2.2B citation links, CC0, no key needed ────────────

async def fetch_opencitations_citing(doi: str, timeout_ms: int = 4000) -> list[dict]:
    """
    Forward citation lookup: find all papers that CITE the given DOI.
    Free, no key, CC0 licence. Up to 2.2B citation links.
    Returns [] on any failure — never propagates.
    """
    if not doi:
        return []
    doi_enc = quote(doi.strip(), safe="")
    url = f"https://api.opencitations.net/index/v2/citations/{doi_enc}"
    try:
        async with aiohttp.ClientSession(timeout=_timeout(timeout_ms)) as sess:
            async with sess.get(url, headers={"Accept": "application/json"}) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json(content_type=None)
        results = []
        for item in (data if isinstance(data, list) else []):
            citing_doi = item.get("citing", "")
            if not citing_doi:
                continue
            results.append(_doc(
                "opencitations", citing_doi,
                f"Citing paper: {citing_doi}",
                f"This paper cites {doi}. DOI: {citing_doi}",
                f"https://doi.org/{citing_doi}",
                {"source": "OpenCitations", "type": "citation",
                 "citing_doi": citing_doi, "cited_doi": doi},
            ))
        log.debug("OpenCitations: %d citing papers for %s", len(results), doi)
        return results
    except Exception as e:
        log.debug("opencitations citing error: %s", e)
        return []


async def fetch_opencitations_references(doi: str, timeout_ms: int = 4000) -> list[dict]:
    """
    Backward reference lookup: find what this DOI cites.
    """
    if not doi:
        return []
    doi_enc = quote(doi.strip(), safe="")
    url = f"https://api.opencitations.net/index/v2/references/{doi_enc}"
    try:
        async with aiohttp.ClientSession(timeout=_timeout(timeout_ms)) as sess:
            async with sess.get(url, headers={"Accept": "application/json"}) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json(content_type=None)
        results = []
        for item in (data if isinstance(data, list) else []):
            cited_doi = item.get("cited", "")
            if not cited_doi:
                continue
            results.append(_doc(
                "opencitations_ref", cited_doi,
                f"Referenced paper: {cited_doi}",
                f"Cited by {doi}. DOI: {cited_doi}",
                f"https://doi.org/{cited_doi}",
                {"source": "OpenCitations", "type": "reference",
                 "citing_doi": doi, "cited_doi": cited_doi},
            ))
        return results
    except Exception as e:
        log.debug("opencitations references error: %s", e)
        return []


# ─── Jina Reader — free URL → LLM-ready markdown, no key required ────────────

async def fetch_jina_url(url: str, timeout_ms: int = 8000) -> str:
    """
    Convert any URL to clean LLM-ready markdown via Jina Reader.
    Free, no key required, 10M tokens/month.
    Returns empty string on failure.
    """
    if not url:
        return ""
    jina_url = f"https://r.jina.ai/{url.strip()}"
    headers = {"Accept": "text/plain"}
    jina_key = _key("JINA_API_KEY")
    if jina_key:
        headers["Authorization"] = f"Bearer {jina_key}"
    try:
        async with aiohttp.ClientSession(timeout=_timeout(timeout_ms)) as sess:
            async with sess.get(jina_url, headers=headers) as resp:
                if resp.status != 200:
                    return ""
                return await resp.text()
    except Exception as e:
        log.debug("jina reader error for %s: %s", url, e)
        return ""


async def fetch_jina_search(query: str, timeout_ms: int = 6000) -> list[dict]:
    """
    Jina Search — free web search + content extraction in one call.
    Returns normalized docs. No key required (key gives higher rate limits).
    """
    if not query:
        return []
    search_url = f"https://s.jina.ai/?q={quote(query)}"
    headers = {"Accept": "application/json"}
    jina_key = _key("JINA_API_KEY")
    if jina_key:
        headers["Authorization"] = f"Bearer {jina_key}"
    try:
        async with aiohttp.ClientSession(timeout=_timeout(timeout_ms)) as sess:
            async with sess.get(search_url, headers=headers) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json(content_type=None)
        results = []
        for i, item in enumerate((data or {}).get("data", [])):
            title   = item.get("title", "")
            content = item.get("content", item.get("description", ""))
            url_r   = item.get("url", "")
            if not content:
                continue
            results.append(_doc(
                "jina_search", f"jina_{i}_{hash(url_r) & 0xFFFFFF}",
                title or query,
                content[:2000],
                url_r,
                {"source": "Jina Search", "type": "web", "url": url_r},
            ))
        log.debug("Jina Search: %d results for '%s'", len(results), query[:60])
        return results
    except Exception as e:
        log.debug("jina search error: %s", e)
        return []
