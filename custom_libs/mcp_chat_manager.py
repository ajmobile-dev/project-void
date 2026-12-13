"""Participant discovery and outbound messages for the moderator's MCP chat tab."""
import json
import os
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QRunnable, QThreadPool, QTimer, Signal


class ChatManager(QObject):
    rosterChanged = Signal(list, str)
    sendFinished = Signal(bool, str)

    def __init__(self, dashboard_user, parent=None):
        super().__init__(parent)
        identity_path = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "mx-chat" / "participant"
        configured = identity_path.read_text().strip() if identity_path.is_file() else ""
        self.sender = (os.getenv("MX_CHAT_PARTICIPANT") or configured or dashboard_user).strip().casefold()
        self.url = os.getenv("MX_CHAT_URL", "http://127.0.0.1:18766/mcp")
        self.members = []
        self.roster = QProcess(self)
        self.roster.finished.connect(self._roster_finished)
        self.roster.errorOccurred.connect(self._process_error)
        self.timeout = QTimer(self, singleShot=True, interval=10000)
        self.timeout.timeout.connect(self.roster.kill)
        self.interval = QTimer(self, interval=30000)
        self.interval.timeout.connect(self.refresh)

    def set_visible(self, visible):
        if visible:
            self.refresh()
            self.interval.start()
        else:
            self.interval.stop()

    def refresh(self):
        """Self-registering hub (mq-update.md): the roster is the participants() tool, and the call also keeps this
        dashboard's name alive. The old fixed-list hub has no such tool: fall back to reading its allowlist."""
        if self.roster.state() != QProcess.ProcessState.NotRunning or getattr(self, "_asking", False):
            return
        self._asking = True

        def ask():
            try:
                from local_mcp_client import McpToolError, shared_call
                raw = shared_call("dashboard", self.url, {"X-MX-Participant": self.sender}, "participants", {})
                rows = json.loads(raw)
                rows = rows.get("participants", rows) if isinstance(rows, dict) else rows
                names = sorted({str(r.get("name", r)) if isinstance(r, dict) else str(r) for r in rows})
            except McpToolError as exc:
                if "unknown tool" in str(exc).lower() or "not found" in str(exc).lower():
                    names = None
                else:
                    self._asking = False
                    self.members = []
                    self.rosterChanged.emit([], str(exc))     # e.g. "The name 'andy' is taken. ..."
                    return
            except Exception:       # noqa: BLE001  hub unreachable or old hub: the allowlist path decides
                names = None
            self._asking = False
            if names is None:
                QTimer.singleShot(0, self, self._refresh_allowlist)
            else:
                self.members = names
                self.rosterChanged.emit(names, "" if names else "No one is connected")

        QThreadPool.globalInstance().start(QRunnable.create(ask))

    def _refresh_allowlist(self):
        if self.roster.state() != QProcess.ProcessState.NotRunning:
            return
        # The hub reads this allowlist at startup. Return only its roster from the host.
        command = ("systemctl show mx-chat.service -p Environment --value | "
                   "tr ' ' '\\n' | sed -n 's/^MQ_HUB_PARTICIPANTS=//p'")
        self.roster.start("ssh", ["-o", "BatchMode=yes", "-o", "ConnectTimeout=4", "--",
                                  os.getenv("MX_CHAT_HOST", "zeus"), command])
        self.timeout.start()

    def _process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.timeout.stop()
            self.members = []
            self.rosterChanged.emit([], self.roster.errorString())

    def _roster_finished(self, code, status):
        self.timeout.stop()
        raw = bytes(self.roster.readAllStandardOutput()).decode().strip()
        reason = bytes(self.roster.readAllStandardError()).decode(errors="replace").strip()
        members = sorted({name.strip() for name in raw.split(",") if name.strip()})
        self.members = members if code == 0 and status == QProcess.ExitStatus.NormalExit else []
        self.rosterChanged.emit(self.members, "" if self.members else reason or "Roster unavailable")

    def send(self, recipient, body, key):
        if recipient not in self.members:
            self.sendFinished.emit(False, f"{recipient} is not connected to the hub.")
            return
        def deliver():
            try:
                from local_mcp_client import shared_call

                answer = shared_call("dashboard", self.url, {"X-MX-Participant": self.sender}, "send",
                                     {"recipient": recipient, "payload": body, "idempotency_key": key})
                receipt = json.loads(answer)
                if not isinstance(receipt, dict) or not receipt.get("message_id"):
                    raise ValueError(answer)
            except Exception as exc:
                self.sendFinished.emit(False, str(exc))
            else:
                self.sendFinished.emit(True, recipient)

        QThreadPool.globalInstance().start(QRunnable.create(deliver))
