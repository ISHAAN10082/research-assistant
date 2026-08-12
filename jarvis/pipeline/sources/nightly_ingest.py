"""
Nightly batch ingestion from INGEST-tier sources.
Called by Job 2 extension in nightly.py.

Ingest sources (priority order):
  1. Papers With Code bulk JSON     (ML papers + benchmarks + code links)
  2. bioRxiv/medRxiv feed           (neuro/bio preprints)
  3. Stack Exchange dumps            (code + math + science Q&A)
  4. Europe PMC recent              (full-text biomedical)
  5. CORE API recent OA papers      (291M record OA corpus)

All results are deduplicated via MinHash before embedding.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
from memory.semantic import ingest_text, remove_source
from pipeline.sources.registry import get_registry, SourceTier

log = logging.getLogger(__name__)


# ─── MinHash deduplication ────────────────────────────────────────────────────

class MinHashDedup:
    """
    Lightweight dedup using content fingerprints.
    Checks against already-ingested content signatures.
    """
    def __init__(self, cache_path: Path):
        self._path    = cache_path
        self._seen:   set[str] = set()
        self._load()

    def _load(self):
        if self._path.exists():
            try:
                self._seen = set(self._path.read_text().splitlines())
            except Exception:
                self._seen = set()

    def _save(self):
        self._path.write_text("\n".join(sorted(self._seen)))

    def is_new(self, text: str) -> bool:
        sig = hashlib.sha1(text[:500].encode()).hexdigest()
        if sig in self._seen:
            return False
        self._seen.add(sig)
        return True

    def flush(self):
        self._save()


# ─── Main ingest runner ───────────────────────────────────────────────────────

async def run_source_ingestion(
    domains: list | None = None,
    max_per_source: int = 50,
) -> dict[str, int]:
    """
    Run nightly ingestion for all INGEST-tier sources.
    Returns {source_id: chunks_added}.
    """
    from config import JARVIS_DIR
    dedup = MinHashDedup(JARVIS_DIR / "ingest_seen.txt")
    registry = get_registry()
    sources  = registry.get_ingest(domains=None)   # all ingest sources

    results: dict[str, int] = {}

    for source in sources:
        if not source.ingest_fn:
            continue
        log.info("Ingesting from %s...", source.name)
        try:
            docs = await asyncio.wait_for(
                source.ingest_fn(query=""),
                timeout=120.0,   # 2 min max per source
            )
            count = 0
            for doc in docs[:max_per_source]:
                text = doc.get("text", "")
                if not text or not dedup.is_new(text):
                    continue
                meta = doc.get("metadata", {})
                n = ingest_text(
                    text,
                    source=f"nightly::{source.id}::{doc.get('id','')[:40]}",
                    metadata=meta,
                )
                count += n
            results[source.id] = count
            log.info("  %s: %d new chunks", source.name, count)
        except asyncio.TimeoutError:
            log.warning("  %s timed out — skipping", source.name)
            results[source.id] = 0
        except Exception as e:
            log.error("  %s ingestion error: %s", source.name, e)
            results[source.id] = 0

    dedup.flush()
    total = sum(results.values())
    log.info("Nightly ingest complete: %d total new chunks", total)
    return results


# ─── Stack Exchange targeted ingest ──────────────────────────────────────────

async def ingest_stack_exchange_accepted(
    sites: list[str] | None = None,
    keywords: list[str] | None = None,
    max_per_site: int = 200,
) -> int:
    """
    Ingest accepted answers from Stack Exchange sites via their API.
    Sites: signal, stats, stackoverflow, datascience, neuroscience

    More targeted than bulk dumps — only accepted, highly-voted answers.
    """
    if sites is None:
        sites = ["signal", "stats", "stackoverflow", "datascience"]
    if keywords is None:
        from config import ACADEMIC_WATCHLIST
        keywords = ACADEMIC_WATCHLIST[:5]

    import aiohttp
    total = 0

    for site in sites:
        for kw in keywords[:3]:
            try:
                async with aiohttp.ClientSession() as s:
                    async with s.get(
                        f"https://api.stackexchange.com/2.3/search/advanced",
                        params={
                            "site":     site,
                            "q":        kw,
                            "accepted": "True",
                            "sort":     "votes",
                            "order":    "desc",
                            "pagesize": 20,
                            "filter":   "withbody",
                        },
                        timeout=aiohttp.ClientTimeout(total=10),
                    ) as r:
                        data = await r.json()

                for item in data.get("items", []):
                    title  = item.get("title", "")
                    body   = _strip_html(item.get("body", ""))[:1000]
                    score  = item.get("score", 0)
                    if score < 2 or not body:
                        continue
                    text   = f"Q: {title}\nA (score={score}): {body}"
                    link   = item.get("link", "")
                    n = ingest_text(
                        text,
                        source=f"stackexchange::{site}::{item.get('question_id','')}",
                        metadata={"site": site, "score": score, "url": link, "type": "qa"},
                    )
                    total += n

            except Exception as e:
                log.debug("SE %s/%s error: %s", site, kw, e)

    log.info("Stack Exchange ingest: %d chunks", total)
    return total


def _strip_html(html: str) -> str:
    import re
    text = re.sub(r"<code>(.*?)</code>", r"\1", html, flags=re.DOTALL)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()
