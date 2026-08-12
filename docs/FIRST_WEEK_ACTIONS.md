# FIRST WEEK ACTION PLAN
## Concrete, Executable Steps (Monday-Friday)

**Goal:** Build momentum for PhD applications through clear, measurable outputs

---

## MONDAY: Setup & Testing

### Morning (2 hours)
- [ ] Read `EXECUTIVE_SUMMARY.md` completely (understand the narrative)
- [ ] Read `DESIGN_MANIFESTO.md` (internalize the philosophy)
- [ ] Review `nanoResearch.py` and `ablation_study.py` code

### Afternoon (3 hours)
- [ ] Install dependencies for nanoResearch
  ```bash
  python3 -m venv venv
  source venv/bin/activate
  pip install requests  # Only dependency needed
  ```
- [ ] Test nanoResearch.py end-to-end
  ```bash
  python3 nanoResearch.py
  # Try: "query How do transformers work?"
  # Try: "ingest arxiv"
  # Try: "show edus"
  ```
- [ ] Verify it works without errors
- [ ] Document any issues in a file `TESTING_LOG.md`

---

## TUESDAY: Baseline Ablation Run

### Morning (3 hours)
- [ ] Set up ablation_study.py test suite
- [ ] Create benchmark dataset (10-15 real research questions)
  - Save to `benchmarks/questions.json`
  - Format: `{"query": "...", "relevant_papers": [...], "domain": "..."}`
- [ ] Examples:
  ```json
  [
    {
      "query": "What's the latest in EEG signal processing?",
      "relevant_papers": ["arxiv_id_1", "arxiv_id_2"],
      "domain": "neuroscience"
    },
    ...
  ]
  ```

### Afternoon (3 hours)
- [ ] Create a `test_baseline.py` that runs 6 configurations
  1. BM25 only
  2. + Reranker
  3. + Multi-agent
  4. + Memory
  5. + Decay
  6. Full system
- [ ] Run against nanoResearch
  ```bash
  python3 test_baseline.py > ablation_results.txt
  ```
- [ ] Save results to CSV: `ablation_results.csv`

---

## WEDNESDAY: Hardware Profiling

### Morning (2 hours)
- [ ] Add timing instrumentation to nanoResearch
  ```python
  import time
  import psutil

  def profile_query(query: str):
      p = psutil.Process()

      mem_before = p.memory_info().rss / 1024 / 1024  # MB
      time_start = time.time()

      result = assistant.answer_query(query)

      time_elapsed = (time.time() - time_start) * 1000  # ms
      mem_after = p.memory_info().rss / 1024 / 1024
      mem_delta = mem_after - mem_before

      return {
          'latency_ms': time_elapsed,
          'memory_used_mb': mem_delta,
          'result': result
      }
  ```

### Afternoon (3 hours)
- [ ] Profile 20 queries with 3 different complexities
  - Simple (2-3 words): "What is attention?"
  - Medium (5-7 words): "How do transformers handle long sequences?"
  - Complex (10+ words): "What are the trade-offs between different attention mechanisms in modern language models?"
- [ ] Generate profile report: `profile_report.md`
  - Table: Query complexity vs latency vs memory
  - Histogram of latency distribution
  - Identify bottlenecks

---

## THURSDAY: Documentation & Structure

### Morning (4 hours)
- [ ] Create README.md explaining:
  ```markdown
  # Research Artifacts (2 weeks of work)

  ## Files
  1. nanoResearch.py — 400-line minimal research assistant
  2. ablation_study.py — Framework for measuring components
  3. DESIGN_MANIFESTO.md — Philosophy & principles
  4. EXECUTIVE_SUMMARY.md — Integration & vision
  5. benchmarks/questions.json — Test dataset
  6. ablation_results.csv — Measurement results
  7. profile_report.md — Hardware profiling

  ## Key Findings
  - BM25 alone achieves X% accuracy with Y ms latency
  - Adding reranker: +Z% accuracy, +W ms latency
  - Multi-agent debate reduces hallucinations by Q%
  - Memory helps long sessions (+R% accuracy)

  ## How to Run
  python3 nanoResearch.py
  python3 ablation_study.py
  ```

### Afternoon (2 hours)
- [ ] Organize GitHub repo structure:
  ```
  ro/
  ├── nanoResearch.py
  ├── ablation_study.py
  ├── DESIGN_MANIFESTO.md
  ├── EXECUTIVE_SUMMARY.md
  ├── FIRST_WEEK_ACTIONS.md
  ├── README.md (NEW)
  ├── jarvis/
  │   ├── (existing system)
  ├── benchmarks/
  │   └── questions.json
  ├── results/
  │   ├── ablation_results.csv
  │   ├── profile_report.md
  │   └── findings.md
  └── docs/
      └── (papers, analysis)
  ```

---

## FRIDAY: Synthesis & Next Week Plan

### Morning (3 hours)
- [ ] Write `FINDINGS.md` summarizing:
  1. What works: "BM25 + basic agent gives X% recall with minimal latency"
  2. What's worth the cost: "HyDE adds 5% recall for 20ms latency cost"
  3. What's overhead: "Temporal decay adds 1% accuracy for 3x complexity"
  4. Bottleneck analysis: "Retrieval is 40% of latency, LLM is 55%"

- [ ] Create comparison table:
  ```markdown
  | Component | Latency Cost | Accuracy Gain | Worth It? |
  |-----------|---|---|---|
  | BM25 | baseline | baseline | ✓ |
  | Reranker | +15ms | +8% | ✓ |
  | Multi-agent | +25ms | +6% (hall. reduction) | ✓ |
  | Memory | +5ms | +12% (long sessions) | ✓ |
  | Decay | +2ms | +1% | ✗ Consider removing |
  | CRAG | +3ms | +3% | ✓ |
  ```

### Afternoon (2 hours)
- [ ] Draft outline for arXiv paper (due next week):
  ```
  Title: "Transparent Cognitive Architectures:
          A Minimal Research Assistant with Pedagogical Design"

  1. Introduction (1 page)
     - Problem: researchers can't afford AI tools
     - Solution: transparent, minimal system
     - Contribution: design principles + measurements

  2. Related Work (1 page)
     - Karpathy's arxiv-sanity, nanoGPT, micrograd
     - HyDE, CRAG, EDU memory
     - Transparent AI systems

  3. Design Principles (1 page)
     - From DESIGN_MANIFESTO.md

  4. nanoResearch (1 page)
     - Code walkthrough of minimal version

  5. Ablation Studies (2 pages)
     - Measurement results from this week
     - Tables, graphs

  6. Case Study: EEG/BCI (0.5 page)
     - How you're using Jarvis for your research

  7. Conclusion & Future Work (0.5 page)

  Total: 8 pages
  ```

- [ ] List "Good First Issues" for GitHub (for community engagement)
  - "Add weather-based paper filtering"
  - "Implement BM25 from scratch (currently using simple TF-IDF)"
  - "Add PDF parsing to nanoResearch"
  - "Create web UI for nanoResearch"
  - "Write unit tests for EDU extraction"

### End of Week (1 hour)
- [ ] Review all outputs:
  - ✅ nanoResearch tested & working
  - ✅ Ablation results in CSV
  - ✅ Hardware profiling complete
  - ✅ README & organization done
  - ✅ Key findings documented
  - ✅ arXiv outline ready

- [ ] Commit to GitHub:
  ```bash
  git add -A
  git commit -m "Week 1: Minimal version, ablations, profiling complete

  - Implemented nanoResearch.py (400-line minimal RA)
  - Created ablation study framework
  - Ran baseline measurements
  - Hardware profiling: identified bottlenecks
  - Design manifesto: documented philosophy

  Ready for arXiv preprint (Week 2)
  "
  ```

---

## Outputs by End of Week

### Code
- ✅ `nanoResearch.py` (tested, working)
- ✅ `ablation_study.py` (framework complete)
- ✅ `test_baseline.py` (6 configurations)
- ✅ `profile.py` (hardware profiling)

### Data
- ✅ `benchmarks/questions.json` (15 test questions)
- ✅ `ablation_results.csv` (measurement data)
- ✅ `profile_report.md` (latency breakdown)

### Documentation
- ✅ `DESIGN_MANIFESTO.md` (philosophy)
- ✅ `EXECUTIVE_SUMMARY.md` (vision)
- ✅ `FINDINGS.md` (what we learned)
- ✅ `README.md` (how to use)
- ✅ GitHub organized with clear structure

### Ready for Week 2
- arXiv preprint outline
- Ablation data to put in paper
- PhD narrative ready

---

## Time Breakdown

| Task | Hours | Day(s) |
|------|-------|--------|
| Setup & testing | 5 | Mon |
| Ablation baseline | 6 | Tue |
| Hardware profiling | 5 | Wed |
| Documentation | 6 | Thu |
| Synthesis & planning | 5 | Fri |
| **Total** | **27 hours** | **1 week** |

---

## Success Metrics

### By Friday 5 PM:
- [ ] nanoResearch fully tested (no crashes)
- [ ] Ablation suite runs on all 6 configs
- [ ] Hardware profiling data collected
- [ ] Results tables created (CSV + Markdown)
- [ ] 500+ lines of supporting code
- [ ] 15+ pages of documentation
- [ ] Ready to write arXiv paper

### GitHub Stats to Track:
- [ ] Stars: ___ (baseline, should grow after week 1)
- [ ] Forks: ___
- [ ] Issues: ___
- [ ] PRs: ___

---

## Notes for Success

### Don't Get Blocked
- If ablation_study.py is too complex, simplify to 3 configurations only
- If arXiv outline seems too long, shorten to 6 pages
- If hardware profiling doesn't work, use Python `timeit` + `memory_profiler`

### Quality > Quantity
- 1 well-measured ablation is better than 6 guesses
- 1 clear README is better than 10 pages of notes
- 1 working demo is better than a perfect theory

### Keep the Narrative
Every file should answer: "Why does this prove I understand deeply?"
- nanoResearch: "I can build this in 400 lines"
- ablation_study: "I measure before claiming"
- DESIGN_MANIFESTO: "I understand the philosophy"

---

## Next Week (If You Keep Momentum)

Once this week is done:
- Week 2: Write & submit arXiv preprint
- Week 3: Submit to ACL 2026 System Demonstrations
- Week 4: Launch on HuggingFace/GitHub (expect viral potential)
- Week 5-6: PhD application emails with preprint attached

---

## Questions?

If you get stuck, check:
1. EXECUTIVE_SUMMARY.md — Is this aligned with the vision?
2. DESIGN_MANIFESTO.md — Am I following the principles?
3. This document — What am I supposed to do today?

---

**You've got this.**

*One week of focused work → 6 weeks of PhD momentum → 10 years of research career.*

Start Monday morning.
