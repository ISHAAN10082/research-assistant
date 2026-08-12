"""
Procedural memory — slowly-updating preferences YAML.
Loaded into system prompt to modulate response style.
"""
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import PROC_MEM

log = logging.getLogger(__name__)

_DEFAULTS = {
    "preferences": {
        "citation_style":  "inline_author_year",
        "response_length": "medium",
        "formality":       0.6,
        "code_language":   "python",
    },
    "vocabulary": {
        "preferred": []
    },
    "patterns": {
        "morning":   "research mode, detailed responses",
        "afternoon": "code mode, concise responses",
        "evening":   "brainstorm mode, relaxed",
    },
    "last_updated": "",
}


def load() -> dict:
    """Load procedural memory from YAML. Returns defaults if file missing."""
    if PROC_MEM.exists():
        try:
            return yaml.safe_load(PROC_MEM.read_text()) or _DEFAULTS
        except Exception as e:
            log.warning("Procedural memory load error: %s", e)
    return dict(_DEFAULTS)


def save(mem: dict):
    """Save procedural memory to YAML."""
    mem["last_updated"] = datetime.now().isoformat()
    PROC_MEM.write_text(yaml.dump(mem, default_flow_style=False, allow_unicode=True))
    log.info("Procedural memory saved")


def format_for_prompt() -> str:
    """Return a compact string for injection into the system prompt."""
    mem   = load()
    prefs = mem.get("preferences", {})
    hour  = datetime.now().hour
    if hour < 12:
        mode = mem.get("patterns", {}).get("morning", "")
    elif hour < 18:
        mode = mem.get("patterns", {}).get("afternoon", "")
    else:
        mode = mem.get("patterns", {}).get("evening", "")

    vocab = mem.get("vocabulary", {}).get("preferred", [])
    vocab_str = "; ".join(vocab[:5]) if vocab else "standard terminology"

    return (
        f"[User preferences: response_length={prefs.get('response_length','medium')}, "
        f"citation={prefs.get('citation_style','inline')}, "
        f"code_language={prefs.get('code_language','python')}, "
        f"current_mode={mode}, preferred_terms={vocab_str}]"
    )


def update_from_edus(edu_texts: list[str]):
    """
    Weekly update: infer preference shifts from recent EDU patterns.
    Simple heuristics — extend as needed.
    """
    mem = load()
    prefs = mem.setdefault("preferences", {})

    code_count    = sum(1 for t in edu_texts if any(k in t.lower() for k in ["code", "implement", "function"]))
    research_count = sum(1 for t in edu_texts if any(k in t.lower() for k in ["paper", "study", "eeg", "research"]))

    if code_count > research_count * 2:
        prefs["dominant_mode"] = "code"
    elif research_count > code_count * 2:
        prefs["dominant_mode"] = "research"
    else:
        prefs["dominant_mode"] = "mixed"

    save(mem)
    log.info("Procedural memory updated (code=%d, research=%d)", code_count, research_count)
