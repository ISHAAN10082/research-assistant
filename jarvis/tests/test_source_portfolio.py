import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


class TestAdaptiveSourcePortfolio(unittest.TestCase):

    def test_build_query_profile_prefers_fresh_news_sources(self):
        from pipeline.sources.evidence_router import build_query_profile
        from pipeline.sources.registry import Domain

        profile = build_query_profile(
            "latest OpenAI product update today",
            [Domain.NEWS, Domain.GENERAL],
        )

        self.assertTrue(profile["time_sensitive"])
        self.assertIn("gdelt", profile["portfolio_ids"])
        self.assertIn("common_crawl_web", profile["portfolio_ids"])
        self.assertTrue(profile["crawl_domains"])
        self.assertTrue(all(isinstance(item, str) for item in profile["crawl_domains"]))

    def test_select_sources_surfaces_query_time_web_index_for_news(self):
        from pipeline.sources.evidence_router import EvidenceRouter, build_query_profile
        from pipeline.sources.registry import Domain

        router = EvidenceRouter()
        profile = build_query_profile(
            "latest fusion energy news today",
            [Domain.NEWS, Domain.GENERAL],
        )

        selected = router.select_sources(
            query="latest fusion energy news today",
            domains=profile["domains"],
            budget_ms=3000,
            max_sources=6,
            query_profile=profile,
        )
        ids = [source.id for source in selected]

        self.assertIn("gdelt", ids)
        self.assertIn("common_crawl_web", ids)
        self.assertIn("wayback_cdx", ids)


class TestQueryTimeCommonCrawl(unittest.IsolatedAsyncioTestCase):

    async def test_fetch_common_crawl_uses_crawl_domains_from_profile(self):
        from pipeline.sources import clients

        clients._CC_RESULT_CACHE.clear()

        fake_fetch = mock.AsyncMock(return_value=[
            {
                "id": "cc_news::https://example.org/story",
                "title": "Latest AI story",
                "text": "Latest AI story. Frontier labs released a new model today.",
                "metadata": {
                    "source": "cc_news",
                    "url": "https://example.org/story",
                    "domain": "example.org",
                    "type": "news",
                    "published": "2026-03-20",
                },
            }
        ])

        with mock.patch("pipeline.sources.news_ingest.fetch_cc_news_docs", new=fake_fetch):
            docs = await clients.fetch_common_crawl(
                "latest AI story",
                limit=2,
                query_profile={"crawl_domains": ["example.org", "news.example.com"]},
            )

        _args, kwargs = fake_fetch.await_args
        self.assertEqual(kwargs["domains"], ["example.org", "news.example.com"])
        self.assertEqual(len(docs), 1)
        self.assertEqual(docs[0]["metadata"]["domain"], "example.org")
