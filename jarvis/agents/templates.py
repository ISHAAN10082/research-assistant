"""
Architecture Templates — pre-built project scaffolds per task type.

Each template defines: file structure, boilerplate, dependency list,
and test scaffolding. Used by the planner to bootstrap projects fast.
"""
from dataclasses import dataclass, field


@dataclass(slots=True)
class FileTemplate:
    """A single file in a project template."""
    path: str
    content: str
    is_test: bool = False


@dataclass(slots=True)
class ArchTemplate:
    """Complete project scaffold."""
    name: str
    description: str
    language: str
    files: list[FileTemplate] = field(default_factory=list)
    deps: list[str] = field(default_factory=list)
    test_cmd: str = ""
    run_cmd: str = ""


# ──────────────────────────────────────────────────────────────────────────────
# Templates
# ──────────────────────────────────────────────────────────────────────────────

TEMPLATES: dict[str, ArchTemplate] = {

    "fastapi_service": ArchTemplate(
        name="fastapi_service",
        description="FastAPI REST API with Pydantic models",
        language="python",
        deps=["fastapi", "uvicorn", "pydantic"],
        test_cmd="pytest tests/ -v",
        run_cmd="uvicorn app.main:app --reload",
        files=[
            FileTemplate("app/__init__.py", ""),
            FileTemplate("app/main.py", '''\
from fastapi import FastAPI
from app.models import HealthResponse

app = FastAPI(title="Service", version="0.1.0")

@app.get("/health", response_model=HealthResponse)
async def health():
    return HealthResponse(status="ok")
'''),
            FileTemplate("app/models.py", '''\
from pydantic import BaseModel

class HealthResponse(BaseModel):
    status: str
'''),
            FileTemplate("tests/__init__.py", ""),
            FileTemplate("tests/test_main.py", '''\
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

def test_health():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
''', is_test=True),
        ],
    ),

    "data_pipeline": ArchTemplate(
        name="data_pipeline",
        description="Data analysis pipeline with Polars + DuckDB",
        language="python",
        deps=["polars", "duckdb"],
        test_cmd="pytest tests/ -v",
        run_cmd="python -m pipeline.main",
        files=[
            FileTemplate("pipeline/__init__.py", ""),
            FileTemplate("pipeline/main.py", '''\
import polars as pl

def load_data(path: str) -> pl.DataFrame:
    """Load and validate input data."""
    return pl.read_csv(path)

def transform(df: pl.DataFrame) -> pl.DataFrame:
    """Apply transformations."""
    return df

def analyze(df: pl.DataFrame) -> dict:
    """Run analysis and return summary stats."""
    return {"rows": len(df), "columns": df.columns}

if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("Usage: python -m pipeline.main <data.csv>")
        sys.exit(1)
    df = load_data(sys.argv[1])
    df = transform(df)
    print(analyze(df))
'''),
            FileTemplate("tests/__init__.py", ""),
            FileTemplate("tests/test_pipeline.py", '''\
import polars as pl
from pipeline.main import transform, analyze

def test_transform():
    df = pl.DataFrame({"a": [1, 2, 3]})
    result = transform(df)
    assert len(result) == 3

def test_analyze():
    df = pl.DataFrame({"x": [1], "y": [2]})
    stats = analyze(df)
    assert stats["rows"] == 1
    assert "x" in stats["columns"]
''', is_test=True),
        ],
    ),

    "cli_tool": ArchTemplate(
        name="cli_tool",
        description="Command-line tool with Click + Rich",
        language="python",
        deps=["click", "rich"],
        test_cmd="pytest tests/ -v",
        run_cmd="python -m cli.main",
        files=[
            FileTemplate("cli/__init__.py", ""),
            FileTemplate("cli/main.py", '''\
import click
from rich.console import Console

console = Console()

@click.group()
def cli():
    """CLI tool."""
    pass

@cli.command()
@click.argument("name")
def greet(name: str):
    """Greet someone."""
    console.print(f"[bold green]Hello, {name}![/]")

if __name__ == "__main__":
    cli()
'''),
            FileTemplate("tests/__init__.py", ""),
            FileTemplate("tests/test_cli.py", '''\
from click.testing import CliRunner
from cli.main import cli

def test_greet():
    runner = CliRunner()
    result = runner.invoke(cli, ["greet", "World"])
    assert result.exit_code == 0
    assert "Hello" in result.output
''', is_test=True),
        ],
    ),

    "scientific_sim": ArchTemplate(
        name="scientific_sim",
        description="Scientific simulation with NumPy/SciPy",
        language="python",
        deps=["numpy", "scipy", "matplotlib"],
        test_cmd="pytest tests/ -v",
        run_cmd="python -m sim.main",
        files=[
            FileTemplate("sim/__init__.py", ""),
            FileTemplate("sim/main.py", '''\
import numpy as np
from sim.solver import solve

def main():
    """Run simulation."""
    result = solve()
    print(f"Result shape: {result.shape}")
    print(f"Max value: {result.max():.6f}")

if __name__ == "__main__":
    main()
'''),
            FileTemplate("sim/solver.py", '''\
import numpy as np
from scipy.integrate import solve_ivp

def solve(t_span=(0, 10), y0=None, dt=0.01):
    """Solve the system of ODEs."""
    if y0 is None:
        y0 = [1.0, 0.0]

    def rhs(t, y):
        return [-y[1], y[0]]  # simple harmonic oscillator

    sol = solve_ivp(rhs, t_span, y0, max_step=dt, dense_output=True)
    return sol.y
'''),
            FileTemplate("tests/__init__.py", ""),
            FileTemplate("tests/test_solver.py", '''\
import numpy as np
from sim.solver import solve

def test_solve_returns_array():
    result = solve(t_span=(0, 1))
    assert isinstance(result, np.ndarray)
    assert result.shape[0] == 2

def test_energy_conserved():
    result = solve(t_span=(0, 10), y0=[1.0, 0.0])
    energy_start = result[0, 0]**2 + result[1, 0]**2
    energy_end = result[0, -1]**2 + result[1, -1]**2
    assert abs(energy_start - energy_end) < 0.1
''', is_test=True),
        ],
    ),

    "visualization": ArchTemplate(
        name="visualization",
        description="Interactive data visualization with Plotly",
        language="python",
        deps=["plotly", "numpy"],
        test_cmd="pytest tests/ -v",
        run_cmd="python -m viz.main",
        files=[
            FileTemplate("viz/__init__.py", ""),
            FileTemplate("viz/main.py", '''\
import numpy as np
import plotly.graph_objects as go

def create_figure(title: str = "Visualization") -> go.Figure:
    """Create an interactive Plotly figure."""
    x = np.linspace(0, 2 * np.pi, 100)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=x, y=np.sin(x), name="sin(x)"))
    fig.add_trace(go.Scatter(x=x, y=np.cos(x), name="cos(x)"))
    fig.update_layout(title=title)
    return fig

if __name__ == "__main__":
    fig = create_figure()
    fig.show()
'''),
        ],
    ),
}


def get_template(name: str) -> ArchTemplate | None:
    """Get a template by name."""
    return TEMPLATES.get(name)


def match_template(task_description: str) -> ArchTemplate | None:
    """Match a task description to the best template."""
    desc = task_description.lower()
    scores = {}
    keyword_map = {
        "fastapi_service": ["api", "rest", "endpoint", "server", "backend"],
        "data_pipeline": ["data", "csv", "analysis", "eda", "pipeline", "polars"],
        "cli_tool": ["cli", "command line", "terminal"],
        "scientific_sim": ["simulation", "ode", "pde", "physics", "solver", "differential"],
        "visualization": ["plot", "chart", "graph", "visualiz"],
    }
    for tname, keywords in keyword_map.items():
        scores[tname] = sum(1 for kw in keywords if kw in desc)

    best = max(scores, key=scores.get)
    if scores[best] > 0:
        return TEMPLATES[best]
    return None
