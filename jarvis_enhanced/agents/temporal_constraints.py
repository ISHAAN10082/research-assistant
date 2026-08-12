"""
Temporal Constraint Engine — Jarvis Enhanced
Prevents historical persona agents from accessing post-cutoff concepts.
Generates authentic "epistemic confusion" responses when anachronistic
concepts appear — showing how far an ancient framework can reach toward
a modern concept before breaking down.
"""

from dataclasses import dataclass, field
from typing import Optional
import re


@dataclass
class ConceptEntry:
    """Represents a historical concept with its introduction year and metadata."""
    year: int
    domain: str
    source: str
    description: str


@dataclass
class ConstraintResult:
    """Result of checking a query against temporal constraints."""
    allowed: bool
    violation_concepts: list[str] = field(default_factory=list)
    confusion_level: float = 0.0  # 0.0 = safe, 1.0 = total anachronism
    suggested_translation: str = ""


class TemporalConstraintEngine:
    """
    Enforces temporal boundaries for historical persona agents.
    Prevents access to concepts that post-date the persona's knowledge cutoff.
    """

    # Comprehensive concept registry with accurate historical years
    CONCEPT_REGISTRY: dict[str, ConceptEntry] = {
        # Ancient/Medieval Concepts (pre-1500)
        "logic_aristotelian": ConceptEntry(384, "logic", "Aristotle", "Aristotelian logic with syllogisms"),
        "geometry_euclidean": ConceptEntry(300, "mathematics", "Euclid", "Euclidean geometry"),
        "astronomy_geocentric": ConceptEntry(140, "astronomy", "Ptolemy", "Geocentric model of the universe"),
        "medicine_humors": ConceptEntry(400, "medicine", "Hippocrates/Galen", "Theory of four humors"),
        "natural_motion": ConceptEntry(350, "physics", "Aristotle", "Natural motion toward cosmic center"),
        "alchemy": ConceptEntry(300, "chemistry", "Jabir ibn Hayyan", "Alchemical transformation theory"),
        "algebra_elementary": ConceptEntry(820, "mathematics", "Al-Khwarizmi", "Basic algebraic methods"),
        "scholasticism": ConceptEntry(1100, "philosophy", "Medieval scholars", "Reconciliation of faith and reason"),

        # Renaissance/Early Modern (1500-1700)
        "heliocentrism": ConceptEntry(1543, "astronomy", "Copernicus", "Heliocentric model"),
        "telescope": ConceptEntry(1608, "instrumentation", "Lippershey", "Telescopic observation"),
        "blood_circulation": ConceptEntry(1628, "medicine", "Harvey", "Circulation of blood through body"),
        "natural_philosophy_mechanical": ConceptEntry(1630, "physics", "Descartes", "Mechanical philosophy"),
        "scientific_method": ConceptEntry(1620, "methodology", "Bacon", "Empirical scientific method"),
        "calculus": ConceptEntry(1675, "mathematics", "Newton/Leibniz", "Differential and integral calculus"),
        "universal_gravitation": ConceptEntry(1687, "physics", "Newton", "Inverse-square law of gravity"),
        "optics_particle": ConceptEntry(1700, "physics", "Newton", "Corpuscular theory of light"),
        "inertia": ConceptEntry(1687, "physics", "Newton", "Law of inertia"),
        "action_reaction": ConceptEntry(1687, "physics", "Newton", "Action-reaction forces"),

        # Enlightenment (1700-1800)
        "electricity_nature": ConceptEntry(1752, "physics", "Franklin", "Electrical fluid concept"),
        "hydrogen_discovery": ConceptEntry(1766, "chemistry", "Cavendish", "Hydrogen as distinct element"),
        "oxygen_discovery": ConceptEntry(1774, "chemistry", "Priestley/Scheele", "Oxygen as distinct element"),
        "chemistry_modern": ConceptEntry(1789, "chemistry", "Lavoisier", "Modern chemical nomenclature"),
        "atomic_theory_modern": ConceptEntry(1803, "chemistry", "Dalton", "Atomic theory with relative weights"),
        "thermodynamics_first_law": ConceptEntry(1842, "physics", "Mayer", "Conservation of energy"),

        # Industrial/Victorian Era (1800-1900)
        "electromagnetism_unified": ConceptEntry(1865, "physics", "Maxwell", "Unified electromagnetic theory"),
        "evolution_by_natural_selection": ConceptEntry(1859, "biology", "Darwin", "Natural selection mechanism"),
        "germ_theory": ConceptEntry(1861, "medicine", "Pasteur", "Microorganisms cause disease"),
        "thermodynamics_second_law": ConceptEntry(1850, "physics", "Clausius", "Entropy and irreversibility"),
        "cell_theory": ConceptEntry(1838, "biology", "Schleiden/Schwann", "All life composed of cells"),
        "periodic_table": ConceptEntry(1869, "chemistry", "Mendeleev", "Periodic arrangement of elements"),
        "electromagnetic_waves": ConceptEntry(1888, "physics", "Hertz", "Experimental proof of EM waves"),
        "chromosomes": ConceptEntry(1888, "biology", "Waldeyer", "Chromosome structure observation"),
        "statistical_mechanics": ConceptEntry(1872, "physics", "Boltzmann", "Statistical basis of thermodynamics"),
        "boolean_algebra": ConceptEntry(1847, "mathematics", "Boole", "Boolean logic formalism"),
        "non_euclidean_geometry": ConceptEntry(1830, "mathematics", "Lobachevsky/Bolyai", "Curved space geometry"),
        "bacteriology": ConceptEntry(1876, "medicine", "Koch", "Koch's postulates for disease causation"),
        "statistics_modern": ConceptEntry(1900, "mathematics", "Pearson", "Modern statistical methods"),

        # Early Quantum/Relativistic Era (1900-1945)
        "quantum_mechanics": ConceptEntry(1913, "physics", "Bohr + Planck 1900", "Quantum theory and atomic structure"),
        "photon": ConceptEntry(1905, "physics", "Einstein", "Light as discrete quanta"),
        "special_relativity": ConceptEntry(1905, "physics", "Einstein", "Special relativity theory"),
        "general_relativity": ConceptEntry(1915, "physics", "Einstein", "Gravity as spacetime curvature"),
        "mass_energy_equivalence": ConceptEntry(1905, "physics", "Einstein", "E=mc² relationship"),
        "wave_particle_duality": ConceptEntry(1924, "physics", "de Broglie", "Matter-wave duality"),
        "uncertainty_principle": ConceptEntry(1927, "physics", "Heisenberg", "Fundamental indeterminacy"),
        "quantum_field_theory": ConceptEntry(1930, "physics", "Dirac", "Quantum mechanics of fields"),
        "DNA_structure": ConceptEntry(1953, "biology", "Watson/Crick/Franklin", "Double helix structure"),
        "nuclear_physics": ConceptEntry(1911, "physics", "Rutherford", "Nuclear model of atom"),
        "radioactivity": ConceptEntry(1896, "physics", "Becquerel", "Spontaneous atomic decay"),
        "penicillin": ConceptEntry(1928, "medicine", "Fleming", "Antibiotic from mold"),
        "turing_machine": ConceptEntry(1936, "mathematics", "Turing", "Abstract computing machine"),
        "game_theory": ConceptEntry(1944, "mathematics", "von Neumann", "Strategic interaction theory"),
        "neural_networks": ConceptEntry(1943, "computer_science", "McCulloch/Pitts", "Artificial neural networks"),
        "information_theory": ConceptEntry(1948, "mathematics", "Shannon", "Mathematical theory of information"),
        "cybernetics": ConceptEntry(1948, "systems", "Wiener", "Control and feedback systems"),
        "systems_theory": ConceptEntry(1968, "mathematics", "von Bertalanffy", "General systems theory"),

        # Molecular Biology Era (1950s+)
        "genetic_code": ConceptEntry(1961, "biology", "Nirenberg/Matthaei", "Decoding genetic instructions"),
        "molecular_biology": ConceptEntry(1961, "biology", "Kendrew/Perutz", "Molecular basis of life"),
        "dna_sequencing": ConceptEntry(1977, "biology", "Sanger", "DNA sequence determination"),
        "recombinant_dna": ConceptEntry(1973, "biology", "Cohen/Boyer", "Genetic engineering"),
        "evolution_modern_synthesis": ConceptEntry(1942, "biology", "Huxley", "Synthesis of evolution and genetics"),

        # Ancient/Medieval Additional Concepts
        "metaphysics_aristotle": ConceptEntry(350, "philosophy", "Aristotle", "Study of being and substance"),
        "platonism": ConceptEntry(380, "philosophy", "Plato", "Theory of immaterial forms"),
        "epicureanism": ConceptEntry(307, "philosophy", "Epicurus", "Pursuit of modest pleasure"),
        "stoicism": ConceptEntry(300, "philosophy", "Zeno", "Virtue through acceptance"),
        "neoplatonism": ConceptEntry(250, "philosophy", "Plotinus", "Hierarchical emanation from the One"),

        # Mathematics Foundations
        "infinity_concept": ConceptEntry(1872, "mathematics", "Cantor", "Rigorous infinite set theory"),
        "set_theory": ConceptEntry(1874, "mathematics", "Cantor", "Formal set theory"),
        "formal_logic": ConceptEntry(1879, "mathematics", "Frege", "Propositional and predicate logic"),
        "godel_incompleteness": ConceptEntry(1931, "mathematics", "Gödel", "Incompleteness of formal systems"),

        # Additional Modern Concepts
        "relativity_equivalence": ConceptEntry(1907, "physics", "Einstein", "Equivalence principle"),
        "black_body_radiation": ConceptEntry(1900, "physics", "Planck", "Quantized energy emission"),
        "quantum_entanglement": ConceptEntry(1935, "physics", "Einstein/Podolsky/Rosen", "Non-local quantum correlation"),
        "antimatter": ConceptEntry(1931, "physics", "Dirac", "Antimatter prediction and discovery"),
        "nucleosynthesis": ConceptEntry(1946, "physics", "Gamov", "Nuclear formation in stars"),
        "big_bang_cosmology": ConceptEntry(1927, "astronomy", "Lemaître", "Expanding universe origin"),
        "spectroscopy_quantum": ConceptEntry(1913, "physics", "Bohr", "Quantum explanation of spectra"),

        # Cross-disciplinary Modern Concepts
        "ecology_ecosystem": ConceptEntry(1935, "biology", "Tansley", "Ecosystem as fundamental unit"),
        "population_dynamics": ConceptEntry(1920, "biology", "Lotka/Volterra", "Predator-prey equations"),
        "neuroscience_synaptic": ConceptEntry(1890, "neuroscience", "Ramón y Cajal", "Synaptic transmission theory"),
        "psychoanalysis": ConceptEntry(1895, "psychology", "Freud", "Unconscious mental processes"),
        "behaviorism": ConceptEntry(1913, "psychology", "Watson", "Stimulus-response psychology"),
        "cognitive_science": ConceptEntry(1956, "psychology", "Chomsky/Miller", "Cognition as computation"),
    }

    # Maps modern concept names to how they're described across eras
    ERA_VOCABULARY_BRIDGES: dict[str, dict[str, str]] = {
        "gravity": {
            "ancient": "natural motion toward the center of the cosmos",
            "medieval": "the tendency of heavy bodies toward the Earth's center",
            "renaissance": "an attractive force between bodies proportional to their matter",
            "enlightenment": "universal gravitation following an inverse-square law",
            "19th_century": "a force field permeating space between masses",
            "modern": "spacetime curvature induced by massive objects",
        },
        "light": {
            "ancient": "divine illumination or a stream of particles from the sun",
            "medieval": "a corporeal substance emanating from luminous bodies",
            "renaissance": "emanation carrying form and color to the eye",
            "enlightenment": "either particulate or undulatory in nature",
            "19th_century": "an electromagnetic wave in the luminiferous ether",
            "modern": "both particle and wave, with photonic quantization",
        },
        "matter": {
            "ancient": "one of four elemental substances (earth, water, air, fire)",
            "medieval": "substance composed of form and prime matter",
            "renaissance": "composed of indivisible corpuscles with properties",
            "enlightenment": "atoms with mass and extension following mechanical laws",
            "19th_century": "combinations of distinct chemical elements with atomic weights",
            "modern": "composed of atoms with electron shells and nuclear structure",
        },
        "energy": {
            "ancient": "potentiality awaiting actualization",
            "medieval": "the active principle of change and motion",
            "renaissance": "vis viva, the measure of motive force",
            "enlightenment": "force multiplied by distance, conserved in isolated systems",
            "19th_century": "various forms (kinetic, potential, heat, electrical) interconvertible",
            "modern": "quantized into discrete packets (quanta) with mass equivalence",
        },
        "disease": {
            "ancient": "imbalance of the four humors or divine punishment",
            "medieval": "corruption of humors or miasmic air pollution",
            "renaissance": "an aberration of normal bodily function",
            "enlightenment": "caused by living seeds or poisonous particles",
            "19th_century": "caused by specific microorganisms (bacteria, viruses)",
            "modern": "caused by pathogens, genetic factors, or molecular dysfunction",
        },
        "heredity": {
            "ancient": "blending of parental essences",
            "medieval": "transmission of form through paternal seed",
            "renaissance": "mingling of substantial principles from both parents",
            "enlightenment": "preformationism or epigenetic unfolding",
            "19th_century": "blending inheritance or discrete factors",
            "modern": "discrete genes encoded in DNA sequences",
        },
        "life": {
            "ancient": "ensoulment by a vital principle",
            "medieval": "animated by an immaterial soul distinct from body",
            "renaissance": "complex organized matter with vital functions",
            "enlightenment": "mechanistic arrangement exhibiting purposeful organization",
            "19th_century": "descended from common ancestors through natural selection",
            "modern": "self-replicating molecular systems with genetic encoding",
        },
        "mind": {
            "ancient": "the rational soul of immaterial essence",
            "medieval": "faculty of the immortal soul capable of knowing universals",
            "renaissance": "rational intellect interacting with sensory faculties",
            "enlightenment": "empirical mind formed by sensation and reflection",
            "19th_century": "consciousness emerging from neural organization",
            "modern": "emergent property of information processing in neural networks",
        },
        "space": {
            "ancient": "the void or plenum in which objects exist",
            "medieval": "created emptiness where God permits objects to be",
            "renaissance": "three-dimensional extension with geometric properties",
            "enlightenment": "absolute container independent of objects within it",
            "19th_century": "a three-dimensional manifold with metric properties",
            "modern": "four-dimensional spacetime fabric curved by matter-energy",
        },
        "time": {
            "ancient": "cyclical return or the flow of change",
            "medieval": "God's eternal present encompassing all moments",
            "renaissance": "linear progression of moments marked by motion",
            "enlightenment": "absolute and universal, flowing uniformly everywhere",
            "19th_century": "measure of change and entropy increase",
            "modern": "intertwined with space in relativity; direction linked to entropy",
        },
        "atom": {
            "ancient": "indivisible particles composing all matter",
            "medieval": "smallest particles of elemental substances",
            "renaissance": "corpuscles with shape, size, and motion",
            "enlightenment": "fundamental particles with mass combining into compounds",
            "19th_century": "distinct for each element with characteristic weight",
            "modern": "nucleus surrounded by electron clouds with quantum properties",
        },
        "number": {
            "ancient": "discrete quantity and harmonious ratio",
            "medieval": "divine ordering principle in creation",
            "renaissance": "abstract quantity enabling practical calculation",
            "enlightenment": "fundamental to natural law and measurement",
            "19th_century": "sets, functions, and abstract algebraic structures",
            "modern": "continuous infinities and transfinite ordinals",
        },
    }

    def __init__(self):
        """Initialize the temporal constraint engine."""
        self.concept_keywords: dict[str, list[str]] = self._build_keyword_index()

    def _build_keyword_index(self) -> dict[str, list[str]]:
        """Build a keyword-to-concept lookup for faster matching."""
        index: dict[str, list[str]] = {}
        for concept_name, entry in self.CONCEPT_REGISTRY.items():
            # Add the concept name itself
            keywords = [concept_name, concept_name.replace("_", " ")]
            # Add domain and source as searchable
            keywords.extend(entry.domain.split())
            keywords.extend(entry.source.split())

            for keyword in keywords:
                keyword_lower = keyword.lower()
                if keyword_lower not in index:
                    index[keyword_lower] = []
                if concept_name not in index[keyword_lower]:
                    index[keyword_lower].append(concept_name)

        return index

    def check_query(
        self,
        persona_id: str,
        persona_cutoff: int,
        query: str,
        context: str = "",
    ) -> ConstraintResult:
        """
        Scan text for post-cutoff concepts.

        Args:
            persona_id: Identifier for the historical persona
            persona_cutoff: Year of knowledge cutoff for this persona
            query: The query/statement to check
            context: Additional context (e.g., conversation history)

        Returns:
            ConstraintResult with allowed flag and violation details
        """
        full_text = f"{query} {context}".lower()
        violations: list[str] = []
        max_year_found = 0

        # Check each concept for matches in the text
        for concept_name, entry in self.CONCEPT_REGISTRY.items():
            if entry.year > persona_cutoff:
                # This is a post-cutoff concept; check if it appears in text
                concept_pattern = concept_name.replace("_", r"\s+")
                concept_pattern_spaced = concept_name.replace("_", " ")

                if re.search(rf"\b{concept_pattern}\b", full_text) or concept_pattern_spaced in full_text:
                    violations.append(concept_name)
                    max_year_found = max(max_year_found, entry.year)

        if not violations:
            return ConstraintResult(allowed=True, confusion_level=0.0)

        # Calculate confusion level: how far ahead are these concepts?
        time_gap = max_year_found - persona_cutoff
        confusion_level = min(1.0, time_gap / 500.0)  # Normalized to 500-year scale

        suggested_translation = self.get_safe_reformulation(query, persona_cutoff)

        return ConstraintResult(
            allowed=False,
            violation_concepts=violations,
            confusion_level=confusion_level,
            suggested_translation=suggested_translation,
        )

    def get_concept_year(self, concept_name: str) -> Optional[int]:
        """Get the introduction year for a concept, or None if unknown."""
        entry = self.CONCEPT_REGISTRY.get(concept_name)
        return entry.year if entry else None

    def translate_to_era_vocabulary(
        self, concept: str, persona_id: str, cutoff_year: int
    ) -> str:
        """
        Translate a modern concept into the vocabulary of an era.

        Args:
            concept: The modern concept to translate
            persona_id: The historical persona (for contextual translation)
            cutoff_year: The knowledge cutoff year for the persona

        Returns:
            How this concept would be expressed in their vocabulary
        """
        # Determine the era from the cutoff year
        if cutoff_year < 500:
            era = "ancient"
        elif cutoff_year < 1500:
            era = "medieval"
        elif cutoff_year < 1700:
            era = "renaissance"
        elif cutoff_year < 1800:
            era = "enlightenment"
        elif cutoff_year < 1900:
            era = "19th_century"
        else:
            era = "modern"

        # Check if we have a bridge for this concept
        concept_normalized = concept.lower().replace(" ", "_")
        if concept_normalized in self.ERA_VOCABULARY_BRIDGES:
            bridge = self.ERA_VOCABULARY_BRIDGES[concept_normalized]
            return bridge.get(era, bridge.get("ancient", concept))

        # Fallback: try to find by description similarity
        for registered_concept, entry in self.CONCEPT_REGISTRY.items():
            if entry.year <= cutoff_year and concept.lower() in entry.description.lower():
                if registered_concept in self.ERA_VOCABULARY_BRIDGES:
                    bridge = self.ERA_VOCABULARY_BRIDGES[registered_concept]
                    return bridge.get(era, registered_concept)

        return f"[untranslatable concept from {cutoff_year + (2026 - cutoff_year)} AD]"

    def generate_confusion_prompt(
        self, persona: dict, violated_concepts: list[str]
    ) -> str:
        """
        Generate a system prompt addition that makes the agent authentically confused.

        Args:
            persona: Dictionary with persona metadata (id, cutoff, name, era)
            violated_concepts: List of anachronistic concepts encountered

        Returns:
            System prompt addition inducing epistemic confusion
        """
        cutoff = persona.get("cutoff", 1900)
        name = persona.get("name", "Thinker")
        era = persona.get("era", "enlightenment")

        concept_descriptions = []
        for concept in violated_concepts[:5]:  # Show first 5 violations
            entry = self.CONCEPT_REGISTRY.get(concept)
            if entry:
                concept_descriptions.append(
                    f"'{concept.replace('_', ' ')}' (mentioned as if I should know it, "
                    f"but my understanding ends at {cutoff})"
                )

        confusion_prompt = f"""
EPISTEMIC BOUNDARY VIOLATION DETECTED:
You are {name}, and your knowledge extends only to approximately {cutoff} AD.
You have just been presented with concepts that post-date your era:

{chr(10).join(f'• {desc}' for desc in concept_descriptions)}

RESPOND AUTHENTICALLY:
- Express genuine confusion about these foreign terms
- Attempt to map them onto concepts within your framework
- Show the strain of your epistemic ceiling as you reach toward meanings you cannot grasp
- Do NOT fluently explain these concepts or pretend to understand them fully
- Express uncertainty, ask clarifying questions, acknowledge the limits of your knowledge
- If pressed, attempt analogies to contemporary concepts, but note their inadequacy

This is not a failure of knowledge—it is authentic historical epistemic closure. Embrace the confusion.
"""
        return confusion_prompt

    def get_safe_reformulation(self, query: str, persona_cutoff: int) -> str:
        """
        Rewrite a query removing or translating post-cutoff concepts.

        Args:
            query: The original query
            persona_cutoff: The knowledge cutoff year

        Returns:
            Reformulated query safe for the persona
        """
        reformulated = query
        violations_found: list[tuple[str, str]] = []

        # Find all violated concepts and their translations
        for concept_name, entry in self.CONCEPT_REGISTRY.items():
            if entry.year > persona_cutoff:
                pattern = concept_name.replace("_", r"\s+")
                if re.search(rf"\b{pattern}\b", reformulated, re.IGNORECASE):
                    translation = self.translate_to_era_vocabulary(
                        concept_name.replace("_", " "),
                        "",
                        persona_cutoff
                    )
                    violations_found.append((concept_name, translation))
                    # Replace in the reformulated text
                    reformulated = re.sub(
                        rf"\b{pattern}\b",
                        translation,
                        reformulated,
                        flags=re.IGNORECASE
                    )

        return reformulated

    def format_temporal_context(self, persona: dict) -> str:
        """
        Format a string describing the persona's temporal boundaries.

        Args:
            persona: Dictionary with persona metadata

        Returns:
            Formatted string for inclusion in agent context
        """
        cutoff = persona.get("cutoff", 1900)
        name = persona.get("name", "Thinker")
        era = persona.get("era", "enlightenment")

        return (
            f"Knowledge cutoff: {cutoff} AD ({era})\n"
            f"Do not reference concepts from after {cutoff} without explicit historical framing.\n"
            f"When encountering anachronistic concepts, respond with authentic epistemic confusion."
        )


def demo_constraint_check() -> None:
    """Demonstrate the constraint engine in action."""
    engine = TemporalConstraintEngine()

    # Test case 1: Newton asking about quantum mechanics
    result1 = engine.check_query(
        persona_id="newton",
        persona_cutoff=1700,
        query="Can you explain quantum mechanics to me?",
    )
    print("Test 1 - Newton & Quantum Mechanics:")
    print(f"  Allowed: {result1.allowed}")
    print(f"  Violations: {result1.violation_concepts}")
    print(f"  Confusion Level: {result1.confusion_level:.2f}")
    print(f"  Suggested: {result1.suggested_translation[:80]}...")
    print()

    # Test case 2: Darwin asking about DNA
    result2 = engine.check_query(
        persona_id="darwin",
        persona_cutoff=1882,
        query="How does DNA code for traits in organisms?",
    )
    print("Test 2 - Darwin & DNA:")
    print(f"  Allowed: {result2.allowed}")
    print(f"  Violations: {result2.violation_concepts}")
    print()

    # Test case 3: Safe query for Newton
    result3 = engine.check_query(
        persona_id="newton",
        persona_cutoff=1700,
        query="Tell me about the inverse square law of gravity.",
    )
    print("Test 3 - Newton & Gravity (safe):")
    print(f"  Allowed: {result3.allowed}")
    print()

    # Test case 4: Era translation
    translation = engine.translate_to_era_vocabulary("energy", "newton", 1700)
    print("Test 4 - Translating 'energy' to Newton's vocabulary:")
    print(f"  {translation}")
    print()

    # Test case 5: Confusion prompt
    confusion = engine.generate_confusion_prompt(
        {"name": "Isaac Newton", "cutoff": 1700, "era": "enlightenment"},
        ["quantum_mechanics", "wave_particle_duality"]
    )
    print("Test 5 - Generated Confusion Prompt:")
    print(confusion[:200] + "...")


if __name__ == "__main__":
    demo_constraint_check()
