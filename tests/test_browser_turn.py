"""Exercise the dashboard turn handler without starting the dashboard or broker."""
import ast
import json
import re
import secrets
import urllib.parse
import unittest
from pathlib import Path
from unittest.mock import Mock

from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, QTimer


def load_turn():
    # The executable initializes graphics and speech dependencies at import time.
    path = Path(__file__).resolve().parents[1] / "bin" / "v7_dashboard"
    tree = ast.parse(path.read_text())
    window = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "OverlayWindow")
    turn = next(n for n in window.body if isinstance(n, ast.FunctionDef) and n.name == "_browser_turn")
    helpers = [n for n in tree.body if isinstance(n, ast.FunctionDef)
               and n.name in ("_browser_url", "_browser_block")]
    namespace = dict(vars(urllib.parse), QTimer=QTimer, re=re, secrets=secrets, json=json)
    exec(compile(ast.Module(body=helpers + [turn], type_ignores=[]), str(path), "exec"), namespace)
    inner = namespace["_browser_turn"]

    def turn(window, *args):
        # Browser actions (§9) hook into the turn; they are tested in test_browser_proposals.py.
        window._actions_user_turn = lambda: None
        window._with_action_notes = lambda context, current: context
        return inner(window, *args)

    return turn


class BrowserTurnTest(unittest.TestCase):
    def test_navigation_without_attachment(self):
        window = Mock(_attachment=None, _browser_sent={})
        view = window.browser_panel.current_view.return_value
        turn = load_turn()
        for title in ("Alpha", "Beta"):
            view.title.return_value = title
            view.url.return_value.toString.return_value = f"https://example.org/{title}?token=hidden"
            turn(window, title, "typed")
        turn(window, None, "spoken", "mic")
        for method in (window.chat.submit, window.chat.speech):
            context = method.call_args.kwargs["context"]
            self.assertIn("CURRENT browser page", context)
            self.assertIn("Beta (https://example.org/Beta", context)
            self.assertNotIn("Alpha", context)
            self.assertNotIn("hidden", context)
        window.browser_panel.read_context.assert_not_called()
        self.assertEqual(window._browser_sent, {})

    def test_attachment_from_another_tab(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        window = QObject(app)
        window.chat = Mock()
        window.browser_panel = Mock()
        view = window.browser_panel.current_view.return_value
        view.tab_id = 1
        view.title.return_value = "Beta"
        view.url.return_value.toString.return_value = "https://example.org/b"
        pin = dict(n=1, tag="button", role="button", text="Continue", label="", href="")
        window._attachment = dict(tab_id=2, doc_id=3, pins=[pin], pointed=None, has_selection=True)
        window._browser_sent = {}
        load_turn()(window, 7, "typed")
        callback = window.browser_panel.read_context.call_args.args[0]
        callback(dict(tab_id=2, doc_id=3, page_title="Alpha", page_url="https://example.org/a",
                      selection="Selected words", visible_text="x" * 8000))
        context = window.chat.submit.call_args.kwargs["context"]
        self.assertIn("Beta", context.splitlines()[1])
        self.assertIn("Attachment source: Alpha", context)
        self.assertIn("Selected words", context)
        self.assertIn("Continue", context)
        self.assertEqual(context.count("[Browser context"), 1)
        self.assertLessEqual(len(context), 6000)
        self.assertEqual(window._browser_sent, {"7": window._attachment})
        window.deleteLater()

    def test_stalled_and_late_callbacks(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        window = QObject(app)
        window.chat = Mock()
        window.browser_panel = Mock()
        window.browser_panel.current_view.return_value = None
        window._attachment = {"tab_id": 2, "doc_id": 3}
        window._browser_sent = {}
        callbacks = []
        window.browser_panel.read_context.side_effect = lambda cb, tab_id: callbacks.append(cb)
        turn = load_turn()
        turn(window, 1, "typed")
        turn(window, None, "spoken", "test-mic")
        self.assertEqual(len(callbacks), 2)
        window.chat.submit.assert_not_called()
        window.chat.speech.assert_not_called()

        loop = QEventLoop()
        QTimer.singleShot(2600, loop.quit)
        loop.exec()
        for callback in callbacks:
            callback(dict(window._attachment))
        window.chat.submit.assert_called_once_with(1, "typed", context="")
        window.chat.speech.assert_called_once_with("spoken", "test-mic", context="")
        self.assertEqual(window._browser_sent, {})
        window.deleteLater()


if __name__ == "__main__":
    unittest.main()
