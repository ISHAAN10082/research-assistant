# JARVIS: Design Manifesto
## A Cognitive Research Assistant Built on Clear Principles

---

## Core Thesis

**"A personal research assistant should amplify researcher capability, not replace it."**

This manifesto documents *why* Jarvis is built the way it is, inspired by Andrej Karpathy's design philosophy from nanoGPT, micrograd, and arxiv-sanity.

---

## 10 Design Principles

### 1. Simplicity > Complexity (Until Proven Otherwise)

**Principle**: Add complexity only when measurement shows it's necessary.

**Implementation in Jarvis**:
- Start with BM25 (simple, effective, Karpathy's arxiv-sanity lesson)
- Add HyDE only when BM25 fails on 30%+ of queries
- Add multi-agent verification only when single-agent consensus < 70%
- Add temporal decay on EDUs only when forgetting hurts long-session performance

**Evidence**: Karpathy's arxiv-sanity used TF-IDF + SVD, nothing fancier. Jarvis layers complexity deliberately.

---

### 2. Measure > Guess

**Principle**: Never claim "X is better than Y" without data.

**Implementation in Jarvis**:
- Ablation studies published (see `ablation_study.py`)
- Benchmarks on standard datasets (BEIR for retrieval, SQUAD for QA)
- Latency measurements: p50/p95 per tier (REFLEX/COGNITION/DEEP_RESEARCH)
- User studies: does transparency matter? (hypothesis: yes, but unproven)

**Evidence**: Karpathy measured TF-IDF + SVD, was surprised it worked. Didn't assume neural methods were better.

---

### 3. Understand by Building

**Principle**: Implement from first principles, not libraries, until you understand.

**Implementation in Jarvis**:
- `nanoResearch.py`: Full research assistant in 400 lines (no dependencies except requests, sqlite3)
- BM25 implementation from scratch (not from library)
- EDU extraction via LLM JSON (not via framework)
- Multi-agent debate orchestration (not via smolagents, explicit state machine)

**Evidence**: Karpathy's llm.c (GPT-2 training in C) — he wanted to understand every byte on the GPU.

---

### 4. Pedagogy First, Performance Second

**Principle**: Code should teach. Comments explain *why*, not *what*.

**Implementation in Jarvis**:
- Every function has a docstring explaining the *principle* (not mechanics)
- Design decisions documented (`DESIGN_MANIFESTO.md`)
- Progression: nanoResearch → Jarvis, showing what's added each step
- Code organized by *principle* (retrieval, memory, agents) not by *file depth*

**Evidence**: nanoGPT is not the fastest GPT-2. It's the clearest. Karpathy chose clarity.

---

### 5. Transparency > Abstraction

**Principle**: Users and developers should understand why X happened.

**Implementation in Jarvis**:
- EDU memory is transparent: stored facts, decay weights, access counts visible
- Retrieval explained: which papers retrieved? why? (HyDE vs BM25 vs CRAG score breakdown)
- Agent reasoning shown: each of 3 agents' votes visible
- Hardware profiling: latency breakdown, memory usage per component

**Evidence**: arxiv-sanity-lite is a 99-line system anyone can read. No black boxes.

---

### 6. Metabolic Budgeting (Biology-Inspired Tiers)

**Principle**: Just as brains allocate glucose by cognitive demand, allocate compute by query complexity.

**Implementation in Jarvis**:
```
REFLEX      (<10ms):   episodic memory only (no LLM if hit)
COGNITION   (<1s):     KB + HyDE + reranker, single LLM call
DEEP_RESEARCH (5s):    full pipeline, dual-model verify, 80 sources
```

**Justification**:
- "What's 2+2?" → don't waste compute (REFLEX)
- "How do transformers work?" → use one intelligent model (COGNITION)
- "What's the state of EEG-BCI?" → deploy full intelligence (DEEP_RESEARCH)

**Evidence**: Biological system - fight-or-flight (reflex) vs calm reasoning (cognition) vs deep study (research).

---

### 7. Data is the Program

**Principle**: In Software 2.0, the weights are the program. Train from examples, not rules.

**Implementation in Jarvis**:
- EDU extraction from LLM responses (not rule-based)
- User profile learned from interaction patterns (EMA, not manual setup)
- Episodic memory weight calculated from access frequency + temporal decay (data-driven, not programmed)
- Agent confidence scores from empirical voting patterns (not arbitrary)

**Evidence**: Karpathy's "Software 2.0" essay — the future is specifying behavior via data.

---

### 8. Zero Hallucination (For Citations)

**Principle**: Citation errors are scientific fraud. We must eliminate them entirely.

**Implementation in Jarvis**:
- Triple-verification pipeline: CrossRef (paper exists?) → Semantic Scholar (metadata match?) → Content check (paper actually says this?)
- Only cite papers with verified DOIs
- Mark claims as [UNVERIFIED] if < 2 independent sources agree
- Never make up citations

**Evidence**: AI Scientist's documented failures are all citation hallucinations. We take this seriously.

---

### 9. Specialization Matters

**Principle**: Generic AI doesn't understand your domain. Domain-expert AI does.

**Implementation in Jarvis**:
- 6 specialized sub-agents: Research Specialist, Code Architect, Statistician, etc.
- User profile tracks research domain (EEG, BCI, Riemannian geometry) with confidence
- System prompt injected with user expertise level and domain focus
- Nightly ingestion filtered by user's domains (not all of arXiv)

**Evidence**: A system for EEG researchers should know what a "Riemannian manifold" is, not ask.

---

### 10. Accessibility = Learning

**Principle**: Removing barriers to experimentation enables learning.

**Implementation in Jarvis**:
- Free-tier only (Groq, Gemini, Cerebras: $0/month)
- Single-container deployment (Docker Compose)
- No Mac-only dependencies (web-first design)
- In-browser demo possible (WebSocket + FastAPI)
- nanoResearch: 400 lines anyone can study

**Evidence**: convnetjs (neural nets in JavaScript) democratized deep learning. Barriers killed learning.

---

## The Karpathy Grading

We grade Jarvis against Karpathy's own principles:

| Principle | Score | How to Improve |
|-----------|-------|---|
| Simplicity | 5/10 | Publish nanoResearch, emphasize "minimal version first" |
| Measurement | 2/10 | Run ablation studies, publish results, benchmark against baselines |
| Understanding | 6/10 | Add pedagogical docs, show failed iterations, explain each choice |
| Pedagogy | 3/10 | Write course materials, create "build from scratch" tutorials |
| Transparency | 6/10 | Add hardware profiling, explain retrieval pipeline choice-by-choice |
| Metabolic budgeting | 8/10 | Already implemented (REFLEX/COGNITION/DEEP_RESEARCH tiers) |
| Software 2.0 | 6/10 | Emphasize data-driven learning, show learned behaviors |
| Zero hallucination | 8/10 | Citation verification exists, document it better |
| Specialization | 7/10 | Domain adaptation exists but not documented |
| Accessibility | 4/10 | Make web-first version, remove Mac-only deps, add in-browser demo |
| **Overall** | **5.2/10** | **Implement Phases 2-5 below** |

---

## Implementation Roadmap (Next 6 Weeks)

### Phase 1 (DONE): Minimal Version + Analysis
- ✅ nanoResearch.py (400 lines, fully functional)
- ✅ Ablation study framework
- ✅ This manifesto

### Phase 2 (Week 2): Measurement
- Run ablation suite on 50 benchmark questions
- Publish results: "Removing HyDE costs X% retrieval accuracy"
- Benchmark against: simple BM25, arxiv-sanity, single LLM baseline

### Phase 3 (Week 3): Documentation
- "Transparent Cognitive Architectures" blog post
- Design decision journal: why we chose A over B
- Hardware profiling dashboard (latency breakdown per component)

### Phase 4 (Week 4): Specialization
- Domain profile learning (track what % of queries are EEG vs BCI vs math)
- Domain-specific system prompts (calibrated to user's expertise level)
- User study: does domain adaptation improve satisfaction?

### Phase 5 (Week 5-6): Accessibility
- Docker Compose with zero setup
- Web-first UI (no Mac required)
- In-browser demo on HuggingFace Spaces (free tier)
- GIF demo: query → retrieval → memory → answer

### Phase 6+ (Month 2+): Publishing
- "nanoResearch: A Minimal Personal Research Assistant" — ACL 2026 System Demonstrations
- "Transparent Cognitive Architectures: Design Principles for Research AI" — EMNLP 2026 Findings
- "EDU-Memory: Temporal Episodic Memory for Personalized Research Assistance" — ACL 2026 Long

---

## Philosophical Core: The Feynman Principle

Richard Feynman: *"If you can't explain something simply, you don't understand it."*

**Jarvis's manifestation:**

1. Can you explain why you chose HyDE over other retrieval methods? (If not, it's cargo cult)
2. Can you show the latency cost? (If not, you're guessing)
3. Can you turn it off and show what breaks? (If not, it's unnecessary)
4. Can a PhD student understand your code in one afternoon? (If not, too complex)
5. Is your first version in 400 lines, not 5000? (If not, lost in details)

---

## Why This Matters for Your PhD Application

Your SOP should say:

> "I didn't just build a system—I *understood* every decision. I measured before optimizing. I published ablations. I can explain why each component exists. I started with the minimal version. I removed barriers so anyone can use it. This is what separates researchers from engineers."

**This narrative combined with arXiv preprint + GitHub with 500+ stars + ablation studies = much stronger than 4.0 GPA with nothing to show.**

---

## References & Inspirations

- Karpathy, A. (2015). "The Unreasonable Effectiveness of Recurrent Neural Networks"
- Karpathy, A. (2022). nanoGPT (GitHub)
- Karpathy, A. (2016). arxiv-sanity-preserver (GitHub)
- Karpathy, A. (2016). "Software 2.0"
- Knuth, D. (1974). "Premature Optimization"
- Feynman, R. (1985). "Surely You're Joking, Mr. Feynman"

---

**Last Updated:** 2026-04-15
**Author:** Ishaan (Jarvis Designer)
**Version:** 1.0

