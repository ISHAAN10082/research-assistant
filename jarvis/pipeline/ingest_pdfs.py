"""
Standalone script: ingest a directory of PDFs into the Jarvis KB.
Run: python pipeline/ingest_pdfs.py /path/to/papers
"""
import logging
import os
import sys
from pathlib import Path

logging.basicConfig(
    level  = logging.INFO,
    format = "%(asctime)s [%(levelname)s] %(message)s",
)

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from pipeline.ingestion import ingest_directory, ingest_pdf
from memory.semantic import get_stats

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python ingest_pdfs.py <path-to-directory-or-pdf>")
        sys.exit(1)

    target = Path(sys.argv[1])
    print(f"\nIngesting: {target}\n")

    if target.is_dir():
        n = ingest_directory(target)
    elif target.suffix.lower() == ".pdf":
        n = ingest_pdf(target)
    else:
        print(f"Unsupported file type: {target.suffix}")
        sys.exit(1)

    stats = get_stats()
    print(f"\n✓ Done. Chunks added this run: {n}")
    print(f"✓ Total KB chunks: {stats.get('total_chunks', 0):,}")
