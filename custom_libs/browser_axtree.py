"""On-demand browser maps. Keep CDP backend node IDs private to the tab."""
import itertools
import json
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtNetwork import QNetworkProxy
from PySide6.QtWebSockets import QWebSocket

PORT = 9222
_refs = itertools.count(1)
_ROLES = set("textbox searchbox combobox button link checkbox radio switch menuitem tab "
             "spinbutton slider option togglebutton".split())


def safe_url(url):
    try:
        p = urlsplit(url)
        if p.scheme not in ("http", "https") or not p.hostname:
            return ""
        parts = parse_qsl(p.query, keep_blank_values=True)
        keep = [(k, v) for k, v in parts if k in ("q", "query", "search", "page")]
        query = urlencode(keep)
        if len(keep) != len(parts):
            query += "&…" if query else "…"
        return urlunsplit((p.scheme, p.netloc.split("@")[-1], p.path, query, ""))[:300]
    except ValueError:
        return ""


# Executed in a separate JS world on a specific backend node, never a selector.
_INSPECT = r"""function(op, expected, text) {
 const el = this;
 if (!el.isConnected || el.ownerDocument !== document) return {error:'detached'};
 function inspect() {
   const r = el.getBoundingClientRect();
   const sensitive = el.matches('input[type=password i],input[type=file i]') ||
     /cc-|one-time-code|current-password|new-password/i.test(el.getAttribute('autocomplete') || '');
   const disabled = el.matches(':disabled') || !!el.closest('[inert],[aria-disabled=true]') ||
     !r.width || !r.height || !el.checkVisibility({checkOpacity:true,checkVisibilityCSS:true});
   const editable = !sensitive && !el.readOnly && (el.tagName === 'TEXTAREA' ||
     (el.tagName === 'INPUT' && ['text','email','tel','search','url'].includes(el.type)));
   const clickable = !sensitive && typeof el.click === 'function';
   const viewport = r.bottom>0 && r.right>0 && r.top<innerHeight && r.left<innerWidth;
   return {sensitive,disabled,editable,clickable,viewport};
 }
 const info = inspect();
 const binding = JSON.stringify([el.tagName,el.type,el.name,el.getAttribute('aria-label'),
     el.getAttribute('href'),el.form?.action,el.form?.method]);
 if (op==='describe') return {...info, binding};
 function check() {
   if (!el.isConnected || el.ownerDocument !== document) return 'detached';
   const now=inspect();
   if (now.sensitive) return 'sensitive_field';
   if (now.disabled) return 'disabled';
   if ((op==='prepare' || op==='type') && !now.editable) return 'not_editable';
   if (op==='click' && !now.clickable) return 'not_clickable';
   if (expected !== binding) return 'stale_map';
 }
 const error=check();
 if (error) return {error};
 if (op==='prepare') {
   el.focus();
   if (check() || !el.matches(':focus')) return {error:'focus_lost'};
   return {};
 }
 if (op==='type') {
   if (!el.matches(':focus')) return {error:'focus_lost'};
   el.select();
   if (check() || el.getRootNode().activeElement !== el) return {error:'focus_lost'};
   // Chromium's editing command emits a native input event and preserves undo.
   if (!document.execCommand(text ? 'insertText' : 'delete', false, text))
     return {error:'not_editable'};
 } else if (op==='click') el.click();
 else {
   if (!el.form) return {error:'no_form'};
   HTMLFormElement.prototype.requestSubmit.call(el.form);
 }
 return {};
}"""


class Refused(Exception):
    pass


def inspect_node(world, backend, op="describe", binding=None, text=None):
    obj = yield "DOM.resolveNode", dict(backendNodeId=backend, executionContextId=world)
    if not obj or not obj["object"].get("objectId"):
        return {"error": "detached"}
    result = yield "Runtime.callFunctionOn", dict(
        objectId=obj["object"]["objectId"], functionDeclaration=_INSPECT,
        arguments=[{"value": op}, {"value": binding}, {"value": text}],
        returnByValue=True)
    if not result or "exceptionDetails" in result:
        return {"error": "detached"}
    return result["result"]["value"]


def public_label(name):
    # Redact before truncation, including addresses spanning the output limit.
    return re.sub(r"[\w.+%'-]+@[\w.-]+", "<email>", name)


def controls(tree):
    for node in tree["nodes"]:
        role = node.get("role", {}).get("value")
        backend = node.get("backendDOMNodeId")
        if backend and not node.get("ignored") and role in _ROLES:
            name = " ".join(node.get("name", {}).get("value", "").split())
            yield backend, role, name


def build_map(view, generation, world, tree):
    items = []
    seen = set()
    for backend, role, name in controls(tree):
        if backend in seen:
            continue
        seen.add(backend)
        info = yield from inspect_node(world, backend)
        if "error" in info:
            continue
        binding = info.pop("binding")
        viewport = info.pop("viewport")
        items.append((viewport, backend, role, name, binding, info))
        if len(items) >= 300:
            break
    nodes, lines, targets = [], [], {}
    size = 0
    for _, backend, role, name, binding, info in sorted(items, key=lambda item: not item[0]):
        ref = f"e{next(_refs)}"
        display = public_label(name)[:100]
        label = f"{role} {json.dumps(display, ensure_ascii=False)}"
        flags = " ".join(k for k, v in info.items() if v)
        line = f"{ref} {label} [{flags}]"
        size += len(line) + 1
        if size > 8000 or len(nodes) >= 150:
            break
        nodes.append(dict(ref=ref, role=role, name=display, **info))
        lines.append(line)
        targets[ref] = (backend, role, name, binding, label, info["sensitive"])
    view._ax_targets = targets
    url = view.url().toString()
    title = public_label(" ".join(view.title().split()))[:200]
    if title.lower().startswith(("http://", "https://")):
        title = safe_url(url)
    return dict(ok=True, tab_id=view.tab_id, doc_id=view.doc_id, map_id=generation,
                title=title, url=safe_url(url), nodes=nodes, outline="\n".join(lines))


def execute(view, generation, action):
    frame = yield "Page.getFrameTree", {}
    if not frame:
        raise Refused("cdp_unavailable")
    context = yield "Page.createIsolatedWorld", dict(
        frameId=frame["frameTree"]["frame"]["id"], worldName="void-actions")
    if not context:
        raise Refused("cdp_unavailable")
    world = context["executionContextId"]
    tree = yield "Accessibility.getFullAXTree", {}
    if not tree:
        raise Refused("cdp_unavailable")
    if action is None:
        return (yield from build_map(view, generation, world, tree))
    op, ref = action["op"], action["ref"]
    backend, role, name, binding, label, sensitive = view._ax_targets[ref]
    if sensitive:
        raise Refused("sensitive_field")
    matches = [(r, n) for b, r, n in controls(tree) if b == backend]
    if not matches:
        raise Refused("detached")
    if len(matches) != 1:
        raise Refused("ambiguous")
    if matches[0] != (role, name):
        raise Refused("stale_map")
    if op == "type":
        # Approval leaves Qt focus in chat. Emulate focus only for this
        # one-shot CDP session, which closes on success, refusal or timeout.
        focus = yield "Emulation.setFocusEmulationEnabled", {"enabled": True}
        if focus is None:
            raise Refused("focus_lost")
        # Allow focus handlers to run, then revalidate tab, document and target.
        prepared = yield from inspect_node(world, backend, "prepare", binding)
        if "error" in prepared:
            raise Refused(prepared["error"])
    result = yield from inspect_node(world, backend, op, binding, action.get("text"))
    if "error" in result:
        raise Refused(result["error"])
    if op == "type":
        effect = f"typed {len(action['text'])} characters"
    else:
        effect = "clicked" if op == "click" else "submitted"
    return dict(ok=True, op=op, ref=ref, target=label, effect=effect)


class Request:
    """Drive a CDP generator on Qt's event loop, checking identity at every step."""
    def __init__(self, panel, tab, callback, action=None):
        self.panel = panel
        self.callback = callback
        self.action = action
        self.sequence = 0
        self.watching = False
        self.pending = None
        self.socket = QWebSocket(parent=panel)
        self.socket.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        self.socket.connected.connect(lambda: self.advance(None))
        self.socket.textMessageReceived.connect(self.receive)
        self.socket.disconnected.connect(lambda: self.fail("cdp_unavailable"))
        self.socket.errorOccurred.connect(lambda _: self.fail("cdp_unavailable"))
        self.timer = QTimer(self.socket)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(lambda: self.fail("timeout"))
        self.timer.start(4800)
        self.tab = tab
        self.view = panel.tab_view(tab)
        if self.view is None:
            self.fail("no_tab")
            return
        view = self.view
        self.doc = view.doc_id
        if action is None:
            view._ax_counter = getattr(view, "_ax_counter", 0) + 1
            view._ax_map = f"m{view._ax_counter}"
            view._ax_targets = {}
        else:
            op = action.get("op")
            keys = {"op", "tab_id", "doc_id", "map_id", "ref"}
            if op == "type":
                keys.add("text")
            if (op not in ("type", "click", "submit") or set(action) != keys
                    or type(tab) is not int or type(action["doc_id"]) is not int
                    or not isinstance(action["ref"], str) or not isinstance(action.get("text", ""), str)):
                self.fail("internal")
                return
            if len(action.get("text", "")) > 2000:
                self.fail("too_long")
                return
            if action["doc_id"] != self.doc or getattr(view, "_ax_doc", None) != self.doc:
                self.fail("stale_document")
                return
            if action["map_id"] != view._ax_map:
                self.fail("stale_map")
                return
            if action["ref"] not in view._ax_targets:
                self.fail("unknown_ref")
                return
        view._ax_doc = self.doc
        self.generation = view._ax_map
        self.steps = execute(view, self.generation, action)
        target = view.page().devToolsId()
        self.socket.open(QUrl(f"ws://127.0.0.1:{PORT}/devtools/page/{target}"))

    def watch_navigation(self):
        # Arm before dispatch. A new document may start before the CDP reply.
        self.watching = True
        self.before = self.view.url()
        self.loading = self.started = False
        self.view.loadStarted.connect(self.load_started)
        self.view.loadFinished.connect(self.load_finished)

    def load_started(self):
        self.started = self.loading = True

    def load_finished(self, ok):
        if self.started:
            self.loading = False
            self.settle()

    def settle(self):
        if self.callback is None or self.pending is None or self.loading:
            return
        view = self.view
        if self.panel.current_view() is not view:
            self.fail("no_tab")
            return
        moved = self.started or view.doc_id != self.doc or view.url() != self.before
        if moved and view._ax_map == self.generation:
            view._ax_targets = {}
            view._ax_map = None
        self.finish(dict(self.pending, navigated=moved, url=safe_url(view.url().toString())))

    def finish(self, result):
        if self.callback is None:
            return
        callback, self.callback = self.callback, None
        self.timer.stop()
        if self.watching and self.panel.tab_view(self.tab) is self.view:
            self.view.loadStarted.disconnect(self.load_started)
            self.view.loadFinished.disconnect(self.load_finished)
        self.socket.abort()
        self.socket.deleteLater()
        callback(result)

    def fail(self, code):
        result = dict(ok=False, error=code, detail=code.replace("_", " "))
        if self.action is not None:
            op, ref = self.action.get("op"), self.action.get("ref")
            result.update(op=op if op in ("type", "click", "submit") else "",
                          ref=ref if isinstance(ref, str) and re.fullmatch(r"e[0-9]+", ref) else "")
        self.finish(result)

    def receive(self, raw):
        message = json.loads(raw)
        if message.get("id") == self.sequence:
            self.advance(message.get("result"))

    def advance(self, result):
        if self.callback is None:
            return
        view = self.view
        if self.panel.tab_view(self.tab) is not view or (
                self.action is not None and self.panel.current_view() is not view):
            self.fail("no_tab")
            return
        if view.doc_id != self.doc and not self.watching:
            self.fail("stale_document")
            return
        if view._ax_map != self.generation:
            self.fail("stale_map")
            return
        try:
            method, params = self.steps.send(result)
            if (method == "Runtime.callFunctionOn" and self.action
                    and self.action["op"] in ("click", "submit")):
                self.watch_navigation()
            self.sequence += 1
            self.socket.sendTextMessage(json.dumps(dict(id=self.sequence, method=method, params=params)))
        except StopIteration as done:
            if self.watching:
                self.pending = done.value
                if self.started:
                    self.settle()
                else:
                    QTimer.singleShot(500, self.socket, self.settle)
            else:
                self.finish(done.value)
        except Refused as error:
            self.fail(str(error))
        except Exception:
            self.fail("internal")
