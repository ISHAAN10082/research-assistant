"""
Cross-encoder reranker — bge-reranker-v2-m3.
Takes query + top-N candidates, re-scores with full attention, returns top-K.
"""
import logging
import os
import sys
from functools import lru_cache

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import (
    RERANKER_MODEL, RERANK_INPUT_N, RERANK_OUTPUT_N,
    RERANK_MAX_LENGTH, RERANK_CHAR_LIMIT,
)

log = logging.getLogger(__name__)

# BAAI bge-reranker-v2-m3: excellent multilingual cross-encoder, compatible with transformers 5.x
# Jina v2 is excluded — it requires create_position_ids_from_input_ids which was removed in
# transformers 5.x (DeprecationError). BAAI is equally accurate and fully stable.
#
# RERANK_MODEL_OVERRIDE candidates tested here, rejected:
#   jinaai/jina-reranker-v3 (REFACTOR_PLAN.md step 02b) — fails two ways: (1) sentence-
#   transformers' CrossEncoder loads it with a load report showing `score.weight` MISSING
#   (randomly initialized — it would score every candidate on an untrained head, not real
#   rankings) and `projector.*.weight` UNEXPECTED; (2) model.predict() then raises
#   "Cannot handle batch sizes > 1 if no padding token is defined." It's also a *listwise*
#   reranker (scores up to 64 docs in one shot) — architecturally incompatible with the
#   pairwise model.predict([(query, doc), ...]) pattern rerank() uses below regardless of
#   the loading issues. Not a drop-in; would need a different reranker interface, not just
#   a model-string swap. Took 107s just to load standalone besides.
_PRIMARY_MODEL  = RERANKER_MODEL  # config.py already resolves the RERANKER_MODEL env var


@lru_cache(maxsize=1)
def _load_reranker():
    from sentence_transformers import CrossEncoder
    try:
        model = CrossEncoder(
            _PRIMARY_MODEL,
            max_length=RERANK_MAX_LENGTH,
        )
        log.info("Cross-encoder ready: %s", _PRIMARY_MODEL)
        return model
    except Exception as e:
        log.warning("Reranker load failed at max_length=%s: %s", RERANK_MAX_LENGTH, e)
        # Fallback to safe default
        try:
            model = CrossEncoder(_PRIMARY_MODEL, max_length=512)
            log.info("Cross-encoder ready (fallback 512): %s", _PRIMARY_MODEL)
            return model
        except Exception as e2:
            log.error("Reranker load failed: %s — reranking disabled", e2)
            return None


def rerank(
    query: str,
    candidates: list[dict],
    top_k: int = RERANK_OUTPUT_N,
    input_n: int = RERANK_INPUT_N,
) -> list[dict]:
    """
    Rerank candidates using cross-encoder.

    candidates: list of {id, text, metadata, ...}
    Returns top_k re-scored candidates with 'rerank_score' field.
    """
    if not candidates:
        return []

    # Take top-input_n for scoring (rest passed through unscored)
    to_score   = candidates[:input_n]
    pairs      = [(query, doc.get("text", "")[:RERANK_CHAR_LIMIT]) for doc in to_score]

    try:
        model = _load_reranker()
        if model is None:
            return candidates[:top_k]
        scores = model.predict(pairs, show_progress_bar=False)
    except Exception as e:
        log.error("Reranker error: %s — returning unranked", e)
        return candidates[:top_k]

    for doc, score in zip(to_score, scores):
        doc["rerank_score"] = float(score)

    scored = sorted(to_score, key=lambda x: x.get("rerank_score", 0), reverse=True)
    return scored[:top_k]
