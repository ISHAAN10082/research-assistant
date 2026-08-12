"""
Memory System for Long-Running Projects
Inspired by: pi-agent session persistence, SWE-bench memory

Key insights from research:
- Session-based memory works best for projects
- Temporal decay for relevance (Jarvis-style)
- EDU (Elementary Discourse Unit) extraction
- Context window management is critical (128K tokens)
"""
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional
from datetime import datetime, timedelta
from collections import defaultdict

AGENT_DIR = Path.home() / ".jarvis" / "code_agent"
MEMORY_DIR = AGENT_DIR / "memory"
MEMORY_DIR.mkdir(parents=True, exist_ok=True)

@dataclass
class MemoryEntry:
    """A single memory entry."""
    id: str
    content: str
    type: str  # "fact", "decision", "preference", "error", "pattern"
    entities: list[str] = field(default_factory=list)
    project: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    last_accessed: float = field(default_factory=time.time)
    access_count: int = 0
    decay_score: float = 1.0

class ProjectMemory:
    """
    Memory system for a single project.
    Tracks decisions, patterns, errors, and context.
    """

    def __init__(self, project_id: str):
        self.project_id = project_id
        self.memory_file = MEMORY_DIR / f"{project_id}.json"
        self.entries: list[MemoryEntry] = []
        self._load()

    def _load(self):
        """Load memory from disk."""
        if self.memory_file.exists():
            try:
                data = json.loads(self.memory_file.read_text())
                self.entries = [MemoryEntry(**e) for e in data.get("entries", [])]
            except:
                self.entries = []

    def _save(self):
        """Save memory to disk."""
        data = {
            "project_id": self.project_id,
            "updated_at": datetime.now().isoformat(),
            "entries": [
                {
                    **asdict(e),
                    "created_at": e.created_at,
                    "last_accessed": e.last_accessed
                }
                for e in self.entries
            ]
        }
        self.memory_file.write_text(json.dumps(data, indent=2))

    def add(
        self,
        content: str,
        entry_type: str,
        entities: list[str] = None
    ) -> str:
        """Add a memory entry."""
        entry = MemoryEntry(
            id=f"mem_{int(time.time()*1000)}",
            content=content,
            type=entry_type,
            entities=entities or []
        )
        self.entries.append(entry)
        self._save()
        return entry.id

    def search(
        self,
        query: str,
        types: list[str] = None,
        limit: int = 10
    ) -> list[MemoryEntry]:
        """Search memory entries."""
        query_lower = query.lower()
        results = []

        for entry in self.entries:
            # Type filter
            if types and entry.type not in types:
                continue

            # Text match
            if query_lower in entry.content.lower():
                # Update access
                entry.last_accessed = time.time()
                entry.access_count += 1
                entry.decay_score = self._calculate_decay(entry)
                results.append(entry)

        # Sort by relevance (decay_score * access_count)
        results.sort(
            key=lambda e: e.decay_score * (1 + 0.1 * e.access_count),
            reverse=True
        )

        return results[:limit]

    def _calculate_decay(self, entry: MemoryEntry) -> float:
        """Calculate decay based on age and access."""
        days_since_access = (time.time() - entry.last_accessed) / 86400
        days_since_create = (time.time() - entry.created_at) / 86400

        # Exponential decay
        decay = 0.95 ** days_since_access

        # Also decay by creation time
        age_decay = 0.99 ** days_since_create

        return decay * age_decay

    def get_context(
        self,
        max_tokens: int = 16000,
        types: list[str] = None
    ) -> str:
        """Get memory context for injection into prompt."""
        entries = self.search("", types=types, limit=100)

        context_parts = []
        total_chars = 0

        for entry in entries:
            entry_str = f"[{entry.type.upper()}] {entry.content}"
            if total_chars + len(entry_str) > max_tokens * 4:  # ~4 chars per token
                break
            context_parts.append(entry_str)
            total_chars += len(entry_str)

        if context_parts:
            return "\n\n".join(context_parts)
        return ""

    def add_error(self, error: str, context: str = ""):
        """Record an error for future reference."""
        self.add(
            content=f"ERROR: {error}\nContext: {context}",
            entry_type="error"
        )

    def add_decision(self, decision: str, reason: str = ""):
        """Record a design decision."""
        self.add(
            content=f"DECISION: {decision}\nReason: {reason}",
            entry_type="decision"
        )

    def add_pattern(self, pattern: str, description: str = ""):
        """Record a code pattern."""
        self.add(
            content=f"PATTERN: {pattern}\nDescription: {description}",
            entry_type="pattern"
        )

class SessionMemory:
    """
    Session-based memory (like pi-agent sessions).
    Tracks the current conversation context.
    """

    def __init__(self, session_id: str):
        self.session_id = session_id
        self.entries: list[MemoryEntry] = []
        self.messages: list[dict] = []
        self.created_at = time.time()

    def add_message(self, role: str, content: str):
        """Add a message to session."""
        self.messages.append({
            "role": role,
            "content": content,
            "timestamp": time.time()
        })

    def add_fact(self, fact: str, entities: list[str] = None):
        """Add a fact to session."""
        entry = MemoryEntry(
            id=f"fact_{int(time.time()*1000)}",
            content=fact,
            type="fact",
            entities=entities or []
        )
        self.entries.append(entry)

    def get_recent_facts(self, limit: int = 20) -> list[str]:
        """Get recent facts for context."""
        facts = [e for e in self.entries if e.type == "fact"]
        facts.sort(key=lambda e: e.created_at, reverse=True)
        return [f.content for f in facts[:limit]]

    def summarize(self) -> str:
        """Get session summary."""
        facts = self.get_recent_facts(5)
        if facts:
            return "Session facts:\n" + "\n".join(f"- {f}" for f in facts)
        return ""

class GlobalMemory:
    """
    Global memory that spans projects.
    Tracks patterns, errors, and preferences across all projects.
    """

    def __init__(self):
        self.file = MEMORY_DIR / "global.json"
        self.patterns: list[str] = []
        self.common_errors: list[str] = []
        self.preferences: dict = {}
        self._load()

    def _load(self):
        """Load global memory."""
        if self.file.exists():
            try:
                data = json.loads(self.file.read_text())
                self.patterns = data.get("patterns", [])
                self.common_errors = data.get("common_errors", [])
                self.preferences = data.get("preferences", {})
            except:
                pass

    def _save(self):
        """Save global memory."""
        self.file.write_text(json.dumps({
            "patterns": self.patterns,
            "common_errors": self.common_errors,
            "preferences": self.preferences,
            "updated_at": datetime.now().isoformat()
        }, indent=2))

    def add_pattern(self, pattern: str):
        """Add a code pattern to global memory."""
        if pattern not in self.patterns:
            self.patterns.append(pattern)
            self._save()

    def add_error(self, error: str):
        """Add a common error."""
        if error not in self.common_errors:
            self.common_errors.append(error)
            self._save()

    def set_preference(self, key: str, value: any):
        """Set a user preference."""
        self.preferences[key] = value
        self._save()

    def get_context(self) -> str:
        """Get global context for prompts."""
        parts = []

        if self.patterns:
            parts.append("Code patterns:\n" + "\n".join(f"- {p}" for p in self.patterns[-10:]))

        if self.common_errors:
            parts.append("Common errors to avoid:\n" + "\n".join(f"- {e}" for e in self.common_errors[-10:]))

        if parts:
            return "\n\n".join(parts)
        return ""
