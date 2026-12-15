"""Browser actions, David's half (requirements §9): proposal parsing, the reply guard, and the dash flow
propose -> approve -> run -> result, against a stand-in Browser panel. No dashboard, broker or browser starts."""
import ast
import html
import json
import re
import secrets
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import Mock

from PySide6.QtCore import QCoreApplication, QObject, QTimer, QUrl

PATH = Path(__file__).resolve().parents[1] / "bin" / "v7_dashboard"
WINDOW_METHODS = ("_wire_browser_actions", "_js", "_with_action_notes", "_actions_user_turn", "_expire_pending",
                  "_current_page", "_auto_turn", "_on_proposal", "_request_map", "_map_ready", "_on_action_answer")
CONSTANTS = ("_ACTION_START", "ACTION_OPEN", "ACTION_CLOSE", "MAX_AUTO_TURNS", "MAX_AUTO_TURNS_UNATTENDED", "BROWSER_AUTO", "ACTION_TEXT_MAX", "MAP_BLOCK_MAX", "ACTION_HELP")


def load():
    tree = ast.parse(PATH.read_text())
    consts = [n for n in tree.body if isinstance(n, ast.Assign)
              and any(isinstance(t, (ast.Name, ast.Tuple)) and
                      {e.id for e in (t.elts if isinstance(t, ast.Tuple) else [t]) if isinstance(e, ast.Name)} & set(CONSTANTS)
                      for t in n.targets)]
    funcs = [n for n in tree.body if isinstance(n, ast.FunctionDef)
             and n.name in ("_browser_url", "_browser_block", "_parse_action", "_untrusted")]
    window = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "OverlayWindow")
    chat = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "BrokerChat")
    methods = [n for n in window.body if isinstance(n, ast.FunctionDef) and n.name in WINDOW_METHODS]
    guard = [n for n in chat.body if isinstance(n, ast.FunctionDef) and n.name == "_guard"]
    ns = dict(vars(urllib.parse), QTimer=QTimer, QUrl=QUrl, re=re, secrets=secrets, json=json, html=html)
    exec(compile(ast.Module(body=consts + funcs + methods + guard, type_ignores=[]), str(PATH), "exec"), ns)
    return ns


NS = load()
parse = NS["_parse_action"]
OPEN, CLOSE = NS["ACTION_OPEN"], NS["ACTION_CLOSE"]


def block(obj, after=""):
    return f"{OPEN} {json.dumps(obj)} {CLOSE}{after}"


class ParseTest(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(parse(block({"op": "map"})), ({"op": "map"}, ""))
        a = {"op": "type", "map": "m3", "ref": "e12", "text": "hello. world"}
        self.assertEqual(parse(block(a) + "\n  "), (a, ""))
        self.assertEqual(parse(block({"op": "click", "map": "m1", "ref": "e2"}))[1], "")
        self.assertEqual(parse(f'{OPEN} {{"op": "map"}}  '), ({"op": "map"}, ""))   # closing marker dropped
        self.assertEqual(parse('{"op": "click", "map": "m1", "ref": "e2"} ' + CLOSE), (  # opening marker dropped
            {"op": "click", "map": "m1", "ref": "e2"}, ""))
        self.assertEqual(parse('{"op": "map"}'), ({"op": "map"}, ""))                 # both dropped, ends the reply

    def test_strict(self):
        bad = [
            block({"op": "map"}, " then more text"),                     # text after the block
            block({"op": "map", "ref": "e1"}),                           # extra key on map
            block({"op": "type", "map": "m3", "ref": "e12"}),            # type without text
            block({"op": "click", "map": "m3", "ref": "e12", "text": "x"}),
            block({"op": "type", "map": "m3", "ref": "e12", "text": "x" * 2001}),
            block({"op": "delete", "map": "m3", "ref": "e12"}),
            block({"op": "click", "map": "3", "ref": "e12"}),
            block({"op": "click", "map": "m3", "ref": "#e12"}),
            block({"op": "click", "map": "m3", "ref": "e1", "x": 1}),
            f"{OPEN} not json {CLOSE}",
            f"{OPEN} {{\"op\": \"map\"}} and more",                      # no closing marker, text after
            block({"op": "map"}) + " " + block({"op": "map"}),           # two blocks
            "```" + block({"op": "map"}) + "```",                        # code fence
        ]
        for raw in bad:
            action, error = parse(raw)
            self.assertIsNone(action, raw)
            self.assertTrue(error.startswith("bad_proposal: "), (raw, error))


class GuardTest(unittest.TestCase):
    def test_swallows_from_marker(self):
        chat = Mock()
        sentences = ["Sure.", "I'll look at the page. " + OPEN + ' {"op":', '"map"} ' + CLOSE]
        shown = list(NS["_guard"](chat, iter(sentences), "7"))
        self.assertEqual(shown, ["Sure.", "I'll look at the page."])
        key, raw = chat.proposal.emit.call_args.args
        self.assertEqual(key, "7")
        self.assertEqual(parse(raw), ({"op": "map"}, ""))

    def test_bare_object_swallowed(self):
        chat = Mock()
        shown = list(NS["_guard"](chat, iter(["Okay.", '{"op": "type", "map": "m1", "ref": "e1", "text": "x"} ' + CLOSE]), "2"))
        self.assertEqual(shown, ["Okay."])
        self.assertEqual(parse(chat.proposal.emit.call_args.args[1])[0]["op"], "type")

    def test_no_marker(self):
        chat = Mock()
        self.assertEqual(list(NS["_guard"](chat, iter(["a.", "b."]), "1")), ["a.", "b."])
        chat.proposal.emit.assert_not_called()


class Window(QObject):
    pass


for name in WINDOW_METHODS:
    setattr(Window, name, NS[name])


def make_window():
    app = QCoreApplication.instance() or QCoreApplication([])
    w = Window(app)
    w.chat = Mock()
    w.chat_page = Mock()
    w.composer = None
    w.assistant_name = "Void"
    view = Mock(tab_id=4, doc_id=9)
    view.title.return_value = "Shop"
    view.url.return_value.toString.return_value = "https://shop.example/search"
    w.browser_panel = Mock()
    w.browser_panel.current_view.return_value = view
    w._wire_browser_actions()
    return w


def js_calls(w):
    return [c.args[0] for c in w.chat_page.runJavaScript.call_args_list]


MAP = {"ok": True, "tab_id": 4, "doc_id": 9, "map_id": "m3", "title": "Shop", "url": "https://shop.example/search",
       "nodes": [{"ref": "e12", "role": "textbox", "name": "Search", "editable": True, "clickable": False,
                  "disabled": False, "sensitive": False},
                 {"ref": "e13", "role": "textbox", "name": "Password", "editable": True, "clickable": False,
                  "disabled": False, "sensitive": True}],
       "outline": 'e12 textbox "Search" [editable]\ne13 textbox "Password" [sensitive]'}


class FlowTest(unittest.TestCase):
    def test_map_then_type_approved(self):
        w = make_window()
        w._on_proposal("5", block({"op": "map"}))
        callback = w.browser_panel.page_map.call_args.args[0]
        callback(dict(MAP))
        shown, text, context = w.chat.auto.call_args.args
        self.assertIn("Page map of shop.example", shown)
        self.assertIn('e12 textbox "Search"', context)
        self.assertIn("untrusted web page content", context)
        self.assertIn("CURRENT browser page", context)

        secret = "red shoes size 9"
        w._on_proposal("6", block({"op": "type", "map": "m3", "ref": "e12", "text": secret}))
        approval = [c for c in js_calls(w) if "showActionApproval" in c][-1]
        self.assertIn("type into", approval)
        self.assertIn(secret, approval)                     # Andy sees what will be typed
        aid = w._pending["id"]
        w._on_action_answer(aid, True)
        run, done = w.browser_panel.run_action.call_args.args
        self.assertEqual(run, {"op": "type", "tab_id": 4, "doc_id": 9, "map_id": "m3", "ref": "e12", "text": secret})
        done({"ok": True, "op": "type", "ref": "e12", "target": 'textbox "Search"', "effect": "typed 16 characters"})
        done({"ok": False, "error": "late"})               # a second callback is ignored
        shown, text, context = w.chat.auto.call_args.args
        self.assertIn("ok, typed 16 characters", text)
        self.assertNotIn(secret, text + shown + context)     # the model never gets the value back
        self.assertEqual(w.chat.auto.call_count, 2)

    def test_unattended_runs_without_approval(self):
        NS["BROWSER_AUTO"] = True                           # --browser_auto (Andy, 12-12)
        try:
            w = make_window()
            w._map_ready(dict(MAP))
            w._on_proposal("6", block({"op": "type", "map": "m3", "ref": "e12", "text": "red shoes"}))
            run, done = w.browser_panel.run_action.call_args.args        # ran at once, no Approve click
            self.assertEqual(run["ref"], "e12")
            self.assertIsNone(w._pending)
            self.assertIn("is <b>typing into</b>", [c for c in js_calls(w) if "showActionApproval" in c][-1])
            done({"ok": True, "effect": "typed 9 characters"})
            self.assertIn("ok, typed 9 characters", w.chat.auto.call_args.args[1])
            w.browser_panel.run_action.reset_mock()
            w._on_proposal("7", block({"op": "type", "map": "m3", "ref": "e13", "text": "x"}))   # still refused
            w.browser_panel.run_action.assert_not_called()
            self.assertIn("sensitive_field", w.chat.auto.call_args.args[1])
            for _ in range(40):
                w._auto_turn("x", "y")
            self.assertEqual(w._auto_turns, NS["MAX_AUTO_TURNS_UNATTENDED"])
        finally:
            NS["BROWSER_AUTO"] = False

    def test_submit_defaults_to_last_typed_field(self):
        w = make_window()
        w._map_ready(dict(MAP))
        w._on_proposal("6", block({"op": "submit", "map": "m3"}))            # nothing typed yet
        self.assertIn('no "ref"', w.chat.auto.call_args.args[1])
        self.assertIsNone(w._pending)
        w._on_proposal("7", block({"op": "type", "map": "m3", "ref": "e12", "text": "cars"}))
        w._on_action_answer(w._pending["id"], True)
        w.browser_panel.run_action.call_args.args[1]({"ok": True, "effect": "typed 4 characters"})
        w._on_proposal("8", block({"op": "submit", "map": "m3"}))
        self.assertEqual(w._pending["action"]["ref"], "e12")

    def test_bad_proposal_reason_goes_back_at_once(self):
        w = make_window()
        w._map_ready(dict(MAP))
        before = w.chat.auto.call_count
        w._on_proposal("6", block({"op": "click", "map": "m3"}))             # click needs a ref
        self.assertEqual(w.chat.auto.call_count, before + 1)
        self.assertIn('missing or bad "ref" for click', w.chat.auto.call_args.args[1])
        w.browser_panel.run_action.assert_not_called()

    def test_declined_goes_with_next_user_turn(self):
        w = make_window()
        w._map_ready(dict(MAP))
        w._on_proposal("6", block({"op": "click", "map": "m3", "ref": "e12"}))
        w._on_action_answer(w._pending["id"], False)
        w.browser_panel.run_action.assert_not_called()
        context = w._with_action_notes("", ("4", "Shop", "u"))
        self.assertIn("declined", context)
        self.assertEqual(w._with_action_notes("", None), "")   # notes are told once

    def test_fail_closed(self):
        w = make_window()
        w._map_ready(dict(MAP))
        before = w.chat.auto.call_count
        w._on_proposal("6", block({"op": "type", "map": "m2", "ref": "e12", "text": "x"}))       # old map
        w._on_proposal("7", block({"op": "type", "map": "m3", "ref": "e13", "text": "x"}))       # sensitive
        w._on_proposal("8", block({"op": "click", "map": "m3", "ref": "e99"}))                   # unknown
        self.assertIsNone(w._pending)
        texts = [c.args[1] for c in w.chat.auto.call_args_list[before:]]
        self.assertTrue(any("stale_map" in t for t in texts))
        self.assertTrue(any("sensitive_field" in t for t in texts))
        self.assertTrue(any("unknown_ref" in t for t in texts))
        w.browser_panel.run_action.assert_not_called()
        w.browser_panel.current_view.return_value.doc_id = 10                                     # navigated
        w._on_proposal("9", block({"op": "click", "map": "m3", "ref": "e12"}))
        self.assertIn("stale_map", w.chat.auto.call_args.args[1])

    def test_pending_expires_and_limit(self):
        w = make_window()
        w._map_ready(dict(MAP))
        w._on_proposal("6", block({"op": "click", "map": "m3", "ref": "e12"}))
        aid = w._pending["id"]
        w._actions_user_turn()                       # the user typed something new
        w._on_action_answer(aid, True)
        w.browser_panel.run_action.assert_not_called()
        for _ in range(20):
            w._auto_turn("x", "y")
        self.assertLessEqual(w._auto_turns, NS["MAX_AUTO_TURNS"])
        self.assertTrue(any("actionNotice" in c for c in js_calls(w)))

    def test_map_capped_to_shown_refs(self):
        w = make_window()
        big = dict(MAP, nodes=[dict(MAP["nodes"][0], ref=f"e{i}") for i in range(1, 2000)],
                   outline="\n".join(f'e{i} button "Item number {i}" [clickable]' for i in range(1, 2000)))
        w._map_ready(big)
        context = w.chat.auto.call_args.args[2]
        kept = w._maps[4]["nodes"]
        self.assertLess(len(kept), 1999)
        self.assertIn("(map cut short here)", context)
        w._on_proposal("6", block({"op": "click", "map": "m3", "ref": "e1998"}))
        self.assertIn("unknown_ref", w.chat.auto.call_args.args[1])

    def test_timeout_is_unknown(self):
        w = make_window()
        w._map_ready(dict(MAP))
        w._on_proposal("6", block({"op": "submit", "map": "m3", "ref": "e12"}))
        w._on_action_answer(w._pending["id"], True)
        done = w.browser_panel.run_action.call_args.args[1]
        done({"ok": False, "op": "submit", "ref": "e12", "error": "timeout", "detail": "5 s"})
        self.assertIn("outcome unknown", w.chat.auto.call_args.args[1])
        self.assertEqual(w.browser_panel.run_action.call_count, 1)


if __name__ == "__main__":
    unittest.main()
