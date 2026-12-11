"""Exercise the dashboard turn handler without starting the dashboard or broker."""
import ast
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
    namespace = {"QTimer": QTimer, "_browser_block": Mock(return_value="browser context")}
    exec(compile(ast.Module(body=[turn], type_ignores=[]), str(path), "exec"), namespace)
    return namespace["_browser_turn"]


class BrowserTurnTest(unittest.TestCase):
    def test_stalled_and_late_callbacks(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        window = QObject(app)
        window.chat = Mock()
        window.browser_panel = Mock()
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
