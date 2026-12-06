"""Frameless semi-transparent overlay window with Chromium/Vulkan WebView chat UI.

Tested target: Fedora 44, KDE Plasma (Wayland / KWin).
- Opens maximized, frameless, and semi-transparent (0.55 alpha).
- Left column (x = 0..298, 0.825 alpha) holds static vertical tabs:
  Dashboard, Filesystem, Cameras, Persona Traits (100% selected, 75% unselected).
- Two 2 px white vertical separators at x = 298 and x = width // 2.
- Top-right Minimize, Maximize/Restore, and Close controls.
- When Dashboard is selected, the center column (x = 299..width // 2 - 1, full height)
  hosts a Chromium (QtWebEngine / Vulkan) AI chat UI styled like Gemini.
"""

import json
import math
import os
import sys

# Ensure Chromium inside QtWebEngine uses Vulkan/Wayland cleanly on KDE Plasma.
os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--enable-features=Vulkan --ignore-gpu-blocklist --no-sandbox",
)

from PySide6.QtCore import (
    QDir,
    QEasingCurve,
    QEvent,
    QFileInfo,
    QSequentialAnimationGroup,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QKeyEvent, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QFileDialog,
    QFileIconProvider,
    QFileSystemModel,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListView,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QStyle,
    QToolButton,
    QTreeView,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

TITLE = "Vulkan Window Pane"
# Rigged Meshy model rendered with Vulkan into the rightmost column (Column 3).
MESHY_MODEL_PATH = "/python/workspace/meshy_handoff/rigged/cyborg_avatar_rigged.glb"
MESHY_FRAME_MS = 33       # 16 ms (60 fps) measured 37-47 fps on the Quadro M600M: readback cannot sustain it
IDLE_CHECK_S = 2.0        # after a voice ends, jawOpen is watched this long (must stay 0)
REPLAY_BTN_SIZE = 40      # replay button under the model (scaled with the 7/8 band)
REPLAY_BTN_MARGIN = 14
WIRE_FADE_S = 0.40        # textured <-> wireframe cross-dissolve
TOGGLE_SLIDE_S = 0.15     # knob slide of the wireframe switch
CAPTION_HEIGHT = 34       # caption strip between the model and the replay button
CAPTION_HOLD_S = 1.5      # keep the last line on screen after the voice ends
CAPTION_PAUSE_S = 0.3     # a gap this long between words starts a new caption phrase
APP_ID = "vulkan-window-pane"
RESTORED_SIZE = (960, 600)

# Overlay & column colors (matching original Vulkan CLEAR_COLOR)
CLEAR_RGBA = (20, 26, 41, 140)         # ~0.55 alpha
TAB_COLUMN_RGBA = (20, 26, 41, 210)    # +50% opacity (~0.825 alpha)

# Cinematic IMAX top & bottom framing (1/16 top, 1/16 bottom -> center 7/8 viewport)
IMAX_BAR_RATIO = 1 / 16
IMAX_BAR_COLOR = QColor(4, 5, 8, 255)
IMAX_EDGE_COLOR = QColor(255, 255, 255, 55)

# Vertical separators (logical pixels)
SEPARATOR_WIDTH = 2
SEPARATOR_COLOR = QColor(255, 255, 255, 255)
TAB_SEPARATOR_X = 298

# Static vertical tabs (left of TAB_SEPARATOR_X)
TABS = ("Dashboard", "Filesystem", "Instruction Sets")
TAB_START_Y = 50
TAB_MARGIN_X = 10
TAB_HEIGHT = 32
TAB_GAP = 2
TAB_RADIUS = 8
TAB_ACTIVE_BG = QColor(205, 210, 218, 255)          # 100% opacity
TAB_INACTIVE_BG = QColor(180, 186, 196, 191)        # 75% opacity
TAB_HOVER_BG = QColor(194, 200, 210, 191)           # 75% opacity, brighter tint
TAB_ACTIVE_FG = QColor(32, 33, 36, 255)             # 100% opacity (#202124)
TAB_INACTIVE_FG = QColor(32, 33, 36, 191)           # 75% opacity

# Top-right window controls
BTN_W = 44
BTN_H = 32
BTN_GAP = 4
BAR_PAD = 6
BAR_MARGIN_X = 12
BAR_MARGIN_Y = 10
BUTTON_ORDER = ("minimize", "maximize", "close")


CHAT_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Dashboard Chat</title>
<style>
  :root {
    --bg-canvas: rgba(248, 250, 253, 0.94);
    --bg-composer: #ffffff;
    --bg-user-bubble: #e9eef6;
    --bg-hover: rgba(68, 71, 70, 0.08);
    --bg-chip: #eef3fc;
    --text-primary: #1f1f1f;
    --bg-topbar: rgba(248, 250, 253, 0.85);
    --bg-pill: rgba(68, 71, 70, 0.07);
    --bg-code: rgba(68, 71, 70, 0.08);
    --bg-att: rgba(255, 255, 255, 0.78);
    --bg-canvas-fade: rgba(248, 250, 253, 0);
    --text-secondary: #5f6368;
    --icon-color: #444746;
    --border-subtle: rgba(68, 71, 70, 0.14);
    --border-topbar: rgba(68, 71, 70, 0.08);
    --accent: #1a73e8;
    --accent-hover: #1557b0;
    --danger: #d93025;
    --send-bg: #1f1f1f;
    --send-fg: #ffffff;
    --send-disabled-bg: #d3d7de;
    --send-disabled-fg: #7a7f87;
  }

  :root[data-theme="dark"] {
    --bg-canvas: rgba(19, 19, 20, 0.94);
    --bg-topbar: rgba(19, 19, 20, 0.88);
    --bg-composer: #1e1f20;
    --bg-user-bubble: #282a2c;
    --bg-hover: rgba(232, 234, 237, 0.10);
    --bg-chip: #2b2d30;
    --bg-pill: rgba(232, 234, 237, 0.10);
    --bg-code: rgba(232, 234, 237, 0.12);
    --bg-att: rgba(30, 31, 32, 0.88);
    --bg-canvas-fade: rgba(19, 19, 20, 0);
    --text-primary: #e3e3e3;
    --text-secondary: #9aa0a6;
    --icon-color: #c4c7c5;
    --border-subtle: rgba(232, 234, 237, 0.14);
    --border-topbar: rgba(232, 234, 237, 0.09);
    --accent: #8ab4f8;
    --accent-hover: #aecbfa;
    --danger: #f28b82;
    --send-bg: #e3e3e3;
    --send-fg: #131314;
    --send-disabled-bg: #35373a;
    --send-disabled-fg: #75797f;
  }

  * {
    box-sizing: border-box;
    margin: 0;
    padding: 0;
  }

  html, body {
    height: 100%;
    width: 100%;
    overflow: hidden;
    background: var(--bg-canvas);
    color: var(--text-primary);
    font-family: "Noto Sans", "Inter", system-ui, -apple-system, sans-serif;
    font-size: 14px;
    line-height: 1.55;
    -webkit-font-smoothing: antialiased;
  }

  .app {
    display: flex;
    flex-direction: column;
    height: 100vh;
    width: 100%;
  }

  /* Subtle top bar matching Gemini */
  .topbar {
    flex: 0 0 auto;
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 10px 18px;
    border-bottom: 1px solid var(--border-topbar);
    background: var(--bg-topbar);
    backdrop-filter: blur(8px);
  }

  .brand {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 16px;
    font-weight: 500;
    color: var(--text-primary);
    letter-spacing: -0.01em;
  }

  .topbar-right {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .model-pill {
    font-size: 12px;
    color: var(--text-secondary);
    background: var(--bg-pill);
    padding: 3px 10px;
    border-radius: 999px;
    font-weight: 500;
  }

  .theme-toggle {
    border: 1px solid var(--border-subtle);
    background: transparent;
    color: var(--icon-color);
    width: 30px;
    height: 30px;
    border-radius: 8px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: background 0.15s ease, color 0.15s ease, border-color 0.15s ease;
  }
  .theme-toggle:hover {
    background: var(--bg-hover);
    color: var(--text-primary);
  }

  /* Scrollable conversation area */
  .messages {
    flex: 1 1 auto;
    overflow-y: auto;
    padding: 20px 22px 16px 22px;
    display: flex;
    flex-direction: column;
    gap: 20px;
    scroll-behavior: smooth;
  }

  .messages::-webkit-scrollbar {
    width: 6px;
  }
  .messages::-webkit-scrollbar-thumb {
    background: rgba(68, 71, 70, 0.22);
    border-radius: 999px;
  }
  .messages::-webkit-scrollbar-track {
    background: transparent;
  }

  .msg-row {
    display: flex;
    width: 100%;
  }

  .msg-row.user {
    justify-content: flex-end;
  }

  .user-bubble {
    max-width: 82%;
    background: var(--bg-user-bubble);
    color: var(--text-primary);
    padding: 11px 16px;
    border-radius: 20px 20px 6px 20px;
    white-space: pre-wrap;
    word-wrap: break-word;
    font-size: 14px;
  }

  .user-attachments {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 6px;
  }

  .att-tag {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 11.5px;
    background: var(--bg-att);
    border: 1px solid var(--border-subtle);
    border-radius: 8px;
    padding: 2px 8px;
    color: var(--text-secondary);
  }

  .msg-row.model {
    align-items: flex-start;
    gap: 12px;
  }

  .sparkle-badge {
    flex: 0 0 28px;
    width: 28px;
    height: 28px;
    display: flex;
    align-items: center;
    justify-content: center;
    margin-top: 2px;
  }

  .model-body {
    flex: 1 1 auto;
    min-width: 0;
    color: var(--text-primary);
    font-size: 14px;
  }

  .model-body p {
    margin-bottom: 10px;
  }

  /* Streamed spoken words: soft blur-to-sharp fade, like streaming AI chat UIs. */
  .model-body .sw {
    opacity: 0;
    display: inline;
    animation: sw-in 460ms cubic-bezier(0.2, 0.7, 0.2, 1) forwards;
  }
  @keyframes sw-in {
    from { opacity: 0; filter: blur(4px); }
    to   { opacity: 1; filter: blur(0); }
  }
  .model-body p:last-child {
    margin-bottom: 0;
  }

  .model-body ul {
    margin: 6px 0 10px 20px;
  }
  .model-body li {
    margin-bottom: 4px;
  }

  .model-body code {
    font-family: "Noto Sans Mono", ui-monospace, monospace;
    font-size: 12.5px;
    background: var(--bg-code);
    padding: 1px 5px;
    border-radius: 5px;
  }

  .model-actions {
    display: flex;
    gap: 4px;
    margin-top: 8px;
  }

  .action-btn {
    border: none;
    background: transparent;
    color: var(--text-secondary);
    width: 28px;
    height: 28px;
    border-radius: 50%;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: background 0.15s ease;
  }
  .action-btn:hover {
    background: var(--bg-hover);
    color: var(--text-primary);
  }

  /* Typing dots */
  .typing {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 6px 0;
  }
  .typing span {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: #8ab4f8;
    animation: bounce 1.1s infinite ease-in-out;
  }
  .typing span:nth-child(2) { animation-delay: 0.16s; }
  .typing span:nth-child(3) { animation-delay: 0.32s; }
  @keyframes bounce {
    0%, 80%, 100% { transform: scale(0.7); opacity: 0.45; }
    40% { transform: scale(1.1); opacity: 1; }
  }

  /* Bottom Gemini-style composer */
  .composer-wrap {
    flex: 0 0 auto;
    padding: 8px 18px 16px 18px;
    background: linear-gradient(180deg, var(--bg-canvas-fade) 0%, var(--bg-canvas) 26%);
  }

  .composer {
    background: var(--bg-composer);
    border: 1px solid var(--border-subtle);
    border-radius: 26px;
    box-shadow: 0 2px 10px rgba(31, 31, 31, 0.06);
    padding: 10px 12px 8px 14px;
    display: flex;
    flex-direction: column;
    gap: 6px;
    transition: border-color 0.15s ease, box-shadow 0.15s ease;
  }

  .composer:focus-within {
    border-color: rgba(26, 115, 232, 0.45);
    box-shadow: 0 3px 14px rgba(26, 115, 232, 0.10);
  }

  .pending-attachments {
    display: none;
    flex-wrap: wrap;
    gap: 6px;
    padding: 2px 2px 4px 2px;
  }
  .pending-attachments.has-items {
    display: flex;
  }

  .chip {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: var(--bg-chip);
    color: var(--text-primary);
    font-size: 12px;
    padding: 4px 9px;
    border-radius: 10px;
    max-width: 220px;
  }
  .chip-name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .chip-remove {
    border: none;
    background: transparent;
    color: var(--text-secondary);
    cursor: pointer;
    font-size: 14px;
    line-height: 1;
    padding: 0 2px;
  }
  .chip-remove:hover {
    color: var(--danger);
  }

  #prompt-input {
    width: 100%;
    border: none;
    outline: none;
    resize: none;
    background: transparent;
    color: var(--text-primary);
    font-family: inherit;
    font-size: 14px;
    line-height: 1.5;
    min-height: 24px;
    max-height: 150px;
    overflow-y: auto;
    padding: 2px 4px;
  }
  #prompt-input::placeholder {
    color: var(--text-secondary);
  }

  .composer-toolbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding-top: 2px;
  }

  .toolbar-left, .toolbar-right {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .icon-btn {
    border: none;
    background: transparent;
    color: var(--icon-color);
    width: 36px;
    height: 36px;
    border-radius: 50%;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: background 0.15s ease, color 0.15s ease;
  }
  .icon-btn:hover {
    background: var(--bg-hover);
    color: var(--text-primary);
  }

  .icon-btn.recording {
    background: rgba(217, 48, 37, 0.14);
    color: var(--danger);
    animation: pulse 1.2s infinite;
  }
  @keyframes pulse {
    0% { box-shadow: 0 0 0 0 rgba(217, 48, 37, 0.35); }
    70% { box-shadow: 0 0 0 8px rgba(217, 48, 37, 0); }
    100% { box-shadow: 0 0 0 0 rgba(217, 48, 37, 0); }
  }

  .send-btn {
    border: none;
    background: var(--send-bg);
    color: var(--send-fg);
    width: 36px;
    height: 36px;
    border-radius: 50%;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: background 0.15s ease, opacity 0.15s ease, transform 0.1s ease;
  }
  .send-btn:hover:not(:disabled) {
    background: var(--accent);
  }
  .send-btn:active:not(:disabled) {
    transform: scale(0.95);
  }
  .send-btn:disabled {
    background: var(--send-disabled-bg);
    color: var(--send-disabled-fg);
    cursor: default;
  }

  .mic-status {
    font-size: 11.5px;
    color: var(--danger);
    display: none;
    padding-left: 4px;
  }
  .mic-status.active {
    display: inline;
  }
</style>
</head>
<body>
  <div class="app">
    <header class="topbar">
      <div class="brand">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
          <path d="M12 2C12.8 7.2 16.8 11.2 22 12C16.8 12.8 12.8 16.8 12 22C11.2 16.8 7.2 12.8 2 12C7.2 11.2 11.2 7.2 12 2Z" fill="url(#g1)"/>
          <defs>
            <linearGradient id="g1" x1="2" y1="2" x2="22" y2="22" gradientUnits="userSpaceOnUse">
              <stop stop-color="#4285F4"/>
              <stop offset="0.55" stop-color="#9B72CB"/>
              <stop offset="1" stop-color="#D96570"/>
            </linearGradient>
          </defs>
        </svg>
        <span id="assistant-name"></span>
      </div>
      <div class="topbar-right">
        <span class="model-pill">Dashboard</span>
        <button id="theme-btn" class="theme-toggle" title="Switch to dark theme" type="button" aria-label="Toggle theme"></button>
      </div>
    </header>

    <main id="messages" class="messages">
      <div class="msg-row model">
        <div class="sparkle-badge">
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none">
            <path d="M12 2C12.8 7.2 16.8 11.2 22 12C16.8 12.8 12.8 16.8 12 22C11.2 16.8 7.2 12.8 2 12C7.2 11.2 11.2 7.2 12 2Z" fill="url(#g2)"/>
            <defs>
              <linearGradient id="g2" x1="2" y1="2" x2="22" y2="22" gradientUnits="userSpaceOnUse">
                <stop stop-color="#4285F4"/>
                <stop offset="0.55" stop-color="#9B72CB"/>
                <stop offset="1" stop-color="#D96570"/>
              </linearGradient>
            </defs>
          </svg>
        </div>
        <div class="model-body">
          <p><strong>Dashboard AI Chat</strong> is live inside your frameless overlay.</p>
          <p>Type a prompt below, attach files with <code>+</code>, or toggle the microphone button. Press <code>Enter</code> to send or <code>Shift+Enter</code> for a new line.</p>
        </div>
      </div>
    </main>

    <section class="composer-wrap">
      <div class="composer">
        <div id="pending-attachments" class="pending-attachments"></div>
        <textarea id="prompt-input" rows="1" placeholder="Ask anything"></textarea>
        <div class="composer-toolbar">
          <div class="toolbar-left">
            <button id="attach-btn" class="icon-btn" title="Add attachment" type="button">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
                <line x1="12" y1="5" x2="12" y2="19"></line>
                <line x1="5" y1="12" x2="19" y2="12"></line>
              </svg>
            </button>
            <input id="file-input" type="file" multiple hidden />
            <span id="mic-status" class="mic-status">Listening...</span>
          </div>
          <div class="toolbar-right">
            <button id="mic-btn" class="icon-btn" title="Use microphone" type="button">
              <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <rect x="9" y="2" width="6" height="12" rx="3"></rect>
                <path d="M5 10a7 7 0 0 0 14 0"></path>
                <line x1="12" y1="17" x2="12" y2="21"></line>
                <line x1="8" y1="21" x2="16" y2="21"></line>
              </svg>
            </button>
            <button id="send-btn" class="send-btn" title="Submit" type="button" disabled>
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
                <line x1="12" y1="19" x2="12" y2="5"></line>
                <polyline points="5 12 12 5 19 12"></polyline>
              </svg>
            </button>
          </div>
        </div>
      </div>
    </section>
  </div>

<script>
  const messagesEl = document.getElementById("messages");
  const inputEl = document.getElementById("prompt-input");
  const sendBtn = document.getElementById("send-btn");
  const attachBtn = document.getElementById("attach-btn");
  const fileInput = document.getElementById("file-input");
  const pendingEl = document.getElementById("pending-attachments");
  const micBtn = document.getElementById("mic-btn");
  const micStatus = document.getElementById("mic-status");

  let pendingFiles = [];
  let recording = false;
  let recognition = null;

  function sparkleSvg() {
    return `<svg width="22" height="22" viewBox="0 0 24 24" fill="none">
      <path d="M12 2C12.8 7.2 16.8 11.2 22 12C16.8 12.8 12.8 16.8 12 22C11.2 16.8 7.2 12.8 2 12C7.2 11.2 11.2 7.2 12 2Z" fill="#4285F4"/>
    </svg>`;
  }

  function escapeHtml(text) {
    return text.replace(/[&<>"']/g, ch => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[ch]));
  }

  function updateSendState() {
    sendBtn.disabled = inputEl.value.trim().length === 0 && pendingFiles.length === 0;
  }

  function autoResize() {
    inputEl.style.height = "auto";
    inputEl.style.height = Math.min(inputEl.scrollHeight, 150) + "px";
    updateSendState();
  }

  function renderPending() {
    pendingEl.innerHTML = "";
    pendingEl.classList.toggle("has-items", pendingFiles.length > 0);
    pendingFiles.forEach((f, idx) => {
      const chip = document.createElement("div");
      chip.className = "chip";
      chip.innerHTML = `<span class="chip-name" title="${escapeHtml(f.name)}">${escapeHtml(f.name)}</span>
        <button class="chip-remove" type="button" aria-label="Remove">&times;</button>`;
      chip.querySelector(".chip-remove").addEventListener("click", () => {
        pendingFiles.splice(idx, 1);
        renderPending();
        updateSendState();
      });
      pendingEl.appendChild(chip);
    });
  }

  attachBtn.addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", () => {
    for (const f of fileInput.files) {
      pendingFiles.push(f);
    }
    fileInput.value = "";
    renderPending();
    updateSendState();
    inputEl.focus();
  });

  function setRecording(state) {
    recording = state;
    micBtn.classList.toggle("recording", recording);
    micStatus.classList.toggle("active", recording);
  }

  micBtn.addEventListener("click", () => {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (recording) {
      if (recognition) {
        try { recognition.stop(); } catch (_) {}
      }
      setRecording(false);
      return;
    }
    setRecording(true);
    if (SpeechRec) {
      recognition = new SpeechRec();
      recognition.continuous = false;
      recognition.interimResults = true;
      recognition.onresult = (ev) => {
        let transcript = "";
        for (let i = 0; i < ev.results.length; i++) {
          transcript += ev.results[i][0].transcript;
        }
        inputEl.value = transcript;
        autoResize();
      };
      recognition.onerror = () => setRecording(false);
      recognition.onend = () => setRecording(false);
      try { recognition.start(); } catch (_) { setRecording(false); }
    }
  });

  function scrollBottom() {
    messagesEl.scrollTop = messagesEl.scrollHeight;
  }

  function appendUserMessage(text, files) {
    const row = document.createElement("div");
    row.className = "msg-row user";
    let attHtml = "";
    if (files.length > 0) {
      attHtml = `<div class="user-attachments">${files.map(
        f => `<span class="att-tag">&#128206; ${escapeHtml(f.name)}</span>`
      ).join("")}</div>`;
    }
    row.innerHTML = `<div class="user-bubble">${attHtml}${escapeHtml(text)}</div>`;
    messagesEl.appendChild(row);
    scrollBottom();
  }

  function appendModelReply(prompt, files) {
    const row = document.createElement("div");
    row.className = "msg-row model";
    row.innerHTML = `<div class="sparkle-badge">${sparkleSvg()}</div>
      <div class="model-body"><div class="typing"><span></span><span></span><span></span></div></div>`;
    messagesEl.appendChild(row);
    scrollBottom();

    setTimeout(() => {
      const body = row.querySelector(".model-body");
      const fileSummary = files.length
        ? `<p>Attached: ${files.map(f => `<code>${escapeHtml(f.name)}</code>`).join(", ")}</p>`
        : "";
      const safePrompt = escapeHtml(prompt || "(attachment only)");
      body.innerHTML = `
        <p>Received: <strong>${safePrompt}</strong></p>
        ${fileSummary}
        <p>This Dashboard WebView is ready to wire into your local <code>aiStudio_service.py</code>, <code>google-ai-service.py</code>, or <code>mq-conversation-hub</code> backend whenever you're ready.</p>
        <div class="model-actions">
          <button class="action-btn copy-btn" title="Copy response" type="button">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <rect x="9" y="9" width="13" height="13" rx="2"></rect>
              <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
            </svg>
          </button>
        </div>`;
      const copyBtn = body.querySelector(".copy-btn");
      copyBtn.addEventListener("click", () => {
        navigator.clipboard?.writeText(body.innerText.trim());
      });
      scrollBottom();
    }, 380);
  }

  function submitPrompt() {
    const text = inputEl.value.trim();
    if (!text && pendingFiles.length === 0) return;
    const files = pendingFiles.slice();
    pendingFiles = [];
    renderPending();
    inputEl.value = "";
    autoResize();
    if (recording) setRecording(false);
    appendUserMessage(text, files);
    appendModelReply(text, files);
  }

  inputEl.addEventListener("input", autoResize);
  inputEl.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && !ev.shiftKey) {
      ev.preventDefault();
      submitPrompt();
    }
  });
  sendBtn.addEventListener("click", submitPrompt);

  const themeBtn = document.getElementById("theme-btn");
  const SUN_SVG = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
    <circle cx="12" cy="12" r="4.2"></circle>
    <line x1="12" y1="2.5" x2="12" y2="5"></line>
    <line x1="12" y1="19" x2="12" y2="21.5"></line>
    <line x1="4.9" y1="4.9" x2="6.7" y2="6.7"></line>
    <line x1="17.3" y1="17.3" x2="19.1" y2="19.1"></line>
    <line x1="2.5" y1="12" x2="5" y2="12"></line>
    <line x1="19" y1="12" x2="21.5" y2="12"></line>
    <line x1="4.9" y1="19.1" x2="6.7" y2="17.3"></line>
    <line x1="17.3" y1="6.7" x2="19.1" y2="4.9"></line>
  </svg>`;
  const MOON_SVG = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
    <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"></path>
  </svg>`;

  // Assistant name comes from the app's --name parameter (never hard-coded).
  window.setAssistantName = function(name) {
    const clean = (name || "").trim();
    const nameEl = document.getElementById("assistant-name");
    nameEl.textContent = clean;
    nameEl.style.display = clean ? "" : "none";
    inputEl.placeholder = clean ? `Ask ${clean}` : "Ask anything";
    document.title = clean || "Dashboard";
  };
  window.setAssistantName("");

  // Spoken replies stream into the thread word by word, in time with the voice.
  const spoken = {};
  function nearBottom() {
    return messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight < 80;
  }
  window.beginSpokenReply = function(id) {
    const row = document.createElement("div");
    row.className = "msg-row model";
    row.innerHTML = `<div class="sparkle-badge">${sparkleSvg()}</div><div class="model-body"><p class="spoken"></p></div>`;
    messagesEl.appendChild(row);
    spoken[id] = row;
    scrollBottom();
  };
  window.appendSpokenWord = function(id, word) {
    const row = spoken[id];
    if (!row) return;
    const stick = nearBottom();
    const span = document.createElement("span");
    span.className = "sw";
    span.textContent = word + " ";
    row.querySelector(".spoken").appendChild(span);
    if (stick) scrollBottom();
  };
  window.endSpokenReply = function(id) {
    const row = spoken[id];
    if (!row) return;
    const body = row.querySelector(".model-body");
    const actions = document.createElement("div");
    actions.className = "model-actions";
    actions.innerHTML = `<button class="action-btn copy-btn" title="Copy response" type="button">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <rect x="9" y="9" width="13" height="13" rx="2"></rect>
          <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>
        </svg></button>`;
    body.appendChild(actions);
    actions.querySelector(".copy-btn").addEventListener("click", () => {
      navigator.clipboard?.writeText(body.querySelector(".spoken").innerText.trim());
    });
    delete spoken[id];
    if (nearBottom()) scrollBottom();
  };

  window.setTheme = function(isDark) {
    document.documentElement.setAttribute("data-theme", isDark ? "dark" : "light");
    themeBtn.innerHTML = isDark ? SUN_SVG : MOON_SVG;
    themeBtn.title = isDark ? "Switch to light theme" : "Switch to dark theme";
  };
  window.setTheme(false);

  themeBtn.addEventListener("click", () => {
    console.log("__VOID_THEME_TOGGLE__");
  });
</script>
</body>
</html>
"""


class ChatWebPage(QWebEnginePage):
    """WebEngine page that supports native file selection, mic permissions, and theme sync."""

    themeToggleRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.featurePermissionRequested.connect(self._on_permission)

    def javaScriptConsoleMessage(self, level, message, lineNumber, sourceID) -> None:
        if message == "__VOID_THEME_TOGGLE__":
            self.themeToggleRequested.emit()
            return
        super().javaScriptConsoleMessage(level, message, lineNumber, sourceID)

    def _on_permission(self, origin, feature) -> None:
        if feature == QWebEnginePage.Feature.MediaAudioCapture:
            self.setFeaturePermission(
                origin, feature, QWebEnginePage.PermissionPolicy.PermissionGrantedByUser
            )
        else:
            self.setFeaturePermission(
                origin, feature, QWebEnginePage.PermissionPolicy.PermissionDeniedByUser
            )

    def chooseFiles(self, mode, old_files, accepted_mime_types):
        parent = self.parent() if isinstance(self.parent(), QWidget) else None
        if mode == QWebEnginePage.FileSelectionMode.FileSelectOpenMultiple:
            files, _ = QFileDialog.getOpenFileNames(parent, "Add Attachments")
            return files
        path, _ = QFileDialog.getOpenFileName(parent, "Add Attachment")
        return [path] if path else []



IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".ico"}
LAZY_PLACEHOLDER_ROLE = Qt.ItemDataRole.UserRole + 2
ITEM_PATH_ROLE = Qt.ItemDataRole.UserRole + 1


def _format_size(num_bytes: int) -> str:
    if num_bytes < 0:
        return ""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num_bytes < 1024 or unit == "TB":
            return f"{num_bytes:.0f} {unit}" if unit == "B" else f"{num_bytes:.1f} {unit}"
        num_bytes /= 1024.0
    return ""


def _make_view_icon(kind: str, color: QColor) -> QIcon:
    """Create sleek, minimal monochrome icons for tree, list, thumb, up, and remove."""
    size = 18
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    if kind == "tree":
        # Hierarchical tree branches
        p.drawLine(QPointF(4, 3.5), QPointF(4, 14.5))
        p.drawLine(QPointF(4, 5.5), QPointF(8, 5.5))
        p.drawLine(QPointF(4, 10.0), QPointF(8, 10.0))
        p.drawLine(QPointF(4, 14.5), QPointF(8, 14.5))
        p.drawLine(QPointF(10.5, 5.5), QPointF(15, 5.5))
        p.drawLine(QPointF(10.5, 10.0), QPointF(15, 10.0))
        p.drawLine(QPointF(10.5, 14.5), QPointF(15, 14.5))
    elif kind == "list":
        # Minimal horizontal list rows
        for y in (4.5, 9.0, 13.5):
            p.drawPoint(QPointF(3.5, y))
            p.drawLine(QPointF(6.5, y), QPointF(15.0, y))
    elif kind == "thumb":
        # 2x2 rounded thumbnail grid
        for x in (3.0, 10.2):
            for y in (3.0, 10.2):
                p.drawRoundedRect(QRectF(x, y, 4.8, 4.8), 1.2, 1.2)
    elif kind == "up":
        # Parent directory arrow
        p.drawLine(QPointF(9, 14.5), QPointF(9, 4.0))
        p.drawLine(QPointF(5, 8.0), QPointF(9, 4.0))
        p.drawLine(QPointF(13, 8.0), QPointF(9, 4.0))
    elif kind == "remove":
        # Crisp X icon
        p.drawLine(QPointF(5, 5), QPointF(13, 13))
        p.drawLine(QPointF(13, 5), QPointF(5, 13))
    elif kind == "sun":
        # Sleek minimal sun icon (light mode)
        cx, cy = 9.0, 9.0
        p.drawEllipse(QPointF(cx, cy), 3.1, 3.1)
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            p.drawLine(
                QPointF(cx + math.cos(rad) * 5.0, cy + math.sin(rad) * 5.0),
                QPointF(cx + math.cos(rad) * 6.8, cy + math.sin(rad) * 6.8),
            )
    elif kind == "moon":
        # Sleek minimal crescent moon icon (dark mode)
        outer = QPainterPath()
        outer.addEllipse(QPointF(9.2, 9.2), 5.6, 5.6)
        cutout = QPainterPath()
        cutout.addEllipse(QPointF(12.2, 6.6), 4.8, 4.8)
        crescent = outer.subtracted(cutout)
        p.drawPath(crescent)

    p.end()
    return QIcon(pm)


class ThumbnailIconProvider(QFileIconProvider):
    """Provides cached image thumbnails in Thumb View and standard icons otherwise."""

    def __init__(self) -> None:
        super().__init__()
        self._cache: dict[str, QIcon] = {}
        self.thumbnails_enabled = False

    def icon(self, arg):
        if self.thumbnails_enabled and isinstance(arg, QFileInfo) and arg.isFile():
            suffix = f".{arg.suffix().lower()}"
            if suffix in IMAGE_EXTENSIONS and arg.size() <= 10 * 1024 * 1024:
                path = arg.absoluteFilePath()
                cached = self._cache.get(path)
                if cached is not None:
                    return cached
                pm = QPixmap(path)
                if not pm.isNull():
                    scaled = pm.scaled(
                        64, 64,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    ic = QIcon(scaled)
                    if len(self._cache) > 256:
                        self._cache.clear()
                    self._cache[path] = ic
                    return ic
        return super().icon(arg)


class DropStagingTree(QTreeWidget):
    """FileZilla-style expandable tree staging area with per-row remove buttons."""

    itemsChanged = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setColumnCount(3)
        self.setHeaderLabels(["Staged Item", "Size", ""])
        self.setAcceptDrops(True)
        self.setDragEnabled(False)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.setDropIndicatorShown(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setUniformRowHeights(True)
        self.setAnimated(True)
        self.setIndentation(18)
        self.setRootIsDecorated(True)

        hdr = self.header()
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(2, 34)

        self._dark = False
        self._remove_icon = _make_view_icon("remove", QColor(95, 99, 104))
        self._remove_hover_icon = _make_view_icon("remove", QColor(217, 48, 37))
        self._folder_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon)
        self._file_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)

        self.itemExpanded.connect(self._on_item_expanded)
        self._apply_style(drag_active=False)

    def set_dark_theme(self, dark: bool) -> None:
        self._dark = dark
        self._remove_icon = _make_view_icon(
            "remove", QColor(180, 186, 196) if dark else QColor(95, 99, 104)
        )
        self._apply_style(drag_active=False)
        # Refresh existing row remove button icons
        def _refresh(item: QTreeWidgetItem) -> None:
            btn = self.itemWidget(item, 2)
            if isinstance(btn, QToolButton):
                btn.setIcon(self._remove_icon)
            for i in range(item.childCount()):
                _refresh(item.child(i))
        for i in range(self.topLevelItemCount()):
            _refresh(self.topLevelItem(i))

    def _apply_style(self, drag_active: bool) -> None:
        if self._dark:
            border = "2px dashed #8ab4f8" if drag_active else "1px solid rgba(232, 234, 237, 0.14)"
            bg = "rgba(40, 52, 74, 0.92)" if drag_active else "rgba(30, 31, 32, 0.94)"
            fg = "#e3e3e3"
            sel_bg = "rgba(138, 180, 248, 0.22)"
            sel_fg = "#e3e3e3"
            hdr_bg = "rgba(38, 40, 43, 0.96)"
            hdr_fg = "#9aa0a6"
            hdr_bdr = "rgba(232, 234, 237, 0.10)"
        else:
            border = "2px dashed #1a73e8" if drag_active else "1px solid rgba(68, 71, 70, 0.14)"
            bg = "rgba(232, 240, 254, 0.92)" if drag_active else "rgba(255, 255, 255, 0.92)"
            fg = "#1f1f1f"
            sel_bg = "#e8f0fe"
            sel_fg = "#1f1f1f"
            hdr_bg = "rgba(241, 243, 244, 0.95)"
            hdr_fg = "#5f6368"
            hdr_bdr = "rgba(68, 71, 70, 0.12)"
        self.setStyleSheet(
            f"""
            QTreeWidget {{
                background: {bg};
                border: {border};
                border-radius: 10px;
                color: {fg};
                font-family: "Noto Sans", "Inter", sans-serif;
                font-size: 12px;
                outline: 0;
            }}
            QTreeWidget::item {{
                height: 22px;
                padding: 1px 4px;
            }}
            QTreeWidget::item:selected {{
                background: {sel_bg};
                color: {sel_fg};
            }}
            QHeaderView::section {{
                background: {hdr_bg};
                color: {hdr_fg};
                border: none;
                border-bottom: 1px solid {hdr_bdr};
                padding: 4px 8px;
                font-size: 11.5px;
                font-weight: 600;
            }}
            """
        )

    def _attach_remove_button(self, item: QTreeWidgetItem) -> None:
        btn = QToolButton(self)
        btn.setIcon(self._remove_icon)
        btn.setIconSize(QSize(14, 14))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip("Remove from staging")
        btn.setAutoRaise(True)
        btn.setStyleSheet(
            """
            QToolButton {
                border: none;
                background: transparent;
                border-radius: 10px;
                padding: 2px;
            }
            QToolButton:hover {
                background: rgba(217, 48, 37, 0.12);
            }
            """
        )
        btn.clicked.connect(lambda _checked=False, target=item: self._remove_item(target))
        self.setItemWidget(item, 2, btn)

    def _remove_item(self, item: QTreeWidgetItem) -> None:
        parent = item.parent()
        if parent is not None:
            parent.removeChild(item)
        else:
            idx = self.indexOfTopLevelItem(item)
            if idx >= 0:
                self.takeTopLevelItem(idx)
        self.itemsChanged.emit(self.topLevelItemCount())

    def _make_entry_item(self, path: str, parent: QTreeWidgetItem | None = None) -> QTreeWidgetItem:
        info = QFileInfo(path)
        name = info.fileName() or path
        is_dir = info.isDir()
        size_text = "Folder" if is_dir else _format_size(info.size())

        item = QTreeWidgetItem([name, size_text, ""])
        item.setIcon(0, self._folder_icon if is_dir else self._file_icon)
        item.setToolTip(0, path)
        item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        item.setData(0, ITEM_PATH_ROLE, path)

        if parent is None:
            self.addTopLevelItem(item)
        else:
            parent.addChild(item)
        self._attach_remove_button(item)

        if is_dir:
            # Add lazy placeholder so expanding loads directory contents on demand
            placeholder = QTreeWidgetItem(["Loading...", "", ""])
            placeholder.setData(0, LAZY_PLACEHOLDER_ROLE, True)
            item.addChild(placeholder)
        return item

    def _populate_folder_children(self, folder_item: QTreeWidgetItem) -> None:
        if folder_item.childCount() == 1 and folder_item.child(0).data(0, LAZY_PLACEHOLDER_ROLE):
            folder_item.takeChild(0)
        else:
            return

        folder_path = folder_item.data(0, ITEM_PATH_ROLE)
        if not folder_path:
            return

        try:
            entries = sorted(
                os.scandir(folder_path),
                key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()),
            )
        except OSError:
            return

        for entry in entries:
            self._make_entry_item(entry.path, parent=folder_item)

    def _on_item_expanded(self, item: QTreeWidgetItem) -> None:
        self._populate_folder_children(item)

    def add_path(self, path: str) -> None:
        if not path or not os.path.exists(path):
            return
        norm = os.path.abspath(path)
        # Skip duplicate top-level entries
        for i in range(self.topLevelItemCount()):
            if self.topLevelItem(i).data(0, ITEM_PATH_ROLE) == norm:
                return
        item = self._make_entry_item(norm, parent=None)
        if os.path.isdir(norm):
            # Pre-populate immediate children so FileZilla-style expansion is instant
            self._populate_folder_children(item)
            item.setExpanded(True)
        self.itemsChanged.emit(self.topLevelItemCount())

    def clear_all(self) -> None:
        self.clear()
        self.itemsChanged.emit(0)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._apply_style(drag_active=True)
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._apply_style(drag_active=False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        self._apply_style(drag_active=False)
        if not event.mimeData().hasUrls():
            event.ignore()
            return
        for url in event.mimeData().urls():
            if url.isLocalFile():
                self.add_path(url.toLocalFile())
        event.acceptProposedAction()


class FilesystemPanel(QWidget):
    """Split filesystem browser (top 50%) + FileZilla-style drop staging tree (bottom 50%)."""

    themeToggleRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.current_dir = "/"
        self._split_initialized = False
        self._dark = False

        self.setStyleSheet(
            """
            QWidget#FsRoot {
                background: rgba(248, 250, 253, 0.94);
                color: #1f1f1f;
                font-family: "Noto Sans", "Inter", sans-serif;
            }
            """
        )
        self.setObjectName("FsRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Vertical, self)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(4)
        self.splitter.setStyleSheet(
            """
            QSplitter::handle {
                background: rgba(68, 71, 70, 0.16);
            }
            QSplitter::handle:hover {
                background: #1a73e8;
            }
            """
        )
        layout.addWidget(self.splitter)

        # ---- Top half: Filesystem browser ----
        top_pane = QWidget(self.splitter)
        top_layout = QVBoxLayout(top_pane)
        top_layout.setContentsMargins(8, 6, 8, 5)
        top_layout.setSpacing(4)

        # Toolbar: Up button + current path + [Tree | List | Thumb] icon toggles
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(2, 0, 2, 0)
        toolbar.setSpacing(6)

        self.up_btn = QToolButton(top_pane)
        self.up_btn.setIcon(_make_view_icon("up", QColor(68, 71, 70)))
        self.up_btn.setIconSize(QSize(16, 16))
        self.up_btn.setToolTip("Up to parent directory")
        self.up_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.up_btn.setFixedSize(28, 28)
        self.up_btn.setStyleSheet(
            """
            QToolButton {
                border: 1px solid rgba(68, 71, 70, 0.14);
                border-radius: 7px;
                background: rgba(255, 255, 255, 0.85);
            }
            QToolButton:hover { background: #e8f0fe; border-color: rgba(26, 115, 232, 0.35); }
            QToolButton:disabled { opacity: 0.4; }
            """
        )
        self.up_btn.clicked.connect(self._go_up)
        toolbar.addWidget(self.up_btn)

        self.path_label = QLabel("/", top_pane)
        self.path_label.setStyleSheet(
            """
            QLabel {
                background: rgba(255, 255, 255, 0.85);
                border: 1px solid rgba(68, 71, 70, 0.14);
                border-radius: 7px;
                padding: 4px 10px;
                color: #1f1f1f;
                font-size: 12.5px;
                font-family: "Noto Sans Mono", monospace;
            }
            """
        )
        toolbar.addWidget(self.path_label, 1)

        # Three minimal, sleek view-mode icon buttons
        view_bar = QFrame(top_pane)
        view_bar.setStyleSheet(
            """
            QFrame {
                background: rgba(255, 255, 255, 0.85);
                border: 1px solid rgba(68, 71, 70, 0.14);
                border-radius: 8px;
            }
            """
        )
        vb_layout = QHBoxLayout(view_bar)
        vb_layout.setContentsMargins(2, 2, 2, 2)
        vb_layout.setSpacing(2)

        self.view_group = QButtonGroup(self)
        self.view_group.setExclusive(True)
        btn_style = """
            QToolButton {
                border: none;
                border-radius: 6px;
                background: transparent;
                padding: 4px;
            }
            QToolButton:hover { background: rgba(68, 71, 70, 0.08); }
            QToolButton:checked { background: #e8f0fe; }
        """
        for idx, (kind, tip) in enumerate(
            (("tree", "Tree view"), ("list", "List view"), ("thumb", "Thumbnail view"))
        ):
            b = QToolButton(view_bar)
            b.setCheckable(True)
            b.setIcon(_make_view_icon(kind, QColor(48, 52, 58)))
            b.setIconSize(QSize(16, 16))
            b.setFixedSize(28, 26)
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(btn_style)
            if idx == 0:
                b.setChecked(True)
            self.view_group.addButton(b, idx)
            vb_layout.addWidget(b)
        self.view_bar = view_bar
        self._view_buttons = [
            (self.view_group.button(0), "tree"),
            (self.view_group.button(1), "list"),
            (self.view_group.button(2), "thumb"),
        ]
        self.view_group.idClicked.connect(self._set_view_mode)
        toolbar.addWidget(view_bar)

        self.theme_btn = QToolButton(top_pane)
        self.theme_btn.setIcon(_make_view_icon("moon", QColor(48, 52, 58)))
        self.theme_btn.setIconSize(QSize(16, 16))
        self.theme_btn.setFixedSize(28, 28)
        self.theme_btn.setToolTip("Switch to dark theme")
        self.theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_btn.clicked.connect(self.themeToggleRequested.emit)
        toolbar.addWidget(self.theme_btn)

        top_layout.addLayout(toolbar)

        # Shared QFileSystemModel rooted at /
        self.icon_provider = ThumbnailIconProvider()
        self.fs_model = QFileSystemModel(self)
        self.fs_model.setIconProvider(self.icon_provider)
        self.fs_model.setFilter(
            QDir.Filter.AllDirs | QDir.Filter.Files | QDir.Filter.NoDotAndDotDot
        )
        self.fs_model.setRootPath("/")

        view_qss = """
            QAbstractItemView {
                background: rgba(255, 255, 255, 0.92);
                border: 1px solid rgba(68, 71, 70, 0.14);
                border-radius: 10px;
                color: #1f1f1f;
                font-size: 13px;
                outline: 0;
            }
            QAbstractItemView::item:selected {
                background: #e8f0fe;
                color: #1f1f1f;
            }
            QHeaderView::section {
                background: rgba(241, 243, 244, 0.95);
                color: #5f6368;
                border: none;
                border-bottom: 1px solid rgba(68, 71, 70, 0.12);
                padding: 4px 8px;
                font-size: 11.5px;
                font-weight: 600;
            }
        """

        self.views_stack = QStackedWidget(top_pane)

        # 0: Tree view
        self.tree_view = QTreeView(self.views_stack)
        self.tree_view.setModel(self.fs_model)
        self.tree_view.setRootIndex(self.fs_model.index("/"))
        self.tree_view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree_view.setDragEnabled(True)
        self.tree_view.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.tree_view.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.tree_view.setSortingEnabled(True)
        self.tree_view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.tree_view.setExpandsOnDoubleClick(False)
        self.tree_view.setColumnHidden(2, True)  # hide verbose Type column
        self.tree_view.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree_view.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree_view.header().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.tree_view.setStyleSheet(view_qss)
        self.tree_view.doubleClicked.connect(self._on_item_double_clicked)
        self.views_stack.addWidget(self.tree_view)

        # 1: List view
        self.list_view = QListView(self.views_stack)
        self.list_view.setModel(self.fs_model)
        self.list_view.setRootIndex(self.fs_model.index("/"))
        self.list_view.setViewMode(QListView.ViewMode.ListMode)
        self.list_view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list_view.setDragEnabled(True)
        self.list_view.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.list_view.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.list_view.setSpacing(2)
        self.list_view.setStyleSheet(view_qss)
        self.list_view.doubleClicked.connect(self._on_item_double_clicked)
        self.views_stack.addWidget(self.list_view)

        # 2: Thumb view
        self.thumb_view = QListView(self.views_stack)
        self.thumb_view.setModel(self.fs_model)
        self.thumb_view.setRootIndex(self.fs_model.index("/"))
        self.thumb_view.setViewMode(QListView.ViewMode.IconMode)
        self.thumb_view.setResizeMode(QListView.ResizeMode.Adjust)
        self.thumb_view.setMovement(QListView.Movement.Static)
        self.thumb_view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.thumb_view.setDragEnabled(True)
        self.thumb_view.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.thumb_view.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.thumb_view.setIconSize(QSize(38, 38))
        self.thumb_view.setGridSize(QSize(78, 68))
        self.thumb_view.setWordWrap(True)
        self.thumb_view.setStyleSheet(view_qss)
        self.thumb_view.doubleClicked.connect(self._on_item_double_clicked)
        self.views_stack.addWidget(self.thumb_view)

        top_layout.addWidget(self.views_stack, 1)

        # ---- Bottom half: Drag and drop staging area ----
        bottom_pane = QWidget(self.splitter)
        bottom_layout = QVBoxLayout(bottom_pane)
        bottom_layout.setContentsMargins(8, 5, 8, 6)
        bottom_layout.setSpacing(4)

        drop_hdr = QHBoxLayout()
        drop_hdr.setContentsMargins(2, 0, 2, 0)
        self.drop_title = QLabel("Drag & Drop Area (0 items)", bottom_pane)
        self.drop_title.setStyleSheet("font-size: 12.5px; font-weight: 600; color: #3c4043;")
        drop_hdr.addWidget(self.drop_title)
        drop_hdr.addStretch(1)

        self.clear_btn = QPushButton("Clear", bottom_pane)
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_btn.setStyleSheet(
            """
            QPushButton {
                border: 1px solid rgba(68, 71, 70, 0.16);
                border-radius: 6px;
                background: rgba(255, 255, 255, 0.85);
                color: #5f6368;
                padding: 2px 10px;
                font-size: 11.5px;
            }
            QPushButton:hover { background: #fce8e6; color: #d93025; border-color: rgba(217, 48, 37, 0.3); }
            """
        )
        drop_hdr.addWidget(self.clear_btn)
        bottom_layout.addLayout(drop_hdr)

        self.drop_tree = DropStagingTree(bottom_pane)
        self.drop_tree.itemsChanged.connect(self._on_staged_count_changed)
        self.clear_btn.clicked.connect(self.drop_tree.clear_all)
        bottom_layout.addWidget(self.drop_tree, 1)

        self.hint_label = QLabel(
            "Double-click a file or drag files/folders here to stage them",
            bottom_pane,
        )
        self.hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint_label.setStyleSheet("font-size: 11.5px; color: #5f6368;")
        bottom_layout.addWidget(self.hint_label)

        self.splitter.addWidget(top_pane)
        self.splitter.addWidget(bottom_pane)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)

        self._navigate_to("/")
        self.set_dark_theme(False)

    def set_dark_theme(self, dark: bool) -> None:
        self._dark = dark
        icon_col = QColor(210, 214, 222) if dark else QColor(48, 52, 58)
        self.up_btn.setIcon(_make_view_icon("up", icon_col))
        for btn, kind in self._view_buttons:
            btn.setIcon(_make_view_icon(kind, icon_col))
        self.theme_btn.setIcon(_make_view_icon("sun" if dark else "moon", icon_col))
        self.theme_btn.setToolTip("Switch to light theme" if dark else "Switch to dark theme")

        if dark:
            root_bg = "rgba(19, 19, 20, 0.94)"
            surf_bg = "rgba(30, 31, 32, 0.94)"
            ctrl_bg = "rgba(30, 31, 32, 0.90)"
            fg = "#e3e3e3"
            muted = "#9aa0a6"
            bdr = "rgba(232, 234, 237, 0.14)"
            hover_bg = "rgba(232, 234, 237, 0.10)"
            checked_bg = "rgba(138, 180, 248, 0.22)"
            sel_bg = "rgba(138, 180, 248, 0.22)"
            hdr_bg = "rgba(38, 40, 43, 0.96)"
            hdr_bdr = "rgba(232, 234, 237, 0.10)"
            handle_bg = "rgba(232, 234, 237, 0.14)"
            handle_hover = "#8ab4f8"
        else:
            root_bg = "rgba(248, 250, 253, 0.94)"
            surf_bg = "rgba(255, 255, 255, 0.92)"
            ctrl_bg = "rgba(255, 255, 255, 0.85)"
            fg = "#1f1f1f"
            muted = "#5f6368"
            bdr = "rgba(68, 71, 70, 0.14)"
            hover_bg = "rgba(68, 71, 70, 0.08)"
            checked_bg = "#e8f0fe"
            sel_bg = "#e8f0fe"
            hdr_bg = "rgba(241, 243, 244, 0.95)"
            hdr_bdr = "rgba(68, 71, 70, 0.12)"
            handle_bg = "rgba(68, 71, 70, 0.16)"
            handle_hover = "#1a73e8"

        self.setStyleSheet(
            f"""
            QWidget#FsRoot {{
                background: {root_bg};
                color: {fg};
                font-family: "Noto Sans", "Inter", sans-serif;
            }}
            """
        )
        self.splitter.setStyleSheet(
            f"""
            QSplitter::handle {{ background: {handle_bg}; }}
            QSplitter::handle:hover {{ background: {handle_hover}; }}
            """
        )
        solo_btn_qss = f"""
            QToolButton {{
                border: 1px solid {bdr};
                border-radius: 7px;
                background: {ctrl_bg};
            }}
            QToolButton:hover {{ background: {hover_bg}; }}
            QToolButton:disabled {{ opacity: 0.4; }}
        """
        self.up_btn.setStyleSheet(solo_btn_qss)
        self.theme_btn.setStyleSheet(solo_btn_qss)
        self.path_label.setStyleSheet(
            f"""
            QLabel {{
                background: {ctrl_bg};
                border: 1px solid {bdr};
                border-radius: 7px;
                padding: 4px 10px;
                color: {fg};
                font-size: 12.5px;
                font-family: "Noto Sans Mono", monospace;
            }}
            """
        )
        self.view_bar.setStyleSheet(
            f"""
            QFrame {{
                background: {ctrl_bg};
                border: 1px solid {bdr};
                border-radius: 8px;
            }}
            """
        )
        seg_btn_qss = f"""
            QToolButton {{
                border: none;
                border-radius: 6px;
                background: transparent;
                padding: 4px;
            }}
            QToolButton:hover {{ background: {hover_bg}; }}
            QToolButton:checked {{ background: {checked_bg}; }}
        """
        for btn, _ in self._view_buttons:
            btn.setStyleSheet(seg_btn_qss)

        view_qss = f"""
            QAbstractItemView {{
                background: {surf_bg};
                border: 1px solid {bdr};
                border-radius: 10px;
                color: {fg};
                font-size: 12px;
                outline: 0;
            }}
            QAbstractItemView::item {{
                height: 22px;
            }}
            QAbstractItemView::item:selected {{
                background: {sel_bg};
                color: {fg};
            }}
            QHeaderView::section {{
                background: {hdr_bg};
                color: {muted};
                border: none;
                border-bottom: 1px solid {hdr_bdr};
                padding: 4px 8px;
                font-size: 11.5px;
                font-weight: 600;
            }}
        """
        self.tree_view.setStyleSheet(view_qss)
        self.list_view.setStyleSheet(view_qss)
        self.thumb_view.setStyleSheet(view_qss)

        self.drop_title.setStyleSheet(f"font-size: 12.5px; font-weight: 600; color: {fg};")
        self.hint_label.setStyleSheet(f"font-size: 11.5px; color: {muted};")
        self.clear_btn.setStyleSheet(
            f"""
            QPushButton {{
                border: 1px solid {bdr};
                border-radius: 6px;
                background: {ctrl_bg};
                color: {muted};
                padding: 2px 10px;
                font-size: 11.5px;
            }}
            QPushButton:hover {{ background: rgba(217, 48, 37, 0.14); color: #f28b82; border-color: rgba(217, 48, 37, 0.35); }}
            """
            if dark
            else f"""
            QPushButton {{
                border: 1px solid {bdr};
                border-radius: 6px;
                background: {ctrl_bg};
                color: {muted};
                padding: 2px 10px;
                font-size: 11.5px;
            }}
            QPushButton:hover {{ background: #fce8e6; color: #d93025; border-color: rgba(217, 48, 37, 0.3); }}
            """
        )
        self.drop_tree.set_dark_theme(dark)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.height() > 0:
            half = self.height() // 2
            self.splitter.setSizes([half, self.height() - half])
            self._split_initialized = True

    def _set_view_mode(self, mode_idx: int) -> None:
        self.icon_provider.thumbnails_enabled = mode_idx == 2
        self.views_stack.setCurrentIndex(mode_idx)
        # Keep all views synced to the current directory
        idx = self.fs_model.index(self.current_dir)
        self.tree_view.setRootIndex(idx)
        self.list_view.setRootIndex(idx)
        self.thumb_view.setRootIndex(idx)

    def _navigate_to(self, path: str) -> None:
        norm = os.path.abspath(path)
        if not os.path.isdir(norm):
            return
        self.current_dir = norm
        self.path_label.setText(norm)
        self.up_btn.setEnabled(norm != "/")
        idx = self.fs_model.index(norm)
        self.tree_view.setRootIndex(idx)
        self.list_view.setRootIndex(idx)
        self.thumb_view.setRootIndex(idx)

    def _go_up(self) -> None:
        parent = os.path.dirname(self.current_dir.rstrip("/")) or "/"
        self._navigate_to(parent)

    def _on_item_double_clicked(self, index) -> None:
        path = self.fs_model.filePath(index)
        if not path:
            return
        if os.path.isdir(path):
            self._navigate_to(path)
        elif os.path.isfile(path):
            # Files are never opened externally; double-click adds them to the drop area
            self.drop_tree.add_path(path)

    def _on_staged_count_changed(self, count: int) -> None:
        noun = "item" if count == 1 else "items"
        self.drop_title.setText(f"Drag & Drop Area ({count} {noun})")
        self.hint_label.setVisible(count == 0)



class InstructionSetsPanel(QWidget):
    """Minimal Instruction Sets view for the third tab with light/dark theme toggle."""

    themeToggleRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("InstrRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 12, 18, 20)
        layout.setSpacing(12)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(8)

        self.header_label = QLabel("Instruction Sets", self)
        header_row.addWidget(self.header_label)
        header_row.addStretch(1)

        self.theme_btn = QToolButton(self)
        self.theme_btn.setIconSize(QSize(16, 16))
        self.theme_btn.setFixedSize(28, 28)
        self.theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_btn.clicked.connect(self.themeToggleRequested.emit)
        header_row.addWidget(self.theme_btn)
        layout.addLayout(header_row)

        self.divider = QFrame(self)
        self.divider.setFixedHeight(1)
        layout.addWidget(self.divider)

        self.subtitle = QLabel(
            "Manage system prompts, persona rules, and reusable instruction profiles here.",
            self,
        )
        self.subtitle.setWordWrap(True)
        layout.addWidget(self.subtitle)
        layout.addStretch(1)

        self.set_dark_theme(False)

    def set_dark_theme(self, dark: bool) -> None:
        icon_col = QColor(210, 214, 222) if dark else QColor(48, 52, 58)
        self.theme_btn.setIcon(_make_view_icon("sun" if dark else "moon", icon_col))
        self.theme_btn.setToolTip("Switch to light theme" if dark else "Switch to dark theme")

        if dark:
            root_bg = "rgba(19, 19, 20, 0.94)"
            fg = "#e3e3e3"
            muted = "#9aa0a6"
            bdr = "rgba(232, 234, 237, 0.14)"
            div = "rgba(232, 234, 237, 0.10)"
            ctrl_bg = "rgba(30, 31, 32, 0.90)"
            hover_bg = "rgba(232, 234, 237, 0.10)"
        else:
            root_bg = "rgba(248, 250, 253, 0.94)"
            fg = "#1f1f1f"
            muted = "#5f6368"
            bdr = "rgba(68, 71, 70, 0.14)"
            div = "rgba(68, 71, 70, 0.12)"
            ctrl_bg = "rgba(255, 255, 255, 0.85)"
            hover_bg = "rgba(68, 71, 70, 0.08)"

        self.setStyleSheet(
            f"""
            QWidget#InstrRoot {{
                background: {root_bg};
                color: {fg};
                font-family: "Noto Sans", "Inter", sans-serif;
            }}
            """
        )
        self.header_label.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {fg};")
        self.divider.setStyleSheet(f"background: {div}; border: none;")
        self.subtitle.setStyleSheet(f"font-size: 13px; color: {muted};")
        self.theme_btn.setStyleSheet(
            f"""
            QToolButton {{
                border: 1px solid {bdr};
                border-radius: 7px;
                background: {ctrl_bg};
            }}
            QToolButton:hover {{ background: {hover_bg}; }}
            """
        )


class OverlayWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(TITLE)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.resize(*RESTORED_SIZE)

        self.active_tab = 0
        self.hovered_tab = None
        self.hovered_btn = None
        self.pressed_btn = None
        self._tab_anim = None
        self._fade_overlay = None
        self._fade_in_overlay = None
        self._active_fade_panel = None
        self._chat_snapshot = None

        # Clipping viewport for the middle column so incoming tabs slide out
        # cleanly from behind the left tabs column and white separator.
        self.center_stage = QWidget(self)
        self.center_stage.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.center_stage.setStyleSheet("background: transparent;")

        # Embedded Chromium WebView for the Dashboard center column
        self.chat_view = QWebEngineView(self.center_stage)
        self.chat_page = ChatWebPage(self.chat_view)
        self.chat_view.setPage(self.chat_page)
        self.chat_page.setBackgroundColor(QColor(0, 0, 0, 0))
        self.chat_view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.chat_view.setStyleSheet("background: transparent; border: none;")
        self.chat_view.settings().setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False
        )
        self.assistant_name = ""
        self.chat_view.loadFinished.connect(lambda ok: ok and self.set_assistant_name(self.assistant_name))
        self.chat_view.setHtml(CHAT_HTML)

        # Split Filesystem + Drag-and-Drop panel for the Filesystem tab
        self.fs_panel = FilesystemPanel(self.center_stage)
        self.fs_panel.hide()

        # Instruction Sets panel for the Instruction Sets tab
        self.instructions_panel = InstructionSetsPanel(self.center_stage)
        self.instructions_panel.hide()

        self.tab_panels = [self.chat_view, self.fs_panel, self.instructions_panel]
        self.dark_theme = False
        self.chat_page.themeToggleRequested.connect(self._toggle_theme)
        self.fs_panel.themeToggleRequested.connect(self._toggle_theme)
        self.instructions_panel.themeToggleRequested.connect(self._toggle_theme)

        self._update_chat_geometry()

        # Column 3: Vulkan renders the Meshy model offscreen; paintEvent draws the frame here.
        self._meshy_image = None
        self._drag_pos = None
        self._speech_stats = None
        self._last_voice = None
        self._captions = None
        self._caption_clear_at = None
        self._caption_job = None
        self._pending_voice = None
        self._caption_idx = None
        self._chat_reply = None        # {"id", "words", "sent"} while a spoken reply streams into the chat
        self._chat_reply_seq = 0
        self._replay_hover = False
        self._replay_pressed = False
        self._wire_on = False          # switch state (target)
        self._wire_mix = 0.0           # 0 textured .. 1 wireframe (cross-dissolve position)
        self._knob = 0.0               # switch knob position 0..1
        self._wire_image = None
        self._toggle_hover = False
        self._anim_last = None
        self.animator = None
        try:
            from meshy_animation import MeshyAnimator
            from vulkan_meshy_renderer import MeshyModelRenderer
            self.meshy = MeshyModelRenderer(MESHY_MODEL_PATH)
            self.animator = MeshyAnimator()
        except Exception as exc:
            print(f"[meshy] ERROR: renderer unavailable: {exc!r}", file=sys.stderr, flush=True)
            self.meshy = None
        self._meshy_timer = QTimer(self)
        self._meshy_timer.setInterval(MESHY_FRAME_MS)
        self._meshy_timer.timeout.connect(self._tick_meshy)
        self._meshy_timer.start()

    def _model_column_rect(self) -> QRect:
        """Column 3: right of the center separator, full height of the 7/8 band."""
        w = self.width()
        _, mid_y, mid_h = self._imax_band()
        x = (w + SEPARATOR_WIDTH) // 2
        return QRect(x, mid_y, max(0, w - x), mid_h)

    def _replay_button_rect(self) -> QRect:
        """Round replay button centred under the model, at the bottom of Column 3."""
        col = self._model_column_rect()
        size = int(round(REPLAY_BTN_SIZE * self._mid_scale()))
        margin = int(round(REPLAY_BTN_MARGIN * self._mid_scale()))
        return QRect(col.x() + (col.width() - size) // 2, col.bottom() - margin - size + 1, size, size)

    def _caption_rect(self) -> QRect:
        """Caption strip: beneath the model, directly above the replay button."""
        col = self._model_column_rect()
        btn = self._replay_button_rect()
        h = int(round(CAPTION_HEIGHT * self._mid_scale()))
        return QRect(col.x() + 12, btn.y() - 6 - h, max(0, col.width() - 24), h)

    def _model_render_rect(self) -> QRect:
        """Part of Column 3 the model is rendered into: everything above the caption strip."""
        col = self._model_column_rect()
        cap = self._caption_rect()
        return QRect(col.x(), col.y(), col.width(), max(0, cap.y() - col.y() - 4))

    def _draw_captions(self, p: QPainter) -> None:
        """Closed-caption style: one phrase at a time, words revealed as they are heard.

        A phrase ends at a pause (>= CAPTION_PAUSE_S) or a sentence end; the moment the next phrase
        starts, the previous text is cleared. A phrase too long for one line is shown a line at a
        time, clearing the earlier line in the same way."""
        caps, rect = self._captions, self._caption_rect()
        if caps is None or not caps.words or rect.width() <= 0:
            return
        voice = self.animator.voice if self.animator is not None else None
        idx = caps.index_at(voice.elapsed) if voice is not None else len(caps.words) - 1
        if idx < 0:
            return
        light = QFont("Noto Sans")
        light.setPixelSize(max(12, int(round(17 * self._mid_scale()))))
        light.setWeight(QFont.Weight.Light)
        current_font = QFont(light)
        current_font.setWeight(QFont.Weight.Normal)
        fm_light, fm_cur = QFontMetrics(light), QFontMetrics(current_font)
        space = fm_light.horizontalAdvance(" ")

        # The phrase holding the current word.
        first = idx
        while first > 0:
            prev_start, prev_end, prev_word = caps.words[first - 1]
            if caps.words[first][0] - prev_end >= CAPTION_PAUSE_S or prev_word[-1:] in ".?!":
                break
            first -= 1
        last = idx
        while last + 1 < len(caps.words):
            if caps.words[last + 1][0] - caps.words[last][1] >= CAPTION_PAUSE_S or caps.words[last][2][-1:] in ".?!":
                break
            last += 1
        # Wrap the phrase into lines; show only the line holding the current word.
        line_start, width = first, 0
        for i in range(first, idx + 1):
            w = fm_cur.horizontalAdvance(caps.words[i][2])
            if i > line_start and width + space + w > rect.width():
                line_start, width = i, 0
            width += (space if i > line_start else 0) + w
        line_end, width = line_start, 0
        for i in range(line_start, last + 1):
            w = fm_cur.horizontalAdvance(caps.words[i][2])
            if i > line_start and width + space + w > rect.width():
                break
            width += (space if i > line_start else 0) + w
            line_end = i
        full = sum(fm_cur.horizontalAdvance(caps.words[i][2]) for i in range(line_start, line_end + 1))
        full += space * (line_end - line_start)
        x = rect.x() + (rect.width() - full) / 2.0              # centred on the whole line: no jumping
        y = rect.y() + (rect.height() + fm_light.ascent() - fm_light.descent()) / 2.0

        p.save()
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        for i in range(line_start, idx + 1):                     # only words already heard
            word = caps.words[i][2]
            is_current = i == idx and voice is not None
            p.setFont(current_font if is_current else light)
            p.setPen(QColor(0, 0, 0, 140))
            p.drawText(QPointF(x + 1, y + 1), word)
            p.setPen(QColor(140, 232, 255, 255) if is_current else QColor(255, 255, 255, 240))
            p.drawText(QPointF(x, y), word)
            x += fm_cur.horizontalAdvance(word) + space
        p.restore()

    def _wire_toggle_available(self) -> bool:
        return self.meshy is not None and not self.meshy.failed and self.meshy.wire_supported

    def _wire_toggle_rect(self) -> QRect:
        """Web-style switch in the upper right corner of Column 3."""
        col = self._model_column_rect()
        s = self._mid_scale()
        w, h, margin = int(round(40 * s)), int(round(22 * s)), int(round(14 * s))
        return QRect(col.right() - margin - w + 1, col.y() + margin, w, h)

    def _wire_label_font(self) -> QFont:
        font = QFont("Noto Sans")
        font.setPixelSize(max(11, int(round(13 * self._mid_scale()))))
        font.setWeight(QFont.Weight.Light)
        return font

    def _wire_toggle_hit(self) -> QRect:
        """Clickable area: the switch plus its label."""
        r = self._wire_toggle_rect()
        label_w = QFontMetrics(self._wire_label_font()).horizontalAdvance("Wireframe")
        return r.adjusted(-label_w - 10, -4, 4, 4)

    def _set_wireframe(self, on: bool) -> None:
        self._wire_on = on
        self._anim_last = __import__("time").monotonic()
        self.update(self._wire_toggle_hit())

    def _draw_wire_toggle(self, p: QPainter) -> None:
        if not self._wire_toggle_available():
            return
        r = QRectF(self._wire_toggle_rect())
        k = self._knob * self._knob * (3 - 2 * self._knob)            # eased knob position
        p.save()
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        off, on = QColor(255, 255, 255, 40), QColor(56, 184, 255, 235)
        track = QColor(int(off.red() + (on.red() - off.red()) * k), int(off.green() + (on.green() - off.green()) * k),
                       int(off.blue() + (on.blue() - off.blue()) * k), int(off.alpha() + (on.alpha() - off.alpha()) * k))
        p.setPen(QPen(QColor(255, 255, 255, 150 if self._toggle_hover else 110), 1.0))
        p.setBrush(track)
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), r.height() / 2, r.height() / 2)
        d = r.height() - 6
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 255))
        p.drawEllipse(QRectF(r.x() + 3 + k * (r.width() - d - 6), r.y() + 3, d, d))
        font = self._wire_label_font()
        p.setFont(font)
        p.setPen(QColor(255, 255, 255, 235 if self._toggle_hover else 200))
        label_w = QFontMetrics(font).horizontalAdvance("Wireframe")
        p.drawText(QRectF(r.x() - label_w - 8, r.y(), label_w, r.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "Wireframe")
        p.restore()

    def _replay_voice(self) -> None:
        if self._last_voice is None:
            print("[voice] replay: nothing has been spoken yet", file=sys.stderr, flush=True)
            return
        source, sample_rate, channels, sample_width, captions = self._last_voice
        self.speak(source, sample_rate, channels, sample_width, captions=captions, chat=False)

    def _draw_replay_button(self, p: QPainter) -> None:
        r = QRectF(self._replay_button_rect())
        if r.width() <= 0:
            return
        alpha = 255 if (self._replay_hover or self._replay_pressed) else 215
        white = QColor(255, 255, 255, alpha)
        p.save()
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setBrush(QColor(255, 255, 255, 40) if self._replay_pressed else Qt.BrushStyle.NoBrush)
        p.setPen(QPen(white, 1.2))                                  # thin round outline
        p.drawEllipse(r.adjusted(0.6, 0.6, -0.6, -0.6))

        c = r.center()
        size = r.width()
        arc_r = size * 0.30
        p.setPen(QPen(white, max(1.6, size * 0.065), Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        arc = QRectF(c.x() - arc_r, c.y() - arc_r, 2 * arc_r, 2 * arc_r)
        # Circular arrow: open at the top right, running clockwise into an arrowhead (Qt angles: CCW, 1/16 deg).
        start_deg, span_deg = 40, 290
        p.drawArc(arc, start_deg * 16, span_deg * 16)
        end = math.radians(start_deg)                             # clockwise end of the arc carries the head
        ex, ey = c.x() + arc_r * math.cos(end), c.y() - arc_r * math.sin(end)
        tdir = math.radians(start_deg - 90)                       # clockwise tangent
        tx, ty = math.cos(tdir), -math.sin(tdir)                  # screen coords (y down)
        nx, ny = -ty, tx
        head = size * 0.13
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(white)
        p.drawPolygon([QPointF(ex + tx * head * 0.9, ey + ty * head * 0.9),
                       QPointF(ex + nx * head * 0.75, ey + ny * head * 0.75),
                       QPointF(ex - nx * head * 0.75, ey - ny * head * 0.75)])
        tri = size * 0.15                                          # play triangle, optically centred
        p.drawPolygon([QPointF(c.x() - tri * 0.55, c.y() - tri), QPointF(c.x() - tri * 0.55, c.y() + tri),
                       QPointF(c.x() + tri * 0.95, c.y())])
        p.restore()

    def _tick_meshy(self) -> None:
        if self.meshy is None or self.meshy.failed:
            self._meshy_timer.stop()
            return
        rect = self._model_render_rect()
        dpr = self.devicePixelRatioF()
        pose = self.animator.pose()
        now = __import__("time").monotonic()
        if self._anim_last is not None:
            dt = min(0.1, now - self._anim_last)
            goal = 1.0 if self._wire_on else 0.0
            step_mix, step_knob = dt / WIRE_FADE_S, dt / TOGGLE_SLIDE_S
            self._wire_mix += max(-step_mix, min(step_mix, goal - self._wire_mix))
            self._knob += max(-step_knob, min(step_knob, goal - self._knob))
            self._anim_last = None if (self._wire_mix == goal and self._knob == goal) else now
            self.update(self._wire_toggle_hit())
        size = (int(rect.width() * dpr), int(rect.height() * dpr))
        frame = None
        if self._wire_mix < 1.0:                                   # textured view needed
            frame = self.meshy.render(*size, pose)
            if frame is not None:
                frame.setDevicePixelRatio(dpr)
                self._meshy_image = frame
        if self._wire_mix > 0.0:                                   # wireframe view needed
            wire = self.meshy.render(*size, pose, mode="wire")
            if wire is not None:
                wire.setDevicePixelRatio(dpr)
                self._wire_image = wire
                frame = frame or wire
        if frame is not None:
            self.update(rect)
        if self._caption_job is not None and self._caption_job.done:
            job, self._caption_job = self._caption_job, None
            pending, self._pending_voice = self._pending_voice, None
            if job.error is not None:
                print(f"[voice] WARNING: transcription failed ({job.error!r}); playing without captions", file=sys.stderr, flush=True)
            else:
                print(f"[voice] transcribed in {job.seconds:.1f} s: {len(job.captions.words)} words", flush=True)
            self._start_voice(*pending, job.captions)
        if self._captions is not None:
            voice = self.animator.voice
            idx = self._captions.index_at(voice.elapsed) if voice is not None else -2
            if voice is None and self._caption_clear_at is None:
                self._caption_clear_at = __import__("time").monotonic() + CAPTION_HOLD_S
            if self._caption_clear_at is not None and __import__("time").monotonic() >= self._caption_clear_at:
                self._captions, self._caption_clear_at, idx = None, None, None
            if voice is not None and idx is not None and idx >= 0:
                self._stream_chat_words(idx)                    # words appear as they are spoken
            if idx != self._caption_idx:
                self._caption_idx = idx
                self.update(self._caption_rect())
        if getattr(self, "_idle_check", None) is not None:
            self._idle_tick(pose["morphs"]["jawOpen"])
        stats = self._speech_stats
        if stats is not None:
            if self.animator.voice is not None:
                stats["jaw"].append(pose["morphs"]["jawOpen"])
                stats["close_gt_jaw"] += pose["morphs"].get("mouthClose", 0.0) > pose["morphs"]["jawOpen"] + 1e-9
                stats["frames"] += frame is not None
            else:
                self._finish_speech()

    @property
    def meshy_ready(self) -> bool:
        return self.meshy is not None and self.meshy._ready

    def speak(self, source, sample_rate: int = 24000, channels: int = 1, sample_width: int = 2,
              text: str = None, captions=None, chat: bool = True) -> bool:
        """Play a voice, lip-sync the model and caption the words.

        source: WAV file path, WAV bytes, or raw PCM bytes (raw PCM uses sample_rate / channels /
        sample_width). text: the spoken words, if known; they are timed to the voice. Without text the
        voice is transcribed locally with faster-whisper first (a short delay), else no captions.
        captions: ready-made Captions (used by the replay button). chat: also stream the words into the
        Dashboard thread (the replay button passes False). Returns False if it could not start."""
        if self.animator is None:
            print("[voice] ERROR: no model animator", file=sys.stderr, flush=True)
            return False
        from meshy_animation import CaptionJob, Captions, VoiceClip
        try:
            clip = VoiceClip.from_source(source, sample_rate, channels, sample_width)
        except Exception as exc:
            print(f"[voice] ERROR: cannot read voice source: {exc!r}", file=sys.stderr, flush=True)
            return False
        if self.animator.voice is not None:
            self.animator.voice.stop()
            self.animator.voice = None
        voice_args = (source, sample_rate, channels, sample_width, clip)
        self._voice_to_chat = chat
        if captions is None and Captions.whisper_available():
            # Whisper supplies real word times; with text it only times the given words.
            self._pending_voice = voice_args
            self._caption_job = CaptionJob(clip, text)
            print(f"[voice] {'timing the given text' if text else 'transcribing'} ({clip.duration:.2f} s) "
                  f"with faster-whisper before playback...", flush=True)
            return True
        if captions is None and text:
            captions = Captions.from_text(text, clip)           # no Whisper: time words by loudness
        self._start_voice(*voice_args, captions)
        return True

    def _start_voice(self, source, sample_rate, channels, sample_width, clip, captions) -> None:
        from meshy_animation import VoicePlayer
        self._last_voice = (source, sample_rate, channels, sample_width, captions)
        self._captions, self._caption_clear_at, self._caption_idx = captions, None, None
        self._end_chat_reply()
        if captions is not None and captions.words and getattr(self, "_voice_to_chat", True):
            self._chat_reply_seq += 1
            self._chat_reply = {"id": self._chat_reply_seq, "words": [w for _, _, w in captions.words], "sent": 0}
            self.chat_page.runJavaScript(f"window.beginSpokenReply({self._chat_reply_seq});")
        player = VoicePlayer(clip, self)
        player.solver = None
        if captions is not None and captions.words:
            try:
                from meshy_visemes import VisemeSolver, build_timeline
                player.solver = VisemeSolver(build_timeline(captions.words), captions.words, clip,
                                             debug=getattr(self, "lipsync_debug", False))
            except Exception as exc:
                print(f"[visemes] WARNING: no phoneme timeline ({exc!r}); using the loudness fallback",
                      file=sys.stderr, flush=True)
        player.start()
        self.animator.voice = player
        self._speech_stats = {"clip": clip, "player": player, "jaw": [], "frames": 0, "close_gt_jaw": 0,
                              "t0": __import__("time").monotonic()}
        if captions is not None:
            print(f"[voice] captions ({captions.source}): {captions.text}", flush=True)
            print("[voice] word times: " + " ".join(f"{w}@{a:.2f}" for a, _, w in captions.words), flush=True)
        print(f"[voice] speaking: {clip.origin}, {clip.sample_rate} Hz x{clip.channels}, {clip.duration:.2f} s, "
              f"audio={'on (' + getattr(player, 'device_name', '') + ', sink ' + getattr(player, 'audio_state', '?') + ')' if player.audio_ok else 'off'}", flush=True)

    def _stream_chat_words(self, upto: int) -> None:
        """Send words [sent .. upto] of the current spoken reply to the Dashboard thread."""
        reply = self._chat_reply
        if reply is None:
            return
        upto = min(upto, len(reply["words"]) - 1)
        while reply["sent"] <= upto:
            word = reply["words"][reply["sent"]]
            self.chat_page.runJavaScript(f"window.appendSpokenWord({reply['id']}, {json.dumps(word)});")
            reply["sent"] += 1

    def _end_chat_reply(self) -> None:
        if self._chat_reply is not None:
            self._stream_chat_words(len(self._chat_reply["words"]) - 1)    # nothing left unsaid
            self.chat_page.runJavaScript(f"window.endSpokenReply({self._chat_reply['id']});")
            self._chat_reply = None

    def _finish_speech(self) -> None:
        self._end_chat_reply()
        st, self._speech_stats = self._speech_stats, None
        jaw = st["jaw"] or [0.0]
        wall = __import__("time").monotonic() - st["t0"]
        active = sum(j > 0.1 for j in jaw) / len(jaw)
        print(f"[voice] audio clock: device buffer {1000 * st['player'].latency_s:.0f} ms subtracted, "
              f"LIPSYNC_OFFSET_MS {__import__('meshy_animation').LIPSYNC_OFFSET_MS}", flush=True)
        print(f"[voice] done: {st['clip'].origin}, played {wall:.2f} s of {st['clip'].duration:.2f} s, "
              f"frames {st['frames']} ({st['frames'] / max(wall, 1e-6):.1f} fps), jawOpen max {max(jaw):.2f}, "
              f"mean {sum(jaw) / len(jaw):.2f}, open (>0.1) {100 * active:.0f}% of frames, "
              f"mouthClose>jawOpen frames {st['close_gt_jaw']}", flush=True)
        solver = getattr(st["player"], "solver", None)
        if solver is not None:
            report = solver.mbp_report()
            short = [r for r in report if r[3] < 2]
            print(f"[visemes] MBP closed frames per phoneme ({len(report)} total, {len(short)} under 2 frames): "
                  + " ".join(f"{w}/{ph}@{t:.2f}={n}" for w, ph, t, n in report), flush=True)
            print(f"[visemes] solver clamp events (mouthClose>jawOpen before clamp): {solver.violations}", flush=True)
        else:
            print("[visemes] no phoneme timeline: loudness fallback was used", flush=True)
        # 2 s idle check (7.9): jawOpen must stay 0 after the voice ends.
        self._idle_check = {"until": __import__("time").monotonic() + IDLE_CHECK_S, "jaw": []}

    def _idle_tick(self, jaw: float) -> None:
        chk = self._idle_check
        chk["jaw"].append(jaw)
        if __import__("time").monotonic() < chk["until"]:
            return
        self._idle_check = None
        print(f"[voice] idle {IDLE_CHECK_S:.0f} s after speech: jawOpen max {max(chk['jaw']):.3f} "
              f"over {len(chk['jaw'])} frames", flush=True)
        if getattr(self, "exit_after_speech", False):
            self.close()

    def closeEvent(self, event) -> None:
        self._meshy_timer.stop()
        if self.meshy is not None:
            self.meshy.close()
        super().closeEvent(event)

    def set_assistant_name(self, name: str) -> None:
        """Name shown in the Dashboard header and input placeholder (from --name)."""
        self.assistant_name = name or ""
        self.chat_page.runJavaScript(f"window.setAssistantName && window.setAssistantName({json.dumps(self.assistant_name)});")

    def _toggle_theme(self) -> None:
        self.dark_theme = not self.dark_theme
        self._chat_snapshot = None  # force fresh snapshot on next tab fade
        self.chat_page.runJavaScript(
            f"window.setTheme && window.setTheme({'true' if self.dark_theme else 'false'});"
        )
        self.fs_panel.set_dark_theme(self.dark_theme)
        self.instructions_panel.set_dark_theme(self.dark_theme)

    # ------------------------------------------------------------ geometry

    def _imax_band(self) -> tuple[int, int, int]:
        """Return (bar_h, mid_y, mid_h) for 1/16 top and 1/16 bottom IMAX framing."""
        h = self.height()
        bar_h = int(round(h * IMAX_BAR_RATIO))
        mid_h = max(0, h - 2 * bar_h)
        return bar_h, bar_h, mid_h

    def _mid_scale(self) -> float:
        """Proportional UI scale factor for elements inside the center 7/8 band."""
        _, _, mid_h = self._imax_band()
        return max(0.80, min(1.0, mid_h / 860.0))

    def _center_column_rect(self) -> QRect:
        w = self.width()
        _, mid_y, mid_h = self._imax_band()
        left_x = TAB_SEPARATOR_X + SEPARATOR_WIDTH // 2
        center_sep_x = (w - SEPARATOR_WIDTH) // 2
        col_w = max(0, center_sep_x - left_x)
        return QRect(left_x, mid_y, col_w, mid_h)

    def _cleanup_tab_transition(self) -> None:
        if self._tab_anim is not None:
            self._tab_anim.stop()
            self._tab_anim.deleteLater()
            self._tab_anim = None
        if self._fade_overlay is not None:
            self._fade_overlay.hide()
            self._fade_overlay.deleteLater()
            self._fade_overlay = None
        if self._fade_in_overlay is not None:
            self._fade_in_overlay.hide()
            self._fade_in_overlay.deleteLater()
            self._fade_in_overlay = None
        if self._active_fade_panel is not None:
            self._active_fade_panel.setGraphicsEffect(None)
            self._active_fade_panel = None

    def _update_chat_geometry(self) -> None:
        self._cleanup_tab_transition()
        self._chat_snapshot = None
        rect = self._center_column_rect()
        self.center_stage.setGeometry(rect)
        # Scale WebView content proportionally inside the cinematic middle band
        self.chat_view.setZoomFactor(round(0.96 * self._mid_scale(), 2))
        local_rect = QRect(0, 0, rect.width(), rect.height())
        for i, panel in enumerate(self.tab_panels):
            panel.setGeometry(local_rect)
            panel.setVisible(i == self.active_tab)

    def _switch_tab(self, new_tab: int) -> None:
        if new_tab == self.active_tab or not (0 <= new_tab < len(self.tab_panels)):
            return

        self._cleanup_tab_transition()
        rect = self._center_column_rect()
        self.center_stage.setGeometry(rect)
        col_w, col_h = rect.width(), rect.height()
        local_rect = QRect(0, 0, col_w, col_h)

        old_panel = self.tab_panels[self.active_tab]
        new_panel = self.tab_panels[new_tab]
        self.active_tab = new_tab

        if col_w <= 0 or col_h <= 0:
            self._update_chat_geometry()
            self.update()
            return

        # 1. Fade out outgoing view via snapshot overlay
        out_snap = old_panel.grab()
        if old_panel is self.chat_view and not out_snap.isNull():
            self._chat_snapshot = out_snap
        old_panel.hide()

        fade_out_label = QLabel(self.center_stage)
        fade_out_label.setPixmap(out_snap)
        fade_out_label.setGeometry(local_rect)
        fade_out_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        out_effect = QGraphicsOpacityEffect(fade_out_label)
        out_effect.setOpacity(1.0)
        fade_out_label.setGraphicsEffect(out_effect)
        fade_out_label.show()
        self._fade_overlay = fade_out_label

        fade_out_anim = QPropertyAnimation(out_effect, b"opacity", self)
        fade_out_anim.setDuration(150)
        fade_out_anim.setStartValue(1.0)
        fade_out_anim.setEndValue(0.0)
        fade_out_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        # 2. Fade in incoming view (snapshot overlay for WebEngine, opacity effect for QWidgets)
        new_panel.setGeometry(local_rect)
        fade_in_label = None
        if new_panel is self.chat_view and self._chat_snapshot is not None:
            fade_in_label = QLabel(self.center_stage)
            fade_in_label.setPixmap(self._chat_snapshot)
            fade_in_label.setGeometry(local_rect)
            fade_in_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            in_effect = QGraphicsOpacityEffect(fade_in_label)
            in_effect.setOpacity(0.0)
            fade_in_label.setGraphicsEffect(in_effect)
            fade_in_label.hide()
            self._fade_in_overlay = fade_in_label
        else:
            in_effect = QGraphicsOpacityEffect(new_panel)
            in_effect.setOpacity(0.0)
            new_panel.setGraphicsEffect(in_effect)
            self._active_fade_panel = new_panel

        fade_in_anim = QPropertyAnimation(in_effect, b"opacity", self)
        fade_in_anim.setDuration(180)
        fade_in_anim.setStartValue(0.0)
        fade_in_anim.setEndValue(1.0)
        fade_in_anim.setEasingCurve(QEasingCurve.Type.InOutCubic)

        def _on_fade_out_done() -> None:
            if self._fade_overlay is fade_out_label:
                fade_out_label.hide()
                fade_out_label.deleteLater()
                self._fade_overlay = None
            if fade_in_label is not None:
                fade_in_label.show()
                fade_in_label.raise_()
            else:
                new_panel.show()
                new_panel.raise_()

        fade_out_anim.finished.connect(_on_fade_out_done)

        seq = QSequentialAnimationGroup(self)
        seq.addAnimation(fade_out_anim)
        seq.addAnimation(fade_in_anim)

        def _on_finished() -> None:
            if fade_in_label is not None and self._fade_in_overlay is fade_in_label:
                fade_in_label.hide()
                fade_in_label.deleteLater()
                self._fade_in_overlay = None
            if self._active_fade_panel is new_panel:
                new_panel.setGraphicsEffect(None)
                self._active_fade_panel = None
            new_panel.setGeometry(0, 0, self.center_stage.width(), self.center_stage.height())
            new_panel.show()
            new_panel.raise_()
            if self._tab_anim is seq:
                self._tab_anim = None
            seq.deleteLater()

        seq.finished.connect(_on_finished)
        self._tab_anim = seq
        seq.start()
        self.update()

    def _bar_rect(self) -> QRect:
        n = len(BUTTON_ORDER)
        bar_w = BAR_PAD * 2 + n * BTN_W + (n - 1) * BTN_GAP
        bar_h = BAR_PAD * 2 + BTN_H
        return QRect(self.width() - bar_w - BAR_MARGIN_X, BAR_MARGIN_Y, bar_w, bar_h)

    def _button_rects(self) -> dict[str, QRect]:
        bar = self._bar_rect()
        rects = {}
        for i, name in enumerate(BUTTON_ORDER):
            x = bar.x() + BAR_PAD + i * (BTN_W + BTN_GAP)
            y = bar.y() + BAR_PAD
            rects[name] = QRect(x, y, BTN_W, BTN_H)
        return rects

    def _tab_rects(self) -> list[QRect]:
        _, mid_y, _ = self._imax_band()
        s = self._mid_scale()
        x0 = TAB_MARGIN_X
        tab_w = TAB_SEPARATOR_X - 2 * TAB_MARGIN_X
        tab_h = max(26, int(round(31 * s)))
        tab_gap = max(2, int(round(3 * s)))
        start_y = mid_y + max(14, int(round(22 * s)))
        return [
            QRect(x0, start_y + i * (tab_h + tab_gap), tab_w, tab_h)
            for i in range(len(TABS))
        ]

    # --------------------------------------------------------------- events

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_chat_geometry()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self._update_chat_geometry()
            self.update()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position().toPoint()
        if self._drag_pos is not None and self.animator is not None:
            delta = pos - self._drag_pos
            self._drag_pos = pos
            self.animator.drag(delta.x(), delta.y())
            return
        over_toggle = self._wire_toggle_available() and self._wire_toggle_hit().contains(pos)
        if over_toggle != self._toggle_hover:
            self._toggle_hover = over_toggle
            self.setCursor(Qt.CursorShape.PointingHandCursor if over_toggle else Qt.CursorShape.ArrowCursor)
            self.update(self._wire_toggle_hit())
        if over_toggle:
            return
        over_replay = self._replay_button_rect().contains(pos)
        if over_replay != self._replay_hover:
            self._replay_hover = over_replay
            self.setCursor(Qt.CursorShape.PointingHandCursor if over_replay else Qt.CursorShape.ArrowCursor)
            self.update(self._replay_button_rect())
            if over_replay:
                return
        new_btn = next(
            (name for name, r in self._button_rects().items() if r.contains(pos)),
            None,
        )
        new_tab = next(
            (i for i, r in enumerate(self._tab_rects()) if r.contains(pos)),
            None,
        )
        if new_btn != self.hovered_btn or new_tab != self.hovered_tab:
            self.hovered_btn = new_btn
            self.hovered_tab = new_tab
            self.setCursor(
                Qt.CursorShape.PointingHandCursor
                if (new_btn is not None or new_tab is not None)
                else Qt.CursorShape.ArrowCursor
            )
            self.update()

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        if self.hovered_btn is not None or self.hovered_tab is not None:
            self.hovered_btn = None
            self.hovered_tab = None
            self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position().toPoint()
        btn = next(
            (name for name, r in self._button_rects().items() if r.contains(pos)),
            None,
        )
        if btn is not None:
            self.pressed_btn = btn
            self.update()
            return

        tab = next(
            (i for i, r in enumerate(self._tab_rects()) if r.contains(pos)),
            None,
        )
        if tab is not None and tab != self.active_tab:
            self._switch_tab(tab)
        elif tab is None and self._wire_toggle_available() and self._wire_toggle_hit().contains(pos):
            self._set_wireframe(not self._wire_on)
        elif tab is None and self._replay_button_rect().contains(pos):
            self._replay_pressed = True
            self.update(self._replay_button_rect())
        elif tab is None and self._model_column_rect().contains(pos):
            self._drag_pos = pos                    # drag in Column 3 rotates the model
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._drag_pos is not None:
            self._drag_pos = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            return
        if self._replay_pressed:
            self._replay_pressed = False
            self.update(self._replay_button_rect())
            if self._replay_button_rect().contains(event.position().toPoint()):
                self._replay_voice()
            return
        pos = event.position().toPoint()
        btn = next(
            (name for name, r in self._button_rects().items() if r.contains(pos)),
            None,
        )
        clicked = self.pressed_btn if self.pressed_btn == btn else None
        self.pressed_btn = None
        self.update()
        if clicked == "close":
            self.close()
        elif clicked == "minimize":
            self.showMinimized()
        elif clicked == "maximize":
            if self.isMaximized():
                self.showNormal()
                self.resize(*RESTORED_SIZE)
            else:
                self.showMaximized()

    # ------------------------------------------------------------- painting

    def _draw_tab_icon(self, p: QPainter, idx: int, cx: float, cy: float, color: QColor) -> None:
        pen = QPen(color, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)

        if idx == 0:
            # Dashboard: 2x2 squares
            sz = 4.6
            gap = 2.2
            for dx in (-1, 1):
                for dy in (-1, 1):
                    x0 = cx + (gap / 2 if dx > 0 else -sz - gap / 2)
                    y0 = cy + (gap / 2 if dy > 0 else -sz - gap / 2)
                    p.drawRoundedRect(QRectF(x0, y0, sz, sz), 1.0, 1.0)
        elif idx == 1:
            # Filesystem: folder outline
            w, h = 13.0, 10.0
            x0, y0 = cx - w / 2, cy - h / 2
            path = QPainterPath()
            path.moveTo(x0, y0 + 2.0)
            path.lineTo(x0, y0)
            path.lineTo(x0 + 5.2, y0)
            path.lineTo(x0 + 6.8, y0 + 2.0)
            path.lineTo(x0 + w, y0 + 2.0)
            path.lineTo(x0 + w, y0 + h)
            path.lineTo(x0, y0 + h)
            path.closeSubpath()
            p.drawPath(path)
        else:
            # Instruction Sets: rounded document with instruction lines
            w, h = 10.6, 12.6
            x0, y0 = cx - w / 2, cy - h / 2
            p.drawRoundedRect(QRectF(x0, y0, w, h), 1.8, 1.8)
            p.drawLine(QPointF(x0 + 2.5, y0 + 3.6), QPointF(x0 + w - 2.5, y0 + 3.6))
            p.drawLine(QPointF(x0 + 2.5, y0 + 6.4), QPointF(x0 + w - 2.5, y0 + 6.4))
            p.drawLine(QPointF(x0 + 2.5, y0 + 9.2), QPointF(x0 + w - 4.2, y0 + 9.2))

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        bar_h, mid_y, mid_h = self._imax_band()
        s = self._mid_scale()

        # 1. Cinematic middle 50% band background (0.55 alpha)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(0, mid_y, w, mid_h, QColor(*CLEAR_RGBA))

        # 2. Left tabs column inside the middle band (+50% opacity -> 0.825 alpha)
        p.fillRect(0, mid_y, TAB_SEPARATOR_X, mid_h, QColor(*TAB_COLUMN_RGBA))

        # 2b. Column 3: Vulkan-rendered Meshy model over the transparent band (alpha 0 around it)
        model_rect = self._model_render_rect()
        if self._meshy_image is not None and model_rect.width() > 0 and model_rect.height() > 0:
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            p.save()
            p.setClipRect(model_rect)
            e = self._wire_mix * self._wire_mix * (3 - 2 * self._wire_mix)   # eased cross-dissolve
            if e < 1.0:
                p.setOpacity(1.0 - e)
                p.drawImage(model_rect.topLeft(), self._meshy_image)
            if e > 0.0 and self._wire_image is not None:
                p.setOpacity(e)
                p.drawImage(model_rect.topLeft(), self._wire_image)
            p.setOpacity(1.0)
            p.restore()
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        if self.meshy is not None and not self.meshy.failed:
            self._draw_captions(p)
            self._draw_replay_button(p)
            self._draw_wire_toggle(p)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)

        # 3. Scaled static vertical tabs (selected 100%, unselected 75% exact alpha)
        font = QFont("Noto Sans", 10)
        font.setPixelSize(max(10, int(round(12 * s))))
        p.setFont(font)

        for i, (label, rect) in enumerate(zip(TABS, self._tab_rects())):
            is_active = i == self.active_tab
            if is_active:
                bg, fg = TAB_ACTIVE_BG, TAB_ACTIVE_FG
            elif i == self.hovered_tab:
                bg, fg = TAB_HOVER_BG, TAB_INACTIVE_FG
            else:
                bg, fg = TAB_INACTIVE_BG, TAB_INACTIVE_FG

            # Replace alpha inside rounded pill so selected=100% and unselected=75%
            path = QPainterPath()
            path.addRoundedRect(QRectF(rect), TAB_RADIUS * s, TAB_RADIUS * s)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            p.fillPath(path, bg)

            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            cy = rect.y() + rect.height() / 2.0
            p.save()
            p.translate(rect.x() + 16.0 * s, cy)
            p.scale(0.9 * s, 0.9 * s)
            self._draw_tab_icon(p, i, 0.0, 0.0, fg)
            p.restore()
            p.setPen(fg)
            text_x = rect.x() + int(round(32 * s))
            text_rect = QRect(text_x, rect.y(), rect.width() - (text_x - rect.x()) - 6, rect.height())
            p.drawText(
                text_rect,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                label,
            )

        # 4. Vertical white separators bounded cleanly within the middle IMAX band
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(
            TAB_SEPARATOR_X - SEPARATOR_WIDTH // 2, mid_y, SEPARATOR_WIDTH, mid_h, SEPARATOR_COLOR
        )
        p.fillRect((w - SEPARATOR_WIDTH) // 2, mid_y, SEPARATOR_WIDTH, mid_h, SEPARATOR_COLOR)

        # 4b. Cinematic IMAX 1/16 top and 1/16 bottom matte-black letterbox bars
        p.fillRect(0, 0, w, bar_h, IMAX_BAR_COLOR)
        p.fillRect(0, h - bar_h, w, bar_h, IMAX_BAR_COLOR)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.fillRect(0, mid_y, w, 1, IMAX_EDGE_COLOR)
        p.fillRect(0, mid_y + mid_h - 1, w, 1, IMAX_EDGE_COLOR)

        # 5. Top-right Minimize / Maximize-Restore / Close control bar
        bar = self._bar_rect()
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(bar, QColor(18, 22, 34, 215))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setPen(QPen(QColor(120, 140, 180, 110), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(bar.adjusted(0, 0, -1, -1))

        icon_pen = QPen(QColor(235, 240, 250, 255), 1.6)
        for name, rect in self._button_rects().items():
            if self.pressed_btn == name:
                bg = QColor(175, 40, 50, 250) if name == "close" else QColor(92, 110, 148, 245)
            elif self.hovered_btn == name:
                bg = QColor(210, 58, 68, 245) if name == "close" else QColor(68, 82, 114, 235)
            else:
                bg = QColor(36, 44, 64, 210)
            p.fillRect(rect, bg)

            cx = rect.x() + rect.width() / 2.0
            cy = rect.y() + rect.height() / 2.0
            p.setPen(icon_pen)
            p.setBrush(Qt.BrushStyle.NoBrush)

            if name == "minimize":
                p.drawLine(QPointF(cx - 7, cy + 3), QPointF(cx + 7, cy + 3))
            elif name == "maximize":
                if self.isMaximized():
                    p.drawRect(QRectF(cx - 3, cy - 6, 9, 9))
                    p.fillRect(QRectF(cx - 6, cy - 3, 9, 9), bg)
                    p.drawRect(QRectF(cx - 6, cy - 3, 9, 9))
                else:
                    p.drawRect(QRectF(cx - 5.5, cy - 5.5, 11, 11))
            elif name == "close":
                p.drawLine(QPointF(cx - 5.5, cy - 5.5), QPointF(cx + 5.5, cy + 5.5))
                p.drawLine(QPointF(cx - 5.5, cy + 5.5), QPointF(cx + 5.5, cy - 5.5))

        p.end()


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName(TITLE)
    app.setDesktopFileName(APP_ID)

    win = OverlayWindow()
    win.showMaximized()

    # Optional voice on start-up: --speak <wav path> passes the path; --speak-bytes <wav path> reads the
    # file into bytes and passes the bytes. --exit-after-speech closes the window when the voice ends.
    args = sys.argv[1:]
    voice = None
    if "--speak" in args:
        voice = args[args.index("--speak") + 1]
    elif "--speak-bytes" in args:
        with open(args[args.index("--speak-bytes") + 1], "rb") as fh:
            voice = fh.read()
    win.exit_after_speech = "--exit-after-speech" in args
    win.lipsync_debug = "--lipsync-debug" in args
    win.set_assistant_name(args[args.index("--name") + 1] if "--name" in args and args.index("--name") + 1 < len(args) else "")
    if "--wireframe" in args:                       # start with the switch on (cross-dissolves in)
        QTimer.singleShot(1500, lambda: win._set_wireframe(True))
    text = args[args.index("--text") + 1] if "--text" in args else None
    if voice is not None:
        def start_voice():
            if win.meshy_ready:
                win.speak(voice, text=text)
            elif win.meshy is not None and not win.meshy.failed:
                QTimer.singleShot(200, start_voice)
        QTimer.singleShot(500, start_voice)
    print(
        f"Frameless overlay + Dashboard WebView ready | platform={app.platformName()}",
        flush=True,
    )
    sys.exit(app.exec())


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as exc:
        print(f"Error: {exc!r}", file=sys.stderr)
        sys.exit(1)
