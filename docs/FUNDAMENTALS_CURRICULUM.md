# Jarvis Fundamentals — From Absolute Scratch

Companion to `docs/INTERVIEW_DEFENSE_GUIDE.md`. That doc has the *what* (exact numbers, exact
files). This doc has the *why* — the underlying theory, so that every number in the other
document is something you could re-derive, not just recite. Read a section, then go find the
matching line in the code, then explain it out loud to an empty room before moving on. That's
the only way this actually gets ingrained rather than memorized.

Structure: each section states the general problem, the theory/algorithm that solves it, the
math where it matters, then the exact spot it shows up in Jarvis with the number from the
defense guide. If you only remember one sentence per section, that's the "General principle"
line — memorize those first, numbers second.

---

## PART A — Audio & Speech, from the waveform up

### A1. What VAD is actually doing

A microphone produces a continuous stream of amplitude samples. At 16kHz, that's 16,000
numbers per second, forever, whether anyone is speaking or not. Nothing downstream (STT, the
LLM) should run on silence — it's wasted compute and, worse, silence fed to an ASR model
produces garbage or hallucinated text. **Voice Activity Detection is a binary (or
probabilistic) classifier: given a short window of audio, is there speech in it?**

**General principle**: turn a continuous, unbounded audio stream into discrete speech
segments by classifying small fixed-size windows, then stitching adjacent "speech" windows
into an utterance.

Silero VAD is a small neural network (not classical energy-thresholding — energy-based VAD
fails on background noise, breathing, keyboard clicks) trained to output `P(speech)` per
frame. Because it's a neural net with a fixed input shape, it was trained on windows of an
exact sample count — feed it a different-sized window and the internal conv/recurrent layers
don't line up, so results degrade or the call fails outright. **This is not a stylistic choice
in Jarvis's code, it's an architectural constraint of the model** — which is why the
comment in `perception/vad.py` explicitly warns 64ms/96ms frames misbehave. 512 samples at
16kHz = 32ms is the trained frame size.

The two thresholds that turn frame-level probabilities into utterance boundaries:
- **Confidence threshold (0.5)**: below this, a frame is "silence." This is a bias/variance
  knob — lower it and you catch soft speech but also catch more background noise as false
  positives; raise it and you miss quiet speech but reject noise better. 0.5 is the
  no-prior-information default (equal cost for both error types).
- **Silence duration (1.5s)**: how long silence has to persist before you conclude the person
  is *done*, not just pausing mid-sentence. This is a UX latency/accuracy trade-off — shorter
  cuts off people who pause to think; longer makes the assistant feel slow to respond. There's
  no "correct" value, it's a tuned guess at natural pause length in conversational speech.
- **Max utterance (30s)**: a safety valve — without it, someone talking continuously (or a
  VAD false-negative failing to detect silence) would buffer audio forever and never trigger
  a transcription.

**Why buffer ≥3 chunks before emitting**: a single frame crossing the threshold could be a
click or cough, not speech. Requiring several consecutive speech-classified frames before
treating it as a real utterance is a simple debounce filter — the same pattern used in button
debouncing in embedded systems.

### A2. What STT (ASR) is actually doing, and why cascade three of them

Automatic Speech Recognition maps an audio waveform to text. Modern systems (Whisper) are
**encoder-decoder transformers**: an audio encoder turns the waveform (via a mel-spectrogram
front end) into a sequence of hidden vectors; a text decoder autoregressively generates
tokens, attending over those vectors — architecturally identical to a translation model,
except the "source language" is audio. Whisper specifically was trained on ~680k hours of
weakly-supervised multilingual audio-text pairs scraped from the internet, which is why it
generalizes well to accents/noise without fine-tuning.

**Word Error Rate (WER)** is the standard metric: `(substitutions + insertions + deletions) /
total reference words`. A 3% WER means roughly 3 errors per 100 words — this is the number you
should be able to state cold for each STT provider, and explain that it's computed via edit
distance (Levenshtein) between reference and hypothesis transcripts.

**Why cascade three providers instead of picking one**: this is a classic **availability vs.
cost vs. latency** trade-off, not a quality-only decision.
- Groq Whisper (cloud, fastest, <500ms) — first choice because speed matters most for a
  voice assistant's perceived responsiveness.
- Deepgram Nova-3 (cloud, similar accuracy) — a *different vendor*, so if Groq's specific
  API has an outage or rate-limits you, this is a genuinely independent failure domain, not
  just a second call to the same infrastructure.
- whisper.cpp locally (offline, CPU, slightly worse WER) — the fallback that works with zero
  network dependency at all, the true floor of availability.

The **general principle**: when you have several providers of comparable quality but
independent failure modes, a fallback cascade gives you the union of their uptimes rather than
being capped by any single one's. This is the same idea behind DNS having multiple
nameservers, or a distributed system using replica quorums.

### A3. What TTS (speech synthesis) is actually doing

Text-to-speech historically was: text normalization (expand "Dr." → "Doctor", numbers →
words) → phonemization (text → phoneme sequence) → acoustic model (phonemes → mel-spectrogram)
→ vocoder (spectrogram → waveform). Modern lightweight models like Kokoro collapse much of this
into an end-to-end neural pipeline (StyleTTS2-family architecture: a text encoder, a duration
predictor, and a vocoder, trained jointly) while still producing a spectrogram-then-vocoder
internally.

**Why 24kHz output**: sample rate determines the highest frequency you can represent (Nyquist:
max frequency = sample_rate / 2). Human speech's important frequency content tops out around
8-10kHz; 24kHz (Nyquist ~12kHz) is generous headroom for natural-sounding speech without the
file-size/compute cost of full 44.1kHz "CD quality" audio, which is overkill for voice.

**Why sentence-boundary chunking for playback**: TTS models generate a fixed-size chunk of
audio, then you either wait for the *entire* response to synthesize before playing anything
(bad latency — feels laggy) or you stream synthesis-and-playback per sentence (much lower
time-to-first-audio, at the cost of slightly choppier prosody across sentence boundaries).
Jarvis takes the streaming trade-off — same reasoning as streaming LLM tokens instead of
waiting for the full completion.

---

## PART B — Representation Learning: what an embedding actually is

### B1. Vectors as meaning

An embedding model maps text (or an image, etc.) to a fixed-length vector such that
**semantic similarity in meaning corresponds to geometric proximity in vector space**. This is
learned, not designed — the model is trained so that texts humans consider similar end up
with small angular distance between their vectors.

**Cosine similarity** is the standard measure: `cos(θ) = (A·B) / (|A||B|)` — the dot product
of two vectors divided by the product of their magnitudes. It measures the *angle* between
vectors, ignoring their length, which is why embeddings are typically normalized to unit
length before comparison — once normalized, cosine similarity and dot product become the same
computation, which is why Jarvis's dense re-scoring step (Section C) uses a plain dot product
after normalizing rather than doing a separate cosine calculation.

**How the model learns this geometry**: contrastive training. You show the model a query and
its true matching document (a "positive" pair) plus a batch of unrelated documents
("negatives"), and train it (via something like the InfoNCE loss) to push the positive pair's
vectors closer together and every negative pair's vectors farther apart. Do this over millions
of pairs and the resulting vector space organizes itself by meaning.

### B2. Matryoshka Representation Learning (MRL) — why "truncate to 256-d" is even a sensible sentence

Normally, if you train a 768-dimensional embedding model, the first 256 dimensions aren't
special — they're just an arbitrary slice of a jointly-optimized vector, and truncating them
would destroy the representation. **Matryoshka Representation Learning changes the training
objective** so that the loss is computed not just on the full vector, but on *nested prefixes*
of it (e.g. the loss is also evaluated using only the first 64, 128, 256 dims). The result: any
prefix of the vector is *itself* a valid, independently useful embedding of decreasing
precision — like Russian nesting dolls (hence the name).

**Why this is useful**: you get an accuracy/speed dial for free. A 256-d truncation is ~3x
smaller/faster to compare than the full 768-d vector, at a modest, gracefully-degrading
accuracy cost — useful for a fast first-pass filter over millions of candidates before
re-scoring with the full vector on a smaller shortlist. **The honest caveat you already know**:
Jarvis has the truncation utility implemented but the main retrieval path still runs full
768-d HNSW search directly — the "two-phase coarse-then-precise" pipeline this feature is
*for* isn't wired up yet. Knowing *why* MRL would be useful is exactly what makes that gap
easy to explain instead of embarrassing: "the model supports it, the orchestration code
hasn't caught up."

### B3. Late chunking — solving the "chunk lost its context" problem

If you split a long document into 512-token chunks and embed each chunk *independently*, a
chunk that says "the study replicated **this** result across three cohorts" has no idea what
"this" refers to — the antecedent was in a previous chunk, so its embedding is semantically
crippled, referring to nothing.

**Late chunking's idea**: run the *entire* document through the embedding model first, so
every token gets a contextualized representation that has already attended to the whole
document (transformers' self-attention naturally does this — token representations are a
function of the whole input, not just themselves). *Then* split into chunks and mean-pool the
already-contextualized token vectors within each chunk's span. The chunk boundary now happens
*after* context was baked in, not before. This is why it needs the document's total token
count to stay under a model's max context (Jarvis caps it around 8192 tokens for this reason).

### B4. Embeddings aren't the whole story — the query/document semantic gap (motivates Part C's HyDE)

A subtle but important fact: a **question** and its **answer** are not always close together
in embedding space, even though semantically "related." *"What causes seasonal allergies?"*
and *"Pollen from ragweed and grass triggers histamine release in sensitized individuals"* use
almost no overlapping vocabulary and different sentence *shape* (interrogative vs.
declarative) — dense retrieval, which was trained mostly on symmetric similarity, can
under-retrieve here. This single fact is the entire motivation for HyDE (Part D).

---

## PART C — Search at scale: from brute force to ANN to hybrid

### C1. Why you can't just compare a query to every document

Brute-force k-nearest-neighbor search means computing similarity between your query vector
and *every* stored vector — O(n) per query. Fine for thousands of documents, unworkable for
millions (Jarvis's knowledge base + web sources are easily in that range once a nightly
pipeline has run for months).

### C2. HNSW — how ChromaDB actually finds neighbors fast

**Hierarchical Navigable Small World** graphs are the standard approximate-nearest-neighbor
(ANN) algorithm behind ChromaDB, FAISS, and most modern vector DBs. Two ideas combined:

1. **Navigable small world**: build a graph where each vector is a node connected to its
   approximate nearest neighbors. Searching means starting at some entry point and greedily
   walking to whichever neighbor is closer to the query, repeating until no neighbor improves
   — like using "six degrees of separation" to find a person by always hopping to whoever in
   your current contact's network is closest to the target.
2. **Hierarchical**: stack multiple layers of this graph, sparser at the top (a "highway"
   layer for long jumps) and denser at the bottom (fine-grained local search) — structurally
   similar to a skip list. Search starts at the sparse top layer, quickly narrows to the right
   neighborhood, then descends to denser layers for precision.

Result: **O(log n)**-ish search instead of O(n), at the cost of being *approximate* — you might
occasionally miss the true nearest neighbor in exchange for massive speed. This is the
fundamental **recall vs. speed** trade-off in every ANN system; Jarvis's decision to fetch
`max(200, n_results*4)` candidates before reranking (Section C5) is a way of buying back some
of that lost recall — cast a wider net cheaply, then spend more compute narrowing it precisely.

### C3. BM25 — why keyword search still matters next to embeddings

Dense embeddings are excellent at *semantic* similarity but bad at *exact* matching — a rare
proper noun, a function name, an error code, an acronym. Embeddings blur these into "roughly
similar" territory; you actually want an exact or near-exact lexical hit.

**BM25** is the modern refinement of TF-IDF, and its formula is worth actually knowing:

```
score(D, Q) = Σ_t∈Q  IDF(t) · ( f(t,D)·(k1+1) ) / ( f(t,D) + k1·(1 - b + b·|D|/avgdl) )
```

Break it down:
- `f(t,D)` — how many times term `t` appears in document `D` (raw term frequency).
- `IDF(t)` — inverse document frequency: rare terms across the whole corpus score higher,
  common terms (like "the") score near zero. This is what makes BM25 *discriminative* — a
  document matching a rare word is a much stronger signal than matching a common one.
- `k1` (typically ~1.2–2.0) — controls **term frequency saturation**. Without it, a document
  that repeats a keyword 50 times would score 50x higher than one mentioning it once, which is
  absurd (that's spam/keyword-stuffing behavior, not relevance). `k1` makes additional
  repetitions worth diminishing returns — an S-curve, not a straight line.
- `b` (typically ~0.75) — controls **document length normalization**. Without it, long
  documents would score higher purely by having more chances to contain a query term, not
  because they're more relevant. `b` penalizes documents longer than the corpus average
  (`avgdl`), scaled by how much longer they are.

**Why hybrid (dense + sparse) beats either alone**: dense catches "this is about the same
*topic*" even with zero vocabulary overlap; sparse catches "this contains the *exact* term you
searched for" even if the surrounding context looks nothing alike semantically. They fail in
complementary ways, which is precisely the condition under which combining two signals helps
rather than just adding noise.

### C4. Reciprocal Rank Fusion — combining two incomparable scoring systems

Here's the actual problem RRF solves: BM25 scores and cosine-similarity scores live on
**totally different, incomparable scales** — a BM25 score of 8.3 and a cosine similarity of
0.71 cannot be averaged meaningfully; one is unbounded, one is bounded [-1,1], and their
distributions don't correspond. You cannot just add them.

**RRF's insight: throw away the scores, keep only the *ranks***. Rank is universal — "1st
place," "2nd place" — regardless of what scoring system produced it. The formula:

```
RRF(d) = Σ_s  w_s / (k + rank_s(d))
```

For each retriever `s` that returned document `d`, take `1/(k + rank)` and sum across
retrievers (weighted by `w_s` if you want some retrievers to count more). A document ranked
#1 by both dense and sparse search gets `1/(60+1) + 1/(60+1)`; a document only found by one
retriever, ranked #1, only gets one term.

**Why `k=60` specifically**: this constant, from the original RRF paper (Cormack et al.),
controls how much rank #1 dominates over rank #2 vs rank #50. A *smaller* k makes the top rank
disproportionately powerful (1/(1+1) vs 1/(1+2) is a huge relative gap); a *larger* k flattens
the curve so the difference between rank 1 and rank 5 barely matters. k=60 was empirically
found to work well across many retrieval benchmarks and has since become a near-universal
default — Jarvis using 60 unmodified is the correct move (don't invent a rationale for tuning
it yourself; the honest answer is "used the literature's well-validated default, no reason to
deviate without a benchmark suggesting otherwise").

**Why Jarvis's adaptive weights exist on top of vanilla RRF**: vanilla RRF treats every
retriever equally (or with one static weight). But for a code question, `kb_dense` results
matter more than a news API; for a science question, Semantic Scholar matters more than a
generic web search. Adaptive weighting is just adding a per-intent multiplier `w_s` before
summing — the RRF formula is completely unchanged, only the weights feeding into it move.

### C5. Cross-encoder reranking — the two-stage retrieve-then-rerank paradigm

**Bi-encoders** (what dense retrieval uses) embed the query and each document *completely
independently* — that's *why* they're fast: you can pre-compute every document's embedding
once, store it, and only embed the query at search time, then do a cheap vector comparison.
The cost: the model never sees the query and document *together*, so it can't reason about
fine-grained interactions between specific words in each.

**Cross-encoders** feed the query and a candidate document *together* into a single
transformer forward pass, with full attention between every query token and every document
token. This lets the model reason about actual interactions ("does this specific claim in the
document answer this specific question") — much more accurate, but you cannot precompute
anything, since the pair is only known at query time. Running this over millions of documents
is computationally infeasible.

**The resolution**: two stages. Stage 1 (bi-encoder + BM25 + RRF) cheaply narrows millions of
documents to a shortlist (Jarvis: top-15 for COGNITION, top-50 for DEEP_RESEARCH). Stage 2
(cross-encoder, `bge-reranker-v2-m3`) expensively but accurately re-scores just that
shortlist. This retrieve-then-rerank pattern is close to universal in production RAG systems
for exactly this cost reason — you're spending your cross-encoder budget only where it counts.

---

## PART D — Closing the query/answer gap: HyDE, step-back, query2doc

All three techniques below share one root cause (Section B4: queries and answers don't always
sit close together in embedding space) and one shared trick: **use an LLM to transform the
query into something that looks more like the target document, then embed *that* instead of,
or in addition to, the raw query.**

- **HyDE (Hypothetical Document Embeddings)**: ask an LLM "write a hypothetical answer/title
  as if you already knew the answer," embed that hypothetical text, and search with it. Even
  though the LLM might get factual details wrong, its *hypothetical answer* is stylistically
  and structurally much closer to a real answer document than the bare question was — so the
  embedding lands in the right neighborhood of vector space even if its specific facts are
  wrong. You're not trusting the hypothetical document's content, only using it to aim the
  search.
- **Step-back prompting**: instead of generating a hypothetical *answer*, generate a more
  *abstract, general* version of the question first (e.g. "what year did X happen" → "what is
  the general historical context of X"), then retrieve using that. The insight: highly
  specific questions sometimes need general background/foundational context that a
  literal-match search for the specific question would miss entirely.
- **Query2Doc**: expand the short query into a longer, denser pseudo-document with relevant
  detail and vocabulary — this helps *sparse* (BM25) retrieval too, since a short query has few
  terms to match against, but an expanded pseudo-document has many more term-overlap
  opportunities with the true target document.

**Why COGNITION only uses answer-HyDE while DEEP_RESEARCH uses all four (plus rephrasings)**:
this is a direct cost/latency vs. recall trade-off — each of these techniques costs an extra
LLM call before you've even started retrieving. COGNITION's whole budget is under a second;
it can afford exactly one cheap expansion call. DEEP_RESEARCH has a multi-second budget and
recall matters more than speed, so it pays for all four independent "aiming" strategies and
merges everything.

---

## PART E — Corrective RAG (CRAG) and agentic re-retrieval

**The problem CRAG solves**: naive RAG assumes retrieval always finds something relevant and
just feeds whatever it found into the generator. But if the knowledge base genuinely has
nothing relevant, blindly feeding in the "best available but still bad" chunks makes the LLM
*more* likely to hallucinate a confident-sounding but ungrounded answer, not less — the
retrieved noise anchors the model toward specific-but-wrong content instead of it falling back
on calibrated uncertainty.

**CRAG's fix: grade the retrieval before trusting it, and take a different action depending on
the grade.** Jarvis's grading signal is mean cosine similarity between the query embedding and
its top-5 retrieved chunks — a cheap, already-computed-for-free number, not a separate model
call. Three regimes, each mapped to a different corrective action:
- Good match (above 0.25): trust local retrieval as-is.
- Weak match (0.15–0.25): don't discard local results, but boost external/web sources'
  fusion weight, since local retrieval alone probably isn't sufficient.
- Very weak match (below 0.15): flip the fusion weighting so *external* sources dominate and
  local KB results are heavily discounted — the system has essentially concluded "my own notes
  don't know about this," which is a genuinely different situation from "my notes have a
  decent but imperfect answer."

**Agentic re-retrieval takes this one step further**: if the match is very weak *and* you got
very few chunks back at all (below 4), the problem might not be source quality — it might be
that the *original query itself* is too complex or compound for a single retrieval pass to
answer (e.g., "compare X and Y across three dimensions" needs three separate lookups, not
one). The fix: have an LLM decompose the query into 2-3 simpler sub-questions, retrieve each
independently, then RRF-merge all the results together. This is a small instance of a general
pattern in agent design: **when a single retrieval/action step fails, don't just retry it
identically — reformulate the problem** (the same principle behind CodeAct-style agents
re-planning after a failed tool call, Section G).

---

## PART F — Knowledge graphs and graph-based retrieval (LightRAG)

**Why a knowledge graph on top of chunk retrieval at all**: chunk-based retrieval (even
hybrid, even reranked) is fundamentally about finding *individually relevant passages*. It
struggles with **multi-hop questions** — "what's the connection between the researcher who
proposed X and the lab that later disproved it" requires traversing a *relationship*, not just
matching a passage's content to the query's wording. A knowledge graph explicitly represents
entities as nodes and relationships as edges, so multi-hop questions become graph traversal
problems instead of similarity-search problems.

**Entity/relation extraction**: pull out named entities from text (people, concepts, systems)
and the edges between them (co-occurrence in the same passage is the cheapest possible
signal — two entities mentioned near each other are assumed related, weighted by how often
they co-occur). More sophisticated systems use an LLM to extract *typed* relations ("X
proposed Y," "A disproved B"); Jarvis's LightRAG reimplementation uses the cheap
co-occurrence-weighted-edge version by default, with an optional LLM-assisted extraction path.

**Local vs. global search modes** (this dual-level idea is the actual core contribution of the
LightRAG paper, and is worth being able to explain precisely):
- **Local**: start from specific entities matched in the query (keyword overlap), then expand
  outward a bounded number of hops (2-hop breadth-first search) to gather directly-connected
  context — good for specific, entity-centered questions ("tell me about Silero VAD").
  the exact analog of "local search" in a graph.
- **Global**: instead of anchoring to specific entities, detect *communities* in the graph
  (clusters of densely-interconnected nodes, via community-detection algorithms like greedy
  modularity maximization) and summarize at the community/theme level — good for broad,
  thematic questions ("what are the major research directions in this knowledge base") where
  no single entity is the right anchor.
- **Hybrid**: blend both (Jarvis: 60% local / 40% global via RRF-style merge) because most
  real queries are somewhere between "about one specific thing" and "about a broad theme," and
  you don't know in advance which end a given query is closer to.

---

## PART G — Memory, forgetting, and personalization as engineering problems

### G1. Why episodic / semantic / procedural memory is a real taxonomy, not just naming

This split comes from cognitive science (and has been explicitly adopted in recent LLM-agent
memory papers, e.g. the CoALA framework): **episodic** memory is specific remembered events
("you told me on Tuesday you prefer concise answers"), **semantic** memory is general
decontextualized knowledge ("the ingested paper's abstract says X"), **procedural** memory is
*how to behave* (skills, preferences, habits) rather than *what happened* or *what's true*.
The reason this split matters practically, not just philosophically: each has different
**decay characteristics** and different **retrieval patterns** — you don't want a specific
one-off fact ("I have a meeting at 3pm") competing on equal footing with a stable long-term
preference ("I always want code in Python"), because they should be forgotten and reinforced
at completely different rates. Building one undifferentiated memory store would force one
decay policy onto fundamentally different kinds of information.

### G2. Forgetting curves and why decay should be exponential

The **Ebbinghaus forgetting curve** (1885, still empirically well-supported) shows human
memory retention drops off roughly exponentially with time since last exposure/review, not
linearly. An exponential decay function `recency = e^(-λ·age_days)` is the standard way to
model this computationally: it has the useful property that it never goes fully to zero (an
old memory is diminished, not deleted, which matches how "I sort of remember that" feels,
rather than a hard cliff), and the decay *rate* is a single tunable constant `λ`. Jarvis's
`λ=0.01/day` means recency roughly halves every ~69 days (`ln(2)/λ`) — a specific,
derivable number worth being able to produce live if asked "how fast does this actually
decay."

**Why blend recency with access frequency (α=0.7 recency / 0.3 access-count) instead of pure
time-decay**: pure time-decay would forget something you reference constantly, purely because
it happens to be old — which is wrong; frequently-accessed information should resist decay
regardless of age (this mirrors LRU-style cache eviction logic, and also mirrors how human
memory consolidation actually works — repeated retrieval strengthens a memory trace, a
phenomenon called the "testing effect" / retrieval practice).

### G3. SM-2 — the actual mechanics of spaced repetition, and why it's the right tool here

SM-2 is the algorithm behind Anki and the original SuperMemo software — it exists to answer
one specific question: **given that a person just reviewed a fact and how well they recalled
it (a 0-5 quality score), when should they see it again to maximize long-term retention with
minimum review effort?**

Key mechanics, worth deriving rather than memorizing as opaque numbers:
- **Easiness Factor (EF)**, starting at 2.5, floor 1.3: represents how "easy" a given concept
  is for this person — a per-item difficulty multiplier for its own review interval, learned
  per concept per person.
- **Interval growth**: first successful review → 1 day, second → 6 days, every review after
  that → `previous_interval × EF`. This produces the characteristic spaced-repetition pattern:
  intervals between reviews grow geometrically, so well-known facts get reviewed rarely, and
  the review schedule concentrates effort on things you're still shaky on.
- **EF update on success**: `EF = max(1.3, EF + 0.1 - (5-q)(0.08 + (5-q)·0.02))` — the
  intuition, not just the arithmetic: perfect recall (q=5) increases EF (the concept gets
  *easier*, i.e., you'll see it *less* often going forward); barely-passing recall (q=3)
  barely changes EF; failing recall resets the whole schedule (repetitions back to 0, EF
  penalized) because a failed recall means the previous schedule was wrong for this concept.

**Why this belongs in a personal-assistant memory system at all, not just a flashcard app**:
the underlying problem — "what does this user still not reliably know, and when should I
naturally reinforce it without being asked" — is identical to flashcard scheduling. Jarvis
repurposes a 40-year-old, extremely well-validated algorithm rather than inventing a novel
scheme, which is a legitimately strong engineering choice to be able to defend: don't build a
custom heuristic when a rigorously studied algorithm already solves your exact problem shape.

### G4. Exponential moving averages as "the cheapest possible online learning"

The user-profile traits (expertise, verbosity, formalism, satisfaction) update via
`new_value = current + delta × strength` — an **exponential moving average (EMA)** nudge, not
a trained model. General principle: EMA is the simplest form of *online learning* — you want
an estimate that adapts as new evidence arrives, without storing full history or retraining
anything, and without letting any single data point overreact the estimate (the `strength`
term, typically small like 0.04–0.3 in this codebase, controls how much one new signal can
move the running estimate — smaller strength = smoother, slower-adapting; larger = more
reactive, noisier). This is literally the same math as an exponentially-weighted moving
average in a stock chart, or the momentum term in gradient descent, or a low-pass filter in
signal processing — one general-purpose smoothing idea, reused across a lot of engineering.

---

## PART H — LLM systems engineering: routing, rate limits, circuit breakers

### H1. Model cascades / routing — the economics argument

**General principle**: not every query needs your most expensive, slowest model. If you can
classify "how hard is this query" cheaply *before* generation, you can route easy queries to
small/fast/cheap models and only pay for large/slow/expensive models on queries that actually
need the extra capability — this is sometimes called a **model cascade** or **compute-optimal
routing** in the LLM-systems literature, and it's the same underlying idea as tiered caching in
classical systems (L1/L2/L3 cache, hot/warm/cold storage): put cheap fast resources in front,
escalate to expensive slow resources only when the cheap tier can't handle it.

Jarvis's three tiers map directly onto this: REFLEX (near-zero cost, memory lookup, no
generation call at all if a cache hit exists) → COGNITION (small/fast model + light retrieval)
→ DEEP_RESEARCH (large/reasoning models + heavy retrieval + multi-source fetch). The
classification signals (token count as a rough proxy for query complexity, explicit keywords
like "compare/analyze" as a proxy for needing multi-step reasoning) are heuristics, not a
learned classifier — worth being honest about: a trained complexity classifier would likely
route more precisely, but a heuristic is free to run and good enough given the cost of being
wrong is "used a slightly bigger model than strictly necessary," not a correctness failure.

### H2. Why intent-specific fallback chains, not one universal ranking

Different classes of query have different "what makes a model good here" criteria — a math
question benefits from a model trained with explicit chain-of-thought / reasoning
reinforcement learning (DeepSeek R1-style "reasoning models," which spend extra generated
tokens deliberating before answering, trading latency for correctness on tasks with a provably
right/wrong answer); a conversational chat question benefits from a fast, well-tuned-for-tone
small model where reasoning depth barely matters. Using one global ranked list of "best
models" would force every query through the same trade-off point on the speed/quality curve,
even though that curve's optimal point genuinely moves depending on task type.

### H3. Token bucket rate limiting

**General principle**: an API provider gives you a budget (say, N requests per minute) and you
must never exceed it, but you also want to use as much of that budget as legitimately
available at any moment, not an artificially smoothed-out trickle. The **token bucket**
algorithm (and its close cousin, sliding-window counters, which is what Jarvis actually
implements — a deque of timestamps pruned to the trailing 60-second window) tracks how many
requests/tokens have been consumed within the current window; a new request is allowed only if
adding it wouldn't exceed the window's limit. This is standard practice for any client
respecting a third-party rate limit — the same pattern governs how a well-behaved web crawler
throttles itself, or how AWS API clients handle throttling.

**Why a *daily* budget on top of the per-minute limit**: per-minute limits protect against
*bursts*; a daily budget protects against sustained overuse across the whole day even while
staying within each individual minute's limit (imagine hammering a provider at exactly the
per-minute cap, nonstop, for 24 hours — legal per the RPM limit, but ruinous cost-wise). The
70%/90% soft-then-hard thresholds are a **graceful degradation** pattern: warn and shed
non-essential load (drop to cheaper models/less context) before the hard cutoff, rather than
operating at full throttle right up until an abrupt wall.

### H4. The circuit breaker pattern — why "fail fast" beats "keep retrying"

This pattern comes from distributed-systems engineering (popularized by Netflix's Hystrix
library) and is a direct analogy to an electrical circuit breaker: if a downstream dependency
is failing, **stop calling it entirely for a cooldown period**, rather than continuing to
retry a call that's very likely to fail again, wasting time (and possibly making the failing
service's own problems worse by continuing to hammer it — a "thundering herd" against an
already-struggling system).

The three states are the whole idea:
- **CLOSED**: normal operation, requests pass through, failures are counted.
- **OPEN**: too many recent failures crossed the threshold — stop calling immediately, return a
  fast failure (or fall through to the next fallback) without even attempting the network
  call, for the duration of the cooldown.
- **HALF_OPEN**: after the cooldown, allow a small number of test requests through; if they
  succeed, close the circuit again (resume normal operation); if they fail, reopen and wait
  again.

**Why Jarvis's two circuit breakers legitimately differ in tuning** (this is the exact
question from the interview guide, now with the underlying reasoning): the LLM-provider
breaker (6 failures / 60s cooldown, keyed per-provider) exists purely to stop wasting a
request's time-budget on a provider that's clearly down *right now*, when there are eleven
other providers to fall through to immediately — the cost of being wrong (reopening slightly
too eagerly) is low, since a fallback is always one hop away. The agent-task breaker
(5 failures / 3 successes-to-close / 60s, in `error_recovery.py`) guards operations that may
not have an equally cheap fallback (a code-agent task, a multi-step operation) — requiring
*3 consecutive successes* before fully trusting the dependency again (rather than one) is a
more conservative re-closing policy, appropriate when the downstream cost of prematurely
trusting a still-flaky dependency is higher.

### H5. Context windows, headroom, and why token estimation matters at all

An LLM has a fixed maximum context length; if your prompt + expected output exceeds it, the
call either truncates unpredictably or errors outright. **Headroom** is a deliberate safety
margin subtracted from the theoretical max, because: (1) your token *estimate* (Jarvis uses a
cheap `chars/4` heuristic, not a real tokenizer, since running the actual tokenizer for every
provider's model is extra latency for marginal accuracy gain) is approximate, and (2) you need
guaranteed room left over for the model's *output*, not just the input. Sizing headroom as a
percentage of the limit (5%, clamped between 256–4000 tokens) rather than a flat constant
scales sensibly across wildly different context sizes (a fixed 4000-token headroom would be
irrelevant on a 1M-token Gemini context but would eat half of a small 8K offline model's
budget) — this is exactly the same reasoning as sizing a safety margin as a percentage of a
budget rather than a flat dollar amount.

---

## PART I — Multi-agent reasoning: debate, deliberation, planning

### I1. Why multiple models/personas arguing can beat one model answering directly

The core empirical hypothesis behind **multi-agent debate (MAD)** research: a single model's
first-pass answer reflects whatever pattern-completion its training data made most probable,
which is not the same thing as the most *correct* answer, especially on questions requiring
careful reasoning or where popular-but-wrong beliefs are well-represented in training data.
Having multiple independent reasoning traces (or personas with different priors/framings)
generate answers *and then critique each other* surfaces disagreements a single pass would
never notice, and forcing explicit reconciliation of those disagreements tends to converge
toward more carefully-reasoned answers than a single shot — the same principle as peer review,
or "wisdom of crowds," applied to reasoning traces instead of independent estimates.

**The real risk MAD introduces, and why masking exists**: if every agent sees every other
agent's full reasoning *and sources* from round 1, there's a strong pull toward **anchoring
and groupthink** — agent B, upon seeing agent A cite a plausible-looking (but wrong) source,
will tend to converge toward agreeing with it rather than independently re-verifying, especially
if agent A's answer came first and sounds confident. This defeats the entire purpose of having
multiple agents (you get one answer repeated three times with false confidence, not three
independent checks). **Masking citations while still sharing reasoning** is a specific,
deliberate mitigation: agents can react to *what* their peers concluded and *how* they got
there, without being able to just copy-cite the same (possibly wrong) source — they still have
to independently verify any specific claim against their own retrieved evidence. This is the
mechanism (drawn from papers like ReConcile) that makes council's masked-citation design a
real, principled choice rather than an arbitrary complexity add.

**Debate vs. council, restated through this lens**: debate.py has no retrieval at all, so
there's no citation-anchoring risk to mitigate in the first place — it's testing pure
argument/reasoning quality against a devil's-advocate structure (Advocate/Skeptic/Pragmatist),
closer to structured critical-thinking exercises than evidence synthesis. council/deliberation.py
exists specifically because retrieval *introduces* the anchoring risk that debate.py never
has, and its whole masking mechanism is the fix for that specific, retrieval-introduced
problem. That's the precise causal reason these are two different subsystems, not a
restatement of "they're different" — they're different because they're solving for two
different failure modes that only one of them is even exposed to.

### I2. Why pantheon's cross-domain "synergy" tier is a distinct idea, not just "more personas"

Running 50 personas across 12 domains *independently* would just be running council 12 times
in parallel and concatenating the outputs — no new capability, just more compute. The actual
new idea in a hierarchical/global tier is **detecting when an insight from one domain implies
something in another domain that neither domain's specialists would surface on their own** —
e.g., a mathematician's abstraction of a pattern turning out to structurally match a biologist's
observed mechanism. This requires an explicit synthesis step *across* domain outputs, looking
for structural correspondence, not just independent per-domain answers. The mention of an
"O-information-style" metric refers to a class of information-theoretic measures used to
detect synergistic (vs. redundant) information across multiple sources — i.e., a formal way to
ask "do these two domain summaries contain information that's more valuable *together* than
either is alone," which is precisely what "emergence" means here operationally, not just
poetically.

### I3. DAG-based planning and Kahn's algorithm

When a goal decomposes into subtasks with dependencies (task C needs task A and B's outputs),
you need an execution order that respects those dependencies while maximizing parallelism.
This is a classic **directed acyclic graph (DAG) topological sort** problem. **Kahn's
algorithm** solves it simply: repeatedly find nodes with no remaining unsatisfied dependencies
("in-degree zero"), execute all of them (they can run in parallel, since none depends on
another still-pending task), remove them from the graph, and repeat with whatever now has
zero remaining dependencies. This naturally produces "levels" of maximal parallelism —
exactly the "parallel within a level, sequential across levels" execution model in
`planner.py`. The alternative model, `orchestration.py`'s fixed phase sequence
(PLANNING→FOUNDATION→...→VERIFICATION), is really just a *special case* of a DAG where the
dependency structure is assumed to be a straight line of phases rather than an arbitrary
graph — which is exactly why it's simpler to reason about but less flexible, and why the code
falls back to it when a full dependency graph isn't worth the complexity for a given task.

### I4. Code-as-action agents — why sub_agents.py has models write Python instead of calling JSON tools

The dominant "tool-calling" pattern in most agent frameworks has the model emit a structured
JSON object naming one function and its arguments per step, execute it, feed the result back,
and repeat. This works, but every unit of control flow (a loop, a conditional, combining two
tool results before deciding the next step) costs a full extra round-trip through the model,
because JSON tool-calls can't express control flow themselves — the model has to be re-invoked
to decide what to do with each result.

**The code-as-action idea (this pattern is specifically studied in the CodeAct line of
research)**: let the model instead write actual, executable code as its action — a real Python
snippet can contain a loop, a conditional, call multiple "tools" (now just functions) in
sequence, and combine their results, all within a *single* generation, executed in a sandbox
with restricted builtins for safety. This is why sub_agents.py's approach reduces total LLM
round-trips relative to naive per-step tool-calling — the model expresses more computation per
turn because the action space (a full programming language) is strictly more expressive than
a flat, single-function-call action space.

---

## PART J — Systems engineering underneath all of it

### J1. Threads, async, and why main.py mixes both

Python's Global Interpreter Lock (GIL) means true CPU-parallel execution across threads is
limited for pure-Python code, but **I/O-bound work (network calls, waiting on a microphone
buffer, waiting on a model API) releases the GIL while blocked**, which is exactly why running
the web server, the VAD loop, and the Obsidian watcher each in their own background thread
works well here — none of them are CPU-bound; they're mostly waiting on something external.
Within each thread, `asyncio` is used for the actual I/O multiplexing — a single thread can
juggle many concurrent network waits (multiple provider calls, multiple source fetches)
without needing a thread per connection, since asyncio's event loop switches between coroutines
whenever one is blocked on I/O rather than blocking the whole thread. **Daemon threads**
(`daemon=True`) are marked so the process can exit cleanly on Ctrl+C without those background
threads keeping it alive forever.

### J2. Atomic writes — the write-temp-then-rename pattern

`checkpoint.py`'s `AtomicEditor` writes a new file to a temporary path first, then renames it
over the target — never writing directly in-place. **Why**: a rename on the same filesystem is
atomic at the OS level (it either fully happens or doesn't happen at all; there's no
in-between state visible to any concurrent reader), whereas writing directly into a file that
already exists leaves a window where the file is half-old-content, half-new-content if the
process crashes or is killed mid-write. This is the same reasoning behind how databases and
package managers (`apt`, `npm`) perform "safe" file replacement, and it's a good, real answer
if asked "why not just open the file and overwrite it."

### J3. WebSockets vs. plain HTTP request/response

A normal HTTP request is one request → one response, connection closed. Streaming an LLM's
tokens as they generate, or pushing a transcribed utterance to a browser the instant VAD
detects speech has ended, needs a **persistent, bidirectional** channel — the server needs to
push data to the client without the client re-requesting, and vice versa. WebSockets upgrade a
single HTTP connection into a long-lived full-duplex socket for exactly this reason, which is
why `/ws` exists as a distinct route from the plain `/query` POST endpoint — the POST endpoint
suits a one-shot text query; the WebSocket suits an ongoing voice/chat session with live
streaming in both directions.

---

## How to actually use this document

Don't read it once and move on. For real retention: pick one section, close the file, explain
it out loud from memory including the formula/mechanism and the specific Jarvis number it
justifies, then reopen and check what you missed. Do this section by section. If you want, I
can drill you on any section Socratically right now — ask me questions as if I'm the
interviewer, or ask me to quiz you section by section, and I'll push on the parts where your
explanation is fuzzy rather than just confirming you got it right.
