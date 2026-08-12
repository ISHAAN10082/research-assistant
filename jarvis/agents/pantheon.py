"""
Pantheon Engine — Hierarchical multi-domain epistemic simulation.

Architecture (3 tiers):
  Tier 1: Leaf agents — persona-locked historical thinkers (5-layer prompt)
  Tier 2: Domain orchestrators — steer intra-domain debate, detect convergence,
           compress into structured belief state
  Tier 3: Global meta-orchestrator — detect cross-domain synergy, route bridge
           conversations, produce final emergence report

SOTA grounding:
  • MoA (Mixture of Agents, ICLR 2025) — layered output aggregation
  • MAD (Multi-Agent Debate) — structured disagreement with alternating rounds
  • O-information (arXiv 2510.05174) — synergy vs. redundancy metric
  • PCL (Persona-Aware Contrastive Learning) — persona stability under pressure
  • Global Workspace Theory (Baars) — orchestrator as broadcast medium
  • Generative Agents (Park et al.) — memory stream + reflection cycle

Triggered via:  !council <topic>    in the conversation engine.
Optional:       !council [math,physics] <topic>  — specify domains manually.

Leaf agents use Gemma 3-4B (fast), domain synthesis uses 12B, global uses 27B.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Awaitable, Optional

try:
    from agents.personas import (
        PersonaSpec, PERSONAS, DOMAINS, DOMAIN_ROSTERS, BRIDGE_NODES,
        get_domain_top_n, get_bridges_between, detect_relevant_domains,
        build_persona_prompt,
    )
except ImportError:
    from .personas import (
        PersonaSpec, PERSONAS, DOMAINS, DOMAIN_ROSTERS, BRIDGE_NODES,
        get_domain_top_n, get_bridges_between, detect_relevant_domains,
        build_persona_prompt,
    )

log = logging.getLogger(__name__)

LLMFn = Callable[..., Awaitable[str]]

# ── Configuration ─────────────────────────────────────────────────────────────

# Leaf agents: need to be fast (22+ parallel calls) — Cerebras at 2000 tok/s
# keeps total wall-time under control. Gemini/Gemma shared 30 RPM hits limits.
LEAF_PROVIDER       = "cerebras_qwen"   # ~2000 tok/s, 30 RPM, GLM-4.7
DOMAIN_PROVIDER     = "cerebras_large"  # 120B for domain synthesis, fast
GLOBAL_PROVIDER     = "gemini_flash_lite"  # 1M ctx, 15 RPM, only 1 global call
AGENTS_PER_DOMAIN   = 5                 # top-N per domain
INTRA_ROUNDS        = 2                 # rounds of intra-domain debate
CROSS_DOMAIN_ROUNDS = 1                 # rounds of inter-domain bridging


# ── Data classes ──────────────────────────────────────────────────────────────

@dataclass
class BeliefState:
    """Dynamic belief state for one agent, updated each turn."""
    persona_name: str
    current_hypothesis: str = ""
    concessions: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)

    def summary(self) -> str:
        parts = [f"Hypothesis: {self.current_hypothesis}"]
        if self.concessions:
            parts.append(f"Conceded: {'; '.join(self.concessions[-3:])}")
        if self.open_questions:
            parts.append(f"Open questions: {'; '.join(self.open_questions[-2:])}")
        return " | ".join(parts)


@dataclass
class TurnRecord:
    """One turn of conversation from one agent."""
    agent: str
    domain: str
    round_num: int
    content: str
    belief_update: Optional[BeliefState] = None


@dataclass
class SynergyEvent:
    """Detected cross-domain emergence signal."""
    agent_a: str
    domain_a: str
    agent_b: str
    domain_b: str
    similarity: float           # cosine sim between outputs
    shared_concept: str         # extracted concept at intersection
    description: str


@dataclass
class DomainResult:
    """Result of one domain's intra-domain conversation."""
    domain: str
    agents_used: list[str]
    turns: list[TurnRecord]
    synthesis: str              # domain orchestrator's summary
    key_insights: list[str]
    key_tensions: list[str]
    final_beliefs: dict[str, str]   # agent -> belief summary


@dataclass
class PantheonResult:
    """Full result of a multi-domain council session."""
    topic: str
    domains_used: list[str]
    domain_results: list[DomainResult]
    bridge_conversations: list[TurnRecord]
    synergy_events: list[SynergyEvent]
    cross_domain_synthesis: str
    emergent_insights: list[str]    # insights only producible by interaction
    verdict: str
    confidence: float
    duration_sec: float
    total_llm_calls: int


# ── Agent Runner ──────────────────────────────────────────────────────────────

class AgentRunner:
    """Manages a single persona agent's participation in conversation."""

    def __init__(self, spec: PersonaSpec, llm_fn: LLMFn) -> None:
        self.spec = spec
        self.llm_fn = llm_fn
        self.belief = BeliefState(persona_name=spec.name)
        self.turn_history: list[str] = []
        self.call_count = 0

    async def respond(
        self,
        topic: str,
        round_num: int,
        prior_turns: list[TurnRecord],
        domain: str,
    ) -> TurnRecord:
        """Generate one response from this agent."""
        persona_prompt = build_persona_prompt(self.spec)

        # Build conversation context from prior turns (last 6)
        context_parts = []
        for t in prior_turns[-6:]:
            context_parts.append(f"[{t.agent}, R{t.round_num}]: {t.content[:300]}")
        context = "\n\n".join(context_parts)

        # Include belief state if we have one
        belief_ctx = ""
        if self.belief.current_hypothesis:
            belief_ctx = f"\n[Your current belief state]: {self.belief.summary()}\n"

        if round_num == 1:
            instruction = (
                "State your position on this topic. Provide 2-3 arguments grounded "
                "in YOUR specific intellectual tradition and methods. Be concrete."
            )
        else:
            instruction = (
                "Respond to the most challenging point raised by another thinker. "
                "Where you disagree, state WHY from your epistemic framework. "
                "Where you concede, say so explicitly. Update your position."
            )

        user_msg = (
            f"**Topic:** {topic}\n\n"
            + (f"**Prior discussion:**\n{context}\n\n" if context else "")
            + belief_ctx
            + f"**Round {round_num} instruction:** {instruction}\n\n"
            "Respond in ≤200 words. Stay fully in character as "
            f"{self.spec.name}. Commit to your position."
        )

        try:
            content = await self.llm_fn(
                [
                    {"role": "system", "content": persona_prompt},
                    {"role": "user", "content": user_msg},
                ],
                provider=LEAF_PROVIDER,
                max_tokens=350,
                temperature=0.8,
            )
            self.call_count += 1
        except Exception as exc:
            log.warning("Agent %s error: %s", self.spec.name, exc)
            content = f"[{self.spec.name} was unable to respond: {exc}]"

        content = content.strip()
        self.turn_history.append(content)

        return TurnRecord(
            agent=self.spec.name,
            domain=domain,
            round_num=round_num,
            content=content,
            belief_update=self.belief,
        )

    async def update_belief(self, topic: str, all_turns: list[TurnRecord]) -> None:
        """Ask the agent to reflect and update its belief state."""
        recent = "\n".join(
            f"[{t.agent}]: {t.content[:200]}" for t in all_turns[-8:]
        )
        prompt = (
            f"You are {self.spec.name}. After the discussion so far:\n\n{recent}\n\n"
            "Respond with ONLY this JSON (no other text):\n"
            '{"hypothesis": "your current position in 1 sentence",'
            ' "concessions": ["things you now accept from others"],'
            ' "open_questions": ["things still unresolved"]}'
        )
        try:
            raw = await self.llm_fn(
                [{"role": "user", "content": prompt}],
                provider=LEAF_PROVIDER, max_tokens=200, temperature=0.3,
            )
            self.call_count += 1
            m = re.search(r'\{[\s\S]+\}', raw)
            if m:
                d = json.loads(m.group())
                self.belief.current_hypothesis = d.get("hypothesis", "")
                self.belief.concessions = d.get("concessions", [])
                self.belief.open_questions = d.get("open_questions", [])
        except Exception as exc:
            log.debug("Belief update failed for %s: %s", self.spec.name, exc)


# ── Domain Orchestrator ───────────────────────────────────────────────────────

class DomainOrchestrator:
    """Runs the intra-domain conversation for one domain."""

    def __init__(self, domain: str, llm_fn: LLMFn) -> None:
        self.domain = domain
        self.llm_fn = llm_fn

    async def run(
        self,
        topic: str,
        rounds: int = INTRA_ROUNDS,
        max_agents: int = AGENTS_PER_DOMAIN,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> DomainResult:
        """Execute the full intra-domain conversation."""
        specs = get_domain_top_n(self.domain, max_agents)
        if not specs:
            return DomainResult(
                domain=self.domain, agents_used=[], turns=[],
                synthesis="No agents available.", key_insights=[],
                key_tensions=[], final_beliefs={},
            )

        agents = [AgentRunner(s, self.llm_fn) for s in specs]
        all_turns: list[TurnRecord] = []

        async def emit(msg: str) -> None:
            if status_cb:
                try:
                    await status_cb(json.dumps({
                        "type": "think_step", "icon": "🏛️",
                        "label": msg, "detail": "", "ms": 0,
                    }))
                except Exception:
                    pass

        async def emit_turn(turn: TurnRecord) -> None:
            if status_cb:
                try:
                    await status_cb(json.dumps({
                        "type": "think_step",
                        "icon": "🧠",
                        "label": f"{turn.agent} · {self.domain}",
                        "detail": turn.content,
                        "ms": 0,
                    }))
                except Exception:
                    pass

        await emit(f"{self.domain} · {len(agents)} thinkers · {rounds} round(s)")

        for round_num in range(1, rounds + 1):
            await emit(f"{self.domain} round {round_num}/{rounds}")
            # All agents in the round respond concurrently
            round_turns = await asyncio.gather(*[
                agent.respond(topic, round_num, all_turns, self.domain)
                for agent in agents
            ])
            all_turns.extend(round_turns)
            for turn in round_turns:
                await emit_turn(turn)

        # After debate, have each agent update their belief state
        await asyncio.gather(*[
            agent.update_belief(topic, all_turns) for agent in agents
        ])

        # Domain synthesis
        await emit(f"{self.domain} synthesis")
        synthesis, insights, tensions = await self._synthesize(topic, all_turns)

        total_calls = sum(a.call_count for a in agents)
        log.info("Domain %s: %d turns, %d LLM calls", self.domain, len(all_turns), total_calls)

        return DomainResult(
            domain=self.domain,
            agents_used=[s.name for s in specs],
            turns=all_turns,
            synthesis=synthesis,
            key_insights=insights,
            key_tensions=tensions,
            final_beliefs={
                a.spec.name: a.belief.summary() for a in agents
            },
        )

    async def _synthesize(
        self,
        topic: str,
        turns: list[TurnRecord],
    ) -> tuple[list[str], list[str], str]:
        """Domain orchestrator synthesizes the intra-domain conversation."""
        turns_text = "\n\n".join(
            f"**{t.agent} (R{t.round_num}):** {t.content}" for t in turns
        )
        prompt = (
            f"You are the {self.domain.replace('_', ' ').title()} domain orchestrator.\n\n"
            f"**Topic:** {topic}\n\n"
            f"**Discussion:**\n{turns_text[:4000]}\n\n"
            "Synthesise this domain's discussion. Respond ONLY with JSON:\n"
            '{"synthesis": "2-3 sentence summary of what was established",'
            ' "key_insights": ["insight 1", "insight 2", "insight 3"],'
            ' "key_tensions": ["unresolved tension 1", "unresolved tension 2"]}'
        )
        try:
            raw = await self.llm_fn(
                [{"role": "user", "content": prompt}],
                provider=DOMAIN_PROVIDER, max_tokens=500, temperature=0.3,
            )
            m = re.search(r'\{[\s\S]+\}', raw)
            if m:
                d = json.loads(m.group())
                return (
                    d.get("synthesis", ""),
                    d.get("key_insights", []),
                    d.get("key_tensions", []),
                )
        except Exception as exc:
            log.warning("Domain synthesis failed for %s: %s", self.domain, exc)

        return "Synthesis unavailable.", [], []


# ── Emergence Detector ────────────────────────────────────────────────────────

class EmergenceDetector:
    """
    Detects cross-domain synergy using embedding similarity.

    When two agents from different domains produce outputs with high semantic
    similarity on a non-trivial concept, that's an emergence signal — an idea
    that lives at the intersection of domains.

    Uses simple word-overlap Jaccard + concept extraction as a lightweight
    proxy. No external embedding model required (runs on CPU instantly).
    """

    STOP_WORDS = frozenset({
        "the", "a", "an", "is", "are", "was", "were", "be", "been",
        "being", "have", "has", "had", "do", "does", "did", "will",
        "would", "could", "should", "may", "might", "can", "shall",
        "of", "in", "to", "for", "with", "on", "at", "by", "from",
        "as", "into", "about", "that", "this", "these", "those",
        "not", "no", "but", "or", "and", "if", "than", "more",
        "so", "it", "its", "they", "them", "their", "we", "our",
        "you", "your", "i", "my", "me", "he", "she", "his", "her",
    })

    @staticmethod
    def _content_words(text: str) -> set[str]:
        words = set(re.findall(r'[a-z]{3,}', text.lower()))
        return words - EmergenceDetector.STOP_WORDS

    @classmethod
    def jaccard(cls, text_a: str, text_b: str) -> float:
        wa, wb = cls._content_words(text_a), cls._content_words(text_b)
        if not wa or not wb:
            return 0.0
        return len(wa & wb) / len(wa | wb)

    @classmethod
    def detect(
        cls,
        domain_results: list[DomainResult],
        threshold: float = 0.15,
    ) -> list[SynergyEvent]:
        """Scan all cross-domain agent output pairs for synergy signals."""
        events: list[SynergyEvent] = []

        # Collect per-domain agent outputs
        domain_outputs: dict[str, dict[str, str]] = {}
        for dr in domain_results:
            domain_outputs[dr.domain] = {}
            for turn in dr.turns:
                # Concatenate all turns by this agent
                key = turn.agent
                domain_outputs[dr.domain][key] = (
                    domain_outputs[dr.domain].get(key, "") + " " + turn.content
                )

        domains = list(domain_outputs.keys())
        for i, d_a in enumerate(domains):
            for d_b in domains[i + 1:]:
                for agent_a, text_a in domain_outputs[d_a].items():
                    for agent_b, text_b in domain_outputs[d_b].items():
                        sim = cls.jaccard(text_a, text_b)
                        if sim >= threshold:
                            # Extract shared concepts
                            shared = cls._content_words(text_a) & cls._content_words(text_b)
                            # Filter to substantive shared words (>5 chars)
                            concepts = sorted(
                                [w for w in shared if len(w) > 5],
                                key=lambda w: len(w), reverse=True,
                            )[:5]
                            if concepts:
                                events.append(SynergyEvent(
                                    agent_a=agent_a, domain_a=d_a,
                                    agent_b=agent_b, domain_b=d_b,
                                    similarity=sim,
                                    shared_concept=", ".join(concepts),
                                    description=(
                                        f"{agent_a} ({d_a}) and {agent_b} ({d_b}) "
                                        f"converge on: {', '.join(concepts)}"
                                    ),
                                ))

        events.sort(key=lambda e: e.similarity, reverse=True)
        return events


# ── Pantheon Engine (Global Meta-Orchestrator) ────────────────────────────────

class PantheonEngine:
    """
    The full hierarchical multi-domain epistemic simulation engine.

    Architecture:
      1. Detect relevant domains for the topic
      2. Run intra-domain conversations in parallel (MoA Layer 0)
      3. Domain orchestrators synthesise (MoA Layer 1)
      4. Detect cross-domain synergy (emergence detection)
      5. Run bridge conversations between synergistic agents
      6. Global meta-orchestrator produces final synthesis + verdict
    """

    def __init__(self, llm_fn: LLMFn) -> None:
        self.llm_fn = llm_fn

    async def convene(
        self,
        topic: str,
        domains: Optional[list[str]] = None,
        agents_per_domain: int = AGENTS_PER_DOMAIN,
        intra_rounds: int = INTRA_ROUNDS,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> PantheonResult:
        """
        Convene the full council on a topic.

        Args:
            topic:              The question or problem to deliberate.
            domains:            Explicit domain list, or None for auto-detection.
            agents_per_domain:  How many top-ranked thinkers per domain (default 5).
            intra_rounds:       Rounds of intra-domain debate (default 2).
            status_cb:          async fn(json_str) for streaming progress events.
        """
        t0 = time.time()

        async def emit(msg: str) -> None:
            if status_cb:
                try:
                    await status_cb(json.dumps({
                        "type": "think_step", "icon": "🏛️",
                        "label": msg, "detail": "", "ms": 0,
                    }))
                except Exception:
                    pass

        # ── Step 1: Domain selection ──────────────────────────────────────────
        if domains is None:
            domains = detect_relevant_domains(topic)
        # Ensure at least 2 domains for cross-pollination
        if len(domains) < 2:
            all_domains = list(DOMAINS.keys())
            for d in all_domains:
                if d not in domains:
                    domains.append(d)
                if len(domains) >= 2:
                    break

        await emit(f"council · {len(domains)} domains: {', '.join(domains)}")

        # ── Step 2: Run intra-domain conversations in parallel ────────────────
        domain_orchestrators = [
            DomainOrchestrator(d, self.llm_fn) for d in domains
        ]
        domain_results: list[DomainResult] = await asyncio.gather(*[
            orch.run(topic, rounds=intra_rounds,
                     max_agents=agents_per_domain, status_cb=status_cb)
            for orch in domain_orchestrators
        ])

        # ── Step 3: Detect cross-domain emergence ─────────────────────────────
        await emit("emergence detection")
        synergy_events = EmergenceDetector.detect(domain_results)
        if synergy_events:
            await emit(f"{len(synergy_events)} synergy signal(s) detected")

        # ── Step 4: Bridge conversations ──────────────────────────────────────
        bridge_turns: list[TurnRecord] = []
        if synergy_events:
            await emit("cross-domain bridge conversation")
            bridge_turns = await self._run_bridges(
                topic, synergy_events[:3], domain_results, status_cb,
            )

        # ── Step 5: Global synthesis ──────────────────────────────────────────
        await emit("global meta-orchestrator synthesis")
        (
            cross_synthesis,
            emergent_insights,
            verdict,
            confidence,
        ) = await self._global_synthesis(
            topic, domain_results, synergy_events, bridge_turns,
        )

        total_calls = sum(
            sum(1 for _ in dr.turns) + 1  # turns + synthesis
            for dr in domain_results
        ) + len(bridge_turns) + 2  # bridges + global

        duration = time.time() - t0
        await emit(f"council complete · {duration:.1f}s · {total_calls} LLM calls")

        return PantheonResult(
            topic=topic,
            domains_used=domains,
            domain_results=domain_results,
            bridge_conversations=bridge_turns,
            synergy_events=synergy_events,
            cross_domain_synthesis=cross_synthesis,
            emergent_insights=emergent_insights,
            verdict=verdict,
            confidence=confidence,
            duration_sec=duration,
            total_llm_calls=total_calls,
        )

    async def _run_bridges(
        self,
        topic: str,
        events: list[SynergyEvent],
        domain_results: list[DomainResult],
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> list[TurnRecord]:
        """Run bridge conversations between agents flagged by emergence detector."""
        bridge_turns: list[TurnRecord] = []

        # Build lookup of domain syntheses
        domain_synth = {dr.domain: dr.synthesis for dr in domain_results}

        for event in events:
            a_spec = PERSONAS.get(event.agent_a)
            b_spec = PERSONAS.get(event.agent_b)
            if not a_spec or not b_spec:
                continue

            a_runner = AgentRunner(a_spec, self.llm_fn)
            b_runner = AgentRunner(b_spec, self.llm_fn)

            # Give each agent their domain's synthesis as context
            bridge_context = (
                f"Your domain ({event.domain_a}) concluded: "
                f"{domain_synth.get(event.domain_a, 'N/A')[:300]}\n\n"
                f"Another domain ({event.domain_b}) concluded: "
                f"{domain_synth.get(event.domain_b, 'N/A')[:300]}\n\n"
                f"Shared concepts detected: {event.shared_concept}\n\n"
                f"Topic: {topic}"
            )

            # Agent A opens
            turn_a = await self._bridge_turn(
                a_runner, topic, bridge_context, [], event.domain_a,
                f"You have been brought into dialogue with {b_spec.name} "
                f"from {event.domain_b}. Address the shared concepts "
                f"({event.shared_concept}) from YOUR intellectual framework."
            )
            bridge_turns.append(turn_a)
            if status_cb:
                try:
                    await status_cb(json.dumps({
                        "type": "think_step",
                        "icon": "🌉",
                        "label": f"{turn_a.agent} bridge",
                        "detail": turn_a.content,
                        "ms": 0,
                    }))
                except Exception:
                    pass

            # Agent B responds
            turn_b = await self._bridge_turn(
                b_runner, topic, bridge_context, [turn_a], event.domain_b,
                f"Respond to {a_spec.name}'s point. Where do your frameworks "
                "connect? Where do they diverge? What does this intersection reveal?"
            )
            bridge_turns.append(turn_b)
            if status_cb:
                try:
                    await status_cb(json.dumps({
                        "type": "think_step",
                        "icon": "🌉",
                        "label": f"{turn_b.agent} bridge",
                        "detail": turn_b.content,
                        "ms": 0,
                    }))
                except Exception:
                    pass

        return bridge_turns

    async def _bridge_turn(
        self,
        agent: AgentRunner,
        topic: str,
        context: str,
        prior: list[TurnRecord],
        domain: str,
        instruction: str,
    ) -> TurnRecord:
        """Generate one bridge conversation turn."""
        persona_prompt = build_persona_prompt(agent.spec)
        context_str = "\n\n".join(
            f"[{t.agent}]: {t.content[:300]}" for t in prior
        )
        user_msg = (
            f"**Cross-Domain Bridge Dialogue**\n\n"
            f"{context}\n\n"
            + (f"**Prior:**\n{context_str}\n\n" if context_str else "")
            + f"**Instruction:** {instruction}\n\n"
            "Respond in ≤200 words. Stay fully in character."
        )
        try:
            content = await self.llm_fn(
                [
                    {"role": "system", "content": persona_prompt},
                    {"role": "user", "content": user_msg},
                ],
                provider=DOMAIN_PROVIDER,  # upgrade for bridge conversations
                max_tokens=350,
                temperature=0.75,
            )
        except Exception as exc:
            content = f"[Bridge response unavailable: {exc}]"

        return TurnRecord(
            agent=agent.spec.name, domain=domain,
            round_num=0, content=content.strip(),
        )

    async def _global_synthesis(
        self,
        topic: str,
        domain_results: list[DomainResult],
        synergy_events: list[SynergyEvent],
        bridge_turns: list[TurnRecord],
    ) -> tuple[str, list[str], str, float]:
        """Global meta-orchestrator: synthesise all domain results + bridges."""
        # Build the global prompt
        domain_sections = []
        for dr in domain_results:
            agents_str = ", ".join(dr.agents_used)
            insights_str = "; ".join(dr.key_insights[:3]) if dr.key_insights else "none"
            tensions_str = "; ".join(dr.key_tensions[:2]) if dr.key_tensions else "none"
            domain_sections.append(
                f"**{dr.domain.replace('_', ' ').title()}** ({agents_str})\n"
                f"Synthesis: {dr.synthesis[:400]}\n"
                f"Key insights: {insights_str}\n"
                f"Tensions: {tensions_str}"
            )
        domains_text = "\n\n".join(domain_sections)

        synergy_text = ""
        if synergy_events:
            synergy_lines = [
                f"- {e.description} (similarity: {e.similarity:.2f})"
                for e in synergy_events[:5]
            ]
            synergy_text = "\n**Cross-domain synergy signals:**\n" + "\n".join(synergy_lines)

        bridge_text = ""
        if bridge_turns:
            bridge_lines = [
                f"[{t.agent} ({t.domain})]: {t.content[:300]}"
                for t in bridge_turns
            ]
            bridge_text = "\n\n**Bridge conversations:**\n" + "\n\n".join(bridge_lines)

        prompt = (
            "You are the Global Meta-Orchestrator of a multi-domain council of "
            "history's greatest thinkers.\n\n"
            f"**Topic:** {topic}\n\n"
            f"**Domain Results:**\n{domains_text}\n"
            f"{synergy_text}\n"
            f"{bridge_text}\n\n"
            "Your task:\n"
            "1. Synthesise ALL domain results into a unified analysis.\n"
            "2. Identify EMERGENT insights — ideas that NO single domain "
            "produced alone, but only arise from the interaction between domains.\n"
            "3. Give a concrete verdict or answer to the original question.\n"
            "4. Rate confidence (0.0–1.0).\n\n"
            "Respond ONLY with this JSON:\n"
            '{"cross_domain_synthesis": "3-5 sentence synthesis",'
            ' "emergent_insights": ["insight only from domain interaction", ...],'
            ' "verdict": "concrete answer in 2-3 sentences",'
            ' "confidence": 0.75}'
        )

        # Try multiple providers for global synthesis — it's a single critical call
        synthesis_providers = [GLOBAL_PROVIDER, DOMAIN_PROVIDER, "gemma3_27b", "gemma3_12b"]
        for prov in synthesis_providers:
            try:
                raw = await self.llm_fn(
                    [{"role": "user", "content": prompt}],
                    provider=prov, max_tokens=800, temperature=0.3,
                )
                # Extract JSON — try multiple patterns (model may wrap in markdown)
                for pattern in [
                    r'```json\s*([\s\S]+?)\s*```',   # markdown code block
                    r'```\s*([\s\S]+?)\s*```',         # generic code block
                    r'\{[\s\S]*"verdict"[\s\S]*\}',    # must contain verdict key
                    r'\{[\s\S]+\}',                     # any JSON object
                ]:
                    m = re.search(pattern, raw)
                    if m:
                        try:
                            blob = m.group(1) if m.lastindex else m.group()
                            d = json.loads(blob)
                            if d.get("verdict"):
                                return (
                                    d.get("cross_domain_synthesis", ""),
                                    d.get("emergent_insights", []),
                                    d.get("verdict", ""),
                                    float(d.get("confidence", 0.6)),
                                )
                        except (json.JSONDecodeError, TypeError):
                            continue
                log.debug("Global synthesis from %s: no valid JSON — raw: %s", prov, raw[:200])
            except Exception as exc:
                log.warning("Global synthesis failed (%s): %s", prov, exc)
                continue

        # Final fallback: ask for plain text verdict
        try:
            plain = await self.llm_fn(
                [{"role": "user", "content":
                  f"In 3 clear sentences, what does a council of expert thinkers conclude about: {topic}\n\n"
                  f"Domain summaries:\n{domains_text[:2000]}"}],
                provider=DOMAIN_PROVIDER, max_tokens=300, temperature=0.3,
            )
            verdict = plain.strip()
            return verdict, [], verdict, 0.55
        except Exception:
            return "Cross-domain analysis complete.", [], "The council reached no unanimous verdict — see domain findings.", 0.4


# ── Report Formatter ──────────────────────────────────────────────────────────

def format_report(result: PantheonResult) -> str:
    """
    Format a PantheonResult.

    Embeds a <!--COUNCIL_JSON{...}COUNCIL_JSON--> block so the web UI
    can render a structured card view, then appends readable markdown
    as fallback for copy/export.
    """
    # ── Build structured data for rich UI rendering ─────────────────────────
    domain_data = []
    for dr in result.domain_results:
        thinkers = []
        seen: set[str] = set()
        for t in dr.turns:
            if t.agent not in seen:
                seen.add(t.agent)
                thinkers.append({"name": t.agent, "content": t.content, "round": t.round_num})
        domain_data.append({
            "domain": dr.domain,
            "thinkers": thinkers,
            "synthesis": dr.synthesis,
            "key_insights": dr.key_insights[:4],
            "key_tensions": dr.key_tensions[:2],
            "final_beliefs": dr.final_beliefs,
        })

    synergy_data = [
        {
            "agent_a": e.agent_a, "domain_a": e.domain_a,
            "agent_b": e.agent_b, "domain_b": e.domain_b,
            "shared_concept": e.shared_concept,
            "description": e.description,
        }
        for e in result.synergy_events
    ]

    bridge_data = [
        {"agent": t.agent, "domain": t.domain, "content": t.content}
        for t in result.bridge_conversations
    ]

    council_payload = {
        "topic": result.topic,
        "domains": result.domains_used,
        "domain_results": domain_data,
        "synergy_events": synergy_data,
        "bridge_conversations": bridge_data,
        "emergent_insights": result.emergent_insights,
        "cross_domain_synthesis": result.cross_domain_synthesis,
        "verdict": result.verdict,
        "confidence": result.confidence,
        "duration_sec": round(result.duration_sec, 1),
        "total_llm_calls": result.total_llm_calls,
    }

    json_block = f"<!--COUNCIL_JSON{json.dumps(council_payload, ensure_ascii=False)}COUNCIL_JSON-->"

    # ── Markdown fallback (used for copy/export) ─────────────────────────────
    lines = [
        f"# 🏛️ Council of Minds — {result.topic}",
        f"*{len(result.domains_used)} domains · {result.total_llm_calls} LLM calls · {result.duration_sec:.1f}s*",
        "",
        f"**Verdict:** {result.verdict}",
        f"**Confidence:** {result.confidence:.0%}",
        "",
    ]

    if result.emergent_insights:
        lines.append("**Emergent Insights:**")
        for ins in result.emergent_insights:
            lines.append(f"- {ins}")
        lines.append("")

    if result.cross_domain_synthesis:
        lines.append(f"**Synthesis:** {result.cross_domain_synthesis}")
        lines.append("")

    for dr in result.domain_results:
        lines.append(f"## {dr.domain.replace('_', ' ').title()}")
        lines.append(f"*Thinkers: {', '.join(dr.agents_used)}*")
        lines.append("")
        seen: set[str] = set()
        for t in dr.turns:
            if t.agent not in seen:
                seen.add(t.agent)
                lines.append(f"**{t.agent}:** {t.content}")
                lines.append("")
        if dr.synthesis:
            lines.append(f"*Domain synthesis: {dr.synthesis}*")
            lines.append("")

    markdown_body = "\n".join(lines)

    return f"{json_block}\n\n{markdown_body}"


# ── Singleton accessor ────────────────────────────────────────────────────────

_engine: Optional[PantheonEngine] = None

def get_pantheon_engine(llm_fn: LLMFn) -> PantheonEngine:
    global _engine
    if _engine is None:
        _engine = PantheonEngine(llm_fn)
    return _engine
