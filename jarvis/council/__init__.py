"""
Council of Scientists — persona-based epistemic debate.

Runs only at DEEP_RESEARCH tier when FEATURE_COUNCIL=1.
Each persona applies a distinct reasoning primitive to the retrieved evidence.
Multiple rounds of cross-examination surface disagreements; Feynman forces
plain-English simplification. Produces a structured EvidenceGraph with
agreed/contested/unknown claim partitions.

Entry point:
    from council.engine import run_council
    graph = await run_council(query, retrieved_chunks, intent)
    synthesis_context = graph.to_synthesis_prompt()
"""
from council.engine import run_council  # noqa: F401
