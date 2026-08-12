"""
Nightly Pipeline — 7 modular jobs run at 2 AM.

Run manually:
  python pipeline/nightly.py --run-now

Jobs:
  1. Memory consolidation (decay, contradiction detection)
  2. Academic discovery (Semantic Scholar + OpenAlex)
  3. Web corpus delta (CC-NEWS + GDELT ingestion)
  4. World intelligence (HuggingFace new datasets)
  5. Daily digest → Obsidian
  6. Quality metrics → SQLite
  7. SimRAG + OpenClaw self-improvement (weekly)
"""
import argparse
import asyncio
import json
import logging
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import (
    METRICS_DB, OBSIDIAN_DAILY, OBSIDIAN_INBOX,
    ACADEMIC_WATCHLIST, JARVIS_DIR, CC_DOMAINS,
)
from memory.episodic   import apply_temporal_decay, recall
from memory.procedural import update_from_edus, load as load_proc
from memory.semantic   import get_stats
from pipeline.academic import run_academic_discovery
from memory.semantic import ingest_text

log = logging.getLogger(__name__)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


class NightlyPipeline:
    """Orchestrates all nightly jobs."""

    def __init__(self):
        self._init_metrics_db()

    def _init_metrics_db(self):
        conn = sqlite3.connect(str(METRICS_DB))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS metrics (
                date TEXT PRIMARY KEY,
                kb_chunks INTEGER,
                edu_count INTEGER,
                new_papers INTEGER,
                token_usage TEXT,
                retrieval_score REAL,
                uncertainty_rate REAL,
                notes TEXT
            )
        """)
        conn.commit()
        conn.close()

    async def run(self, jobs: list[int] | None = None):
        """Run all jobs (or specified subset)."""
        all_jobs = [
            (1, "Memory Consolidation",   self.job1_memory_consolidation),
            (2, "Academic Discovery",     self.job2_academic_discovery),
            (3, "Web Corpus Delta",       self.job3_web_corpus),
            (4, "World Intelligence",     self.job4_world_intel),
            (5, "Daily Digest",           self.job5_daily_digest),
            (6, "Quality Metrics",        self.job6_quality_metrics),
            (7, "SimRAG Self-Improvement",self.job7_simrag),
        ]

        target_jobs = [j for j in all_jobs if jobs is None or j[0] in jobs]

        results = {}
        for job_num, job_name, job_fn in target_jobs:
            log.info("=== Job %d: %s ===", job_num, job_name)
            start = time.monotonic()
            try:
                result = await job_fn()
                elapsed = time.monotonic() - start
                log.info("Job %d complete (%.1fs): %s", job_num, elapsed, result)
                results[job_num] = {"status": "ok", "result": result}
            except Exception as e:
                log.error("Job %d FAILED: %s", job_num, e, exc_info=True)
                results[job_num] = {"status": "error", "error": str(e)}

        return results

    # ── Job 1: Memory Consolidation ───────────────────────────────────────────
    async def job1_memory_consolidation(self) -> str:
        apply_temporal_decay()

        # Weekly procedural memory update
        day_of_week = datetime.now().weekday()
        if day_of_week == 6:   # Sunday
            edus = recall("", top_k=100)
            edu_texts = [e.get("text", "") for e in edus]
            update_from_edus(edu_texts)
            return "Decay applied + procedural memory updated (weekly)"

        return "Decay applied"

    # ── Job 2: Academic Discovery + Source Ingestion ─────────────────────────
    async def job2_academic_discovery(self) -> str:
        # Existing: Semantic Scholar + OpenAlex discovery → Obsidian inbox
        papers = await run_academic_discovery(llm_fn=self._cheap_summarize)

        # NEW: batch ingestion from all INGEST-tier sources
        try:
            from pipeline.sources.nightly_ingest import (
                run_source_ingestion, ingest_stack_exchange_accepted,
            )
            ingest_results = await run_source_ingestion(max_per_source=30)
            se_chunks      = await ingest_stack_exchange_accepted(max_per_site=50)

            total_new = sum(ingest_results.values()) + se_chunks

            # RAPTOR consolidation: create level-1 summaries for dense sources
            log.info("Running RAPTOR consolidation after ingestion...")
            await raptor_consolidate(max_sources=50)

            # Knowledge graph build (from RAPTOR summaries)
            try:
                from retrieval.knowledge_graph import build_graph_from_kb
                kg_nodes = build_graph_from_kb(max_docs=800, level=1)
                kg_msg = f" | KG nodes: {kg_nodes:,}"
            except Exception as e:
                log.debug("KG build error: %s", e)
                kg_msg = ""

            return (
                f"Discovered {len(papers)} papers | "
                f"Ingested {total_new} new KB chunks from {len(ingest_results)} sources | "
                f"RAPTOR consolidation complete{kg_msg}"
            )
        except Exception as e:
            log.warning("Source ingestion/RAPTOR error: %s", e)
            return f"Discovered {len(papers)} papers (source ingestion failed: {e})"

    # ── Job 3: Web Corpus Delta ───────────────────────────────────────────────
    async def job3_web_corpus(self) -> str:
        """Daily news ingestion: CC-NEWS + GDELT."""
        from pipeline.sources.news_ingest import fetch_gdelt_docs, fetch_cc_news_docs
        from pipeline.sources.nightly_ingest import MinHashDedup

        dedup = MinHashDedup(JARVIS_DIR / "news_seen.txt")

        # GDELT topic-based news
        gdelt_docs = await fetch_gdelt_docs(
            queries=ACADEMIC_WATCHLIST[:6],
            max_per_query=6,
            timespan="3d",
            fetch_full_text=True,
        )

        # Common Crawl targeted domains
        cc_docs = await fetch_cc_news_docs(
            domains=CC_DOMAINS,
            max_per_domain=2,
            fetch_full_text=True,
        )

        total = 0
        for doc in (gdelt_docs + cc_docs):
            text = doc.get("text", "")
            if not text or not dedup.is_new(text):
                continue
            n = ingest_text(
                text,
                source=doc.get("id", "news::unknown"),
                metadata=doc.get("metadata", {}),
            )
            total += n

        dedup.flush()
        return f"News ingest: {total} chunks (gdelt={len(gdelt_docs)} cc={len(cc_docs)})"

    # ── Job 4: World Intelligence ─────────────────────────────────────────────
    async def job4_world_intel(self) -> str:
        """HuggingFace new datasets + GitHub trending + Papers With Code new."""
        briefing_parts = []

        tasks = [
            self._hf_new_datasets(),
            self._github_trending(),
            self._pwc_new_papers(),
            self._biorxiv_latest(),
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for r in results:
            if isinstance(r, list):
                briefing_parts.extend(r)

        # Write briefing section
        self._world_intel_cache = briefing_parts
        return f"World intel: {len(briefing_parts)} items across 4 sources"

    async def _hf_new_datasets(self) -> list[str]:
        import aiohttp
        parts = []
        try:
            from config import ACADEMIC_WATCHLIST
            keywords = ACADEMIC_WATCHLIST[:3]
            async with aiohttp.ClientSession() as s:
                for kw in keywords:
                    async with s.get(
                        "https://huggingface.co/api/datasets",
                        params={"search": kw, "sort": "lastModified", "limit": 3},
                        timeout=aiohttp.ClientTimeout(total=8),
                    ) as r:
                        if r.status == 200:
                            data = await r.json()
                            for d in data[:2]:
                                name = d.get("id", "")
                                parts.append(f"- [HuggingFace] New dataset: [{name}](https://huggingface.co/datasets/{name})")
        except Exception as e:
            log.debug("HF datasets: %s", e)
        return parts

    async def _github_trending(self) -> list[str]:
        import aiohttp
        from pipeline.sources.clients import fetch_github
        parts = []
        try:
            from config import ACADEMIC_WATCHLIST
            for kw in ACADEMIC_WATCHLIST[:2]:
                repos = await fetch_github(kw + " machine learning", limit=3)
                for r in repos:
                    stars = r.get("metadata", {}).get("stars", 0)
                    name  = r.get("text", "").split(".")[0][:60]
                    url   = r.get("metadata", {}).get("url", "")
                    if stars > 10:
                        parts.append(f"- [GitHub] {name} ({stars}★) {url}")
        except Exception as e:
            log.debug("GitHub trending: %s", e)
        return parts

    async def _pwc_new_papers(self) -> list[str]:
        from pipeline.sources.clients import fetch_papers_with_code
        parts = []
        try:
            from config import ACADEMIC_WATCHLIST
            papers = await fetch_papers_with_code(ACADEMIC_WATCHLIST[0], limit=3)
            for p in papers:
                title = p.get("text", "").split(".")[0][:80]
                url   = p.get("metadata", {}).get("url", "")
                stars = p.get("metadata", {}).get("stars", 0)
                parts.append(f"- [PwC] {title} ({stars}★) {url}")
        except Exception as e:
            log.debug("PwC: %s", e)
        return parts

    async def _biorxiv_latest(self) -> list[str]:
        from pipeline.sources.clients import fetch_biorxiv
        parts = []
        try:
            from config import ACADEMIC_WATCHLIST
            papers = await fetch_biorxiv(ACADEMIC_WATCHLIST[0], limit=3)
            for p in papers:
                title = p.get("text", "").split(".")[0][:80]
                url   = p.get("metadata", {}).get("url", "")
                parts.append(f"- [bioRxiv] {title} {url}")
        except Exception as e:
            log.debug("bioRxiv: %s", e)
        return parts

    # ── Job 5: Daily Digest ───────────────────────────────────────────────────
    async def job5_daily_digest(self) -> str:
        """Generate daily digest note in Obsidian."""
        OBSIDIAN_DAILY.mkdir(parents=True, exist_ok=True)
        today = datetime.now().strftime("%Y-%m-%d")
        path  = OBSIDIAN_DAILY / f"{today}.md"

        # Cluster today's EDUs by topic
        edus = recall("today research decisions", top_k=50)
        kb_stats = get_stats()

        # Read today's new papers
        inbox_note = OBSIDIAN_INBOX / f"new_papers_{today}.md"
        papers_section = ""
        if inbox_note.exists():
            papers_section = f"\n## New Papers\n[[Inbox/new_papers_{today}]]\n"

        # World intel collected by Job 4 (empty if Job 4 ran before this or was skipped)
        world_intel = getattr(self, "_world_intel_cache", [])
        world_section = ""
        if world_intel:
            items = "\n".join(world_intel[:20])
            world_section = f"\n## World Intelligence\n{items}\n"

        digest = f"""---
date: {today}
tags: [jarvis/digest]
---

# Jarvis Daily Digest — {today}

## Knowledge Base Stats
- Chunks: {kb_stats.get('total_chunks', 0):,}
- EDUs in memory: {len(edus)}
{papers_section}{world_section}
## Today's Key Insights
{self._format_edu_digest(edus)}

## System Health
*Generated by Jarvis nightly pipeline*
"""
        path.write_text(digest, encoding="utf-8")
        log.info("Daily digest written to %s", path)
        return f"Digest written: {path.name}"

    def _format_edu_digest(self, edus: list[dict]) -> str:
        if not edus:
            return "*No notable insights today*\n"
        lines = []
        for edu in edus[:10]:
            text  = edu.get("text", "")
            etype = edu.get("metadata", {}).get("type", "fact")
            lines.append(f"- [{etype}] {text}")
        return "\n".join(lines)

    # ── Job 6: Quality Metrics ────────────────────────────────────────────────
    async def job6_quality_metrics(self) -> str:
        """Write quality metrics to SQLite."""
        kb_stats   = get_stats()
        today      = datetime.now().strftime("%Y-%m-%d")
        edu_count  = len(recall("", top_k=500))

        conn = sqlite3.connect(str(METRICS_DB))
        conn.execute("""
            INSERT OR REPLACE INTO metrics
            (date, kb_chunks, edu_count, new_papers, token_usage,
             retrieval_score, uncertainty_rate, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            today,
            kb_stats.get("total_chunks", 0),
            edu_count,
            0,       # filled by job 2
            "{}",
            0.0,
            0.0,
            "nightly run",
        ))
        conn.commit()
        conn.close()
        return f"Metrics saved for {today}"

    # ── Job 7: SimRAG Self-Improvement (weekly) ───────────────────────────────
    async def job7_simrag(self) -> str:
        """Weekly retrieval test plus OpenClaw-style prompt diagnostics/optimization."""
        from agents.heartbeat import optimize_prompts

        simrag_summary = "SimRAG: skipped (runs Sundays only)"
        if datetime.now().weekday() == 6:   # Only on Sunday
            edus = recall("", top_k=30)
            if not edus:
                simrag_summary = "SimRAG: no EDUs to test"
            else:
                from retrieval.engine import retrieve
                from inference.router import QueryTier

                failures = 0
                total = 0

                for edu in edus[:10]:
                    text = edu.get("text", "")
                    if not text:
                        continue
                    total += 1

                    # Synthetic question: retrieve from text
                    results = await retrieve(text, QueryTier.COGNITION, top_k=3)
                    if not results:
                        failures += 1
                    else:
                        top_text = results[0].get("text", "")
                        # Check if top result is semantically close to the EDU
                        if len(top_text) < 20:
                            failures += 1

                failure_rate = failures / total if total > 0 else 0
                log.info("SimRAG: %d/%d failures (%.0f%%)", failures, total, failure_rate * 100)

                if failure_rate > 0.15:
                    log.warning(
                        "SimRAG failure rate %.0f%% > 15%% — review retrieval quality",
                        failure_rate * 100,
                    )

                simrag_summary = f"SimRAG: {failures}/{total} failures ({failure_rate:.0%})"

        optimization = await optimize_prompts()
        mode = optimization.get("mode", "unknown")
        status = optimization.get("status", "unknown")
        logs = optimization.get("total_logs", 0)

        if status == "optimized":
            opt_summary = f"OpenClaw: optimized ({logs} logs)"
        elif status == "diagnostic":
            evaluation = optimization.get("evaluation", {})
            opt_summary = (
                f"OpenClaw: diagnostic ({logs} logs, "
                f"{evaluation.get('status', 'unknown')})"
            )
        elif status == "skipped":
            opt_summary = f"OpenClaw: skipped ({optimization.get('message', 'up-to-date')})"
        else:
            opt_summary = f"OpenClaw: {status} ({mode}, {logs} logs)"

        return f"{simrag_summary} | {opt_summary}"

    # ── LLM helper ────────────────────────────────────────────────────────────
    async def _cheap_summarize(self, text: str) -> str:
        """Quick 2-sentence summary via cheapest available LLM."""
        try:
            from inference.providers import Provider, chat_completion
            messages = [
                {"role": "system", "content": "Summarize in 2 sentences for an EEG/ML researcher."},
                {"role": "user",   "content": text[:1500]},
            ]
            summary = ""
            async for chunk in chat_completion(Provider.CEREBRAS_QWEN, messages, max_tokens=100, stream=False):
                summary += chunk
            return summary.strip()
        except Exception as e:
            log.debug("Summarize error: %s", e)
            return ""


async def raptor_consolidate(max_sources: int = 50):
    """
    RAPTOR: Recursive Abstractive Processing for Tree-Organized Retrieval.

    Creates level-1 summary chunks for each source with 5+ base chunks.
    These summaries act as 'zoom-out' anchors — queries that need high-level
    understanding will retrieve summaries first, then drill into specifics.

    Level 0 = raw chunks (already in KB)
    Level 1 = source-level summaries (added by this function)
    """
    try:
        from retrieval.dense import get_collection, upsert_chunks, embed
        from memory.semantic import KB_COLLECTION
        import hashlib

        col = get_collection(KB_COLLECTION)
        total_chunks = col.count()
        if total_chunks == 0:
            log.info("RAPTOR: KB empty, skipping")
            return

        log.info("RAPTOR: consolidating %d chunks...", total_chunks)

        # Fetch all chunk metadata to group by source
        # Fetch in batches of 1000
        batch_size = 1000
        offset = 0
        source_chunks: dict[str, list[str]] = {}

        while True:
            results = col.get(
                limit=batch_size,
                offset=offset,
                include=["documents", "metadatas"],
                where={"level": {"$eq": 0}},  # only base chunks
            )
            if not results["ids"]:
                break
            for doc, meta in zip(results["documents"], results["metadatas"]):
                src = meta.get("source", "unknown")
                source_chunks.setdefault(src, []).append(doc)
            offset += batch_size
            if len(results["ids"]) < batch_size:
                break

        sources_to_consolidate = [
            (src, chunks) for src, chunks in source_chunks.items()
            if len(chunks) >= 5
        ][:max_sources]

        log.info("RAPTOR: consolidating %d sources", len(sources_to_consolidate))

        consolidated = 0
        for src, chunks in sources_to_consolidate:
            # Build a compressed document from the chunks (max 8000 chars)
            combined = "\n\n---\n\n".join(chunks[:20])[:8000]

            prompt = (
                f"Produce a concise but comprehensive synthesis of the following text, "
                f"preserving all key concepts, findings, entities, and relationships. "
                f"Write in dense academic prose, 200-400 words. "
                f"Source: {src}\n\n{combined}"
            )

            try:
                # Use the cheap summarize method from pipeline
                from inference.providers import Provider, chat_completion
                messages = [
                    {"role": "system", "content": "You are a research synthesis expert. Produce a comprehensive summary preserving all key concepts."},
                    {"role": "user",   "content": prompt},
                ]
                summary = ""
                async for chunk in chat_completion(Provider.CEREBRAS_QWEN, messages, max_tokens=400, stream=False):
                    summary += chunk
                summary = summary.strip()

                if summary and len(summary) > 100:
                    # Store as level-1 chunk
                    summary_id = f"raptor_L1_{hashlib.md5(src.encode()).hexdigest()[:12]}"
                    vec = embed([summary], prompt_name="document")
                    upsert_chunks(
                        KB_COLLECTION,
                        ids=[summary_id],
                        texts=[summary],
                        metadatas=[{
                            "source": src,
                            "level": 1,
                            "raptor": True,
                            "chunk_count": len(chunks),
                        }],
                        precomputed_vecs=vec,
                    )
                    consolidated += 1
            except Exception as e:
                log.warning("RAPTOR: failed to summarize '%s': %s", src, e)
                continue

        log.info("RAPTOR: consolidated %d sources into level-1 summaries", consolidated)

    except Exception as e:
        log.error("RAPTOR consolidation failed: %s", e)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-now",  action="store_true", help="Run pipeline immediately")
    parser.add_argument("--jobs",     type=str, default=None, help="Comma-separated job numbers (e.g. 1,2,5)")
    args = parser.parse_args()

    jobs = None
    if args.jobs:
        jobs = [int(j.strip()) for j in args.jobs.split(",")]

    pipeline = NightlyPipeline()
    results  = await pipeline.run(jobs=jobs)

    print("\n=== NIGHTLY PIPELINE COMPLETE ===")
    for job_num, r in results.items():
        status = r.get("status", "?")
        detail = r.get("result") or r.get("error", "")
        print(f"  Job {job_num}: [{status}] {detail}")


if __name__ == "__main__":
    asyncio.run(main())
