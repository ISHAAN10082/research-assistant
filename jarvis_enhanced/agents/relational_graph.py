"""
Historical Influence Graph — Jarvis Enhanced
Encodes the complete mentor/student/rival/influence network
from the Grand Atlas of Human Genius as a queryable graph.
Uses NetworkX; compatible with existing memory/lightrag.py architecture.
"""

from dataclasses import dataclass, field
from typing import Optional, Union
from enum import Enum

try:
    import networkx as nx
    NETWORKX_AVAILABLE = True
except ImportError:
    NETWORKX_AVAILABLE = False
    nx = None


class EdgeType(Enum):
    """Types of influence relationships between thinkers."""
    MENTOR_OF = "MENTOR_OF"
    STUDENT_OF = "STUDENT_OF"
    RIVAL_OF = "RIVAL_OF"
    BUILT_ON = "BUILT_ON"
    OVERTURNED = "OVERTURNED"
    TRANSMITTED_TO = "TRANSMITTED_TO"
    INSPIRED_BY = "INSPIRED_BY"
    PERSONAL_CORRESPONDENCE = "PERSONAL_CORRESPONDENCE"
    VINDICATED_POSTHUMOUSLY = "VINDICATED_POSTHUMOUSLY"


@dataclass
class RivalryConfig:
    """Configuration describing a historical rivalry between two thinkers."""
    core_dispute: str
    emotional_tenor: str  # "hostile" | "respectful_disagreement" | "complex"
    party_a_position: str
    party_b_position: str
    historical_outcome: str
    still_unresolved: bool


@dataclass
class InfluenceEdge:
    """Represents a directed influence relationship between two thinkers."""
    source: str  # persona_id
    target: str  # persona_id
    edge_type: str  # EdgeType value
    mechanism: str  # how the influence worked
    strength: float  # 0.0-1.0
    time_gap_years: int  # years between them
    cross_civilizational: bool


@dataclass
class PersonaMetadata:
    """Metadata for a persona node in the influence graph."""
    persona_id: str
    name: str
    birth_year: int
    death_year: int
    domains: list[str] = field(default_factory=list)
    civilization: str = "Western"
    era: str = "unknown"


class InfluenceGraph:
    """
    Complete 2,600-year influence network as a queryable graph.
    Encodes mentor/student/rival relationships and documented influences.
    """

    def __init__(self):
        """Initialize the influence graph."""
        if not NETWORKX_AVAILABLE:
            raise ImportError(
                "NetworkX is required for InfluenceGraph. "
                "Install it with: pip install networkx"
            )

        self.graph: nx.DiGraph = nx.DiGraph()
        self.personas: dict[str, PersonaMetadata] = {}
        self.rivalries: dict[tuple, RivalryConfig] = {}

        self._build_graph()

    def _build_graph(self) -> None:
        """Build the complete influence graph with nodes and edges."""
        # Add all personas as nodes
        self._add_personas()
        # Add rivalry configurations
        self._add_rivalries()
        # Add documented influence edges
        self._add_influence_edges()

    def _add_personas(self) -> None:
        """Add persona nodes with metadata."""
        personas_data = [
            PersonaMetadata("socrates", "Socrates", -470, -399, ["philosophy"], "Western", "ancient"),
            PersonaMetadata("plato", "Plato", -428, -348, ["philosophy"], "Western", "ancient"),
            PersonaMetadata("aristotle", "Aristotle", -384, -322, ["philosophy", "science"], "Western", "ancient"),
            PersonaMetadata("alexander_great", "Alexander the Great", -356, -323, ["military", "politics"], "Western", "ancient"),
            PersonaMetadata("euclid", "Euclid", -325, -265, ["mathematics", "geometry"], "Western", "ancient"),
            PersonaMetadata("archimedes", "Archimedes", -287, -212, ["mathematics", "physics", "engineering"], "Western", "ancient"),
            PersonaMetadata("ptolemy", "Claudius Ptolemy", 100, 170, ["astronomy", "mathematics", "geography"], "Western", "ancient"),
            PersonaMetadata("galen", "Galen of Pergamon", 129, 200, ["medicine", "anatomy"], "Western", "ancient"),
            PersonaMetadata("al_khwarizmi", "Muhammad al-Khwarizmi", 780, 850, ["mathematics", "astronomy"], "Islamic", "medieval"),
            PersonaMetadata("al_razi", "Abu Bakr al-Razi", 854, 925, ["medicine", "chemistry"], "Islamic", "medieval"),
            PersonaMetadata("avicenna", "Ibn Sina (Avicenna)", 980, 1037, ["medicine", "philosophy"], "Islamic", "medieval"),
            PersonaMetadata("al_ghazali", "Al-Ghazali", 1058, 1111, ["philosophy", "theology"], "Islamic", "medieval"),
            PersonaMetadata("abelard", "Peter Abelard", 1079, 1142, ["philosophy", "theology"], "Western", "medieval"),
            PersonaMetadata("aquinas", "Thomas Aquinas", 1225, 1274, ["philosophy", "theology"], "Western", "medieval"),
            PersonaMetadata("duns_scotus", "John Duns Scotus", 1266, 1308, ["philosophy", "theology"], "Western", "medieval"),
            PersonaMetadata("leonardo_da_vinci", "Leonardo da Vinci", 1452, 1519, ["art", "science", "engineering"], "Western", "renaissance"),
            PersonaMetadata("copernicus", "Nicolaus Copernicus", 1473, 1543, ["astronomy"], "Western", "renaissance"),
            PersonaMetadata("kepler", "Johannes Kepler", 1571, 1630, ["astronomy", "mathematics"], "Western", "renaissance"),
            PersonaMetadata("galileo", "Galileo Galilei", 1564, 1642, ["astronomy", "physics"], "Western", "renaissance"),
            PersonaMetadata("descartes", "René Descartes", 1596, 1650, ["philosophy", "mathematics", "physics"], "Western", "enlightenment"),
            PersonaMetadata("newton", "Isaac Newton", 1643, 1727, ["physics", "mathematics", "astronomy"], "Western", "enlightenment"),
            PersonaMetadata("leibniz", "Gottfried Wilhelm Leibniz", 1646, 1716, ["mathematics", "philosophy", "physics"], "Western", "enlightenment"),
            PersonaMetadata("locke", "John Locke", 1632, 1704, ["philosophy", "political_theory"], "Western", "enlightenment"),
            PersonaMetadata("hume", "David Hume", 1711, 1776, ["philosophy"], "Western", "enlightenment"),
            PersonaMetadata("kant", "Immanuel Kant", 1724, 1804, ["philosophy"], "Western", "enlightenment"),
            PersonaMetadata("laplace", "Pierre-Simon Laplace", 1749, 1827, ["mathematics", "astronomy", "physics"], "Western", "enlightenment"),
            PersonaMetadata("cuvier", "Georges Cuvier", 1769, 1832, ["paleontology", "biology"], "Western", "enlightenment"),
            PersonaMetadata("dalton", "John Dalton", 1766, 1844, ["chemistry", "physics"], "Western", "industrial"),
            PersonaMetadata("faraday", "Michael Faraday", 1791, 1867, ["physics", "chemistry"], "Western", "industrial"),
            PersonaMetadata("lyell", "Charles Lyell", 1797, 1875, ["geology"], "Western", "industrial"),
            PersonaMetadata("lavoisier", "Antoine Lavoisier", 1743, 1794, ["chemistry"], "Western", "enlightenment"),
            PersonaMetadata("hegel", "Georg Wilhelm Friedrich Hegel", 1770, 1831, ["philosophy"], "Western", "enlightenment"),
            PersonaMetadata("lamarck", "Jean-Baptiste Lamarck", 1744, 1829, ["biology"], "Western", "enlightenment"),
            PersonaMetadata("darwin", "Charles Darwin", 1809, 1882, ["biology", "natural_history"], "Western", "victorian"),
            PersonaMetadata("maxwell", "James Clerk Maxwell", 1831, 1879, ["physics", "mathematics"], "Western", "victorian"),
            PersonaMetadata("boltzmann", "Ludwig Boltzmann", 1844, 1906, ["physics"], "Western", "victorian"),
            PersonaMetadata("mach", "Ernst Mach", 1838, 1916, ["physics", "philosophy"], "Western", "victorian"),
            PersonaMetadata("pasteur", "Louis Pasteur", 1822, 1895, ["chemistry", "medicine"], "Western", "victorian"),
            PersonaMetadata("koch", "Robert Koch", 1843, 1910, ["medicine", "microbiology"], "Western", "victorian"),
            PersonaMetadata("mendeleev", "Dmitri Mendeleev", 1834, 1907, ["chemistry"], "Western", "victorian"),
            PersonaMetadata("boole", "George Boole", 1815, 1864, ["mathematics", "logic"], "Western", "victorian"),
            PersonaMetadata("frege", "Gottlob Frege", 1848, 1925, ["logic", "philosophy", "mathematics"], "Western", "modern"),
            PersonaMetadata("cantor", "Georg Cantor", 1845, 1918, ["mathematics"], "Western", "victorian"),
            PersonaMetadata("kronecker", "Leopold Kronecker", 1823, 1891, ["mathematics"], "Western", "victorian"),
            PersonaMetadata("russell", "Bertrand Russell", 1872, 1970, ["philosophy", "logic", "mathematics"], "Western", "modern"),
            PersonaMetadata("wittgenstein", "Ludwig Wittgenstein", 1889, 1951, ["philosophy", "logic"], "Western", "modern"),
            PersonaMetadata("einstein", "Albert Einstein", 1879, 1955, ["physics", "mathematics"], "Western", "modern"),
            PersonaMetadata("bohr", "Niels Bohr", 1885, 1962, ["physics"], "Western", "modern"),
            PersonaMetadata("heisenberg", "Werner Heisenberg", 1901, 1976, ["physics"], "Western", "modern"),
            PersonaMetadata("schrodinger", "Erwin Schrödinger", 1887, 1961, ["physics"], "Western", "modern"),
            PersonaMetadata("dirac", "Paul Dirac", 1902, 1984, ["physics"], "Western", "modern"),
            PersonaMetadata("planck", "Max Planck", 1858, 1947, ["physics"], "Western", "modern"),
            PersonaMetadata("fisher", "Ronald Fisher", 1890, 1962, ["statistics", "biology"], "Western", "modern"),
            PersonaMetadata("neyman", "Jerzy Neyman", 1894, 1981, ["statistics"], "Western", "modern"),
            PersonaMetadata("pearson", "Karl Pearson", 1857, 1936, ["statistics", "biometry"], "Western", "victorian"),
            PersonaMetadata("turing", "Alan Turing", 1912, 1954, ["mathematics", "computer_science", "logic"], "Western", "modern"),
            PersonaMetadata("shannon", "Claude Shannon", 1916, 2001, ["mathematics", "computer_science", "information_theory"], "Western", "modern"),
            PersonaMetadata("von_neumann", "John von Neumann", 1903, 1957, ["mathematics", "physics", "computer_science"], "Western", "modern"),
            PersonaMetadata("godel", "Kurt Gödel", 1906, 1978, ["mathematics", "logic"], "Western", "modern"),
            PersonaMetadata("ramanujan", "Srinivasa Ramanujan", 1887, 1920, ["mathematics"], "Indian", "modern"),
            PersonaMetadata("watson", "James Watson", 1928, 2022, ["biology", "genetics"], "Western", "modern"),
            PersonaMetadata("crick", "Francis Crick", 1916, 2004, ["biology", "genetics"], "Western", "modern"),
            PersonaMetadata("franklin", "Rosalind Franklin", 1920, 1958, ["chemistry", "biology"], "Western", "modern"),
            PersonaMetadata("hooke", "Robert Hooke", 1635, 1703, ["physics", "biology", "engineering"], "Western", "enlightenment"),
            PersonaMetadata("aristarchus", "Aristarchus of Samos", -310, -230, ["astronomy"], "Western", "ancient"),
            PersonaMetadata("freud", "Sigmund Freud", 1856, 1939, ["psychology"], "Western", "modern"),
            PersonaMetadata("jung", "Carl Jung", 1875, 1961, ["psychology"], "Western", "modern"),
            PersonaMetadata("pavlov", "Ivan Pavlov", 1849, 1936, ["psychology", "physiology"], "Western", "victorian"),
            PersonaMetadata("skinner", "B. F. Skinner", 1904, 1990, ["psychology"], "Western", "modern"),
            PersonaMetadata("piaget", "Jean Piaget", 1896, 1980, ["psychology"], "Western", "modern"),
            PersonaMetadata("riemann", "Bernhard Riemann", 1826, 1866, ["mathematics"], "Western", "victorian"),
            PersonaMetadata("gauss", "Carl Friedrich Gauss", 1777, 1855, ["mathematics", "physics", "astronomy"], "Western", "enlightenment"),
            PersonaMetadata("lobachevsky", "Nikolai Lobachevsky", 1792, 1856, ["mathematics"], "Western", "enlightenment"),
            PersonaMetadata("bolyai", "János Bolyai", 1802, 1860, ["mathematics"], "Western", "enlightenment"),
        ]

        for persona in personas_data:
            self.personas[persona.persona_id] = persona
            self.graph.add_node(
                persona.persona_id,
                name=persona.name,
                birth_year=persona.birth_year,
                death_year=persona.death_year,
                domains=persona.domains,
                civilization=persona.civilization,
                era=persona.era,
            )

    def _add_rivalries(self) -> None:
        """Add documented rivalries."""
        rivalries_data = [
            (
                ("newton", "leibniz"),
                RivalryConfig(
                    core_dispute="Priority in the invention of calculus",
                    emotional_tenor="hostile",
                    party_a_position="I developed the differential and integral calculus first and independently",
                    party_b_position="My infinitesimal method is more general and elegant than your fluxional notation",
                    historical_outcome="Both developed it independently; Newton's publication delayed, Leibniz's notation prevailed",
                    still_unresolved=False,
                ),
            ),
            (
                ("newton", "hooke"),
                RivalryConfig(
                    core_dispute="Credit for inverse-square law of gravity",
                    emotional_tenor="hostile",
                    party_a_position="I derived the law from first principles and demonstrated its universal application",
                    party_b_position="I proposed the inverse-square law; you merely formalized my insight",
                    historical_outcome="Newton received primary credit; Hooke's contribution acknowledged but secondary",
                    still_unresolved=False,
                ),
            ),
            (
                ("einstein", "bohr"),
                RivalryConfig(
                    core_dispute="Interpretation of quantum mechanics and completeness",
                    emotional_tenor="respectful_disagreement",
                    party_a_position="Quantum mechanics is incomplete; hidden variables must exist",
                    party_b_position="The Copenhagen interpretation is complete; reality is fundamentally probabilistic",
                    historical_outcome="Bohr's interpretation became standard; Einstein's concerns vindicated decades later",
                    still_unresolved=True,
                ),
            ),
            (
                ("cantor", "kronecker"),
                RivalryConfig(
                    core_dispute="Validity of infinity as a mathematical object",
                    emotional_tenor="hostile",
                    party_a_position="Transfinite numbers are legitimate mathematical entities",
                    party_b_position="Only the natural numbers are real; infinity is a process, not an object",
                    historical_outcome="Cantor's set theory became foundational; Kronecker's intuitionism influential but minority",
                    still_unresolved=True,
                ),
            ),
            (
                ("frege", "russell"),
                RivalryConfig(
                    core_dispute="Self-reference in formal logic",
                    emotional_tenor="complex",
                    party_a_position="My Grundgesetze provides a complete logical foundation for arithmetic",
                    party_b_position="Your system allows paradoxes; I've discovered the Russell paradox",
                    historical_outcome="Russell's paradox invalidated Frege's system; type theory provided new foundation",
                    still_unresolved=False,
                ),
            ),
            (
                ("darwin", "cuvier"),
                RivalryConfig(
                    core_dispute="Mechanisms of species change and extinction",
                    emotional_tenor="respectful_disagreement",
                    party_a_position="Species change through natural selection acting on hereditary variation",
                    party_b_position="Extinction occurs through catastrophe; species are fixed or transform through unknown means",
                    historical_outcome="Darwin's mechanism widely accepted; catastrophism superseded by uniformitarianism",
                    still_unresolved=False,
                ),
            ),
            (
                ("darwin", "lamarck"),
                RivalryConfig(
                    core_dispute="Inheritance of acquired characteristics vs natural selection",
                    emotional_tenor="respectful_disagreement",
                    party_a_position="Traits acquired in life are not inherited; selection preserves favorable variations",
                    party_b_position="Organisms adapt to environment and pass adaptations to offspring",
                    historical_outcome="Weismann's experiments discredited Lamarckism; natural selection became dominant",
                    still_unresolved=False,
                ),
            ),
            (
                ("freud", "jung"),
                RivalryConfig(
                    core_dispute="Nature of the unconscious and libido",
                    emotional_tenor="complex",
                    party_a_position="Sexual drive underlies all unconscious processes",
                    party_b_position="Libido is psychic energy broader than sexuality; the collective unconscious transcends individuals",
                    historical_outcome="Both schools influential; Freud's primacy later questioned; Jung's archetypes widely debated",
                    still_unresolved=True,
                ),
            ),
            (
                ("boltzmann", "mach"),
                RivalryConfig(
                    core_dispute="Reality of atoms and statistical mechanics",
                    emotional_tenor="hostile",
                    party_a_position="Atoms are real entities; entropy has molecular explanation through probability",
                    party_b_position="Atoms are unobservable fictions; thermodynamics must be phenomenological",
                    historical_outcome="Boltzmann vindicated by subsequent atomic experiments; statistical mechanics foundational",
                    still_unresolved=False,
                ),
            ),
            (
                ("fisher", "neyman_pearson"),
                RivalryConfig(
                    core_dispute="Foundations of statistical significance testing",
                    emotional_tenor="respectful_disagreement",
                    party_a_position="Significance testing must consider the alternative hypothesis and Type II error",
                    party_b_position="P-values measure evidence against null hypothesis; alternatives dilute clarity",
                    historical_outcome="Neyman-Pearson framework became standard; Fisher's approach influential in specific contexts",
                    still_unresolved=True,
                ),
            ),
            (
                ("plato", "aristotle"),
                RivalryConfig(
                    core_dispute="Reality of abstract forms and universals",
                    emotional_tenor="respectful_disagreement",
                    party_a_position="Abstract forms exist beyond the physical world as true reality",
                    party_b_position="Universals exist only in particulars; knowledge comes from sensory observation",
                    historical_outcome="Aristotelian empiricism became dominant in modern science; Platonism persists in mathematics",
                    still_unresolved=True,
                ),
            ),
            (
                ("russell", "wittgenstein"),
                RivalryConfig(
                    core_dispute="Limits of formal logic for philosophy",
                    emotional_tenor="complex",
                    party_a_position="Logic can solve philosophical problems through careful analysis",
                    party_b_position="Logic reaches limits; philosophy must dissolve meaningless questions through linguistic analysis",
                    historical_outcome="Both influenced modern philosophy; complementary insights rather than refutation",
                    still_unresolved=True,
                ),
            ),
            (
                ("ptolemy", "aristarchus"),
                RivalryConfig(
                    core_dispute="Geocentric vs heliocentric cosmology",
                    emotional_tenor="historical",
                    party_a_position="Earth is the immobile center of the cosmos; heavens revolve around it",
                    party_b_position="Sun is the center; Earth and planets orbit the Sun",
                    historical_outcome="Aristarchus was vindicated nearly 2000 years later by Copernicus and Galileo",
                    still_unresolved=False,
                ),
            ),
        ]

        for (id_a, id_b), config in rivalries_data:
            self.rivalries[(id_a, id_b)] = config
            self.rivalries[(id_b, id_a)] = config

    def _add_influence_edges(self) -> None:
        """Add documented influence edges between thinkers."""
        edges_data = [
            # Ancient Greek transmission
            InfluenceEdge("socrates", "plato", "MENTOR_OF", "Dialectical method and philosophical inquiry", 0.95, 0, False),
            InfluenceEdge("plato", "aristotle", "MENTOR_OF", "Philosophical framework and systematic thinking", 0.90, 0, False),
            InfluenceEdge("aristotle", "alexander_great", "MENTOR_OF", "Natural philosophy and empirical approach", 0.85, 0, False),
            InfluenceEdge("euclid", "archimedes", "BUILT_ON", "Geometric foundations for mathematical proofs", 0.85, 25, False),
            InfluenceEdge("archimedes", "newton", "INSPIRED_BY", "Methods of infinitesimals and mechanical principles", 0.75, 1900, False),

            # Islamic Golden Age transmission
            InfluenceEdge("aristotle", "al_khwarizmi", "TRANSMITTED_TO", "Systematic logical approach to mathematics", 0.70, 1300, True),
            InfluenceEdge("galen", "al_razi", "TRANSMITTED_TO", "Medical empiricism and clinical observation", 0.80, 700, True),
            InfluenceEdge("al_khwarizmi", "al_ghazali", "PERSONAL_CORRESPONDENCE", "Mathematical and logical frameworks", 0.60, 0, False),
            InfluenceEdge("al_razi", "avicenna", "BUILT_ON", "Medical theory and systematic medical practice", 0.75, 100, False),
            InfluenceEdge("avicenna", "aquinas", "TRANSMITTED_TO", "Medical and philosophical synthesis", 0.65, 200, True),

            # Medieval transmission to Renaissance
            InfluenceEdge("aquinas", "abelard", "BUILT_ON", "Scholastic method and faith-reason synthesis", 0.70, 0, False),
            InfluenceEdge("abelard", "aquinas", "INSPIRED_BY", "Logic as tool for theological analysis", 0.60, 0, False),
            InfluenceEdge("al_khwarizmi", "leonardo_da_vinci", "TRANSMITTED_TO", "Mathematical perspective on nature", 0.55, 700, True),
            InfluenceEdge("copernicus", "kepler", "BUILT_ON", "Heliocentric model as foundation for orbital laws", 0.85, 70, False),
            InfluenceEdge("copernicus", "galileo", "BUILT_ON", "Heliocentric hypothesis validation through observation", 0.80, 70, False),
            InfluenceEdge("kepler", "newton", "BUILT_ON", "Laws of planetary motion as foundation for gravitation", 0.90, 60, False),
            InfluenceEdge("galileo", "newton", "BUILT_ON", "Laws of motion and experimental method", 0.85, 80, False),

            # Enlightenment foundations
            InfluenceEdge("descartes", "newton", "BUILT_ON", "Mechanical philosophy and coordinate geometry", 0.70, 50, False),
            InfluenceEdge("descartes", "leibniz", "BUILT_ON", "Mechanical philosophy and mathematical methods", 0.75, 50, False),
            InfluenceEdge("hooke", "newton", "INSPIRED_BY", "Inverse-square law conjecture", 0.50, 0, False),
            InfluenceEdge("newton", "laplace", "BUILT_ON", "Mathematical physics and celestial mechanics", 0.90, 70, False),
            InfluenceEdge("leibniz", "kant", "BUILT_ON", "Philosophical framework and method", 0.60, 80, False),
            InfluenceEdge("locke", "hume", "BUILT_ON", "Empiricism and theory of knowledge", 0.80, 80, False),
            InfluenceEdge("hume", "kant", "INSPIRED_BY", "Challenge to rationalism awakening him from dogmatic slumber", 0.70, 50, False),

            # 19th Century Foundations
            InfluenceEdge("lavoisier", "dalton", "BUILT_ON", "Chemical elements and atomic weights", 0.85, 60, False),
            InfluenceEdge("dalton", "mendeleev", "BUILT_ON", "Atomic theory toward periodic organization", 0.75, 60, False),
            InfluenceEdge("faraday", "maxwell", "BUILT_ON", "Electromagnetic induction and field theory", 0.90, 40, False),
            InfluenceEdge("maxwell", "einstein", "BUILT_ON", "Electromagnetic theory and light as waves", 0.75, 50, False),
            InfluenceEdge("lyell", "darwin", "BUILT_ON", "Uniformitarianism as context for species change", 0.80, 50, False),
            InfluenceEdge("malthus", "darwin", "INSPIRED_BY", "Population pressure as mechanism for selection", 0.80, 0, False),
            InfluenceEdge("cuvier", "darwin", "OVERTURNED", "Extinction and species change mechanisms", 0.70, 0, False),
            InfluenceEdge("boole", "frege", "BUILT_ON", "Boolean algebra foundation for formal logic", 0.80, 50, False),
            InfluenceEdge("gauss", "riemann", "MENTOR_OF", "Advanced mathematics and non-Euclidean geometry", 0.90, 30, False),
            InfluenceEdge("riemann", "einstein", "BUILT_ON", "Differential geometry for curved spacetime", 0.85, 50, False),
            InfluenceEdge("boltzmann", "planck", "BUILT_ON", "Statistical mechanics toward quantum theory", 0.75, 50, False),
            InfluenceEdge("pasteur", "koch", "BUILT_ON", "Germ theory and microbiology methodology", 0.80, 20, False),
            InfluenceEdge("boole", "shannon", "INSPIRED_BY", "Boolean algebra for digital logic", 0.75, 100, False),

            # Modern mathematics and logic
            InfluenceEdge("frege", "russell", "BUILT_ON", "Formal logic framework", 0.85, 40, False),
            InfluenceEdge("boole", "russell", "BUILT_ON", "Boolean algebra extending into set theory", 0.70, 55, False),
            InfluenceEdge("cantor", "frege", "BUILT_ON", "Set theory as logical foundation", 0.65, 30, False),
            InfluenceEdge("frege", "wittgenstein", "BUILT_ON", "Formal logic and philosophical analysis", 0.70, 40, False),
            InfluenceEdge("russell", "wittgenstein", "MENTOR_OF", "Logic and philosophical method", 0.90, 20, False),
            InfluenceEdge("godel", "turing", "BUILT_ON", "Incompleteness toward computability", 0.75, 10, False),
            InfluenceEdge("turing", "shannon", "PERSONAL_CORRESPONDENCE", "Logical machines and information theory", 0.80, 0, False),
            InfluenceEdge("shannon", "von_neumann", "PERSONAL_CORRESPONDENCE", "Information and computing theory", 0.75, 0, False),

            # Quantum mechanics development
            InfluenceEdge("planck", "einstein", "INSPIRED_BY", "Quantum hypothesis toward photoelectric effect", 0.70, 0, False),
            InfluenceEdge("einstein", "bohr", "PERSONAL_CORRESPONDENCE", "Quantum theory debates and development", 0.85, 0, False),
            InfluenceEdge("bohr", "heisenberg", "MENTOR_OF", "Quantum mechanics and Copenhagen interpretation", 0.95, 20, False),
            InfluenceEdge("heisenberg", "schrodinger", "PERSONAL_CORRESPONDENCE", "Quantum mechanical formalism", 0.80, 0, False),
            InfluenceEdge("dirac", "heisenberg", "PERSONAL_CORRESPONDENCE", "Quantum relativistic mechanics", 0.75, 0, False),
            InfluenceEdge("einstein", "planck", "INSPIRED_BY", "Quantum theory synthesis", 0.60, 0, False),

            # Biology and genetics
            InfluenceEdge("darwin", "fisher", "VINDICATED_POSTHUMOUSLY", "Natural selection quantified through genetics", 0.75, 70, False),
            InfluenceEdge("mendeleev", "watson", "INSPIRED_BY", "Periodic patterns toward molecular structure", 0.50, 100, False),
            InfluenceEdge("crick", "watson", "PERSONAL_CORRESPONDENCE", "DNA structure collaboration", 0.95, 0, False),
            InfluenceEdge("franklin", "watson", "PERSONAL_CORRESPONDENCE", "X-ray crystallography for DNA", 0.85, 0, False),

            # Psychology development
            InfluenceEdge("pavlov", "skinner", "BUILT_ON", "Behavioral conditioning and learning theory", 0.80, 50, False),
            InfluenceEdge("freud", "jung", "MENTOR_OF", "Psychoanalytic theory and practice", 0.90, 20, False),
            InfluenceEdge("freud", "piaget", "INSPIRED_BY", "Developmental theory of mind", 0.60, 40, False),

            # Cross-domain bridges
            InfluenceEdge("aristotle", "newton", "TRANSMITTED_TO", "Systematic methodology and empiricism", 0.50, 2000, False),
            InfluenceEdge("leibniz", "boole", "INSPIRED_BY", "Universal language and symbolic logic", 0.60, 180, False),
            InfluenceEdge("kant", "einstein", "INSPIRED_BY", "Philosophy of space and causality", 0.50, 120, False),
            InfluenceEdge("hegel", "marx", "BUILT_ON", "Dialectical method and historical analysis", 0.85, 40, False),
            InfluenceEdge("lobachevsky", "einstein", "INSPIRED_BY", "Non-Euclidean geometry as physical possibility", 0.70, 80, False),
            InfluenceEdge("bolyai", "riemann", "INSPIRED_BY", "Non-Euclidean geometry development", 0.65, 60, False),
        ]

        for edge in edges_data:
            if edge.source in self.personas and edge.target in self.personas:
                self.graph.add_edge(
                    edge.source,
                    edge.target,
                    edge_type=edge.edge_type,
                    mechanism=edge.mechanism,
                    strength=edge.strength,
                    time_gap_years=edge.time_gap_years,
                    cross_civilizational=edge.cross_civilizational,
                )

    def get_relational_context(self, persona_id: str) -> dict:
        """
        Get complete relational context for a persona.

        Args:
            persona_id: The persona identifier

        Returns:
            Dictionary with mentors, students, rivals, admirers, and influenced thinkers
        """
        if persona_id not in self.personas:
            return {}

        mentors = []
        students = []
        rivals_list = []
        admirers = []
        influenced = []

        # Find incoming edges (mentors, inspiration)
        for source, target, data in self.graph.in_edges(persona_id, data=True):
            edge_type = data.get("edge_type")
            mechanism = data.get("mechanism", "")
            strength = data.get("strength", 0.5)

            edge_info = {
                "from": self.personas[source].name,
                "mechanism": mechanism,
                "strength": strength,
            }

            if edge_type in ["MENTOR_OF", "STUDENT_OF"]:
                mentors.append(edge_info)
            elif edge_type == "INSPIRED_BY":
                admirers.append(edge_info)

        # Find outgoing edges (students, influenced)
        for source, target, data in self.graph.out_edges(persona_id, data=True):
            edge_type = data.get("edge_type")
            mechanism = data.get("mechanism", "")
            strength = data.get("strength", 0.5)

            edge_info = {
                "to": self.personas[target].name,
                "mechanism": mechanism,
                "strength": strength,
            }

            if edge_type in ["MENTOR_OF", "STUDENT_OF"]:
                students.append(edge_info)
            elif edge_type in ["BUILT_ON", "INSPIRED_BY", "TRANSMITTED_TO"]:
                influenced.append(edge_info)

        # Find rivals
        for (id_a, id_b), config in self.rivalries.items():
            if id_a == persona_id:
                rivals_list.append({
                    "rival": self.personas[id_b].name,
                    "dispute": config.core_dispute,
                    "tenor": config.emotional_tenor,
                    "position": config.party_a_position,
                    "outcome": config.historical_outcome,
                    "unresolved": config.still_unresolved,
                })

        return {
            "persona_id": persona_id,
            "name": self.personas[persona_id].name,
            "mentors": mentors,
            "students": students,
            "rivals": rivals_list,
            "admirers": admirers,
            "influenced": influenced,
        }

    def get_rivalry_config(self, id_a: str, id_b: str) -> Optional[RivalryConfig]:
        """
        Get full rivalry configuration between two thinkers.

        Args:
            id_a: First persona ID
            id_b: Second persona ID

        Returns:
            RivalryConfig if rivalry exists, None otherwise
        """
        return self.rivalries.get((id_a, id_b)) or self.rivalries.get((id_b, id_a))

    def find_bridge_nodes(self, domain_a: str, domain_b: str) -> list[str]:
        """
        Find thinkers who span both domains (bridge nodes).

        Args:
            domain_a: First domain
            domain_b: Second domain

        Returns:
            List of persona IDs that work in both domains
        """
        bridges = []
        for persona_id, metadata in self.personas.items():
            if domain_a in metadata.domains and domain_b in metadata.domains:
                bridges.append(persona_id)
        return bridges

    def get_influence_chain(self, from_id: str, to_id: str) -> list[dict]:
        """
        Get shortest influence path between two thinkers.

        Args:
            from_id: Source persona ID
            to_id: Target persona ID

        Returns:
            List of dicts describing the path with edge metadata
        """
        if from_id not in self.personas or to_id not in self.personas:
            return []

        try:
            path = nx.shortest_path(self.graph, from_id, to_id)
        except nx.NetworkXNoPath:
            return []

        chain = []
        for i in range(len(path) - 1):
            source, target = path[i], path[i + 1]
            edge_data = self.graph.edges[source, target]
            chain.append({
                "from": self.personas[source].name,
                "to": self.personas[target].name,
                "edge_type": edge_data.get("edge_type"),
                "mechanism": edge_data.get("mechanism"),
                "strength": edge_data.get("strength"),
            })

        return chain

    def get_era_members(self, era: str) -> list[str]:
        """
        Get all thinkers from a specific era.

        Args:
            era: The era name (e.g., "ancient", "enlightenment")

        Returns:
            List of persona IDs from that era
        """
        return [
            persona_id for persona_id, metadata in self.personas.items()
            if metadata.era == era
        ]

    def get_domain_members(self, domain: str) -> list[str]:
        """
        Get all thinkers primarily in a domain.

        Args:
            domain: The domain name (e.g., "physics", "philosophy")

        Returns:
            List of persona IDs in that domain
        """
        return [
            persona_id for persona_id, metadata in self.personas.items()
            if domain in metadata.domains
        ]

    def get_most_connected(self, top_n: int = 10) -> list[tuple[str, int]]:
        """
        Get most connected thinkers by total degree.

        Args:
            top_n: Number of top thinkers to return

        Returns:
            List of (persona_id, degree) tuples sorted by degree descending
        """
        degrees = [(node, self.graph.degree(node)) for node in self.graph.nodes()]
        degrees.sort(key=lambda x: x[1], reverse=True)
        return degrees[:top_n]

    def get_cross_civilizational_transmissions(self) -> list[dict]:
        """
        Get all cross-civilizational transmission edges.

        Returns:
            List of transmission edges crossing civilizations
        """
        transmissions = []
        for source, target, data in self.graph.edges(data=True):
            if data.get("cross_civilizational"):
                source_civ = self.personas[source].civilization
                target_civ = self.personas[target].civilization
                transmissions.append({
                    "from": self.personas[source].name,
                    "to": self.personas[target].name,
                    "from_civilization": source_civ,
                    "to_civilization": target_civ,
                    "mechanism": data.get("mechanism"),
                    "strength": data.get("strength"),
                })

        return transmissions

    def format_for_agent_context(self, persona_id: str) -> str:
        """
        Format relational context for injection into agent system prompt.

        Args:
            persona_id: The persona identifier

        Returns:
            Formatted string describing the persona's relational context
        """
        context = self.get_relational_context(persona_id)
        if not context:
            return f"No relational context found for {persona_id}"

        lines = []
        lines.append(f"Your relational context:\n")

        if context["mentors"]:
            lines.append("Mentors and Influences:")
            for mentor in context["mentors"]:
                lines.append(f"  • {mentor['from']}: {mentor['mechanism']}")

        if context["students"]:
            lines.append("\nYour Students and Direct Influence:")
            for student in context["students"]:
                lines.append(f"  • {student['to']}: {student['mechanism']}")

        if context["rivals"]:
            lines.append("\nYour Rivals:")
            for rival in context["rivals"]:
                tenor_label = f" ({rival['tenor']})" if rival['tenor'] else ""
                lines.append(f"  • {rival['rival']}{tenor_label}: {rival['dispute']}")

        if context["influenced"]:
            lines.append("\nWork That Built Upon Yours:")
            for influenced in context["influenced"]:
                lines.append(f"  • {influenced['to']}: {influenced['mechanism']}")

        return "\n".join(lines)


# Module-level singleton
_graph_instance: Optional[InfluenceGraph] = None


def get_graph() -> InfluenceGraph:
    """
    Get or create the singleton influence graph instance.

    Returns:
        The InfluenceGraph instance
    """
    global _graph_instance
    if _graph_instance is None:
        _graph_instance = InfluenceGraph()
    return _graph_instance


def demo_graph_usage() -> None:
    """Demonstrate the influence graph in action."""
    if not NETWORKX_AVAILABLE:
        print("NetworkX is not installed. Please install with: pip install networkx")
        return

    graph = get_graph()

    # Test case 1: Get Newton's relational context
    print("Newton's Relational Context:")
    print(graph.format_for_agent_context("newton"))
    print("\n" + "="*80 + "\n")

    # Test case 2: Find bridge nodes between physics and mathematics
    bridges = graph.find_bridge_nodes("physics", "mathematics")
    print(f"Physicists who also worked in mathematics:")
    for bridge_id in bridges[:5]:
        print(f"  • {graph.personas[bridge_id].name}")
    print("\n" + "="*80 + "\n")

    # Test case 3: Get influence chain from Aristotle to Darwin
    chain = graph.get_influence_chain("aristotle", "darwin")
    print("Influence chain from Aristotle to Darwin:")
    if chain:
        for i, edge in enumerate(chain, 1):
            print(f"  {i}. {edge['from']} → {edge['to']}")
            print(f"     Mechanism: {edge['mechanism']}")
    else:
        print("  No direct influence chain found")
    print("\n" + "="*80 + "\n")

    # Test case 4: Most connected thinkers
    most_connected = graph.get_most_connected(5)
    print("Most connected thinkers:")
    for persona_id, degree in most_connected:
        print(f"  • {graph.personas[persona_id].name}: {degree} connections")
    print("\n" + "="*80 + "\n")

    # Test case 5: Get rivalry between Einstein and Bohr
    rivalry = graph.get_rivalry_config("einstein", "bohr")
    if rivalry:
        print("Einstein vs Bohr:")
        print(f"  Dispute: {rivalry.core_dispute}")
        print(f"  Tenor: {rivalry.emotional_tenor}")
        print(f"  Outcome: {rivalry.historical_outcome}")
        print(f"  Still unresolved: {rivalry.still_unresolved}")


if __name__ == "__main__":
    demo_graph_usage()
