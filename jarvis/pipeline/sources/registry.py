"""
Source Registry — the intelligence layer that decides WHICH sources answer WHICH queries.

Architecture:
  Every source is classified on 4 axes:
    tier      : INGEST (batch, nightly) | REALTIME (query-time) | ONDEMAND (explicit request)
    domain    : which knowledge domains it covers
    latency_p95: expected p95 API latency in ms (enforced as timeout budget)
    priority  : 1 (always try) → 5 (try only if higher-priority sources miss)

Routing logic:
  REFLEX tier     → local DB only, NO external calls
  COGNITION tier  → fast REALTIME sources for detected domain (budget: 400ms parallel)
  DEEP_RESEARCH   → all relevant REALTIME sources (budget: 3000ms parallel, each source 3s timeout)
  NIGHTLY pipeline→ all INGEST sources in order of priority

Domain detection classifies each query into one or more of 12 domains using
keyword heuristics + embedding similarity to domain anchors.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Callable, Coroutine

log = logging.getLogger(__name__)


# ─── Enums ────────────────────────────────────────────────────────────────────

class SourceTier(Enum):
    INGEST   = "ingest"    # batch / nightly
    REALTIME = "realtime"  # query-time API call
    ONDEMAND = "ondemand"  # only when explicitly asked


class Domain(Enum):
    ACADEMIC    = "academic"
    CODE        = "code"
    MATH        = "math"
    SCIENCE     = "science"
    BIOLOGY     = "biology"
    CHEMISTRY   = "chemistry"
    LAW         = "law"
    ECONOMICS   = "economics"
    GEO         = "geo"
    NEWS        = "news"
    ONTOLOGY    = "ontology"
    BOOKS       = "books"
    SOCIAL      = "social"
    MEDIA       = "media"
    GENERAL     = "general"


# ─── Source descriptor ────────────────────────────────────────────────────────

@dataclass
class Source:
    id:          str
    name:        str
    tier:        SourceTier
    domains:     list[Domain]
    priority:    int              # 1 = highest
    latency_p95: int              # ms — used as timeout budget
    rate_limit:  str              # human-readable e.g. "100K/day"
    key_required: bool = False
    fetch_fn:    Callable | None = None   # set after import to avoid circular deps
    ingest_fn:   Callable | None = None   # for INGEST tier sources
    enabled:     bool = True

    @property
    def timeout_s(self) -> float:
        return min(self.latency_p95 / 1000 * 1.5, 3.0)   # 1.5x p95, max 3s


# ─── Domain keyword anchors ────────────────────────────────────────────────────
# These detect which domain(s) a query belongs to.

DOMAIN_KEYWORDS: dict[Domain, list[str]] = {
    Domain.ACADEMIC: [
        "paper", "study", "journal", "research", "citation", "doi", "pubmed",
        "arxiv", "preprint", "abstract", "literature", "authors", "published",
        "eeg", "bci", "neuroscience", "adhd", "signal processing", "dataset",
    ],
    Domain.CODE: [
        "code", "implement", "function", "class", "bug", "library", "package",
        "python", "pytorch", "numpy", "api", "github", "script", "algorithm",
        "pip", "import", "module", "debug", "error", "traceback",
    ],
    Domain.MATH: [
        "equation", "formula", "theorem", "proof", "integral", "derivative",
        "matrix", "eigenvalue", "manifold", "topology", "algebra", "calculus",
        "fourier", "laplace", "riemannian", "sequence", "series", "combinatorics",
    ],
    Domain.SCIENCE: [
        "experiment", "measurement", "data", "sensor", "physics", "chemistry",
        "climate", "earth", "space", "nasa", "satellite", "observation",
        "zenodo", "figshare", "dataset",
    ],
    Domain.BIOLOGY: [
        "gene", "protein", "cell", "organism", "dna", "rna", "sequence",
        "uniprot", "pubchem", "pathway", "disease", "clinical", "biomedical",
        "neuron", "brain", "cortex", "synapse",
    ],
    Domain.CHEMISTRY: [
        "molecule", "compound", "reaction", "chemical", "formula", "structure",
        "pubchem", "chemspider", "cas number", "smiles",
    ],
    Domain.LAW: [
        "law", "legal", "court", "patent", "ruling", "legislation", "statute",
        "regulation", "case", "judge", "copyright", "intellectual property",
    ],
    Domain.ECONOMICS: [
        "economy", "gdp", "inflation", "interest rate", "market", "stock",
        "trade", "finance", "monetary", "fiscal", "fred", "imf", "world bank",
        "unemployment", "price", "commodity",
    ],
    Domain.GEO: [
        "map", "location", "latitude", "longitude", "geography", "country",
        "city", "satellite", "terrain", "elevation", "coordinates",
    ],
    Domain.NEWS: [
        "news", "article", "headline", "report", "today", "yesterday",
        "recently", "latest", "breaking", "announced", "published today",
    ],
    Domain.ONTOLOGY: [
        "definition", "meaning", "concept", "relation", "ontology", "taxonomy",
        "hierarchy", "category", "type", "is a", "subclass",
    ],
    Domain.BOOKS: [
        "book", "textbook", "chapter", "author", "novel", "history",
        "philosophy", "literature", "quote", "passage", "wrote",
    ],
    Domain.SOCIAL: [
        "reddit", "discussion", "community", "forum", "opinion", "people say",
        "hacker news", "social", "comment", "thread",
    ],
}


def detect_domains(query: str, max_domains: int = 3) -> list[Domain]:
    """
    Detect which knowledge domains a query addresses.
    Returns sorted list of Domain enums (most relevant first).
    """
    q = query.lower()
    scores: dict[Domain, int] = {}

    for domain, keywords in DOMAIN_KEYWORDS.items():
        score = sum(1 for kw in keywords if kw in q)
        if score > 0:
            scores[domain] = score

    # Always include GENERAL fallback
    if not scores:
        return [Domain.ACADEMIC, Domain.GENERAL]

    sorted_domains = sorted(scores, key=lambda d: -scores[d])
    result = sorted_domains[:max_domains]

    # Academic is almost always relevant for this user
    if Domain.ACADEMIC not in result:
        result.append(Domain.ACADEMIC)

    return result


# ─── The Registry ─────────────────────────────────────────────────────────────

class SourceRegistry:
    """
    Central registry of all knowledge sources.
    Provides tier-aware, domain-filtered source selection.
    """

    def __init__(self):
        self._sources: dict[str, Source] = {}
        self._register_all()

    def register(self, source: Source):
        self._sources[source.id] = source

    def get(self, source_id: str) -> Source | None:
        return self._sources.get(source_id)

    def get_realtime(self, domains: list[Domain], tier_budget_ms: int) -> list[Source]:
        """
        Return REALTIME sources relevant to given domains,
        ordered by priority, filtered by latency budget.
        """
        candidates = [
            s for s in self._sources.values()
            if s.tier == SourceTier.REALTIME
            and s.enabled
            and any(d in s.domains for d in domains)
            and s.latency_p95 <= tier_budget_ms
        ]
        return sorted(candidates, key=lambda s: s.priority)

    def get_ingest(self, domains: list[Domain] | None = None) -> list[Source]:
        """Return INGEST sources for nightly pipeline."""
        sources = [
            s for s in self._sources.values()
            if s.tier == SourceTier.INGEST and s.enabled
        ]
        if domains:
            sources = [
                s for s in sources
                if any(d in s.domains for d in domains)
            ]
        return sorted(sources, key=lambda s: s.priority)

    def disable(self, source_id: str):
        if source_id in self._sources:
            self._sources[source_id].enabled = False
            log.info("Source disabled: %s", source_id)

    def enable(self, source_id: str):
        if source_id in self._sources:
            self._sources[source_id].enabled = True

    def status(self) -> dict:
        return {
            s.id: {"enabled": s.enabled, "tier": s.tier.value, "priority": s.priority}
            for s in sorted(self._sources.values(), key=lambda x: x.priority)
        }

    # ── Registration ─────────────────────────────────────────────────────────

    def _register_all(self):
        """Register all 80+ sources with their metadata."""

        # ── ACADEMIC — REALTIME ─────────────────────────────────────────────
        self.register(Source(
            id="semantic_scholar", name="Semantic Scholar",
            tier=SourceTier.REALTIME, domains=[Domain.ACADEMIC],
            priority=1, latency_p95=400, rate_limit="100 req/s",
        ))
        self.register(Source(
            id="openalex", name="OpenAlex",
            tier=SourceTier.REALTIME, domains=[Domain.ACADEMIC],
            priority=1, latency_p95=500, rate_limit="100K/day",
        ))
        self.register(Source(
            id="arxiv", name="arXiv",
            tier=SourceTier.REALTIME, domains=[Domain.ACADEMIC, Domain.SCIENCE, Domain.MATH],
            priority=1, latency_p95=700, rate_limit="unlimited",
        ))
        self.register(Source(
            id="crossref", name="Crossref",
            tier=SourceTier.REALTIME, domains=[Domain.ACADEMIC],
            priority=2, latency_p95=700, rate_limit="polite pool",
        ))
        self.register(Source(
            id="core_api", name="CORE API",
            tier=SourceTier.REALTIME, domains=[Domain.ACADEMIC],
            priority=2, latency_p95=600, rate_limit="10K/day", key_required=True,
        ))
        self.register(Source(
            id="biorxiv", name="bioRxiv/medRxiv",
            tier=SourceTier.REALTIME, domains=[Domain.ACADEMIC, Domain.BIOLOGY],
            priority=2, latency_p95=400, rate_limit="unlimited",
        ))
        self.register(Source(
            id="europe_pmc", name="Europe PMC",
            tier=SourceTier.REALTIME, domains=[Domain.ACADEMIC, Domain.BIOLOGY],
            priority=2, latency_p95=500, rate_limit="unlimited",
        ))
        self.register(Source(
            id="icite", name="iCite (NIH)",
            tier=SourceTier.REALTIME, domains=[Domain.ACADEMIC],
            priority=2, latency_p95=300, rate_limit="unlimited",
        ))
        self.register(Source(
            id="doaj", name="DOAJ",
            tier=SourceTier.REALTIME, domains=[Domain.ACADEMIC],
            priority=3, latency_p95=500, rate_limit="unlimited",
        ))
        self.register(Source(
            id="ieee_xplore", name="IEEE Xplore",
            tier=SourceTier.REALTIME, domains=[Domain.ACADEMIC, Domain.CODE],
            priority=3, latency_p95=600, rate_limit="200/week", key_required=True,
        ))
        self.register(Source(
            id="scite_ai", name="scite.ai",
            tier=SourceTier.REALTIME, domains=[Domain.ACADEMIC],
            priority=3, latency_p95=500, rate_limit="free tier", key_required=True,
        ))
        self.register(Source(
            id="dimensions", name="Dimensions",
            tier=SourceTier.REALTIME, domains=[Domain.ACADEMIC, Domain.SCIENCE],
            priority=3, latency_p95=600, rate_limit="free web",
        ))
        self.register(Source(
            id="orcid", name="ORCID",
            tier=SourceTier.REALTIME, domains=[Domain.ACADEMIC],
            priority=4, latency_p95=400, rate_limit="unlimited",
        ))

        # ── CODE — REALTIME ──────────────────────────────────────────────────
        self.register(Source(
            id="papers_with_code", name="Papers With Code",
            tier=SourceTier.REALTIME, domains=[Domain.ACADEMIC, Domain.CODE],
            priority=1, latency_p95=400, rate_limit="unlimited",
        ))
        self.register(Source(
            id="github_api", name="GitHub API",
            tier=SourceTier.REALTIME, domains=[Domain.CODE],
            priority=2, latency_p95=400, rate_limit="5K/hr",
        ))
        self.register(Source(
            id="huggingface", name="Hugging Face Datasets",
            tier=SourceTier.REALTIME, domains=[Domain.CODE, Domain.SCIENCE],
            priority=2, latency_p95=500, rate_limit="free tier",
        ))
        self.register(Source(
            id="software_heritage", name="Software Heritage",
            tier=SourceTier.REALTIME, domains=[Domain.CODE],
            priority=2, latency_p95=800, rate_limit="unlimited",
        ))
        self.register(Source(
            id="pypi", name="PyPI",
            tier=SourceTier.REALTIME, domains=[Domain.CODE],
            priority=2, latency_p95=300, rate_limit="unlimited",
        ))
        self.register(Source(
            id="libraries_io", name="Libraries.io",
            tier=SourceTier.REALTIME, domains=[Domain.CODE],
            priority=3, latency_p95=400, rate_limit="60/min", key_required=True,
        ))

        # ── MATH — REALTIME ──────────────────────────────────────────────────
        self.register(Source(
            id="oeis", name="OEIS",
            tier=SourceTier.REALTIME, domains=[Domain.MATH],
            priority=1, latency_p95=500, rate_limit="unlimited",
        ))
        self.register(Source(
            id="wolfram_alpha", name="Wolfram Alpha",
            tier=SourceTier.REALTIME, domains=[Domain.MATH, Domain.SCIENCE],
            priority=2, latency_p95=800, rate_limit="2K/month", key_required=True,
        ))
        self.register(Source(
            id="zbmath", name="zbMATH Open",
            tier=SourceTier.REALTIME, domains=[Domain.MATH, Domain.ACADEMIC],
            priority=2, latency_p95=500, rate_limit="unlimited",
        ))

        # ── SCIENCE DATA — REALTIME ──────────────────────────────────────────
        self.register(Source(
            id="zenodo", name="Zenodo",
            tier=SourceTier.REALTIME, domains=[Domain.SCIENCE, Domain.ACADEMIC],
            priority=2, latency_p95=500, rate_limit="unlimited",
        ))
        self.register(Source(
            id="figshare", name="Figshare",
            tier=SourceTier.REALTIME, domains=[Domain.SCIENCE, Domain.ACADEMIC],
            priority=3, latency_p95=500, rate_limit="unlimited",
        ))
        self.register(Source(
            id="nasa_ads", name="NASA ADS",
            tier=SourceTier.REALTIME, domains=[Domain.SCIENCE, Domain.ACADEMIC],
            priority=3, latency_p95=400, rate_limit="unlimited", key_required=True,
        ))

        # ── BIOLOGY — REALTIME ───────────────────────────────────────────────
        self.register(Source(
            id="pubchem", name="PubChem",
            tier=SourceTier.REALTIME, domains=[Domain.CHEMISTRY, Domain.BIOLOGY],
            priority=2, latency_p95=400, rate_limit="unlimited",
        ))
        self.register(Source(
            id="uniprot", name="UniProt",
            tier=SourceTier.REALTIME, domains=[Domain.BIOLOGY],
            priority=2, latency_p95=400, rate_limit="unlimited",
        ))
        self.register(Source(
            id="ncbi_entrez", name="NCBI Entrez",
            tier=SourceTier.REALTIME, domains=[Domain.BIOLOGY, Domain.ACADEMIC],
            priority=2, latency_p95=600, rate_limit="10/s",
        ))
        self.register(Source(
            id="disgenet", name="DisGeNET",
            tier=SourceTier.REALTIME, domains=[Domain.BIOLOGY],
            priority=3, latency_p95=500, rate_limit="free tier", key_required=True,
        ))

        # ── ONTOLOGY — REALTIME ──────────────────────────────────────────────
        self.register(Source(
            id="conceptnet", name="ConceptNet",
            tier=SourceTier.REALTIME, domains=[Domain.ONTOLOGY, Domain.GENERAL],
            priority=2, latency_p95=300, rate_limit="unlimited",
        ))
        self.register(Source(
            id="dbpedia", name="DBpedia SPARQL",
            tier=SourceTier.REALTIME, domains=[Domain.ONTOLOGY, Domain.GENERAL],
            priority=3, latency_p95=700, rate_limit="unlimited",
        ))
        self.register(Source(
            id="bioontology", name="BioPortal",
            tier=SourceTier.REALTIME, domains=[Domain.ONTOLOGY, Domain.BIOLOGY],
            priority=3, latency_p95=500, rate_limit="unlimited", key_required=True,
        ))

        # ── ECONOMICS — REALTIME ─────────────────────────────────────────────
        self.register(Source(
            id="fred", name="FRED",
            tier=SourceTier.REALTIME, domains=[Domain.ECONOMICS],
            priority=1, latency_p95=400, rate_limit="unlimited", key_required=True,
        ))
        self.register(Source(
            id="world_bank", name="World Bank",
            tier=SourceTier.REALTIME, domains=[Domain.ECONOMICS],
            priority=1, latency_p95=500, rate_limit="unlimited",
        ))
        self.register(Source(
            id="sec_edgar", name="SEC EDGAR",
            tier=SourceTier.REALTIME, domains=[Domain.ECONOMICS, Domain.LAW],
            priority=2, latency_p95=500, rate_limit="unlimited",
        ))

        # ── LAW — REALTIME ───────────────────────────────────────────────────
        self.register(Source(
            id="uspto", name="USPTO Patents",
            tier=SourceTier.REALTIME, domains=[Domain.LAW],
            priority=2, latency_p95=600, rate_limit="unlimited",
        ))
        self.register(Source(
            id="courtlistener", name="CourtListener",
            tier=SourceTier.REALTIME, domains=[Domain.LAW],
            priority=2, latency_p95=500, rate_limit="5K/day",
        ))

        # ── NEWS — REALTIME ──────────────────────────────────────────────────
        self.register(Source(
            id="newsapi", name="NewsAPI",
            tier=SourceTier.REALTIME, domains=[Domain.NEWS],
            priority=2, latency_p95=400, rate_limit="100/day", key_required=True,
        ))
        self.register(Source(
            id="gdelt", name="GDELT",
            tier=SourceTier.REALTIME, domains=[Domain.NEWS, Domain.GENERAL],
            priority=1, latency_p95=700, rate_limit="unlimited",
        ))
        self.register(Source(
            id="wayback_cdx", name="Wayback CDX",
            tier=SourceTier.REALTIME, domains=[Domain.NEWS, Domain.BOOKS],
            priority=3, latency_p95=500, rate_limit="unlimited",
        ))
        self.register(Source(
            id="common_crawl_web", name="Common Crawl Web Index",
            tier=SourceTier.REALTIME, domains=[Domain.GENERAL, Domain.ACADEMIC, Domain.BOOKS, Domain.NEWS],
            priority=4, latency_p95=1200, rate_limit="indexed crawl",
        ))

        # ── BOOKS — REALTIME ─────────────────────────────────────────────────
        self.register(Source(
            id="wikipedia", name="Wikipedia",
            tier=SourceTier.REALTIME, domains=[Domain.GENERAL, Domain.BOOKS],
            priority=1, latency_p95=300, rate_limit="unlimited",
        ))
        self.register(Source(
            id="open_library", name="Open Library",
            tier=SourceTier.REALTIME, domains=[Domain.BOOKS],
            priority=2, latency_p95=500, rate_limit="unlimited",
        ))
        self.register(Source(
            id="gutenberg", name="Project Gutenberg",
            tier=SourceTier.REALTIME, domains=[Domain.BOOKS],
            priority=3, latency_p95=500, rate_limit="unlimited",
        ))

        # ── SOCIAL & COMMUNITY — REALTIME ───────────────────────────────────
        self.register(Source(
            id="hacker_news", name="Hacker News",
            tier=SourceTier.REALTIME, domains=[Domain.CODE, Domain.ACADEMIC, Domain.GENERAL],
            priority=2, latency_p95=300, rate_limit="unlimited",
        ))
        self.register(Source(
            id="reddit", name="Reddit",
            tier=SourceTier.REALTIME, domains=[Domain.SOCIAL, Domain.GENERAL],
            priority=3, latency_p95=500, rate_limit="100/min", key_required=False,
        ))
        self.register(Source(
            id="stack_overflow", name="Stack Overflow",
            tier=SourceTier.REALTIME, domains=[Domain.CODE],
            priority=2, latency_p95=400, rate_limit="300/day",
        ))

        # ── STRUCTURED KNOWLEDGE — REALTIME ─────────────────────────────────
        self.register(Source(
            id="wikidata", name="Wikidata",
            tier=SourceTier.REALTIME, domains=[Domain.GENERAL, Domain.ONTOLOGY, Domain.ACADEMIC],
            priority=1, latency_p95=400, rate_limit="unlimited",
        ))
        self.register(Source(
            id="wikisource", name="Wikisource",
            tier=SourceTier.REALTIME, domains=[Domain.BOOKS, Domain.LAW, Domain.GENERAL],
            priority=3, latency_p95=500, rate_limit="unlimited",
        ))

        # ── BIOLOGY EXTENDED — REALTIME ──────────────────────────────────────
        self.register(Source(
            id="opentargets", name="OpenTargets",
            tier=SourceTier.REALTIME, domains=[Domain.BIOLOGY],
            priority=2, latency_p95=500, rate_limit="unlimited",
        ))
        self.register(Source(
            id="kegg", name="KEGG Pathways",
            tier=SourceTier.REALTIME, domains=[Domain.BIOLOGY, Domain.CHEMISTRY],
            priority=2, latency_p95=400, rate_limit="unlimited",
        ))
        self.register(Source(
            id="rcsb_pdb", name="RCSB PDB",
            tier=SourceTier.REALTIME, domains=[Domain.BIOLOGY],
            priority=3, latency_p95=400, rate_limit="unlimited",
        ))

        # ── ECONOMICS EXTENDED — REALTIME ────────────────────────────────────
        self.register(Source(
            id="imf_data", name="IMF Data API",
            tier=SourceTier.REALTIME, domains=[Domain.ECONOMICS],
            priority=2, latency_p95=600, rate_limit="unlimited",
        ))
        self.register(Source(
            id="alpha_vantage", name="Alpha Vantage",
            tier=SourceTier.REALTIME, domains=[Domain.ECONOMICS],
            priority=3, latency_p95=500, rate_limit="25/day", key_required=True,
        ))
        self.register(Source(
            id="govtrack", name="GovTrack",
            tier=SourceTier.REALTIME, domains=[Domain.LAW, Domain.ECONOMICS],
            priority=3, latency_p95=500, rate_limit="unlimited",
        ))
        self.register(Source(
            id="epo_patents", name="EPO Open Patent Services",
            tier=SourceTier.REALTIME, domains=[Domain.LAW],
            priority=3, latency_p95=700, rate_limit="unlimited",
        ))

        # ── EARTH & CLIMATE — REALTIME ───────────────────────────────────────
        self.register(Source(
            id="noaa_climate", name="NOAA Climate Data",
            tier=SourceTier.REALTIME, domains=[Domain.SCIENCE, Domain.GEO],
            priority=2, latency_p95=600, rate_limit="unlimited",
        ))
        self.register(Source(
            id="osm_nominatim", name="OpenStreetMap / Nominatim",
            tier=SourceTier.REALTIME, domains=[Domain.GEO],
            priority=2, latency_p95=400, rate_limit="1/s (respectful)",
        ))

        # ── MULTIMEDIA — REALTIME ────────────────────────────────────────────
        self.register(Source(
            id="youtube_transcripts", name="YouTube Transcripts",
            tier=SourceTier.REALTIME, domains=[Domain.GENERAL, Domain.ACADEMIC, Domain.CODE],
            priority=3, latency_p95=1500, rate_limit="10K/day", key_required=False,
        ))
        self.register(Source(
            id="wikimedia_commons", name="Wikimedia Commons",
            tier=SourceTier.REALTIME, domains=[Domain.GENERAL, Domain.BOOKS, Domain.MEDIA],
            priority=3, latency_p95=400, rate_limit="unlimited",
        ))
        self.register(Source(
            id="library_of_congress", name="Library of Congress",
            tier=SourceTier.REALTIME, domains=[Domain.BOOKS, Domain.LAW, Domain.GENERAL],
            priority=3, latency_p95=600, rate_limit="unlimited",
        ))

        # ── MATH EXTENDED — REALTIME ─────────────────────────────────────────
        self.register(Source(
            id="proofwiki", name="ProofWiki",
            tier=SourceTier.REALTIME, domains=[Domain.MATH],
            priority=3, latency_p95=500, rate_limit="unlimited",
        ))

        # ── INGEST (nightly batch) ───────────────────────────────────────────
        self.register(Source(
            id="pwc_bulk", name="Papers With Code Bulk JSON",
            tier=SourceTier.INGEST, domains=[Domain.ACADEMIC, Domain.CODE],
            priority=1, latency_p95=0, rate_limit="daily JSON",
        ))
        self.register(Source(
            id="biorxiv_feed", name="bioRxiv RSS Feed",
            tier=SourceTier.INGEST, domains=[Domain.ACADEMIC, Domain.BIOLOGY],
            priority=1, latency_p95=0, rate_limit="daily RSS",
        ))
        self.register(Source(
            id="se_dumps", name="Stack Exchange Dumps",
            tier=SourceTier.INGEST, domains=[Domain.CODE, Domain.MATH, Domain.SCIENCE],
            priority=2, latency_p95=0, rate_limit="quarterly IA",
        ))
        self.register(Source(
            id="pmc_ftp", name="PubMed Central FTP",
            tier=SourceTier.INGEST, domains=[Domain.ACADEMIC, Domain.BIOLOGY],
            priority=2, latency_p95=0, rate_limit="monthly",
        ))
        self.register(Source(
            id="common_crawl", name="Common Crawl (targeted)",
            tier=SourceTier.INGEST, domains=[Domain.GENERAL],
            priority=3, latency_p95=0, rate_limit="monthly crawl",
        ))


# ─── Global singleton ─────────────────────────────────────────────────────────
_registry: SourceRegistry | None = None

def get_registry() -> SourceRegistry:
    global _registry
    if _registry is None:
        _registry = SourceRegistry()
        _attach_fetch_fns(_registry)
    return _registry


def _attach_fetch_fns(registry: SourceRegistry):
    """Late-bind fetch functions to avoid circular imports at module load."""
    from pipeline.sources import clients
    mapping = {
        "semantic_scholar": clients.fetch_semantic_scholar,
        "openalex":         clients.fetch_openalex,
        "arxiv":            clients.fetch_arxiv,
        "crossref":         clients.fetch_crossref,
        "core_api":         clients.fetch_core,
        "biorxiv":          clients.fetch_biorxiv,
        "europe_pmc":       clients.fetch_europe_pmc,
        "icite":            clients.fetch_icite,
        "doaj":             clients.fetch_doaj,
        "nasa_ads":         clients.fetch_nasa_ads,
        "papers_with_code": clients.fetch_papers_with_code,
        "github_api":       clients.fetch_github,
        "huggingface":      clients.fetch_huggingface,
        "software_heritage": clients.fetch_software_heritage,
        "pypi":             clients.fetch_pypi,
        "oeis":             clients.fetch_oeis,
        "wolfram_alpha":    clients.fetch_wolfram,
        "zbmath":           clients.fetch_zbmath,
        "zenodo":           clients.fetch_zenodo,
        "pubchem":          clients.fetch_pubchem,
        "ncbi_entrez":      clients.fetch_ncbi,
        "conceptnet":       clients.fetch_conceptnet,
        "dbpedia":          clients.fetch_dbpedia,
        "fred":             clients.fetch_fred,
        "world_bank":       clients.fetch_world_bank,
        "sec_edgar":        clients.fetch_sec_edgar,
        "wikipedia":        clients.fetch_wikipedia,
        "newsapi":          clients.fetch_newsapi,
        "gdelt":            clients.fetch_gdelt,
        "courtlistener":    clients.fetch_courtlistener,
        "wayback_cdx":      clients.fetch_wayback_cdx,
        "common_crawl_web": clients.fetch_common_crawl,
        "uspto":            clients.fetch_uspto,
        "biorxiv_feed":          clients.ingest_biorxiv_feed,
        "common_crawl":          clients.ingest_common_crawl,
        "pwc_bulk":              clients.ingest_pwc_bulk,
        # ── Phase 2 new sources ──────────────────────────────────────────────
        "hacker_news":           clients.fetch_hacker_news,
        "wikidata":              clients.fetch_wikidata,
        "stack_overflow":        clients.fetch_stack_overflow,
        "opentargets":           clients.fetch_opentargets,
        "kegg":                  clients.fetch_kegg,
        "rcsb_pdb":              clients.fetch_rcsb_pdb,
        "imf_data":              clients.fetch_imf_data,
        "noaa_climate":          clients.fetch_noaa_climate,
        "govtrack":              clients.fetch_govtrack,
        "youtube_transcripts":   clients.fetch_youtube_transcripts,
        "wikisource":            clients.fetch_wikisource,
        "library_of_congress":   clients.fetch_library_of_congress,
        "proofwiki":             clients.fetch_proofwiki,
        "reddit":                clients.fetch_reddit,
    }
    for source_id, fn in mapping.items():
        src = registry.get(source_id)
        if src:
            if src.tier == SourceTier.INGEST:
                src.ingest_fn = fn
            else:
                src.fetch_fn = fn
    for src in registry._sources.values():
        if src.tier == SourceTier.INGEST:
            if src.ingest_fn is None:
                src.enabled = False
                log.warning("Disabling ingest source without handler: %s", src.id)
        elif src.fetch_fn is None:
            src.enabled = False
            log.warning("Disabling realtime source without handler: %s", src.id)
