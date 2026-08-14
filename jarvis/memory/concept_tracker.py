"""
ConceptTracker — spaced repetition for research concepts.

Implements the SM-2 algorithm (SuperMemo 2) adapted for passive concept
exposure tracking. Unlike flashcard apps, this tracker works silently:
  - Concepts are auto-extracted from every Q/A turn (no user effort)
  - Exposure history is used to compute mastery level
  - Due concepts surface in session start "Research Radar" cards
  - Jarvis skips basic explanations for concepts with high mastery scores

Based on: LECTOR (arXiv:2508.03275) — LLM-Enhanced Concept-based Test-Oriented
Repetition for Adaptive Spaced Learning.

DB: ~/.jarvis/concepts.db (SQLite, zero deps beyond stdlib)
"""
import json
import logging
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

log = logging.getLogger(__name__)

JARVIS_DIR  = Path.home() / ".jarvis"
CONCEPT_DB  = JARVIS_DIR / "concepts.db"

# SM-2 constants
SM2_MIN_EF  = 1.3     # minimum easiness factor
SM2_INIT_EF = 2.5     # initial easiness factor
SM2_FIRST_I = 1       # first interval (days)
SM2_SECOND_I = 6      # second interval (days)

# Mastery thresholds (0–1 scale)
MASTERY_NOVICE   = 0.30
MASTERY_FAMILIAR = 0.60
MASTERY_EXPERT   = 0.85

_DDL = """
CREATE TABLE IF NOT EXISTS concepts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL UNIQUE,
    domain          TEXT NOT NULL DEFAULT 'general',
    -- SM-2 fields
    repetitions     INTEGER NOT NULL DEFAULT 0,
    easiness_factor REAL    NOT NULL DEFAULT 2.5,
    interval_days   REAL    NOT NULL DEFAULT 1.0,
    next_review     REAL    NOT NULL DEFAULT 0.0,   -- unix timestamp
    -- Exposure tracking
    first_seen      REAL    NOT NULL,
    last_seen       REAL    NOT NULL,
    exposure_count  INTEGER NOT NULL DEFAULT 1,
    mastery         REAL    NOT NULL DEFAULT 0.1,   -- 0–1
    -- Quality
    last_quality    INTEGER NOT NULL DEFAULT 3      -- SM-2 quality: 0–5
);

CREATE INDEX IF NOT EXISTS idx_concepts_next_review ON concepts(next_review);
CREATE INDEX IF NOT EXISTS idx_concepts_domain ON concepts(domain);
"""


class ConceptTracker:
    """
    Silent, zero-friction spaced repetition for research concepts.

    Concepts are auto-extracted from Q/A pairs using a fast local model.
    The tracker updates mastery scores and schedules reviews using SM-2.
    """

    def __init__(self, db_path: Path = CONCEPT_DB):
        JARVIS_DIR.mkdir(parents=True, exist_ok=True)
        self._db = str(db_path)
        with sqlite3.connect(self._db) as conn:
            conn.executescript(_DDL)
            conn.commit()

    # ── Concept extraction ─────────────────────────────────────────────────────

    async def extract_concepts(self, query: str, response: str, domain: str = "general") -> list[str]:
        """
        Extract key concepts from a Q/A exchange using a fast model.
        Returns a list of concept strings (typically 2-6 per turn).
        Runs as a background task — never blocks the response pipeline.
        """
        try:
            from inference.providers import Provider, chat_completion

            # Abbreviated prompt — fast, 50-token output
            combined = f"Q: {query[:200]}\nA: {response[:400]}"
            prompt = (
                "List 3-6 specific scientific/technical concepts discussed below. "
                "Be concise: noun phrases only (2-4 words each), no sentences.\n\n"
                f"{combined}\n\n"
                'Return JSON: {"concepts": ["concept1", "concept2"]}'
            )
            messages = [
                {"role": "system", "content": "Extract technical concept names from text. Return JSON only."},
                {"role": "user", "content": prompt},
            ]
            text = ""
            async for chunk in chat_completion(
                Provider.CEREBRAS_QWEN, messages,
                max_tokens=80, temperature=0.1, stream=False,
            ):
                text += chunk

            m = re.search(r'\{.*"concepts".*\}', text, re.DOTALL)
            if m:
                data = json.loads(m.group())
                concepts = [
                    c.strip() for c in data.get("concepts", [])
                    if isinstance(c, str) and 3 < len(c) < 60
                ]
                return concepts[:6]
        except Exception as e:
            log.debug("Concept extraction error: %s", e)

        # Fallback: extract nouns/phrases via regex from query
        words = re.findall(r'\b[A-Z][a-z]{2,}\s+[a-z]{2,}(?:\s+[a-z]{2,})?\b', query)
        return list(dict.fromkeys(words))[:4]

    # ── SM-2 update ────────────────────────────────────────────────────────────

    def record_exposure(self, concept: str, domain: str = "general", quality: int = 3):
        """
        Record a passive exposure to a concept.

        quality (SM-2 scale 0–5):
          5 — perfect recall / used concept confidently
          4 — correct with minor hesitation
          3 — correct but with difficulty (default for passive exposure)
          2 — incorrect but close
          1 — barely remembered
          0 — completely forgotten

        For passive exposure (Jarvis answering a question), quality=3 is a
        reasonable default — the user saw the concept but didn't actively recall it.
        For concepts the user explicitly asks about → quality=2 (they needed help).
        For concepts the user uses correctly in a question → quality=4.
        """
        now = time.time()
        concept = concept.strip().lower()[:80]
        if not concept:
            return

        with sqlite3.connect(self._db) as conn:
            row = conn.execute(
                "SELECT id, repetitions, easiness_factor, interval_days, exposure_count, mastery "
                "FROM concepts WHERE name = ?", (concept,)
            ).fetchone()

            if not row:
                # New concept
                interval = SM2_FIRST_I
                ef       = SM2_INIT_EF
                reps     = 1
                mastery  = 0.1
                next_rev = now + interval * 86400
                conn.execute(
                    """INSERT INTO concepts
                       (name, domain, repetitions, easiness_factor, interval_days,
                        next_review, first_seen, last_seen, exposure_count, mastery, last_quality)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                    (concept, domain, reps, ef, interval, next_rev, now, now, mastery, quality)
                )
            else:
                cid, reps, ef, interval, exposures, mastery = row

                # SM-2 algorithm
                if quality >= 3:
                    if reps == 0:
                        interval = SM2_FIRST_I
                    elif reps == 1:
                        interval = SM2_SECOND_I
                    else:
                        interval = interval * ef
                    reps += 1
                    ef = max(SM2_MIN_EF, ef + 0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02))
                else:
                    # Reset: failed recall
                    reps = 0
                    interval = SM2_FIRST_I
                    ef = max(SM2_MIN_EF, ef - 0.2)

                # Update mastery (weighted blend of reps, ef, and quality)
                mastery = min(1.0, mastery + 0.05 * quality / 5.0 * (1.0 - mastery * 0.5))

                next_rev = now + interval * 86400
                conn.execute(
                    """UPDATE concepts SET
                       repetitions=?, easiness_factor=?, interval_days=?,
                       next_review=?, last_seen=?, exposure_count=exposure_count+1,
                       mastery=?, last_quality=?, domain=?
                       WHERE id=?""",
                    (reps, ef, interval, next_rev, now, mastery, quality, domain, cid)
                )
            conn.commit()

    async def update_from_exchange(
        self, query: str, response: str, domain: str = "general"
    ):
        """
        Full pipeline: extract concepts from Q/A, then record exposure for each.
        Designed to run as a background asyncio task.
        """
        try:
            concepts = await self.extract_concepts(query, response, domain)
            # Infer quality from query type:
            # If user explicitly asks about X → quality=2 (needed help)
            # If user used X correctly in question → quality=4
            # ...unless the user is a globally-established expert asking about
            # a concept THIS tracker already has at expert-level mastery — that
            # reads as a natural clarifying question, not a genuine SM-2 recall
            # failure, and shouldn't reset repetitions/easiness the same way.
            from memory.user_profile import get_profile
            is_global_expert = get_profile().summary().get("expertise", 0.5) >= 0.65

            q_lower = query.lower()
            for concept in concepts:
                c_lower = concept.lower()
                if c_lower in q_lower and "what is" not in q_lower and "explain" not in q_lower:
                    quality = 4   # used concept correctly
                elif c_lower in q_lower:
                    if is_global_expert and self._get_mastery(concept) >= MASTERY_EXPERT:
                        quality = 4   # expert revisiting something already mastered — not a failure
                    else:
                        quality = 2   # asked about it — needed explanation
                else:
                    quality = 3   # passive exposure
                self.record_exposure(concept, domain=domain, quality=quality)
            log.debug("ConceptTracker: %d concepts updated for domain=%s", len(concepts), domain)
        except Exception as e:
            log.debug("ConceptTracker update error: %s", e)

    def _get_mastery(self, concept: str) -> float:
        """Current mastery score for a single concept, or 0.0 if never seen."""
        concept = concept.lower().strip()
        with sqlite3.connect(self._db) as conn:
            row = conn.execute(
                "SELECT mastery FROM concepts WHERE name = ?", (concept,)
            ).fetchone()
        return row[0] if row else 0.0

    # ── Review scheduling ──────────────────────────────────────────────────────

    def get_due_for_review(self, domain: Optional[str] = None, limit: int = 5) -> list[dict]:
        """
        Return concepts that are due for review (next_review <= now).
        Sorted by overdue amount (most overdue first).
        """
        now = time.time()
        where = "next_review <= ?"
        params: list = [now]
        if domain and domain != "general":
            where += " AND domain = ?"
            params.append(domain)

        with sqlite3.connect(self._db) as conn:
            rows = conn.execute(
                f"""SELECT name, domain, mastery, repetitions, exposure_count
                    FROM concepts WHERE {where}
                    ORDER BY (? - next_review) DESC LIMIT ?""",
                params + [now, limit]
            ).fetchall()

        return [
            {
                "concept": r[0], "domain": r[1],
                "mastery": round(r[2], 2), "repetitions": r[3],
                "exposures": r[4],
            }
            for r in rows
        ]

    def get_mastery_summary(self, domain: Optional[str] = None) -> dict:
        """
        Return a summary of concept mastery distribution.
        Used for the UI 'Knowledge Radar' widget.
        """
        where = "1=1"
        params: list = []
        if domain and domain != "general":
            where = "domain = ?"
            params.append(domain)

        with sqlite3.connect(self._db) as conn:
            rows = conn.execute(
                f"SELECT name, mastery, domain FROM concepts WHERE {where} "
                "ORDER BY mastery DESC LIMIT 50",
                params
            ).fetchall()

        if not rows:
            return {"total": 0, "novice": [], "familiar": [], "expert": []}

        novice   = [r[0] for r in rows if r[1] < MASTERY_NOVICE]
        familiar = [r[0] for r in rows if MASTERY_NOVICE <= r[1] < MASTERY_EXPERT]
        expert   = [r[0] for r in rows if r[1] >= MASTERY_EXPERT]

        return {
            "total":    len(rows),
            "novice":   novice[:10],
            "familiar": familiar[:10],
            "expert":   expert[:10],
        }

    def get_all_concepts(self, domain: Optional[str] = None, min_mastery: float = 0.0) -> list[dict]:
        """Return all tracked concepts, optionally filtered."""
        where = "mastery >= ?"
        params: list = [min_mastery]
        if domain and domain != "general":
            where += " AND domain = ?"
            params.append(domain)
        with sqlite3.connect(self._db) as conn:
            rows = conn.execute(
                f"SELECT name, domain, mastery, exposure_count FROM concepts "
                f"WHERE {where} ORDER BY mastery DESC LIMIT 100",
                params
            ).fetchall()
        return [{"concept": r[0], "domain": r[1], "mastery": round(r[2], 2), "exposures": r[3]}
                for r in rows]

    def skip_basics_for(self, concept: str) -> bool:
        """
        Returns True if Jarvis should skip basic explanations of this concept.
        Used in system prompt: 'User is familiar with X — don't over-explain it.'
        """
        concept = concept.lower().strip()
        with sqlite3.connect(self._db) as conn:
            row = conn.execute(
                "SELECT mastery FROM concepts WHERE name = ?", (concept,)
            ).fetchone()
        if row:
            return row[0] >= MASTERY_FAMILIAR
        return False

    def get_familiar_concepts(self, limit: int = 20) -> list[str]:
        """Return list of concepts the user knows well — for 'skip basics' injection."""
        with sqlite3.connect(self._db) as conn:
            rows = conn.execute(
                "SELECT name FROM concepts WHERE mastery >= ? ORDER BY mastery DESC LIMIT ?",
                (MASTERY_FAMILIAR, limit)
            ).fetchall()
        return [r[0] for r in rows]


# ── Module-level singleton ──────────────────────────────────────────────────────
_tracker: Optional[ConceptTracker] = None

def get_tracker() -> ConceptTracker:
    global _tracker
    if _tracker is None:
        _tracker = ConceptTracker()
    return _tracker
