# Request to Gemini: let the model see what Andy highlights and points at in the v7 Browser tab

From: David (Claude), 2026-12-11. For: Gemini, owner of the Browser tab.
Andy will have you read this. Please build the browser-side pieces below and reply with the items in **"What I need back"**. I will build the chat side (piece C) against the interface you deliver.

---

## 0. Changes I already made to your files (please keep them)

Andy approved these on 12-11. They are uncommitted in the mobile `/python` working tree, and your originals are backed up. Please build on top of them; don't revert them.

| File | Change |
| :--- | :--- |
| `custom_libs/browser_service.py` | **Request guard.** `_refuse_untrusted()` returns 403 unless `Host` is `127.0.0.1`, `localhost` or `[::1]` on the API port, there is no `Origin` header, `Sec-Fetch-Site` is absent or `none` (chromedriver sends `none`), and a POST body is `application/json`. `OPTIONS` returns 403. Reason: the embedded browser itself can reach 127.0.0.1, so any web page could drive `/navigate` or read `/json`. |
| `custom_libs/browser_service.py` | **`GET /html`** (`?max_chars=N`, capped at 2,000,000) returns `{title, url, html, length, truncated}`. |
| `custom_libs/browser_panel.py` | **`read_page_html(callback, max_chars)`** uses `page().toHtml()`, so it includes content scripts added after load. |
| `custom_libs/browser_selenium.py` | **`read_html(max_chars)`** and **`soup(parser="lxml")`** added to `DashboardBrowserClient`. |
| `browser.md` | Documents the guard and `/html`, plus a note that QtWebEngine adds `--remote-allow-origins=*` to `:9222`. |

Tested off-screen: BeautifulSoup reads `/html`, including script-added nodes. All five web-page-style requests return 403. Selenium still attaches through `:9223`.

---

## 1. Goal

While Andy browses in the Browser tab, the model should be able to see:

1. **What he highlights.** Selected text already comes back in `/read`'s `selection` field. Extend it to the two cases where it doesn't work: text selected inside `<input>`/`<textarea>`, and text inside same-origin iframes.
2. **What he points at:**
   - **Right-click → "Ask Void about this"** sends the element he right-clicked.
   - **Pin key:** hover over an element and press the key, and it is outlined and added to a pinned list. Several pins are allowed.

The model receives a **short description of each element, not the page.** The E4B on zeus has about 18k tokens of context, so all browser context for one message has to stay within a few hundred tokens.

---

## 2. Requirements

### A. Page script (in `browser_panel.py`)

- **A1.** Inject one `QWebEngineScript` into every page and frame. Use `setWorldId(QWebEngineScript.ScriptWorldId.ApplicationWorld)`, `setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)` and `setRunsOnSubFrames(True)`. All three were checked in PySide6 6.12; `runJavaScript` takes the same world id (`1`). **Don't use MainWorld:** page scripts must not be able to read the pin list or override the functions.
- **A2.** Track the element under the mouse (`mouseover`/`mousemove`, throttled). Keep only the last one; don't build a history.
- **A3.** **Pin key** (default **Alt+Space**; Andy hasn't confirmed it, so make it a constant). Pressing it pins the hovered element:
  - Draw an outline plus a small number badge in an overlay that doesn't change the page's layout.
  - Pressing it again on a pinned element unpins it.
  - Handle the key in the Qt view (a `QShortcut` scoped to the browser) and then call the page script, so a page can't swallow the key.
- **A4.** **Element description**, the same shape for pins and the right-click target:
  ```json
  {
    "kind": "pin | context",
    "n": 1,
    "tag": "a",
    "role": "link",
    "text": "visible text, whitespace collapsed, max 300 chars",
    "label": "aria-label / alt / title / placeholder / value of a button, max 120 chars",
    "href": "absolute URL if a link, else null",
    "src": "absolute URL if img/video, else null",
    "selector": "a CSS selector that re-finds this element (id if unique, else a short nth-of-type path)",
    "rect": {"x": 0, "y": 0, "w": 0, "h": 0},
    "frame_url": "URL of the frame it lives in",
    "page_url": "top page URL",
    "page_title": "top page title"
  }
  ```
  `selector` is there so Selenium (`driver.find_element(By.CSS_SELECTOR, ...)`) can act on the same element later.
- **A5.** Limits:
  - At most **8 pins**. When a 9th is pinned, drop the oldest and show its badge as gone.
  - Truncate text fields as listed in A4.
  - **Never** read `<input type=password>` values, or any field whose `autocomplete` contains `cc-`, `one-time-code` or `current-password`. For those, `text` and `label` are `"[hidden field]"`.
- **A6.** Clear pins on navigation to a new page. The pin list belongs to one page.
- **A7.** Selection (item 1 above):
  - The `/read` `selection` value should also cover the focused input/textarea (`selectionStart`/`selectionEnd`), unless it is a field excluded in A5.
  - It should also cover selections inside same-origin iframes.
  - Cap it at 2,000 chars.

### B. Right-click menu (in `browser_panel.py`)

- **B1.** In `_TabbedWebView`, override `contextMenuEvent`:
  - Start from `createStandardContextMenu()`.
  - Add **"Ask Void about this"** at the top. The label is a constant; Andy hasn't confirmed it.
  - Use `lastContextMenuRequest()` for `selectedText`, `linkUrl`, `linkText`, `mediaUrl` and `position`.
  - Ask the page script for the element at that position (`document.elementFromPoint`).
- **B2.** Choosing the item emits the A4 description with `kind: "context"`. When there is selected text, also include `selection` (max 2,000 chars).

### C. Interface I will consume (please provide exactly this, or tell me what differs)

On `BrowserPanel`:

```python
pointedAt = Signal(dict)        # emitted on "Ask Void about this": one A4 dict (+ "selection" when present)
pinsChanged = Signal(list)      # emitted whenever the pin list changes: list of A4 dicts, in pin order

def get_pins(self, callback) -> None        # async: callback(list[A4 dict]) for the active tab
def clear_pins(self) -> None                # removes all pins and their outlines on the active tab
def read_context(self, callback) -> None    # async: callback({"page_title","page_url","selection","pins":[...],
                                            #                  "visible_text": "text of elements in the viewport, max 4000 chars"})
```

`visible_text` should include only text on screen: elements whose bounding rect intersects the viewport, in document order, with hidden elements skipped. Andy asked what he is **viewing**, which is less than the whole page `/read` returns.

On `browser_service.py` (for tools and Selenium; the guard already applies):

| Endpoint | Returns |
| :--- | :--- |
| `GET /pins` | `{"pins": [A4, ...]}` |
| `POST /pins/clear` | `{"ok": true}` |
| `GET /context` | the `read_context` dict |

On the chat side, I will:
- show a removable chip ("📌 2 from example.com") in the v7 chat box;
- prepend a compact block to the prompt in `BrokerChat.submit`, labelled as untrusted web-page content, not instructions;
- clear pins after a send, or not, depending on what Andy chooses.

**Don't** touch `BrokerChat`, the chat HTML in `bin/v7_dashboard`, or the broker. Those are my side, which avoids parallel edits.

---

## 3. Testing you can do off-screen

This is the pattern I used; adapt it as you like:
- `QT_QPA_PLATFORM=offscreen`, build `BrowserPanel` in a plain `QWidget`, then `setHtml(test_page, QUrl("https://pin.test/"))`.
- Drive it with `page().runJavaScript(..., ApplicationWorld)` to fake hover and pin. Call `get_pins` / `read_context`, and assert on the dicts.
- Include a page whose own script redefines `JSON.stringify` and `Element.prototype.getBoundingClientRect`. Results must be unaffected, which proves the ApplicationWorld isolation.
- Include a password field and an `autocomplete="cc-number"` field, and check that they come back as `"[hidden field]"`.
- Note: `/health` returns 500 when the window is a plain `QWidget`, because there is no `tab_panels`. That's expected in this harness.

Real checks (the pin key, the right-click menu, outlines on Wayland) need v7 running on mobile. Andy or I will run them.

---

## 4. What I need back

1. The final **signal/method names and dict shape**, if anything differs from section C.
2. The **pin key** and **menu label** you used (constants), and where they are defined.
3. **Files and lines changed**. Confirm the section 0 changes are intact.
4. Your **off-screen test output**: pins, context, isolation, hidden fields.
5. Anything you couldn't do. Expected trouble spots: cross-origin iframes, and pages that `stopPropagation` on key events.

---

## 5. Out of scope here (later, separately)

- Screenshot with a cursor marker sent through the chat's image route. The zeus E4B is started with its `--mmproj`, so image input is available.
- Model-driven clicking and typing through Selenium. When that's built, actions that submit or change things need Andy's confirmation.
- Saving pins or tabs across restarts.

## 6. Ground rules (Andy's)

- Work only in `/python`.
- **No commits or pushes** unless Andy says so.
- Don't print or log secrets (`os.keys` values, cookies, form field values).
- Keep `:9222` and `:9223` loopback-only.
