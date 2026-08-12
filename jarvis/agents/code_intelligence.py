"""
Code Intelligence Engine — tree-sitter AST + codebase graph + repo map.

Provides:
  - AST parsing for 8 languages (<5MB total RAM)
  - Symbol extraction (functions, classes, imports)
  - Codebase dependency graph
  - Aider-style repo map (condensed view of entire codebase)

All tree-sitter grammars are lazy-loaded on first parse of that language.
"""
import logging
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)

# Lazy imports — tree-sitter loaded only when needed
_ts = None
_parsers: dict[str, object] = {}
_MAX_CACHED_PARSERS = 5  # LRU-style cap to prevent unbounded memory growth


_ts_warned = False

def _ensure_tree_sitter():
    """Lazy-load tree-sitter. <5MB total for all grammars."""
    global _ts, _ts_warned
    if _ts is None:
        try:
            import tree_sitter as ts
            _ts = ts
        except ImportError:
            if not _ts_warned:
                log.warning("tree-sitter not installed — AST features disabled")
                _ts_warned = True
            return False
    return True


def _get_parser(language: str):
    """Get or create a tree-sitter parser for `language` (LRU-capped)."""
    if not _ensure_tree_sitter():
        return None

    if language in _parsers:
        return _parsers[language]

    # Evict oldest parser if cache is full
    if len(_parsers) >= _MAX_CACHED_PARSERS:
        oldest = next(iter(_parsers))
        del _parsers[oldest]
        log.debug("Evicted parser for %s (cache full)", oldest)

    try:
        import tree_sitter_languages
        parser = _ts.Parser()
        lang = tree_sitter_languages.get_language(language)
        parser.language = lang
        _parsers[language] = parser
    except Exception as e:
        log.warning("No tree-sitter grammar for %s: %s", language, e)
        return None
    return _parsers[language]


# Extension → tree-sitter language name
_EXT_TO_LANG = {
    ".py": "python", ".js": "javascript", ".ts": "typescript",
    ".tsx": "tsx", ".jsx": "javascript",
    ".rs": "rust", ".go": "go", ".java": "java",
    ".c": "c", ".cpp": "cpp", ".h": "c", ".hpp": "cpp",
    ".rb": "ruby", ".swift": "swift",
    ".css": "css", ".html": "html",
    ".json": "json", ".yaml": "yaml", ".yml": "yaml",
    ".toml": "toml", ".sh": "bash", ".bash": "bash",
}


def lang_from_path(path: str) -> str | None:
    """Infer tree-sitter language from file path."""
    return _EXT_TO_LANG.get(Path(path).suffix.lower())


@dataclass(slots=True)
class Symbol:
    """A named symbol extracted from source code."""
    name: str
    kind: str  # "function", "class", "method", "import", "variable"
    start_line: int
    end_line: int
    signature: str = ""
    docstring: str = ""
    parent: str = ""  # enclosing class/module name


@dataclass(slots=True)
class FileAnalysis:
    """Analysis result for a single file."""
    path: str
    language: str
    symbols: list[Symbol] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    line_count: int = 0
    parse_errors: int = 0


def parse_file(path: str, content: str | None = None) -> FileAnalysis:
    """
    Parse a source file and extract symbols + imports.
    Uses tree-sitter for AST parsing, falls back to regex for unsupported languages.
    """
    p = Path(path)
    language = lang_from_path(path)
    if content is None:
        if not p.exists():
            return FileAnalysis(path=path, language=language or "unknown")
        try:
            content = p.read_text(errors="replace")
        except (OSError, PermissionError) as e:
            log.debug("Cannot read %s: %s", path, e)
            return FileAnalysis(path=path, language=language or "unknown")

    line_count = content.count("\n") + 1
    analysis = FileAnalysis(
        path=path, language=language or "unknown", line_count=line_count
    )

    if language and _ensure_tree_sitter():
        parser = _get_parser(language)
        if parser:
            try:
                tree = parser.parse(content.encode("utf-8"))
                _extract_symbols(tree.root_node, content, language, analysis)
                analysis.parse_errors = _count_errors(tree.root_node)
                return analysis
            except Exception as e:
                log.debug("tree-sitter parse failed for %s: %s", path, e)

    # Fallback: regex-based extraction for Python
    if language == "python" or p.suffix == ".py":
        _extract_python_regex(content, analysis)

    return analysis


def _extract_symbols(node, source: str, language: str, analysis: FileAnalysis):
    """Walk AST and extract symbols (depth-limited to prevent stack overflow)."""
    lines = source.split("\n")
    MAX_DEPTH = 50

    def _visit(n, parent_name: str = "", depth: int = 0):
        if depth > MAX_DEPTH:
            return
        ntype = n.type

        # Python
        if language == "python":
            if ntype == "function_definition":
                name_node = n.child_by_field_name("name")
                if name_node:
                    name = source[name_node.start_byte:name_node.end_byte]
                    sig = _get_line(lines, n.start_point[0])
                    doc = _get_docstring(n, source)
                    kind = "method" if parent_name else "function"
                    analysis.symbols.append(Symbol(
                        name=name, kind=kind,
                        start_line=n.start_point[0] + 1,
                        end_line=n.end_point[0] + 1,
                        signature=sig.strip(), docstring=doc,
                        parent=parent_name,
                    ))
            elif ntype == "class_definition":
                name_node = n.child_by_field_name("name")
                if name_node:
                    name = source[name_node.start_byte:name_node.end_byte]
                    analysis.symbols.append(Symbol(
                        name=name, kind="class",
                        start_line=n.start_point[0] + 1,
                        end_line=n.end_point[0] + 1,
                        signature=_get_line(lines, n.start_point[0]).strip(),
                        docstring=_get_docstring(n, source),
                        parent=parent_name,
                    ))
                    # Recurse into class body
                    for child in n.children:
                        _visit(child, name, depth + 1)
                    return
            elif ntype in ("import_statement", "import_from_statement"):
                text = source[n.start_byte:n.end_byte].strip()
                analysis.imports.append(text)

        # JavaScript/TypeScript
        elif language in ("javascript", "typescript", "tsx"):
            if ntype in ("function_declaration", "arrow_function", "method_definition"):
                name_node = n.child_by_field_name("name")
                if name_node:
                    name = source[name_node.start_byte:name_node.end_byte]
                    analysis.symbols.append(Symbol(
                        name=name, kind="function",
                        start_line=n.start_point[0] + 1,
                        end_line=n.end_point[0] + 1,
                        signature=_get_line(lines, n.start_point[0]).strip(),
                        parent=parent_name,
                    ))
            elif ntype == "class_declaration":
                name_node = n.child_by_field_name("name")
                if name_node:
                    name = source[name_node.start_byte:name_node.end_byte]
                    analysis.symbols.append(Symbol(
                        name=name, kind="class",
                        start_line=n.start_point[0] + 1,
                        end_line=n.end_point[0] + 1,
                        parent=parent_name,
                    ))
                    for child in n.children:
                        _visit(child, name, depth + 1)
                    return
            elif ntype in ("import_statement", "import_clause"):
                text = source[n.start_byte:n.end_byte].strip()
                analysis.imports.append(text)

        # Rust
        elif language == "rust":
            if ntype == "function_item":
                name_node = n.child_by_field_name("name")
                if name_node:
                    name = source[name_node.start_byte:name_node.end_byte]
                    analysis.symbols.append(Symbol(
                        name=name, kind="function",
                        start_line=n.start_point[0] + 1,
                        end_line=n.end_point[0] + 1,
                        signature=_get_line(lines, n.start_point[0]).strip(),
                        parent=parent_name,
                    ))
            elif ntype in ("struct_item", "enum_item", "impl_item"):
                name_node = n.child_by_field_name("name") or n.child_by_field_name("type")
                if name_node:
                    name = source[name_node.start_byte:name_node.end_byte]
                    analysis.symbols.append(Symbol(
                        name=name, kind="class",
                        start_line=n.start_point[0] + 1,
                        end_line=n.end_point[0] + 1,
                        parent=parent_name,
                    ))
            elif ntype == "use_declaration":
                text = source[n.start_byte:n.end_byte].strip()
                analysis.imports.append(text)

        for child in n.children:
            _visit(child, parent_name, depth + 1)

    _visit(node, depth=0)


def _get_line(lines: list[str], idx: int) -> str:
    if 0 <= idx < len(lines):
        return lines[idx]
    return ""


def _get_docstring(node, source: str) -> str:
    """Extract docstring from first string expression in body."""
    body = node.child_by_field_name("body")
    if body and body.children:
        first = body.children[0]
        if first.type == "expression_statement" and first.children:
            expr = first.children[0]
            if expr.type == "string":
                raw = source[expr.start_byte:expr.end_byte]
                return raw.strip("\"'").strip()
    return ""


def _count_errors(node) -> int:
    """Count ERROR nodes in the tree."""
    count = 1 if node.type == "ERROR" else 0
    for c in node.children:
        count += _count_errors(c)
    return count


def _extract_python_regex(content: str, analysis: FileAnalysis):
    """Regex fallback for Python when tree-sitter is unavailable."""
    import re
    lines = content.split("\n")
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("def "):
            m = re.match(r"def\s+(\w+)", stripped)
            if m:
                analysis.symbols.append(Symbol(
                    name=m.group(1), kind="function",
                    start_line=i + 1, end_line=i + 1,
                    signature=stripped,
                ))
        elif stripped.startswith("class "):
            m = re.match(r"class\s+(\w+)", stripped)
            if m:
                analysis.symbols.append(Symbol(
                    name=m.group(1), kind="class",
                    start_line=i + 1, end_line=i + 1,
                    signature=stripped,
                ))
        elif stripped.startswith("import ") or stripped.startswith("from "):
            analysis.imports.append(stripped)


# ─── Codebase Graph & Repo Map ────────────────────────────────────────────────

@dataclass(slots=True)
class RepoMap:
    """Condensed view of an entire codebase."""
    files: list[FileAnalysis]
    total_lines: int = 0
    total_symbols: int = 0
    languages: dict[str, int] = field(default_factory=dict)  # lang → file count

    def to_text(self, max_lines: int = 500) -> str:
        """Generate aider-style repo map text."""
        lines = []
        for fa in sorted(self.files, key=lambda f: f.path):
            lines.append(f"\n{fa.path} ({fa.language}, {fa.line_count} lines)")
            for sym in fa.symbols:
                indent = "  " if not sym.parent else "    "
                sig = sym.signature[:100] if sym.signature else sym.name
                lines.append(f"{indent}{sym.kind}: {sig}")
            if len(lines) >= max_lines:
                lines.append(f"\n... ({len(self.files) - len(lines)} more files)")
                break
        return "\n".join(lines)


def build_repo_map(
    root: str,
    *,
    ignore_dirs: set[str] | None = None,
    max_files: int = 500,
) -> RepoMap:
    """
    Build a RepoMap of the entire codebase under `root`.
    Skips hidden dirs, __pycache__, node_modules, .git by default.
    Uses os.walk to avoid symlink loops.
    """
    import os

    if ignore_dirs is None:
        ignore_dirs = {
            "__pycache__", ".git", "node_modules", ".venv", "venv",
            ".mypy_cache", ".pytest_cache", "dist", "build", ".next",
        }

    root_path = Path(root)
    analyses = []
    total_lines = 0
    langs: dict[str, int] = {}

    for dirpath, dirnames, filenames in os.walk(root_path, followlinks=False):
        # Prune ignored directories in-place
        dirnames[:] = [d for d in dirnames if d not in ignore_dirs and not d.startswith(".")]

        for fname in sorted(filenames):
            if len(analyses) >= max_files:
                break
            p = Path(dirpath) / fname
            lang = lang_from_path(str(p))
            if lang is None:
                continue

            try:
                content = p.read_text(errors="replace")
            except OSError:
                continue

            fa = parse_file(str(p), content)
            analyses.append(fa)
            total_lines += fa.line_count
            langs[lang] = langs.get(lang, 0) + 1

        if len(analyses) >= max_files:
            break

    return RepoMap(
        files=analyses,
        total_lines=total_lines,
        total_symbols=sum(len(fa.symbols) for fa in analyses),
        languages=langs,
    )
