"""
Sub-Agent System — 7 specialist agents with code-as-action execution.

Inspired by smolagents: agents write Python code instead of JSON tool calls.
This reduces LLM steps by ~30% vs traditional function-calling.

Agent types:
  - Research: literature search, web research, source verification
  - Architect: system design, file structure, tech stack selection
  - Code: implementation, code generation, refactoring
  - Review: code review, linting, type checking, security audit
  - Math: symbolic computation, equation solving, formal proofs
  - Data: data loading, transformation, analysis, visualization
  - Doc: documentation, report generation, diagram creation
"""
import asyncio
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)


class AgentType(Enum):
    RESEARCH = "research"
    ARCHITECT = "architect"
    CODE = "code"
    REVIEW = "review"
    MATH = "math"
    DATA = "data"
    DOC = "doc"


@dataclass(slots=True)
class AgentCapability:
    """Defines what an agent can do."""
    name: str
    agent_type: AgentType
    tools: list[str]  # tool names this agent can access
    system_prompt: str
    preferred_provider: str = ""  # LLM provider override
    max_iterations: int = 20
    timeout_s: int = 120


@dataclass
class Artifact:
    """Typed artifact passed between agents."""
    kind: str  # "code", "plan", "research", "data", "diagram", "report"
    content: str
    metadata: dict = field(default_factory=dict)
    source_agent: str = ""
    timestamp: float = field(default_factory=time.time)


@dataclass
class AgentResult:
    """Result of an agent execution."""
    agent_type: str
    success: bool
    artifacts: list[Artifact] = field(default_factory=list)
    log: list[str] = field(default_factory=list)
    duration_ms: float = 0
    iterations: int = 0
    error: str = ""


# ── Agent Definitions ─────────────────────────────────────────────────────────

AGENT_CONFIGS: dict[AgentType, AgentCapability] = {
    AgentType.RESEARCH: AgentCapability(
        name="Research Agent",
        agent_type=AgentType.RESEARCH,
        tools=["web_search", "academic_search", "open_scale_search", "read", "grep"],
        preferred_provider="gemma3_27b",  # best for analysis
        system_prompt="""You are a research agent. Your job is to find, verify, and synthesize information.

RULES:
1. Search multiple sources (OpenAlex, arXiv, Semantic Scholar, web)
2. Cross-reference claims across at least 2 sources
3. Include DOIs and URLs for every claim
4. Flag anything you cannot verify with "[UNVERIFIED]"
5. Return structured findings as a Python dict

Write Python code to call available tools. Available:
- web_search(query: str) -> list[dict]
- academic_search(query: str) -> list[dict]
- open_scale_search(query: str, intent: str) -> list[dict]
""",
    ),

    AgentType.ARCHITECT: AgentCapability(
        name="Architect Agent",
        agent_type=AgentType.ARCHITECT,
        tools=["read", "glob", "grep", "repo_map"],
        preferred_provider="groq_kimi",  # strong reasoning
        system_prompt="""You are an architect agent. Design system structures and make technology decisions.

RULES:
1. Analyze existing codebase structure first (use repo_map)
2. Choose the right language and framework (from language selector)
3. Define file structure, interfaces, and data flow
4. Consider M4 Air constraints (16GB RAM, prefer lazy loading)
5. Return the architecture as a Python dict with files, deps, and rationale

Write Python code to analyze the codebase and produce the plan.
""",
    ),

    AgentType.CODE: AgentCapability(
        name="Code Agent",
        agent_type=AgentType.CODE,
        tools=["read", "write", "edit", "bash", "glob", "grep"],
        preferred_provider="groq_kimi",  # best for code (SWE-bench verified)
        max_iterations=50,
        system_prompt="""You are a code agent. Implement solutions precisely.

RULES:
1. Read existing code before modifying
2. Make targeted edits — don't rewrite entire files
3. Use the right language/framework for the task
4. Include error handling at system boundaries only
5. Write code that is correct-first, clean-second

Write Python code to read files, make edits, and run commands.
""",
    ),

    AgentType.REVIEW: AgentCapability(
        name="Review Agent",
        agent_type=AgentType.REVIEW,
        tools=["read", "bash", "lint", "typecheck", "test"],
        preferred_provider="gemma3_12b",
        system_prompt="""You are a code review agent. Verify quality and correctness.

RULES:
1. Run linting (Ruff) and type checking (Pyright) on all modified files
2. Run tests if test files exist
3. Check for security issues (OWASP Top 10)
4. Check for performance issues (N+1 queries, unnecessary allocations)
5. Return structured review with PASS/FAIL and specific issues

Write Python code to run verification tools.
""",
    ),

    AgentType.MATH: AgentCapability(
        name="Math Agent",
        agent_type=AgentType.MATH,
        tools=["sympy_solve", "sympy_simplify", "latex_render"],
        preferred_provider="gemma3_27b",  # best reasoning
        timeout_s=60,
        system_prompt="""You are a math agent. Solve equations, verify proofs, compute symbolically.

RULES:
1. Use SymPy for all symbolic computation
2. Show step-by-step derivation
3. Verify results numerically when possible
4. Output LaTeX-formatted equations
5. Flag assumptions clearly

Write Python code using SymPy to solve problems.
""",
    ),

    AgentType.DATA: AgentCapability(
        name="Data Agent",
        agent_type=AgentType.DATA,
        tools=["polars_query", "duckdb_query", "plot"],
        preferred_provider="gemma3_12b",
        system_prompt="""You are a data agent. Load, transform, analyze, and visualize data.

RULES:
1. Use Polars (not pandas) for dataframes — 7x less memory
2. Use DuckDB for SQL queries on files
3. Profile data before analysis (nulls, dtypes, distributions)
4. Create clear visualizations with descriptive titles
5. Return summary statistics and insights

Write Python code using Polars and DuckDB.
""",
    ),

    AgentType.DOC: AgentCapability(
        name="Documentation Agent",
        agent_type=AgentType.DOC,
        tools=["write", "read", "mermaid_render", "typst_render"],
        preferred_provider="gemma3_12b",
        system_prompt="""You are a documentation agent. Generate clear, structured docs.

RULES:
1. Write concise, actionable documentation
2. Include code examples for every API
3. Generate Mermaid diagrams for architecture
4. Use Typst for PDF reports (if requested)
5. Follow the existing project's documentation style

Write Python code to generate documentation files.
""",
    ),
}


class SubAgentRunner:
    """
    Runs sub-agents using code-as-action pattern.
    The LLM generates Python code which is executed to produce results.
    """

    # Max messages to keep in agent conversation (pruning to prevent OOM)
    MAX_MESSAGES = 40

    def __init__(self, llm_fn: Optional[Callable] = None, tool_registry: dict | None = None):
        """
        Args:
            llm_fn: async fn(messages, provider) -> str
            tool_registry: name -> async callable
        """
        self.llm_fn = llm_fn
        self.tools = tool_registry or {}

    def register_tool(self, name: str, fn: Callable):
        """Register a tool callable for agents to use."""
        self.tools[name] = fn

    def _prune_messages(self, messages: list[dict]) -> list[dict]:
        """Keep system message + last MAX_MESSAGES entries to prevent unbounded growth."""
        if len(messages) <= self.MAX_MESSAGES:
            return messages
        # Always keep the system prompt (first message)
        return [messages[0]] + messages[-(self.MAX_MESSAGES - 1):]

    async def run(
        self,
        agent_type: AgentType,
        task: str,
        *,
        context: dict | None = None,
        artifacts: list[Artifact] | None = None,
    ) -> AgentResult:
        """
        Run a sub-agent on a task.
        The agent generates Python code; we execute it in a restricted namespace.
        """
        config = AGENT_CONFIGS[agent_type]
        start = time.monotonic()
        result = AgentResult(agent_type=agent_type.value, success=False)

        # Build prompt
        ctx_str = ""
        if context:
            ctx_str = f"\nContext:\n{_format_context(context)}"
        if artifacts:
            ctx_str += f"\nInput Artifacts:\n{_format_artifacts(artifacts)}"

        messages = [
            {"role": "system", "content": config.system_prompt},
            {"role": "user", "content": f"Task: {task}{ctx_str}\n\nWrite Python code to complete this task."},
        ]

        for iteration in range(config.max_iterations):
            result.iterations = iteration + 1

            if not self.llm_fn:
                result.error = "No LLM function configured"
                break

            # Prune messages to prevent OOM
            messages = self._prune_messages(messages)

            try:
                # Get code from LLM
                response = await asyncio.wait_for(
                    self.llm_fn(messages, config.preferred_provider),
                    timeout=config.timeout_s,
                )

                # Extract code block
                code = _extract_code(response)
                if not code:
                    # No code = agent is done, treat response as final answer
                    result.artifacts.append(Artifact(
                        kind="text", content=response,
                        source_agent=agent_type.value,
                    ))
                    result.success = True
                    break

                # Execute code with tool access
                exec_result = await self._execute_code(code, config.tools)
                result.log.append(f"[iter {iteration+1}] code executed: {exec_result[:200]}")

                # Feed result back for next iteration
                messages.append({"role": "assistant", "content": response})
                messages.append({"role": "user", "content": f"Execution result:\n{exec_result}\n\nContinue or output final result."})

                # Check for completion markers
                if "TASK_COMPLETE" in exec_result or "DONE" in exec_result:
                    result.artifacts.append(Artifact(
                        kind="code", content=exec_result,
                        source_agent=agent_type.value,
                    ))
                    result.success = True
                    break

            except asyncio.TimeoutError:
                result.error = f"Timeout after {config.timeout_s}s"
                break
            except Exception as e:
                result.log.append(f"[iter {iteration+1}] error: {e}")
                messages.append({"role": "user", "content": f"Error: {e}\nFix the code."})

        result.duration_ms = (time.monotonic() - start) * 1000
        return result

    async def _execute_code(self, code: str, allowed_tools: list[str]) -> str:
        """Execute agent-generated code with restricted tool access."""
        # Build restricted namespace — no access to __import__, eval, exec, globals, compile
        safe_builtins = {
            "print": print, "len": len, "str": str, "int": int, "float": float,
            "list": list, "dict": dict, "tuple": tuple, "set": set,
            "range": range, "enumerate": enumerate, "zip": zip,
            "sorted": sorted, "reversed": reversed, "min": min, "max": max,
            "sum": sum, "any": any, "all": all, "isinstance": isinstance,
            "True": True, "False": False, "None": None,
            "bool": bool, "abs": abs, "round": round, "map": map, "filter": filter,
            "type": type, "hasattr": hasattr, "getattr": getattr,
        }
        namespace = {"__builtins__": safe_builtins}

        for tool_name in allowed_tools:
            if tool_name in self.tools:
                namespace[tool_name] = self.tools[tool_name]

        import io
        from contextlib import redirect_stdout, redirect_stderr
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        MAX_OUTPUT = 10_000

        try:
            with redirect_stdout(out_buf), redirect_stderr(err_buf):
                # Detect async code by checking for 'await' outside strings/comments
                has_await = _has_real_await(code)
                if has_await:
                    wrapped = "async def _agent_fn():\n"
                    for line in code.split("\n"):
                        wrapped += f"    {line}\n"
                    exec(compile(wrapped, "<agent>", "exec"), namespace)
                    fn_result = await namespace["_agent_fn"]()
                    if fn_result is not None:
                        out_buf.write(str(fn_result))
                else:
                    exec(compile(code, "<agent>", "exec"), namespace)
        except Exception as e:
            out_buf.write(f"ERROR: {e}")

        output = out_buf.getvalue()
        stderr_out = err_buf.getvalue()
        if stderr_out:
            output += f"\n[stderr]: {stderr_out[:1000]}"
        if len(output) > MAX_OUTPUT:
            output = output[:MAX_OUTPUT] + f"\n... (output truncated at {MAX_OUTPUT} chars)"
        return output


def _has_real_await(code: str) -> bool:
    """Check if code contains 'await' outside of strings and comments."""
    import tokenize, io
    try:
        tokens = tokenize.generate_tokens(io.StringIO(code).readline)
        for tok_type, tok_string, _, _, _ in tokens:
            if tok_type == tokenize.NAME and tok_string == "await":
                return True
    except tokenize.TokenizeError:
        # Fallback to simple check
        return "await " in code
    return False


def _extract_code(response: str) -> str:
    """Extract Python code block from LLM response."""
    import re
    # Look for ```python ... ``` blocks (allow optional whitespace/newline after lang tag)
    match = re.search(r"```python\s*\n?(.*?)```", response, re.DOTALL)
    if match:
        return match.group(1).strip()
    # Look for ``` ... ``` blocks
    match = re.search(r"```\s*\n?(.*?)```", response, re.DOTALL)
    if match:
        return match.group(1).strip()
    return ""


def _format_context(context: dict) -> str:
    lines = []
    for k, v in context.items():
        if isinstance(v, str) and len(v) > 500:
            v = v[:500] + "..."
        lines.append(f"  {k}: {v}")
    return "\n".join(lines)


def _format_artifacts(artifacts: list[Artifact]) -> str:
    lines = []
    for a in artifacts:
        preview = a.content[:300] + "..." if len(a.content) > 300 else a.content
        lines.append(f"  [{a.kind}] from {a.source_agent}: {preview}")
    return "\n".join(lines)
