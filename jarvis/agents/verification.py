"""
Verification Engine — Ruff linting + BasedPyright type checking + test runner.

All tools run as subprocesses (zero RAM impact on main process).
Ruff: 700+ rules, 10-100x faster than flake8 (~5ms for most files).
BasedPyright: strict type checking for Python.
Test runner: pytest subprocess with output capture.
"""
import asyncio
import json
import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass(slots=True)
class LintResult:
    """Result from linting a file."""
    path: str
    tool: str  # "ruff", "pyright", "eslint"
    issues: list[dict] = field(default_factory=list)
    error: str = ""
    passed: bool = True

    @property
    def summary(self) -> str:
        if self.error:
            return f"{self.tool}: error — {self.error}"
        if not self.issues:
            return f"{self.tool}: clean"
        return f"{self.tool}: {len(self.issues)} issues"


@dataclass(slots=True)
class TestResult:
    """Result from running tests."""
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    output: str = ""
    duration_ms: float = 0
    success: bool = True


async def lint_python(path: str, *, fix: bool = False) -> LintResult:
    """
    Lint a Python file with Ruff (subprocess, zero RAM).
    Returns structured issues list.
    """
    if not Path(path).is_file():
        return LintResult(path=path, tool="ruff", error=f"File not found: {path}")

    ruff = shutil.which("ruff")
    if not ruff:
        return LintResult(path=path, tool="ruff", error="ruff not installed")

    cmd = [ruff, "check", "--output-format=json"]
    if fix:
        cmd.append("--fix")
    cmd.append(path)

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return LintResult(path=path, tool="ruff", error="ruff timed out (30s)")

    issues = []
    try:
        data = json.loads(stdout.decode())
        for item in data:
            issues.append({
                "code": item.get("code", ""),
                "message": item.get("message", ""),
                "line": item.get("location", {}).get("row", 0),
                "col": item.get("location", {}).get("column", 0),
                "fix_available": item.get("fix") is not None,
            })
    except (json.JSONDecodeError, KeyError):
        pass

    return LintResult(
        path=path, tool="ruff",
        issues=issues, passed=len(issues) == 0,
    )


async def typecheck_python(path: str) -> LintResult:
    """
    Type-check a Python file with BasedPyright (subprocess).
    Falls back to pyright if basedpyright not available.
    """
    if not Path(path).is_file():
        return LintResult(path=path, tool="pyright", error=f"File not found: {path}")

    checker = shutil.which("basedpyright") or shutil.which("pyright")
    if not checker:
        return LintResult(path=path, tool="pyright", error="pyright not installed")

    cmd = [checker, "--outputjson", path]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return LintResult(path=path, tool="pyright", error="pyright timed out (60s)")

    issues = []
    try:
        data = json.loads(stdout.decode())
        for diag in data.get("generalDiagnostics", []):
            issues.append({
                "code": diag.get("rule", ""),
                "message": diag.get("message", ""),
                "line": diag.get("range", {}).get("start", {}).get("line", 0),
                "severity": diag.get("severity", "error"),
            })
    except (json.JSONDecodeError, KeyError):
        pass

    return LintResult(
        path=path, tool="pyright",
        issues=issues, passed=len(issues) == 0,
    )


async def lint_and_fix(path: str) -> list[LintResult]:
    """
    Lint → auto-fix → lint again → type-check.
    Returns all results.
    """
    results = []

    # First pass: auto-fix with Ruff
    fix_result = await lint_python(path, fix=True)
    results.append(fix_result)

    # Second pass: check remaining issues
    if not fix_result.passed:
        check_result = await lint_python(path)
        results.append(check_result)

    # Type check
    type_result = await typecheck_python(path)
    results.append(type_result)

    return results


async def run_tests(
    path: str,
    *,
    timeout: int = 120,
    pattern: str = "",
) -> TestResult:
    """
    Run pytest in subprocess on the given path.
    Returns structured test results.
    """
    import time
    start = time.monotonic()

    pytest_bin = shutil.which("pytest")
    if not pytest_bin:
        return TestResult(
            output="pytest not installed", success=False,
            duration_ms=0,
        )

    cmd = [pytest_bin, "-v", "--tb=short", "-q"]
    if pattern:
        cmd.extend(["-k", pattern])
    cmd.append(path)

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=timeout
        )
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        elapsed = (time.monotonic() - start) * 1000
        return TestResult(
            output=f"Timeout after {timeout}s",
            success=False, duration_ms=elapsed,
        )

    output = stdout.decode(errors="replace") + stderr.decode(errors="replace")
    elapsed = (time.monotonic() - start) * 1000

    # Parse pytest output for counts
    passed = failed = errors = skipped = 0
    for line in output.split("\n"):
        line = line.strip()
        if "passed" in line or "failed" in line or "error" in line:
            import re
            m = re.search(r"(\d+) passed", line)
            if m:
                passed = int(m.group(1))
            m = re.search(r"(\d+) failed", line)
            if m:
                failed = int(m.group(1))
            m = re.search(r"(\d+) error", line)
            if m:
                errors = int(m.group(1))
            m = re.search(r"(\d+) skipped", line)
            if m:
                skipped = int(m.group(1))

    return TestResult(
        passed=passed, failed=failed, errors=errors, skipped=skipped,
        output=output, duration_ms=elapsed,
        success=(failed == 0 and errors == 0),
    )


async def verify_file(path: str) -> dict:
    """
    Full verification pipeline for a single file.
    Returns a dict with all results.
    """
    p = Path(path)
    results = {"path": path, "language": p.suffix}

    if p.suffix == ".py":
        lint_results = await lint_and_fix(path)
        results["lint"] = [r.summary for r in lint_results]
        results["passed"] = all(r.passed for r in lint_results)
    else:
        results["lint"] = []
        results["passed"] = True

    return results
