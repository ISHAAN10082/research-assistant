"""
Reciprocal Rank Fusion — merges multiple ranked lists into one.

RRF(d) = Σ  1 / (k + rank_s(d))    for all sources s
         s

k=60 is empirically optimal (Cormack et al. 2009).
"""
import logging
from config import RRF_K

log = logging.getLogger(__name__)


def rrf_merge(
    ranked_lists: list[list[dict]],
    k: int = RRF_K,
    top_n: int = 100,
    weights: list[float] | None = None,
) -> list[dict]:
    """
    Merge ranked lists using RRF.

    Each item in each list must have an 'id' field.
    Items may also have 'text' and 'metadata'.

    Returns merged list sorted by RRF score, deduplicated by id.
    """
    scores:   dict[str, float] = {}
    doc_map:  dict[str, dict]  = {}   # id → best doc object

    if weights is None:
        weights = [1.0] * len(ranked_lists)
    elif len(weights) < len(ranked_lists):
        weights = list(weights) + [1.0] * (len(ranked_lists) - len(weights))
    else:
        weights = list(weights)

    for list_idx, ranked_list in enumerate(ranked_lists):
        w = float(weights[list_idx]) if list_idx < len(weights) else 1.0
        for rank, doc in enumerate(ranked_list, start=1):
            doc_id = doc.get("id", "")
            if not doc_id:
                continue

            scores[doc_id]  = scores.get(doc_id, 0.0) + (w / (k + rank))

            # Keep doc with most content
            existing = doc_map.get(doc_id)
            if existing is None or len(doc.get("text", "")) > len(existing.get("text", "")):
                doc_map[doc_id] = doc

    # Build result
    results = []
    for doc_id, rrf_score in sorted(scores.items(), key=lambda x: -x[1]):
        doc = doc_map[doc_id].copy()
        doc["rrf_score"] = rrf_score
        results.append(doc)

    return results[:top_n]


# ─── Adaptive fusion ─────────────────────────────────────────────────────────

def adaptive_rrf_merge(
    query: str,
    named_lists: list[tuple[str, list[dict]]],
    k: int = RRF_K,
    top_n: int = 100,
    boosts: dict[str, float] | None = None,
) -> list[dict]:
    """
    Query-type-aware RRF with per-list weights.

    named_lists: list of (name, ranked_list) pairs.
    boosts: optional per-name multipliers (e.g., CRAG boosts).
    """
    if not named_lists:
        return []

    list_names = [n for n, _ in named_lists]
    ranked_lists = [l for _, l in named_lists]

    weights = _adaptive_weights(query, list_names)
    if boosts:
        weights = [w * float(boosts.get(name, 1.0)) for w, name in zip(weights, list_names)]

    return rrf_merge(ranked_lists, k=k, top_n=top_n, weights=weights)


def _adaptive_weights(query: str, list_names: list[str]) -> list[float]:
    """Return per-list weights based on query intent."""
    try:
        from inference.router import classify_intent, QueryIntent
        intent = classify_intent(query)
    except Exception:
        intent = None

    base = {
        "kb_dense": 1.00,
        "kb_sparse": 0.90,
        "memory": 0.60,
        "hyde": 0.90,
        "external": 0.85,
        "s2": 1.10,
        "exa": 1.00,
        "web": 0.75,
        "tavily": 0.75,
        "kg": 0.80,
        "newsapi": 0.80,   # news: high for current-events, lower for research
    }

    overrides = {}
    if intent is not None:
        try:
            if intent == QueryIntent.CODE:
                overrides = {
                    "kb_sparse": 1.00, "web": 0.90, "tavily": 0.90,
                    "exa": 0.70, "s2": 0.60, "memory": 0.70, "hyde": 0.80,
                }
            elif intent == QueryIntent.SCIENCE:
                overrides = {
                    "s2": 1.20, "exa": 1.10, "web": 0.80,
                    "tavily": 0.80, "hyde": 1.00,
                }
            elif intent == QueryIntent.MATH:
                overrides = {
                    "kb_sparse": 1.00, "s2": 1.10, "web": 0.70,
                }
            elif intent == QueryIntent.ANALYSIS:
                overrides = {
                    "exa": 1.10, "s2": 1.10, "web": 0.80,
                }
            elif intent == QueryIntent.CONVERSATION:
                overrides = {
                    "memory": 0.90, "web": 0.30, "tavily": 0.30,
                    "exa": 0.30, "s2": 0.30, "external": 0.40, "newsapi": 0.20,
                }
        except Exception:
            overrides = {}

    weights = []
    for name in list_names:
        key = name.lower()
        w = overrides.get(key, base.get(key, 1.0))
        w = max(0.1, min(2.5, float(w)))
        weights.append(w)

    log.debug("Adaptive RRF weights: %s", dict(zip(list_names, weights)))
    return weights
