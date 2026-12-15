"""End to end, off-screen (requirements §9): a model proposal -> the dash's parsing and approval -> Stephen's
real BrowserPanel.page_map / run_action on a local fixture page -> the result turn. No broker; the chat is a Mock."""
import json
import os
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_libs"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication  # noqa: E402

import browser_axtree as ax  # noqa: E402
import browser_panel as bp  # noqa: E402
import test_browser_proposals as tp  # noqa: E402

FIXTURE = """<form onsubmit="event.preventDefault();window.sent=true">
<input id=q aria-label="Search" oninput="window.changed=true">
<input type=password aria-label="Password">
<button type=button onclick="window.hit=true">Go</button></form>"""


class Flow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance():
            raise unittest.SkipTest("run this module in its own Qt process")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            ax.PORT = sock.getsockname()[1]
        os.environ["QTWEBENGINE_REMOTE_DEBUGGING"] = f"127.0.0.1:{ax.PORT}"
        cls.tmp = tempfile.TemporaryDirectory()
        bp.PROFILE_STORAGE_DIR = Path(cls.tmp.name)
        cls.app = QApplication([])
        cls.panel = bp.BrowserPanel(home_url="")
        cls.panel.resize(800, 600)
        cls.panel.show()

    @classmethod
    def tearDownClass(cls):
        cls.panel.cleanup()
        cls.panel.close()
        cls.tmp.cleanup()

    def spin_until(self, test, seconds=8.0):
        start = time.monotonic()
        while not test() and time.monotonic() - start < seconds:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(test())

    def js(self, code):
        out = []
        self.panel.current_view().page().runJavaScript(code, out.append)
        self.spin_until(lambda: out)
        return out[0]

    def setUp(self):
        view = self.panel.current_view()
        ready = []
        view.loadFinished.connect(ready.append)
        view.setHtml(FIXTURE)
        self.spin_until(lambda: ready)
        view.loadFinished.disconnect(ready.append)
        self.other = getattr(self, "other", None) or __import__("PySide6.QtWidgets", fromlist=["QLineEdit"]).QLineEdit()
        self.other.show()
        self.other.setFocus()           # the chat input owns Qt focus, as when Andy clicks Approve
        self.panel.hide()               # the Browser tab is not the visible tab
        self.w = tp.make_window()
        self.w.browser_panel = self.panel

    def auto_calls(self):
        return self.w.chat.auto.call_count

    def propose(self, obj):
        self.w._on_proposal("k", tp.block(obj))

    def get_map(self):
        n = self.auto_calls()
        self.propose({"op": "map"})
        self.spin_until(lambda: self.auto_calls() > n)
        latest = self.w._maps[self.panel.current_view().tab_id]
        refs = {node["name"]: node for node in latest["nodes"]}
        return latest["map_id"], refs

    def approve_and_wait(self):
        n = self.auto_calls()
        self.w._on_action_answer(self.w._pending["id"], True)
        self.spin_until(lambda: self.auto_calls() > n)
        return self.w.chat.auto.call_args.args

    def test_type_click_submit_and_refusal(self):
        map_id, refs = self.get_map()
        self.assertIn("Search", refs)
        self.assertIn("map", self.w.chat.auto.call_args.args[0].lower())

        secret = "e2e typed value"
        self.propose({"op": "type", "map": map_id, "ref": refs["Search"]["ref"], "text": secret})
        self.assertIsNotNone(self.w._pending)
        shown, text, context = self.approve_and_wait()
        self.assertIn("ok", text)
        self.assertNotIn(secret, shown + text + context)
        self.assertEqual(self.js("document.getElementById('q').value"), secret)
        self.assertTrue(self.js("window.changed === true"))

        if "Password" in refs:                       # listed as sensitive, or left out of the map entirely
            n = self.auto_calls()
            self.propose({"op": "type", "map": map_id, "ref": refs["Password"]["ref"], "text": "x"})
            self.assertIsNone(self.w._pending)
            self.assertIn("sensitive_field", self.w.chat.auto.call_args.args[1])
            self.assertEqual(self.auto_calls(), n + 1)

        self.propose({"op": "click", "map": map_id, "ref": refs["Go"]["ref"]})
        shown, text, _ = self.approve_and_wait()
        self.assertIn("ok", text)
        self.assertIn("No navigation detected", text)
        self.assertTrue(self.js("window.hit === true"))

        self.propose({"op": "submit", "map": map_id, "ref": refs["Search"]["ref"]})
        shown, text, _ = self.approve_and_wait()
        self.assertIn("ok", text)
        self.assertTrue(self.js("window.sent === true"))
        self.assertTrue(self.other.hasFocus() or not self.app.focusWidget() or self.app.focusWidget() is self.other)
        print("\n".join(c.args[0] for c in self.w.chat.auto.call_args_list))


if __name__ == "__main__":
    unittest.main()
