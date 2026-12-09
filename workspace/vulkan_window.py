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
import mimetypes
import os
import queue
import re
import socket
import sys
import threading
from pathlib import Path
import time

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
    QObject,
    QSequentialAnimationGroup,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QBrush, QColor, QConicalGradient, QFont, QFontMetrics, QIcon, QKeyEvent, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QFileDialog,
    QFileIconProvider,
    QFileSystemModel,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QSlider,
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
SETTINGS_PATH = Path.home() / ".void_dashboard" / "settings.json"
# Rigged Meshy model rendered with Vulkan into the rightmost column (Column 3).
MESHY_MODEL_PATH = "/python/workspace/meshy_handoff/rigged/cyborg_avatar_rigged.glb"
# --facekit (or DASHBOARD_FACEKIT=1): draw the head with facekit.Face (/python/custom_libs/facekit) instead of
# MeshyModelRenderer, and speak through Face.speak (descriptor + audio). --cpu renders without the GPU.
USE_FACEKIT = os.environ.get("DASHBOARD_FACEKIT") == "1"
MESHY_FRAME_MS = 33       # 16 ms (60 fps) measured 37-47 fps on the Quadro M600M: readback cannot sustain it
IDLE_CHECK_S = 2.0        # after a voice ends, jawOpen is watched this long (must stay 0)
REPLAY_BTN_SIZE = 40      # replay button under the model (scaled with the 7/8 band)
REPLAY_BTN_MARGIN = 14
WIRE_FADE_S = 0.40        # textured <-> wireframe cross-dissolve
TOGGLE_SLIDE_S = 0.15     # knob slide of the wireframe switch
ZOOM_MIN = 1.0            # 1.0 = whole model fits the column
ZOOM_MAX = 4.0
ZOOM_STEP = 1.25          # one zoom button click or one mouse-wheel notch
ZOOM_EASE_S = 0.12        # time constant of the smooth zoom
CAPTION_HEIGHT = 34       # caption strip between the model and the replay button
CAPTION_HOLD_S = 1.5      # keep the last line on screen after the voice ends
CAPTION_PAUSE_S = 0.3     # a gap this long between words starts a new caption phrase
APP_ID = "vulkan-window-pane"
RESTORED_SIZE = (960, 600)

# Overlay & column colors (matching original Vulkan CLEAR_COLOR)
CLEAR_RGBA = (20, 26, 41, 140)         # legacy default fallback
TAB_COLUMN_RGBA = (20, 26, 41, 210)    # legacy default fallback
LIGHT_PANEL_RGBA = (248, 250, 253, 215)  # Unified Light theme base (#F8FAFD, ~84%)
DARK_PANEL_RGBA = (19, 19, 20, 215)      # Unified Dark theme base (#131314, ~84%)

# Cinematic IMAX top & bottom framing (1/16 top, 1/16 bottom -> center 7/8 viewport)
IMAX_BAR_RATIO = 1 / 16
IMAX_BAR_COLOR = QColor(4, 5, 8, 255)
IMAX_EDGE_COLOR = QColor(255, 255, 255, 55)

# Column boundary (logical pixels; columns meet flush with no white divider lines)
SEPARATOR_WIDTH = 0
TAB_SEPARATOR_X = 298

# Static vertical tabs (left of TAB_SEPARATOR_X)
TABS = ("Dashboard", "Filesystem", "Instruction Sets", "Settings")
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

# Apple macOS Dark Mode titlebar (always dark, empty title, controls on the right)
TITLEBAR_HEIGHT = 32
TITLEBAR_BTN_DIAM = 12
TITLEBAR_BTN_HIT = 20
TITLEBAR_BTN_GAP = 8
TITLEBAR_RIGHT_PAD = 14
BUTTON_ORDER = ("minimize", "maximize", "close")


CHAT_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Dashboard Chat</title>
<style>
  :root {
    --bg-canvas: rgba(248, 250, 253, 0.96);
    --bg-composer: rgba(255, 255, 255, 0.98);
    --bg-user-bubble: rgba(233, 238, 246, 0.98);
    --bg-hover: rgba(68, 71, 70, 0.10);
    --bg-chip: rgba(238, 243, 252, 0.98);
    --text-primary: #1f1f1f;
    --bg-topbar: rgba(248, 250, 253, 0.96);
    --bg-pill: rgba(68, 71, 70, 0.11);
    --bg-code: rgba(68, 71, 70, 0.10);
    --bg-att: rgba(255, 255, 255, 0.96);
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
    --bg-canvas: rgba(19, 19, 20, 0.96);
    --bg-topbar: rgba(19, 19, 20, 0.96);
    --bg-composer: rgba(30, 31, 32, 0.98);
    --bg-user-bubble: rgba(40, 42, 44, 0.98);
    --bg-hover: rgba(232, 234, 237, 0.12);
    --bg-chip: rgba(43, 45, 48, 0.98);
    --bg-pill: rgba(232, 234, 237, 0.14);
    --bg-code: rgba(232, 234, 237, 0.14);
    --bg-att: rgba(30, 31, 32, 0.96);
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
  .reply { white-space: pre-wrap; }
  .reply-error {
    color: #d93025;
    font-size: 0.92em;
  }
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
  let micStream = null;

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

  function stopMicStream() {
    if (micStream) {
      try {
        for (const track of micStream.getTracks()) track.stop();
      } catch (_) {}
      micStream = null;
    }
  }

  // Note: Do NOT invoke window.webkitSpeechRecognition in QtWebEngine —
  // QtWebEngine omits the media.mojom.SpeechRecognizer Mojo binder and kills
  // the renderer process (reason 123) if SpeechRecognition.start() is called.
  // Speech in: the dashboard (Python) owns the microphone and transcribes it; the button only toggles it.
  // Off by default; on until it is clicked again.
  micBtn.addEventListener("click", () => {
    stopMicStream();
    setRecording(!recording);
    micStatus.textContent = recording ? "Starting mic..." : "Listening...";
    console.log(recording ? "__VOID_MIC_START__" : "__VOID_MIC_STOP__");
  });
  window.setMicState = function(on, status) {
    setRecording(!!on);
    micStatus.textContent = status || "Listening...";
    if (!on && status) {
      micStatus.classList.add("active");
      setTimeout(() => { if (!recording) { micStatus.classList.remove("active"); micStatus.textContent = "Listening..."; } }, 2500);
    }
  };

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
    appendUserMessage(text, files);
    if (!text) {                       // attachments alone are not sent yet
      appendModelReply(text, files);
      return;
    }
    const id = beginReply();
    console.log("__VOID_PROMPT__" + JSON.stringify({id: id, text: text, files: files.map(f => f.name)}));
  }

  // Typed turns: Python sends the prompt to the broker and streams the reply back sentence by sentence.
  let replySeq = 0;
  const replies = {};
  function beginReply() {
    const id = ++replySeq;
    const row = document.createElement("div");
    row.className = "msg-row model";
    row.innerHTML = `<div class="sparkle-badge">${sparkleSvg()}</div>
      <div class="model-body"><div class="typing"><span></span><span></span><span></span></div></div>`;
    messagesEl.appendChild(row);
    replies[id] = row;
    scrollBottom();
    return id;
  }
  function replyText(row) {
    let p = row.querySelector(".reply");
    if (!p) {
      const body = row.querySelector(".model-body");
      body.innerHTML = `<p class="reply"></p>`;
      p = body.querySelector(".reply");
    }
    return p;
  }
  window.appendReplyText = function(id, text) {
    const row = replies[id];
    if (!row) return;
    const stick = nearBottom();
    const p = replyText(row);
    p.textContent += (p.textContent ? " " : "") + text;
    if (stick) scrollBottom();
  };
  // A spoken turn: what was heard, as the user's bubble, then the reply like a typed turn.
  window.hostSpeechTurn = function(id, text) {
    appendUserMessage(text, []);
    const row = document.createElement("div");
    row.className = "msg-row model";
    row.innerHTML = `<div class="sparkle-badge">${sparkleSvg()}</div>
      <div class="model-body"><div class="typing"><span></span><span></span><span></span></div></div>`;
    messagesEl.appendChild(row);
    replies[id] = row;
    scrollBottom();
  };
  // A phrase that only asked the voice to stop ("stop", "wait"): the user's bubble, nothing to answer.
  window.hostHeardOnly = function(text) {
    appendUserMessage(text, []);
    scrollBottom();
  };
  window.appendReplyLine = function(id, text) {
    const row = replies[id];
    if (!row) return;
    const stick = nearBottom();
    const p = replyText(row);
    p.textContent += (p.textContent ? "\n" : "") + text;
    if (stick) scrollBottom();
  };
  // Files and folders staged in the Filesystem tab: a bubble naming them, then the reply, like a typed turn.
  window.hostBeginShare = function(id, names) {
    appendUserMessage("", names.map(n => ({name: n})));
    const row = document.createElement("div");
    row.className = "msg-row model";
    row.innerHTML = `<div class="sparkle-badge">${sparkleSvg()}</div>
      <div class="model-body"><div class="typing"><span></span><span></span><span></span></div></div>`;
    messagesEl.appendChild(row);
    replies[id] = row;
    scrollBottom();
  };
  window.endReply = function(id, error) {
    const row = replies[id];
    if (!row) return;
    const p = replyText(row);
    if (error) {
      const e = document.createElement("p");
      e.className = "reply-error";
      e.textContent = error;
      p.after(e);
    } else if (!p.textContent) {
      p.textContent = "(no reply)";
    }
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
      navigator.clipboard?.writeText(p.innerText.trim());
    });
    delete replies[id];
    if (nearBottom()) scrollBottom();
  };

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
    if (themeBtn) {
      themeBtn.innerHTML = isDark ? SUN_SVG : MOON_SVG;
      themeBtn.title = isDark ? "Switch to light theme" : "Switch to dark theme";
    }
  };
  window.setTheme(false);

  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      console.log("__VOID_THEME_TOGGLE__");
    });
  }
</script>
</body>
</html>
"""


class ChatWebPage(QWebEnginePage):
    """WebEngine page that supports native file selection, mic permissions, and theme sync."""

    themeToggleRequested = Signal()
    promptSubmitted = Signal(int, str)              # reply id, typed text
    micToggled = Signal(bool)                       # the chat's mic button: speech in on / off

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.featurePermissionRequested.connect(self._on_permission)

    def javaScriptConsoleMessage(self, level, message, lineNumber, sourceID) -> None:
        if message == "__VOID_THEME_TOGGLE__":
            self.themeToggleRequested.emit()
            return
        if message in ("__VOID_MIC_START__", "__VOID_MIC_STOP__"):
            self.micToggled.emit(message == "__VOID_MIC_START__")
            return
        if message.startswith("__VOID_PROMPT__"):
            try:
                d = json.loads(message[len("__VOID_PROMPT__"):])
                self.promptSubmitted.emit(int(d["id"]), str(d["text"]))
            except (ValueError, KeyError, TypeError) as exc:
                print(f"[chat] bad prompt message: {exc!r}", file=sys.stderr, flush=True)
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



# Typed chat goes to the broker's conversation service (the same one v6 uses; custom_libs/conversation).
# Filled from the command line in main(): --pyro_host PYRO:void@host:3180 [--conversation_host URI]
# [--client_id NAME] [--instructions persona.json] [--user NAME] [--temperature T].
VERBOSE = False         # --verbose / -v: progress lines ([chat], [speech]) on stdout; errors go to stderr always


def log(message: str) -> None:
    if VERBOSE:
        print(message, flush=True)


CHAT_CONFIG = {"pyro_host": "", "conversation_host": "", "client_id": "", "instructions": "",
               "user": "user", "temperature": 0.55,
               # speech out: --voice NAME (a Pocket-TTS voice; default the assistant's name if there is one, else
               # alba), --no_tts (text only), --barge_in auto|on|off (as v6: talk over the voice to stop it)
               "voice": "", "tts": True, "barge_in": "auto"}


def extract_pdf_text(pdf_path: str, max_chars: int = 1_000_000) -> str:
    """All the text of a PDF, page by page (as v6 reads it; the broker condenses what is too big)."""
    import fitz
    parts = []
    with fitz.open(pdf_path) as doc:
        for i, page in enumerate(doc):
            t = page.get_text("text").strip()
            if t:
                parts.append(f"--- [PAGE {i + 1}] ---\n{t}")
    return "\n\n".join(parts)[:max_chars]


def read_text_file(path: str, max_bytes: int = 2_000_000) -> str | None:
    """The text of a plain-text file of any name (.spec, .log, .md, code ...) or a Word .docx; None if it isn't
    text. Longer than max_bytes: the beginning. (As v6 reads it.)"""
    if path.lower().endswith(".docx"):
        import docx
        return "\n".join(p.text for p in docx.Document(path).paragraphs)
    with open(path, "rb") as f:
        data = f.read(max_bytes)
    if b"\x00" in data[:8192]:
        return None
    text = data.decode("utf-8", "replace")
    return None if text.count("�") > max(8, len(text) // 100) else text


SHARE_SKIP_DIRS = {".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv", ".idea", ".mypy_cache",
                   ".pytest_cache", ".ruff_cache", ".cache"}
SHARE_MAX_FILES = 100           # a folder: at most this many files go to the broker


def folder_files(folder: str) -> tuple[list[str], bool]:
    """The files under a folder, sorted, hidden ones and tool folders (.git, __pycache__, .venv ...) left out.
    (files, cut) where cut is True when there were more than SHARE_MAX_FILES."""
    out = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SHARE_SKIP_DIRS)
        for name in sorted(files):
            if not name.startswith("."):
                out.append(os.path.join(root, name))
                if len(out) > SHARE_MAX_FILES:
                    return out[:SHARE_MAX_FILES], True
    return out, False


class BrokerChat(QObject):
    """The chat's link to the broker's conversation service. Jobs run one at a time on a worker thread, in order:
      - typed turns: prompt in, sentences stream into the chat page as the broker yields them;
      - shared files (staged in the Filesystem tab): read and sent the way v6 does it, documents into the Context
        Bank with a summary, images described; a folder sends every file under it;
      - forgetting: a file taken out of staging comes out of the Context Bank too.
    Replies are spoken through `voice` (VoiceOut) once it has loaded: each sentence shows as it begins to sound.
    Only the model's replies are spoken; shared-file lines and errors are not."""

    _begin = Signal(str, list)          # reply id, names shared
    _heard = Signal(str, str)           # reply id, what was heard
    _text = Signal(str, str)            # reply id, sentence
    _line = Signal(str, str)            # reply id, a line of its own
    _end = Signal(str, str)             # reply id, error ("" when it went fine)
    _heard_only = Signal(str)           # a phrase that only asked the voice to stop

    def __init__(self, page, assistant_name, voice=None) -> None:
        super().__init__(page)
        self.page = page
        self.assistant_name = assistant_name        # callable: the name shown in the header (--name)
        self.voice = voice                          # VoiceOut, or None: text only
        self._conv = None
        self._jobs = queue.Queue()
        self._shares = 0
        self._bank: dict[str, str] = {}             # file path -> its name in the Context Bank (worker thread only)
        self._drop_lines = None
        js = lambda f: (lambda i, t: self.page.runJavaScript(f"window.{f}({json.dumps(i)}, {json.dumps(t)});"))
        self._begin.connect(js("hostBeginShare"))
        self._heard.connect(js("hostSpeechTurn"))
        self._text.connect(js("appendReplyText"))
        self._line.connect(js("appendReplyLine"))
        self._end.connect(js("endReply"))
        self._heard_only.connect(lambda t: self.page.runJavaScript(f"window.hostHeardOnly({json.dumps(t)});"))
        threading.Thread(target=self._worker, name="broker-chat", daemon=True).start()

    # ------------------------------------------------------------------ from the GUI thread
    def submit(self, reply_id: int, text: str) -> None:
        """A typed turn. Typing while the voice speaks stops it (the broker learns what was spoken)."""
        if self.voice is not None:
            self.voice.stop()
        self._jobs.put(("prompt", str(reply_id), text))

    def heard_only(self, text: str) -> None:
        self._heard_only.emit(text)

    def speech(self, text: str, heard_by: str) -> None:
        """A phrase heard by speech in: shown as the user's turn, answered like a typed one."""
        self._shares += 1
        key = f"speech{self._shares}"
        self._heard.emit(key, text)
        self._jobs.put(("speech", key, (text, heard_by)))

    def share(self, paths: list) -> None:
        """Paths staged in the Filesystem tab (files or folders)."""
        for path in paths:
            self._shares += 1
            key = f"share{self._shares}"
            self._begin.emit(key, [os.path.basename(path.rstrip("/")) + ("/" if os.path.isdir(path) else "")])
            self._jobs.put(("share", key, path))

    def forget(self, paths: list) -> None:
        """Paths taken out of staging: what came from them leaves the Context Bank."""
        if paths:
            self._jobs.put(("forget", "", list(paths)))

    # ------------------------------------------------------------------ the worker
    def _connected(self) -> bool:
        return bool(CHAT_CONFIG["pyro_host"] or CHAT_CONFIG["conversation_host"])

    def _persona(self) -> dict:
        """The persona file as it is now (read before every turn: it is the source of truth)."""
        with open(CHAT_CONFIG["instructions"]) as fh:
            d = json.load(fh)
        d.setdefault("your_designation", self.assistant_name() or "assistant")
        return d

    def _client(self):
        if self._conv is None:
            from conversation.client import ConversationClient, conversation_uri
            uri = CHAT_CONFIG["conversation_host"] or conversation_uri(CHAT_CONFIG["pyro_host"])
            self._conv = ConversationClient(
                uri, client_id=CHAT_CONFIG["client_id"] or f"{socket.gethostname().lower()}-dashboard",
                persona=self._persona if CHAT_CONFIG["instructions"] else None,
                options={"assistant_name": self.assistant_name() or "assistant", "user_name": CHAT_CONFIG["user"],
                         "temperature": CHAT_CONFIG["temperature"]})
            log(f"[chat] broker conversation service: {uri}")
        return self._conv

    def _worker(self) -> None:
        while True:
            kind, key, arg = self._jobs.get()
            if kind == "forget":
                self._forget(arg)
                continue
            if not self._connected():
                self._end.emit(key, "No broker set. Start the dashboard with --pyro_host PYRO:void@<host>:3180.")
                continue
            try:
                t0 = time.monotonic()
                if kind in ("prompt", "speech"):
                    text, options = arg, {"modality": "text", "temperature": CHAT_CONFIG["temperature"]}
                    if kind == "speech":
                        text, heard_by = arg
                        options.update(modality="speech", heard_by=heard_by)
                    def reply(text=text, options=options):
                        return self._client().sentences(text, CHAT_CONFIG["user"], options)

                    if self.voice is not None and self.voice.ready():
                        _, stopped = self.voice.speak(reply, lambda s, key=key: self._text.emit(key, s))
                        log(f"[chat] {kind} {key}: spoken in {time.monotonic() - t0:.1f} s"
                            f"{' (interrupted)' if stopped else ''}")
                    else:
                        n = 0
                        for sentence in reply():
                            n += 1
                            self._text.emit(key, sentence)
                        log(f"[chat] {kind} {key}: {n} sentences in {time.monotonic() - t0:.1f} s")
                    self._end.emit(key, "")
                else:
                    error = self._share_folder(key, arg) if os.path.isdir(arg) else self._share_file(key, arg)
                    log(f"[chat] shared {arg} in {time.monotonic() - t0:.1f} s{': ' + error if error else ''}")
                    self._end.emit(key, error)
            except Exception as exc:        # noqa: BLE001  shown in the chat, the app keeps running
                print(f"[chat] {kind} {key} failed: {exc!r}", file=sys.stderr, flush=True)
                self._end.emit(key, f"The broker didn't answer: {exc}")

    # ------------------------------------------------------------------ shared files (v6's _on_files_dropped)
    def _react(self, path: str, kind: str = "") -> str:
        """v6's on-screen line for a dropped file (documents/drop_lines.json); only shown, never sent."""
        try:
            if self._drop_lines is None:
                from delores_paths import document
                from drop_lines import DropLines
                self._drop_lines = DropLines(document("drop_lines.json"))
            traits = {}
            if CHAT_CONFIG["instructions"]:
                traits = self._persona().get("personality", {}).get("adopt", {}).get("traits", {}) or {}
            return self._drop_lines.pick(os.path.basename(path), os.path.getsize(path), CHAT_CONFIG["user"],
                                         float(traits.get("aggression", 0) or 0), kind)
        except Exception as exc:            # noqa: BLE001  a missing line never stops the file
            print(f"[chat] drop line: {exc!r}", file=sys.stderr, flush=True)
            return ""

    def _send(self, path: str, name: str, summarize: bool) -> tuple[str, dict | None]:
        """One file to the broker. (what happened, the broker's answer): "image", "document", "big", "refused",
        "unreadable"."""
        from drop_lines import sniff
        mime = mimetypes.guess_type(path)[0] or sniff(path) or ""
        if "image" in mime:
            from io import BytesIO

            from PIL import Image
            with Image.open(path) as im:
                im.thumbnail((512, 512), Image.Resampling.LANCZOS)
                fmt = im.format if im.format in ("JPEG", "PNG", "WEBP") else "PNG"
                if fmt == "JPEG" and im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")
                buf = BytesIO()
                im.save(buf, format=fmt)
            out = self._client().image(buf.getvalue(), "Describe the photo you see in detail.", CHAT_CONFIG["user"],
                                       {"max_new_tokens": 512, "temperature": 0.25})
            return "image", out
        text = extract_pdf_text(path) if "pdf" in mime else read_text_file(path)
        if not (text or "").strip():
            return "unreadable", None
        options = {"summarize": True, "max_new_tokens": 250} if summarize else {}
        out = self._client().document(name, text, CHAT_CONFIG["user"], options)
        if out.get("accepted") or out.get("remembered"):
            self._bank[path] = name
        if out.get("accepted"):
            return "document", out
        return ("big" if out.get("remembered") else "refused"), out

    def _share_file(self, key: str, path: str) -> str:
        """A single file, as v6 does it: a line about it at once, then what the model made of it."""
        name = os.path.basename(path)
        line = self._react(path)
        if line:
            self._line.emit(key, line)
        what, out = self._send(path, name, summarize=True)
        if what == "image":
            self._line.emit(key, out["entry"]["text"])
        elif what == "document":
            summary = (out.get("summary_entry") or {}).get("text") or out["entry"]["text"]
            self._line.emit(key, summary)
        elif what == "big":
            extra = self._react(path, "big")
            if extra:
                self._line.emit(key, extra)
            self._line.emit(key, out.get("message") or f"{name} is kept in long-term memory.")
        elif what == "unreadable":
            extra = self._react(path, "unreadable")
            if extra:
                self._line.emit(key, extra)
            return f"{name}: no readable text; send a text file, PDF, Word file or image."
        else:
            return out.get("message") or f"{name} was not accepted."
        return ""

    def _share_folder(self, key: str, folder: str) -> str:
        """Every file under a folder (up to SHARE_MAX_FILES), named folder/relative/path in the Context Bank. No
        summary per file (that would take minutes): one line of what went in, then ask about it."""
        top = os.path.basename(folder.rstrip("/"))
        files, cut = folder_files(folder)
        if not files:
            return f"{top}/ has no files to read."
        done = {"document": 0, "image": 0, "big": 0, "refused": 0, "unreadable": 0, "failed": 0}
        for path in files:
            name = f"{top}/{os.path.relpath(path, folder)}"
            try:
                what, _ = self._send(path, name, summarize=False)
            except Exception as exc:        # noqa: BLE001  one bad file doesn't stop the folder
                print(f"[chat] {name}: {exc!r}", file=sys.stderr, flush=True)
                what = "failed"
            done[what] += 1
        parts = [f"{done['document']} in the Context Bank"]
        for what, words in (("image", "pictures looked at"), ("big", "too big to read at once, kept in long-term memory"),
                            ("refused", "not accepted"), ("unreadable", "skipped, no readable text"),
                            ("failed", "failed")):
            if done[what]:
                parts.append(f"{done[what]} {words}")
        self._line.emit(key, f"{top}/: {len(files)} files read: " + "; ".join(parts) + "."
                        + (f" Only the first {SHARE_MAX_FILES} files were sent." if cut else ""))
        return ""

    def _forget(self, paths: list) -> None:
        """Takes the files that came from these paths (a folder: everything under it) out of the Context Bank."""
        gone = [p for p in self._bank if any(p == q or p.startswith(q.rstrip("/") + "/") for q in paths)]
        if not gone or not CHAT_CONFIG["pyro_host"]:
            for p in gone:
                self._bank.pop(p, None)
            return
        try:
            import Pyro5.api
            with Pyro5.api.Proxy(CHAT_CONFIG["pyro_host"]) as proxy:
                for p in gone:
                    proxy.remove_from_context_bank(self._bank.pop(p))
            log(f"[chat] forgot {len(gone)} file(s)")
        except Exception as exc:            # noqa: BLE001
            print(f"[chat] forget failed: {exc!r}", file=sys.stderr, flush=True)


def use_barge_in() -> bool:
    """v6's rule: --barge_in on/off, or (auto) whether the default microphone and speaker are one USB device that
    cancels its own echo (a speakerphone or headset)."""
    if CHAT_CONFIG["barge_in"] != "auto":
        return CHAT_CONFIG["barge_in"] == "on"
    try:
        import pulsectl
        from barge_in import cancels_its_own_echo
        with pulsectl.Pulse("dashboard-barge-in") as pulse:
            info = pulse.server_info()
            return cancels_its_own_echo(info.default_source_name, info.default_sink_name)
    except Exception as exc:        # noqa: BLE001
        print(f"[voice] barge-in: devices unknown ({exc!r})", file=sys.stderr, flush=True)
        return False


class VoiceOut:
    """Speech out, as v6 does it (custom_libs/tts_server.py, speech_player.py, barge_in.py): Pocket-TTS on this
    machine, straight to the speaker; nothing goes through the avatar head.
      - Only the model's replies are spoken, sentence by sentence as the broker yields them.
      - Barge-in on (an echo-cancelling speakerphone or headset): the microphone stays open; talking over the voice
        quiets it, then stops it, and the broker learns what was spoken. "stop" / "wait" only ask for silence.
      - Barge-in off: the microphone is deaf for the whole spoken turn and a moment after (v6 mutes it).
      - Either way, typing a new prompt stops the voice, and a phrase that matches what was just said is dropped as
        the voice's own echo (v6's AudioEchoFilter: 80 % alike within 10 s)."""

    TAIL_S = 0.6                # the microphone stays deaf this long after the voice ends (the room's echo)
    ECHO_S = 10.0
    ECHO_RATIO = 0.8

    def __init__(self) -> None:
        self.player = None
        self.barge = None
        self.voice = ""
        self.wants_barge = use_barge_in()       # decided now: the microphone is set up for it when turned on
        self._turn = False
        self._ended = 0.0
        self._said: list[tuple[str, float]] = []
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ loading (a thread)
    def load(self, assistant_name: str, interrupt) -> str:
        """Loads Pocket-TTS and the voice. Returns the voice's name. `interrupt(spoken)`: the broker call that cuts
        the latest reply to what was heard. _shell must already be imported (main thread: it sets signals)."""
        import contextlib
        import io
        quiet = contextlib.nullcontext() if VERBOSE else contextlib.redirect_stdout(io.StringIO())
        with quiet:
            from speech_player import SpeechPlayer
            from tts_server import TTSServer
            tts = TTSServer()
        name = (assistant_name or "").lower()
        voice = CHAT_CONFIG["voice"].lower() or (name if name in tts.system_voices else "alba")
        if voice not in tts.system_voices:
            print(f"[voice] no voice named {voice!r}; using alba", file=sys.stderr, flush=True)
            voice = "alba"
        player = SpeechPlayer(tts)
        if self.wants_barge:
            from barge_in import BargeIn

            class Barge(BargeIn):
                def _log(self, what: str) -> None:
                    if VERBOSE:
                        super()._log(what)

            self.barge = Barge(player, interrupt, notify=lambda t: print(f"[voice] {t}", file=sys.stderr, flush=True))
        self._interrupt = interrupt
        self.voice, self.player = voice, player
        log(f"[voice] ready: {voice}, barge-in {'on' if self.barge else 'off'}")
        return voice

    def ready(self) -> bool:
        return self.player is not None

    # ------------------------------------------------------------------ speaking (the chat's worker thread)
    def speak(self, sentences, on_sentence) -> tuple[str, bool]:
        """v6's _say: speaks a reply; on_sentence(text) as each sentence begins to sound. Returns (what was
        spoken, whether it was stopped). Stopped: the broker has been told what was spoken."""
        def said(sentence: str) -> None:
            with self._lock:
                self._said.append((self._clean(sentence), time.monotonic()))
            on_sentence(sentence)

        self._turn = True
        try:
            if self.barge is not None and self.barge.enabled:
                spoken = self.barge.speak(sentences, self.voice, said)
                return spoken, self.player.was_stopped
            spoken = self.player.say(sentences, self.voice, said)
            stopped = self.player.was_stopped
            if stopped:             # typed over: the broker keeps only what was heard
                self._tell_broker(spoken)
            return spoken, stopped
        finally:
            self._turn = False
            self._ended = time.monotonic()

    def _tell_broker(self, spoken: str) -> None:
        """BargeIn._tell_broker: stopped so early the broker may not have the turn yet."""
        try:
            for _ in range(15):
                if self._interrupt(spoken) is not None:
                    return
                time.sleep(0.05)
        except Exception as exc:        # noqa: BLE001
            print(f"[voice] the broker was not told what was spoken: {exc!r}", file=sys.stderr, flush=True)

    def stop(self) -> None:
        """Stops the voice if it is speaking (from any thread; returns at once)."""
        if self.player is not None and self.player.speaking:
            threading.Thread(target=self.player.stop, name="voice-stop", daemon=True).start()

    # ------------------------------------------------------------------ the microphone's side
    def mic_deaf(self) -> bool:
        """Barge-in off: true for the whole spoken turn and TAIL_S after (v6 mutes the microphone)."""
        if self.player is None or (self.barge is not None and self.barge.enabled):
            return False
        return self._turn or time.monotonic() - self._ended < self.TAIL_S

    def feed(self, block) -> None:
        """Every microphone block, for barge-in."""
        if self.barge is not None:
            self.barge.feed(block)

    @staticmethod
    def _clean(text: str) -> str:
        return re.sub(r"[^\w\s']", "", text.lower()).strip()

    def is_echo(self, heard: str) -> bool:
        """v6's AudioEchoFilter.should_discard_stt: the voice heard itself."""
        import difflib
        heard = self._clean(heard)
        now = time.monotonic()
        with self._lock:
            self._said = [(t, at) for t, at in self._said if now - at < self.ECHO_S]
            said = [t for t, _ in self._said]
        return any(difflib.SequenceMatcher(None, heard, t).ratio() >= self.ECHO_RATIO for t in said)

    def heard(self, text: str) -> bool:
        """A phrase was heard (barge-in: whoever spoke was real; stops the voice). True when it only asked for
        silence and there is nothing to answer."""
        return self.barge is not None and self.barge.enabled and self.barge.heard(text)


SPEECH_MODEL = "tiny.en"            # whisper model for speech in (pywhispercpp), as v6


class SpeechIn(QObject):
    """Speech in, as v6 does it: the local microphone, phrases cut at pauses, whisper tiny.en, each phrase sent to
    the broker as a spoken turn. Off until the chat's mic button turns it on; on until it is clicked again.
    "pause listening" turns it off too. A phrase still being spoken when it is turned off is transcribed."""

    _heard = Signal(str)
    _failed = Signal(str)
    _ready = Signal()

    def __init__(self, page, chat) -> None:
        super().__init__(page)
        self.page, self.chat = page, chat
        self._listener = None
        self._lock = threading.Lock()
        self._heard.connect(self._on_heard)
        self._failed.connect(self._on_failed)
        self._ready.connect(lambda: self._mic(True, "Listening..."))

    def _mic(self, on: bool, status: str = "") -> None:
        self.page.runJavaScript(f"window.setMicState({json.dumps(on)}, {json.dumps(status)});")

    def set_on(self, on: bool) -> None:
        if on:
            # speech2textListener is imported here, on the GUI thread: its _shell import sets signal handlers,
            # which only the main thread may do. A moment the first time (torch, whisper); the button already shows
            # "Starting mic...".
            QTimer.singleShot(30, self._import_then_start)
        else:
            self._stop()

    def _import_then_start(self) -> None:
        try:
            _speech_module()
        except Exception as exc:            # noqa: BLE001
            print(f"[speech] could not load speech2textListener: {exc!r}", file=sys.stderr, flush=True)
            self._mic(False, "Mic unavailable")
            return
        threading.Thread(target=self._start, name="speech-in-start", daemon=True).start()

    def _start(self) -> None:
        with self._lock:
            if self._listener is not None:
                return
            try:
                self._listener = _make_listener(self)       # loads the model: a moment the first time
                self._listener.start()
            except Exception as exc:        # noqa: BLE001  no mic, no model: the button goes back off
                self._listener = None
                print(f"[speech] could not start: {exc!r}", file=sys.stderr, flush=True)
                self._failed.emit("Mic unavailable")
                return
        log(f"[speech] listening (whisper {SPEECH_MODEL})")
        self._ready.emit()

    def _stop(self) -> None:
        with self._lock:
            listener, self._listener = self._listener, None
        if listener is not None:
            threading.Thread(target=listener.finish, name="speech-in-stop", daemon=True).start()
            log("[speech] off")

    # called from the listener's threads
    def process(self, user_input: str, audio_data=None) -> None:
        text = (user_input or "").strip()
        if text:
            self._heard.emit(text)

    def failed(self, message: str) -> None:
        with self._lock:
            self._listener = None
        self._failed.emit(message)

    # GUI thread
    def _on_failed(self, message: str) -> None:
        self._mic(False, message)

    def _on_heard(self, text: str) -> None:
        log(f"[speech] heard: {text}")
        voice = self.chat.voice
        if voice is not None:
            if voice.is_echo(text):         # the voice heard itself
                log(f"[speech] echo ignored: {text}")
                return
            if voice.heard(text):           # barge-in: "stop", "wait" while it spoke; nothing to answer
                self.chat.heard_only(text)
                return
        words = re.sub(r"[^\w\s]", "", text).lower().split()
        if words[-2:] == ["pause", "listening"] or " ".join(words) == "pause listening":
            self._stop()
            self._mic(False, "Paused")
            return
        self.chat.speech(text, f"whisper-{SPEECH_MODEL}")


_SPEECH_MODULE = None


def import_keeping_signals(name: str):
    """Imports a module on the main thread, keeping the dashboard's SIGINT / SIGTERM / SIGQUIT handlers: _shell
    (which speech2textListener and tts_server import) replaces them with an exit, and only the main thread may set
    them. Once _shell is in, those modules can be imported from any thread."""
    import importlib
    import signal
    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGQUIT)}
    try:
        return importlib.import_module(name)
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)


def _speech_module():
    """speech2textListener, imported once on the main thread (see import_keeping_signals)."""
    global _SPEECH_MODULE
    if _SPEECH_MODULE is None:
        speech2textListener = import_keeping_signals("speech2textListener")
        speech2textListener._debug_ = VERBOSE        # its "processing <phrase>" line
        _SPEECH_MODULE = speech2textListener
    return _SPEECH_MODULE


def _make_listener(owner: SpeechIn):
    """v6's SentenceIsolatedTranscriber (custom_libs/speech2textListener.py) with a run loop that stops cleanly
    and keeps the last phrase when it is turned off. Imported on first use: it pulls in torch and whisper."""
    import sounddevice as sd
    SentenceIsolatedTranscriber = _speech_module().SentenceIsolatedTranscriber

    voice = owner.chat.voice

    class Listener(SentenceIsolatedTranscriber):
        def _audio_callback(self, indata, frames, time_info, status):
            # barge-in off: deaf while the voice speaks (v6 mutes the microphone); on: every block to barge-in
            if voice is not None and voice.mic_deaf():
                indata = indata * 0.0
            super()._audio_callback(indata, frames, time_info, status)

        def run(self) -> None:
            self.is_running.set()
            self.worker_thread = threading.Thread(target=self._transcription_worker, daemon=True)
            self.worker_thread.start()
            try:
                with sd.InputStream(samplerate=self.sample_rate, channels=self.channels, dtype="float32",
                                    blocksize=self.block_size, callback=self._audio_callback):
                    while self.is_running.is_set():
                        time.sleep(0.1)
            except Exception as exc:        # noqa: BLE001  the device went away
                print(f"[speech] microphone: {exc!r}", file=sys.stderr, flush=True)
                self.is_running.clear()
                owner.failed("Mic unavailable")

        def finish(self) -> None:
            """Off: stop listening, then transcribe what was being said."""
            self.stop()
            self.join(timeout=2.0)
            self._process_isolated_phrase()

    # v6: with barge-in the microphone is open all the time and hears you over the voice in pieces, so a lower
    # threshold and every block to the detector.
    barge = {"silence_threshold": 0.008, "on_block": voice.feed} if voice is not None and voice.wants_barge else {}
    return Listener(model_name=SPEECH_MODEL, endpoint=owner, silence_duration_sec=1.2, preroll_sec=0.6, **barge)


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
    pathsAdded = Signal(list)           # a file or folder was staged: it goes to the model
    pathsRemoved = Signal(list)         # taken out of staging: the model lets go of it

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
            bg = "rgba(40, 52, 74, 0.97)" if drag_active else "rgba(30, 31, 32, 0.98)"
            fg = "#e3e3e3"
            sel_bg = "rgba(138, 180, 248, 0.22)"
            sel_fg = "#e3e3e3"
            hdr_bg = "rgba(38, 40, 43, 0.99)"
            hdr_fg = "#9aa0a6"
            hdr_bdr = "rgba(232, 234, 237, 0.10)"
        else:
            border = "2px dashed #1a73e8" if drag_active else "1px solid rgba(68, 71, 70, 0.14)"
            bg = "rgba(232, 240, 254, 0.97)" if drag_active else "rgba(255, 255, 255, 0.98)"
            fg = "#1f1f1f"
            sel_bg = "#e8f0fe"
            sel_fg = "#1f1f1f"
            hdr_bg = "rgba(241, 243, 244, 0.99)"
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
        path = item.data(0, ITEM_PATH_ROLE)
        parent = item.parent()
        if parent is not None:
            parent.removeChild(item)
        else:
            idx = self.indexOfTopLevelItem(item)
            if idx >= 0:
                self.takeTopLevelItem(idx)
        self.itemsChanged.emit(self.topLevelItemCount())
        if path:
            self.pathsRemoved.emit([path])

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
        self.pathsAdded.emit([norm])

    def clear_all(self) -> None:
        paths = [self.topLevelItem(i).data(0, ITEM_PATH_ROLE) for i in range(self.topLevelItemCount())]
        self.clear()
        self.itemsChanged.emit(0)
        if paths:
            self.pathsRemoved.emit(paths)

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


        if dark:
            root_bg = "rgba(19, 19, 20, 0.96)"
            surf_bg = "rgba(30, 31, 32, 0.98)"
            ctrl_bg = "rgba(30, 31, 32, 0.96)"
            fg = "#e3e3e3"
            muted = "#9aa0a6"
            bdr = "rgba(232, 234, 237, 0.14)"
            hover_bg = "rgba(232, 234, 237, 0.10)"
            checked_bg = "rgba(138, 180, 248, 0.22)"
            sel_bg = "rgba(138, 180, 248, 0.22)"
            hdr_bg = "rgba(38, 40, 43, 0.99)"
            hdr_bdr = "rgba(232, 234, 237, 0.10)"
            handle_bg = "rgba(232, 234, 237, 0.14)"
            handle_hover = "#8ab4f8"
        else:
            root_bg = "rgba(248, 250, 253, 0.96)"
            surf_bg = "rgba(255, 255, 255, 0.98)"
            ctrl_bg = "rgba(255, 255, 255, 0.96)"
            fg = "#1f1f1f"
            muted = "#5f6368"
            bdr = "rgba(68, 71, 70, 0.14)"
            hover_bg = "rgba(68, 71, 70, 0.08)"
            checked_bg = "#e8f0fe"
            sel_bg = "#e8f0fe"
            hdr_bg = "rgba(241, 243, 244, 0.99)"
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



class _InstructionRowWidget(QWidget):
    """Single row in the instruction files list: checkbox, filename + path, and remove button."""

    toggled = Signal(str, bool)
    removeRequested = Signal(str)

    def __init__(self, path: str, enabled: bool = True, parent=None) -> None:
        super().__init__(parent)
        self.path = path
        self._dark = False

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 8, 6)
        layout.setSpacing(8)

        self.checkbox = QCheckBox(self)
        self.checkbox.setChecked(bool(enabled))
        self.checkbox.setCursor(Qt.CursorShape.PointingHandCursor)
        self.checkbox.toggled.connect(self._on_toggled)
        layout.addWidget(self.checkbox)

        p_obj = Path(path)
        self.name_label = QLabel(p_obj.name, self)
        self.name_label.setToolTip(path)
        layout.addWidget(self.name_label, 1)

        parent_str = str(p_obj.parent)
        home_str = str(Path.home())
        if parent_str.startswith(home_str):
            parent_str = "~" + parent_str[len(home_str):]
        self.dir_label = QLabel(parent_str, self)
        self.dir_label.setToolTip(path)
        layout.addWidget(self.dir_label)

        self.remove_btn = QToolButton(self)
        self.remove_btn.setText("×")
        self.remove_btn.setToolTip("Remove instruction file")
        self.remove_btn.setFixedSize(22, 22)
        self.remove_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove_btn.clicked.connect(lambda: self.removeRequested.emit(self.path))
        layout.addWidget(self.remove_btn)

        self.set_dark_theme(False)

    def is_enabled(self) -> bool:
        return self.checkbox.isChecked()

    def _on_toggled(self, checked: bool) -> None:
        self._apply_text_style()
        self.toggled.emit(self.path, checked)

    def _apply_text_style(self) -> None:
        enabled = self.checkbox.isChecked()
        if self._dark:
            fg = "#e3e3e3" if enabled else "#7d8288"
            muted = "#9aa0a6" if enabled else "#666a70"
        else:
            fg = "#1f1f1f" if enabled else "#9aa0a6"
            muted = "#5f6368" if enabled else "#aeb3b9"
        weight = "500" if enabled else "400"
        self.name_label.setStyleSheet(
            f"font-size: 12.5px; font-weight: {weight}; color: {fg}; background: transparent;"
        )
        self.dir_label.setStyleSheet(
            f"font-size: 11px; color: {muted}; background: transparent;"
        )

    def set_dark_theme(self, dark: bool) -> None:
        self._dark = dark
        if dark:
            muted = "#9aa0a6"
            fg = "#e3e3e3"
            hover = "rgba(232, 234, 237, 0.12)"
            accent = "#8ab4f8"
            cb_bdr = "rgba(232, 234, 237, 0.35)"
        else:
            muted = "#5f6368"
            fg = "#1f1f1f"
            hover = "rgba(68, 71, 70, 0.10)"
            accent = "#1a73e8"
            cb_bdr = "rgba(68, 71, 70, 0.35)"

        self.checkbox.setStyleSheet(
            f"""
            QCheckBox {{ spacing: 0px; background: transparent; }}
            QCheckBox::indicator {{
                width: 15px;
                height: 15px;
                border-radius: 4px;
                border: 1.5px solid {cb_bdr};
                background: transparent;
            }}
            QCheckBox::indicator:checked {{
                background: {accent};
                border-color: {accent};
            }}
            """
        )
        self.remove_btn.setStyleSheet(
            f"""
            QToolButton {{
                border: none;
                border-radius: 5px;
                background: transparent;
                color: {muted};
                font-size: 15px;
                font-weight: 500;
            }}
            QToolButton:hover {{
                background: {hover};
                color: {fg};
            }}
            """
        )
        self._apply_text_style()


class _InstructionDropList(QListWidget):
    """QListWidget accepting drag-and-drop instruction files, one per row with checkboxes."""

    filesChanged = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("InstrDropList")
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setSpacing(2)
        self._dark = False
        self._drag_active = False
        self._rows: dict[str, tuple[QListWidgetItem, _InstructionRowWidget]] = {}

    def _extract_paths(self, mime) -> list[str]:
        paths: list[str] = []
        if mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile():
                    local = url.toLocalFile()
                    if local and os.path.isfile(local):
                        paths.append(os.path.abspath(local))
        elif mime.hasText():
            for raw in mime.text().splitlines():
                candidate = raw.strip().removeprefix("file://")
                if candidate and os.path.isfile(candidate):
                    paths.append(os.path.abspath(candidate))
        return paths

    def dragEnterEvent(self, event) -> None:
        if self._extract_paths(event.mimeData()):
            self._drag_active = True
            self._apply_style()
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if self._extract_paths(event.mimeData()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._drag_active = False
        self._apply_style()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        self._drag_active = False
        self._apply_style()
        paths = self._extract_paths(event.mimeData())
        if paths:
            added = False
            for path in paths:
                if self.add_instruction_file(path, enabled=True, emit=False):
                    added = True
            if added:
                self.filesChanged.emit()
            event.acceptProposedAction()
        else:
            event.ignore()

    def add_instruction_file(self, path: str, enabled: bool = True, emit: bool = True) -> bool:
        norm = os.path.abspath(path)
        if norm in self._rows:
            return False
        item = QListWidgetItem(self)
        row_w = _InstructionRowWidget(norm, enabled=enabled, parent=self)
        row_w.set_dark_theme(self._dark)
        row_w.toggled.connect(lambda _p, _en: self.filesChanged.emit())
        row_w.removeRequested.connect(self.remove_instruction_file)
        item.setSizeHint(QSize(0, 34))
        self.addItem(item)
        self.setItemWidget(item, row_w)
        self._rows[norm] = (item, row_w)
        if emit:
            self.filesChanged.emit()
        return True

    def remove_instruction_file(self, path: str) -> None:
        entry = self._rows.pop(path, None)
        if entry is None:
            return
        item, _row_w = entry
        row_idx = self.row(item)
        if row_idx >= 0:
            self.takeItem(row_idx)
        self.filesChanged.emit()

    def clear_all(self) -> None:
        if not self._rows:
            return
        self.clear()
        self._rows.clear()
        self.filesChanged.emit()

    def entries(self) -> list[dict]:
        out: list[dict] = []
        for i in range(self.count()):
            item = self.item(i)
            w = self.itemWidget(item)
            if isinstance(w, _InstructionRowWidget):
                out.append({"path": w.path, "enabled": w.is_enabled()})
        return out

    def load_entries(self, entries: list[dict]) -> None:
        self.clear()
        self._rows.clear()
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            path = entry.get("path")
            if isinstance(path, str) and path.strip():
                self.add_instruction_file(path, enabled=bool(entry.get("enabled", True)), emit=False)

    def _apply_style(self) -> None:
        if self._dark:
            bg = "rgba(30, 31, 32, 0.98)"
            bdr = "#8ab4f8" if self._drag_active else "rgba(232, 234, 237, 0.16)"
            bdr_style = "solid" if self._drag_active else "dashed"
            item_bg = "rgba(255, 255, 255, 0.04)"
            item_hover = "rgba(255, 255, 255, 0.08)"
        else:
            bg = "rgba(255, 255, 255, 0.98)"
            bdr = "#1a73e8" if self._drag_active else "rgba(68, 71, 70, 0.22)"
            bdr_style = "solid" if self._drag_active else "dashed"
            item_bg = "rgba(68, 71, 70, 0.04)"
            item_hover = "rgba(68, 71, 70, 0.08)"

        self.setStyleSheet(
            f"""
            QListWidget#InstrDropList {{
                background: {bg};
                border: 1.5px {bdr_style} {bdr};
                border-radius: 10px;
                padding: 4px;
                outline: none;
            }}
            QListWidget#InstrDropList::item {{
                background: {item_bg};
                border-radius: 6px;
                margin: 1px 0px;
            }}
            QListWidget#InstrDropList::item:hover {{
                background: {item_hover};
            }}
            """
        )

    def set_dark_theme(self, dark: bool) -> None:
        self._dark = dark
        self._apply_style()
        for _item, row_w in self._rows.values():
            row_w.set_dark_theme(dark)


class InstructionSetsPanel(QWidget):
    """Split Instruction Sets view: top drag-and-drop file list (with checkboxes), bottom supplemental text."""

    instructionsChanged = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("InstrRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._dark = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 12, 18, 16)
        layout.setSpacing(10)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(8)
        self.header_label = QLabel("Instruction Sets", self)
        header_row.addWidget(self.header_label)
        header_row.addStretch(1)
        layout.addLayout(header_row)

        self.divider = QFrame(self)
        self.divider.setFixedHeight(1)
        layout.addWidget(self.divider)

        # Vertical 50/50 split: top = instruction files drop list, bottom = supplemental text entry
        self.splitter = QSplitter(Qt.Orientation.Vertical, self)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(8)

        # --- Top Half: Drag & Drop Instruction Files ---
        top_pane = QWidget(self.splitter)
        top_layout = QVBoxLayout(top_pane)
        top_layout.setContentsMargins(0, 2, 0, 4)
        top_layout.setSpacing(8)

        top_hdr = QHBoxLayout()
        top_hdr.setContentsMargins(0, 0, 0, 0)
        top_hdr.setSpacing(6)
        self.files_title = QLabel("Instruction Files", top_pane)
        top_hdr.addWidget(self.files_title)
        self.count_pill = QLabel("0 files", top_pane)
        top_hdr.addWidget(self.count_pill)
        top_hdr.addStretch(1)

        self.clear_files_btn = QPushButton("Clear", top_pane)
        self.clear_files_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_files_btn.setFixedHeight(26)
        self.clear_files_btn.clicked.connect(self._on_clear_files)
        self.clear_files_btn.hide()
        top_hdr.addWidget(self.clear_files_btn)

        self.add_file_btn = QPushButton("+ Add File", top_pane)
        self.add_file_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_file_btn.setFixedHeight(26)
        self.add_file_btn.clicked.connect(self._on_add_file_clicked)
        top_hdr.addWidget(self.add_file_btn)
        top_layout.addLayout(top_hdr)

        self.drop_list = _InstructionDropList(top_pane)
        self.drop_list.filesChanged.connect(self._on_files_changed)
        top_layout.addWidget(self.drop_list, 1)

        self.drop_hint = QLabel(
            "Drag & drop instruction files here (one per row) or click + Add File. Use checkboxes to enable/disable.",
            top_pane,
        )
        self.drop_hint.setWordWrap(True)
        top_layout.addWidget(self.drop_hint)

        # --- Bottom Half: Supplemental Text Entry (Optional) ---
        bottom_pane = QWidget(self.splitter)
        bottom_layout = QVBoxLayout(bottom_pane)
        bottom_layout.setContentsMargins(0, 6, 0, 0)
        bottom_layout.setSpacing(8)

        bot_hdr = QHBoxLayout()
        bot_hdr.setContentsMargins(0, 0, 0, 0)
        bot_hdr.setSpacing(6)
        self.supp_title = QLabel("Supplemental Instructions", bottom_pane)
        bot_hdr.addWidget(self.supp_title)
        self.supp_opt_lbl = QLabel("Optional", bottom_pane)
        bot_hdr.addWidget(self.supp_opt_lbl)
        bot_hdr.addStretch(1)

        self.clear_text_btn = QPushButton("Clear", bottom_pane)
        self.clear_text_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_text_btn.setFixedHeight(24)
        self.clear_text_btn.clicked.connect(self._on_clear_text)
        self.clear_text_btn.hide()
        bot_hdr.addWidget(self.clear_text_btn)
        bottom_layout.addLayout(bot_hdr)

        self.supplemental_edit = QPlainTextEdit(bottom_pane)
        self.supplemental_edit.setObjectName("InstrSupplemental")
        self.supplemental_edit.setPlaceholderText(
            "Add supplemental instructions, overrides, or extra context here (leave blank if not needed)..."
        )
        self.supplemental_edit.textChanged.connect(self._on_supplemental_changed)
        bottom_layout.addWidget(self.supplemental_edit, 1)

        self.splitter.addWidget(top_pane)
        self.splitter.addWidget(bottom_pane)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([320, 320])
        layout.addWidget(self.splitter, 1)

        self.set_dark_theme(False)
        self._refresh_counts()

    def _on_add_file_clicked(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            None,
            "Add Instruction File(s)",
            str(Path.home()),
            "Instruction Files (*.md *.txt *.json *.yaml *.yml *.prompt);;All Files (*)",
        )
        if not files:
            return
        added = False
        for path in files:
            if path and os.path.isfile(path):
                if self.drop_list.add_instruction_file(path, enabled=True, emit=False):
                    added = True
        if added:
            self._on_files_changed()

    def _on_clear_files(self) -> None:
        self.drop_list.clear_all()

    def _on_clear_text(self) -> None:
        self.supplemental_edit.clear()

    def _on_files_changed(self) -> None:
        self._refresh_counts()
        self.instructionsChanged.emit()

    def _on_supplemental_changed(self) -> None:
        has_text = bool(self.supplemental_edit.toPlainText().strip())
        self.clear_text_btn.setVisible(has_text)
        self.instructionsChanged.emit()

    def _refresh_counts(self) -> None:
        items = self.drop_list.entries()
        total = len(items)
        enabled = sum(1 for it in items if it["enabled"])
        if total == 0:
            self.count_pill.setText("0 files")
        else:
            self.count_pill.setText(f"{enabled}/{total} enabled")
        self.drop_hint.setVisible(total == 0)
        self.clear_files_btn.setVisible(total > 0)

    def get_state(self) -> dict:
        return {
            "files": self.drop_list.entries(),
            "supplemental_text": self.supplemental_edit.toPlainText(),
        }

    def load_state(self, data: dict) -> None:
        if not isinstance(data, dict):
            return
        files = data.get("files")
        if isinstance(files, list):
            self.drop_list.load_entries(files)
        supp = data.get("supplemental_text")
        if isinstance(supp, str):
            self.supplemental_edit.blockSignals(True)
            self.supplemental_edit.setPlainText(supp)
            self.supplemental_edit.blockSignals(False)
            self.clear_text_btn.setVisible(bool(supp.strip()))
        self._refresh_counts()

    def set_dark_theme(self, dark: bool) -> None:
        self._dark = dark
        if dark:
            root_bg = "rgba(19, 19, 20, 0.96)"
            fg = "#e3e3e3"
            muted = "#9aa0a6"
            bdr = "rgba(232, 234, 237, 0.16)"
            div = "rgba(232, 234, 237, 0.12)"
            ctrl_bg = "rgba(30, 31, 32, 0.96)"
            hover_bg = "rgba(232, 234, 237, 0.12)"
            accent = "#8ab4f8"
            pill_bg = "rgba(138, 180, 248, 0.20)"
            add_fg = "#111317"
            edit_bg = "rgba(30, 31, 32, 0.98)"
            handle_bg = "rgba(232, 234, 237, 0.16)"
        else:
            root_bg = "rgba(248, 250, 253, 0.96)"
            fg = "#1f1f1f"
            muted = "#5f6368"
            bdr = "rgba(68, 71, 70, 0.16)"
            div = "rgba(68, 71, 70, 0.14)"
            ctrl_bg = "rgba(255, 255, 255, 0.96)"
            hover_bg = "rgba(68, 71, 70, 0.10)"
            accent = "#1a73e8"
            pill_bg = "#e8f0fe"
            add_fg = "#ffffff"
            edit_bg = "rgba(255, 255, 255, 0.98)"
            handle_bg = "rgba(68, 71, 70, 0.16)"

        self.setStyleSheet(
            f"""
            QWidget#InstrRoot {{
                background: {root_bg};
                color: {fg};
                font-family: "Noto Sans", "Inter", sans-serif;
            }}
            QSplitter::handle:vertical {{
                background: {handle_bg};
                height: 2px;
                margin: 3px 36px;
                border-radius: 1px;
            }}
            """
        )
        self.header_label.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {fg};")
        self.divider.setStyleSheet(f"background: {div}; border: none;")
        self.files_title.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {fg}; background: transparent;")
        self.supp_title.setStyleSheet(f"font-size: 13px; font-weight: 600; color: {fg}; background: transparent;")
        self.supp_opt_lbl.setStyleSheet(f"font-size: 11.5px; color: {muted}; background: transparent;")
        self.drop_hint.setStyleSheet(f"font-size: 11.5px; color: {muted}; background: transparent;")
        self.count_pill.setStyleSheet(
            f"""
            QLabel {{
                background: {pill_bg};
                color: {accent};
                border-radius: 8px;
                padding: 1px 8px;
                font-size: 11px;
                font-weight: 600;
            }}
            """
        )
        self.add_file_btn.setStyleSheet(
            f"""
            QPushButton {{
                background: {accent};
                color: {add_fg};
                border: none;
                border-radius: 7px;
                padding: 0 11px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton:hover {{ opacity: 0.9; }}
            """
        )
        subtle_btn_qss = f"""
            QPushButton {{
                background: {ctrl_bg};
                color: {muted};
                border: 1px solid {bdr};
                border-radius: 7px;
                padding: 0 9px;
                font-size: 11.5px;
            }}
            QPushButton:hover {{
                background: {hover_bg};
                color: {fg};
            }}
        """
        self.clear_files_btn.setStyleSheet(subtle_btn_qss)
        self.clear_text_btn.setStyleSheet(subtle_btn_qss)
        self.supplemental_edit.setStyleSheet(
            f"""
            QPlainTextEdit#InstrSupplemental {{
                background: {edit_bg};
                color: {fg};
                border: 1px solid {bdr};
                border-radius: 10px;
                padding: 10px;
                font-family: "Noto Sans", "Inter", sans-serif;
                font-size: 12.5px;
                selection-background-color: {accent};
                selection-color: #ffffff;
            }}
            QPlainTextEdit#InstrSupplemental:focus {{
                border: 1.5px solid {accent};
            }}
            """
        )
        self.drop_list.set_dark_theme(dark)

class _ColumnBgControl(QFrame):
    """Card with an opacity slider + color picker button + preset swatches for one column."""

    changed = Signal(QColor)

    PRESETS = (
        ("#f8fafd", "Cloud Light"),
        ("#eceff4", "Soft Mist"),
        ("#131314", "Carbon Dark"),
        ("#141a29", "Void Slate"),
        ("#0f203d", "Midnight Blue"),
        ("#0d262b", "Deep Teal"),
    )

    def __init__(self, title: str, subtitle: str, initial: QColor, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("BgCard")
        self._color = QColor(initial)
        self._dark = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        # Header row: Title + live RGBA pill
        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(8)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(2)
        self.title_lbl = QLabel(title, self)
        self.sub_lbl = QLabel(subtitle, self)
        title_col.addWidget(self.title_lbl)
        title_col.addWidget(self.sub_lbl)
        hdr.addLayout(title_col, 1)

        self.opacity_val_lbl = QLabel(self)
        hdr.addWidget(self.opacity_val_lbl)
        layout.addLayout(hdr)

        # Opacity slider row
        op_row = QHBoxLayout()
        op_row.setContentsMargins(0, 0, 0, 0)
        op_row.setSpacing(10)
        self.op_lbl = QLabel("Opacity", self)
        self.op_lbl.setFixedWidth(56)
        op_row.addWidget(self.op_lbl)

        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        self.slider.setRange(0, 100)
        self.slider.setValue(int(round(self._color.alpha() * 100 / 255)))
        self.slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.slider.valueChanged.connect(self._on_slider_changed)
        op_row.addWidget(self.slider, 1)
        layout.addLayout(op_row)

        # Color selector row: Custom color picker button + preset swatches
        col_row = QHBoxLayout()
        col_row.setContentsMargins(0, 0, 0, 0)
        col_row.setSpacing(8)

        self.col_lbl = QLabel("Color", self)
        self.col_lbl.setFixedWidth(56)
        col_row.addWidget(self.col_lbl)

        self.pick_btn = QPushButton(self)
        self.pick_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pick_btn.setFixedHeight(28)
        self.pick_btn.clicked.connect(self._open_color_dialog)
        col_row.addWidget(self.pick_btn)

        col_row.addSpacing(4)
        self._preset_btns: list[tuple[QToolButton, str]] = []
        for hex_col, tip in self.PRESETS:
            b = QToolButton(self)
            b.setFixedSize(22, 22)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(f"{tip} ({hex_col.upper()})")
            b.clicked.connect(lambda _checked=False, hc=hex_col: self._apply_hex(hc))
            self._preset_btns.append((b, hex_col))
            col_row.addWidget(b)

        col_row.addStretch(1)
        layout.addLayout(col_row)

        self._refresh_readout()
        self.set_dark_theme(False)

    def color(self) -> QColor:
        return QColor(self._color)

    def set_color(self, color: QColor, emit: bool = False) -> None:
        self._color = QColor(color)
        pct = int(round(self._color.alpha() * 100 / 255))
        self.slider.blockSignals(True)
        self.slider.setValue(pct)
        self.slider.blockSignals(False)
        self._refresh_readout()
        if emit:
            self.changed.emit(QColor(self._color))

    def _on_slider_changed(self, pct: int) -> None:
        self._color.setAlpha(int(round(pct * 255 / 100)))
        self._refresh_readout()
        self.changed.emit(QColor(self._color))

    def _apply_hex(self, hex_col: str) -> None:
        c = QColor(hex_col)
        if not c.isValid():
            return
        c.setAlpha(self._color.alpha())
        self._color = c
        self._refresh_readout()
        self.changed.emit(QColor(self._color))

    def _open_color_dialog(self) -> None:
        orig_color = QColor(self._color)
        initial = QColor(self._color.red(), self._color.green(), self._color.blue(), 255)

        # Parentless non-native dialog with explicit theme styling so it never inherits
        # WA_TranslucentBackground or black-on-black palette roles from OverlayWindow.
        dlg = QColorDialog(initial, None)
        dlg.setWindowTitle("Select Background Color")
        dlg.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog, True)
        dlg.setWindowModality(Qt.WindowModality.ApplicationModal)

        if self._dark:
            bg, surf, fg, muted, bdr, acc = (
                "#1e1f20", "#2a2b2e", "#e3e3e3", "#9aa0a6", "#444746", "#8ab4f8"
            )
            btn_hover = "#35373b"
        else:
            bg, surf, fg, muted, bdr, acc = (
                "#f8fafd", "#ffffff", "#1f1f1f", "#5f6368", "#dadce0", "#1a73e8"
            )
            btn_hover = "#e8f0fe"

        dlg.setStyleSheet(
            f"""
            QColorDialog, QDialog {{
                background-color: {bg};
                color: {fg};
                font-family: "Noto Sans", "Inter", sans-serif;
                font-size: 12.5px;
            }}
            QLabel {{
                color: {fg};
                background: transparent;
            }}
            QLineEdit, QSpinBox {{
                background-color: {surf};
                color: {fg};
                border: 1px solid {bdr};
                border-radius: 6px;
                padding: 3px 6px;
                selection-background-color: {acc};
                selection-color: #ffffff;
            }}
            QPushButton {{
                background-color: {surf};
                color: {fg};
                border: 1px solid {bdr};
                border-radius: 7px;
                padding: 5px 14px;
                min-height: 24px;
                font-weight: 500;
            }}
            QPushButton:hover {{
                background-color: {btn_hover};
                border-color: {acc};
            }}
            QPushButton:default {{
                background-color: {acc};
                color: #ffffff;
                border-color: {acc};
            }}
            """
        )

        # Live preview as the user drags/clicks inside the color picker
        def _on_live_color(c: QColor) -> None:
            if c.isValid():
                preview = QColor(c.red(), c.green(), c.blue(), self._color.alpha())
                self._color = preview
                self._refresh_readout()
                self.changed.emit(QColor(self._color))

        dlg.currentColorChanged.connect(_on_live_color)

        if dlg.exec() == QColorDialog.DialogCode.Accepted:
            chosen = dlg.selectedColor()
            if chosen.isValid():
                chosen.setAlpha(orig_color.alpha())
                self._color = chosen
                self._refresh_readout()
                self.changed.emit(QColor(self._color))
        else:
            # Revert live preview if cancelled
            self._color = orig_color
            self._refresh_readout()
            self.changed.emit(QColor(self._color))

    def _refresh_readout(self) -> None:
        pct = int(round(self._color.alpha() * 100 / 255))
        hex_str = self._color.name(QColor.NameFormat.HexRgb).upper()
        self.opacity_val_lbl.setText(f"{pct}%")
        self.pick_btn.setText(f"  {hex_str}  ")
        # Contrast text color for the swatch button
        lum = 0.299 * self._color.red() + 0.587 * self._color.green() + 0.114 * self._color.blue()
        btn_fg = "#1f1f1f" if lum > 155 else "#f5f7fa"
        bdr = "rgba(232, 234, 237, 0.28)" if self._dark else "rgba(68, 71, 70, 0.28)"
        self.pick_btn.setStyleSheet(
            f"""
            QPushButton {{
                background: {hex_str};
                color: {btn_fg};
                border: 1px solid {bdr};
                border-radius: 7px;
                padding: 0 8px;
                font-family: "Noto Sans Mono", monospace;
                font-size: 11.5px;
                font-weight: 600;
            }}
            QPushButton:hover {{ border-color: #1a73e8; }}
            """
        )
        cur_hex = hex_str.lower()
        for btn, hc in self._preset_btns:
            selected = hc.lower() == cur_hex
            ring = "2px solid #8ab4f8" if (selected and self._dark) else (
                "2px solid #1a73e8" if selected else f"1px solid {bdr}"
            )
            btn.setStyleSheet(
                f"""
                QToolButton {{
                    background: {hc};
                    border: {ring};
                    border-radius: 6px;
                }}
                QToolButton:hover {{ border: 2px solid #8ab4f8; }}
                """
            )

    def set_dark_theme(self, dark: bool) -> None:
        self._dark = dark
        if dark:
            card_bg = "rgba(30, 31, 32, 0.98)"
            fg = "#e3e3e3"
            muted = "#9aa0a6"
            bdr = "rgba(232, 234, 237, 0.12)"
            groove = "rgba(232, 234, 237, 0.16)"
            accent = "#8ab4f8"
            pill_bg = "rgba(138, 180, 248, 0.16)"
        else:
            card_bg = "rgba(255, 255, 255, 0.98)"
            fg = "#1f1f1f"
            muted = "#5f6368"
            bdr = "rgba(68, 71, 70, 0.14)"
            groove = "rgba(68, 71, 70, 0.16)"
            accent = "#1a73e8"
            pill_bg = "#e8f0fe"

        self.setStyleSheet(
            f"""
            QFrame#BgCard {{
                background: {card_bg};
                border: 1px solid {bdr};
                border-radius: 12px;
            }}
            """
        )
        self.title_lbl.setStyleSheet(f"font-size: 13.5px; font-weight: 600; color: {fg}; background: transparent;")
        self.sub_lbl.setStyleSheet(f"font-size: 11.5px; color: {muted}; background: transparent;")
        self.op_lbl.setStyleSheet(f"font-size: 12px; color: {muted}; background: transparent;")
        self.col_lbl.setStyleSheet(f"font-size: 12px; color: {muted}; background: transparent;")
        self.opacity_val_lbl.setStyleSheet(
            f"""
            QLabel {{
                background: {pill_bg};
                color: {accent};
                border-radius: 9px;
                padding: 2px 9px;
                font-size: 12px;
                font-weight: 600;
                font-family: "Noto Sans Mono", monospace;
            }}
            """
        )
        self.slider.setStyleSheet(
            f"""
            QSlider::groove:horizontal {{
                height: 5px;
                background: {groove};
                border-radius: 2px;
            }}
            QSlider::sub-page:horizontal {{
                background: {accent};
                border-radius: 2px;
            }}
            QSlider::handle:horizontal {{
                background: {accent};
                border: 2px solid {card_bg};
                width: 14px;
                height: 14px;
                margin: -5px 0;
                border-radius: 8px;
            }}
            """
        )
        self._refresh_readout()


class SettingsPanel(QWidget):
    """Unified Settings view controlling theme, color, and opacity across all three panels."""

    themeChanged = Signal(bool)
    panelBackgroundChanged = Signal(QColor)

    def __init__(self, panel_bg_initial: QColor, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._dark = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 12, 18, 20)
        layout.setSpacing(12)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(8)
        self.header_label = QLabel("Settings", self)
        header_row.addWidget(self.header_label)
        header_row.addStretch(1)
        layout.addLayout(header_row)

        self.divider = QFrame(self)
        self.divider.setFixedHeight(1)
        layout.addWidget(self.divider)

        self.subtitle = QLabel(
            "Unified theme, color, and translucency applied identically across all three panels.",
            self,
        )
        self.subtitle.setWordWrap(True)
        layout.addWidget(self.subtitle)

        # Appearance (Light / Dark) card — unified across Columns 1, 2, and 3
        self.theme_card = QFrame(self)
        self.theme_card.setObjectName("BgCard")
        tc_layout = QVBoxLayout(self.theme_card)
        tc_layout.setContentsMargins(14, 12, 14, 12)
        tc_layout.setSpacing(10)

        tc_hdr = QHBoxLayout()
        tc_hdr.setContentsMargins(0, 0, 0, 0)
        tc_title_col = QVBoxLayout()
        tc_title_col.setContentsMargins(0, 0, 0, 0)
        tc_title_col.setSpacing(2)
        self.theme_title_lbl = QLabel("Appearance", self.theme_card)
        self.theme_sub_lbl = QLabel("Synchronizes Light/Dark mode across all three panels", self.theme_card)
        tc_title_col.addWidget(self.theme_title_lbl)
        tc_title_col.addWidget(self.theme_sub_lbl)
        tc_hdr.addLayout(tc_title_col, 1)
        tc_layout.addLayout(tc_hdr)

        tc_btns = QHBoxLayout()
        tc_btns.setContentsMargins(0, 0, 0, 0)
        tc_btns.setSpacing(8)

        self.light_btn = QPushButton("  Light", self.theme_card)
        self.light_btn.setCheckable(True)
        self.light_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.light_btn.setFixedHeight(32)
        self.light_btn.setIconSize(QSize(15, 15))
        self.light_btn.clicked.connect(lambda: self._select_theme(False))

        self.dark_btn = QPushButton("  Dark", self.theme_card)
        self.dark_btn.setCheckable(True)
        self.dark_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dark_btn.setFixedHeight(32)
        self.dark_btn.setIconSize(QSize(15, 15))
        self.dark_btn.clicked.connect(lambda: self._select_theme(True))

        tc_btns.addWidget(self.light_btn, 1)
        tc_btns.addWidget(self.dark_btn, 1)
        tc_layout.addLayout(tc_btns)
        layout.addWidget(self.theme_card)

        # Single unified background controller for all three panels
        self.panel_bg_ctrl = _ColumnBgControl(
            "Unified Panel Background",
            "Shared color and opacity for Sidebar, Views, and 3D Avatar",
            panel_bg_initial,
            self,
        )
        self.panel_bg_ctrl.changed.connect(self.panelBackgroundChanged.emit)
        layout.addWidget(self.panel_bg_ctrl)

        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(0, 4, 0, 0)
        footer_row.addStretch(1)
        self.reset_btn = QPushButton("Reset to Defaults", self)
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.clicked.connect(self._reset_defaults)
        footer_row.addWidget(self.reset_btn)
        layout.addLayout(footer_row)

        layout.addStretch(1)
        self.set_dark_theme(False)

    def _select_theme(self, dark: bool) -> None:
        if dark == self._dark:
            self.light_btn.setChecked(not dark)
            self.dark_btn.setChecked(dark)
            return
        self.themeChanged.emit(dark)

    def _reset_defaults(self) -> None:
        if self._dark:
            self.themeChanged.emit(False)
        self.panel_bg_ctrl.set_color(QColor(*LIGHT_PANEL_RGBA), emit=True)

    def set_panel_bg(self, color: QColor) -> None:
        self.panel_bg_ctrl.set_color(color, emit=False)

    def set_dark_theme(self, dark: bool) -> None:
        self._dark = dark
        self.light_btn.blockSignals(True)
        self.dark_btn.blockSignals(True)
        self.light_btn.setChecked(not dark)
        self.dark_btn.setChecked(dark)
        self.light_btn.blockSignals(False)
        self.dark_btn.blockSignals(False)

        if dark:
            root_bg = "rgba(19, 19, 20, 0.96)"
            card_bg = "rgba(30, 31, 32, 0.98)"
            fg = "#e3e3e3"
            muted = "#9aa0a6"
            bdr = "rgba(232, 234, 237, 0.16)"
            div = "rgba(232, 234, 237, 0.12)"
            ctrl_bg = "rgba(30, 31, 32, 0.96)"
            hover_bg = "rgba(232, 234, 237, 0.10)"
            accent = "#8ab4f8"
            active_bg = "rgba(138, 180, 248, 0.18)"
            light_icon_col = QColor(154, 160, 166)
            dark_icon_col = QColor(138, 180, 248)
        else:
            root_bg = "rgba(248, 250, 253, 0.96)"
            card_bg = "rgba(255, 255, 255, 0.98)"
            fg = "#1f1f1f"
            muted = "#5f6368"
            bdr = "rgba(68, 71, 70, 0.16)"
            div = "rgba(68, 71, 70, 0.14)"
            ctrl_bg = "rgba(255, 255, 255, 0.96)"
            hover_bg = "rgba(68, 71, 70, 0.08)"
            accent = "#1a73e8"
            active_bg = "#e8f0fe"
            light_icon_col = QColor(26, 115, 232)
            dark_icon_col = QColor(95, 99, 104)

        self.light_btn.setIcon(_make_view_icon("sun", light_icon_col))
        self.dark_btn.setIcon(_make_view_icon("moon", dark_icon_col))

        self.setStyleSheet(
            f"""
            QWidget#SettingsRoot {{
                background: {root_bg};
                color: {fg};
                font-family: "Noto Sans", "Inter", sans-serif;
            }}
            """
        )
        self.header_label.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {fg};")
        self.divider.setStyleSheet(f"background: {div}; border: none;")
        self.subtitle.setStyleSheet(f"font-size: 12.5px; color: {muted};")
        self.theme_card.setStyleSheet(
            f"""
            QFrame#BgCard {{
                background: {card_bg};
                border: 1px solid {bdr};
                border-radius: 12px;
            }}
            """
        )
        self.theme_title_lbl.setStyleSheet(f"font-size: 13.5px; font-weight: 600; color: {fg}; background: transparent;")
        self.theme_sub_lbl.setStyleSheet(f"font-size: 11.5px; color: {muted}; background: transparent;")

        seg_qss = f"""
            QPushButton {{
                border: 1px solid {bdr};
                border-radius: 8px;
                background: {ctrl_bg};
                color: {muted};
                font-size: 12.5px;
                font-weight: 500;
                padding: 0 10px;
            }}
            QPushButton:hover {{
                background: {hover_bg};
                color: {fg};
            }}
            QPushButton:checked {{
                background: {active_bg};
                color: {accent};
                border: 1.5px solid {accent};
                font-weight: 600;
            }}
        """
        self.light_btn.setStyleSheet(seg_qss)
        self.dark_btn.setStyleSheet(seg_qss)

        self.reset_btn.setStyleSheet(
            f"""
            QPushButton {{
                border: 1px solid {bdr};
                border-radius: 8px;
                background: {ctrl_bg};
                color: {muted};
                padding: 5px 12px;
                font-size: 12px;
            }}
            QPushButton:hover {{ background: {hover_bg}; color: {fg}; }}
            """
        )
        self.panel_bg_ctrl.set_dark_theme(dark)

class _Spring1D:
    """Analytical Material 3 Expressive 1D damped harmonic oscillator (0.0 -> 1.0).

    - Underdamped (damping_ratio < 1.0): Spatial spring — overshoots slightly and settles organically.
    - Critically damped (damping_ratio >= 1.0): Effects spring — smooth transition with zero overshoot.
    """

    def __init__(self, stiffness: float, damping_ratio: float) -> None:
        self.stiffness = max(1.0, float(stiffness))
        self.damping_ratio = max(0.2, float(damping_ratio))
        self._omega0 = math.sqrt(self.stiffness)

    def evaluate(self, elapsed_s: float) -> tuple[float, float]:
        """Return (position, velocity) for target=1.0 starting from pos=0.0, vel=0.0."""
        t = max(0.0, float(elapsed_s))
        w0 = self._omega0
        z = self.damping_ratio

        if z < 1.0:
            # Underdamped spatial spring
            wd = w0 * math.sqrt(1.0 - z * z)
            decay = math.exp(-z * w0 * t)
            cos_v = math.cos(wd * t)
            sin_v = math.sin(wd * t)
            disp = -decay * (cos_v + (z * w0 / wd) * sin_v)
            vel = decay * (w0 * w0 / wd) * sin_v
            return 1.0 + disp, vel

        # Critically damped effects spring (z == 1.0, zero overshoot)
        decay = math.exp(-w0 * t)
        disp = -decay * (1.0 + w0 * t)
        vel = decay * (w0 * w0 * t)
        return max(0.0, min(1.0, 1.0 + disp)), vel

    def is_settled(self, pos: float, vel: float) -> bool:
        return abs(1.0 - pos) < 0.0012 and abs(vel) < 0.005


class ContainerTransformOverlay(QWidget):
    """MaterialContainerTransform + Material 3 Expressive dual-spring overlay.

    - Spatial spring (underdamped): drives position, size, corner radius, and elastic content scale
      with an organic slight overshoot and settle.
    - Effects spring (critically damped, damping=1.0): drives opacity cross-fades, surface color,
      and edge rim glow smoothly with zero overshoot.
    """

    def __init__(
        self,
        parent: QWidget,
        bounds: QRect,
        start_rect: QRectF,
        end_rect: QRectF,
        start_radius: float,
        end_radius: float,
        start_color: QColor,
        end_color: QColor,
        pill_pixmap: QPixmap | None,
        panel_pixmap: QPixmap | None,
        opening: bool,
        outgoing_rect: QRectF | None = None,
        outgoing_pixmap: QPixmap | None = None,
    ) -> None:
        super().__init__(parent)
        self.setGeometry(bounds)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet("background: transparent;")

        self._start_rect = start_rect
        self._end_rect = end_rect
        self._start_radius = start_radius
        self._end_radius = end_radius
        self._start_color = start_color
        self._end_color = end_color
        self._pill_pixmap = pill_pixmap
        self._panel_pixmap = panel_pixmap
        self._opening = opening
        self._outgoing_rect = outgoing_rect
        self._outgoing_pixmap = outgoing_pixmap

        self._t_spatial = 0.0
        self._t_effects = 0.0

    def set_spring_state(self, t_spatial: float, t_effects: float) -> None:
        self._t_spatial = float(t_spatial)
        self._t_effects = max(0.0, min(1.0, float(t_effects)))
        self.update()

    @staticmethod
    def _lerp(a: float, b: float, t: float) -> float:
        return a + (b - a) * t

    @staticmethod
    def _lerp_color(c0: QColor, c1: QColor, t: float) -> QColor:
        tc = max(0.0, min(1.0, t))
        return QColor(
            int(round(c0.red() + (c1.red() - c0.red()) * tc)),
            int(round(c0.green() + (c1.green() - c0.green()) * tc)),
            int(round(c0.blue() + (c1.blue() - c0.blue()) * tc)),
            int(round(c0.alpha() + (c1.alpha() - c0.alpha()) * tc)),
        )

    def paintEvent(self, _event) -> None:
        ts = self._t_spatial   # Spatial spring (can overshoot > 1.0 slightly)
        te = self._t_effects   # Effects spring (strictly 0.0 .. 1.0, zero overshoot)

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # 1. Effects spring: quickly fade out outgoing view underneath with zero overshoot
        if (
            self._outgoing_pixmap is not None
            and not self._outgoing_pixmap.isNull()
            and self._outgoing_rect is not None
            and te < 0.45
        ):
            out_alpha = max(0.0, 1.0 - (te / 0.45))
            p.save()
            p.setOpacity(out_alpha)
            p.drawPixmap(self._outgoing_rect.toRect(), self._outgoing_pixmap)
            p.restore()

        # 2. Spatial spring: morph container bounds & corner radius with organic overshoot
        raw_x = self._lerp(self._start_rect.x(), self._end_rect.x(), ts)
        raw_y = self._lerp(self._start_rect.y(), self._end_rect.y(), ts)
        raw_w = max(8.0, self._lerp(self._start_rect.width(), self._end_rect.width(), ts))
        raw_h = max(8.0, self._lerp(self._start_rect.height(), self._end_rect.height(), ts))

        # Keep the morphed box inside Columns 1+2 and the 7/8 IMAX band while preserving
        # a visible inward/elastic overshoot settle on the leading edge and content scale.
        bw, bh = float(self.width()), float(self.height())
        if self._opening and ts > 1.0:
            overshoot = ts - 1.0
            # Subtle elastic pull on left/vertical edges so overshoot is clearly visible
            # without bleeding into the IMAX bars or Column 3 Vulkan viewport.
            inset_x = min(14.0, overshoot * 240.0)
            inset_y = min(10.0, overshoot * 160.0)
            cur_rect = QRectF(
                self._end_rect.x() + inset_x,
                self._end_rect.y() + inset_y,
                max(8.0, self._end_rect.width() - inset_x),
                max(8.0, self._end_rect.height() - 2.0 * inset_y),
            )
            content_scale = 1.0 + overshoot * 0.35
        else:
            clamped_x = max(0.0, min(raw_x, bw - 8.0))
            clamped_y = max(0.0, min(raw_y, bh - 8.0))
            clamped_w = min(raw_w, bw - clamped_x)
            clamped_h = min(raw_h, bh - clamped_y)
            cur_rect = QRectF(clamped_x, clamped_y, max(8.0, clamped_w), max(8.0, clamped_h))
            content_scale = 1.0

        cur_radius = max(0.0, self._lerp(self._start_radius, self._end_radius, ts))
        # Effects spring: smooth zero-overshoot surface color
        cur_color = self._lerp_color(self._start_color, self._end_color, te)

        clip_path = QPainterPath()
        clip_path.addRoundedRect(cur_rect, cur_radius, cur_radius)

        p.save()
        p.setClipPath(clip_path)
        p.fillRect(cur_rect, cur_color)

        # 3. Effects spring: cross-fade pill <-> panel opacity with zero overshoot
        if self._opening:
            pill_alpha = max(0.0, 1.0 - (te / 0.35)) if te < 0.35 else 0.0
            panel_alpha = max(0.0, min(1.0, (te - 0.16) / 0.74))
        else:
            panel_alpha = max(0.0, 1.0 - (te / 0.62)) if te < 0.62 else 0.0
            pill_alpha = max(0.0, min(1.0, (te - 0.48) / 0.52))

        if (
            self._panel_pixmap is not None
            and not self._panel_pixmap.isNull()
            and panel_alpha > 0.005
        ):
            pm = self._panel_pixmap
            base_scale = cur_rect.width() / max(1.0, float(pm.width()))
            draw_w = cur_rect.width() * content_scale
            draw_h = pm.height() * base_scale * content_scale
            dx = cur_rect.x() - (draw_w - cur_rect.width()) * 0.5
            dy = cur_rect.y() - (draw_h - cur_rect.height()) * 0.15
            target = QRectF(dx, dy, draw_w, draw_h)
            p.save()
            p.setOpacity(panel_alpha)
            p.drawPixmap(target, pm, QRectF(0, 0, pm.width(), pm.height()))
            p.restore()

        if (
            self._pill_pixmap is not None
            and not self._pill_pixmap.isNull()
            and pill_alpha > 0.005
        ):
            pm = self._pill_pixmap
            pill_target = QRectF(cur_rect.x(), cur_rect.y(), pm.width(), pm.height())
            p.save()
            p.setOpacity(pill_alpha)
            p.drawPixmap(pill_target, pm, QRectF(0, 0, pm.width(), pm.height()))
            p.restore()

        p.restore()

        # 4. Effects spring: subtle luminous rim glow peaking mid-flight, zero overshoot
        rim_alpha = int(round(math.sin(te * math.pi) * 145))
        if rim_alpha > 2:
            p.setPen(QPen(QColor(255, 255, 255, rim_alpha), 1.25))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(clip_path)

        p.end()

class LoadIndicator:
    """Start-up spinner and progress bar, drawn in the left of the top black IMAX bar while the dashboard loads:
    the chat page, the avatar GLB (read on a background thread), the renderer (Vulkan, after the GLB) and the
    broker (reachable or not). Stages run side by side; the bar creeps within a running stage and jumps when it
    ends. When all are done it says "Ready" and fades out; a stage that failed is named in amber a little longer."""

    STAGES = (("page", "Loading chat", 0.10), ("model", "Reading avatar", 0.35),
              ("gpu", "Starting renderer", 0.15), ("broker", "Reaching broker", 0.10),
              ("voice", "Loading voice", 0.30))
    HOLD_S, HOLD_FAILED_S, FADE_S = 1.1, 5.0, 0.7

    def __init__(self) -> None:
        now = time.monotonic()
        self.state = {k: None for k, _, _ in self.STAGES}      # None: running, True: done, False: failed
        self.start = {k: now for k, _, _ in self.STAGES}
        self.start["gpu"] = None                                # starts when the GLB is read
        self.notes = []
        self.shown = 0.0
        self.alpha = 1.0
        self.finished_at = None
        self._last = now

    def done(self, key: str, ok: bool = True, note: str = "") -> None:
        if self.state.get(key, 0) is None:
            self.state[key] = bool(ok)
            if not ok and note:
                self.notes.append(note)
            if key == "model":
                if ok:
                    self.start["gpu"] = time.monotonic()
                else:
                    self.state["gpu"] = False

    def _target(self, now: float) -> float:
        total = 0.0
        for key, _, weight in self.STAGES:
            if self.state[key] is not None:
                total += weight
            elif self.start[key] is not None:
                total += weight * 0.9 * (1.0 - math.exp(-(now - self.start[key]) / 1.6))
        return total

    def label(self) -> str:
        if self.finished_at is not None or all(v is not None for v in self.state.values()):
            return "; ".join(self.notes) if self.notes else "Ready"
        for key, text, _ in self.STAGES:
            if self.state[key] is None and self.start[key] is not None:
                return text
        return "Loading"

    def tick(self, now: float) -> bool:
        """Advances the bar and the fade; False once it has faded out."""
        dt, self._last = min(0.1, now - self._last), now
        self.shown += (self._target(now) - self.shown) * min(1.0, dt * 7.0)
        if self.finished_at is None and all(v is not None for v in self.state.values()) and self.shown > 0.985:
            self.finished_at, self.shown = now, 1.0
        if self.finished_at is not None:
            hold = self.HOLD_FAILED_S if self.notes else self.HOLD_S
            self.alpha = max(0.0, 1.0 - max(0.0, now - self.finished_at - hold) / self.FADE_S)
        return self.alpha > 0.0

    def rect(self, bar_y: int, bar_h: int, scale: float) -> QRect:
        return QRect(0, bar_y, round(330 * scale), bar_h)

    def paint(self, p: QPainter, bar_y: int, bar_h: int, scale: float, now: float) -> None:
        if self.alpha <= 0.0 or bar_h < 12:
            return
        p.save()
        p.setOpacity(self.alpha)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cy = bar_y + bar_h / 2.0
        d = max(12.0, min(22.0 * scale, bar_h * 0.46))
        x0 = 18.0 * scale
        ring = QRectF(x0, cy - d / 2.0, d, d)
        width = max(2.0, d * 0.13)
        failed = bool(self.notes)
        head = QColor(255, 200, 90) if failed else QColor(138, 180, 248)
        tail = QColor(255, 140, 60) if failed else QColor(161, 66, 244)

        # spinner: a faint track, and a comet arc (violet tail to blue head) that spins and breathes
        p.setPen(QPen(QColor(255, 255, 255, 26), width))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(ring)
        if self.finished_at is None:
            start = -(now * 360.0 * 1.15) % 360.0
            span = 70.0 + 200.0 * (0.5 + 0.5 * math.sin(now * 2.4))
            grad = QConicalGradient(ring.center(), start)
            t_end = span / 360.0
            c0 = QColor(tail)
            c0.setAlpha(0)
            c1 = QColor(tail)
            c1.setAlpha(210)
            grad.setColorAt(0.0, c0)
            grad.setColorAt(t_end * 0.55, c1)
            grad.setColorAt(t_end, head)
            grad.setColorAt(min(1.0, t_end + 0.002), QColor(0, 0, 0, 0))
            glow = QColor(head)
            glow.setAlpha(40)
            p.setPen(QPen(glow, width * 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(ring, int(start * 16), int(span * 16))
            p.setPen(QPen(QBrush(grad), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(ring, int(start * 16), int(span * 16))
        else:
            done = QColor(255, 190, 80) if failed else QColor(129, 201, 149)
            p.setPen(QPen(done, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawEllipse(ring)
            c = ring.center()
            k = d * 0.22
            if failed:
                p.drawLine(QPointF(c.x(), c.y() - k * 1.1), QPointF(c.x(), c.y() + k * 0.3))
                p.drawPoint(QPointF(c.x(), c.y() + k * 1.1))
            else:
                path = QPainterPath(QPointF(c.x() - k, c.y()))
                path.lineTo(QPointF(c.x() - k * 0.25, c.y() + k * 0.8))
                path.lineTo(QPointF(c.x() + k * 1.1, c.y() - k * 0.75))
                p.drawPath(path)

        # label and percentage above a thin bar with a moving sheen
        tx = x0 + d + 12.0 * scale
        bar_w = 190.0 * scale
        font = QFont("Noto Sans")
        font.setPixelSize(max(9, round(11 * scale)))
        font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 104)
        p.setFont(font)
        fm = QFontMetrics(font)
        line_h = fm.height()
        bar_h_px = max(2.0, 3.0 * scale)
        gap = 5.0 * scale
        top = cy - (line_h + gap + bar_h_px) / 2.0
        p.setPen(QColor(255, 214, 140) if failed and self.finished_at is not None else QColor(226, 230, 238))
        label = self.label() + ("" if self.finished_at is not None else "…")
        p.drawText(QRectF(tx, top, bar_w - 40 * scale, line_h),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), label)
        p.setPen(QColor(154, 160, 166))
        p.drawText(QRectF(tx, top, bar_w, line_h), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                   f"{round(self.shown * 100)}%")
        by = top + line_h + gap
        track = QRectF(tx, by, bar_w, bar_h_px)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 30))
        p.drawRoundedRect(track, bar_h_px / 2, bar_h_px / 2)
        fill = QRectF(tx, by, max(bar_h_px, bar_w * self.shown), bar_h_px)
        lg = QLinearGradient(track.topLeft(), track.topRight())
        lg.setColorAt(0.0, tail)
        lg.setColorAt(0.6, head)
        lg.setColorAt(1.0, QColor(178, 235, 242) if not failed else QColor(255, 230, 170))
        p.setBrush(QBrush(lg))
        p.drawRoundedRect(fill, bar_h_px / 2, bar_h_px / 2)
        if self.finished_at is None:
            sw = 46.0 * scale
            sx = tx - sw + ((now * 0.9) % 1.0) * (fill.width() + sw)
            sheen = QLinearGradient(QPointF(sx, by), QPointF(sx + sw, by))
            sheen.setColorAt(0.0, QColor(255, 255, 255, 0))
            sheen.setColorAt(0.5, QColor(255, 255, 255, 150))
            sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.save()
            p.setClipRect(fill)
            p.setBrush(QBrush(sheen))
            p.drawRoundedRect(fill, bar_h_px / 2, bar_h_px / 2)
            p.restore()
        p.restore()


class OverlayWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(TITLE)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.resize(*RESTORED_SIZE)

        self.active_tab = None
        self.hovered_tab = None
        self.hovered_btn = None
        self.pressed_btn = None
        self._tab_anim = None
        self._morph_overlay = None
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
        self.chat_view.loadFinished.connect(
            lambda ok: ok and (
                self.set_assistant_name(self.assistant_name),
                self.chat_page.runJavaScript(
                    f"window.setTheme && window.setTheme({'true' if self.dark_theme else 'false'});"
                ),
            )
        )
        self.chat_view.renderProcessTerminated.connect(self._on_chat_renderer_terminated)
        self.chat_view.setHtml(CHAT_HTML, QUrl("https://localhost/"))
        self.voice_out = VoiceOut() if CHAT_CONFIG["tts"] else None
        self.chat = BrokerChat(self.chat_page, lambda: self.assistant_name, self.voice_out)
        self.chat_page.promptSubmitted.connect(self.chat.submit)
        self.speech_in = SpeechIn(self.chat_page, self.chat)
        self.chat_page.micToggled.connect(self.speech_in.set_on)

        # Split Filesystem + Drag-and-Drop panel for the Filesystem tab
        self.fs_panel = FilesystemPanel(self.center_stage)
        self.fs_panel.hide()
        self.fs_panel.drop_tree.pathsAdded.connect(self.chat.share)
        self.fs_panel.drop_tree.pathsRemoved.connect(self.chat.forget)

        # Instruction Sets panel for the Instruction Sets tab
        self.instructions_panel = InstructionSetsPanel(self.center_stage)
        self.instructions_panel.hide()

        # Unified background color & opacity shared across all three panels
        self.dark_theme = False
        self.panel_bg = QColor(*LIGHT_PANEL_RGBA)
        self._wire_on = False          # switch state (target)
        self._loaded_instructions: dict | None = None
        self._settings_save_timer = QTimer(self)
        self._settings_save_timer.setSingleShot(True)
        self._settings_save_timer.setInterval(150)
        self._settings_save_timer.timeout.connect(self._save_settings)
        loaded_from_disk = self._load_settings()

        # Settings panel for the Settings tab
        self.settings_panel = SettingsPanel(self.panel_bg, self.center_stage)
        self.settings_panel.hide()

        self.tab_panels = [
            self.chat_view,
            self.fs_panel,
            self.instructions_panel,
            self.settings_panel,
        ]
        self.settings_panel.themeChanged.connect(self._set_dark_theme)
        self.settings_panel.panelBackgroundChanged.connect(self._on_panel_bg_changed)
        if self._loaded_instructions is not None:
            self.instructions_panel.load_state(self._loaded_instructions)
        self.instructions_panel.instructionsChanged.connect(self._schedule_save_settings)

        # Apply loaded theme across all panels (WebView also syncs in loadFinished)
        self.fs_panel.set_dark_theme(self.dark_theme)
        self.instructions_panel.set_dark_theme(self.dark_theme)
        self.settings_panel.set_dark_theme(self.dark_theme)
        if not loaded_from_disk:
            self._save_settings()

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
        self._wire_mix = 1.0 if self._wire_on else 0.0  # 0 textured .. 1 wireframe
        self._knob = 1.0 if self._wire_on else 0.0      # switch knob position 0..1
        self._wire_image = None
        self._toggle_hover = False
        self._anim_last = None
        self._zoom = 1.0               # current camera zoom (eases toward _zoom_goal)
        self._zoom_goal = 1.0
        self._zoom_hover = None        # "in" / "out" while the pointer is over a zoom button
        self._zoom_pressed = None
        self.animator = None
        self._face_speech = None       # facekit: {"id", "t0"} of the utterance playing
        try:
            from meshy_animation import MeshyAnimator
            if USE_FACEKIT:
                import facekit
                from facekit import Face
                self.meshy = Face(MESHY_MODEL_PATH)        # same render()/zoom/failed/_ready/close() as below
                self.meshy.listeners.append(self._on_face_event)
                print(f"[meshy] facekit Face from {os.path.dirname(facekit.__file__)}", flush=True)
            else:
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

        # Start-up spinner + progress bar in the top black bar (see LoadIndicator)
        self._loader = LoadIndicator()
        self.chat_view.loadFinished.connect(lambda ok: self._loader.done("page", ok, "Chat page failed"))
        if self.meshy is None:
            self._loader.done("model", False, "Avatar unavailable")
        if not CHAT_CONFIG["pyro_host"]:
            self._loader.done("broker", True)
        else:
            threading.Thread(target=self._probe_broker, name="broker-probe", daemon=True).start()
        if self.voice_out is None:
            self._loader.done("voice", True)
        else:
            QTimer.singleShot(0, self._load_voice_out)
        self._loader_timer = QTimer(self)
        self._loader_timer.setInterval(16)
        self._loader_timer.timeout.connect(self._tick_loader)
        self._loader_timer.start()

    def _probe_broker(self) -> None:
        """Start-up: is the broker there? (Only tells the load indicator; the chat connects on its own.)"""
        try:
            import Pyro5.api
            with Pyro5.api.Proxy(CHAT_CONFIG["pyro_host"]) as proxy:
                proxy._pyroTimeout = 6
                proxy._pyroBind()
            self._loader.done("broker", True)
        except Exception as exc:            # noqa: BLE001
            print(f"[chat] broker not reachable at start-up: {exc!r}", file=sys.stderr, flush=True)
            self._loader.done("broker", False, "Broker unreachable")

    def _load_voice_out(self) -> None:
        """Speech out: _shell here on the main thread (it sets signal handlers), then Pocket-TTS on a thread."""
        try:
            import_keeping_signals("_shell")
        except Exception as exc:            # noqa: BLE001
            print(f"[voice] unavailable: {exc!r}", file=sys.stderr, flush=True)
            self._loader.done("voice", False, "Voice unavailable")
            return
        name = self.assistant_name

        def load() -> None:
            try:
                self.voice_out.load(name, lambda spoken: self.chat._client().interrupt(spoken))
                self._loader.done("voice", True)
            except Exception as exc:        # noqa: BLE001  text only, as before
                print(f"[voice] unavailable, replies are text only: {exc!r}", file=sys.stderr, flush=True)
                self._loader.done("voice", False, "Voice unavailable")

        threading.Thread(target=load, name="voice-load", daemon=True).start()

    def _tick_loader(self) -> None:
        ld = self._loader
        m = self.meshy
        if m is not None:
            r = getattr(m, "r", m)                 # facekit Face keeps its renderer in .r
            if m.failed:
                ld.done("model", False, "Avatar unavailable")
                ld.done("gpu", False, "Renderer failed")
            elif getattr(r, "_model", None) is not None or m._ready:
                ld.done("model", True)
            if m._ready:
                ld.done("gpu", True)
        bar_h, _, _ = self._imax_band()
        area = ld.rect(TITLEBAR_HEIGHT, bar_h, self._mid_scale())
        if not ld.tick(time.monotonic()):
            self._loader_timer.stop()
            self._loader = None
        self.update(area)

    def _model_column_rect(self) -> QRect:
        """Column 3: right of the center separator, full height of the 7/8 band."""
        w = self.width()
        _, mid_y, mid_h = self._imax_band()
        x = (w + SEPARATOR_WIDTH) // 2
        return QRect(x, mid_y, max(0, w - x), mid_h)

    def _replay_button_rect(self) -> QRect:
        """Round replay button inside the bottom black IMAX bar, aligned toward the right edge."""
        bar_h, _, _ = self._imax_band()
        if bar_h <= 0:
            return QRect()
        size = max(24, min(int(round(34 * self._mid_scale())), max(24, bar_h - 12)))
        margin_r = max(14, int(round(20 * self._mid_scale())))
        x = self.width() - margin_r - size
        y = self.height() - bar_h + (bar_h - size) // 2
        return QRect(x, y, size, size)

    def _caption_rect(self) -> QRect:
        """Caption strip: cleanly anchored near the bottom of Column 3 beneath the rendered head."""
        col = self._model_column_rect()
        h = int(round(CAPTION_HEIGHT * self._mid_scale()))
        margin_b = max(10, int(round(14 * self._mid_scale())))
        return QRect(col.x() + 12, col.bottom() - margin_b - h + 1, max(0, col.width() - 24), h)

    def _model_render_rect(self) -> QRect:
        """Part of Column 3 the model is rendered into: everything above the caption strip."""
        col = self._model_column_rect()
        cap = self._caption_rect()
        return QRect(col.x(), col.y(), col.width(), max(0, cap.y() - col.y() - 4))

    def _voice(self):
        """The playing voice's clock (.elapsed in seconds), or None: the animator's player, or with facekit
        the Face's utterance."""
        if USE_FACEKIT:
            utt = getattr(self.meshy, "_utt", None)
            return utt if utt is not None and self._face_speech is not None else None
        return self.animator.voice if self.animator is not None else None

    def _draw_captions(self, p: QPainter) -> None:
        """Closed-caption style: one phrase at a time, words revealed as they are heard.

        A phrase ends at a pause (>= CAPTION_PAUSE_S) or a sentence end; the moment the next phrase
        starts, the previous text is cleared. A phrase too long for one line is shown a line at a
        time, clearing the earlier line in the same way."""
        caps, rect = self._captions, self._caption_rect()
        if caps is None or not caps.words or rect.width() <= 0:
            return
        voice = self._voice()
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
            lum = 0.299 * self.panel_bg.red() + 0.587 * self.panel_bg.green() + 0.114 * self.panel_bg.blue()
            use_light_ink = self.dark_theme or self.panel_bg.alpha() < 110 or lum < 140
            shadow_col = QColor(0, 0, 0, 145) if use_light_ink else QColor(255, 255, 255, 160)
            text_col = (
                (QColor(140, 232, 255, 255) if is_current else QColor(255, 255, 255, 240))
                if use_light_ink
                else (QColor(26, 115, 232, 255) if is_current else QColor(31, 31, 31, 240))
            )
            p.setPen(shadow_col)
            p.drawText(QPointF(x + 1, y + 1), word)
            p.setPen(text_col)
            p.drawText(QPointF(x, y), word)
            x += fm_cur.horizontalAdvance(word) + space
        p.restore()

    def _wire_toggle_available(self) -> bool:
        return self.meshy is not None and not self.meshy.failed and self.meshy.wire_supported

    def _wire_toggle_rect(self) -> QRect:
        """Web-style switch inside the bottom black IMAX bar, immediately left of the Replay button."""
        bar_h, _, _ = self._imax_band()
        if bar_h <= 0:
            return QRect()
        s = self._mid_scale()
        w = int(round(40 * s))
        h = min(int(round(22 * s)), max(18, bar_h - 14))
        gap = max(14, int(round(18 * s)))
        replay = self._replay_button_rect()
        x = replay.x() - gap - w
        y = self.height() - bar_h + (bar_h - h) // 2
        return QRect(x, y, w, h)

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

    def _zoom_available(self) -> bool:
        return self.meshy is not None and not self.meshy.failed

    def _zoom_button_rects(self) -> dict[str, QRect]:
        """Zoom in (+) and zoom out (-) buttons in the bottom black bar, left of the Wireframe switch."""
        bar_h, _, _ = self._imax_band()
        if bar_h <= 0:
            return {}
        s = self._mid_scale()
        size = max(20, min(int(round(28 * s)), max(20, bar_h - 14)))
        gap = max(8, int(round(10 * s)))
        right = (self._wire_toggle_hit().x() if self._wire_toggle_available()
                 else self._replay_button_rect().x()) - max(16, int(round(22 * s)))
        y = self.height() - bar_h + (bar_h - size) // 2
        out_rect = QRect(right - size, y, size, size)
        return {"in": QRect(out_rect.x() - gap - size, y, size, size), "out": out_rect}

    def _zoom_hit(self, pos) -> str | None:
        if not self._zoom_available():
            return None
        return next((k for k, r in self._zoom_button_rects().items() if r.contains(pos)), None)

    def _zoom_by(self, factor: float) -> None:
        self._zoom_goal = max(ZOOM_MIN, min(ZOOM_MAX, self._zoom_goal * factor))
        for r in self._zoom_button_rects().values():
            self.update(r)

    def _draw_zoom_buttons(self, p: QPainter) -> None:
        if not self._zoom_available():
            return
        p.save()
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for kind, rect in self._zoom_button_rects().items():
            r = QRectF(rect)
            at_limit = (self._zoom_goal >= ZOOM_MAX - 1e-6) if kind == "in" else (self._zoom_goal <= ZOOM_MIN + 1e-6)
            alpha = 90 if at_limit else (255 if self._zoom_hover == kind or self._zoom_pressed == kind else 215)
            white = QColor(255, 255, 255, alpha)
            size = r.width()
            ring = max(1.6, size * 0.075)                               # thick white ring (white version of the icon)
            p.setBrush(QColor(255, 255, 255, 40) if self._zoom_pressed == kind and not at_limit else Qt.BrushStyle.NoBrush)
            p.setPen(QPen(white, ring))
            p.drawEllipse(r.adjusted(ring / 2, ring / 2, -ring / 2, -ring / 2))
            p.setPen(QPen(white, max(1.8, size * 0.085), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            c, arm = r.center(), size * 0.23
            p.drawLine(QPointF(c.x() - arm, c.y()), QPointF(c.x() + arm, c.y()))
            if kind == "in":
                p.drawLine(QPointF(c.x(), c.y() - arm), QPointF(c.x(), c.y() + arm))
        p.restore()

    def _set_wireframe(self, on: bool) -> None:
        self._wire_on = bool(on)
        self._anim_last = __import__("time").monotonic()
        self._schedule_save_settings()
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
        if USE_FACEKIT:
            descriptor, audio = self._last_voice
            self.speak_descriptor(descriptor, audio, chat=False)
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
        if self._zoom != self._zoom_goal:                          # smooth zoom (log space, per frame)
            k = 1.0 - math.exp(-(MESHY_FRAME_MS / 1000.0) / ZOOM_EASE_S)
            z = math.exp(math.log(self._zoom) + (math.log(self._zoom_goal) - math.log(self._zoom)) * k)
            self._zoom = self._zoom_goal if abs(z - self._zoom_goal) < 1e-3 else z
        self.meshy.zoom = self._zoom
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
            voice = self._voice()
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
        if USE_FACEKIT:
            descriptor = {}
            if text:
                descriptor["text"] = text
            if captions is not None and captions.words:          # replay: the words are already timed
                descriptor["words"] = [[a, b, w] for a, b, w in captions.words]
            if isinstance(source, (bytes, bytearray, memoryview)) and bytes(source[:4]) != b"RIFF":
                descriptor["audio"] = {"format": "pcm", "sample_rate": sample_rate, "channels": channels,
                                       "sample_width": sample_width}
            return self.speak_descriptor(descriptor, source, chat=chat)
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

    def speak_descriptor(self, descriptor=None, audio=None, chat: bool = True) -> bool:
        """facekit only: speak with a speech descriptor (dict, JSON string or .json path; see
        facekit/speech.py) and audio as a path or bytes. Captions and the chat words come from the
        descriptor's or Whisper's word times. Returns False if it could not start."""
        if not USE_FACEKIT or self.meshy is None:
            print("[voice] ERROR: speak_descriptor needs --facekit", file=sys.stderr, flush=True)
            return False
        self._voice_to_chat = chat
        try:
            uid = self.meshy.speak(descriptor, audio)
        except Exception as exc:
            print(f"[voice] ERROR: cannot speak: {exc!r}", file=sys.stderr, flush=True)
            return False
        self._last_voice = (descriptor, audio)
        print(f"[voice] utterance {uid} queued (facekit)", flush=True)
        return True

    def _on_face_event(self, ev: dict) -> None:
        """facekit speech events (Qt thread, from Face.render): captions, the chat stream, the done log."""
        from meshy_animation import Captions
        kind = ev["type"]
        if kind == "speech_start":
            words = [(w["start"], w["end"], w["word"]) for w in ev.get("words", [])]
            captions = Captions(words, ev.get("source") or "facekit") if words else None
            self._captions, self._caption_clear_at, self._caption_idx = captions, None, None
            self._face_speech = {"id": ev["id"], "t0": time.monotonic()}
            self._end_chat_reply()
            if captions is not None and captions.words and getattr(self, "_voice_to_chat", True):
                self._chat_reply_seq += 1
                self._chat_reply = {"id": self._chat_reply_seq, "words": [w for _, _, w in captions.words], "sent": 0}
                self.chat_page.runJavaScript(f"window.beginSpokenReply({self._chat_reply_seq});")
            if captions is not None:
                print(f"[voice] captions ({captions.source}): {captions.text}", flush=True)
            print(f"[voice] speaking (facekit {ev['id']}): {ev['duration']:.2f} s, timing from {ev.get('source')}, "
                  f"audio={'on' if ev.get('audio') else 'off'}", flush=True)
        elif kind == "speech_end":
            if self._face_speech is None or self._face_speech["id"] != ev["id"]:
                return                                       # a queued utterance that never started
            wall = time.monotonic() - self._face_speech["t0"]
            self._face_speech = None
            self._end_chat_reply()
            closed = ev.get("mbp_closed") or []
            print(f"[voice] done (facekit {ev['id']}, {ev['reason']}): played {ev.get('played', 0):.2f} s in "
                  f"{wall:.2f} s; MBP closed frames {closed}", flush=True)
            if getattr(self, "exit_after_speech", False):
                QTimer.singleShot(int(IDLE_CHECK_S * 1000), self.close)
        elif kind == "error":
            print(f"[voice] ERROR (facekit {ev.get('id')}): {ev.get('message')}", file=sys.stderr, flush=True)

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

    @staticmethod
    def _parse_color_setting(val, fallback: QColor) -> QColor:
        if isinstance(val, dict):
            rgba = val.get("rgba")
            if isinstance(rgba, list) and len(rgba) == 4:
                try:
                    r, g, b, a = (max(0, min(255, int(round(v)))) for v in rgba)
                    return QColor(r, g, b, a)
                except (TypeError, ValueError):
                    pass
            hex_str = val.get("hex")
            if isinstance(hex_str, str):
                c = QColor(hex_str)
                if c.isValid():
                    op = val.get("opacity")
                    if isinstance(op, (int, float)):
                        pct = max(0.0, min(100.0, float(op)))
                        c.setAlpha(int(round(pct * 255.0 / 100.0)))
                    else:
                        c.setAlpha(fallback.alpha())
                    return c
        elif isinstance(val, list) and len(val) == 4:
            try:
                r, g, b, a = (max(0, min(255, int(round(v)))) for v in val)
                return QColor(r, g, b, a)
            except (TypeError, ValueError):
                pass
        return QColor(fallback)

    @staticmethod
    def _serialize_color_setting(color: QColor) -> dict:
        return {
            "hex": color.name(QColor.NameFormat.HexRgb).upper(),
            "rgba": [color.red(), color.green(), color.blue(), color.alpha()],
            "opacity": int(round(color.alpha() * 100 / 255)),
        }

    def _load_settings(self) -> bool:
        """Read saved settings from .void_dashboard/settings.json. Returns True if loaded."""
        if not SETTINGS_PATH.is_file():
            return False
        try:
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return False
            if "dark_theme" in data:
                self.dark_theme = bool(data["dark_theme"])
            default_bg = QColor(*(DARK_PANEL_RGBA if self.dark_theme else LIGHT_PANEL_RGBA))
            if "panel_bg" in data:
                self.panel_bg = self._parse_color_setting(data["panel_bg"], default_bg)
            elif "col1_bg" in data or "col3_bg" in data:
                # Migrate legacy per-column bg settings to unified theme base preserving opacity
                legacy = self._parse_color_setting(data.get("col1_bg", data.get("col3_bg")), default_bg)
                migrated = QColor(default_bg)
                migrated.setAlpha(legacy.alpha())
                self.panel_bg = migrated
            else:
                self.panel_bg = default_bg
            if "wireframe" in data:
                self._wire_on = bool(data["wireframe"])
            if isinstance(data.get("instructions"), dict):
                self._loaded_instructions = data["instructions"]
            return True
        except Exception as exc:
            print(f"[settings] WARNING: failed to read {SETTINGS_PATH}: {exc!r}", file=sys.stderr, flush=True)
            return False

    def _schedule_save_settings(self) -> None:
        self._settings_save_timer.start()

    def _save_settings(self) -> None:
        """Atomically save all current settings to .void_dashboard/settings.json."""
        payload = {
            "dark_theme": bool(self.dark_theme),
            "panel_bg": self._serialize_color_setting(self.panel_bg),
            "wireframe": bool(self._wire_on),
            "instructions": self.instructions_panel.get_state(),
        }
        try:
            SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = SETTINGS_PATH.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, SETTINGS_PATH)
        except Exception as exc:
            print(f"[settings] WARNING: failed to save {SETTINGS_PATH}: {exc!r}", file=sys.stderr, flush=True)

    def closeEvent(self, event) -> None:
        if self._settings_save_timer.isActive():
            self._settings_save_timer.stop()
        self._save_settings()
        self._meshy_timer.stop()
        if self.meshy is not None:
            self.meshy.close()
        if self.voice_out is not None and self.voice_out.player is not None:
            self.voice_out.player.stop()
        super().closeEvent(event)

    def _on_chat_renderer_terminated(self, status, exit_code: int) -> None:
        print(
            f"[chat] WARNING: WebEngine renderer terminated (status={status}, code={exit_code}); reloading",
            file=sys.stderr,
            flush=True,
        )
        self._chat_snapshot = None
        QTimer.singleShot(100, lambda: self.chat_view.setHtml(CHAT_HTML, QUrl("https://localhost/")))

    def set_assistant_name(self, name: str) -> None:
        """Name shown in the Dashboard header and input placeholder (from --name)."""
        self.assistant_name = name or ""
        self.chat_page.runJavaScript(f"window.setAssistantName && window.setAssistantName({json.dumps(self.assistant_name)});")

    def _set_dark_theme(self, dark: bool) -> None:
        self.dark_theme = bool(dark)
        # Keep the user's chosen opacity while switching the unified panel tint to Light/Dark
        base = DARK_PANEL_RGBA if self.dark_theme else LIGHT_PANEL_RGBA
        self.panel_bg = QColor(base[0], base[1], base[2], self.panel_bg.alpha())
        self.settings_panel.set_panel_bg(self.panel_bg)
        self._chat_snapshot = None  # force fresh snapshot on next tab morph
        self.chat_page.runJavaScript(
            f"window.setTheme && window.setTheme({'true' if self.dark_theme else 'false'});"
        )
        self.fs_panel.set_dark_theme(self.dark_theme)
        self.instructions_panel.set_dark_theme(self.dark_theme)
        self.settings_panel.set_dark_theme(self.dark_theme)
        self._schedule_save_settings()
        self.update()

    def _toggle_theme(self) -> None:
        self._set_dark_theme(not self.dark_theme)

    def _on_panel_bg_changed(self, color: QColor) -> None:
        self.panel_bg = QColor(color)
        self._chat_snapshot = None
        self._schedule_save_settings()
        self.update()

    # ------------------------------------------------------------ geometry

    def _imax_band(self) -> tuple[int, int, int]:
        """Return (bar_h, mid_y, mid_h) for 1/16 top and 1/16 bottom IMAX framing below the titlebar."""
        avail_h = max(0, self.height() - TITLEBAR_HEIGHT)
        bar_h = int(round(avail_h * IMAX_BAR_RATIO))
        mid_y = TITLEBAR_HEIGHT + bar_h
        mid_h = max(0, avail_h - 2 * bar_h)
        return bar_h, mid_y, mid_h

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
        if self._morph_overlay is not None:
            self._morph_overlay.hide()
            self._morph_overlay.deleteLater()
            self._morph_overlay = None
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

    def _active_tab_colors(self) -> tuple[QColor, QColor]:
        # High-opacity (96%) active tab matching the Column 2 drawer surface with zero seam
        if self.dark_theme:
            return QColor(19, 19, 20, 245), QColor(232, 234, 237, 255)
        return QColor(248, 250, 253, 245), QColor(26, 115, 232, 255)

    def _inactive_tab_colors(self, hovered: bool) -> tuple[QColor, QColor]:
        # High-opacity inactive (~88%) and hover (~94%) tabs for crisp readability over any backdrop
        if self.dark_theme:
            bg = QColor(42, 44, 48, 240) if hovered else QColor(28, 30, 34, 225)
            fg = QColor(238, 240, 244, 255) if hovered else QColor(206, 210, 218, 245)
            return bg, fg
        bg = QColor(235, 240, 248, 240) if hovered else QColor(224, 230, 240, 225)
        fg = QColor(26, 28, 32, 255) if hovered else QColor(48, 52, 58, 245)
        return bg, fg

    def _render_tab_pill_pixmap(self, tab_idx: int, rect: QRect) -> QPixmap:
        pm = QPixmap(max(1, rect.width()), max(1, rect.height()))
        pm.fill(Qt.GlobalColor.transparent)
        s = self._mid_scale()
        _, active_fg = self._active_tab_colors()
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        font = QFont("Noto Sans", 10)
        font.setPixelSize(max(10, int(round(12 * s))))
        p.setFont(font)
        cy = rect.height() / 2.0
        p.save()
        p.translate(18.0 * s, cy)
        p.scale(0.9 * s, 0.9 * s)
        self._draw_tab_icon(p, tab_idx, 0.0, 0.0, active_fg)
        p.restore()
        p.setPen(active_fg)
        text_x = int(round(36 * s))
        p.drawText(
            QRect(text_x, 0, rect.width() - text_x - 8, rect.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            TABS[tab_idx],
        )
        p.end()
        return pm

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
            panel.setVisible(self.active_tab is not None and i == self.active_tab)
        self.center_stage.setVisible(self.active_tab is not None)

    def _switch_tab(self, new_tab: int | None) -> None:
        if new_tab is not None and not (0 <= new_tab < len(self.tab_panels)):
            return
        # Clicking the currently active tab collapses the second column back into its tab pill.
        prev_tab = self.active_tab
        target_tab = None if new_tab == prev_tab else new_tab
        if target_tab == prev_tab:
            return

        self._cleanup_tab_transition()
        center_rect = self._center_column_rect()
        self.center_stage.setGeometry(center_rect)
        col_w, col_h = center_rect.width(), center_rect.height()
        local_rect = QRect(0, 0, col_w, col_h)

        old_panel = self.tab_panels[prev_tab] if prev_tab is not None else None
        new_panel = self.tab_panels[target_tab] if target_tab is not None else None
        self.active_tab = target_tab

        if col_w <= 0 or col_h <= 0:
            self._update_chat_geometry()
            self.update()
            return

        # Capture outgoing panel snapshot (and cache Dashboard WebView for future morphs)
        out_snap = None
        if old_panel is not None:
            out_snap = old_panel.grab()
            if old_panel is self.chat_view and not out_snap.isNull():
                self._chat_snapshot = out_snap
            old_panel.hide()
        self.center_stage.hide()

        # Overlay bounds cover Columns 1 + 2 inside the active 7/8 IMAX band
        _, mid_y, mid_h = self._imax_band()
        bounds = QRect(0, mid_y, center_rect.x() + center_rect.width(), mid_h)
        s = self._mid_scale()
        pill_radius = 0.0

        tab_rects = self._tab_rects()
        panel_surface, _ = self._active_tab_colors()
        panel_local = QRectF(
            float(center_rect.x() - bounds.x()),
            float(center_rect.y() - bounds.y()),
            float(center_rect.width()),
            float(center_rect.height()),
        )

        if target_tab is not None:
            # MaterialContainerTransform: clicked tab pill -> full second-column panel
            pill_rect = tab_rects[target_tab]
            start_rect = QRectF(
                float(pill_rect.x() - bounds.x()),
                float(pill_rect.y() - bounds.y()),
                float(pill_rect.width()),
                float(pill_rect.height()),
            )
            end_rect = panel_local
            pill_pm = self._render_tab_pill_pixmap(target_tab, pill_rect)

            assert new_panel is not None
            new_panel.setGeometry(local_rect)
            if new_panel is self.chat_view:
                panel_pm = self._chat_snapshot
            else:
                panel_pm = new_panel.grab()

            overlay = ContainerTransformOverlay(
                parent=self,
                bounds=bounds,
                start_rect=start_rect,
                end_rect=end_rect,
                start_radius=pill_radius,
                end_radius=0.0,
                start_color=panel_surface,
                end_color=panel_surface,
                pill_pixmap=pill_pm,
                panel_pixmap=panel_pm,
                opening=True,
                outgoing_rect=panel_local if out_snap is not None else None,
                outgoing_pixmap=out_snap,
            )
            # M3 Expressive Spatial Spring (underdamped slight overshoot) + Effects Spring (critically damped)
            spatial_spring = _Spring1D(stiffness=420.0, damping_ratio=0.72)
            effects_spring = _Spring1D(stiffness=800.0, damping_ratio=1.0)
        else:
            # Reverse MaterialContainerTransform: active second-column panel -> tab pill
            assert prev_tab is not None
            pill_rect = tab_rects[prev_tab]
            end_rect = QRectF(
                float(pill_rect.x() - bounds.x()),
                float(pill_rect.y() - bounds.y()),
                float(pill_rect.width()),
                float(pill_rect.height()),
            )
            pill_pm = self._render_tab_pill_pixmap(prev_tab, pill_rect)

            overlay = ContainerTransformOverlay(
                parent=self,
                bounds=bounds,
                start_rect=panel_local,
                end_rect=end_rect,
                start_radius=0.0,
                end_radius=pill_radius,
                start_color=panel_surface,
                end_color=self._inactive_tab_colors(False)[0],
                pill_pixmap=pill_pm,
                panel_pixmap=out_snap,
                opening=False,
            )
            spatial_spring = _Spring1D(stiffness=520.0, damping_ratio=0.76)
            effects_spring = _Spring1D(stiffness=900.0, damping_ratio=1.0)

        overlay.show()
        overlay.raise_()
        self._morph_overlay = overlay

        t0 = time.perf_counter()
        timer = QTimer(self)
        timer.setTimerType(Qt.TimerType.PreciseTimer)
        timer.setInterval(8)  # ~120 Hz spring evaluation for silky settle

        def _finish() -> None:
            timer.stop()
            if self._morph_overlay is overlay:
                overlay.hide()
                overlay.deleteLater()
                self._morph_overlay = None
            if new_panel is not None:
                self.center_stage.setGeometry(self._center_column_rect())
                new_panel.setGeometry(0, 0, self.center_stage.width(), self.center_stage.height())
                self.center_stage.show()
                new_panel.show()
                new_panel.raise_()
            else:
                self.center_stage.hide()
            if self._tab_anim is timer:
                self._tab_anim = None
            timer.deleteLater()

        def _tick() -> None:
            elapsed = time.perf_counter() - t0
            s_pos, s_vel = spatial_spring.evaluate(elapsed)
            e_pos, e_vel = effects_spring.evaluate(elapsed)
            overlay.set_spring_state(s_pos, e_pos)
            if (
                elapsed >= 0.90
                or (
                    spatial_spring.is_settled(s_pos, s_vel)
                    and effects_spring.is_settled(e_pos, e_vel)
                )
            ):
                _finish()

        timer.timeout.connect(_tick)
        self._tab_anim = timer
        _tick()
        timer.start()
        self.update()

    def _titlebar_rect(self) -> QRect:
        return QRect(0, 0, self.width(), TITLEBAR_HEIGHT)

    def _bar_rect(self) -> QRect:
        """Bounding cluster rect around the right-aligned Apple traffic-light buttons."""
        n = len(BUTTON_ORDER)
        cluster_w = n * TITLEBAR_BTN_DIAM + (n - 1) * TITLEBAR_BTN_GAP
        x0 = self.width() - TITLEBAR_RIGHT_PAD - cluster_w
        y0 = (TITLEBAR_HEIGHT - TITLEBAR_BTN_HIT) // 2
        return QRect(x0 - 4, y0, cluster_w + 8, TITLEBAR_BTN_HIT)

    def _button_rects(self) -> dict[str, QRect]:
        """Clickable hit rects for minimize, maximize, close (right-aligned in titlebar)."""
        n = len(BUTTON_ORDER)
        cluster_w = n * TITLEBAR_BTN_DIAM + (n - 1) * TITLEBAR_BTN_GAP
        start_x = self.width() - TITLEBAR_RIGHT_PAD - cluster_w
        cy = TITLEBAR_HEIGHT // 2
        half_hit = TITLEBAR_BTN_HIT // 2
        rects = {}
        for i, name in enumerate(BUTTON_ORDER):
            cx = start_x + i * (TITLEBAR_BTN_DIAM + TITLEBAR_BTN_GAP) + TITLEBAR_BTN_DIAM // 2
            rects[name] = QRect(cx - half_hit, cy - half_hit, TITLEBAR_BTN_HIT, TITLEBAR_BTN_HIT)
        return rects

    def _tab_rects(self) -> list[QRect]:
        _, mid_y, _ = self._imax_band()
        s = self._mid_scale()
        x0 = 0
        tab_w = TAB_SEPARATOR_X - SEPARATOR_WIDTH // 2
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
        elif event.type() in (QEvent.Type.ActivationChange, QEvent.Type.WindowActivate, QEvent.Type.WindowDeactivate):
            self.update(self._titlebar_rect())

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
        over_zoom = self._zoom_hit(pos)
        if over_zoom != self._zoom_hover:
            self._zoom_hover = over_zoom
            self.setCursor(Qt.CursorShape.PointingHandCursor if over_zoom else Qt.CursorShape.ArrowCursor)
            for r in self._zoom_button_rects().values():
                self.update(r)
        if over_zoom:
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
            self.update(self._titlebar_rect())
            return

        if self._titlebar_rect().contains(pos):
            wh = self.windowHandle()
            if wh is not None:
                wh.startSystemMove()
            return

        tab = next(
            (i for i, r in enumerate(self._tab_rects()) if r.contains(pos)),
            None,
        )
        if tab is not None:
            self._switch_tab(tab)
        elif tab is None and self._zoom_hit(pos) is not None:
            self._zoom_pressed = self._zoom_hit(pos)
            self.update(self._zoom_button_rects()[self._zoom_pressed])
        elif tab is None and self._wire_toggle_available() and self._wire_toggle_hit().contains(pos):
            self._set_wireframe(not self._wire_on)
        elif tab is None and self._replay_button_rect().contains(pos):
            self._replay_pressed = True
            self.update(self._replay_button_rect())
        elif tab is None and self._model_column_rect().contains(pos):
            self._drag_pos = pos                    # drag in Column 3 rotates the model
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def wheelEvent(self, event) -> None:
        """Mouse wheel over Column 3 zooms the model (one notch = one zoom button click)."""
        if self._zoom_available() and self._model_column_rect().contains(event.position().toPoint()):
            notches = event.angleDelta().y() / 120.0
            if notches:
                self._zoom_by(ZOOM_STEP ** notches)
            event.accept()
            return
        super().wheelEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position().toPoint()
        if self._titlebar_rect().contains(pos) and not any(
            r.contains(pos) for r in self._button_rects().values()
        ):
            if self.isMaximized():
                self.showNormal()
                self.resize(*RESTORED_SIZE)
            else:
                self.showMaximized()
            return
        super().mouseDoubleClickEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._drag_pos is not None:
            self._drag_pos = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            return
        if self._zoom_pressed is not None:
            kind, self._zoom_pressed = self._zoom_pressed, None
            if self._zoom_hit(event.position().toPoint()) == kind:
                self._zoom_by(ZOOM_STEP if kind == "in" else 1.0 / ZOOM_STEP)
            else:
                self.update(self._zoom_button_rects()[kind])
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
        elif idx == 2:
            # Instruction Sets: rounded document with instruction lines
            w, h = 10.6, 12.6
            x0, y0 = cx - w / 2, cy - h / 2
            p.drawRoundedRect(QRectF(x0, y0, w, h), 1.8, 1.8)
            p.drawLine(QPointF(x0 + 2.5, y0 + 3.6), QPointF(x0 + w - 2.5, y0 + 3.6))
            p.drawLine(QPointF(x0 + 2.5, y0 + 6.4), QPointF(x0 + w - 2.5, y0 + 6.4))
            p.drawLine(QPointF(x0 + 2.5, y0 + 9.2), QPointF(x0 + w - 4.2, y0 + 9.2))
        else:
            # Settings: minimal sleek gear icon
            p.drawEllipse(QPointF(cx, cy), 2.3, 2.3)
            p.drawEllipse(QPointF(cx, cy), 4.6, 4.6)
            for deg in range(0, 360, 45):
                rad = math.radians(deg)
                p.drawLine(
                    QPointF(cx + math.cos(rad) * 4.8, cy + math.sin(rad) * 4.8),
                    QPointF(cx + math.cos(rad) * 6.4, cy + math.sin(rad) * 6.4),
                )

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        bar_h, mid_y, mid_h = self._imax_band()
        s = self._mid_scale()

        # 1. Unified background color & opacity across all three panels (Columns 1, 2, and 3)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(0, mid_y, w, mid_h, self.panel_bg)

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
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)

        # 3. Scaled static vertical tabs (selected 100%, unselected 75% exact alpha)
        font = QFont("Noto Sans", 10)
        font.setPixelSize(max(10, int(round(12 * s))))
        p.setFont(font)

        tab_rects = self._tab_rects()
        active_surface, active_fg = self._active_tab_colors()
        col2_left_x = TAB_SEPARATOR_X

        accent_bar_col = QColor(138, 180, 248, 255) if self.dark_theme else QColor(26, 115, 232, 255)
        for i, (label, rect) in enumerate(zip(TABS, tab_rects)):
            is_active = i == self.active_tab
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            if is_active:
                bridge_rect = QRect(0, rect.y(), col2_left_x, rect.height())
                p.fillRect(bridge_rect, active_surface)
                p.fillRect(QRect(0, rect.y(), 3, rect.height()), accent_bar_col)
                fg = active_fg
            else:
                bg, fg = self._inactive_tab_colors(i == self.hovered_tab)
                p.fillRect(rect, bg)

            cy = rect.y() + rect.height() / 2.0
            p.save()
            p.translate(rect.x() + 18.0 * s, cy)
            p.scale(0.9 * s, 0.9 * s)
            self._draw_tab_icon(p, i, 0.0, 0.0, fg)
            p.restore()
            p.setPen(fg)
            text_x = rect.x() + int(round(36 * s))
            text_rect = QRect(text_x, rect.y(), rect.width() - (text_x - rect.x()) - 8, rect.height())
            p.drawText(
                text_rect,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                label,
            )

        # 4. Cinematic IMAX 1/16 top (below titlebar) and 1/16 bottom matte-black letterbox bars
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(0, TITLEBAR_HEIGHT, w, bar_h, IMAX_BAR_COLOR)
        p.fillRect(0, h - bar_h, w, bar_h, IMAX_BAR_COLOR)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.fillRect(0, mid_y, w, 1, IMAX_EDGE_COLOR)
        p.fillRect(0, mid_y + mid_h - 1, w, 1, IMAX_EDGE_COLOR)
        if getattr(self, "_loader", None) is not None:
            self._loader.paint(p, TITLEBAR_HEIGHT, bar_h, s, time.monotonic())

        # 4c. Model controls (Zoom + / -, Wireframe toggle, Replay button) inside the bottom black bar, right-aligned
        if self.meshy is not None and not self.meshy.failed:
            self._draw_zoom_buttons(p)
            self._draw_wire_toggle(p)
            self._draw_replay_button(p)

        # 5. Apple macOS Dark Mode titlebar (always dark, empty title, traffic lights on the right)
        tb = self._titlebar_rect()
        active_win = self.isActiveWindow()
        grad = QLinearGradient(0.0, 0.0, 0.0, float(TITLEBAR_HEIGHT))
        if active_win:
            grad.setColorAt(0.0, QColor(58, 58, 60, 255))   # #3A3A3C macOS Dark top
            grad.setColorAt(1.0, QColor(42, 42, 44, 255))   # #2A2A2C macOS Dark bottom
        else:
            grad.setColorAt(0.0, QColor(46, 46, 48, 255))   # #2E2E30 unfocused macOS Dark
            grad.setColorAt(1.0, QColor(36, 36, 38, 255))   # #242426
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(tb, grad)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        # Subtle top specular highlight & crisp dark bottom separator
        p.fillRect(0, 0, w, 1, QColor(255, 255, 255, 24 if active_win else 14))
        p.fillRect(0, TITLEBAR_HEIGHT - 1, w, 1, QColor(0, 0, 0, 210))

        # Right-aligned Apple macOS traffic lights (minimize, maximize, close)
        cluster_hovered = self.hovered_btn is not None or self.pressed_btn is not None
        palette = {
            "minimize": (QColor(254, 188, 46), QColor(218, 152, 20), QColor(153, 87, 0)),
            "maximize": (QColor(40, 200, 64), QColor(24, 164, 44), QColor(0, 101, 0)),
            "close":    (QColor(255, 95, 87), QColor(224, 68, 62), QColor(122, 0, 0)),
        }
        r_dot = TITLEBAR_BTN_DIAM / 2.0

        for name, rect in self._button_rects().items():
            cx = rect.x() + rect.width() / 2.0
            cy = rect.y() + rect.height() / 2.0
            dot_rect = QRectF(cx - r_dot, cy - r_dot, TITLEBAR_BTN_DIAM, TITLEBAR_BTN_DIAM)

            base_col, press_col, glyph_col = palette[name]
            if not active_win and not cluster_hovered:
                fill = QColor(85, 85, 88, 255)
                ring = QColor(62, 62, 65, 255)
            elif self.pressed_btn == name:
                fill = press_col
                ring = press_col.darker(125)
            else:
                fill = base_col
                ring = base_col.darker(118)

            p.setPen(QPen(ring, 0.75))
            p.setBrush(fill)
            p.drawEllipse(dot_rect)

            # Reveal crisp macOS dark glyphs across the cluster on hover/press
            if cluster_hovered:
                gpen = QPen(glyph_col, 1.35, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                p.setPen(gpen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                if name == "minimize":
                    p.drawLine(QPointF(cx - 3.1, cy), QPointF(cx + 3.1, cy))
                elif name == "maximize":
                    if self.isMaximized():
                        # Restore: two inward-pointing diagonal arrows
                        p.drawLine(QPointF(cx - 3.0, cy + 3.0), QPointF(cx - 0.6, cy + 0.6))
                        p.drawLine(QPointF(cx + 3.0, cy - 3.0), QPointF(cx + 0.6, cy - 0.6))
                        p.drawLine(QPointF(cx - 2.6, cy + 0.6), QPointF(cx - 0.6, cy + 0.6))
                        p.drawLine(QPointF(cx - 0.6, cy + 2.6), QPointF(cx - 0.6, cy + 0.6))
                        p.drawLine(QPointF(cx + 2.6, cy - 0.6), QPointF(cx + 0.6, cy - 0.6))
                        p.drawLine(QPointF(cx + 0.6, cy - 2.6), QPointF(cx + 0.6, cy - 0.6))
                    else:
                        # Zoom/Maximize: classic macOS diagonal expand triangles
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(glyph_col)
                        p.drawPolygon([
                            QPointF(cx - 2.8, cy + 2.8),
                            QPointF(cx - 2.8, cy - 0.6),
                            QPointF(cx + 0.6, cy + 2.8),
                        ])
                        p.drawPolygon([
                            QPointF(cx + 2.8, cy - 2.8),
                            QPointF(cx + 2.8, cy + 0.6),
                            QPointF(cx - 0.6, cy - 2.8),
                        ])
                elif name == "close":
                    p.drawLine(QPointF(cx - 2.7, cy - 2.7), QPointF(cx + 2.7, cy + 2.7))
                    p.drawLine(QPointF(cx - 2.7, cy + 2.7), QPointF(cx + 2.7, cy - 2.7))

        p.end()


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName(TITLE)
    app.setDesktopFileName(APP_ID)

    global MESHY_MODEL_PATH, USE_FACEKIT, VERBOSE
    USE_FACEKIT = USE_FACEKIT or "--facekit" in sys.argv[1:]
    if "--cpu" in sys.argv[1:]:                     # render on the CPU (Mesa lavapipe), anti-aliasing off
        try:
            import vulkan_meshy_renderer
            from facekit.renderer import use_cpu
            print(f"[meshy] rendering on the CPU: {use_cpu()}, anti-aliasing off", flush=True)
            vulkan_meshy_renderer.MSAA_SAMPLES = 1      # use_cpu() sets facekit's own copy; this is the old path's
        except Exception as exc:
            print(f"[meshy] ERROR: --cpu: {exc!r}", file=sys.stderr, flush=True)
    if "--model" in sys.argv[1:] and sys.argv.index("--model") + 1 < len(sys.argv):
        MESHY_MODEL_PATH = sys.argv[sys.argv.index("--model") + 1]      # e.g. the human head avatar_core.glb
    argv = sys.argv[1:]
    VERBOSE = "--verbose" in argv or "-v" in argv
    for key, flags in (("pyro_host", ("--pyro_host", "-u")), ("conversation_host", ("--conversation_host",)),
                       ("client_id", ("--client_id",)), ("instructions", ("--instructions", "-i")),
                       ("user", ("--user",)), ("temperature", ("--temperature",))):
        for f in flags:
            if f in argv and argv.index(f) + 1 < len(argv):
                v = argv[argv.index(f) + 1]
                CHAT_CONFIG[key] = float(v) if key == "temperature" else v
    if "--voice" in argv and argv.index("--voice") + 1 < len(argv):
        CHAT_CONFIG["voice"] = argv[argv.index("--voice") + 1]
    if "--barge_in" in argv and argv.index("--barge_in") + 1 < len(argv):
        CHAT_CONFIG["barge_in"] = argv[argv.index("--barge_in") + 1]
    CHAT_CONFIG["tts"] = "--no_tts" not in argv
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
    # --descriptor <json or .json path> (with --facekit): speak with a speech descriptor; the audio, if any,
    # comes from --speak / --speak-bytes.
    descriptor = args[args.index("--descriptor") + 1] if "--descriptor" in args else None
    if voice is not None or descriptor is not None:
        def start_voice():
            if win.meshy_ready:
                if descriptor is not None:
                    win.speak_descriptor(descriptor, voice)
                else:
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
