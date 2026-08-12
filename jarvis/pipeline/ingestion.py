"""
Ingestion pipeline — PDF, Markdown, plain text → ChromaDB + BM25.

Usage:
  python pipeline/ingestion.py /path/to/papers/  # directory of PDFs
  python pipeline/ingestion.py paper.pdf          # single PDF
"""
import asyncio
import logging
import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

log = logging.getLogger(__name__)


def _semantic_ops():
    """
    Import semantic-memory operations lazily so startup paths like the
    Obsidian watcher do not pull torch/sentence-transformers into process init.
    """
    from memory.semantic import ingest_text, remove_source

    return ingest_text, remove_source


def ingest_pdf(path: Path) -> int:
    """Extract text from PDF and ingest into KB. Returns chunk count."""
    ingest_text, remove_source = _semantic_ops()
    try:
        import fitz   # pymupdf
    except ImportError:
        log.error("pymupdf not installed. Run: pip install pymupdf")
        return 0

    try:
        doc = fitz.open(str(path))
    except Exception as e:
        log.error("Cannot open PDF %s: %s", path, e)
        return 0

    parts = []
    for page in doc:
        text = page.get_text("text")
        if text.strip():
            parts.append(text)
    doc.close()

    if not parts:
        log.warning("No text extracted from %s", path)
        return 0

    full_text = "\n\n".join(parts)
    source    = f"pdf:{path.name}"
    remove_source(source)   # remove stale version if re-ingesting
    n = ingest_text(
        full_text,
        source=source,
        metadata={"filename": path.name, "type": "paper", "path": str(path)},
    )
    # ── Also populate LightRAG knowledge graph ────────────────────────────────
    try:
        from memory.lightrag import get_lightrag
        kg = get_lightrag()
        kg.add_text(full_text, source=source)
        kg.save_if_dirty()
    except Exception:
        pass
    log.info("Ingested %s: %d chunks", path.name, n)
    return n


def ingest_pdf_bytes(data: bytes, filename: str) -> int:
    """Ingest PDF from bytes (for web upload endpoint)."""
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(data)
        tmp = Path(f.name)
    try:
        return ingest_pdf(tmp)
    finally:
        tmp.unlink(missing_ok=True)


def ingest_markdown(path: Path) -> int:
    """Ingest a Markdown/text file."""
    ingest_text, remove_source = _semantic_ops()
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except Exception as e:
        log.error("Cannot read %s: %s", path, e)
        return 0

    source = f"md:{path.name}"
    remove_source(source)
    n = ingest_text(
        text,
        source=source,
        metadata={"filename": path.name, "type": "note", "path": str(path)},
    )
    try:
        from memory.lightrag import get_lightrag
        kg = get_lightrag()
        kg.add_text(text, source=source)
        kg.save_if_dirty()
    except Exception:
        pass
    return n


def ingest_directory(directory: Path, recursive: bool = True, extensions: set = None) -> int:
    """Ingest all supported files in a directory."""
    if extensions is None:
        extensions = {".pdf", ".md", ".txt", ".rst"}

    total = 0
    glob  = "**/*" if recursive else "*"
    for path in sorted(directory.glob(glob)):
        if path.is_file() and path.suffix.lower() in extensions:
            if path.suffix.lower() == ".pdf":
                total += ingest_pdf(path)
            else:
                total += ingest_markdown(path)

    log.info("Directory ingestion complete: %d total chunks from %s", total, directory)
    return total


class ObsidianWatcher:
    """
    Watches Obsidian vault for file changes and re-ingests modified files.
    Uses watchdog observer.
    """

    def __init__(self, vault_path: Path):
        self._vault = vault_path
        self._observer = None

    def start(self):
        try:
            from watchdog.observers import Observer
            from watchdog.events import FileSystemEventHandler
        except ImportError:
            log.error("watchdog not installed. Run: pip install watchdog")
            return

        class Handler(FileSystemEventHandler):
            def on_modified(self, event):
                if event.is_directory:
                    return
                path = Path(event.src_path)
                if path.suffix.lower() in {".md", ".txt"}:
                    log.info("Obsidian file changed: %s", path.name)
                    ingest_markdown(path)

            def on_created(self, event):
                self.on_modified(event)

        from watchdog.observers import Observer
        self._observer = Observer()
        self._observer.schedule(Handler(), str(self._vault), recursive=True)
        self._observer.start()
        log.info("Obsidian watcher started on %s", self._vault)

    def stop(self):
        if self._observer:
            self._observer.stop()
            self._observer.join()


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO)

    if len(sys.argv) < 2:
        print("Usage: python ingestion.py <path-to-pdf-or-directory>")
        sys.exit(1)

    target = Path(sys.argv[1])
    if target.is_dir():
        n = ingest_directory(target)
    elif target.suffix.lower() == ".pdf":
        n = ingest_pdf(target)
    else:
        n = ingest_markdown(target)

    print(f"Ingested {n} chunks from {target}")
