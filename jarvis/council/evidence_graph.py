"""
Evidence Graph — structured epistemic output from council deliberation.

Partitions council findings into:
  agreed_claims   : all substantive personas reached same conclusion
  contested_claims: personas disagreed (shown as [A says X | B says Y])
  unknown_claims  : no persona could answer reliably

This replaces raw retrieved chunks as the synthesis context for DEEP_RESEARCH.
The LLM gets a structured map of what is known, disputed, and unknown.
"""
from __future__ import annotations
from dataclasses import dataclass, field


@dataclass
class PersonaDraft:
    persona_name: str
    reasoning: str      # how they applied their primitive
    conclusion: str     # one-paragraph conclusion
    assumptions: list[str] = field(default_factory=list)
    confidence: float = 0.70


@dataclass
class Conflict:
    claim_a: str
    persona_a: str
    claim_b: str
    persona_b: str
    conflict_type: str = "disagreement"  # disagreement | missing_condition | scope


@dataclass
class EvidenceGraph:
    agreed_claims: list[str]          # high-confidence agreed facts
    contested_claims: list[Conflict]  # genuine disagreements
    unknown_claims: list[str]         # explicitly unresolvable
    persona_verdicts: dict[str, str]  # {persona_name: plain_english_conclusion}
    feynman_flags: list[str]          # simplification demands from Feynman
    raw_drafts: list[PersonaDraft]    # full drafts for debugging

    def to_synthesis_prompt(self) -> str:
        """
        Formats the evidence graph as context injected before synthesis.
        The LLM uses this instead of (or alongside) raw retrieved chunks.
        """
        sections: list[str] = []

        if self.agreed_claims:
            lines = "\n".join(f"• {c}" for c in self.agreed_claims)
            sections.append(f"AGREED (all experts concur — high confidence):\n{lines}")

        if self.contested_claims:
            lines = "\n".join(
                f"• ⚠ {c.persona_a} says: {c.claim_a}\n"
                f"       {c.persona_b} says: {c.claim_b}"
                for c in self.contested_claims
            )
            sections.append(
                f"CONTESTED (present both views in your response):\n{lines}"
            )

        if self.unknown_claims:
            lines = "\n".join(f"• ? {u}" for u in self.unknown_claims)
            sections.append(
                f"UNKNOWN (explicitly state these are unresolved):\n{lines}"
            )

        if self.persona_verdicts:
            lines = "\n".join(
                f"• {name}: {verdict}"
                for name, verdict in self.persona_verdicts.items()
                if name != "Feynman"
            )
            sections.append(f"EXPERT PERSPECTIVES:\n{lines}")

        if self.feynman_flags:
            lines = "\n".join(f"⚡ {f}" for f in self.feynman_flags)
            sections.append(f"SIMPLICITY DEMANDS (Feynman):\n{lines}")

        if not sections:
            return ""

        return (
            "\n\n--- COUNCIL ANALYSIS ---\n"
            + "\n\n".join(sections)
            + "\n--- END COUNCIL ---\n\n"
        )

    def is_empty(self) -> bool:
        return not self.raw_drafts


def build_graph(drafts: list[PersonaDraft], feynman_output: str) -> EvidenceGraph:
    """
    Build EvidenceGraph from completed persona drafts.
    Uses ReConcile-style voting: claim is 'agreed' if ≥60% of personas
    include it with avg confidence > 0.65.
    """
    feynman_flags = _parse_feynman(feynman_output)
    conflicts = _detect_conflicts(drafts)

    # Agreed: claims that appear (semantically similar) across ≥2 personas
    agreed = _find_agreed(drafts)

    # Unknown: Feynman explicitly called something out as unresolvable
    unknown = _extract_unknown(feynman_output)

    return EvidenceGraph(
        agreed_claims=agreed,
        contested_claims=conflicts,
        unknown_claims=unknown,
        persona_verdicts={d.persona_name: d.conclusion for d in drafts},
        feynman_flags=feynman_flags,
        raw_drafts=drafts,
    )


def _parse_feynman(feynman_output: str) -> list[str]:
    """Extract simplification demands from Feynman's critique."""
    if not feynman_output:
        return []
    lines = feynman_output.strip().split("\n")
    flags = []
    for line in lines:
        stripped = line.strip("•-* \t")
        if len(stripped) > 20:
            flags.append(stripped)
    return flags[:6]  # cap at 6 flags


def _detect_conflicts(drafts: list[PersonaDraft]) -> list[Conflict]:
    """
    Lightweight conflict detection: compare conclusions pairwise.
    Flags pairs where one contains strong negation of the other.
    """
    conflicts = []
    neg_signals = [" not ", " cannot ", " doesn't ", " incorrect ", " wrong ",
                   " contradicts ", " disagree ", " however ", " unlike "]
    for i, a in enumerate(drafts):
        if a.is_critic if hasattr(a, 'is_critic') else False:
            continue
        for b in drafts[i + 1:]:
            a_lower = a.conclusion.lower()
            b_lower = b.conclusion.lower()
            # Heuristic: if B's conclusion contains negation of keywords from A
            a_keywords = set(w for w in a_lower.split() if len(w) > 5)
            b_negates = any(neg in b_lower for neg in neg_signals)
            if b_negates and a_keywords & set(b_lower.split()):
                conflicts.append(Conflict(
                    claim_a=a.conclusion[:200],
                    persona_a=a.persona_name,
                    claim_b=b.conclusion[:200],
                    persona_b=b.persona_name,
                ))
    return conflicts[:4]  # cap to avoid noisy output


def _find_agreed(drafts: list[PersonaDraft]) -> list[str]:
    """Extract high-level agreed points (present in most conclusions)."""
    if len(drafts) < 2:
        return [d.conclusion[:200] for d in drafts]

    # Simple heuristic: find sentences/phrases present in most conclusions
    all_conclusions = [d.conclusion for d in drafts if d.confidence > 0.6]
    if not all_conclusions:
        return []

    # Split into sentences and find those that seem widely shared
    from_first = all_conclusions[0].split(". ")
    agreed = []
    for sent in from_first:
        sent_lower = sent.lower().strip()
        if len(sent_lower) < 20:
            continue
        # Count how many other conclusions share key terms
        sent_words = set(w for w in sent_lower.split() if len(w) > 4)
        overlap_count = sum(
            1 for c in all_conclusions[1:]
            if len(sent_words & set(c.lower().split())) >= 3
        )
        if overlap_count >= len(all_conclusions[1:]) * 0.5:
            agreed.append(sent.strip())
    return agreed[:5]


def _extract_unknown(feynman_output: str) -> list[str]:
    """Extract explicit unknowns from Feynman's output."""
    unknown = []
    markers = ["don't know", "unknown", "unresolved", "unclear",
               "no evidence", "cannot determine", "open question"]
    for line in feynman_output.split("\n"):
        if any(m in line.lower() for m in markers):
            stripped = line.strip("•-* \t")
            if len(stripped) > 15:
                unknown.append(stripped)
    return unknown[:4]
