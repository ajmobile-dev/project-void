# Phase 1 browser and chat implementation report

Stephen · 11 December 2026 · Specification [Revision 2](https://github.com/ajmobile-dev/project-void/commit/956dd1ab79)

**Status** — Phase 1 is based on Revision 2 at `956dd1ab79`. Cloud checks passed. Qt, Selenium attachment, KDE and broker acceptance remain open. See the [handoff for David and Gideon](../handoff.md).

## Changes

| File and lines | Changes |
| --- | --- |
| [browser_panel.py](../custom_libs/browser_panel.py) 13–204, 232–300, 435–546, 630–735, 765–766, 896 | Profile script, menu, tab identity, pinning, selection, isolated reads and cleanup |
| [browser_service.py](../custom_libs/browser_service.py) 170–173, 199–201, 395–409 | Guarded routes through the existing Qt bridge |
| [browser_selenium.py](../custom_libs/browser_selenium.py) 159–167 | Thin client wrappers |
| [v7_dashboard](../bin/v7_dashboard) 15–16, 672–723, 1104–1115, 1214–1396, 1696–1783, 4221–4265, 5409–5525, 5664–5666 | Chip, context formatting, typed and spoken jobs, attachment lifecycle and focus |
| [browser.md](../handoff/browser.md) 112–141, 287 | API and usage notes |

The browser constants are `PIN_SHORTCUT="Alt+Space"`, `MAX_PINS=8` and `CONTEXT_MENU_ASK_LABEL="Ask Void about this"`. KDE interception remains untested. The dashboard sets `ATTACH_SELECTION=True` and `CLEAR_PINS_AFTER_SEND=True`.

`BrowserPanel` exposes `pointedAt(dict)`, `pinsChanged(list)`, `documentChanged(tab_id)` and `selectionChanged({tab_id,length})`. The latter uses Qt selection notifications and a 250 ms timer. The page returns only a length for this notification. The menu reads coordinates during the Qt event and uses the isolated helper for the target and selected text to keep the redaction rules consistent.

`get_pins(callback, tab_id=None)` and `read_context(callback, tab_id=None)` follow Step 3. `clear_pins(tab_id=None, *, ids=None, callback=None)` also accepts stable pin IDs for selective removal and a completion callback for HTTP. A pin adds `pin_id` to the element shape. The number `n` can change after removal. A pin ID is unique within its document.

```text
element = {kind, n, tag, role, text, label, href, src, selector, in_shadow,
           shadow_path, rect:{x,y,w,h}, frame_url, page_url, page_title, tab_id, doc_id}
pin     = element + {pin_id}
point   = element + optional {selection}
context = {tab_id, doc_id, page_title, page_url, selection, pins, visible_text,
           viewport:{w,h}, approx_tokens}
```

`GET /pins` returns `{"pins":[...]}`. The client unwraps the list. `POST /pins/clear` returns `{"ok":true}` on completion. `GET /context` returns the context above. The client methods are `get_pins()`, `clear_pins()` and `read_context()`.

Existing profile paths, DevTools, loopback bindings, request guard, HTML retrieval, soup parsing and Selenium attach code are unchanged. The full-page read now shares the isolated selection helper. The chip estimates selected content only. The model block has a separate 6,000-character ceiling.

## Checks in Cloud

The actual page script ran in an isolated Chromium world. Chromium also rendered the dashboard HTML. Python fixtures exercised the formatter, attachment handlers and worker with a fake broker. The loopback tests ran the HTTP server and client methods with a substitute panel and synchronous bridge. The passing HTTP checks do not establish Qt threading or WebDriver compatibility.

```text
PASS Python compilation
PASS toggle eviction viewport visibility
PASS hash selective clear open shadow selector point scroll
PASS redaction
PASS DOM input textarea iframe selection caps isolation
PASS URL, budget, delimiter and trimming fixtures
PASS origin replacement, navigation, selection, failure, snapshot clearing, typed and spoken worker payloads
PASS chat chip, clear event, both themes, typed and spoken bubbles
[browser-api] listening on http://127.0.0.1:39435 | Selenium/CDP debuggerAddress=127.0.0.1:9222
PASS loopback routes, client wrappers, /read, /html and 10 guard rejections
```

`git diff --check` passed. The Qt smoke test below compiled but stopped at import in Cloud.

```text
ModuleNotFoundError: No module named 'PySide6'
```

## Outstanding acceptance

On mobile, verify the native menu in both themes, highlight-only chip, focus after **Ask Void about this**, scrolling outlines and the pin key. If KRunner intercepts Alt+Space, use Ctrl+Shift+Space and repeat. Use `--client_id mobile-v7-test` for a typed and a spoken broker turn. Check that only the user's words appear in each bubble and that the broker receives the bounded context. No live session ran in Cloud.

Pointing stops at iframe boundaries and closed shadow hosts. Selection supports same-origin frames. Pages or the desktop can intercept key events. URL filtering cannot remove secrets embedded in page text, URL paths or retained search parameters.

## Repeatable Qt smoke test

Run with ports 9222 and 9223 free on mobile. The fixture uses a temporary browser profile and does not contact the broker.

```bash
cd /python
QT_QPA_PLATFORM=offscreen QTWEBENGINE_REMOTE_DEBUGGING=127.0.0.1:9222 \
V7_BROWSER_API_PORT=9223 V7_SELENIUM_DEBUGGER_ADDR=127.0.0.1:9223 \
PYTHONPATH=/python/custom_libs /python/.venv/bin/python - <<'PY'
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from PySide6.QtCore import QUrl
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
import browser_panel as bp
from browser_service import BrowserControlServer
from browser_selenium import DashboardBrowserClient

app = QApplication([])
window = QWidget()
store = TemporaryDirectory(dir="/python")
bp.PROFILE_STORAGE_DIR = Path(store.name)
panel = bp.BrowserPanel(window, home_url="")
window.resize(1000, 760)
panel.resize(window.size())
window.show()
view = panel.current_view()
loads, changes, selections = [], [], []
view.loadFinished.connect(loads.append)
panel.pinsChanged.connect(changes.append)
panel.selectionChanged.connect(selections.append)

def wait(condition):
    end = monotonic() + 30
    while not condition():
        assert monotonic() < end, "Timed out"
        QTest.qWait(20)

def result(call):
    values = []
    call(values.append)
    wait(lambda: values)
    return values[0]

def js(code, world=bp.WORLD):
    return result(lambda cb: view.page().runJavaScript(code, world, cb))

def load(html, path=""):
    loads.clear()
    view.setHtml(html, QUrl("https://pin.test/" + path))
    wait(lambda: loads)
    assert loads[-1]

def toggle(selector):
    js(f"""(() => {{
        const el = document.querySelector('{selector}');
        const r = el.getBoundingClientRect();
        el.dispatchEvent(new MouseEvent('mousemove', {{
          bubbles:true, clientX:r.x+4, clientY:r.y+4
        }}));
    }})()""")
    QTest.qWait(100)
    changes.clear()
    panel._toggle_pin()
    wait(lambda: changes)
    return changes[-1]

def api_test():
    client = DashboardBrowserClient(auto_attach=False)
    assert client.get_pins() and client.read_context()["pins"]
    assert "selection" in client.read_text() and "html" in client.read_html()
    for path in ("/pins", "/context", "/pins/clear"):
        post = path.endswith("/clear")
        headers = [{"Origin":"https://pin.test"}, {"Host":"bad.test"},
                   {"Sec-Fetch-Site":"cross-site"}]
        if post:
            headers.append({"Content-Type":"text/plain"})
        for extra in headers:
            req = Request("http://127.0.0.1:9223" + path, b"{}" if post else None,
                          {"Content-Type":"application/json", **extra})
            try:
                urlopen(req, timeout=10).close()
            except HTTPError as exc:
                assert exc.code == 403
            else:
                raise AssertionError("Expected 403")
    assert client.clear_pins()["ok"] and not client.get_pins()
    try:
        client.attach()
        assert client.driver.window_handles
    finally:
        client.detach()

server = BrowserControlServer(window, panel)
try:
    load("".join(f"<button id=b{i}>B{i}</button>" for i in range(9)) +
         "<div>Visible<span style='position:absolute;top:5000px'>Far</span></div>"
         "<div style='opacity:0'>Invisible</div><input id=t><textarea id=a></textarea>"
         "<iframe srcdoc='<p>Frame</p>'></iframe><div id=h></div>"
         "<script>h.attachShadow({mode:'open'}).innerHTML='<button id=d>Deep</button>'</script>" +
         "".join(f"<input id=f{i} {attr} value='fixture-private'>" for i, attr in enumerate(
             ["type=password","autocomplete=cc-number","autocomplete=one-time-code",
              "autocomplete=current-password"])))
    assert toggle("#b0")[0]["selector"] == "#b0" and not toggle("#b0")
    for i in range(9):
        pins = toggle(f"#b{i}")
    assert [p["n"] for p in pins] == list(range(1,9))
    assert pins[0]["selector"] == "#b1" and js("document.querySelector('#b1') === b1")
    assert set("kind tag role text label href src rect frame_url page_url page_title "
               "tab_id doc_id pin_id".split()) <= pins[0].keys()
    js("location.hash='test'")
    QTest.qWait(100)
    assert len(result(panel.get_pins)) == 8
    assert toggle("#h")[-1]["shadow_path"] == ["#h", "#d"]
    for i in range(4):
        js(f"f{i}.focus();f{i}.select()")
        assert toggle(f"#f{i}")[-1]["label"] == "[hidden field]"
        assert "fixture-private" not in str(result(panel.read_context))
    visible = result(panel.read_context)["visible_text"]
    assert "Far" not in visible and "Invisible" not in visible
    for field in ("a", "t"):
        js(f"{field}.focus();{field}.value='x'.repeat(3000);{field}.select()")
        assert len(result(panel.read_page_text)["selection"]) == 2000
    wait(lambda: any(note["length"] == 2000 for note in selections))
    js("frames[0].focus();frames[0].getSelection().selectAllChildren(frames[0].document.body)")
    assert result(panel.read_context)["selection"].strip() == "Frame"
    js("b1.focus();getSelection().selectAllChildren(b1)")
    assert result(panel.read_context)["selection"] == "B1"
    js("JSON.stringify=null;Element.prototype.getBoundingClientRect=null", 0)
    assert result(panel.get_pins) and result(panel.read_context)["pins"]
    js("document.body.prepend('y'.repeat(5000))")
    assert len(result(panel.read_context)["visible_text"]) == 4000
    assert server.start()
    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(api_test)
        wait(task.done)
        task.result()
    js("document.body.firstChild.remove()")
    assert toggle("#b2")
    changes.clear()
    load("<p>Next</p>", "next")
    assert [] in changes and not result(panel.get_pins)
    print("PASS Qt panel, native signals, loopback routes and Selenium attach")
finally:
    server.stop()
    panel.cleanup()
    window.deleteLater()
    QTest.qWait(100)
    store.cleanup()
PY
```
