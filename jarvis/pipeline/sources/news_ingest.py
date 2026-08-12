"""
News ingestion utilities for the nightly pipeline.

Sources:
  - GDELT 2.0 Doc API (topic-based news)
  - Common Crawl index (targeted domains)
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import re
from typing import Iterable

import aiohttp

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from config import CC_DOMAINS, ACADEMIC_WATCHLIST

log = logging.getLogger(__name__)


def _timeout(ms: int) -> aiohttp.ClientTimeout:
    return aiohttp.ClientTimeout(total=ms / 1000)


def _strip_html(html_text: str) -> str:
    text = re.sub(r"(?is)<script.*?>.*?</script>", " ", html_text)
    text = re.sub(r"(?is)<style.*?>.*?</style>", " ", text)
    text = re.sub(r"(?is)<noscript.*?>.*?</noscript>", " ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    return html.unescape(text).strip()


def _extract_title(html_text: str) -> str:
    m = re.search(r"(?is)<title>(.*?)</title>", html_text)
    if not m:
        return ""
    title = re.sub(r"\s+", " ", m.group(1))
    return html.unescape(title).strip()


async def _fetch_url_text(session: aiohttp.ClientSession, url: str, max_chars: int = 3500) -> tuple[str, str]:
    try:
        async with session.get(url, timeout=_timeout(2500)) as r:
            if r.status != 200:
                return "", ""
            html_text = await r.text(errors="ignore")
            title = _extract_title(html_text)
            text = _strip_html(html_text)
            if len(text) > max_chars:
                text = text[:max_chars]
            return title, text
    except Exception:
        return "", ""


# -----------------------------------------------------------------------------
# GDELT 2.0 Doc API
# -----------------------------------------------------------------------------

async def fetch_gdelt_docs(
    queries: Iterable[str] | None = None,
    max_per_query: int = 8,
    timespan: str = "3d",
    fetch_full_text: bool = True,
) -> list[dict]:
    """
    Fetch recent news articles from GDELT 2.0 Doc API for given queries.
    Returns normalized docs for ingestion.
    """
    queries = list(queries or ACADEMIC_WATCHLIST[:5])
    if not queries:
        return []

    results: list[dict] = []
    async with aiohttp.ClientSession() as s:
        for q in queries:
            try:
                params = {
                    "query": q,
                    "mode": "ArtList",
                    "maxrecords": max_per_query * 2,
                    "format": "json",
                    "sort": "DateDesc",
                    "timespan": timespan,
                }
                async with s.get(
                    "https://api.gdeltproject.org/api/v2/doc/doc",
                    params=params,
                    timeout=_timeout(2500),
                ) as r:
                    data = await r.json()
                articles = data.get("articles", [])[:max_per_query]
            except Exception as e:
                log.debug("GDELT query failed (%s): %s", q, e)
                continue

            # Optional full-text fetch (limited)
            for a in articles:
                url = a.get("url", "")
                title = a.get("title", "") or ""
                text = ""
                if fetch_full_text and url:
                    t, body = await _fetch_url_text(s, url)
                    if t:
                        title = t
                    text = body
                if not text:
                    text = a.get("seendate", "") + " " + (a.get("title", "") or "")
                if not text.strip():
                    continue

                results.append({
                    "id": f"gdelt::{url[:120]}",
                    "text": f"{title}. {text}"[:4000] if title else text[:4000],
                    "metadata": {
                        "source": "gdelt",
                        "url": url,
                        "published": (a.get("seendate", "") or "")[:10],
                        "domain": a.get("domain", ""),
                        "lang": a.get("language", ""),
                        "type": "news",
                    },
                })

    return results


# -----------------------------------------------------------------------------
# Common Crawl index (targeted domains)
# -----------------------------------------------------------------------------

async def _latest_cc_index(session: aiohttp.ClientSession) -> str:
    try:
        async with session.get(
            "https://index.commoncrawl.org/collinfo.json",
            timeout=_timeout(2000),
        ) as r:
            data = await r.json()
        if not isinstance(data, list) or not data:
            return "CC-MAIN-2024-10"
        data.sort(key=lambda x: x.get("id", ""), reverse=True)
        return data[0].get("id", "CC-MAIN-2024-10")
    except Exception:
        return "CC-MAIN-2024-10"


async def _cc_domain_urls(
    session: aiohttp.ClientSession,
    index_id: str,
    domain: str,
    limit: int = 5,
) -> list[str]:
    try:
        params = {
            "url": f"{domain}/*",
            "output": "json",
            "limit": limit,
            "filter": "status:200",
        }
        async with session.get(
            f"https://index.commoncrawl.org/{index_id}-index",
            params=params,
            timeout=_timeout(2500),
        ) as r:
            text = await r.text()
        urls = []
        for line in text.splitlines():
            try:
                rec = json.loads(line)
                url = rec.get("url", "")
                if url:
                    urls.append(url)
            except Exception:
                continue
        return urls[:limit]
    except Exception:
        return []


async def fetch_cc_news_docs(
    domains: Iterable[str] | None = None,
    max_per_domain: int = 3,
    fetch_full_text: bool = True,
) -> list[dict]:
    """
    Fetch recent URLs from Common Crawl index for target domains and return docs.
    """
    domains = list(domains or CC_DOMAINS)
    if not domains:
        return []

    results: list[dict] = []
    async with aiohttp.ClientSession() as s:
        index_id = await _latest_cc_index(s)
        for domain in domains:
            urls = await _cc_domain_urls(s, index_id, domain, limit=max_per_domain)
            for url in urls:
                title = ""
                text = ""
                if fetch_full_text:
                    t, body = await _fetch_url_text(s, url)
                    title = t
                    text = body
                if not text:
                    text = url
                results.append({
                    "id": f"cc_news::{url[:120]}",
                    "text": f"{title}. {text}"[:4000] if title else text[:4000],
                    "metadata": {
                        "source": "cc_news",
                        "url": url,
                        "domain": domain,
                        "type": "news",
                        "cc_index": index_id,
                    },
                })

    return results
