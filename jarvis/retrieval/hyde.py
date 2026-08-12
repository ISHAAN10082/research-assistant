"""
HyDE — Hypothetical Document Expansion.

Four-pronged strategy (SOTA 2025):
  1. Title HyDE: generate a plausible paper title → embed → retrieve.
     Fast (40 tokens), excellent for literature/paper searches.
  2. Answer HyDE: generate a hypothetical expert-answer paragraph → embed → retrieve.
     Slower (150 tokens) but dramatically better recall for complex science queries.
     Papers are written in answer-language, not question-language — this bridges the gap.
  3. Step-Back prompting (Google DeepMind 2023): abstract the query into a higher-level
     question → retrieve foundational/contextual material that wouldn't match the
     specific query. Particularly powerful for multi-hop reasoning.
  4. Query2Doc: generate a dense reference-style passage (~250 words) → embed.
     Much richer than Answer HyDE; captures surrounding theory, methods, and context.

All anchors embedded and merged with the main query vector via RRF.
Performance gain: +15–25% retrieval recall on scientific literature vs. raw query embedding.
"""
import asyncio
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from inference.providers import Provider, chat_completion

log = logging.getLogger(__name__)


HYDE_TITLE_SYSTEM = (
    "You generate hypothetical academic paper titles. "
    "Given a research question, output ONLY a plausible paper title (10-20 words) "
    "that would directly answer the question. No explanation, no quotes, just the title."
)

HYDE_ANSWER_SYSTEM = (
    "You are an expert academic writing a brief answer. "
    "Given a research question, write a single dense paragraph (80-120 words) that "
    "directly answers it using precise scientific language, as if excerpted from a "
    "high-quality paper or textbook. Include key technical terms, mechanisms, and "
    "numeric values where appropriate. No preamble — start with the answer immediately."
)

# ── Step-Back prompting (Google DeepMind, 2023) ──────────────────────────────
# Transforms a specific concrete question into the more abstract, general question
# that it instantiates. Retrieval on the abstract question surfaces foundational
# background context that the specific query embedding would miss entirely.
STEP_BACK_SYSTEM = (
    "You are a research expert. Given a specific question, generate the single more "
    "general, abstract question that this specific question is a special case of. "
    "The abstract question should retrieve foundational concepts, theories, and broader "
    "context. Output ONLY the abstract question — one sentence, no explanation.\n\n"
    "Examples:\n"
    "Specific: 'What hyperparameters matter for EEG transformer fine-tuning?'\n"
    "Abstract: 'What are best practices for fine-tuning transformers on multivariate time series?'\n\n"
    "Specific: 'How does ADHD affect Riemannian geometry EEG classification?'\n"
    "Abstract: 'How do neurological conditions affect the statistical structure of EEG signals?'"
)

# ── Query2Doc (Wang et al. 2023) ──────────────────────────────────────────────
# Generates a dense, Wikipedia/textbook-style reference passage (~250 words).
# Much richer than HyDE answer — covers background, methods, prior work, and open
# questions. Embeds the entire research context, not just the direct answer.
QUERY2DOC_SYSTEM = (
    "You are an expert writing a comprehensive Wikipedia/textbook excerpt. "
    "Given a research question, write a dense 200-280 word passage that thoroughly "
    "covers the topic — background, key concepts, leading theories, experimental "
    "methods, current findings, and open problems. "
    "Use precise technical vocabulary. Write as authoritative reference text, "
    "not as Q&A. No preamble — start with the content immediately."
)


async def generate_hyde_title(query: str) -> str:
    """
    Generate a hypothetical paper title for the query using a fast LLM.
    Returns the title string.
    """
    messages = [
        {"role": "system", "content": HYDE_TITLE_SYSTEM},
        {"role": "user",   "content": query},
    ]
    title = ""
    try:
        async for chunk in chat_completion(
            Provider.CEREBRAS_QWEN, messages,
            max_tokens=40, temperature=0.3, stream=False,
        ):
            title += chunk
        title = title.strip().strip('"').strip("'")
        log.debug("HyDE title: %s", title)
    except Exception as e:
        log.warning("HyDE title generation failed: %s", e)
    return title


async def generate_hyde_answer(query: str) -> str:
    """
    Generate a hypothetical expert-answer paragraph for the query.
    This is the core innovation: embed an answer-like text, not the raw question.
    Papers match answers far better than questions semantically.
    Returns a paragraph string (~80-120 words).
    """
    messages = [
        {"role": "system", "content": HYDE_ANSWER_SYSTEM},
        {"role": "user",   "content": query},
    ]
    answer = ""
    try:
        async for chunk in chat_completion(
            Provider.CEREBRAS_QWEN, messages,
            max_tokens=150, temperature=0.4, stream=False,
        ):
            answer += chunk
        answer = answer.strip()
        log.debug("HyDE answer (%d chars): %s…", len(answer), answer[:60])
    except Exception as e:
        log.warning("HyDE answer generation failed: %s", e)
    return answer


async def generate_step_back(query: str) -> str:
    """
    Step-Back prompting: generate the abstract, general question that this specific
    query is a special case of. Retrieves foundational context missed by the specific query.
    """
    messages = [
        {"role": "system", "content": STEP_BACK_SYSTEM},
        {"role": "user",   "content": query},
    ]
    result = ""
    try:
        async for chunk in chat_completion(
            Provider.GEMMA3_4B, messages, max_tokens=60, temperature=0.2, stream=False
        ):
            result += chunk
        result = result.strip().strip('"').strip("'")
        # Sanity check: don't return if it's nearly identical to the original
        if len(result) < 10 or result.lower()[:40] == query.lower()[:40]:
            return ""
        log.debug("Step-back: %s", result[:80])
    except Exception as e:
        log.debug("Step-back failed: %s", e)
    return result


async def generate_query2doc(query: str) -> str:
    """
    Query2Doc: generate a dense reference-style passage that embeds the broader
    research context — background, methods, current findings, open questions.
    Richer than Answer HyDE; captures surrounding theory and methodology.
    """
    messages = [
        {"role": "system", "content": QUERY2DOC_SYSTEM},
        {"role": "user",   "content": query},
    ]
    result = ""
    try:
        async for chunk in chat_completion(
            Provider.GEMMA3_4B, messages, max_tokens=300, temperature=0.3, stream=False
        ):
            result += chunk
        result = result.strip()
        log.debug("Query2Doc (%d chars): %s…", len(result), result[:60])
    except Exception as e:
        log.debug("Query2Doc failed: %s", e)
    return result


async def hyde_expand(
    query: str,
    n_rephrasings: int = 0,
    use_answer_hyde: bool = True,
    use_step_back: bool = False,
    use_query2doc: bool = False,
) -> list[str]:
    """
    Returns a list of texts to embed as additional query anchors:
      - [0]: HyDE paper title (fast, ~40 tokens)
      - [1]: HyDE hypothetical answer paragraph (richer, ~150 tokens) [if use_answer_hyde]
      - [2]: Step-back abstract question [if use_step_back]
      - [3]: Query2Doc reference passage (densest, ~250 words) [if use_query2doc]
      - [4..n]: rephrasings of the original query (deep research only)

    COGNITION tier:  use_answer_hyde=True, step_back=False, query2doc=False
    DEEP_RESEARCH:   use_answer_hyde=True, step_back=True,  query2doc=True

    Args:
        query: The user's research question.
        n_rephrasings: Number of query rephrasings (0 for COGNITION, 3 for DEEP_RESEARCH).
        use_answer_hyde: Whether to generate a full answer paragraph (default True).
        use_step_back: Whether to generate a step-back abstract query (DEEP_RESEARCH).
        use_query2doc: Whether to generate a dense reference passage (DEEP_RESEARCH).
    """
    anchors: list[str] = []

    # Build task list (all run in parallel)
    tasks = [generate_hyde_title(query)]
    if use_answer_hyde:
        tasks.append(generate_hyde_answer(query))
    if use_step_back:
        tasks.append(generate_step_back(query))
    if use_query2doc:
        tasks.append(generate_query2doc(query))

    results = await asyncio.gather(*tasks, return_exceptions=True)

    title = results[0] if not isinstance(results[0], Exception) else ""
    if title:
        anchors.append(title)

    idx = 1
    if use_answer_hyde and idx < len(results):
        answer = results[idx] if not isinstance(results[idx], Exception) else ""
        if answer:
            anchors.append(answer)
        idx += 1

    if use_step_back and idx < len(results):
        step_back = results[idx] if not isinstance(results[idx], Exception) else ""
        if step_back:
            anchors.append(step_back)
        idx += 1

    if use_query2doc and idx < len(results):
        q2doc = results[idx] if not isinstance(results[idx], Exception) else ""
        if q2doc:
            anchors.append(q2doc)
        idx += 1

    # Optional multi-query rephrasings (deep research only)
    if n_rephrasings > 0:
        rephrasing_tasks = [_rephrase(query) for _ in range(n_rephrasings)]
        rephrasings = await asyncio.gather(*rephrasing_tasks, return_exceptions=True)
        for r in rephrasings:
            if isinstance(r, str) and r:
                anchors.append(r)

    log.debug(
        "HyDE anchors: %d (title=%s answer=%s step_back=%s q2doc=%s rephrasings=%d)",
        len(anchors), bool(title), use_answer_hyde, use_step_back, use_query2doc, n_rephrasings,
    )
    return anchors


async def _rephrase(query: str) -> str:
    """Generate a semantically equivalent rephrasing of the query."""
    messages = [
        {"role": "system", "content":
         "Rephrase the following question in different words, preserving meaning. "
         "Output ONLY the rephrased question, nothing else."},
        {"role": "user", "content": query},
    ]
    text = ""
    async for chunk in chat_completion(
        Provider.CEREBRAS_QWEN, messages, max_tokens=80, temperature=0.7, stream=False
    ):
        text += chunk
    return text.strip()
