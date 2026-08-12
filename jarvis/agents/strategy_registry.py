"""
Modular agent strategy registry.

This replaces hard-coded branching in the agent WebSocket backend with a
pluggable registry of execution strategies.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Awaitable, Callable


EmitFn = Callable[[dict[str, Any]], Awaitable[None]]
ForwardStatusFn = Callable[[str], Awaitable[None]]
LLMTextFn = Callable[..., Awaitable[str]]


@dataclass(slots=True)
class StrategyContext:
    task: str
    project_path: str
    agent_config: dict[str, Any]
    emit: EmitFn
    forward_status: ForwardStatusFn
    llm_text: LLMTextFn
    agent_cls: type


@dataclass(slots=True)
class StrategyResult:
    session_id: str = ""
    iterations: int = 0
    summary: str = ""
    final_response: str = ""
    success_rate: float = 0.0
    tool_count: int = 0


@dataclass(frozen=True, slots=True)
class StrategySpec:
    name: str
    label: str
    description: str


async def _run_minimal_agent(
    ctx: StrategyContext,
    *,
    task_for_agent: str,
    debate_markdown: str = "",
) -> StrategyResult:
    agent = ctx.agent_cls(ctx.agent_config)
    event_queue: asyncio.Queue = asyncio.Queue()
    agent.streaming_callback = lambda msg: event_queue.put_nowait(msg)

    async def _drain_queue() -> None:
        while True:
            await asyncio.sleep(0.04)
            while not event_queue.empty():
                msg = event_queue.get_nowait()
                if isinstance(msg, dict):
                    await ctx.emit({"type": "agent_event", **msg})
                else:
                    await ctx.emit({"type": "agent_event", "text": str(msg)})

    drainer = asyncio.create_task(_drain_queue())
    try:
        result = await agent.run(task_for_agent, project_path=ctx.project_path)
    except asyncio.CancelledError:
        result = {
            "session_id": "",
            "iterations": 0,
            "final_response": "Cancelled by user.",
            "decision_success_rate": 0.0,
            "tool_count": 0,
        }
    finally:
        drainer.cancel()
        while not event_queue.empty():
            msg = event_queue.get_nowait()
            try:
                if isinstance(msg, dict):
                    await ctx.emit({"type": "agent_event", **msg})
                else:
                    await ctx.emit({"type": "agent_event", "text": str(msg)})
            except Exception:
                break

    final_response = result.get("final_response", "")
    if debate_markdown:
        final_response = (
            "## Multi-Agent Planning Debate\n\n"
            + debate_markdown
            + "\n\n## Agent Execution Report\n\n"
            + final_response
        )
    return StrategyResult(
        session_id=result.get("session_id", ""),
        iterations=result.get("iterations", 0),
        summary=(final_response or "")[:500],
        final_response=final_response,
        success_rate=float(result.get("decision_success_rate") or 0.0),
        tool_count=int(result.get("tool_count", 0) or 0),
    )


async def run_solo_strategy(ctx: StrategyContext) -> StrategyResult:
    return await _run_minimal_agent(ctx, task_for_agent=ctx.task)


async def run_workflow_strategy(ctx: StrategyContext) -> StrategyResult:
    from agents.connectors import format_workflow, get_workflow_engine

    try:
        engine = get_workflow_engine(ctx.llm_text)
        workflow_result = await engine.execute(
            ctx.task,
            project_path=ctx.project_path,
            status_cb=ctx.forward_status,
        )
        return StrategyResult(
            session_id="",
            iterations=len(workflow_result.steps),
            summary=(workflow_result.final_output or "")[:500],
            final_response=format_workflow(workflow_result),
            success_rate=1.0 if workflow_result.success else 0.0,
            tool_count=len(workflow_result.artifacts),
        )
    except asyncio.CancelledError:
        return StrategyResult(
            session_id="",
            iterations=0,
            summary="Cancelled by user.",
            final_response="Cancelled by user.",
            success_rate=0.0,
            tool_count=0,
        )


async def run_debate_plan_strategy(ctx: StrategyContext) -> StrategyResult:
    from agents.debate import get_debate_orchestrator

    debate_markdown = ""
    task_for_agent = ctx.task
    try:
        await ctx.emit({
            "type": "agent_event",
            "message": "multi-agent planning debate",
            "stage": "planning",
            "status": "running",
            "detail": "technical debate + synthesis",
        })
        orchestrator = get_debate_orchestrator(ctx.llm_text)
        debate_result = await orchestrator.debate(
            topic=ctx.task,
            debate_type="technical",
            rounds=2,
            context=f"Project root: {ctx.project_path}",
            status_callback=ctx.forward_status,
        )
        debate_markdown = orchestrator.format_markdown(debate_result)
        strongest = "\n".join(f"- {item}" for item in debate_result.strongest[:3])
        tensions = "\n".join(f"- {item}" for item in debate_result.key_tensions[:3])
        task_for_agent = (
            f"{ctx.task}\n\n"
            f"[Multi-agent planning guidance]\n"
            f"Synthesis:\n{debate_result.synthesis}\n\n"
            f"Verdict:\n{debate_result.verdict}\n\n"
            f"Strongest arguments:\n{strongest or '- none'}\n\n"
            f"Key tensions:\n{tensions or '- none'}\n\n"
            f"Use this as planning guidance while executing the task."
        )
        await ctx.emit({
            "type": "agent_event",
            "message": "multi-agent planning complete",
            "stage": "planning",
            "status": "done",
            "detail": (debate_result.verdict or debate_result.synthesis)[:220],
        })
    except Exception as debate_err:
        await ctx.emit({
            "type": "agent_event",
            "message": "multi-agent planning failed",
            "stage": "planning",
            "status": "failed",
            "detail": str(debate_err)[:220],
        })

    return await _run_minimal_agent(
        ctx,
        task_for_agent=task_for_agent,
        debate_markdown=debate_markdown,
    )


_STRATEGIES: dict[str, Callable[[StrategyContext], Awaitable[StrategyResult]]] = {
    "solo": run_solo_strategy,
    "debate_plan": run_debate_plan_strategy,
    "workflow": run_workflow_strategy,
}

_STRATEGY_SPECS: dict[str, StrategySpec] = {
    "solo": StrategySpec(
        name="solo",
        label="Solo Agent",
        description="Fastest direct execution path for a single autonomous coding agent.",
    ),
    "debate_plan": StrategySpec(
        name="debate_plan",
        label="Debate Plan → Agent",
        description="Runs a short multi-agent planning debate first, then executes with the distilled plan.",
    ),
    "workflow": StrategySpec(
        name="workflow",
        label="Workflow Orchestrator",
        description="Breaks the task into explicit workflow steps and streams each stage back to the UI.",
    ),
}


def get_agent_strategy(name: str) -> Callable[[StrategyContext], Awaitable[StrategyResult]]:
    return _STRATEGIES.get(name, _STRATEGIES["solo"])


def get_agent_strategy_names() -> list[str]:
    return list(_STRATEGIES.keys())


def get_agent_strategy_specs() -> list[dict[str, str]]:
    return [
        {
            "name": spec.name,
            "label": spec.label,
            "description": spec.description,
        }
        for name, spec in _STRATEGY_SPECS.items()
        if name in _STRATEGIES
    ]
