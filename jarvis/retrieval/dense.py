"""
Dense retrieval — ChromaDB + nomic-embed-text-v1.5 with Matryoshka two-phase search.

Two collections:
  research_kb     — document chunks + summaries
  episodic_memory — conversation EDUs
"""
import logging
import os
import sys
import threading
from typing import Optional

import chromadb
import numpy as np
from chromadb.config import Settings
from sentence_transformers import SentenceTransformer

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import (
    CHROMA_DIR, EMBED_MODEL,
    DENSE_TOP_N, RRF_K,
)

log = logging.getLogger(__name__)

# ─── Embedding model readiness signal ──────────────────────────────────────────
# Set to True once the embedding model has been loaded at least once.
# Engine checks this before the first retrieval call so it can wait gracefully
# rather than time out with 0 chunks.
embed_model_ready = threading.Event()

# dense_search() degrades to [] instead of blocking when the model isn't
# ready yet (see below) — but something still has to actually load it. Normally
# that's main.py's startup warmup thread; this guarantees it happens even if
# warmup was skipped (--no-warmup / JARVIS_SKIP_WARMUP), so degradation is
# temporary rather than permanent.
_bg_load_triggered = threading.Event()


def _trigger_background_load() -> None:
    # Two threads can race past this check and both spawn a loader thread —
    # harmless: get_embed_model() is itself lock-protected against duplicate
    # construction, so the loser just blocks briefly and returns the same
    # cached instance.
    if _bg_load_triggered.is_set():
        return
    _bg_load_triggered.set()
    threading.Thread(target=get_embed_model, daemon=True, name="embed-model-lazy-load").start()

# ─── Embedding model (singleton) ──────────────────────────────────────────────
# Plain lru_cache calls the wrapped function *outside* its lock on a cache
# miss, so two threads racing the first call (now possible since retrieval's
# local searches run concurrently via run_in_executor) can both construct a
# model — or worse, both trip into chromadb's underlying client init below,
# which throws on concurrent first construction. Double-checked lock instead.
_embed_model_lock = threading.Lock()
_embed_model: Optional[SentenceTransformer] = None


def _embed_device() -> str:
    """
    nomic-embed-text-v1.5 is pinned to CPU deliberately — MPS causes issues
    with it specifically. That pin is nomic-specific, not a general rule:
    directly measured Qwen/Qwen3-Embedding-0.6B at ~35-45ms on MPS once warm
    vs. ~155-196ms on CPU for the same model (REFACTOR_PLAN.md step 02c) —
    an ~4x win. Other models default to MPS if available.
    """
    if "nomic" in EMBED_MODEL.lower():
        return "cpu"
    try:
        import torch
        if torch.backends.mps.is_available():
            return "mps"
    except Exception:
        pass
    return "cpu"


def get_embed_model() -> SentenceTransformer:
    global _embed_model
    if _embed_model is None:
        with _embed_model_lock:
            if _embed_model is None:
                device = _embed_device()
                log.info("Loading embedding model: %s (device=%s)", EMBED_MODEL, device)
                model = SentenceTransformer(
                    EMBED_MODEL,
                    trust_remote_code=True,
                    device=device,
                )
                embed_model_ready.set()    # signal: model is loaded, retrieval is safe
                log.info("Embedding model ready")
                _embed_model = model
    return _embed_model


def _get_prompt_name(base_prompt_name: str) -> str | None:
    """
    Different embedding models use different prompt_name schemes.
    Returns the correct prompt_name for the loaded model, or None if the
    model uses raw text (e.g. Qwen3-Embedding uses task= kwarg instead).
    """
    model_id = EMBED_MODEL.lower()
    if "qwen" in model_id:
        # Qwen3-Embedding does not use sentence-transformers prompt_name;
        # it uses model.encode(texts, task="retrieval.passage" | "retrieval.query")
        return None
    # nomic, bge-m3, and most other models use ST prompt_name
    return base_prompt_name


def embed(texts: list[str], prompt_name: str = "document") -> np.ndarray:
    """
    Embed texts using the configured embedding model.

    Supports:
      - nomic-embed-text-v1.5: prompt_name='document'|'query'
      - Qwen3-Embedding: task='retrieval.passage'|'retrieval.query'
      - BAAI/bge-m3 and others: prompt_name passthrough (ignored if not supported)

    prompt_name: 'document' (indexing) or 'query' (search).
    """
    model = get_embed_model()
    resolved = _get_prompt_name(prompt_name)

    if resolved is None:
        # Qwen3-Embedding path — uses task= instead of prompt_name=
        task = (
            "retrieval.query"   if prompt_name == "query"
            else "retrieval.passage"
        )
        try:
            vecs = model.encode(
                texts,
                task              = task,
                batch_size        = 32,
                show_progress_bar = False,
                normalize_embeddings = True,
            )
        except TypeError:
            # Model doesn't support task= kwarg — fall back to plain encode
            vecs = model.encode(
                texts,
                batch_size        = 32,
                show_progress_bar = False,
                normalize_embeddings = True,
            )
    else:
        vecs = model.encode(
            texts,
            prompt_name          = resolved,
            batch_size           = 32,
            show_progress_bar    = False,
            normalize_embeddings = True,
        )
    return np.array(vecs, dtype=np.float32)


def embed_matryoshka(texts: list[str], prompt_name: str = "document", dim: int = 256) -> np.ndarray:
    """
    Matryoshka embedding: embed at full dimensionality, then truncate to `dim`.
    6x compression for Qwen3-Embedding (1536 → 256) with <2% retrieval loss.
    For first-pass candidate retrieval before full-dim reranking.
    """
    full = embed(texts, prompt_name)
    if full.shape[1] <= dim:
        return full
    truncated = full[:, :dim]
    # Re-normalize after truncation
    norms = np.linalg.norm(truncated, axis=1, keepdims=True)
    norms = np.maximum(norms, 1e-8)
    return (truncated / norms).astype(np.float32)


def late_chunk_embed(
    full_text: str,
    chunk_texts: list[str],
    prompt_name: str = "document",
) -> np.ndarray:
    """
    Late chunking: embed chunks using token-level representations from the
    full document context, rather than embedding each chunk independently.

    This preserves inter-chunk context, dramatically improving retrieval
    quality for documents where adjacent chunks are thematically related.

    Method:
      1. Tokenize the full document (up to model max_length=8192).
      2. Run transformer forward pass → get per-token embeddings.
      3. Locate each chunk's span in the token sequence (via offset mapping).
      4. Mean-pool token embeddings within each chunk's span.
      5. L2-normalize each chunk embedding.

    Falls back to independent chunk embedding if tokenizer/torch unavailable.

    Returns: np.ndarray shape (len(chunk_texts), embed_dim)
    """
    if not chunk_texts:
        return np.empty((0, get_embed_model().get_sentence_embedding_dimension()), dtype=np.float32)

    try:
        import torch
        model = get_embed_model()

        # Prompt prefix for the full-document tokenization.
        # nomic: "search_document:" / "search_query:"
        # Qwen3-Embedding and BAAI/bge-m3: no prefix needed (handled via task= kwarg)
        _model_id = EMBED_MODEL.lower()
        if "nomic" in _model_id:
            prefix = "search_document: " if prompt_name == "document" else "search_query: "
        else:
            prefix = ""

        # ── Step 1: tokenize the full document with offset mapping ──────────
        tokenizer = model.tokenizer
        full_encoded = tokenizer(
            prefix + full_text,
            return_offsets_mapping=True,
            return_tensors="pt",
            max_length=8192,
            truncation=True,
            padding=False,
        )
        offset_mapping = full_encoded.pop("offset_mapping")[0].tolist()
        prefix_len = len(prefix)

        # ── Step 2: forward pass to get token embeddings ────────────────────
        with torch.no_grad():
            # Use the first module (Transformer) of the SentenceTransformer
            transformer_module = model._first_module()
            input_ids      = full_encoded["input_ids"]
            attention_mask = full_encoded["attention_mask"]
            # Run the HuggingFace model
            hf_model = transformer_module.auto_model
            hf_out   = hf_model(
                input_ids=input_ids,
                attention_mask=attention_mask,
            )
            token_embs = hf_out.last_hidden_state[0]  # (seq_len, dim)

        # ── Step 3: locate each chunk in full_text by char position ─────────
        # Build char→offset_idx lookup (token start char positions)
        # offset_mapping: [(start, end), ...] relative to the prefixed text
        # We must subtract prefix_len to get positions in full_text

        # Find cumulative character positions of each chunk in full_text
        chunk_char_spans: list[tuple[int, int]] = []
        cursor = 0
        for chunk in chunk_texts:
            # Find chunk start in full_text (after cursor)
            idx = full_text.find(chunk[:80].strip(), cursor)
            if idx == -1:
                # fallback: sequential position
                idx = cursor
            end = idx + len(chunk)
            chunk_char_spans.append((idx, end))
            cursor = max(cursor, idx)

        # ── Step 4: for each chunk, find tokens that overlap its span ────────
        chunk_embeddings = []
        for (c_start, c_end) in chunk_char_spans:
            # Adjust for prefix: token offsets are relative to "prefix + full_text"
            adj_start = c_start + prefix_len
            adj_end   = c_end   + prefix_len

            token_indices = [
                i for i, (t_s, t_e) in enumerate(offset_mapping)
                if t_e > adj_start and t_s < adj_end and t_e > 0
            ]

            if token_indices:
                span_emb = token_embs[token_indices].mean(dim=0)
            else:
                # Fallback: embed chunk independently
                span_emb = torch.tensor(
                    embed([chunk_texts[len(chunk_embeddings)]], prompt_name)[0],
                    dtype=torch.float32,
                )

            # L2 normalize
            span_emb = span_emb / (span_emb.norm(dim=-1, keepdim=True) + 1e-8)
            chunk_embeddings.append(span_emb.cpu().numpy())

        return np.array(chunk_embeddings, dtype=np.float32)

    except Exception as e:
        log.warning("Late chunking failed (%s), falling back to independent embedding", e)
        return embed(chunk_texts, prompt_name=prompt_name)


# ─── ChromaDB client (singleton) ─────────────────────────────────────────────
# Same concurrent-first-call hazard as get_embed_model() above — chromadb's
# SharedSystemClient._create_system_if_not_exists raises KeyError if two
# threads race PersistentClient() for the same path before either finishes.
# Reproduced directly: two threads calling get_chroma() for the first time
# in a fresh process throws every time. Double-checked lock instead of
# lru_cache, which doesn't serialize the call itself, only the cache write.
_chroma_lock = threading.Lock()
_chroma_client: Optional[chromadb.Client] = None


def get_chroma() -> chromadb.Client:
    global _chroma_client
    if _chroma_client is None:
        with _chroma_lock:
            if _chroma_client is None:
                _chroma_client = chromadb.PersistentClient(
                    path     = str(CHROMA_DIR),
                    settings = Settings(anonymized_telemetry=False),
                )
    return _chroma_client


def get_collection(name: str) -> chromadb.Collection:
    client = get_chroma()
    return client.get_or_create_collection(
        name     = name,
        metadata = {"hnsw:space": "cosine"},
    )


# ─── CRUD ────────────────────────────────────────────────────────────────────

def upsert_chunks(
    collection_name: str,
    ids:       list[str],
    texts:     list[str],
    metadatas: list[dict],
    precomputed_vecs: np.ndarray | None = None,
):
    """Embed and upsert documents into a ChromaDB collection.

    If precomputed_vecs is provided (e.g., from late_chunk_embed), they are
    used directly instead of re-embedding — avoids double embedding cost.
    """
    if not texts:
        return

    if precomputed_vecs is not None:
        vecs = precomputed_vecs.tolist()
    else:
        vecs = embed(texts, prompt_name="document").tolist()

    col  = get_collection(collection_name)
    col.upsert(ids=ids, embeddings=vecs, documents=texts, metadatas=metadatas)
    log.debug("Upserted %d chunks into '%s'", len(texts), collection_name)


def delete_by_source(collection_name: str, source: str):
    """Remove all chunks with metadata.source == source."""
    col = get_collection(collection_name)
    results = col.get(where={"source": source}, include=[])
    if results["ids"]:
        col.delete(ids=results["ids"])
        log.info("Deleted %d chunks from '%s' (source=%s)",
                 len(results["ids"]), collection_name, source)


# ─── Dense retrieval ─────────────────────────────────────────────────────────

def dense_search(
    collection_name: str,
    query: str,
    n_results: int = DENSE_TOP_N,
    where: Optional[dict] = None,
) -> list[dict]:
    """
    Two-phase Matryoshka search:
      Phase 1: embed query (full dimensionality of EMBED_MODEL), query ChromaDB (HNSW, cosine), get top-200
      Phase 2: re-score top-200 with full embeddings, return top-n_results

    Returns list of dicts with keys: id, text, metadata, score
    """
    # Degrade instantly instead of blocking on get_embed_model()'s load lock —
    # callers on the interactive path (retrieve(), memory recall) already
    # fall back to sparse/external/memory results when dense comes back
    # empty; better to skip than to stall the whole query on a cold model.
    # Still kick off loading in the background so this is temporary, not
    # permanent, even if startup warmup was skipped.
    if not embed_model_ready.is_set():
        _trigger_background_load()
        return []

    col   = get_collection(collection_name)
    count = col.count()
    if count == 0:
        return []

    # Query vector (full dimensionality of EMBED_MODEL, normalized)
    q_vec = embed([query], prompt_name="query")[0]

    # Phase 1: HNSW search — ChromaDB handles this efficiently
    n_candidates = min(count, max(200, n_results * 4))
    kwargs = {"query_embeddings": [q_vec.tolist()], "n_results": n_candidates,
              "include": ["embeddings", "documents", "metadatas", "distances"]}
    if where:
        kwargs["where"] = where

    try:
        raw = col.query(**kwargs)
    except Exception as e:
        log.error("ChromaDB query error: %s", e)
        return []

    if not raw["ids"] or not raw["ids"][0]:
        return []

    ids       = raw["ids"][0]
    texts     = raw["documents"][0]
    metas     = raw["metadatas"][0]
    distances = raw["distances"][0]

    # Phase 2: re-score with full dot-product (already normalized, so cosine = dot)
    # ChromaDB already returns cosine distance; convert to similarity
    results = []
    for i, (doc_id, text, meta, dist) in enumerate(zip(ids, texts, metas, distances)):
        similarity = 1.0 - dist   # cosine distance → similarity
        results.append({
            "id":       doc_id,
            "text":     text,
            "metadata": meta,
            "score":    similarity,
            "rank":     i + 1,
        })

    # Sort by score descending, take top-n
    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:n_results]
