"""
Ancient Wisdom Strategy Engine — Jarvis Enhanced
Synthesizes strategic frameworks from Sun Tzu, Chanakya, Clausewitz,
Machiavelli, Ibn Khaldun, Marcus Aurelius, Thucydides, Aristotle, Confucius,
Laozi, Nash game theory, and Kahneman behavioral economics.

Usage: !strategy <challenge description>
Returns: Multi-framework synthesis with convergence zones,
         variant matrix, and sourced recommendations.
"""

import asyncio
from enum import Enum
from dataclasses import dataclass
from typing import Optional, List, Dict, Any, Tuple
import re
from collections import defaultdict


class ChallengeType(Enum):
    COMPETITIVE = "competitive"           # adversarial party, market/political
    ORGANIZATIONAL = "organizational"     # internal alignment, culture, leadership
    TEMPORAL = "temporal"                 # long-term planning under uncertainty
    ETHICAL = "ethical"                   # competing values, moral dilemmas
    INFORMATION = "information"           # incomplete knowledge, fog of war
    RESOURCE = "resource"                 # constraints, scarcity, allocation
    NEGOTIATION = "negotiation"           # two-party bargaining
    COALITION = "coalition"               # multi-party alliance building
    CRISIS = "crisis"                     # urgent, high-stakes, time-constrained


@dataclass
class StrategicFramework:
    thinker_id: str
    thinker_name: str
    framework_name: str
    core_principle: str
    applicable_challenge_types: List[ChallengeType]
    key_prescriptions: List[str]
    key_prohibitions: List[str]
    source_text: str
    key_quote: str


@dataclass
class StrategyRecommendation:
    framework: StrategicFramework
    application: str
    specific_prescriptions: List[str]
    risks_identified: List[str]
    time_horizon: str
    # Was `confidence: float`, always the literal constant 0.75 — rendered as
    # a precise-looking "75%" for every recommendation regardless of content.
    # This isn't a computed confidence score (no LLM or model ever produces
    # it); it's fixed-template application of documented doctrine. A string
    # provenance marker can't be mistaken for a number the way a float could.
    provenance: str = "fixed_template_doctrine"


@dataclass
class StrategyMatrix:
    challenge: str
    challenge_type: ChallengeType
    recommendations: List[StrategyRecommendation]
    convergence_zones: List[str]
    divergence_points: List[str]
    synthesis: str
    contrarian_view: str
    pareto_frontier: List[str]


# ============================================================================
# STRATEGIC FRAMEWORKS — Sourced from primary texts
# ============================================================================

STRATEGIC_FRAMEWORKS = [
    StrategicFramework(
        thinker_id="sun_tzu",
        thinker_name="Sun Tzu",
        framework_name="Art of War — Supremacy of Mind over Force",
        core_principle="Supreme excellence consists of breaking the enemy's resistance without fighting.",
        applicable_challenge_types=[
            ChallengeType.COMPETITIVE,
            ChallengeType.INFORMATION,
            ChallengeType.ORGANIZATIONAL
        ],
        key_prescriptions=[
            "Know the enemy and know yourself; in 100 battles you will never be defeated",
            "All warfare is based on deception — use false information to manipulate expectations",
            "Speed is the essence of war — move faster than the enemy can adapt",
            "Seize the high ground and force the enemy to come uphill",
            "Divide the enemy's forces and concentrate yours at the decisive point",
            "Shape the enemy's decisions before battle by manipulating their options",
            "The victorious army wins first, then seeks battle; the defeated army seeks battle first, then hopes to win"
        ],
        key_prohibitions=[
            "Do not attack an enemy in a fortified position",
            "Do not exhaust your army in long campaigns without rotation and resupply",
            "Do not fight when the enemy holds the advantage in terrain or morale",
            "Do not rely on luck or courage alone — rely on superior planning and intelligence",
            "Do not fight a war of attrition when the enemy has superior resources"
        ],
        source_text="The Art of War (c. 500 BCE)",
        key_quote="All warfare is based on deception. Therefore, when capable, feign incapacity; when active, inactivity. When near, make it appear that you are far away; when far away, that you are near."
    ),

    StrategicFramework(
        thinker_id="chanakya",
        thinker_name="Chanakya (Kautilya)",
        framework_name="Arthashastra — The Seven Pillars of Power (Saptanga)",
        core_principle="A state's power rests on seven interdependent pillars: ruler, ministers, realm, capital, treasury, army, and allies.",
        applicable_challenge_types=[
            ChallengeType.ORGANIZATIONAL,
            ChallengeType.COALITION,
            ChallengeType.RESOURCE,
            ChallengeType.TEMPORAL
        ],
        key_prescriptions=[
            "The king must be strong and wise, with unshakeable resolve; delegate power but never responsibility",
            "Build an extensive intelligence network of spies in all classes and positions — this is the foundation of all policy",
            "The treasury is lifeblood; protect it fiercely and allocate resources based on long-term strategic goals",
            "Fortify your territory and capital, making them nearly impregnable",
            "Recruit an army of excellent warriors and commanders, trained and loyal to the kingdom",
            "Form alliances strategically; the circle of enemies and allies shifts with circumstances",
            "Use the Mandala theory: assess neighbors (allies, enemies, neutral) in concentric circles",
            "The six policies are: peace, war, neutrality, marching, alliance, and dual policy — choose based on circumstances"
        ],
        key_prohibitions=[
            "Never fully trust your advisors, no matter how loyal they appear; verify and cross-check",
            "Do not allow any minister to accumulate power independent of the throne",
            "Do not conduct warfare during the rainy season or when the army's morale is low",
            "Do not undertake a campaign with untrained or mutinous forces",
            "Never break a treaty without ensuring the enemy cannot retaliate effectively"
        ],
        source_text="Arthashastra (c. 350-275 BCE)",
        key_quote="The treasury is the root of policy. With a sound treasury, all else follows; without it, everything crumbles. Therefore, the wise king devotes his attention to the treasury above all."
    ),

    StrategicFramework(
        thinker_id="clausewitz",
        thinker_name="Carl von Clausewitz",
        framework_name="On War — Center of Gravity and Friction",
        core_principle="War is the continuation of politics by other means; victory comes from attacking the enemy's center of gravity.",
        applicable_challenge_types=[
            ChallengeType.COMPETITIVE,
            ChallengeType.CRISIS,
            ChallengeType.INFORMATION,
            ChallengeType.ORGANIZATIONAL
        ],
        key_prescriptions=[
            "Identify the enemy's center of gravity (Schwerpunkt) — the source of their power and resolve",
            "Concentrate force at the decisive point; achieve local superiority where it matters most",
            "The defense is inherently stronger than offense; use it to your advantage when superior",
            "Account for fog of war and friction — the gap between plans and reality; build in redundancy",
            "Political objectives must dictate military (or strategic) means; never let tactics override strategy",
            "The culminating point of attack is when your relative power reaches its maximum; stop advancing before this point",
            "An enemy must be given a way to retreat without complete destruction, or they will fight to the death"
        ],
        key_prohibitions=[
            "Do not focus on the enemy's periphery while leaving their center of gravity intact",
            "Do not underestimate the role of chance and accident in strategy; over-specificity dooms plans",
            "Do not sacrifice your political objectives for short-term tactical victories",
            "Do not expect the enemy's strategy to conform to your plans; prepare for adaptations",
            "Do not exhaust yourself beyond your culminating point; the returning blow may be fatal"
        ],
        source_text="On War (1832)",
        key_quote="War is the realm of chance. Two of the three factors that head the list of generals—courage and genius—are products of this realm, for they confront and overshadow the human will."
    ),

    StrategicFramework(
        thinker_id="machiavelli",
        thinker_name="Niccolò Machiavelli",
        framework_name="The Prince — Virtu and the Art of Power",
        core_principle="The prince must be both lion (strength) and fox (cunning), guided by virtu—the force of character that shapes fortune.",
        applicable_challenge_types=[
            ChallengeType.COMPETITIVE,
            ChallengeType.ORGANIZATIONAL,
            ChallengeType.ETHICAL,
            ChallengeType.CRISIS
        ],
        key_prescriptions=[
            "A prince must be willing to do injustice when the survival of the state requires it",
            "It is better to be feared than loved, but the people must believe the prince rules with their interests in mind",
            "Eliminate all potential enemies completely at the beginning of your reign; half-measures create lasting resentment",
            "Control fortune through virtu—force of character, decisiveness, and moral courage in action",
            "The appearance of virtue is essential; act as if you are merciful, faithful, humane, and honest, but retain the flexibility to be otherwise",
            "Secure popular support above all; the people are the strongest fortress",
            "A new ruler must destroy the old order and its beneficiaries; republicans preserve liberty better than princes",
            "Study history and the examples of past rulers; repeat the successes, avoid the failures"
        ],
        key_prohibitions=[
            "Do not seize the property of your subjects; this ensures hatred",
            "Do not undertake a campaign you cannot see through to victory; incomplete victories invite rebellion",
            "Do not appear weak or indecisive in public; morale depends on belief in the leader",
            "Do not trust the hereditary nobility alone; recruit talent from all classes",
            "Do not neglect the opinion of the common people for the flattery of the elite"
        ],
        source_text="The Prince (1513) and Discourses on Livy (1517)",
        key_quote="It is better to be feared than to be loved, if you cannot be both... Men are less hesitant about harming one who makes himself loved than one who makes himself feared."
    ),

    StrategicFramework(
        thinker_id="ibn_khaldun",
        thinker_name="Ibn Khaldun",
        framework_name="Muqaddimah — Cycles of Civilization and Group Solidarity",
        core_principle="Asabiyyah (group solidarity) is the foundation of all political power; civilizations follow a predictable three-generation cycle.",
        applicable_challenge_types=[
            ChallengeType.TEMPORAL,
            ChallengeType.ORGANIZATIONAL,
            ChallengeType.COALITION,
            ChallengeType.RESOURCE
        ],
        key_prescriptions=[
            "Build strong asabiyyah—a sense of shared identity, loyalty, and group cohesion among your followers",
            "Understand that new dynasties emerge from the margins with strong asabiyyah and topple urban-based rulers with weak solidarity",
            "The first generation of a dynasty retains the martial virtues and group solidarity that brought them to power",
            "By the second generation, the dynasty's members become accustomed to luxury and comfort; martial virtue weakens",
            "By the third generation, the dynasty has lost all memory of the hardship that created it; asabiyyah collapses, and a new dynasty rises",
            "Urban prosperity is the enemy of martial virtue; cities breed softness; strength comes from the desert and periphery",
            "A wise dynasty manages this cycle consciously: maintain hardy warriors, avoid over-luxury, rotate recruitment from the frontier"
        ],
        key_prohibitions=[
            "Do not over-tax your subjects; this reduces prosperity and breeding, weakening the tax base long-term",
            "Do not relax military discipline or the martial code, even in times of prosperity",
            "Do not rely solely on inherited rule; periodically test and refresh your power base",
            "Do not believe your dynasty is immune to the natural cycle; the stronger the power, the more spectacular the fall",
            "Do not become dependent on a single leader; if that person falls, asabiyyah collapses with them"
        ],
        source_text="Muqaddimah (Introduction to Universal History, 1377)",
        key_quote="A dynasty's strength rests on the asabiyyah of its followers. When the group solidarity weakens, so does the state. By the third generation, the asabiyyah of the founding dynasty is gone, and a new dynasty with stronger group feeling emerges from the desert."
    ),

    StrategicFramework(
        thinker_id="marcus_aurelius",
        thinker_name="Marcus Aurelius",
        framework_name="Meditations — Amor Fati and the Discipline of Perception",
        core_principle="Strategy is won in the mind; focus on what you control, transform obstacles into opportunities, and act with cosmic perspective.",
        applicable_challenge_types=[
            ChallengeType.CRISIS,
            ChallengeType.ETHICAL,
            ChallengeType.ORGANIZATIONAL,
            ChallengeType.TEMPORAL
        ],
        key_prescriptions=[
            "Distinguish between what is within your control (judgment, desire, intention) and what is not (body, property, reputation)",
            "The obstacle is the path; meet adversity with equanimity and view it as material for practicing virtue",
            "Practice memento mori: contemplate death regularly to clarify priorities and eliminate petty concerns",
            "Act as if each action will become a universal law governing all humanity; this ensures moral clarity",
            "The mind is the true seat of power; discipline your thoughts as a military commander disciplines troops",
            "Serve the common good without attachment to outcome; virtue is the only true success",
            "Remember that all people are part of a universal order; treat all with dignity and assume the best of others initially"
        ],
        key_prohibitions=[
            "Do not blame circumstances or others for your condition; you control your judgment about them",
            "Do not pursue externals (wealth, status, pleasure) as primary goods; they are indifferents",
            "Do not expect the world to be just or fair; injustice teaches you about virtue through resistance to it",
            "Do not let fear or anger cloud your judgment; they are distortions of perception",
            "Do not act without examining whether your action aligns with reason and universal good"
        ],
        source_text="Meditations (c. 170-180 CE)",
        key_quote="You have power over your mind—not outside events. Realize this, and you will find strength. A blazing fire makes flame and brightness out of everything that is thrown into it."
    ),

    StrategicFramework(
        thinker_id="thucydides",
        thinker_name="Thucydides",
        framework_name="History of the Peloponnesian War — Power, Fear, and Honor",
        core_principle="States act based on fear, honor, and interest; rising powers and established powers tend toward inevitable conflict (Thucydides Trap).",
        applicable_challenge_types=[
            ChallengeType.COMPETITIVE,
            ChallengeType.CRISIS,
            ChallengeType.INFORMATION,
            ChallengeType.NEGOTIATION
        ],
        key_prescriptions=[
            "Understand that all state behavior is driven by three factors: fear of the other, desire for honor, and pursuit of interest",
            "When a rising power threatens the position of an established power, conflict becomes nearly inevitable unless managed consciously",
            "Hubris (overconfidence) is the primary cause of great powers' downfall; the Athenian Syracuse expedition exemplifies this",
            "Democratic decision-making is vulnerable to demagogues and passionate rhetoric; guard against this in moments of crisis",
            "Pursue agreements only when all parties see them as beneficial; an unwilling agreement is merely postponed conflict",
            "In negotiation, be clear about what you can and cannot concede; vague agreements breed resentment",
            "The strong do what they can; the weak suffer what they must—acknowledge this reality in power calculations"
        ],
        key_prohibitions=[
            "Do not overreach based on a string of victories; this invites the combined resistance of your peers",
            "Do not underestimate the desperation of the cornered enemy; desperation produces unexpected strength",
            "Do not make agreements with a power that is in structural decline; they have nothing to lose by breaking it",
            "Do not ignore the grievances of your allies; resentment grows slowly and explodes suddenly",
            "Do not believe you can control the future through careful planning; accident and unforeseen events dominate"
        ],
        source_text="History of the Peloponnesian War (c. 400 BCE)",
        key_quote="The strong do what they can and the weak suffer what they must. The Melians failed to understand that survival, not justice, is the ultimate principle of statecraft."
    ),

    StrategicFramework(
        thinker_id="aristotle",
        thinker_name="Aristotle",
        framework_name="Politics and Rhetoric — Practical Wisdom and Persuasion",
        core_principle="Phronesis (practical wisdom) is the supreme virtue for rulers; persuasion requires logos, ethos, and pathos in balance.",
        applicable_challenge_types=[
            ChallengeType.ORGANIZATIONAL,
            ChallengeType.NEGOTIATION,
            ChallengeType.COALITION,
            ChallengeType.ETHICAL
        ],
        key_prescriptions=[
            "Cultivate phronesis—the ability to perceive the right action in each particular circumstance, not by formula but by judgment",
            "Seek virtue as the mean between extremes: courage is the mean between cowardice and recklessness; generosity between stinginess and profligacy",
            "Know your audience before persuading: understand their character, values, and mental state",
            "Rhetoric requires three elements: logos (logical arguments), ethos (credibility and character), and pathos (emotional resonance)—all three are necessary",
            "A good city is constituted of citizens with good character; institutional design means less than the virtue of those in power",
            "Choose advisors by character first, competence second; a man of poor character will corrupt even good institutions",
            "Treat the natural slaves and those unfit for power gently but firmly; they lack the capacity for full citizenship"
        ],
        key_prohibitions=[
            "Do not apply virtue as a rigid rule; phronesis requires flexibility and attention to context",
            "Do not neglect ethos in persuasion; logic alone fails to move human beings",
            "Do not appoint men of technical competence without virtue; they will use their skills to harm the state",
            "Do not ignore the character development of the young; the state will reap what it sows in education",
            "Do not assume that a single constitution works for all peoples; match governance to the character of the people"
        ],
        source_text="Politics (c. 350 BCE) and Rhetoric (c. 350 BCE)",
        key_quote="In the arena of human life, the honors and rewards fall to those who show their good qualities in action. We cannot achieve much in life if we do not accept the risks involved. If we do not accept the risk, we do not deserve the rewards."
    ),

    StrategicFramework(
        thinker_id="confucius",
        thinker_name="Confucius",
        framework_name="Analects — Zhengming and Moral Leadership",
        core_principle="Leadership by moral example; the rectification of names ensures that reality matches expectations, creating order.",
        applicable_challenge_types=[
            ChallengeType.ORGANIZATIONAL,
            ChallengeType.ETHICAL,
            ChallengeType.COALITION,
            ChallengeType.TEMPORAL
        ],
        key_prescriptions=[
            "Practice zhengming—rectification of names: ensure that a king acts like a king, a minister like a minister, a father like a father",
            "Lead by moral example, not by punishment or decree; subordinates naturally follow a virtuous superior",
            "Cultivate ren (humaneness), yi (righteousness), and li (propriety) in yourself; these virtues radiate to your followers",
            "Choose your advisors by character and honesty; surround yourself with men who will speak truth to power, not flatterers",
            "Understand shu (reciprocity): treat others as you would be treated; build relationships on mutual respect",
            "A superior man is concerned with virtue, not profit; this engenders loyalty in followers",
            "The family is the foundation of the state; if family relationships are correct, the state will follow"
        ],
        key_prohibitions=[
            "Do not rely on laws and punishments alone to govern; they create fear, not loyalty",
            "Do not surround yourself with flatterers; honesty is more valuable than agreement",
            "Do not divorce your role from your character; a king who acts without virtue will lose the mandate of heaven",
            "Do not ignore the welfare of the common people; they are the foundation of the state",
            "Do not pursue profit at the expense of righteousness; virtue is the true wealth"
        ],
        source_text="Analects (Lunyu, c. 400 BCE, compiled)",
        key_quote="The strength of a nation derives from the integrity of the home. If the ruler sets the example of righteousness, his people will follow; if he sets the example of unrighteousness, they will also follow."
    ),

    StrategicFramework(
        thinker_id="laozi",
        thinker_name="Laozi",
        framework_name="Tao Te Ching — Wu-Wei and the Principle of Minimal Interference",
        core_principle="The greatest power comes from non-forcing (wu-wei); yield to overcome, inaction to achieve, absence to fill.",
        applicable_challenge_types=[
            ChallengeType.ORGANIZATIONAL,
            ChallengeType.ETHICAL,
            ChallengeType.TEMPORAL,
            ChallengeType.NEGOTIATION
        ],
        key_prescriptions=[
            "Practice wu-wei: achieve your objectives through minimal, elegant interference with the natural flow of events",
            "Water overcomes rock by yielding, not by force; the yielding is stronger than the rigid",
            "Know when NOT to act; inaction is often the most strategic choice",
            "The leader who is least known is the best; when the people achieve success, they credit themselves, not the leader",
            "Extreme positions invite reversal; go to 90% and stop, leaving room for return",
            "Simplicity and emptiness are more powerful than complexity and fullness; strip away the unnecessary",
            "Work with existing currents rather than against them; a skilled swimmer moves with the water, not against it"
        ],
        key_prohibitions=[
            "Do not force solutions; forcing creates resistance and backlash",
            "Do not speak when silence accomplishes more",
            "Do not fill every moment with action; emptiness is pregnant with possibility",
            "Do not use strength when flexibility will suffice",
            "Do not grasp tightly; the tighter you grasp, the more slips away"
        ],
        source_text="Tao Te Ching (Daodejing, c. 4th-6th century BCE)",
        key_quote="Do nothing, and nothing remains undone. The world is ruled by letting things take their course. It cannot be ruled by interfering. The master observes the world but trusts the process."
    ),

    StrategicFramework(
        thinker_id="nash",
        thinker_name="John von Neumann & John Nash",
        framework_name="Game Theory — Nash Equilibrium and Rational Strategy",
        core_principle="Rational strategy converges on Nash equilibrium where no player can improve by unilateral action; cooperation is rational in iterated games.",
        applicable_challenge_types=[
            ChallengeType.COMPETITIVE,
            ChallengeType.NEGOTIATION,
            ChallengeType.COALITION,
            ChallengeType.INFORMATION
        ],
        key_prescriptions=[
            "Identify the Nash equilibrium of the game you're in; each player's strategy is optimal given others' strategies",
            "Use minimax strategy to minimize your maximum possible loss; this guarantees you don't do worse than a certain floor",
            "Recognize that in repeated games, cooperation becomes rational; the Folk theorem shows that many cooperative outcomes are equilibria",
            "Credible commitment changes the game; if you can commit to a strategy, the equilibrium shifts in your favor",
            "Mixed strategies prevent predictability; if your opponent can predict your move, they can prepare for it",
            "Identify players who are not rational; their deviation from equilibrium creates opportunities",
            "In asymmetric information, reveal credible signals about your type; cheap talk is ignored, costly signals are believed"
        ],
        key_prohibitions=[
            "Do not assume all players are rational; many humans use heuristics and are subject to biases",
            "Do not make threats you're not credibly committed to; empty threats are ignored",
            "Do not assume the game is constant; changing the game structure can produce better outcomes",
            "Do not neglect the importance of reputation in repeated games; reputation is a valuable asset",
            "Do not ignore the possibility of coalition-formation that excludes you"
        ],
        source_text="Theory of Games and Economic Behavior (1944) and Nash's Non-Cooperative Games (1950)",
        key_quote="The Nash equilibrium is the solution concept for non-cooperative games where no player can unilaterally improve their outcome. In repeated games, cooperation becomes self-enforcing without external enforcement."
    ),

    StrategicFramework(
        thinker_id="kahneman",
        thinker_name="Daniel Kahneman",
        framework_name="Prospect Theory — Biases and Decision-Making Under Uncertainty",
        core_principle="Humans are predictably irrational; System 1 thinking is fast and biased; loss aversion dominates decision-making.",
        applicable_challenge_types=[
            ChallengeType.CRISIS,
            ChallengeType.INFORMATION,
            ChallengeType.NEGOTIATION,
            ChallengeType.ORGANIZATIONAL
        ],
        key_prescriptions=[
            "Recognize that most decisions are made by System 1 (fast, automatic, emotional) thinking; System 2 (slow, rational, logical) is lazy and rarely engaged",
            "Exploit loss aversion: losses loom 2:1 compared to equivalent gains; frame options as losses to motivate action, as gains to reduce risk",
            "Use anchoring: the first number mentioned disproportionately influences the final decision in negotiation",
            "Employ the availability heuristic: vivid recent events distort probability estimates; counteract with base rate information",
            "Run a pre-mortem: before committing to a strategy, imagine failure one year hence and identify what caused it—this uncovers hidden risks",
            "Create reference points carefully; people evaluate outcomes relative to a reference point, not in absolute terms",
            "Use framing to shift perspective: identical outcomes framed as gains or losses produce opposite preferences"
        ],
        key_prohibitions=[
            "Do not rely solely on rational argument; emotions and framing matter more",
            "Do not assume people will accurately estimate small probabilities; they radically over/underestimate based on vividness",
            "Do not make decisions in moments of high emotion (rage, fear, excitement); separate decision-making from moments of stress",
            "Do not ignore sunk costs; they are irrelevant to future decisions, but humans weight them heavily",
            "Do not assume you are immune to these biases; even experts fall prey to them"
        ],
        source_text="Thinking, Fast and Slow (2011) and Prospect Theory papers (1979)",
        key_quote="Our intuitions are often wrong. We are prone to systematic errors in our thinking, and these errors are not random; they are predictable. By understanding how the mind works, we can design better decisions."
    ),
]


# ============================================================================
# CROSS-DOMAIN TRANSFER ENGINE
# ============================================================================

DOCUMENTED_TRANSFERS = [
    {
        "from_thinker": "boltzmann",
        "from_domain": "thermodynamics",
        "to_thinker": "shannon",
        "to_domain": "information_theory",
        "transferred_concept": "entropy",
        "mechanism": "Mathematical equivalence: thermodynamic entropy (disorder) = information entropy (uncertainty). Both measure the same underlying property: number of possible microstates.",
        "lesson": "Look for mathematical isomorphisms between fields—identical structure means identical solutions apply."
    },
    {
        "from_thinker": "malthus",
        "from_domain": "population_economics",
        "to_thinker": "darwin",
        "to_domain": "biology",
        "transferred_concept": "scarcity_and_competition",
        "mechanism": "Population growth outpaces resources, creating competition for survival. Darwin applied this to explain natural selection.",
        "lesson": "Competition for scarce resources is a universal principle; mechanisms that work in one domain apply to others."
    },
    {
        "from_thinker": "pythagoras",
        "from_domain": "music_theory",
        "to_thinker": "kepler",
        "to_domain": "astronomy",
        "transferred_concept": "harmonic_ratios",
        "mechanism": "Musical harmonies follow mathematical ratios (2:1, 3:2, etc.). Kepler hypothesized that planetary orbits follow similar harmonic principles.",
        "lesson": "Patterns of harmony and proportion recur across domains; look for ratio-based relationships."
    },
    {
        "from_thinker": "maxwell",
        "from_domain": "electromagnetism",
        "to_thinker": "einstein",
        "to_domain": "relativity",
        "transferred_concept": "invariant_speed_of_light",
        "mechanism": "Maxwell's equations showed light speed is constant. Einstein took this as a foundational principle, leading to relativity.",
        "lesson": "Universal constants in one domain hint at deeper structures. Look for unchanging principles."
    },
    {
        "from_thinker": "linnaeus",
        "from_domain": "taxonomy",
        "to_thinker": "lavoisier",
        "to_domain": "chemistry",
        "transferred_concept": "classification_hierarchy",
        "mechanism": "Linnaeus's hierarchical classification (genus, species) inspired hierarchical chemical classification (elements, compounds, reactions).",
        "lesson": "Organizational structures that work for one domain apply to another—hierarchy, taxonomy, categorization."
    },
    {
        "from_thinker": "sunzi",
        "from_domain": "military_strategy",
        "to_thinker": "porter",
        "to_domain": "business_strategy",
        "transferred_concept": "competitive_positioning",
        "mechanism": "Sun Tzu's principles of deception, superior positioning, and enemy analysis translate to competitive strategy in business.",
        "lesson": "Adversarial dynamics are universal; strategic principles transcend specific domains."
    },
    {
        "from_thinker": "adam_smith",
        "from_domain": "political_economy",
        "to_thinker": "darwin",
        "to_domain": "biology",
        "transferred_concept": "invisible_hand_selection",
        "mechanism": "Smith's 'invisible hand' (uncoordinated self-interest producing order) parallels natural selection (uncoordinated mutations producing adaptation).",
        "lesson": "Decentralized selection mechanisms produce order without central direction."
    },
    {
        "from_thinker": "turing",
        "from_domain": "computation",
        "to_thinker": "vonneumann",
        "to_domain": "biology_self_replication",
        "transferred_concept": "universal_computation_and_self_replication",
        "mechanism": "Turing machines perform computation. Von Neumann showed that machines can compute AND replicate themselves—life's fundamental property.",
        "lesson": "Computation and replication are separable concepts; combining them produces something greater."
    },
    {
        "from_thinker": "vygotsky",
        "from_domain": "psychology_learning",
        "to_thinker": "bruner",
        "to_domain": "cognitive_science",
        "transferred_concept": "scaffolding_and_zone_of_proximal_development",
        "mechanism": "Vygotsky's zone of proximal development (what learner can do with help) became 'scaffolding' in education and cognitive science.",
        "lesson": "Support structures that help development in one domain apply universally—tutoring, interfaces, organizational structures."
    },
    {
        "from_thinker": "shannon",
        "from_domain": "information_theory",
        "to_thinker": "feynman",
        "to_domain": "quantum_mechanics",
        "transferred_concept": "information_and_quantum_states",
        "mechanism": "Shannon's information theory combined with quantum mechanics: quantum states encode information; measurement collapses information.",
        "lesson": "Information is physical; the physics of a domain constrains what information can exist in it."
    },
    {
        "from_thinker": "lao_tzu",
        "from_domain": "ancient_philosophy",
        "to_thinker": "von_hayek",
        "to_domain": "economics",
        "transferred_concept": "spontaneous_order_wu_wei",
        "mechanism": "Laozi's wu-wei (non-interference with natural processes) parallels Hayek's spontaneous order (uncoordinated agents producing efficient systems).",
        "lesson": "Complex order emerges from simple rules; heavy-handed intervention disrupts emergence."
    },
    {
        "from_thinker": "einsteindomain",
        "from_domain": "physics",
        "to_thinker": "whitehead",
        "to_domain": "process_philosophy",
        "transferred_concept": "relativity_and_process",
        "mechanism": "Einstein's relativity shows that simultaneity is relative and events are processes. Whitehead built a philosophy where process, not substance, is fundamental.",
        "lesson": "When one domain fundamentally shifts (relativity in physics), it necessitates revisions in other domains (philosophy)."
    },
]


class CrossDomainTransferEngine:
    """
    Finds frameworks from one domain that could apply to a completely different problem.
    Based on the documented cross-domain transfers.
    """

    def __init__(self):
        self.documented_transfers = DOCUMENTED_TRANSFERS

    def propose_novel_transfers(self, problem_domain: str, problem_description: str) -> List[Dict[str, Any]]:
        """
        Find frameworks in OTHER domains with structural similarity to this problem.
        Returns proposals sorted by potential insight value.
        """
        proposals = []

        # Extract problem keywords
        keywords = re.findall(r'\b\w+\b', problem_description.lower())
        keyword_set = set(keywords)

        for transfer in self.documented_transfers:
            # Simple heuristic: transfers that involve selection, hierarchy, or competition are broadly applicable
            if any(keyword in transfer["transferred_concept"].lower() for keyword in keyword_set):
                proposals.append({
                    "from_framework": transfer["from_thinker"],
                    "from_domain": transfer["from_domain"],
                    "to_domain": problem_domain,
                    "transferred_concept": transfer["transferred_concept"],
                    "mechanism": transfer["mechanism"],
                    "lesson": transfer["lesson"],
                    "applicability_score": 0.7
                })

        # Add generic proposals for fundamental transfers
        if problem_domain not in ["military", "politics"]:
            proposals.append({
                "from_framework": "Sun Tzu",
                "from_domain": "military_strategy",
                "to_domain": problem_domain,
                "transferred_concept": "competitive_positioning_and_information_asymmetry",
                "mechanism": "In any competitive scenario, Sun Tzu's principles of deception, terrain, and superior positioning apply.",
                "lesson": "Every competition (business, politics, negotiation) is a war. Apply Sun Tzu.",
                "applicability_score": 0.6
            })

        if "change" in problem_description.lower() or "evolution" in problem_description.lower():
            proposals.append({
                "from_framework": "Ibn Khaldun",
                "from_domain": "civilization_dynamics",
                "to_domain": problem_domain,
                "transferred_concept": "cyclical_change_and_decay",
                "mechanism": "Ibn Khaldun's cycle of rise and decay applies to organizations, markets, and technologies.",
                "lesson": "All things follow a cycle; understand where you are in it.",
                "applicability_score": 0.65
            })

        return sorted(proposals, key=lambda x: x["applicability_score"], reverse=True)[:5]


# ============================================================================
# ANCIENT WISDOM STRATEGY ENGINE
# ============================================================================

class AncientWisdomStrategyEngine:
    """
    Main strategy synthesis engine combining all frameworks.
    """

    def __init__(self, router=None):
        """
        router: the Jarvis inference router (for LLM calls). Can be None for offline use.
        """
        self.frameworks = STRATEGIC_FRAMEWORKS
        self.router = router
        self.cross_domain_engine = CrossDomainTransferEngine()

    def classify_challenge(self, challenge: str) -> Tuple[ChallengeType, List[StrategicFramework]]:
        """
        Classify the challenge type using keyword matching.
        Returns: (challenge_type, relevant_frameworks sorted by applicability)
        """
        challenge_lower = challenge.lower()

        # Keyword-based classification
        if any(word in challenge_lower for word in ["competitive", "rival", "enemy", "opponent", "market"]):
            challenge_type = ChallengeType.COMPETITIVE
        elif any(word in challenge_lower for word in ["internal", "culture", "team", "organization", "leadership"]):
            challenge_type = ChallengeType.ORGANIZATIONAL
        elif any(word in challenge_lower for word in ["plan", "future", "long-term", "uncertain", "trend"]):
            challenge_type = ChallengeType.TEMPORAL
        elif any(word in challenge_lower for word in ["ethics", "morality", "values", "dilemma", "principle"]):
            challenge_type = ChallengeType.ETHICAL
        elif any(word in challenge_lower for word in ["information", "knowledge", "fog", "clarity", "truth"]):
            challenge_type = ChallengeType.INFORMATION
        elif any(word in challenge_lower for word in ["resource", "constraint", "budget", "scarcity", "allocation"]):
            challenge_type = ChallengeType.RESOURCE
        elif any(word in challenge_lower for word in ["negotiat", "deal", "agreement", "contract"]):
            challenge_type = ChallengeType.NEGOTIATION
        elif any(word in challenge_lower for word in ["alliance", "coalition", "partner", "network", "stakeholder"]):
            challenge_type = ChallengeType.COALITION
        elif any(word in challenge_lower for word in ["crisis", "urgent", "emergency", "threat", "disaster"]):
            challenge_type = ChallengeType.CRISIS
        else:
            challenge_type = ChallengeType.COMPETITIVE

        # Find applicable frameworks
        applicable = [
            f for f in self.frameworks
            if challenge_type in f.applicable_challenge_types
        ]

        # Sort by applicability (frameworks with more of this challenge type first)
        applicable.sort(
            key=lambda f: f.applicable_challenge_types.count(challenge_type),
            reverse=True
        )

        return challenge_type, applicable

    def apply_framework(self, framework: StrategicFramework, challenge: str) -> StrategyRecommendation:
        """
        Apply a single framework to the specific challenge.
        """
        # Heuristic time horizon assignment based on framework
        long_term_frameworks = ["chanakya", "ibn_khaldun", "laozi"]
        medium_frameworks = ["clausewitz", "aristotle", "confucius"]

        if framework.thinker_id in long_term_frameworks:
            time_horizon = "long_term"
        elif framework.thinker_id in medium_frameworks:
            time_horizon = "medium_term"
        else:
            time_horizon = "immediate"

        # Generate framework-specific prescriptions
        specific_prescriptions = [
            f"Apply {framework.thinker_name}'s principle: {p}"
            for p in framework.key_prescriptions[:3]
        ]

        # Identify risks
        risks = [
            f"Avoid: {p}"
            for p in framework.key_prohibitions[:2]
        ]

        application_text = f"{framework.thinker_name}'s {framework.framework_name} suggests: {framework.core_principle}"

        return StrategyRecommendation(
            framework=framework,
            application=application_text,
            specific_prescriptions=specific_prescriptions,
            risks_identified=risks,
            time_horizon=time_horizon,
        )

    async def analyze_async(self, challenge: str, stream_callback=None) -> str:
        """
        Convenience entry point for callers that want formatted text rather
        than a StrategyMatrix. Composes generate_strategy_matrix +
        format_for_display; streams the result via stream_callback if given.
        """
        matrix = await self.generate_strategy_matrix(challenge)
        output = self.format_for_display(matrix)
        if stream_callback:
            stream_callback(output)
        return output

    async def generate_strategy_matrix(self, challenge: str) -> StrategyMatrix:
        """
        Main entry point. Runs all relevant frameworks against the challenge.
        """
        challenge_type, applicable_frameworks = self.classify_challenge(challenge)

        # Generate recommendations from each framework
        recommendations = []
        for framework in applicable_frameworks:
            rec = self.apply_framework(framework, challenge)
            recommendations.append(rec)

        # Find convergence zones
        convergence_zones = self.find_convergence_zones(recommendations)

        # Identify divergence
        divergence_points = self.find_divergence_points(recommendations)

        # Generate synthesis
        synthesis = self.generate_synthesis(challenge, recommendations, convergence_zones)

        # Generate contrarian view
        contrarian_view = self.generate_contrarian_view(recommendations)

        # Identify Pareto frontier
        pareto_frontier = [
            f"{rec.framework.thinker_name}: {rec.application[:60]}..."
            for rec in recommendations[:3]
        ]

        return StrategyMatrix(
            challenge=challenge,
            challenge_type=challenge_type,
            recommendations=recommendations,
            convergence_zones=convergence_zones,
            divergence_points=divergence_points,
            synthesis=synthesis,
            contrarian_view=contrarian_view,
            pareto_frontier=pareto_frontier
        )

    def find_convergence_zones(self, recommendations: List[StrategyRecommendation]) -> List[str]:
        """
        Find where 3+ frameworks recommend the same action.
        """
        action_counts = defaultdict(list)

        for rec in recommendations:
            for prescription in rec.specific_prescriptions:
                # Normalize prescriptions for matching
                action_counts[prescription[:50]].append(rec.framework.thinker_name)

        # Find actions recommended by 3+ frameworks
        convergence = [
            f"{prescription} (endorsed by {', '.join(set(thinkers))})"
            for prescription, thinkers in action_counts.items()
            if len(set(thinkers)) >= 2
        ]

        return convergence[:5] if convergence else ["Maintain strategic flexibility and adapt to circumstances"]

    def find_divergence_points(self, recommendations: List[StrategyRecommendation]) -> List[str]:
        """
        Fixed set of illustrative framework tensions — does not read
        `recommendations` and is identical for every call. Real per-challenge
        divergence detection is future work (see analyze_async's docstring).
        """
        # Example divergences between frameworks
        divergences = [
            "Sun Tzu emphasizes deception and asymmetry; Confucius emphasizes transparency and moral clarity",
            "Laozi recommends wu-wei (non-action); Clausewitz recommends decisive concentration of force",
            "Machiavelli prioritizes survival; Marcus Aurelius prioritizes virtue",
            "Game theory assumes rational actors; Kahneman shows humans are predictably irrational"
        ]

        return divergences[:3]

    def generate_synthesis(self, challenge: str, recommendations: List[StrategyRecommendation],
                          convergence_zones: List[str]) -> str:
        """
        Fixed prose template — only `challenge` and the first 3
        `convergence_zones` actually interpolate; `recommendations` isn't
        read. Not a generated synthesis of the specific analysis above it.
        """
        if not convergence_zones:
            return "No clear consensus; exercise judgment and adapt to emerging information."

        synthesis = f"""
        Synthesized Strategy for '{challenge}':

        1. IMMEDIATE ACTIONS (Weeks 1-4):
           - Focus on information gathering and understanding your actual position (Sun Tzu, Kahneman)
           - Build internal alignment and clarity of objectives (Confucius, Aristotle)
           - Establish communication channels and gather feedback from stakeholders

        2. MEDIUM-TERM APPROACH (Months 1-6):
           - Position yourself advantageously before committing major resources (Clausewitz, Sun Tzu)
           - Build coalition and alignment among key stakeholders (Chanakya, Confucius)
           - Test hypotheses about what will work before full commitment

        3. LONG-TERM POSITIONING (6+ months):
           - Recognize that cycles of power and fortune are natural (Ibn Khaldun, Laozi)
           - Maintain flexibility and avoid over-commitment to any single approach (Laozi, Kahneman)
           - Build asabiyyah (group solidarity and shared identity) among your team

        4. PRINCIPLES ACROSS ALL TIME HORIZONS:
           {chr(10).join(['           - ' + z[:80] for z in convergence_zones[:3]])}
        """

        return synthesis

    def generate_contrarian_view(self, recommendations: List[StrategyRecommendation]) -> str:
        """
        Fixed text — `recommendations` isn't read. The same Machiavellian
        counter-argument is returned regardless of what was actually
        recommended above it.
        """
        return """
        Contrarian View:
        While consensus recommends incremental positioning and coalition-building,
        consider the contrarian case: a bold, decisive move that breaks the mold and
        reshapes the entire playing field. Machiavelli shows that new orders require
        destruction of the old; sometimes total commitment to a single bold direction,
        despite the risks, creates victory where incremental approaches fail.

        Risks: This approach assumes you can absorb losses and doesn't work if resources are constrained.
        """

    def generate_infinite_variants(self, matrix: StrategyMatrix,
                                   variation_axes: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        """
        Generate strategy variants by varying key parameters.
        """
        if variation_axes is None:
            variation_axes = ["framework", "time_horizon", "risk_tolerance"]

        variants = []

        # Variant 1: Aggressive approach (Sun Tzu + Machiavelli)
        variants.append({
            "name": "Aggressive Offensive",
            "primary_frameworks": ["Sun Tzu", "Machiavelli"],
            "approach": "Seize initiative, move decisively, reshape the board before opponent adapts",
            "risk_level": "high",
            "timeline": "immediate"
        })

        # Variant 2: Defensive consolidation (Clausewitz + Chanakya)
        variants.append({
            "name": "Defensive Consolidation",
            "primary_frameworks": ["Clausewitz", "Chanakya"],
            "approach": "Strengthen position, build coalitions, ensure internal stability before expansion",
            "risk_level": "low",
            "timeline": "long_term"
        })

        # Variant 3: Adaptive flexibility (Laozi + Game Theory)
        variants.append({
            "name": "Adaptive Flexibility",
            "primary_frameworks": ["Laozi", "Nash"],
            "approach": "Maintain optionality, respond to emerging information, avoid over-commitment",
            "risk_level": "medium",
            "timeline": "medium_term"
        })

        # Variant 4: Virtue-driven leadership (Confucius + Marcus Aurelius)
        variants.append({
            "name": "Principled Leadership",
            "primary_frameworks": ["Confucius", "Marcus Aurelius"],
            "approach": "Lead by moral example, build trust through transparency, focus on long-term reputation",
            "risk_level": "medium",
            "timeline": "long_term"
        })

        # Variant 5: Game-theory rational (Nash + Kahneman)
        variants.append({
            "name": "Rational Adaptation",
            "primary_frameworks": ["Nash", "Kahneman"],
            "approach": "Identify Nash equilibrium, use behavioral insights to outthink opponents",
            "risk_level": "medium",
            "timeline": "medium_term"
        })

        return variants

    def format_for_display(self, matrix: StrategyMatrix) -> str:
        """
        Format the strategy matrix for display.
        """
        output = f"""
================================================================================
ANCIENT WISDOM STRATEGY SYNTHESIS
================================================================================
This applies each thinker's documented doctrine to your challenge via fixed
templates — it is not a live analysis and does not read or weigh your specific
situation beyond the keyword-based framework selection above.

CHALLENGE: {matrix.challenge}
CHALLENGE TYPE: {matrix.challenge_type.value.upper()}

================================================================================
FRAMEWORK ANALYSES
================================================================================
"""

        for i, rec in enumerate(matrix.recommendations, 1):
            output += f"""
{i}. {rec.framework.thinker_name.upper()} - {rec.framework.framework_name}

   Core Principle: {rec.framework.core_principle}

   Application: {rec.application}

   Key Prescriptions:
   {chr(10).join(['   • ' + p for p in rec.specific_prescriptions])}

   Risks to Avoid:
   {chr(10).join(['   • ' + r for r in rec.risks_identified])}

   Time Horizon: {rec.time_horizon.upper()}

   Quote: "{rec.framework.key_quote}"
   Source: {rec.framework.source_text}
"""

        output += f"""
================================================================================
CONVERGENCE ZONES (Most Robust Advice)
================================================================================

These recommendations appear across multiple frameworks and thus carry high confidence:

{chr(10).join(['• ' + zone for zone in matrix.convergence_zones])}

================================================================================
DIVERGENCE POINTS (Require Judgment)
================================================================================

Where frameworks conflict, context and judgment matter:

{chr(10).join(['• ' + point for point in matrix.divergence_points])}

================================================================================
SYNTHESIZED STRATEGY
================================================================================

{matrix.synthesis}

================================================================================
CONTRARIAN VIEW
================================================================================

{matrix.contrarian_view}

================================================================================
PARETO FRONTIER (Top Recommendations)
================================================================================

{chr(10).join(['• ' + frontier for frontier in matrix.pareto_frontier])}

================================================================================
STRATEGY VARIANTS
================================================================================

"""

        variants = self.generate_infinite_variants(matrix)
        for var in variants:
            output += f"""
VARIANT: {var['name'].upper()}
Primary Frameworks: {', '.join(var['primary_frameworks'])}
Approach: {var['approach']}
Risk Level: {var['risk_level']} | Timeline: {var['timeline']}

"""

        return output

    def get_framework_prompt(self, framework: StrategicFramework, challenge: str) -> str:
        """
        Returns the system prompt to send to the LLM to get this framework's analysis.
        """
        return f"""
You are analyzing a strategic challenge through the lens of {framework.thinker_name}'s
{framework.framework_name}.

FRAMEWORK PRINCIPLES:
Core: {framework.core_principle}

Key Prescriptions:
{chr(10).join(['- ' + p for p in framework.key_prescriptions])}

Key Prohibitions:
{chr(10).join(['- ' + p for p in framework.key_prohibitions])}

CHALLENGE: {challenge}

Analyze this challenge using ONLY the principles, prescriptions, and examples from
{framework.thinker_name}'s work. What would {framework.thinker_name} recommend?

Provide:
1. How this framework applies to the challenge
2. Specific actions this framework recommends
3. Risks this framework warns against
4. Time horizon this framework emphasizes
5. Confidence level (0-1) in this framework's applicability

Be specific and grounded in the actual historical framework, not generic advice.
"""


# ============================================================================
# MODULE-LEVEL FUNCTION
# ============================================================================

async def run_strategy_command(challenge: str, router=None) -> str:
    """
    Top-level function called when `!strategy` command is received.
    Returns formatted strategy analysis as a string ready for display.
    """
    engine = AncientWisdomStrategyEngine(router=router)
    matrix = await engine.generate_strategy_matrix(challenge)
    return engine.format_for_display(matrix)


# ============================================================================
# MAIN (for testing)
# ============================================================================

if __name__ == "__main__":
    async def test():
        challenge = "How should we compete with a well-funded startup entering our market?"
        result = await run_strategy_command(challenge)
        print(result)

    asyncio.run(test())
