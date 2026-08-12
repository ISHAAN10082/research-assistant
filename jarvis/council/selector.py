"""
Persona Selector — maps QueryIntent + QueryTier to the right council members.

Design rules:
  1. REFLEX / COGNITION → no council (cost too high, speed too important)
  2. DEEP_RESEARCH → up to COUNCIL_MAX_PERSONAS personas
  3. Feynman (critic) always included at DEEP_RESEARCH but doesn't retrieve
  4. CONVERSATION intent → no council ever
  5. Select personas orthogonal to each other: don't use Gauss + Euler
     on a conversational question; don't use Feynman alone (needs someone to critique)
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

from council.primitives import (
    EINSTEIN, GAUSS, EULER, PYTHAGORAS, FEYNMAN, DOMAIN_EXPERT, Persona,
)

# Intent string → personas to activate (Feynman always added separately as critic)
_INTENT_MAP: dict[str, list[Persona]] = {
    "MATH":         [GAUSS, EULER],
    "SCIENCE":      [EINSTEIN, GAUSS, DOMAIN_EXPERT],
    "CODE":         [EULER, EINSTEIN],
    "ANALYSIS":     [EINSTEIN, DOMAIN_EXPERT],
    "BRAINSTORM":   [EINSTEIN, PYTHAGORAS, EULER],
    "RESEARCH":     [EINSTEIN, GAUSS, DOMAIN_EXPERT],
    "DEFAULT":      [EINSTEIN, DOMAIN_EXPERT],
    "CONVERSATION": [],
    "VISION":       [],
}


def select(intent: str, tier_name: str, max_personas: int = 3) -> list[Persona]:
    """
    Return ordered list of personas for this query.
    Feynman (critic, no retrieval) is appended last if >1 substantive persona.

    Args:
        intent:      QueryIntent.value string (e.g. "SCIENCE")
        tier_name:   QueryTier.value string (e.g. "DEEP_RESEARCH")
        max_personas: cap from COUNCIL_MAX_PERSONAS config

    Returns:
        [] if council should not run
        [p1, p2, ..., FEYNMAN] otherwise
    """
    if tier_name != "deep_research":
        return []

    substantive = _INTENT_MAP.get(intent.upper(), _INTENT_MAP["DEFAULT"])
    if not substantive:
        return []

    # Cap to max_personas - 1 (leave one slot for Feynman)
    capped = substantive[:max(1, max_personas - 1)]

    # Always append Feynman as the final critic if we have at least one substantive
    return capped + [FEYNMAN]


def describe(personas: list[Persona]) -> str:
    """Human-readable summary of selected council."""
    if not personas:
        return "No council (reflex/cognition tier)"
    names = [p.name for p in personas]
    critics = [p.name for p in personas if p.is_critic]
    active = [p.name for p in personas if not p.is_critic]
    return f"Council: {', '.join(active)} + {', '.join(critics)} (critic)"
