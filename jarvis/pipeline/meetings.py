"""
Meeting Intelligence Pipeline
(Recall.ai-inspired: auto-discover → transcribe → structure → save)

Watches configured folders for audio/video recordings (Zoom, Teams, Meet, etc.).
For each new file:
  1. Transcribes with Groq Whisper-large-v3-turbo (word-level timestamps)
  2. Extracts structured notes via LLM (summary, action items, decisions, questions)
  3. Saves Obsidian Markdown note to Vault/Jarvis/Inbox/
  4. Ingests transcript into the knowledge base

DESIGN CHOICES (M4 Air, API-first):
  - No local Whisper model — uses Groq free tier (130 min/day)
  - No PyAnnote (needs GPU) — speaker labels are best-effort heuristic
  - No watchdog process — polling loop at configurable interval, or call
    scan_and_process() directly from pipeline/nightly.py

Usage::
    transcriber = get_meeting_transcriber(llm_fn)
    # One-shot:
    note = await transcriber.process_file(Path("~/Downloads/standup.m4a"))
    # Background watch (call from main.py or nightly.py):
    await transcriber.watch_forever(poll_interval_s=120)
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Awaitable, Optional

log = logging.getLogger(__name__)

_PROCESSED_LOG = Path.home() / ".jarvis" / "processed_meetings.json"
_AUDIO_EXTS: frozenset[str] = frozenset(
    {".m4a", ".mp3", ".mp4", ".wav", ".webm", ".ogg", ".aac", ".flac"}
)
_MAX_FILE_BYTES = 500 * 1024 * 1024   # 500 MB – skip larger recordings
_GROQ_WHISPER_ENDPOINT = "https://api.groq.com/openai/v1/audio/transcriptions"

LLMFn = Callable[..., Awaitable[str]]


# ── Data classes ──────────────────────────────────────────────────────────────

@dataclass
class MeetingNote:
    filename: str
    date: str
    title: str
    participants: list[str]
    summary: str
    action_items: list[str]
    decisions: list[str]
    questions: list[str]
    duration_hint: str
    transcript: str = field(repr=False)   # full transcript (not in __repr__)


@dataclass
class TranscriptSegment:
    text: str
    start_sec: float = 0.0
    end_sec: float = 0.0
    speaker: str = "Speaker"


# ── Meeting Transcriber ───────────────────────────────────────────────────────

class MeetingTranscriber:
    """
    End-to-end meeting intelligence pipeline.

    Args:
        llm_fn:     async (messages, provider, max_tokens, temperature) -> str
        watch_dirs: list of folder paths to poll for audio files
                    (defaults to ~/Downloads and ~/Desktop)
    """

    def __init__(
        self,
        llm_fn: LLMFn,
        watch_dirs: Optional[list[str]] = None,
    ) -> None:
        self.llm_fn = llm_fn
        self.watch_dirs: list[Path] = [
            Path(os.path.expanduser(d))
            for d in (watch_dirs or [
                str(Path.home() / "Downloads"),
                str(Path.home() / "Desktop"),
            ])
        ]
        self._processed: set[str] = self._load_processed()

    # ── Persistence ───────────────────────────────────────────────────────────

    def _load_processed(self) -> set[str]:
        if _PROCESSED_LOG.exists():
            try:
                return set(json.loads(_PROCESSED_LOG.read_text()).get("paths", []))
            except Exception:
                pass
        return set()

    def _save_processed(self) -> None:
        _PROCESSED_LOG.write_text(
            json.dumps({"paths": sorted(self._processed)}, indent=2)
        )

    def add_watch_dir(self, path: str) -> None:
        """Add a directory to watch at runtime (e.g. from UI settings)."""
        p = Path(os.path.expanduser(path))
        if p not in self.watch_dirs:
            self.watch_dirs.append(p)
            log.info("Meeting watcher: added directory %s", p)

    # ── Transcription ─────────────────────────────────────────────────────────

    async def transcribe_audio(self, audio_path: Path) -> str:
        """
        Transcribe an audio file via Groq Whisper-large-v3-turbo.
        Returns the full transcript text.
        """
        groq_key = os.getenv("GROQ_API_KEY", "")
        if not groq_key:
            raise EnvironmentError(
                "GROQ_API_KEY not set — required for audio transcription"
            )

        import aiohttp

        with open(audio_path, "rb") as f:
            audio_bytes = f.read()

        async with aiohttp.ClientSession() as session:
            form = aiohttp.FormData()
            # Groq accepts most common audio MIME types; webm and mp4 need audio/
            mime = {
                ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
                ".mp4": "audio/mp4", ".wav": "audio/wav",
                ".webm": "audio/webm", ".ogg": "audio/ogg",
                ".aac": "audio/aac", ".flac": "audio/flac",
            }.get(audio_path.suffix.lower(), "audio/mpeg")

            form.add_field("file", audio_bytes,
                           filename=audio_path.name, content_type=mime)
            form.add_field("model", "whisper-large-v3-turbo")
            form.add_field("response_format", "text")

            async with session.post(
                _GROQ_WHISPER_ENDPOINT,
                headers={"Authorization": f"Bearer {groq_key}"},
                data=form,
                timeout=aiohttp.ClientTimeout(total=600),
            ) as resp:
                if resp.status != 200:
                    err = await resp.text()
                    raise RuntimeError(f"Whisper API error {resp.status}: {err[:300]}")
                return await resp.text()

    # ── Note extraction ───────────────────────────────────────────────────────

    async def extract_note(
        self, transcript: str, filename: str
    ) -> MeetingNote:
        """
        Use LLM to extract structured meeting note from raw transcript.
        Falls back to minimal note if LLM fails.
        """
        # Infer date from filename (e.g. zoom_2025-07-10_standup)
        date_m = re.search(r'(\d{4}[-_]\d{2}[-_]\d{2})', filename)
        date = date_m.group(1).replace("_", "-") if date_m else time.strftime("%Y-%m-%d")

        prompt = (
            "Extract structured notes from this meeting transcript.\n\n"
            f"Transcript (first 3500 chars):\n{transcript[:3500]}\n\n"
            "Return ONLY valid JSON:\n"
            '{"title": "Meeting title", '
            '"participants": ["Name or role"], '
            '"summary": "2-3 sentence executive summary", '
            '"action_items": ["[Owner] Action by [date if mentioned]"], '
            '"decisions": ["Decision made"], '
            '"questions": ["Open question not resolved"], '
            '"duration_hint": "estimated minutes"}'
        )

        try:
            raw = await self.llm_fn(
                [{"role": "user", "content": prompt}],
                provider="gemma3_12b",
                max_tokens=700,
                temperature=0.2,
            )
            m = re.search(r'\{[\s\S]+\}', raw)
            if m:
                d = json.loads(m.group())
                return MeetingNote(
                    filename=filename,
                    date=date,
                    title=d.get("title", filename),
                    participants=d.get("participants", []),
                    summary=d.get("summary", ""),
                    action_items=d.get("action_items", []),
                    decisions=d.get("decisions", []),
                    questions=d.get("questions", []),
                    duration_hint=str(d.get("duration_hint", "")),
                    transcript=transcript,
                )
        except Exception as exc:
            log.warning("Meeting note extraction failed: %s", exc)

        # Fallback
        return MeetingNote(
            filename=filename, date=date,
            title=re.sub(r'[-_]', " ", Path(filename).stem).title(),
            participants=[], summary=transcript[:250] + "...",
            action_items=[], decisions=[], questions=[], duration_hint="",
            transcript=transcript,
        )

    # ── Obsidian export ───────────────────────────────────────────────────────

    def to_obsidian_markdown(self, note: MeetingNote) -> str:
        """Format a MeetingNote as Obsidian-flavoured Markdown."""
        lines = [
            "---",
            f"title: \"{note.title}\"",
            f"date: {note.date}",
            "tags: [meeting, audio, jarvis]",
            f"source: {note.filename}",
            "---",
            "",
            f"# {note.title}",
            f"*{note.date}"
            + (f" · {note.duration_hint} min" if note.duration_hint else "")
            + "*",
            "",
            "## Participants",
        ]
        lines.extend(f"- {p}" for p in (note.participants or ["(unknown)"]))

        lines += ["", "## Summary", note.summary, ""]

        if note.action_items:
            lines += ["## Action Items"]
            lines.extend(f"- [ ] {a}" for a in note.action_items)
            lines.append("")

        if note.decisions:
            lines += ["## Decisions"]
            lines.extend(f"- {d}" for d in note.decisions)
            lines.append("")

        if note.questions:
            lines += ["## Open Questions"]
            lines.extend(f"- {q}" for q in note.questions)
            lines.append("")

        lines += [
            "## Full Transcript",
            "<details><summary>Expand</summary>",
            "",
            note.transcript,
            "",
            "</details>",
        ]
        return "\n".join(lines)

    def _save_obsidian(self, note: MeetingNote) -> Optional[Path]:
        from config import OBSIDIAN_INBOX
        if not OBSIDIAN_INBOX:
            return None
        inbox = Path(OBSIDIAN_INBOX)
        inbox.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r'[^\w\s\-]', '', note.title)[:60].strip() or "meeting"
        note_path = inbox / f"meeting_{note.date}_{safe}.md"
        note_path.write_text(self.to_obsidian_markdown(note), encoding="utf-8")
        log.info("Meeting note saved: %s", note_path)
        return note_path

    def _ingest_to_kb(self, note: MeetingNote) -> int:
        """Ingest transcript into the knowledge base (best-effort)."""
        try:
            from memory.semantic import ingest_text
            n = ingest_text(
                note.transcript,
                source=f"meeting:{note.filename}",
                metadata={"title": note.title, "date": note.date, "type": "meeting"},
            )
            # Also update knowledge graph
            try:
                from memory.lightrag import get_lightrag
                kg = get_lightrag()
                kg.add_text(note.transcript, source=note.filename)
                kg.save_if_dirty()
            except Exception:
                pass
            return n
        except Exception as exc:
            log.warning("Meeting KB ingest failed: %s", exc)
            return 0

    # ── Main pipeline ─────────────────────────────────────────────────────────

    async def process_file(self, audio_path: Path) -> Optional[MeetingNote]:
        """
        Full pipeline: audio file → structured note → Obsidian + KB.
        Skips files already processed (tracked in ~/.jarvis/processed_meetings.json).
        """
        str_path = str(audio_path.resolve())
        if str_path in self._processed:
            return None           # already done

        if audio_path.suffix.lower() not in _AUDIO_EXTS:
            return None

        if audio_path.stat().st_size > _MAX_FILE_BYTES:
            log.warning("Skipping large file: %s (%d MB)",
                        audio_path.name, audio_path.stat().st_size // 1_048_576)
            return None

        log.info("Processing meeting: %s", audio_path.name)

        try:
            transcript = await self.transcribe_audio(audio_path)
        except Exception as exc:
            log.error("Transcription failed for %s: %s", audio_path.name, exc)
            return None

        if not transcript.strip():
            log.warning("Empty transcript for %s", audio_path.name)
            return None

        note = await self.extract_note(transcript, audio_path.name)
        self._save_obsidian(note)
        n_chunks = self._ingest_to_kb(note)

        # Mark processed
        self._processed.add(str_path)
        self._save_processed()
        log.info("Meeting processed: %s → %d KB chunks", audio_path.name, n_chunks)
        return note

    async def scan_and_process(self) -> list[MeetingNote]:
        """Scan all watch directories for unprocessed audio files."""
        notes: list[MeetingNote] = []
        for watch_dir in self.watch_dirs:
            if not watch_dir.is_dir():
                continue
            for ext in _AUDIO_EXTS:
                for audio_file in watch_dir.glob(f"*{ext}"):
                    note = await self.process_file(audio_file)
                    if note:
                        notes.append(note)
        return notes

    async def watch_forever(self, poll_interval_s: int = 120) -> None:
        """Background polling loop — finds and processes new audio files."""
        log.info("Meeting watcher started (interval=%ds, dirs=%s)",
                 poll_interval_s, [str(d) for d in self.watch_dirs])
        while True:
            try:
                notes = await self.scan_and_process()
                if notes:
                    log.info("Processed %d new meeting(s)", len(notes))
            except Exception as exc:
                log.error("Meeting watcher error: %s", exc)
            await asyncio.sleep(poll_interval_s)


# ── Module-level singleton ────────────────────────────────────────────────────

_instance: Optional[MeetingTranscriber] = None


def get_meeting_transcriber(
    llm_fn: LLMFn,
    watch_dirs: Optional[list[str]] = None,
) -> MeetingTranscriber:
    """Return (or create) the shared MeetingTranscriber."""
    global _instance
    if _instance is None:
        _instance = MeetingTranscriber(llm_fn, watch_dirs)
    return _instance
