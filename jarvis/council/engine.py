"""
Council Engine — top-level orchestrator for the Council of Scientists.

Entry point: run_council(query, chunks, intent, tier) -> EvidenceGraph

Flow:
  1. Persona selection (intent + tier → ≤3 substantive + Feynman)
  2. Deliberation (Memory Masked MAD, 1 cross-exam round by default)
  3. Evidence graph construction (agreed / contested / unknown)

Returns an EvidenceGraph whose .to_synthesis_prompt() is injected into
the system prompt before final synthesis.
"""
from __future__ import annotations

import logging
from typing import Optional

from config import FEATURE_COUNCIL, COUNCIL_ROUNDS

log = logging.getLogger(__name__)


async def run_council(
    query: str,
    chunks: list[dict],
    intent: str,        # QueryIntent.value string
    tier: str,          # QueryTier.value string
    status_callback=None,
) -> Optional["EvidenceGraph"]:
    """
    Run the full council pipeline.

    Returns None if council is disabled, tier is not DEEP_RESEARCH,
    or no personas were selected for this intent.
    """
    if not FEATURE_COUNCIL:
        return None

    if tier != "deep_research":
        return None

    from council.selector import select
    from council.deliberation import run_deliberation
    from council.evidence_graph import build_graph, EvidenceGraph

    personas = select(intent, tier)
    if not personas:
        log.debug("Council: no personas selected for intent=%s", intent)
        return None

    persona_names = [p.name for p in personas]
    log.info("Council activated: personas=%s query='%s'", persona_names, query[:80])

    if status_callback:
        try:
            import json
            await status_callback(json.dumps({
                "type": "think_step",
                "icon": "⚗",
                "label": "council",
                "detail": f"{', '.join(persona_names)} deliberating",
                "ms": 0,
            }))
        except Exception:
            pass

    try:
        drafts, feynman_output = await run_deliberation(
            query=query,
            chunks=chunks,
            personas=personas,
            n_rounds=COUNCIL_ROUNDS,
        )
    except Exception as e:
        log.error("Council deliberation failed: %s", e, exc_info=True)
        return None

    if not drafts:
        return None

    graph = build_graph(drafts, feynman_output)

    agreed_n    = len(graph.agreed_claims)
    contested_n = len(graph.contested_claims)
    unknown_n   = len(graph.unknown_claims)
    log.info(
        "Council complete: agreed=%d contested=%d unknown=%d",
        agreed_n, contested_n, unknown_n,
    )

    if status_callback:
        try:
            import json
            await status_callback(json.dumps({
                "type": "think_step",
                "icon": "⚗",
                "label": "council done",
                "detail": (
                    f"{agreed_n} agreed · {contested_n} contested · "
                    f"{unknown_n} unknown"
                ),
                "ms": 0,
            }))
        except Exception:
            pass

    return graph
