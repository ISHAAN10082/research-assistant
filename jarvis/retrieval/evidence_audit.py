"""
Evidence audit helpers for citation clustering and lightweight claim validation.

These utilities keep source handling consistent across:
  - prompt construction (clustered citation numbering)
  - UI verification cards (one clickable card per real source)
  - post-generation claim audits (which claims are actually grounded)
"""
from __future__ import annotations

import re
from collections import Counter
from urllib.parse import quote_plus, urlparse

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "but", "by",
    "for", "from", "had", "has", "have", "if", "in", "into", "is", "it", "its",
    "of", "on", "or", "that", "the", "their", "there", "these", "this", "those",
    "to", "was", "were", "will", "with", "would", "can", "could", "should",
    "may", "might", "than", "then", "them", "they", "you", "your", "about",
    "after", "before", "because", "between", "during", "over", "under",
}


def _clean_text(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text or "", flags=re.DOTALL)
    text = re.sub(r"`[^`]+`", " ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\[\d+\]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _strip_markdown_emphasis(text: str) -> str:
    return re.sub(r"[*_`#>\[\]]", "", text or "").strip()


def _excerpt(text: str, limit: int = 220) -> str:
    cleaned = _clean_text(text)
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(0, limit - 1)].rstrip() + "…"


def _extract_direct_url(text: str) -> str:
    match = re.search(r"https?://[^\s<>)]+", text or "")
    return match.group(0).rstrip(").,;") if match else ""


def _extract_doi_url(text: str) -> str:
    doi_match = re.search(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+\b", text or "", flags=re.IGNORECASE)
    if doi_match:
        return f"https://doi.org/{doi_match.group(0)}"
    return ""


def _extract_year(text: str) -> str:
    match = re.search(r"\b(19|20)\d{2}\b", text or "")
    return match.group(0) if match else ""


def _looks_like_reference_line(text: str) -> bool:
    cleaned = _strip_markdown_emphasis(text)
    if not cleaned:
        return False
    if re.search(r"\b(19|20)\d{2}\b", cleaned) and re.search(r"\b(et al\.|vol\.|pp\.|press|journal|review|proceedings)\b", cleaned, flags=re.IGNORECASE):
        return True
    return bool(re.match(r"^[A-Z][A-Za-z'`-]+,\s+[A-Z]", cleaned))


def _verification_search_url(text: str) -> tuple[str, str]:
    query = quote_plus(_clean_text(text)[:220])
    if not query:
        return "", ""
    if _looks_like_reference_line(text):
        return f"https://scholar.google.com/scholar?q={query}", "Scholar search"
    return f"https://duckduckgo.com/?q={query}", "Web search"


def _strip_sources_block(text: str) -> str:
    if not text:
        return ""
    pattern = re.compile(
        r"(?ims)(?:^|\n)\s*(?:\*\*)?sources(?:\*\*)?\s*:.*$",
    )
    match = pattern.search(text)
    if match:
        return text[:match.start()].strip()
    bracket_match = re.search(r"(?ims)(?:^|\n)\s*\[sources\].*$", text)
    if bracket_match:
        return text[:bracket_match.start()].strip()
    return text


def _tokenize(text: str) -> list[str]:
    return [
        token
        for token in re.findall(r"[a-z0-9]+", (text or "").lower())
        if len(token) > 2 and token not in _STOPWORDS
    ]


def _token_spans(text: str) -> list[tuple[str, int, int]]:
    return [
        (match.group(0).lower(), match.start(), match.end())
        for match in re.finditer(r"[a-z0-9']+", text or "")
    ]


def _split_paragraphs(text: str) -> list[str]:
    cleaned = _strip_sources_block(text or "").replace("\r", "")
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n+", cleaned) if part.strip()]
    return paragraphs


def _has_inline_citation(text: str) -> bool:
    return bool(re.search(r"\[\d+\]|https?://|doi\.org/", text or "", flags=re.IGNORECASE))


def _is_structure_only_paragraph(paragraph: str) -> bool:
    stripped = (paragraph or "").strip()
    if not stripped:
        return True
    if stripped.startswith("```") or stripped.startswith("#"):
        return True
    if re.match(r"^(?:[-*•]|\d+[.)])\s+", stripped):
        return True
    return False


def _sentence_iter(text: str) -> list[tuple[str, int, int]]:
    sentences: list[tuple[str, int, int]] = []
    start = 0
    for match in re.finditer(r"(?<=[.!?])\s+|\n+", text or ""):
        chunk = text[start:match.start()].strip()
        if chunk:
            leading = text[start:match.start()]
            left = start + len(leading) - len(leading.lstrip())
            right = start + len(leading.rstrip())
            sentences.append((chunk, left, right))
        start = match.end()
    tail = (text or "")[start:].strip()
    if tail:
        leading = text[start:]
        left = start + len(leading) - len(leading.lstrip())
        right = start + len(leading.rstrip())
        sentences.append((tail, left, right))
    return sentences


def _best_quote_span(claim: str, chunk_text: str, *, min_tokens: int = 3, max_tokens: int = 12) -> dict:
    """
    Find a short quote span that grounds a claim in a chunk.

    The function prefers exact contiguous token matches and falls back to the
    most overlapping sentence when no exact span exists.
    """
    claim_tokens = _tokenize(claim)
    chunk_tokens = _token_spans(chunk_text)
    if not claim_tokens or not chunk_tokens:
        return {
            "quote": _excerpt(chunk_text),
            "start": None,
            "end": None,
            "match_type": "excerpt",
            "overlap": 0,
        }

    chunk_word_tokens = [token for token, _start, _end in chunk_tokens]
    max_window = min(max_tokens, len(claim_tokens))
    min_window = min(min_tokens, max_window)

    for window_size in range(max_window, min_window - 1, -1):
        for offset in range(0, len(claim_tokens) - window_size + 1):
            phrase = claim_tokens[offset:offset + window_size]
            for chunk_offset in range(0, len(chunk_word_tokens) - window_size + 1):
                if chunk_word_tokens[chunk_offset:chunk_offset + window_size] != phrase:
                    continue
                start_char = chunk_tokens[chunk_offset][1]
                end_char = chunk_tokens[chunk_offset + window_size - 1][2]
                quote = (chunk_text[start_char:end_char] or "").strip()
                if quote:
                    return {
                        "quote": quote,
                        "start": start_char,
                        "end": end_char,
                        "match_type": "exact",
                        "overlap": window_size,
                    }

    best_sentence = ""
    best_sentence_start = None
    best_sentence_end = None
    best_overlap = 0
    best_jaccard = 0.0
    claim_set = set(claim_tokens)
    for sentence, left, right in _sentence_iter(chunk_text):
        sentence_tokens = set(_tokenize(sentence))
        if not sentence_tokens:
            continue
        overlap = len(claim_set & sentence_tokens)
        if overlap == 0:
            continue
        jaccard = overlap / max(1, len(claim_set | sentence_tokens))
        if overlap > best_overlap or (overlap == best_overlap and jaccard > best_jaccard):
            best_sentence = sentence
            best_sentence_start = left
            best_sentence_end = right
            best_overlap = overlap
            best_jaccard = jaccard

    if best_sentence:
        return {
            "quote": best_sentence[:260],
            "start": best_sentence_start,
            "end": best_sentence_end,
            "match_type": "sentence",
            "overlap": best_overlap,
        }

    return {
        "quote": _excerpt(chunk_text),
        "start": None,
        "end": None,
        "match_type": "excerpt",
        "overlap": 0,
    }


def _source_provenance_score(metadata: dict | None) -> float:
    metadata = metadata or {}
    kind = infer_source_kind(metadata)
    if kind == "academic":
        score = 0.95
    elif kind == "external":
        score = 0.78
    else:
        score = 0.55

    url = str(metadata.get("url") or metadata.get("link") or "").strip().lower()
    if url.startswith("https://doi.org/") or "arxiv.org" in url or "crossref.org" in url:
        score += 0.05
    if metadata.get("verifiable") or url:
        score += 0.04
    if metadata.get("year") or metadata.get("published"):
        score += 0.02
    if int(metadata.get("chunk_count") or 0) >= 2:
        score += 0.03
    return min(1.0, max(0.35, score))


def _claim_confidence(
    lexical_support: float,
    provenance: float,
    *,
    citation_count: int = 1,
    grounding_strength: float = 0.0,
) -> float:
    consensus_bonus = min(0.12, max(0, citation_count - 1) * 0.04)
    confidence = (
        0.10
        + (0.48 * lexical_support)
        + (0.24 * provenance)
        + (0.10 * grounding_strength)
        + consensus_bonus
    )
    return min(1.0, max(0.0, confidence))


def paragraph_citation_profile(paragraph: str) -> dict:
    """Return a compact citation-coverage profile for one paragraph."""
    raw_text = paragraph or ""
    text = _clean_text(raw_text)
    word_count = len(_tokenize(text))
    sentence_count = max(1, len(re.findall(r"[.!?]", text)))
    has_citation = _has_inline_citation(raw_text)
    factual_signal = 0
    factual_signal += 1 if word_count >= 18 else 0
    factual_signal += 1 if sentence_count >= 2 else 0
    factual_signal += 1 if re.search(r"\b(20\d{2}|19\d{2}|\d+(?:\.\d+)?%|\d+(?:\.\d+)?)\b", text) else 0
    factual_signal += 1 if re.search(r"\b(is|are|was|were|has|have|shows|indicates|suggests|means|results|causes|relies|depends|give|gives|provide|provides|use|uses|cover|covers|keep|keeps|allow|allows|enable|enables|improve|improves|increase|increases|reduce|reduces|support|supports)\b", text, flags=re.IGNORECASE) else 0
    is_structure_only = _is_structure_only_paragraph(text)
    needs_citation = bool(not is_structure_only and word_count >= 10 and factual_signal >= 1 and not has_citation)

    if is_structure_only:
        reason = "structure"
    elif has_citation:
        reason = "covered"
    elif needs_citation:
        reason = "missing"
    elif word_count < 10:
        reason = "short"
    else:
        reason = "contextual"

    return {
        "text": text,
        "word_count": word_count,
        "sentence_count": sentence_count,
        "factual_signal": factual_signal,
        "has_inline_citation": has_citation,
        "needs_citation": needs_citation,
        "reason": reason,
    }


def analyze_citation_coverage(response_text: str) -> dict:
    """Analyze which response paragraphs appear to need citations."""
    paragraphs = _split_paragraphs(response_text)
    profiles = [paragraph_citation_profile(paragraph) for paragraph in paragraphs]
    summary = {
        "paragraphs": len(profiles),
        "citation_needed": 0,
        "citation_covered": 0,
        "citation_missing": 0,
        "non_factual": 0,
    }
    for profile in profiles:
        if profile["reason"] == "structure":
            summary["non_factual"] += 1
            continue
        if profile["has_inline_citation"]:
            summary["citation_covered"] += 1
        elif profile["needs_citation"]:
            summary["citation_needed"] += 1
            summary["citation_missing"] += 1
        else:
            summary["non_factual"] += 1

    return {
        "summary": summary,
        "paragraphs": profiles,
        "uncited_paragraph_indices": [
            idx + 1
            for idx, profile in enumerate(profiles)
            if profile["needs_citation"] and not profile["has_inline_citation"]
        ],
    }


def source_identity(metadata: dict | None) -> tuple[str, str]:
    metadata = metadata or {}
    title = str(
        metadata.get("title")
        or metadata.get("name")
        or metadata.get("source")
        or metadata.get("id")
        or ""
    ).strip()
    url = str(metadata.get("url") or metadata.get("link") or "").strip()
    return title, url


def source_cluster_key(metadata: dict | None) -> str:
    metadata = metadata or {}
    title, url = source_identity(metadata)
    source = str(metadata.get("source") or "").strip().lower()
    if url:
        parsed = urlparse(url)
        normalized = f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip("/")
        if normalized:
            return normalized.lower()
    return f"{source}|{title.lower()}".strip("|")


def infer_source_kind(metadata: dict | None) -> str:
    metadata = metadata or {}
    raw_source = str(metadata.get("source") or "").strip().lower()
    _title, url = source_identity(metadata)
    url_lower = url.lower()
    if raw_source == "conversation" or raw_source.startswith(("edu_", "md:", "obsidian:", "vault:")):
        return "internal"
    if any(host in url_lower for host in ("arxiv.org", "doi.org", "crossref.org", "pubmed", "ncbi.nlm.nih.gov")):
        return "academic"
    if url_lower.startswith(("http://", "https://")):
        return "external"
    return "internal" if raw_source else "external"


def cluster_citations(chunks: list[dict], *, max_clusters: int = 12) -> list[dict]:
    """Collapse repeated chunks from the same source into a stable citation list."""
    clusters: dict[str, dict] = {}

    for position, chunk in enumerate(chunks or []):
        metadata = chunk.get("metadata", {}) or {}
        source_key = source_cluster_key(metadata)
        title, url = source_identity(metadata)
        source_name = str(metadata.get("source") or "").strip()
        year = str(metadata.get("year") or metadata.get("published") or "")[:4]
        kind = infer_source_kind(metadata)
        text = str(chunk.get("text") or chunk.get("content") or "")
        score = float(chunk.get("rrf_score") or chunk.get("score") or 0.0)

        if not source_key and not title and not url:
            continue

        cluster = clusters.setdefault(
            source_key or f"chunk::{position}",
            {
                "source_key": source_key or f"chunk::{position}",
                "title": title or source_name or f"Source {position + 1}",
                "url": url,
                "year": year,
                "kind": kind,
                "source": source_name or title,
                "chunk_count": 0,
                "best_score": score,
                "excerpt": "",
                "first_seen": position,
            },
        )
        cluster["chunk_count"] += 1
        cluster["best_score"] = max(float(cluster.get("best_score") or 0.0), score)
        if url and not cluster.get("url"):
            cluster["url"] = url
        if title and (not cluster.get("title") or cluster["title"].startswith("Source ")):
            cluster["title"] = title
        if year and not cluster.get("year"):
            cluster["year"] = year
        if not cluster.get("excerpt") or score >= float(cluster.get("best_score") or 0.0):
            cluster["excerpt"] = _excerpt(text)

        if not cluster.get("url"):
            derived_url = _extract_direct_url(text) or _extract_doi_url(text)
            if derived_url:
                cluster["url"] = derived_url
                cluster["url_label"] = "Direct source"
                cluster["link_type"] = "direct"
            elif _looks_like_reference_line(text):
                search_url, label = _verification_search_url(text)
                if search_url:
                    cluster["url"] = search_url
                    cluster["url_label"] = label
                    cluster["link_type"] = "search"
                    if cluster.get("title", "").lower() in {"conversation", "source", "memory"}:
                        cluster["title"] = _strip_markdown_emphasis(text.splitlines()[0])[:180]
                    if not cluster.get("year"):
                        cluster["year"] = _extract_year(text)

    ordered = sorted(
        clusters.values(),
        key=lambda item: (int(item.get("first_seen", 0)), -float(item.get("best_score") or 0.0)),
    )[:max_clusters]

    for index, cluster in enumerate(ordered, start=1):
        cluster["index"] = index
        cluster["verifiable"] = bool(cluster.get("url"))

    return ordered


def build_retrieval_diagnostics(
    chunks: list[dict],
    source_clusters: list[dict],
    *,
    retrieval_meta: dict | None = None,
) -> dict:
    """Summarize what retrieval actually surfaced for UI/debug visibility."""
    kind_counts: Counter[str] = Counter()
    for chunk in chunks or []:
        kind_counts[infer_source_kind(chunk.get("metadata", {}) or {})] += 1

    diagnostics = {
        "chunks": len(chunks or []),
        "clustered_sources": len(source_clusters or []),
        "linked_sources": len([cluster for cluster in source_clusters or [] if cluster.get("url")]),
        "kind_counts": dict(kind_counts),
        "notes": [],
    }

    if retrieval_meta:
        diagnostics.update(retrieval_meta)

    if diagnostics["chunks"] == 0:
        diagnostics["notes"].append("No retrieval chunks survived reranking inside the active budget.")
    if diagnostics["linked_sources"] == 0:
        diagnostics["notes"].append("No public, clickable sources were retained in the final context window.")
    if diagnostics.get("timeout_budget_s"):
        diagnostics["notes"].append(
            f"Retrieval hit the {diagnostics['timeout_budget_s']:.1f}s budget before more evidence could land."
        )

    completed = diagnostics.get("external", {}).get("completed_sources") if isinstance(diagnostics.get("external"), dict) else None
    cutoffs = diagnostics.get("external", {}).get("cutoff_sources") if isinstance(diagnostics.get("external"), dict) else None
    if completed:
        diagnostics["notes"].append(f"External fetch completed on {len(completed)} source(s).")
    if cutoffs:
        diagnostics["notes"].append(f"{len(cutoffs)} source(s) were cut off by the latency budget.")

    return diagnostics


def _claim_candidates(text: str, *, max_claims: int = 8) -> list[str]:
    if not text:
        return []

    raw = re.sub(r"```.*?```", " ", _strip_sources_block(text), flags=re.DOTALL)
    candidates: list[str] = []
    seen: set[str] = set()

    def _push(candidate: str) -> None:
        cleaned = _clean_text(candidate).strip(" -*•0123456789.").strip()
        if not cleaned or cleaned.endswith(":"):
            return
        if len(cleaned) < 48 or len(cleaned) > 320:
            return
        if len(cleaned.split()) < 7:
            return
        if _looks_like_reference_line(cleaned):
            return
        normalized = cleaned.lower()
        if normalized in seen:
            return
        seen.add(normalized)
        candidates.append(cleaned)

    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        _push(stripped)
        if len(candidates) >= max_claims:
            return candidates

    sentence_split = re.split(r"(?<=[.!?])\s+", raw)
    for sentence in sentence_split:
        _push(sentence)
        if len(candidates) >= max_claims:
            break

    return candidates


def _claim_support_score(claim: str, chunk: dict) -> float:
    claim_tokens = set(_tokenize(claim))
    if not claim_tokens:
        return 0.0

    metadata = chunk.get("metadata", {}) or {}
    chunk_text = " ".join(
        part for part in (
            str(chunk.get("text") or chunk.get("content") or ""),
            str(metadata.get("title") or ""),
            str(metadata.get("source") or ""),
        )
        if part
    )
    chunk_tokens = set(_tokenize(chunk_text))
    if not chunk_tokens:
        return 0.0

    overlap = len(claim_tokens & chunk_tokens)
    if overlap == 0:
        return 0.0

    recall = overlap / max(1, len(claim_tokens))
    jaccard = overlap / max(1, len(claim_tokens | chunk_tokens))
    substring_bonus = 0.1 if _clean_text(claim).lower() in _clean_text(chunk_text).lower() else 0.0
    return min(1.0, (0.65 * recall) + (0.25 * jaccard) + substring_bonus)


def audit_response_claims(
    response_text: str,
    chunks: list[dict],
    *,
    source_clusters: list[dict] | None = None,
    max_claims: int = 8,
    max_citations: int = 3,
) -> dict:
    """
    Lightweight claim audit with quote-span grounding and calibrated confidence.

    This is intentionally conservative: "unverified" means "not grounded in the
    retrieved context", not necessarily "false".
    """
    claims = _claim_candidates(response_text, max_claims=max_claims)
    clusters = source_clusters or cluster_citations(chunks)
    cluster_by_key = {cluster.get("source_key"): cluster for cluster in clusters}
    cluster_chunks: dict[str, list[dict]] = {}
    for chunk in chunks or []:
        metadata = chunk.get("metadata", {}) or {}
        cluster_key = source_cluster_key(metadata)
        if not cluster_key:
            continue
        cluster_chunks.setdefault(cluster_key, []).append(chunk)

    audited_claims: list[dict] = []
    summary = {
        "total_claims": 0,
        "supported": 0,
        "weak": 0,
        "unverified": 0,
        "avg_confidence": 0.0,
    }
    total_confidence = 0.0

    for claim in claims:
        cluster_scores: dict[str, float] = {}
        cluster_groundings: dict[str, list[dict]] = {}
        for chunk in chunks or []:
            metadata = chunk.get("metadata", {}) or {}
            cluster_key = source_cluster_key(metadata)
            if not cluster_key or cluster_key not in cluster_by_key:
                continue
            score = _claim_support_score(claim, chunk)
            if score <= 0:
                continue
            cluster_scores[cluster_key] = max(cluster_scores.get(cluster_key, 0.0), score)
            cluster_groundings.setdefault(cluster_key, []).append({
                "quote_span": _best_quote_span(claim, str(chunk.get("text") or chunk.get("content") or "")),
                "support": round(score, 3),
            })

        ranked = sorted(cluster_scores.items(), key=lambda item: item[1], reverse=True)
        citations = []
        grounding_spans = []
        for cluster_key, score in ranked[:max_citations]:
            cluster = cluster_by_key.get(cluster_key)
            if not cluster or score < 0.18:
                continue
            provenance = _source_provenance_score(cluster)
            cluster_quote_spans = cluster_groundings.get(cluster_key, [])
            grounding_strength = 0.0
            if cluster_quote_spans:
                grounding_strength = min(1.0, sum(
                    0.35 if span.get("quote_span", {}).get("match_type") == "exact"
                    else 0.22 if span.get("quote_span", {}).get("match_type") == "sentence"
                    else 0.10
                    for span in cluster_quote_spans[:3]
                ))
            calibrated_confidence = _claim_confidence(
                score,
                provenance,
                citation_count=len(ranked[:max_citations]),
                grounding_strength=grounding_strength,
            )
            quote_spans = [
                {
                    "quote": span["quote_span"].get("quote", ""),
                    "start": span["quote_span"].get("start"),
                    "end": span["quote_span"].get("end"),
                    "match_type": span["quote_span"].get("match_type"),
                    "support": span.get("support", 0.0),
                }
                for span in cluster_quote_spans[:max_citations]
                if span.get("quote_span")
            ]
            grounding_spans.extend({
                "index": cluster.get("index"),
                "quote": span["quote"],
                "start": span["start"],
                "end": span["end"],
                "match_type": span["match_type"],
                "support": span["support"],
            } for span in quote_spans)
            citations.append({
                "index": cluster.get("index"),
                "title": cluster.get("title"),
                "url": cluster.get("url"),
                "year": cluster.get("year"),
                "kind": cluster.get("kind"),
                "score": round(score, 3),
                "provenance": round(provenance, 3),
                "confidence": round(calibrated_confidence, 3),
                "quote_spans": quote_spans,
            })

        top_score = citations[0]["score"] if citations else 0.0
        top_confidence = citations[0]["confidence"] if citations else 0.0
        if citations and (top_confidence >= 0.70 or (top_confidence >= 0.58 and len(citations) >= 2)):
            status = "supported"
        elif citations and top_confidence >= 0.42:
            status = "weak"
        else:
            status = "unverified"

        summary["total_claims"] += 1
        summary[status] += 1
        total_confidence += top_confidence
        audited_claims.append({
            "claim": claim,
            "status": status,
            "score": round(top_score, 3),
            "confidence": round(top_confidence, 3),
            "calibrated_confidence": round(top_confidence, 3),
            "supporting_sources": [citation["index"] for citation in citations if citation.get("index")],
            "citation_indices": [citation["index"] for citation in citations if citation.get("index")],
            "citations": citations,
            "grounding_spans": grounding_spans[: max_citations * 2],
        })

    if summary["total_claims"]:
        summary["avg_confidence"] = round(total_confidence / summary["total_claims"], 3)

    return {
        "summary": summary,
        "claims": audited_claims,
        "coverage": analyze_citation_coverage(response_text),
    }


def extract_response_sources(response_text: str, *, max_sources: int = 8) -> list[dict]:
    """Extract source lines from a response and attach verification search links."""
    if not response_text:
        return []

    lines = response_text.replace("\r", "").splitlines()
    in_sources = False
    extracted: list[dict] = []
    seen: set[str] = set()

    for raw_line in lines:
        stripped = raw_line.strip()
        normalized = _strip_markdown_emphasis(stripped).lower()
        if not in_sources:
            if normalized in {"sources", "sources:"} or normalized.startswith("sources:") or normalized.startswith("sources "):
                in_sources = True
                after_colon = stripped.split(":", 1)[1].strip() if ":" in stripped else ""
                if after_colon:
                    stripped = after_colon
                else:
                    continue
            elif normalized == "sources":
                in_sources = True
                continue
            else:
                continue

        if not stripped:
            if extracted:
                break
            continue
        if stripped.startswith("#"):
            break

        candidate = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", stripped).strip()
        candidate = _strip_markdown_emphasis(candidate)
        if not candidate or len(candidate) < 12:
            continue
        key = candidate.lower()
        if key in seen:
            continue
        seen.add(key)

        direct_url = _extract_direct_url(candidate) or _extract_doi_url(candidate)
        if direct_url:
            url = direct_url
            url_label = "Direct source"
            link_type = "direct"
        else:
            url, url_label = _verification_search_url(candidate)
            link_type = "search" if url else ""

        extracted.append({
            "title": candidate[:220],
            "url": url,
            "url_label": url_label,
            "link_type": link_type,
            "year": _extract_year(candidate),
            "kind": "response_citation",
            "excerpt": candidate[:220],
        })
        if len(extracted) >= max_sources:
            break

    for index, source in enumerate(extracted, start=1):
        source["index"] = index

    return extracted
