// ── Agent Mode Panel ──────────────────────────────────────────────────────
const agentOverlay    = document.getElementById('agentOverlay');
const agentBtn        = document.getElementById('agentBtn');
const agentPanelClose = document.getElementById('agentPanelClose');
const agentRunBtn     = document.getElementById('agentRunBtn');
const agentCancelBtn  = document.getElementById('agentCancelBtn');
const agentStatusDot  = document.getElementById('agentStatusDot');
const agentStatusTxt  = document.getElementById('agentStatusText');
const agentEventEl    = document.getElementById('agentEventStream');
const agentResultBody = document.getElementById('agentResultBody');
const agentCopyResultBtn = document.getElementById('agentCopyResultBtn');
const agentPathInput  = document.getElementById('agentProjectPath');
const agentStrategySelect = document.getElementById('agentStrategySelect');
const agentTaskInput  = document.getElementById('agentTaskInput');
const agentPickFolderBtn = document.getElementById('agentPickFolderBtn');
const agentWorkspaceMeta = document.getElementById('agentWorkspaceMeta');
const agentStrategyMeta = document.getElementById('agentStrategyMeta');
const agentSandboxMeta = document.getElementById('agentSandboxMeta');
const agentSessionMeta = document.getElementById('agentSessionMeta');
const agentThreadBody = document.getElementById('agentThreadBody');
const agentClearThreadBtn = document.getElementById('agentClearThreadBtn');

let agentWs      = null;
let agentRunning = false;
let agentLastResult = '';
let agentEventHistory = [];
let agentCurrentRun = null;
let agentRunHistory = [];
let agentStrategyCatalog = [];
const AGENT_PATH_KEY = 'jarvis.agent.projectPath';
const AGENT_STRATEGY_KEY = 'jarvis.agent.strategy';
const AGENT_TASK_KEY = 'jarvis.agent.lastTask';
const AGENT_RUN_HISTORY_KEY = 'jarvis.agent.runHistory';

function agentStrategyLabel(name) {
  const normalized = String(name || '').trim();
  const match = agentStrategyCatalog.find((item) => item.name === normalized);
  return match?.label || normalized || 'Solo Agent';
}

function populateAgentStrategies(strategies = []) {
  if (!agentStrategySelect || !Array.isArray(strategies) || !strategies.length) return;
  agentStrategyCatalog = strategies.map((item) => ({
    name: String(item.name || '').trim(),
    label: String(item.label || item.name || '').trim(),
    description: String(item.description || '').trim(),
  })).filter((item) => item.name);
  if (!agentStrategyCatalog.length) return;

  const preferred = localStorage.getItem(AGENT_STRATEGY_KEY) || agentStrategySelect.value || agentStrategyCatalog[0].name;
  agentStrategySelect.innerHTML = '';
  agentStrategyCatalog.forEach((strategy) => {
    const option = document.createElement('option');
    option.value = strategy.name;
    option.textContent = strategy.label;
    if (strategy.description) option.title = strategy.description;
    agentStrategySelect.appendChild(option);
  });
  agentStrategySelect.value = agentStrategyCatalog.some((item) => item.name === preferred)
    ? preferred
    : agentStrategyCatalog[0].name;
}

async function loadAgentStrategies() {
  if (!agentStrategySelect) return;
  try {
    const res = await fetch('/agent/strategies');
    if (!res.ok) return;
    const data = await res.json();
    populateAgentStrategies(data.strategies || []);
    persistAgentInputs();
    renderAgentRunHistory();
    setAgentContextMeta(agentCurrentRun || {});
  } catch (_) {}
}

function syncAgentInputsFromStorage() {
  const savedPath = localStorage.getItem(AGENT_PATH_KEY) || '';
  const savedStrategy = localStorage.getItem(AGENT_STRATEGY_KEY) || 'solo';
  const savedTask = localStorage.getItem(AGENT_TASK_KEY) || '';
  if (!agentPathInput.value.trim() && savedPath) agentPathInput.value = savedPath;
  if (agentStrategySelect && savedStrategy) agentStrategySelect.value = savedStrategy;
  if (!agentTaskInput.value.trim() && savedTask) agentTaskInput.value = savedTask;
}

function persistAgentInputs() {
  localStorage.setItem(AGENT_PATH_KEY, agentPathInput.value.trim());
  if (agentStrategySelect) localStorage.setItem(AGENT_STRATEGY_KEY, agentStrategySelect.value);
  localStorage.setItem(AGENT_TASK_KEY, agentTaskInput.value.trim());
}

function loadAgentRunHistory() {
  try {
    const raw = localStorage.getItem(AGENT_RUN_HISTORY_KEY) || '[]';
    const parsed = JSON.parse(raw);
    agentRunHistory = Array.isArray(parsed) ? parsed : [];
  } catch (_) {
    agentRunHistory = [];
  }
}

function persistAgentRunHistory() {
  localStorage.setItem(AGENT_RUN_HISTORY_KEY, JSON.stringify(agentRunHistory.slice(0, 12)));
}

function setAgentContextMeta(run = {}) {
  if (agentWorkspaceMeta) agentWorkspaceMeta.textContent = run.projectPath || run.project_path || agentPathInput.value.trim() || 'not selected';
  if (agentStrategyMeta) agentStrategyMeta.textContent = agentStrategyLabel(run.strategy || agentStrategySelect?.value || 'solo');
  if (agentSandboxMeta) agentSandboxMeta.textContent = run.sandboxMode || run.sandbox_mode || 'subprocess';
  if (agentSessionMeta) agentSessionMeta.textContent = run.sessionId || run.session_id || 'pending';
}

function renderAgentRunHistory() {
  if (!agentThreadBody) return;
  if (!agentRunHistory.length) {
    agentThreadBody.innerHTML = '<div class="agent-result-empty">Recent agent runs will accumulate here so the workspace keeps continuity.</div>';
    return;
  }
  agentThreadBody.innerHTML = '';
  agentRunHistory.slice(0, 8).forEach((run) => {
    const entry = document.createElement('div');
    entry.className = 'agent-thread-entry';
    const safeTask = escapeHtml(run.task || 'Untitled agent run');
    const metaBits = [
      run.status || 'done',
      agentStrategyLabel(run.strategy || 'solo'),
      run.sessionId || run.session_id || 'pending',
      run.projectPath || run.project_path || '',
    ].filter(Boolean).map(escapeHtml);
    entry.innerHTML = `
      <div class="agent-thread-title">${safeTask}</div>
      <div class="agent-thread-meta">${metaBits.join(' · ')}</div>
    `;
    entry.addEventListener('click', () => {
      if (run.finalResponse) renderAgentResult(run.finalResponse);
      setAgentContextMeta(run);
    });
    agentThreadBody.appendChild(entry);
  });
}

function clearAgentResult(message = 'Final analysis will render here in full after the run finishes.') {
  agentLastResult = '';
  if (!agentResultBody) return;
  agentResultBody.innerHTML = `<div class="agent-result-empty">${escapeHtml(message)}</div>`;
  agentResultBody.scrollTop = 0;
}

function renderAgentResult(text) {
  agentLastResult = text || '';
  if (!agentResultBody) return;
  agentResultBody.innerHTML = '';
  if (!text) {
    clearAgentResult();
    return;
  }
  const content = document.createElement('div');
  agentResultBody.appendChild(content);
  renderAdaptive(content, text, 'prose', {});
  hardenExternalLinks(content);
  agentResultBody.scrollTop = 0;
}

function openAgentPanel()  {
  syncAgentInputsFromStorage();
  renderAgentRunHistory();
  setAgentContextMeta(agentCurrentRun || {});
  agentOverlay.classList.add('open');
  openModalA11y(agentOverlay, agentTaskInput);
  if (!agentWs || agentWs.readyState > WebSocket.OPEN) initAgentWs();
}
function closeAgentPanel() {
  if (!agentOverlay.classList.contains('open')) return;
  agentOverlay.classList.remove('open');
  closeModalA11y(agentOverlay);
}

agentBtn.addEventListener('click', openAgentPanel);
sidebarAgentLaunch?.addEventListener('click', () => {
  toggleSidebar(false);
  openAgentPanel();
});
agentPanelClose.addEventListener('click', closeAgentPanel);
agentOverlay.addEventListener('click', (e) => { if (e.target === agentOverlay) closeAgentPanel(); });
agentPathInput.addEventListener('input', persistAgentInputs);
agentStrategySelect?.addEventListener('change', () => {
  persistAgentInputs();
  setAgentContextMeta(agentCurrentRun || {});
});
agentTaskInput.addEventListener('input', persistAgentInputs);
agentPickFolderBtn?.addEventListener('click', async () => {
  const previous = agentPickFolderBtn.textContent;
  agentPickFolderBtn.disabled = true;
  agentPickFolderBtn.textContent = 'Picking…';
  try {
    const res = await fetch('/agent/pick-folder', { method: 'POST' });
    const data = await res.json();
    if (data.path) {
      agentPathInput.value = data.path;
      persistAgentInputs();
      setAgentStatus('folder selected');
    } else {
      setAgentStatus('folder selection cancelled');
    }
  } catch (err) {
    setAgentStatus('folder picker unavailable', 'error');
  } finally {
    agentPickFolderBtn.disabled = false;
    agentPickFolderBtn.textContent = previous;
  }
});
agentCopyResultBtn?.addEventListener('click', () => {
  if (!agentLastResult) return;
  navigator.clipboard.writeText(agentLastResult);
  const prev = agentCopyResultBtn.textContent;
  agentCopyResultBtn.textContent = 'copied';
  setTimeout(() => { agentCopyResultBtn.textContent = prev; }, 1400);
});
agentClearThreadBtn?.addEventListener('click', () => {
  agentRunHistory = [];
  persistAgentRunHistory();
  renderAgentRunHistory();
});
clearAgentResult();
loadAgentRunHistory();
renderAgentRunHistory();
setAgentContextMeta();
loadAgentStrategies();

function setAgentStatus(text, state = '') {
  agentStatusTxt.textContent = text;
  agentStatusDot.classList.remove('running', 'done', 'error');
  if (state) agentStatusDot.classList.add(state);
}

function appendAgentLine(text, cls = '', metaSummary = '') {
  agentEventEl.classList.add('active');
  agentEventHistory.push({ text, summary: metaSummary, cls, ts: Date.now() });
  if (agentEventHistory.length > 120) agentEventHistory.shift();
  const line = document.createElement('div');
  line.className = `agent-event-line ${cls}`.trim();
  const stamp = document.createElement('span');
  stamp.className = 'agent-event-time';
  stamp.textContent = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  const body = document.createElement('div');
  body.className = 'agent-event-text';
  const textNode = document.createElement('div');
  textNode.textContent = text;
  body.appendChild(textNode);
  if (metaSummary) {
    const metaNode = document.createElement('div');
    metaNode.className = 'agent-event-meta';
    metaNode.textContent = metaSummary;
    body.appendChild(metaNode);
  }
  line.appendChild(stamp);
  line.appendChild(body);
  agentEventEl.appendChild(line);
  agentEventEl.scrollTop = agentEventEl.scrollHeight;
}

function classifyAgentEvent(text) {
  const t = (text || '').toLowerCase();
  if (t.includes('[tool:') || t.includes('tool call') || t.includes('bash') || t.includes('write') || t.includes('edit')) {
    return 'agent-ev-tool';
  }
  if (t.includes('iteration') || t.includes('iter ') || t.includes('step ')) {
    return 'agent-ev-iter';
  }
  if (t.includes('error') || t.includes('failed') || t.includes('timeout')) {
    return 'agent-ev-error';
  }
  if (t.includes('done') || t.includes('success') || t.includes('complete')) {
    return 'agent-ev-done';
  }
  if (t.includes('research') || t.includes('plan') || t.includes('review') || t.includes('synth') || t.includes('memory') || t.includes('checkpoint')) {
    return 'agent-ev-meta';
  }
  return '';
}

function describeAgentEventPayload(payload) {
  if (!payload) return { text: '', summary: '' };
  if (typeof payload === 'string') {
    try {
      const parsed = JSON.parse(payload);
      return describeAgentEventPayload(parsed);
    } catch {
      return { text: payload, summary: '' };
    }
  }
  if (typeof payload !== 'object') {
    return { text: String(payload), summary: '' };
  }

  const text = payload.text || payload.message || payload.label || payload.event || payload.summary || JSON.stringify(payload);
  const hints = [];
  if (payload.type && payload.type !== 'agent_event') hints.push(payload.type);
  if (typeof payload.iteration === 'number') hints.push(`iter ${payload.iteration}`);
  if (payload.stage) hints.push(payload.stage);
  if (payload.kind) hints.push(payload.kind);
  if (payload.tool) hints.push(payload.tool);
  if (payload.status) hints.push(payload.status);
  if (payload.detail) hints.push(String(payload.detail).slice(0, 220));
  const metaBlock = payload.meta || payload.details || payload.data || {};
  if (metaBlock && typeof metaBlock === 'object') {
    ['tier','intent','agent','phase','source'].forEach((key) => {
      if (metaBlock[key]) hints.push(metaBlock[key]);
    });
  }
  return { text, summary: hints.filter(Boolean).join(' · ') };
}

function appendAgentTraceToRow(responseRow, events = []) {
  if (!events.length) return;
  const rt = document.createElement('div');
  rt.className = 'reasoning-trace';
  rt.innerHTML = `<div class="reasoning-trace-label"><span>agent trajectory</span><span class="reasoning-trace-count">${events.length} event${events.length === 1 ? '' : 's'}</span></div>`;
  const steps = document.createElement('div');
  steps.className = 'reasoning-steps';
  events.forEach((event, idx) => {
    const line = document.createElement('div');
    const detail = event.summary ? ` · ${event.summary}` : '';
    line.textContent = `${idx + 1}. ${event.text || event.message || 'event'}${detail}`;
    steps.appendChild(line);
  });
  rt.appendChild(steps);
  rt.onclick = () => rt.classList.toggle('open');
  responseRow.querySelector('.response-content').appendChild(rt);
}

function appendAgentRunToChat(run = {}) {
  if (!run.finalResponse && !run.summary) return;
  const row = createResponseRow();
  row.classList.add('agent-run-report');

  const shell = document.createElement('div');
  shell.className = 'agent-chat-shell';
  shell.innerHTML = `<div class="agent-chat-title">Agent workspace report</div>`;

  const textEl = document.createElement('div');
  textEl.className = 'response-text';
  const metaLines = [
    `Task: ${run.task || 'Untitled task'}`,
    `Workspace: ${run.projectPath || run.project_path || 'unknown'}`,
    `Strategy: ${agentStrategyLabel(run.strategy || 'solo')}`,
    `Sandbox: ${run.sandboxMode || run.sandbox_mode || 'subprocess'}`,
    `Session: ${run.sessionId || run.session_id || 'pending'}`,
  ];
  const report = `${metaLines.join('\n')}\n\n${run.finalResponse || run.summary || ''}`;
  renderAdaptive(textEl, report, 'prose', { tier: 'code_agent' });
  hardenExternalLinks(textEl);
  shell.appendChild(textEl);
  row.querySelector('.response-content').appendChild(shell);

  appendAgentTraceToRow(row, run.events || []);

  const metaRow = document.createElement('div');
  metaRow.className = 'response-meta';
  const bits = [];
  if (run.status) bits.push(run.status);
  if (typeof run.iterations === 'number') bits.push(`${run.iterations} iter`);
  if (typeof run.toolCount === 'number') bits.push(`${run.toolCount} tools`);
  if (typeof run.successRate === 'number') bits.push(`${Math.round(run.successRate * 100)}% success`);
  metaRow.innerHTML = bits.map((bit) => `<span class="meta-tier">${escapeHtml(String(bit))}</span>`).join('');
  if (bits.length) row.querySelector('.response-content').appendChild(metaRow);

  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function initAgentWs(onOpen) {
  if (agentWs && agentWs.readyState <= WebSocket.OPEN) {
    agentWs.close();
  }
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  agentWs = new WebSocket(`${proto}//${location.host}/ws/agent`);

  agentWs.onopen = () => {
    setAgentStatus('connected · ready');
    if (onOpen) onOpen();
  };

  agentWs.onmessage = (e) => {
    const d = JSON.parse(e.data);
    if (d.type === 'agent_start') {
      agentCurrentRun = {
        task: d.task || agentTaskInput.value.trim(),
        projectPath: d.project_path || agentPathInput.value.trim(),
        strategy: d.strategy || agentStrategySelect?.value || 'solo',
        sandboxMode: d.sandbox_mode || 'subprocess',
        sessionId: d.session_id || '',
        status: 'running',
      };
      setAgentContextMeta(agentCurrentRun);
      const ctxInfo = d.context_window ? ` · ${(d.context_window / 1000).toFixed(0)}k ctx` : '';
      setAgentStatus(`running${ctxInfo}`, 'running');
      clearAgentResult('Agent is working. The full final report will appear here when the run finishes.');
      appendAgentLine(`▶ ${d.task || d.text || d.message || 'agent run'}`, 'agent-ev-tool');
      if (d.project_path) appendAgentLine('project root', 'agent-ev-meta', d.project_path);
      if (d.strategy) appendAgentLine('strategy', 'agent-ev-meta', agentStrategyLabel(d.strategy));
      if (d.sandbox_mode) appendAgentLine('sandbox', 'agent-ev-meta', d.sandbox_mode);
    } else if (d.type === 'agent_event') {
      const { text: t, summary } = describeAgentEventPayload(d);
      appendAgentLine(t, classifyAgentEvent(t), summary);
    } else if (d.type === 'agent_done') {
      agentRunning = false;
      agentRunBtn.disabled = false;
      agentCancelBtn.style.display = 'none';
      const toolInfo = d.tool_count ? ` · ${d.tool_count} tools` : '';
      setAgentStatus(`done · ${d.iterations} iters${toolInfo}`, 'done');
      if (d.final_response) {
        appendAgentLine('final analysis ready', 'agent-ev-done');
        renderAgentResult(d.final_response);
      } else if (d.summary || d.text || d.message) {
        const summaryText = d.summary || d.text || d.message || '';
        appendAgentLine(`✓ ${summaryText.slice(0, 220)}`, 'agent-ev-done');
        renderAgentResult(summaryText);
      }
      const completedRun = {
        ...(agentCurrentRun || {}),
        sessionId: d.session_id || agentCurrentRun?.sessionId || '',
        iterations: d.iterations || 0,
        toolCount: d.tool_count || 0,
        successRate: typeof d.success_rate === 'number' ? d.success_rate : 0,
        finalResponse: d.final_response || d.summary || d.text || d.message || '',
        summary: d.summary || '',
        status: 'done',
        events: [...agentEventHistory],
      };
      agentCurrentRun = completedRun;
      setAgentContextMeta(completedRun);
      agentRunHistory = [completedRun, ...agentRunHistory.filter((run) => (run.sessionId || '') !== (completedRun.sessionId || ''))].slice(0, 12);
      persistAgentRunHistory();
      renderAgentRunHistory();
      appendAgentRunToChat(completedRun);
    } else if (d.type === 'agent_error') {
      agentRunning = false;
      agentRunBtn.disabled = false;
      agentCancelBtn.style.display = 'none';
      setAgentStatus('error', 'error');
      const { text: errText, summary: errMeta } = describeAgentEventPayload(d);
      appendAgentLine(`✗ ${errText}`, 'agent-ev-error', errMeta);
      clearAgentResult('Agent run failed before a final report was produced.');
      if (agentCurrentRun) {
        agentCurrentRun = {
          ...agentCurrentRun,
          status: 'error',
          finalResponse: '',
          events: [...agentEventHistory],
        };
        setAgentContextMeta(agentCurrentRun);
      }
    }
  };

  agentWs.onerror = () => setAgentStatus('connection error', 'error');
  agentWs.onclose = () => { if (agentRunning) setAgentStatus('disconnected', 'error'); };
}

agentRunBtn.addEventListener('click', () => {
  const task = agentTaskInput.value.trim();
  const path = agentPathInput.value.trim();
  const strategy = agentStrategySelect?.value || 'solo';
  if (!task) { agentTaskInput.focus(); return; }
  if (!path) { agentPathInput.focus(); return; }

  persistAgentInputs();
  agentEventEl.innerHTML = '';
  agentEventEl.classList.add('active');
  agentEventHistory = [];
  agentCurrentRun = {
    task,
    projectPath: path,
    strategy,
    sandboxMode: 'subprocess',
    sessionId: '',
    status: 'queued',
  };
  setAgentContextMeta(agentCurrentRun);
  clearAgentResult('Agent is working. The full final report will appear here when the run finishes.');
  agentRunning = true;
  agentRunBtn.disabled = true;
  agentCancelBtn.style.display = 'inline-flex';
  setAgentStatus('connecting…', 'running');

  const send = () => {
    agentWs.send(JSON.stringify({ type: 'agent_run', task, project_path: path, strategy }));
  };

  if (!agentWs || agentWs.readyState > WebSocket.OPEN) {
    initAgentWs(send);
  } else if (agentWs.readyState === WebSocket.OPEN) {
    send();
  } else {
    initAgentWs(send);
  }
});

agentCancelBtn.addEventListener('click', () => {
  if (agentWs && agentWs.readyState === WebSocket.OPEN) {
    agentWs.send(JSON.stringify({ type: 'agent_cancel' }));
  }
  agentRunning = false;
  agentRunBtn.disabled = false;
  agentCancelBtn.style.display = 'none';
  setAgentStatus('cancelled', 'error');
  if (agentCurrentRun) {
    agentCurrentRun = { ...agentCurrentRun, status: 'cancelled', events: [...agentEventHistory] };
    setAgentContextMeta(agentCurrentRun);
  }
});

// ⌘A shortcut — open / close agent panel
document.addEventListener('keydown', (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'a'
      && !['INPUT', 'TEXTAREA'].includes(document.activeElement?.tagName)) {
    e.preventDefault();
    if (agentOverlay.classList.contains('open')) closeAgentPanel();
    else openAgentPanel();
  }
});

