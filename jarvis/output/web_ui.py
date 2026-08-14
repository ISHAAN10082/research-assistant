"""
FastAPI web UI — serves at localhost:8765.
Provides:
  - GET  /          → chat interface (HTML)
  - WS   /ws        → bidirectional text+audio stream
  - POST /query     → text query → JSON response
  - POST /upload    → PDF/image ingestion
  - POST /scan      → iPhone camera scan endpoint
  - GET  /status    → system health
  - GET  /memory    → recent EDUs
  - GET  /media/{filename} → serve generated media
  - POST /generate/podcast → generate podcast audio
  - POST /generate/slides → generate presentation
"""
import asyncio
import base64
import json
import logging
import mimetypes
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, UploadFile, File, Form, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import WEB_HOST, WEB_PORT

log = logging.getLogger(__name__)

app = FastAPI(title="Jarvis", version="1.0")

_STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")

# Will be set by main.py
_conversation_engine = None
_tts_player = None


def set_engine(engine, tts):
    global _conversation_engine, _tts_player
    _conversation_engine = engine
    _tts_player = tts


# ─── HTML UI ─────────────────────────────────────────────────────────────────

CHAT_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="theme-color" content="#3b7dd8">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<link rel="manifest" href="/manifest.json">
<title>Jarvis</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:ital,wght@0,400;0,500;1,400&family=IBM+Plex+Sans:wght@300;400;500;600&display=swap" rel="stylesheet">
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.9.0/styles/base16/tomorrow-night.min.css">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.css">
<link rel="stylesheet" href="/static/style.css">
</head>
<body>

<div class="header">
  <div class="header-left">JARVIS</div>
  <div class="header-center">
    <span class="status-dot" id="statusDot"></span>
    <span id="statusText">ready</span>
    <span class="header-multi-agent" id="multiAgentIndicator">reasoning trace</span>
  </div>
  <div class="header-right">
    <button class="icon-btn" id="clearBtn" title="Clear conversation">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
        <polyline points="3 6 5 4 21 4"></polyline>
        <path d="M19 4v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4m3 0V2h8v2"></path>
      </svg>
    </button>
    <button class="icon-btn" id="uploadBtn" title="Upload document">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
        <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path>
        <polyline points="17 8 12 3 7 8"></polyline>
        <line x1="12" y1="3" x2="12" y2="15"></line>
      </svg>
    </button>
    <button class="icon-btn" id="settingsBtn" title="Settings">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
        <circle cx="12" cy="12" r="1"></circle>
        <circle cx="19" cy="12" r="1"></circle>
        <circle cx="5" cy="12" r="1"></circle>
      </svg>
    </button>
    <button class="icon-btn" id="agentBtn" title="Agent Mode — autonomous code agent (⌘A)">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
        <rect x="3" y="8" width="18" height="13" rx="2"></rect>
        <path d="M8 8V5a4 4 0 0 1 8 0v3"></path>
        <circle cx="12" cy="15" r="1" fill="currentColor"></circle>
      </svg>
    </button>
  </div>
</div>

<div class="chat-container">
  <div class="messages" id="messages"></div>
</div>

<div class="input-area">
  <div id="uploadPill"></div>
  <div id="urlPastePill"></div>
  <!-- Provider health — collapsed to a one-line summary by default (was
       every single provider badge, permanently visible, ~30 of them). -->
  <button class="provider-strip-summary" id="providerStripSummary" type="button" aria-expanded="false" aria-controls="providerStrip">
    <span class="prov-dot ok" id="providerSummaryDot"></span>
    <span id="providerSummaryText">providers loading…</span>
    <span class="provider-strip-chevron">▾</span>
  </button>
  <div class="provider-strip" id="providerStrip"></div>
  <!-- Mode badge: shows the active mode, opens the command palette to change it.
       Replaces the old always-visible 9-button mode bar (each with a full hint
       sentence) — the palette already had this exact list, just underused. -->
  <button class="mode-badge" id="modeBadge" type="button" title="Switch mode (⌘K)">
    <span class="mode-badge-icon" id="modeBadgeIcon">💬</span>
    <span class="mode-badge-label" id="modeBadgeLabel">Chat</span>
    <span class="mode-badge-key">⌘K</span>
  </button>
  <div class="input-wrapper">
    <div class="input-inner">
      <div class="textarea-wrapper">
        <textarea id="queryInput" placeholder="Ask anything... (paste URL or image)" rows="1"></textarea>
      </div>
      <div class="input-actions">
        <!-- Voice state indicator (P5) -->
        <div class="voice-indicator voice-state-idle" id="voiceWave">
          <div class="voice-orb"></div>
          <span class="voice-state-label" id="voiceStateLabel"></span>
        </div>
        <button class="mic-btn" id="micBtn" title="Voice input">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M12 1a3 3 0 0 0-3 3v12a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"></path>
            <path d="M19 10v2a7 7 0 0 1-14 0v-2"></path>
            <line x1="12" y1="19" x2="12" y2="23"></line>
            <line x1="8" y1="23" x2="16" y2="23"></line>
          </svg>
        </button>
        <button class="send-btn" id="sendBtn" title="Send (⌘↵)">
          <svg viewBox="0 0 24 24" fill="currentColor">
            <polygon points="23 7 15 23 11 13 1 9 23 7"></polygon>
          </svg>
        </button>
      </div>
    </div>
  </div>
  <!-- Autonomy slider (P4) — shown for council/debate/workflow -->
  <div class="autonomy-row" id="autonomyRow">
    <span class="autonomy-label">SCALE</span>
    <div class="autonomy-options">
      <button class="autonomy-btn" data-autonomy="quick" title="~5 LLM calls · ~4s">quick</button>
      <button class="autonomy-btn active" data-autonomy="standard" title="~22 LLM calls · ~15s">standard</button>
      <button class="autonomy-btn" data-autonomy="deep" title="~60 LLM calls · ~40s">deep</button>
    </div>
    <span class="autonomy-hint" id="autonomyHint">~22 calls · ~15s</span>
  </div>
  <div class="depth-bar">
    <span class="depth-label">DEPTH</span>
    <div class="depth-options">
      <button class="depth-btn" data-depth="reflex">quick</button>
      <button class="depth-btn active" data-depth="">auto</button>
      <button class="depth-btn" data-depth="deep_research">deep</button>
    </div>
    <span class="depth-label" style="margin-left:auto;opacity:0.5">⌘K palette · ? help</span>
  </div>
</div>

<!-- Command palette overlay (P3) -->
<div class="cmd-overlay" id="cmdOverlay" role="dialog" aria-modal="true" aria-label="Command palette">
  <div class="cmd-palette" id="cmdPalette">
    <div class="cmd-input-row">
      <span class="cmd-search-icon">⌘</span>
      <input class="cmd-input" id="cmdInput" placeholder="Search modes, commands, sessions…" autocomplete="off" spellcheck="false" />
      <span class="cmd-esc-hint">esc</span>
    </div>
    <div class="cmd-items" id="cmdItems"></div>
    <div class="cmd-footer">
      <span><span class="cmd-footer-key">↵</span> run</span>
      <span><span class="cmd-footer-key">↑↓</span> navigate</span>
      <span><span class="cmd-footer-key">esc</span> close</span>
      <span style="margin-left:auto;opacity:0.5">⌘K to open</span>
    </div>
  </div>
</div>

<!-- Sidebar -->
<div class="sidebar" id="sidebar" role="dialog" aria-label="Workspace">
  <div class="sidebar-header">
    WORKSPACE
    <button class="sidebar-close" id="sidebarClose">×</button>
  </div>
  <div class="sidebar-content" id="sidebarContent">
    <div class="sidebar-section-title">TOOLS</div>
    <div class="sidebar-tool-card">
      <div class="sidebar-tool-title">Coding Agent</div>
      <div class="sidebar-tool-desc">Launch the autonomous code agent with a persistent project path, live trajectory, and full final report.</div>
      <button class="sidebar-tool-btn" id="sidebarAgentLaunch">Open Agent Workspace</button>
    </div>
    <div class="sidebar-section-title">CHAT SESSIONS</div>
    <div class="sidebar-session-list" id="sidebarSessionList">
      <div style="color:var(--text-ghost);font-size:11px;padding:8px">Loading…</div>
    </div>
  </div>
</div>

<button class="sidebar-toggle-btn" id="sidebarToggle" title="Session history (⌘\)">
  <svg width="8" height="12" viewBox="0 0 8 12" fill="none" stroke="currentColor" stroke-width="1.5">
    <path d="M6 1L2 6l4 5"></path>
  </svg>
</button>

<!-- Artifact panel: durable, addressable home for diagrams/charts/code/generated
     docs, separate from the scrolling chat log. Opposite side from the session
     sidebar so the two don't collide. -->
<div class="artifact-panel" id="artifactPanel" role="dialog" aria-label="Artifacts">
  <div class="artifact-panel-header">
    <span id="artifactPanelTitle">ARTIFACTS</span>
    <div class="artifact-panel-header-actions">
      <button class="artifact-back-btn" id="artifactBackBtn" title="Back to list" style="display:none">← back</button>
      <button class="sidebar-close" id="artifactPanelClose">×</button>
    </div>
  </div>
  <div class="artifact-panel-list" id="artifactPanelList">
    <div class="artifact-empty">Diagrams, charts, and code from this session will collect here as you go.</div>
  </div>
  <div class="artifact-panel-detail" id="artifactPanelDetail" style="display:none"></div>
</div>

<button class="artifact-toggle-btn" id="artifactToggleBtn" title="Artifacts">
  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
    <rect x="3" y="3" width="7" height="7" rx="1"></rect>
    <rect x="14" y="3" width="7" height="7" rx="1"></rect>
    <rect x="3" y="14" width="7" height="7" rx="1"></rect>
    <rect x="14" y="14" width="7" height="7" rx="1"></rect>
  </svg>
  <span class="artifact-toggle-count" id="artifactToggleCount" style="display:none">0</span>
</button>

<!-- Keyboard shortcut modal -->
<div class="shortcut-modal" id="shortcutModal" role="dialog" aria-modal="true" aria-label="Keyboard shortcuts">
  <div class="shortcut-panel">
    <div class="shortcut-title">KEYBOARD SHORTCUTS</div>
    <div class="shortcut-row">
      <span class="shortcut-desc">Focus input</span>
      <span class="shortcut-key">/</span>
    </div>
    <div class="shortcut-row">
      <span class="shortcut-desc">Send message</span>
      <span class="shortcut-key">⌘↵</span>
    </div>
    <div class="shortcut-row">
      <span class="shortcut-desc">Command palette</span>
      <span class="shortcut-key">⌘K</span>
    </div>
    <div class="shortcut-row">
      <span class="shortcut-desc">Export session</span>
      <span class="shortcut-key">⌘E</span>
    </div>
    <div class="shortcut-row">
      <span class="shortcut-desc">Toggle history sidebar</span>
      <span class="shortcut-key">⌘\</span>
    </div>
    <div class="shortcut-row">
      <span class="shortcut-desc">Quick depth</span>
      <span class="shortcut-key">⌘1</span>
    </div>
    <div class="shortcut-row">
      <span class="shortcut-desc">Deep research depth</span>
      <span class="shortcut-key">⌘3</span>
    </div>
    <div class="shortcut-row">
      <span class="shortcut-desc">Close / cancel</span>
      <span class="shortcut-key">Esc</span>
    </div>
    <div style="margin-top:16px;font-size:10px;color:var(--text-ghost)">
      Commands: !podcast · !slides · !diagram · !study · !brief
    </div>
  </div>
</div>

<!-- Citation popover (shared singleton) -->
<div class="citation-card" id="citationCard">
  <div class="citation-card-title" id="citCardTitle"></div>
  <div class="citation-card-year" id="citCardYear"></div>
  <a class="citation-card-link" id="citCardLink" href="#" target="_blank">Open source →</a>
</div>

<!-- ── Agent Mode Panel ─────────────────────────────────────────── -->
<div class="agent-overlay" id="agentOverlay" role="dialog" aria-modal="true" aria-label="Agent workspace">
  <div class="agent-panel">
    <div class="agent-panel-header">
      AGENT WORKSPACE — AUTONOMOUS CODE AGENT
      <button class="agent-panel-close" id="agentPanelClose">×</button>
    </div>
    <div>
      <div class="agent-field-label">PROJECT PATH</div>
      <div class="agent-input-row">
        <input type="text" class="agent-input" id="agentProjectPath"
               placeholder="~/path/to/your/project" autocomplete="off" spellcheck="false" />
        <button class="agent-picker-btn" id="agentPickFolderBtn">Pick Folder</button>
      </div>
    </div>
    <div>
      <div class="agent-field-label">STRATEGY</div>
      <select class="agent-input" id="agentStrategySelect">
        <option value="solo">Solo Agent</option>
        <option value="debate_plan">Debate Plan → Agent</option>
        <option value="workflow">Workflow Orchestrator</option>
      </select>
    </div>
    <div>
      <div class="agent-field-label">TASK</div>
      <textarea class="agent-input" id="agentTaskInput"
                placeholder="Describe what to build, fix, refactor, or analyse…"></textarea>
    </div>
    <div class="agent-controls">
      <button class="agent-run-btn" id="agentRunBtn">▶ Run Agent</button>
      <button class="agent-cancel-btn" id="agentCancelBtn">■ Cancel</button>
      <div class="agent-status-row">
        <span class="agent-status-dot" id="agentStatusDot"></span>
        <span id="agentStatusText">ready</span>
      </div>
    </div>
    <div class="agent-context-shell">
      <div class="agent-context-card">
        <span class="agent-context-label">Workspace</span>
        <span class="agent-context-value" id="agentWorkspaceMeta">not selected</span>
      </div>
      <div class="agent-context-card">
        <span class="agent-context-label">Strategy</span>
        <span class="agent-context-value" id="agentStrategyMeta">solo</span>
      </div>
      <div class="agent-context-card">
        <span class="agent-context-label">Sandbox</span>
        <span class="agent-context-value" id="agentSandboxMeta">subprocess</span>
      </div>
      <div class="agent-context-card">
        <span class="agent-context-label">Session</span>
        <span class="agent-context-value" id="agentSessionMeta">pending</span>
      </div>
    </div>
    <div class="agent-thread-shell">
      <div class="agent-result-header">
        <span>RUN THREAD</span>
        <div class="agent-result-actions">
          <button class="agent-copy-btn" id="agentClearThreadBtn">clear</button>
        </div>
      </div>
      <div class="agent-thread-body" id="agentThreadBody">
        <div class="agent-result-empty">Recent agent runs will accumulate here so the workspace keeps continuity.</div>
      </div>
    </div>
    <div class="agent-event-stream" id="agentEventStream"></div>
    <div class="agent-result-shell">
      <div class="agent-result-header">
        <span>FINAL REPORT</span>
        <div class="agent-result-actions">
          <button class="agent-copy-btn" id="agentCopyResultBtn">copy</button>
        </div>
      </div>
      <div class="agent-result-body" id="agentResultBody">
        <div class="agent-result-empty">Final analysis will render here in full after the run finishes.</div>
      </div>
    </div>
  </div>
</div>

<script src="https://cdn.jsdelivr.net/npm/marked@9.1.6/marked.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/contrib/auto-render.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/mermaid@10.6.1/dist/mermaid.min.js"></script>
<script src="https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.9.0/highlight.min.js"></script>
<script src="https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.9.0/languages/python.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js"></script>
<script defer src="https://cdn.jsdelivr.net/npm/@alpinejs/collapse@3.x.x/dist/cdn.min.js"></script>
<script defer src="https://cdn.jsdelivr.net/npm/@alpinejs/persist@3.x.x/dist/cdn.min.js"></script>
<script defer src="https://cdn.jsdelivr.net/npm/alpinejs@3.x.x/dist/cdn.min.js"></script>
<!-- app.js is deferred too so its relative order after Alpine (and after the
     other CDN libs above, which are non-deferred and already ahead of it in
     document order) is guaranteed rather than incidental. -->


<script defer src="/static/app.js"></script>
<!-- Agent Mode Panel: its own WebSocket (/ws/agent), its own DOM-ID
     namespace — the most self-contained subsystem in the old monolith, and
     the first one split out. Loads after app.js (defer preserves document
     order) since it calls back into app.js's renderAdaptive/hardenExternalLinks/
     escapeHtml/toggleSidebar — plain scripts share one global scope, so this
     is a load-order dependency, not a module import. -->
<script defer src="/static/agent-panel.js"></script>

</body>
</html>"""


@app.get("/", response_class=HTMLResponse)
async def index():
    return CHAT_HTML


@app.post("/agent/pick-folder")
async def agent_pick_folder():
    """Open a macOS folder picker for the agent workspace."""
    try:
        result = subprocess.run(
            [
                "osascript",
                "-e",
                'POSIX path of (choose folder with prompt "Select project folder for Agent Workspace:")',
            ],
            capture_output=True,
            text=True,
        )
        path = result.stdout.strip()
        if not path:
            return {"selected": False, "path": ""}
        expanded = os.path.realpath(os.path.expanduser(path))
        return {"selected": True, "path": expanded}
    except Exception as exc:
        raise HTTPException(500, f"Folder picker failed: {exc}")


@app.get("/agent/strategies")
async def agent_strategies():
    try:
        from agents.strategy_registry import get_agent_strategy_specs
        return {"strategies": get_agent_strategy_specs()}
    except Exception as exc:
        log.error("strategy metadata failed: %s", exc)
        return {"strategies": []}


# ─── Typing-time prefetch (REFACTOR_PLAN.md step 03) ────────────────────────
# ChatGPT starts working when you press Enter; the idea here is to start on
# your third word instead. The client debounces keystrokes and sends a
# "partial" message once the input is ≥4 words and idle for ~300ms; we fire
# retrieval against it in the background. If the eventual real query is close
# enough (embedding cosine similarity) and classifies to the same tier, its
# retrieval is already done by the time Enter is pressed.
_PREFETCH_SIMILARITY_THRESHOLD = float(os.getenv("PREFETCH_SIMILARITY_THRESHOLD", "0.90"))


def _cosine_sim(a, b) -> float:
    import numpy as np
    a = np.asarray(a, dtype=np.float32)
    b = np.asarray(b, dtype=np.float32)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b)) or 1e-9
    return float(np.dot(a, b) / denom)


async def _run_prefetch(text: str, state: dict) -> None:
    """Runs retrieval against a still-typing partial query; stashes the
    result + its embedding in `state` for the real query to reuse if close
    enough. Never raises — a failed prefetch just means no reuse later."""
    try:
        from inference.router import classify_tier
        from retrieval.dense import embed
        from retrieval.engine import retrieve

        tier = classify_tier(text)
        # Same 80-word cap conversation/engine.py applies to the real query,
        # so the prefetch and eventual real retrieval query are normalized
        # the same way.
        trimmed = " ".join(text.split()[:80])
        vec = embed([trimmed], prompt_name="query")[0]

        diagnostics: dict = {}
        chunks = await retrieve(trimmed, tier, top_k=12, diagnostics=diagnostics)

        state["text"] = trimmed
        state["tier"] = tier
        state["embedding"] = vec
        state["chunks"] = chunks
        state["diagnostics"] = diagnostics
        state["ready"] = True
    except asyncio.CancelledError:
        raise
    except Exception as e:
        log.debug("Prefetch failed for partial query %r: %s", text[:60], e)
        state["ready"] = False


def _make_status_cb(ws: WebSocket, meta: dict):
    """
    Shared status-callback builder for /ws's text and audio branches (they
    were previously verbatim-identical async functions, _status_cb/_audio_cb,
    differing only in a parameter name). Forwards typed WS messages as-is,
    harvests think_step fields into meta, and falls back to a generic status
    envelope for anything that isn't JSON or doesn't carry a "type".
    """
    async def _cb(text: str):
        try:
            inner = json.loads(text)
            if isinstance(inner, dict) and "type" in inner:
                if inner.get("type") == "think_step":
                    meta.setdefault("think_steps", []).append({
                        k: inner[k]
                        for k in (
                            "icon", "label", "detail", "ms", "kind",
                            "duration_ms", "latency_ms", "elapsed_ms",
                            "name", "step", "phase", "message",
                            "text", "reason", "note",
                        )
                        if k in inner
                    })
                await ws.send_json(inner)
                return
        except Exception:
            pass
        await ws.send_json({"type": "status", "text": text})
    return _cb


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    session_id = uuid.uuid4().hex
    prefetch_state: dict = {"ready": False, "task": None}

    try:
        while True:
            raw = await ws.receive_text()
            data = json.loads(raw)
            msg_type = data.get("type")

            if msg_type == "query":
                query = data.get("text", "")
                if not query.strip():
                    continue
                depth_override = data.get("depth", "")  # from UI depth slider

                # ── Check for a reusable typing-time prefetch ────────────────
                prefetched = None
                task = prefetch_state.get("task")
                if task is not None and not task.done():
                    try:
                        await asyncio.wait_for(asyncio.shield(task), timeout=0.3)
                    except (asyncio.TimeoutError, Exception):
                        pass  # not ready in time — fall through to normal retrieval
                if prefetch_state.get("ready") and prefetch_state.get("embedding") is not None:
                    try:
                        from retrieval.dense import embed
                        from inference.router import classify_tier, QueryTier
                        _depth_map = {
                            "reflex": QueryTier.REFLEX, "cognition": QueryTier.COGNITION,
                            "deep_research": QueryTier.DEEP_RESEARCH,
                        }
                        # Mirror conversation/engine.py's own depth_override handling
                        # exactly, so this check reflects the tier stream_response()
                        # will actually use, not just the auto-classified one.
                        final_tier = _depth_map.get(depth_override) or classify_tier(query)
                        query_vec = embed([" ".join(query.split()[:80])], prompt_name="query")[0]
                        sim = _cosine_sim(query_vec, prefetch_state["embedding"])
                        if sim >= _PREFETCH_SIMILARITY_THRESHOLD and final_tier == prefetch_state.get("tier"):
                            prefetched = {
                                "tier": prefetch_state["tier"],
                                "chunks": prefetch_state["chunks"],
                                "diagnostics": prefetch_state["diagnostics"],
                            }
                            log.info("Prefetch HIT (sim=%.3f, tier=%s)", sim, prefetch_state["tier"])
                        else:
                            log.debug("Prefetch MISS (sim=%.3f, thresh=%.2f, prefetch_tier=%s, final_tier=%s)",
                                      sim, _PREFETCH_SIMILARITY_THRESHOLD, prefetch_state.get("tier"), final_tier)
                    except Exception as e:
                        log.debug("Prefetch reuse check failed: %s", e)
                elif task is not None:
                    log.debug("Prefetch not ready at query time (ready=%s)", prefetch_state.get("ready"))
                prefetch_state["ready"] = False  # consumed either way — next partial starts fresh

                meta = {"think_steps": [], "prefetch_hit": prefetched is not None}
                _status_cb = _make_status_cb(ws, meta)

                if _conversation_engine:
                    chunks_sent = 0
                    stream_error = None

                    async def _safe_send(payload: dict) -> bool:
                        """Send JSON on WS; return False and log if connection is gone."""
                        try:
                            await ws.send_json(payload)
                            return True
                        except Exception:
                            return False

                    try:
                        async for chunk in _conversation_engine.stream_response(
                            query,
                            session_id,
                            status_callback=_status_cb,
                            meta=meta,
                            depth_override=depth_override,
                            prefetched=prefetched,
                        ):
                            if not await _safe_send({"type": "chunk", "text": chunk}):
                                break  # client disconnected mid-stream
                            chunks_sent += 1
                    except Exception as stream_err:
                        stream_error = stream_err
                        log.error("stream_response error: %s", stream_err)
                        await _safe_send({"type": "chunk", "text": f"\n\n⚠️ Stream error: {stream_err}"})

                    if chunks_sent == 0 and stream_error is None:
                        log.error("stream_response yielded 0 chunks for query: %s", query[:80])
                        await _safe_send({"type": "chunk", "text": "⚠️ No response received — all providers may be rate-limited."})

                    # Strip response_text from done payload (too large)
                    response_text = meta.pop("response_text", "")
                    await _safe_send({"type": "done", "session_id": session_id, **meta})

                    # ── Auto-save session to disk ───────────────────────────
                    asyncio.create_task(_save_session_turn(
                        session_id, query, response_text, meta
                    ))

                    # ── Follow-up question generation (async, non-blocking) ─
                    asyncio.create_task(_send_follow_ups(ws, query, response_text))
                else:
                    await ws.send_json({
                        "type": "chunk",
                        "text": "[Conversation engine not initialized]"
                    })
                    await ws.send_json({"type": "done"})

            elif msg_type == "partial":
                # Typing-time prefetch (step 03): client sends this on a
                # debounced idle pause once the input is ≥9 words (matches
                # the client's own gate — see the JS comment on why 9, not
                # 4: classify_tier()'s hardcoded <=8-word REFLEX short-circuit).
                # Fire retrieval now so it may already be done by the time
                # the user presses Enter. Only if nothing is already in
                # flight — retrieval takes several seconds (measured ~6s
                # median for COGNITION), and near the end of typing, partials
                # can arrive faster than that. Cancelling and restarting on
                # every new partial means the prefetch never gets a chance to
                # finish before Enter is pressed (measured this directly: 0%
                # hit rate until this was fixed). An in-flight prefetch is
                # still useful even if a few more words have been typed since
                # it started — the similarity check at query time is what
                # decides whether it's still close enough to reuse.
                partial_text = data.get("text", "")
                if len(partial_text.split()) >= 9 and _conversation_engine:
                    old_task = prefetch_state.get("task")
                    if old_task is None or old_task.done():
                        prefetch_state["ready"] = False
                        prefetch_state["task"] = asyncio.create_task(_run_prefetch(partial_text, prefetch_state))

            elif msg_type == "rate":
                # 👍/👎 explicit feedback → update user profile
                rating = data.get("rating", 0)   # +1 or -1
                try:
                    from memory.user_profile import get_profile
                    get_profile().record_rating(int(rating))
                    await ws.send_json({"type": "status", "text": "Feedback recorded"})
                except Exception as e:
                    log.debug("Rating update failed: %s", e)

            elif msg_type == "audio":
                # Base64 audio from browser mic
                await ws.send_json({"type": "status", "text": "Transcribing audio..."})
                b64 = data.get("data", "").split(",")[-1]
                audio_bytes = base64.b64decode(b64)

                if _conversation_engine:
                    text = await _conversation_engine.transcribe(audio_bytes)
                    await ws.send_json({"type": "status", "text": f"Heard: {text[:70]}"})

                    if text:
                        meta = {"think_steps": []}

                        async for chunk in _conversation_engine.stream_response(
                            text,
                            session_id,
                            status_callback=_make_status_cb(ws, meta),
                            meta=meta,
                        ):
                            await ws.send_json({"type": "chunk", "text": chunk})

                        await ws.send_json({"type": "done", **meta})

    except WebSocketDisconnect:
        pass
    except Exception as e:
        log.error("WebSocket error: %s", e)


@app.websocket("/ws/agent")
async def agent_websocket_endpoint(ws: WebSocket):
    """
    WebSocket endpoint for MinimalAgentLoop.

    Client → Server messages:
        {"type": "agent_run",    "task": str, "project_path": str}
        {"type": "agent_cancel"}

    Server → Client messages:
        {"type": "agent_start",  "task": str, "project_path": str}
        {"type": "agent_event",  "text": str}
        {"type": "agent_done",   "session_id": str, "iterations": int,
                                  "summary": str, "success_rate": float}
        {"type": "agent_error",  "text": str}
    """
    await ws.accept()
    active_task: Optional[asyncio.Task] = None

    try:
        while True:
            raw = await ws.receive_text()
            data = json.loads(raw)
            msg_type = data.get("type", "")

            if msg_type == "agent_run":
                task = data.get("task", "").strip()
                project_path_raw = data.get("project_path", "").strip()
                strategy = (data.get("strategy", "solo") or "solo").strip()

                if not task:
                    await ws.send_json({"type": "agent_error", "text": "task is required"})
                    continue

                # Expand and validate project path
                if project_path_raw:
                    expanded = os.path.realpath(os.path.expanduser(project_path_raw))
                else:
                    expanded = str(Path.home() / ".jarvis" / "code_agent" / "workspace")

                if not os.path.isdir(expanded):
                    await ws.send_json({
                        "type": "agent_error",
                        "text": f"Directory not found: {expanded}",
                    })
                    continue

                agent_config = {
                    "context_window": 131_072,
                    "max_exec_time": 120,
                    "sandbox_mode": "subprocess",
                }

                repo_preflight = "workspace only"
                try:
                    git_probe = subprocess.run(
                        ["git", "-C", expanded, "rev-parse", "--is-inside-work-tree"],
                        capture_output=True,
                        text=True,
                        timeout=2,
                    )
                    if git_probe.returncode == 0 and git_probe.stdout.strip() == "true":
                        git_status = subprocess.run(
                            ["git", "-C", expanded, "status", "--short", "--branch"],
                            capture_output=True,
                            text=True,
                            timeout=2,
                        )
                        status_lines = [line for line in git_status.stdout.splitlines() if line.strip()]
                        branch = status_lines[0] if status_lines else "git repo"
                        dirty = max(0, len(status_lines) - 1)
                        repo_preflight = f"{branch} · {dirty} dirty path(s)"
                    else:
                        repo_preflight = "not a git repo · sandboxed workspace access"
                except Exception as preflight_err:
                    repo_preflight = f"preflight unavailable · {preflight_err}"

                await ws.send_json({
                    "type": "agent_start",
                    "task": task,
                    "project_path": expanded,
                    "context_window": agent_config["context_window"],
                    "strategy": strategy,
                    "sandbox_mode": agent_config["sandbox_mode"],
                })
                await ws.send_json({
                    "type": "agent_event",
                    "message": "workspace preflight",
                    "stage": "safety",
                    "status": "done",
                    "detail": repo_preflight[:220],
                })

                try:
                    from agents.loop import MinimalAgentLoop
                    import agents.config as _ac
                    from agents.integrations.llm import chat_completion
                    from agents.strategy_registry import (
                        StrategyContext,
                        get_agent_strategy,
                        get_agent_strategy_names,
                    )
                    agent_config["providers"] = _ac.PROVIDERS
                    if strategy not in set(get_agent_strategy_names()):
                        strategy = "solo"
                except Exception as init_err:
                    log.error("Agent init failed: %s", init_err)
                    await ws.send_json({
                        "type": "agent_error",
                        "text": f"Agent initialisation failed: {init_err}",
                    })
                    continue

                async def _forward_status(raw_msg: str) -> None:
                    try:
                        payload = json.loads(raw_msg)
                        if isinstance(payload, dict):
                            payload = dict(payload)
                            payload.pop("type", None)
                            await ws.send_json({"type": "agent_event", **payload})
                            return
                    except Exception:
                        pass
                    await ws.send_json({"type": "agent_event", "text": str(raw_msg)})

                async def _llm_text(messages, *, provider="gemma3_12b", max_tokens=1200, temperature=0.3):
                    text = ""
                    async for chunk in chat_completion(
                        provider=provider,
                        messages=messages,
                        tools=None,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        stream=True,
                    ):
                        if chunk.get("content"):
                            text += chunk["content"]
                    return text.strip()

                try:
                    strategy_context = StrategyContext(
                        task=task,
                        project_path=expanded,
                        agent_config=agent_config,
                        emit=ws.send_json,
                        forward_status=_forward_status,
                        llm_text=_llm_text,
                        agent_cls=MinimalAgentLoop,
                    )
                    active_task = asyncio.create_task(
                        get_agent_strategy(strategy)(strategy_context)
                    )
                    result = await active_task
                except Exception as strategy_err:
                    await ws.send_json({
                        "type": "agent_error",
                        "text": f"{strategy} strategy failed: {strategy_err}",
                    })
                    continue

                await ws.send_json({
                    "type":         "agent_done",
                    "session_id":   result.session_id,
                    "iterations":   result.iterations,
                    "summary":      result.summary,
                    "final_response": result.final_response,
                    "success_rate": result.success_rate,
                    "tool_count":   result.tool_count,
                })

            elif msg_type == "agent_cancel":
                if active_task and not active_task.done():
                    active_task.cancel()
                    await ws.send_json({
                        "type": "agent_error",
                        "text": "Agent cancelled by user.",
                    })

    except WebSocketDisconnect:
        if active_task and not active_task.done():
            active_task.cancel()
    except Exception as exc:
        log.error("Agent WebSocket error: %s", exc, exc_info=True)
        try:
            await ws.send_json({"type": "agent_error", "text": str(exc)})
        except Exception:
            pass


@app.post("/query")
async def query_endpoint(text: str = Form(...)):
    """REST endpoint for iPhone Shortcuts text queries."""
    if not _conversation_engine:
        raise HTTPException(503, "Engine not ready")
    response_text = ""
    async for chunk in _conversation_engine.stream_response(text, "api"):
        response_text += chunk
    return {"response": response_text}



@app.post("/scan")
async def scan_endpoint(image: UploadFile = File(...)):
    """iPhone camera scan → Gemini Vision → save to Obsidian."""
    from perception.vision import scan_and_save
    img_bytes = await image.read()
    text, path = await scan_and_save(img_bytes, source="iphone")
    return {"text": text, "saved_to": str(path)}


@app.post("/ingest")
async def ingest_endpoint(file: UploadFile = File(...)):
    """Upload PDF or text for ingestion into KB."""
    data = await file.read()
    filename = file.filename or "upload"

    if filename.lower().endswith(".pdf"):
        from pipeline.ingestion import ingest_pdf_bytes
        n = await asyncio.get_event_loop().run_in_executor(
            None, ingest_pdf_bytes, data, filename
        )
    else:
        text = data.decode("utf-8", errors="ignore")
        from memory.semantic import ingest_text
        n = ingest_text(text, source=filename)

    return {"chunks_ingested": n, "source": filename}


@app.get("/media/{filename}")
async def serve_media(filename: str):
    """Serve generated media files."""
    media_dir = Path.home() / ".jarvis" / "media"
    filepath = media_dir / filename
    if not filepath.exists():
        raise HTTPException(404, "Media file not found")
    mime, _ = mimetypes.guess_type(str(filepath))
    return Response(
        content=filepath.read_bytes(),
        media_type=mime or "application/octet-stream"
    )


@app.get("/status")
async def status_endpoint():
    from memory.semantic import get_stats
    from config import GROQ_API_KEY, DEEPGRAM_API_KEY
    # Voice is available if at least one STT provider is configured or offline whisper exists
    import subprocess
    has_stt_cloud  = bool(GROQ_API_KEY or DEEPGRAM_API_KEY)
    has_whisper_cpp = subprocess.run(
        ["which", "whisper-cpp"], capture_output=True
    ).returncode == 0
    # Rate-limit/provider state lives at GET /providers/health — this route
    # used to independently compute and ship the identical get_limiter().status()
    # payload under a different key ("rate_limits") that nothing here reads.
    return {
        "timestamp":       datetime.now().isoformat(),
        "voice_available": has_stt_cloud or has_whisper_cpp,
        "kb_stats":        get_stats(),
    }


@app.post("/transcribe")
async def transcribe_endpoint(audio: UploadFile = File(...)):
    """
    Transcribe browser-recorded audio (webm/opus) → text.
    Used by the web UI mic button via MediaRecorder API.
    """
    if not _conversation_engine:
        raise HTTPException(status_code=503, detail="Engine not ready")
    try:
        audio_bytes = await audio.read()
        if not audio_bytes:
            raise HTTPException(status_code=400, detail="Empty audio")
        text = await _conversation_engine._stt.transcribe(audio_bytes)
        return {"text": text or ""}
    except HTTPException:
        raise
    except Exception as e:
        log.error("Transcription error: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/memory")
async def memory_endpoint(query: str = "recent"):
    from memory.episodic import recall
    edus = recall(query, top_k=20)
    return {
        "edus": [
            {
                "text": e.get("text", ""),
                "type": e.get("metadata", {}).get("type", ""),
                "date": e.get("metadata", {}).get("created_iso", "")[:10],
                "score": round(e.get("weighted_score", 0), 3),
            }
            for e in edus
        ]
    }


# ─── OpenClaw webhook ─────────────────────────────────────────────────────────
# OpenClaw (self-hosted messaging gateway) routes messages from Telegram,
# Discord, WhatsApp, Slack → Jarvis → back to the platform.
# Deploy: run openclaw pointed at http://<this-host>:8765/openclaw/webhook
# Format: POST body is {"message": "...", "sender": "...", "platform": "..."}
# Response: {"reply": "..."}

class _OpenClawPayload(BaseModel):
    message: str
    sender: str = "user"
    platform: str = "unknown"
    session_id: str = ""


@app.post("/openclaw/webhook")
async def openclaw_webhook(payload: _OpenClawPayload):
    """
    Receive messages from OpenClaw gateway and return Jarvis responses.
    This makes Jarvis accessible via Telegram, Discord, WhatsApp, Slack.
    """
    if not _conversation_engine:
        raise HTTPException(status_code=503, detail="Engine not ready")

    session = payload.session_id or f"{payload.platform}_{payload.sender}"
    log.info("OpenClaw [%s/%s]: %s", payload.platform, payload.sender, payload.message[:80])

    response_text = ""
    try:
        async for chunk in _conversation_engine.stream_response(payload.message, session):
            response_text += chunk
    except Exception as e:
        log.error("OpenClaw engine error: %s", e)
        raise HTTPException(status_code=500, detail=str(e))

    # Strip EDU blocks before sending to messaging platforms
    import re as _re
    response_text = _re.sub(r"<!--EDU_JSON.*?EDU_JSON-->", "", response_text, flags=_re.DOTALL).strip()

    return {"reply": response_text, "platform": payload.platform, "sender": payload.sender}


# ─── Helper coroutines ────────────────────────────────────────────────────────

async def _send_follow_ups(ws, query: str, response_text: str):
    """Generate 3 follow-up question suggestions via fast model and send to browser."""
    if not _conversation_engine or not response_text.strip():
        return
    try:
        # Avoid routing through the main router to prevent duplicate "Routing query" logs
        # and any chance of conflicting stream state.
        from config import (
            GROQ_API_KEY, CEREBRAS_API_KEY, SAMBANOVA_API_KEY,
            GEMINI_API_KEY, OPENROUTER_API_KEY,
        )
        from inference.providers import Provider, chat_completion

        def _pick_provider() -> Provider:
            if GROQ_API_KEY:
                return Provider.GROQ_LLAMA
            if CEREBRAS_API_KEY:
                return Provider.CEREBRAS_QWEN
            if SAMBANOVA_API_KEY:
                return Provider.SAMBANOVA_LLAMA
            if GEMINI_API_KEY:
                return Provider.GEMINI_VISION
            if OPENROUTER_API_KEY:
                return Provider.OPENROUTER_GLM
            return Provider.OFFLINE_QWEN

        prompt_msgs = [{
            "role": "user",
            "content": (
                f"Given this Q&A, suggest 3 short follow-up questions the researcher might ask next.\n"
                f"Return ONLY a valid JSON array of 3 strings. No explanation, no markdown.\n\n"
                f"Q: {query[:200]}\nA: {response_text[:400]}"
            )
        }]
        provider = _pick_provider()
        raw = ""
        async for chunk in chat_completion(
            provider,
            prompt_msgs,
            max_tokens=120,
            temperature=0.2,
            stream=False,
        ):
            raw += chunk
        raw = raw.strip()
        # Extract JSON array robustly
        start, end = raw.find("["), raw.rfind("]")
        if start != -1 and end != -1:
            items = json.loads(raw[start:end + 1])
            items = [str(i) for i in items if isinstance(i, str)][:3]
            if items:
                await ws.send_json({"type": "follow_ups", "items": items})
    except Exception as exc:
        log.debug("Follow-up generation skipped: %s", exc)


async def _save_session_turn(session_id: str, query: str, response: str, meta: dict):
    """Append a Q/A turn to the session file for history/export."""
    try:
        sessions_dir = Path.home() / ".jarvis" / "sessions"
        sessions_dir.mkdir(parents=True, exist_ok=True)
        session_file = sessions_dir / f"{session_id}.jsonl"
        record = {
            "ts":       datetime.now().isoformat(),
            "query":    query,
            "response": response,
            "tier":     meta.get("tier", ""),
            "intent":   meta.get("intent", ""),
            "latency":  meta.get("latency_ms", 0),
            "sources":  meta.get("sources", []),
            "think_steps": meta.get("think_steps", []),
        }
        with session_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as exc:
        log.debug("Session save failed: %s", exc)


# ─── New endpoints ────────────────────────────────────────────────────────────

@app.get("/providers/health")
async def providers_health():
    """Circuit-breaker state and daily budget remaining per provider."""
    from inference.rate_limiter import get_limiter
    status = get_limiter().status()
    return {"providers": status}


@app.get("/sessions")
async def list_sessions():
    """List last 15 session files with metadata."""
    sessions_dir = Path.home() / ".jarvis" / "sessions"
    if not sessions_dir.exists():
        return {"sessions": []}
    files = sorted(sessions_dir.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:15]
    result = []
    for f in files:
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
            if not lines:
                continue
            rec = json.loads(lines[0])
            started_at = rec.get("ts") or ""
            if not started_at:
                started_at = datetime.fromtimestamp(f.stat().st_mtime).isoformat()
            turns = len(lines)
            first_query = rec.get("query", "") or ""
            result.append({
                "id":       f.stem,
                "started_at": started_at,
                "turns":    turns,
                "first_query": first_query[:80],
                # Backward-compat fields
                "date":     started_at[:10],
                "preview":  first_query[:80],
            })
        except Exception:
            pass
    return {"sessions": result}


@app.get("/session/{sid}")
async def get_session(sid: str):
    """Load full session turns."""
    sessions_dir = Path.home() / ".jarvis" / "sessions"
    # Sanitize path
    sid = "".join(c for c in sid if c.isalnum() or c in "_-")
    session_file = sessions_dir / f"{sid}.jsonl"
    if not session_file.exists():
        raise HTTPException(404, "Session not found")
    turns = []
    for line in session_file.read_text(encoding="utf-8").splitlines():
        try:
            turns.append(json.loads(line))
        except Exception:
            pass
    return {"session_id": sid, "turns": turns}


@app.delete("/session/{sid}")
async def delete_session(sid: str):
    """Delete a session file."""
    sessions_dir = Path.home() / ".jarvis" / "sessions"
    sid = "".join(c for c in sid if c.isalnum() or c in "_-")
    session_file = sessions_dir / f"{sid}.jsonl"
    if not session_file.exists():
        raise HTTPException(404, "Session not found")
    try:
        session_file.unlink()
    except Exception as exc:
        log.error("Failed to delete session %s: %s", sid, exc)
        raise HTTPException(500, "Failed to delete session")
    return {"ok": True}


@app.get("/export/md")
async def export_session_md(session_id: str = ""):
    """Export a session as a downloadable Markdown file."""
    if not session_id:
        raise HTTPException(400, "session_id required")
    sessions_dir = Path.home() / ".jarvis" / "sessions"
    sid = "".join(c for c in session_id if c.isalnum() or c in "_-")
    session_file = sessions_dir / f"{sid}.jsonl"
    if not session_file.exists():
        raise HTTPException(404, "Session not found")
    lines = ["# Jarvis Session Export\n"]
    for line in session_file.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
            ts = rec.get("ts", "")[:16].replace("T", " ")
            lines.append(f"## {ts}\n")
            lines.append(f"**Q:** {rec['query']}\n\n")
            lines.append(f"{rec['response']}\n\n---\n")
        except Exception:
            pass
    content = "\n".join(lines)
    return Response(
        content=content.encode("utf-8"),
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="jarvis-{sid[:12]}.md"'},
    )


@app.post("/obsidian/save")
async def obsidian_save(title: str = Form(...), content: str = Form(...)):
    """Save content to Obsidian Inbox with YAML frontmatter."""
    from config import OBSIDIAN_INBOX
    try:
        OBSIDIAN_INBOX.mkdir(parents=True, exist_ok=True)
        safe_title = re.sub(r'[^\w\s-]', '', title).strip().replace(" ", "-")[:60] or "untitled"
        now_str = datetime.now().strftime("%Y%m%d-%H%M%S")
        filename = f"{now_str}-{safe_title}.md"
        body = (
            f"---\n"
            f"title: {title}\n"
            f"source: jarvis\n"
            f"created: {datetime.now().isoformat()}\n"
            f"---\n\n"
            f"{content}\n"
        )
        (OBSIDIAN_INBOX / filename).write_text(body, encoding="utf-8")
        return {"saved": True, "path": str(OBSIDIAN_INBOX / filename)}
    except Exception as e:
        raise HTTPException(500, str(e))


@app.get("/manifest.json")
async def pwa_manifest():
    """PWA manifest for installability."""
    return JSONResponse({
        "name": "Jarvis",
        "short_name": "Jarvis",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#030507",
        "theme_color": "#3b7dd8",
        "description": "Research-grade AI assistant",
        "icons": [
            {"src": "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'%3E%3Crect width='100' height='100' rx='20' fill='%233b7dd8'/%3E%3Ctext y='.9em' font-size='80' x='10'%3EJ%3C/text%3E%3C/svg%3E",
             "sizes": "any", "type": "image/svg+xml"}
        ]
    })


@app.get("/qr")
async def qr_code():
    """Return a QR code PNG for accessing Jarvis on the local network."""
    import socket
    try:
        hostname = socket.gethostname()
        local_ip = socket.gethostbyname(hostname)
    except Exception:
        local_ip = "localhost"
    url = f"http://{local_ip}:{WEB_PORT}"
    # Try to generate QR with qrcode library; fall back to text if not installed
    try:
        import qrcode
        import io
        qr = qrcode.QRCode(box_size=6, border=2)
        qr.add_data(url)
        qr.make(fit=True)
        img = qr.make_image(fill_color="#3b7dd8", back_color="#030507")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return Response(content=buf.getvalue(), media_type="image/png",
                        headers={"X-Jarvis-URL": url})
    except ImportError:
        return JSONResponse({"url": url, "note": "install qrcode[pil] for QR image"})
