"""
Episodic memory — Elementary Discourse Units (EDUs).

Each conversation turn is parsed for atomic facts → stored in ChromaDB.
Supports:
  - semantic recall (dense search on EDU text)
  - temporal decay (older EDUs weight less)
  - contradiction detection
  - access count tracking
"""
import asyncio
import json
import logging
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from typing import Optional

import math

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import EDU_DECAY_LAMBDA, EDU_DECAY_ALPHA, FOCUS_STACK_SIZE

log = logging.getLogger(__name__)

MEM_COLLECTION = "episodic_memory"

# EDU extraction system prompt suffix
EDU_SUFFIX = """

---
After your response, append a JSON block (do not show it to the user — wrap in <!-- --> HTML comments):
<!--EDU_JSON
{
  "edus": [
    {
      "text": "<atomic fact from this conversation turn>",
      "type": "<one of: fact|decision|preference|question|contradiction|plan>",
      "entities": ["<entity1>", "<entity2>"],
      "confidence": <float 0-1>,
      "supersedes": "<optional: edu_id this replaces>"
    }
  ]
}
EDU_JSON-->

Extract 1-5 EDUs per turn. Only include genuinely new or updated information."""


def extract_edus_from_response(response_text: str) -> list[dict]:
    """Parse EDU JSON block from LLM response."""
    import re
    pattern = r"<!--EDU_JSON\s*(.*?)\s*EDU_JSON-->"
    matches = re.findall(pattern, response_text, re.DOTALL)
    edus = []
    for match in matches:
        try:
            data = json.loads(match.strip())
            edus.extend(data.get("edus", []))
        except json.JSONDecodeError as e:
            log.debug("EDU JSON parse error: %s", e)
    return edus


def store_edus(edus: list[dict], conversation_id: str = "") -> list[str]:
    """Embed and store EDUs in ChromaDB episodic memory."""
    if not edus:
        return []

    now    = datetime.now(timezone.utc)
    now_ts = now.timestamp()
    ids    = []

    texts     = []
    metadatas = []
    doc_ids   = []

    for edu in edus:
        edu_id = f"edu_{int(now_ts)}_{uuid.uuid4().hex[:8]}"
        ids.append(edu_id)
        text = edu.get("text", "")
        if not text:
            continue

        texts.append(text)
        metadatas.append({
            "edu_id":          edu_id,
            "type":            edu.get("type", "fact"),
            "entities":        json.dumps(edu.get("entities", [])),
            "confidence":      edu.get("confidence", 0.8),
            "timestamp":       now_ts,
            "created_iso":     now.isoformat(),
            "conversation_id": conversation_id,
            "access_count":    0,
            "supersedes":      edu.get("supersedes", ""),
            "source":          "conversation",
        })
        doc_ids.append(edu_id)

    if texts:
        from retrieval.dense import upsert_chunks

        upsert_chunks(MEM_COLLECTION, doc_ids, texts, metadatas)
        log.debug("Stored %d EDUs", len(texts))

        # For EDUs the model didn't already flag as a contradiction, check for
        # unflagged near-duplicates so conflicts don't silently coexist with
        # equal weight in recall(). High-similarity-but-unreviewed matches are
        # logged (not auto-suppressed — the model's own explicit `type` +
        # `supersedes` tagging above is the higher-confidence signal recall()
        # actually acts on; pure embedding similarity can't reliably tell
        # "same claim, changed my mind" from "two related but compatible facts").
        for text, edu_meta in zip(texts, metadatas):
            if edu_meta["type"] == "contradiction":
                continue
            candidates = detect_contradictions(text)
            if candidates:
                log.debug(
                    "Possible unflagged contradiction for EDU %r: %s",
                    text[:80],
                    [c.get("id") for c in candidates],
                )

    return ids


def _metadata_entities(metadata: dict | None) -> set[str]:
    """Normalize stored EDU entities into a lowercase set for matching."""
    if not metadata:
        return set()

    raw = metadata.get("entities", [])
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            raw = [part.strip() for part in raw.split(",") if part.strip()]

    if not isinstance(raw, list):
        return set()

    return {
        str(entity).strip().lower()
        for entity in raw
        if str(entity).strip()
    }


def recall(
    query: str,
    top_k: int = 10,
    entity_filter: Optional[list[str]] = None,
    min_confidence: float = 0.3,
    min_score: float = 0.2,
) -> list[dict]:
    """
    Recall relevant EDUs by semantic similarity.
    Returns EDUs sorted by weighted score (semantic × recency × access).
    """
    if not (query or "").strip():
        min_score = -1.0

    from retrieval.dense import dense_search

    results = dense_search(MEM_COLLECTION, query, n_results=top_k * 3)
    if not results:
        return []

    now = time.time()
    filter_entities = {
        str(entity).strip().lower()
        for entity in (entity_filter or [])
        if str(entity).strip()
    }

    # EDUs the model explicitly marked as superseded by a later contradiction —
    # these shouldn't compete on equal footing with the fact that replaced them.
    superseded_ids = {
        r.get("metadata", {}).get("supersedes")
        for r in results
        if r.get("metadata", {}).get("type") == "contradiction"
        and r.get("metadata", {}).get("supersedes")
    }

    weighted = []
    for r in results:
        meta = r.get("metadata", {})
        if r.get("score", 0.0) < min_score:
            continue
        if meta.get("confidence", 1.0) < min_confidence:
            continue

        # Temporal decay
        age_days  = (now - meta.get("timestamp", now)) / 86_400
        recency   = math.exp(-EDU_DECAY_LAMBDA * age_days)
        access    = meta.get("access_count", 0)

        # Composite weight
        weight = EDU_DECAY_ALPHA * recency + (1 - EDU_DECAY_ALPHA) * min(access / 10.0, 1.0)
        entity_matches = 0
        if filter_entities:
            entity_matches = len(filter_entities & _metadata_entities(meta))
        entity_boost = min(1.35, 1.0 + 0.12 * entity_matches) if entity_matches else 0.92 if filter_entities else 1.0
        r["weighted_score"] = r.get("score", 0) * (0.5 + 0.5 * weight) * entity_boost

        if r.get("id") in superseded_ids:
            r["weighted_score"] *= 0.15
            r["superseded"] = True

        weighted.append(r)

    weighted.sort(key=lambda x: x["weighted_score"], reverse=True)

    # Increment access count for top results
    top = weighted[:top_k]
    _increment_access(top)
    return top


def _increment_access(docs: list[dict]):
    """Increment access_count for retrieved EDUs."""
    from retrieval.dense import get_collection

    col = get_collection(MEM_COLLECTION)
    for doc in docs:
        doc_id = doc.get("id", "")
        meta   = doc.get("metadata", {})
        if doc_id and meta:
            meta["access_count"] = meta.get("access_count", 0) + 1
            try:
                col.update(ids=[doc_id], metadatas=[meta])
            except Exception:
                pass


def apply_temporal_decay():
    """
    No-op by design. Used to precompute a `decay_weight` field nothing read —
    recall() already computes the identical formula live, at query time, which
    is strictly more accurate than a nightly-precomputed value (decay changes
    continuously; a number computed at 2AM is already stale by the next
    query). Kept as a callable so its schedulers (pipeline/nightly.py's
    job1_memory_consolidation, agents/heartbeat.py's cleanup_memory) don't
    need restructuring.
    """
    return


def detect_contradictions(new_edu_text: str, threshold: float = 0.90) -> list[dict]:
    """
    Find existing EDUs that might contradict the new EDU
    (high similarity but potentially conflicting content).
    """
    from retrieval.dense import dense_search

    similar = dense_search(MEM_COLLECTION, new_edu_text, n_results=5)
    # Flag high-similarity EDUs as potential contradictions for LLM review
    return [r for r in similar if r.get("score", 0) > threshold]


def format_for_context(edus: list[dict], max_chars: int = 2000) -> str:
    """Format EDUs as a readable context block for the system prompt."""
    if not edus:
        return ""

    lines = ["[Relevant memory:]"]
    total = 0
    for edu in edus:
        text = edu.get("text", "")
        meta = edu.get("metadata", {})
        ts   = meta.get("created_iso", "")[:10]
        etype = meta.get("type", "fact")
        line = f"• [{ts}] ({etype}) {text}"
        if total + len(line) > max_chars:
            break
        lines.append(line)
        total += len(line)

    return "\n".join(lines)
