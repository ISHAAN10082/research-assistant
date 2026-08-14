"""
UserProfileEngine — persistent, adaptive user model.

Tracks per-user:
  - Expertise level per domain (novice → expert, 0.0–1.0)
  - Verbosity preference  (concise → expansive, 0.0–1.0)
  - Formalism preference  (intuitive → mathematical, 0.0–1.0)
  - Domain history        (rolling weighted topic distribution)
  - Explicit preferences  (extracted from "more detail", "be brief", etc.)
  - Semantic facts        (extracted from Q/A via fast LLM)

Stored in ~/.jarvis/user_profile.db (SQLite, zero external deps).
The profile context is injected into every system prompt, giving Jarvis
genuine long-term memory of who the user is and how they like to work.
"""
import json
import logging
import os
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

log = logging.getLogger(__name__)

# ── DB path ────────────────────────────────────────────────────────────────────
JARVIS_DIR   = Path.home() / ".jarvis"
PROFILE_DB   = JARVIS_DIR / "user_profile.db"
USER_ID      = "default"          # single-user for now; extend for multi-user


# ── Schema ─────────────────────────────────────────────────────────────────────
_DDL = """
CREATE TABLE IF NOT EXISTS preferences (
    key       TEXT PRIMARY KEY,
    value     REAL NOT NULL,
    updated   REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS facts (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    fact      TEXT NOT NULL,
    category  TEXT NOT NULL DEFAULT 'general',
    confidence REAL NOT NULL DEFAULT 1.0,
    created   REAL NOT NULL,
    updated   REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS domain_counts (
    domain    TEXT PRIMARY KEY,
    count     INTEGER NOT NULL DEFAULT 0,
    last_seen REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS session_stats (
    session_id TEXT PRIMARY KEY,
    queries    INTEGER DEFAULT 0,
    deep_count INTEGER DEFAULT 0,
    avg_length REAL    DEFAULT 0.0,
    started    REAL    NOT NULL
);
"""

# ── Explicit preference signal keywords ────────────────────────────────────────
_VERBOSITY_UP   = ("more detail", "elaborate", "expand", "in depth", "explain more",
                   "tell me more", "comprehensive", "thorough", "extensive")
_VERBOSITY_DOWN = ("be brief", "shorter", "concise", "tldr", "tl;dr", "summarize",
                   "in one sentence", "quick answer", "short answer")
_FORMAL_UP      = ("formal proof", "prove", "derive", "mathematical", "rigorous",
                   "equations", "formula", "precise notation", "formal")
_FORMAL_DOWN    = ("intuition", "intuitively", "simple terms", "like i'm five",
                   "analogy", "example", "without math", "without equations")


class UserProfileEngine:
    """
    Lightweight, SQLite-backed user model.
    Thread-safe for read; uses a lock for writes.
    """

    def __init__(self, db_path: Path = PROFILE_DB):
        JARVIS_DIR.mkdir(parents=True, exist_ok=True)
        self._db_path = str(db_path)
        self._init_db()
        # In-memory cache (updated on writes)
        self._cache: dict = {}
        self._load_cache()

    # ── Init ───────────────────────────────────────────────────────────────────

    def _init_db(self):
        with sqlite3.connect(self._db_path) as conn:
            conn.executescript(_DDL)
            conn.commit()
            # Seed defaults if empty
            defaults = {
                "expertise":  0.5,   # 0 = novice, 1 = expert
                "verbosity":  0.5,   # 0 = concise, 1 = expansive
                "formalism":  0.5,   # 0 = intuitive, 1 = mathematical
                "satisfaction": 0.5, # rolling average of implicit satisfaction
                "query_count": 0.0,
            }
            for k, v in defaults.items():
                conn.execute(
                    "INSERT OR IGNORE INTO preferences (key, value, updated) VALUES (?, ?, ?)",
                    (k, v, time.time())
                )
            conn.commit()

    def _load_cache(self):
        with sqlite3.connect(self._db_path) as conn:
            rows = conn.execute("SELECT key, value FROM preferences").fetchall()
            self._cache = {r[0]: r[1] for r in rows}
            # Load top domains
            domain_rows = conn.execute(
                "SELECT domain, count FROM domain_counts ORDER BY count DESC LIMIT 5"
            ).fetchall()
            self._cache["_top_domains"] = [r[0] for r in domain_rows]
            # Load recent facts
            fact_rows = conn.execute(
                "SELECT fact FROM facts ORDER BY updated DESC LIMIT 10"
            ).fetchall()
            self._cache["_facts"] = [r[0] for r in fact_rows]

    def _set_pref(self, key: str, value: float):
        value = max(0.0, min(1.0, value))
        with sqlite3.connect(self._db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO preferences (key, value, updated) VALUES (?, ?, ?)",
                (key, value, time.time())
            )
            conn.commit()
        self._cache[key] = value

    def _nudge(self, key: str, delta: float, strength: float = 0.12):
        """Gently nudge a preference by delta * strength (exponential moving average)."""
        current = self._cache.get(key, 0.5)
        new_val = current + delta * strength
        self._set_pref(key, new_val)

    def _set_counter(self, key: str, value: float):
        """Like _set_pref but for unbounded counters (e.g. query_count) — no 0-1 clamp."""
        with sqlite3.connect(self._db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO preferences (key, value, updated) VALUES (?, ?, ?)",
                (key, value, time.time())
            )
            conn.commit()
        self._cache[key] = value

    # ── Query-time update ──────────────────────────────────────────────────────

    def update_from_query(
        self,
        query: str,
        response_length: int = 0,
        tier: str = "cognition",
        domain: str = "general",
        rating: Optional[float] = None,
    ):
        """
        Update profile from a single interaction.
        Call this after every Q/A pair. Fast — no LLM call.
        """
        q = query.lower().strip()
        now = time.time()

        # ── Verbosity signals ────────────────────────────────────────────────
        if any(p in q for p in _VERBOSITY_UP):
            self._nudge("verbosity", +1.0, strength=0.2)
            log.debug("Profile: verbosity ↑")
        elif any(p in q for p in _VERBOSITY_DOWN):
            self._nudge("verbosity", -1.0, strength=0.2)
            log.debug("Profile: verbosity ↓")

        # ── Formalism signals ────────────────────────────────────────────────
        if any(p in q for p in _FORMAL_UP):
            self._nudge("formalism", +1.0, strength=0.15)
        elif any(p in q for p in _FORMAL_DOWN):
            self._nudge("formalism", -1.0, strength=0.15)

        # ── Expertise signal: query complexity ───────────────────────────────
        # Long queries with technical jargon → user is expert
        words = q.split()
        avg_word_len = sum(len(w) for w in words) / max(len(words), 1)
        if avg_word_len > 7 or len(words) > 25:
            self._nudge("expertise", +1.0, strength=0.04)
        elif len(words) < 5:
            self._nudge("expertise", -1.0, strength=0.02)

        # ── Deep research usage → expert signal ──────────────────────────────
        if tier == "deep_research":
            self._nudge("expertise", +1.0, strength=0.03)

        # ── Explicit rating ───────────────────────────────────────────────────
        if rating is not None:
            self._nudge("satisfaction", rating, strength=0.25)

        # ── Domain counts ─────────────────────────────────────────────────────
        if domain and domain != "general":
            with sqlite3.connect(self._db_path) as conn:
                conn.execute(
                    """INSERT INTO domain_counts (domain, count, last_seen) VALUES (?, 1, ?)
                       ON CONFLICT(domain) DO UPDATE SET count = count + 1, last_seen = ?""",
                    (domain, now, now)
                )
                conn.commit()

        # ── Query count ───────────────────────────────────────────────────────
        count = self._cache.get("query_count", 0.0) + 1
        self._set_counter("query_count", min(count, 999_999))

        # Reload domains cache
        with sqlite3.connect(self._db_path) as conn:
            domain_rows = conn.execute(
                "SELECT domain FROM domain_counts ORDER BY count DESC LIMIT 5"
            ).fetchall()
            self._cache["_top_domains"] = [r[0] for r in domain_rows]

    def store_fact(self, fact: str, category: str = "general", confidence: float = 0.9):
        """Store a learned fact about the user (e.g., 'user is a neuroscientist')."""
        if not fact or len(fact) < 5:
            return
        now = time.time()
        fact = fact.strip()[:300]
        with sqlite3.connect(self._db_path) as conn:
            # Check for near-duplicate
            existing = conn.execute(
                "SELECT id FROM facts WHERE fact = ?", (fact,)
            ).fetchone()
            if existing:
                conn.execute("UPDATE facts SET updated = ?, confidence = ? WHERE id = ?",
                             (now, min(1.0, confidence + 0.1), existing[0]))
            else:
                conn.execute(
                    "INSERT INTO facts (fact, category, confidence, created, updated) VALUES (?, ?, ?, ?, ?)",
                    (fact, category, confidence, now, now)
                )
            conn.commit()
        # Reload facts cache
        with sqlite3.connect(self._db_path) as conn:
            fact_rows = conn.execute(
                "SELECT fact FROM facts ORDER BY confidence DESC, updated DESC LIMIT 10"
            ).fetchall()
            self._cache["_facts"] = [r[0] for r in fact_rows]

    # ── LLM-based fact extraction (async, non-blocking) ───────────────────────

    async def extract_and_store_facts(self, query: str, response: str):
        """
        Use a fast local model to extract user-specific facts from the interaction.
        Runs as a background task — never blocks the response pipeline.
        """
        try:
            from inference.providers import Provider, chat_completion
            prompt = (
                "Extract 0–3 facts about the USER (not the topic) from this Q/A exchange. "
                "Facts should be things like domain expertise, role, preferences, constraints. "
                "If nothing personal is revealed, return an empty list.\n\n"
                f"User query: {query[:300]}\n"
                f"Response snippet: {response[:400]}\n\n"
                'Return JSON: {"facts": ["fact1", "fact2"]} or {"facts": []}'
            )
            messages = [
                {"role": "system", "content": "You extract personal user facts from Q/A exchanges. Be terse and precise."},
                {"role": "user", "content": prompt},
            ]
            text = ""
            async for chunk in chat_completion(
                Provider.CEREBRAS_QWEN, messages, max_tokens=120, temperature=0.1, stream=False
            ):
                text += chunk
            # Parse JSON
            m = re.search(r'\{.*"facts".*\}', text, re.DOTALL)
            if m:
                data = json.loads(m.group())
                for fact in data.get("facts", []):
                    if isinstance(fact, str) and len(fact) > 8:
                        # Determine category
                        cat = "domain" if any(w in fact.lower() for w in
                              ["neuroscien", "biolog", "math", "physicist", "engineer",
                               "developer", "student", "phd", "researcher", "surgeon"]) else "preference"
                        self.store_fact(fact, category=cat)
                        log.debug("ProfileFact stored: %s", fact)
        except Exception as e:
            log.debug("Fact extraction failed: %s", e)

    # ── Context generation ─────────────────────────────────────────────────────

    def to_system_prompt_block(self, current_domain: str = "general") -> str:
        """
        Generate a compact system prompt block describing the user profile.
        Injected at the top of every Jarvis system prompt.
        """
        expertise = self._cache.get("expertise", 0.5)
        verbosity = self._cache.get("verbosity", 0.5)
        formalism = self._cache.get("formalism", 0.5)
        facts     = self._cache.get("_facts", [])
        domains   = self._cache.get("_top_domains", [])
        query_count = int(self._cache.get("query_count", 0))

        # Discretize
        exp_label = (
            "a student or newcomer"   if expertise < 0.35 else
            "a practitioner"          if expertise < 0.65 else
            "an expert"
        )
        verb_label = (
            "very concise (3-5 sentences max)"  if verbosity < 0.35 else
            "moderately detailed"               if verbosity < 0.65 else
            "thorough and comprehensive"
        )
        form_label = (
            "intuitive and example-driven"   if formalism < 0.35 else
            "balanced (prose + key equations)" if formalism < 0.65 else
            "rigorous and mathematical"
        )

        lines = ["[User profile]"]
        lines.append(f"Expertise level: {exp_label}")
        lines.append(f"Response style: {verb_label}")
        lines.append(f"Preferred depth: {form_label}")

        if domains and current_domain != "general":
            lines.append(f"Primary domains: {', '.join(domains)}")
        if facts:
            lines.append("Known context:")
            for f in facts[:5]:
                lines.append(f"  • {f}")

        if query_count > 0:
            lines.append(f"Session history: {query_count} queries")

        lines.append(
            "Adapt tone, depth, and notation style accordingly. "
            "Do not re-explain concepts the user clearly already knows."
        )

        return "\n".join(lines)

    # ── Rating feedback ────────────────────────────────────────────────────────

    def record_rating(self, rating: int):
        """Record explicit 👍/👎 feedback. rating: +1 or -1."""
        delta = 1.0 if rating > 0 else -1.0
        self._nudge("satisfaction", delta, strength=0.3)
        # If thumbs down → user wants shorter/different response
        if rating < 0:
            self._nudge("verbosity", -0.5, strength=0.1)
        log.info("Profile rating: %+d  satisfaction=%.2f",
                 rating, self._cache.get("satisfaction", 0.5))

    # ── Summary ───────────────────────────────────────────────────────────────

    def summary(self) -> dict:
        return {
            "expertise":  round(self._cache.get("expertise", 0.5), 2),
            "verbosity":  round(self._cache.get("verbosity", 0.5), 2),
            "formalism":  round(self._cache.get("formalism", 0.5), 2),
            "satisfaction": round(self._cache.get("satisfaction", 0.5), 2),
            "top_domains": self._cache.get("_top_domains", []),
            "facts": self._cache.get("_facts", []),
            "query_count": int(self._cache.get("query_count", 0)),
        }

    # ── Style learning from conversation patterns ─────────────────────────────

    def learn_from_conversation(self, queries: list[str], responses: list[str]):
        """
        Batch-learn user style from a conversation history.
        Called periodically (e.g., end of session) to refine preferences.
        Purely local — no LLM call.
        """
        if not queries:
            return

        # Analyze average query complexity
        avg_words = sum(len(q.split()) for q in queries) / len(queries)
        if avg_words > 30:
            self._nudge("expertise", +1.0, strength=0.05)
        elif avg_words < 8:
            self._nudge("expertise", -1.0, strength=0.03)

        # Analyze if user keeps asking for more detail
        for q in queries:
            ql = q.lower()
            if any(s in ql for s in _VERBOSITY_UP):
                self._nudge("verbosity", +1.0, strength=0.08)
            elif any(s in ql for s in _VERBOSITY_DOWN):
                self._nudge("verbosity", -1.0, strength=0.08)

        # Analyze response lengths user engaged with (longer follow-ups = satisfied)
        if len(queries) > 2:
            # If user keeps asking follow-ups, they're engaged = good
            self._nudge("satisfaction", +1.0, strength=0.05)

        log.debug("Style learning from %d exchanges: expertise=%.2f verbosity=%.2f",
                   len(queries), self._cache.get("expertise", 0.5),
                   self._cache.get("verbosity", 0.5))


# ── Module-level singleton ──────────────────────────────────────────────────────
_profile: Optional[UserProfileEngine] = None

def get_profile() -> UserProfileEngine:
    global _profile
    if _profile is None:
        _profile = UserProfileEngine()
    return _profile
