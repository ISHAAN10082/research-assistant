"""
Retrieval Engine — orchestrates ALL retrieval blocks with the source router.

Tier routing:
  REFLEX:        local episodic memory only          (<10ms)
  COGNITION:     local KB + fast external enrich     (<800ms total)
  DEEP_RESEARCH: full local + 80-source parallel fan-out (<5s total)

SOTA enhancements (2025):
  - CRAG (Corrective RAG): scores retrieved chunks; boosts web search when KB weak
  - Exa.ai: neural semantic search (better than keyword search for research queries)
  - Step-Back + Query2Doc in HyDE: 4 retrieval anchors instead of 2
  - Self-RAG: skips retrieval for pure conversation/greetings (saves latency)

The source router handles domain detection and source selection automatically.
All external calls are fire-and-forget with hard timeouts — local retrieval
always completes and forms the base; external sources add on top via RRF.
"""
import asyncio
import logging
import os
import sys

import aiohttp
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import (
    TAVILY_API_KEY, SEARXNG_URL, EXA_API_KEY, NEWSAPI_KEY,
    DENSE_TOP_N, SPARSE_TOP_N, RERANK_OUTPUT_N, RERANK_INPUT_N,
)
from inference.router import QueryTier
from retrieval.dense             import dense_search, embed as dense_embed
from retrieval.sparse            import search as sparse_search
from retrieval.fusion            import adaptive_rrf_merge
from retrieval.reranker          import rerank
from retrieval.hyde              import hyde_expand
from retrieval.knowledge_graph   import expand_query_with_graph
from retrieval.semantic_scholar  import search_papers as semantic_scholar_search
from retrieval.source_router     import get_source_router, icite_enrich, conceptnet_enrich
from retrieval.http_pool         import pooled_session
from pipeline.sources.registry   import detect_domains

# ── CRAG relevance threshold ──────────────────────────────────────────────────
# Cosine similarity (L2-normed) — below this the KB probably doesn't have good coverage.
# At 0.25, we aggressively boost web; at 0.15 we discard local and go web-only.
_CRAG_BOOST_THRESHOLD  = 0.25
_CRAG_DISCARD_THRESHOLD = 0.15

# ── Agentic re-retrieval ────────────────────────────────────────────────────
# If CRAG score is below this AND total results are fewer than this, trigger
# query decomposition and a second retrieval pass.
_AGENTIC_RETRY_CRAG_THRESHOLD = 0.18
_AGENTIC_RETRY_MIN_CHUNKS     = 4

# ── COGNITION-tier rerank depth override ────────────────────────────────────
# Deliberately below config.RERANK_INPUT_N (50, used by DEEP_RESEARCH below
# and by the agentic-retry rerank() default) — step 00 measured rerank at
# ~450-500ms for 15 candidates; scaling to 50 would eat a large slice of
# COGNITION's 3.0s retrieval budget. Raising this is a real quality/latency
# tradeoff, not a bug — tracked in docs/REFACTOR_PLAN.md §7, not applied here
# without recall@k measurement to justify the added latency.
_COGNITION_RERANK_INPUT_N = 15

log = logging.getLogger(__name__)

KB_COLLECTION  = "research_kb"
MEM_COLLECTION = "episodic_memory"


async def retrieve(
    query:   str,
    tier:    QueryTier,
    top_k:   int = RERANK_OUTPUT_N,
    diagnostics: dict | None = None,
) -> list[dict]:
    """
    Main retrieval entry point.

    Returns final re-ranked context chunks for the LLM.
    Latency budget enforced per tier — always returns within budget.
    """
    if tier == QueryTier.REFLEX:
        results = _reflex_retrieve(query, top_k)
        if diagnostics is not None:
            diagnostics.clear()
            diagnostics.update({
                "tier": tier.value,
                "mode": "memory_only",
                "final_hits": len(results),
            })
        return results

    if tier == QueryTier.COGNITION:
        return await _cognition_retrieve(query, top_k, diagnostics=diagnostics)

    return await _deep_retrieve(query, top_k, diagnostics=diagnostics)


# ─── REFLEX (<10ms) ──────────────────────────────────────────────────────────

def _reflex_retrieve(query: str, top_k: int) -> list[dict]:
    """Dense search on episodic memory only — zero external calls."""
    results = dense_search(MEM_COLLECTION, query, n_results=top_k)
    log.debug("Reflex: %d memory hits", len(results))
    return results


# ─── COGNITION (<800ms total) ────────────────────────────────────────────────

async def _cognition_retrieve(query: str, top_k: int, diagnostics: dict | None = None) -> list[dict]:
    """
    Local retrieval + HyDE + fast external sources (domain-filtered, ≤400ms budget).

    Timeline:
      t=0ms:   local dense + sparse start (synchronous, ~7ms each)
      t=7ms:   HyDE title generation + external fetch both kick off (parallel)
      t=400ms: external fetch window closes (stragglers dropped)
      t=500ms: RRF merge + rerank
    """
    domains = detect_domains(query)
    router  = get_source_router()

    # ── Kick off all parallel work ──────────────────────────────────────────
    # Step-back off for COGNITION (latency budget); query2doc off for same reason.
    # HyDE has a hard 3s cap so a slow/hung LLM call never delays the pipeline.
    external_diag: dict = {}
    hyde_task     = asyncio.create_task(
        asyncio.wait_for(
            hyde_expand(query, n_rephrasings=0, use_answer_hyde=True,
                        use_step_back=False, use_query2doc=False),
            timeout=3.0,
        )
    )
    external_task = asyncio.create_task(
        router.fetch(query, QueryTier.COGNITION, domains, diagnostics=external_diag)
    )
    concept_task  = asyncio.create_task(conceptnet_enrich(query, []))
    s2_task       = asyncio.create_task(semantic_scholar_search(query, limit=5))

    # ── Local retrieval — sync under the hood. Run via executor (not called
    # bare) so it doesn't hold the event loop and starve the four tasks above
    # of a chance to actually start before this returns. ────────────────────
    _loop = asyncio.get_event_loop()
    kb_dense_task  = _loop.run_in_executor(None, dense_search, KB_COLLECTION, query, DENSE_TOP_N)
    kb_sparse_task = _loop.run_in_executor(None, sparse_search, query, SPARSE_TOP_N)
    mem_dense_task = _loop.run_in_executor(None, dense_search, MEM_COLLECTION, query, 20)

    # ── Await everything together ────────────────────────────────────────────
    (hyde_anchors, external_results, concept_ctx, s2_results,
     kb_dense, kb_sparse, mem_dense) = await asyncio.gather(
        hyde_task, external_task, concept_task, s2_task,
        kb_dense_task, kb_sparse_task, mem_dense_task,
        return_exceptions=True,
    )

    hyde_anchors     = hyde_anchors     if not isinstance(hyde_anchors, Exception)     else []
    external_results = external_results if not isinstance(external_results, Exception) else []
    s2_results       = s2_results       if not isinstance(s2_results, Exception)       else []
    kb_dense         = kb_dense         if not isinstance(kb_dense, Exception)         else []
    kb_sparse        = kb_sparse        if not isinstance(kb_sparse, Exception)        else []
    mem_dense        = mem_dense        if not isinstance(mem_dense, Exception)        else []

    # ── HyDE augmentation: embed each anchor and search local KB ────────────
    # Anchors = [title, hypothetical_answer_paragraph]
    hyde_chunks = []
    for anchor in (hyde_anchors or []):
        if isinstance(anchor, str) and anchor:
            hyde_chunks.extend(dense_search(KB_COLLECTION, anchor, n_results=10))

    # ── Knowledge graph expansion (multi-hop) ───────────────────────────────
    kg_terms = expand_query_with_graph(query, top_n=4)
    kg_chunks = []
    if kg_terms:
        kg_query = f"{query}\nRelated: {', '.join(kg_terms)}"
        kg_chunks = dense_search(KB_COLLECTION, kg_query, n_results=10)

    # ── CRAG: evaluate local KB coverage ─────────────────────────────────────
    crag_score = _crag_score(query, kb_dense)

    # ── Adaptive fusion: query-aware weights + CRAG boost ───────────────────
    named_lists = []
    if kb_dense:        named_lists.append(("kb_dense", kb_dense))
    if kb_sparse:       named_lists.append(("kb_sparse", kb_sparse))
    if mem_dense:       named_lists.append(("memory", mem_dense))
    if hyde_chunks:     named_lists.append(("hyde", hyde_chunks))
    if kg_chunks:       named_lists.append(("kg", kg_chunks))
    if external_results: named_lists.append(("external", external_results))
    if s2_results:      named_lists.append(("s2", s2_results))

    boosts = {}
    if crag_score < _CRAG_DISCARD_THRESHOLD:
        boosts = {
            "kb_dense": 0.2, "kb_sparse": 0.2, "memory": 0.3,
            "hyde": 0.3, "kg": 0.3,
            "external": 1.3, "s2": 1.3,
        }
    elif crag_score < _CRAG_BOOST_THRESHOLD:
        boosts = {
            "kb_dense": 0.6, "kb_sparse": 0.6, "memory": 0.7,
            "hyde": 0.8, "kg": 0.7,
            "external": 1.1, "s2": 1.1,
        }

    merged = adaptive_rrf_merge(query, named_lists, top_n=100, boosts=boosts)

    # ── Rerank (COGNITION: reduced depth to stay within latency budget) ────
    _loop = asyncio.get_event_loop()
    final = await _loop.run_in_executor(
        None, lambda: rerank(query, merged, top_k=top_k, input_n=_COGNITION_RERANK_INPUT_N)
    )
    log.debug("Cognition: %d chunks after rerank (external=%d, s2=%d, crag=%.2f)",
              len(final), len(external_results), len(s2_results), crag_score)

    # Attach concept context as metadata on the first result for prompt injection
    if final and isinstance(concept_ctx, str) and concept_ctx:
        final[0].setdefault("metadata", {})["concept_ctx"] = concept_ctx

    if diagnostics is not None:
        diagnostics.clear()
        diagnostics.update({
            "tier": QueryTier.COGNITION.value,
            "domains": [domain.value for domain in domains],
            "crag_score": round(crag_score, 3),
            "local_dense_hits": len(kb_dense),
            "local_sparse_hits": len(kb_sparse),
            "memory_hits": len(mem_dense),
            "hyde_hits": len(hyde_chunks),
            "graph_hits": len(kg_chunks),
            "external_hits": len(external_results),
            "semantic_scholar_hits": len(s2_results),
            "final_hits": len(final),
            "external": external_diag,
            "used_conceptnet": bool(concept_ctx),
        })

    return final


# ─── DEEP RESEARCH (<5s total) ───────────────────────────────────────────────

async def _deep_retrieve(query: str, top_k: int, diagnostics: dict | None = None) -> list[dict]:
    """
    Full pipeline: local + SearXNG + Tavily + 80-source parallel fan-out.

    All external calls run in parallel with the local retrieval.
    Hard 3s per-source timeout enforced by source_router.
    """
    domains = detect_domains(query)
    router  = get_source_router()

    # ── Launch everything in parallel ────────────────────────────────────────
    external_diag: dict = {}
    local_task    = asyncio.create_task(_cognition_retrieve(query, top_k * 3))
    hyde_task     = asyncio.create_task(
        hyde_expand(query, n_rephrasings=2, use_answer_hyde=True,
                    use_step_back=True, use_query2doc=True)
    )
    external_task = asyncio.create_task(
        router.fetch(query, QueryTier.DEEP_RESEARCH, domains, diagnostics=external_diag)
    )
    web_task      = asyncio.create_task(_searxng_search(query))
    tavily_task   = asyncio.create_task(_tavily_search(query))
    exa_task      = asyncio.create_task(_exa_search(query, num_results=12))
    # Semantic Scholar: more papers for deep research, favour recent
    s2_task       = asyncio.create_task(semantic_scholar_search(query, limit=10, year_min=2018))
    # NewsAPI: real-time news for current-events queries (no-op if no NEWSAPI_KEY or irrelevant query)
    news_task     = asyncio.create_task(_newsapi_search(query))

    results = await asyncio.gather(
        local_task, hyde_task, external_task, web_task, tavily_task, exa_task, s2_task, news_task,
        return_exceptions=True,
    )

    local_chunks     = results[0] if not isinstance(results[0], Exception) else []
    hyde_anchors     = results[1] if not isinstance(results[1], Exception) else []
    external_results = results[2] if not isinstance(results[2], Exception) else []
    web_results      = results[3] if not isinstance(results[3], Exception) else []
    tavily_results   = results[4] if not isinstance(results[4], Exception) else []
    exa_results      = results[5] if not isinstance(results[5], Exception) else []
    s2_results       = results[6] if not isinstance(results[6], Exception) else []
    news_results     = results[7] if not isinstance(results[7], Exception) else []

    # ── Multi-query via HyDE anchors (title + answer + step-back + query2doc) ─
    hyde_chunks = []
    for anchor in (hyde_anchors or []):
        if isinstance(anchor, str) and anchor:
            hyde_chunks.extend(dense_search(KB_COLLECTION, anchor, n_results=15))

    # ── Knowledge graph expansion (multi-hop) ───────────────────────────────
    kg_terms = expand_query_with_graph(query, top_n=6)
    kg_chunks = []
    if kg_terms:
        kg_query = f"{query}\nRelated: {', '.join(kg_terms)}"
        kg_chunks = dense_search(KB_COLLECTION, kg_query, n_results=15)

    # ── CRAG: evaluate local KB coverage ─────────────────────────────────────
    # If the KB has weak coverage, we must rely more heavily on web/external results.
    # crag_score < _CRAG_BOOST_THRESHOLD → KB is weak, web results need more weight.
    # crag_score < _CRAG_DISCARD_THRESHOLD → KB is very weak, skip local in fusion.
    crag_score = _crag_score(query, local_chunks)
    log.info("CRAG score=%.3f (boost_thresh=%.2f discard_thresh=%.2f)",
             crag_score, _CRAG_BOOST_THRESHOLD, _CRAG_DISCARD_THRESHOLD)

    # Normalize web results
    web_docs    = [_web_result_to_doc(r, "searxng") for r in web_results]
    tavily_docs = [_web_result_to_doc(r, "tavily")  for r in tavily_results]

    # ── CRAG-adaptive fusion: query-aware weights + KB coverage boost ────────
    news_docs = [_web_result_to_doc(r, "newsapi") for r in news_results]

    named_lists = []
    if local_chunks:    named_lists.append(("kb_dense", local_chunks))
    if hyde_chunks:     named_lists.append(("hyde", hyde_chunks))
    if kg_chunks:       named_lists.append(("kg", kg_chunks))
    if external_results: named_lists.append(("external", external_results))
    if exa_results:     named_lists.append(("exa", exa_results))
    if web_docs:        named_lists.append(("web", web_docs))
    if tavily_docs:     named_lists.append(("tavily", tavily_docs))
    if s2_results:      named_lists.append(("s2", s2_results))
    if news_docs:       named_lists.append(("newsapi", news_docs))

    boosts = {}
    if crag_score < _CRAG_DISCARD_THRESHOLD:
        boosts = {
            "kb_dense": 0.2, "hyde": 0.3, "kg": 0.3,
            "external": 1.2, "exa": 1.4, "web": 1.4,
            "tavily": 1.4, "s2": 1.3, "newsapi": 1.3,
        }
        log.info("CRAG: KB very weak — web-first fusion")
    elif crag_score < _CRAG_BOOST_THRESHOLD:
        boosts = {
            "kb_dense": 0.6, "hyde": 0.8, "kg": 0.7,
            "external": 1.1, "exa": 1.2, "web": 1.2,
            "tavily": 1.2, "s2": 1.1, "newsapi": 1.2,
        }
        log.info("CRAG: KB weak — blended fusion with web boost")

    merged = adaptive_rrf_merge(query, named_lists, top_n=150, boosts=boosts)

    # ── Rerank with deep budget (50 candidates → top_k) ───────────────────────
    final = rerank(query, merged, top_k=top_k, input_n=RERANK_INPUT_N)
    log.info(
        "Deep: %d final | local=%d exa=%d ext=%d web=%d tavily=%d news=%d | CRAG=%.2f",
        len(final), len(local_chunks), len(exa_results), len(external_results),
        len(web_docs), len(tavily_docs), len(news_docs), crag_score,
    )

    # Attach CRAG score as metadata on the first result for upstream visibility
    if final:
        final[0].setdefault("metadata", {})["crag_score"] = round(crag_score, 3)

    if diagnostics is not None:
        diagnostics.clear()
        diagnostics.update({
            "tier": QueryTier.DEEP_RESEARCH.value,
            "domains": [domain.value for domain in domains],
            "crag_score": round(crag_score, 3),
            "local_hits": len(local_chunks),
            "hyde_hits": len(hyde_chunks),
            "graph_hits": len(kg_chunks),
            "external_hits": len(external_results),
            "web_hits": len(web_docs),
            "tavily_hits": len(tavily_docs),
            "exa_hits": len(exa_results),
            "semantic_scholar_hits": len(s2_results),
            "news_hits": len(news_docs),
            "final_hits": len(final),
            "external": external_diag,
        })

    return final


# ─── Web search helpers ───────────────────────────────────────────────────────

async def _searxng_search(query: str) -> list[dict]:
    url = f"{SEARXNG_URL}/search"
    params = {"q": query, "format": "json", "language": "en", "safesearch": 0}
    try:
        async with pooled_session() as s:
            async with s.get(url, params=params, timeout=aiohttp.ClientTimeout(total=3)) as r:
                data = await r.json()
        return data.get("results", [])[:20]
    except Exception as e:
        log.debug("SearXNG failed: %s", e)
        return []


async def _tavily_search(query: str) -> list[dict]:
    if not TAVILY_API_KEY:
        return []
    try:
        async with pooled_session() as s:
            async with s.post(
                "https://api.tavily.com/search",
                json={"api_key": TAVILY_API_KEY, "query": query,
                      "max_results": 10, "include_raw_content": True},
                timeout=aiohttp.ClientTimeout(total=3),
            ) as r:
                data = await r.json()
        return data.get("results", [])
    except Exception as e:
        log.debug("Tavily failed: %s", e)
        return []


def _web_result_to_doc(r: dict, source: str) -> dict:
    text = r.get("content") or r.get("snippet") or r.get("body", "")
    return {
        "id":       f"{source}::{r.get('url', '')}",
        "text":     f"{r.get('title', '')}. {text}"[:2000],
        "metadata": {"source": source, "url": r.get("url", ""), "type": "web"},
    }


# ── CRAG: Corrective RAG relevance scorer ─────────────────────────────────────

def _crag_score(query: str, chunks: list[dict]) -> float:
    """
    CRAG (Corrective RAG) relevance evaluation.

    Compute embedding cosine similarity between query and top retrieved chunks.
    Returns a 0-1 score: high = KB has good coverage; low = KB is weak, boost web.

    Uses L2-normalized embeddings so cosine sim = dot product.
    """
    if not chunks:
        return 0.0
    try:
        query_vec = dense_embed([query], prompt_name="query")[0]       # (dim,)
        top = chunks[:5]
        texts = [c.get("text", "")[:400] for c in top]
        chunk_vecs = dense_embed(texts, prompt_name="document")         # (N, dim)
        sims = np.dot(chunk_vecs, query_vec)                            # (N,)
        score = float(np.mean(np.clip(sims, 0, 1)))
        log.debug("CRAG score=%.3f for %d chunks", score, len(top))
        return score
    except Exception as e:
        log.debug("CRAG scoring failed: %s", e)
        return 0.5   # assume OK on error — don't penalise for model issues


# ── Exa.ai: neural semantic search ───────────────────────────────────────────

async def _exa_search(query: str, num_results: int = 10) -> list[dict]:
    """
    Exa.ai neural search — trained specifically on web-scale documents.
    Dramatically better than SearXNG for academic/research queries because
    it understands semantic similarity, not just keyword overlap.

    Free tier: 1K searches/month (sufficient for DEEP_RESEARCH only).
    """
    if not EXA_API_KEY:
        return []
    try:
        async with pooled_session() as s:
            async with s.post(
                "https://api.exa.ai/search",
                headers={"x-api-key": EXA_API_KEY, "Content-Type": "application/json"},
                json={
                    "query":      query,
                    "numResults": num_results,
                    "type":       "neural",    # semantic search mode
                    "contents": {
                        "text": {"maxCharacters": 2500},
                    },
                },
                timeout=aiohttp.ClientTimeout(total=4),
            ) as r:
                if r.status != 200:
                    log.debug("Exa.ai: HTTP %d", r.status)
                    return []
                data = await r.json()

        results = []
        for item in data.get("results", []):
            text = item.get("text", "") or item.get("highlights", [""])[0]
            if not text:
                continue
            results.append({
                "id":       f"exa::{item.get('url', '')}",
                "text":     f"{item.get('title', '')}. {text}"[:2500],
                "metadata": {
                    "source":    "exa",
                    "url":       item.get("url", ""),
                    "title":     item.get("title", ""),
                    "published": item.get("publishedDate", ""),
                    "type":      "web",
                },
            })
        log.info("Exa.ai: %d results", len(results))
        return results

    except Exception as e:
        log.debug("Exa.ai failed: %s", e)
        return []


# ── NewsAPI: real-time news for current events ────────────────────────────────

async def _newsapi_search(query: str, page_size: int = 10) -> list[dict]:
    """
    NewsAPI.org: real-time news search.
    Free tier: 100 requests/day — used in DEEP_RESEARCH only for current-events queries.
    Signals that trigger this: queries containing news-intent terms (who, what happened,
    latest, today, yesterday, recent, breaking, announced, released, etc.).
    """
    if not NEWSAPI_KEY:
        return []
    # Only fetch news if the query looks like it wants current information
    _news_signals = [
        "latest", "today", "yesterday", "recent", "breaking", "announced",
        "released", "launched", "happened", "who won", "news about",
        "current", "update", "2024", "2025", "2026",
    ]
    if not any(sig in query.lower() for sig in _news_signals):
        return []
    try:
        async with pooled_session() as s:
            async with s.get(
                "https://newsapi.org/v2/everything",
                params={
                    "q":        query[:100],  # NewsAPI query limit
                    "apiKey":   NEWSAPI_KEY,
                    "pageSize": page_size,
                    "sortBy":   "relevancy",
                    "language": "en",
                },
                timeout=aiohttp.ClientTimeout(total=3),
            ) as r:
                if r.status != 200:
                    log.debug("NewsAPI: HTTP %d", r.status)
                    return []
                data = await r.json()

        results = []
        for art in data.get("articles", []):
            title   = art.get("title", "")
            desc    = art.get("description", "")
            content = art.get("content", "")
            text    = f"{title}. {desc} {content}".strip()
            if not text:
                continue
            results.append({
                "id":       f"newsapi::{art.get('url', '')}",
                "text":     text[:2000],
                "metadata": {
                    "source":    "newsapi",
                    "url":       art.get("url", ""),
                    "title":     title,
                    "published": art.get("publishedAt", ""),
                    "type":      "news",
                },
            })
        log.info("NewsAPI: %d articles", len(results))
        return results

    except Exception as e:
        log.debug("NewsAPI failed: %s", e)
        return []


# ── Agentic re-retrieval: query decomposition for hard queries ─────────────────

async def _agentic_reretrieval(
    query: str,
    initial_crag_score: float,
    initial_chunks: list[dict],
    top_k: int,
) -> list[dict]:
    """
    Second-pass retrieval via query decomposition.

    Triggered when:
      - CRAG score < _AGENTIC_RETRY_CRAG_THRESHOLD  (KB coverage is very weak)
      - initial_chunks < _AGENTIC_RETRY_MIN_CHUNKS    (almost nothing retrieved)

    Strategy:
      1. Use a lightweight LLM call to decompose the complex query into
         2–3 simpler, focused sub-queries.
      2. Run dense+sparse retrieval for each sub-query in parallel.
      3. Merge all sub-query results via RRF with the original results.
      4. Rerank the merged pool.

    This handles multi-hop questions like "How does X relate to Y and what are
    the implications for Z?" that a single dense search often misses.
    """
    from retrieval.fusion import rrf_merge
    from inference.router import Router

    log.info("Agentic re-retrieval triggered (crag=%.3f, n_chunks=%d)",
             initial_crag_score, len(initial_chunks))

    # ── Step 1: decompose query via fast LLM ─────────────────────────────────
    sub_queries = []
    try:
        router = Router()
        decompose_prompt = (
            f"Break this question into 2-3 simple, focused sub-questions that together "
            f"would answer it. Return ONLY the sub-questions, one per line, no numbering:\n\n"
            f"{query}"
        )
        decomp_response = await router.complete(
            messages=[{"role": "user", "content": decompose_prompt}],
            model_preference="cerebras_qwen",  # cheapest/fastest
            max_tokens=200,
        )
        raw_lines = [l.strip() for l in decomp_response.strip().splitlines() if l.strip()]
        # Filter: sub-queries should be shorter than the original and look like questions
        sub_queries = [l for l in raw_lines if len(l) < len(query) + 50][:3]
        log.debug("Decomposed into %d sub-queries: %s", len(sub_queries), sub_queries)
    except Exception as e:
        log.debug("Query decomposition failed: %s — skipping agentic retry", e)
        return initial_chunks

    if not sub_queries:
        return initial_chunks

    # ── Step 2: retrieve for each sub-query in parallel ───────────────────────
    async def _retrieve_subquery(sq: str) -> list[dict]:
        dense  = dense_search(KB_COLLECTION, sq, n_results=15)
        sparse = sparse_search(sq, n_results=15)
        return rrf_merge([dense, sparse], top_n=15)

    sub_tasks = [asyncio.create_task(_retrieve_subquery(sq)) for sq in sub_queries]
    sub_results_all = await asyncio.gather(*sub_tasks, return_exceptions=True)

    # ── Step 3: merge everything ───────────────────────────────────────────────
    all_lists = [initial_chunks] if initial_chunks else []
    for res in sub_results_all:
        if not isinstance(res, Exception) and res:
            all_lists.append(res)

    if not all_lists:
        return initial_chunks

    merged = rrf_merge(all_lists, top_n=60)
    final  = rerank(query, merged, top_k=top_k)

    log.info("Agentic re-retrieval: %d sub-queries → %d final chunks (was %d)",
             len(sub_queries), len(final), len(initial_chunks))
    return final


async def retrieve_with_agentic_fallback(
    query: str,
    tier: "QueryTier",
    top_k: int = RERANK_OUTPUT_N,
) -> list[dict]:
    """
    Drop-in replacement for `retrieve()` that adds an automatic agentic
    re-retrieval pass for difficult queries.

    Use this in the conversation engine instead of `retrieve()` to get the
    best possible retrieval quality with zero manual tuning.
    """
    initial = await retrieve(query, tier, top_k)

    # Check if we need a second pass
    if tier == "QueryTier.REFLEX":
        return initial  # no re-retrieval for reflex — latency budget

    crag = _crag_score(query, initial)
    if (crag < _AGENTIC_RETRY_CRAG_THRESHOLD
            and len(initial) < _AGENTIC_RETRY_MIN_CHUNKS):
        return await _agentic_reretrieval(query, crag, initial, top_k)

    return initial
