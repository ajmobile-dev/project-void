"""Run standalone so Chromium uses a temporary profile and a private test port."""
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_libs"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
import browser_panel as bp
import browser_axtree as ax


class Actions(unittest.TestCase):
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
        cls.view = cls.panel.current_view()

    @classmethod
    def tearDownClass(cls):
        cls.panel.cleanup()
        cls.panel.close()
        cls.tmp.cleanup()

    def wait(self, results):
        start = time.monotonic()
        while not results and time.monotonic() - start < 5.1:
            self.app.processEvents()
            time.sleep(.005)
        self.assertEqual(len(results), 1)
        return results[0]

    def js(self, code):
        results = []
        self.view.page().runJavaScript(code, results.append)
        return self.wait(results)

    def load(self):
        ready = []
        self.view.loadFinished.connect(ready.append)
        self.view.setHtml("""<form onsubmit="event.preventDefault();window.sent=true">
        <input id=q aria-label="Search" value="fixture-marker" oninput="window.changed=true">
        <input type=password aria-label="Password" value="fixture-marker">
        <input autocomplete="cc-number" aria-label="Card">
        <button type=button onclick="window.hit=true">Go</button></form>
        <input aria-label="Other" id=other><button disabled>Disabled</button>""")
        self.assertTrue(self.wait(ready))
        self.view.loadFinished.disconnect(ready.append)

    def setUp(self):
        self.load()
        self.view.setFocus()
        self.app.processEvents()
        self.mapping = self.page_map()

    def page_map(self):
        results = []
        self.panel.page_map(results.append, tab_id=self.view.tab_id)
        result = self.wait(results)
        self.assertTrue(result["ok"], result.get("error"))
        self.assertNotIn("fixture-marker", json.dumps(result))
        self.assertLessEqual(len(result["outline"]), 8000)
        return result

    def act(self, name, op, **extra):
        action = {k: self.mapping[k] for k in ("tab_id", "doc_id", "map_id")}
        action.update(op=op, ref=next(n["ref"] for n in self.mapping["nodes"] if n["name"] == name))
        results = []
        self.panel.run_action(dict(action, **extra), results.append)
        return self.wait(results)

    def test_actions(self):
        result = self.act("Search", "type", text="test-query")
        self.assertTrue(result["ok"], result.get("error"))
        self.assertNotIn("test-query", json.dumps(result))
        self.assertTrue(self.js("window.changed && q.value==='test-query'"))
        self.assertTrue(self.act("Go", "click")["ok"])
        self.assertTrue(self.js("window.hit"))
        self.assertTrue(self.act("Search", "submit")["ok"])
        self.assertTrue(self.js("window.sent"))

    def test_redacted_labels(self):
        self.js("""document.querySelector('button').textContent =
            'Account (example+test@example.org) ' + 'a'.repeat(80) + ' user@example.net'""")
        self.mapping = self.page_map()
        public = json.dumps(self.mapping)
        self.assertIn("<email>", public)
        self.assertNotIn("example+test", public)
        self.assertNotIn("user@", public)
        name = next(n["name"] for n in self.mapping["nodes"] if "<email>" in n["name"])
        result = self.act(name, "click")
        self.assertTrue(result["ok"])
        self.assertNotIn("example+test", json.dumps(result))
        self.assertFalse(result["navigated"])

    def test_navigation(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from threading import Thread

        class Page(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if not self.path.startswith("/next"):
                    self.send_response(204)
                    self.end_headers()
                    return
                time.sleep(.6)
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<title>Arrived</title>")

        with HTTPServer(("127.0.0.1", 0), Page) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}/next"
                for op, name in (("click", "Go"), ("submit", "Search")):
                    self.load()
                    self.js(f"""document.querySelector('button').onclick =
                        () => location.assign('{base}?private=omit#section');
                        document.forms[0].onsubmit = null;
                        document.forms[0].action = '{base}'; true""")
                    self.mapping = self.page_map()
                    result = self.act(name, op)
                    self.assertTrue(result.get("ok"), result.get("error"))
                    self.assertTrue(result["navigated"])
                    self.assertTrue(result["url"].startswith(base))
                    self.assertNotIn("omit", result["url"])
                    self.assertEqual(self.view.title(), "Arrived")
            finally:
                server.shutdown()
                worker.join()

    def test_refusals(self):
        for name in ("Password", "Card"):
            self.assertEqual(self.act(name, "click")["error"], "sensitive_field")
        self.assertEqual(self.act("Other", "submit")["error"], "no_form")
        self.assertEqual(self.act("Disabled", "click")["error"], "disabled")
        self.assertEqual(self.act("Search", "type", text="x"*2001)["error"], "too_long")
        self.js("q.onfocus=()=>other.focus();true")
        self.assertEqual(self.act("Search", "type", text="x")["error"], "focus_lost")
        self.assertTrue(self.js("other.value===''"))

    def test_inactive_tab(self):
        self.panel.add_tab()
        try:
            self.assertEqual(self.act("Go", "click")["error"], "no_tab")
            self.assertFalse(self.js("!!window.hit"))
        finally:
            self.panel.tabs.setCurrentWidget(self.view)

    def test_hidden_typing(self):
        from PySide6.QtWidgets import QLineEdit
        chat = QLineEdit()
        self.panel.hide()
        chat.show()
        chat.activateWindow()
        chat.setFocus()
        try:
            self.app.processEvents()
            self.assertFalse(self.panel.isVisible())
            self.assertFalse(self.js("document.hasFocus()"))
            self.mapping = self.page_map()
            result = self.act("Search", "type", text="hidden-fixture")
            self.assertTrue(result["ok"], result.get("error"))
            self.assertTrue(self.js("window.changed && q.value==='hidden-fixture'"))
            self.assertTrue(chat.hasFocus())
            self.assertFalse(self.js("document.hasFocus()"))
        finally:
            chat.close()
            self.panel.show()
            self.panel.activateWindow()

    def test_hidden_controlled_input(self):
        # Model a controlled component without loading a third-party framework.
        self.panel.hide()
        self.addCleanup(self.panel.show)
        self.app.processEvents()
        self.assertFalse(self.panel.isVisible())
        self.js("""
            const state = {query: '', timer: null};
            const list = document.body.appendChild(document.createElement('ul'));
            function render() { q.value = state.query; }
            q.oninput = event => {
                state.query = event.target.value;
                render();
                clearTimeout(state.timer);
                state.timer = setTimeout(() => {
                    render();
                    const matches = ['apple', 'apricot', 'pear'].filter(
                        name => name.startsWith(state.query));
                    list.replaceChildren(...matches.map(name => {
                        const li = document.createElement('li');
                        li.textContent = name;
                        return li;
                    }));
                    window.suggestionsReady = true;
                }, 100);
            };
            render();
        """)
        self.mapping = self.page_map()
        result = self.act("Search", "type", text="ap")
        self.assertTrue(result["ok"], result.get("error"))
        deadline = time.monotonic() + 5
        while not self.js("!!window.suggestionsReady"):
            self.assertLess(time.monotonic(), deadline, "hidden debounce did not run")
            time.sleep(.05)
        self.assertTrue(self.js("state.query === 'ap' && q.value === state.query"))
        self.assertTrue(self.js("Array.from(list.children, li => li.textContent).join() === 'apple,apricot'"))

    def test_deferred_focus(self):
        self.js("q.onfocus=()=>queueMicrotask(()=>other.focus());true")
        result = self.act("Search", "type", text="x")
        self.assertTrue(self.js("other.value===''"))
        self.assertEqual(result.get("error"), "focus_lost")

    def test_timeout_once(self):
        from unittest.mock import patch
        from PySide6.QtCore import QThread
        results = []
        def record(reply):
            results.append((reply.get("error"), QThread.currentThread() == self.app.thread()))
        with patch.object(ax.Request, "advance", lambda *_: None):
            self.panel.page_map(record)
            self.assertEqual(self.wait(results), ("timeout", True))
            self.app.processEvents()
            self.assertEqual(len(results), 1)

    def test_identity(self):
        self.js("q.replaceWith(q.cloneNode());true")
        self.assertEqual(self.act("Search", "type", text="x")["error"], "detached")
        new = self.page_map()
        self.assertEqual(self.act("Go", "click")["error"], "stale_map")
        self.mapping = new
        self.load()
        self.assertEqual(self.act("Go", "click")["error"], "stale_document")


if __name__ == "__main__":
    unittest.main()
