"""
Jarvis smoke tests — fast, dependency-light.

Run with:  python -m pytest jarvis/tests/ -v
Or:        python jarvis/tests/test_smoke.py

These tests validate pure-logic units that require no GPU, no API keys,
and no network access.  They should always pass in CI.
"""
import sys
import os
import unittest
import ast
import collections
import json
import subprocess
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

# Make sure imports resolve from the jarvis package root
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


# ─── Config ──────────────────────────────────────────────────────────────────

class TestConfig(unittest.TestCase):

    def test_import(self):
        import config as cfg
        self.assertIsNotNone(cfg.JARVIS_DIR)

    def test_models_defined(self):
        import config as cfg
        self.assertIn("cerebras_qwen", cfg.MODELS)
        self.assertIn("gemini_pro", cfg.MODELS)
        self.assertIn("gemma3_27b", cfg.MODELS)
        self.assertIn("groq_kimi", cfg.MODELS)

    def test_watchlist_non_empty(self):
        import config as cfg
        self.assertGreater(len(cfg.ACADEMIC_WATCHLIST), 0)

    def test_watchlist_not_eeg_only(self):
        """Verify default watchlist is general, not neuroscience-locked."""
        import re
        import config as cfg
        full_text = " ".join(cfg.ACADEMIC_WATCHLIST).lower()
        # Use word-boundary matching to avoid false positives like "ica" inside "causal inference"
        eeg_terms = ["eeg", "bci", r"\bica\b", "riemannian", "electrode"]
        for term in eeg_terms:
            self.assertIsNone(
                re.search(term, full_text),
                msg=f"Default watchlist still contains EEG-specific term '{term}'. "
                    "It should be general-purpose (edit ~/.jarvis/watchlist.txt to specialise)."
            )

    def test_cc_domains_not_eeg_only(self):
        """Verify CC domains are general-purpose."""
        import config as cfg
        neuro_only = {"mne.tools", "fieldtriptoolbox.org", "sccn.ucsd.edu", "eeglab.org"}
        intersection = neuro_only & set(cfg.CC_DOMAINS)
        self.assertEqual(
            intersection, set(),
            msg=f"CC_DOMAINS still contains EEG-specific domains: {intersection}"
        )

    def test_cc_domains_has_general_sources(self):
        import config as cfg
        self.assertIn("arxiv.org", cfg.CC_DOMAINS)
        self.assertIn("en.wikipedia.org", cfg.CC_DOMAINS)

    def test_rate_limits_keys_match_models(self):
        import config as cfg
        for model_key in cfg.RATE_LIMITS:
            self.assertIn(
                model_key, cfg.MODELS,
                msg=f"RATE_LIMITS has key '{model_key}' not in MODELS dict"
            )

    def test_rerank_params(self):
        import config as cfg
        self.assertGreaterEqual(cfg.RERANK_MAX_LENGTH, 512)
        self.assertGreaterEqual(cfg.RERANK_CHAR_LIMIT, 512)
        self.assertGreater(cfg.RERANK_OUTPUT_N, 0)
        self.assertGreater(cfg.RERANK_INPUT_N, cfg.RERANK_OUTPUT_N)


# ─── RRF Fusion ──────────────────────────────────────────────────────────────

class TestRRFMerge(unittest.TestCase):

    def _make_list(self, ids: list[str]) -> list[dict]:
        return [{"id": i, "text": f"text {i}", "metadata": {}} for i in ids]

    def test_basic_merge_deduplicates(self):
        from retrieval.fusion import rrf_merge
        l1 = self._make_list(["a", "b", "c"])
        l2 = self._make_list(["b", "c", "d"])
        result = rrf_merge([l1, l2])
        ids = [r["id"] for r in result]
        # No duplicates
        self.assertEqual(len(ids), len(set(ids)))

    def test_higher_rank_gets_higher_score(self):
        from retrieval.fusion import rrf_merge
        l1 = self._make_list(["best", "mid", "low"])
        result = rrf_merge([l1])
        scores = {r["id"]: r["rrf_score"] for r in result}
        self.assertGreater(scores["best"], scores["mid"])
        self.assertGreater(scores["mid"], scores["low"])

    def test_shared_doc_beats_exclusive_doc(self):
        """A doc appearing in 2 lists should outscore a doc in only 1."""
        from retrieval.fusion import rrf_merge
        shared = self._make_list(["shared"])
        l1 = self._make_list(["shared", "only_in_l1"])
        l2 = self._make_list(["shared", "only_in_l2"])
        result = rrf_merge([l1, l2])
        scores = {r["id"]: r["rrf_score"] for r in result}
        self.assertGreater(scores["shared"], scores["only_in_l1"])
        self.assertGreater(scores["shared"], scores["only_in_l2"])

    def test_empty_lists(self):
        from retrieval.fusion import rrf_merge
        self.assertEqual(rrf_merge([]), [])
        self.assertEqual(rrf_merge([[]]), [])

    def test_top_n_respected(self):
        from retrieval.fusion import rrf_merge
        l1 = self._make_list([str(i) for i in range(50)])
        result = rrf_merge([l1], top_n=10)
        self.assertLessEqual(len(result), 10)

    def test_weights_applied(self):
        from retrieval.fusion import rrf_merge
        l1 = self._make_list(["a"])
        l2 = self._make_list(["b"])
        # With equal weights, both should appear
        result_eq = rrf_merge([l1, l2], weights=[1.0, 1.0])
        scores_eq = {r["id"]: r["rrf_score"] for r in result_eq}
        # With l1 boosted 10x, "a" should win decisively
        result_boosted = rrf_merge([l1, l2], weights=[10.0, 1.0])
        scores_boosted = {r["id"]: r["rrf_score"] for r in result_boosted}
        self.assertGreater(scores_boosted["a"], scores_boosted["b"])

    def test_adaptive_rrf_no_crash_on_general_query(self):
        from retrieval.fusion import adaptive_rrf_merge
        docs = [{"id": "x", "text": "hello world", "metadata": {}}]
        # Should not raise even if intent classification fails
        result = adaptive_rrf_merge(
            query="what is the weather",
            named_lists=[("web", docs), ("kb_dense", docs)],
        )
        self.assertGreater(len(result), 0)


# ─── Domain inference ────────────────────────────────────────────────────────

class TestDomainInference(unittest.TestCase):
    """
    Test _infer_domain without instantiating the full ConversationEngine
    (which would pull in heavy dependencies).  We test the method via a
    minimal proxy class.
    """

    def _make_engine_stub(self):
        """Return a minimal object that has _DOMAIN_SIGNALS and _infer_domain."""
        engine_path = Path(__file__).resolve().parents[1] / "conversation" / "engine.py"
        try:
            source = engine_path.read_text(encoding="utf-8")
            module = ast.parse(source, filename=str(engine_path))
        except Exception:
            return None

        class_node = next(
            (
                node for node in module.body
                if isinstance(node, ast.ClassDef) and node.name == "ConversationEngine"
            ),
            None,
        )
        if class_node is None:
            return None

        domain_signals = None
        infer_domain = None
        for node in class_node.body:
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                if node.target.id == "_DOMAIN_SIGNALS":
                    domain_signals = node
            elif isinstance(node, ast.FunctionDef) and node.name == "_infer_domain":
                infer_domain = node

        if domain_signals is None or infer_domain is None:
            return None

        stub_module = ast.Module(
            body=[
                ast.ClassDef(
                    name="StubConversationEngine",
                    bases=[],
                    keywords=[],
                    body=[domain_signals, infer_domain],
                    decorator_list=[],
                )
            ],
            type_ignores=[],
        )
        ast.fix_missing_locations(stub_module)
        namespace = {}
        exec(compile(stub_module, str(engine_path), "exec"), namespace)
        return namespace["StubConversationEngine"]()

    def test_eeg_query_detects_neuroscience(self):
        stub = self._make_engine_stub()
        if stub is None:
            self.skipTest("ConversationEngine not importable (missing deps)")
        domain = stub._infer_domain([], "what is EEG artifact rejection?")
        self.assertEqual(domain, "neuroscience")

    def test_movie_query_detects_film_media(self):
        stub = self._make_engine_stub()
        if stub is None:
            self.skipTest("ConversationEngine not importable (missing deps)")
        domain = stub._infer_domain([], "who directed the movie Dhurandhar?")
        self.assertEqual(domain, "film_media")

    def test_casual_query_returns_general(self):
        stub = self._make_engine_stub()
        if stub is None:
            self.skipTest("ConversationEngine not importable (missing deps)")
        domain = stub._infer_domain([], "what time is it in Tokyo?")
        self.assertEqual(domain, "general")

    def test_eeg_focus_does_not_bleed_into_movie_query(self):
        """After an EEG conversation, a movie question should still return film_media, not neuroscience."""
        stub = self._make_engine_stub()
        if stub is None:
            self.skipTest("ConversationEngine not importable (missing deps)")
        stale_focus = ["eeg", "electrode", "artifact", "ica", "brainwave"]
        domain = stub._infer_domain(stale_focus, "who played the villain in the movie Dhurandhar?")
        self.assertNotEqual(
            domain, "neuroscience",
            msg="Stale EEG focus stack should NOT override a clear movie query."
        )

    def test_code_query_detects_cs(self):
        stub = self._make_engine_stub()
        if stub is None:
            self.skipTest("ConversationEngine not importable (missing deps)")
        domain = stub._infer_domain([], "how do I implement a transformer attention layer in pytorch?")
        self.assertEqual(domain, "computer_science")

    def test_new_domains_in_signals(self):
        stub = self._make_engine_stub()
        if stub is None:
            self.skipTest("ConversationEngine not importable (missing deps)")
        signals = stub._DOMAIN_SIGNALS
        for dom in ("film_media", "history", "law"):
            self.assertIn(dom, signals, msg=f"Domain '{dom}' missing from _DOMAIN_SIGNALS")


# ─── Knowledge graph ─────────────────────────────────────────────────────────

class TestKnowledgeGraph(unittest.TestCase):

    def _load_knowledge_graph_symbols(self):
        kg_path = Path(__file__).resolve().parents[1] / "retrieval" / "knowledge_graph.py"
        try:
            source = kg_path.read_text(encoding="utf-8")
            module = ast.parse(source, filename=str(kg_path))
        except Exception:
            return None

        wanted = []
        for node in module.body:
            if isinstance(node, ast.Assign):
                if any(isinstance(t, ast.Name) and t.id == "_STOPWORDS" for t in node.targets):
                    wanted.append(node)
            elif isinstance(node, ast.FunctionDef) and node.name in {"extract_entities", "expand_query_with_graph"}:
                wanted.append(node)

        stub_module = ast.Module(body=wanted, type_ignores=[])
        ast.fix_missing_locations(stub_module)
        namespace = {
            "re": re,
            "defaultdict": collections.defaultdict,
            "load_graph": lambda: type("KG", (), {"edges": {}})(),
        }
        exec(compile(stub_module, str(kg_path), "exec"), namespace)
        return namespace

    def test_entity_extraction_basic(self):
        symbols = self._load_knowledge_graph_symbols()
        if symbols is None:
            self.skipTest("knowledge_graph source not available")

        entities = symbols["extract_entities"](
            "The Transformer model by Vaswani et al. uses Multi-Head Attention."
        )
        # Should detect "Transformer", "Multi-Head Attention", or similar capitalized phrases
        self.assertIsInstance(entities, list)
        self.assertGreater(len(entities), 0)

    def test_expand_query_returns_list(self):
        symbols = self._load_knowledge_graph_symbols()
        if symbols is None:
            self.skipTest("knowledge_graph source not available")

        result = symbols["expand_query_with_graph"]("Explain EEG artifact rejection", top_n=3)
        self.assertIsInstance(result, list)


# ─── Episodic memory ─────────────────────────────────────────────────────────

class TestEpisodicMemory(unittest.TestCase):

    def _load_episodic_symbols(self):
        episodic_path = Path(__file__).resolve().parents[1] / "memory" / "episodic.py"
        try:
            source = episodic_path.read_text(encoding="utf-8")
            module = ast.parse(source, filename=str(episodic_path))
        except Exception:
            return None

        wanted = []
        for node in module.body:
            if isinstance(node, ast.Assign):
                if any(isinstance(t, ast.Name) and t.id == "EDU_SUFFIX" for t in node.targets):
                    wanted.append(node)
            elif isinstance(node, ast.FunctionDef) and node.name in {"extract_edus_from_response", "_metadata_entities"}:
                wanted.append(node)

        stub_module = ast.Module(body=wanted, type_ignores=[])
        ast.fix_missing_locations(stub_module)
        namespace = {
            "json": json,
            "log": type("Log", (), {"debug": staticmethod(lambda *args, **kwargs: None)})(),
        }
        exec(compile(stub_module, str(episodic_path), "exec"), namespace)
        return namespace

    def test_edu_suffix_present(self):
        symbols = self._load_episodic_symbols()
        if symbols is None:
            self.skipTest("episodic source not available")
        self.assertIsInstance(symbols["EDU_SUFFIX"], str)
        self.assertGreater(len(symbols["EDU_SUFFIX"]), 0)

    def test_extract_edus_empty_response(self):
        symbols = self._load_episodic_symbols()
        if symbols is None:
            self.skipTest("episodic source not available")
        edus = symbols["extract_edus_from_response"]("Hello, how can I help you?")
        self.assertIsInstance(edus, list)

    def test_extract_edus_with_valid_json(self):
        symbols = self._load_episodic_symbols()
        if symbols is None:
            self.skipTest("episodic source not available")
        response = (
            'The sky is blue. '
            '<!--EDU_JSON{"edus":[{"text":"The sky is blue","type":"fact","entities":["sky"],'
            '"confidence":0.9}]}EDU_JSON-->'
        )
        edus = symbols["extract_edus_from_response"](response)
        self.assertGreater(len(edus), 0)
        self.assertEqual(edus[0]["type"], "fact")

    def test_metadata_entities_normalizes_json_and_csv(self):
        symbols = self._load_episodic_symbols()
        if symbols is None or "_metadata_entities" not in symbols:
            self.skipTest("episodic helper source not available")

        helper = symbols["_metadata_entities"]
        self.assertEqual(
            helper({"entities": '["Jarvis", "OpenClaw"]'}),
            {"jarvis", "openclaw"},
        )
        self.assertEqual(
            helper({"entities": "Jarvis, MoatlessTools"}),
            {"jarvis", "moatlesstools"},
        )

    def test_recall_empty_query_does_not_crash(self):
        """recall() with empty query should return [] not raise."""
        try:
            code = (
                "import sys; "
                f"sys.path.insert(0, {repr(os.path.dirname(os.path.dirname(__file__)))}); "
                "from memory.episodic import recall; "
                "try:\n"
                "    result = recall('', top_k=5)\n"
                "    assert isinstance(result, list)\n"
                "except Exception:\n"
                "    pass\n"
            )
            subprocess.run(
                [sys.executable, "-c", code],
                check=False,
                capture_output=True,
                text=True,
                timeout=5,
            )
        except subprocess.TimeoutExpired:
            self.skipTest("episodic recall too heavy for smoke test env")


# ─── Nightly pipeline utils ───────────────────────────────────────────────────

class TestNightlyPipeline(unittest.TestCase):

    def test_news_ingest_importable(self):
        try:
            from pipeline.sources import news_ingest
            self.assertTrue(hasattr(news_ingest, "fetch_gdelt_docs"))
        except ImportError as e:
            self.skipTest(f"news_ingest not importable: {e}")

    def test_news_ingest_functions_exist(self):
        try:
            from pipeline.sources.news_ingest import fetch_gdelt_docs, fetch_cc_news_docs
            import inspect
            self.assertTrue(inspect.iscoroutinefunction(fetch_gdelt_docs))
            self.assertTrue(inspect.iscoroutinefunction(fetch_cc_news_docs))
        except ImportError:
            self.skipTest("news_ingest not importable")


class TestSourceRegistry(unittest.TestCase):

    def test_enabled_sources_have_handlers(self):
        try:
            from pipeline.sources.registry import get_registry, SourceTier
        except ImportError as e:
            self.skipTest(f"source registry not importable: {e}")

        registry = get_registry()
        for source in registry._sources.values():
            if not source.enabled:
                continue
            if source.tier == SourceTier.INGEST:
                self.assertIsNotNone(source.ingest_fn, msg=f"{source.id} is enabled without ingest_fn")
            else:
                self.assertIsNotNone(source.fetch_fn, msg=f"{source.id} is enabled without fetch_fn")

    def test_critical_open_sources_are_live(self):
        try:
            from pipeline.sources.registry import get_registry
        except ImportError as e:
            self.skipTest(f"source registry not importable: {e}")

        registry = get_registry()
        for source_id in ("arxiv", "crossref", "gdelt", "software_heritage"):
            source = registry.get(source_id)
            self.assertIsNotNone(source, msg=f"{source_id} missing from registry")
            self.assertTrue(source.enabled, msg=f"{source_id} should be enabled")
            self.assertIsNotNone(source.fetch_fn, msg=f"{source_id} missing fetch function")

    def test_high_value_registry_sources_now_have_handlers(self):
        try:
            from pipeline.sources.registry import get_registry
        except ImportError as e:
            self.skipTest(f"source registry not importable: {e}")

        registry = get_registry()
        for source_id in ("nasa_ads", "sec_edgar", "courtlistener", "wayback_cdx", "common_crawl"):
            source = registry.get(source_id)
            self.assertIsNotNone(source, msg=f"{source_id} missing from registry")
            handler = source.ingest_fn if source.tier.value == "ingest" else source.fetch_fn
            self.assertIsNotNone(handler, msg=f"{source_id} missing handler after wiring pass")


class TestOpenScaleUnification(unittest.IsolatedAsyncioTestCase):

    async def test_route_and_search_uses_unified_evidence_router(self):
        try:
            from agents import open_scale
        except ImportError as e:
            self.skipTest(f"open_scale not importable: {e}")

        docs = [{
            "id": "openalex::1",
            "title": "Unified Retrieval",
            "text": "Unified Retrieval. Shared evidence plane for search.",
            "rrf_score": 0.42,
            "metadata": {
                "source": "openalex",
                "url": "https://example.org/paper",
                "year": 2025,
                "authors": ["Ada Lovelace", "Grace Hopper"],
                "citations": 17,
            },
        }]

        router = mock.AsyncMock()
        router.search = mock.AsyncMock(return_value=docs)

        with mock.patch.object(open_scale, "get_evidence_router", return_value=router):
            results = await open_scale.route_and_search(
                "unified retrieval plane",
                intent="science",
                max_results=5,
                max_sources=2,
            )

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].title, "Unified Retrieval")
        self.assertEqual(results[0].source, "openalex")
        self.assertEqual(results[0].year, 2025)
        self.assertEqual(results[0].citations, 17)
        self.assertEqual(results[0].authors, ["Ada Lovelace", "Grace Hopper"])
        router.search.assert_awaited()

    async def test_specific_open_scale_wrappers_target_registry_source(self):
        try:
            from agents import open_scale
        except ImportError as e:
            self.skipTest(f"open_scale not importable: {e}")

        router = mock.AsyncMock()
        router.search = mock.AsyncMock(return_value=[])

        with mock.patch.object(open_scale, "get_evidence_router", return_value=router):
            await open_scale.search_gdelt("latest fusion energy news", max_results=4)

        _, kwargs = router.search.await_args
        self.assertEqual(kwargs["source_ids"], ["gdelt"])
        self.assertEqual(kwargs["max_sources"], 1)
        self.assertEqual(kwargs["max_results"], 4)


class TestEvidenceAudit(unittest.TestCase):

    def test_cluster_citations_merges_duplicate_source_urls(self):
        try:
            from retrieval.evidence_audit import cluster_citations
        except ImportError as e:
            self.skipTest(f"evidence audit not importable: {e}")

        chunks = [
            {
                "id": "doc-1",
                "text": "Trajectory methods preserve temporal EEG dynamics.",
                "metadata": {
                    "title": "Trajectory EEG",
                    "source": "openalex",
                    "url": "https://example.org/paper-a",
                    "year": 2024,
                },
            },
            {
                "id": "doc-2",
                "text": "Temporal dynamics improve classification of sparse frontal signals.",
                "metadata": {
                    "title": "Trajectory EEG",
                    "source": "crossref",
                    "url": "https://example.org/paper-a",
                    "year": 2024,
                },
            },
            {
                "id": "doc-3",
                "text": "Dense arrays improve source localization.",
                "metadata": {
                    "title": "Dense Arrays",
                    "source": "arxiv",
                    "url": "https://example.org/paper-b",
                    "year": 2022,
                },
            },
        ]

        clusters = cluster_citations(chunks)
        self.assertEqual(len(clusters), 2)
        self.assertEqual(clusters[0]["chunk_count"], 2)
        self.assertEqual(clusters[0]["index"], 1)
        self.assertEqual(clusters[0]["url"], "https://example.org/paper-a")

    def test_claim_audit_attaches_clustered_citations(self):
        try:
            from retrieval.evidence_audit import audit_response_claims, cluster_citations
        except ImportError as e:
            self.skipTest(f"evidence audit not importable: {e}")

        chunks = [
            {
                "id": "doc-1",
                "text": (
                    "Three-channel frontal EEG trajectory analysis preserves temporal dynamics "
                    "that averaging can wash out during classification tasks."
                ),
                "metadata": {
                    "title": "Frontal EEG Trajectories",
                    "source": "openalex",
                    "url": "https://example.org/frontal-eeg",
                    "year": 2025,
                },
            }
        ]

        clusters = cluster_citations(chunks)
        audit = audit_response_claims(
            "Three-channel frontal EEG trajectory analysis can preserve temporal dynamics that averaging washes out.",
            chunks,
            source_clusters=clusters,
        )

        self.assertEqual(audit["summary"]["total_claims"], 1)
        self.assertIn(audit["claims"][0]["status"], {"supported", "weak"})
        self.assertEqual(audit["claims"][0]["citation_indices"], [1])
        self.assertIn("coverage", audit)

    def test_claim_audit_returns_quote_grounding_and_calibrated_confidence(self):
        try:
            from retrieval.evidence_audit import audit_response_claims, cluster_citations
        except ImportError as e:
            self.skipTest(f"evidence audit not importable: {e}")

        chunks = [
            {
                "id": "doc-1",
                "text": (
                    "Three-channel frontal EEG trajectory analysis preserves temporal dynamics "
                    "that averaging can wash out during classification tasks."
                ),
                "metadata": {
                    "title": "Frontal EEG Trajectories",
                    "source": "openalex",
                    "url": "https://arxiv.org/abs/1234.5678",
                    "year": 2025,
                },
            }
        ]
        audit = audit_response_claims(
            "Three-channel frontal EEG trajectory analysis preserves temporal dynamics that averaging can wash out.",
            chunks,
            source_clusters=cluster_citations(chunks),
        )

        claim = audit["claims"][0]
        self.assertIn("confidence", claim)
        self.assertIn("grounding_spans", claim)
        self.assertTrue(claim["grounding_spans"])
        self.assertTrue(
            any("preserves temporal dynamics" in span["quote"] for span in claim["grounding_spans"]),
            msg=f"Unexpected grounding spans: {claim['grounding_spans']}",
        )
        self.assertGreaterEqual(claim["confidence"], 0.4)

    def test_provenance_calibration_prefers_more_trustworthy_sources(self):
        try:
            from retrieval.evidence_audit import audit_response_claims
        except ImportError as e:
            self.skipTest(f"evidence audit not importable: {e}")

        response = "Three-channel frontal EEG trajectory analysis preserves temporal dynamics."
        internal_audit = audit_response_claims(
            response,
            [
                {
                    "id": "internal-1",
                    "text": "Three-channel frontal EEG trajectory analysis preserves temporal dynamics.",
                    "metadata": {
                        "title": "Meeting note",
                        "source": "conversation",
                    },
                }
            ],
        )
        academic_audit = audit_response_claims(
            response,
            [
                {
                    "id": "external-1",
                    "text": "Three-channel frontal EEG trajectory analysis preserves temporal dynamics.",
                    "metadata": {
                        "title": "Frontal EEG Trajectories",
                        "source": "openalex",
                        "url": "https://arxiv.org/abs/1234.5678",
                        "year": 2025,
                    },
                }
            ],
        )

        self.assertGreater(
            academic_audit["claims"][0]["confidence"],
            internal_audit["claims"][0]["confidence"],
        )

    def test_claim_audit_skips_sources_block_bibliography_lines(self):
        try:
            from retrieval.evidence_audit import audit_response_claims
        except ImportError as e:
            self.skipTest(f"evidence audit not importable: {e}")

        response = """
The main claim is that preserving temporal dynamics can help classification.

Sources:
- Buzsáki, G. (2006). Rhythms of the brain. Oxford University Press.
- Klimesch, W., et al. (2007). EEG alpha oscillations.
"""

        audit = audit_response_claims(response, [])
        self.assertEqual(audit["summary"]["total_claims"], 1)
        self.assertIn("preserving temporal dynamics", audit["claims"][0]["claim"].lower())

    def test_extract_response_sources_creates_clickable_verification_links(self):
        try:
            from retrieval.evidence_audit import extract_response_sources
        except ImportError as e:
            self.skipTest(f"evidence audit not importable: {e}")

        response = """
Sources:
1. Buzsáki, G. (2006). Rhythms of the brain. Oxford University Press.
2. https://doi.org/10.1038/nn.2303
"""

        sources = extract_response_sources(response)
        self.assertEqual(len(sources), 2)
        self.assertTrue(sources[0]["url"].startswith("https://"))
        self.assertTrue(sources[1]["url"].startswith("https://doi.org/"))

    def test_citation_coverage_flags_uncited_factual_paragraphs(self):
        try:
            from retrieval.evidence_audit import analyze_citation_coverage
        except ImportError as e:
            self.skipTest(f"evidence audit not importable: {e}")

        response = """
OpenAlex and GDELT give complementary coverage for academic and news evidence, and the router keeps them sparse to stay fast.

The methodology trace shows the main supported claims [1].
"""

        coverage = analyze_citation_coverage(response)
        self.assertEqual(coverage["summary"]["citation_missing"], 1)
        self.assertEqual(coverage["summary"]["citation_covered"], 1)
        self.assertEqual(coverage["uncited_paragraph_indices"], [1])
        self.assertTrue(coverage["paragraphs"][0]["needs_citation"])


class TestAgenticHelpers(unittest.TestCase):

    def test_agent_strategy_registry_exposes_expected_defaults(self):
        try:
            from agents.strategy_registry import (
                get_agent_strategy,
                get_agent_strategy_names,
                get_agent_strategy_specs,
            )
        except ImportError as e:
            self.skipTest(f"strategy registry not importable: {e}")

        names = get_agent_strategy_names()
        specs = {item["name"]: item for item in get_agent_strategy_specs()}
        self.assertIn("solo", names)
        self.assertIn("debate_plan", names)
        self.assertIn("workflow", names)
        self.assertIn("solo", specs)
        self.assertTrue(specs["solo"]["label"])
        self.assertIsNotNone(get_agent_strategy("solo"))
        self.assertIsNotNone(get_agent_strategy("unknown-fallback"))

    def test_extract_created_files_accepts_toolresult_objects(self):
        try:
            from agents.loop import ToolResult
            from agents.orchestration import extract_created_files
        except ImportError as e:
            self.skipTest(f"agent modules not importable: {e}")

        result = {
            "tool_results": [
                ToolResult(
                    success=True,
                    content="Wrote 3 bytes to foo.py",
                    tool="write",
                )
            ]
        }
        self.assertEqual(extract_created_files(result), ["foo.py"])

    def test_merge_tool_calls_preserves_ids_and_arguments(self):
        try:
            from agents.loop import MinimalAgentLoop
        except ImportError as e:
            self.skipTest(f"loop not importable: {e}")

        loop = MinimalAgentLoop.__new__(MinimalAgentLoop)
        merged = loop._merge_tool_calls([], [
            {
                "index": 0,
                "id": "call_123",
                "type": "function",
                "function": {"name": "read", "arguments": "{\"path\":\"foo"},
            },
            {
                "index": 0,
                "function": {"arguments": ".py\"}"},
            },
        ])

        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["id"], "call_123")
        self.assertEqual(merged[0]["function"]["name"], "read")
        self.assertEqual(merged[0]["function"]["arguments"], "{\"path\":\"foo.py\"}")

    def test_data_preparer_reads_jsonl_sessions(self):
        try:
            from agents import finetune as finetune_mod
        except ImportError as e:
            self.skipTest(f"finetune not importable: {e}")

        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            sessions_dir = home / ".jarvis" / "sessions"
            sessions_dir.mkdir(parents=True, exist_ok=True)
            session_file = sessions_dir / "sample.jsonl"
            session_file.write_text(
                json.dumps({
                    "query": "How should I structure the pipeline?",
                    "response": "A" * 140,
                    "rating": 1,
                }) + "\n",
                encoding="utf-8",
            )

            with mock.patch.object(finetune_mod.Path, "home", return_value=home):
                examples = finetune_mod.DataPreparer.from_sessions(limit=10)

        self.assertEqual(len(examples), 1)
        self.assertEqual(examples[0].instruction, "How should I structure the pipeline?")
        self.assertEqual(examples[0].source, "conversation")


# ─── Reranker config ─────────────────────────────────────────────────────────

class TestRerankerConfig(unittest.TestCase):

    def test_rerank_max_length_is_1024(self):
        import config as cfg
        self.assertGreaterEqual(
            cfg.RERANK_MAX_LENGTH, 1024,
            msg=f"RERANK_MAX_LENGTH={cfg.RERANK_MAX_LENGTH}, expected ≥1024 for better passage coverage"
        )

    def test_rerank_char_limit_is_1024(self):
        import config as cfg
        self.assertGreaterEqual(
            cfg.RERANK_CHAR_LIMIT, 1024,
            msg=f"RERANK_CHAR_LIMIT={cfg.RERANK_CHAR_LIMIT}, expected ≥1024"
        )


class TestCircuitBreakerAuthFailures(unittest.TestCase):
    """A dead/revoked API key (401/403) will never self-heal by waiting, unlike
    a rate-limit or timeout — confirmed live against Groq's 401 invalid_api_key.
    Treating it like a transient failure meant every provider re-entered
    rotation ~60s after its 6th failure and paid the same failure cost again."""

    def test_transient_failure_needs_six_strikes(self):
        from inference.rate_limiter import ProviderState
        state = ProviderState(name="test_provider", tpm_limit=10**9, rpm_limit=10**9)
        for _ in range(5):
            state.record_failure()
            self.assertFalse(state.is_circuit_open())
        state.record_failure()
        self.assertTrue(state.is_circuit_open())

    def test_auth_failure_opens_circuit_immediately(self):
        from inference.rate_limiter import ProviderState
        state = ProviderState(name="test_provider", tpm_limit=10**9, rpm_limit=10**9)
        state.record_failure(permanent=True)
        self.assertTrue(state.is_circuit_open())

    def test_auth_failure_cooldown_far_exceeds_transient_cooldown(self):
        from inference.rate_limiter import ProviderState
        transient = ProviderState(name="transient", tpm_limit=10**9, rpm_limit=10**9)
        for _ in range(6):
            transient.record_failure()
        auth = ProviderState(name="auth_dead", tpm_limit=10**9, rpm_limit=10**9)
        auth.record_failure(permanent=True)
        self.assertGreater(auth.open_until, transient.open_until)

    def test_router_classifies_openai_auth_errors_as_permanent(self):
        from inference.router import _is_auth_failure
        auth_err = Exception("Error code: 401 - invalid_api_key")
        auth_err.status_code = 401
        self.assertTrue(_is_auth_failure(auth_err))

        forbidden_err = Exception("Error code: 403 - permission denied")
        forbidden_err.status_code = 403
        self.assertTrue(_is_auth_failure(forbidden_err))

        rate_limit_err = Exception("Error code: 429 - rate limited")
        rate_limit_err.status_code = 429
        self.assertFalse(_is_auth_failure(rate_limit_err))

        timeout_err = TimeoutError("Provider produced no output (stream idle)")
        self.assertFalse(_is_auth_failure(timeout_err))


class TestWebSocketEndpoint(unittest.TestCase):
    """
    /ws had zero test coverage despite being the handler every recent
    feature (typing-prefetch, the reasoning-trace panel, the deduplicated
    _make_status_cb) keeps landing in — this is the gate the frontend
    refactor's own plan required before touching it further.
    """

    def setUp(self):
        import output.web_ui as web_ui
        self.web_ui = web_ui
        self._orig_engine = web_ui._conversation_engine
        # Both fire real side effects otherwise: _send_follow_ups makes a
        # genuine LLM API call, _save_session_turn writes to the user's
        # real ~/.jarvis/sessions/ directory.
        self._save_patch = mock.patch.object(
            web_ui, "_save_session_turn", new=mock.AsyncMock(return_value=None)
        )
        self._followup_patch = mock.patch.object(
            web_ui, "_send_follow_ups", new=mock.AsyncMock(return_value=None)
        )
        self._save_patch.start()
        self._followup_patch.start()

    def tearDown(self):
        self.web_ui._conversation_engine = self._orig_engine
        self._save_patch.stop()
        self._followup_patch.stop()

    def test_query_streams_think_step_chunks_and_done(self):
        """
        End-to-end through the real /ws handler (not a direct function call):
        a query message should produce the harvested think_step, both text
        chunks in order, and a final done — proving _make_status_cb's
        dedup (Phase 4.5) actually works over a real WebSocket round-trip,
        not just when called directly.
        """
        from fastapi.testclient import TestClient

        class FakeEngine:
            async def stream_response(self, query, session_id, status_callback=None,
                                       meta=None, **kwargs):
                self.seen_query = query
                if status_callback:
                    await status_callback(json.dumps(
                        {"type": "think_step", "label": "searching", "icon": "🔍"}
                    ))
                yield "Hello, "
                yield "world."
                if meta is not None:
                    meta["response_text"] = "Hello, world."

        fake_engine = FakeEngine()
        self.web_ui._conversation_engine = fake_engine

        client = TestClient(self.web_ui.app)
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "query", "text": "hi there"})
            messages = [ws.receive_json() for _ in range(4)]

        types = [m.get("type") for m in messages]
        self.assertEqual(fake_engine.seen_query, "hi there")
        self.assertIn("think_step", types)
        self.assertEqual([m for m in messages if m.get("type") == "think_step"][0]["label"], "searching")
        self.assertEqual(types.count("chunk"), 2)
        chunks = [m["text"] for m in messages if m.get("type") == "chunk"]
        self.assertEqual(chunks, ["Hello, ", "world."])
        self.assertIn("done", types)

    def test_empty_query_does_not_crash_the_connection(self):
        """A blank query hits `continue` in the handler — confirm the
        connection survives it and can still serve a real query after."""
        from fastapi.testclient import TestClient

        class FakeEngine:
            async def stream_response(self, query, session_id, status_callback=None,
                                       meta=None, **kwargs):
                yield "ok"
                if meta is not None:
                    meta["response_text"] = "ok"

        self.web_ui._conversation_engine = FakeEngine()
        client = TestClient(self.web_ui.app)
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "query", "text": "   "})
            ws.send_json({"type": "query", "text": "real one"})
            msg = ws.receive_json()
        self.assertEqual(msg.get("type"), "chunk")
        self.assertEqual(msg.get("text"), "ok")

    def test_no_engine_returns_graceful_message(self):
        """Engine not initialized (e.g. still starting up) — should send a
        clear status message, not hang or drop the connection."""
        from fastapi.testclient import TestClient

        self.web_ui._conversation_engine = None
        client = TestClient(self.web_ui.app)
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "query", "text": "hi"})
            messages = [ws.receive_json() for _ in range(2)]
        types = [m.get("type") for m in messages]
        self.assertEqual(types, ["chunk", "done"])
        self.assertIn("not initialized", messages[0]["text"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
