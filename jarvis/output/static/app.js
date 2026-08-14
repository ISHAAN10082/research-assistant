// ── Configuration ─────────────────────────────────────────────────────────
mermaid.initialize({
  startOnLoad: false, theme: 'dark',
  themeVariables: {
    background: '#07090c', primaryColor: '#0f1d30',
    primaryBorderColor: '#1e3a5f', primaryTextColor: '#e8eef5',
    lineColor: '#1e3a5f', secondaryColor: '#0d1520',
    tertiaryColor: '#07090c', edgeLabelBackground: '#0d1117', fontSize: '13px',
  },
});

// ── DOM refs ──────────────────────────────────────────────────────────────
const messagesEl    = document.getElementById('messages');
const queryInput    = document.getElementById('queryInput');
const sendBtn       = document.getElementById('sendBtn');
const micBtn        = document.getElementById('micBtn');
const clearBtn      = document.getElementById('clearBtn');
const uploadBtn     = document.getElementById('uploadBtn');
const statusDot     = document.getElementById('statusDot');
const statusText    = document.getElementById('statusText');
const uploadPillEl  = document.getElementById('uploadPill');
const urlPastePill  = document.getElementById('urlPastePill');
const voiceWave     = document.getElementById('voiceWave');
const voiceStateLabelEl = document.getElementById('voiceStateLabel');
const sidebarEl     = document.getElementById('sidebar');
const sidebarClose  = document.getElementById('sidebarClose');
const sidebarToggle = document.getElementById('sidebarToggle');
const sidebarContent= document.getElementById('sidebarContent');
const sidebarSessionList = document.getElementById('sidebarSessionList');
const sidebarAgentLaunch = document.getElementById('sidebarAgentLaunch');
const shortcutModal = document.getElementById('shortcutModal');
const citationCard  = document.getElementById('citationCard');
const citCardTitle  = document.getElementById('citCardTitle');
const citCardYear   = document.getElementById('citCardYear');
const citCardLink   = document.getElementById('citCardLink');
const multiAgentIndicator = document.getElementById('multiAgentIndicator');
const providerStripEl = document.getElementById('providerStrip');
const cmdOverlayEl  = document.getElementById('cmdOverlay');
const cmdInputEl    = document.getElementById('cmdInput');
const cmdItemsEl    = document.getElementById('cmdItems');
const autonomyRowEl = document.getElementById('autonomyRow');
const autonomyHintEl= document.getElementById('autonomyHint');

// ── State ─────────────────────────────────────────────────────────────────
let ws             = null;
let isThinking     = false;
let currentThinkingPanel = null;
let currentMultiTrailSteps = null;
let currentMultiTrailContainer = null;
let currentMultiTrailLabel = null;
let multiAgentHighlights = [];
const multiAgentKeywords = [
  'debate', 'council', 'prediction', 'workflow', 'agent', 'round', 'synthesis', 'bridge'
];
let thinkingSteps  = [];
let thinkingStart  = 0;
let thinkingTimer  = null;
let uploadedFile   = null;
let currentDepth   = '';            // '' = auto, 'reflex', 'deep_research'
let pendingUrlPaste= null;
let sessionId      = 'session_' + Date.now();
let lastResponseSources = [];       // for citation popovers
let streamBuffer   = '';            // progressive markdown buffer
let streamDebounce = null;
// Cache for already-rendered paragraphs, so each debounced re-render only
// parses what's newly complete since the last one, not the whole buffer
// again — the previous version re-ran marked.parse() on the entire "done"
// portion every ~80ms, cost growing with response length (O(n) per tick,
// O(n^2) over a full response) for no benefit, since completed paragraphs
// never change once rendered.
let streamRenderedHTML = '';
let streamRenderedParaCount = 0;
let pendingQueries = [];
let lastThinkingSnapshot = null;
let currentAutonomy = 'standard';   // quick / standard / deep
let currentVoiceState = 'idle';     // idle / listening / processing / speaking
let lastQuery = '';                 // for rate-limit retry

const AGENTIC_TIERS = new Set([
  'deep_research',
  'council',
  'debate',
  'workflow',
  'bench',
  'eval',
  'finetune',
  'meetings',
  'code_agent',
  'analysis',
]);

function normalizeThinkingStep(step) {
  if (step == null) return null;
  if (typeof step === 'string') {
    return { icon: '→', label: step, detail: '', ms: 0 };
  }
  const icon = step.icon || step.emoji || step.symbol || (step.kind === 'tool' ? '⚙' : '→');
  const label = step.label || step.name || step.step || step.phase || step.kind || 'step';
  const detail = step.detail || step.message || step.text || step.reason || step.note || '';
  const ms = Number(step.ms ?? step.duration_ms ?? step.latency_ms ?? step.elapsed_ms ?? 0) || 0;
  return { icon, label, detail, ms };
}

function matchesMultiAgentStep(step) {
  if (!step) return false;
  const text = `${step.label || ''} ${step.detail || ''}`.toLowerCase();
  return multiAgentKeywords.some((keyword) => text.includes(keyword));
}

function isAgenticTier(tier) {
  return tier && AGENTIC_TIERS.has(String(tier));
}

// ── Grouped thinking trace (P2) ───────────────────────────────────────────
const TRACE_GROUPS = [
  { key: 'retrieval',   label: 'Retrieval',    icon: '🔍', keywords: ['retrieval','fetch','search','bm25','dense','rerank','hyde','embed'] },
  { key: 'reasoning',   label: 'Reasoning',    icon: '🧠', keywords: ['reasoning','think','plan','infer','logic','analyz','deduc'] },
  { key: 'multi_agent', label: 'Multi-agent',  icon: '⚔️', keywords: ['debate','council','persona','thinker','synthesis','round','moderator','bridge','workflow'] },
  { key: 'generation',  label: 'Generation',   icon: '✍️', keywords: ['generat','draft','write','format','render','templat','output','respond'] },
  { key: 'memory',      label: 'Memory',       icon: '💾', keywords: ['memory','episodic','edu','store','recall','semantic','procedur'] },
  { key: 'tools',       label: 'Tools',        icon: '⚙️', keywords: ['tool','code','exec','run','agent','call','action','bash','python'] },
];
const TRACE_OTHER = { key: 'other', label: 'Other', icon: '→' };

function classifyStep(step) {
  if (!step) return TRACE_OTHER.key;
  const text = `${step.label || ''} ${step.detail || ''} ${step.icon || ''}`.toLowerCase();
  for (const g of TRACE_GROUPS) {
    if (g.keywords.some(k => text.includes(k))) return g.key;
  }
  return TRACE_OTHER.key;
}

// Natural-language verb phrase per trace group, for the one-line collapsed
// summary — "Searched 3 sources · reasoned through 2 steps · 4.2s" reads far
// better than a bare step count and lets the panel stay collapsed by default
// while still telling you at a glance what happened.
const TRACE_SUMMARY_VERBS = {
  retrieval:   (n) => `searched ${n} source${n === 1 ? '' : 's'}`,
  reasoning:   (n) => `reasoned through ${n} step${n === 1 ? '' : 's'}`,
  multi_agent: (n) => `ran ${n} multi-agent step${n === 1 ? '' : 's'}`,
  generation:  (n) => `drafted ${n} section${n === 1 ? '' : 's'}`,
  memory:      (n) => `recalled ${n} ${n === 1 ? 'memory' : 'memories'}`,
  tools:       (n) => `ran ${n} tool${n === 1 ? '' : 's'}`,
  other:       (n) => `${n} other step${n === 1 ? '' : 's'}`,
};

function summarizeTrace(allGroups, buckets, elapsedMs) {
  const parts = allGroups.map(g => TRACE_SUMMARY_VERBS[g.key]((buckets[g.key] || []).length));
  parts.push(`${(elapsedMs / 1000).toFixed(1)}s`);
  return parts.join(' · ');
}

function renderThinkingPanel(live = isThinking) {
  const panel = currentThinkingPanel;
  if (!panel) return;

  const elapsed = Math.max(0, Date.now() - thinkingStart);
  const steps = thinkingSteps.map(normalizeThinkingStep).filter(Boolean);
  const statusLabel = live ? 'live' : (steps.length ? 'done' : 'idle');
  panel.classList.toggle('active', live || steps.length > 0);
  panel.style.opacity = live ? '1' : (steps.length ? '0.9' : '0.75');

  const headerHtml = `
    <div class="thinking-panel-header">
      <span class="thinking-panel-title">trajectory</span>
      <span>${statusLabel}</span>
      <span>${steps.length} step${steps.length === 1 ? '' : 's'}</span>
      <span class="thinking-panel-ms">${elapsed}ms</span>
    </div>`;

  if (!steps.length) {
    panel.innerHTML = headerHtml + `<div class="thinking-panel-empty">${live ? 'assembling context…' : 'no events.'}</div>`;
    return;
  }

  // Group steps
  const buckets = {};
  steps.forEach((s, i) => {
    const k = classifyStep(s);
    if (!buckets[k]) buckets[k] = [];
    buckets[k].push({ step: s, idx: i });
  });

  const allGroups = [...TRACE_GROUPS, TRACE_OTHER].filter(g => buckets[g.key]);
  const lastStepIdx = steps.length - 1;

  // Collapsed-by-default summary line — only once streaming has finished;
  // while live, the trace itself is the summary.
  const summaryHtml = !live
    ? `<div class="thinking-panel-summary">${escapeHtml(summarizeTrace(allGroups, buckets, elapsed))}</div>`
    : '';

  // Expand-all control (only shown when done — while live, the active group
  // already auto-expands so there's nothing to reveal).
  const collapseHtml = !live && steps.length > 0
    ? `<div class="trace-header-row">
         <button class="trace-collapse-all" id="traceCollapseAll">expand all</button>
       </div>`
    : '';

  const groupsHtml = allGroups.map(g => {
    const items = buckets[g.key] || [];
    const hasLive = live && items.some(it => it.idx === lastStepIdx);
    const progress = live
      ? Math.min(100, Math.round((items.length / Math.max(steps.length, 1)) * 100))
      : 100;
    // Collapsed by default once done — only a group actively receiving a
    // live step auto-expands. Previously any completed group with <=3 items
    // stayed expanded forever, which is why the trace always looked "open."
    const classes = ['trace-group', hasLive ? 'tg-active tg-expanded' : ''].filter(Boolean).join(' ');

    const stepsHtml = items.map(it => {
      const s = it.step;
      const isLive = live && it.idx === lastStepIdx;
      const cls = isLive ? 'ts-live' : 'ts-done';
      return `<div class="trace-step-mini ${cls}">
        <span class="trace-step-icon-mini">${escapeHtml(s.icon || '→')}</span>
        <span class="trace-step-label-mini">${escapeHtml(s.label)}</span>
        <span class="trace-step-ms-mini">${s.ms ? s.ms + 'ms' : ''}</span>
      </div>`;
    }).join('');

    return `<div class="${classes}">
      <div class="trace-group-header" onclick="this.closest('.trace-group').classList.toggle('tg-expanded')">
        <span class="trace-group-icon">${g.icon}</span>
        <span class="trace-group-label">${g.label}</span>
        <div class="trace-group-progress"><div class="trace-group-progress-fill" style="width:${progress}%"></div></div>
        <span class="trace-group-count">${items.length}</span>
      </div>
      <div class="trace-group-body">${stepsHtml}</div>
    </div>`;
  }).join('');

  panel.innerHTML = headerHtml + summaryHtml + collapseHtml + `<div class="thinking-timeline">${groupsHtml}</div>`;

  // Attach collapse-all handler
  const collapseBtn = panel.querySelector('#traceCollapseAll');
  if (collapseBtn) {
    collapseBtn.onclick = () => {
      const isCollapsed = collapseBtn.textContent === 'expand all';
      panel.querySelectorAll('.trace-group').forEach(el => {
        el.classList.toggle('tg-expanded', isCollapsed);
      });
      collapseBtn.textContent = isCollapsed ? 'collapse all' : 'expand all';
    };
  }
}

function renderMultiAgentTrail(live = isThinking) {
  if (!currentMultiTrailSteps || !currentMultiTrailContainer) return;
  updateMultiAgentLabel();

  const steps = thinkingSteps.map(normalizeThinkingStep).filter(Boolean);
  const timeline = steps.filter(matchesMultiAgentStep);
  currentMultiTrailContainer.classList.toggle('active', timeline.length > 0);
  currentMultiTrailSteps.innerHTML = '';

  if (!timeline.length) {
    return;
  }

  timeline.forEach((s, i) => {
    const step = document.createElement('div');
    step.className = 'multi-agent-step';
    if (live && i === timeline.length - 1) step.style.borderColor = 'rgba(90,167,255,0.42)';
    if (matchesMultiAgentStep(s)) step.classList.add('multi-agent-step-highlight');
    const label = document.createElement('div');
    label.className = 'multi-agent-step-label';
    label.textContent = `${s.icon || '→'} ${s.label}`;
    step.appendChild(label);
    if (s.detail) {
      const detail = document.createElement('div');
      detail.className = 'multi-agent-step-detail';
      detail.textContent = s.detail + (s.ms ? ` · ${s.ms}ms` : '');
      step.appendChild(detail);
    } else if (s.ms) {
      const detail = document.createElement('div');
      detail.className = 'multi-agent-step-detail';
      detail.textContent = `${s.ms}ms`;
      step.appendChild(detail);
    }
    currentMultiTrailSteps.appendChild(step);
  });
}

function summarizeMultiAgentLabels() {
  const seen = new Set();
  const summary = [];
  multiAgentHighlights.forEach((step) => {
    const label = (step.label || step.detail || '').trim();
    if (!label) return;
    const key = label.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    summary.push(label);
  });
  return summary;
}

function updateMultiAgentLabel() {
  if (!currentMultiTrailLabel) return;
  const count = multiAgentHighlights.length;
  const suffix = count ? ` · ${count} highlight${count === 1 ? '' : 's'}` : '';
  currentMultiTrailLabel.textContent = `Agentic highlights${suffix}`;
  if (count) {
    const labels = summarizeMultiAgentLabels();
    currentMultiTrailLabel.title = `Highlights: ${labels.join(' · ')}`;
  } else {
    currentMultiTrailLabel.title = 'Debate/workflow/council signals appear here when a run becomes genuinely multi-agent.';
  }
}

function updateMultiAgentIndicator() {
  if (!multiAgentIndicator) return;
  const count = multiAgentHighlights.length;
  if (!count) {
    multiAgentIndicator.textContent = 'reasoning trace';
    multiAgentIndicator.classList.remove('active');
    multiAgentIndicator.title = 'Single-agent reasoning by default. Multi-agent highlights appear here for debate/workflow/council-style runs.';
    return;
  }
  const labels = summarizeMultiAgentLabels();
  const preview = labels.slice(0, 2);
  const ellipsis = labels.length > 2 ? ' · …' : '';
  const labelText = preview.join(' · ');
  multiAgentIndicator.textContent = `multi-agent · ${count} step${count === 1 ? '' : 's'}${labelText ? ' · ' + labelText + ellipsis : ''}`;
  multiAgentIndicator.title = `Recent multi-agent signals: ${labels.join(' · ')}`;
  multiAgentIndicator.classList.add('active');
}

function cleanupTransientPanels() {
  if (currentThinkingPanel && currentThinkingPanel.parentNode) {
    currentThinkingPanel.parentNode.removeChild(currentThinkingPanel);
  }
  if (currentMultiTrailContainer && currentMultiTrailContainer.parentNode) {
    currentMultiTrailContainer.parentNode.removeChild(currentMultiTrailContainer);
  }
  currentThinkingPanel = null;
  currentMultiTrailSteps = null;
  currentMultiTrailContainer = null;
  currentMultiTrailLabel = null;
}

function snapshotThinkingTrace() {
  return {
    steps: thinkingSteps.map(normalizeThinkingStep).filter(Boolean),
    elapsedMs: Math.max(0, Date.now() - thinkingStart),
  };
}

function normalizeSources(sources = []) {
  const seen = new Set();
  const normalized = [];
  (sources || []).forEach((source, idx) => {
    const src = typeof source === 'string' ? { title: source, url: '' } : { ...(source || {}) };
    const title = String(src.title || src.name || src.source || `Source ${idx + 1}`).trim();
    const url = String(src.url || src.href || '').trim();
    const year = String(src.year || src.date || '').trim();
    const kind = String(src.kind || src.type || 'external').trim();
    const key = `${title.toLowerCase()}|${url.toLowerCase()}`;
    if (!title || seen.has(key)) return;
    seen.add(key);
    normalized.push({ ...src, title, url, year, kind });
  });
  return normalized;
}

function hardenExternalLinks(root) {
  if (!root) return;
  root.querySelectorAll('a[href]').forEach((anchor) => {
    const href = anchor.getAttribute('href') || '';
    if (!href || href.startsWith('#')) return;
    anchor.setAttribute('target', '_blank');
    anchor.setAttribute('rel', 'noreferrer noopener');
  });
}

function renderSourceVerifyShell(responseRow, sources) {
  const normalized = normalizeSources(sources);
  if (!normalized.length) return;

  const shell = document.createElement('div');
  shell.className = 'source-verify-shell';

  const header = document.createElement('div');
  header.className = 'source-verify-header';
  header.innerHTML = `<span>Verification sources</span><span>${normalized.length} linked</span>`;
  shell.appendChild(header);

  const grid = document.createElement('div');
  grid.className = 'source-verify-grid';

  normalized.forEach((src, idx) => {
    const card = document.createElement('div');
    card.className = 'source-verify-card';
    const displayIndex = Number(src.index || idx + 1);
    const safeTitle = escapeHtml(src.title);
    const safeYear = escapeHtml(src.year || '');
    const safeKind = escapeHtml(src.kind || 'external');
    const safeUrl = escapeHtml(src.url || '');
    const safeUrlLabel = escapeHtml(src.url_label || (src.link_type === 'search' ? 'Verify on web' : 'Open source'));
    const safeExcerpt = escapeHtml(src.excerpt || '');
    const safeCount = Number(src.count || src.chunk_count || 0);

    card.innerHTML = `
      <div class="source-verify-topline">
        <span class="source-verify-badge">${safeKind}</span>
        ${safeYear ? `<span class="source-verify-year">${safeYear}</span>` : ''}
      </div>
      <div class="source-verify-title">[${displayIndex}] ${safeTitle}</div>
      ${safeUrl
        ? `<a class="source-verify-link" href="${safeUrl}">${safeUrlLabel} →</a>`
        : `<div class="source-verify-year">No public URL attached</div>`}
      ${safeCount ? `<div class="source-verify-year">${safeCount} supporting chunk${safeCount === 1 ? '' : 's'}</div>` : ''}
      ${safeExcerpt ? `<div class="source-verify-year" style="margin-top:6px;line-height:1.5">${safeExcerpt}</div>` : ''}
    `;
    grid.appendChild(card);
  });

  shell.appendChild(grid);
  responseRow.querySelector('.response-content').appendChild(shell);
  hardenExternalLinks(shell);
}

function resetMultiAgentTrail() {
  if (currentMultiTrailSteps) currentMultiTrailSteps.innerHTML = '';
  if (currentMultiTrailContainer) currentMultiTrailContainer.classList.remove('active');
  multiAgentHighlights = [];
  updateMultiAgentIndicator();
  updateMultiAgentLabel();
}

function trackMultiAgentStep(step) {
  if (!step) return;
  if (matchesMultiAgentStep(step)) {
    multiAgentHighlights.push(step);
    if (multiAgentHighlights.length > 20) multiAgentHighlights.shift();
  }
  updateMultiAgentIndicator();
}

// ── WebSocket ─────────────────────────────────────────────────────────────
function initWebSocket() {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  ws = new WebSocket(`${protocol}//${window.location.host}/ws`);
  ws.onopen    = () => setStatus('ready', false);
  ws.onmessage = (e) => handleMessage(JSON.parse(e.data));
  ws.onclose   = () => {
    // Stop any in-progress thinking timer so it doesn't keep counting forever
    if (isThinking) onThinkEnd();
    setStatus('offline', false);
    setTimeout(() => { setStatus('connecting', false); initWebSocket(); }, 3000);
  };
  ws.onerror   = () => { if (isThinking) onThinkEnd(); setStatus('offline', false); };
}

function setStatus(text, thinking = false) {
  statusText.textContent = text;
  statusDot.classList.remove('thinking', 'offline');
  if (thinking)                                          statusDot.classList.add('thinking');
  else if (['offline','disconnected','error'].includes(text)) statusDot.classList.add('offline');
}

// ── Message dispatcher ────────────────────────────────────────────────────
function handleMessage(data) {
  const t = data.type;
  if      (t === 'think_start') onThinkStart();
  else if (t === 'think_step')  onThinkStep(data);
  else if (t === 'think_end')   onThinkEnd();
  else if (t === 'chunk')       appendChunk(data.text);
  else if (t === 'done')        { onThinkEnd(); finalizeResponse(data); }
  else if (t === 'follow_ups')  addFollowUpChips(data.items);
  else if (t === 'status')      setStatus(data.text, false);
  else if (t === 'error')       showError(data.text);
  else if (t === 'media')       appendMedia(data);
}

function onThinkStart() {
  // Always kill any leftover interval before starting a new one
  if (thinkingTimer) { clearInterval(thinkingTimer); thinkingTimer = null; }
  isThinking = true; thinkingSteps = []; thinkingStart = Date.now();
  lastThinkingSnapshot = null;
  streamBuffer = '';
  streamRenderedHTML = '';
  streamRenderedParaCount = 0;
  clearTimeout(streamDebounce);
  resetMultiAgentTrail();
  setStatus('thinking', true);
  renderThinkingPanel(true);
  renderMultiAgentTrail(true);
  thinkingTimer = setInterval(updateThinkingPanel, 120);
}

function onThinkStep(data) {
  const step = normalizeThinkingStep({
    icon: data.icon || data.emoji || data.symbol,
    label: data.label || data.name || data.step || data.phase || data.kind || 'step',
    detail: data.detail || data.message || data.text || data.reason || data.note || '',
    ms: data.ms ?? data.duration_ms ?? data.latency_ms ?? data.elapsed_ms ?? 0,
    kind: data.kind,
  });
  if (step) thinkingSteps.push(step);
  updateThinkingPanel();
  trackMultiAgentStep(step);
}

function onThinkEnd() {
  isThinking = false;
  clearInterval(thinkingTimer); thinkingTimer = null;
  setStatus('ready', false);
  renderThinkingPanel(false);
  renderMultiAgentTrail(false);
}

function updateThinkingPanel() {
  if (!isThinking) {
    clearInterval(thinkingTimer);
    thinkingTimer = null;
    return;
  }
  renderThinkingPanel(true);
  renderMultiAgentTrail(true);
}

// ── Streaming ─────────────────────────────────────────────────────────────
function appendChunk(text) {
  if (currentThinkingPanel) currentThinkingPanel.style.opacity = '1';

  let responseRow = getLastResponseRow();
  const reusePendingRow = responseRow && responseRow.classList.contains('pending-response');
  // Only reuse the last row if it is still actively streaming (has .streaming
  // on its text el). A finalized row has had .streaming removed by renderAdaptive.
  // Without this guard, every new response overwrites the previous one.
  if (!responseRow || (!reusePendingRow && !responseRow.querySelector('.response-text.streaming'))) {
    responseRow = createResponseRow();
  }

  let responseEl = responseRow.querySelector('.response-text');
  if (!responseEl) {
    responseEl = document.createElement('div');
    responseEl.className = 'response-text streaming';
    responseRow.querySelector('.response-content').appendChild(responseEl);
    responseRow.classList.remove('pending-response');
  }

  streamBuffer += text;
  // Progressive markdown: debounce re-render so we don't thrash the DOM
  clearTimeout(streamDebounce);
  streamDebounce = setTimeout(() => progressiveRender(responseEl), 80);

  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function progressiveRender(el) {
  // Split on double-newline: render completed paragraphs as HTML, show rest as text.
  // Paragraphs already folded into streamRenderedHTML are never re-parsed —
  // only whatever completed since the last tick gets a fresh marked.parse().
  const parts = streamBuffer.split(/\n\n/);
  if (parts.length < 2) {
    // Still building first paragraph — just show raw text with cursor
    el.innerHTML = escapeHtml(streamBuffer) + '<span class="streaming-cursor"></span>';
    return;
  }
  const doneParts = parts.slice(0, -1);
  const tail = parts[parts.length - 1];
  if (doneParts.length > streamRenderedParaCount) {
    const newlyDone = doneParts.slice(streamRenderedParaCount).join('\n\n');
    streamRenderedHTML += marked.parse(newlyDone);
    streamRenderedParaCount = doneParts.length;
  }
  el.innerHTML = streamRenderedHTML + '<div style="display:inline">'
    + escapeHtml(tail) + '<span class="streaming-cursor"></span></div>';
}

function getLastResponseRow() {
  const all = messagesEl.querySelectorAll('.message.response');
  return all.length ? all[all.length - 1] : null;
}

function createResponseRow() {
  const row     = document.createElement('div');
  row.className = 'message response';
  const content = document.createElement('div');
  content.className = 'response-content';
  row.appendChild(content);
  messagesEl.appendChild(row);
  return row;
}

function createPendingResponseRow() {
  const row = createResponseRow();
  row.classList.add('pending-response');
  return row;
}

// ── Finalize response (called on 'done') ──────────────────────────────────
function finalizeResponse(meta) {
  // CRITICAL: save buffer BEFORE clearing — if the 80ms debounce was
  // cancelled, textEl.textContent may be empty or stale. rawBuffer is
  // always the complete LLM output.
  const rawBuffer = streamBuffer;
  streamBuffer = '';
  streamRenderedHTML = '';
  streamRenderedParaCount = 0;
  clearTimeout(streamDebounce);

  // Adopt server-side session ID so export/session load uses the right file
  if (meta.session_id) sessionId = meta.session_id;

  const responseRow = getLastResponseRow();
  if (!responseRow) return;
  const textEl = responseRow.querySelector('.response-text');
  if (!textEl) return;

  // Use rawBuffer (exact LLM output) — textEl may hold partially-rendered
  // HTML from progressiveRender, which mangles LaTeX and strips markdown.
  // Strip the council JSON block before word count / semantic collapse
  const rawText = (rawBuffer || textEl.textContent || '').replace(/<!--COUNCIL_JSON[\s\S]*?COUNCIL_JSON-->/g, '').trim();
  const thinkingSnapshot = snapshotThinkingTrace();
  lastThinkingSnapshot = thinkingSnapshot;
  lastResponseSources = normalizeSources(meta.sources || []).filter(s => s.title && s.title !== 'conversation');
  const linkedVerifySources = normalizeSources(meta.linked_sources || meta.sources || []).filter(s => s.title && s.title !== 'conversation');

  // ── P1: Rate-limit recovery card ─────────────────────────
  const RATE_SENTINEL = 'All AI providers are currently unavailable';
  if (rawText.includes(RATE_SENTINEL)) {
    textEl.innerHTML = '';
    textEl.classList.remove('streaming');
    const card = document.createElement('div');
    card.className = 'rate-limit-card';
    card.innerHTML = `
      <div class="rate-limit-card-title">⚠ All providers rate-limited</div>
      <div class="rate-limit-card-detail">All free-tier LLM providers hit their rate limits simultaneously. Wait ~60 seconds for cooldowns to expire, then retry.</div>
      <button class="rate-limit-retry-btn" id="rateLimitRetryBtn">Retry now</button>`;
    textEl.appendChild(card);
    const retryBtn = card.querySelector('#rateLimitRetryBtn');
    if (retryBtn && lastQuery) {
      retryBtn.onclick = () => {
        card.closest('.message.response')?.remove();
        sendQuery(lastQuery);
      };
    }
    setStatus('ready', false);
    cleanupTransientPanels();
    return;
  }

  // Apply format-adaptive rendering
  const fmt = meta.format_hint || 'prose';
  responseRow.className = `message response format-${fmt}`;
  // Council structured view — try first; falls back to renderAdaptive
  const isCouncil = tryRenderCouncil(textEl, rawText, responseRow);
  if (!isCouncil) {
    renderAdaptive(textEl, rawText, fmt, meta);
  }
  hardenExternalLinks(textEl);

  // ── P6: Verdict-first card for council/debate ────────────
  const tier = meta.tier || '';
  if ((tier === 'council' || tier === 'debate' || activeMode.cmd === '!council' || activeMode.cmd === '!debate') && (meta.verdict || meta.synthesis || meta.final_synthesis)) {
    const verdictText = meta.verdict || meta.synthesis || meta.final_synthesis || '';
    const confidence = typeof meta.confidence === 'number' ? meta.confidence : 0.75;
    const domains = Array.isArray(meta.domains) ? meta.domains : [];
    const card = document.createElement('div');
    card.className = 'verdict-card';
    const domainPills = domains.slice(0, 5).map(d => `<span class="verdict-domain-pill">${escapeHtml(d)}</span>`).join('');
    card.innerHTML = `
      <div class="verdict-tag">▼ Verdict</div>
      <div class="verdict-text">${escapeHtml(verdictText)}</div>
      <div class="verdict-conf-row">
        <div class="verdict-conf-bar"><div class="verdict-conf-fill" style="width:${Math.round(confidence * 100)}%"></div></div>
        <span class="verdict-conf-pct">${Math.round(confidence * 100)}% consensus</span>
      </div>
      ${domainPills ? `<div class="verdict-domains">${domainPills}</div>` : ''}`;
    responseRow.querySelector('.response-content').insertBefore(card, textEl);
  }

  // Citations: [n] → hoverable superscripts
  if (lastResponseSources.length > 0) {
    textEl.innerHTML = textEl.innerHTML.replace(
      /\[(\d+)\]/g,
      '<sup class="citation" data-idx="$1">[$1]</sup>'
    );
    addCitationPopovers(textEl, lastResponseSources);
  }

  // Semantic collapse for long responses
  const wordCount = rawText.split(/\s+/).length;
  if (wordCount > 280) semanticCollapse(textEl, wordCount);

  // One quiet trace/methodology/grounding line instead of three stacked
  // boxes — see addResponseFooter.
  addResponseFooter(responseRow, meta, thinkingSnapshot);

  // Action bar
  addActionBar(responseRow, rawText, meta, sessionId);

  // Sources row
  if (linkedVerifySources.length > 0) {
    renderSourceVerifyShell(responseRow, linkedVerifySources);
    const sr = document.createElement('div');
    sr.className = 'sources-row';
    sr.innerHTML = linkedVerifySources.map((s, i) => {
      const displayIndex = Number(s.index || i + 1);
      const labelText = s.title || s.name || s.source || 'Source';
      const prefix = s.kind === 'internal' ? 'Internal note: ' : '';
      const linkLabel = escapeHtml(s.url_label || (s.year ? `${labelText} (${s.year})` : labelText));
      const fallbackLabel = s.year ? `${escapeHtml(labelText)} (${escapeHtml(s.year)})` : escapeHtml(labelText);
      return s.url
        ? `[${displayIndex}] <a href="${escapeHtml(s.url)}" target="_blank">${prefix}${linkLabel}</a>`
        : `[${displayIndex}] ${prefix}${fallbackLabel}`;
    }).join('  &nbsp;');
    responseRow.querySelector('.response-content').appendChild(sr);
    hardenExternalLinks(sr);
  }

  // Meta info
  const metaRow = document.createElement('div');
  metaRow.className = 'response-meta';
  if (meta.latency_ms) {
    const l = document.createElement('span');
    l.className = 'meta-latency';
    l.textContent = (meta.latency_ms / 1000).toFixed(1) + 's';
    metaRow.appendChild(l);
  }
  if (meta.tier && meta.tier !== 'reflex') {
    const t = document.createElement('span');
    t.className = 'meta-tier';
    t.textContent = meta.tier.replace('_', ' ');
    metaRow.appendChild(t);
  }
  if (metaRow.children.length) responseRow.querySelector('.response-content').appendChild(metaRow);

  // Visualize
  if (meta.visualize) {
    const vb = document.createElement('button');
    vb.className = 'visualize-btn';
    vb.textContent = 'Generate diagram';
    vb.onclick = () => sendQuery('!diagram ' + rawText.split('\n')[0].substring(0, 60));
    responseRow.querySelector('.response-content').appendChild(vb);
  }

  messagesEl.scrollTop = messagesEl.scrollHeight;
  setStatus('ready', false);
  cleanupTransientPanels();

  if (pendingQueries.length > 0) {
    const next = pendingQueries.shift();
    setTimeout(() => dispatchQuery(next), 50);
  }
}

// ── Council of Minds structured renderer ─────────────────────────────────
function tryRenderCouncil(textEl, rawText, responseRow) {
  const m = rawText.match(/<!--COUNCIL_JSON([\s\S]+?)COUNCIL_JSON-->/);
  if (!m) return false;

  let data;
  try { data = JSON.parse(m[1]); } catch (e) { return false; }

  const view = document.createElement('div');
  view.className = 'council-view';

  // ── Header ──
  const header = document.createElement('div');
  header.className = 'council-header';
  const domainPills = (data.domains || []).map(d =>
    `<span class="council-domain-pill">${escapeHtml(d.replace(/_/g,' '))}</span>`
  ).join('');
  header.innerHTML = `
    <div class="council-title">🏛️ Council of Minds — ${escapeHtml(data.topic || '')}</div>
    <div class="council-meta">${data.domains?.length || 0} domains · ${data.total_llm_calls || 0} LLM calls · ${data.duration_sec || 0}s</div>
    <div class="council-domains-row">${domainPills}</div>`;
  view.appendChild(header);

  // ── Verdict ──
  if (data.verdict) {
    const conf = typeof data.confidence === 'number' ? data.confidence : 0.6;
    const vd = document.createElement('div');
    vd.className = 'council-verdict';
    vd.innerHTML = `
      <div class="council-verdict-label">▶ Verdict</div>
      <div class="council-verdict-text">${escapeHtml(data.verdict)}</div>
      <div class="council-conf-row">
        <div class="council-conf-bar"><div class="council-conf-fill" style="width:${Math.round(conf*100)}%"></div></div>
        <span class="council-conf-pct">${Math.round(conf*100)}% consensus</span>
      </div>`;
    view.appendChild(vd);
  }

  // ── Emergent synthesis ──
  const hasInsights = Array.isArray(data.emergent_insights) && data.emergent_insights.length > 0;
  const hasSynth = data.cross_domain_synthesis && data.cross_domain_synthesis.length > 10;
  if (hasInsights || hasSynth) {
    const syn = document.createElement('div');
    syn.className = 'council-synthesis';
    let html = '<div class="council-synthesis-label">✦ Emergent Synthesis</div>';
    if (hasSynth) html += `<div class="council-synthesis-text">${escapeHtml(data.cross_domain_synthesis)}</div>`;
    if (hasInsights) {
      html += '<div class="council-emergent-list">';
      data.emergent_insights.forEach(ins => {
        html += `<div class="council-emergent-item"><span class="council-emergent-icon">💡</span><span>${escapeHtml(ins)}</span></div>`;
      });
      html += '</div>';
    }
    syn.innerHTML = html;
    view.appendChild(syn);
  }

  // ── Synergy signals ──
  if (Array.isArray(data.synergy_events) && data.synergy_events.length > 0) {
    const syn = document.createElement('div');
    syn.className = 'council-synergy';
    let html = '<div class="council-synergy-label">⚡ Cross-Domain Synergy</div>';
    data.synergy_events.forEach(e => {
      html += `<div class="council-synergy-item">
        <strong>${escapeHtml(e.agent_a)}</strong> (${escapeHtml(e.domain_a || '')}) ↔
        <strong>${escapeHtml(e.agent_b)}</strong> (${escapeHtml(e.domain_b || '')}):
        ${escapeHtml(e.shared_concept || e.description || '')}
      </div>`;
    });
    syn.innerHTML = html;
    view.appendChild(syn);
  }

  // ── Domain sections ──
  const domainsWrap = document.createElement('div');
  domainsWrap.className = 'council-domains';
  (data.domain_results || []).forEach((dr, di) => {
    const domEl = document.createElement('div');
    domEl.className = 'council-domain';
    const domName = (dr.domain || '').replace(/_/g, ' ');
    const thinkerCount = (dr.thinkers || []).length;

    const hdr = document.createElement('div');
    hdr.className = 'council-domain-header';
    hdr.innerHTML = `
      <span class="council-domain-name">${escapeHtml(domName)}</span>
      <span class="council-domain-count">${thinkerCount} thinker${thinkerCount !== 1 ? 's' : ''}</span>
      <span class="council-domain-chevron">▼</span>`;
    hdr.onclick = () => domEl.classList.toggle('open');
    domEl.appendChild(hdr);

    const body = document.createElement('div');
    body.className = 'council-domain-body';

    // Domain synthesis
    if (dr.synthesis && dr.synthesis.length > 10) {
      const synthEl = document.createElement('div');
      synthEl.className = 'council-domain-synthesis';
      synthEl.textContent = dr.synthesis;
      body.appendChild(synthEl);
    }

    // Thinker cards
    const thinkersWrap = document.createElement('div');
    thinkersWrap.className = 'council-thinkers';
    (dr.thinkers || []).forEach((t, ti) => {
      const card = document.createElement('div');
      card.className = 'council-thinker';
      const initials = t.name.split(' ').map(w => w[0]).join('').slice(0, 2).toUpperCase();
      const preview = (t.content || '').slice(0, 80).replace(/\n/g, ' ') + '…';
      const hdrEl = document.createElement('div');
      hdrEl.className = 'council-thinker-header';
      hdrEl.innerHTML = `
        <div class="council-thinker-avatar">${escapeHtml(initials)}</div>
        <span class="council-thinker-name">${escapeHtml(t.name)}</span>
        <span class="council-thinker-preview">${escapeHtml(preview)}</span>
        <span class="council-thinker-chevron">▼</span>`;
      hdrEl.onclick = () => card.classList.toggle('open');
      card.appendChild(hdrEl);

      const bodyEl = document.createElement('div');
      bodyEl.className = 'council-thinker-body';
      const textEl2 = document.createElement('div');
      textEl2.className = 'council-thinker-text';
      // Render with KaTeX for math inside thinker responses
      try {
        // Quick math pass — protect and render
        let txt = escapeHtml(t.content || '');
        bodyEl.innerHTML = `<div class="council-thinker-text">${txt}</div>`;
      } catch (e) {
        bodyEl.textContent = t.content || '';
      }
      card.appendChild(bodyEl);
      thinkersWrap.appendChild(card);
    });
    body.appendChild(thinkersWrap);

    // Key insights
    const insights = dr.key_insights || [];
    const tensions = dr.key_tensions || [];
    if (insights.length || tensions.length) {
      const insWrap = document.createElement('div');
      insWrap.className = 'council-insights';
      insights.forEach(ins => {
        insWrap.innerHTML += `<div class="council-insight-item"><span class="council-insight-bullet">→</span><span>${escapeHtml(ins)}</span></div>`;
      });
      tensions.forEach(ten => {
        insWrap.innerHTML += `<div class="council-insight-item"><span class="council-insight-bullet" style="color:var(--amber)">⊘</span><span>${escapeHtml(ten)}</span></div>`;
      });
      body.appendChild(insWrap);
    }

    domEl.appendChild(body);
    // Auto-open first domain
    if (di === 0) domEl.classList.add('open');
    domainsWrap.appendChild(domEl);
  });
  view.appendChild(domainsWrap);

  // Insert before textEl so council view comes first
  textEl.parentNode.insertBefore(view, textEl);
  // Hide the raw markdown text (CSS rule also hides it but do it explicitly)
  textEl.style.display = 'none';
  return true;
}

// ── Adaptive rendering ────────────────────────────────────────────────────
function renderAdaptive(textEl, rawText, fmt, meta) {
  if (fmt === 'timeline') {
    renderTimeline(textEl, rawText);
  } else {
    // ── Protect math from marked BEFORE parsing ─────────────────────────────
    // marked converts _ to <em> and \\ to \, destroying LaTeX like p_{ss}.
    // Use ALPHANUMERIC placeholders — HTML comments get escaped by marked v9
    // (html:false default) to &lt;!--...--&gt; making them unrestorable.
    // Alphanumeric tokens pass through marked untouched.
    const mathStore = [];

    let safeText = rawText;

    // 1. Display: $$ ... $$
    safeText = safeText.replace(/\$\$([\s\S]*?)\$\$/g, (_, inner) => {
      mathStore.push({ inner: inner.trim(), display: true });
      return `KXPH${mathStore.length - 1}KX`;
    });
    // 2. Display: \[ ... \]
    safeText = safeText.replace(/\\\[([\s\S]*?)\\\]/g, (_, inner) => {
      mathStore.push({ inner: inner.trim(), display: true });
      return `KXPH${mathStore.length - 1}KX`;
    });
    // 3. Inline: \( ... \)
    safeText = safeText.replace(/\\\(([\s\S]*?)\\\)/g, (_, inner) => {
      mathStore.push({ inner: inner.trim(), display: false });
      return `KXPH${mathStore.length - 1}KX`;
    });
    // 4. Inline: $...$ (not $$, single-line only)
    safeText = safeText.replace(/(?<!\$)\$(?!\$)([^\n$]+?)\$(?!\$)/g, (_, inner) => {
      mathStore.push({ inner: inner.trim(), display: false });
      return `KXPH${mathStore.length - 1}KX`;
    });

    // ── Run marked on math-safe text ─────────────────────────────────────────
    let html = marked.parse(safeText, { html: true });

    // ── Restore math with KaTeX ───────────────────────────────────────────────
    html = html.replace(/KXPH(\d+)KX/g, (_, idx) => {
      const { inner, display } = mathStore[parseInt(idx)];
      try {
        return katex.renderToString(inner, { displayMode: display, throwOnError: false });
      } catch (e) {
        return display ? `<code>$$${inner}$$</code>` : `<code>$${inner}$</code>`;
      }
    });

    textEl.className = `response-text format-${fmt}`;
    textEl.innerHTML = html;
    enhanceCodeBlocks(textEl);
    renderMermaid(textEl);
    renderChart(textEl);
    hardenExternalLinks(textEl);
  }
}

function renderTimeline(textEl, rawText) {
  // Convert numbered list items to visual timeline nodes
  const html = marked.parse(rawText);
  textEl.className = 'response-text';
  const tmp = document.createElement('div');
  tmp.innerHTML = html;
  const ol = tmp.querySelector('ol');
  if (!ol) { textEl.innerHTML = html; return; }

  const wrap = document.createElement('div');
  wrap.className = 'timeline-wrap';
  ol.querySelectorAll('li').forEach(li => {
    const entry = document.createElement('div');
    entry.className = 'timeline-entry';
    // Try to extract a leading year or date (e.g. "1950:", "2012 —")
    const text = li.textContent;
    const dateMatch = text.match(/^(\d{4}(?:s|–\d{4})?)\s*[:\-–—]\s*/);
    if (dateMatch) {
      const dateEl = document.createElement('div');
      dateEl.className = 'timeline-date';
      dateEl.textContent = dateMatch[1];
      const bodyEl = document.createElement('div');
      bodyEl.className = 'timeline-text';
      bodyEl.innerHTML = li.innerHTML.replace(/^\d{4}(?:s|–\d{4})?\s*[:\-–—]\s*/, '');
      entry.appendChild(dateEl);
      entry.appendChild(bodyEl);
    } else {
      const bodyEl = document.createElement('div');
      bodyEl.className = 'timeline-text';
      bodyEl.innerHTML = li.innerHTML;
      entry.appendChild(bodyEl);
    }
    wrap.appendChild(entry);
  });
  // Replace ol with timeline wrap
  tmp.replaceChild(wrap, ol);
  textEl.innerHTML = tmp.innerHTML;
  hardenExternalLinks(textEl);
}

function enhanceCodeBlocks(textEl) {
  textEl.querySelectorAll('pre').forEach(pre => {
    const code = pre.querySelector('code');
    if (!code) return;
    const m = code.className.match(/language-(\w+)/);
    const lang = m ? m[1] : 'code';
    // Mermaid/chart blocks get replaced entirely by their own renderer
    // (renderMermaid/renderChart, called right after this) — a "copy code"
    // header on the source JSON/DSL would be left orphaned above the
    // rendered diagram/chart once the <pre> itself is swapped out.
    if (lang === 'mermaid' || lang === 'chart') return;
    const hdr = document.createElement('div');
    hdr.className = 'code-header';
    hdr.innerHTML = `<span class="code-lang">${escapeHtml(lang)}</span><button class="code-copy">copy</button>`;
    hdr.querySelector('.code-copy').onclick = () => {
      navigator.clipboard.writeText(code.textContent);
      const btn = hdr.querySelector('.code-copy');
      btn.textContent = 'copied'; setTimeout(() => { btn.textContent = 'copy'; }, 1500);
    };
    pre.parentNode.insertBefore(hdr, pre);
    try { hljs.highlightElement(code); } catch(e) {}
  });
}

// ── Durable artifact panel ──────────────────────────────────────────────
// Diagrams and charts previously only lived wherever they scrolled to in the
// chat log. Auto-promoted here the moment they render, so they stay
// addressable ("your artifacts") instead of disappearing into scrollback.
// Scoped to mermaid/chart specifically (not every code block) — those are
// the two types that render as a durable visual worth revisiting; auto-
// promoting every small illustrative snippet would just add noise.
const artifactPanelEl   = document.getElementById('artifactPanel');
const artifactListEl    = document.getElementById('artifactPanelList');
const artifactDetailEl  = document.getElementById('artifactPanelDetail');
const artifactTitleEl   = document.getElementById('artifactPanelTitle');
const artifactBackBtn   = document.getElementById('artifactBackBtn');
const artifactToggleBtn = document.getElementById('artifactToggleBtn');
const artifactCountEl   = document.getElementById('artifactToggleCount');
const artifactPanelCloseBtn = document.getElementById('artifactPanelClose');

let artifactRegistry = [];
let artifactIdSeq = 0;
const ARTIFACT_ICONS = { mermaid: '◈', chart: '📊' };

function registerArtifact(type, title, node, chartConfig) {
  const id = `artifact-${Date.now()}-${artifactIdSeq++}`;
  artifactRegistry.push({
    id, type,
    title: (title || '').trim() || `${type === 'mermaid' ? 'Diagram' : 'Chart'} ${artifactRegistry.length + 1}`,
    html: node.outerHTML,
    chartConfig: chartConfig || null,
    createdAt: Date.now(),
  });
  renderArtifactList();
  updateArtifactBadge();
  return id;
}

function updateArtifactBadge() {
  if (!artifactCountEl) return;
  const n = artifactRegistry.length;
  artifactCountEl.textContent = String(n);
  artifactCountEl.style.display = n > 0 ? 'flex' : 'none';
}

function renderArtifactList() {
  if (!artifactListEl) return;
  if (!artifactRegistry.length) {
    artifactListEl.innerHTML = '<div class="artifact-empty">Diagrams, charts, and code from this session will collect here as you go.</div>';
    return;
  }
  artifactListEl.innerHTML = '';
  [...artifactRegistry].reverse().forEach(a => {
    const card = document.createElement('div');
    card.className = 'artifact-card';
    const time = new Date(a.createdAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    card.innerHTML = `
      <div class="artifact-card-top">
        <span class="artifact-card-icon">${ARTIFACT_ICONS[a.type] || '◆'}</span>
        <span class="artifact-card-title">${escapeHtml(a.title)}</span>
      </div>
      <div class="artifact-card-meta">${escapeHtml(a.type)} · ${time}</div>`;
    card.addEventListener('click', () => openArtifactDetail(a.id));
    artifactListEl.appendChild(card);
  });
}

function openArtifactDetail(id) {
  const a = artifactRegistry.find(x => x.id === id);
  if (!a || !artifactListEl || !artifactDetailEl) return;
  artifactListEl.style.display = 'none';
  artifactDetailEl.style.display = 'block';
  artifactDetailEl.innerHTML = a.html;
  if (artifactBackBtn) artifactBackBtn.style.display = 'inline';
  if (artifactTitleEl) artifactTitleEl.textContent = a.title.toUpperCase();
  // Canvas content isn't captured by outerHTML — re-instantiate Chart.js
  // against the cloned (empty) canvas using the config saved at render time.
  if (a.type === 'chart' && a.chartConfig) {
    const canvas = artifactDetailEl.querySelector('canvas');
    if (canvas) { try { new Chart(canvas, a.chartConfig); } catch (e) {} }
  }
  window.location.hash = `artifact/${id}`;
}

function closeArtifactDetail() {
  if (!artifactListEl || !artifactDetailEl) return;
  artifactListEl.style.display = 'block';
  artifactDetailEl.style.display = 'none';
  if (artifactBackBtn) artifactBackBtn.style.display = 'none';
  if (artifactTitleEl) artifactTitleEl.textContent = 'ARTIFACTS';
  history.replaceState(null, '', window.location.pathname);
}

artifactToggleBtn?.addEventListener('click', () => {
  if (!artifactPanelEl) return;
  const nowOpen = artifactPanelEl.classList.toggle('open');
  if (nowOpen) openModalA11y(artifactPanelEl, artifactPanelEl.querySelector('.artifact-card, .artifact-panel-header button'));
  else closeModalA11y(artifactPanelEl);
});
artifactPanelCloseBtn?.addEventListener('click', () => {
  if (!artifactPanelEl?.classList.contains('open')) return;
  artifactPanelEl.classList.remove('open');
  closeModalA11y(artifactPanelEl);
});
artifactBackBtn?.addEventListener('click', closeArtifactDetail);

function renderMermaid(textEl) {
  textEl.querySelectorAll('.language-mermaid').forEach(async el => {
    const source = el.textContent;
    const diagId = 'diag-' + Date.now() + '-' + Math.floor(Math.random() * 1e6);
    try {
      const svg = await mermaid.render(diagId, source);
      const w = document.createElement('div');
      w.className = 'mermaid';
      w.innerHTML = svg.svg;
      el.parentNode?.replaceWith(w);
      // graph/flowchart are always followed by a direction code (TD/LR/RL/BT)
      // on the same line, not a title — strip that too, or every such
      // diagram's "title" ends up being literally "TD".
      const firstLine = source.trim().split('\n')[0]
        .replace(/^(graph|flowchart)\s+(TD|TB|BT|RL|LR)\b\s*/i, '')
        .replace(/^(graph|flowchart|sequenceDiagram|classDiagram|stateDiagram|erDiagram|gantt|pie)\s*/i, '')
        .trim();
      registerArtifact('mermaid', firstLine, w);
    } catch (e) {
      // Previously silent — a real Mermaid parse error left the raw,
      // unrendered ```mermaid source sitting on screen with zero indication
      // anything had gone wrong. Show what actually happened instead.
      const errWrap = document.createElement('div');
      errWrap.className = 'diagram-error';
      errWrap.innerHTML = `<div class="diagram-error-title">⚠ Diagram couldn't be rendered</div>
        <div class="diagram-error-detail">${escapeHtml(String(e.message || e).split('\n')[0])}</div>
        <details><summary>source</summary><pre>${escapeHtml(source)}</pre></details>`;
      el.parentNode?.replaceWith(errWrap);
      // mermaid.render() leaves its own error SVG behind in a div it creates
      // directly on document.body (id "d" + the diagram id) even though the
      // promise it returns rejects — clean up that leak, or a second, uglier
      // "bomb" error graphic shows up floating at the bottom of the page.
      document.getElementById('d' + diagId)?.remove();
    }
  });
}

// Comparative/numeric data as an actual chart, not just diagram syntax.
// Mirrors renderMermaid(): the model emits a ```chart fenced block with a
// small JSON DSL ({type, title?, labels, datasets}) that maps directly onto
// Chart.js's own data shape, so there's no separate grammar to teach it.
const CHART_PALETTE = ['--accent', '--purple', '--green', '--amber', '--red'];

function _chartColor(varName, alpha) {
  const raw = getComputedStyle(document.documentElement).getPropertyValue(varName).trim() || '#5aa7ff';
  if (alpha === undefined) return raw;
  // raw is a hex color from :root — expand to rgba for fills
  const hex = raw.replace('#', '');
  const bigint = parseInt(hex.length === 3 ? hex.split('').map(c => c + c).join('') : hex, 16);
  const r = (bigint >> 16) & 255, g = (bigint >> 8) & 255, b = bigint & 255;
  return `rgba(${r},${g},${b},${alpha})`;
}

function renderChart(textEl) {
  textEl.querySelectorAll('.language-chart').forEach(el => {
    let spec;
    try {
      spec = JSON.parse(el.textContent);
    } catch (e) {
      return; // leave the raw code block visible rather than showing a broken chart
    }
    if (!spec || !Array.isArray(spec.labels) || !Array.isArray(spec.datasets)) return;

    const wrap = document.createElement('div');
    wrap.className = 'chart-wrap';
    if (spec.title) {
      const title = document.createElement('div');
      title.className = 'chart-title';
      title.textContent = spec.title;
      wrap.appendChild(title);
    }
    const canvas = document.createElement('canvas');
    wrap.appendChild(canvas);
    el.parentNode?.replaceWith(wrap);

    const textColor = _chartColor('--text-dim');
    const gridColor = _chartColor('--line');
    const datasets = spec.datasets.map((ds, i) => {
      const varName = CHART_PALETTE[i % CHART_PALETTE.length];
      return {
        label: ds.label || `Series ${i + 1}`,
        data: ds.data || [],
        borderColor: _chartColor(varName),
        backgroundColor: _chartColor(varName, 0.35),
        borderWidth: 1.5,
        tension: 0.3,
      };
    });

    const chartConfig = {
      type: ['bar', 'line', 'scatter', 'pie', 'doughnut', 'radar'].includes(spec.type) ? spec.type : 'bar',
      data: { labels: spec.labels, datasets },
      options: {
        responsive: true,
        plugins: { legend: { display: datasets.length > 1, labels: { color: textColor, font: { size: 11 } } } },
        scales: ['pie', 'doughnut', 'radar'].includes(spec.type) ? {} : {
          x: { ticks: { color: textColor, font: { size: 10.5 } }, grid: { color: gridColor } },
          y: { ticks: { color: textColor, font: { size: 10.5 } }, grid: { color: gridColor } },
        },
      },
    };

    try {
      new Chart(canvas, chartConfig);
      registerArtifact('chart', spec.title, wrap, chartConfig);
    } catch (e) {
      wrap.innerHTML = '<div style="color:var(--text-ghost);font-size:11px">Chart render failed.</div>';
    }
  });
}

// ── Semantic collapse ─────────────────────────────────────────────────────
function semanticCollapse(textEl, wordCount) {
  const full = textEl.innerHTML;
  // Show approx first 200 words worth of HTML
  const words = textEl.textContent.split(/\s+/);
  if (words.length <= 220) return;

  // Find a good truncation point (paragraph boundary)
  const paragraphs = textEl.querySelectorAll('p, li, h2, h3');
  let cutoff = null;
  let seen = 0;
  for (const p of paragraphs) {
    seen += p.textContent.split(/\s+/).length;
    if (seen >= 180) { cutoff = p; break; }
  }

  if (!cutoff) return;
  // Hide everything after cutoff
  let hiding = false;
  const hiddenEls = [];
  for (const child of Array.from(textEl.children)) {
    if (child === cutoff) { hiding = true; continue; }
    if (hiding) { child.style.display = 'none'; hiddenEls.push(child); }
  }
  if (!hiddenEls.length) return;

  const toggle = document.createElement('span');
  toggle.className = 'collapse-toggle';
  toggle.textContent = `↓ Show full response (${wordCount}w)`;
  let expanded = false;
  toggle.onclick = () => {
    expanded = !expanded;
    hiddenEls.forEach(el => { el.style.display = expanded ? '' : 'none'; });
    toggle.textContent = expanded ? '↑ Collapse' : `↓ Show full response (${wordCount}w)`;
  };
  textEl.appendChild(toggle);
}

// ── Reasoning trace (collapsed think steps) ───────────────────────────────
// ── Response footer — one quiet line, one expandable body ────────────────
// Previously three separate stacked elements per message (reasoning trace,
// methodology trace, grounding badge), each with its own header and some
// with their own border/background — "box inside a box." One footer now:
// a single dim text line (no border, no background — matches the research
// pattern of keeping trace/citation metadata "quiet," not competing with
// the answer), click to reveal everything in one combined body.
function _buildMethodologyBodyHtml(meta) {
  const chunks = meta.chunks || 0;
  const mems   = meta.memories || 0;
  const srcs   = (meta.linked_sources || meta.sources || []).length;
  const clusters = normalizeSources(meta.linked_sources || meta.response_sources || meta.source_clusters || meta.sources || []);
  const diagnostics = meta.retrieval_diagnostics || {};
  const validation = meta.claim_validation || {};
  const summary = validation.summary || {};
  const coverage = meta.citation_coverage || validation.paragraph_coverage || {};
  const coverageSummary = coverage.summary || {};
  const kindCounts = diagnostics.kind_counts || {};
  const noteHtml = (diagnostics.notes || []).map((note) => `<div>${escapeHtml(note)}</div>`).join('');
  const sourceHtml = clusters.slice(0, 4).map((src) => {
    const label = `${escapeHtml(src.title)}${src.year ? ` (${escapeHtml(src.year)})` : ''}`;
    const count = Number(src.count || src.chunk_count || 0);
    const suffix = count ? ` · ${count} chunk${count === 1 ? '' : 's'}` : '';
    return src.url
      ? `<div><span class="trace-dot web"></span><a class="methodology-source-link" href="${escapeHtml(src.url)}">${label}</a>${suffix}</div>`
      : `<div><span class="trace-dot kb"></span>${label}${suffix}</div>`;
  }).join('');
  const claimHtml = (validation.claims || []).slice(0, 4).map((claim) => {
    const refs = Array.isArray(claim.citation_indices) && claim.citation_indices.length
      ? ` [${claim.citation_indices.join(', ')}]`
      : '';
    const calibrated = Number.isFinite(Number(claim.calibrated_confidence))
      ? ` · calibrated ${(Number(claim.calibrated_confidence) * 100).toFixed(0)}%`
      : '';
    const span = Array.isArray(claim.supporting_spans) && claim.supporting_spans.length ? claim.supporting_spans[0] : null;
    const spanHtml = span
      ? `<div class="methodology-excerpt">${span.citation_index ? `<span class="methodology-status supported">[${escapeHtml(String(span.citation_index))}]</span>` : ''}${escapeHtml(span.excerpt || '')}${span.title ? `<div>${escapeHtml(span.title)}</div>` : ''}</div>`
      : '';
    const calibrationHtml = calibrated ? `<div class="methodology-excerpt">${escapeHtml(calibrated)}</div>` : '';
    return `<div class="methodology-claim"><span class="methodology-status ${escapeHtml(claim.status || 'unverified')}">${escapeHtml(claim.status || 'unverified')}</span>${escapeHtml(claim.claim || '')}${escapeHtml(refs)}${calibrationHtml}${spanHtml}</div>`;
  }).join('');
  const coverageHtml = (coverage.paragraphs || []).slice(0, 5).map((para) => {
    const refs = Array.isArray(para.inline_citations) && para.inline_citations.length
      ? ` [${para.inline_citations.join(', ')}]`
      : '';
    const status = para.status === 'cited' ? 'supported' : (para.status === 'needs_citation' ? 'unverified' : 'weak');
    const label = para.status === 'needs_citation'
      ? 'needs citation'
      : (para.needs_citation ? 'factual' : 'context');
    return `<div class="methodology-claim"><span class="methodology-status ${escapeHtml(status)}">${escapeHtml(label)}</span>${escapeHtml(para.excerpt || '')}${escapeHtml(refs)}</div>`;
  }).join('');

  return `
      <div><span class="trace-dot web"></span> retrieval: ${diagnostics.chunks ?? chunks} kept · ${diagnostics.linked_sources ?? srcs} clickable · ${diagnostics.clustered_sources ?? clusters.length} clustered</div>
      <div><span class="trace-dot kb"></span> local context: ${(kindCounts.internal || 0)} internal chunks retained</div>
      <div><span class="trace-dot mem"></span> episodic memory: ${mems} relevant EDUs</div>
      ${noteHtml ? `<div class="methodology-block">${noteHtml}</div>` : ''}
      ${sourceHtml ? `<div class="methodology-block"><div class="methodology-label">Top Evidence</div><div class="methodology-list">${sourceHtml}</div></div>` : ''}
      ${summary.total_claims ? `<div class="methodology-block"><div class="methodology-label">Claim Audit</div><div>${summary.supported || 0} supported · ${summary.weak || 0} weak · ${summary.unverified || 0} unverified</div><div class="methodology-list">${claimHtml}</div></div>` : ''}
      ${coverageSummary.total_paragraphs ? `<div class="methodology-block"><div class="methodology-label">Citation Coverage</div><div>${coverageSummary.cited_factual_paragraphs || 0}/${coverageSummary.factual_paragraphs || 0} factual paragraphs cited · ${coverageSummary.uncited_factual_paragraphs || 0} missing</div><div class="methodology-list">${coverageHtml}</div></div>` : ''}`;
}

function addResponseFooter(responseRow, meta = {}, snapshot = lastThinkingSnapshot) {
  const saved = (snapshot?.steps || []).map(normalizeThinkingStep).filter(Boolean);
  const elapsedMs = snapshot?.elapsedMs || 0;
  const hasMethodology = !!(meta.tier === 'deep_research' || meta.claim_validation?.summary?.total_claims);
  if (!saved.length && !hasMethodology) return;

  const traceBuckets = {};
  saved.forEach((s, i) => {
    const k = classifyStep(s);
    if (!traceBuckets[k]) traceBuckets[k] = [];
    traceBuckets[k].push({ step: s, idx: i });
  });
  const traceGroups = [...TRACE_GROUPS, TRACE_OTHER].filter(g => traceBuckets[g.key]);
  const traceSummary = traceGroups.length
    ? summarizeTrace(traceGroups, traceBuckets, elapsedMs)
    : (saved.length ? `${saved.length} step${saved.length === 1 ? '' : 's'}${elapsedMs ? ` · ${(elapsedMs / 1000).toFixed(1)}s` : ''}` : '');

  // Grounding check — same logic as before, now folded into the one line
  // instead of a separate bordered badge.
  const chunks = Number(meta.chunks || 0);
  const mems = Number(meta.memories || 0);
  const validation = meta.claim_validation || {};
  const coverage = meta.citation_coverage || validation.paragraph_coverage || {};
  const covSummary = coverage.summary || {};
  const factual = Number(covSummary.factual_paragraphs || 0);
  const cited = Number(covSummary.cited_factual_paragraphs || 0);
  const ungrounded = factual > 0 && cited === 0 && (chunks > 0 || mems > 0);

  const summaryParts = [];
  if (traceSummary) summaryParts.push(traceSummary);
  if (ungrounded) summaryParts.push('retrieved but uncited — general knowledge, not your notes');
  const summaryLine = summaryParts.join(' · ') || 'trace';

  const footer = document.createElement('div');
  footer.className = 'response-footer' + (ungrounded ? ' ungrounded' : '');
  const stepsHtml = saved.map((s, idx) =>
    `<div>${idx + 1}. ${s.icon ? escapeHtml(s.icon) + ' ' : ''}${escapeHtml(s.label)}${s.detail ? '  ·  ' + escapeHtml(s.detail) : ''}${s.ms ? '  ' + s.ms + 'ms' : ''}</div>`
  ).join('');
  const methodologyHtml = hasMethodology ? _buildMethodologyBodyHtml(meta) : '';

  footer.innerHTML = `
    <div class="response-footer-summary"><span class="response-footer-icon">${ungrounded ? '◌' : '↯'}</span>${escapeHtml(summaryLine)}</div>
    <div class="response-footer-body">${stepsHtml}${methodologyHtml}</div>`;
  footer.querySelector('.response-footer-summary').addEventListener('click', () => footer.classList.toggle('open'));
  responseRow.querySelector('.response-content').appendChild(footer);
  hardenExternalLinks(footer);
}

// ── Action bar ────────────────────────────────────────────────────────────
function addActionBar(responseRow, rawText, meta, sid) {
  const bar = document.createElement('div');
  bar.className = 'action-bar';

  const mkBtn = (label, icon, fn, title) => {
    const b = document.createElement('button');
    b.className = 'action-btn';
    b.title = title || label;
    b.innerHTML = `${icon} ${label}`;
    b.onclick = fn;
    return b;
  };

  // Copy markdown
  bar.appendChild(mkBtn('copy', '⎘', () => {
    navigator.clipboard.writeText(rawText);
    const b = bar.querySelector('[title="copy"]') || bar.firstChild;
    const orig = b.innerHTML; b.innerHTML = '⎘ copied'; setTimeout(() => { b.innerHTML = orig; }, 1500);
  }, 'copy'));

  // Save to Obsidian
  bar.appendChild(mkBtn('obsidian', '◈', async () => {
    const title = rawText.split('\n')[0].replace(/^#+\s*/, '').substring(0, 60) || 'Jarvis note';
    const form = new FormData();
    form.append('title', title);
    form.append('content', rawText);
    try {
      const r = await fetch('/obsidian/save', { method: 'POST', body: form });
      const d = await r.json();
      setStatus(d.saved ? 'saved to Obsidian' : 'save failed', false);
      setTimeout(() => setStatus('ready', false), 2500);
    } catch(e) { setStatus('obsidian not configured', false); setTimeout(() => setStatus('ready', false), 2000); }
  }, 'save to Obsidian'));

  // Export session
  bar.appendChild(mkBtn('export', '↓', () => {
    window.location.href = `/export/md?session_id=${encodeURIComponent(sid)}`;
  }, 'export session'));

  // Divider
  const div = document.createElement('span'); div.className = 'action-divider'; bar.appendChild(div);

  // Rate up/down — sends feedback over WS so user profile learns
  const up = document.createElement('button');
  up.className = 'rating-btn'; up.textContent = '↑'; up.title = 'helpful';
  up.onclick = () => {
    up.classList.toggle('rated-up');
    down.classList.remove('rated-down');
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'rate', rating: up.classList.contains('rated-up') ? 1 : 0 }));
    }
  };
  const down = document.createElement('button');
  down.className = 'rating-btn'; down.textContent = '↓'; down.title = 'not helpful';
  down.onclick = () => {
    down.classList.toggle('rated-down');
    up.classList.remove('rated-up');
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'rate', rating: down.classList.contains('rated-down') ? -1 : 0 }));
    }
  };
  bar.appendChild(up); bar.appendChild(down);

  responseRow.querySelector('.response-content').appendChild(bar);
}

// ── Citation popovers ─────────────────────────────────────────────────────
function addCitationPopovers(textEl, sources) {
  textEl.querySelectorAll('sup.citation').forEach(sup => {
    const idx = parseInt(sup.getAttribute('data-idx') || sup.textContent) - 1;
    const src = sources[idx];
    if (!src) return;

    const showCard = () => {
      const title = src.title || '';
      citCardTitle.textContent = src.kind === 'internal' ? `Internal note: ${title}` : title;
      citCardYear.textContent  = src.year  || '';
      if (src.url) {
        citCardLink.href = src.url;
        citCardLink.rel = 'noreferrer noopener';
        citCardLink.target = '_blank';
        citCardLink.style.display = '';
      } else {
        citCardLink.style.display = 'none';
      }
      const rect = sup.getBoundingClientRect();
      citationCard.style.left = Math.min(rect.left, window.innerWidth - 360) + 'px';
      citationCard.style.top  = (rect.bottom + 6 + window.scrollY) + 'px';
      citationCard.classList.add('visible');
    };
    const hideCard = () => citationCard.classList.remove('visible');

    sup.setAttribute('tabindex', '0');
    sup.setAttribute('role', 'button');
    sup.setAttribute('aria-label', `Open citation ${idx + 1}`);
    sup.addEventListener('mouseenter', showCard);
    sup.addEventListener('mouseleave', hideCard);
    sup.addEventListener('focus', showCard);
    sup.addEventListener('blur', hideCard);
    sup.addEventListener('click', (e) => {
      e.preventDefault();
      if (citationCard.classList.contains('visible')) hideCard();
      else showCard();
    });
  });
}

// ── Follow-up chips (P7: anchored below last response) ───────────────────
function addFollowUpChips(items) {
  if (!items || !items.length) return;
  // Remove any existing chips first
  messagesEl.querySelectorAll('.follow-up-chips, .follow-up-chips-inline').forEach(el => el.remove());

  const row = document.createElement('div');
  row.className = 'follow-up-chips-inline';
  items.forEach(q => {
    const chip = document.createElement('button');
    chip.className = 'follow-up-chip';
    chip.textContent = q;
    chip.title = q;
    chip.onclick = () => {
      row.remove();
      sendQuery(q);
    };
    row.appendChild(chip);
  });

  // Attach below last response's content, not at bottom of messagesEl
  const lastResp = getLastResponseRow();
  if (lastResp) {
    const content = lastResp.querySelector('.response-content');
    if (content) {
      content.appendChild(row);
      messagesEl.scrollTop = messagesEl.scrollHeight;
      return;
    }
  }
  // fallback
  messagesEl.appendChild(row);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function appendMedia(data) {
  const allMediaRows = messagesEl.querySelectorAll('.message.response');
  let responseRow = allMediaRows.length > 0 ? allMediaRows[allMediaRows.length - 1] : null;
  if (!responseRow) {
    responseRow = createResponseRow();
  }

  const kind = String(data.kind || data.media_type || data.mediaType || data.type || 'media').toUpperCase();
  const mediaEl = document.createElement('div');
  mediaEl.className = 'media-item';

  const title = document.createElement('div');
  title.className = 'media-title';
  title.textContent = kind;
  mediaEl.appendChild(title);

  const link = document.createElement('a');
  link.className = 'media-link';
  const mediaUrl = data.url || data.href || '';
  link.href = mediaUrl || '#';
  link.target = '_blank';
  link.rel = 'noreferrer noopener';
  link.textContent = data.title || mediaUrl || 'open media';
  if (!mediaUrl) {
    link.removeAttribute('href');
    link.style.cursor = 'default';
    link.addEventListener('click', (e) => e.preventDefault());
  }
  mediaEl.appendChild(link);
  const metaBits = [];
  if (data.tier) metaBits.push((data.tier || '').replace('_', ' '));
  if (data.intent) metaBits.push(data.intent);
  if (data.source) metaBits.push(data.source);
  if (data.detail) metaBits.push(data.detail);
  if (metaBits.length) {
    const metaEl = document.createElement('div');
    metaEl.className = 'media-meta';
    metaEl.textContent = metaBits.join(' · ');
    mediaEl.appendChild(metaEl);
  }

  responseRow.querySelector('.response-content').appendChild(mediaEl);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function showError(text) {
  const pendingRow = getLastResponseRow();
  cleanupTransientPanels();
  const reusePendingRow = pendingRow && pendingRow.classList.contains('pending-response');
  const row = reusePendingRow ? pendingRow : document.createElement('div');
  row.className = 'message response';
  row.classList.remove('pending-response');

  let content = row.querySelector('.response-content');
  if (!content) {
    content = document.createElement('div');
    content.className = 'response-content';
    row.appendChild(content);
  }
  content.innerHTML = '';

  const textEl = document.createElement('div');
  textEl.className = 'response-text';
  textEl.style.color = 'var(--amber)';
  textEl.textContent = 'Error: ' + text;

  content.appendChild(textEl);
  if (!reusePendingRow) messagesEl.appendChild(row);
  messagesEl.scrollTop = messagesEl.scrollHeight;

  setStatus('ready', false);
}

// Send query (queue if a response is already streaming)
function sendQuery(text) {
  if (!text.trim()) return;
  if (isThinking) {
    pendingQueries.push(text);
    setStatus(`queued (${pendingQueries.length})`, false);
    return;
  }
  dispatchQuery(text);
}

function dispatchQuery(text) {
  if (!text.trim()) return;

  // Add user message
  const userRow = document.createElement('div');
  userRow.className = 'message user';

  const bubble = document.createElement('div');
  bubble.className = 'user-bubble';
  const MSG_PREVIEW = 280;
  if (text.length > MSG_PREVIEW) {
    const preview = document.createElement('span');
    preview.textContent = text.slice(0, MSG_PREVIEW) + '…';
    const toggle = document.createElement('button');
    toggle.style.cssText = 'background:none;border:none;color:var(--text-ghost);font-size:11px;cursor:pointer;margin-left:4px;padding:0';
    toggle.textContent = 'show more';
    let expanded = false;
    toggle.onclick = () => {
      expanded = !expanded;
      preview.textContent = expanded ? text : text.slice(0, MSG_PREVIEW) + '…';
      toggle.textContent = expanded ? 'show less' : 'show more';
    };
    bubble.appendChild(preview);
    bubble.appendChild(toggle);
  } else {
    bubble.innerHTML = escapeHtml(text);
  }

  const time = document.createElement('div');
  time.className = 'user-time';
  time.textContent = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

  userRow.appendChild(bubble);
  userRow.appendChild(time);
  messagesEl.appendChild(userRow);

  const responseRow = createPendingResponseRow();
  const responseContent = responseRow.querySelector('.response-content');

  // Add thinking panel
  const thinkingPanel = document.createElement('div');
  thinkingPanel.className = 'thinking-panel';
  thinkingPanel.setAttribute('role', 'status');
  thinkingPanel.setAttribute('aria-live', 'polite');
  thinkingPanel.setAttribute('aria-label', 'Live reasoning trajectory');
  thinkingPanel.innerHTML = '<span style="color: var(--text-ghost);">preparing...</span>';
  responseContent.appendChild(thinkingPanel);
  currentThinkingPanel = thinkingPanel;
  const multiAgentTrail = document.createElement('div');
  multiAgentTrail.className = 'multi-agent-trail';
  multiAgentTrail.setAttribute('aria-live', 'polite');
  multiAgentTrail.setAttribute('aria-label', 'Agentic highlights');
  const trailLabel = document.createElement('div');
  trailLabel.className = 'multi-agent-label';
  trailLabel.textContent = 'Agentic highlights';
  multiAgentTrail.appendChild(trailLabel);
  const trailSteps = document.createElement('div');
  trailSteps.className = 'multi-agent-steps';
  multiAgentTrail.appendChild(trailSteps);
  responseContent.appendChild(multiAgentTrail);
  currentMultiTrailSteps = trailSteps;
  currentMultiTrailContainer = multiAgentTrail;
  currentMultiTrailLabel = trailLabel;
  updateMultiAgentLabel();

  messagesEl.scrollTop = messagesEl.scrollHeight;
  queryInput.value = '';

  // Send via WebSocket
  lastQuery = text;
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({
      type: 'query',
      text: text,
      image_b64: null,
      depth: currentDepth,
      autonomy: currentAutonomy,
    }));
  }
}

function sendQueryBtn() {
  let text = queryInput.value.trim();
  if (!text && activeMode.cmd) {
    // Command-only modes (bench, finetune, meeting) need no topic
    text = activeMode.cmd;
  }
  if (!text) return;
  // Auto-prepend active mode command if user didn't type it manually
  if (activeMode.cmd && !text.startsWith('!')) {
    text = activeMode.cmd + ' ' + text;
  }
  sendQuery(text);
}

// ── Command palette (P3) ──────────────────────────────────────────────────
const CMD_MODES = [
  { icon: '💬', label: 'Chat',     desc: 'Normal conversation with RAG context',                     cmd: '',           ph: 'Ask anything...' },
  { icon: '🏛️', label: 'Council',  desc: '52 thinkers deliberate hierarchically (~22 calls)',         cmd: '!council',   ph: 'What should the council debate?' },
  { icon: '⚔️', label: 'Debate',   desc: '4-agent structured debate · Pragmatist · Idealist · Devil\'s Advocate', cmd: '!debate', ph: 'Topic to debate…' },
  { icon: '🔮', label: 'Predict',  desc: 'Research sweep → Bull/Bear/Bayesian → weighted forecast',   cmd: '!predict',   ph: 'What to forecast?' },
  { icon: '⚙️', label: 'Workflow', desc: 'Agentic pipeline: research → architect → code → review',   cmd: '!workflow',  ph: 'Task to build…' },
  { icon: '📊', label: 'Eval',     desc: 'PromptFoo-style benchmark across all LLM providers',        cmd: '!eval',      ph: 'Suite name (optional)' },
  { icon: '⚡', label: 'Bench',    desc: 'Latency, memory and throughput profiling',                  cmd: '!bench',     ph: 'Press send to benchmark' },
  { icon: '🧠', label: 'Finetune', desc: 'MLX LoRA fine-tune on your conversation history',           cmd: '!finetune',  ph: 'Press send to start fine-tune' },
  { icon: '📋', label: 'Meeting',  desc: 'Transcribe and summarise meeting audio',                    cmd: '!meeting',   ph: 'Press send to scan meetings' },
];

const AGENTIC_MODES = new Set(['!council','!debate','!predict','!workflow']);

// ── Accessible modal helpers: focus-trap + return-focus ──────────────────
// Applied to every dialog-role container (command palette, shortcuts,
// agent workspace, artifact panel, session sidebar) — previously none of
// them trapped Tab inside themselves or returned focus to whatever
// triggered them once closed. Shared here since app.js loads first and
// agent-panel.js (a separate file, sharing this global scope) needs it too.
let _lastFocusedBeforeModal = null;

function trapFocusKeydown(e, container) {
  if (e.key !== 'Tab' || !container) return;
  const focusable = container.querySelectorAll(
    'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'
  );
  if (!focusable.length) return;
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  if (e.shiftKey && document.activeElement === first) {
    e.preventDefault(); last.focus();
  } else if (!e.shiftKey && document.activeElement === last) {
    e.preventDefault(); first.focus();
  }
}

function openModalA11y(container, focusTarget) {
  if (!container) return;
  _lastFocusedBeforeModal = document.activeElement;
  if (!container._focusTrapHandler) {
    container._focusTrapHandler = (e) => trapFocusKeydown(e, container);
    container.addEventListener('keydown', container._focusTrapHandler);
  }
  setTimeout(() => (focusTarget || container).focus?.(), 30);
}

function closeModalA11y(container) {
  if (container?._focusTrapHandler) {
    container.removeEventListener('keydown', container._focusTrapHandler);
    container._focusTrapHandler = null;
  }
  _lastFocusedBeforeModal?.focus?.();
  _lastFocusedBeforeModal = null;
}

let cmdSelectedIdx = 0;
let cmdFilteredItems = [];

function openCommandPalette() {
  if (!cmdOverlayEl || !cmdInputEl) return;
  cmdOverlayEl.classList.add('open');
  cmdInputEl.value = '';
  renderCmdItems('');
  openModalA11y(cmdOverlayEl, cmdInputEl);
}

function closeCommandPalette() {
  if (!cmdOverlayEl?.classList.contains('open')) return;
  cmdOverlayEl.classList.remove('open');
  closeModalA11y(cmdOverlayEl);
}

function renderCmdItems(query) {
  if (!cmdItemsEl) return;
  const q = query.trim().toLowerCase();

  const modes = CMD_MODES.filter(m =>
    !q || m.label.toLowerCase().includes(q) || m.desc.toLowerCase().includes(q) || m.cmd.includes(q)
  );

  cmdFilteredItems = [...modes];
  cmdSelectedIdx = 0;
  cmdItemsEl.innerHTML = '';

  if (modes.length) {
    const sec = document.createElement('div');
    sec.className = 'cmd-section-label';
    sec.textContent = q ? 'Modes' : 'All Modes';
    cmdItemsEl.appendChild(sec);
    modes.forEach((m, i) => {
      const el = document.createElement('div');
      el.className = 'cmd-item' + (i === 0 ? ' cmd-selected' : '');
      el.dataset.idx = i;
      const badge = m.cmd ? `<span class="cmd-item-badge">${escapeHtml(m.cmd)}</span>` : '';
      el.innerHTML = `
        <span class="cmd-item-icon">${m.icon}</span>
        <div class="cmd-item-body">
          <div class="cmd-item-label">${escapeHtml(m.label)}</div>
          <div class="cmd-item-desc">${escapeHtml(m.desc)}</div>
        </div>
        ${badge}`;
      el.addEventListener('mouseenter', () => selectCmdItem(i));
      el.addEventListener('click', () => executeCmdItem(i));
      cmdItemsEl.appendChild(el);
    });
  }

  if (!q && modes.length === 0) {
    cmdItemsEl.innerHTML = '<div style="padding:16px;color:var(--text-ghost);font-size:12px;text-align:center">No matching commands</div>';
  }
}

function selectCmdItem(idx) {
  cmdSelectedIdx = idx;
  cmdItemsEl.querySelectorAll('.cmd-item').forEach((el, i) => {
    el.classList.toggle('cmd-selected', i === idx);
  });
}

function executeCmdItem(idx) {
  const item = cmdFilteredItems[idx];
  if (!item) return;
  closeCommandPalette();
  if ('cmd' in item) {
    // It's a mode
    setActiveMode(item);
    queryInput.focus();
  }
}

function setActiveMode(m) {
  activeMode = { cmd: m.cmd || '', ph: m.ph || 'Ask anything...' };
  queryInput.placeholder = activeMode.ph;
  // Update mode badge (replaces the old always-visible mode-bar highlight)
  if (modeBadgeIconEl)  modeBadgeIconEl.textContent  = m.icon  || '💬';
  if (modeBadgeLabelEl) modeBadgeLabelEl.textContent = m.label || 'Chat';
  // Show autonomy row for agentic modes
  if (autonomyRowEl) {
    autonomyRowEl.classList.toggle('visible', AGENTIC_MODES.has(m.cmd));
  }
}

// Keyboard navigation inside palette
cmdInputEl?.addEventListener('input', () => renderCmdItems(cmdInputEl.value));
cmdInputEl?.addEventListener('keydown', (e) => {
  if (e.key === 'ArrowDown') {
    e.preventDefault();
    selectCmdItem(Math.min(cmdSelectedIdx + 1, cmdFilteredItems.length - 1));
  } else if (e.key === 'ArrowUp') {
    e.preventDefault();
    selectCmdItem(Math.max(cmdSelectedIdx - 1, 0));
  } else if (e.key === 'Enter') {
    e.preventDefault();
    executeCmdItem(cmdSelectedIdx);
  } else if (e.key === 'Escape') {
    closeCommandPalette();
  }
});
cmdOverlayEl?.addEventListener('click', (e) => {
  if (e.target === cmdOverlayEl) closeCommandPalette();
});

// ── Mode badge logic ──────────────────────────────────────────────────────
// Replaces the old always-visible 9-button mode bar. The full mode list
// still lives in one place (CMD_MODES, feeding the command palette); the
// badge is just a compact "what's active + click to change it" affordance.
const modeBadgeEl      = document.getElementById('modeBadge');
const modeBadgeIconEl  = document.getElementById('modeBadgeIcon');
const modeBadgeLabelEl = document.getElementById('modeBadgeLabel');
let activeMode = { cmd: '', ph: 'Ask anything... (paste URL or image)' };

modeBadgeEl?.addEventListener('click', () => openCommandPalette());

// Auto-sync the badge when the user manually types a !command
queryInput.addEventListener('input', () => {
  const val = queryInput.value.trimStart();
  const match = val.match(/^(!\w+)/);
  const typed = match ? match[1] : '';
  const found = CMD_MODES.find(m => m.cmd === typed) || (typed === '' ? CMD_MODES[0] : null);
  if (found) setActiveMode(found);
});

// Keyboard shortcuts
queryInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') {
    if (e.metaKey || e.ctrlKey) {
      sendQueryBtn();
      e.preventDefault();
    }
  }
});

// Auto-resize textarea
queryInput.addEventListener('input', () => {
  queryInput.style.height = 'auto';
  queryInput.style.height = Math.min(queryInput.scrollHeight, 120) + 'px';
});

// Typing-time prefetch (REFACTOR_PLAN.md step 03): once the input is >=9
// words and idle for 300ms, fire retrieval on it in the background so it
// may already be done by the time Enter is pressed. Debounced, not sent on
// every keystroke; only re-sent if the text actually changed since last time.
// 9 words, not 4: inference/router.py's classify_tier() force-classifies
// anything <=8 words as REFLEX before it even checks for explanatory intent,
// so a shorter partial reliably gets a different tier than the eventual
// longer query and the reuse check at query time rejects it (measured this
// directly -- a 6-word partial classified REFLEX while the 9-word full
// query classified COGNITION, a guaranteed miss).
let prefetchDebounceTimer = null;
let lastPrefetchedText = '';
queryInput.addEventListener('input', () => {
  clearTimeout(prefetchDebounceTimer);
  prefetchDebounceTimer = setTimeout(() => {
    const text = queryInput.value.trim();
    if (text.split(/\s+/).filter(Boolean).length >= 9 && text !== lastPrefetchedText) {
      lastPrefetchedText = text;
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: 'partial', text: text }));
      }
    }
  }, 300);
});

// Event listeners
sendBtn.addEventListener('click', sendQueryBtn);
clearBtn.addEventListener('click', () => {
  messagesEl.innerHTML = '';
  thinkingSteps = [];
  cleanupTransientPanels();
  currentMultiTrailSteps = null;
  currentMultiTrailContainer = null;
  currentMultiTrailLabel = null;
  multiAgentHighlights = [];
  updateMultiAgentIndicator();
  uploadedFile = null;
  uploadPillEl.innerHTML = '';
  pendingQueries = [];
});

uploadBtn.addEventListener('click', () => {
  const input = document.createElement('input');
  input.type = 'file';
  input.accept = '.pdf,.txt,.md,.jpg,.jpeg,.png';
  input.onchange = async (e) => {
    const file = e.target.files[0];
    if (!file) return;

    const formData = new FormData();
    formData.append('file', file);

    try {
      const res = await fetch('/ingest', { method: 'POST', body: formData });
      const data = await res.json();

      uploadedFile = file.name;
      showUploadPill(file.name);
      setStatus(`uploaded ${file.name}`, false);
    } catch (err) {
      console.error('Upload failed:', err);
    }
  };
  input.click();
});

function showUploadPill(filename) {
  const pill = document.createElement('div');
  pill.className = 'upload-pill';

  const text = document.createElement('span');
  text.textContent = filename + ' attached';

  const closeBtn = document.createElement('button');
  closeBtn.className = 'upload-close';
  closeBtn.textContent = '×';
  closeBtn.addEventListener('click', () => {
    pill.remove();
    uploadedFile = null;
  });

  pill.appendChild(text);
  pill.appendChild(closeBtn);
  uploadPillEl.innerHTML = '';
  uploadPillEl.appendChild(pill);
}

// Drag and drop
messagesEl.addEventListener('dragover', (e) => {
  e.preventDefault();
  messagesEl.style.borderColor = 'var(--accent)';
});

messagesEl.addEventListener('dragleave', () => {
  messagesEl.style.borderColor = 'transparent';
});

messagesEl.addEventListener('drop', (e) => {
  e.preventDefault();
  messagesEl.style.borderColor = 'transparent';

  if (e.dataTransfer.files.length > 0) {
    uploadBtn.click();
  }
});

// ── Voice state machine (P5) ──────────────────────────────────────────────
const VOICE_LABELS = { idle: '', listening: 'listening', processing: 'processing', speaking: 'speaking' };
function setVoiceState(state) {
  currentVoiceState = state;
  if (!voiceWave) return;
  voiceWave.className = `voice-indicator voice-state-${state}`;
  if (voiceStateLabelEl) voiceStateLabelEl.textContent = VOICE_LABELS[state] || '';
}

// ── Voice input (MediaRecorder → /transcribe) ─────────────────────────────
let mediaRecorder = null;
let audioChunks = [];
let voiceAvailable = false;
let recordingTimeout = null;

async function checkVoiceAvailable() {
  try {
    const res = await fetch('/status');
    const data = await res.json();
    voiceAvailable = data.voice_available === true;
    if (!voiceAvailable) {
      micBtn.classList.add('unavailable');
      micBtn.title = 'Voice unavailable — set GROQ_API_KEY or DEEPGRAM_API_KEY';
    } else {
      micBtn.title = 'Voice input (click to record)';
    }
  } catch (_) {
    micBtn.classList.add('unavailable');
  }
}

async function startRecording() {
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const mimeType = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
      ? 'audio/webm;codecs=opus'
      : 'audio/webm';
    mediaRecorder = new MediaRecorder(stream, { mimeType });
    audioChunks = [];

    mediaRecorder.ondataavailable = (e) => {
      if (e.data.size > 0) audioChunks.push(e.data);
    };

    mediaRecorder.onstop = async () => {
      stream.getTracks().forEach(t => t.stop());
      micBtn.classList.remove('recording');
      micBtn.title = 'Voice input (click to record)';
      clearTimeout(recordingTimeout);
      setVoiceState('processing');

      const blob = new Blob(audioChunks, { type: mimeType });
      if (blob.size < 1000) { setVoiceState('idle'); return; } // too short / silence

      setStatus('transcribing…', true);
      try {
        const form = new FormData();
        form.append('audio', blob, 'recording.webm');
        const res = await fetch('/transcribe', { method: 'POST', body: form });
        const data = await res.json();
        if (data.text && data.text.trim()) {
          const transcribed = data.text.trim();
          queryInput.value = transcribed;
          queryInput.focus();
          setStatus('ready', false);
          setVoiceState('idle');
          // Auto-send after brief pause so user can review
          setTimeout(() => sendQuery(transcribed), 600);
        } else {
          setVoiceState('idle');
          setStatus('no speech detected', false);
          setTimeout(() => setStatus('ready', false), 2000);
        }
      } catch (err) {
        setVoiceState('idle');
        setStatus('transcription failed', false);
        setTimeout(() => setStatus('ready', false), 2000);
      }
    };

    mediaRecorder.start();
    micBtn.classList.add('recording');
    micBtn.title = 'Recording… click to stop';
    setVoiceState('listening');
    setStatus('recording…', true);

    // Auto-stop after 30s
    recordingTimeout = setTimeout(() => stopRecording(), 30000);
  } catch (err) {
    if (err.name === 'NotAllowedError') {
      setStatus('microphone permission denied', false);
    } else {
      setStatus('microphone unavailable', false);
    }
    setTimeout(() => setStatus('ready', false), 3000);
  }
}

function stopRecording() {
  if (mediaRecorder && mediaRecorder.state !== 'inactive') {
    mediaRecorder.stop();
  }
}

micBtn.addEventListener('click', () => {
  if (!voiceAvailable) {
    setStatus('set GROQ_API_KEY or DEEPGRAM_API_KEY to enable voice', false);
    setTimeout(() => setStatus('ready', false), 3000);
    return;
  }
  if (mediaRecorder && mediaRecorder.state === 'recording') {
    stopRecording();
  } else {
    startRecording();
  }
});

// Utility
function escapeHtml(text) {
  const div = document.createElement('div');
  div.textContent = text;
  return div.innerHTML;
}

// ── Depth selector ────────────────────────────────────────────────────────
function setDepth(val) {
  currentDepth = val;
  document.querySelectorAll('.depth-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.depth === val);
  });
}
document.querySelectorAll('.depth-btn').forEach(btn => {
  btn.addEventListener('click', () => setDepth(btn.dataset.depth));
});

// ── Autonomy slider (P4) ──────────────────────────────────────────────────
const AUTONOMY_HINTS = {
  quick:    '~5 calls · ~4s',
  standard: '~22 calls · ~15s',
  deep:     '~60 calls · ~40s',
};
function setAutonomy(val) {
  currentAutonomy = val;
  document.querySelectorAll('.autonomy-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.autonomy === val);
  });
  if (autonomyHintEl) autonomyHintEl.textContent = AUTONOMY_HINTS[val] || '';
}
document.querySelectorAll('.autonomy-btn').forEach(btn => {
  btn.addEventListener('click', () => setAutonomy(btn.dataset.autonomy));
});

// ── Sidebar (session history) ─────────────────────────────────────────────
function toggleSidebar(force) {
  const isOpen = sidebarEl.classList.contains('open');
  const open = force !== undefined ? force : !isOpen;
  sidebarEl.classList.toggle('open', open);
  sidebarToggle.classList.toggle('sidebar-open', open);
  if (open) loadSessions();
}
sidebarToggle.addEventListener('click', () => toggleSidebar());
sidebarClose.addEventListener('click',  () => toggleSidebar(false));

async function loadSessions() {
  try {
    const res  = await fetch('/sessions');
    const data = await res.json();
    const sessions = data.sessions || [];
    if (!sidebarSessionList) return;
    if (!sessions.length) {
      sidebarSessionList.innerHTML = '<div style="color:var(--text-ghost);font-size:11px;padding:8px">No chat sessions yet</div>';
      return;
    }
    sidebarSessionList.innerHTML = '';
    sessions.slice(0, 20).forEach(s => {
      const startedAt = s.started_at || s.date || '';
      const turns = (typeof s.turns === 'number') ? s.turns : (s.turns ? parseInt(s.turns, 10) : 0);
      const preview = s.first_query || s.preview || '—';
      const item = document.createElement('div');
      item.className = 'session-item';
      const dateObj = startedAt ? new Date(startedAt) : null;
      const dateStr = (dateObj && !isNaN(dateObj.getTime())) ? dateObj.toLocaleDateString() : 'Unknown date';
      item.innerHTML = `
        <div class="session-date">
          ${dateStr} · ${turns} turn${turns !== 1 ? 's' : ''}
          <button class="session-delete" title="Delete session">×</button>
        </div>
        <div class="session-preview">${escapeHtml(preview)}</div>
      `;
      item.addEventListener('click', () => loadSession(s.id));
      const delBtn = item.querySelector('.session-delete');
      if (delBtn) {
        delBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          deleteSession(s.id);
        });
      }
      sidebarSessionList.appendChild(item);
    });
  } catch (_) {
    if (sidebarSessionList) {
      sidebarSessionList.innerHTML = '<div style="color:var(--text-ghost);font-size:11px;padding:8px">Could not load sessions</div>';
    }
  }
}

async function loadSession(id) {
  try {
    const res  = await fetch(`/session/${id}`);
    const data = await res.json();
    toggleSidebar(false);
    messagesEl.innerHTML = '';
    (data.turns || []).forEach(turn => {
      const queryText = turn.query || turn.prompt || turn.input || '';
      const responseText = turn.response || turn.answer || turn.output || '';
      const turnMeta = turn.meta || {};

      // User bubble
      const uRow = document.createElement('div');
      uRow.className = 'message user';
      const uBubble = document.createElement('div');
      uBubble.className = 'user-bubble';
      uBubble.textContent = queryText;
      uRow.appendChild(uBubble);
      messagesEl.appendChild(uRow);
      // Response
      const rRow = createResponseRow();
      const textEl = rRow.querySelector('.response-text');
      if (textEl) {
        renderAdaptive(textEl, responseText, turn.format_hint || turn.format || 'prose', turn);
        hardenExternalLinks(textEl);
      }

      const turnMetaRow = document.createElement('div');
      turnMetaRow.className = 'response-meta';
      const metaBits = [];
      if (turn.tier || turnMeta.tier) metaBits.push((turn.tier || turnMeta.tier).replace('_', ' '));
      if (turn.intent || turnMeta.intent) metaBits.push(turn.intent || turnMeta.intent);
      const latencyMs = turn.latency_ms ?? turn.latency ?? turnMeta.latency_ms ?? turnMeta.latency;
      if (latencyMs) metaBits.push(`${Math.round(Number(latencyMs))}ms`);
      if (turn.chunks || turnMeta.chunks) metaBits.push(`${turn.chunks || turnMeta.chunks} chunks`);
      if (turn.memories || turnMeta.memories) metaBits.push(`${turn.memories || turnMeta.memories} memories`);
      if (metaBits.length) {
        turnMetaRow.innerHTML = metaBits.map(bit => `<span class="meta-tier">${escapeHtml(String(bit))}</span>`).join('');
        rRow.querySelector('.response-content').appendChild(turnMetaRow);
      }

      const sessionSources = normalizeSources(Array.isArray(turn.sources) ? turn.sources.filter(Boolean) : []);
      if (sessionSources.length) {
        renderSourceVerifyShell(rRow, sessionSources);
        const sr = document.createElement('div');
        sr.className = 'sources-row';
        sr.innerHTML = sessionSources.map((s, i) => {
          const src = typeof s === 'string' ? { title: s, url: '' } : s;
          const labelText = src.title || src.name || src.source || 'Source';
          const prefix = src.kind === 'internal' ? 'Internal note: ' : '';
          const label = src.year ? `${escapeHtml(labelText)} (${escapeHtml(src.year)})` : escapeHtml(labelText);
          return src.url
            ? `[${i+1}] <a href="${escapeHtml(src.url)}" target="_blank">${prefix}${label}</a>`
            : `[${i+1}] ${prefix}${label}`;
        }).join('  &nbsp;');
        rRow.querySelector('.response-content').appendChild(sr);
        hardenExternalLinks(sr);
      }

      const sessionSteps = Array.isArray(turn.think_steps || turn.thinking_steps || turn.trajectory)
        ? (turn.think_steps || turn.thinking_steps || turn.trajectory)
        : [];
      const normalizedSteps = sessionSteps.map(normalizeThinkingStep).filter(Boolean);
      if (normalizedSteps.length) {
        const rt = document.createElement('div');
        rt.className = 'reasoning-trace';
        rt.innerHTML = '↓ reasoning trace';
        const steps = document.createElement('div');
        steps.className = 'reasoning-steps';
        steps.style.fontFamily = "'IBM Plex Mono', monospace";
        steps.style.fontSize = '10px';
        steps.style.color = 'var(--text-ghost)';
        normalizedSteps.forEach((s, idx) => {
          const line = document.createElement('div');
          line.className = 'session-think-step';
          const lineText = `${idx + 1}. ${s.icon ? s.icon + ' ' : ''}${s.label}${s.detail ? ' · ' + s.detail : ''}${s.ms ? ' · ' + s.ms + 'ms' : ''}`;
          const textSpan = document.createElement('span');
          textSpan.className = 'session-think-step-text';
          textSpan.textContent = lineText;
          line.appendChild(textSpan);
          if (matchesMultiAgentStep(s)) {
            line.classList.add('session-think-step-highlight');
            const badge = document.createElement('span');
            badge.className = 'session-think-step-badge';
            badge.textContent = 'multi-agent';
            line.appendChild(badge);
          }
          steps.appendChild(line);
        });
        rt.appendChild(steps);
        rt.onclick = () => rt.classList.toggle('open');
        rRow.querySelector('.response-content').appendChild(rt);
      }
    });
    messagesEl.scrollTop = messagesEl.scrollHeight;
  } catch (_) {}
}

async function deleteSession(id) {
  try {
    const ok = confirm('Delete this session? This cannot be undone.');
    if (!ok) return;
    await fetch(`/session/${id}`, { method: 'DELETE' });
    loadSessions();
  } catch (_) {}
}

// ── Provider health — one-line summary, collapsed by default; full badge
// list (previously always-visible, ~30 badges) only shows on click. ───────
const providerSummaryBtn  = document.getElementById('providerStripSummary');
const providerSummaryDot  = document.getElementById('providerSummaryDot');
const providerSummaryText = document.getElementById('providerSummaryText');

providerSummaryBtn?.addEventListener('click', () => {
  const expanded = providerStripEl.classList.toggle('expanded');
  providerSummaryBtn.setAttribute('aria-expanded', String(expanded));
});

async function loadProviderHealth() {
  try {
    const res  = await fetch('/providers/health');
    const data = await res.json();
    const providers = data.providers || {};
    const entries = Object.entries(providers);

    // ── Summary line (always visible) ──────────────────────
    if (providerSummaryText) {
      let okCount = 0, warnCount = 0, downCount = 0;
      entries.forEach(([, info]) => {
        const state = info.state || 'closed';
        if (state === 'closed') okCount++;
        else if (state === 'half_open' || state === 'warning') warnCount++;
        else downCount++;
      });
      const overall = downCount > 0 ? 'down' : (warnCount > 0 ? 'warn' : 'ok');
      if (providerSummaryDot) providerSummaryDot.className = `prov-dot ${overall}`;
      const parts = [`${okCount} healthy`];
      if (warnCount) parts.push(`${warnCount} degraded`);
      if (downCount) parts.push(`${downCount} down`);
      providerSummaryText.textContent = entries.length ? `${entries.length} LLMs · ${parts.join(' · ')}` : 'no providers configured';
    }

    // ── Full detail (collapsed until the summary is clicked) ──
    if (providerStripEl) {
      providerStripEl.innerHTML = '';
      entries.forEach(([name, info]) => {
        const state = info.state || 'closed';
        const isOk   = state === 'closed';
        const isWarn = state === 'half_open' || state === 'warning';
        const dotCls = isOk ? 'ok' : (isWarn ? 'warn' : 'down');
        const badge = document.createElement('span');
        badge.className = `prov-badge ${dotCls}`;
        const cooldown = info.cooldown_remaining_s ? `  ${Math.ceil(info.cooldown_remaining_s)}s` : '';
        badge.innerHTML = `<span class="prov-dot ${dotCls}"></span>${escapeHtml(name.replace(/_/g, ' '))}${cooldown ? '<span style="opacity:0.6">'+escapeHtml(cooldown)+'</span>' : ''}`;
        badge.title = `${name}: ${state}${info.failures ? ' · ' + info.failures + ' failures' : ''}${info.budget_used_pct ? ' · ' + info.budget_used_pct + '% budget' : ''}`;
        providerStripEl.appendChild(badge);
      });
    }
  } catch (_) {}
}

// ── Paste handler (URL pill, image vision) ────────────────────────────────
function handlePaste(e) {
  // Image paste → base64 vision query
  const items = Array.from(e.clipboardData?.items || []);
  const imgItem = items.find(i => i.type.startsWith('image/'));
  if (imgItem) {
    e.preventDefault();
    if (isThinking) {
      setStatus('busy — wait for current response', false);
      return;
    }
    const file = imgItem.getAsFile();
    const reader = new FileReader();
    reader.onload = (ev) => {
      const b64 = ev.target.result.split(',')[1];
      const prompt = queryInput.value.trim() || 'Describe and analyze this image';
      queryInput.value = '';
      // Send vision query via WS
      if (ws && ws.readyState === WebSocket.OPEN) {
        const userRow = document.createElement('div');
        userRow.className = 'message user';
        const bubble = document.createElement('div');
        bubble.className = 'user-bubble';
        bubble.textContent = `[Image] ${prompt}`;
        userRow.appendChild(bubble);
        messagesEl.appendChild(userRow);
        messagesEl.scrollTop = messagesEl.scrollHeight;
        ws.send(JSON.stringify({
          type: 'query', text: prompt,
          image_b64: b64, depth: currentDepth,
        }));
      }
    };
    reader.readAsDataURL(file);
    return;
  }

  // URL paste → show "Analyze?" pill
  const text = e.clipboardData?.getData('text') || '';
  if (/^https?:\/\/\S{10,}$/.test(text.trim())) {
    e.preventDefault();
    pendingUrlPaste = text.trim();
    const pill = document.getElementById('urlPastePill');
    if (pill) {
      pill.innerHTML = `
        <span style="color:var(--text-dim);font-size:12px">Pasted URL</span>
        <span style="color:var(--text);font-size:11px;max-width:200px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escapeHtml(pendingUrlPaste)}</span>
        <button id="urlAnalyzeBtn" style="background:var(--accent);color:#fff;border:none;border-radius:4px;padding:2px 8px;font-size:11px;cursor:pointer">Analyze →</button>
        <button id="urlDismissBtn" style="background:none;border:none;color:var(--text-ghost);font-size:13px;cursor:pointer">×</button>
      `;
      pill.style.display = 'flex';
      document.getElementById('urlAnalyzeBtn')?.addEventListener('click', () => {
        pill.style.display = 'none';
        sendQuery('Analyze and summarize this page: ' + pendingUrlPaste);
        pendingUrlPaste = null;
      });
      document.getElementById('urlDismissBtn')?.addEventListener('click', () => {
        pill.style.display = 'none';
        pendingUrlPaste = null;
      });
    }
  }
}
queryInput.addEventListener('paste', handlePaste);

function openShortcutModal() {
  shortcutModal.classList.add('open');
  openModalA11y(shortcutModal);
}
function closeShortcutModal() {
  if (!shortcutModal.classList.contains('open')) return;
  shortcutModal.classList.remove('open');
  closeModalA11y(shortcutModal);
}

// ── Global keyboard shortcuts ─────────────────────────────────────────────
function initKeyboardShortcuts() {
  document.addEventListener('keydown', (e) => {
    const mod = e.metaKey || e.ctrlKey;

    // Esc — close modals, cancel recording
    if (e.key === 'Escape') {
      closeShortcutModal();
      closeCommandPalette();
      toggleSidebar(false);
      artifactPanelEl?.classList.remove('open');
      if (typeof closeAgentPanel === 'function') closeAgentPanel();
      if (mediaRecorder && mediaRecorder.state === 'recording') stopRecording();
      return;
    }

    // ? — show shortcuts modal (only when not typing)
    if (e.key === '?' && document.activeElement !== queryInput) {
      e.preventDefault();
      if (shortcutModal.classList.contains('open')) closeShortcutModal();
      else openShortcutModal();
      return;
    }

    // / — focus input
    if (e.key === '/' && document.activeElement !== queryInput) {
      e.preventDefault();
      queryInput.focus();
      return;
    }

    if (!mod) return;

    switch (e.key) {
      case 'k': case 'K':
        e.preventDefault();
        openCommandPalette();
        break;

      case 'e': case 'E':
        e.preventDefault();
        window.location.href = `/export/md?session_id=${sessionId}`;
        break;

      case '\\':
        e.preventDefault();
        toggleSidebar();
        break;

      case '1':
        e.preventDefault();
        setDepth('reflex');
        break;

      case '2':
        e.preventDefault();
        setDepth('');
        break;

      case '3':
        e.preventDefault();
        setDepth('deep_research');
        break;
    }
  });

  // Close shortcut modal on outside click
  shortcutModal.addEventListener('click', (e) => {
    if (e.target === shortcutModal) closeShortcutModal();
  });
}

// ── PWA install prompt ────────────────────────────────────────────────────
let pwaInstallEvent = null;
window.addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault();
  pwaInstallEvent = e;
  // Show subtle install hint in depth bar area
  const hint = document.createElement('button');
  hint.className = 'depth-btn';
  hint.style.cssText = 'margin-left:auto;opacity:0.6;font-size:9px';
  hint.textContent = '+ install app';
  hint.onclick = () => { pwaInstallEvent?.prompt(); hint.remove(); };
  document.querySelector('.depth-options')?.appendChild(hint);
});

// Register service worker for offline support
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  });
}

// ── Initialize ────────────────────────────────────────────────────────────
initWebSocket();
initKeyboardShortcuts();
checkVoiceAvailable();
loadProviderHealth();
setInterval(loadProviderHealth, 30000);

// ── Personalized empty state (P7) ────────────────────────────────────────
const DEFAULT_SUGGESTIONS = [
  { cmd: '',         text: 'Explain the transformer attention mechanism intuitively' },
  { cmd: '!council', text: 'What are the strongest arguments for and against determinism?' },
  { cmd: '!debate',  text: 'PostgreSQL vs MongoDB for a real-time analytics workload' },
  { cmd: '!predict', text: 'Will on-device LLMs replace cloud inference by 2027?' },
];
const RESEARCH_DOMAINS = ['EEG', 'ADHD', 'BCI', 'Riemannian geometry', 'TDA'];

async function initEmptyState() {
  if (messagesEl.children.length > 0) return;

  let suggestions = [...DEFAULT_SUGGESTIONS];

  // Try to load personalized context
  try {
    const [memRes, sesRes] = await Promise.allSettled([
      fetch('/memory').then(r => r.ok ? r.json() : null),
      fetch('/sessions').then(r => r.ok ? r.json() : null),
    ]);
    const memData = memRes.status === 'fulfilled' ? memRes.value : null;
    const sesData = sesRes.status === 'fulfilled' ? sesRes.value : null;
    const recentSession = sesData?.sessions?.[0];
    if (recentSession?.first_query) {
      suggestions = [
        { cmd: '', text: 'Continue: ' + recentSession.first_query.slice(0, 72) },
        ...suggestions.slice(0, 3),
      ];
    }
  } catch (_) {}

  const empty = document.createElement('div');
  empty.className = 'empty-state-v2';

  const now = new Date().getHours();
  const greeting = now < 12 ? 'Good morning' : now < 17 ? 'Good afternoon' : 'Good evening';

  const tagsHtml = RESEARCH_DOMAINS.map(d => `<span class="empty-focus-tag">${escapeHtml(d)}</span>`).join('');
  const suggestionsHtml = suggestions.map(s =>
    `<button class="empty-suggestion" data-cmd="${escapeHtml(s.cmd)}" data-text="${escapeHtml(s.text)}">
      ${s.cmd ? `<span class="cmd-pfx">${escapeHtml(s.cmd)}</span>` : ''}${escapeHtml(s.text)}
    </button>`
  ).join('');

  empty.innerHTML = `
    <div class="empty-greeting">${greeting} — JARVIS is ready</div>
    <div class="empty-focus-tags">${tagsHtml}</div>
    <div class="empty-suggestions">${suggestionsHtml}</div>
    <div class="empty-cmd-row"><span class="empty-kbd">⌘K</span> command palette &nbsp;·&nbsp; <span class="empty-kbd">/</span> focus &nbsp;·&nbsp; <span class="empty-kbd">?</span> shortcuts</div>
  `;

  messagesEl.appendChild(empty);

  // Wire suggestion clicks
  empty.querySelectorAll('.empty-suggestion').forEach(btn => {
    btn.addEventListener('click', () => {
      const cmd = btn.dataset.cmd || '';
      let text = btn.dataset.text || '';
      // Strip "Continue: " prefix if present
      if (text.startsWith('Continue: ')) text = text.slice(10);
      empty.remove();
      if (cmd) {
        const modeObj = CMD_MODES.find(m => m.cmd === cmd);
        if (modeObj) setActiveMode(modeObj);
        sendQuery(cmd + ' ' + text);
      } else {
        sendQuery(text);
      }
    });
  });
}

setTimeout(initEmptyState, 100);

