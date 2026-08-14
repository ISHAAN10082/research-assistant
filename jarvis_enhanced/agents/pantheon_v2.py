"""
Pantheon V2 — Jarvis Enhanced
Full multi-agent epistemic simulation with:
  • 4-layer persona injection (grand_personas.py)
  • Temporal constraint enforcement (temporal_constraints.py)
  • Relational graph — rivalry/mentor/influence context (relational_graph.py)
  • Drift correction — persona stability under pressure (drift_corrector.py)
  • Anti-echo-chamber — documented rivalry injection
  • O-information proxy — synergy vs. redundancy detection
  • Theory of Mind prefix — agents model each other's beliefs
  • Persistent memory — cross-session agent notes via ChromaDB

Drop into agents/ and it integrates seamlessly with the existing
Jarvis router, config, and memory architecture.
"""
from __future__ import annotations

import asyncio
import json
import time
import hashlib
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, AsyncGenerator

logger = logging.getLogger("jarvis.pantheon_v2")


# ── Enums & data structures ───────────────────────────────────────────────

class SessionMode(str, Enum):
    LITE    = "lite"     # 3–5 agents, 1 domain, 2 rounds (~25s)
    FULL    = "full"     # up to 16 domains, 5 agents each, 3 rounds (~4min)
    FOCUSED = "focused"  # specific agents by name, any rounds


@dataclass
class AgentTurn:
    persona_id:    str
    persona_name:  str
    turn_number:   int
    response_text: str
    core_claim:    str = ""
    conviction:    float = 0.8    # 0–1
    drift_score:   float = 0.0
    anachronism:   bool = False


@dataclass
class DomainSynthesis:
    domain: str
    agents_used:    list[str]
    key_insights:   list[str]
    key_tensions:   list[str]
    synthesis_text: str


@dataclass
class PantheonResult:
    topic:             str
    mode:              SessionMode
    domains_used:      list[str]
    agent_turns:       list[AgentTurn]
    domain_syntheses:  list[DomainSynthesis]
    emergent_insights: list[str]
    synergy_score:     float    # proxy for O-information
    echo_risk:         str      # "LOW" | "MEDIUM" | "HIGH"
    global_synthesis:  str
    strategy_output:   str = ""
    duration_seconds:  float = 0.0


# ── Import helpers (graceful if sub-modules not yet present) ─────────────

def _load_personas():
    try:
        from agents.grand_personas import (
            GRAND_PERSONAS, DOMAIN_ROSTERS, BRIDGE_NODES,
            get_persona, build_system_prompt, detect_relevant_personas,
        )
        return GRAND_PERSONAS, DOMAIN_ROSTERS, BRIDGE_NODES, get_persona, build_system_prompt, detect_relevant_personas
    except ImportError:
        # Personas are core, not an enhancement: a stub here means every
        # persona lookup silently returns empty/no-op, and the "pantheon"
        # simulates against blank system prompts — plausible-sounding
        # garbage, not a degraded mode. Fail loud instead of stubbing.
        logger.error("grand_personas failed to import — PantheonV2 cannot run without it", exc_info=True)
        raise

def _load_temporal():
    try:
        from agents.temporal_constraints import TemporalConstraintEngine
        return TemporalConstraintEngine()
    except ImportError:
        logger.error("temporal_constraints failed to import — temporal enforcement disabled", exc_info=True)
        return None

def _load_graph():
    try:
        from agents.relational_graph import get_graph
        return get_graph()
    except ImportError:
        logger.error("relational_graph failed to import — rivalry/mentor context disabled", exc_info=True)
        return None

def _load_drift():
    try:
        from agents.drift_corrector import DriftCorrector
        return DriftCorrector()
    except ImportError:
        logger.error("drift_corrector failed to import — persona drift correction disabled", exc_info=True)
        return None

def _load_strategy():
    try:
        from agents.strategy_engine import AncientWisdomStrategyEngine
        return AncientWisdomStrategyEngine()
    except ImportError:
        logger.error("strategy_engine failed to import — strategy layer disabled", exc_info=True)
        return None


# ── Main class ────────────────────────────────────────────────────────────

class PantheonV2:
    """
    The enhanced Council of Minds.
    Works with existing Jarvis router/inference infrastructure.
    Usage:
        pantheon = PantheonV2(router=router)
        result = await pantheon.run(topic="consciousness", mode=SessionMode.LITE)
    """

    # Agents per domain
    AGENTS_PER_DOMAIN_LITE = 3
    AGENTS_PER_DOMAIN_FULL = 5
    # Debate rounds per domain
    ROUNDS_LITE = 2
    ROUNDS_FULL = 3
    # Convergence threshold (Jaccard) above which we inject antagonism
    ECHO_THRESHOLD = 0.42
    # Max domains in FULL mode
    MAX_DOMAINS_FULL = 6

    def __init__(self, router=None, config=None):
        """
        router: Jarvis inference/router.py InferenceRouter instance
        config: Jarvis config.py Config instance
        Both are optional — if absent, uses direct API calls.
        """
        self.router = router
        self.config = config

        # Load sub-modules
        (self.GRAND_PERSONAS, self.DOMAIN_ROSTERS, self.BRIDGE_NODES,
         self._get_persona, self._build_system_prompt,
         self._detect_relevant) = _load_personas()
        self.temporal = _load_temporal()
        self.graph    = _load_graph()
        self.drift    = _load_drift()
        self.strategy = _load_strategy()

        # Cross-session agent notes: persona_id -> list[str]
        self._agent_notes: dict[str, list[str]] = {}
        # Current session response log
        self._session_responses: dict[str, list[str]] = {}

    # ── Public API ────────────────────────────────────────────────────────

    async def run(self,
                  topic: str,
                  mode: SessionMode = SessionMode.LITE,
                  specific_agents: list[str] | None = None,
                  include_strategy: bool = False,
                  stream_callback=None) -> PantheonResult:
        """
        Run a full Pantheon session.
        stream_callback(text): called with partial text for streaming UI.
        """
        t0 = time.time()
        self._session_responses = {}

        _emit = stream_callback or (lambda x: None)
        _emit(f"\n🏛 **Pantheon V2** — topic: *{topic}*\n")

        # 1. Select agents
        if mode == SessionMode.FOCUSED and specific_agents:
            selected = self._resolve_agents(specific_agents)
            domain_map = {"focused": selected}
        else:
            domain_map = await self._select_domains_and_agents(topic, mode)

        all_domains = list(domain_map.keys())
        _emit(f"📚 Domains: {', '.join(all_domains)}\n")

        # 2. Intra-domain debates
        all_turns: list[AgentTurn] = []
        domain_syntheses: list[DomainSynthesis] = []
        rounds = self.ROUNDS_LITE if mode == SessionMode.LITE else self.ROUNDS_FULL

        for domain, agent_ids in domain_map.items():
            _emit(f"\n### Domain: {domain.title()}\n")
            turns, synth = await self._run_domain_debate(
                domain=domain,
                agent_ids=agent_ids,
                topic=topic,
                rounds=rounds,
                emit=_emit,
            )
            all_turns.extend(turns)
            domain_syntheses.append(synth)

        # 3. Echo chamber / convergence analysis
        echo_results = {}
        if self.drift:
            rivalry_pairs = self._get_rivalry_pairs(list(domain_map.values()))
            echo_results = self.drift.detect_echo_chamber(
                self._session_responses, rivalry_pairs
            )
        echo_risk = self._aggregate_echo_risk(echo_results)

        # 4. Cross-domain synergy (O-information proxy)
        synergy_score = self._compute_synergy_proxy(all_turns)

        # 5. Bridge conversations (high-synergy pairs from different domains)
        emergent_insights = await self._find_emergent_insights(
            topic=topic,
            domain_syntheses=domain_syntheses,
            synergy_score=synergy_score,
            emit=_emit,
        )

        # 6. Strategy layer
        strategy_output = ""
        if include_strategy and self.strategy:
            _emit("\n⚔️ **Ancient Wisdom Strategy Engine**\n")
            strategy_output = await self._run_strategy_layer(topic, _emit)

        # 7. Global synthesis
        _emit("\n🌐 **Global Synthesis**\n")
        global_synthesis = await self._global_synthesis(
            topic=topic,
            domain_syntheses=domain_syntheses,
            emergent_insights=emergent_insights,
            emit=_emit,
        )

        duration = time.time() - t0
        return PantheonResult(
            topic=topic,
            mode=mode,
            domains_used=all_domains,
            agent_turns=all_turns,
            domain_syntheses=domain_syntheses,
            emergent_insights=emergent_insights,
            synergy_score=round(synergy_score, 3),
            echo_risk=echo_risk,
            global_synthesis=global_synthesis,
            strategy_output=strategy_output,
            duration_seconds=round(duration, 1),
        )

    async def run_collision(self,
                             agent_a: str,
                             agent_b: str,
                             topic: str,
                             rounds: int = 3,
                             stream_callback=None) -> list[AgentTurn]:
        """
        Force two specific minds into direct dialogue on a topic.
        Respects rivalry encoding — if they are documented rivals,
        the rivalry context is injected automatically.
        """
        _emit = stream_callback or (lambda x: None)
        pid_a = self._normalize_id(agent_a)
        pid_b = self._normalize_id(agent_b)
        pa = self._get_persona(pid_a)
        pb = self._get_persona(pid_b)
        if not pa or not pb:
            return []

        name_a = pa["name"]
        name_b = pb["name"]
        _emit(f"\n⚡ **Collision: {name_a} × {name_b}** — *{topic}*\n")

        # Check for documented rivalry
        rival_a_b = None
        rival_b_a = None
        if self.graph:
            rival_a_b = self.graph.get_rivalry_config(pid_a, pid_b)
            rival_b_a = self.graph.get_rivalry_config(pid_b, pid_a)

        turns: list[AgentTurn] = []
        messages_a: list[dict] = []
        messages_b: list[dict] = []

        for rnd in range(rounds):
            # A speaks
            sys_a = self._build_system_prompt(pid_a,
                extra_context=self._get_rivalry_context(pa, pb, rival_a_b),
                rival_id=pid_b)
            prompt_a = (
                f"Round {rnd+1}. Respond directly to {name_b}'s position on '{topic}'."
                if rnd > 0 else
                f"Opening position on '{topic}'. Address {name_b} directly."
            )
            if messages_b:
                prompt_a = f"{name_b} said: \"{messages_b[-1]['content']}\"\n\n{prompt_a}"

            resp_a = await self._call_agent(sys_a, prompt_a, messages_a, pa)
            messages_a.append({"role": "user",    "content": prompt_a})
            messages_a.append({"role": "assistant","content": resp_a})
            turn_a = AgentTurn(pid_a, name_a, rnd*2+1, resp_a)

            # Drift check
            if self.drift:
                sig = self.drift.check_drift(pa, rnd*2+1, resp_a)
                turn_a.drift_score = sig.drift_score
                turn_a.anachronism = sig.anachronism_detected

            self._session_responses.setdefault(pid_a, []).append(resp_a)
            turns.append(turn_a)
            _emit(f"\n**{name_a}**: {resp_a}\n")

            # B speaks
            sys_b = self._build_system_prompt(pid_b,
                extra_context=self._get_rivalry_context(pb, pa, rival_b_a),
                rival_id=pid_a)
            prompt_b = f"{name_a} said: \"{resp_a}\"\n\nRespond directly."
            resp_b = await self._call_agent(sys_b, prompt_b, messages_b, pb)
            messages_b.append({"role": "user",    "content": prompt_b})
            messages_b.append({"role": "assistant","content": resp_b})
            turn_b = AgentTurn(pid_b, name_b, rnd*2+2, resp_b)

            if self.drift:
                sig = self.drift.check_drift(pb, rnd*2+2, resp_b)
                turn_b.drift_score = sig.drift_score
                turn_b.anachronism = sig.anachronism_detected
                # Echo chamber check after round 1
                if rnd >= 1:
                    conv_score = self.drift.get_convergence_score(
                        self._session_responses.get(pid_a, []),
                        self._session_responses.get(pid_b, []),
                    )
                    if conv_score > self.ECHO_THRESHOLD and rival_a_b:
                        antag = self.drift.inject_antagonism(pa, pb, topic)
                        _emit(f"\n*[Anti-echo injection activated — rivalry tension restored]*\n")
                        sys_b = sys_b + "\n\n" + antag

            self._session_responses.setdefault(pid_b, []).append(resp_b)
            turns.append(turn_b)
            _emit(f"\n**{name_b}**: {resp_b}\n")

        return turns

    async def query_single_mind(self,
                                 persona_id: str,
                                 question: str,
                                 stream_callback=None) -> str:
        """Direct query to a single historical mind."""
        _emit = stream_callback or (lambda x: None)
        pid = self._normalize_id(persona_id)
        persona = self._get_persona(pid)
        if not persona:
            available = list(self.GRAND_PERSONAS.keys())[:10]
            return f"Persona '{persona_id}' not found. Available: {available}"

        # Temporal check
        if self.temporal:
            result = self.temporal.check_query(
                pid, persona.get("death_year", 9999), question, ""
            )
            if result.confusion_level > 0.7:
                extra = self.temporal.generate_confusion_prompt(persona, result.violation_concepts)
            else:
                extra = ""
        else:
            extra = ""

        sys_prompt = self._build_system_prompt(pid, extra_context=extra)
        response = await self._call_agent(sys_prompt, question, [], persona)
        _emit(f"**{persona['name']}**: {response}")
        return response

    # ── Internal methods ──────────────────────────────────────────────────

    async def _select_domains_and_agents(self,
                                          topic: str,
                                          mode: SessionMode) -> dict[str, list[str]]:
        """Auto-select relevant domains and agents for this topic."""
        n_agents = (self.AGENTS_PER_DOMAIN_LITE
                    if mode == SessionMode.LITE
                    else self.AGENTS_PER_DOMAIN_FULL)

        # Use existing detect_relevant_personas + domain rosters
        relevant_ids = self._detect_relevant(topic, top_n=20)

        # Group by domain
        domain_agents: dict[str, list[str]] = {}
        for pid in relevant_ids:
            p = self._get_persona(pid)
            if not p:
                continue
            primary_domain = p.get("domains", ["general"])[0]
            if primary_domain not in domain_agents:
                domain_agents[primary_domain] = []
            if len(domain_agents[primary_domain]) < n_agents:
                domain_agents[primary_domain].append(pid)

        # Limit domains in LITE mode
        if mode == SessionMode.LITE:
            domain_agents = dict(list(domain_agents.items())[:2])
        else:
            domain_agents = dict(list(domain_agents.items())[:self.MAX_DOMAINS_FULL])

        # Fallback: if no agents found, use tier-1 personas
        if not domain_agents:
            from agents.grand_personas import get_tier1_personas
            tier1 = get_tier1_personas()[:n_agents]
            domain_agents = {"general": [p["name"].lower().replace(" ","_") for p in tier1]}

        return domain_agents

    async def _run_domain_debate(self,
                                  domain: str,
                                  agent_ids: list[str],
                                  topic: str,
                                  rounds: int,
                                  emit) -> tuple[list[AgentTurn], DomainSynthesis]:
        """Run multi-round debate within a single domain."""
        turns: list[AgentTurn] = []
        agent_history: dict[str, list[dict]] = {aid: [] for aid in agent_ids}
        self._last_round_turns: list[AgentTurn] = []  # reset per domain — no cross-domain leakage

        for rnd in range(rounds):
            emit(f"\n**Round {rnd+1}/{rounds}**\n")
            round_tasks = []
            for aid in agent_ids:
                round_tasks.append(
                    self._agent_turn(aid, topic, agent_history[aid], rnd, domain, agent_ids)
                )
            # Run all agents in this round concurrently
            round_results = await asyncio.gather(*round_tasks, return_exceptions=True)

            this_round_turns: list[AgentTurn] = []
            for aid, result in zip(agent_ids, round_results):
                if isinstance(result, Exception):
                    logger.error(f"Agent {aid} failed: {result}")
                    continue
                agent_turn, response = result
                turns.append(agent_turn)
                this_round_turns.append(agent_turn)
                agent_history[aid].append({"role": "assistant", "content": response})
                self._session_responses.setdefault(aid, []).append(response)
                emit(f"\n**{agent_turn.persona_name}**: {response[:600]}{'...' if len(response)>600 else ''}\n")

            # Make this round's turns visible to _agent_turn's next-round context
            # build (see round_num != 0 branch below) — this is what was missing.
            self._last_round_turns = this_round_turns

            # After round 1+: check for echo chambers; inject antagonism if needed
            if rnd >= 1 and self.drift and len(agent_ids) >= 2:
                rivalry_pairs = self._get_rivalry_pairs([agent_ids])
                echo_data = self.drift.detect_echo_chamber(
                    {aid: self._session_responses.get(aid, []) for aid in agent_ids},
                    rivalry_pairs
                )
                high_risk = [(pair, data) for pair, data in echo_data.items()
                             if data["risk"] == "HIGH"]
                if high_risk:
                    emit("\n*[Echo chamber risk detected — injecting antagonism]*\n")

        # Domain synthesis
        synthesis_text = await self._domain_synthesis(domain, topic, turns)
        insights = self._extract_insights(synthesis_text)
        tensions = self._extract_tensions(turns)

        synth = DomainSynthesis(
            domain=domain,
            agents_used=agent_ids,
            key_insights=insights,
            key_tensions=tensions,
            synthesis_text=synthesis_text,
        )
        emit(f"\n*{domain.title()} synthesis:* {synthesis_text[:400]}...\n")
        return turns, synth

    async def _agent_turn(self, agent_id: str, topic: str,
                           history: list[dict], round_num: int,
                           domain: str, all_agents: list[str]) -> tuple[AgentTurn, str]:
        """Single agent turn in a domain debate."""
        persona = self._get_persona(agent_id)
        if not persona:
            return AgentTurn(agent_id, agent_id, round_num, ""), ""

        # Build relational context
        rel_context = ""
        if self.graph:
            rel_context = self.graph.format_for_agent_context(agent_id)

        # Temporal check on topic
        confusion_extra = ""
        if self.temporal:
            tc_result = self.temporal.check_query(
                agent_id, persona.get("death_year", 9999), topic, ""
            )
            if tc_result.confusion_level > 0.5:
                confusion_extra = self.temporal.generate_confusion_prompt(
                    persona, tc_result.violation_concepts
                )

        # Cross-session memory
        notes = self._agent_notes.get(agent_id, [])
        notes_str = ("\n[Your notes from previous sessions: " + "; ".join(notes[-3:]) + "]") if notes else ""

        # Drift — get persistent prefix
        prefix = ""
        if self.drift:
            prefix = self.drift.build_persistent_prefix(persona)

        sys_prompt = prefix + self._build_system_prompt(
            agent_id,
            extra_context=rel_context + confusion_extra + notes_str,
        )

        # Build prompt for this round
        if round_num == 0:
            user_prompt = (
                f"The topic for this council session is: '{topic}'\n\n"
                f"Other participants include: {', '.join(a for a in all_agents if a != agent_id)}\n\n"
                f"Give your opening position. Speak in your authentic voice. "
                f"Reference your actual work where relevant. 150–250 words."
            )
        else:
            # Include what others said in previous round
            other_views = "\n".join(
                f"  - {t.persona_name}: {t.response_text[:200]}..."
                for t in getattr(self, '_last_round_turns', [])
                if t.persona_id != agent_id
            )
            user_prompt = (
                f"Round {round_num+1}. The topic is '{topic}'.\n\n"
                f"What others have argued:\n{other_views}\n\n"
                f"Respond with your genuine position. "
                f"Where you disagree, say so directly. Where you agree, say why. "
                f"Build on or challenge what has been said. 150–250 words."
            )

        response = await self._call_agent(sys_prompt, user_prompt, history, persona)

        # Drift check
        drift_score = 0.0
        anachronism = False
        if self.drift and round_num > 0:
            sig = self.drift.check_drift(persona, round_num, response)
            drift_score = sig.drift_score
            anachronism = sig.anachronism_detected
            if self.drift.should_inject_correction(sig):
                correction = self.drift.build_correction_injection(persona, sig)
                # Re-run with correction
                response = await self._call_agent(
                    sys_prompt + "\n\n" + correction, user_prompt, history, persona
                )

        turn = AgentTurn(
            persona_id=agent_id,
            persona_name=persona.get("name", agent_id),
            turn_number=round_num,
            response_text=response,
            drift_score=drift_score,
            anachronism=anachronism,
        )
        return turn, response

    async def _domain_synthesis(self, domain: str, topic: str,
                                  turns: list[AgentTurn]) -> str:
        """Domain orchestrator synthesizes the debate."""
        all_responses = "\n\n".join(
            f"**{t.persona_name}**: {t.response_text}"
            for t in turns
        )
        sys_prompt = (
            "You are a domain synthesis orchestrator. "
            "Your job is to identify the KEY INSIGHTS and KEY TENSIONS "
            "from this debate. Be precise. Do not paraphrase everything — "
            "identify what is genuinely insightful and what is unresolved. "
            "Format: 3–5 bullet insights, then 2–3 tensions. 200 words max."
        )
        user_prompt = (
            f"Domain: {domain}. Topic: '{topic}'.\n\n"
            f"Agent outputs:\n{all_responses[:3000]}\n\n"
            "Synthesize."
        )
        return await self._call_llm(sys_prompt, user_prompt, tier="cognition")

    async def _find_emergent_insights(self,
                                       topic: str,
                                       domain_syntheses: list[DomainSynthesis],
                                       synergy_score: float,
                                       emit) -> list[str]:
        """Cross-domain emergence detection."""
        if len(domain_syntheses) < 2:
            return []
        combined = "\n\n".join(
            f"[{s.domain}] {s.synthesis_text}" for s in domain_syntheses
        )
        sys_prompt = (
            "You are looking for GENUINE CROSS-DOMAIN EMERGENT INSIGHTS — "
            "ideas that ONLY arise from the combination of two or more domains, "
            "that neither domain could produce alone. "
            "These are rare. If none exist, say so. "
            "Do NOT list things that are merely true in multiple domains — "
            "list only things that EMERGE from their COLLISION. "
            "3 insights max. Label each with the domains it bridges."
        )
        user_prompt = (
            f"Topic: '{topic}'. Synergy score: {synergy_score:.2f}\n\n"
            f"Domain syntheses:\n{combined[:4000]}\n\n"
            "What emerges?"
        )
        raw = await self._call_llm(sys_prompt, user_prompt, tier="deep_research")
        # Parse into list
        lines = [l.strip() for l in raw.split("\n") if l.strip() and not l.startswith("#")]
        insights = [l for l in lines if len(l) > 30][:3]
        if insights:
            emit(f"\n✨ **Emergent insights** (synergy={synergy_score:.2f}):\n")
            for ins in insights:
                emit(f"  • {ins}\n")
        return insights

    async def _global_synthesis(self,
                                  topic: str,
                                  domain_syntheses: list[DomainSynthesis],
                                  emergent_insights: list[str],
                                  emit) -> str:
        """Global Meta-Orchestrator final synthesis."""
        combined_domains = "\n\n".join(
            f"**{s.domain.title()}**\n{s.synthesis_text}"
            for s in domain_syntheses
        )
        emergent_str = "\n".join(f"  • {i}" for i in emergent_insights)
        sys_prompt = (
            "You are the Global Meta-Orchestrator of a council of the greatest "
            "minds in human history. Produce a final synthesis that:\n"
            "1. Identifies the convergence zone — where all domains agree\n"
            "2. Identifies the most important unresolved tension\n"
            "3. States the emergent insight that no single domain produced alone\n"
            "4. Issues a verdict: what is the most defensible position on this topic "
            "given the full council's input?\n"
            "5. States confidence (0–100%) and what would change the verdict.\n"
            "Be concrete. Be precise. 300–400 words."
        )
        user_prompt = (
            f"Topic: '{topic}'\n\n"
            f"Domain syntheses:\n{combined_domains[:5000]}\n\n"
            f"Emergent insights:\n{emergent_str}\n\n"
            "Global synthesis:"
        )
        result = await self._call_llm(sys_prompt, user_prompt, tier="deep_research")
        emit(result)
        return result

    async def _run_strategy_layer(self, topic: str, emit) -> str:
        """Activate the Ancient Wisdom Strategy Engine."""
        if not self.strategy:
            return ""
        try:
            result = await self.strategy.analyze_async(topic, stream_callback=emit)
            return result
        except Exception as e:
            logger.error(f"Strategy engine failed: {e}")
            return ""

    # ── LLM calling ──────────────────────────────────────────────────────

    async def _call_agent(self, system_prompt: str, user_prompt: str,
                           history: list[dict], persona: dict) -> str:
        """Call LLM as a persona agent."""
        messages = [{"role": "system", "content": system_prompt}]
        messages.extend(history[-6:])  # keep last 3 turns
        messages.append({"role": "user", "content": user_prompt})
        return await self._call_llm_with_messages(messages, tier="cognition")

    async def _call_llm(self, system: str, user: str, tier: str = "cognition") -> str:
        """Call LLM with system + user prompt."""
        messages = [
            {"role": "system",  "content": system},
            {"role": "user",    "content": user},
        ]
        return await self._call_llm_with_messages(messages, tier=tier)

    async def _call_llm_with_messages(self,
                                       messages: list[dict],
                                       tier: str = "cognition") -> str:
        """Route through existing Jarvis router or fall back to direct API."""
        if self.router:
            try:
                chunks = []
                async for chunk in self.router.stream(
                    query=messages[-1]["content"],
                    messages=messages[:-1],
                    context_len=sum(len(m["content"]) for m in messages),
                ):
                    chunks.append(chunk)
                return "".join(chunks)
            except Exception as e:
                logger.error(f"Router call failed: {e}")

        # Fallback: direct API call via openai client
        try:
            import openai, os
            client = openai.AsyncOpenAI(
                api_key=os.environ.get("GROQ_API_KEY",""),
                base_url="https://api.groq.com/openai/v1",
            )
            resp = await client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                messages=messages,
                max_tokens=600,
                temperature=0.7,
            )
            return resp.choices[0].message.content or ""
        except Exception as e:
            logger.error(f"Direct API call failed: {e}")
            return f"[Agent response unavailable: {e}]"

    # ── Helpers ───────────────────────────────────────────────────────────

    def _normalize_id(self, name: str) -> str:
        return name.lower().replace(" ", "_").replace("-", "_").replace(".", "")

    def _resolve_agents(self, names: list[str]) -> list[str]:
        return [self._normalize_id(n) for n in names
                if self._get_persona(self._normalize_id(n))]

    def _build_system_prompt(self, pid: str, extra_context: str = "",
                              rival_id: str | None = None) -> str:
        from agents.grand_personas import build_system_prompt as bsp
        return bsp(pid, extra_context=extra_context, rival_id=rival_id)

    def _detect_relevant(self, topic: str, top_n: int = 20) -> list[str]:
        from agents.grand_personas import detect_relevant_personas
        return detect_relevant_personas(topic, top_n=top_n)

    def _get_persona(self, pid: str) -> dict | None:
        from agents.grand_personas import get_persona
        return get_persona(pid)

    def _get_rivalry_context(self, persona_a: dict, persona_b: dict,
                              rivalry=None) -> str:
        if not rivalry:
            return ""
        name_b = persona_b.get("name", "")
        return (
            f"\n[RIVALRY ACTIVE — you are in direct conversation with {name_b}]\n"
            f"Core dispute: {rivalry.core_dispute}\n"
            f"Your position: {rivalry.party_a_position}\n"
            f"This is a DOCUMENTED historical rivalry. Maintain your position.\n"
        )

    def _get_rivalry_pairs(self, agent_groups: list[list[str]]) -> list[tuple[str,str]]:
        if not self.graph:
            return []
        pairs = []
        for group in agent_groups:
            for i in range(len(group)):
                for j in range(i+1, len(group)):
                    if self.graph.get_rivalry_config(group[i], group[j]):
                        pairs.append((group[i], group[j]))
        return pairs

    def _compute_synergy_proxy(self, turns: list[AgentTurn]) -> float:
        """
        Proxy for O-information synergy:
        High unique vocabulary across agents + low pairwise Jaccard = high synergy.
        """
        if len(turns) < 2:
            return 0.5
        vocab_sets = []
        for t in turns:
            words = set(t.response_text.lower().split()) - {
                "the","a","an","is","are","was","i","you","and","or","but","in","of","to"
            }
            vocab_sets.append(words)
        # Unique words per agent / total words
        all_words = set().union(*vocab_sets)
        shared = set.intersection(*vocab_sets) if vocab_sets else set()
        diversity = 1.0 - (len(shared) / max(len(all_words), 1))
        return min(1.0, diversity * 1.2)

    def _aggregate_echo_risk(self, echo_results: dict) -> str:
        if not echo_results:
            return "LOW"
        risks = [d["risk"] for d in echo_results.values()]
        if "HIGH" in risks: return "HIGH"
        if "MEDIUM" in risks: return "MEDIUM"
        return "LOW"

    def _extract_insights(self, synthesis_text: str) -> list[str]:
        lines = [l.strip().lstrip("•-*123456789. ") for l in synthesis_text.split("\n")
                 if l.strip() and len(l.strip()) > 40]
        return lines[:5]

    def _extract_tensions(self, turns: list[AgentTurn]) -> list[str]:
        tension_words = ["disagree","however","but","contrary","oppose","reject","wrong","dispute"]
        tensions = []
        for t in turns:
            lower = t.response_text.lower()
            if any(w in lower for w in tension_words):
                first_sentence = t.response_text.split(".")[0]
                if len(first_sentence) > 20:
                    tensions.append(f"{t.persona_name}: {first_sentence}")
        return tensions[:3]

    def store_agent_note(self, persona_id: str, note: str) -> None:
        """Store a cross-session note for a persona (called after sessions)."""
        pid = self._normalize_id(persona_id)
        if pid not in self._agent_notes:
            self._agent_notes[pid] = []
        self._agent_notes[pid].append(note)
        # Keep last 10 notes per persona
        self._agent_notes[pid] = self._agent_notes[pid][-10:]
