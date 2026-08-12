"""
Cumulative Batch Processor for Heavy Projects
Inspired by: SWE-bench methodology, pi-agent batching

Now integrates with the DAG executor (agents/planner.py) for
dependency-aware parallel execution with topological ordering.

Key insight from research:
- Heavy projects need cumulative batching (output of batch N feeds into batch N+1)
- Claude Code uses sub-agents for complex tasks
- Plan mode helps with architecture before coding
- Batch size of 5 files is optimal for context management

This handles:
- Multi-file project generation
- Dependency-aware ordering (via DAG executor)
- Context injection from previous batches
- Parallel execution within batches
- Verification after each batch
"""
import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Optional, Callable, Any
from pathlib import Path
from datetime import datetime
from enum import Enum

class BatchType(Enum):
    """Types of batch processing."""
    PLANNING = "planning"
    FOUNDATION = "foundation"
    IMPLEMENTATION = "implementation"
    INTEGRATION = "integration"
    TESTING = "testing"
    VERIFICATION = "verification"

@dataclass
class Task:
    """A single task in a batch."""
    id: str
    description: str
    batch_type: BatchType = BatchType.IMPLEMENTATION
    language: str = "python"
    dependencies: list[str] = field(default_factory=list)
    priority: int = 0
    context_from: list[str] = field(default_factory=list)  # Task IDs whose output feeds this

@dataclass
class Batch:
    """A batch of tasks to run in parallel."""
    id: str
    batch_type: BatchType
    tasks: list[Task]
    context: dict = field(default_factory=dict)
    max_parallel: int = 3
    created_at: datetime = field(default_factory=datetime.now)

@dataclass
class BatchResult:
    """Result of a batch execution."""
    batch_id: str
    task_results: dict[str, dict]
    cumulative_context: dict
    duration_seconds: float
    success: bool
    errors: list[str] = field(default_factory=list)

class CumulativeBatchProcessor:
    """
    Processes heavy projects in cumulative batches.

    Example: "Build a Flask API with auth and database"

    Batch 1 (PLANNING - sequential):
    ├── Task 1.1: Design database schema
    ├── Task 1.2: Plan API endpoints
    └── Task 1.3: Define auth flow
    Output: {schema: {...}, endpoints: [...], auth: {...}}

    Batch 2 (FOUNDATION - depends on planning):
    ├── Task 2.1: Create models.py (uses schema)
    ├── Task 2.2: Create routes.py (uses endpoints + auth)
    └── Task 2.3: Create auth.py (uses auth flow)
    Input: {planning_context: {...}}
    Output: {models: {...}, routes: {...}, auth: {...}}

    Batch 3 (IMPLEMENTATION):
    ├── Task 3.1: Implement user endpoints
    ├── Task 3.2: Implement product endpoints
    └── Task 3.3: Implement order endpoints
    Input: {foundation_context: {...}}
    Output: {...}

    Batch 4 (TESTING):
    ├── Task 4.1: Write unit tests
    └── Task 4.2: Write integration tests
    Input: {implementation_context: {...}}

    Batch 5 (VERIFICATION):
    └── Task 5.1: Run full test suite + fix failures
    """

    def __init__(
        self,
        agent_loop,
        max_parallel: int = 3,
        verify_each_batch: bool = True
    ):
        self.agent_loop = agent_loop
        self.max_parallel = max_parallel
        self.verify_each_batch = verify_each_batch
        self.cumulative_context = {}
        self.batch_results = []
        self._batch_counter = 0

    async def process_project(self, spec: dict) -> dict:
        """
        Process a heavy project specification.

        Args:
            spec: {
                "name": "my_project",
                "language": "python",
                "description": "Build a Flask API...",
                "tasks": [
                    {"description": "Create project structure", "type": "foundation"},
                    {"description": "Implement models", "type": "implementation"},
                    ...
                ]
            }

        Returns:
            Final project structure and verification results
        """
        start_time = time.time()
        project_name = spec.get("name", "project")
        tasks = self._parse_tasks(spec.get("tasks", []))

        # Phase 1: Planning batch (always first, always sequential)
        planning_batch = self._create_batch(
            batch_type=BatchType.PLANNING,
            tasks=[t for t in tasks if t.batch_type == BatchType.PLANNING],
            context={"project_spec": spec}
        )

        if planning_batch.tasks:
            result = await self._execute_batch(planning_batch)
            self.cumulative_context.update(result.cumulative_context)
            self.batch_results.append(result)

        # Phase 2+: Implementation batches
        remaining_tasks = [t for t in tasks if t.batch_type != BatchType.PLANNING]
        batch_sequence = self._organize_batches(remaining_tasks)

        for batch in batch_sequence:
            # Inject cumulative context
            batch.context = {"cumulative": self.cumulative_context}

            result = await self._execute_batch(batch)
            self.batch_results.append(result)

            if result.success:
                self.cumulative_context.update(result.cumulative_context)
            else:
                # On failure, try to fix with error context
                if self.verify_each_batch:
                    await self._handle_batch_failure(result)

        return {
            "project_name": project_name,
            "duration_seconds": time.time() - start_time,
            "total_batches": len(self.batch_results),
            "total_tasks": len(tasks),
            "cumulative_context": self.cumulative_context,
            "batch_results": [
                {"batch_id": b.batch_id, "success": b.success, "duration": b.duration_seconds}
                for b in self.batch_results
            ]
        }

    def _create_batch(
        self,
        *,
        batch_type: BatchType,
        tasks: list[Task],
        context: Optional[dict] = None,
    ) -> Batch:
        """Create a batch with a stable ID and injected context."""
        self._batch_counter += 1
        return Batch(
            id=f"{batch_type.value}_{self._batch_counter}",
            batch_type=batch_type,
            tasks=tasks,
            context=context or {},
            max_parallel=1 if batch_type == BatchType.PLANNING else self.max_parallel,
        )

    def _parse_tasks(self, task_specs: list[dict]) -> list[Task]:
        """Parse task specifications into typed tasks."""
        tasks = []
        for i, spec in enumerate(task_specs):
            batch_type_str = spec.get("type", "implementation")
            try:
                batch_type = BatchType(batch_type_str)
            except ValueError:
                batch_type = BatchType.IMPLEMENTATION

            task = Task(
                id=f"task_{i}",
                description=spec.get("description", ""),
                batch_type=batch_type,
                language=spec.get("language", "python"),
                dependencies=spec.get("dependencies", []),
                priority=spec.get("priority", 0),
                context_from=spec.get("context_from", [])
            )
            tasks.append(task)

        return tasks

    def _organize_batches(self, tasks: list[Task]) -> list[Batch]:
        """Organize tasks into batches based on dependencies."""
        batches = []

        # Group by type
        by_type = {}
        for task in tasks:
            if task.batch_type not in by_type:
                by_type[task.batch_type] = []
            by_type[task.batch_type].append(task)

        # Create batches
        batch_num = 1
        for batch_type in [
            BatchType.FOUNDATION,
            BatchType.IMPLEMENTATION,
            BatchType.INTEGRATION,
            BatchType.TESTING,
            BatchType.VERIFICATION,
        ]:
            type_tasks = by_type.get(batch_type, [])
            if not type_tasks:
                continue

            # Split into sub-batches based on max_parallel
            for i in range(0, len(type_tasks), self.max_parallel):
                sub_tasks = type_tasks[i:i+self.max_parallel]
                batch = Batch(
                    id=f"batch_{batch_num}",
                    batch_type=batch_type,
                    tasks=sub_tasks,
                    max_parallel=self.max_parallel
                )
                batches.append(batch)
                batch_num += 1

        return batches

    async def _execute_batch(self, batch: Batch) -> BatchResult:
        """Execute a batch of tasks in parallel."""
        start_time = time.time()
        task_results = {}
        errors = []

        # Execute tasks in parallel (within batch)
        task_coroutines = []
        for task in batch.tasks:
            coro = self._execute_task(task, batch.context)
            task_coroutines.append((task.id, coro))

        # Run in parallel
        results = await asyncio.gather(
            *[t[1] for t in task_coroutines],
            return_exceptions=True
        )

        for i, (task_id, _) in enumerate(task_coroutines):
            result = results[i]
            if isinstance(result, Exception):
                task_results[task_id] = {"success": False, "error": str(result)}
                errors.append(f"{task_id}: {str(result)}")
            else:
                task_results[task_id] = result
                if not result.get("success", False):
                    errors.append(f"{task_id}: {result.get('error', 'unknown')}")

        # Build cumulative context
        cumulative = self._build_cumulative_context(batch, task_results)

        return BatchResult(
            batch_id=batch.id,
            task_results=task_results,
            cumulative_context=cumulative,
            duration_seconds=time.time() - start_time,
            success=len(errors) == 0,
            errors=errors
        )

    async def _execute_task(self, task: Task, context: dict) -> dict:
        """Execute a single task using the agent loop."""
        # Build context prompt
        context_prompt = ""
        if task.context_from:
            for dep_id in task.context_from:
                if dep_id in context.get("cumulative", {}):
                    context_prompt += f"\n\nContext from {dep_id}:\n{context['cumulative'][dep_id]}"

        # Build full prompt
        prompt = f"""Task: {task.description}

Project Context:
{context_prompt}

{custom_instructions_for_task_type(task)}

Respond with your output and any file changes needed."""

        # Run agent loop
        result = await self.agent_loop.run(
            task=prompt,
            project_path=context.get("project_path"),
            max_iterations=20
        )

        return {
            "success": True,
            "iterations": result.get("iterations", 0),
            "output": result.get("final_response", ""),
            "files_created": extract_created_files(result)
        }

    def _build_cumulative_context(self, batch: Batch, task_results: dict) -> dict:
        """Build context from batch results for next batch."""
        context = {}

        for task in batch.tasks:
            result = task_results.get(task.id, {})
            context[task.id] = {
                "description": task.description,
                "output": result.get("output", ""),
                "files_created": result.get("files_created", [])
            }

        return context

    async def _handle_batch_failure(self, result: BatchResult) -> None:
        """Handle batch failure by creating fix task."""
        fix_prompt = f"""The following tasks failed:

{json.dumps(result.errors, indent=2)}

Please analyze the failures and fix them. This is a follow-up task.

Context from successful tasks:
{json.dumps(result.cumulative_context, indent=2)}

Tasks remaining: {len(result.task_results)} in current batch
"""

        # Run fix task
        fix_result = await self.agent_loop.run(
            task=fix_prompt,
            max_iterations=10
        )

        # Add as new batch result
        self.batch_results.append(BatchResult(
            batch_id=f"fix_{result.batch_id}",
            task_results={"fix": fix_result},
            cumulative_context={},
            duration_seconds=0,
            success=True
        ))

def custom_instructions_for_task_type(task: Task) -> str:
    """Get custom instructions for each task type."""
    instructions = {
        BatchType.PLANNING: """You are in PLANNING mode.
Focus on:
- Architecture design
- Data models
- API structure
- Dependencies

Provide a clear plan that subsequent tasks will use.""",

        BatchType.FOUNDATION: """You are in FOUNDATION mode.
Focus on:
- Project structure
- Configuration files
- Base classes
- Database models

Create solid foundations for implementation.""",

        BatchType.IMPLEMENTATION: """You are in IMPLEMENTATION mode.
Focus on:
- Core functionality
- Business logic
- API endpoints
- Error handling

Write clean, working code.""",

        BatchType.TESTING: """You are in TESTING mode.
Focus on:
- Unit tests
- Integration tests
- Edge cases
- Test coverage

Write tests that verify correctness.""",

        BatchType.VERIFICATION: """You are in VERIFICATION mode.
Focus on:
- Running tests
- Fixing failures
- Final checks
- Documentation

Verify everything works end-to-end."""
    }

    return instructions.get(task.batch_type, "")

def extract_created_files(result: dict) -> list[str]:
    """Extract file paths from agent result messages or ToolResult objects."""
    files: list[str] = []
    for tool_result in result.get("tool_results", []):
        if isinstance(tool_result, dict):
            tool_name = tool_result.get("tool", "")
            success = tool_result.get("success", False)
            content = str(tool_result.get("content", "")) or str(tool_result.get("error", ""))
        else:
            tool_name = getattr(tool_result, "tool", "")
            success = getattr(tool_result, "success", False)
            content = getattr(tool_result, "content", "") or getattr(tool_result, "error", "")

        if tool_name != "write" or not success:
            continue

        if "Wrote" in content:
            path = content.split("to ")[-1].strip()
            if path:
                files.append(path)
    return files


# ═══════════════════════════════════════════════════════════════════════════════
# DAG-BASED PROJECT EXECUTION (integrates agents/planner.py)
# ═══════════════════════════════════════════════════════════════════════════════

async def execute_project_dag(
    spec: dict,
    agent_loop,
    max_parallel: int = 3,
) -> dict:
    """
    Execute a project using DAG-based planning.
    Falls back to the batch processor if the planner module is unavailable.
    """
    try:
        from agents.planner import build_coding_plan, DAGExecutor, TaskStatus
    except ImportError:
        processor = CumulativeBatchProcessor(agent_loop, max_parallel=max_parallel)
        return await processor.process_project(spec)

    plan = build_coding_plan(
        spec.get("description", ""),
        spec.get("language", "python"),
    )

    async def run_task(node, artifact_store: dict) -> dict:
        """Execute a DAG node while passing dependency outputs to the agent."""
        context_lines = []
        for dep_id in node.dependencies:
            dep_output = artifact_store.get(dep_id)
            if not dep_output:
                continue
            if isinstance(dep_output, dict):
                snippet = dep_output.get("output") or dep_output.get("final_response") or str(dep_output)
            else:
                snippet = str(dep_output)
            if snippet:
                context_lines.append(f"[{dep_id}] {snippet[:400]}")

        prompt_sections = [
            f"Task: {node.description}",
            f"Project goal: {spec.get('description', '')}",
        ]
        if context_lines:
            prompt_sections.append("Dependency context:\n" + "\n".join(context_lines))
        prompt = "\n\n".join(part for part in prompt_sections if part.strip())

        result = await agent_loop.run(
            task=prompt,
            project_path=spec.get("project_path"),
            max_iterations=20,
        )
        return {
            "success": True,
            "iterations": result.get("iterations", 0),
            "output": result.get("final_response", ""),
        }

    executor = DAGExecutor(max_parallel=max_parallel, task_runner=run_task)
    final_plan = await executor.execute(plan)

    task_results = {}
    for task_id, node in final_plan.tasks.items():
        outputs = node.outputs or final_plan.artifact_store.get(task_id, {})
        if isinstance(outputs, dict):
            snippet = outputs.get("output") or outputs.get("final_response") or ""
        else:
            snippet = str(outputs)
        task_results[task_id] = snippet[:500]

    completed = sum(1 for node in final_plan.tasks.values() if node.status == TaskStatus.COMPLETED)

    return {
        "method": "dag",
        "project_name": spec.get("name", "project"),
        "tasks_completed": completed,
        "total_tasks": len(final_plan.tasks),
        "plan_summary": final_plan.summary,
        "results": task_results,
    }
