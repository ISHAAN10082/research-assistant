"""
Sparse retrieval — BM25s (pure NumPy, 500x faster than rank_bm25).
Index lives in-memory and is persisted to disk for fast reload.
"""
import logging
import os
import pickle
import sys
from pathlib import Path
from typing import Optional

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import BM25_INDEX, SPARSE_TOP_N

log = logging.getLogger(__name__)

# BM25 corpus: list of (doc_id, text) tuples, indexed in-memory
_bm25_retriever  = None   # bm25s.BM25 instance
_bm25_doc_store: list[dict] = []   # [{id, text, metadata}]


def _get_retriever():
    global _bm25_retriever
    return _bm25_retriever


def build_index(docs: list[dict]):
    """
    Build BM25 index from scratch.
    docs: list of {id, text, metadata}
    """
    global _bm25_retriever, _bm25_doc_store

    try:
        import bm25s
    except ImportError:
        log.error("bm25s not installed. Run: pip install bm25s")
        return

    if not docs:
        return

    _bm25_doc_store = docs
    corpus = [d["text"] for d in docs]

    log.info("Building BM25 index for %d documents...", len(corpus))
    tokenized = bm25s.tokenize(corpus, stopwords="en")
    _bm25_retriever = bm25s.BM25()
    _bm25_retriever.index(tokenized)
    log.info("BM25 index built")

    _save_index()


def add_documents(new_docs: list[dict]):
    """
    Incrementally add documents — rebuilds the index.
    For small KBs (<100K docs) this is fast (<1s).
    """
    global _bm25_doc_store

    # Deduplicate by id
    existing_ids = {d["id"] for d in _bm25_doc_store}
    fresh = [d for d in new_docs if d["id"] not in existing_ids]
    if not fresh:
        return

    all_docs = _bm25_doc_store + fresh
    build_index(all_docs)


def remove_by_source(source: str):
    """Remove all docs with metadata.source == source and rebuild."""
    global _bm25_doc_store
    filtered = [d for d in _bm25_doc_store if d.get("metadata", {}).get("source") != source]
    if len(filtered) != len(_bm25_doc_store):
        build_index(filtered)


def search(query: str, n_results: int = SPARSE_TOP_N) -> list[dict]:
    """
    BM25 search. Returns list of {id, text, metadata, score, rank}.
    """
    global _bm25_retriever, _bm25_doc_store

    if _bm25_retriever is None:
        _load_index()

    if _bm25_retriever is None or not _bm25_doc_store:
        return []

    try:
        import bm25s
        tokenized_query = bm25s.tokenize(query, stopwords="en")
        raw_results, scores = _bm25_retriever.retrieve(
            tokenized_query,
            corpus=_bm25_doc_store,
            k=min(n_results, len(_bm25_doc_store)),
        )
    except Exception as e:
        log.error("BM25 search error: %s", e)
        return []

    results = []
    for i, (doc, score) in enumerate(zip(raw_results[0], scores[0])):
        if isinstance(doc, dict):
            results.append({
                "id":       doc.get("id", f"bm25_{i}"),
                "text":     doc.get("text", ""),
                "metadata": doc.get("metadata", {}),
                "score":    float(score),
                "rank":     i + 1,
            })

    return results


def _save_index():
    try:
        state = {"docs": _bm25_doc_store}
        # Save retriever separately using bm25s native save
        import bm25s
        save_dir = BM25_INDEX.parent / "bm25s_index"
        save_dir.mkdir(parents=True, exist_ok=True)
        _bm25_retriever.save(str(save_dir))
        with open(BM25_INDEX, "wb") as f:
            pickle.dump(state, f)
        log.debug("BM25 index saved (%d docs)", len(_bm25_doc_store))
    except Exception as e:
        log.warning("BM25 save failed: %s", e)


def _load_index():
    global _bm25_retriever, _bm25_doc_store

    if not BM25_INDEX.exists():
        return

    try:
        import bm25s
        with open(BM25_INDEX, "rb") as f:
            state = pickle.load(f)
        _bm25_doc_store = state.get("docs", [])

        save_dir = BM25_INDEX.parent / "bm25s_index"
        if save_dir.exists():
            _bm25_retriever = bm25s.BM25.load(str(save_dir))
            log.info("BM25 index loaded (%d docs)", len(_bm25_doc_store))
    except Exception as e:
        log.warning("BM25 load failed: %s — rebuilding", e)


def get_all_docs() -> list[dict]:
    return list(_bm25_doc_store)
