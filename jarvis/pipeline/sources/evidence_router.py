"""
Unified evidence router for query-time external sources.

This is the single query-time source plane shared by:
  - retrieval/source_router.py for RAG enrichment
  - agents/open_scale.py for agent-side free-source search

It centralizes source selection, health gating, adaptive quality tracking,
and result fusion so the codebase stops maintaining parallel routing stacks.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime
from collections import defaultdict

from config import (
    ALPHA_VANTAGE_API_KEY,
    BIOONTOLOGY_KEY,
    CC_DOMAINS,
    CORE_API_KEY,
    DISGENET_KEY,
    FRED_API_KEY,
    IEEE_API_KEY,
    LIBRARIES_IO_KEY,
    NASA_ADS_KEY,
    NEWSAPI_KEY,
    SCITE_API_KEY,
    WOLFRAM_APP_ID,
)
from inference.rate_limiter import get_limiter
from pipeline.sources.registry import Domain, Source, detect_domains, get_registry
from retrieval.fusion import rrf_merge

log = logging.getLogger(__name__)

_QUALITY_WINDOW = 10
_source_quality: dict[str, list[float]] = defaultdict(list)

INTENT_DOMAIN_HINTS: dict[str, list[Domain]] = {
    "science": [Domain.SCIENCE, Domain.ACADEMIC],
    "research": [Domain.ACADEMIC, Domain.SCIENCE],
    "physics": [Domain.SCIENCE, Domain.MATH, Domain.ACADEMIC],
    "math": [Domain.MATH, Domain.ACADEMIC],
    "code": [Domain.CODE],
    "news": [Domain.NEWS, Domain.GENERAL],
    "law": [Domain.LAW],
    "geospatial": [Domain.GEO, Domain.SCIENCE],
    "geo": [Domain.GEO, Domain.SCIENCE],
    "social": [Domain.SOCIAL, Domain.GENERAL],
}

INTENT_SOURCE_PRESETS: dict[str, list[str]] = {
    "default": ["semantic_scholar", "openalex", "arxiv", "wikipedia"],
    "research": ["semantic_scholar", "openalex", "arxiv", "crossref", "wikipedia"],
    "science": ["semantic_scholar", "openalex", "arxiv", "crossref"],
    "physics": ["arxiv", "semantic_scholar", "openalex", "wikipedia"],
    "math": ["zbmath", "oeis", "arxiv", "openalex"],
    "code": ["github_api", "software_heritage", "papers_with_code", "huggingface", "pypi"],
    "news": ["gdelt", "newsapi", "wikipedia"],
    "law": ["courtlistener", "uspto", "wikipedia"],
    "geospatial": ["wikidata", "wikipedia"],
    "geo": ["wikidata", "wikipedia"],
    "social": ["reddit", "hacker_news", "wikipedia"],
}

TIME_SENSITIVE_SOURCE_IDS = {
    "gdelt",
    "newsapi",
    "wayback_cdx",
    "common_crawl_web",
}

HISTORICAL_SOURCE_IDS = {
    "wayback_cdx",
    "common_crawl_web",
    "wikipedia",
    "wikidata",
}

ENTITY_SOURCE_IDS = {
    "wikidata",
    "wikipedia",
    "semantic_scholar",
    "openalex",
    "crossref",
    "courtlistener",
    "sec_edgar",
    "govtrack",
    "common_crawl_web",
}

HIGH_PROVENANCE_SOURCE_IDS = {
    "semantic_scholar",
    "openalex",
    "crossref",
    "arxiv",
    "core_api",
    "courtlistener",
    "sec_edgar",
    "govtrack",
    "wikidata",
    "wikipedia",
}

SOURCE_AUTHORITY: dict[str, float] = {
    "semantic_scholar": 1.00,
    "openalex": 1.00,
    "crossref": 0.95,
    "arxiv": 0.92,
    "core_api": 0.90,
    "biorxiv_feed": 0.86,
    "europe_pmc": 0.86,
    "nasa_ads": 0.90,
    "zenodo": 0.82,
    "github_api": 0.80,
    "software_heritage": 0.82,
    "papers_with_code": 0.82,
    "gdelt": 0.72,
    "newsapi": 0.76,
    "wayback_cdx": 0.68,
    "common_crawl_web": 0.66,
    "wikidata": 0.74,
    "wikipedia": 0.70,
    "courtlistener": 0.88,
    "sec_edgar": 0.88,
    "govtrack": 0.84,
    "stack_overflow": 0.60,
    "hacker_news": 0.58,
    "reddit": 0.50,
    "common_crawl": 0.56,
}

_FETCH_CACHE: dict[str, tuple[float, list[dict]]] = {}
_FETCH_CACHE_WINDOW_S = 900.0


def _doc_quality(doc: dict) -> float:
    metadata = doc.get("metadata", {}) or {}
    title = str(doc.get("title") or metadata.get("title") or metadata.get("source") or "").strip()
    url = str(metadata.get("url") or metadata.get("link") or "").strip()
    text = str(doc.get("text") or doc.get("content") or "").strip()
    year = str(metadata.get("year") or metadata.get("published") or "").strip()
    freshness = _freshness_score(metadata)
    provenance = _provenance_score(metadata)

    score = 0.2
    if title:
        score += 0.25
    if url:
        score += 0.25
    if year[:4].isdigit():
        score += 0.1
    if len(text) >= 140:
        score += 0.1
    if len(text) >= 320:
        score += 0.05
    if len(text) >= 640:
        score += 0.05
    score += 0.12 * freshness
    score += 0.08 * provenance
    return min(score, 1.0)


def _batch_quality(docs: list[dict]) -> float:
    if not docs:
        return 0.0
    doc_scores = [_doc_quality(doc) for doc in docs]
    diversity_keys = {
        str((doc.get("metadata", {}) or {}).get("url") or (doc.get("metadata", {}) or {}).get("title") or doc.get("id") or "")
        for doc in docs
    }
    diversity = len([key for key in diversity_keys if key]) / max(1, len(docs))
    return min(1.0, (sum(doc_scores) / len(doc_scores)) * 0.85 + min(diversity, 1.0) * 0.15)


def _update_quality(source_id: str, docs: list[dict]) -> None:
    history = _source_quality[source_id]
    history.append(_batch_quality(docs))
    if len(history) > _QUALITY_WINDOW:
        history.pop(0)


def _quality_score(source_id: str) -> float:
    history = _source_quality[source_id]
    return sum(history) / len(history) if history else 0.5


def _normalize_query(query: str) -> str:
    return " ".join((query or "").lower().split())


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


def _extract_entity_terms(query: str) -> list[str]:
    import re

    entities: list[str] = []
    quoted = re.findall(r'"([^"]{2,80})"|\'([^\']{2,80})\'', query or "")
    for left, right in quoted:
        candidate = left or right
        if candidate:
            entities.append(candidate.strip())
    entities.extend(re.findall(r"\b[A-Z][A-Za-z0-9&.-]{2,}\b", query or ""))
    entities.extend(re.findall(r"\b[A-Z]{2,}(?:[A-Z0-9.-]{1,6})?\b", query or ""))
    seen: set[str] = set()
    ordered: list[str] = []
    for item in entities:
        cleaned = item.strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        ordered.append(cleaned)
    return ordered[:8]


def _crawl_domains_for_query(query: str, domains: list[Domain] | None = None) -> list[str]:
    query_terms = _query_terms(query)
    ordered_domains = list(domains or [])
    scored: list[tuple[float, str]] = []
    for domain in CC_DOMAINS:
        domain_lc = domain.lower()
        score = 0.0
        if any(term in domain_lc for term in query_terms):
            score += 1.2
        if Domain.CODE in ordered_domains and any(tag in domain_lc for tag in ("github", "pypi", "huggingface")):
            score += 1.0
        if Domain.ACADEMIC in ordered_domains and any(tag in domain_lc for tag in ("arxiv", "wikipedia", "nature", "science")):
            score += 0.9
        if Domain.NEWS in ordered_domains and any(tag in domain_lc for tag in ("news", "reuters", "apnews", "techcrunch", "theverge")):
            score += 1.0
        if score > 0:
            scored.append((score, domain))
    if not scored:
        return list(CC_DOMAINS[:4])
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [domain for _score, domain in scored[:4]]


def _freshness_score(metadata: dict | None) -> float:
    metadata = metadata or {}
    raw = str(
        metadata.get("published")
        or metadata.get("date")
        or metadata.get("timestamp")
        or metadata.get("seendate")
        or metadata.get("year")
        or ""
    ).strip()
    if not raw:
        return 0.25
    if raw.isdigit() and len(raw) == 4:
        year = int(raw)
        current_year = datetime.now().year
        if year >= current_year:
            return 0.85
        if year >= current_year - 1:
            return 0.75
        if year >= current_year - 3:
            return 0.55
        return 0.3
    try:
        normalized = raw.replace("Z", "+00:00")
        if len(normalized) == 8 and normalized.isdigit():
            dt = datetime.strptime(normalized, "%Y%m%d")
        else:
            dt = datetime.fromisoformat(normalized)
        age_days = max(0, (datetime.now() - dt.replace(tzinfo=None)).days)
        if age_days <= 7:
            return 1.0
        if age_days <= 30:
            return 0.85
        if age_days <= 180:
            return 0.65
        if age_days <= 365:
            return 0.45
        return 0.25
    except Exception:
        return 0.35


def _provenance_score(metadata: dict | None) -> float:
    metadata = metadata or {}
    source_id = str(metadata.get("source") or "").strip().lower()
    return SOURCE_AUTHORITY.get(source_id, 0.6)


def _query_profile(query: str, domains: list[Domain] | None = None) -> dict:
    q = _normalize_query(query)
    terms = _query_terms(q)
    entities = _extract_entity_terms(query)
    domain_names = {d.value for d in (domains or [])}
    time_sensitive_terms = {
        "latest", "recent", "recently", "today", "this week", "this month",
        "breaking", "current", "now", "updated", "as of", "live", "ongoing",
        "yesterday", "this year", "2025", "2026",
    }
    historical_terms = {
        "history", "historical", "archive", "archived", "older", "previous",
        "last decade", "old", "wayback", "snapshot", "originally",
    }
    q_lower = q.lower()
    time_sensitive = any(term in q_lower for term in time_sensitive_terms) or "news" in domain_names
    historical = any(term in q_lower for term in historical_terms)
    capitalized = re.findall(r"\b[A-Z][A-Za-z0-9&.-]{2,}\b", query or "")
    acronyms = re.findall(r"\b[A-Z]{2,}(?:[A-Z0-9.-]{1,6})?\b", query or "")
    entity_rich = len(entities) >= 2 or len(capitalized) + len(acronyms) >= 2
    if q_lower.startswith(("is it true", "did ", "does ", "was ", "were ", "can you verify", "verify ")):
        entity_rich = True
    claim_like = any(marker in q_lower for marker in ("is it true", "did ", "does ", "was ", "were ", "according to", "claims that"))
    return {
        "query": query,
        "normalized_query": q,
        "domains": list(domains or []),
        "crawl_domains": _crawl_domains_for_query(query, domains),
        "terms": terms,
        "entity_terms": entities,
        "time_sensitive": time_sensitive and not historical,
        "historical": historical,
        "entity_rich": entity_rich,
        "claim_like": claim_like,
        "freshness_mode": "historical" if historical else ("fresh" if time_sensitive else "balanced"),
    }


def _portfolio_for_query(
    query: str,
    domains: list[Domain] | None = None,
    *,
    intent: str | None = None,
) -> list[str]:
    if intent:
        intent_key = intent.lower()
    else:
        try:
            from inference.router import classify_intent

            intent_key = classify_intent(query).value
        except Exception:
            intent_key = "default"

    profile = _query_profile(query, domains)
    seed = list(INTENT_SOURCE_PRESETS.get(intent_key, INTENT_SOURCE_PRESETS["default"]))
    extras: list[str] = []

    if profile["time_sensitive"]:
        extras.extend(["gdelt", "newsapi", "wayback_cdx", "common_crawl_web"])
    if profile["historical"]:
        extras.extend(["wayback_cdx", "common_crawl_web", "wikipedia", "wikidata"])
    if profile["entity_rich"]:
        extras.extend(["wikidata", "wikipedia", "common_crawl_web"])

    domain_values = {d.value for d in (domains or [])}
    if domain_values & {"academic", "science", "biology", "chemistry"}:
        extras.extend(["semantic_scholar", "openalex", "arxiv", "crossref", "core_api", "europe_pmc", "zenodo", "biorxiv_feed"])
    if domain_values & {"code"}:
        extras.extend(["github_api", "software_heritage", "papers_with_code", "huggingface", "pypi", "stack_overflow"])
    if domain_values & {"law"}:
        extras.extend(["courtlistener", "uspto", "govtrack", "sec_edgar"])
    if domain_values & {"economics"}:
        extras.extend(["fred", "world_bank", "imf_data", "sec_edgar"])
    if domain_values & {"geo"}:
        extras.extend(["wikidata", "osm_nominatim", "wayback_cdx"])
    if domain_values & {"news"}:
        extras.extend(["gdelt", "newsapi", "wayback_cdx", "common_crawl_web"])

    if not profile["time_sensitive"] and not profile["historical"]:
        extras.extend(["wikipedia", "wikidata"])

    combined = [*seed, *extras]
    if profile["time_sensitive"] or domain_values & {"news"}:
        combined = [*extras, *seed]
    if profile["historical"]:
        combined = [*extras, *seed]

    ordered: list[str] = []
    seen: set[str] = set()
    for source_id in combined:
        if not source_id or source_id in seen:
            continue
        seen.add(source_id)
        ordered.append(source_id)
    return ordered


def build_query_profile(query: str, domains: list[Domain] | None = None) -> dict:
    profile = _query_profile(query, domains)
    profile["portfolio_ids"] = _portfolio_for_query(query, domains)
    return profile


def _source_has_key(source_id: str) -> bool:
    key_map = {
        "core_api": CORE_API_KEY,
        "ieee_xplore": IEEE_API_KEY,
        "scite_ai": SCITE_API_KEY,
        "nasa_ads": NASA_ADS_KEY,
        "wolfram_alpha": WOLFRAM_APP_ID,
        "bioontology": BIOONTOLOGY_KEY,
        "fred": FRED_API_KEY,
        "newsapi": NEWSAPI_KEY,
        "disgenet": DISGENET_KEY,
        "libraries_io": LIBRARIES_IO_KEY,
        "alpha_vantage": ALPHA_VANTAGE_API_KEY,
    }
    if source_id in key_map:
        return bool(key_map[source_id])
    return True


def _cache_key(source_id: str, query: str, limit: int, profile: dict | None) -> str:
    profile = profile or {}
    return "|".join(
        [
            source_id,
            _normalize_query(query),
            str(limit),
            "1" if profile.get("time_sensitive") else "0",
            "1" if profile.get("historical") else "0",
            "1" if profile.get("entity_rich") else "0",
            ",".join(sorted(d.value for d in profile.get("domains", []) or [])),
        ]
    )


def _clone_docs(docs: list[dict]) -> list[dict]:
    return [dict(doc, metadata=dict(doc.get("metadata", {}) or {})) for doc in docs]


def _cache_get(key: str) -> list[dict] | None:
    entry = _FETCH_CACHE.get(key)
    if not entry:
        return None
    expires_at, docs = entry
    if expires_at < time.monotonic():
        _FETCH_CACHE.pop(key, None)
        return None
    return _clone_docs(docs)


def _cache_set(key: str, docs: list[dict], *, ttl_s: float) -> None:
    _FETCH_CACHE[key] = (time.monotonic() + ttl_s, _clone_docs(docs))


def _rank_source_docs(query: str, docs: list[dict]) -> list[dict]:
    ranked: list[dict] = []
    for doc in docs or []:
        item = dict(doc)
        metadata = dict(doc.get("metadata", {}) or {})
        source_id = str(metadata.get("source") or "")
        overlap = _query_overlap_score(
            query,
            " ".join(
                part for part in (
                    str(doc.get("title") or ""),
                    str(doc.get("text") or doc.get("content") or ""),
                    str(metadata.get("title") or ""),
                )
                if part
            ),
        )
        freshness = _freshness_score(metadata)
        provenance = _provenance_score(metadata)
        combined = (0.45 * overlap) + (0.22 * freshness) + (0.2 * provenance) + (0.13 * _quality_score(source_id))
        metadata["query_overlap"] = round(overlap, 3)
        metadata["freshness_score"] = round(freshness, 3)
        metadata["provenance_score"] = round(provenance, 3)
        item["metadata"] = metadata
        item["score"] = round(combined, 3)
        ranked.append(item)

    ranked.sort(
        key=lambda item: (
            -float(item.get("score") or 0.0),
            -float((item.get("metadata", {}) or {}).get("query_overlap") or 0.0),
            -float((item.get("metadata", {}) or {}).get("freshness_score") or 0.0),
        )
    )
    return ranked


def _source_weight(source: Source, profile: dict | None = None) -> float:
    profile = profile or {}
    source_id = source.id
    authority = SOURCE_AUTHORITY.get(source_id, 0.62)
    quality = 0.75 + 0.25 * _quality_score(source_id)
    latency_factor = max(0.55, 1.0 - min(source.latency_p95, 1500) / 5000)
    priority_factor = max(0.7, 1.15 - (max(1, source.priority) - 1) * 0.08)
    freshness_bias = 1.0
    if profile.get("time_sensitive"):
        if source_id in TIME_SENSITIVE_SOURCE_IDS:
            freshness_bias = 1.25
        elif source_id in HISTORICAL_SOURCE_IDS:
            freshness_bias = 0.92
        else:
            freshness_bias = 0.82
    elif profile.get("historical"):
        if source_id in HISTORICAL_SOURCE_IDS:
            freshness_bias = 1.18
        elif source_id in TIME_SENSITIVE_SOURCE_IDS:
            freshness_bias = 0.88
    if profile.get("entity_rich") and source_id in ENTITY_SOURCE_IDS:
        freshness_bias *= 1.1
    if profile.get("claim_like") and source_id in HIGH_PROVENANCE_SOURCE_IDS:
        freshness_bias *= 1.08
    return authority * quality * latency_factor * priority_factor * freshness_bias


def _cache_ttl(source: Source, profile: dict | None = None) -> float:
    profile = profile or {}
    source_id = source.id
    ttl = 900.0
    if profile.get("time_sensitive"):
        ttl = 120.0 if source_id in TIME_SENSITIVE_SOURCE_IDS else 240.0
    elif profile.get("historical"):
        ttl = 1800.0 if source_id in HISTORICAL_SOURCE_IDS else 720.0
    elif profile.get("entity_rich"):
        ttl = 1200.0
    if source_id in HIGH_PROVENANCE_SOURCE_IDS:
        ttl *= 1.15
    if source_id in {"common_crawl_web", "common_crawl"}:
        ttl = min(ttl, 600.0)
    return min(ttl, 3600.0)


def merge_domains(primary: list[Domain], secondary: list[Domain]) -> list[Domain]:
    ordered: list[Domain] = []
    seen: set[Domain] = set()
    for domain in [*(primary or []), *(secondary or [])]:
        if domain in seen:
            continue
        seen.add(domain)
        ordered.append(domain)
    return ordered


def intent_to_domains(intent: str, query: str, *, max_domains: int = 4) -> list[Domain]:
    hinted = INTENT_DOMAIN_HINTS.get((intent or "default").lower(), [])
    detected = detect_domains(query, max_domains=max_domains)
    merged = merge_domains(hinted, detected)
    return merged[:max_domains] if merged else detected


def intent_to_source_ids(intent: str, query: str = "", domains: list[Domain] | None = None) -> list[str]:
    if query:
        return _portfolio_for_query(query, domains, intent=intent)
    return _portfolio_for_query(intent or "default", domains, intent=intent)


class EvidenceRouter:
    """Single query-time router for sparse external evidence fetch."""

    def __init__(self):
        self._registry = get_registry()
        self._limiter = get_limiter()
        self._fail_counts: dict[str, int] = defaultdict(int)
        self._last_errors: dict[str, str] = {}

    def _filter_candidates(
        self,
        candidates: list[Source],
        *,
        skip_reasons: dict[str, str] | None = None,
    ) -> list[Source]:
        filtered: list[Source] = []
        for source in candidates:
            if source.fetch_fn is None or not source.enabled:
                if skip_reasons is not None:
                    skip_reasons[source.id] = "unavailable"
                continue
            if source.key_required and not _source_has_key(source.id):
                if skip_reasons is not None:
                    skip_reasons[source.id] = "missing_key"
                continue
            if self._fail_counts[source.id] >= 5:
                if skip_reasons is not None:
                    skip_reasons[source.id] = "consecutive_failures"
                continue
            if not self._limiter.is_healthy(source.id):
                if skip_reasons is not None:
                    skip_reasons[source.id] = "circuit_open"
                continue
            filtered.append(source)
        return filtered

    def select_sources(
        self,
        *,
        query: str,
        domains: list[Domain] | None = None,
        source_ids: list[str] | None = None,
        budget_ms: int = 1500,
        max_sources: int = 3,
        query_profile: dict | None = None,
        skip_reasons: dict[str, str] | None = None,
    ) -> list[Source]:
        explicit_ids = [sid for sid in (source_ids or []) if sid]
        if explicit_ids:
            explicit_rank = {sid: idx for idx, sid in enumerate(explicit_ids)}
            raw_candidates = [
                source for sid in explicit_ids
                if (source := self._registry.get(sid)) is not None
            ]
            filtered = self._filter_candidates(raw_candidates, skip_reasons=skip_reasons)
            filtered.sort(key=lambda s: (explicit_rank.get(s.id, 999), s.priority, s.latency_p95))
            return filtered[:max_sources]

        profile = query_profile or build_query_profile(query, domains or detect_domains(query))
        ordered_domains = list(profile.get("domains") or domains or detect_domains(query))
        domain_rank = {domain: idx for idx, domain in enumerate(ordered_domains)}
        portfolio_ids = list(profile.get("portfolio_ids") or _portfolio_for_query(query, ordered_domains))
        candidate_map: dict[str, Source] = {}
        for source_id in portfolio_ids:
            source = self._registry.get(source_id)
            if source is None:
                continue
            if budget_ms > 0 and source.latency_p95 > budget_ms:
                continue
            candidate_map[source.id] = source
        for source in self._registry.get_realtime(ordered_domains, budget_ms):
            candidate_map[source.id] = source
        raw_candidates = list(candidate_map.values())
        filtered = self._filter_candidates(raw_candidates, skip_reasons=skip_reasons)
        portfolio_rank = {sid: idx for idx, sid in enumerate(portfolio_ids)}
        filtered.sort(
            key=lambda s: (
                portfolio_rank.get(s.id, len(portfolio_rank) + 10),
                min((domain_rank.get(domain, len(domain_rank) + 1) for domain in s.domains), default=len(domain_rank) + 1),
                -_source_weight(s, profile),
                s.priority,
                s.latency_p95,
                s.id,
            )
        )
        return filtered[:max_sources]

    async def _safe_fetch(
        self,
        source: Source,
        query: str,
        *,
        per_source_limit: int,
        query_profile: dict | None = None,
    ) -> list[dict]:
        if source.fetch_fn is None:
            return []
        profile = query_profile or {}
        cache_key = _cache_key(source.id, query, per_source_limit, profile)
        cached = _cache_get(cache_key)
        if cached is not None:
            self._last_errors.pop(source.id, None)
            return cached
        try:
            result = await asyncio.wait_for(
                source.fetch_fn(
                    query,
                    limit=per_source_limit,
                    domains=profile.get("crawl_domains"),
                    query_profile=profile,
                    time_sensitive=profile.get("time_sensitive"),
                    entity_terms=profile.get("entity_terms"),
                    freshness_mode=profile.get("freshness_mode"),
                ),
                timeout=source.timeout_s,
            )
            self._fail_counts[source.id] = 0
            self._last_errors.pop(source.id, None)
            docs = _rank_source_docs(query, result or [])
            _update_quality(source.id, docs)
            _cache_set(cache_key, docs, ttl_s=_cache_ttl(source, profile))
            return docs
        except asyncio.TimeoutError:
            self._fail_counts[source.id] += 1
            self._last_errors[source.id] = f"timeout>{source.timeout_s:.1f}s"
            _update_quality(source.id, [])
            log.debug("Evidence source %s timed out", source.id)
            return []
        except Exception as exc:
            self._fail_counts[source.id] += 1
            self._last_errors[source.id] = str(exc)[:160]
            _update_quality(source.id, [])
            log.debug("Evidence source %s failed: %s", source.id, exc)
            return []

    async def search(
        self,
        query: str,
        *,
        domains: list[Domain] | None = None,
        source_ids: list[str] | None = None,
        budget_ms: int = 1500,
        max_sources: int = 3,
        max_results: int = 10,
        per_source_limit: int | None = None,
        diagnostics: dict | None = None,
        query_profile: dict | None = None,
    ) -> list[dict]:
        profile = query_profile or build_query_profile(query, domains or detect_domains(query))
        skip_reasons: dict[str, str] = {}
        sources = self.select_sources(
            query=query,
            domains=profile.get("domains") or domains,
            source_ids=source_ids,
            budget_ms=budget_ms,
            max_sources=max_sources,
            query_profile=profile,
            skip_reasons=skip_reasons,
        )
        if diagnostics is not None:
            diagnostics.clear()
            diagnostics.update({
                "selected_sources": [source.id for source in sources],
                "skip_reasons": dict(skip_reasons),
                "completed_sources": [],
                "cutoff_sources": [],
                "budget_ms": budget_ms,
                "query_profile": {
                    "time_sensitive": profile.get("time_sensitive", False),
                    "historical": profile.get("historical", False),
                    "entity_rich": profile.get("entity_rich", False),
                    "claim_like": profile.get("claim_like", False),
                    "portfolio_ids": list(profile.get("portfolio_ids") or []),
                },
            })
        if not sources:
            if skip_reasons:
                log.info("Evidence router selected no sources: %s", skip_reasons)
            return []

        fetch_limit = max(1, int(per_source_limit or min(max_results, 8)))
        pending: dict[asyncio.Task, str] = {
            asyncio.create_task(
                self._safe_fetch(source, query, per_source_limit=fetch_limit, query_profile=profile)
            ): source.id
            for source in sources
        }
        ranked_lists: list[list[dict]] = []
        ranked_sources: list[str] = []
        deadline = time.monotonic() + max(0, budget_ms) / 1000 if budget_ms > 0 else None

        try:
            while pending:
                timeout = None
                if deadline is not None:
                    timeout = max(0.0, deadline - time.monotonic())
                    if timeout <= 0:
                        break
                done, _waiting = await asyncio.wait(
                    pending.keys(),
                    timeout=timeout,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not done:
                    break
                for task in done:
                    source_id = pending.pop(task, "")
                    if diagnostics is not None and source_id:
                        diagnostics["completed_sources"].append(source_id)
                    try:
                        docs = task.result()
                    except Exception:
                        docs = []
                    if docs:
                        ranked_lists.append(docs)
                        ranked_sources.append(source_id)
        finally:
            if pending:
                cutoff_sources = list(pending.values())
                if diagnostics is not None:
                    diagnostics["cutoff_sources"].extend(cutoff_sources)
                pending_tasks = list(pending)
                for task in pending_tasks:
                    task.cancel()
                await asyncio.gather(*pending_tasks, return_exceptions=True)

        if not ranked_lists:
            return []
        weights = [_source_weight(self._registry.get(source_id), profile) if self._registry.get(source_id) else 1.0 for source_id in ranked_sources]
        merged = rrf_merge(ranked_lists, top_n=max_results, weights=weights)
        if diagnostics is not None:
            diagnostics["merged_results"] = len(merged)
            diagnostics["source_weights"] = {
                source_id: round(weight, 3)
                for source_id, weight in zip(ranked_sources, weights)
            }
        return merged

    def reset_failures(self, source_id: str) -> None:
        self._fail_counts[source_id] = 0
        self._last_errors.pop(source_id, None)

    def get_quality_report(self) -> dict:
        source_ids = set(_source_quality) | set(self._fail_counts) | set(self._last_errors)
        return {
            source_id: {
                "avg_evidence_quality": round(_quality_score(source_id), 3),
                "consecutive_fails": self._fail_counts[source_id],
                "last_error": self._last_errors.get(source_id, ""),
            }
            for source_id in sorted(source_ids)
        }


_router: EvidenceRouter | None = None


def get_evidence_router() -> EvidenceRouter:
    global _router
    if _router is None:
        _router = EvidenceRouter()
    return _router
