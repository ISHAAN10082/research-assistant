"""
Re-embed research_kb and episodic_memory with the currently configured
EMBED_MODEL (REFACTOR_PLAN.md step 02c).

Referenced by config.py's own comment ("run: python -m jarvis.pipeline.reembed")
but didn't exist until now. Both collections share one embedding model, so
both must be re-embedded together — mixing old and new embedding spaces in
the same collection makes cosine similarity comparisons meaningless.

Usage (from the jarvis/ directory, with the target model already set):
  EMBED_MODEL=Qwen/Qwen3-Embedding-0.6B python pipeline/reembed.py
"""
import logging
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("reembed")

_BATCH_SIZE = 64


def _reembed_collection(collection_name: str) -> int:
    from retrieval.dense import get_chroma, embed

    client = get_chroma()
    col = client.get_or_create_collection(name=collection_name, metadata={"hnsw:space": "cosine"})
    count = col.count()
    if count == 0:
        log.info("%s: empty, nothing to re-embed", collection_name)
        return 0

    log.info("%s: fetching %d existing entries...", collection_name, count)
    existing = col.get(limit=count, include=["documents", "metadatas"])
    ids, docs, metas = existing["ids"], existing["documents"], existing["metadatas"]

    log.info("%s: re-embedding %d documents...", collection_name, len(ids))
    t0 = time.perf_counter()
    all_vecs: list = []
    for i in range(0, len(docs), _BATCH_SIZE):
        batch = docs[i:i + _BATCH_SIZE]
        vecs = embed(batch, prompt_name="document")
        all_vecs.extend(vecs.tolist())
        log.info("%s: embedded %d/%d", collection_name, min(i + _BATCH_SIZE, len(docs)), len(docs))
    dt = time.perf_counter() - t0
    log.info("%s: embedding took %.1fs (%.1f docs/s)", collection_name, dt, len(docs) / dt)

    # Delete + recreate rather than upsert-in-place, so no stale-dimension
    # vectors from the old model can linger if this collection's dimension
    # changed (e.g. nomic's 768-d -> Qwen3-Embedding-0.6B's 1024-d).
    client.delete_collection(collection_name)
    fresh = client.get_or_create_collection(name=collection_name, metadata={"hnsw:space": "cosine"})
    fresh.upsert(ids=ids, embeddings=all_vecs, documents=docs, metadatas=metas)
    log.info("%s: done, %d entries in the fresh collection", collection_name, fresh.count())
    return len(ids)


def main():
    import retrieval.dense as dense_mod
    from config import EMBED_MODEL

    # Force CPU for this one-time batch job regardless of _embed_device()'s
    # runtime choice. Directly reproduced an MPS OOM here: one batch tried to
    # allocate a ~14.6GB MTLBuffer and crashed the process, most likely
    # Qwen3's attention on a long (~13K char) document without a memory-
    # efficient kernel on MPS. Runtime query embedding stays MPS (short
    # queries only, verified fine); this bulk job — with real document
    # lengths up to 13K+ chars — is safer done on CPU. Reliability matters
    # more than speed for a one-time migration.
    dense_mod._embed_device = lambda: "cpu"
    log.info("Re-embedding with EMBED_MODEL=%s (forced device=cpu for this batch job)", EMBED_MODEL)
    dense_mod.get_embed_model()  # load + fail fast here if the model is broken, before mutating anything

    total = 0
    for collection_name in ("research_kb", "episodic_memory"):
        total += _reembed_collection(collection_name)

    log.info("Re-embedded %d total documents. Restart Jarvis so all processes pick up the change.", total)


if __name__ == "__main__":
    main()
