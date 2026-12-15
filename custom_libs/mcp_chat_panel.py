"""RabbitMQ Agent Hub — magical accordion message feed & composer for v7_dashboard.

Preserves all Zeus PostgreSQL ledger polling, pagination, ChatManager roster
discovery, and idempotent outbound sending while upgrading the UI to an
animated dark/light glass card hub with iridescent accents.
"""
from __future__ import annotations

import html
import json
import math
import os
import re
import time
import uuid
from datetime import datetime

from mcp_chat_manager import ChatManager

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPointF,
    QProcess,
    QProcessEnvironment,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QCursor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)


PAGE_SIZE = 50


# Distinct jewel-tone accents per agent (fallback hashes smoothly for unknown names)
_AGENT_PALETTE = {
    "gideon": ("#60a5fa", "#818cf8"),   # sky -> indigo
    "stephen": ("#34d399", "#22d3ee"),  # emerald -> cyan
    "luther": ("#c084fc", "#f472b6"),   # violet -> rose
    "david": ("#fbbf24", "#fb923c"),    # amber -> orange
    "andy": ("#38bdf8", "#a78bfa"),     # cyan -> lavender
    "sam": ("#f87171", "#fb923c"),      # coral -> amber
    "paul": ("#60a5fa", "#34d399"),     # sky -> mint
}


def _agent_colors(name: str) -> tuple[str, str]:
    key = (name or "").strip().casefold()
    if key in _AGENT_PALETTE:
        return _AGENT_PALETTE[key]
    h = sum(ord(c) * (i + 1) for i, c in enumerate(key)) % 360
    c1 = QColor.fromHsl(h, 190, 165).name()
    c2 = QColor.fromHsl((h + 38) % 360, 190, 175).name()
    return c1, c2


def _payload_to_text(payload) -> str:
    if isinstance(payload, str):
        return payload
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _preview_line(text: str) -> str:
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        line = re.sub(r"^[\-\*\u2022]+\s*", "", line)
        line = re.sub(r"\s+", " ", line).strip()
        if line:
            return line
    return "(empty message)"


def _format_body_html(text: str, dark: bool) -> str:
    """Turn plain/markdown-like agent messages into crisp, readable HTML."""
    fg = "#e6ebf4" if dark else "#1f2430"
    heading_fg = "#f4f7ff" if dark else "#111827"
    muted = "#94a3b8" if dark else "#526071"
    bullet_col = "#7dd3fc" if dark else "#2563eb"
    code_bg = "rgba(129, 140, 248, 0.16)" if dark else "rgba(37, 99, 235, 0.10)"
    code_fg = "#c7d2fe" if dark else "#1e40af"

    def _inline(s: str) -> str:
        esc = html.escape(s)
        # Inline backticks
        esc = re.sub(
            r"`([^`]+)`",
            lambda m: (
                f'<span style="font-family:\'DejaVu Sans Mono\',monospace;'
                f'font-size:11.5px;background:{code_bg};color:{code_fg};'
                f'padding:1px 4px;border-radius:4px;">{m.group(1)}</span>'
            ),
            esc,
        )
        # **bold**
        esc = re.sub(
            r"\*\*([^*]+)\*\*",
            lambda m: f'<b style="color:{heading_fg};">{m.group(1)}</b>',
            esc,
        )
        return esc

    blocks: list[str] = []
    for raw in (text or "").splitlines():
        stripped = raw.strip()
        if not stripped:
            blocks.append('<div style="height:6px;"></div>')
            continue

        # Bullet line (* foo, - foo, • foo)
        m_bul = re.match(r"^([\-\*\u2022])\s+(.*)$", stripped)
        if m_bul:
            content = _inline(m_bul.group(2))
            blocks.append(
                f'<div style="margin:2px 0 3px 2px;line-height:1.48;">'
                f'<span style="color:{bullet_col};font-weight:700;">&#8226;</span> '
                f'<span style="color:{fg};">{content}</span></div>'
            )
            continue

        # Numbered section header like "5. WHAT REMAINS OPEN" or "### Header"
        if re.match(r"^(#{1,4}\s+.+|\d+\.\s+[A-Z0-9][A-Z0-9\s/_\-]{3,})$", stripped):
            clean = re.sub(r"^#{1,4}\s+", "", stripped)
            blocks.append(
                f'<div style="margin:8px 0 3px 0;color:{heading_fg};'
                f'font-weight:700;letter-spacing:0.3px;line-height:1.4;">'
                f'{_inline(clean)}</div>'
            )
            continue

        # Trailing sub-header ending in ":" (e.g., "Directly observed / executed by me:")
        if stripped.endswith(":") and len(stripped) <= 72:
            blocks.append(
                f'<div style="margin:5px 0 2px 0;color:{heading_fg};'
                f'font-weight:600;line-height:1.45;">{_inline(stripped)}</div>'
            )
            continue

        # Signature / footer line (e.g., "One-way briefing... —Gideon")
        if "—Gideon" in stripped or "—Stephen" in stripped or "—Luther" in stripped:
            blocks.append(
                f'<div style="margin:6px 0 2px 0;color:{muted};line-height:1.45;">'
                f'{_inline(stripped)}</div>'
            )
            continue

        blocks.append(
            f'<div style="margin:2px 0;color:{fg};line-height:1.48;">'
            f'{_inline(stripped)}</div>'
        )

    return (
        f'<div style="font-family:\'Noto Sans\',sans-serif;font-size:12.5px;color:{fg};">'
        + "".join(blocks)
        + "</div>"
    )


class _SparkleBadge(QWidget):
    """Animated 4-point Gemini/Void aurora sparkle emblem."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(26, 26)
        self._phase = 0.0
        self._dark = True

    def set_phase(self, phase: float) -> None:
        self._phase = phase
        self.update()

    def set_dark_theme(self, dark: bool) -> None:
        self._dark = bool(dark)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        pulse = 0.90 + 0.10 * math.sin(self._phase * 1.9)

        # Ambient halo
        halo = QRadialGradient(cx, cy, 13.0)
        if self._dark:
            halo.setColorAt(0.0, QColor(139, 92, 246, int(115 * pulse)))
            halo.setColorAt(0.55, QColor(96, 165, 250, int(48 * pulse)))
            halo.setColorAt(1.0, QColor(0, 0, 0, 0))
        else:
            halo.setColorAt(0.0, QColor(99, 102, 241, int(80 * pulse)))
            halo.setColorAt(0.6, QColor(59, 130, 246, int(30 * pulse)))
            halo.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(QPointF(cx, cy), 12.5, 12.5)

        # Main 4-point star
        r = 8.6 * pulse
        c = r * 0.24
        star = QPainterPath()
        star.moveTo(cx, cy - r)
        star.quadTo(cx + c, cy - c, cx + r, cy)
        star.quadTo(cx + c, cy + c, cx, cy + r)
        star.quadTo(cx - c, cy + c, cx - r, cy)
        star.quadTo(cx - c, cy - c, cx, cy - r)
        star.closeSubpath()

        ang = self._phase * 0.9
        g = QLinearGradient(
            cx - math.cos(ang) * r,
            cy - math.sin(ang) * r,
            cx + math.cos(ang) * r,
            cy + math.sin(ang) * r,
        )
        if self._dark:
            g.setColorAt(0.0, QColor("#e0e7ff"))
            g.setColorAt(0.42, QColor("#a5b4fc"))
            g.setColorAt(0.75, QColor("#818cf8"))
            g.setColorAt(1.0, QColor("#38bdf8"))
        else:
            g.setColorAt(0.0, QColor("#4f46e5"))
            g.setColorAt(0.55, QColor("#2563eb"))
            g.setColorAt(1.0, QColor("#0284c7"))
        p.setBrush(g)
        p.drawPath(star)

        # Tiny secondary twinkle starlet in upper-right
        tw = 0.5 + 0.5 * math.sin(self._phase * 2.8 + 1.1)
        sr = 2.6 * (0.65 + 0.35 * tw)
        sx, sy = cx + 7.2, cy - 6.8
        sc = sr * 0.25
        mini = QPainterPath()
        mini.moveTo(sx, sy - sr)
        mini.quadTo(sx + sc, sy - sc, sx + sr, sy)
        mini.quadTo(sx + sc, sy + sc, sx, sy + sr)
        mini.quadTo(sx - sc, sy + sc, sx - sr, sy)
        mini.quadTo(sx - sc, sy - sc, sx, sy - sr)
        mini.closeSubpath()
        p.setBrush(QColor(186, 230, 253, int(220 * tw)) if self._dark else QColor(79, 70, 229, int(190 * tw)))
        p.drawPath(mini)
        p.end()


class _LivePulseDot(QWidget):
    """Subtle breathing status beacon for Live / History / Offline."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(12, 12)
        self._phase = 0.0
        self._mode = "loading"  # live | history | offline | loading

    def set_phase(self, phase: float) -> None:
        self._phase = phase
        self.update()

    def set_mode(self, mode: str) -> None:
        if self._mode != mode:
            self._mode = mode
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        colors = {
            "live": QColor("#34d399"),
            "history": QColor("#60a5fa"),
            "offline": QColor("#f59e0b"),
            "loading": QColor("#a78bfa"),
        }
        col = colors.get(self._mode, QColor("#60a5fa"))
        ring = 0.5 + 0.5 * math.sin(self._phase * 2.6)
        glow = QColor(col.red(), col.green(), col.blue(), int(95 * (1.0 - 0.55 * ring)))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(cx, cy), 3.4 + 2.1 * ring, 3.4 + 2.1 * ring)
        p.setBrush(col)
        p.drawEllipse(QPointF(cx, cy), 2.7, 2.7)
        p.end()


class _HubHeader(QFrame):
    """Top header bar with ambient aurora glow, animated sparkle, live pill, and nav buttons."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("McpHubHeader")
        self._dark = True
        self._phase = 0.0

    def set_phase(self, phase: float) -> None:
        self._phase = phase
        self.update()

    def set_dark_theme(self, dark: bool) -> None:
        self._dark = bool(dark)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()

        # Subtle drifting aurora mist along the top edge
        drift = math.sin(self._phase * 0.45) * 32.0
        g1 = QRadialGradient(74.0 + drift, h * 0.45, max(160.0, w * 0.34))
        if self._dark:
            g1.setColorAt(0.0, QColor(99, 102, 241, 44))
            g1.setColorAt(0.55, QColor(56, 189, 248, 18))
            g1.setColorAt(1.0, QColor(0, 0, 0, 0))
        else:
            g1.setColorAt(0.0, QColor(99, 102, 241, 24))
            g1.setColorAt(0.55, QColor(59, 130, 246, 10))
            g1.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(0, 0, w, h, g1)

        # Delicate gradient hairline separator at bottom
        line = QLinearGradient(0, 0, w, 0)
        if self._dark:
            line.setColorAt(0.0, QColor(129, 140, 248, 85))
            line.setColorAt(0.35, QColor(56, 189, 248, 55))
            line.setColorAt(1.0, QColor(255, 255, 255, 18))
        else:
            line.setColorAt(0.0, QColor(79, 70, 229, 65))
            line.setColorAt(0.4, QColor(37, 99, 235, 35))
            line.setColorAt(1.0, QColor(0, 0, 0, 18))
        p.fillRect(0, h - 1, w, 1, line)
        p.end()


class _MagicSendButton(QPushButton):
    """Circular luminous violet-to-blue gradient send button matching the reference mockup."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedSize(32, 32)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Send message (Enter)")
        self._hovered = False
        self._pressed = False
        self._sending = False
        self._dark = True
        self._phase = 0.0

    def set_dark_theme(self, dark: bool) -> None:
        self._dark = bool(dark)
        self.update()

    def set_sending(self, sending: bool) -> None:
        self._sending = bool(sending)
        self.update()

    def set_phase(self, phase: float) -> None:
        if self._sending or (self.isEnabled() and self._hovered):
            self._phase = phase
            self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if self.isEnabled():
            self._pressed = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        enabled = self.isEnabled()

        if enabled or self._sending:
            # Outer ambient glow
            if self._hovered or self._sending:
                halo = QRadialGradient(cx, cy, 16.0)
                halo.setColorAt(0.0, QColor(139, 92, 246, 110))
                halo.setColorAt(0.7, QColor(99, 102, 241, 45))
                halo.setColorAt(1.0, QColor(0, 0, 0, 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(halo)
                p.drawEllipse(QPointF(cx, cy), 16.0, 16.0)

            r = 13.0 if self._pressed else 14.0
            grad = QLinearGradient(cx - r, cy - r, cx + r, cy + r)
            if self._hovered:
                grad.setColorAt(0.0, QColor("#a78bfa"))
                grad.setColorAt(0.5, QColor("#818cf8"))
                grad.setColorAt(1.0, QColor("#38bdf8"))
            else:
                grad.setColorAt(0.0, QColor("#9333ea") if not self._dark else QColor("#9b87f5"))
                grad.setColorAt(0.55, QColor("#6366f1"))
                grad.setColorAt(1.0, QColor("#3b82f6"))
            p.setPen(QPen(QColor(255, 255, 255, 65), 0.9))
            p.setBrush(grad)
            p.drawEllipse(QPointF(cx, cy), r, r)
            fg = QColor("#ffffff")
        else:
            fill = QColor(48, 52, 64, 180) if self._dark else QColor(209, 217, 230, 210)
            p.setPen(QPen(QColor(255, 255, 255, 20) if self._dark else QColor(0, 0, 0, 18), 1.0))
            p.setBrush(fill)
            p.drawEllipse(QPointF(cx, cy), 13.5, 13.5)
            fg = QColor("#7c8598") if self._dark else QColor("#8d99ae")

        if self._sending:
            pen = QPen(fg, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            start_deg = int((self._phase * 280) % 360)
            p.drawArc(QRectF(cx - 5.5, cy - 5.5, 11.0, 11.0), start_deg * 16, 230 * 16)
        else:
            # Crisp right-arrow glyph (→)
            pen = QPen(fg, 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.drawLine(QPointF(cx - 4.8, cy), QPointF(cx + 4.5, cy))
            p.drawLine(QPointF(cx + 1.0, cy - 3.8), QPointF(cx + 4.8, cy))
            p.drawLine(QPointF(cx + 1.0, cy + 3.8), QPointF(cx + 4.8, cy))
        p.end()


class _AutoTextBrowser(QTextBrowser):
    """Selectable rich-text viewer that auto-sizes vertically without inner scrollbars."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setOpenExternalLinks(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.document().setDocumentMargin(2.0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setStyleSheet("QTextBrowser { background: transparent; border: none; }")

    def compute_height(self, width: int) -> int:
        w = max(120, width)
        self.document().setTextWidth(float(w))
        h = int(math.ceil(self.document().size().height())) + 6
        return max(26, h)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        h = self.compute_height(self.viewport().width())
        if self.minimumHeight() != h or self.maximumHeight() != h:
            self.setFixedHeight(h)


class _MessageCard(QFrame):
    """Expandable accordion message card with glowing aurora rail, preview, and action bar."""

    toggled = Signal(object, bool)      # (card, multi_mode)
    replyRequested = Signal(str)        # sender name
    copyFeedback = Signal(str)          # short toast message
    expandAllRequested = Signal()
    collapseAllRequested = Signal()

    def __init__(self, row: dict, *, dark: bool = True, highlight_new: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.row = row
        self.msg_id = row["id"]
        self._dark = dark
        self._expanded = False
        self._hovered = False
        self._show_meta = False
        self._phase = 0.0
        self._new_glow = 1.0 if highlight_new else 0.0
        self._body_anim: QPropertyAnimation | None = None

        self.setObjectName("McpMessageCard")
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        payload_text = _payload_to_text(row.get("payload", ""))
        self._plain_body = payload_text
        self._preview_text = _preview_line(payload_text)
        try:
            self._ts_str = datetime.fromisoformat(row["accepted_at"]).astimezone().strftime("%m/%d %H:%M")
        except Exception:
            self._ts_str = str(row.get("accepted_at", ""))[:16]
        self._sender = str(row.get("sender", ""))
        self._recipient = str(row.get("recipient", ""))
        self._route_str = f"{self._sender} → {self._recipient}"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 9, 12, 9)
        outer.setSpacing(0)

        # --- Header row (always visible, clickable to toggle expand/collapse) ---
        self.header_widget = QWidget(self)
        self.header_widget.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header_widget.installEventFilter(self)
        hdr = QHBoxLayout(self.header_widget)
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(8)

        self.chevron = QLabel("▸", self.header_widget)
        self.chevron.setFixedWidth(12)
        self.chevron.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.ts_label = QLabel(self._ts_str, self.header_widget)
        self.ts_label.setFixedWidth(74)

        self.route_pill = QLabel(self._route_str, self.header_widget)
        self.route_pill.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        self.preview_label = QLabel(self.header_widget)
        self.preview_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.preview_label.setMinimumWidth(20)

        self.state_pill = QLabel(self.header_widget)
        self.state_pill.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        delivered = bool(row.get("delivered_at"))
        self.state_pill.setText(f"{'Delivered' if delivered else 'Queued'} · #{row.get('send_order', '?')}")
        self.state_pill.hide()

        hdr.addWidget(self.chevron)
        hdr.addWidget(self.ts_label)
        hdr.addWidget(self.route_pill)
        hdr.addWidget(self.preview_label, 1)
        hdr.addWidget(self.state_pill)
        outer.addWidget(self.header_widget)

        # --- Expandable body container ---
        self.body_container = QWidget(self)
        self.body_container.setMaximumHeight(0)
        self.body_container.setVisible(False)
        body_lay = QVBoxLayout(self.body_container)
        body_lay.setContentsMargins(2, 10, 0, 2)
        body_lay.setSpacing(6)

        # Optional technical metadata strip (conversation_id / in_reply_to)
        meta_lines = [f"Conversation: {row.get('conversation_id', '—')}"]
        if row.get("in_reply_to"):
            meta_lines.append(f"In reply to: {row['in_reply_to']}")
        self.meta_label = QLabel("  ·  ".join(meta_lines), self.body_container)
        self.meta_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.meta_label.setWordWrap(True)
        self.meta_label.hide()
        body_lay.addWidget(self.meta_label)

        # Formatted message body
        self.body_view = _AutoTextBrowser(self.body_container)
        body_lay.addWidget(self.body_view)

        # Bottom-right action pill cluster (Copy, Reply/Focus, More ···)
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 2, 0, 0)
        footer.setSpacing(4)
        self.copied_badge = QLabel("✓ Copied", self.body_container)
        self.copied_badge.hide()
        footer.addWidget(self.copied_badge)
        footer.addStretch(1)

        self.action_pill = QFrame(self.body_container)
        self.action_pill.setObjectName("CardActionPill")
        ap_lay = QHBoxLayout(self.action_pill)
        ap_lay.setContentsMargins(5, 2, 5, 2)
        ap_lay.setSpacing(2)

        self.copy_btn = QToolButton(self.action_pill)
        self.copy_btn.setText("❐")
        self.copy_btn.setToolTip("Copy message text")
        self.copy_btn.setFixedSize(24, 22)
        self.copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        self.reply_btn = QToolButton(self.action_pill)
        self.reply_btn.setText("↗")
        self.reply_btn.setToolTip(f"Reply to {self._sender}")
        self.reply_btn.setFixedSize(24, 22)
        self.reply_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        self.more_btn = QToolButton(self.action_pill)
        self.more_btn.setText("···")
        self.more_btn.setToolTip("More message actions")
        self.more_btn.setFixedSize(26, 22)
        self.more_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        for b in (self.copy_btn, self.reply_btn, self.more_btn):
            b.setObjectName("CardActionBtn")
            ap_lay.addWidget(b)
        footer.addWidget(self.action_pill)
        body_lay.addLayout(footer)
        outer.addWidget(self.body_container)

        # Wire card buttons
        self.copy_btn.clicked.connect(self._copy_body)
        self.reply_btn.clicked.connect(lambda: self.replyRequested.emit(self._sender))
        self.more_btn.clicked.connect(self._open_more_menu)

        # Tooltip with metadata
        tip = f"#{row.get('send_order', '?')} · {'Delivered' if delivered else 'Queued'}\nConversation: {row.get('conversation_id', '—')}"
        if row.get("in_reply_to"):
            tip += f"\nReply to: {row['in_reply_to']}"
        self.header_widget.setToolTip(tip)

        self._apply_styles()
        self._update_preview_elide()

    def eventFilter(self, obj, event) -> bool:
        if obj is self.header_widget and event.type() == QEvent.Type.MouseButtonRelease:
            if event.button() == Qt.MouseButton.LeftButton:
                multi = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                self.toggled.emit(self, multi)
                return True
        return super().eventFilter(obj, event)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_preview_elide()
        if self._expanded and self._body_anim is None:
            self._sync_expanded_height()

    def set_phase(self, phase: float, dt: float) -> None:
        need = False
        if self._expanded:
            self._phase = phase
            need = True
        if self._new_glow > 0.0:
            self._new_glow = max(0.0, self._new_glow - dt * 0.72)
            need = True
        if need:
            self.update()

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool, *, animate: bool = True) -> None:
        expanded = bool(expanded)
        if self._expanded == expanded and (not expanded or self.body_container.isVisible()):
            return
        self._expanded = expanded
        self.chevron.setText("▾" if expanded else "▸")
        self.preview_label.setVisible(not expanded)
        self.state_pill.setVisible(expanded)
        self._apply_styles()

        if self._body_anim is not None:
            self._body_anim.stop()
            self._body_anim.deleteLater()
            self._body_anim = None

        if expanded:
            self.body_container.setVisible(True)
            target_h = self._target_body_height()
            if animate and self.width() > 60:
                anim = QPropertyAnimation(self.body_container, b"maximumHeight", self)
                anim.setDuration(230)
                anim.setStartValue(0)
                anim.setEndValue(target_h)
                anim.setEasingCurve(QEasingCurve.Type.OutCubic)

                def _done():
                    self._body_anim = None
                    if self._expanded:
                        self.body_container.setMaximumHeight(16777215)
                        self._sync_expanded_height()

                anim.finished.connect(_done)
                self._body_anim = anim
                anim.start()
            else:
                self.body_container.setMaximumHeight(16777215)
                self._sync_expanded_height()
        else:
            if animate and self.body_container.isVisible() and self.body_container.height() > 0:
                anim = QPropertyAnimation(self.body_container, b"maximumHeight", self)
                anim.setDuration(180)
                anim.setStartValue(self.body_container.height())
                anim.setEndValue(0)
                anim.setEasingCurve(QEasingCurve.Type.InOutCubic)

                def _done():
                    self._body_anim = None
                    if not self._expanded:
                        self.body_container.setVisible(False)
                        self.body_container.setMaximumHeight(0)

                anim.finished.connect(_done)
                self._body_anim = anim
                anim.start()
            else:
                self.body_container.setVisible(False)
                self.body_container.setMaximumHeight(0)
        self.update()

    def _target_body_height(self) -> int:
        avail_w = max(180, self.width() - 32)
        body_h = self.body_view.compute_height(avail_w)
        self.body_view.setFixedHeight(body_h)
        extra = 48
        if self._show_meta:
            extra += max(22, self.meta_label.sizeHint().height() + 8)
        return body_h + extra

    def _sync_expanded_height(self) -> None:
        avail_w = max(180, self.width() - 32)
        body_h = self.body_view.compute_height(avail_w)
        self.body_view.setFixedHeight(body_h)

    def _update_preview_elide(self) -> None:
        avail = max(40, self.preview_label.width() - 4)
        fm = QFontMetrics(self.preview_label.font())
        self.preview_label.setText(
            fm.elidedText(self._preview_text, Qt.TextElideMode.ElideRight, avail)
        )

    def _copy_body(self) -> None:
        QApplication.clipboard().setText(self._plain_body)
        self.copied_badge.show()
        QTimer.singleShot(1500, self.copied_badge.hide)
        self.copyFeedback.emit(f"Copied #{self.row.get('send_order', '?')} to clipboard")

    def _copy_json(self) -> None:
        QApplication.clipboard().setText(json.dumps(self.row, ensure_ascii=False, indent=2))
        self.copied_badge.show()
        QTimer.singleShot(1500, self.copied_badge.hide)
        self.copyFeedback.emit("Copied full JSON metadata")

    def _toggle_meta(self) -> None:
        self._show_meta = not self._show_meta
        self.meta_label.setVisible(self._show_meta)
        if self._expanded:
            self._sync_expanded_height()

    def _open_more_menu(self) -> None:
        menu = QMenu(self)
        if self._dark:
            menu.setStyleSheet(
                """
                QMenu {
                    background: #1c1e24;
                    color: #e8eaed;
                    border: 1px solid rgba(138, 180, 248, 0.28);
                    border-radius: 8px;
                    padding: 5px;
                    font-size: 12px;
                }
                QMenu::item { padding: 6px 14px; border-radius: 5px; }
                QMenu::item:selected { background: rgba(138, 180, 248, 0.20); color: #ffffff; }
                QMenu::separator { height: 1px; background: rgba(255, 255, 255, 0.10); margin: 4px 8px; }
                """
            )
        else:
            menu.setStyleSheet(
                """
                QMenu {
                    background: #ffffff;
                    color: #202124;
                    border: 1px solid rgba(0, 0, 0, 0.14);
                    border-radius: 8px;
                    padding: 5px;
                    font-size: 12px;
                }
                QMenu::item { padding: 6px 14px; border-radius: 5px; }
                QMenu::item:selected { background: rgba(26, 115, 232, 0.14); color: #1a73e8; }
                QMenu::separator { height: 1px; background: rgba(0, 0, 0, 0.08); margin: 4px 8px; }
                """
            )

        act_copy = menu.addAction("Copy message text")
        act_json = menu.addAction("Copy full JSON & metadata")
        act_meta = menu.addAction("Hide technical metadata" if self._show_meta else "Show technical metadata")
        menu.addSeparator()
        act_reply = menu.addAction(f"Reply to {self._sender}")
        menu.addSeparator()
        act_exp_all = menu.addAction("Expand all visible")
        act_col_all = menu.addAction("Collapse all")

        chosen = menu.exec(QCursor.pos())
        if chosen is act_copy:
            self._copy_body()
        elif chosen is act_json:
            self._copy_json()
        elif chosen is act_meta:
            self._toggle_meta()
        elif chosen is act_reply:
            self.replyRequested.emit(self._sender)
        elif chosen is act_exp_all:
            self.expandAllRequested.emit()
        elif chosen is act_col_all:
            self.collapseAllRequested.emit()

    def set_dark_theme(self, dark: bool) -> None:
        self._dark = bool(dark)
        self._apply_styles()
        self.update()

    def _apply_styles(self) -> None:
        c1, c2 = _agent_colors(self._sender)
        delivered = bool(self.row.get("delivered_at"))
        if self._dark:
            chev_fg = "#93c5fd" if self._expanded else "#7c8598"
            ts_fg = "#9aa4b6" if self._expanded else "#858e9e"
            prev_fg = "#9aa3b2"
            meta_fg = "#8b97ad"
            pill_bg = (
                "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 rgba(59,130,246,0.34), stop:1 rgba(129,140,248,0.34))"
                if self._expanded
                else "rgba(255, 255, 255, 0.06)"
            )
            pill_border = f"{c1}" if self._expanded else "rgba(255, 255, 255, 0.09)"
            pill_fg = "#e0f2fe" if self._expanded else "#d6dce8"
            st_bg = "rgba(52, 211, 153, 0.14)" if delivered else "rgba(245, 158, 11, 0.16)"
            st_fg = "#6ee7b7" if delivered else "#fcd34d"
            act_bg = "rgba(255, 255, 255, 0.05)"
            act_border = "rgba(255, 255, 255, 0.10)"
            act_fg = "#9aa4b6"
            act_hover_bg = "rgba(138, 180, 248, 0.18)"
            act_hover_fg = "#ffffff"
        else:
            chev_fg = "#1a73e8" if self._expanded else "#7b8794"
            ts_fg = "#526071"
            prev_fg = "#5f6b7a"
            meta_fg = "#64748b"
            pill_bg = (
                "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 rgba(37,99,235,0.14), stop:1 rgba(99,102,241,0.16))"
                if self._expanded
                else "rgba(15, 23, 42, 0.05)"
            )
            pill_border = "rgba(37, 99, 235, 0.45)" if self._expanded else "rgba(15, 23, 42, 0.10)"
            pill_fg = "#1e3a8a" if self._expanded else "#334155"
            st_bg = "rgba(16, 185, 129, 0.12)" if delivered else "rgba(245, 158, 11, 0.14)"
            st_fg = "#047857" if delivered else "#b45309"
            act_bg = "rgba(15, 23, 42, 0.04)"
            act_border = "rgba(15, 23, 42, 0.10)"
            act_fg = "#475569"
            act_hover_bg = "rgba(26, 115, 232, 0.12)"
            act_hover_fg = "#1a73e8"

        self.chevron.setStyleSheet(f"color: {chev_fg}; font-size: 12px; font-weight: 700; background: transparent;")
        self.ts_label.setStyleSheet(
            f"color: {ts_fg}; font-family: 'DejaVu Sans Mono', monospace; font-size: 11px; background: transparent;"
        )
        self.route_pill.setStyleSheet(
            f"background: {pill_bg}; color: {pill_fg}; border: 1px solid {pill_border};"
            f"border-radius: 10px; padding: 2px 9px; font-size: 11.5px; font-weight: 600;"
        )
        self.preview_label.setStyleSheet(f"color: {prev_fg}; font-size: 12px; background: transparent;")
        self.state_pill.setStyleSheet(
            f"background: {st_bg}; color: {st_fg}; border-radius: 8px; padding: 2px 7px; font-size: 10.5px; font-weight: 600;"
        )
        self.meta_label.setStyleSheet(
            f"color: {meta_fg}; font-family: 'DejaVu Sans Mono', monospace; font-size: 10.5px; background: transparent;"
        )
        self.copied_badge.setStyleSheet(
            f"color: {st_fg}; font-size: 11px; font-weight: 600; background: transparent;"
        )
        self.action_pill.setStyleSheet(
            f"QFrame#CardActionPill {{ background: {act_bg}; border: 1px solid {act_border}; border-radius: 8px; }}"
            f"QToolButton#CardActionBtn {{ background: transparent; color: {act_fg}; border: none; border-radius: 5px; font-size: 12px; }}"
            f"QToolButton#CardActionBtn:hover {{ background: {act_hover_bg}; color: {act_hover_fg}; }}"
        )
        self.body_view.setHtml(_format_body_html(self._plain_body, self._dark))
        if self._expanded:
            self._sync_expanded_height()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        radius = 12.0

        path = QPainterPath()
        path.addRoundedRect(r, radius, radius)

        if self._dark:
            if self._expanded:
                bg = QColor(24, 27, 34, 248)
            elif self._hovered:
                bg = QColor(31, 35, 44, 242)
            else:
                bg = QColor(24, 26, 32, 232)
        else:
            if self._expanded:
                bg = QColor(255, 255, 255, 252)
            elif self._hovered:
                bg = QColor(248, 251, 255, 248)
            else:
                bg = QColor(255, 255, 255, 238)

        p.fillPath(path, bg)

        # Ambient interior aurora wash when expanded or newly arrived
        if self._expanded:
            p.save()
            p.setClipPath(path)
            wash = QLinearGradient(r.left(), r.top(), r.left() + 110.0, r.top() + 30.0)
            if self._dark:
                wash.setColorAt(0.0, QColor(56, 189, 248, 34))
                wash.setColorAt(0.45, QColor(99, 102, 241, 16))
                wash.setColorAt(1.0, QColor(0, 0, 0, 0))
            else:
                wash.setColorAt(0.0, QColor(37, 99, 235, 22))
                wash.setColorAt(0.5, QColor(99, 102, 241, 8))
                wash.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.fillRect(r, wash)

            # Flowing iridescent left accent beam
            shift = 0.5 + 0.5 * math.sin(self._phase * 1.1)
            beam_grad = QLinearGradient(r.left(), r.top(), r.left(), r.bottom())
            beam_grad.setColorAt(0.0, QColor("#38bdf8"))
            beam_grad.setColorAt(max(0.15, min(0.85, 0.35 + 0.25 * shift)), QColor("#60a5fa"))
            beam_grad.setColorAt(1.0, QColor("#a78bfa"))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(beam_grad)
            p.drawRect(QRectF(r.left(), r.top(), 3.6, r.height()))
            p.restore()

            # Glowing outer card rim
            rim = QLinearGradient(r.left(), r.top(), r.right(), r.bottom())
            if self._dark:
                rim.setColorAt(0.0, QColor(96, 165, 250, 175))
                rim.setColorAt(0.5, QColor(129, 140, 248, 95))
                rim.setColorAt(1.0, QColor(56, 189, 248, 70))
            else:
                rim.setColorAt(0.0, QColor(37, 99, 235, 160))
                rim.setColorAt(0.6, QColor(99, 102, 241, 90))
                rim.setColorAt(1.0, QColor(37, 99, 235, 70))
            p.setPen(QPen(QBrush(rim), 1.25))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        else:
            if self._hovered:
                border_col = QColor(129, 140, 248, 105) if self._dark else QColor(37, 99, 235, 95)
            else:
                border_col = QColor(255, 255, 255, 22) if self._dark else QColor(15, 23, 42, 24)
            p.setPen(QPen(border_col, 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)

        # Fresh live-arrival aurora shimmer pulse
        if self._new_glow > 0.0:
            p.save()
            p.setClipPath(path)
            alpha = int(85 * self._new_glow)
            shimmer = QLinearGradient(r.left(), r.top(), r.right(), r.bottom())
            shimmer.setColorAt(0.0, QColor(56, 189, 248, alpha))
            shimmer.setColorAt(0.5, QColor(167, 139, 250, alpha))
            shimmer.setColorAt(1.0, QColor(52, 211, 153, int(alpha * 0.7)))
            p.fillRect(r, shimmer)
            p.restore()
        p.end()


class _ComposerShell(QFrame):
    """Floating glass composer card with luminous indigo/cyan focus glow."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("McpComposerShell")
        self._dark = True
        self._focused = False
        self._pulse = 0.0

    def set_dark_theme(self, dark: bool) -> None:
        self._dark = bool(dark)
        self.update()

    def set_focused(self, focused: bool) -> None:
        if self._focused != focused:
            self._focused = focused
            self.update()

    def trigger_pulse(self) -> None:
        self._pulse = 1.0
        self.update()

    def decay_pulse(self, dt: float) -> None:
        if self._pulse > 0.0:
            self._pulse = max(0.0, self._pulse - dt * 1.4)
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        path = QPainterPath()
        path.addRoundedRect(r, 16.0, 16.0)

        bg = QColor(24, 26, 33, 248) if self._dark else QColor(255, 255, 255, 252)
        p.fillPath(path, bg)

        if self._focused or self._pulse > 0.0:
            boost = max(1.0 if self._focused else 0.0, self._pulse)
            grad = QLinearGradient(r.left(), r.top(), r.right(), r.bottom())
            grad.setColorAt(0.0, QColor(139, 92, 246, int(190 * boost)))
            grad.setColorAt(0.5, QColor(96, 165, 250, int(170 * boost)))
            grad.setColorAt(1.0, QColor(56, 189, 248, int(160 * boost)))
            p.setPen(QPen(QBrush(grad), 1.4))
        else:
            border = QColor(255, 255, 255, 28) if self._dark else QColor(15, 23, 42, 32)
            p.setPen(QPen(border, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.end()


class MessageEditor(QPlainTextEdit):
    submitted = Signal()
    focusChanged = Signal(bool)

    def keyPressEvent(self, event):
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and event.modifiers() == Qt.KeyboardModifier.NoModifier):
            self.submitted.emit()
            event.accept()
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event):
        self.focusChanged.emit(True)
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self.focusChanged.emit(False)
        super().focusOutEvent(event)



class _ChatBubbleCard(QWidget):
    """One hub message as a chat row (Andy's 12-12 mockup): avatar, "Name (sender → recipient)", time and
    delivery state, then a bubble holding a collapsible "summary • TYPE" section with the payload.
    Messages from this dashboard's own participant sit on the right with a tinted bubble; others on the left.
    Same interface as _MessageCard (signals, set_expanded/is_expanded/set_phase/set_dark_theme)."""

    toggled = Signal(object, bool)      # (card, multi_mode)
    replyRequested = Signal(str)        # sender name
    copyFeedback = Signal(str)          # short toast message
    expandAllRequested = Signal()
    collapseAllRequested = Signal()

    def __init__(self, row: dict, *, own: bool = False, dark: bool = True, highlight_new: bool = False,
                 parent=None) -> None:
        super().__init__(parent)
        self.row = row
        self.msg_id = row["id"]
        self._own = own
        self._dark = dark
        self._expanded = False
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        payload = row.get("payload", "")
        self._plain_body = _payload_to_text(payload)
        text = payload.get("text") if isinstance(payload, dict) else None
        kind = payload.get("type") if isinstance(payload, dict) else None
        summary = _preview_line(text if isinstance(text, str) and text else self._plain_body)
        self._sender = str(row.get("sender", "")) or "?"
        self._recipient = str(row.get("recipient", "")) or "?"
        try:
            ts = datetime.fromisoformat(row["accepted_at"]).astimezone().strftime("%m/%d %H:%M")
        except Exception:
            ts = str(row.get("accepted_at", ""))[:16]
        state = "Delivered" if row.get("delivered_at") else "Queued"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 4, 0, 6)
        outer.setSpacing(8)
        align = Qt.AlignmentFlag.AlignRight if own else Qt.AlignmentFlag.AlignLeft

        # --- who / when ---
        head = QHBoxLayout()
        head.setSpacing(10)
        self.avatar = QLabel(self._sender[:1].upper(), self)
        self.avatar.setFixedSize(34, 34)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        names = QVBoxLayout()
        names.setSpacing(1)
        self.name_label = QLabel(f"<b>{html.escape(self._sender.capitalize())}</b> "
                                 f"<span>({html.escape(self._sender)} → {html.escape(self._recipient)})</span>", self)
        self.meta_label = QLabel(f"{ts} • {state} #{row.get('send_order', '?')}", self)
        for label in (self.name_label, self.meta_label):
            label.setAlignment(align)
            names.addWidget(label)
        if own:
            head.addStretch(1)
            head.addLayout(names)
            head.addWidget(self.avatar)
        else:
            head.addWidget(self.avatar)
            head.addLayout(names)
            head.addStretch(1)
        outer.addLayout(head)

        # --- bubble ---
        self.bubble = QFrame(self)
        self.bubble.setObjectName("McpBubble")
        bl = QVBoxLayout(self.bubble)
        bl.setContentsMargins(14, 14, 14, 12)
        bl.setSpacing(10)
        self.section = QFrame(self.bubble)
        self.section.setObjectName("McpBubbleSection")
        sl = QVBoxLayout(self.section)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        self.title_row = QWidget(self.section)
        self.title_row.setObjectName("McpBubbleTitle")
        self.title_row.setCursor(Qt.CursorShape.PointingHandCursor)
        self.title_row.installEventFilter(self)
        tl = QHBoxLayout(self.title_row)
        tl.setContentsMargins(12, 8, 12, 8)
        self.title_label = QLabel(self.title_row)
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._title_html = (f"{html.escape(summary)}"
                            + (f" <span style='opacity:.6'>• {html.escape(str(kind))}</span>" if kind else ""))
        self.chevron = QLabel("⌄", self.title_row)
        tl.addWidget(self.title_label, 1)
        tl.addWidget(self.chevron)
        sl.addWidget(self.title_row)
        self.body_label = QLabel(self._plain_body, self.section)
        self.body_label.setObjectName("McpBubbleBody")
        self.body_label.setWordWrap(True)
        self.body_label.setTextFormat(Qt.TextFormat.PlainText)
        self.body_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body_label.setFont(QFont("monospace", 10))
        sl.addWidget(self.body_label)
        bl.addWidget(self.section)

        self.actions = QWidget(self.bubble)
        al = QHBoxLayout(self.actions)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(8)
        self.copy_btn = QToolButton(self.actions)
        self.copy_btn.setText("❐")
        self.copy_btn.setToolTip("Copy message")
        self.fold_btn = QToolButton(self.actions)
        self.fold_btn.setText("—")
        self.fold_btn.setToolTip("Collapse")
        self.more_btn = QToolButton(self.actions)
        self.more_btn.setText("⌄")
        self.more_btn.setToolTip("More")
        for b in (self.copy_btn, self.fold_btn, self.more_btn):
            b.setObjectName("McpBubbleBtn")
            b.setFixedSize(32, 32)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            al.addWidget(b)
        al.addStretch(1)
        bl.addWidget(self.actions)

        self.bubble.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        brow = QHBoxLayout()
        if own:
            brow.addStretch(1)
        brow.addWidget(self.bubble, 3)          # up to 74% of the row (resizeEvent), the rest is space
        if not own:
            brow.addStretch(1)
        outer.addLayout(brow)

        self.copy_btn.clicked.connect(self._copy_body)
        self.fold_btn.clicked.connect(lambda: self.toggled.emit(self, False))
        self.more_btn.clicked.connect(self._open_more_menu)
        tip = f"Conversation: {row.get('conversation_id', '—')}"
        if row.get("in_reply_to"):
            tip += f"\nIn reply to: {row['in_reply_to']}"
        self.title_row.setToolTip(tip)
        self._apply_styles()
        self.set_expanded(False, animate=False)

    # --- interface shared with _MessageCard ---
    def eventFilter(self, obj, event) -> bool:
        if obj is self.title_row and event.type() == QEvent.Type.MouseButtonRelease:
            multi = bool(event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier))
            self.toggled.emit(self, multi)
            return True
        return super().eventFilter(obj, event)

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool, *, animate: bool = True) -> None:
        self._expanded = expanded
        self.body_label.setVisible(expanded)
        self.actions.setVisible(expanded)
        self.title_label.setText(("▼ " if expanded else "▶ ") + self._title_html)
        self.chevron.setText("⌃" if expanded else "⌄")

    def set_phase(self, phase: float, dt: float) -> None:
        pass

    def set_dark_theme(self, dark: bool) -> None:
        self._dark = dark
        self._apply_styles()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.bubble.setMaximumWidth(max(260, int(self.width() * 0.74)))

    def _copy_body(self) -> None:
        QApplication.clipboard().setText(self._plain_body)
        self.copyFeedback.emit("Copied message")

    def _open_more_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction(f"Reply to {self._sender}", lambda: self.replyRequested.emit(self._sender))
        menu.addAction("Copy JSON", lambda: (QApplication.clipboard().setText(
            json.dumps(self.row, ensure_ascii=False, indent=2, default=str)), self.copyFeedback.emit("Copied JSON")))
        menu.addSeparator()
        menu.addAction("Expand all", self.expandAllRequested.emit)
        menu.addAction("Collapse all", self.collapseAllRequested.emit)
        menu.exec(self.more_btn.mapToGlobal(self.more_btn.rect().bottomLeft()))

    def _apply_styles(self) -> None:
        c1, c2 = _agent_colors(self._sender)
        if self._dark:
            fg, muted, line = "#e5e7eb", "#9ca3af", "#2f333b"
            bubble = "rgba(76, 58, 150, 0.30)" if self._own else "#15171c"
            bubble_line = "rgba(139, 120, 230, 0.35)" if self._own else line
            section = "rgba(10, 10, 20, 0.35)" if self._own else "#0f1115"
        else:
            fg, muted, line = "#111827", "#6b7280", "#d1d5db"
            bubble = "rgba(124, 92, 246, 0.12)" if self._own else "#ffffff"
            bubble_line = "rgba(124, 92, 246, 0.35)" if self._own else line
            section = "rgba(255, 255, 255, 0.6)" if self._own else "#f6f7f9"
        self.avatar.setStyleSheet(f"background: {QColor(c1).darker(260).name()}; color: {fg}; border-radius: 17px;"
                                  f"border: 1px solid {line}; font-weight: 600;")
        self.name_label.setStyleSheet(f"color: {fg}; font-size: 14px;")
        self.meta_label.setStyleSheet(f"color: {muted}; font-size: 12px;")
        self.bubble.setStyleSheet(
            f"#McpBubble {{ background: {bubble}; border: 1px solid {bubble_line}; border-radius: 18px; }}"
            f"#McpBubbleSection {{ background: {section}; border: 1px solid {bubble_line}; border-radius: 10px; }}"
            f"#McpBubbleTitle {{ border-bottom: 1px solid {bubble_line}; }}"
            f"QLabel {{ color: {fg}; background: transparent; border: none; font-size: 14px; }}"
            f"#McpBubbleBody {{ padding: 12px 14px; }}"
            f"#McpBubbleBtn {{ color: {fg}; background: transparent; border: 1px solid {line}; border-radius: 8px; }}"
            f"#McpBubbleBtn:hover {{ border-color: {muted}; }}")


class McpChatPanel(QWidget):
    dashboardRequested = Signal()
    mentionRequested = Signal(str)      # Reply with the composer hidden: the dashboard's shared input takes "@name "

    def __init__(self, parent=None, dashboard_user=""):
        super().__init__(parent)
        self.setObjectName("McpChatPanelRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self.pages = [None]  # Exclusive send_order upper bounds; None follows the live head.
        # Only messages after view_floor (a send_order) are shown: set to the newest message when the
        # dashboard starts, and again by "Clear view". None until that first lookup has answered.
        self.view_floor = None
        self.view_cleared = False
        self.rows = []
        self._cards: list[_MessageCard] = []
        self._expanded_ids: set[str] = set()
        self._seen_ids: set[str] = set()
        self._dark_theme = True
        self._anim_t0 = time.monotonic()
        self._anim_last = self._anim_t0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ======================== 1. TOP HEADER BAR ========================
        self.header = _HubHeader(self)
        hdr = QHBoxLayout(self.header)
        hdr.setContentsMargins(16, 12, 14, 12)
        hdr.setSpacing(8)

        self.sparkle = _SparkleBadge(self.header)
        self.title_label = QLabel("Void • MCP Chat", self.header)
        self.title_label.setObjectName("McpHubTitle")

        self.pulse_dot = _LivePulseDot(self.header)
        self.status = QLabel("Loading messages…", self.header)
        self.status.setObjectName("McpHubStatus")

        self.newer = QPushButton("Newer", self.header)
        self.older = QPushButton("Older", self.header)
        self.dashboard_btn = QPushButton("Dashboard", self.header)
        self.clear_view_btn = QPushButton("Clear view", self.header)
        self.clear_view_btn.setToolTip("Hide the messages shown so far (nothing is deleted); new ones still appear")
        for button in (self.clear_view_btn, self.newer, self.older, self.dashboard_btn):
            button.setObjectName("McpHeaderPillBtn")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFixedHeight(27)
        self.newer.setEnabled(False)
        self.older.setEnabled(False)

        hdr.addWidget(self.sparkle)
        hdr.addWidget(self.title_label)
        hdr.addSpacing(4)
        hdr.addWidget(self.pulse_dot)
        hdr.addWidget(self.status)
        hdr.addStretch(1)
        hdr.addWidget(self.clear_view_btn)
        hdr.addWidget(self.newer)
        hdr.addWidget(self.older)
        hdr.addWidget(self.dashboard_btn)
        root.addWidget(self.header)

        # ==================== 2. ACCORDION CARD FEED ====================
        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("McpFeedScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.feed_host = QWidget(self.scroll)
        self.feed_host.setObjectName("McpFeedHost")
        self.feed_layout = QVBoxLayout(self.feed_host)
        self.feed_layout.setContentsMargins(14, 12, 14, 12)
        self.feed_layout.setSpacing(8)

        self.intro_label = QLabel(
            "<b>MCP Chat</b> shows messages between the agents on the Zeus hub that arrived after the dashboard "
            "started. <b>Clear view</b> hides what is on screen; nothing is deleted.", self.feed_host)
        self.intro_label.setObjectName("McpIntroLabel")
        self.intro_label.setWordWrap(True)
        self.intro_label.setContentsMargins(4, 2, 4, 10)
        self.feed_layout.addWidget(self.intro_label)
        self.empty_label = QLabel("Waiting for agent traffic on Zeus…", self.feed_host)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setObjectName("McpEmptyLabel")
        self.feed_layout.addWidget(self.empty_label)
        self.feed_layout.addStretch(1)

        self.scroll.setWidget(self.feed_host)
        root.addWidget(self.scroll, 1)

        self.newer.clicked.connect(self._newer)
        self.older.clicked.connect(self._older)
        self.dashboard_btn.clicked.connect(self._go_dashboard)

        # =================== 3. FLOATING GLASS COMPOSER ===================
        self.manager = ChatManager(dashboard_user, self)
        self.sending = False
        self.attempt = None

        self.composer_wrap = composer_wrap = QWidget(self)
        cw_lay = QVBoxLayout(composer_wrap)
        cw_lay.setContentsMargins(14, 4, 14, 14)
        cw_lay.setSpacing(0)

        self.composer_shell = _ComposerShell(composer_wrap)
        comp = QVBoxLayout(self.composer_shell)
        comp.setContentsMargins(12, 10, 12, 10)
        comp.setSpacing(6)

        # Top pill row inside composer: From:<sender>  To:[Select participant v]  [status toast]
        pill_row = QHBoxLayout()
        pill_row.setContentsMargins(0, 0, 0, 0)
        pill_row.setSpacing(8)

        self.from_pill = QLabel(f"From:  {self.manager.sender or '—'}", self.composer_shell)
        self.from_pill.setObjectName("McpFromPill")

        self.to_prefix = QLabel("To:", self.composer_shell)
        self.to_prefix.setObjectName("McpToPrefix")

        self.recipient = QComboBox(self.composer_shell)
        self.recipient.setObjectName("McpRecipientCombo")
        self.recipient.setPlaceholderText("Select participant")
        self.recipient.setMinimumWidth(148)
        self.recipient.setMaximumWidth(220)
        self.recipient.setFixedHeight(26)
        self.recipient.setCursor(Qt.CursorShape.PointingHandCursor)

        self.send_status = QLabel(self.composer_shell)
        self.send_status.setObjectName("McpSendStatus")
        self.send_status.setTextFormat(Qt.TextFormat.PlainText)
        self.send_status.setWordWrap(False)
        self.send_status.hide()

        pill_row.addWidget(self.from_pill)
        pill_row.addWidget(self.to_prefix)
        pill_row.addWidget(self.recipient)
        pill_row.addStretch(1)
        pill_row.addWidget(self.send_status)
        comp.addLayout(pill_row)

        # Bottom input row inside composer: [MessageEditor]  [+] [⟳] [→]
        input_row = QHBoxLayout()
        input_row.setContentsMargins(2, 2, 0, 0)
        input_row.setSpacing(6)

        self.editor = MessageEditor(self.composer_shell)
        self.editor.setObjectName("McpMessageEditor")
        self.editor.setPlaceholderText("Message · Shift+Enter for a new line")
        self.editor.setMinimumHeight(34)
        self.editor.setMaximumHeight(92)
        self.editor.setFrameShape(QFrame.Shape.NoFrame)

        self.attach_btn = QToolButton(self.composer_shell)
        self.attach_btn.setObjectName("McpComposerIconBtn")
        self.attach_btn.setText("+")
        self.attach_btn.setToolTip("Insert workspace file path into message")
        self.attach_btn.setFixedSize(28, 28)
        self.attach_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        self.refresh_btn = QToolButton(self.composer_shell)
        self.refresh_btn.setObjectName("McpComposerIconBtn")
        self.refresh_btn.setText("⟳")
        self.refresh_btn.setToolTip("Refresh live ledger now")
        self.refresh_btn.setFixedSize(28, 28)
        self.refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        self.send_button = _MagicSendButton(self.composer_shell)

        input_row.addWidget(self.editor, 1)
        input_row.addWidget(self.attach_btn, 0, Qt.AlignmentFlag.AlignBottom)
        input_row.addWidget(self.refresh_btn, 0, Qt.AlignmentFlag.AlignBottom)
        input_row.addWidget(self.send_button, 0, Qt.AlignmentFlag.AlignBottom)
        comp.addLayout(input_row)

        cw_lay.addWidget(self.composer_shell)
        root.addWidget(composer_wrap)

        # Wire composer & ChatManager signals
        self.send_button.clicked.connect(self._send)
        self.editor.submitted.connect(self._send)
        self.editor.textChanged.connect(self._on_editor_changed)
        self.editor.focusChanged.connect(self.composer_shell.set_focused)
        self.recipient.currentIndexChanged.connect(self._update_send)
        self.attach_btn.clicked.connect(self._insert_file_path)
        self.refresh_btn.clicked.connect(self._manual_refresh)
        self.manager.rosterChanged.connect(self._roster)
        self.manager.sendFinished.connect(self._sent)
        self._update_send()

        # Ledger query process (unchanged PostgreSQL contract)
        self.query = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PGCONNECT_TIMEOUT", "4")
        env.insert("PGOPTIONS", "-c default_transaction_read_only=on -c statement_timeout=5000")
        env.insert("PGCLIENTENCODING", "UTF8")
        self.query.setProcessEnvironment(env)
        self.query.finished.connect(self._finished)
        self.query.errorOccurred.connect(self._process_error)
        self.floor_query = QProcess(self)
        self.floor_query.setProcessEnvironment(env)
        self.floor_query.finished.connect(self._floor_finished)
        self.floor_query.errorOccurred.connect(
            lambda e: e == QProcess.ProcessError.FailedToStart and self._unavailable(self.floor_query.errorString()))
        self.clear_view_btn.clicked.connect(self._clear_view)
        self._fetch_floor()
        self.timer = QTimer(self, interval=5000)
        self.timer.timeout.connect(self.refresh)
        self.deadline = QTimer(self, singleShot=True, interval=10000)
        self.deadline.timeout.connect(self.query.kill)

        # Ambient animation timer (30 fps; only runs while panel is visible)
        self._fx_timer = QTimer(self, interval=33)
        self._fx_timer.timeout.connect(self._tick_fx)

        self._toast_timer = QTimer(self, singleShot=True, interval=3500)
        self._toast_timer.timeout.connect(self._clear_transient_status)

        self.set_dark_theme(True)

    # -------------------------------------------------------- FX & Actions

    def _tick_fx(self) -> None:
        now = time.monotonic()
        dt = min(0.1, max(0.0, now - self._anim_last))
        self._anim_last = now
        phase = now - self._anim_t0

        self.sparkle.set_phase(phase)
        self.pulse_dot.set_phase(phase)
        self.header.set_phase(phase)
        self.send_button.set_phase(phase)
        self.composer_shell.decay_pulse(dt)
        for card in self._cards:
            card.set_phase(phase, dt)

    def _go_dashboard(self) -> None:
        self.dashboardRequested.emit()
        win = self.window()
        if win is not None and hasattr(win, "_switch_tab"):
            win._switch_tab(0)

    def _on_editor_changed(self) -> None:
        doc_h = int(self.editor.document().size().height())
        line_h = max(18, QFontMetrics(self.editor.font()).lineSpacing())
        target = max(34, min(92, doc_h * line_h + 10))
        if self.editor.height() != target:
            self.editor.setFixedHeight(target)
        self._update_send()

    def _insert_file_path(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Insert File Path",
            "/python",
            "All Files (*)",
        )
        if path:
            cur = self.editor.toPlainText()
            prefix = " " if cur and not cur.endswith((" ", "\n")) else ""
            self.editor.insertPlainText(f"{prefix}{path}")
            self.editor.setFocus()

    def _manual_refresh(self) -> None:
        self.refresh()
        self._show_status_toast("Syncing ledger…", transient=True)

    def set_composer_visible(self, visible: bool) -> None:
        """v7_dashboard_02 has one input for the whole dashboard, so this panel's own box is hidden there."""
        self.composer_wrap.setVisible(visible)

    def _reply_to_sender(self, sender: str) -> None:
        if not self.composer_wrap.isVisible():
            self.mentionRequested.emit(sender)
            return
        idx = self.recipient.findText(sender)
        if idx >= 0:
            self.recipient.setCurrentIndex(idx)
        self.editor.setFocus()
        self.composer_shell.trigger_pulse()

    def _show_status_toast(self, text: str, *, transient: bool = False, is_error: bool = False) -> None:
        if not text:
            self.send_status.clear()
            self.send_status.hide()
            return
        self.send_status.setProperty("isError", bool(is_error))
        self.send_status.setText(text)
        self.send_status.show()
        self._restyle_status_badge()
        if transient:
            self._toast_timer.start()
        else:
            self._toast_timer.stop()

    def _clear_transient_status(self) -> None:
        if not self.send_status.property("rosterError") and not self.sending:
            self.send_status.clear()
            self.send_status.hide()

    def _restyle_status_badge(self) -> None:
        err = bool(self.send_status.property("isError") or self.send_status.property("rosterError"))
        if self._dark_theme:
            fg = "#fda4af" if err else "#7dd3fc"
        else:
            fg = "#be123c" if err else "#1d4ed8"
        self.send_status.setStyleSheet(f"color: {fg}; font-size: 11px; font-weight: 600; background: transparent;")

    # ---------------------------------------------------- Roster & Sending

    def _roster(self, members, reason):
        previous = self.recipient.currentText()
        self.recipient.clear()
        self.recipient.addItems([name for name in members if name != self.manager.sender])
        self.recipient.setCurrentIndex(self.recipient.findText(previous))
        has_err = bool(reason or self.manager.sender not in members)
        self.send_status.setProperty("rosterError", has_err)
        if has_err:
            self._show_status_toast(
                reason or "Choose a registered sender with --user or MX_CHAT_PARTICIPANT.",
                transient=False,
                is_error=True,
            )
        else:
            self._clear_transient_status()
        self._update_send()

    def _update_send(self):
        can_send = bool(
            not self.sending
            and self.editor.toPlainText().strip()
            and self.manager.sender in self.manager.members
            and self.recipient.currentText() in self.manager.members
        )
        self.send_button.setEnabled(can_send)

    def _send(self):
        if not self.send_button.isEnabled():
            return
        recipient, body = self.recipient.currentText(), self.editor.toPlainText().strip()
        if self.attempt is None or self.attempt[:2] != (recipient, body):
            self.attempt = (recipient, body, str(uuid.uuid4()))
        self.sending = True
        self.editor.setReadOnly(True)
        self.recipient.setEnabled(False)
        self.send_button.set_sending(True)
        self._update_send()
        self._show_status_toast("Sending…", transient=False)
        self.manager.send(*self.attempt)

    def _sent(self, ok, result):
        self.sending = False
        self.editor.setReadOnly(False)
        self.recipient.setEnabled(True)
        self.send_button.set_sending(False)
        if ok:
            self.attempt = None
            self.editor.clear()
            self._show_status_toast(f"✓ Queued for {result}", transient=True)
            self.pages = [None]
            if self.isVisible():
                self.refresh()
        else:
            self._show_status_toast(f"Send failed: {result}", transient=False, is_error=True)
        self._update_send()

    # --------------------------------------------------------------- Theme

    def set_dark_theme(self, dark):
        self._dark_theme = bool(dark)
        self.sparkle.set_dark_theme(self._dark_theme)
        self.header.set_dark_theme(self._dark_theme)
        self.composer_shell.set_dark_theme(self._dark_theme)
        self.send_button.set_dark_theme(self._dark_theme)

        if self._dark_theme:
            root_bg = "rgba(16, 17, 21, 0.97)"
            fg = "#edf2fb"
            muted = "#94a3b8"
            pill_bg = "rgba(255, 255, 255, 0.06)"
            pill_border = "rgba(255, 255, 255, 0.12)"
            pill_hover = "rgba(129, 140, 248, 0.20)"
            pill_hover_border = "rgba(129, 140, 248, 0.45)"
            pill_disabled = "#525a6a"
            combo_bg = "rgba(255, 255, 255, 0.06)"
            popup_bg = "#1c1f27"
            popup_sel = "rgba(99, 102, 241, 0.28)"
            scroll_handle = "rgba(148, 163, 184, 0.26)"
            scroll_hover = "rgba(138, 180, 248, 0.48)"
            icon_fg = "#9aa4b6"
            icon_hover = "#ffffff"
        else:
            root_bg = "rgba(244, 247, 252, 0.97)"
            fg = "#18202c"
            muted = "#5b6778"
            pill_bg = "rgba(255, 255, 255, 0.92)"
            pill_border = "rgba(15, 23, 42, 0.12)"
            pill_hover = "rgba(37, 99, 235, 0.10)"
            pill_hover_border = "rgba(37, 99, 235, 0.40)"
            pill_disabled = "#9aa5b1"
            combo_bg = "rgba(15, 23, 42, 0.05)"
            popup_bg = "#ffffff"
            popup_sel = "rgba(37, 99, 235, 0.14)"
            scroll_handle = "rgba(100, 116, 139, 0.26)"
            scroll_hover = "rgba(37, 99, 235, 0.46)"
            icon_fg = "#475569"
            icon_hover = "#1a73e8"

        self.setStyleSheet(
            f"""
            QWidget#McpChatPanelRoot {{
                background: {root_bg};
                color: {fg};
            }}
            QScrollArea#McpFeedScroll, QWidget#McpFeedHost {{
                background: transparent;
                border: none;
            }}
            QLabel#McpHubTitle {{
                color: {fg};
                font-family: 'Noto Sans', sans-serif;
                font-size: 14px;
                font-weight: 700;
                background: transparent;
            }}
            QLabel#McpHubStatus {{
                color: {muted};
                font-size: 12px;
                font-weight: 500;
                background: transparent;
            }}
            QLabel#McpIntroLabel {{
                color: {fg};
                font-size: 14px;
                background: transparent;
            }}
            QLabel#McpEmptyLabel {{
                color: {muted};
                font-size: 13px;
                padding: 36px 12px;
                background: transparent;
            }}
            QPushButton#McpHeaderPillBtn {{
                background: {pill_bg};
                color: {fg};
                border: 1px solid {pill_border};
                border-radius: 13px;
                padding: 0 12px;
                font-size: 11.5px;
                font-weight: 600;
            }}
            QPushButton#McpHeaderPillBtn:hover:enabled {{
                background: {pill_hover};
                border: 1px solid {pill_hover_border};
            }}
            QPushButton#McpHeaderPillBtn:disabled {{
                color: {pill_disabled};
                border: 1px solid rgba(128, 128, 128, 0.12);
            }}
            QLabel#McpFromPill {{
                background: {combo_bg};
                color: {fg};
                border: 1px solid {pill_border};
                border-radius: 12px;
                padding: 3px 10px;
                font-size: 11.5px;
                font-weight: 600;
            }}
            QLabel#McpToPrefix {{
                color: {muted};
                font-size: 11.5px;
                font-weight: 600;
                background: transparent;
            }}
            QComboBox#McpRecipientCombo {{
                background: {combo_bg};
                color: {fg};
                border: 1px solid {pill_border};
                border-radius: 12px;
                padding: 2px 10px;
                font-size: 11.5px;
                font-weight: 600;
            }}
            QComboBox#McpRecipientCombo:hover {{
                border: 1px solid {pill_hover_border};
            }}
            QComboBox#McpRecipientCombo::drop-down {{
                border: none;
                width: 20px;
            }}
            QComboBox#McpRecipientCombo QAbstractItemView {{
                background: {popup_bg};
                color: {fg};
                border: 1px solid {pill_hover_border};
                border-radius: 8px;
                selection-background-color: {popup_sel};
                selection-color: {fg};
                padding: 4px;
                outline: none;
            }}
            QPlainTextEdit#McpMessageEditor {{
                background: transparent;
                color: {fg};
                border: none;
                font-family: 'Noto Sans', sans-serif;
                font-size: 13px;
                padding: 4px 2px;
            }}
            QToolButton#McpComposerIconBtn {{
                background: transparent;
                color: {icon_fg};
                border: none;
                border-radius: 14px;
                font-size: 15px;
                font-weight: 600;
            }}
            QToolButton#McpComposerIconBtn:hover {{
                background: {pill_hover};
                color: {icon_hover};
            }}
            QScrollBar:vertical {{
                background: transparent;
                width: 7px;
                margin: 4px 2px 4px 0;
            }}
            QScrollBar::handle:vertical {{
                background: {scroll_handle};
                border-radius: 3px;
                min-height: 28px;
            }}
            QScrollBar::handle:vertical:hover {{
                background: {scroll_hover};
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: none;
                height: 0px;
            }}
            """
        )
        self._restyle_status_badge()
        for card in self._cards:
            card.set_dark_theme(self._dark_theme)

    # ----------------------------------------------------------- Lifecycle

    def showEvent(self, event):
        super().showEvent(event)
        self.manager.set_visible(True)
        self.refresh()
        self.timer.start()
        self._anim_last = time.monotonic()
        self._fx_timer.start()

    def hideEvent(self, event):
        self.manager.set_visible(False)
        self.timer.stop()
        self._fx_timer.stop()
        super().hideEvent(event)

    # ------------------------------------------------------- Feed & Ledger

    def _older(self):
        if self.rows:
            self.pages.append(self.rows[-1]["send_order"])
            self.refresh()

    def _newer(self):
        if len(self.pages) > 1:
            self.pages.pop()
            self.refresh()

    def refresh(self):
        if self.query.state() != QProcess.ProcessState.NotRunning:
            return
        if self.view_floor is None:
            self._fetch_floor()
            return
        before = self.pages[-1]
        self.query_before = before
        self.query_floor = self.view_floor
        bounds = [f"send_order > {int(self.view_floor)}"]
        if before is not None:
            bounds.append(f"send_order < {int(before)}")
        condition = "WHERE " + " AND ".join(bounds)
        sql = f"""
            SELECT row_to_json(m) FROM (
                SELECT id, send_order, sender, recipient, conversation_id, in_reply_to,
                       accepted_at, delivered_at, payload
                FROM mq_hub.message {condition}
                ORDER BY send_order DESC LIMIT {PAGE_SIZE + 1}
            ) AS m ORDER BY m.send_order DESC
        """
        self.newer.setEnabled(False)
        self.older.setEnabled(False)
        self.query.start("psql", [
            "-X", "-w", "-qAt", "-v", "ON_ERROR_STOP=1",
            "-h", os.getenv("PGHOST", "zeus"), "-U", os.getenv("PGUSER", "void"),
            "-d", os.getenv("PGDATABASE", "mx_chat"), "-c", sql,
        ])
        self.deadline.start()

    def _psql_args(self, sql: str) -> list[str]:
        return ["-X", "-w", "-qAt", "-v", "ON_ERROR_STOP=1",
                "-h", os.getenv("PGHOST", "zeus"), "-U", os.getenv("PGUSER", "void"),
                "-d", os.getenv("PGDATABASE", "mx_chat"), "-c", sql]

    def _fetch_floor(self) -> None:
        """Look up the newest send_order; everything up to it is hidden from the view."""
        if self.floor_query.state() == QProcess.ProcessState.NotRunning:
            self.floor_query.start("psql", self._psql_args(
                "SELECT coalesce(max(send_order), 0) FROM mq_hub.message"))

    def _floor_finished(self, code, exit_status) -> None:
        output = bytes(self.floor_query.readAllStandardOutput()).decode(errors="replace").strip()
        error = bytes(self.floor_query.readAllStandardError()).decode(errors="replace").strip()
        if code or exit_status != QProcess.ExitStatus.NormalExit or not output.isdigit():
            self._unavailable(error or "Could not read the newest message")   # the 5 s timer retries
            return
        self.view_floor = int(output)
        self.pages = [None]
        self.rows = None            # force a redraw, even when the new view is empty
        if self.isVisible():
            self.refresh()

    def _clear_view(self) -> None:
        """Hide what is on screen now; messages stay in the hub."""
        self.view_cleared = True
        self.view_floor = None
        self._fetch_floor()

    def _process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.deadline.stop()
            self._unavailable(self.query.errorString())

    def _unavailable(self, reason):
        self.pulse_dot.set_mode("offline")
        self.status.setText("Offline · retrying")
        self.status.setToolTip(reason)
        self.newer.setEnabled(len(self.pages) > 1)

    def _finished(self, code, exit_status):
        self.deadline.stop()
        output = bytes(self.query.readAllStandardOutput())
        error = bytes(self.query.readAllStandardError()).decode(errors="replace").strip()
        if self.query_before != self.pages[-1] or self.query_floor != self.view_floor:
            if self.isVisible():
                self.refresh()
            return
        if code or exit_status != QProcess.ExitStatus.NormalExit:
            self._unavailable(error or "Query interrupted or timed out")
            return
        try:
            result = [json.loads(line) for line in output.splitlines()]
        except ValueError as exc:
            self._unavailable(str(exc))
            return
        self.newer.setEnabled(len(self.pages) > 1)
        self.older.setEnabled(len(result) > PAGE_SIZE)
        rows = result[:PAGE_SIZE]
        is_live = len(self.pages) == 1
        self.pulse_dot.set_mode("live" if is_live else "history")
        self.status.setText(
            ("Live" if is_live else "History")
            + (f" · {len(rows)} messages" if rows else " · no messages")
        )
        self.status.setToolTip("")
        if rows == self.rows:
            return
        self._render_rows(rows)

    def _render_rows(self, rows: list[dict]) -> None:
        had_prior = bool(self._seen_ids)
        incoming_ids = {r["id"] for r in rows}
        new_ids = (incoming_ids - self._seen_ids) if had_prior else set()
        self._seen_ids |= incoming_ids
        self.rows = rows

        # Preserve currently expanded card(s); if none expanded yet, open the newest message cleanly
        valid_expanded = self._expanded_ids & incoming_ids
        if not valid_expanded and rows:
            valid_expanded = {rows[0]["id"]}
        self._expanded_ids = valid_expanded

        # Clear previous card widgets
        for card in self._cards:
            self.feed_layout.removeWidget(card)
            card.deleteLater()
        self._cards.clear()

        self.empty_label.setVisible(not rows)
        if not rows:
            self.empty_label.setText("View cleared. New messages will appear here." if self.view_cleared
                                     else "No new messages since the dashboard started.")
            return

        insert_pos = 1                      # after the intro line; oldest first, like a chat
        for row in reversed(rows):
            card = _ChatBubbleCard(
                row,
                own=(row.get("sender") == self.manager.sender),
                dark=self._dark_theme,
                highlight_new=(row["id"] in new_ids),
                parent=self.feed_host,
            )
            card.toggled.connect(self._on_card_toggled)
            card.replyRequested.connect(self._reply_to_sender)
            card.copyFeedback.connect(lambda msg: self._show_status_toast(msg, transient=True))
            card.expandAllRequested.connect(self._expand_all)
            card.collapseAllRequested.connect(self._collapse_all)
            if row["id"] in self._expanded_ids:
                card.set_expanded(True, animate=False)
            self.feed_layout.insertWidget(insert_pos, card)
            self._cards.append(card)
            insert_pos += 1
        if new_ids and len(self.pages) == 1:     # new arrivals on the live page: show the newest
            QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(
                self.scroll.verticalScrollBar().maximum()))

    def _on_card_toggled(self, clicked: _MessageCard, multi_mode: bool) -> None:
        will_expand = not clicked.is_expanded()
        if will_expand:
            if not multi_mode:
                for other in self._cards:
                    if other is not clicked and other.is_expanded():
                        other.set_expanded(False, animate=True)
                        self._expanded_ids.discard(other.msg_id)
            clicked.set_expanded(True, animate=True)
            self._expanded_ids.add(clicked.msg_id)
        else:
            clicked.set_expanded(False, animate=True)
            self._expanded_ids.discard(clicked.msg_id)

    def _expand_all(self) -> None:
        for card in self._cards[:12]:
            card.set_expanded(True, animate=False)
            self._expanded_ids.add(card.msg_id)

    def _collapse_all(self) -> None:
        for card in self._cards:
            card.set_expanded(False, animate=True)
        self._expanded_ids.clear()
