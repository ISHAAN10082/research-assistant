"""
Diagnostics Agent — error diagnosis, root cause analysis, fix suggestion.

Parses tracebacks, identifies error patterns, suggests fixes.
Zero LLM calls for common patterns; escalates to LLM for novel errors.
"""
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass(slots=True)
class Diagnosis:
    """Structured error diagnosis."""
    error_type: str
    message: str
    file_path: str = ""
    line_number: int = 0
    root_cause: str = ""
    suggested_fix: str = ""
    confidence: float = 0.0
    category: str = ""  # "syntax", "import", "type", "runtime", "logic"


def diagnose_traceback(traceback_text: str) -> Diagnosis:
    """
    Parse a Python traceback and produce a diagnosis.
    Handles common error patterns without LLM calls.
    """
    lines = traceback_text.strip().split("\n")

    # Extract error type and message from last line
    error_line = lines[-1] if lines else ""
    error_type = ""
    message = ""
    if ":" in error_line:
        parts = error_line.split(":", 1)
        error_type = parts[0].strip()
        message = parts[1].strip()

    # Extract file and line number from traceback
    file_path = ""
    line_number = 0
    for line in reversed(lines):
        m = re.match(r'\s*File "([^"]+)", line (\d+)', line)
        if m:
            file_path = m.group(1)
            line_number = int(m.group(2))
            break

    diagnosis = Diagnosis(
        error_type=error_type,
        message=message,
        file_path=file_path,
        line_number=line_number,
    )

    # Pattern matching for common errors
    _apply_known_patterns(diagnosis)

    return diagnosis


def _apply_known_patterns(d: Diagnosis):
    """Apply heuristic fixes for common error patterns."""
    et = d.error_type
    msg = d.message.lower()

    if et == "ModuleNotFoundError":
        module = re.search(r"No module named '([^']+)'", d.message)
        if module:
            mod = module.group(1)
            d.category = "import"
            d.root_cause = f"Module '{mod}' is not installed"
            d.suggested_fix = f"pip install {mod.replace('.', '-')}"
            d.confidence = 0.9

    elif et == "ImportError":
        d.category = "import"
        if "cannot import name" in msg:
            name_match = re.search(r"cannot import name '([^']+)'", d.message)
            d.root_cause = f"Name '{name_match.group(1)}' does not exist in the module" if name_match else "Import target not found"
            d.suggested_fix = "Check the module's API — the name may have been renamed or removed in a newer version"
            d.confidence = 0.7

    elif et == "SyntaxError":
        d.category = "syntax"
        d.root_cause = f"Syntax error: {d.message}"
        if "unexpected EOF" in msg:
            d.suggested_fix = "Missing closing bracket, parenthesis, or quote"
        elif "invalid syntax" in msg:
            d.suggested_fix = "Check for missing colons, brackets, or incorrect indentation"
        d.confidence = 0.6

    elif et == "TypeError":
        d.category = "type"
        if "argument" in msg and "expected" in msg:
            d.root_cause = "Wrong argument type passed to function"
            d.suggested_fix = "Check the function signature and convert the argument type"
            d.confidence = 0.8
        elif "not callable" in msg:
            d.root_cause = "Trying to call something that is not a function"
            d.suggested_fix = "The variable was reassigned to a non-callable value"
            d.confidence = 0.8
        elif "missing" in msg and "required" in msg:
            d.root_cause = "Missing required argument"
            d.suggested_fix = "Add the missing argument to the function call"
            d.confidence = 0.9

    elif et == "AttributeError":
        d.category = "type"
        attr = re.search(r"has no attribute '([^']+)'", d.message)
        if attr:
            d.root_cause = f"Object does not have attribute '{attr.group(1)}'"
            d.suggested_fix = f"Check the object type — it may be None or a different type than expected"
            d.confidence = 0.7

    elif et == "KeyError":
        d.category = "runtime"
        d.root_cause = f"Key {d.message} not found in dictionary"
        d.suggested_fix = "Use .get() with a default, or check if key exists first"
        d.confidence = 0.9

    elif et == "IndexError":
        d.category = "runtime"
        d.root_cause = "List/tuple index out of range"
        d.suggested_fix = "Check the length of the sequence before accessing the index"
        d.confidence = 0.9

    elif et == "FileNotFoundError":
        d.category = "runtime"
        d.root_cause = f"File not found: {d.message}"
        d.suggested_fix = "Check the file path — it may be relative to the wrong directory"
        d.confidence = 0.9

    elif et == "PermissionError":
        d.category = "runtime"
        d.root_cause = "Insufficient permissions to access resource"
        d.suggested_fix = "Check file permissions or run with appropriate privileges"
        d.confidence = 0.9

    elif "rate limit" in msg or "429" in msg:
        d.category = "runtime"
        d.root_cause = "API rate limit exceeded"
        d.suggested_fix = "Wait before retrying, or switch to a different provider"
        d.confidence = 0.95

    elif "timeout" in msg or "timed out" in msg:
        d.category = "runtime"
        d.root_cause = "Operation timed out"
        d.suggested_fix = "Increase timeout, check network, or reduce request size"
        d.confidence = 0.8

    else:
        d.category = "unknown"
        d.root_cause = d.message
        d.confidence = 0.3


def diagnose_test_failure(test_output: str) -> list[Diagnosis]:
    """Diagnose test failures from pytest output."""
    diagnoses = []

    # Split into individual test failures
    sections = re.split(r"_{5,} (\S+) _{5,}", test_output)

    for i in range(1, len(sections), 2):
        test_name = sections[i] if i < len(sections) else "unknown"
        body = sections[i + 1] if i + 1 < len(sections) else ""

        # Find assertion errors
        assert_match = re.search(r"Assertion(?:Error)?: (.+)", body)
        if assert_match:
            diagnoses.append(Diagnosis(
                error_type="AssertionError",
                message=assert_match.group(1),
                category="logic",
                root_cause=f"Test assertion failed in {test_name}",
                suggested_fix="Check the expected vs actual values in the assertion",
                confidence=0.7,
            ))
            continue

        # Find other errors
        error_match = re.search(r"(\w+Error): (.+)", body)
        if error_match:
            d = diagnose_traceback(body)
            d.root_cause = f"Error in test {test_name}: {d.root_cause}"
            diagnoses.append(d)

    return diagnoses
