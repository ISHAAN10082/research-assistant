"""
Multi-Agent Debate Framework
(MicroFish-inspired: simulated expert debate → synthesis → verdict)

Instead of a single LLM answering, N specialist agents argue different positions
over 2-3 rounds. A moderator extracts the strongest arguments and produces a
concrete, confidence-weighted verdict.

Built-in debate archetypes:
  • technical   — Advocate + Skeptic + Pragmatist
  • research    — Theorist + Empiricist + Critic
  • business    — Optimist + Pessimist + Analyst
  • prediction  — Bull + Bear + Bayesian

Triggered via:  !debate <topic>  in the conversation engine.

SOTA patterns:
  • Society of Minds (Minsky) — diverse agents → emergent wisdom
  • Adversarial collaboration — argue BOTH sides to find truth
  • Structured debate (Oxford/Lincoln-Douglas format) — defined rounds
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Awaitable, Optional

log = logging.getLogger(__name__)

# ── Type alias ────────────────────────────────────────────────────────────────
# llm_fn: async (messages, provider, max_tokens, temperature) -> str
LLMFn = Callable[..., Awaitable[str]]


# ── Data classes ──────────────────────────────────────────────────────────────

@dataclass
class DebaterConfig:
    name: str           # descriptive role name shown in output
    role: str           # system instruction for this agent's perspective
    provider: str = "gemma3_12b"   # which LLM provider key
    temperature: float = 0.75


@dataclass
class Argument:
    debater: str
    round_num: int
    content: str
    strength: float = 0.0   # 0-1 filled by judge


@dataclass
class DebateResult:
    topic: str
    debate_type: str
    rounds: int
    arguments: list[Argument]
    strongest: list[str]       # top 2-3 arguments extracted by moderator
    key_tensions: list[str]    # tensions / trade-offs identified
    synthesis: str             # 2-3 sentence summary
    verdict: str               # concrete recommendation / conclusion
    confidence: float          # 0-1
    duration_sec: float


# ── Built-in debate archetypes ────────────────────────────────────────────────

STANDARD_ROLES: dict[str, list[DebaterConfig]] = {
    "technical": [
        DebaterConfig(
            "Advocate",
            "Argue strongly FOR the proposed approach or technology. "
            "Cite technical advantages, benchmarks, and successful use cases.",
            provider="gemma3_12b",
        ),
        DebaterConfig(
            "Skeptic",
            "Identify ALL technical risks, failure modes, and superior alternatives. "
            "Be rigorous — if the approach is flawed, say so clearly.",
            provider="gemma3_12b",
        ),
        DebaterConfig(
            "Pragmatist",
            "Focus exclusively on practical constraints: implementation time, "
            "team skill requirements, operational cost, and long-term maintenance burden.",
            provider="gemma3_4b",
            temperature=0.5,
        ),
    ],
    "research": [
        DebaterConfig(
            "Theorist",
            "Argue from first principles and theoretical foundations. "
            "What does theory predict? What are the mathematical guarantees?",
            provider="gemma3_27b",
        ),
        DebaterConfig(
            "Empiricist",
            "Argue strictly from experimental evidence. "
            "What do the papers say? What are the benchmark numbers?",
            provider="gemma3_12b",
        ),
        DebaterConfig(
            "Critic",
            "Challenge all assumptions. Identify confounders, p-hacking, "
            "cherry-picked benchmarks, and gaps in the evidence.",
            provider="gemma3_12b",
        ),
    ],
    "business": [
        DebaterConfig(
            "Optimist",
            "Identify best-case outcomes, market opportunities, competitive advantages, "
            "and upside scenarios. Be specific about the TAM and growth levers.",
            provider="gemma3_12b",
        ),
        DebaterConfig(
            "Pessimist",
            "Enumerate risks, competitive threats, regulatory blockers, "
            "execution challenges, and failure modes. Give specific probabilities.",
            provider="gemma3_12b",
        ),
        DebaterConfig(
            "Analyst",
            "Provide a data-driven base-case assessment. No cheerleading, no doom. "
            "What does a neutral, probabilistic analysis suggest?",
            provider="gemma3_27b",
            temperature=0.45,
        ),
    ],
    "prediction": [
        DebaterConfig(
            "Bull",
            "Argue why the outcome will be more positive / faster / larger than consensus. "
            "Identify catalysts and underpriced tail risks on the upside.",
            provider="gemma3_12b",
        ),
        DebaterConfig(
            "Bear",
            "Argue why the outcome will be more negative / slower / smaller than consensus. "
            "Identify headwinds, structural constraints, and overvalued assumptions.",
            provider="gemma3_12b",
        ),
        DebaterConfig(
            "Bayesian",
            "Update from concrete priors using actual evidence. "
            "Avoid extremes. Give a probability-weighted median prediction.",
            provider="gemma3_27b",
            temperature=0.4,
        ),
    ],
}


# ── Debate Orchestrator ───────────────────────────────────────────────────────

class DebateOrchestrator:
    """
    Runs a structured multi-agent debate.

    Round structure:
      Round 1: Each agent states their opening position + 2-3 key arguments.
      Round 2: Each agent responds to the strongest counterargument.
      Round 3 (optional): Final rebuttals.
      Synthesis: Moderator (Gemma 3-27B) extracts winners → verdict.

    Args:
        llm_fn: async (messages, *, provider, max_tokens, temperature) -> str
    """

    def __init__(self, llm_fn: LLMFn) -> None:
        self.llm_fn = llm_fn

    async def _run_debater(
        self,
        debater: DebaterConfig,
        topic: str,
        round_num: int,
        prior_arguments: list[Argument],
        context: str = "",
    ) -> Argument:
        """Get one argument from one debater for one round."""
        history_parts: list[str] = []
        for a in prior_arguments[-8:]:   # last 8 arguments for context
            history_parts.append(f"[{a.debater}, R{a.round_num}]: {a.content[:350]}")
        history = ("\n\n**Prior arguments:**\n" + "\n\n".join(history_parts)) if history_parts else ""

        round_instruction = (
            "State your opening position. Provide 2-3 strong arguments with evidence. "
            "Be concrete and specific. No hedge words."
            if round_num == 1 else
            "Identify the single strongest counterargument from the prior round "
            "and rebut it directly. Then reinforce your own position with new evidence."
        )

        prompt = (
            f"You are **{debater.name}**.\n"
            f"Your role: {debater.role}\n\n"
            f"**Topic/Question:** {topic}\n"
            + (f"\n**Background context:** {context[:600]}\n" if context else "")
            + history
            + f"\n\n**Your task (Round {round_num}):** {round_instruction}\n\n"
            "Write clearly, in ≤200 words. Do NOT end with a wishy-washy "
            '"both sides have merit" statement — commit to your position.'
        )

        try:
            content = await self.llm_fn(
                [{"role": "user", "content": prompt}],
                provider=debater.provider,
                max_tokens=320,
                temperature=debater.temperature,
            )
            return Argument(debater=debater.name, round_num=round_num,
                            content=content.strip())
        except Exception as exc:
            log.warning("Debater %s error: %s", debater.name, exc)
            return Argument(debater=debater.name, round_num=round_num,
                            content=f"[argument unavailable: {exc}]")

    async def _synthesize(
        self,
        topic: str,
        all_arguments: list[Argument],
    ) -> tuple[list[str], list[str], str, str, float]:
        """
        Moderator synthesis pass.
        Returns (strongest_args, key_tensions, synthesis, verdict, confidence).
        """
        args_text = "\n\n".join(
            f"**{a.debater} (Round {a.round_num}):** {a.content}"
            for a in all_arguments
        )

        prompt = (
            f"You are a neutral moderator synthesising a debate.\n\n"
            f"**Topic:** {topic}\n\n"
            f"**Arguments:**\n{args_text[:3200]}\n\n"
            "Your task:\n"
            "1. Identify the 2-3 STRONGEST arguments across all debaters.\n"
            "2. Name the key tensions / trade-offs the debate revealed.\n"
            "3. Write a 2-3 sentence synthesis of what was learned.\n"
            "4. Give a concrete, actionable verdict or recommendation (1-2 sentences).\n"
            "5. Rate your confidence in the verdict (0.0–1.0).\n\n"
            "Respond ONLY with this JSON:\n"
            '{"strongest_arguments": ["str", "str"], '
            '"key_tensions": ["str", "str"], '
            '"synthesis": "str", '
            '"verdict": "str", '
            '"confidence": 0.75}'
        )

        try:
            raw = await self.llm_fn(
                [{"role": "user", "content": prompt}],
                provider="gemma3_27b",
                max_tokens=600,
                temperature=0.25,
            )
            m = re.search(r'\{[\s\S]+\}', raw)
            if m:
                d = json.loads(m.group())
                return (
                    d.get("strongest_arguments", []),
                    d.get("key_tensions", []),
                    d.get("synthesis", ""),
                    d.get("verdict", ""),
                    float(d.get("confidence", 0.6)),
                )
        except Exception as exc:
            log.warning("Debate synthesis failed: %s", exc)

        # Fallback: plain text summary
        try:
            plain = await self.llm_fn(
                [{"role": "user", "content":
                  f"Summarise the strongest conclusion from this debate in 2 sentences.\n\n{args_text[:1500]}"}],
                provider="gemma3_12b",
                max_tokens=200,
                temperature=0.3,
            )
            return [], [], plain.strip(), plain.strip(), 0.5
        except Exception:
            return [], [], "Synthesis unavailable.", "Unable to produce verdict.", 0.3

    async def debate(
        self,
        topic: str,
        debate_type: str = "technical",
        rounds: int = 2,
        context: str = "",
        custom_debaters: Optional[list[DebaterConfig]] = None,
        status_callback: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> DebateResult:
        """
        Run a full structured debate.

        Args:
            topic:            The question or decision to debate.
            debate_type:      "technical" | "research" | "business" | "prediction"
            rounds:           Number of argument rounds (1-3).
            context:          Optional background text for all agents.
            custom_debaters:  Override the default role set.
            status_callback:  async fn(json_str) for streaming think-step events.
        """
        t0 = time.time()
        debaters = custom_debaters or STANDARD_ROLES.get(debate_type, STANDARD_ROLES["technical"])
        all_arguments: list[Argument] = []

        async def emit(label: str) -> None:
            if status_callback:
                try:
                    await status_callback(
                        json.dumps({"type": "think_step", "icon": "⚡",
                                    "label": label, "detail": "", "ms": 0})
                    )
                except Exception:
                    pass

        async def emit_turn(arg: Argument) -> None:
            if status_callback:
                try:
                    await status_callback(
                        json.dumps({
                            "type": "think_step",
                            "icon": "🗣️",
                            "label": arg.debater,
                            "detail": arg.content,
                            "ms": 0,
                        })
                    )
                except Exception:
                    pass

        await emit(f"debate · {len(debaters)} agents · {rounds} round(s)")

        for round_num in range(1, rounds + 1):
            await emit(f"round {round_num}/{rounds}")
            # All debaters argue concurrently within the same round
            round_args = await asyncio.gather(*[
                self._run_debater(d, topic, round_num, all_arguments, context)
                for d in debaters
            ])
            all_arguments.extend(round_args)
            for arg in round_args:
                await emit_turn(arg)

        await emit("moderator synthesis")
        strongest, tensions, synthesis, verdict, confidence = await self._synthesize(
            topic, all_arguments
        )

        return DebateResult(
            topic=topic,
            debate_type=debate_type,
            rounds=rounds,
            arguments=all_arguments,
            strongest=strongest,
            key_tensions=tensions,
            synthesis=synthesis,
            verdict=verdict,
            confidence=confidence,
            duration_sec=round(time.time() - t0, 1),
        )

    def format_markdown(self, result: DebateResult) -> str:
        """Render a DebateResult as clean Markdown."""
        lines = [
            f"## Debate: {result.topic}",
            f"*{len(result.arguments)} arguments · {result.rounds} round(s)"
            f" · {result.duration_sec:.1f}s · type: {result.debate_type}*",
            "",
        ]

        for rnd in range(1, result.rounds + 1):
            lines.append(f"### Round {rnd}")
            for arg in [a for a in result.arguments if a.round_num == rnd]:
                lines.append(f"\n**{arg.debater}:** {arg.content}")
            lines.append("")

        lines += ["---", "", "### Synthesis"]
        if result.synthesis:
            lines.append(result.synthesis)

        if result.key_tensions:
            lines += ["", "**Key tensions:**"]
            lines.extend(f"- {t}" for t in result.key_tensions)

        if result.strongest:
            lines += ["", "**Strongest arguments:**"]
            lines.extend(f"- {a}" for a in result.strongest)

        lines += [
            "",
            "### Verdict",
            f"> **{result.verdict}**",
            "",
            f"*Confidence: {result.confidence:.0%}*",
        ]
        return "\n".join(lines)


# ── Module-level singleton ────────────────────────────────────────────────────

_instance: Optional[DebateOrchestrator] = None


def get_debate_orchestrator(llm_fn: LLMFn) -> DebateOrchestrator:
    """Return (or create) the shared DebateOrchestrator."""
    global _instance
    if _instance is None:
        _instance = DebateOrchestrator(llm_fn)
    return _instance
