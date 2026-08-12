"""
Council Deliberation — Memory Masked Multi-Agent Debate.

Protocol:
  Round 0 (contentiousness=1.0): All substantive personas draft independently
           from retrieved chunks. Feynman skips this round.
  Round 1 (contentiousness=0.65): Each persona sees others' REASONING only
           (source citations stripped) — prevents error cascading.
  Feynman pass: Reads all Round 1 conclusions; demands simplification.

Returns: (list[PersonaDraft], feynman_output: str)
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Optional

from council.primitives import Persona, FEYNMAN, CONTENTIOUSNESS_SCHEDULE
from council.evidence_graph import PersonaDraft
from config import COUNCIL_PROVIDER, COUNCIL_PERSONA_MAX_TOKENS, COUNCIL_ROUNDS

log = logging.getLogger(__name__)

# Mask citation patterns like [1], [Smith 2023], (doi:...) before sharing
_CITATION_RE = re.compile(
    r"\[[\w\s,\.]+\]|\(doi:[^\)]+\)|\(https?://[^\)]+\)|"
    r"\b(?:arXiv|doi):\S+|(?:https?://\S+)",
    re.IGNORECASE,
)


def _mask_citations(text: str) -> str:
    """Remove citation markers so personas can't anchor on each other's sources."""
    return _CITATION_RE.sub("[ref]", text)


def _chunk_context(chunks: list[dict], max_chars: int = 3000) -> str:
    """Format retrieved chunks into a compact context string."""
    if not chunks:
        return "(no retrieved context)"
    parts = []
    total = 0
    for c in chunks:
        text = c.get("text") or c.get("content") or str(c)
        src  = c.get("metadata", {}).get("title") or c.get("metadata", {}).get("source") or ""
        snippet = f"[{src}]\n{text}" if src else text
        if total + len(snippet) > max_chars:
            remaining = max_chars - total
            if remaining > 100:
                parts.append(snippet[:remaining])
            break
        parts.append(snippet)
        total += len(snippet)
    return "\n\n---\n\n".join(parts)


async def _call_llm(messages: list[dict], max_tokens: int, temperature: float) -> str:
    """
    Call the council provider (GEMMA3_12B by default) with stream=False.
    Falls back to GEMMA3_4B then GEMMA3_27B on error.
    """
    from inference.providers import chat_completion, Provider

    _provider_map = {
        "gemma3_12b":  Provider.GEMMA3_12B,
        "gemma3_27b":  Provider.GEMMA3_27B,
        "gemma3_4b":   Provider.GEMMA3_4B,
        "groq_llama":  Provider.GROQ_LLAMA,
        "sambanova_llama": Provider.SAMBANOVA_LLAMA,
    }
    fallback_chain = [
        _provider_map.get(COUNCIL_PROVIDER, Provider.GEMMA3_12B),
        Provider.GEMMA3_4B,
        Provider.GROQ_LLAMA,
        Provider.SAMBANOVA_LLAMA,
        Provider.CEREBRAS_QWEN,
        Provider.GROQ_LLAMA_8B,
    ]

    for provider in fallback_chain:
        try:
            text = ""
            async for chunk in chat_completion(
                provider, messages,
                max_tokens=max_tokens,
                temperature=temperature,
                stream=False,
            ):
                text += chunk
            if text.strip():
                return text.strip()
        except Exception as e:
            log.warning("Council provider %s failed: %s — trying next", provider, e)
    return "(council provider unavailable)"


async def _run_persona_round0(
    persona: Persona,
    query: str,
    context: str,
    contentiousness: float,
) -> PersonaDraft:
    """Draft a persona's independent conclusion from retrieved context."""
    system_msg = (
        f"{persona.character_card}\n\n"
        f"Contentiousness level: {contentiousness:.2f} "
        f"(1.0=very assertive, 0.0=very agreeable). "
        f"At this level, be willing to stake clear claims and challenge assumptions."
    )
    user_msg = (
        f"Query: {query}\n\n"
        f"Retrieved context:\n{context}\n\n"
        f"{persona.reasoning_instruction}\n\n"
        f"Respond with:\n"
        f"REASONING: <your step-by-step analysis>\n"
        f"CONCLUSION: <one clear paragraph>\n"
        f"ASSUMPTIONS: <bullet list of key assumptions>\n"
        f"CONFIDENCE: <0.0-1.0>"
    )
    messages = [
        {"role": "system", "content": system_msg},
        {"role": "user",   "content": user_msg},
    ]
    raw = await _call_llm(messages, persona.max_tokens, 0.7)

    # Parse structured output
    reasoning   = _extract_section(raw, "REASONING")
    conclusion  = _extract_section(raw, "CONCLUSION") or raw[:300]
    assumptions = _parse_assumptions(_extract_section(raw, "ASSUMPTIONS"))
    confidence  = _parse_confidence(_extract_section(raw, "CONFIDENCE"))

    return PersonaDraft(
        persona_name=persona.name,
        reasoning=reasoning,
        conclusion=conclusion,
        assumptions=assumptions,
        confidence=confidence,
    )


async def _run_persona_round1(
    persona: Persona,
    query: str,
    context: str,
    prior_drafts: list[PersonaDraft],
    contentiousness: float,
) -> PersonaDraft:
    """Cross-examination round: see peers' reasoning (citations masked)."""
    # Build masked peer context
    peer_summaries = []
    for d in prior_drafts:
        if d.persona_name == persona.name:
            continue
        masked_reasoning = _mask_citations(d.reasoning)
        peer_summaries.append(f"**{d.persona_name}** reasoned:\n{masked_reasoning[:400]}")
    peer_ctx = "\n\n".join(peer_summaries) if peer_summaries else "(no peer drafts yet)"

    system_msg = (
        f"{persona.character_card}\n\n"
        f"Contentiousness level: {contentiousness:.2f}. "
        f"Challenge peers where your analysis differs; revise where they made valid points."
    )
    user_msg = (
        f"Query: {query}\n\n"
        f"Your peers' reasoning (citations masked to prevent anchoring):\n{peer_ctx}\n\n"
        f"Your own prior reasoning:\n{prior_drafts[0].reasoning[:300]}\n\n"
        f"Retrieved context:\n{context[:1500]}\n\n"
        f"{persona.challenge_function}\n\n"
        f"Respond with:\n"
        f"REASONING: <updated analysis incorporating peer views>\n"
        f"CONCLUSION: <revised one clear paragraph>\n"
        f"ASSUMPTIONS: <updated assumptions>\n"
        f"CONFIDENCE: <0.0-1.0>"
    )
    messages = [
        {"role": "system", "content": system_msg},
        {"role": "user",   "content": user_msg},
    ]
    raw = await _call_llm(messages, persona.max_tokens, 0.65)

    reasoning   = _extract_section(raw, "REASONING") or prior_drafts[0].reasoning
    conclusion  = _extract_section(raw, "CONCLUSION") or prior_drafts[0].conclusion
    assumptions = _parse_assumptions(_extract_section(raw, "ASSUMPTIONS"))
    confidence  = _parse_confidence(_extract_section(raw, "CONFIDENCE"))

    return PersonaDraft(
        persona_name=persona.name,
        reasoning=reasoning,
        conclusion=conclusion,
        assumptions=assumptions,
        confidence=max(confidence, prior_drafts[0].confidence * 0.9),
    )


async def _run_feynman(
    query: str,
    final_drafts: list[PersonaDraft],
) -> str:
    """
    Feynman critic pass: reads all conclusions, demands simplification.
    Flags unknowns, jargon, and unresolved tensions.
    """
    conclusions = "\n\n".join(
        f"**{d.persona_name}** concludes:\n{d.conclusion}"
        for d in final_drafts
        if not getattr(d, "persona_name", "").startswith("Feynman")
    )
    messages = [
        {
            "role": "system",
            "content": FEYNMAN.character_card,
        },
        {
            "role": "user",
            "content": (
                f"Query: {query}\n\n"
                f"Expert conclusions:\n{conclusions}\n\n"
                f"{FEYNMAN.reasoning_instruction}\n\n"
                f"Provide:\n"
                f"1. Bullet list of concepts that need simpler explanation\n"
                f"2. Any claims that are UNKNOWN or UNRESOLVED based on the evidence\n"
                f"3. Any open questions the experts didn't address\n"
                f"Format each point as a bullet (•)"
            ),
        },
    ]
    return await _call_llm(messages, FEYNMAN.max_tokens, 0.5)


async def run_deliberation(
    query: str,
    chunks: list[dict],
    personas: list[Persona],
    n_rounds: int = COUNCIL_ROUNDS,
) -> tuple[list[PersonaDraft], str]:
    """
    Full Memory Masked MAD deliberation.

    Args:
        query:    The user's research question
        chunks:   Retrieved context chunks from the retrieval pipeline
        personas: Selected personas (substantive + Feynman)
        n_rounds: Number of cross-examination rounds (default from config)

    Returns:
        (final_drafts, feynman_output)
    """
    if not personas:
        return [], ""

    context = _chunk_context(chunks, max_chars=3500)
    substantive = [p for p in personas if not p.is_critic]
    feynman = next((p for p in personas if p.is_critic), FEYNMAN)

    # ── Round 0: Independent parallel drafts ─────────────────────────────────
    c0 = CONTENTIOUSNESS_SCHEDULE[0]
    round0_tasks = [
        _run_persona_round0(p, query, context, c0)
        for p in substantive
    ]
    round0_drafts: list[PersonaDraft] = await asyncio.gather(*round0_tasks, return_exceptions=False)

    current_drafts = list(round0_drafts)

    # ── Round 1+ : Cross-examination ─────────────────────────────────────────
    for round_idx in range(1, n_rounds + 1):
        c = CONTENTIOUSNESS_SCHEDULE[min(round_idx, len(CONTENTIOUSNESS_SCHEDULE) - 1)]
        round_tasks = []
        for i, persona in enumerate(substantive):
            # Each persona sees only the PREVIOUS round's drafts for their peers
            prior = [d for d in current_drafts if d.persona_name == persona.name]
            prior_draft = prior[0] if prior else round0_drafts[i]
            round_tasks.append(
                _run_persona_round1(persona, query, context, [prior_draft] + current_drafts, c)
            )
        current_drafts = await asyncio.gather(*round_tasks, return_exceptions=False)

    # ── Feynman critic pass ───────────────────────────────────────────────────
    try:
        feynman_output = await _run_feynman(query, current_drafts)
    except Exception as e:
        log.warning("Feynman pass failed: %s", e)
        feynman_output = ""

    return current_drafts, feynman_output


# ── Parse helpers ─────────────────────────────────────────────────────────────

def _extract_section(text: str, label: str) -> str:
    """Extract content after 'LABEL:' up to the next labeled section."""
    pattern = re.compile(
        rf"(?:^|\n){label}:\s*(.*?)(?=\n[A-Z_]{{3,}}:|$)",
        re.IGNORECASE | re.DOTALL,
    )
    m = pattern.search(text)
    return m.group(1).strip() if m else ""


def _parse_assumptions(text: str) -> list[str]:
    if not text:
        return []
    lines = text.strip().split("\n")
    return [l.strip("•-* \t") for l in lines if len(l.strip("•-* \t")) > 5][:5]


def _parse_confidence(text: str) -> float:
    if not text:
        return 0.7
    m = re.search(r"(\d+(?:\.\d+)?)", text)
    if m:
        val = float(m.group(1))
        return val if val <= 1.0 else val / 100.0
    return 0.7
