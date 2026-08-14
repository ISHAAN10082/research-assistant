"""
Sandboxed Execution Environment — uv-based isolation for code execution.

Provides:
  - uv run --with: run scripts with auto-installed deps in ephemeral venvs
  - subprocess isolation: all code runs in child process (no RAM bloat in main)
  - timeout + resource limits
  - Multi-language support detection
"""
import asyncio
import logging
import re
import shlex
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)

UV_BIN = shutil.which("uv") or "uv"
PYTHON_BIN = shutil.which("python3") or "python3"
NODE_BIN = shutil.which("node") or "node"

# Hard limits for M4 Air (16GB)
MAX_EXEC_TIME_S = 120
MAX_OUTPUT_BYTES = 500_000

# Allowlist of safe top-level commands for run_command
_ALLOWED_COMMANDS = frozenset({
    "ls", "cat", "head", "tail", "grep", "find", "wc", "sort", "uniq",
    "echo", "which", "pwd", "env", "date", "uname", "file", "diff",
    "git", "python3", "python", "pip", "uv", "node", "npm", "npx",
    "cargo", "rustc", "go", "make", "cmake", "ruff", "basedpyright",
    "pytest", "typst", "mmdc", "manim", "curl", "wget", "jq", "sed",
    "awk", "tr", "cut", "tee", "xargs",
})


@dataclass(slots=True)
class ExecResult:
    """Result of sandboxed code execution."""
    success: bool
    stdout: str
    stderr: str
    exit_code: int
    duration_ms: float
    language: str
    truncated: bool = False


def _has_uv() -> bool:
    return shutil.which("uv") is not None


def _validate_cwd(cwd: str | None) -> str | None:
    """Validate working directory is a real local path (no traversal)."""
    if cwd is None:
        return None
    resolved = Path(cwd).resolve()
    # Block obvious escapes — must be under /Users, /tmp, or /var. Roots are
    # resolved too (macOS symlinks /tmp -> /private/tmp, /var -> /private/var),
    # and containment is path-segment-aware, not a string prefix — a sibling
    # like "workspace_backup" must not pass a check meant for "workspace".
    safe_roots = (
        Path.home().resolve(),
        Path("/tmp").resolve(),
        Path("/var/folders").resolve(),
    )
    if not any(resolved.is_relative_to(root) for root in safe_roots):
        log.warning("Blocked cwd outside safe prefix: %s", cwd)
        return None
    return str(resolved)


async def _kill_proc_safely(proc: asyncio.subprocess.Process) -> None:
    """Kill a subprocess and drain its pipes to avoid FD leaks."""
    try:
        proc.kill()
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(proc.wait(), timeout=5)
    except asyncio.TimeoutError:
        pass


async def run_python(
    code: str,
    *,
    deps: list[str] | None = None,
    timeout: int = MAX_EXEC_TIME_S,
    cwd: str | None = None,
) -> ExecResult:
    """
    Run Python code in an isolated subprocess.
    If deps are specified and uv is available, uses `uv run --with`.
    """
    import time
    start = time.monotonic()
    cwd = _validate_cwd(cwd)

    try:
        tmp = tempfile.NamedTemporaryFile(
            suffix=".py", mode="w", delete=False, dir=cwd
        )
        tmp.write(code)
        tmp.close()
        script_path = tmp.name
    except OSError as e:
        return ExecResult(
            success=False, stdout="", stderr=f"Failed to create temp file: {e}",
            exit_code=-1, duration_ms=0, language="python",
        )

    try:
        if deps and _has_uv():
            cmd = [UV_BIN, "run", "--with", ",".join(deps), script_path]
        else:
            cmd = [PYTHON_BIN, script_path]

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
        )
        try:
            stdout_raw, stderr_raw = await asyncio.wait_for(
                proc.communicate(), timeout=timeout
            )
        except asyncio.TimeoutError:
            await _kill_proc_safely(proc)
            elapsed = (time.monotonic() - start) * 1000
            return ExecResult(
                success=False, stdout="", stderr=f"Timeout after {timeout}s",
                exit_code=-1, duration_ms=elapsed, language="python",
            )

        stdout = stdout_raw.decode(errors="replace")
        stderr = stderr_raw.decode(errors="replace")
        truncated = False
        if len(stdout) > MAX_OUTPUT_BYTES:
            stdout = stdout[:MAX_OUTPUT_BYTES] + "\n... (truncated)"
            truncated = True

        elapsed = (time.monotonic() - start) * 1000
        rc = proc.returncode
        return ExecResult(
            success=rc == 0,
            stdout=stdout, stderr=stderr,
            exit_code=rc if rc is not None else -1,
            duration_ms=elapsed, language="python",
            truncated=truncated,
        )
    finally:
        Path(script_path).unlink(missing_ok=True)


async def run_command(
    command: str,
    *,
    timeout: int = MAX_EXEC_TIME_S,
    cwd: str | None = None,
) -> ExecResult:
    """Run a shell command in subprocess with timeout. Allowlist-based security."""
    import time
    start = time.monotonic()
    cwd = _validate_cwd(cwd)

    # Security: allowlist — parse first token and verify it's permitted
    try:
        tokens = shlex.split(command)
    except ValueError:
        return ExecResult(
            success=False, stdout="",
            stderr="Invalid command syntax (unmatched quotes)",
            exit_code=-1, duration_ms=0, language="shell",
        )
    if not tokens:
        return ExecResult(
            success=False, stdout="", stderr="Empty command",
            exit_code=-1, duration_ms=0, language="shell",
        )

    base_cmd = Path(tokens[0]).name  # strip path: /usr/bin/git → git
    if base_cmd not in _ALLOWED_COMMANDS:
        return ExecResult(
            success=False, stdout="",
            stderr=f"Command '{base_cmd}' not in allowlist",
            exit_code=-1, duration_ms=0, language="shell",
        )

    # Run as exec (not shell) to prevent injection via ; | && etc.
    proc = await asyncio.create_subprocess_exec(
        *tokens,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
    )
    try:
        stdout_raw, stderr_raw = await asyncio.wait_for(
            proc.communicate(), timeout=timeout
        )
    except asyncio.TimeoutError:
        await _kill_proc_safely(proc)
        elapsed = (time.monotonic() - start) * 1000
        return ExecResult(
            success=False, stdout="",
            stderr=f"Timeout after {timeout}s",
            exit_code=-1, duration_ms=elapsed, language="shell",
        )

    stdout = stdout_raw.decode(errors="replace")
    stderr = stderr_raw.decode(errors="replace")
    truncated = len(stdout) > MAX_OUTPUT_BYTES
    if truncated:
        stdout = stdout[:MAX_OUTPUT_BYTES] + "\n... (truncated)"

    elapsed = (time.monotonic() - start) * 1000
    rc = proc.returncode
    return ExecResult(
        success=rc == 0,
        stdout=stdout, stderr=stderr,
        exit_code=rc if rc is not None else -1,
        duration_ms=elapsed, language="shell",
        truncated=truncated,
    )


async def run_node(
    code: str,
    *,
    timeout: int = MAX_EXEC_TIME_S,
    cwd: str | None = None,
) -> ExecResult:
    """Run JavaScript/TypeScript via Node."""
    import time
    start = time.monotonic()
    cwd = _validate_cwd(cwd)

    try:
        tmp = tempfile.NamedTemporaryFile(
            suffix=".mjs", mode="w", delete=False, dir=cwd
        )
        tmp.write(code)
        tmp.close()
        script_path = tmp.name
    except OSError as e:
        return ExecResult(
            success=False, stdout="", stderr=f"Failed to create temp file: {e}",
            exit_code=-1, duration_ms=0, language="javascript",
        )

    try:
        proc = await asyncio.create_subprocess_exec(
            NODE_BIN, script_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
        )
        try:
            stdout_raw, stderr_raw = await asyncio.wait_for(
                proc.communicate(), timeout=timeout
            )
        except asyncio.TimeoutError:
            await _kill_proc_safely(proc)
            elapsed = (time.monotonic() - start) * 1000
            return ExecResult(
                success=False, stdout="",
                stderr=f"Timeout after {timeout}s",
                exit_code=-1, duration_ms=elapsed, language="javascript",
            )

        stdout = stdout_raw.decode(errors="replace")
        stderr = stderr_raw.decode(errors="replace")
        elapsed = (time.monotonic() - start) * 1000
        rc = proc.returncode
        return ExecResult(
            success=rc == 0,
            stdout=stdout, stderr=stderr,
            exit_code=rc if rc is not None else -1,
            duration_ms=elapsed, language="javascript",
        )
    finally:
        Path(script_path).unlink(missing_ok=True)


def detect_language(file_path: str) -> str:
    """Detect language from file extension."""
    ext_map = {
        ".py": "python", ".js": "javascript", ".ts": "typescript",
        ".jsx": "jsx", ".tsx": "tsx", ".rs": "rust", ".go": "go",
        ".java": "java", ".c": "c", ".cpp": "cpp", ".h": "c",
        ".hpp": "cpp", ".rb": "ruby", ".swift": "swift",
        ".kt": "kotlin", ".jl": "julia", ".r": "r", ".R": "r",
        ".sh": "shell", ".bash": "shell", ".zsh": "shell",
        ".sql": "sql", ".html": "html", ".css": "css",
        ".json": "json", ".yaml": "yaml", ".yml": "yaml",
        ".toml": "toml", ".md": "markdown", ".tex": "latex",
    }
    suffix = Path(file_path).suffix.lower()
    return ext_map.get(suffix, "unknown")
