#!/usr/bin/env python3
"""
JARVIS Demo — Run this to test every SOTA module on the jarvis codebase itself.

No API keys needed. Everything runs locally.

Usage:
    cd /Users/ishaanmajumdar/Desktop/ro/jarvis
    python3 demo.py

What it tests:
  1. RepoGraph — builds code-structure graph of this codebase
  2. Bottleneck detection — betweenness centrality on the graph
  3. Spectral modules — finds natural module boundaries via Laplacian eigenvalues
  4. Git mining — co-change patterns + hotspots from git history
  5. MCTS navigation — UCB1-guided file exploration
  6. Code localization (MoatlessTools) — finds relevant files for a task
  7. EventStream (OpenHands) — demonstrates event logging + replay
  8. Decision logging (OpenClaw) — logs decisions + computes success rate
  9. Test skeleton generation — generates pytest stubs
  10. Full codebase analysis — one-shot analysis combining everything
"""
import asyncio
import json
import os
import sys
import time

# Ensure we can import from this directory
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

JARVIS_ROOT = os.path.dirname(os.path.abspath(__file__))
SEPARATOR = "=" * 70


def section(title: str):
    print(f"\n{SEPARATOR}")
    print(f"  {title}")
    print(SEPARATOR)


def test_repo_graph():
    """Test 1: Build RepoGraph from the jarvis codebase."""
    section("1. REPO GRAPH (SWE-bench: +32.8% resolve rate)")
    from agents.graph_intelligence import RepoGraph

    t0 = time.time()
    rg = RepoGraph.from_directory(JARVIS_ROOT, max_files=200)
    elapsed = time.time() - t0

    print(f"  Built in {elapsed:.2f}s")
    print(f"  Nodes: {rg.graph.number_of_nodes()}")
    print(f"  Edges: {rg.graph.number_of_edges()}")
    print(f"  Files: {len([n for n, d in rg.graph.nodes(data=True) if d.get('kind') == 'file'])}")

    # Test context retrieval — what files are related to loop.py?
    context = rg.get_context_for_file("agents/loop.py", hops=1)
    print(f"\n  Files related to agents/loop.py (1 hop):")
    for c in context[:10]:
        print(f"    → {c}")

    # Test dependency count
    deps = rg.dependency_count("agents/loop.py")
    print(f"\n  agents/loop.py dependencies: {deps}")

    return rg


def test_bottlenecks(rg):
    """Test 2: Find architectural bottlenecks."""
    section("2. BOTTLENECK DETECTION (betweenness centrality)")
    from agents.graph_intelligence import compute_bottlenecks

    t0 = time.time()
    bottlenecks = compute_bottlenecks(rg, top_n=10)
    elapsed = time.time() - t0

    print(f"  Computed in {elapsed:.3f}s")
    print(f"  Top 10 bottleneck files:")
    for path, score in bottlenecks:
        bar = "█" * int(score * 200)
        print(f"    {score:.4f}  {path}  {bar}")


def test_spectral(rg):
    """Test 3: Spectral module detection."""
    section("3. SPECTRAL MODULES (Laplacian eigenvalue analysis)")
    from agents.graph_intelligence import spectral_modules, algebraic_connectivity

    t0 = time.time()
    modules = spectral_modules(rg, n_clusters=4)
    ac = algebraic_connectivity(rg)
    elapsed = time.time() - t0

    print(f"  Computed in {elapsed:.3f}s")
    print(f"  Algebraic connectivity: {ac:.4f}", end="")
    if ac < 0.5:
        print("  (loosely coupled — good modularity!)")
    elif ac < 2.0:
        print("  (moderately coupled)")
    else:
        print("  (tightly coupled — monolith risk)")

    # Group files by cluster
    clusters: dict[int, list[str]] = {}
    for path, cluster in modules.items():
        clusters.setdefault(cluster, []).append(path)

    print(f"  Detected {len(clusters)} natural module clusters:")
    for cid, files in sorted(clusters.items()):
        print(f"    Cluster {cid} ({len(files)} files): {', '.join(sorted(files)[:5])}", end="")
        if len(files) > 5:
            print(f" + {len(files) - 5} more")
        else:
            print()


def test_git_mining():
    """Test 4: Git trajectory mining."""
    section("4. GIT TRAJECTORY MINING (co-change patterns)")
    from agents.graph_intelligence import hotspots, co_change_graph

    t0 = time.time()
    spots = hotspots(JARVIS_ROOT, top_n=10)
    cg = co_change_graph(JARVIS_ROOT, min_cochanges=2)
    elapsed = time.time() - t0

    print(f"  Mined in {elapsed:.2f}s")

    if spots:
        print(f"\n  Top 10 change hotspots:")
        for path, count in spots:
            bar = "█" * min(count, 40)
            print(f"    {count:3d} changes  {path}  {bar}")
    else:
        print("  No git history found (not a git repo or no commits)")

    if cg.edges():
        print(f"\n  Co-change graph: {cg.number_of_nodes()} files, {cg.number_of_edges()} coupling edges")
        strongest = sorted(cg.edges(data=True), key=lambda e: e[2].get("weight", 0), reverse=True)[:5]
        print(f"  Strongest coupling pairs:")
        for u, v, d in strongest:
            print(f"    {d['weight']:2d}× together:  {u}  ↔  {v}")
    else:
        print("  No co-change coupling detected (need more git history)")


def test_mcts():
    """Test 5: MCTS navigation."""
    section("5. MCTS NAVIGATION (UCB1-guided exploration)")
    from agents.graph_intelligence import MCTSNavigator

    # Score function: how relevant is this file to "agent loop"?
    def score_fn(path: str) -> float:
        try:
            content = open(path, errors="replace").read().lower()
        except OSError:
            return 0.0
        keywords = ["agent", "loop", "tool", "execute", "llm"]
        score = sum(1 for kw in keywords if kw in content) / len(keywords)
        return score

    t0 = time.time()
    nav = MCTSNavigator(JARVIS_ROOT, max_iterations=30)
    results = nav.explore(score_fn)
    elapsed = time.time() - t0

    print(f"  Explored in {elapsed:.2f}s with 30 MCTS iterations")
    print(f"  Top 10 most relevant files for 'agent loop':")
    for path, score in results[:10]:
        rel = os.path.relpath(path, JARVIS_ROOT)
        bar = "█" * int(score * 20)
        print(f"    {score:.2f}  {rel}  {bar}")


def test_localization():
    """Test 6: MoatlessTools-style code localization."""
    section("6. CODE LOCALIZATION (MoatlessTools-inspired)")
    from agents.sota_patterns import localize_files

    task = "Fix the heartbeat module to implement DSPy MIPROv2 weekly prompt optimization"
    print(f"  Task: '{task}'")

    t0 = time.time()
    ranked = localize_files(task, JARVIS_ROOT, top_n=15)
    elapsed = time.time() - t0

    print(f"  Localized in {elapsed:.3f}s")
    print(f"  Top files to edit:")
    for fs in ranked[:10]:
        reasons = ", ".join(fs.reasons[:3])
        print(f"    {fs.score:5.1f}  {fs.path}  ({reasons})")


def test_event_stream():
    """Test 7: OpenHands-style EventStream."""
    section("7. EVENT STREAM (OpenHands-inspired)")
    from agents.sota_patterns import EventStream, EventType

    stream = EventStream("demo_session")

    # Simulate an agent lifecycle
    t1 = stream.emit(EventType.TASK_START, {"task": "Build a REST API"})
    t2 = stream.emit(EventType.LLM_CALL, {"provider": "groq_kimi", "tokens": 500}, source="loop")
    t3 = stream.emit(EventType.LLM_RESPONSE, {"has_tools": True}, parent_id=t2.id, duration_ms=230)
    t4 = stream.emit(EventType.TOOL_CALL, {"tool": "read", "path": "server.py"}, source="loop")
    t5 = stream.emit(EventType.TOOL_RESULT, {"success": True, "lines": 42}, parent_id=t4.id, duration_ms=5)
    t6 = stream.emit(EventType.FILE_EDIT, {"path": "server.py", "lines_changed": 12}, source="loop")
    t7 = stream.emit(EventType.TOOL_CALL, {"tool": "test", "path": "."}, source="loop")
    t8 = stream.emit(EventType.TOOL_RESULT, {"success": True, "tests_passed": 5}, parent_id=t7.id, duration_ms=1200)
    t9 = stream.emit(EventType.TASK_COMPLETE, {"iterations": 3, "success": True})

    summary = stream.summary()
    print(f"  Simulated {summary['total_events']} events")
    print(f"  By type: {json.dumps(summary['by_type'], indent=4)}")
    print(f"  Total duration: {summary['total_duration_ms']:.1f}ms")

    # Test filtering
    tool_events = stream.filter(event_type=EventType.TOOL_CALL)
    print(f"  Tool calls: {len(tool_events)}")

    # Test request-response pairing
    responses = stream.filter(event_type=EventType.TOOL_RESULT)
    for r in responses:
        parent = next((e for e in stream._events if e.id == r.parent_id), None)
        if parent:
            print(f"  {parent.data.get('tool', '?')} → {r.data.get('success', '?')} ({r.duration_ms:.0f}ms)")


def test_decision_logging():
    """Test 8: OpenClaw-style decision logging."""
    section("8. DECISION LOGGING (OpenClaw-inspired)")
    from agents.sota_patterns import DecisionLogger

    logger = DecisionLogger("demo")

    # Simulate agent decisions
    d1 = logger.log_decision("Build REST API", "call_tool:read", "Need to understand existing code", provider="groq_kimi")
    logger.log_outcome(d1, "Read 42 lines from server.py", True, duration_ms=5, tools_used=["read"])

    d2 = logger.log_decision("Build REST API", "call_tool:edit", "Add auth middleware", provider="groq_kimi")
    logger.log_outcome(d2, "Added JWT validation to routes", True, duration_ms=15, tools_used=["edit"])

    d3 = logger.log_decision("Build REST API", "call_tool:test", "Verify changes", provider="groq_kimi")
    logger.log_outcome(d3, "3 tests passed, 1 failed", False, duration_ms=1200, tools_used=["test"], error="AssertionError in test_auth")

    d4 = logger.log_decision("Build REST API", "call_tool:edit", "Fix failing test", provider="groq_kimi")
    logger.log_outcome(d4, "Fixed token validation logic", True, duration_ms=8, tools_used=["edit"])

    print(f"  Logged {len(logger.decisions)} decisions")
    print(f"  Success rate: {logger.success_rate():.0%}")
    print(f"  Decisions:")
    for d in logger.decisions:
        status = "✓" if d.success else "✗"
        print(f"    {status} {d.action} → {d.outcome[:60]} ({d.duration_ms:.0f}ms)")


def test_test_generation():
    """Test 9: SWE-Tester-style test skeleton generation."""
    section("9. TEST SKELETON GENERATION (SWE-Tester-style)")
    from agents.graph_intelligence import generate_test_skeleton

    target = os.path.join(JARVIS_ROOT, "agents", "heartbeat.py")
    t0 = time.time()
    skeleton = generate_test_skeleton(target, root=JARVIS_ROOT)
    elapsed = time.time() - t0

    print(f"  Generated in {elapsed:.3f}s for agents/heartbeat.py")
    lines = skeleton.strip().split("\n")
    print(f"  Output ({len(lines)} lines):")
    for line in lines[:20]:
        print(f"    {line}")
    if len(lines) > 20:
        print(f"    ... ({len(lines) - 20} more lines)")


def test_full_analysis():
    """Test 10: One-shot codebase analysis."""
    section("10. FULL CODEBASE ANALYSIS (one-shot)")
    from agents.graph_intelligence import analyze_codebase

    t0 = time.time()
    analysis = analyze_codebase(JARVIS_ROOT)
    elapsed = time.time() - t0

    print(f"  Analyzed in {elapsed:.2f}s")
    print(f"  Graph: {analysis['nodes']} nodes, {analysis['edges']} edges, {len(analysis['files'])} files")
    print(f"  Algebraic connectivity: {analysis.get('algebraic_connectivity', 'N/A')}")

    if analysis['bottlenecks']:
        print(f"\n  Bottlenecks:")
        for b in analysis['bottlenecks'][:5]:
            print(f"    {b['centrality']:.4f}  {b['file']}")

    if analysis['git_hotspots']:
        print(f"\n  Git hotspots:")
        for h in analysis['git_hotspots'][:5]:
            print(f"    {h['changes']:3d} changes  {h['file']}")

    if analysis['co_change_coupling']:
        print(f"\n  Strongest coupling:")
        for c in analysis['co_change_coupling'][:5]:
            print(f"    {c['co_changes']:2d}× {c['file1']} ↔ {c['file2']}")


def main():
    print("\n" + "█" * 70)
    print("  JARVIS SOTA DEMO — Testing all modules on the jarvis codebase")
    print("  No API keys needed. Everything runs locally.")
    print("█" * 70)

    passed = 0
    failed = 0
    total_start = time.time()

    tests = [
        ("RepoGraph", test_repo_graph),
        ("Bottlenecks", lambda: test_bottlenecks(rg)),
        ("Spectral", lambda: test_spectral(rg)),
        ("Git Mining", test_git_mining),
        ("MCTS Nav", test_mcts),
        ("Localization", test_localization),
        ("EventStream", test_event_stream),
        ("Decision Log", test_decision_logging),
        ("Test Gen", test_test_generation),
        ("Full Analysis", test_full_analysis),
    ]

    rg = None  # Will be set by test 1

    for name, test_fn in tests:
        try:
            result = test_fn()
            if name == "RepoGraph":
                rg = result
            passed += 1
            print(f"\n  ✓ {name} PASSED")
        except Exception as e:
            failed += 1
            print(f"\n  ✗ {name} FAILED: {e}")
            import traceback
            traceback.print_exc()

    total_elapsed = time.time() - total_start

    print(f"\n{'█' * 70}")
    print(f"  RESULTS: {passed} passed, {failed} failed, {total_elapsed:.2f}s total")
    print(f"{'█' * 70}\n")

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
