"""
Graph Intelligence Engine — RepoGraph + spectral analysis + git mining + MCTS nav.

Provides:
  RepoGraph     — queryable code-structure DAG (nodes=symbols, edges=calls/imports)
                  +32.8% resolve rate (SWE-bench) when used for context selection.
  Bottlenecks   — betweenness centrality for architectural hotspots.
  Spectral      — Laplacian eigenvalues/Fiedler vector for module boundaries.
  GitTrajectory — co-change patterns + velocity from git history.
  MCTSNav       — UCB1-guided file exploration for large repos.

Dependencies: networkx (already in requirements), numpy, scipy (already).
Git mining: subprocess calls to `git log`.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import os
import re
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import networkx as nx

from .code_intelligence import (
    FileAnalysis,
    Symbol,
    build_repo_map,
    parse_file,
)

log = logging.getLogger(__name__)

# ═══════════════════════════════════════════════════════════════════
# 1. REPO GRAPH (NetworkX-based code structure DAG)
# ═══════════════════════════════════════════════════════════════════

_IMPORT_RE = re.compile(
    r"^(?:from\s+([\w.]+)\s+import\s+(.+)|import\s+([\w., ]+))",
)


@dataclass(slots=True)
class GraphNode:
    """A node in the repo graph."""
    id: str           # "path/file.py::ClassName.method" or "path/file.py"
    kind: str         # "file", "class", "function", "method", "module"
    path: str
    name: str
    line: int = 0
    centrality: float = 0.0


@dataclass
class RepoGraph:
    """Queryable code-structure graph."""
    graph: nx.DiGraph = field(default_factory=nx.DiGraph)
    _root: str = ""
    _file_index: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))

    # --- Build ---

    @classmethod
    def from_directory(cls, root: str, *, max_files: int = 500) -> "RepoGraph":
        """Build RepoGraph from a codebase directory."""
        rg = cls(_root=root)
        repo_map = build_repo_map(root, max_files=max_files)

        for fa in repo_map.files:
            rel = os.path.relpath(fa.path, root)
            file_id = rel

            # File node
            rg.graph.add_node(file_id, kind="file", path=rel, name=rel, line=0)

            # Symbol nodes + containment edges
            for sym in fa.symbols:
                sym_id = f"{rel}::{sym.parent + '.' if sym.parent else ''}{sym.name}"
                rg.graph.add_node(
                    sym_id, kind=sym.kind, path=rel,
                    name=sym.name, line=sym.start_line,
                )
                rg.graph.add_edge(file_id, sym_id, relation="contains")
                rg._file_index[rel].append(sym_id)

                # Method → class containment
                if sym.parent:
                    parent_id = f"{rel}::{sym.parent}"
                    if rg.graph.has_node(parent_id):
                        rg.graph.add_edge(parent_id, sym_id, relation="has_method")

            # Import edges (file → file)
            rg._add_import_edges(fa, rel, root, repo_map)

        log.info(
            "RepoGraph built: %d nodes, %d edges",
            rg.graph.number_of_nodes(), rg.graph.number_of_edges(),
        )
        return rg

    def _add_import_edges(
        self, fa: FileAnalysis, rel: str, root: str, repo_map
    ):
        """Parse imports and add edges to the target files if they exist in the repo."""
        for imp_text in fa.imports:
            m = _IMPORT_RE.match(imp_text)
            if not m:
                continue
            module = m.group(1) or m.group(3)
            if not module:
                continue
            # Convert dotted to path: "agents.planner" → "agents/planner.py"
            for mod in module.split(","):
                mod = mod.strip().split(" as ")[0].strip()
                candidate = mod.replace(".", "/") + ".py"
                # Check if target file exists in graph
                if self.graph.has_node(candidate):
                    self.graph.add_edge(rel, candidate, relation="imports")
                else:
                    # Try package __init__
                    pkg = mod.replace(".", "/") + "/__init__.py"
                    if self.graph.has_node(pkg):
                        self.graph.add_edge(rel, pkg, relation="imports")

    # --- Query ---

    def get_context_for_file(self, path: str, *, hops: int = 2) -> list[str]:
        """Get related files within N hops — use for SWE-bench-style context selection."""
        rel = os.path.relpath(path, self._root) if os.path.isabs(path) else path
        if rel not in self.graph:
            return []
        # BFS up to N hops on the undirected view
        visited = set()
        frontier = {rel}
        for _ in range(hops):
            next_frontier = set()
            for node in frontier:
                for neighbor in self.graph.predecessors(node):
                    if neighbor not in visited:
                        next_frontier.add(neighbor)
                for neighbor in self.graph.successors(node):
                    if neighbor not in visited:
                        next_frontier.add(neighbor)
            visited |= frontier
            frontier = next_frontier - visited
        visited |= frontier
        # Return only file-level nodes
        return sorted(
            n for n in visited
            if self.graph.nodes[n].get("kind") == "file" and n != rel
        )

    def get_symbols_in_file(self, path: str) -> list[dict]:
        """Return symbols defined in a file."""
        rel = os.path.relpath(path, self._root) if os.path.isabs(path) else path
        result = []
        for sym_id in self._file_index.get(rel, []):
            data = self.graph.nodes[sym_id]
            result.append({
                "id": sym_id, "name": data.get("name", ""),
                "kind": data.get("kind", ""), "line": data.get("line", 0),
            })
        return result

    def dependency_count(self, path: str) -> dict[str, int]:
        """How many files depend on `path` (in-degree) and how many it depends on (out-degree)."""
        rel = os.path.relpath(path, self._root) if os.path.isabs(path) else path
        if rel not in self.graph:
            return {"depended_on_by": 0, "depends_on": 0}
        in_deg = sum(
            1 for u, _, d in self.graph.in_edges(rel, data=True)
            if d.get("relation") == "imports"
        )
        out_deg = sum(
            1 for _, v, d in self.graph.out_edges(rel, data=True)
            if d.get("relation") == "imports"
        )
        return {"depended_on_by": in_deg, "depends_on": out_deg}

    def to_summary(self, top_n: int = 10) -> str:
        """Human-readable summary of the graph."""
        n_nodes = self.graph.number_of_nodes()
        n_edges = self.graph.number_of_edges()
        files = [n for n, d in self.graph.nodes(data=True) if d.get("kind") == "file"]
        lines = [
            f"RepoGraph: {n_nodes} nodes, {n_edges} edges, {len(files)} files",
        ]
        if files:
            bottlenecks = compute_bottlenecks(self, top_n=top_n)
            if bottlenecks:
                lines.append("Top bottlenecks (betweenness centrality):")
                for nid, score in bottlenecks:
                    lines.append(f"  {nid}: {score:.4f}")
        return "\n".join(lines)


# ═══════════════════════════════════════════════════════════════════
# 2. BOTTLENECK DETECTION (betweenness centrality)
# ═══════════════════════════════════════════════════════════════════

def compute_bottlenecks(
    rg: RepoGraph, *, top_n: int = 10, file_only: bool = True,
) -> list[tuple[str, float]]:
    """
    Find architectural bottlenecks via betweenness centrality.
    High centrality = many shortest paths flow through this node.
    """
    if rg.graph.number_of_nodes() == 0:
        return []
    bc = nx.betweenness_centrality(rg.graph)
    items = bc.items()
    if file_only:
        items = [(n, s) for n, s in items if rg.graph.nodes[n].get("kind") == "file"]
    ranked = sorted(items, key=lambda x: x[1], reverse=True)
    return ranked[:top_n]


# ═══════════════════════════════════════════════════════════════════
# 3. SPECTRAL ANALYSIS (Laplacian eigenvalues for module boundaries)
# ═══════════════════════════════════════════════════════════════════

def spectral_modules(
    rg: RepoGraph, *, n_clusters: int = 0
) -> dict[str, int]:
    """
    Detect natural module boundaries using spectral analysis.

    Uses the Fiedler vector (2nd smallest eigenvalue of the graph Laplacian)
    to bipartition the file-level graph. Recursive bisection produces
    n_clusters groups.

    Returns: {file_path: cluster_id}
    """
    import numpy as np

    # Extract file-only subgraph (undirected for spectral)
    file_nodes = [
        n for n, d in rg.graph.nodes(data=True) if d.get("kind") == "file"
    ]
    if len(file_nodes) < 3:
        return {f: 0 for f in file_nodes}

    sub = rg.graph.subgraph(file_nodes).to_undirected()

    # Compute Laplacian
    L = nx.laplacian_matrix(sub).toarray().astype(float)
    eigenvalues, eigenvectors = np.linalg.eigh(L)

    # Fiedler vector = eigenvector for 2nd smallest eigenvalue
    fiedler = eigenvectors[:, 1]
    nodes_list = list(sub.nodes())

    if n_clusters <= 2 or n_clusters == 0:
        # Simple bisection using Fiedler vector sign
        assignments = {}
        for i, node in enumerate(nodes_list):
            assignments[node] = 0 if fiedler[i] < 0 else 1
        return assignments

    # K-way spectral clustering using first k eigenvectors
    k = min(n_clusters, len(eigenvalues) - 1)
    features = eigenvectors[:, 1:k + 1]

    try:
        from sklearn.cluster import KMeans
        km = KMeans(n_clusters=k, n_init=5, random_state=42)
        labels = km.fit_predict(features)
    except ImportError:
        # Fallback: sign-based multi-way from first k eigenvectors
        labels = np.zeros(len(nodes_list), dtype=int)
        for j in range(k):
            labels += (eigenvectors[:, j + 1] > 0).astype(int) * (2 ** j)
        _, labels = np.unique(labels, return_inverse=True)

    return {nodes_list[i]: int(labels[i]) for i in range(len(nodes_list))}


def algebraic_connectivity(rg: RepoGraph) -> float:
    """
    The second-smallest eigenvalue of the Laplacian (algebraic connectivity).
    Low value → loosely connected modules (good!). High → monolith.
    """
    import numpy as np

    file_nodes = [
        n for n, d in rg.graph.nodes(data=True) if d.get("kind") == "file"
    ]
    if len(file_nodes) < 2:
        return 0.0
    sub = rg.graph.subgraph(file_nodes).to_undirected()
    L = nx.laplacian_matrix(sub).toarray().astype(float)
    eigenvalues = np.linalg.eigvalsh(L)
    return float(eigenvalues[1]) if len(eigenvalues) > 1 else 0.0


# ═══════════════════════════════════════════════════════════════════
# 4. GIT TRAJECTORY MINING (co-change patterns + velocity)
# ═══════════════════════════════════════════════════════════════════

_GIT_LOG_FORMAT = "--format=%H|%ae|%at|%s"
_MAX_COMMITS = 500


@dataclass(slots=True)
class GitCommit:
    sha: str
    author: str
    timestamp: int
    message: str
    files: list[str]


def _run_git(args: list[str], cwd: str) -> str:
    """Run a git command safely (read-only)."""
    cmd = ["git", "--no-pager"] + args
    try:
        result = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=True,
            timeout=30,
        )
        return result.stdout
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError) as e:
        log.debug("git command failed: %s", e)
        return ""


def mine_git_history(
    root: str, *, max_commits: int = _MAX_COMMITS
) -> list[GitCommit]:
    """Parse recent git history."""
    raw = _run_git(
        ["log", _GIT_LOG_FORMAT, f"-{max_commits}", "--name-only"],
        cwd=root,
    )
    if not raw:
        return []

    commits: list[GitCommit] = []
    current: dict | None = None

    for line in raw.strip().split("\n"):
        if "|" in line and line.count("|") >= 3:
            # Commit header
            parts = line.split("|", 3)
            if len(parts) == 4:
                if current:
                    commits.append(GitCommit(**current))
                current = {
                    "sha": parts[0], "author": parts[1],
                    "timestamp": int(parts[2]) if parts[2].isdigit() else 0,
                    "message": parts[3], "files": [],
                }
        elif line.strip() and current is not None:
            current["files"].append(line.strip())

    if current:
        commits.append(GitCommit(**current))

    return commits


def co_change_graph(
    root: str, *, min_cochanges: int = 3, max_commits: int = _MAX_COMMITS
) -> nx.Graph:
    """
    Build a co-change graph: files that change together frequently.
    Edge weight = number of commits where both files changed.

    Use for:
    - Coupling detection (high weight = tightly coupled)
    - Missing tests (test file never co-changes with source → stale test)
    - Refactoring targets (unexpected coupling)
    """
    commits = mine_git_history(root, max_commits=max_commits)
    pair_counts: Counter = Counter()

    for commit in commits:
        files = sorted(set(commit.files))
        # Only count pairs within a reasonable commit size
        if len(files) > 30:
            continue  # Skip bulk commits (format changes, renames)
        for i in range(len(files)):
            for j in range(i + 1, len(files)):
                pair_counts[(files[i], files[j])] += 1

    G = nx.Graph()
    for (f1, f2), count in pair_counts.items():
        if count >= min_cochanges:
            G.add_edge(f1, f2, weight=count)

    return G


def hotspots(
    root: str, *, top_n: int = 10, max_commits: int = _MAX_COMMITS
) -> list[tuple[str, int]]:
    """
    Files that change most frequently — likely complexity hotspots.
    High churn + high centrality → refactoring target.
    """
    commits = mine_git_history(root, max_commits=max_commits)
    file_counts: Counter = Counter()
    for commit in commits:
        for f in commit.files:
            file_counts[f] += 1
    return file_counts.most_common(top_n)


def author_ownership(
    root: str, *, max_commits: int = _MAX_COMMITS
) -> dict[str, dict[str, int]]:
    """
    Map file → {author: commit_count}. Useful for finding who owns what.
    """
    commits = mine_git_history(root, max_commits=max_commits)
    ownership: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for commit in commits:
        for f in commit.files:
            ownership[f][commit.author] += 1
    return dict(ownership)


# ═══════════════════════════════════════════════════════════════════
# 5. MCTS-LITE NAVIGATION (UCB1-guided file exploration)
# ═══════════════════════════════════════════════════════════════════

@dataclass
class MCTSNode:
    """A node in the MCTS exploration tree."""
    path: str           # file or directory path
    visits: int = 0
    value: float = 0.0  # cumulative relevance score
    children: list["MCTSNode"] = field(default_factory=list)
    parent: Optional["MCTSNode"] = None
    expanded: bool = False

    def ucb1(self, total_visits: int, *, c: float = 1.41) -> float:
        """Upper Confidence Bound for selection."""
        if self.visits == 0:
            return float("inf")
        exploitation = self.value / self.visits
        exploration = c * math.sqrt(math.log(total_visits) / self.visits)
        return exploitation + exploration


class MCTSNavigator:
    """
    LingmaAgent-style MCTS for exploring large repos.

    Instead of reading every file, use UCB1 to guide exploration
    toward the most relevant parts of the codebase for a given query.
    """

    def __init__(self, root: str, *, max_iterations: int = 50):
        self._root = root
        self._max_iter = max_iterations
        self._root_node = MCTSNode(path=root)
        self._total_visits = 0

    def explore(
        self, score_fn: "callable[[str], float]",
    ) -> list[tuple[str, float]]:
        """
        Run MCTS exploration.

        Args:
            score_fn: Given a file path, return a relevance score [0, 1].
                      This can be embedding similarity, keyword match, etc.

        Returns:
            Ranked list of (file_path, avg_score) — most relevant files first.
        """
        for _ in range(self._max_iter):
            # 1. Select
            node = self._select(self._root_node)
            # 2. Expand
            if not node.expanded:
                self._expand(node)
            # 3. Simulate (score a child)
            child = self._best_child(node) if node.children else node
            score = self._simulate(child, score_fn)
            # 4. Backpropagate
            self._backprop(child, score)

        # Collect results from leaf nodes
        results: list[tuple[str, float]] = []
        self._collect_leaves(self._root_node, results)
        results.sort(key=lambda x: x[1], reverse=True)
        return results

    def _select(self, node: MCTSNode) -> MCTSNode:
        """Select the most promising node via UCB1."""
        while node.expanded and node.children:
            node = max(node.children, key=lambda c: c.ucb1(self._total_visits))
        return node

    def _expand(self, node: MCTSNode):
        """Expand a directory node into its children."""
        node.expanded = True
        p = Path(node.path)
        if not p.is_dir():
            return  # Leaf node (file)

        try:
            entries = sorted(p.iterdir())
        except PermissionError:
            return

        for entry in entries:
            name = entry.name
            # Skip hidden & ignored
            if name.startswith(".") or name in {
                "__pycache__", "node_modules", ".git", ".venv", "venv",
                "dist", "build",
            }:
                continue
            child = MCTSNode(path=str(entry), parent=node)
            node.children.append(child)

    def _simulate(self, node: MCTSNode, score_fn) -> float:
        """Score a node — for files, call score_fn; for dirs, score a random file."""
        p = Path(node.path)
        if p.is_file():
            try:
                return score_fn(str(p))
            except Exception:
                return 0.0
        # For directories, sample first file
        for child in node.children:
            if Path(child.path).is_file():
                try:
                    return score_fn(child.path)
                except Exception:
                    return 0.0
        return 0.0

    def _backprop(self, node: MCTSNode, score: float):
        """Propagate score up the tree."""
        self._total_visits += 1
        current: MCTSNode | None = node
        while current is not None:
            current.visits += 1
            current.value += score
            current = current.parent

    def _best_child(self, node: MCTSNode) -> MCTSNode:
        """Pick the child with highest UCB1."""
        if not node.children:
            return node
        return max(node.children, key=lambda c: c.ucb1(self._total_visits))

    def _collect_leaves(
        self, node: MCTSNode, results: list[tuple[str, float]]
    ):
        """Collect scored file leaves."""
        if not node.children:
            if node.visits > 0 and Path(node.path).is_file():
                results.append((node.path, node.value / node.visits))
            return
        for child in node.children:
            self._collect_leaves(child, results)


# ═══════════════════════════════════════════════════════════════════
# 6. TEST GENERATION (SWE-Tester style: issue → test)
# ═══════════════════════════════════════════════════════════════════

def generate_test_skeleton(
    file_path: str,
    *,
    root: str = ".",
) -> str:
    """
    Generate a pytest test skeleton for a given source file.
    Extracts all public functions/classes and creates test stubs.
    """
    fa = parse_file(file_path)
    rel = os.path.relpath(file_path, root)
    module = rel.replace("/", ".").replace(".py", "")

    lines = [
        f'"""Auto-generated test skeleton for {rel}."""',
        f"import pytest",
        f"from {module} import (",
    ]

    public_symbols = [
        s for s in fa.symbols
        if not s.name.startswith("_") and s.kind in ("function", "class")
    ]

    if not public_symbols:
        return f"# No public symbols found in {rel}\n"

    for sym in public_symbols:
        lines.append(f"    {sym.name},")
    lines.append(")\n\n")

    for sym in public_symbols:
        if sym.kind == "function":
            lines.append(f"def test_{sym.name}():")
            if sym.signature:
                lines.append(f'    """Test {sym.name}: {sym.signature[:80]}"""')
            lines.append(f"    # TODO: implement test")
            lines.append(f"    result = {sym.name}()")
            lines.append(f"    assert result is not None\n\n")
        elif sym.kind == "class":
            lines.append(f"class Test{sym.name}:")
            lines.append(f'    """Tests for {sym.name}."""\n')
            # Find methods of this class
            methods = [
                s for s in fa.symbols
                if s.parent == sym.name and not s.name.startswith("_")
            ]
            if methods:
                for method in methods:
                    lines.append(f"    def test_{method.name}(self):")
                    lines.append(f"        obj = {sym.name}()")
                    lines.append(f"        # TODO: implement test")
                    lines.append(f"        assert hasattr(obj, '{method.name}')\n")
            else:
                lines.append(f"    def test_instantiation(self):")
                lines.append(f"        obj = {sym.name}()")
                lines.append(f"        assert obj is not None\n\n")

    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════════════
# 7. DARS-LITE (Dynamic Action Re-Sampling)
# ═══════════════════════════════════════════════════════════════════

@dataclass(slots=True)
class Trajectory:
    """A candidate solution trajectory."""
    actions: list[str]
    score: float = 0.0
    completed: bool = False


async def dars_resample(
    generate_fn: "callable[[], Trajectory]",
    score_fn: "callable[[Trajectory], float]",
    *,
    n_samples: int = 3,
    n_rounds: int = 2,
    top_k: int = 1,
) -> list[Trajectory]:
    """
    DARS-lite: generate multiple trajectories, score, keep best, optionally resample.

    This implements the core idea from DARS (Dynamic Action Re-Sampling):
    - Generate N candidate trajectories in parallel
    - Score each one (e.g., does it pass tests? does it look correct?)
    - Keep top-K
    - Optionally refine with another round

    Args:
        generate_fn: Async callable that produces a Trajectory.
        score_fn: Callable that scores a trajectory [0, 1].
        n_samples: Number of parallel trajectories per round.
        n_rounds: Number of refinement rounds.
        top_k: How many to keep per round.

    Returns:
        Top-K scored trajectories after all rounds.
    """
    best: list[Trajectory] = []

    for round_idx in range(n_rounds):
        # Generate candidates (parallel)
        tasks = [asyncio.create_task(_safe_generate(generate_fn)) for _ in range(n_samples)]
        candidates = await asyncio.gather(*tasks)
        candidates = [c for c in candidates if c is not None]

        # Score each
        for traj in candidates:
            try:
                traj.score = score_fn(traj)
            except Exception:
                traj.score = 0.0

        # Merge with previous best and keep top-K
        pool = best + candidates
        pool.sort(key=lambda t: t.score, reverse=True)
        best = pool[:top_k]

        log.debug("DARS round %d: best score=%.3f", round_idx, best[0].score if best else 0)

    return best


async def _safe_generate(fn) -> Trajectory | None:
    try:
        return await fn() if asyncio.iscoroutinefunction(fn) else fn()
    except Exception as e:
        log.debug("DARS generate failed: %s", e)
        return None


# ═══════════════════════════════════════════════════════════════════
# 8. CONVENIENCE: one-shot analysis
# ═══════════════════════════════════════════════════════════════════

def analyze_codebase(root: str) -> dict:
    """
    One-shot codebase analysis: build graph, detect bottlenecks,
    find module boundaries, mine git history.

    Returns a dict suitable for stuffing into an LLM prompt.
    """
    rg = RepoGraph.from_directory(root)

    result = {
        "nodes": rg.graph.number_of_nodes(),
        "edges": rg.graph.number_of_edges(),
        "files": [
            n for n, d in rg.graph.nodes(data=True) if d.get("kind") == "file"
        ],
    }

    # Bottlenecks
    bottlenecks = compute_bottlenecks(rg, top_n=10)
    result["bottlenecks"] = [{"file": n, "centrality": round(s, 4)} for n, s in bottlenecks]

    # Spectral modules
    try:
        modules = spectral_modules(rg)
        result["modules"] = modules
        result["algebraic_connectivity"] = round(algebraic_connectivity(rg), 4)
    except Exception:
        result["modules"] = {}
        result["algebraic_connectivity"] = 0.0

    # Git hotspots
    spots = hotspots(root, top_n=10)
    result["git_hotspots"] = [{"file": f, "changes": c} for f, c in spots]

    # Co-change coupling
    cg = co_change_graph(root)
    strongest = sorted(
        cg.edges(data=True), key=lambda e: e[2].get("weight", 0), reverse=True
    )[:10]
    result["co_change_coupling"] = [
        {"file1": u, "file2": v, "co_changes": d["weight"]}
        for u, v, d in strongest
    ]

    return result
