"""
Project-local semantic index for code and text repositories.

Keeps codebase embeddings isolated from the global research KB so agent runs can
gain deep semantic file/chunk retrieval without contaminating general answers.
"""
from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path

from retrieval.dense import dense_search, get_collection, upsert_chunks

log = logging.getLogger(__name__)

_SUPPORTED_EXTS = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".rs", ".go", ".java",
    ".c", ".cpp", ".h", ".hpp", ".swift", ".rb", ".php", ".sh",
    ".json", ".yaml", ".yml", ".toml", ".md", ".txt", ".rst",
    ".css", ".html", ".sql",
}
_IGNORED_DIRS = {
    ".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache",
    ".pytest_cache", "dist", "build", ".next", ".idea", ".vscode",
}
_MAX_FILE_BYTES = 220_000
_MAX_FILES = 800
_MAX_LINES_PER_CHUNK = 80
_CHUNK_OVERLAP_LINES = 12


def _resolved_root(root: str | Path) -> Path:
    return Path(root).expanduser().resolve()


def _root_hash(root: str | Path) -> str:
    return hashlib.md5(str(_resolved_root(root)).encode("utf-8")).hexdigest()[:12]


def project_collection_name(root: str | Path) -> str:
    return f"project_code_{_root_hash(root)}"


def project_index_stats(root: str | Path) -> dict:
    collection = get_collection(project_collection_name(root))
    return {
        "root": str(_resolved_root(root)),
        "collection": project_collection_name(root),
        "chunks": collection.count(),
    }


def clear_project_index(root: str | Path) -> None:
    collection = get_collection(project_collection_name(root))
    payload = collection.get(include=[])
    ids = payload.get("ids", []) or []
    if ids:
        collection.delete(ids=ids)


def _iter_project_files(root: Path):
    count = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [
            d for d in dirnames
            if d not in _IGNORED_DIRS and not d.startswith(".")
        ]
        for fname in sorted(filenames):
            path = Path(dirpath) / fname
            if path.suffix.lower() not in _SUPPORTED_EXTS:
                continue
            if count >= _MAX_FILES:
                return
            try:
                if path.stat().st_size > _MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            count += 1
            yield path


def _chunk_code_text(text: str) -> list[str]:
    lines = text.splitlines()
    if not lines:
        return []

    chunks: list[str] = []
    start = 0
    while start < len(lines):
        end = min(len(lines), start + _MAX_LINES_PER_CHUNK)
        chunk = "\n".join(lines[start:end]).strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(lines):
            break
        start = max(start + 1, end - _CHUNK_OVERLAP_LINES)
    return chunks


def index_project(root: str | Path, *, force_reindex: bool = False) -> dict:
    root_path = _resolved_root(root)
    if not root_path.is_dir():
        raise FileNotFoundError(f"Project directory not found: {root_path}")

    collection_name = project_collection_name(root_path)
    if force_reindex:
        clear_project_index(root_path)

    ids: list[str] = []
    texts: list[str] = []
    metadatas: list[dict] = []
    indexed_files = 0
    indexed_chunks = 0
    skipped_files = 0

    for path in _iter_project_files(root_path):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            skipped_files += 1
            continue

        rel_path = str(path.relative_to(root_path))
        chunks = _chunk_code_text(text)
        if not chunks:
            skipped_files += 1
            continue

        indexed_files += 1
        source = f"project:{_root_hash(root_path)}:{rel_path}"
        for idx, chunk in enumerate(chunks):
            ids.append(
                f"{_root_hash(root_path)}_{hashlib.md5(f'{rel_path}:{idx}'.encode('utf-8')).hexdigest()[:16]}"
            )
            texts.append(chunk)
            metadatas.append({
                "source": source,
                "project_root": str(root_path),
                "relative_path": rel_path,
                "absolute_path": str(path),
                "extension": path.suffix.lower(),
                "chunk_index": idx,
                "kind": "project_code",
            })
        indexed_chunks += len(chunks)

    if texts:
        upsert_chunks(collection_name, ids, texts, metadatas)

    stats = project_index_stats(root_path)
    stats.update({
        "indexed_files": indexed_files,
        "indexed_chunks": indexed_chunks,
        "skipped_files": skipped_files,
        "force_reindex": force_reindex,
    })
    return stats


def search_project_index(root: str | Path, query: str, *, top_k: int = 8) -> list[dict]:
    root_path = _resolved_root(root)
    results = dense_search(
        project_collection_name(root_path),
        query,
        n_results=top_k,
        where={"project_root": str(root_path)},
    )
    shaped: list[dict] = []
    for item in results:
        meta = item.get("metadata", {}) or {}
        shaped.append({
            "path": meta.get("relative_path", ""),
            "absolute_path": meta.get("absolute_path", ""),
            "score": round(float(item.get("score", 0.0)), 4),
            "chunk_index": meta.get("chunk_index", 0),
            "snippet": item.get("text", "")[:500],
            "extension": meta.get("extension", ""),
        })
    return shaped
