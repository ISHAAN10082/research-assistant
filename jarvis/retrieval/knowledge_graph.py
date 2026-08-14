"""
Lightweight Knowledge Graph for multi-hop retrieval.

Builds an entity co-occurrence graph from KB summaries and expands queries
with related entities during retrieval.

Persisted separately from memory/lightrag.py's graph (`{entities, relations,
community_summaries}` schema) even though both live under ~/.jarvis/ — this
module's `{nodes, edges}` co-occurrence graph used to share lightrag's exact
filename, so whichever nightly job wrote last silently clobbered the other's
schema. Keep GRAPH_PATH distinct from lightrag's _GRAPH_PATH.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
from collections import defaultdict
from itertools import combinations
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from config import JARVIS_DIR

log = logging.getLogger(__name__)

GRAPH_PATH = Path(JARVIS_DIR) / "kg_cooccurrence.json"

_STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "if", "then", "this", "that", "these", "those",
    "we", "they", "it", "its", "their", "our", "your", "his", "her", "from", "with",
    "for", "in", "on", "at", "by", "of", "to", "as", "is", "are", "was", "were",
    "be", "been", "being", "into", "over", "under", "between", "across",
}


def extract_entities(text: str, max_entities: int = 12) -> list[str]:
    """Extract simple entities from text using regex heuristics."""
    if not text:
        return []

    candidates: list[str] = []

    # Abbreviations: EEG, ADHD, CNN, LSTM, etc.
    candidates += re.findall(r"\b[A-Z]{2,}(?:[A-Z0-9\-]{1,6})?\b", text)

    # Capitalized phrases: "Riemannian Geometry", "Deep Learning"
    cap_phrases = re.findall(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}\b", text)
    candidates += cap_phrases

    # Filter and normalize
    cleaned: list[str] = []
    seen = set()
    for c in candidates:
        c = c.strip()
        if len(c) < 3:
            continue
        if c.lower() in _STOPWORDS:
            continue
        if c.lower() in seen:
            continue
        seen.add(c.lower())
        cleaned.append(c)

    return cleaned[:max_entities]


class KnowledgeGraph:
    """Simple co-occurrence graph with weighted edges."""
    def __init__(self):
        self.nodes: dict[str, int] = {}
        self.edges: dict[str, dict[str, float]] = defaultdict(dict)

    def add_entities(self, entities: list[str]):
        if len(entities) < 2:
            return
        for e in entities:
            self.nodes[e] = self.nodes.get(e, 0) + 1
        for a, b in combinations(entities, 2):
            if a == b:
                continue
            self.edges[a][b] = self.edges[a].get(b, 0.0) + 1.0
            self.edges[b][a] = self.edges[b].get(a, 0.0) + 1.0

    def add_texts(self, texts: list[str], max_entities_per_doc: int = 10):
        for t in texts:
            ents = extract_entities(t, max_entities=max_entities_per_doc)
            self.add_entities(ents)

    def neighbors(self, entity: str, top_n: int = 5) -> list[str]:
        if entity not in self.edges:
            return []
        items = sorted(self.edges[entity].items(), key=lambda x: -x[1])
        return [e for e, _ in items[:top_n]]

    def to_dict(self) -> dict:
        return {
            "nodes": self.nodes,
            "edges": {k: dict(v) for k, v in self.edges.items()},
        }

    @classmethod
    def from_dict(cls, data: dict) -> "KnowledgeGraph":
        kg = cls()
        kg.nodes = {k: int(v) for k, v in (data.get("nodes") or {}).items()}
        edges = data.get("edges") or {}
        for src, nbrs in edges.items():
            kg.edges[src] = {k: float(v) for k, v in (nbrs or {}).items()}
        return kg


_graph_cache: dict[str, object] = {"mtime": 0.0, "graph": None}


def load_graph() -> KnowledgeGraph:
    """Load graph from disk (cached by mtime)."""
    try:
        if GRAPH_PATH.exists():
            mtime = GRAPH_PATH.stat().st_mtime
            cached_mtime = _graph_cache.get("mtime", 0.0)
            if _graph_cache.get("graph") is not None and mtime == cached_mtime:
                return _graph_cache["graph"]  # type: ignore[return-value]

            data = json.loads(GRAPH_PATH.read_text(encoding="utf-8"))
            kg = KnowledgeGraph.from_dict(data)
            _graph_cache["graph"] = kg
            _graph_cache["mtime"] = mtime
            return kg
    except Exception as e:
        log.debug("Knowledge graph load failed: %s", e)

    kg = KnowledgeGraph()
    _graph_cache["graph"] = kg
    _graph_cache["mtime"] = 0.0
    return kg


def save_graph(kg: KnowledgeGraph):
    try:
        GRAPH_PATH.write_text(json.dumps(kg.to_dict(), ensure_ascii=True), encoding="utf-8")
        _graph_cache["graph"] = kg
        _graph_cache["mtime"] = GRAPH_PATH.stat().st_mtime
    except Exception as e:
        log.debug("Knowledge graph save failed: %s", e)


def build_graph_from_kb(max_docs: int = 800, level: int = 1) -> int:
    """
    Build/refresh graph from KB chunks (prefers level-1 summaries).
    Returns number of entities ingested.
    """
    try:
        from retrieval.dense import get_collection
        from memory.semantic import KB_COLLECTION

        col = get_collection(KB_COLLECTION)
        where = {"level": {"$eq": level}} if level is not None else None
        if where is None:
            results = col.get(
                limit=max_docs,
                include=["documents", "metadatas"],
            )
        else:
            results = col.get(
                limit=max_docs,
                include=["documents", "metadatas"],
                where=where,
            )
        docs = results.get("documents") or []
        if not docs:
            # Fallback to base chunks if no level-1 summaries
            if level != 0:
                return build_graph_from_kb(max_docs=max_docs, level=0)
            return 0

        kg = load_graph()
        kg.add_texts(docs, max_entities_per_doc=10)
        save_graph(kg)
        return len(kg.nodes)
    except Exception as e:
        log.debug("Knowledge graph build failed: %s", e)
        return 0


def expand_query_with_graph(query: str, top_n: int = 5) -> list[str]:
    """Return related entities for query expansion."""
    kg = load_graph()
    entities = extract_entities(query, max_entities=6)
    if not entities:
        return []

    scores: dict[str, float] = defaultdict(float)
    entity_lc = {e.lower() for e in entities}
    for ent in entities:
        for nbr, weight in (kg.edges.get(ent) or {}).items():
            if nbr.lower() in entity_lc:
                continue
            scores[nbr] += float(weight)

    ranked = sorted(scores.items(), key=lambda x: -x[1])
    return [e for e, _ in ranked[:top_n]]
