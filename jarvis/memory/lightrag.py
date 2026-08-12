"""
LightRAG-inspired Knowledge Graph Memory
(Based on ICLR 2025: "LightRAG: Simple and Fast Retrieval-Augmented Generation")

Builds an entity-relation knowledge graph from every ingested text chunk.
Two query modes (matching the paper's LOCAL / GLOBAL / HYBRID strategy):

  LOCAL  — find relevant entity nodes → BFS N-hop neighbourhood → context
  GLOBAL — community detection (greedy modularity) → summarise communities → context
  HYBRID — RRF-merge LOCAL + GLOBAL (default for most queries)

For M4 Air constraints:
  - Entity extraction: regex heuristics (no extra models / deps)
  - Optional LLM-assisted extraction for higher quality (async, on-demand)
  - Graph backend: NetworkX (already in requirements)
  - Persistence: plain JSON at ~/.jarvis/knowledge_graph.json
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional, Callable, Awaitable

import networkx as nx

log = logging.getLogger(__name__)

_GRAPH_PATH = Path.home() / ".jarvis" / "knowledge_graph.json"
_COMMUNITY_CACHE: dict[int, str] = {}  # community_id → summary string


# ── Data classes ──────────────────────────────────────────────────────────────

@dataclass
class Entity:
    name: str
    type: str           # concept | person | method | tool | paper | place
    description: str = ""
    sources: list[str] = field(default_factory=list)
    frequency: int = 1


@dataclass
class Relation:
    source: str
    target: str
    relation: str       # uses | improves | contradicts | implements | is-a | related-to
    weight: float = 1.0
    source_text: str = ""


# ── Core class ────────────────────────────────────────────────────────────────

class LightRAGMemory:
    """
    Knowledge graph memory with LOCAL + GLOBAL + HYBRID retrieval.

    Usage::

        kg = get_lightrag()
        kg.add_text("RAPTOR builds recursive summary trees from documents.")
        ctx = kg.format_for_prompt("How does RAPTOR work?")
    """

    def __init__(self) -> None:
        self.graph: nx.DiGraph = nx.DiGraph()
        self._entity_index: dict[str, Entity] = {}   # lowercase name → Entity
        self._communities: list[frozenset] = []
        self._community_summaries: dict[int, str] = {}
        self._dirty: bool = False
        self._load()

    # ── Persistence ───────────────────────────────────────────────────────────

    def _load(self) -> None:
        if not _GRAPH_PATH.exists():
            return
        try:
            data = json.loads(_GRAPH_PATH.read_text(encoding="utf-8"))
            for e_data in data.get("entities", []):
                ent = Entity(**{k: e_data[k] for k in Entity.__dataclass_fields__ if k in e_data})
                self._entity_index[ent.name.lower()] = ent
                self.graph.add_node(ent.name, type=ent.type, freq=ent.frequency,
                                    description=ent.description)
            for r_data in data.get("relations", []):
                self.graph.add_edge(
                    r_data["source"], r_data["target"],
                    relation=r_data.get("relation", "related-to"),
                    weight=float(r_data.get("weight", 1.0)),
                )
            self._community_summaries = {
                int(k): v for k, v in data.get("community_summaries", {}).items()
            }
            log.info("LightRAG: loaded %d entities, %d relations",
                     len(self._entity_index), self.graph.number_of_edges())
        except Exception as exc:
            log.warning("LightRAG load error: %s", exc)

    def save(self) -> None:
        entities = [asdict(e) for e in self._entity_index.values()]
        relations = [
            {"source": u, "target": v,
             "relation": d.get("relation", ""), "weight": d.get("weight", 1.0), "source_text": ""}
            for u, v, d in self.graph.edges(data=True)
        ]
        _GRAPH_PATH.write_text(
            json.dumps({"entities": entities, "relations": relations,
                        "community_summaries": self._community_summaries}, indent=2),
            encoding="utf-8",
        )
        self._dirty = False

    def save_if_dirty(self) -> None:
        if self._dirty:
            self.save()

    # ── Entity extraction (heuristic) ─────────────────────────────────────────

    def _extract_entities_heuristic(self, text: str) -> list[tuple[str, str]]:
        """
        Fast regex-based extraction.  Returns [(name, type)] pairs.
        Covers: capitalised phrases, camelCase/module names, quoted terms,
        backtick code names, and acronyms.
        """
        seen: set[str] = set()
        result: list[tuple[str, str]] = []

        def add(name: str, etype: str) -> None:
            key = name.lower()
            if key not in seen and len(name) >= 3:
                seen.add(key)
                result.append((name, etype))

        # Multi-word Proper Nouns (2-4 capitalised words)
        for m in re.finditer(r'\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,3})\b', text):
            add(m.group(1), "concept")

        # CamelCase identifiers (tools / classes)
        for m in re.finditer(r'\b([A-Z][a-z]+[A-Z][A-Za-z]+)\b', text):
            add(m.group(1), "tool")

        # "Quoted multi-word terms"
        for m in re.finditer(r'"([^"]{3,50})"', text):
            add(m.group(1), "concept")

        # `code identifiers`
        for m in re.finditer(r'`([a-zA-Z_][a-zA-Z0-9_\.]{2,40})`', text):
            add(m.group(1), "method")

        # ACRONYMS (2-5 uppercase letters, not at sentence start)
        for m in re.finditer(r'(?<!\. )\b([A-Z]{2,5})\b', text):
            add(m.group(1), "concept")

        # single-word technical nouns (e.g. "transformer", "embedding")
        tech_pattern = re.compile(
            r'\b(transformer|embedding|attention|gradient|tensor|vector|matrix|'
            r'eigenvalue|encoder|decoder|latent|contrastive|retrieval|'
            r'quantization|distillation|fine-?tuning|LoRA|PEFT|RLHF)\b',
            re.IGNORECASE,
        )
        for m in tech_pattern.finditer(text):
            add(m.group(1), "method")

        return result[:40]  # Cap to avoid graph explosion on long docs

    # ── LLM-assisted extraction (optional, higher quality) ───────────────────

    async def extract_entities_llm(
        self,
        text: str,
        llm_fn: Callable[[list[dict]], Awaitable[str]],
    ) -> dict:
        """
        LLM-based entity + relation extraction.
        llm_fn: async (messages: list[dict]) -> str

        Returns::
            {
              "entities": [{"name", "type", "description"}],
              "relations": [{"source", "target", "relation"}]
            }
        """
        prompt = (
            "Extract entities and their relations from this text. "
            "Return ONLY valid JSON, no explanation.\n\n"
            f"Text: {text[:700]}\n\n"
            'Format:\n'
            '{"entities": [{"name": "...", "type": "concept|person|method|tool|paper", '
            '"description": "short"}], '
            '"relations": [{"source": "...", "target": "...", '
            '"relation": "uses|improves|contradicts|implements|is-a|related-to"}]}'
        )
        try:
            raw = await llm_fn([{"role": "user", "content": prompt}])
            m = re.search(r'\{[\s\S]+\}', raw)
            if m:
                return json.loads(m.group())
        except Exception as exc:
            log.debug("LLM entity extraction failed: %s", exc)
        return {"entities": [], "relations": []}

    # ── Graph ingestion ───────────────────────────────────────────────────────

    def add_text(self, text: str, source: str = "") -> int:
        """
        Add text to the knowledge graph using heuristic extraction.
        Returns the number of new entities added.
        """
        entities = self._extract_entities_heuristic(text)
        new_count = 0
        prev_name: Optional[str] = None

        for name, etype in entities:
            key = name.lower()
            if key in self._entity_index:
                self._entity_index[key].frequency += 1
                if self.graph.has_node(name):
                    self.graph.nodes[name]["freq"] = self._entity_index[key].frequency
            else:
                ent = Entity(name=name, type=etype,
                             sources=[source] if source else [])
                self._entity_index[key] = ent
                self.graph.add_node(name, type=etype, freq=1, description="")
                new_count += 1

            # Co-occurrence edge with immediately preceding entity
            if prev_name and prev_name != name:
                if self.graph.has_edge(prev_name, name):
                    self.graph[prev_name][name]["weight"] = \
                        self.graph[prev_name][name].get("weight", 1.0) + 0.5
                else:
                    self.graph.add_edge(prev_name, name,
                                        relation="related-to", weight=1.0)
            prev_name = name

        if new_count:
            self._dirty = True
            self._communities = []   # Invalidate community cache
        return new_count

    async def add_text_llm(
        self,
        text: str,
        source: str,
        llm_fn: Callable[[list[dict]], Awaitable[str]],
    ) -> int:
        """Add text using LLM extraction — richer graph, slower."""
        data = await self.extract_entities_llm(text, llm_fn)
        new_count = 0
        for e in data.get("entities", []):
            name, etype = e.get("name", ""), e.get("type", "concept")
            desc = e.get("description", "")
            key = name.lower()
            if not name:
                continue
            if key not in self._entity_index:
                ent = Entity(name=name, type=etype, description=desc, sources=[source])
                self._entity_index[key] = ent
                self.graph.add_node(name, type=etype, freq=1, description=desc)
                new_count += 1
            else:
                self._entity_index[key].frequency += 1
        for r in data.get("relations", []):
            src, tgt, rel = r.get("source", ""), r.get("target", ""), r.get("relation", "related-to")
            if src and tgt:
                self.graph.add_edge(src, tgt, relation=rel, weight=1.0)
        if new_count:
            self._dirty = True
            self._communities = []
        return new_count

    # ── LOCAL query — entity neighbourhood traversal ──────────────────────────

    def local_query(self, query: str, hops: int = 2, top_n: int = 12) -> list[str]:
        """
        Find seed entities matching the query, then expand N-hop neighbourhood.
        Returns a list of context strings (one per relevant node).
        """
        query_words = set(re.findall(r'\b\w{3,}\b', query.lower()))
        if not query_words:
            return []

        # Score entities by keyword overlap + frequency
        seed_scores: dict[str, float] = {}
        for key, ent in self._entity_index.items():
            name_words = set(re.findall(r'\b\w{3,}\b', key))
            overlap = len(query_words & name_words)
            if overlap:
                seed_scores[ent.name] = overlap * (1 + 0.1 * ent.frequency)

        if not seed_scores:
            return []

        seeds = sorted(seed_scores, key=seed_scores.__getitem__, reverse=True)[:5]

        # BFS N-hop expansion
        neighbourhood: set[str] = set(seeds)
        frontier = set(seeds)
        for _ in range(hops):
            new_frontier: set[str] = set()
            for node in frontier:
                if node in self.graph:
                    new_frontier.update(self.graph.predecessors(node))
                    new_frontier.update(self.graph.successors(node))
            new_frontier -= neighbourhood
            neighbourhood |= new_frontier
            frontier = new_frontier

        # Build context strings
        context: list[str] = []
        for node in list(neighbourhood)[:top_n]:
            if node not in self.graph:
                continue
            nd = self.graph.nodes[node]
            out_edges = [
                (v, self.graph[node][v].get("relation", "—"))
                for v in self.graph.successors(node)
            ][:4]
            parts = [f"**{node}** ({nd.get('type', '?')})"]
            if nd.get("description"):
                parts.append(f": {nd['description']}")
            if out_edges:
                rels = ", ".join(f"{rel} → {v}" for v, rel in out_edges[:3])
                parts.append(f" | {rels}")
            context.append("".join(parts))

        return context

    # ── GLOBAL query — community-level summaries ──────────────────────────────

    def _compute_communities(self) -> None:
        """Lazy community detection (greedy modularity, NetworkX)."""
        if self._communities:
            return
        if self.graph.number_of_nodes() < 5:
            self._communities = [frozenset(self.graph.nodes())]
            return
        try:
            from networkx.algorithms.community import greedy_modularity_communities
            undirected = self.graph.to_undirected()
            self._communities = list(greedy_modularity_communities(undirected))
        except Exception as exc:
            log.debug("Community detection failed: %s", exc)
            self._communities = [frozenset(self.graph.nodes())]

    def global_query(self, query: str, top_n: int = 3) -> list[str]:
        """
        Score communities by keyword overlap with query.
        Returns top-N community summaries.
        """
        self._compute_communities()
        query_words = set(re.findall(r'\b\w{3,}\b', query.lower()))
        scored: list[tuple[int, float, frozenset]] = []
        for i, community in enumerate(self._communities):
            community_words = set(
                re.findall(r'\b\w{3,}\b', " ".join(n.lower() for n in community))
            )
            score = len(query_words & community_words) / (len(query_words) + 1)
            scored.append((i, score, community))
        scored.sort(key=lambda x: x[1], reverse=True)

        results: list[str] = []
        for i, _score, community in scored[:top_n]:
            members = list(community)[:15]
            summary = (
                self._community_summaries.get(i)
                or f"Topic cluster ({len(community)} concepts): {', '.join(members)}"
            )
            results.append(summary)
        return results

    async def refresh_community_summaries(
        self,
        llm_fn: Callable[[list[dict]], Awaitable[str]],
        max_communities: int = 10,
    ) -> None:
        """
        Update community summaries via LLM.  Run nightly for best results.
        llm_fn: async (messages: list[dict]) -> str
        """
        self._compute_communities()
        for i, community in enumerate(self._communities[:max_communities]):
            members = list(community)[:20]
            prompt = (
                "In 1-2 sentences, describe the shared theme connecting these concepts: "
                + ", ".join(members)
            )
            try:
                summary = await llm_fn([{"role": "user", "content": prompt}])
                self._community_summaries[i] = summary.strip()[:200]
            except Exception:
                pass
        self._dirty = True

    # ── HYBRID query — RRF merge ───────────────────────────────────────────────

    def hybrid_query(self, query: str, local_weight: float = 0.6) -> list[str]:
        """Merge LOCAL and GLOBAL results (default query mode)."""
        local_results = self.local_query(query)
        global_results = self.global_query(query)
        n_local = max(1, int(len(local_results) * local_weight))
        n_global = max(1, len(global_results))
        # RRF-style interleave: local results first, then global
        combined = local_results[:n_local] + global_results[:n_global]
        # Deduplicate (same text)
        seen: set[str] = set()
        deduped: list[str] = []
        for item in combined:
            if item not in seen:
                seen.add(item)
                deduped.append(item)
        return deduped

    # ── Prompt formatting ─────────────────────────────────────────────────────

    def format_for_prompt(self, query: str, max_chars: int = 1800) -> str:
        """
        Format knowledge graph context for insertion into a system prompt.
        Returns an empty string if the graph is empty or has no relevant context.
        """
        if not self._entity_index:
            return ""
        results = self.hybrid_query(query)
        if not results:
            return ""
        lines = ["**Knowledge Graph Context:**"]
        total = 0
        for r in results:
            if total + len(r) > max_chars:
                break
            lines.append(f"• {r}")
            total += len(r)
        return "\n".join(lines)

    # ── Stats ─────────────────────────────────────────────────────────────────

    def stats(self) -> dict:
        return {
            "entities": len(self._entity_index),
            "relations": self.graph.number_of_edges(),
            "communities": len(self._communities),
            "dirty": self._dirty,
        }


# ── Module-level singleton ────────────────────────────────────────────────────

_instance: Optional[LightRAGMemory] = None


def get_lightrag() -> LightRAGMemory:
    """Return the shared LightRAGMemory instance (lazy init)."""
    global _instance
    if _instance is None:
        _instance = LightRAGMemory()
    return _instance
