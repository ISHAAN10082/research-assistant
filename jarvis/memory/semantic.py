"""
Semantic memory — manages the research knowledge base.
Handles chunking strategy, embedding, dedup, and sync.
"""
import hashlib
import logging
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Iterator

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from retrieval.dense  import upsert_chunks, delete_by_source, get_collection
from retrieval.sparse import add_documents, remove_by_source

log = logging.getLogger(__name__)

KB_COLLECTION = "research_kb"

# Chunking params
CHUNK_SIZE    = 512   # target tokens per chunk
CHUNK_OVERLAP = 64    # overlap tokens between chunks


def ingest_text(
    text:     str,
    source:   str,
    metadata: dict | None = None,
    level:    int = 0,
    use_late_chunking: bool = True,
) -> int:
    """
    Chunk, embed (with late chunking), and store text in ChromaDB + BM25.

    Late chunking (enabled by default) uses the full document's token
    representations to contextualize each chunk's embedding, substantially
    improving retrieval for multi-section documents.

    Returns number of chunks stored.
    """
    if not text.strip():
        return 0

    meta_base = metadata or {}
    meta_base.update({"source": source, "level": level})

    chunks    = list(_semantic_chunk(text, source))
    ids       = [_chunk_id(source, i) for i in range(len(chunks))]
    metadatas = [dict(meta_base, chunk_index=i) for i in range(len(chunks))]

    # ── Late chunking: embed using full document context ─────────────────────
    precomputed_vecs = None
    if use_late_chunking and len(chunks) > 1 and len(text) > 500:
        try:
            from retrieval.dense import late_chunk_embed
            precomputed_vecs = late_chunk_embed(text, chunks, prompt_name="document")
            log.debug(
                "Late chunking: %d chunks embedded with full-doc context (src=%s)",
                len(chunks), source,
            )
        except Exception as e:
            log.warning("Late chunking error for '%s': %s — using independent embed", source, e)

    # ChromaDB
    upsert_chunks(KB_COLLECTION, ids, chunks, metadatas, precomputed_vecs=precomputed_vecs)

    # BM25 (same chunks — BM25 uses raw text, no embeddings needed)
    bm25_docs = [{"id": cid, "text": txt, "metadata": meta}
                 for cid, txt, meta in zip(ids, chunks, metadatas)]
    add_documents(bm25_docs)

    log.info("Ingested %d chunks from '%s' (late_chunking=%s)", len(chunks), source, precomputed_vecs is not None)
    return len(chunks)


def remove_source(source: str):
    """Remove all chunks from a source (for re-ingestion)."""
    delete_by_source(KB_COLLECTION, source)
    remove_by_source(source)
    log.info("Removed source '%s' from KB", source)


def _chunk_id(source: str, index: int) -> str:
    h = hashlib.md5(source.encode()).hexdigest()[:8]
    return f"kb_{h}_{index:05d}"


def _semantic_chunk(text: str, source: str) -> Iterator[str]:
    """
    Split text into semantic chunks.
    Strategy: split at double-newlines (paragraphs), then join until CHUNK_SIZE,
    with CHUNK_OVERLAP sliding window.
    """
    # Normalize whitespace
    text = re.sub(r"\n{3,}", "\n\n", text.strip())

    # Split at paragraph boundaries
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]

    current_tokens = 0
    current_parts: list[str] = []
    overlap_buf:   list[str] = []

    for para in paragraphs:
        para_tokens = _approx_tokens(para)

        if current_tokens + para_tokens > CHUNK_SIZE and current_parts:
            yield "\n\n".join(current_parts)

            # Overlap: keep last few parts
            overlap_tokens = 0
            overlap_buf = []
            for part in reversed(current_parts):
                t = _approx_tokens(part)
                if overlap_tokens + t > CHUNK_OVERLAP:
                    break
                overlap_buf.insert(0, part)
                overlap_tokens += t

            current_parts  = list(overlap_buf)
            current_tokens = overlap_tokens

        current_parts.append(para)
        current_tokens += para_tokens

    if current_parts:
        yield "\n\n".join(current_parts)


def _approx_tokens(text: str) -> int:
    """Approximate token count (4 chars ≈ 1 token)."""
    return len(text) // 4


def contextual_ingest(
    text:     str,
    source:   str,
    metadata: dict | None = None,
    level:    int = 0,
) -> int:
    """
    Anthropic Contextual Retrieval: prepend a doc-level context blurb to every
    chunk before embedding, reducing retrieval failures by ~49%.

    Requires FEATURE_CONTEXTUAL_INGEST=1.  Off by default because it triples
    ingestion cost (one extra LLM call per chunk to generate the blurb).

    Falls back to regular ingest_text() if the LLM call fails.
    """
    from config import FEATURE_CONTEXTUAL_INGEST
    if not FEATURE_CONTEXTUAL_INGEST:
        return ingest_text(text, source, metadata, level)

    chunks = list(_semantic_chunk(text, source))
    if not chunks:
        return 0

    contextualized: list[str] = []
    doc_summary = text[:800]  # first 800 chars as document summary for LLM

    for chunk in chunks:
        try:
            blurb = _generate_context_blurb(doc_summary, chunk)
            contextualized.append(f"{blurb}\n\n{chunk}" if blurb else chunk)
        except Exception as e:
            log.warning("Contextual blurb failed for chunk in '%s': %s", source, e)
            contextualized.append(chunk)

    # Ingest with pre-contextualized chunks (skip late chunking — chunks already self-contained)
    meta_base = metadata or {}
    meta_base.update({"source": source, "level": level, "contextual": True})
    ids       = [_chunk_id(source, i) for i in range(len(contextualized))]
    metadatas = [dict(meta_base, chunk_index=i) for i in range(len(contextualized))]

    upsert_chunks(KB_COLLECTION, ids, contextualized, metadatas)
    bm25_docs = [{"id": cid, "text": txt, "metadata": meta}
                 for cid, txt, meta in zip(ids, contextualized, metadatas)]
    add_documents(bm25_docs)

    log.info("Contextual ingest: %d chunks from '%s'", len(contextualized), source)
    return len(contextualized)


def _generate_context_blurb(doc_summary: str, chunk: str) -> str:
    """
    Call GEMMA3_4B (fastest free Gemini model) to generate a 1-2 sentence
    context blurb that situates the chunk within the document.
    """
    import asyncio
    from inference.providers import chat_completion, Provider

    messages = [
        {
            "role": "user",
            "content": (
                f"Document (excerpt):\n{doc_summary}\n\n"
                f"Chunk:\n{chunk[:600]}\n\n"
                "Write 1-2 sentences that situate this chunk within the document "
                "so it can be found by retrieval. Be specific. No preamble."
            ),
        }
    ]

    async def _call():
        text = ""
        async for tok in chat_completion(Provider.GEMMA3_4B, messages, max_tokens=80, temperature=0.1, stream=False):
            text += tok
        return text.strip()

    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            # Already inside an async context — use a thread executor
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                future = ex.submit(asyncio.run, _call())
                return future.result(timeout=8)
        else:
            return loop.run_until_complete(_call())
    except Exception:
        return ""


def get_stats() -> dict:
    """Return KB statistics."""
    col   = get_collection(KB_COLLECTION)
    count = col.count()
    return {"total_chunks": count, "collection": KB_COLLECTION}
