"""Message composer and live Zeus MCP chat ledger for the local moderator dashboard."""
import json
import os
import uuid

from mcp_chat_manager import ChatManager
from datetime import datetime

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QListWidget, QPlainTextEdit, QPushButton,
    QSplitter, QVBoxLayout, QWidget,
)


PAGE_SIZE = 50


class MessageEditor(QPlainTextEdit):
    submitted = Signal()

    def keyPressEvent(self, event):
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and event.modifiers() == Qt.KeyboardModifier.NoModifier):
            self.submitted.emit()
            event.accept()
        else:
            super().keyPressEvent(event)


class McpChatPanel(QWidget):
    def __init__(self, parent=None, dashboard_user=""):
        super().__init__(parent)
        self.pages = [None]  # Exclusive send_order upper bounds; None follows the live head.
        self.rows = []
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.status = QLabel("Loading messages…")
        controls.addWidget(self.status, 1)
        self.newer = QPushButton("Newer")
        self.older = QPushButton("Older")
        for button in (self.newer, self.older):
            controls.addWidget(button)
            button.setEnabled(False)
        layout.addLayout(controls)
        split = QSplitter(Qt.Orientation.Vertical)
        self.messages = QListWidget()
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        split.addWidget(self.messages)
        split.addWidget(self.detail)
        split.setStretchFactor(1, 2)
        layout.addWidget(split)
        self.messages.currentRowChanged.connect(self._show_message)
        self.newer.clicked.connect(self._newer)
        self.older.clicked.connect(self._older)

        self.manager = ChatManager(dashboard_user, self)
        self.sending = False
        self.attempt = None
        compose = QHBoxLayout()
        compose.addWidget(QLabel(f"From {self.manager.sender or '—'}   To"))
        self.recipient = QComboBox()
        self.recipient.setPlaceholderText("Select participant")
        compose.addWidget(self.recipient, 1)
        self.send_button = QPushButton("Send")
        compose.addWidget(self.send_button)
        layout.addLayout(compose)
        self.editor = MessageEditor()
        self.editor.setPlaceholderText("Message · Shift+Enter for a new line")
        self.editor.setMaximumHeight(76)
        layout.addWidget(self.editor)
        self.send_status = QLabel()
        self.send_status.setTextFormat(Qt.TextFormat.PlainText)
        self.send_status.setWordWrap(True)
        layout.addWidget(self.send_status)
        self.send_button.clicked.connect(self._send)
        self.editor.submitted.connect(self._send)
        self.editor.textChanged.connect(self._update_send)
        self.recipient.currentIndexChanged.connect(self._update_send)
        self.manager.rosterChanged.connect(self._roster)
        self.manager.sendFinished.connect(self._sent)
        self._update_send()

        self.query = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PGCONNECT_TIMEOUT", "4")
        env.insert("PGOPTIONS", "-c default_transaction_read_only=on -c statement_timeout=5000")
        env.insert("PGCLIENTENCODING", "UTF8")
        self.query.setProcessEnvironment(env)
        self.query.finished.connect(self._finished)
        self.query.errorOccurred.connect(self._process_error)
        self.timer = QTimer(self, interval=5000)
        self.timer.timeout.connect(self.refresh)
        self.deadline = QTimer(self, singleShot=True, interval=10000)
        self.deadline.timeout.connect(self.query.kill)

    def _roster(self, members, reason):
        previous = self.recipient.currentText()
        self.recipient.clear()
        self.recipient.addItems([name for name in members if name != self.manager.sender])
        self.recipient.setCurrentIndex(self.recipient.findText(previous))
        if reason or self.manager.sender not in members:
            self.send_status.setText(reason or "Choose a registered sender with --user or MX_CHAT_PARTICIPANT.")
        elif self.send_status.property("rosterError"):
            self.send_status.clear()
        self.send_status.setProperty("rosterError", bool(reason or self.manager.sender not in members))
        self._update_send()

    def _update_send(self):
        self.send_button.setEnabled(bool(not self.sending and self.editor.toPlainText().strip()
                                         and self.manager.sender in self.manager.members
                                         and self.recipient.currentText() in self.manager.members))

    def _send(self):
        if not self.send_button.isEnabled():
            return
        recipient, body = self.recipient.currentText(), self.editor.toPlainText().strip()
        if self.attempt is None or self.attempt[:2] != (recipient, body):
            self.attempt = (recipient, body, str(uuid.uuid4()))
        self.sending = True
        self.editor.setReadOnly(True)
        self.recipient.setEnabled(False)
        self._update_send()
        self.send_status.setText("Sending…")
        self.manager.send(*self.attempt)

    def _sent(self, ok, result):
        self.sending = False
        self.editor.setReadOnly(False)
        self.recipient.setEnabled(True)
        if ok:
            self.attempt = None
            self.editor.clear()
            self.send_status.setText(f"Queued for {result}")
            self.pages = [None]
            if self.isVisible():
                self.refresh()
        else:
            self.send_status.setText(f"Send failed: {result}")
        self._update_send()

    def set_dark_theme(self, dark):
        bg, fg, selected = ("#23282e", "#edf1f5", "#315877") if dark else (
            "#f4f6f8", "#202a32", "#c7e1f1")
        self.setStyleSheet(
            f"QLabel, QPushButton {{ color: {fg}; }} QPushButton {{ background: {bg}; }}"
            f"QListWidget, QPlainTextEdit, QComboBox {{ background: {bg}; color: {fg}; }}"
            f"QListWidget::item:selected {{ background: {selected}; color: {fg}; }}"
        )

    def showEvent(self, event):
        super().showEvent(event)
        self.manager.set_visible(True)
        self.refresh()
        self.timer.start()

    def hideEvent(self, event):
        self.manager.set_visible(False)
        self.timer.stop()
        super().hideEvent(event)

    def _older(self):
        self.pages.append(self.rows[-1]["send_order"])
        self.refresh()

    def _newer(self):
        self.pages.pop()
        self.refresh()

    def refresh(self):
        if self.query.state() != QProcess.ProcessState.NotRunning:
            return
        before = self.pages[-1]
        self.query_before = before
        condition = "" if before is None else f"WHERE send_order < {int(before)}"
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

    def _process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.deadline.stop()
            self._unavailable(self.query.errorString())

    def _unavailable(self, reason):
        self.status.setText("Offline · retrying")
        self.status.setToolTip(reason)
        self.newer.setEnabled(len(self.pages) > 1)

    def _finished(self, code, exit_status):
        self.deadline.stop()
        output = bytes(self.query.readAllStandardOutput())
        error = bytes(self.query.readAllStandardError()).decode(errors="replace").strip()
        if self.query_before != self.pages[-1]:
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
        self.status.setText(("Live" if len(self.pages) == 1 else "History") +
                            (f" · {len(rows)} messages" if rows else " · no messages"))
        self.status.setToolTip("")
        if rows == self.rows:
            return
        current = self.messages.currentRow()
        selected = self.rows[current]["id"] if 0 <= current < len(self.rows) else None
        self.rows = rows
        self.messages.blockSignals(True)
        self.messages.clear()
        for row in rows:
            timestamp = datetime.fromisoformat(row["accepted_at"]).astimezone().strftime("%m/%d %H:%M")
            self.messages.addItem(f"{timestamp}   {row['sender']} → {row['recipient']}")
        index = next((i for i, row in enumerate(rows) if row["id"] == selected), 0)
        self.messages.setCurrentRow(index)
        self.messages.blockSignals(False)
        self._show_message(index)

    def _show_message(self, index):
        if not 0 <= index < len(self.rows):
            self.detail.clear()
            return
        row = self.rows[index]
        payload = row["payload"]
        body = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=2)
        state = "Delivered" if row["delivered_at"] else "Queued"
        text = f"{state} · #{row['send_order']}\nConversation {row['conversation_id']}"
        if row["in_reply_to"]:
            text += f"\nReply to {row['in_reply_to']}"
        self.detail.setPlainText(f"{text}\n\n{body}")
