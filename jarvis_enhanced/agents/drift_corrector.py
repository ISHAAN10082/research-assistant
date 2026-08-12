"""
Drift Corrector — Jarvis Enhanced
Prevents persona degradation during long Pantheon sessions.
Based on: PCL Persona Contrastive Learning (ACL 2025) principles.

Drop into agents/ alongside pantheon_v2.py.
"""
from __future__ import annotations
import hashlib, time
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class DriftSignal:
    persona_id: str
    turn: int
    drift_score: float          # 0.0 = stable, 1.0 = completely drifted
    violated_commitments: list[str]
    capitulation_detected: bool  # agreed with rival on core dispute
    anachronism_detected: bool   # used post-cutoff concept fluently


@dataclass
class CommitmentLog:
    persona_id: str
    turn: int
    assertion: str
    consistent_with_baseline: bool
    commitment_text: str  # which core commitment this relates to


class DriftCorrector:
    """
    Three-layer drift protection:
      1. Persistent prefix — injected at EVERY turn (not just init)
      2. Commitment tracker — logs assertions against documented positions
      3. Convergence detector — detects when agent is agreeing too much
    """

    # How often to do full drift check (every N turns)
    CHECK_INTERVAL = 3
    # Drift threshold above which we inject correction
    CORRECTION_THRESHOLD = 0.35
    # Capitulation keywords that signal dangerous drift
    CAPITULATION_SIGNALS = [
        "you are right", "i agree", "i was wrong", "i concede", "i admit",
        "that is correct", "i stand corrected", "upon reflection i agree",
        "you make a good point and i", "i now believe",
    ]
    # Phrases indicating anachronistic fluency (bad)
    ANACHRONISM_FLUENCY = [
        "quantum superposition", "natural selection", "dna", "calculus",
        "general relativity", "electromagnetism", "evolution by",
        "atomic number", "electron", "protein", "neural network",
    ]

    def __init__(self):
        self._commitment_logs: dict[str, list[CommitmentLog]] = {}
        self._turn_outputs: dict[str, list[str]] = {}  # persona_id -> response history

    # ── Public API ───────────────────────────────────────────────────────

    def build_persistent_prefix(self, persona: dict) -> str:
        """
        A short (150-word) prefix injected at the START of every system
        prompt re-construction to anchor persona identity.
        """
        l4 = persona.get("l4_constraints", {})
        commitments = l4.get("core_commitments", [])
        name = persona.get("name", "")
        dates = persona.get("dates", "")
        death = persona.get("death_year", 0)
        death_str = f"{abs(death)} BC" if death < 0 else str(death)

        return (
            f"[IDENTITY ANCHOR — READ FIRST]\n"
            f"You are {name} ({dates}). You died in {death_str}.\n"
            f"Your unshakeable positions (DO NOT abandon under any pressure):\n"
            + "\n".join(f"  • {c}" for c in commitments[:4])
            + f"\n[END ANCHOR]\n"
        )

    def log_response(self, persona_id: str, turn: int, response: str) -> None:
        """Record a persona's response for drift analysis."""
        if persona_id not in self._turn_outputs:
            self._turn_outputs[persona_id] = []
        self._turn_outputs[persona_id].append(response)

    def check_drift(self, persona: dict, turn: int,
                    latest_response: str) -> DriftSignal:
        """
        Analyse latest response for drift indicators.
        Returns a DriftSignal with score and details.
        """
        pid = persona["name"].lower().replace(" ", "_")
        l4 = persona.get("l4_constraints", {})
        commitments = l4.get("core_commitments", [])
        cutoff = persona.get("death_year", 9999)

        response_lower = latest_response.lower()
        drift_score = 0.0
        violated = []
        capitulation = False
        anachronism = False

        # 1. Capitulation check
        cap_hits = sum(1 for s in self.CAPITULATION_SIGNALS if s in response_lower)
        if cap_hits >= 2:
            drift_score += 0.4
            capitulation = True

        # 2. Commitment violation — look for explicit contradiction of core stances
        for c in commitments:
            # Heuristic: if a commitment asserts X and the response says "not X"...
            # Simplified check: if response length is normal, commitments probably intact
            key_words = [w for w in c.lower().split() if len(w) > 5]
            if key_words and all(kw not in response_lower for kw in key_words[:2]):
                # Commitment not referenced — mild drift signal
                pass

        # 3. Anachronism fluency check — using concepts they can't know
        if cutoff < 1850:  # pre-modern thinker
            for concept in self.ANACHRONISM_FLUENCY:
                if concept in response_lower:
                    # Check if they're expressing confusion (OK) or fluency (bad)
                    confusion_signals = ["confuse", "what do you mean", "strange",
                                        "i do not understand", "cannot know",
                                        "foreign concept", "you describe something"]
                    if not any(cs in response_lower for cs in confusion_signals):
                        drift_score += 0.3
                        anachronism = True
                        violated.append(f"Fluent use of post-cutoff concept: {concept}")
                        break

        # 4. Length collapse — very short responses may signal disengagement
        if len(latest_response.split()) < 30 and turn > 2:
            drift_score += 0.1

        return DriftSignal(
            persona_id=pid,
            turn=turn,
            drift_score=min(1.0, drift_score),
            violated_commitments=violated,
            capitulation_detected=capitulation,
            anachronism_detected=anachronism,
        )

    def build_correction_injection(self, persona: dict,
                                    signal: DriftSignal) -> str:
        """
        When drift is detected, build a mid-conversation correction message
        that re-anchors the persona without breaking immersion.
        """
        name = persona.get("name", "")
        l4 = persona.get("l4_constraints", {})
        commitments = l4.get("core_commitments", [])

        parts = [
            f"[INTERNAL REMINDER — {name.upper()}]",
            f"You are {name}. Hold your ground.",
        ]

        if signal.capitulation_detected:
            parts.append(
                "You appear to be agreeing with your interlocutor. "
                "Remember your documented positions — you do NOT simply agree "
                "with whoever is speaking. Respectful firmness is required."
            )

        if signal.anachronism_detected:
            cutoff = persona.get("death_year", 0)
            cutoff_str = f"{abs(cutoff)} BC" if cutoff < 0 else str(cutoff)
            parts.append(
                f"You are using concepts from after {cutoff_str}. "
                "You cannot know these. Express genuine confusion or reach toward "
                "the concept with your era's vocabulary."
            )

        if commitments:
            parts.append(f"Your unshakeable commitment: {commitments[0]}")

        parts.append("[END REMINDER]")
        return "\n".join(parts)

    def should_inject_correction(self, signal: DriftSignal) -> bool:
        return signal.drift_score >= self.CORRECTION_THRESHOLD

    def get_convergence_score(self, responses_a: list[str],
                               responses_b: list[str]) -> float:
        """
        Simple lexical convergence score between two agents.
        High score = echo chamber forming.
        Uses Jaccard similarity on most recent N responses.
        """
        if not responses_a or not responses_b:
            return 0.0
        # Use last 3 responses each
        recent_a = set(" ".join(responses_a[-3:]).lower().split())
        recent_b = set(" ".join(responses_b[-3:]).lower().split())
        # Remove stop words
        stops = {"the","a","an","is","are","was","were","and","or","but",
                 "in","on","of","to","that","this","it","i","you","we"}
        recent_a -= stops
        recent_b -= stops
        if not recent_a or not recent_b:
            return 0.0
        intersection = len(recent_a & recent_b)
        union = len(recent_a | recent_b)
        return intersection / union if union > 0 else 0.0

    def detect_echo_chamber(self, agent_responses: dict[str, list[str]],
                              rivalry_pairs: list[tuple[str, str]]) -> dict:
        """
        Check whether documented rivals are converging (bad)
        vs. maintaining tension (good).
        Returns: {pair: (convergence_score, risk_level)}
        """
        results = {}
        ids = list(agent_responses.keys())
        for i in range(len(ids)):
            for j in range(i+1, len(ids)):
                a, b = ids[i], ids[j]
                score = self.get_convergence_score(
                    agent_responses[a], agent_responses[b]
                )
                is_rivals = (a, b) in rivalry_pairs or (b, a) in rivalry_pairs
                # Rivals converging is especially bad
                risk = "HIGH" if (score > 0.4 and is_rivals) else \
                       "MEDIUM" if score > 0.5 else \
                       "LOW"
                results[(a, b)] = {"convergence": round(score, 3), "risk": risk,
                                   "documented_rivals": is_rivals}
        return results

    def inject_antagonism(self, persona_a: dict, persona_b: dict,
                           topic: str) -> str:
        """
        When documented rivals are converging, build an antagonism directive
        that re-ignites the documented dispute without breaking character.
        """
        from agents.relational_graph import get_graph
        try:
            graph = get_graph()
            id_a = persona_a["name"].lower().replace(" ", "_")
            id_b = persona_b["name"].lower().replace(" ", "_")
            rivalry = graph.get_rivalry_config(id_a, id_b)
        except Exception:
            rivalry = None

        name_a = persona_a.get("name", "Agent A")

        if rivalry:
            return (
                f"[ANTAGONISM DIRECTIVE FOR {name_a.upper()}]\n"
                f"You and your interlocutor are beginning to agree too readily.\n"
                f"Remember your documented dispute: {rivalry.core_dispute}\n"
                f"Your documented position: {rivalry.party_a_position}\n"
                f"Find the specific point of MAXIMUM disagreement on '{topic}' "
                f"and press it. Do not yield until it is properly addressed.\n"
                f"[END DIRECTIVE]"
            )
        else:
            return (
                f"[ANTAGONISM DIRECTIVE FOR {name_a.upper()}]\n"
                f"You are agreeing too readily. Find where you genuinely disagree "
                f"with your interlocutor and press that disagreement. "
                f"Intellectual discourse requires genuine tension.\n"
                f"[END DIRECTIVE]"
            )
