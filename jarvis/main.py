"""
Jarvis — main entry point.

Starts:
  1. ConversationEngine
  2. VAD loop (background thread)
  3. FastAPI web server (background thread)
  4. Obsidian file watcher (background thread)
  5. Menu bar app (main thread — required by macOS)

Usage:
  python main.py                   # full mode
  python main.py --no-voice        # text-only (web UI)
  python main.py --offline         # force offline LLM
  python main.py --ingest /path    # ingest directory then start
"""
import argparse
import asyncio
import logging
import os
import sys
import threading
from pathlib import Path

import uvicorn

# Prevent HF progress bars and parallelism warnings in production
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

# Setup logging before other imports
logging.basicConfig(
    level    = logging.INFO,
    format   = "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers = [
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(
            Path.home() / ".jarvis" / "logs" / "jarvis.log",
            encoding="utf-8",
        ),
    ],
)
log = logging.getLogger("jarvis.main")

# Suppress noisy third-party loggers that pollute the terminal
for _noisy in [
    "httpx", "httpcore", "sentence_transformers", "transformers",
    "huggingface_hub", "filelock", "urllib3", "asyncio",
]:
    logging.getLogger(_noisy).setLevel(logging.WARNING)

sys.path.insert(0, os.path.dirname(__file__))
import config as _cfg
from config import OBSIDIAN_VAULT
    

def parse_args():
    p = argparse.ArgumentParser(description="Jarvis — personal AI assistant")
    p.add_argument("--no-voice",  action="store_true", help="Disable VAD/TTS")
    p.add_argument("--offline",   action="store_true", help="Force offline LLM")
    p.add_argument("--ptt",       action="store_true", help="Push-to-talk instead of always-listen")
    p.add_argument("--ingest",    type=str, default=None, help="Ingest directory on startup")
    p.add_argument("--no-bar",    action="store_true", help="No menu bar (headless)")
    p.add_argument("--no-obsidian", action="store_true", help="Disable Obsidian vault watcher")
    p.add_argument("--no-warmup", action="store_true", help="Skip retrieval/model warmup on startup")
    p.add_argument("--port", type=int, default=None, help="Override web UI port (default: 8765)")
    return p.parse_args()


def _start_model_warmup():
    """Pre-load embedding model, reranker, and generation modules in background."""
    def _warm():
        try:
            log.info("Pre-warming retrieval models (background)...")
            from retrieval.dense import get_embed_model
            get_embed_model()
            from retrieval.reranker import _load_reranker
            _load_reranker()
            log.info("Retrieval models ready")
        except Exception as e:
            log.warning("Retrieval warm-up failed: %s", e)

        try:
            # Pre-load LightRAG (1265+ entities) so first COGNITION query doesn't block 18s
            from memory.lightrag import get_lightrag
            get_lightrag()
            log.info("LightRAG knowledge graph ready")
        except Exception as e:
            log.debug("LightRAG warm-up skipped: %s", e)

        try:
            # Pre-import generation modules so first !podcast / !slides is instant
            from generation import podcast, slides, diagrams
            log.info("Generation modules ready")
        except Exception as e:
            log.debug("Generation modules not available: %s", e)

        try:
            # Ensure media directory exists
            from config import MEDIA_DIR
            MEDIA_DIR.mkdir(parents=True, exist_ok=True)
            log.info("Media directory ready: %s", MEDIA_DIR)
        except Exception as e:
            log.warning("Media dir setup failed: %s", e)

        try:
            # The rapid-mlx server process staying resident ("warm" per its
            # step-05 naming) does NOT mean the first inference is fast — MLX
            # lazily JIT-compiles its compute graph on first use. Measured
            # directly: first reflex-tier completion after a Jarvis restart
            # took 14.1s, the next (identical shape) took 0.3s. Firing one
            # throwaway completion here forces that one-time cost into
            # startup instead of onto the user's first REFLEX-tier query.
            import urllib.request
            import json as _json
            from config import MLX_BASE_URL, MLX_MODEL
            req = urllib.request.Request(
                f"{MLX_BASE_URL}/chat/completions",
                data=_json.dumps({
                    "model": MLX_MODEL,
                    "messages": [{"role": "user", "content": "hi"}],
                    "max_tokens": 1,
                }).encode(),
                headers={"Content-Type": "application/json"},
            )
            urllib.request.urlopen(req, timeout=30)
            log.info("Local MLX reflex model warmed")
        except Exception as e:
            log.debug("MLX reflex warm-up skipped: %s", e)

    threading.Thread(target=_warm, daemon=True, name="model-warmup").start()


def start_web_server(engine, tts, host: str | None = None, port: int | None = None):
    """Start FastAPI web UI in a background thread."""
    from output.web_ui import app, set_engine
    set_engine(engine, tts)
    host = host or _cfg.WEB_HOST
    port = int(port or _cfg.WEB_PORT)

    config = uvicorn.Config(
        app,
        host      = host,
        port      = port,
        log_level = "warning",
        loop      = "asyncio",
    )
    server = uvicorn.Server(config)

    def _run():
        asyncio.run(server.serve())

    t = threading.Thread(target=_run, daemon=True, name="web-server")
    t.start()
    log.info("Web UI running at http://localhost:%d", port)
    return t


def start_vad_loop(engine, tts, push_to_talk: bool = False):
    """Start VAD → STT → Engine → TTS loop in a background thread."""
    from perception.vad import VADStream

    async def _vad_loop():
        vad = VADStream(push_to_talk=push_to_talk)
        log.info("VAD loop started (ptt=%s)", push_to_talk)
        async for wav_bytes in vad:
            try:
                text = await engine.transcribe(wav_bytes)
                if text and len(text.strip()) > 2:
                    log.info("Heard: %s", text[:80])
                    await engine.process_utterance(text)
            except Exception as e:
                log.error("VAD loop error: %s", e)

    def _run():
        asyncio.run(_vad_loop())

    t = threading.Thread(target=_run, daemon=True, name="vad-loop")
    t.start()
    return t


def start_obsidian_watcher(vault_path: Path):
    """Start Obsidian vault file watcher in a background thread."""
    def _run():
        from pipeline.ingestion import ObsidianWatcher

        watcher = ObsidianWatcher(vault_path)
        watcher.start()
        # Keep thread alive
        import time
        while True:
            time.sleep(60)

    t = threading.Thread(target=_run, daemon=True, name="obsidian-watcher")
    t.start()
    log.info("Obsidian watcher started on %s", vault_path)
    return t


def run_ingest(directory: str):
    """Ingest a directory before starting."""
    from pipeline.ingestion import ingest_directory
    path = Path(directory)
    if path.exists():
        log.info("Ingesting %s...", path)
        n = ingest_directory(path)
        log.info("Ingested %d chunks from %s", n, path)
    else:
        log.error("Ingest path does not exist: %s", path)


def main():
    args = parse_args()

    log.info("Starting Jarvis...")
    log.info("  offline=%s  voice=%s  ptt=%s", args.offline, not args.no_voice, args.ptt)

    # Register SIGTERM/SIGINT/atexit handlers explicitly, on the main thread,
    # before any background threads start — previously only registered as an
    # accidental side effect of some other code path importing agents.cleanup.
    from agents.cleanup import setup_shutdown_handlers
    setup_shutdown_handlers()

    if args.port:
        _cfg.WEB_PORT = args.port
        log.info("Web port overridden to %d", args.port)

    # Optional startup ingestion
    if args.ingest:
        run_ingest(args.ingest)

    # Initialize TTS
    tts = None
    if not args.no_voice:
        from output.tts import TTSPlayer
        tts = TTSPlayer()
        log.info("TTS initialized")

    # Initialize conversation engine
    from conversation.engine import ConversationEngine
    engine = ConversationEngine(tts_player=tts, force_offline=args.offline)
    log.info("Conversation engine initialized")

    # Pre-warm retrieval models in background — first query will be instant
    skip_warmup = args.no_warmup or os.getenv("JARVIS_SKIP_WARMUP", "").lower() in {"1", "true", "yes"}
    if not args.offline and not skip_warmup:
        _start_model_warmup()
    elif skip_warmup:
        log.info("Skipping retrieval warm-up")

    # Start background services
    start_web_server(engine, tts, host=_cfg.WEB_HOST, port=_cfg.WEB_PORT)

    if not args.no_voice:
        start_vad_loop(engine, tts, push_to_talk=args.ptt)

    if not args.no_obsidian and OBSIDIAN_VAULT.exists():
        start_obsidian_watcher(OBSIDIAN_VAULT)

    # Register global hotkeys (macOS)
    if not args.no_bar:
        try:
            _register_hotkeys(engine, tts)
        except Exception as e:
            log.warning("Hotkeys unavailable: %s", e)

    log.info("Jarvis ready. Web UI: http://localhost:%d", _cfg.WEB_PORT)

    # Start menu bar (blocks main thread — macOS requirement)
    if not args.no_bar:
        try:
            from menu_bar import JarvisMenuBar
            bar = JarvisMenuBar(engine=engine, tts=tts)
            if args.offline:
                bar.set_offline(True)
            bar.run()
        except Exception as e:
            log.error("Menu bar failed (running headless): %s", e)
            _run_headless()
    else:
        _run_headless()


def _run_headless():
    """Keep main thread alive without menu bar."""
    import time
    log.info("Running headless. Press Ctrl+C to exit.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        log.info("Jarvis shutting down")


def _register_hotkeys(engine, tts):
    """
    Register global hotkeys via pynput (optional dependency).
    ⌥L = toggle always-listen
    ⌥Space = push-to-talk
    ⌥S = scan screen
    ⌥M = cycle mode
    """
    try:
        from pynput import keyboard as kb
    except ImportError:
        log.debug("pynput not installed — global hotkeys disabled")
        return

    modes = ["research", "code", "brainstorm", "review"]
    mode_idx = [0]

    def on_hotkey_scan():
        async def _do():
            from perception.vision import capture_mac_camera, scan_and_save
            img = await capture_mac_camera()
            await scan_and_save(img, source="mac_camera")
        threading.Thread(target=lambda: asyncio.run(_do()), daemon=True).start()

    def on_hotkey_mode():
        mode_idx[0] = (mode_idx[0] + 1) % len(modes)
        engine.set_mode(modes[mode_idx[0]])

    hotkey_map = {
        "<alt>s": on_hotkey_scan,
        "<alt>m": on_hotkey_mode,
    }

    listener = kb.GlobalHotKeys(hotkey_map)
    listener.start()
    log.info("Global hotkeys registered: ⌥S=scan, ⌥M=mode")


if __name__ == "__main__":
    main()
