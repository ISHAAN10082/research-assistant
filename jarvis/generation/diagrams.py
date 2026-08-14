"""
Diagram Generator — Mermaid diagrams returned as text for inline UI rendering.
"""
import asyncio
import inspect
import json
import logging
import re
from typing import Optional, Callable, Any, Dict, List

from inference.router import estimate_messages_tokens

log = logging.getLogger(__name__)

DIAGRAM_TYPES = {
    "flowchart": "flowchart TD",
    "mindmap": "mindmap",
    "sequence": "sequenceDiagram",
    "timeline": "timeline",
    "graph": "graph LR",
}

# Node-label rule appended to every prompt below: Mermaid's flowchart/graph
# grammar treats a bare "(" inside a "[...]" label as the start of a *different*
# node shape, not literal text — "SM[Smooth (Differentiable) Manifold]" is a
# real parse error, not a style nit. Confirmed directly against mermaid@10.6.1:
# `SM[Smooth (Differentiable) Manifold]` throws "Parse error ... got 'PS'".
# The fix Mermaid itself defines for this is wrapping the label in quotes.
_LABEL_SAFETY_RULE = (
    "\n\nIMPORTANT: if any node label contains parentheses, brackets, pipes, "
    'or other punctuation, wrap the whole label in double quotes, e.g. '
    'SM["Smooth (Differentiable) Manifold"] — never SM[Smooth (Differentiable) Manifold]. '
    "Unquoted punctuation inside a node label is a Mermaid parse error, not just a style issue."
)

DIAGRAM_PROMPTS = {
    "flowchart": "Create a Mermaid flowchart (flowchart TD syntax) showing the process/algorithm for: {topic}\n\nOutput ONLY the raw Mermaid code, no markdown fences, no explanation." + _LABEL_SAFETY_RULE,
    "mindmap": "Create a Mermaid mindmap showing key concepts and relationships for: {topic}\n\nUse mindmap syntax. Output ONLY raw Mermaid code." + _LABEL_SAFETY_RULE,
    "sequence": "Create a Mermaid sequence diagram showing the interactions/steps for: {topic}\n\nUse sequenceDiagram syntax. Output ONLY raw Mermaid code." + _LABEL_SAFETY_RULE,
    "graph": "Create a Mermaid graph (graph LR syntax) showing entities and relationships for: {topic}\n\nOutput ONLY raw Mermaid code." + _LABEL_SAFETY_RULE,
    "timeline": "Create a Mermaid timeline showing chronological events for: {topic}\n\nUse timeline syntax. Output ONLY raw Mermaid code.",
}


def emit(msg: str) -> None:
    """Helper to emit status messages."""
    log.info(msg)


def _quote_risky_node_labels(code: str) -> str:
    """
    Second line of defense against the same LLM mistake the prompt now warns
    about: an unquoted flowchart/graph node label containing parentheses (or
    other punctuation Mermaid's grammar reads as a different node-shape
    delimiter) — e.g. SM[Smooth (Differentiable) Manifold] is a genuine parse
    error (confirmed against mermaid@10.6.1: "Parse error ... got 'PS'"), not
    a style nit. Auto-wraps the label in quotes — Mermaid's own documented
    fix — rather than trusting prompt instructions alone to prevent it.
    """
    def _fix(m):
        return f'{m.group(1)}["{m.group(2)}"]'
    return re.sub(r'\b(\w+)\[([^"\[\]\n]*[(){}][^"\[\]\n]*)\]', _fix, code)


async def generate_diagram(
    topic: str,
    diagram_type: str,
    router: Any,
    status_callback: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """
    Generate a Mermaid diagram.

    Args:
        topic: The subject of the diagram
        diagram_type: Type of diagram (flowchart, mindmap, sequence, timeline, graph)
        router: LLM router with .stream() method
        status_callback: Optional callback for status updates

    Returns:
        Dictionary with mermaid code and metadata
    """

    async def _emit(msg: str) -> None:
        """Local emit that respects async or sync callbacks."""
        emit(msg)
        if status_callback:
            res = status_callback(msg)
            if inspect.isawaitable(res):
                await res

    # Validate inputs
    if router is None:
        return {
            "error": "Router is required for diagram generation",
            "type": "error",
        }

    if diagram_type not in DIAGRAM_TYPES:
        return {
            "error": f"Unknown diagram type: {diagram_type}. Valid types: {', '.join(DIAGRAM_TYPES.keys())}",
            "type": "error",
        }

    try:
        await _emit(f"Generating {diagram_type} diagram for: {topic}")

        # Get prompt for this diagram type
        prompt = DIAGRAM_PROMPTS.get(diagram_type, "")
        if not prompt:
            return {
                "error": f"No prompt defined for diagram type: {diagram_type}",
                "type": "error",
            }

        prompt = prompt.format(topic=topic)

        # Stream the LLM response
        mermaid_code = ""
        await _emit(f"Streaming {diagram_type} code from LLM...")

        messages = [
            {"role": "system",
             "content": "You are an expert at creating Mermaid diagrams. Create valid, clean Mermaid code."},
            {"role": "user", "content": prompt},
        ]
        async for chunk in router.stream(
            topic,
            messages,
            context_len=estimate_messages_tokens(messages),
        ):
            mermaid_code += chunk if isinstance(chunk, str) else getattr(chunk, "content", "")

        await _emit("Parsing mermaid code...")

        # Extract mermaid code (strip markdown fences if present)
        mermaid_code = mermaid_code.strip()
        if mermaid_code.startswith("```mermaid"):
            mermaid_code = mermaid_code[10:]
        elif mermaid_code.startswith("```"):
            mermaid_code = mermaid_code[3:]

        if mermaid_code.endswith("```"):
            mermaid_code = mermaid_code[:-3]

        mermaid_code = mermaid_code.strip()
        mermaid_code = _quote_risky_node_labels(mermaid_code)

        if not mermaid_code:
            return {
                "error": "No diagram code generated",
                "type": "error",
            }

        await _emit(f"{diagram_type.capitalize()} diagram generated successfully")

        return {
            "mermaid_code": mermaid_code,
            "type": diagram_type,
            "title": topic,
        }

    except Exception as e:
        await _emit(f"Diagram generation error: {e}")
        return {
            "error": str(e),
            "type": "error",
        }


async def generate_all_diagrams(
    topic: str,
    router: Any,
    status_callback: Optional[Callable[[str], None]] = None,
) -> List[Dict[str, Any]]:
    """
    Generate multiple diagram types in parallel.

    Currently generates: flowchart and mindmap

    Args:
        topic: The subject of the diagrams
        router: LLM router with .stream() method
        status_callback: Optional callback for status updates

    Returns:
        List of diagram dictionaries
    """

    def _emit(msg: str) -> None:
        """Local emit that respects callback."""
        emit(msg)
        if status_callback:
            status_callback(msg)

    if router is None:
        return [
            {
                "error": "Router is required for diagram generation",
                "type": "error",
            }
        ]

    try:
        _emit(f"Generating multiple diagrams for: {topic}")

        # Generate flowchart and mindmap in parallel
        tasks = [
            generate_diagram(topic, "flowchart", router, status_callback),
            generate_diagram(topic, "mindmap", router, status_callback),
        ]

        results = await asyncio.gather(*tasks, return_exceptions=True)

        diagrams = []
        for result in results:
            if isinstance(result, Exception):
                log.error(f"Diagram generation exception: {result}")
                diagrams.append({"error": str(result), "type": "error"})
            else:
                diagrams.append(result)

        _emit(f"Generated {len([d for d in diagrams if 'mermaid_code' in d])} diagrams")

        return diagrams

    except Exception as e:
        _emit(f"Batch diagram generation error: {e}")
        return [
            {
                "error": str(e),
                "type": "error",
            }
        ]
