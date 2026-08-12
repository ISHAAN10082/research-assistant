"""
macOS menu bar app — rumps.
Green dot = running, red = error, yellow = offline mode.
"""
import asyncio
import logging
import os
import subprocess
import sys
import threading

import rumps

sys.path.insert(0, os.path.dirname(__file__))
from config import WEB_PORT

log = logging.getLogger(__name__)


class JarvisMenuBar(rumps.App):
    """
    Menu bar app that wraps the Jarvis engine.
    Runs the async engine in a background thread with its own event loop.
    """

    def __init__(self, engine=None, tts=None):
        super().__init__(
            name="Jarvis",
            title="●",
            icon=None,
            quit_button="Quit Jarvis",
        )
        self._engine   = engine
        self._tts      = tts
        self._online   = True
        self._loop     = None
        self._ptt_active = False

        # Menu items
        self.menu = [
            rumps.MenuItem("Open Web UI",       callback=self.open_web_ui),
            rumps.separator,
            rumps.MenuItem("Mode: Research",     callback=self.set_mode_research),
            rumps.MenuItem("Mode: Code",         callback=self.set_mode_code),
            rumps.MenuItem("Mode: Brainstorm",   callback=self.set_mode_brainstorm),
            rumps.separator,
            rumps.MenuItem("Always Listen (⌥L)", callback=self.toggle_listen),
            rumps.MenuItem("Scan Screen (⌥S)",   callback=self.scan_screen),
            rumps.separator,
            rumps.MenuItem("Run Nightly Now",    callback=self.run_nightly),
            rumps.MenuItem("Ingest Folder...",   callback=self.ingest_folder),
            rumps.MenuItem("Clear History",      callback=self.clear_history),
            rumps.separator,
            rumps.MenuItem("Status",             callback=self.show_status),
        ]

        self._listening = False
        self.title = "● Jarvis"

    # ── Menu actions ──────────────────────────────────────────────────────────

    def open_web_ui(self, _):
        subprocess.run(["open", f"http://localhost:{WEB_PORT}"], check=False)

    def set_mode_research(self, _):
        if self._engine:
            self._engine.set_mode("research")
        rumps.notification("Jarvis", "", "Mode: Research")

    def set_mode_code(self, _):
        if self._engine:
            self._engine.set_mode("code")
        rumps.notification("Jarvis", "", "Mode: Code")

    def set_mode_brainstorm(self, _):
        if self._engine:
            self._engine.set_mode("brainstorm")
        rumps.notification("Jarvis", "", "Mode: Brainstorm")

    def toggle_listen(self, sender):
        self._listening = not self._listening
        sender.title = ("Stop Listening" if self._listening else "Always Listen (⌥L)")
        self.title   = ("🔴 Jarvis" if self._listening else "● Jarvis")

    def scan_screen(self, _):
        """Capture Mac camera → Gemini Vision → save to Obsidian."""
        def _do_scan():
            import asyncio
            from perception.vision import capture_mac_camera, scan_and_save
            async def _scan():
                img = await capture_mac_camera()
                text, path = await scan_and_save(img, source="mac_camera")
                rumps.notification("Jarvis", "Scan complete", path.name if path else "failed")
            asyncio.run(_scan())

        threading.Thread(target=_do_scan, daemon=True).start()

    def run_nightly(self, _):
        """Trigger nightly pipeline immediately."""
        def _run():
            import asyncio
            from pipeline.nightly import NightlyPipeline
            async def _go():
                p = NightlyPipeline()
                await p.run()
                rumps.notification("Jarvis", "Nightly pipeline", "Complete")
            asyncio.run(_go())

        threading.Thread(target=_run, daemon=True).start()
        rumps.notification("Jarvis", "Nightly pipeline", "Starting...")

    def ingest_folder(self, _):
        """Open folder picker and ingest PDFs."""
        try:
            result = subprocess.run(
                ["osascript", "-e",
                 'POSIX path of (choose folder with prompt "Select folder to ingest:")'],
                capture_output=True, text=True,
            )
            folder = result.stdout.strip()
            if folder:
                def _ingest():
                    from pathlib import Path
                    from pipeline.ingestion import ingest_directory
                    n = ingest_directory(Path(folder))
                    rumps.notification("Jarvis", f"Ingested {n} chunks", folder)
                threading.Thread(target=_ingest, daemon=True).start()
        except Exception as e:
            rumps.notification("Jarvis", "Ingest error", str(e))

    def clear_history(self, _):
        if self._engine:
            self._engine.clear_history()
        rumps.notification("Jarvis", "", "Conversation history cleared")

    def show_status(self, _):
        from memory.semantic import get_stats
        from inference.rate_limiter import get_limiter
        stats   = get_stats()
        limiter = get_limiter()
        limits  = limiter.status()

        msg = (
            f"KB chunks: {stats.get('total_chunks', 0):,}\n"
            + "\n".join(
                f"{k}: {v['budget_pct']}"
                for k, v in limits.items()
                if k != "offline_qwen"
            )
        )
        rumps.notification("Jarvis Status", "", msg)

    # ── Status updates ────────────────────────────────────────────────────────

    def set_offline(self, offline: bool):
        self._online = not offline
        self.title = ("🟡 Jarvis (offline)" if offline else "● Jarvis")
        if self._engine:
            self._engine._router.set_offline(offline)

    def set_error(self, msg: str):
        self.title = "🔴 Jarvis"
        rumps.notification("Jarvis Error", "", msg)
