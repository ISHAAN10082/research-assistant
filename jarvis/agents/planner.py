"""
DAG Planner — decompose goals into dependency-ordered task graphs.

Replaces flat batch orchestration with true DAG decomposition.
Each task node has typed inputs/outputs for artifact-mediated communication.
Uses topological sort for execution ordering, parallel within each level.
"""
import asyncio
import json
import logging
import time
from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional, Callable

log = logging.getLogger(__name__)


class TaskStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class TaskType(Enum):
    RESEARCH = "research"
    PLAN = "plan"
    CODE = "code"
    TEST = "test"
    REVIEW = "review"
    INTEGRATE = "integrate"
    DOCUMENT = "document"
    VERIFY = "verify"


@dataclass
class TaskNode:
    """A single task in the execution DAG."""
    id: str
    description: str
    task_type: TaskType
    dependencies: list[str] = field(default_factory=list)  # IDs of tasks this depends on
    status: TaskStatus = TaskStatus.PENDING
    assigned_agent: str = ""  # which sub-agent runs this
    inputs: dict[str, Any] = field(default_factory=dict)
    outputs: dict[str, Any] = field(default_factory=dict)
    duration_ms: float = 0
    error: str = ""
    retries: int = 0
    max_retries: int = 2

    @property
    def is_ready(self) -> bool:
        """A task is ready when status is PENDING. Use get_ready_tasks() for full dependency check."""
        return self.status == TaskStatus.PENDING


@dataclass
class ExecutionPlan:
    """A DAG of tasks to execute."""
    id: str
    goal: str
    tasks: dict[str, TaskNode] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    completed_at: float | None = None
    artifact_store: dict[str, Any] = field(default_factory=dict)

    def add_task(self, task: TaskNode) -> None:
        self.tasks[task.id] = task

    def get_ready_tasks(self, completed_ids: set[str]) -> list[TaskNode]:
        """Get tasks whose dependencies are all satisfied."""
        ready = []
        for task in self.tasks.values():
            if task.status != TaskStatus.PENDING:
                continue
            if all(d in completed_ids for d in task.dependencies):
                ready.append(task)
        return ready

    def topological_levels(self) -> list[list[str]]:
        """Return tasks grouped by topological level (Kahn's algorithm)."""
        # Build in-degree: count how many deps each task has
        in_degree: dict[str, int] = {tid: 0 for tid in self.tasks}
        for task in self.tasks.values():
            for dep in task.dependencies:
                if dep in in_degree:
                    # task depends on dep → task's in-degree goes up
                    in_degree[task.id] += 1

        levels = []
        remaining = set(self.tasks.keys())
        while remaining:
            # Collect all nodes with in-degree 0
            level = [tid for tid in remaining if in_degree.get(tid, 0) == 0]
            if not level:
                cycle_nodes = ", ".join(sorted(remaining))
                log.error("Cycle detected in DAG among: %s", cycle_nodes)
                # Force remaining tasks into final level with warnings
                for tid in remaining:
                    self.tasks[tid].status = TaskStatus.SKIPPED
                    self.tasks[tid].error = "Skipped due to cycle in DAG"
                break
            levels.append(level)
            for tid in level:
                remaining.discard(tid)
                # Decrement in-degree for tasks that depended on tid
                for task in self.tasks.values():
                    if tid in task.dependencies and task.id in remaining:
                        in_degree[task.id] -= 1

        return levels

    @property
    def summary(self) -> str:
        counts = defaultdict(int)
        for t in self.tasks.values():
            counts[t.status.value] += 1
        return f"Plan '{self.goal}': {dict(counts)}"


class DAGExecutor:
    """
    Execute a DAG plan with parallel task execution, artifact passing, and retries.
    """

    def __init__(
        self,
        *,
        max_parallel: int = 3,
        task_runner: Optional[Callable] = None,
    ):
        self.max_parallel = max_parallel
        self.task_runner = task_runner  # async fn(TaskNode, artifact_store) -> dict
        self._semaphore = asyncio.Semaphore(max_parallel)

    async def execute(self, plan: ExecutionPlan) -> ExecutionPlan:
        """Execute all tasks in the plan respecting dependencies."""
        completed_ids: set[str] = set()
        levels = plan.topological_levels()

        log.info("Executing plan '%s': %d tasks in %d levels",
                 plan.goal, len(plan.tasks), len(levels))

        for level_idx, level_task_ids in enumerate(levels):
            log.info("Level %d: %d tasks", level_idx, len(level_task_ids))

            # Run tasks in this level in parallel (bounded by semaphore)
            tasks_to_run = [
                self._run_task(plan.tasks[tid], plan.artifact_store)
                for tid in level_task_ids
            ]
            results = await asyncio.gather(*tasks_to_run, return_exceptions=True)

            for tid, result in zip(level_task_ids, results):
                task = plan.tasks[tid]
                if isinstance(result, Exception):
                    task.status = TaskStatus.FAILED
                    task.error = str(result)
                    log.error("Task %s failed: %s", tid, result)
                else:
                    task.status = TaskStatus.COMPLETED
                    task.outputs = result if isinstance(result, dict) else {}
                    # Store outputs in artifact store for downstream tasks
                    plan.artifact_store[tid] = task.outputs
                    completed_ids.add(tid)

        plan.completed_at = time.time()
        log.info("Plan complete: %s", plan.summary)
        return plan

    async def _run_task(self, task: TaskNode, artifact_store: dict) -> dict:
        """Run a single task with semaphore limiting and retry logic."""
        async with self._semaphore:
            task.status = TaskStatus.RUNNING
            start = time.monotonic()

            # Inject dependency outputs as inputs
            for dep_id in task.dependencies:
                if dep_id in artifact_store:
                    task.inputs[dep_id] = artifact_store[dep_id]

            for attempt in range(task.max_retries + 1):
                try:
                    if self.task_runner:
                        result = await self.task_runner(task, artifact_store)
                    else:
                        result = {"status": "no runner configured"}

                    task.duration_ms = (time.monotonic() - start) * 1000
                    return result

                except Exception as e:
                    task.retries = attempt + 1
                    if attempt < task.max_retries:
                        wait = 2 ** (attempt + 1)  # 2s, 4s exponential backoff
                        log.warning("Task %s attempt %d failed: %s, retrying in %ds...",
                                    task.id, attempt + 1, e, wait)
                        await asyncio.sleep(wait)
                    else:
                        task.duration_ms = (time.monotonic() - start) * 1000
                        raise


# ── Plan Builder (from natural language goal) ─────────────────────────────────

def build_coding_plan(goal: str, language: str = "python") -> ExecutionPlan:
    """
    Build a standard coding plan for a goal.
    This is the heuristic planner — can be upgraded with DSPy later.
    """
    plan = ExecutionPlan(id=f"plan_{int(time.time())}", goal=goal)

    # Standard coding workflow phases
    plan.add_task(TaskNode(
        id="research", description=f"Research: {goal}",
        task_type=TaskType.RESEARCH, assigned_agent="research",
    ))
    plan.add_task(TaskNode(
        id="plan_arch", description="Design architecture and file structure",
        task_type=TaskType.PLAN, assigned_agent="architect",
        dependencies=["research"],
    ))
    plan.add_task(TaskNode(
        id="implement", description="Implement the solution",
        task_type=TaskType.CODE, assigned_agent="code",
        dependencies=["plan_arch"],
    ))
    plan.add_task(TaskNode(
        id="test", description="Write and run tests",
        task_type=TaskType.TEST, assigned_agent="code",
        dependencies=["implement"],
    ))
    plan.add_task(TaskNode(
        id="review", description="Code review and quality check",
        task_type=TaskType.REVIEW, assigned_agent="review",
        dependencies=["implement"],
    ))
    plan.add_task(TaskNode(
        id="document", description="Generate documentation",
        task_type=TaskType.DOCUMENT, assigned_agent="doc",
        dependencies=["implement", "test"],
    ))
    plan.add_task(TaskNode(
        id="verify", description="Final verification and benchmarks",
        task_type=TaskType.VERIFY, assigned_agent="review",
        dependencies=["test", "review"],
    ))

    return plan


def build_research_plan(query: str) -> ExecutionPlan:
    """Build a research-only plan (no code)."""
    plan = ExecutionPlan(id=f"research_{int(time.time())}", goal=query)

    plan.add_task(TaskNode(
        id="survey", description=f"Survey existing work: {query}",
        task_type=TaskType.RESEARCH, assigned_agent="research",
    ))
    plan.add_task(TaskNode(
        id="deep_dive", description="Deep dive into top-cited papers",
        task_type=TaskType.RESEARCH, assigned_agent="research",
        dependencies=["survey"],
    ))
    plan.add_task(TaskNode(
        id="synthesize", description="Synthesize findings into summary",
        task_type=TaskType.DOCUMENT, assigned_agent="doc",
        dependencies=["deep_dive"],
    ))
    plan.add_task(TaskNode(
        id="verify_claims", description="Verify key claims against sources",
        task_type=TaskType.VERIFY, assigned_agent="review",
        dependencies=["synthesize"],
    ))

    return plan
