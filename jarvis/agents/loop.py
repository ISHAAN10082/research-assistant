"""
Jarvis Code Agent - API-First Minimal Coding Agent
Built for: 24GB MacBook Air (no local models)
Philosophy: Minimal like pi-agent, smart like SWE-bench winners

SOTA Stack (March 2026):
- Models: Kimi K2 Thinking (Groq, free 30 RPM) + Qwen3-Coder-Next + MiniMax M2.5 ($0.09/problem)
- Framework: Minimal custom loop (no LangChain bloat)
- Sandboxes: Northflank microVMs OR local subprocess with Roche-like security
- Search: OpenAlex (unlimited), Tavily (1K/mo), Exa (free tier)
- Memory: Session-based with temporal decay

Key insight from SWE-bench research:
- Claude Opus 4.6 leads at 79.2%
- Kimi K2 Thinking outperforms base Kimi K2.5 (43.8% vs 37.9%)
- Qwen3-Coder-Next: 3B params, top 2 by pass@5, great for cost-sensitive
- MiniMax M2.5: $0.09 per problem, excellent value
- Gemini 3 Flash Preview: 76.2%, outperforms Pro on SWE-bench despite smaller

pi-agent inspired minimal design:
- Just 4 tools: read, write, edit, bash
- Tiny agent loop, super hackable
- No sub-agents by default (add only when needed)
"""
import asyncio
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field, asdict
from typing import Optional, Callable
from pathlib import Path
from datetime import datetime, timedelta
import traceback

# Configuration
AGENT_DIR = Path.home() / ".jarvis" / "code_agent"
AGENT_DIR.mkdir(parents=True, exist_ok=True)

WORKSPACE_DIR = AGENT_DIR / "workspace"
WORKSPACE_DIR.mkdir(exist_ok=True)

SESSIONS_DIR = AGENT_DIR / "sessions"
SESSIONS_DIR.mkdir(exist_ok=True)

MEMORY_DIR = AGENT_DIR / "memory"
MEMORY_DIR.mkdir(exist_ok=True)

log = logging.getLogger(__name__)

@dataclass
class ToolResult:
    success: bool
    content: str = ""
    error: str = ""
    tool: str = ""
    tool_call_id: str = ""
    duration_ms: float = 0

@dataclass
class AgentMessage:
    role: str  # "user", "assistant", "tool", "system"
    content: str
    tool_calls: list[dict] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)
    timestamp: datetime = field(default_factory=datetime.now)

@dataclass
class Session:
    id: str
    project_path: Optional[str] = None
    messages: list[AgentMessage] = field(default_factory=list)
    created_at: datetime = field(default_factory=datetime.now)
    last_active: datetime = field(default_factory=datetime.now)
    token_budget_used: int = 0
    iterations: int = 0
    context_window: int = 128_000

class MinimalAgentLoop:
    """
    Minimal agent loop — pi-agent core + OpenHands EventStream + MoatlessTools localization + OpenClaw decisions.

    SOTA patterns integrated:
      - EventStream: every action/observation is a typed, persistent event (replay, debug, checkpoint)
      - CodeLocalization: priority-ranked file list before editing (keyword + symbol + git churn + graph proximity)
      - DecisionLogger: log every decision + outcome for weekly self-improvement
    """

    def __init__(self, config: dict):
        self.config = config
        self.session: Optional[Session] = None
        self.providers = config["providers"]
        self.tools = self._setup_tools()
        self.streaming_callback: Optional[Callable] = None
        self.project_path: Optional[Path] = None
        self._repo_graph_cache: dict[str, object] = {}
        self._git_hotspots_cache: dict[str, list[tuple[str, int]]] = {}
        self._provider_success_rates: dict[str, float] = {}

        # SOTA: EventStream (OpenHands-inspired)
        from agents.sota_patterns import EventStream, DecisionLogger
        self.events = EventStream("pending", persist_dir=SESSIONS_DIR / "events")
        self.decisions = DecisionLogger()

    def _setup_tools(self) -> dict:
        """Setup the core tools + extended tools."""
        return {
            "read": {
                "description": "Read file contents",
                "params": {"path": "str", "offset": "int?"},
                "handler": self._tool_read
            },
            "write": {
                "description": "Write content to file",
                "params": {"path": "str", "content": "str"},
                "handler": self._tool_write
            },
            "edit": {
                "description": "Edit file by replacing old_str with new_str",
                "params": {"path": "str", "old_str": "str", "new_str": "str"},
                "handler": self._tool_edit
            },
            "bash": {
                "description": "Execute bash command",
                "params": {"command": "str", "timeout": "int?"},
                "handler": self._tool_bash
            },
            "glob": {
                "description": "Find files matching pattern",
                "params": {"pattern": "str", "root": "str?"},
                "handler": self._tool_glob
            },
            "grep": {
                "description": "Search for pattern in files",
                "params": {"pattern": "str", "path": "str?", "ext": "str?"},
                "handler": self._tool_grep
            },
            "web_search": {
                "description": "Search the web for information",
                "params": {"query": "str", "max_results": "int?"},
                "handler": self._tool_web_search
            },
            "academic_search": {
                "description": "Search academic papers",
                "params": {"query": "str", "max_results": "int?"},
                "handler": self._tool_academic_search
            },
            # ── Extended tools ─────────────────────────────────────────────
            "lint": {
                "description": "Lint and auto-fix a Python file using Ruff",
                "params": {"path": "str"},
                "handler": self._tool_lint
            },
            "typecheck": {
                "description": "Type-check a Python file using BasedPyright",
                "params": {"path": "str"},
                "handler": self._tool_typecheck
            },
            "test": {
                "description": "Run pytest on a file or directory",
                "params": {"path": "str"},
                "handler": self._tool_test
            },
            "repo_map": {
                "description": "Get a structural map of a codebase directory",
                "params": {"root": "str"},
                "handler": self._tool_repo_map
            },
            "open_scale_search": {
                "description": "Search across free Open Scale sources (OpenAlex, arXiv, Wikipedia, HuggingFace, etc.)",
                "params": {"query": "str", "intent": "str?"},
                "handler": self._tool_open_scale_search
            },
            "diagnose": {
                "description": "Diagnose a Python traceback and suggest fixes",
                "params": {"traceback_text": "str"},
                "handler": self._tool_diagnose
            },
            "analyze_graph": {
                "description": "Analyze codebase: build graph, find bottlenecks, detect module boundaries, mine git history",
                "params": {"root": "str"},
                "handler": self._tool_analyze_graph
            },
            "generate_tests": {
                "description": "Generate pytest test skeleton for a source file",
                "params": {"path": "str"},
                "handler": self._tool_generate_tests
            },
            "mcp_call": {
                "description": "Call a tool on an MCP server (Model Context Protocol)",
                "params": {"server": "str", "tool": "str", "args": "dict?"},
                "handler": self._tool_mcp_call
            },
            "localize": {
                "description": "MoatlessTools-style: find the most relevant files for a task using keyword, symbol, git churn, and graph signals",
                "params": {"task": "str", "root": "str?"},
                "handler": self._tool_localize
            },
            "semantic_search": {
                "description": "Search the project-local semantic index for code/text chunks relevant to the task",
                "params": {"query": "str", "top_k": "int?", "root": "str?"},
                "handler": self._tool_semantic_search
            },
        }

    def _emit_agent_event(
        self,
        message: str,
        *,
        stage: str = "",
        status: str = "",
        iteration: int | None = None,
        tool: str = "",
        detail: str = "",
        provider: str = "",
    ) -> None:
        """Emit a concise structured event for the agent panel."""
        if not self.streaming_callback:
            return
        payload = {"message": message}
        if stage:
            payload["stage"] = stage
        if status:
            payload["status"] = status
        if iteration is not None:
            payload["iteration"] = iteration
        if tool:
            payload["tool"] = tool
        if detail:
            payload["detail"] = detail
        if provider:
            payload["provider"] = provider
        try:
            self.streaming_callback(payload)
        except Exception:
            pass

    def _summarize_tool_result(self, result: ToolResult) -> tuple[str, str]:
        """Summarize a tool result for the UI instead of dumping raw payloads."""
        if not result.success:
            return (
                f"{result.tool} failed",
                (result.error or "unknown error").strip()[:220],
            )

        content = (result.content or "").strip()

        if result.tool == "analyze_graph":
            try:
                data = json.loads(content)
                resolved_root = data.get("resolved_root", "")
                if not data.get("files"):
                    return (
                        "codebase graph analyzed",
                        f"no files detected at {resolved_root or 'resolved root'}",
                    )
                return (
                    "codebase graph analyzed",
                    f"{len(data.get('files', []) or [])} files · {data.get('nodes', 0)} nodes · "
                    f"{len(data.get('bottlenecks', []) or [])} bottlenecks",
                )
            except Exception:
                pass

        if result.tool == "diagnose":
            try:
                data = json.loads(content)
                root_cause = data.get("root_cause", "") or data.get("message", "")
                return ("diagnosis generated", f"{data.get('error_type', 'error')}: {root_cause}"[:220])
            except Exception:
                pass

        if result.tool == "open_scale_search":
            try:
                data = json.loads(content)
                return ("research sweep completed", f"{len(data)} sources returned")
            except Exception:
                pass

        if result.tool == "repo_map":
            first_two = " · ".join(line.strip() for line in content.splitlines()[:2] if line.strip())
            return ("repository map built", first_two[:220])

        if result.tool == "localize":
            lines = [line.strip() for line in content.splitlines() if line.strip()]
            if lines:
                head = lines[0]
                if head.startswith("Top 0 relevant files"):
                    return ("relevant files localized", head[:220])
                candidate = lines[1] if len(lines) > 1 else head
                return ("relevant files localized", candidate[:220])
            return ("relevant files localized", "")

        if result.tool == "semantic_search":
            try:
                data = json.loads(content)
                if not data:
                    return ("semantic project search completed", "no semantic matches found")
                top = data[0]
                return (
                    "semantic project search completed",
                    f"{len(data)} matches · top: {top.get('path', 'unknown')} · score {top.get('score', 0)}",
                )
            except Exception:
                pass

        if result.tool in {"write", "edit"}:
            return (f"{result.tool} completed", content[:220])

        if result.tool == "read":
            first_line = next((line.strip() for line in content.splitlines() if line.strip()), "")
            return ("file read", first_line[:220])

        return (
            f"{result.tool} completed",
            re.sub(r"\s+", " ", content).strip()[:220],
        )

    def _task_needs_tools(self, task: str) -> bool:
        """Heuristically detect whether the task should favor tool-capable providers."""
        task_lower = task.lower()
        signals = (
            "write", "implement", "create", "fix", "debug", "refactor",
            "edit", "patch", "test", "lint", "typecheck", "review",
            "inspect", "localize", "analyze", "analyse", "search", "measure",
            "benchmark", "workflow", "repo", "codebase",
        )
        return any(signal in task_lower for signal in signals)

    def _provider_supports_tools(self, provider: str) -> bool:
        """Return True when a provider can accept function/tool calls."""
        provider_cfg = self.providers.get(provider, {})
        if provider_cfg.get("supports_function_calling"):
            return True
        # Gemini-backed providers in this repo still accept tool declarations via the adapter.
        return provider.startswith("gemma")

    def _choose_provider(self, candidates: list[str]) -> str:
        """Pick the best provider from a candidate list using recent history when available."""
        if not candidates:
            return "groq_kimi"

        best_provider = candidates[0]
        best_score = float("-inf")
        for rank, provider in enumerate(candidates):
            history = self._provider_success_rates.get(provider)
            score = (history if isinstance(history, (int, float)) else 0.0) * 3.0
            score += 0.4 if self._provider_supports_tools(provider) else 0.0
            score -= rank * 0.25
            if score > best_score:
                best_score = score
                best_provider = provider
        return best_provider

    def _get_repo_graph(self, root: str):
        """Build and cache a repo graph when localization can benefit from graph structure."""
        cache_key = str(Path(root).resolve())
        if cache_key in self._repo_graph_cache:
            return self._repo_graph_cache[cache_key]

        graph = None
        try:
            from agents.graph_intelligence import RepoGraph
            graph = RepoGraph.from_directory(cache_key, max_files=350)
        except Exception as exc:
            log.debug("Repo graph unavailable for %s: %s", cache_key, exc)

        self._repo_graph_cache[cache_key] = graph
        return graph

    def _get_git_hotspots(self, root: str) -> list[tuple[str, int]]:
        """Cache a lightweight git churn histogram for localization."""
        cache_key = str(Path(root).resolve())
        if cache_key in self._git_hotspots_cache:
            return self._git_hotspots_cache[cache_key]

        hotspots: list[tuple[str, int]] = []
        try:
            import collections
            import subprocess

            probe = subprocess.run(
                ["git", "-C", cache_key, "rev-parse", "--is-inside-work-tree"],
                capture_output=True,
                text=True,
                timeout=2,
            )
            if probe.returncode == 0 and probe.stdout.strip() == "true":
                log_result = subprocess.run(
                    [
                        "git", "-C", cache_key, "log",
                        "--since=180.days",
                        "--name-only",
                        "--pretty=format:",
                        "--max-count=400",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=6,
                )
                counts = collections.Counter(
                    line.strip() for line in log_result.stdout.splitlines() if line.strip()
                )
                hotspots = counts.most_common(40)
        except Exception as exc:
            log.debug("Git hotspots unavailable for %s: %s", cache_key, exc)

        self._git_hotspots_cache[cache_key] = hotspots
        return hotspots

    def _is_repo_analysis_task(self, task: str) -> bool:
        """Detect codebase-analysis tasks that benefit from deterministic preflight."""
        text = (task or "").lower()
        keywords = [
            "codebase", "repo", "repository", "project structure", "architecture",
            "capabilities", "bottleneck", "bottlenecks", "flaw", "flaws",
            "analyze this project", "understand this project", "audit this project",
            "structure of this codebase",
        ]
        return any(keyword in text for keyword in keywords)

    def _build_repo_analysis_context(self, task: str) -> str:
        """Collect deterministic repo-analysis context for analysis-heavy tasks."""
        if not self.project_path:
            return ""

        sections: list[str] = []
        root = str(self.project_path)

        self._emit_agent_event(
            "preflighting repository analysis",
            stage="preflight",
            status="running",
            detail=root,
        )

        graph_result = self._tool_analyze_graph(root)
        summary, detail = self._summarize_tool_result(graph_result)
        self._emit_agent_event(
            summary,
            stage="preflight",
            status="done" if graph_result.success else "failed",
            tool="analyze_graph",
            detail=detail,
        )
        if graph_result.success and graph_result.content:
            sections.append("[analyze_graph]\n" + graph_result.content[:6000])

        repo_map_result = self._tool_repo_map(root)
        summary, detail = self._summarize_tool_result(repo_map_result)
        self._emit_agent_event(
            summary,
            stage="preflight",
            status="done" if repo_map_result.success else "failed",
            tool="repo_map",
            detail=detail,
        )
        if repo_map_result.success and repo_map_result.content:
            sections.append("[repo_map]\n" + repo_map_result.content[:4000])

        semantic_result = self._tool_semantic_search(task, top_k=8, root=root)
        summary, detail = self._summarize_tool_result(semantic_result)
        self._emit_agent_event(
            summary,
            stage="preflight",
            status="done" if semantic_result.success else "failed",
            tool="semantic_search",
            detail=detail,
        )
        if semantic_result.success and semantic_result.content:
            sections.append("[semantic_search]\n" + semantic_result.content[:3000])

        localize_result = self._tool_localize(task, root)
        summary, detail = self._summarize_tool_result(localize_result)
        self._emit_agent_event(
            summary,
            stage="preflight",
            status="done" if localize_result.success else "failed",
            tool="localize",
            detail=detail,
        )
        if localize_result.success and localize_result.content:
            sections.append("[localize]\n" + localize_result.content[:3000])

        if not sections:
            return ""

        return (
            "Repository analysis preflight. Use this evidence to answer with concrete file/folder-level detail. "
            "Respond with sections: Overview, Structure, Capabilities, Bottlenecks, Flaws, Highest-Impact Fixes. "
            "Name actual directories, modules, and workflows from the evidence. Avoid vague summaries like "
            "'this appears to be a complex Python project'.\n\n"
            + "\n\n".join(sections)
        )

    # ═══════════════════════════════════════════════════════════════
    # TOOL HANDLERS
    # ═══════════════════════════════════════════════════════════════

    def _tool_read(self, path: str, offset: int = 0) -> ToolResult:
        """Read file with workspace validation."""
        start = time.time()
        try:
            full_path = self._resolve_path(path)
            if not full_path.exists():
                return ToolResult(success=False, error=f"File not found: {path}", tool="read", duration_ms=0)

            content = full_path.read_text(errors="replace")
            if offset > 0:
                lines = content.split("\n")
                content = "\n".join(lines[offset:offset+100])

            return ToolResult(success=True, content=content, tool="read", duration_ms=(time.time()-start)*1000)
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="read", duration_ms=(time.time()-start)*1000)

    def _tool_write(self, path: str, content: str) -> ToolResult:
        """Write file with workspace validation."""
        start = time.time()
        try:
            full_path = self._resolve_path(path)
            full_path.parent.mkdir(parents=True, exist_ok=True)
            full_path.write_text(content)
            return ToolResult(
                success=True,
                content=f"Wrote {len(content)} bytes to {path}",
                tool="write",
                duration_ms=(time.time()-start)*1000
            )
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="write", duration_ms=(time.time()-start)*1000)

    def _tool_edit(self, path: str, old_str: str, new_str: str) -> ToolResult:
        """Edit file with string replacement."""
        start = time.time()
        try:
            full_path = self._resolve_path(path)
            if not full_path.exists():
                return ToolResult(success=False, error=f"File not found: {path}", tool="edit")

            content = full_path.read_text()
            if old_str not in content:
                return ToolResult(success=False, error="Pattern not found in file", tool="edit")

            new_content = content.replace(old_str, new_str, 1)
            full_path.write_text(new_content)

            return ToolResult(
                success=True,
                content=f"Replaced {len(old_str)} chars with {len(new_str)} chars",
                tool="edit",
                duration_ms=(time.time()-start)*1000
            )
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="edit", duration_ms=(time.time()-start)*1000)

    def _tool_bash(self, command: str, timeout: int = 30) -> ToolResult:
        """Execute bash command with security checks."""
        start = time.time()
        try:
            # Security: block dangerous commands
            dangerous = ["rm -rf /", "dd if=", "mkfs", ":(){:|:&};:", "curl http", "wget http"]
            for pattern in dangerous:
                if pattern in command:
                    return ToolResult(success=False, error=f"Command blocked: {pattern}", tool="bash")

            import subprocess
            result = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=str(WORKSPACE_DIR)
            )

            output = result.stdout[:100_000] + (result.stderr[:50_000] if result.stderr else "")
            return ToolResult(
                success=result.returncode == 0,
                content=output,
                error=f"Exit code: {result.returncode}" if result.returncode != 0 else "",
                tool="bash",
                duration_ms=(time.time()-start)*1000
            )
        except subprocess.TimeoutExpired:
            return ToolResult(success=False, error="Command timed out", tool="bash", duration_ms=(time.time()-start)*1000)
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="bash", duration_ms=(time.time()-start)*1000)

    def _tool_glob(self, pattern: str, root: str = ".") -> ToolResult:
        """Find files matching pattern."""
        start = time.time()
        try:
            root_path = self._resolve_path(root)
            files = list(root_path.rglob(pattern))
            return ToolResult(
                success=True,
                content=json.dumps([str(f.relative_to(root_path)) for f in files[:100]]),
                tool="glob",
                duration_ms=(time.time()-start)*1000
            )
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="glob", duration_ms=(time.time()-start)*1000)

    def _tool_grep(self, pattern: str, path: str = ".", ext: str = None) -> ToolResult:
        """Grep pattern in files."""
        start = time.time()
        try:
            import subprocess
            root_path = self._resolve_path(path)

            cmd = ["grep", "-r", "-n", pattern, str(root_path)]
            if ext:
                cmd.extend(["--include", f"*.{ext}"])

            result = subprocess.run(cmd, capture_output=True, text=True)
            matches = result.stdout.strip().split("\n")[:100]

            return ToolResult(
                success=True,
                content=json.dumps(matches),
                tool="grep",
                duration_ms=(time.time()-start)*1000
            )
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="grep", duration_ms=(time.time()-start)*1000)

    async def _tool_web_search(self, query: str, max_results: int = 5) -> ToolResult:
        """Search web using Tavily or Exa."""
        start = time.time()
        try:
            from agents.integrations.search import search_web
            results = await search_web(query, max_results=max_results)
            return ToolResult(
                success=True,
                content=json.dumps(results),
                tool="web_search",
                duration_ms=(time.time()-start)*1000
            )
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="web_search", duration_ms=(time.time()-start)*1000)

    async def _tool_academic_search(self, query: str, max_results: int = 5) -> ToolResult:
        """Search academic papers using OpenAlex."""
        start = time.time()
        try:
            from agents.integrations.search import search_academic
            results = await search_academic(query, max_results=max_results)
            return ToolResult(
                success=True,
                content=json.dumps(results),
                tool="academic_search",
                duration_ms=(time.time()-start)*1000
            )
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="academic_search", duration_ms=(time.time()-start)*1000)

    def _resolve_path(self, path: str) -> Path:
        """Resolve path within workspace or any whitelisted project directory."""
        from config import PROJECT_DIRS

        if path.startswith("/"):
            full_path = Path(path)
        else:
            # Relative: check project_path first, then workspace
            base = self.project_path or WORKSPACE_DIR
            full_path = base / path

        try:
            full_path = full_path.resolve()
        except Exception:
            return WORKSPACE_DIR

        # Allow access if path is inside workspace OR any whitelisted project dir
        allowed_roots = [WORKSPACE_DIR.resolve()] + [p.resolve() for p in PROJECT_DIRS]
        if self.project_path:
            allowed_roots.append(self.project_path.resolve())

        if any(str(full_path).startswith(str(r)) for r in allowed_roots):
            return full_path

        log.warning("Path outside allowed roots, redirecting: %s", full_path)
        return WORKSPACE_DIR / "security_violation"

    # ═══════════════════════════════════════════════════════════════
    # EXTENDED TOOL HANDLERS
    # ═══════════════════════════════════════════════════════════════

    async def _tool_lint(self, path: str) -> ToolResult:
        """Lint and auto-fix a Python file."""
        start = time.time()
        try:
            from agents.verification import lint_and_fix
            full_path = self._resolve_path(path)
            result = await lint_and_fix(str(full_path))
            return ToolResult(
                success=result.passed,
                content=json.dumps({"passed": result.passed, "issues": result.issues[:20], "fixed": result.auto_fixed}),
                tool="lint",
                duration_ms=(time.time()-start)*1000
            )
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="lint", duration_ms=(time.time()-start)*1000)

    async def _tool_typecheck(self, path: str) -> ToolResult:
        """Type-check a Python file."""
        start = time.time()
        try:
            from agents.verification import typecheck_python
            full_path = self._resolve_path(path)
            result = await typecheck_python(str(full_path))
            return ToolResult(
                success=result.passed,
                content=json.dumps({"passed": result.passed, "issues": result.issues[:20]}),
                tool="typecheck",
                duration_ms=(time.time()-start)*1000
            )
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="typecheck", duration_ms=(time.time()-start)*1000)

    async def _tool_test(self, path: str) -> ToolResult:
        """Run pytest on a file or directory."""
        start = time.time()
        try:
            from agents.verification import run_tests
            full_path = self._resolve_path(path)
            result = await run_tests(str(full_path))
            return ToolResult(
                success=result.passed,
                content=json.dumps({"passed": result.passed, "output": result.output[:5000]}),
                tool="test",
                duration_ms=(time.time()-start)*1000
            )
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="test", duration_ms=(time.time()-start)*1000)

    def _tool_repo_map(self, root: str) -> ToolResult:
        """Build a structural map of a codebase directory."""
        start = time.time()
        try:
            from agents.code_intelligence import build_repo_map
            full_path = self._resolve_path(root)
            repo_map = build_repo_map(str(full_path))
            total_files = len(repo_map.files)
            lang_summary = ", ".join(
                f"{lang}:{count}" for lang, count in sorted(repo_map.languages.items(), key=lambda item: (-item[1], item[0]))[:8]
            )
            summary = (
                f"Files: {total_files}, Symbols: {repo_map.total_symbols}, Lines: {repo_map.total_lines}\n"
                f"Languages: {lang_summary or 'unknown'}\n"
            )
            for fa in repo_map.files[:30]:
                symbols = ", ".join(f"{s.kind}:{s.name}" for s in fa.symbols[:10])
                try:
                    rel_path = str(Path(fa.path).resolve().relative_to(full_path.resolve()))
                except Exception:
                    rel_path = fa.path
                summary += f"  {rel_path}: {symbols}\n"
            return ToolResult(
                success=True,
                content=summary,
                tool="repo_map",
                duration_ms=(time.time()-start)*1000
            )
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="repo_map", duration_ms=(time.time()-start)*1000)

    async def _tool_open_scale_search(self, query: str, intent: str = "default") -> ToolResult:
        """Search across Open Scale sources."""
        start = time.time()
        try:
            from agents.open_scale import route_and_search
            results = await route_and_search(query, intent, max_results=10)
            formatted = [{"title": r.title, "url": r.url, "source": r.source, "year": r.year} for r in results]
            return ToolResult(
                success=True,
                content=json.dumps(formatted),
                tool="open_scale_search",
                duration_ms=(time.time()-start)*1000
            )
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="open_scale_search", duration_ms=(time.time()-start)*1000)

    def _tool_diagnose(self, traceback_text: str) -> ToolResult:
        """Diagnose a traceback and suggest fixes."""
        start = time.time()
        try:
            from agents.diagnostics import diagnose_traceback
            d = diagnose_traceback(traceback_text)
            return ToolResult(
                success=True,
                content=json.dumps({
                    "error_type": d.error_type,
                    "root_cause": d.root_cause,
                    "suggested_fix": d.suggested_fix,
                    "confidence": d.confidence,
                    "category": d.category,
                }),
                tool="diagnose",
                duration_ms=(time.time()-start)*1000
            )
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="diagnose", duration_ms=(time.time()-start)*1000)

    def _tool_analyze_graph(self, root: str) -> ToolResult:
        """Analyze codebase graph: bottlenecks, modules, git hotspots, co-change coupling."""
        start = time.time()
        try:
            from agents.graph_intelligence import analyze_codebase
            requested_root = root or str(self.project_path or WORKSPACE_DIR)
            full_path = self._resolve_path(requested_root)
            analysis = analyze_codebase(str(full_path))
            if self.project_path and not analysis.get("files"):
                project_root = self.project_path.resolve()
                if full_path != project_root:
                    full_path = project_root
                    analysis = analyze_codebase(str(full_path))
                    analysis["root_fallback_used"] = True
            analysis["requested_root"] = requested_root
            analysis["resolved_root"] = str(full_path)
            return ToolResult(
                success=True,
                content=json.dumps(analysis, default=str),
                tool="analyze_graph",
                duration_ms=(time.time()-start)*1000
            )
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="analyze_graph", duration_ms=(time.time()-start)*1000)

    def _tool_generate_tests(self, path: str) -> ToolResult:
        """Generate pytest test skeleton for a source file."""
        start = time.time()
        try:
            from agents.graph_intelligence import generate_test_skeleton
            full_path = self._resolve_path(path)
            skeleton = generate_test_skeleton(str(full_path), root=str(self.project_path or "."))
            return ToolResult(
                success=True,
                content=skeleton,
                tool="generate_tests",
                duration_ms=(time.time()-start)*1000
            )
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="generate_tests", duration_ms=(time.time()-start)*1000)

    async def _tool_mcp_call(self, server: str, tool: str, args: dict = None) -> ToolResult:
        """Call a tool on an MCP server."""
        start = time.time()
        try:
            if not hasattr(self, '_mcp_registry'):
                from agents.mcp_client import MCPRegistry
                self._mcp_registry = MCPRegistry()
                mcp_config = Path.home() / ".jarvis" / "mcp.json"
                if mcp_config.exists():
                    self._mcp_registry.load_config(str(mcp_config))
            result = await self._mcp_registry.call_tool(server, tool, args)
            return ToolResult(
                success=True,
                content=str(result),
                tool="mcp_call",
                duration_ms=(time.time()-start)*1000
            )
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="mcp_call", duration_ms=(time.time()-start)*1000)

    def _tool_localize(self, task: str, root: str = None) -> ToolResult:
        """MoatlessTools-style file localization: find the most relevant files for a task."""
        start = time.time()
        try:
            from agents.sota_patterns import localize_files
            target_root = str(self._resolve_path(root)) if root else str(self.project_path or WORKSPACE_DIR)
            repo_graph = self._get_repo_graph(target_root)
            git_hotspots = self._get_git_hotspots(target_root)
            ranked = localize_files(
                task,
                target_root,
                top_n=15,
                repo_graph=repo_graph,
                git_hotspots=git_hotspots,
            )
            if not ranked and self.project_path:
                project_root = str(self.project_path.resolve())
                if target_root != project_root:
                    target_root = project_root
                    repo_graph = self._get_repo_graph(target_root)
                    git_hotspots = self._get_git_hotspots(target_root)
                    ranked = localize_files(
                        task,
                        target_root,
                        top_n=15,
                        repo_graph=repo_graph,
                        git_hotspots=git_hotspots,
                    )
            output = []
            for fs in ranked:
                reasons = ", ".join(fs.reasons[:5])
                output.append(f"  {fs.score:.1f}  {fs.path}  ({reasons})")
            return ToolResult(
                success=True,
                content=f"Top {len(ranked)} relevant files in {target_root}:\n" + "\n".join(output),
                tool="localize",
                duration_ms=(time.time()-start)*1000
            )
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="localize", duration_ms=(time.time()-start)*1000)

    def _tool_semantic_search(self, query: str, top_k: int = 8, root: str = None) -> ToolResult:
        """Search the project-local semantic index."""
        start = time.time()
        try:
            from agents.project_index import search_project_index
            target_root = str(self._resolve_path(root)) if root else str(self.project_path or WORKSPACE_DIR)
            results = search_project_index(target_root, query, top_k=top_k)
            return ToolResult(
                success=True,
                content=json.dumps(results, ensure_ascii=False),
                tool="semantic_search",
                duration_ms=(time.time() - start) * 1000,
            )
        except Exception as e:
            return ToolResult(success=False, error=str(e), tool="semantic_search", duration_ms=(time.time()-start)*1000)

    # ═══════════════════════════════════════════════════════════════
    # AGENT LOOP
    # ═══════════════════════════════════════════════════════════════

    async def run(self, task: str, project_path: str = None, max_iterations: int = 50) -> dict:
        """
        Run the minimal agent loop.
        Think → Tool Call → Observe → Repeat
        With: EventStream logging, decision tracking, per-iteration checkpointing.
        """
        session_id = str(uuid.uuid4())[:8]
        self.session = Session(
            id=session_id,
            project_path=project_path,
            context_window=self.config.get("context_window", 128_000)
        )
        candidate_path = Path(project_path).expanduser() if project_path else WORKSPACE_DIR
        try:
            candidate_path = candidate_path.resolve()
        except Exception:
            candidate_path = WORKSPACE_DIR.resolve()
        if not candidate_path.exists():
            candidate_path = WORKSPACE_DIR.resolve()
        if candidate_path.is_file():
            candidate_path = candidate_path.parent
        self.project_path = candidate_path
        self.session.project_path = str(self.project_path)

        # Init SOTA: EventStream + DecisionLogger for this session
        from agents.sota_patterns import EventStream, EventType, DecisionLogger
        self.events = EventStream(session_id, persist_dir=SESSIONS_DIR / "events")
        self.decisions = DecisionLogger(session_id)
        self._provider_success_rates = {}
        self.events.emit(EventType.TASK_START, {"task": task, "project_path": project_path})
        self._emit_agent_event(
            "agent session initialized",
            stage="setup",
            status="done",
            detail=f"{self.project_path} · {self.session.context_window // 1000}k context",
        )
        try:
            from agents.project_index import project_index_stats, index_project
            stats = project_index_stats(self.project_path)
            if stats.get("chunks", 0) == 0:
                self._emit_agent_event(
                    "building semantic project index",
                    stage="index",
                    status="running",
                    detail=str(self.project_path),
                )
                stats = index_project(self.project_path)
                self._emit_agent_event(
                    "semantic project index ready",
                    stage="index",
                    status="done",
                    detail=f"{stats.get('indexed_files', 0)} files · {stats.get('indexed_chunks', 0)} chunks",
                )
            else:
                self._emit_agent_event(
                    "semantic project index ready",
                    stage="index",
                    status="done",
                    detail=f"{stats.get('chunks', 0)} cached chunks",
                )
        except Exception as exc:
            self._emit_agent_event(
                "semantic index unavailable",
                stage="index",
                status="failed",
                detail=str(exc)[:220],
            )

        try:
            from agents.sota_patterns import evaluate_decision_logs
            analysis = evaluate_decision_logs(min_logs=1)
            if analysis.get("status") == "analyzed":
                self._provider_success_rates = {
                    name: float(rate)
                    for name, rate in (analysis.get("provider_success_rates", {}) or {}).items()
                }
        except Exception:
            self._provider_success_rates = {}

        # Build system prompt
        system_prompt = self._build_system_prompt()

        # Initialize messages
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": task}
        ]

        if self._is_repo_analysis_task(task):
            preflight_context = self._build_repo_analysis_context(task)
            if preflight_context:
                messages.append({
                    "role": "system",
                    "content": preflight_context
                })

        # Track context
        all_tool_results = []
        _checkpoint_every = 5  # Save checkpoint every N iterations

        for iteration in range(max_iterations):
            self.session.iterations = iteration + 1

            # ── Monitoring: memory guard ──
            try:
                import resource
                mem_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024)
                if mem_mb > 8000:  # 8GB hard cap for M4 Air
                    self._save_session(checkpoint_data={"messages": messages[-10:], "tool_results_count": len(all_tool_results)})
                    return {
                        "session_id": session_id,
                        "iterations": self.session.iterations,
                        "tool_results": all_tool_results,
                        "final_response": f"[ABORT] Memory limit reached ({mem_mb:.0f}MB). Session checkpointed for resumption.",
                        "checkpointed": True,
                    }
            except Exception:
                pass

            # ── Checkpoint periodically ──
            if iteration > 0 and iteration % _checkpoint_every == 0:
                self._save_session(checkpoint_data={"iteration": iteration, "tool_results_count": len(all_tool_results)})

            # Select provider based on task complexity
            provider = self._select_provider(task, iteration)
            self._emit_agent_event(
                f"iteration {iteration + 1}",
                stage="reasoning",
                status="running",
                iteration=iteration + 1,
                provider=provider,
                detail=f"{len(messages)} message(s) in context",
            )

            # ── SOTA: log LLM call event ──
            llm_event = self.events.emit(
                EventType.LLM_CALL,
                {"provider": provider, "iteration": iteration, "message_count": len(messages)},
                source="loop",
            )

            # Get LLM response
            response = await self._call_llm(provider, messages)

            self.events.emit(
                EventType.LLM_RESPONSE,
                {"has_content": bool(response.get("content")), "tool_calls": len(response.get("tool_calls", []))},
                source="loop",
                parent_id=llm_event.id,
            )

            if not response.get("content") and not response.get("tool_calls"):
                break

            # Handle tool calls
            if response.get("tool_calls"):
                tool_results = []
                for tool_call in response["tool_calls"]:
                    tool_name = tool_call.get("function", {}).get("name", "unknown")
                    self._emit_agent_event(
                        f"running {tool_name}",
                        stage="tool",
                        status="running",
                        iteration=iteration + 1,
                        tool=tool_name,
                    )

                    # ── SOTA: log decision (OpenClaw) ──
                    decision = self.decisions.log_decision(
                        task=task,
                        action=f"call_tool:{tool_name}",
                        reasoning=response.get("content", "")[:200],
                        provider=provider,
                    )

                    tc_event = self.events.emit(
                        EventType.TOOL_CALL, {"tool": tool_name, "args": tool_call.get("function", {}).get("arguments", "")[:200]},
                        source="loop",
                    )

                    t0 = time.time()
                    result = await self._execute_tool(tool_call)
                    elapsed_ms = (time.time() - t0) * 1000

                    # ── SOTA: log outcome (OpenClaw) ──
                    self.decisions.log_outcome(
                        decision, outcome=result.content[:200] if result.content else result.error[:200],
                        success=result.success, duration_ms=elapsed_ms, tools_used=[tool_name],
                        error=result.error,
                    )
                    self.events.emit(
                        EventType.TOOL_RESULT,
                        {"tool": tool_name, "success": result.success, "length": len(result.content or result.error)},
                        source="loop", parent_id=tc_event.id, duration_ms=elapsed_ms,
                    )

                    tool_results.append(result)
                    all_tool_results.append(result)

                    summary, detail = self._summarize_tool_result(result)
                    self._emit_agent_event(
                        summary,
                        stage="tool",
                        status="done" if result.success else "failed",
                        iteration=iteration + 1,
                        tool=result.tool,
                        detail=detail,
                    )

                # Add assistant message + tool results
                messages.append({
                    "role": "assistant",
                    "content": response.get("content", ""),
                    "tool_calls": response["tool_calls"]
                })

                # Add tool results
                for result in tool_results:
                    messages.append({
                        "role": "tool",
                        "tool_call_id": result.tool_call_id or result.tool,
                        "content": result.content or result.error
                    })

                # Check for completion
                if self._is_complete(tool_results):
                    break
            else:
                # Final response without tools
                self._emit_agent_event(
                    "final response drafted",
                    stage="final",
                    status="done",
                    iteration=iteration + 1,
                )
                messages.append({"role": "assistant", "content": response["content"]})
                break

        # Save session (final) + SOTA: persist event stream + decision log
        self.events.emit(EventType.TASK_COMPLETE, {
            "iterations": self.session.iterations,
            "tool_calls": len(all_tool_results),
            "success_rate": self.decisions.success_rate(),
        })
        self.events.save()
        self.decisions.save()
        self._save_session(checkpoint_data={"completed": True, "iterations": self.session.iterations})

        try:
            if datetime.now().weekday() == 6:
                from agents.heartbeat import optimize_prompts

                asyncio.create_task(optimize_prompts())
        except Exception:
            pass

        return {
            "session_id": session_id,
            "iterations": self.session.iterations,
            "tool_results": all_tool_results,
            "final_response": messages[-1].get("content", "") if messages else "",
            "event_summary": self.events.summary(),
            "decision_success_rate": self.decisions.success_rate(),
            "tool_count": len(all_tool_results),
        }

    def _build_system_prompt(self) -> str:
        """Build system prompt with all available tools."""
        return """You are Jarvis-Code, an elite coding agent with access to powerful tools.

Core tools:
- read(path, offset?): Read file contents
- write(path, content): Write content to file
- edit(path, old_str, new_str): Edit file by replacing old_str with new_str
- bash(command, timeout?): Execute bash command
- glob(pattern, root?): Find files matching pattern
- grep(pattern, path?, ext?): Search for pattern in files
- web_search(query, max_results?): Search the web
- academic_search(query, max_results?): Search academic papers

Intelligence tools:
- lint(path): Lint and auto-fix Python file with Ruff
- typecheck(path): Type-check Python file with BasedPyright
- test(path): Run pytest on file/directory
- repo_map(root): Get structural map of a codebase (symbols, classes, functions)
- open_scale_search(query, intent?): Search OpenAlex, arXiv, Wikipedia, HuggingFace, etc.
- diagnose(traceback_text): Diagnose error traceback and suggest fixes
- analyze_graph(root): Full codebase analysis (bottlenecks, modules, git hotspots, coupling)
- generate_tests(path): Generate pytest test skeleton for a source file
- localize(task, root?): Find the most relevant files for a task (MoatlessTools-style)
- semantic_search(query, top_k?, root?): Search the project-local semantic index for deep code/text matches
- mcp_call(server, tool, args?): Call any MCP-compatible tool server

Workflow:
1. FIRST: localize(task) to find the most relevant files
2. Explore: repo_map, semantic_search, glob, grep to understand structure
3. Research if needed: open_scale_search, web_search, academic_search
4. Make targeted edits (don't rewrite everything)
5. Verify: lint → typecheck → test
6. If tests fail: diagnose the traceback, then fix
7. Verify again until clean

End with a summary of what you did."""

    def _select_provider(self, task: str, iteration: int) -> str:
        """Select best provider based on task and iteration."""
        task_lower = task.lower()
        tool_hungry = self._task_needs_tools(task)

        # Code-heavy tasks → tool-capable providers first.
        if any(k in task_lower for k in ["write", "implement", "create", "fix", "debug", "refactor"]):
            candidates = ["groq_kimi", "sambanova", "gemma3_27b"]
        elif any(k in task_lower for k in ["research", "explain", "understand", "find", "analyze", "analyse"]):
            candidates = ["gemma3_27b", "groq_kimi", "sambanova"]
        elif iteration > 3 or "complex" in task_lower or "architecture" in task_lower:
            candidates = ["sambanova", "groq_kimi", "gemma3_27b"]
        else:
            candidates = ["cerebras_qwen", "groq_kimi", "sambanova"]

        if tool_hungry:
            tool_candidates = [p for p in candidates if self._provider_supports_tools(p)]
            candidates = tool_candidates or ["groq_kimi", "sambanova", "cerebras_qwen"]

        return self._choose_provider(candidates)

    async def _call_llm(
        self,
        provider: str,
        messages: list,
        attempted: Optional[set[str]] = None,
    ) -> dict:
        """Call LLM with streaming."""
        from agents.integrations.llm import chat_completion

        attempted = attempted or set()
        attempted.add(provider)
        response = ""
        tool_calls = []

        try:
            async for chunk in chat_completion(
                provider=provider,
                messages=messages,
                tools=self._get_tools_for_provider(provider),
                stream=True
            ):
                if chunk.get("content"):
                    response += chunk["content"]

                if chunk.get("tool_calls"):
                    tool_calls = self._merge_tool_calls(tool_calls, chunk["tool_calls"])

            return {"content": response, "tool_calls": tool_calls}

        except Exception as e:
            # Fallback to next provider
            fallback = self._get_fallback(provider)
            if fallback in attempted:
                raise RuntimeError(
                    f"All agent providers failed after trying: {', '.join(sorted(attempted))}"
                ) from e
            self._emit_agent_event(
                "provider failed, falling back",
                stage="provider",
                status="failed",
                provider=provider,
                detail=f"{provider} -> {fallback}",
            )
            return await self._call_llm(fallback, messages, attempted)

    def _get_tools_for_provider(self, provider: str) -> Optional[list]:
        """Get tools definition for provider (OpenAI-compatible)."""
        if self._provider_supports_tools(provider):
            return [
                {
                    "type": "function",
                    "function": {
                        "name": tool_name,
                        "description": tool["description"],
                        "parameters": {
                            "type": "object",
                            "properties": {
                                k: {"type": v.replace("?", "")} for k, v in tool["params"].items()
                            },
                            "required": [k for k, v in tool["params"].items() if not v.endswith("?")]
                        }
                    }
                }
                for tool_name, tool in self.tools.items()
            ]
        return None

    def _get_fallback(self, provider: str) -> str:
        """Get fallback provider."""
        fallbacks = {
            "groq_kimi": "sambanova",
            "sambanova": "gemma3_27b",
            "gemma3_27b": "cerebras_qwen",
            "cerebras_qwen": "groq_kimi"
        }
        return fallbacks.get(provider, "groq_kimi")

    def _merge_tool_calls(self, existing: list[dict], delta_calls: list[dict]) -> list[dict]:
        """Merge streamed tool-call deltas into complete tool call records."""
        merged = [json.loads(json.dumps(call)) for call in existing]

        for delta in delta_calls:
            idx = delta.get("index")
            target = None

            if isinstance(idx, int):
                while len(merged) <= idx:
                    merged.append({})
                target = merged[idx]
            else:
                delta_id = delta.get("id")
                if delta_id:
                    for call in merged:
                        if call.get("id") == delta_id:
                            target = call
                            break
                if target is None:
                    target = {}
                    merged.append(target)

            if delta.get("id"):
                target["id"] = delta["id"]
            if delta.get("type"):
                target["type"] = delta["type"]

            func_delta = delta.get("function", {}) or {}
            if func_delta:
                func_target = target.setdefault("function", {})
                if func_delta.get("name"):
                    func_target["name"] = func_delta["name"]
                if func_delta.get("arguments"):
                    func_target["arguments"] = (
                        func_target.get("arguments", "") + func_delta["arguments"]
                    )

        return [call for call in merged if call]

    async def _execute_tool(self, tool_call: dict) -> ToolResult:
        """Execute a tool call."""
        func = tool_call.get("function", {})
        name = func.get("name")
        tool_call_id = tool_call.get("id", "")

        try:
            args = json.loads(func.get("arguments", "{}"))
        except json.JSONDecodeError as exc:
            return ToolResult(
                success=False,
                error=f"Invalid tool arguments for {name or 'unknown'}: {exc}",
                tool=name or "unknown",
                tool_call_id=tool_call_id,
            )

        if name in self.tools:
            handler = self.tools[name]["handler"]
            if asyncio.iscoroutinefunction(handler):
                result = await handler(**args)
            else:
                result = handler(**args)
            result.tool_call_id = tool_call_id
            return result

        return ToolResult(
            success=False,
            error=f"Unknown tool: {name}",
            tool=name or "unknown",
            tool_call_id=tool_call_id,
        )

    def _is_complete(self, tool_results: list[ToolResult]) -> bool:
        """Check if task is complete."""
        # Look for "task complete" or "done" markers
        for result in tool_results[-3:]:
            if result.success and "done" in result.content.lower():
                return True
        return False

    def _save_session(self, checkpoint_data: dict | None = None):
        """Save session to disk with optional checkpoint data for resumption."""
        if not self.session:
            return

        session_file = SESSIONS_DIR / f"{self.session.id}.json"
        payload = {
            "id": self.session.id,
            "project_path": self.session.project_path,
            "created_at": self.session.created_at.isoformat(),
            "last_active": datetime.now().isoformat(),
            "iterations": self.session.iterations,
            "token_budget_used": self.session.token_budget_used,
        }
        if checkpoint_data:
            payload["checkpoint"] = checkpoint_data
        try:
            session_file.write_text(json.dumps(payload, indent=2, default=str))
        except OSError as e:
            # Non-fatal: log and continue
            pass

    def _restore_session(self, session_id: str) -> bool:
        """Restore a previous session from disk."""
        session_file = SESSIONS_DIR / f"{session_id}.json"
        if not session_file.exists():
            return False
        try:
            data = json.loads(session_file.read_text())
            self.session = Session(
                id=data["id"],
                project_path=data.get("project_path"),
                iterations=data.get("iterations", 0),
                token_budget_used=data.get("token_budget_used", 0),
            )
            return True
        except Exception:
            return False

    def set_streaming_callback(self, callback: Callable):
        """Set streaming callback for real-time output."""
        self.streaming_callback = callback
