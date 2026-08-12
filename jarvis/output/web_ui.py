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
<style>
:root {
  --void: #0a0d12;
  --surface: #121826;
  --surface-raised: #182232;
  --surface-card: #1f2a3a;
  --line: rgba(255,255,255,0.08);
  --line-bright: rgba(255,255,255,0.16);
  --text: #f5f7fb;
  --text-dim: #cfd7e3;
  --text-ghost: #94a3b8;
  --accent: #5aa7ff;
  --accent-dim: rgba(90,167,255,0.18);
  --accent-glow: rgba(90,167,255,0.35);
  --accent-border: rgba(90,167,255,0.45);
  --code-bg: #0f141c;
  --green: #34d399;
  --amber: #fbbf24;
  --red: #fb7185;
  --purple: #c4b5fd;
  --sidebar-w: 280px;
  --radius: 10px;
  --radius-sm: 6px;
}

/* ── Reset ─────────────────────────────────────────────────────── */
*, *::before, *::after { margin: 0; padding: 0; box-sizing: border-box; }

html, body {
  width: 100%; height: 100%;
  background:
    radial-gradient(1200px 900px at 10% -20%, rgba(90,167,255,0.18), transparent 60%),
    radial-gradient(900px 700px at 90% 0%, rgba(52,211,153,0.12), transparent 55%),
    var(--void);
  color: var(--text);
  font-family: 'IBM Plex Sans', system-ui, sans-serif;
  font-size: 16px;
  line-height: 1.8;
  overflow: hidden;
  -webkit-font-smoothing: antialiased;
}

body { display: flex; flex-direction: column; }

/* ── Header ────────────────────────────────────────────────────── */
.header {
  height: 48px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 20px;
  background: rgba(10,13,18,0.9);
  backdrop-filter: blur(20px);
  -webkit-backdrop-filter: blur(20px);
  border-bottom: 1px solid var(--line);
  flex-shrink: 0;
  position: relative;
  z-index: 10;
}

.header-left {
  font-family: 'IBM Plex Mono', monospace;
  font-weight: 600;
  font-size: 12px;
  letter-spacing: 0.22em;
  color: var(--text);
  display: flex;
  align-items: center;
  gap: 10px;
}

.header-left::before {
  content: '';
  display: block;
  width: 7px; height: 7px;
  border-radius: 50%;
  background: var(--accent);
  box-shadow: 0 0 8px var(--accent-glow);
}

.header-center {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
  color: var(--text-dim);
  font-family: 'IBM Plex Mono', monospace;
  letter-spacing: 0.03em;
}

.header-multi-agent {
  margin-left: 8px;
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid transparent;
  background: rgba(255,255,255,0.05);
  font-size: 10px;
  font-family: 'IBM Plex Mono', monospace;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  color: var(--text-ghost);
  transition: border 0.2s ease, background 0.2s ease, color 0.2s ease;
}
.header-multi-agent.active {
  border-color: rgba(90,167,255,0.45);
  color: var(--accent);
  background: rgba(90,167,255,0.14);
}

.status-dot {
  width: 5px; height: 5px;
  border-radius: 50%;
  background: var(--green);
  transition: background 0.3s;
  flex-shrink: 0;
}
.status-dot.thinking {
  background: var(--accent);
  animation: pulse 1.4s ease-in-out infinite;
}
.status-dot.offline { background: var(--text-ghost); }

@keyframes pulse {
  0%, 100% { opacity: 1; box-shadow: 0 0 0 0 var(--accent-glow); }
  50% { opacity: 0.7; box-shadow: 0 0 0 4px transparent; }
}

.header-right { display: flex; gap: 4px; }

.icon-btn {
  width: 30px; height: 30px;
  display: flex; align-items: center; justify-content: center;
  border: none;
  background: transparent;
  color: var(--text-ghost);
  cursor: pointer;
  transition: color 0.15s, background 0.15s;
  border-radius: var(--radius-sm);
}
.icon-btn:hover { color: var(--text); background: var(--line); }
.icon-btn svg { width: 16px; height: 16px; }

/* ── Chat container ────────────────────────────────────────────── */
.chat-container { flex: 1; display: flex; flex-direction: column; overflow: hidden; }

.messages {
  flex: 1;
  overflow-y: auto;
  padding: 36px max(28px, calc(50% - 520px));
  display: flex;
  flex-direction: column;
  gap: 26px;
  scroll-behavior: smooth;
}

.messages::-webkit-scrollbar { width: 4px; }
.messages::-webkit-scrollbar-track { background: transparent; }
.messages::-webkit-scrollbar-thumb { background: var(--line-bright); border-radius: 4px; }
.messages::-webkit-scrollbar-thumb:hover { background: var(--text-ghost); }

/* ── Thinking panel ────────────────────────────────────────────── */
.thinking-panel {
  margin-top: 12px;
  padding: 12px 14px;
  background: linear-gradient(180deg, rgba(90,167,255,0.16), rgba(90,167,255,0.08));
  border: 1px solid rgba(90,167,255,0.38);
  border-radius: var(--radius-sm);
  font-size: 12px;
  color: var(--text);
  max-height: 320px;
  overflow-y: auto;
  transition: opacity 0.3s, transform 0.2s;
}

.thinking-panel.active {
  box-shadow: 0 0 0 1px rgba(90,167,255,0.08), 0 8px 24px rgba(0,0,0,0.18);
}
.thinking-panel-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
  font-family: 'IBM Plex Mono', monospace;
  font-size: 10px;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--text-ghost);
}
.thinking-panel-header .thinking-panel-title {
  color: var(--accent);
}
.thinking-panel-header .thinking-panel-ms {
  margin-left: auto;
  color: var(--text-ghost);
  letter-spacing: 0.04em;
}
.thinking-panel-empty {
  color: var(--text-ghost);
  font-family: 'IBM Plex Mono', monospace;
  font-size: 11px;
}
.multi-agent-trail {
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  border: 1px dashed rgba(255,255,255,0.12);
  background: rgba(10,13,20,0.6);
  display: flex;
  flex-direction: column;
  gap: 6px;
  opacity: 0.86;
  transition: opacity 0.2s;
}
.multi-agent-trail.active {
  opacity: 1;
  border-color: rgba(90,167,255,0.5);
}
.multi-agent-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: var(--text-ghost);
  letter-spacing: 0.08em;
  text-transform: uppercase;
  font-family: 'IBM Plex Mono', monospace;
}
.multi-agent-steps {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.multi-agent-step {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
  color: var(--text);
  padding: 4px 6px;
  border-radius: var(--radius-xs);
  background: rgba(255,255,255,0.05);
  border: 1px solid rgba(255,255,255,0.05);
}
.multi-agent-step-label {
  font-weight: 600;
}
.multi-agent-step-detail {
  font-size: 11px;
  color: var(--text-dim);
}
.multi-agent-step-highlight {
  border-color: rgba(90,167,255,0.55);
  background: rgba(90,167,255,0.08);
  box-shadow: inset 0 0 0 1px rgba(90,167,255,0.12);
}
.thinking-timeline {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.thinking-step-row {
  display: grid;
  grid-template-columns: auto 1fr auto;
  gap: 8px;
  align-items: start;
  padding: 8px 10px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: rgba(255,255,255,0.02);
}
.thinking-step-row.active {
  border-color: rgba(90,167,255,0.42);
  background: rgba(90,167,255,0.08);
}
.thinking-step-icon {
  width: 18px;
  text-align: center;
  font-family: 'IBM Plex Mono', monospace;
  color: var(--accent);
}
.thinking-step-body {
  min-width: 0;
}
.thinking-step-label {
  font-family: 'IBM Plex Mono', monospace;
  font-size: 11px;
  color: var(--text);
  line-height: 1.35;
}
.thinking-step-detail {
  margin-top: 2px;
  font-size: 11px;
  color: var(--text-ghost);
  line-height: 1.4;
}
.thinking-step-ms {
  font-family: 'IBM Plex Mono', monospace;
  font-size: 10px;
  color: var(--text-ghost);
  white-space: nowrap;
}

/* timing badge (e.g. · 73032ms) — readable but secondary */
.thinking-summary {
  font-size: 11.5px;
  color: var(--text-dim);
  cursor: pointer;
  transition: color 0.15s;
  font-family: 'IBM Plex Mono', monospace;
  letter-spacing: 0.03em;
}
.thinking-summary:hover { color: var(--text); }

/* ── User message ──────────────────────────────────────────────── */
.message.user {
  display: flex;
  justify-content: flex-end;
  margin-left: 15%;
}

.user-bubble {
  max-width: 62%;
  padding: 11px 16px;
  background: var(--surface-card);
  border: 1px solid var(--line-bright);
  border-radius: var(--radius) var(--radius-sm) var(--radius) var(--radius);
  color: var(--text);
  font-size: 15px;
  line-height: 1.8;
}

.user-time {
  font-family: 'IBM Plex Mono', monospace;
  font-size: 10px;
  color: var(--text-ghost);
  margin-top: 5px;
  text-align: right;
}

/* ── Response ──────────────────────────────────────────────────── */
.message.response {
  display: flex;
  justify-content: flex-start;
}

.response-content {
  width: 100%;
  padding: 0 0 4px 0;
}

.message.user + .message.response { margin-top: -4px; }

.response-text {
  color: var(--text);
  font-size: 16.5px;
  line-height: 1.9;
  word-wrap: break-word;
  overflow-wrap: break-word;
}
.response-text.conversational { font-size: 16px; line-height: 1.9; }
.response-text.research { font-size: 16.5px; }
.response-text.code-heavy { font-size: 15px; }
.response-text.streaming {
  color: var(--text); white-space: pre-wrap; word-wrap: break-word; opacity: 0.9;
}

/* ── Markdown typography ───────────────────────────────────────── */
.response-text h1 {
  font-size: 20px; font-weight: 700;
  margin-top: 36px; margin-bottom: 14px;
  color: var(--text); letter-spacing: -0.025em;
  background: linear-gradient(135deg, var(--text) 0%, var(--text-dim) 100%);
  -webkit-background-clip: text; -webkit-text-fill-color: transparent; background-clip: text;
}
.response-text h2 {
  font-size: 16.5px; font-weight: 600;
  margin-top: 30px; margin-bottom: 10px;
  color: var(--text);
  border-bottom: 1px solid var(--line-bright);
  padding-bottom: 7px; letter-spacing: -0.01em;
}
.response-text h3 {
  font-size: 14.5px; font-weight: 600;
  margin-top: 24px; margin-bottom: 8px;
  color: var(--text-dim);
}
.response-text h4 {
  font-size: 12px; font-weight: 600;
  margin-top: 18px; margin-bottom: 6px;
  color: var(--text-ghost);
  text-transform: uppercase; letter-spacing: 0.08em;
}
.response-text > h1:first-child,
.response-text > h2:first-child,
.response-text > h3:first-child { margin-top: 0; }

.response-text p { margin-bottom: 12px; }

.response-text ul, .response-text ol {
  margin-left: 22px; margin-bottom: 14px; padding-left: 4px;
}
.response-text li { margin-bottom: 8px; padding-left: 4px; line-height: 1.8; }
.response-text li > p { margin-bottom: 4px; }
.response-text li + li { padding-top: 1px; }

.response-text code {
  background: var(--code-bg);
  padding: 2px 6px;
  border-radius: 4px;
  font-family: 'IBM Plex Mono', monospace;
  font-size: 12.5px;
  border: 1px solid var(--line-bright);
  color: #cfe3ff;
}
.response-text pre {
  margin: 16px 0; border-radius: var(--radius);
  overflow-x: auto;
  background: var(--code-bg);
  border: 1px solid var(--line-bright);
  box-shadow: 0 4px 24px rgba(0,0,0,0.4);
}
.response-text pre code {
  background: none; padding: 14px 18px;
  display: block; color: var(--text); font-size: 12.5px; line-height: 1.7;
}

/* Code block header */
.code-header {
  display: flex; justify-content: space-between; align-items: center;
  padding: 8px 14px;
  background: rgba(255,255,255,0.03);
  border-bottom: 1px solid var(--line);
  font-family: 'IBM Plex Mono', monospace; font-size: 11px; color: var(--text-ghost);
  border-radius: var(--radius) var(--radius) 0 0;
}
.code-lang { color: var(--accent); opacity: 0.7; }
.code-copy {
  background: none; border: none; color: var(--text-ghost);
  cursor: pointer; padding: 3px 8px; transition: color 0.15s;
  font-family: 'IBM Plex Mono', monospace; font-size: 11px; border-radius: 4px;
}
.code-copy:hover { color: var(--accent); background: var(--accent-dim); }

/* KaTeX */
.katex-display {
  margin: 20px 0; padding: 18px 24px;
  background: var(--surface-raised);
  border-radius: var(--radius);
  border: 1px solid var(--line);
  overflow-x: auto; text-align: center;
}
.katex-display > .katex { font-size: 15px; }
.katex { font-size: 14px; color: var(--text); }
.response-text p:has(.katex-display) { margin-bottom: 0; }
.response-text p:has(.katex-display) + p { margin-top: 4px; }

.response-text strong { color: var(--text); font-weight: 600; }
.response-text em { color: var(--text-dim); font-style: italic; }
.response-text a {
  color: var(--accent); text-decoration: none;
  border-bottom: 1px solid var(--accent-dim); transition: border-color 0.15s;
}
.response-text a:hover { border-bottom-color: var(--accent); }
.response-text hr { border: none; border-top: 1px solid var(--line); margin: 28px 0; }

/* Mermaid */
.mermaid {
  display: flex; justify-content: center;
  margin: 20px 0; padding: 20px;
  background: var(--code-bg);
  border: 1px solid var(--line);
  border-radius: var(--radius); overflow-x: auto;
}
.mermaid svg { background: transparent; }

/* Blockquotes */
.response-text blockquote {
  margin: 14px 0; padding: 12px 18px;
  border-left: 2px solid var(--accent);
  background: var(--accent-dim);
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
  font-style: italic; color: var(--text-dim);
}

/* Tables */
.response-text table {
  border-collapse: collapse; width: 100%; margin: 16px 0; font-size: 13.5px;
  border-radius: var(--radius); overflow: hidden; border: 1px solid var(--line);
}
.response-text th {
  background: var(--surface-raised);
  color: var(--text-dim);
  font-family: 'IBM Plex Mono', monospace;
  font-size: 11px; letter-spacing: 0.06em; text-transform: uppercase;
  padding: 9px 13px; text-align: left; border-bottom: 1px solid var(--line-bright);
}
.response-text td {
  padding: 9px 13px;
  border-bottom: 1px solid var(--line); vertical-align: top; line-height: 1.65;
  color: var(--text-dim);
}
.response-text tr:last-child td { border-bottom: none; }
.response-text tr:hover td { background: rgba(59,130,246,0.03); }

/* Metadata row */
.response-meta {
  display: flex; gap: 14px; margin-top: 14px; align-items: center;
  font-family: 'IBM Plex Mono', monospace; font-size: 11px; color: var(--text-ghost);
  opacity: 0.75;
}
.meta-latency { color: var(--text-ghost); letter-spacing: 0.02em; }
.meta-tier { color: var(--accent); opacity: 0.5; font-size: 10.5px; letter-spacing: 0.08em; }

/* Sources */
.sources-row {
  margin-top: 14px; padding-top: 10px;
  border-top: 1px solid var(--line);
  font-family: 'IBM Plex Mono', monospace; font-size: 11.5px; color: var(--text-dim);
  overflow: hidden; white-space: nowrap; text-overflow: ellipsis;
}
.sources-row a { color: var(--accent); text-decoration: none; margin-right: 12px; }
.sources-row a:hover { text-decoration: underline; }
.source-verify-shell {
  margin-top: 14px;
  padding: 12px 14px;
  border: 1px solid var(--line-bright);
  border-radius: var(--radius-sm);
  background: rgba(255,255,255,0.02);
}
.source-verify-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
  font-family: 'IBM Plex Mono', monospace;
  font-size: 10.5px;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--text-ghost);
}
.source-verify-grid {
  display: grid;
  gap: 10px;
}
.source-verify-card {
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-card);
}
.source-verify-topline {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
  flex-wrap: wrap;
}
.source-verify-badge {
  padding: 2px 7px;
  border-radius: 999px;
  border: 1px solid var(--accent-border);
  background: var(--accent-dim);
  color: var(--accent);
  font-family: 'IBM Plex Mono', monospace;
  font-size: 9px;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}
.source-verify-year {
  font-family: 'IBM Plex Mono', monospace;
  font-size: 10px;
  color: var(--text-ghost);
}
.source-verify-title {
  font-size: 12px;
  line-height: 1.5;
  color: var(--text);
  margin-bottom: 6px;
}
.source-verify-link {
  display: inline-block;
  max-width: 100%;
  overflow-wrap: anywhere;
  color: var(--accent);
  font-family: 'IBM Plex Mono', monospace;
  font-size: 11px;
  text-decoration: none;
}
.source-verify-link:hover,
.source-verify-link:focus-visible {
  text-decoration: underline;
}

/* Visualize button */
.visualize-btn {
  margin-top: 10px; padding: 6px 12px;
  background: transparent;
  border: 1px solid var(--accent-border);
  color: var(--accent);
  font-family: 'IBM Plex Mono', monospace; font-size: 11px;
  border-radius: var(--radius-sm); cursor: pointer; transition: all 0.15s;
}
.visualize-btn:hover { background: var(--accent-dim); }

/* Upload pill */
.upload-pill {
  display: flex; align-items: center; gap: 8px;
  padding: 5px 12px;
  background: var(--surface-card);
  border: 1px solid var(--line-bright);
  border-radius: 20px; font-size: 12px; color: var(--text-dim);
  margin-bottom: 8px; width: fit-content;
}
.upload-close {
  background: none; border: none; color: var(--text-ghost); cursor: pointer; padding: 0; font-size: 14px;
}
.upload-close:hover { color: var(--red); }

/* ── Input area ────────────────────────────────────────────────── */
.input-area {
  padding: 12px max(28px, calc(50% - 480px)) 20px;
  background: linear-gradient(to top, var(--void) 80%, transparent);
  flex-shrink: 0;
}

.input-wrapper {
  max-width: 960px;
  margin: 0 auto;
  background: var(--surface);
  border: 1px solid var(--line-bright);
  border-radius: 14px;
  transition: border-color 0.2s, box-shadow 0.2s;
}
.input-wrapper:focus-within {
  border-color: var(--accent-border);
  box-shadow: 0 0 0 3px var(--accent-dim);
}
.input-inner {
  display: flex; align-items: flex-end; gap: 8px; padding: 12px 14px;
}
.textarea-wrapper {
  flex: 1; display: flex; align-items: center; min-height: 36px;
}
textarea {
  flex: 1; background: transparent; border: none;
  color: var(--text);
  font-family: 'IBM Plex Sans', system-ui, sans-serif; font-size: 14px;
  resize: none; max-height: 130px; outline: none; padding: 0 6px;
  line-height: 1.6;
}
textarea::placeholder { color: var(--text-dim); opacity: 0.7; }

.input-actions { display: flex; gap: 6px; }

.mic-btn, .send-btn {
  width: 32px; height: 32px;
  display: flex; align-items: center; justify-content: center;
  border: none; cursor: pointer;
  border-radius: var(--radius-sm); transition: all 0.15s;
}
.mic-btn { background: transparent; color: var(--text-ghost); }
.mic-btn:hover { color: var(--text); background: var(--line); }
.mic-btn.recording {
  color: var(--red);
  background: rgba(244,63,94,0.12);
  animation: mic-pulse 1s ease-in-out infinite;
}
@keyframes mic-pulse {
  0%, 100% { box-shadow: 0 0 0 0 rgba(244,63,94,0.3); }
  50% { box-shadow: 0 0 0 5px rgba(244,63,94,0); }
}
.mic-btn.unavailable { opacity: 0.2; cursor: not-allowed; }
.send-btn {
  background: var(--accent);
  color: white;
  box-shadow: 0 2px 8px rgba(59,130,246,0.35);
}
.send-btn:hover { background: #2563eb; box-shadow: 0 4px 14px rgba(59,130,246,0.45); }
.send-btn:active { transform: scale(0.94); }
.mic-btn svg, .send-btn svg { width: 16px; height: 16px; }

.input-hint {
  text-align: center;
  font-family: 'IBM Plex Mono', monospace; font-size: 10.5px;
  color: var(--text-ghost); margin-top: 7px; letter-spacing: 0.02em;
}

/* ── Mode bar ──────────────────────────────────────────────────── */
.mode-bar {
  display: flex; gap: 6px; overflow-x: auto; padding: 2px 0 10px;
  max-width: 960px; margin: 0 auto;
  scrollbar-width: none;
  -webkit-overflow-scrolling: touch;
}
.mode-bar::-webkit-scrollbar { display: none; }
.mode-pill {
  display: inline-flex; align-items: center; gap: 5px;
  padding: 5px 11px; border-radius: 20px; cursor: pointer; white-space: nowrap;
  font-family: 'IBM Plex Sans', sans-serif; font-size: 12px; font-weight: 500;
  border: 1px solid var(--line-bright); background: var(--surface-card);
  color: var(--text-ghost); transition: all 0.15s; user-select: none;
  position: relative;
}
.mode-pill:hover { border-color: var(--accent-border); color: var(--text); background: var(--surface-raised); }
.mode-pill.active {
  background: rgba(90,167,255,0.15); border-color: var(--accent);
  color: var(--accent); box-shadow: 0 0 0 1px var(--accent-dim);
}
.mode-pill .pill-icon { font-size: 13px; line-height: 1; }
.mode-pill .pill-hint {
  display: none; position: absolute; bottom: calc(100% + 8px); left: 50%;
  transform: translateX(-50%); background: var(--surface-card);
  border: 1px solid var(--line-bright); border-radius: 8px;
  padding: 7px 10px; font-size: 11px; color: var(--text-dim);
  white-space: nowrap; z-index: 100; pointer-events: none;
  box-shadow: 0 4px 16px rgba(0,0,0,0.4);
}
.mode-pill:hover .pill-hint { display: block; }

/* Loading dots */
.loading-dots { display: inline-flex; gap: 4px; }
.dot {
  width: 4px; height: 4px; border-radius: 50%; background: var(--accent);
  animation: bounce 1.4s ease-in-out infinite;
}
.dot:nth-child(2) { animation-delay: 0.2s; }
.dot:nth-child(3) { animation-delay: 0.4s; }
@keyframes bounce { 0%, 80%, 100% { opacity: 0.2; } 40% { opacity: 1; } }

/* Media */
.media-item {
  margin-top: 10px; padding: 11px 15px;
  background: var(--surface-card); border: 1px solid var(--line);
  border-radius: var(--radius);
}
.media-title { font-family: 'IBM Plex Mono', monospace; font-size: 11px; color: var(--accent); margin-bottom: 5px; }
.media-link { color: var(--accent); text-decoration: none; font-size: 13px; }
.media-link:hover { text-decoration: underline; }
.media-meta {
  margin-top: 6px;
  font-size: 10px;
  font-family: 'IBM Plex Mono', monospace;
  color: var(--text-ghost);
  letter-spacing: 0.08em;
}

/* Citations */
sup.citation {
  color: var(--accent); font-size: 10.5px; margin: 0 1px;
  cursor: pointer; opacity: 0.8; transition: opacity 0.15s;
}
sup.citation:hover { opacity: 1; text-decoration: underline; }

/* Empty state */
.empty-state {
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  height: 100%; color: var(--text-ghost); text-align: center; padding: 40px;
  gap: 12px;
}
.empty-state-title {
  font-family: 'IBM Plex Mono', monospace;
  font-size: 13px; font-weight: 500; color: var(--text-dim);
  letter-spacing: 0.14em;
}
.empty-state-hint { font-size: 13px; color: var(--text-ghost); line-height: 1.7; }

/* ── Depth selector ────────────────────────────────────────────── */
.depth-bar {
  display: flex; align-items: center; gap: 10px;
  padding: 8px 4px 0;
  max-width: 960px; margin: 0 auto;
}
.depth-label {
  font-family: 'IBM Plex Mono', monospace; font-size: 10.5px;
  color: var(--text-ghost); letter-spacing: 0.1em; white-space: nowrap;
}
.depth-options { display: flex; gap: 3px; }

.depth-btn {
  padding: 3px 11px;
  border-radius: 20px;
  border: 1px solid var(--line);
  background: transparent;
  color: var(--text-ghost);
  font-family: 'IBM Plex Mono', monospace;
  font-size: 10.5px;
  cursor: pointer;
  transition: all 0.15s;
  letter-spacing: 0.05em;
}
.depth-btn:hover { color: var(--text-dim); border-color: var(--line-bright); }
.depth-btn.active { background: var(--accent-dim); border-color: var(--accent-border); color: var(--accent); }

/* ── Follow-up chips ───────────────────────────────────────────── */
.follow-up-chips { display: flex; gap: 7px; margin-top: 14px; flex-wrap: wrap; }
.follow-up-chip {
  padding: 5px 12px;
  border: 1px solid var(--line-bright);
  border-radius: 20px; background: transparent;
  color: var(--text-dim); font-size: 12px;
  cursor: pointer; transition: all 0.15s;
  text-align: left; max-width: 320px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.follow-up-chip:hover { background: var(--accent-dim); border-color: var(--accent-border); color: var(--text); }

/* ── Action bar ────────────────────────────────────────────────── */
.action-bar { display: flex; gap: 2px; margin-top: 10px; align-items: center; }
.action-btn {
  padding: 3px 8px; background: transparent; border: none;
  color: var(--text-dim);  /* was text-ghost — now clearly readable */
  font-family: 'IBM Plex Mono', monospace; font-size: 11px;
  cursor: pointer; border-radius: var(--radius-sm); transition: all 0.15s;
  letter-spacing: 0.03em; display: flex; align-items: center; gap: 4px;
}
.action-btn:hover { color: var(--text); background: var(--line-bright); }
.action-btn.active { color: var(--accent); }
.action-btn svg { width: 12px; height: 12px; }
.action-divider { width: 1px; height: 12px; background: var(--line-bright); margin: 0 3px; }

/* ── Citation popover ──────────────────────────────────────────── */
.citation-card {
  position: absolute; z-index: 100;
  background: var(--surface-card);
  border: 1px solid var(--line-bright);
  border-radius: var(--radius);
  padding: 10px 14px;
  min-width: 220px; max-width: 340px;
  box-shadow: 0 12px 40px rgba(0,0,0,0.7), 0 0 0 1px rgba(255,255,255,0.04);
  font-family: 'IBM Plex Mono', monospace; font-size: 11px; color: var(--text-dim);
  pointer-events: none; opacity: 0; transition: opacity 0.15s;
}
.citation-card.visible { opacity: 1; pointer-events: auto; }
.citation-card-title { color: var(--text); font-size: 12px; margin-bottom: 4px; white-space: normal; word-break: break-word; }
.citation-card-year { color: var(--text-ghost); margin-bottom: 6px; }
.citation-card-link { color: var(--accent); text-decoration: none; font-size: 11px; }
.citation-card-link:hover { text-decoration: underline; }

/* ── Collapse toggle ───────────────────────────────────────────── */
.collapse-toggle {
  display: inline-block; margin-top: 8px;
  color: var(--text-ghost); font-size: 11px;
  cursor: pointer; font-family: 'IBM Plex Mono', monospace;
  transition: color 0.15s; user-select: none; letter-spacing: 0.04em;
}
.collapse-toggle:hover { color: var(--accent); }

/* ── Adaptive formats ──────────────────────────────────────────── */
.format-research .response-content {}
.format-math .response-text { font-size: 14px; }
.format-math .katex-display {
  background: var(--surface-raised); border: 1px solid var(--line);
  border-radius: var(--radius); padding: 18px 24px; margin: 20px 0; overflow-x: auto;
}

/* Timeline */
.format-timeline .timeline-wrap { position: relative; padding-left: 24px; margin: 12px 0; }
.format-timeline .timeline-wrap::before {
  content: ''; position: absolute; left: 6px; top: 6px; bottom: 6px;
  width: 1px; background: var(--accent-dim);
}
.timeline-entry { position: relative; margin-bottom: 18px; }
.timeline-entry::before {
  content: ''; position: absolute; left: -21px; top: 6px;
  width: 7px; height: 7px; border-radius: 50%;
  background: var(--accent); box-shadow: 0 0 0 3px var(--accent-dim);
}
.timeline-date { font-family: 'IBM Plex Mono', monospace; font-size: 11px; color: var(--accent); letter-spacing: 0.08em; margin-bottom: 2px; }
.timeline-text { font-size: 13.5px; color: var(--text); line-height: 1.7; }

/* ── Methodology trace ─────────────────────────────────────────── */
.methodology-trace {
  margin-top: 14px; padding: 9px 13px;
  background: transparent; border: 1px solid var(--line-bright);
  border-radius: var(--radius-sm);
  font-family: 'IBM Plex Mono', monospace; font-size: 11.5px; color: var(--text-dim);
  cursor: pointer; transition: all 0.15s;
}
.methodology-trace:hover { border-color: var(--accent-border); color: var(--text); background: var(--accent-dim); }
.methodology-trace-body {
  display: none; margin-top: 8px; padding-top: 8px;
  border-top: 1px solid var(--line-bright); line-height: 1.9;
  color: var(--text-dim); font-size: 11.5px;
}
.methodology-trace.open .methodology-trace-body { display: block; }
.methodology-block { margin-top: 8px; }
.methodology-label {
  color: var(--text);
  font-size: 10px;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}
.methodology-list { margin-top: 4px; display: grid; gap: 4px; }
.methodology-source-link { color: var(--accent); text-decoration: none; }
.methodology-source-link:hover { text-decoration: underline; }
.methodology-claim { line-height: 1.6; }
.methodology-excerpt {
  margin-top: 2px;
  margin-left: 18px;
  color: var(--text-ghost);
  font-size: 10.5px;
  line-height: 1.55;
}
.methodology-status {
  display: inline-flex;
  align-items: center;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 10px;
  margin-right: 6px;
  border: 1px solid var(--line-bright);
}
.methodology-status.supported { color: var(--green); border-color: rgba(52,211,153,0.35); }
.methodology-status.weak { color: var(--amber); border-color: rgba(251,191,36,0.35); }
.methodology-status.unverified { color: var(--red); border-color: rgba(251,113,133,0.35); }
.trace-dot { display: inline-block; width: 6px; height: 6px; border-radius: 50%; margin-right: 4px; vertical-align: middle; }
.trace-dot.web   { background: var(--accent); }
.trace-dot.kb    { background: var(--green); }
.trace-dot.mem   { background: var(--purple); }

/* ── Reasoning trace (collapsed think panel) ───────────────────── */
.reasoning-trace {
  margin-top: 8px;
  font-family: 'IBM Plex Mono', monospace;
  font-size: 11.5px;
  color: var(--text-dim);   /* was text-ghost at 0.7 opacity — now fully readable */
  cursor: pointer;
  transition: color 0.15s;
}
.reasoning-trace:hover { color: var(--text); }
.reasoning-steps {
  display: none;
  margin-top: 8px;
  padding: 8px 14px;
  border-left: 2px solid var(--accent-border);
  line-height: 1.9;
  color: var(--text-dim);
  font-size: 12px;
}
.reasoning-trace.open .reasoning-steps { display: block; }
.reasoning-trace-label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 10.5px;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}
.reasoning-trace-count {
  color: var(--accent);
}
.session-think-step {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 2px 0;
  border-bottom: 1px solid rgba(255,255,255,0.06);
  font-size: 11px;
  font-family: 'IBM Plex Mono', monospace;
  color: var(--text-ghost);
}
.session-think-step:last-child { border-bottom: none; }
.session-think-step-text { flex: 1; }
.session-think-step-highlight { color: var(--accent); }
.session-think-step-badge {
  padding: 1px 6px;
  border-radius: 999px;
  border: 1px solid rgba(90,167,255,0.4);
  font-size: 9px;
  color: var(--accent);
  letter-spacing: 0.05em;
  text-transform: uppercase;
}

/* ── Health footer ─────────────────────────────────────────────── */
.health-footer {
  display: flex; align-items: center; gap: 12px;
  padding: 4px 20px;
  background: var(--void);
  border-top: 1px solid var(--line);
  flex-shrink: 0;
  font-family: 'IBM Plex Mono', monospace; font-size: 10.5px;
  color: var(--text-ghost); overflow: hidden;
}
.health-providers { display: flex; gap: 8px; align-items: center; }
.health-dot { display: flex; align-items: center; gap: 3px; font-size: 10.5px; }
.health-dot-circle { width: 5px; height: 5px; border-radius: 50%; background: var(--text-ghost); }
.health-dot-circle.ok   { background: var(--green); }
.health-dot-circle.warn { background: var(--amber); }
.health-dot-circle.down { background: var(--red); }
.health-provider { display: flex; align-items: center; gap: 3px; font-size: 10.5px; color: var(--text-ghost); }
.health-provider .health-dot { display: inline-block; width: 5px; height: 5px; border-radius: 50%; flex-shrink: 0; }
.health-name { white-space: nowrap; text-transform: uppercase; letter-spacing: 0.04em; }
.health-budget { margin-left: auto; display: flex; align-items: center; gap: 6px; }
.health-budget-bar { width: 50px; height: 2px; background: var(--line); border-radius: 2px; overflow: hidden; }
.health-budget-fill { height: 100%; background: var(--green); border-radius: 2px; transition: width 0.3s; }

/* ── Sidebar ───────────────────────────────────────────────────── */
.sidebar {
  position: fixed; top: 0; right: 0;
  width: var(--sidebar-w); height: 100%;
  background: var(--surface);
  border-left: 1px solid var(--line);
  z-index: 200; display: flex; flex-direction: column;
  transform: translateX(var(--sidebar-w));
  transition: transform 0.22s cubic-bezier(0.4,0,0.2,1);
  backdrop-filter: blur(20px);
}
.sidebar.open { transform: translateX(0); }
.sidebar-header {
  padding: 14px 18px; border-bottom: 1px solid var(--line);
  font-family: 'IBM Plex Mono', monospace; font-size: 10.5px;
  letter-spacing: 0.12em; color: var(--text-dim);
  display: flex; justify-content: space-between; align-items: center;
}
.sidebar-close { background: none; border: none; color: var(--text-ghost); cursor: pointer; font-size: 16px; padding: 0; }
.sidebar-close:hover { color: var(--text); }
.sidebar-content { flex: 1; overflow-y: auto; padding: 10px; }
.sidebar-section-title {
  padding: 8px 8px 6px;
  font-family: 'IBM Plex Mono', monospace;
  font-size: 10px;
  letter-spacing: 0.12em;
  color: var(--text-ghost);
}
.sidebar-tool-card {
  margin: 0 4px 12px;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-raised);
}
.sidebar-tool-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--text);
  margin-bottom: 4px;
}
.sidebar-tool-desc {
  font-size: 11px;
  line-height: 1.5;
  color: var(--text-dim);
  margin-bottom: 10px;
}
.sidebar-tool-btn {
  width: 100%;
  padding: 8px 10px;
  border: 1px solid var(--accent-border);
  border-radius: var(--radius-sm);
  background: var(--accent-dim);
  color: var(--accent);
  font-family: 'IBM Plex Mono', monospace;
  font-size: 11px;
  cursor: pointer;
  transition: all 0.15s;
}
.sidebar-tool-btn:hover {
  background: var(--accent);
  color: #fff;
}
.sidebar-session-list { padding: 0 0 6px; }
.session-item {
  padding: 9px 11px; border-radius: var(--radius-sm); cursor: pointer;
  transition: background 0.12s; margin-bottom: 2px;
}
.session-item:hover { background: var(--line); }
.session-date {
  font-family: 'IBM Plex Mono', monospace; font-size: 10.5px; color: var(--text-ghost);
  margin-bottom: 2px; display: flex; justify-content: space-between; align-items: center; gap: 8px;
}
.session-preview { font-size: 12px; color: var(--text-dim); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.session-delete { background: none; border: none; color: var(--text-ghost); cursor: pointer; font-size: 12px; line-height: 1; padding: 0 2px; }
.session-delete:hover { color: var(--red); }

/* ── Shortcut modal ────────────────────────────────────────────── */
.shortcut-modal { display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.75); backdrop-filter: blur(6px); z-index: 300; align-items: center; justify-content: center; }
.shortcut-modal.open { display: flex; }
.shortcut-panel {
  background: var(--surface-card);
  border: 1px solid var(--line-bright);
  border-radius: 14px; padding: 24px 28px; min-width: 340px;
  font-family: 'IBM Plex Mono', monospace;
  box-shadow: 0 24px 80px rgba(0,0,0,0.8), 0 0 0 1px rgba(255,255,255,0.04);
}
.shortcut-title { font-size: 11px; letter-spacing: 0.14em; color: var(--text-dim); margin-bottom: 16px; }
.shortcut-row { display: flex; justify-content: space-between; align-items: center; padding: 7px 0; border-bottom: 1px solid var(--line); }
.shortcut-row:last-child { border-bottom: none; }
.shortcut-key { font-size: 11px; color: var(--accent); background: var(--accent-dim); border: 1px solid var(--accent-border); border-radius: 4px; padding: 2px 7px; }
.shortcut-desc { font-size: 11px; color: var(--text-dim); }

/* URL pill */
.url-paste-pill {
  display: flex; align-items: center; gap: 8px;
  padding: 5px 12px;
  background: var(--surface-card); border: 1px solid var(--line-bright);
  border-radius: 20px; font-size: 11px; color: var(--text-dim);
  margin-bottom: 8px; max-width: 420px; overflow: hidden;
}
.url-paste-pill .url-text {
  font-family: 'IBM Plex Mono', monospace; font-size: 11px; color: var(--text-ghost);
  flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.url-analyze-btn {
  background: var(--accent-dim); border: 1px solid var(--accent-border); color: var(--accent);
  font-size: 11px; padding: 2px 8px; border-radius: 10px; cursor: pointer;
  font-family: 'IBM Plex Mono', monospace; white-space: nowrap; transition: all 0.15s;
}
.url-analyze-btn:hover { background: var(--accent); color: white; border-color: var(--accent); }

/* Streaming cursor */
.streaming-cursor {
  display: inline-block; width: 2px; height: 14px;
  background: var(--accent); margin-left: 2px; vertical-align: text-bottom;
  animation: cursor-blink 0.75s ease-in-out infinite;
}
@keyframes cursor-blink { 0%, 100% { opacity: 1; } 50% { opacity: 0; } }

/* Sidebar toggle */
.sidebar-toggle-btn {
  position: fixed; right: 0; top: 50%; transform: translateY(-50%);
  width: 18px; height: 42px;
  background: var(--surface); border: 1px solid var(--line); border-right: none;
  border-radius: var(--radius-sm) 0 0 var(--radius-sm);
  cursor: pointer; display: flex; align-items: center; justify-content: center;
  z-index: 199; color: var(--text-ghost); transition: all 0.15s;
}
.sidebar-toggle-btn:hover { color: var(--text-dim); background: var(--surface-raised); }

/* Rating */
.rating-btn { background: none; border: none; cursor: pointer; color: var(--text-ghost); font-size: 12px; padding: 2px 4px; border-radius: 4px; transition: all 0.15s; }
.rating-btn:hover { color: var(--text); }
.rating-btn.rated-up   { color: var(--green); }
.rating-btn.rated-down { color: var(--red); }

/* (reasoning-trace styles defined above — no duplicate needed) */

/* Waveform */
.voice-wave { display: none; gap: 2px; align-items: flex-end; height: 14px; padding: 0 4px; }
.voice-wave.active { display: inline-flex; }
.wave-bar {
  width: 2px; background: var(--red); border-radius: 1px;
  animation: wave-bounce 0.6s ease-in-out infinite alternate; min-height: 3px;
}

.wave-bar:nth-child(1) { animation-delay: 0s;    height: 4px; }
.wave-bar:nth-child(2) { animation-delay: 0.1s;  height: 8px; }
.wave-bar:nth-child(3) { animation-delay: 0.2s;  height: 12px; }
.wave-bar:nth-child(4) { animation-delay: 0.15s; height: 8px; }
.wave-bar:nth-child(5) { animation-delay: 0.05s; height: 4px; }

@keyframes wave-bounce {
  from { transform: scaleY(0.4); }
  to   { transform: scaleY(1.4); }
}

/* ── Agent Panel ───────────────────────────────────────────────── */
.agent-overlay {
  position: fixed; inset: 0;
  background: rgba(0,0,0,0.72);
  backdrop-filter: blur(5px);
  z-index: 210;
  display: none; align-items: flex-end; justify-content: center;
}
.agent-overlay.open { display: flex; }
.agent-panel {
  width: 100%; max-width: 980px;
  background: var(--surface);
  border: 1px solid var(--line-bright); border-bottom: none;
  border-radius: 16px 16px 0 0;
  padding: 20px 24px 28px;
  display: flex; flex-direction: column; gap: 13px;
  max-height: 85vh; overflow-y: auto;
}
.agent-panel-header {
  display: flex; justify-content: space-between; align-items: center;
  font-family: 'IBM Plex Mono', monospace;
  font-size: 10.5px; letter-spacing: 0.14em; color: var(--text-dim);
  border-bottom: 1px solid var(--line); padding-bottom: 10px;
}
.agent-panel-close {
  background: none; border: none; color: var(--text-ghost);
  cursor: pointer; font-size: 18px; padding: 0; line-height: 1;
}
.agent-panel-close:hover { color: var(--red); }
.agent-field-label {
  font-family: 'IBM Plex Mono', monospace;
  font-size: 10px; letter-spacing: 0.1em; color: var(--text-ghost); margin-bottom: 4px;
}
.agent-input-row {
  display: flex;
  gap: 8px;
  align-items: stretch;
}
.agent-input {
  width: 100%;
  background: var(--surface-raised);
  border: 1px solid var(--line); border-radius: var(--radius-sm);
  color: var(--text);
  font-family: 'IBM Plex Mono', monospace; font-size: 12.5px;
  padding: 8px 11px; box-sizing: border-box; outline: none;
  transition: border-color 0.15s;
}
.agent-input:focus { border-color: var(--accent-border); box-shadow: 0 0 0 2px var(--accent-dim); }
textarea.agent-input { resize: vertical; min-height: 78px; line-height: 1.55; }
.agent-picker-btn {
  padding: 0 12px;
  border: 1px solid var(--line-bright);
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--text-dim);
  font-family: 'IBM Plex Mono', monospace;
  font-size: 11px;
  cursor: pointer;
  transition: all 0.15s;
  flex-shrink: 0;
}
.agent-picker-btn:hover {
  color: var(--text);
  border-color: var(--accent-border);
  background: var(--accent-dim);
}
.agent-controls { display: flex; gap: 8px; align-items: center; }
.agent-context-shell {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}
.agent-context-card {
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-raised);
}
.agent-context-label {
  display: block;
  margin-bottom: 5px;
  font-family: 'IBM Plex Mono', monospace;
  font-size: 9.5px;
  letter-spacing: 0.1em;
  text-transform: uppercase;
  color: var(--text-ghost);
}
.agent-context-value {
  display: block;
  font-family: 'IBM Plex Mono', monospace;
  font-size: 11px;
  line-height: 1.5;
  color: var(--text);
  overflow-wrap: anywhere;
}
.agent-run-btn {
  padding: 7px 18px;
  background: var(--accent); color: #fff; border: none;
  border-radius: var(--radius-sm);
  font-family: 'IBM Plex Mono', monospace; font-size: 11.5px;
  cursor: pointer; transition: all 0.15s; flex-shrink: 0;
}
.agent-run-btn:hover { background: #2563eb; }
.agent-run-btn:disabled { opacity: 0.35; cursor: not-allowed; }
.agent-cancel-btn {
  padding: 7px 12px;
  background: transparent; color: var(--red); border: 1px solid var(--red);
  border-radius: var(--radius-sm);
  font-family: 'IBM Plex Mono', monospace; font-size: 11.5px;
  cursor: pointer; transition: all 0.15s; display: none;
}
.agent-cancel-btn:hover { background: rgba(244,63,94,0.1); }
.agent-status-row {
  display: flex; align-items: center; gap: 6px;
  font-family: 'IBM Plex Mono', monospace; font-size: 11px; color: var(--text-ghost);
}
.agent-status-dot {
  width: 5px; height: 5px; border-radius: 50%; background: var(--text-ghost); flex-shrink: 0;
}
.agent-status-dot.running { background: var(--accent); animation: pulse 1.2s ease-in-out infinite; }
.agent-status-dot.done    { background: var(--green); }
.agent-status-dot.error   { background: var(--red); }
.agent-event-stream {
  background: var(--code-bg);
  border: 1px solid var(--line); border-radius: var(--radius-sm);
  padding: 10px 13px; max-height: 220px; overflow-y: auto;
  font-family: 'IBM Plex Mono', monospace; font-size: 11px; color: var(--text-dim); line-height: 1.8;
  display: none;
}
.agent-event-stream.active { display: block; }
.agent-event-stream .agent-event-line {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 2px 0;
  white-space: pre-wrap;
  word-break: break-word;
}
.agent-event-stream .agent-event-time {
  min-width: 50px;
  color: var(--text-ghost);
  opacity: 0.7;
  flex-shrink: 0;
}
.agent-event-stream .agent-event-text {
  flex: 1;
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.agent-event-stream::-webkit-scrollbar { width: 3px; }
.agent-event-stream::-webkit-scrollbar-thumb { background: var(--line-bright); }
.agent-ev-tool  { color: var(--accent); }
.agent-ev-iter  { color: var(--amber); }
.agent-ev-done  { color: var(--green); font-weight: 600; }
.agent-ev-error { color: var(--red); }
.agent-ev-meta  { color: var(--text-dim); }
.agent-event-meta {
  font-size: 10px;
  color: var(--text-dim);
  letter-spacing: 0.04em;
}
.agent-result-shell {
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: rgba(255,255,255,0.02);
  overflow: hidden;
}
.agent-thread-shell {
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: rgba(255,255,255,0.02);
  overflow: hidden;
}
.agent-thread-body {
  max-height: 180px;
  overflow-y: auto;
  padding: 10px 12px;
}
.agent-thread-entry {
  padding: 8px 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-card);
  margin-bottom: 8px;
}
.agent-thread-entry:last-child {
  margin-bottom: 0;
}
.agent-thread-title {
  font-size: 11px;
  color: var(--text);
  line-height: 1.45;
  margin-bottom: 4px;
}
.agent-thread-meta {
  font-family: 'IBM Plex Mono', monospace;
  font-size: 10px;
  color: var(--text-ghost);
  line-height: 1.6;
}
.agent-chat-shell {
  margin-top: 14px;
  padding: 12px 14px;
  border: 1px solid var(--line-bright);
  border-radius: var(--radius-sm);
  background: rgba(90,167,255,0.08);
}
.agent-chat-title {
  margin-bottom: 8px;
  font-family: 'IBM Plex Mono', monospace;
  font-size: 10.5px;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--accent);
}

@media (max-width: 900px) {
  .agent-context-shell {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .agent-context-shell {
    grid-template-columns: 1fr;
  }
}
.agent-result-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--line);
  font-family: 'IBM Plex Mono', monospace;
  font-size: 10.5px;
  letter-spacing: 0.12em;
  color: var(--text-dim);
}
.agent-result-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
.agent-copy-btn {
  padding: 5px 9px;
  border: 1px solid var(--line-bright);
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--text-ghost);
  font-family: 'IBM Plex Mono', monospace;
  font-size: 10.5px;
  cursor: pointer;
  transition: all 0.15s;
}
.agent-copy-btn:hover {
  color: var(--text);
  border-color: var(--accent-border);
  background: var(--accent-dim);
}
.agent-result-body {
  padding: 14px 16px 18px;
  max-height: 42vh;
  overflow-y: auto;
}
.agent-result-body .response-text {
  font-size: 15px;
  line-height: 1.8;
}
.agent-result-empty {
  color: var(--text-ghost);
  font-family: 'IBM Plex Mono', monospace;
  font-size: 11px;
}

/* ══════════════════════════════════════════════════════════
   SOTA UI/UX UPGRADE PACK — June 2026
   ══════════════════════════════════════════════════════════ */

/* ── P1: Provider health strip above input ──────────────── */
.provider-strip {
  display: flex; align-items: center; gap: 6px;
  padding: 5px 0 4px;
  max-width: 960px; margin: 0 auto;
  overflow-x: auto; scrollbar-width: none;
  flex-wrap: wrap;
}
.provider-strip::-webkit-scrollbar { display: none; }
.prov-badge {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 2px 7px; border-radius: 999px;
  border: 1px solid var(--line); background: transparent;
  font-family: 'IBM Plex Mono', monospace; font-size: 10px;
  letter-spacing: 0.03em; color: var(--text-ghost);
  cursor: default; transition: all 0.15s; white-space: nowrap;
  user-select: none;
}
.prov-badge.ok   { border-color: rgba(52,211,153,0.3); }
.prov-badge.warn { border-color: rgba(251,191,36,0.3); color: var(--amber); }
.prov-badge.down { border-color: rgba(244,63,94,0.3); color: var(--red); }
.prov-badge:hover { border-color: var(--line-bright); color: var(--text-dim); }
.prov-dot { width: 5px; height: 5px; border-radius: 50%; flex-shrink: 0; }
.prov-dot.ok   { background: var(--green); box-shadow: 0 0 4px rgba(52,211,153,0.6); }
.prov-dot.warn { background: var(--amber); }
.prov-dot.down { background: var(--red); animation: pulse 1.4s ease-in-out infinite; }
.provider-strip-label {
  font-family: 'IBM Plex Mono', monospace; font-size: 9.5px;
  letter-spacing: 0.1em; text-transform: uppercase;
  color: var(--text-ghost); padding-right: 4px; flex-shrink: 0;
}

/* ── P1: Rate-limit recovery card ───────────────────────── */
.rate-limit-card {
  margin: 8px 0; padding: 12px 16px;
  background: rgba(251,191,36,0.07);
  border: 1px solid rgba(251,191,36,0.3);
  border-radius: var(--radius-sm);
}
.rate-limit-card-title {
  font-family: 'IBM Plex Mono', monospace; font-size: 11.5px;
  font-weight: 600; color: var(--amber); margin-bottom: 5px;
}
.rate-limit-card-detail {
  font-size: 12px; color: var(--text-dim); margin-bottom: 10px; line-height: 1.5;
}
.rate-limit-retry-btn {
  padding: 5px 14px; background: var(--accent); color: #fff;
  border: none; border-radius: var(--radius-sm);
  font-family: 'IBM Plex Mono', monospace; font-size: 11px;
  cursor: pointer; transition: all 0.15s;
}
.rate-limit-retry-btn:hover { background: #2563eb; transform: translateY(-1px); }

/* ── P2: Grouped thinking trace ─────────────────────────── */
.trace-group {
  margin-bottom: 4px; border: 1px solid var(--line);
  border-radius: 6px; overflow: hidden;
}
.trace-group-header {
  display: flex; align-items: center; gap: 8px;
  padding: 6px 10px; background: rgba(255,255,255,0.02);
  cursor: pointer; user-select: none; transition: background 0.1s;
}
.trace-group-header:hover { background: rgba(255,255,255,0.04); }
.trace-group.tg-active .trace-group-header {
  background: rgba(90,167,255,0.07);
  border-bottom: 1px solid rgba(90,167,255,0.18);
}
.trace-group-icon { font-size: 11px; flex-shrink: 0; }
.trace-group-label {
  flex: 1; font-family: 'IBM Plex Mono', monospace;
  font-size: 10.5px; color: var(--text);
}
.trace-group-progress {
  height: 3px; width: 64px; border-radius: 2px;
  background: var(--line); overflow: hidden; flex-shrink: 0;
}
.trace-group-progress-fill {
  height: 100%; border-radius: 2px;
  background: var(--accent); transition: width 0.4s ease;
}
.trace-group-count {
  font-family: 'IBM Plex Mono', monospace; font-size: 9.5px;
  color: var(--text-ghost); white-space: nowrap;
}
.trace-group-body { display: none; }
.trace-group.tg-expanded .trace-group-body,
.trace-group.tg-active .trace-group-body { display: block; }
.trace-step-mini {
  display: grid; grid-template-columns: 14px 1fr auto;
  gap: 6px; align-items: center; padding: 4px 10px;
  font-family: 'IBM Plex Mono', monospace; font-size: 10px;
  border-bottom: 1px solid var(--line); color: var(--text-dim);
}
.trace-step-mini:last-child { border-bottom: none; }
.trace-step-mini.ts-done  { opacity: 0.65; }
.trace-step-mini.ts-live  { color: var(--text); background: rgba(90,167,255,0.05); }
.trace-step-mini.ts-fail  { color: var(--red); }
.trace-step-icon-mini { text-align: center; color: var(--accent); }
.trace-step-label-mini { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.trace-step-ms-mini { color: var(--text-ghost); font-size: 9.5px; white-space: nowrap; }
.trace-header-row {
  display: flex; align-items: center; justify-content: space-between;
  padding: 5px 10px 3px;
}
.trace-collapse-all {
  background: none; border: 1px solid var(--line); color: var(--text-ghost);
  font-family: 'IBM Plex Mono', monospace; font-size: 9.5px;
  border-radius: 999px; padding: 1px 7px; cursor: pointer;
  transition: all 0.15s;
}
.trace-collapse-all:hover { color: var(--text); border-color: var(--line-bright); }

/* ── P3: Command palette ─────────────────────────────────── */
.cmd-overlay {
  position: fixed; inset: 0; z-index: 500;
  background: rgba(0,0,0,0.72); backdrop-filter: blur(8px);
  display: none; align-items: flex-start; justify-content: center;
  padding-top: 14vh;
}
.cmd-overlay.open { display: flex; }
.cmd-palette {
  width: 580px; max-width: 96vw;
  background: var(--surface-card);
  border: 1px solid var(--line-bright); border-radius: 14px;
  box-shadow: 0 32px 80px rgba(0,0,0,0.8), 0 0 0 1px rgba(255,255,255,0.04);
  overflow: hidden; animation: cmdSlideIn 0.15s ease;
}
@keyframes cmdSlideIn {
  from { opacity: 0; transform: translateY(-12px) scale(0.97); }
  to   { opacity: 1; transform: none; }
}
.cmd-input-row {
  display: flex; align-items: center; gap: 10px;
  padding: 13px 18px; border-bottom: 1px solid var(--line);
}
.cmd-search-icon { color: var(--text-ghost); font-size: 14px; flex-shrink: 0; }
.cmd-input {
  flex: 1; background: transparent; border: none; outline: none;
  color: var(--text); font-family: 'IBM Plex Sans', sans-serif;
  font-size: 15px; line-height: 1.5;
}
.cmd-input::placeholder { color: var(--text-ghost); }
.cmd-esc-hint {
  font-family: 'IBM Plex Mono', monospace; font-size: 10px;
  color: var(--text-ghost); background: var(--surface-raised);
  border: 1px solid var(--line); border-radius: 4px; padding: 2px 6px;
  flex-shrink: 0;
}
.cmd-items { max-height: 360px; overflow-y: auto; padding: 6px; }
.cmd-section-label {
  padding: 8px 10px 4px;
  font-family: 'IBM Plex Mono', monospace; font-size: 9px;
  letter-spacing: 0.12em; text-transform: uppercase; color: var(--text-ghost);
}
.cmd-item {
  display: flex; align-items: center; gap: 11px;
  padding: 9px 12px; border-radius: 8px; cursor: pointer; transition: background 0.08s;
}
.cmd-item:hover, .cmd-item.cmd-selected {
  background: rgba(90,167,255,0.1);
}
.cmd-item-icon { font-size: 15px; width: 22px; text-align: center; flex-shrink: 0; }
.cmd-item-body { flex: 1; min-width: 0; }
.cmd-item-label { font-size: 13px; color: var(--text); }
.cmd-item-desc { font-size: 11px; color: var(--text-ghost); margin-top: 1px; }
.cmd-item-badge {
  font-family: 'IBM Plex Mono', monospace; font-size: 10px;
  color: var(--text-ghost); white-space: nowrap; flex-shrink: 0;
}
.cmd-footer {
  padding: 8px 16px; border-top: 1px solid var(--line);
  display: flex; gap: 12px; align-items: center;
  font-family: 'IBM Plex Mono', monospace; font-size: 10px; color: var(--text-ghost);
}
.cmd-footer-key {
  background: var(--surface-raised); border: 1px solid var(--line);
  border-radius: 3px; padding: 1px 5px; font-size: 10px;
}

/* ── P4: Autonomy slider ─────────────────────────────────── */
.autonomy-row {
  display: none; align-items: center; gap: 8px;
  padding: 5px 0 3px; max-width: 960px; margin: 0 auto;
  font-family: 'IBM Plex Mono', monospace;
}
.autonomy-row.visible { display: flex; }
.autonomy-label { font-size: 9.5px; color: var(--text-ghost); letter-spacing: 0.09em; text-transform: uppercase; }
.autonomy-options { display: flex; gap: 3px; }
.autonomy-btn {
  padding: 3px 10px; border-radius: 20px;
  border: 1px solid var(--line); background: transparent;
  color: var(--text-ghost); font-family: 'IBM Plex Mono', monospace;
  font-size: 10px; cursor: pointer; transition: all 0.13s; white-space: nowrap;
}
.autonomy-btn:hover { color: var(--text-dim); border-color: var(--line-bright); }
.autonomy-btn.active {
  background: var(--accent-dim); border-color: var(--accent-border); color: var(--accent);
}
.autonomy-hint {
  font-size: 9.5px; color: var(--text-ghost); opacity: 0.65;
  margin-left: auto; letter-spacing: 0.03em;
}

/* ── P5: Voice state machine ─────────────────────────────── */
.voice-indicator {
  display: flex; align-items: center; gap: 5px;
  padding: 0 2px; cursor: pointer; min-width: 18px;
}
.voice-orb {
  width: 7px; height: 7px; border-radius: 50%;
  background: var(--text-ghost); flex-shrink: 0; transition: background 0.25s;
}
.voice-state-idle   .voice-orb { background: var(--text-ghost); }
.voice-state-listening .voice-orb {
  background: var(--red);
  animation: vRipple 0.9s ease-in-out infinite;
}
.voice-state-processing .voice-orb {
  background: var(--accent);
  animation: vOrbit 1s linear infinite;
}
.voice-state-speaking .voice-orb {
  background: var(--green);
  animation: vPulse 0.7s ease-in-out infinite alternate;
}
@keyframes vRipple {
  0%   { box-shadow: 0 0 0 0 rgba(244,63,94,0.5); }
  70%  { box-shadow: 0 0 0 5px rgba(244,63,94,0); }
  100% { box-shadow: 0 0 0 0 rgba(244,63,94,0); }
}
@keyframes vOrbit {
  0%   { transform: scale(1) translateX(0); opacity: 1; }
  50%  { transform: scale(1.3) translateX(2px); opacity: 0.8; }
  100% { transform: scale(1) translateX(0); opacity: 1; }
}
@keyframes vPulse {
  from { transform: scale(1); box-shadow: 0 0 0 0 rgba(52,211,153,0.5); }
  to   { transform: scale(1.5); box-shadow: 0 0 0 3px rgba(52,211,153,0); }
}
.voice-state-label {
  font-family: 'IBM Plex Mono', monospace; font-size: 9.5px;
  letter-spacing: 0.06em; color: var(--text-ghost); transition: color 0.2s;
  white-space: nowrap;
}
.voice-state-listening  .voice-state-label { color: var(--red); }
.voice-state-processing .voice-state-label { color: var(--accent); }
.voice-state-speaking   .voice-state-label { color: var(--green); }

/* ── P6: Verdict-first response card ────────────────────── */
.verdict-card {
  padding: 14px 18px; margin-bottom: 14px;
  background: linear-gradient(135deg, rgba(90,167,255,0.09), rgba(52,211,153,0.05));
  border: 1px solid rgba(90,167,255,0.3); border-radius: 10px;
}
.verdict-tag {
  font-family: 'IBM Plex Mono', monospace; font-size: 9px;
  letter-spacing: 0.14em; text-transform: uppercase; color: var(--accent);
  margin-bottom: 8px;
}
.verdict-text {
  font-size: 15px; line-height: 1.7; color: var(--text); font-weight: 500;
}
.verdict-conf-row {
  margin-top: 10px; display: flex; align-items: center; gap: 8px;
}
.verdict-conf-bar {
  flex: 1; height: 3px; background: var(--line); border-radius: 2px; overflow: hidden;
}
.verdict-conf-fill {
  height: 100%; border-radius: 2px;
  background: linear-gradient(to right, var(--accent), var(--green));
  transition: width 0.7s ease;
}
.verdict-conf-pct {
  font-family: 'IBM Plex Mono', monospace; font-size: 10px; color: var(--text-ghost);
}
.verdict-domains { display: flex; gap: 4px; flex-wrap: wrap; margin-top: 8px; }
.verdict-domain-pill {
  padding: 2px 8px; border-radius: 999px;
  font-family: 'IBM Plex Mono', monospace; font-size: 9px;
  border: 1px solid var(--accent-border); color: var(--accent);
  background: var(--accent-dim);
}

/* ── Council of Minds structured view ───────────────────── */
.council-view {
  display: flex; flex-direction: column; gap: 0; width: 100%;
}
.council-header {
  padding: 18px 20px 14px;
  background: linear-gradient(135deg, rgba(90,167,255,0.07), rgba(196,181,253,0.05));
  border: 1px solid rgba(90,167,255,0.25); border-radius: 12px 12px 0 0;
  border-bottom: none;
}
.council-title {
  font-size: 14px; font-weight: 600; color: var(--text); margin-bottom: 4px;
}
.council-meta {
  font-family: 'IBM Plex Mono', monospace; font-size: 10px;
  color: var(--text-ghost); letter-spacing: 0.04em;
}
.council-domains-row {
  display: flex; gap: 5px; flex-wrap: wrap; margin-top: 8px;
}
.council-domain-pill {
  padding: 2px 8px; border-radius: 999px; font-size: 10px;
  border: 1px solid var(--line-bright); color: var(--text-ghost);
  font-family: 'IBM Plex Mono', monospace; text-transform: capitalize;
  background: rgba(255,255,255,0.03);
}
/* Verdict card inside council (top-most, verdict-first) */
.council-verdict {
  padding: 16px 20px;
  background: linear-gradient(135deg, rgba(52,211,153,0.08), rgba(90,167,255,0.06));
  border: 1px solid rgba(52,211,153,0.3); border-radius: 0; border-top: none; border-bottom: none;
}
.council-verdict-label {
  font-family: 'IBM Plex Mono', monospace; font-size: 9px;
  letter-spacing: 0.14em; text-transform: uppercase; color: var(--green); margin-bottom: 6px;
}
.council-verdict-text {
  font-size: 15px; line-height: 1.7; color: var(--text); font-weight: 500;
}
.council-conf-row {
  display: flex; align-items: center; gap: 8px; margin-top: 10px;
}
.council-conf-bar {
  flex: 1; height: 3px; background: var(--line); border-radius: 2px; overflow: hidden;
}
.council-conf-fill {
  height: 100%; border-radius: 2px;
  background: linear-gradient(90deg, var(--green), var(--accent));
  transition: width 0.5s ease;
}
.council-conf-pct {
  font-family: 'IBM Plex Mono', monospace; font-size: 10px; color: var(--text-ghost);
  white-space: nowrap;
}
/* Emergent synthesis */
.council-synthesis {
  padding: 14px 20px;
  border: 1px solid rgba(196,181,253,0.2); border-top: none; border-bottom: none;
  background: rgba(196,181,253,0.04);
}
.council-synthesis-label {
  font-family: 'IBM Plex Mono', monospace; font-size: 9px;
  letter-spacing: 0.14em; text-transform: uppercase; color: var(--purple); margin-bottom: 6px;
}
.council-synthesis-text { font-size: 14px; line-height: 1.7; color: var(--text-dim); }
.council-emergent-list { margin-top: 8px; display: flex; flex-direction: column; gap: 4px; }
.council-emergent-item {
  display: flex; align-items: flex-start; gap: 6px;
  font-size: 13px; color: var(--text-dim); line-height: 1.5;
}
.council-emergent-icon { color: var(--purple); flex-shrink: 0; margin-top: 2px; }
/* Domain sections */
.council-domains { display: flex; flex-direction: column; gap: 0; }
.council-domain {
  border: 1px solid var(--line); border-top: none;
  background: var(--surface);
}
.council-domain:last-child { border-radius: 0 0 12px 12px; }
.council-domain-header {
  display: flex; align-items: center; gap: 10px;
  padding: 12px 18px; cursor: pointer; user-select: none;
  transition: background 0.15s;
}
.council-domain-header:hover { background: rgba(255,255,255,0.03); }
.council-domain-name {
  font-size: 13px; font-weight: 600; color: var(--text); text-transform: capitalize;
  flex: 1;
}
.council-domain-count {
  font-family: 'IBM Plex Mono', monospace; font-size: 10px; color: var(--text-ghost);
}
.council-domain-chevron {
  font-size: 10px; color: var(--text-ghost); transition: transform 0.2s;
}
.council-domain.open .council-domain-chevron { transform: rotate(180deg); }
.council-domain-body { display: none; padding: 0 18px 14px; }
.council-domain.open .council-domain-body { display: block; }
/* Domain synthesis bar */
.council-domain-synthesis {
  padding: 10px 14px; margin-bottom: 12px;
  background: rgba(90,167,255,0.06); border-left: 3px solid var(--accent);
  border-radius: 0 6px 6px 0; font-size: 13px; color: var(--text-dim); line-height: 1.6;
}
/* Thinker cards */
.council-thinkers { display: flex; flex-direction: column; gap: 8px; }
.council-thinker {
  border: 1px solid var(--line); border-radius: 8px;
  background: var(--surface-raised); overflow: hidden;
}
.council-thinker-header {
  display: flex; align-items: center; gap: 8px;
  padding: 9px 12px; cursor: pointer; user-select: none;
  transition: background 0.15s;
}
.council-thinker-header:hover { background: rgba(255,255,255,0.04); }
.council-thinker-avatar {
  width: 26px; height: 26px; border-radius: 50%;
  background: linear-gradient(135deg, var(--accent-dim), rgba(196,181,253,0.2));
  border: 1px solid var(--line-bright);
  display: flex; align-items: center; justify-content: center;
  font-size: 11px; font-weight: 700; color: var(--accent); flex-shrink: 0;
  font-family: 'IBM Plex Mono', monospace;
}
.council-thinker-name { font-size: 13px; font-weight: 600; color: var(--text); flex: 1; }
.council-thinker-preview {
  font-size: 11px; color: var(--text-ghost); white-space: nowrap;
  overflow: hidden; text-overflow: ellipsis; max-width: 200px;
}
.council-thinker-chevron { font-size: 9px; color: var(--text-ghost); transition: transform 0.2s; }
.council-thinker.open .council-thinker-chevron { transform: rotate(180deg); }
.council-thinker-body { display: none; padding: 10px 14px 12px; }
.council-thinker.open .council-thinker-body { display: block; }
.council-thinker-text {
  font-size: 13.5px; line-height: 1.75; color: var(--text-dim);
  white-space: pre-wrap; word-break: break-word;
}
/* Insights/tensions */
.council-insights { margin-top: 10px; display: flex; flex-direction: column; gap: 4px; }
.council-insight-item {
  display: flex; align-items: flex-start; gap: 6px;
  font-size: 12px; color: var(--text-ghost); line-height: 1.5;
}
.council-insight-bullet { color: var(--accent); flex-shrink: 0; margin-top: 2px; }
/* Synergy events */
.council-synergy {
  padding: 12px 18px; border: 1px solid var(--line); border-top: none;
  background: rgba(251,191,36,0.03);
}
.council-synergy-label {
  font-family: 'IBM Plex Mono', monospace; font-size: 9px;
  letter-spacing: 0.14em; text-transform: uppercase; color: var(--amber); margin-bottom: 8px;
}
.council-synergy-item {
  font-size: 12.5px; color: var(--text-dim); margin-bottom: 5px; line-height: 1.5;
}
/* Fallback: hide the raw markdown when council view is rendered */
.council-view + .response-text { display: none !important; }

/* ── P7: Enhanced empty state ────────────────────────────── */
.empty-state-v2 {
  display: flex; flex-direction: column; align-items: center;
  justify-content: center; height: 100%; padding: 40px 20px; text-align: center;
}
.empty-greeting {
  font-family: 'IBM Plex Mono', monospace; font-size: 12px;
  color: var(--text-ghost); letter-spacing: 0.05em; margin-bottom: 20px;
}
.empty-focus-tags {
  display: flex; gap: 5px; flex-wrap: wrap; justify-content: center; margin-bottom: 24px;
}
.empty-focus-tag {
  padding: 2px 9px; border-radius: 999px; font-size: 11px;
  border: 1px solid var(--line-bright); color: var(--text-ghost);
}
.empty-suggestions {
  display: flex; flex-direction: column; gap: 7px;
  width: 100%; max-width: 520px; margin-bottom: 20px;
}
.empty-suggestion {
  padding: 9px 14px; border-radius: 9px;
  border: 1px solid var(--line); background: var(--surface-card);
  color: var(--text-dim); font-size: 12.5px; text-align: left;
  cursor: pointer; transition: all 0.13s; line-height: 1.5;
}
.empty-suggestion:hover {
  border-color: var(--accent-border); color: var(--text);
  background: var(--accent-dim);
}
.empty-suggestion .cmd-pfx {
  font-family: 'IBM Plex Mono', monospace; font-size: 10.5px;
  color: var(--accent); margin-right: 6px;
}
.empty-cmd-row {
  font-family: 'IBM Plex Mono', monospace; font-size: 10px;
  color: var(--text-ghost); letter-spacing: 0.03em;
}
.empty-kbd {
  display: inline-block; background: var(--surface-raised);
  border: 1px solid var(--line); border-radius: 3px;
  padding: 1px 5px; font-size: 10px; color: var(--text-dim); margin: 0 2px;
}

/* ── P7: Follow-up chips (repositioned) ──────────────────── */
.follow-up-chips-inline {
  display: flex; gap: 6px; margin-top: 10px; flex-wrap: wrap;
}
.follow-up-chips-inline .follow-up-chip {
  /* same styles as .follow-up-chip but inside response */
}

</style>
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
  <!-- Provider health strip (P1) -->
  <div class="provider-strip" id="providerStrip">
    <span class="provider-strip-label">LLMs</span>
    <span style="color:var(--text-ghost);font-family:'IBM Plex Mono',monospace;font-size:10px;opacity:0.4">loading…</span>
  </div>
  <!-- Mode bar: one-click command launcher -->
  <div class="mode-bar" id="modeBar">
    <button class="mode-pill active" data-cmd="" data-ph="Ask anything..." title="">
      <span class="pill-icon">💬</span> Chat
      <span class="pill-hint">Normal conversation with RAG context</span>
    </button>
    <button class="mode-pill" data-cmd="!council" data-ph="What should the council debate? e.g. Is free will an illusion?">
      <span class="pill-icon">🏛️</span> Council
      <span class="pill-hint">52 thinkers across 12 domains deliberate hierarchically</span>
    </button>
    <button class="mode-pill" data-cmd="!debate" data-ph="Topic to debate — e.g. PostgreSQL vs MongoDB, or: research &lt;topic&gt;">
      <span class="pill-icon">⚔️</span> Debate
      <span class="pill-hint">4-agent structured debate: Pragmatist · Idealist · Devil's Advocate · Synthesizer</span>
    </button>
    <button class="mode-pill" data-cmd="!predict" data-ph="What to forecast? e.g. Will fusion power be commercially viable by 2035?">
      <span class="pill-icon">🔮</span> Predict
      <span class="pill-hint">Research sweep → Bull / Bear / Bayesian debate → weighted forecast</span>
    </button>
    <button class="mode-pill" data-cmd="!workflow" data-ph="Task to build — e.g. Build a FastAPI service with JWT auth">
      <span class="pill-icon">⚙️</span> Workflow
      <span class="pill-hint">Agentic pipeline: research → architect → code → review</span>
    </button>
    <button class="mode-pill" data-cmd="!eval" data-ph="Suite name (optional) — leave blank for default">
      <span class="pill-icon">📊</span> Eval
      <span class="pill-hint">PromptFoo-style benchmark across all LLM providers</span>
    </button>
    <button class="mode-pill" data-cmd="!bench" data-ph="Press send to run full latency + memory benchmark">
      <span class="pill-icon">⚡</span> Bench
      <span class="pill-hint">Latency, memory and throughput profiling across providers</span>
    </button>
    <button class="mode-pill" data-cmd="!finetune" data-ph="Press send to start LoRA fine-tune on your chat history">
      <span class="pill-icon">🧠</span> Finetune
      <span class="pill-hint">MLX LoRA fine-tune a micro-LLM on your conversation history</span>
    </button>
    <button class="mode-pill" data-cmd="!meeting" data-ph="Press send to scan and summarise recent meeting transcripts">
      <span class="pill-icon">📋</span> Meeting
      <span class="pill-hint">Transcribe and summarise meeting audio from Obsidian vault</span>
    </button>
  </div>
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
<div class="cmd-overlay" id="cmdOverlay">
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

<!-- Health footer -->
<div class="health-footer" id="healthFooter">
  <div class="health-providers" id="healthProviders">
    <span style="opacity:0.4">providers loading…</span>
  </div>
  <div class="health-budget" id="healthBudget"></div>
</div>

<!-- Sidebar -->
<div class="sidebar" id="sidebar">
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

<!-- Keyboard shortcut modal -->
<div class="shortcut-modal" id="shortcutModal">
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
<div class="agent-overlay" id="agentOverlay">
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

<script>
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

  // Collapse control (only shown when done)
  const collapseHtml = !live && steps.length > 4
    ? `<div class="trace-header-row">
         <button class="trace-collapse-all" id="traceCollapseAll">collapse all</button>
       </div>`
    : '';

  const groupsHtml = allGroups.map(g => {
    const items = buckets[g.key] || [];
    const hasLive = live && items.some(it => it.idx === lastStepIdx);
    const progress = live
      ? Math.min(100, Math.round((items.length / Math.max(steps.length, 1)) * 100))
      : 100;
    const classes = ['trace-group', hasLive ? 'tg-active' : (items.length <= 3 ? 'tg-expanded' : '')].filter(Boolean).join(' ');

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

  panel.innerHTML = headerHtml + collapseHtml + `<div class="thinking-timeline">${groupsHtml}</div>`;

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
  // Split on double-newline: render completed paragraphs as HTML, show rest as text
  const parts = streamBuffer.split(/\n\n/);
  if (parts.length < 2) {
    // Still building first paragraph — just show raw text with cursor
    el.innerHTML = escapeHtml(streamBuffer) + '<span class="streaming-cursor"></span>';
    return;
  }
  const done = parts.slice(0, -1).join('\n\n');
  const tail = parts[parts.length - 1];
  el.innerHTML = marked.parse(done) + '<div style="display:inline">'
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

  // Thinking trace (collapsed)
  if (thinkingSnapshot.steps.length > 0) addReasoningTrace(responseRow, meta, thinkingSnapshot);

  // Methodology trace for evidence-heavy responses
  if (meta.tier === 'deep_research' || meta.claim_validation?.summary?.total_claims) {
    addMethodologyTrace(responseRow, meta);
  }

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

function renderMermaid(textEl) {
  textEl.querySelectorAll('.language-mermaid').forEach(async el => {
    try {
      const svg = await mermaid.render('diag-' + Date.now(), el.textContent);
      const w = document.createElement('div');
      w.className = 'mermaid';
      w.innerHTML = svg.svg;
      el.parentNode?.replaceWith(w);
    } catch(e) {}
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
function addReasoningTrace(responseRow, meta = {}, snapshot = lastThinkingSnapshot) {
  const saved = (snapshot?.steps || []).map(normalizeThinkingStep).filter(Boolean);
  const elapsedMs = snapshot?.elapsedMs || 0;
  if (!saved.length) return;
  const rt = document.createElement('div');
  rt.className = 'reasoning-trace';
  rt.classList.add('open');
  const steps = document.createElement('div');
  steps.className = 'reasoning-steps';
  steps.style.fontFamily = "'IBM Plex Mono', monospace";
  steps.style.fontSize = '10px';
  steps.style.color = 'var(--text-ghost)';
  saved.forEach((step, idx) => {
    const s = normalizeThinkingStep(step);
    if (!s) return;
    const line = document.createElement('div');
    line.textContent = `${idx + 1}. ${s.icon ? s.icon + ' ' : ''}${s.label}${s.detail ? '  ·  ' + s.detail : ''}${s.ms ? '  ' + s.ms + 'ms' : ''}`;
    steps.appendChild(line);
  });
  rt.innerHTML = `<div class="reasoning-trace-label"><span>reasoning trace</span><span class="reasoning-trace-count">${saved.length} step${saved.length === 1 ? '' : 's'}${elapsedMs ? ` · ${elapsedMs}ms` : ''}</span></div>`;
  rt.appendChild(steps);
  rt.onclick = () => rt.classList.toggle('open');
  responseRow.querySelector('.response-content').appendChild(rt);
}

// ── Methodology trace ─────────────────────────────────────────────────────
function addMethodologyTrace(responseRow, meta) {
  const mt = document.createElement('div');
  mt.className = 'methodology-trace';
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

  mt.innerHTML = `
    <div>↑ methodology · ${chunks} chunks · ${mems} memories · ${srcs} linked sources${coverageSummary.total_paragraphs ? ` · ${Math.round((Number(coverageSummary.coverage_ratio) || 0) * 100)}% paragraph coverage` : ''}</div>
    <div class="methodology-trace-body">
      <div><span class="trace-dot web"></span> retrieval: ${diagnostics.chunks ?? chunks} kept · ${diagnostics.linked_sources ?? srcs} clickable · ${diagnostics.clustered_sources ?? clusters.length} clustered</div>
      <div><span class="trace-dot kb"></span> local context: ${(kindCounts.internal || 0)} internal chunks retained</div>
      <div><span class="trace-dot mem"></span> episodic memory: ${mems} relevant EDUs</div>
      ${noteHtml ? `<div class="methodology-block">${noteHtml}</div>` : ''}
      ${sourceHtml ? `<div class="methodology-block"><div class="methodology-label">Top Evidence</div><div class="methodology-list">${sourceHtml}</div></div>` : ''}
      ${summary.total_claims ? `<div class="methodology-block"><div class="methodology-label">Claim Audit</div><div>${summary.supported || 0} supported · ${summary.weak || 0} weak · ${summary.unverified || 0} unverified</div><div class="methodology-list">${claimHtml}</div></div>` : ''}
      ${coverageSummary.total_paragraphs ? `<div class="methodology-block"><div class="methodology-label">Citation Coverage</div><div>${coverageSummary.cited_factual_paragraphs || 0}/${coverageSummary.factual_paragraphs || 0} factual paragraphs cited · ${coverageSummary.uncited_factual_paragraphs || 0} missing</div><div class="methodology-list">${coverageHtml}</div></div>` : ''}
    </div>`;
  mt.onclick = () => mt.classList.toggle('open');
  responseRow.querySelector('.response-content').appendChild(mt);
  hardenExternalLinks(mt);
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

let cmdSelectedIdx = 0;
let cmdFilteredItems = [];

function openCommandPalette() {
  if (!cmdOverlayEl || !cmdInputEl) return;
  cmdOverlayEl.classList.add('open');
  cmdInputEl.value = '';
  renderCmdItems('');
  setTimeout(() => cmdInputEl.focus(), 30);
}

function closeCommandPalette() {
  cmdOverlayEl?.classList.remove('open');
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
  // Update mode bar highlight
  modeBar.querySelectorAll('.mode-pill').forEach(p => {
    p.classList.toggle('active', p.dataset.cmd === (m.cmd || ''));
  });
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

// ── Mode bar logic ────────────────────────────────────────────────────────
const modeBar = document.getElementById('modeBar');
let activeMode = { cmd: '', ph: 'Ask anything... (paste URL or image)' };

modeBar.addEventListener('click', (e) => {
  const pill = e.target.closest('.mode-pill');
  if (!pill) return;
  modeBar.querySelectorAll('.mode-pill').forEach(p => p.classList.remove('active'));
  pill.classList.add('active');
  activeMode = { cmd: pill.dataset.cmd, ph: pill.dataset.ph };
  queryInput.placeholder = activeMode.ph;
  // Show autonomy slider for agentic modes
  if (autonomyRowEl) {
    autonomyRowEl.classList.toggle('visible', AGENTIC_MODES.has(activeMode.cmd));
  }
  queryInput.focus();
});

// Auto-highlight pill when user manually types a !command
queryInput.addEventListener('input', () => {
  const val = queryInput.value.trimStart();
  const match = val.match(/^(!\w+)/);
  const typed = match ? match[1] : '';
  modeBar.querySelectorAll('.mode-pill').forEach(p => {
    const same = p.dataset.cmd === typed || (typed === '' && p.dataset.cmd === '');
    p.classList.toggle('active', same);
    if (same) activeMode = { cmd: p.dataset.cmd, ph: p.dataset.ph };
  });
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
        rt.className = 'reasoning-trace open';
        rt.innerHTML = '↑ reasoning trace';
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

// ── Provider health — strip + footer (P1) ────────────────────────────────
async function loadProviderHealth() {
  try {
    const res  = await fetch('/providers/health');
    const data = await res.json();
    const providersEl = document.getElementById('healthProviders');
    const budgetEl    = document.getElementById('healthBudget');
    const providers = data.providers || {};

    // ── New provider strip above input ────────────────────
    if (providerStripEl) {
      providerStripEl.innerHTML = '<span class="provider-strip-label">LLMs</span>';
      let okCount = 0, warnCount = 0, downCount = 0;
      Object.entries(providers).forEach(([name, info]) => {
        const state = info.state || 'closed';
        const isOk   = state === 'closed';
        const isWarn = state === 'half_open' || state === 'warning';
        const isDown = !isOk && !isWarn;
        if (isOk) okCount++;
        else if (isWarn) warnCount++;
        else downCount++;

        const dotCls = isOk ? 'ok' : (isWarn ? 'warn' : 'down');
        const badge = document.createElement('span');
        badge.className = `prov-badge ${dotCls}`;
        const cooldown = info.cooldown_remaining_s ? `  ${Math.ceil(info.cooldown_remaining_s)}s` : '';
        badge.innerHTML = `<span class="prov-dot ${dotCls}"></span>${escapeHtml(name.replace(/_/g, ' '))}${cooldown ? '<span style="opacity:0.6">'+escapeHtml(cooldown)+'</span>' : ''}`;
        badge.title = `${name}: ${state}${info.failures ? ' · ' + info.failures + ' failures' : ''}${info.budget_used_pct ? ' · ' + info.budget_used_pct + '% budget' : ''}`;
        providerStripEl.appendChild(badge);
      });
    }

    // ── Legacy health footer ───────────────────────────────
    if (!providersEl) return;
    providersEl.innerHTML = '';
    Object.entries(providers).forEach(([name, info]) => {
      const dot = document.createElement('div');
      dot.className = 'health-provider';
      const state = info.state || 'closed';
      const color = (state === 'closed') ? 'var(--green)'
        : ((state === 'half_open' || state === 'warning') ? 'var(--amber)' : 'var(--red)');
      dot.innerHTML = `<span class="health-dot" style="background:${color}"></span><span class="health-name">${name.replace(/_/g, ' ')}</span>`;
      dot.title = `${name}: ${state} · ${info.budget_used_pct || 0}% budget · ${info.failures || 0} failures`;
      providersEl.appendChild(dot);
    });
    const budgets = Object.values(providers).map(p => p.budget_used_pct || 0).filter(n => n > 0);
    if (budgets.length && budgetEl) {
      const avg = Math.round(budgets.reduce((a, b) => a + b, 0) / budgets.length);
      budgetEl.innerHTML = `<div class="health-budget-bar"><div class="health-budget-fill" style="width:${avg}%"></div></div><span style="font-size:10px;opacity:0.5">${avg}% budget</span>`;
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

// ── Global keyboard shortcuts ─────────────────────────────────────────────
function initKeyboardShortcuts() {
  document.addEventListener('keydown', (e) => {
    const mod = e.metaKey || e.ctrlKey;

    // Esc — close modals, cancel recording
    if (e.key === 'Escape') {
      shortcutModal.classList.remove('open');
      closeCommandPalette();
      toggleSidebar(false);
      if (mediaRecorder && mediaRecorder.state === 'recording') stopRecording();
      return;
    }

    // ? — show shortcuts modal (only when not typing)
    if (e.key === '?' && document.activeElement !== queryInput) {
      e.preventDefault();
      shortcutModal.classList.toggle('open');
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
    if (e.target === shortcutModal) shortcutModal.classList.remove('open');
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
  if (!agentWs || agentWs.readyState > WebSocket.OPEN) initAgentWs();
}
function closeAgentPanel() { agentOverlay.classList.remove('open'); }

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
  rt.className = 'reasoning-trace open';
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

</script>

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

                async def _status_cb(text: str, _ws=ws):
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
                            await _ws.send_json(inner)
                            return
                    except Exception:
                        pass
                    await _ws.send_json({"type": "status", "text": text})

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

                        async def _audio_cb(t: str, _ws=ws):
                            try:
                                inner = json.loads(t)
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
                                    await _ws.send_json(inner)
                                    return
                            except Exception:
                                pass
                            await _ws.send_json({"type": "status", "text": t})

                        async for chunk in _conversation_engine.stream_response(
                            text,
                            session_id,
                            status_callback=_audio_cb,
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


@app.post("/generate/podcast")
async def generate_podcast_endpoint(text: str = Form(...)):
    """Generate a podcast on the given topic."""
    try:
        from generation.podcast import generate_podcast
        router = _conversation_engine._router if _conversation_engine else None
        result = await generate_podcast(text, router)
        return result
    except Exception as e:
        return {"error": str(e), "url": None}


@app.post("/generate/slides")
async def generate_slides_endpoint(text: str = Form(...)):
    """Generate slides on the given topic."""
    try:
        from generation.slides import generate_slides
        router = _conversation_engine._router if _conversation_engine else None
        result = await generate_slides(text, router)
        return result
    except Exception as e:
        return {"error": str(e), "url": None}


@app.get("/status")
async def status_endpoint():
    from inference.rate_limiter import get_limiter
    from memory.semantic import get_stats
    from config import GROQ_API_KEY, DEEPGRAM_API_KEY
    # Voice is available if at least one STT provider is configured or offline whisper exists
    import subprocess
    has_stt_cloud  = bool(GROQ_API_KEY or DEEPGRAM_API_KEY)
    has_whisper_cpp = subprocess.run(
        ["which", "whisper-cpp"], capture_output=True
    ).returncode == 0
    return {
        "timestamp":       datetime.now().isoformat(),
        "voice_available": has_stt_cloud or has_whisper_cpp,
        "kb_stats":        get_stats(),
        "rate_limits":     get_limiter().status(),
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


@app.get("/profile")
async def get_user_profile():
    """Return current user profile summary for UI display."""
    from memory.user_profile import get_profile
    return get_profile().summary()


@app.post("/profile/rate")
async def rate_response(rating: int):
    """Record explicit thumbs up/down feedback (rating: +1 or -1)."""
    from memory.user_profile import get_profile
    get_profile().record_rating(rating)
    return {"ok": True}


@app.get("/concepts")
async def get_concepts(domain: str = None):
    """Return concept mastery summary for the Knowledge Radar widget."""
    from memory.concept_tracker import get_tracker
    tracker = get_tracker()
    summary = tracker.get_mastery_summary(domain=domain)
    due     = tracker.get_due_for_review(domain=domain, limit=5)
    all_c   = tracker.get_all_concepts(domain=domain, min_mastery=0.1)
    return {"summary": summary, "due_for_review": due, "all_concepts": all_c}


@app.get("/watchlist/suggest")
async def watchlist_suggest():
    """Suggest new watchlist topics from episodic memory entity terms."""
    from memory.episodic import recall
    from config import ACADEMIC_WATCHLIST
    # Pull recent memories and extract entity mentions
    recent = recall("research topic", top_k=50)
    entity_counts: dict[str, int] = {}
    for edu in recent:
        for ent in edu.get("metadata", {}).get("entities", []):
            if isinstance(ent, str) and len(ent) > 3:
                entity_counts[ent] = entity_counts.get(ent, 0) + 1
    # Sort by frequency, exclude already-in-watchlist terms
    wl_lower = {w.lower() for w in ACADEMIC_WATCHLIST}
    suggestions = [
        {"term": e, "count": c}
        for e, c in sorted(entity_counts.items(), key=lambda x: -x[1])
        if e.lower() not in wl_lower
    ][:10]
    return {"suggestions": suggestions, "current_watchlist": ACADEMIC_WATCHLIST}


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
