"""
Language Selection Engine — choose the optimal language + framework per task.

Heuristic-based (zero LLM calls). Maps task intent → best language + deps.
"""
import re
from dataclasses import dataclass, field

@dataclass(slots=True)
class LanguageRecommendation:
    """Recommended language + framework for a task."""
    language: str
    framework: str = ""
    deps: list[str] = field(default_factory=list)
    reason: str = ""
    confidence: float = 0.8


# Task patterns → language recommendations
_RULES: list[tuple[list[str], LanguageRecommendation]] = [
    # Data analysis
    (["csv", "dataframe", "eda", "exploratory", "pandas", "polars", "data analysis"],
     LanguageRecommendation("python", "polars", ["polars", "duckdb"], "Polars: 7x less memory than pandas, lazy eval")),

    # Machine learning
    (["neural network", "deep learning", "train model", "pytorch", "tensorflow", "mlx"],
     LanguageRecommendation("python", "pytorch", ["torch", "numpy"], "PyTorch: dominant DL framework")),

    # Scientific computing
    (["differential equation", "ode", "pde", "simulation", "physics engine", "numerical"],
     LanguageRecommendation("python", "jax", ["jax", "diffrax", "equinox"], "JAX: auto-diff + GPU + vmap")),

    # Symbolic math
    (["symbolic", "algebra", "calculus", "integral", "derivative", "proof", "theorem"],
     LanguageRecommendation("python", "sympy", ["sympy"], "SymPy: symbolic math + LaTeX output")),

    # Web API
    (["api", "rest", "endpoint", "server", "backend", "fastapi", "flask"],
     LanguageRecommendation("python", "fastapi", ["fastapi", "uvicorn", "pydantic"], "FastAPI: async, typed, fast")),

    # Web frontend
    (["frontend", "react", "webpage", "ui", "dashboard", "interactive"],
     LanguageRecommendation("typescript", "react", [], "React + TypeScript: type-safe UI")),

    # CLI tool
    (["cli", "command line", "terminal", "argparse", "click"],
     LanguageRecommendation("python", "click", ["click", "rich"], "Click + Rich: beautiful CLIs")),

    # Systems programming
    (["performance", "low-level", "system", "memory-safe", "concurrent"],
     LanguageRecommendation("rust", "tokio", [], "Rust: memory-safe, zero-cost abstractions")),

    # GPU computing
    (["gpu", "cuda", "parallel", "taichi", "compute shader"],
     LanguageRecommendation("python", "taichi", ["taichi"], "Taichi: Python-native GPU compute")),

    # Visualization
    (["plot", "chart", "graph", "visualiz", "matplotlib", "plotly"],
     LanguageRecommendation("python", "plotly", ["plotly"], "Plotly: interactive, web-exportable")),

    # Document generation
    (["pdf", "report", "document", "typst", "latex"],
     LanguageRecommendation("typst", "", [], "Typst: modern LaTeX replacement, 100x faster compile")),

    # Diagram generation
    (["diagram", "flowchart", "architecture diagram", "mermaid"],
     LanguageRecommendation("mermaid", "", [], "Mermaid: text-based diagrams, zero install")),

    # Animation / math viz
    (["animation", "manim", "math video", "3blue1brown"],
     LanguageRecommendation("python", "manim", ["manim"], "Manim: mathematical animations")),

    # Database
    (["database", "sql", "query", "sqlite", "postgres"],
     LanguageRecommendation("sql", "duckdb", ["duckdb"], "DuckDB: embedded analytical SQL")),

    # Notebook / interactive
    (["notebook", "interactive", "marimo", "jupyter"],
     LanguageRecommendation("python", "marimo", ["marimo"], "Marimo: reactive notebooks, git-friendly")),

    # Scraping
    (["scrape", "crawl", "web scrape", "extract data from website"],
     LanguageRecommendation("python", "playwright", ["playwright", "beautifulsoup4"], "Playwright: headless browser")),

    # Julia for high-perf sci
    (["julia", "high performance", "scientific computing", "differentialequations.jl"],
     LanguageRecommendation("julia", "DifferentialEquations.jl", [], "Julia: C-speed with Python ease")),
]


def recommend_language(task_description: str) -> LanguageRecommendation:
    """
    Recommend the best language + framework for a task description.
    Pure heuristic — zero LLM calls.
    """
    if not task_description or not isinstance(task_description, str):
        return LanguageRecommendation(
            "python", "", [], "Python: universal default", confidence=0.5
        )
    task_lower = task_description.lower()

    best_match: LanguageRecommendation | None = None
    best_score = 0

    for keywords, rec in _RULES:
        score = sum(1 for kw in keywords if kw in task_lower)
        if score > best_score:
            best_score = score
            best_match = rec

    if best_match and best_score > 0:
        return best_match

    # Default: Python is the safest bet
    return LanguageRecommendation(
        "python", "", [], "Python: universal default", confidence=0.5
    )


def recommend_for_files(files: list[str]) -> str:
    """Given existing project files, detect the dominant language."""
    ext_count: dict[str, int] = {}
    for f in files:
        ext = f.rsplit(".", 1)[-1] if "." in f else ""
        ext_count[ext] = ext_count.get(ext, 0) + 1

    lang_map = {
        "py": "python", "js": "javascript", "ts": "typescript",
        "rs": "rust", "go": "go", "java": "java",
        "jl": "julia", "rb": "ruby", "swift": "swift",
        "c": "c", "cpp": "cpp",
    }

    if not ext_count:
        return "python"

    top_ext = max(ext_count, key=ext_count.get)
    return lang_map.get(top_ext, "python")
