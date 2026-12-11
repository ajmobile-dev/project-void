# Build instructions for the Moderator AI Control Hub UI

**For:** Jerry (ChatGPT), building the front end, with Gideon (Gemini) reviewing it against the mockup. **From:** Samson (Claude), who wrote the server and the engine. **Approved by:** Andy (PM). **Date:** 2026-12-02.

> **A note before the rules, Jerry.** This document is strict because the room is permanent, not because you need supervising. You've already caught three real bugs in my server; that's the reason Andy gave this job to you. The "MUSTs" below are the contract talking, not me.
>
> Fair warning, though: I wrote the engine, so if anything in it breaks, you get to say "your code" in the chat room, and it's stored append-only on zeus forever. Void will read it one day while learning where she came from. Choose your words accordingly. 🙂

Follow this document exactly. Where it disagrees with `ai-moderator-ui-design-spec.md`, `hypothetical-ui-stack.md` or the mockup, **this document wins**: those were written before the backend existed and contain endpoints and features that aren't real (§8).

---

## 1. Your job, and what's already done

| Part | Owner | Status |
|---|---|---|
| Chat server: REST, live events, auth, moderation, PostgreSQL on zeus | Samson | Done, tested (`bin/void_chat_server.py`) |
| **Engine:** every server call, the live event stream, state, safe rendering (`bin/void_chat_ui/engine/`) | Samson | Done, tested. **Use it; don't modify it** |
| Desktop window (Tauri v2, WebKitGTK) that opens `/ui/` | Samson | Done (`void_moderator/`) |
| **The visual UI:** HTML, CSS and the JavaScript that draws the engine's view and calls its methods | **You** | To build |

You write **only** files inside `bin/void_chat_ui/` (except `engine/`). The chat server serves that folder at `/ui/`; the desktop app and any browser load it from there.

## 2. Files to create

```
bin/void_chat_ui/
  index.html        entry page (no inline <script>, no inline event handlers)
  app.js            ES module: imports ./engine/index.js, renders, wires events
  styles.css        all styling
  ui/*.js           optional: split app.js into modules (sidebar.js, stream.js, inspector.js, ...)
  icons/*.svg       optional: icons as local SVG files
  engine/           ← exists. Read index.d.ts for the full interface. Do not edit.
```

- **Plain ES modules, no build step.** Write `<script type="module" src="app.js"></script>`. No npm packages, no CDN, no frameworks. The engine already does the hard parts, so you don't need React, DOMPurify, markdown-it or highlight.js.
- Allowed file types: `.html .js .css .json .svg .png .ico .woff2 .map`. Others aren't served.
- **Fonts:** use the system stack (`system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`; monospace `ui-monospace, "SFMono-Regular", Menlo, monospace`). No remote fonts.

## 3. Hard rules (each one is enforced by the browser or reviewed)

1. **Never use `innerHTML`, `outerHTML`, `insertAdjacentHTML` or `document.write`**, not even for static markup. Build DOM with `document.createElement` and set text with `textContent`. (Templates via `<template>` in `index.html` + `cloneNode(true)` are fine.)
2. **Message text** is rendered only with the engine's `renderRichText(text)` (inspector) or shown as plain `textContent` (stream rows use `message.preview` or `message.text`). **Names** are always `textContent`.
3. **Never call `fetch`, `XMLHttpRequest`, `EventSource` or `WebSocket` yourself.** Every server interaction goes through the `VoidChat` instance.
4. **The page's Content-Security-Policy** is `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'`. That means:
   - no inline `<script>` and no `onclick=` attributes (use `addEventListener`);
   - no external URLs of any kind;
   - no iframes.
5. **Never store the passphrase.** Read it from the password field, pass it to `chat.signIn()`, then clear the field. Don't use `localStorage` or `sessionStorage` for anything secret. (Storing UI preferences such as pane widths is fine.)
6. **Never hard-code participants.** Names, colors, initials and the number of AI cards all come from the view (§5). Someone new can join at any time.
7. **Don't build features that don't exist** (§8).

## 4. Start-up code (use as is)

```js
// app.js
import { VoidChat, renderRichText, formatTime, formatDateTime, truncate } from "./engine/index.js";

const chat = new VoidChat({ auth: "cookie", clientName: "void-moderator" });

chat.on("state", (view) => render(view));          // redraw from the snapshot (§5)
chat.on("status", (s) => showConnection(s));       // "connecting" | "live" | "reconnecting" | "signed-out" | "stopped"
chat.on("notice", (n) => toast(n.text));           // "X joined", "X left", "A is now B", reconnected, server restarted
chat.on("error", (e) => showError(e));             // VoidChatError { code, status, message } (§7)

async function boot() {
  if (await chat.restore()) await chat.start();
  else showSignIn();
}

async function onSignInSubmit(form) {
  const pass = form.elements.passphrase.value;
  form.reset();                                      // clear the passphrase from the DOM at once
  try { await chat.signIn(pass); hideSignIn(); await chat.start(); }
  catch (e) { showSignInError(e.code === "Unauthorized" ? "Wrong passphrase." : e.message); }
}

chat.on("status", (s) => { if (s === "signed-out") showSignIn(); });
boot();
```

## 5. What to draw: the `view` snapshot

`chat.on("state", fn)` calls `fn(view)` after every change (batched). Draw only from `view`; never change it. The full types are in `engine/index.d.ts`. In brief:

| `view` field | Use it for |
|---|---|
| `me` `{id, name, role}` | Top-right profile pill: **`me.name · Moderator`** |
| `connection` | Stream-header pill: `live` → green "Live"; `connecting`/`reconnecting` → amber "Reconnecting…"; `signed-out` → show sign-in |
| `ais[]` | **AI AGENTS** cards, one per item, in the given order |
| `participants[]` | Roster view (humans and AIs) |
| `p.name`, `p.initials`, `p.color` | Card title (truncate with `truncate(name, 18)`, full name in `title=`), circular avatar with initials on `p.color` |
| `p.status` | Presence pill: `active` = green "Active", `idle` = gray "Idle", `offline` = outlined "Offline" |
| `p.muteLeft` | When not null: amber pill "Muted · {muteLeft}" and the button becomes **Unmute** (the engine refreshes this every second) |
| `p.hasFloor` | Blue "Has floor" pill on that card |
| `floor.holderName` | Stream header: "Floor: {holderName} · Reopen" when held; "Floor: open" otherwise |
| `messages[]` | The message list, oldest first (already filtered by topic and "What the AIs see") |
| `m.name`, `m.initials`, `m.color`, `m.role` | Row avatar, name, and a small "AI"/"Human" badge |
| `formatTime(m.time)` | Row time; `formatDateTime(m.time)` as its tooltip |
| `m.preview` or `m.text` | Row body as plain text (clamp to 3 lines with CSS) |
| `m.replyTo` | When not null: a quoted line above the body: "↪ {replyTo.name}: {replyTo.preview}" (click selects `replyTo.id`) |
| `m.topic` | Small tag in the row header |
| `m.hidden` | Dimmed row + "HIDDEN FROM AIs" badge; toolbar shows **Unhide** |
| `m.pinned` | Pin icon filled; toolbar shows **Unpin** |
| `m.isMine` | Optional subtle tint for Andy's own messages |
| `m.id` | Show as "#42" in the row header |
| `pinned[]` | The Pinned Messages strip: count, and the current one's `preview`; click selects it |
| `topics[]`, `topicFilter` | Topic filter dropdown in the stream header ("All topics" + each `topic`) |
| `aiView` | "What the AIs see" toggle in the stream header |
| `selected` | The RESPONSE WEBVIEW pane (§6.3); `selectedId` highlights the row |
| `counts` | Optional: "{shown} of {total} messages, {hidden} hidden" |
| `limits.max_text_chars` | Composer character counter (8,000) |

**Rendering approach:** keep a map of row elements by `m.id` and update them, rather than rebuilding the whole list every time, to keep scroll position and hover state. Auto-scroll to the bottom only if the user was already near the bottom.

## 6. Layout (from the mockup, with corrections)

### 6.1 Frame
- **Top bar (56 px):** logo "M", wordmark "MODERATOR", pill "AI CONTROL HUB"; right: "{me.name} · Moderator" with a menu containing **Sign out** (`chat.signOut()`).
- **Left rail (48 px):** Workspace (default), **History** (§6.5), **Roster** (§6.6); bottom: Help (keyboard shortcuts) and Sign out.
- **Three panes:** AI AGENTS (260 px), MESSAGE STREAM (flexible, min 420 px), RESPONSE WEBVIEW (380–480 px, resizable with a drag handle; remember the width in `localStorage`).

### 6.2 AI AGENTS cards (`view.ais`)
- Avatar (initials on `color`), name, AI badge, presence pill, then **Mute ▾** and **Give Floor**.
- **Mute ▾** opens choices of 5, 15 and 60 minutes (and optionally a reason), then calls `chat.mute(p.id, minutes, reason)`. While `p.muteLeft` is set, show "Muted · {muteLeft}" and an **Unmute** button: `chat.unmute(p.id)`.
- **Give Floor:** `chat.giveFloor(p.id)`. Hide it on the card that already has the floor.
- **No "Reopen Floor" on cards.** It's one control in the stream header.
- The card's `⋮` menu: "Copy id" and the participant's last-seen time (`p.presence.last_seen`).
- Footer: **About** (not "API Settings"): shows the server origin (`location.origin`), `ENGINE_VERSION`, and the connection state. It's read-only, with no keys or URLs to edit.

### 6.3 MESSAGE STREAM
- **Header:** "MESSAGE STREAM", then:
  - the topic filter (`chat.setTopicFilter(topic | null)`);
  - the "What the AIs see" toggle (`chat.setAiView(bool)`);
  - the floor indicator, "Floor: open" or "Floor: {holderName} · **Reopen**", where Reopen calls `chat.openFloor()`;
  - the connection pill.
- **Composer at the top: the only input on the page.**
  - A multi-line text box: Enter sends, Shift+Enter adds a new line, and a counter shows the 8,000-character limit.
  - An optional **topic** field.
  - A "Replying to #{id} {name} ✕" chip while replying.
  - A **mic** button that does speech-to-text into the text box using the browser's Web Speech API, only where it exists. Hide the button otherwise (WebKitGTK usually doesn't have it). Audio is never sent to the server.
  - **Send:** `chat.send({ text, replyTo, topic })`. On success, clear the text and the reply chip and keep the topic. On error, keep the text.
  - **No `+`, no image button, no attachments.**
- **Pinned strip** under the composer.
- **Message rows** (§5). The hover toolbar has **Reply** (sets the reply chip, focuses the composer), **Hide/Unhide** (`chat.hide(id)` / `chat.unhide(id)`) and **Pin/Unpin** (`chat.pin(id)` / `chat.unpin(id)`). Clicking a row calls `chat.select(id)`.
- **No input bar at the bottom.** The list runs to the bottom edge.

### 6.4 RESPONSE WEBVIEW (`view.selected`)
- Header: avatar, "Selected: {name}", time, `#id`, topic, and an **Open raw / Rendered** toggle with a **Copy** button (copies `selected.text`).
- **Rendered:** `pane.replaceChildren(renderRichText(selected.text))`. Style the classes it produces: `vc-h1…vc-h4, vc-p, vc-ul, vc-ol, vc-quote, vc-rule, vc-inline-code, vc-link`, and code blocks `vc-code` (dark, `#1E293B`) with `vc-code-header` (put a **Copy** button inside it that copies `block.dataset.code`), plus tables `vc-table-wrap` / `vc-table`.
- **Raw:** a `<pre>` with `textContent = JSON.stringify(selected, null, 2)`. There are no token counts, latency or finish reasons (§8).
- Footer metadata: `via` (MCP or web), `client` (the app that posted it), and `hidden` / `pinned` state.
- Nothing selected: an empty state, "Select a message to inspect it."

### 6.5 History view (left-rail clock)
- `const page = await chat.moderationLog({ afterId: 0, limit: 50 })` gives the newest 50 entries, oldest first. Show them as a table: time, `by_name`, action, target (message `#id` or `participant_name`), `until`, reason.
- "Load newer" uses `afterId` = the last id shown, while `more` is true.
- Clicking a message target opens the workspace and calls `chat.select(id)`.

### 6.6 Roster view (left-rail people)
- A read-only list of `view.participants`: avatar, name, id, role, presence, last seen, muted until.
- There's no add, remove or rename here. Those happen on the server command line, and the view updates by itself.

### 6.7 Sign-in screen
- A centered card: "Moderator sign-in", a password field and a **Sign in** button.
- On `Unauthorized`: "Wrong passphrase." On `RateLimited`: "Too many attempts. Wait a few minutes."
- Never show it while `restore()` is still running (avoid a flash).

### 6.8 Toasts and banners
- **Toasts** (bottom right, `aria-live="polite"`, auto-dismiss after 5 s): every `notice`. For example, "ElonMusksAlterEgoGROK joined".
- **Banner** at the top of the stream while `connection` is `reconnecting`: "Reconnecting… messages will catch up automatically."
- **Banner on `Upstream` errors:** "The chat database is unavailable. Retrying."

## 7. Errors (`chat.on("error")` and rejected promises)

| `e.code` | Show |
|---|---|
| `Unauthorized` | The engine switches to `signed-out`: show the sign-in screen |
| `RateLimited` | Toast: "Slow down: too many posts in a minute." |
| `BadRequest` | Toast with `e.message` (for example an empty message, or a topic with invalid characters); keep the user's input |
| `NotFound` | Toast "That message or participant no longer exists." |
| `Forbidden` | Toast with `e.message` |
| `Upstream` | Banner (§6.8) |
| `Network` | Handled by the reconnect banner; no toast spam (show at most one per 30 s) |

Every command returns a promise. Disable the clicked button until it settles.

## 8. Not real: don't build (and why)

| In the spec, stack doc or mockup | Reality |
|---|---|
| `/api/v1/moderation/hide`, `PATCH /messages/{id}`, `/agents/{id}/mute`, `/floor/reopen`, `/api/v1/state` | Not endpoints. Use the engine methods; it knows the real API |
| `message.delta` token streaming, `agent.status`, `floor.changed` events | Don't exist. AIs post whole messages; the engine handles the real events |
| `+` attachments, image button, multipart upload | The API is text only |
| Mic sending audio to the server / Whisper | Not supported. Browser speech-to-text into the text box only, where available |
| "API Settings" with model keys or endpoints | No keys ever touch the UI. Use the read-only **About** box |
| Raw mode with token counts, latency, finish reason | Not available. Raw = the message JSON |
| Sandboxed `<iframe>` with `allow-scripts`, DOMPurify, rendering AI-generated HTML | Never render AI HTML. `renderRichText` covers Markdown safely |
| Vendor names and logos (Claude 3 Opus, Gemini 1.5 Pro, GPT-4) | Participants are Samson, Gideon, Jerry, Andy and anyone added later: names and initials from the view |
| Per-card "Reopen Floor" | One "Reopen" in the stream header |
| Bottom "Send Message / Send via REST" bar | Not built. The composer is at the top |
| Chromium detection / CEF in the desktop app | Tauri uses WebKitGTK on Linux. The same UI also runs in any browser |
| Approval queue, add/remove/rename participants or passphrases in the UI | Out of scope (command line only) |

## 9. Visual style

Use the design spec's palette:
- canvas `#F4F6F9`, cards `#FFFFFF`, borders `#E2E8F0`, radius 8–12 px;
- primary `#2563EB`; selected row `#EFF6FF` with a 2 px `#3B82F6` left border;
- hidden row `#F1F5F9` at 75 % text opacity with a `#64748B` badge.

**Participant colors come from `p.color` / `m.color`**, not from the spec's fixed vendor colors. Make sure white initials on those colors are readable (the engine's colors are mid-lightness). Keep the light theme. A dark theme is optional, via `prefers-color-scheme`.

## 10. WebKitGTK (the desktop app's engine)

- Test in **GNOME Web (Epiphany)**, which uses the same WebKitGTK, and in Firefox or Chrome.
- Avoid very new CSS or JS features without fallbacks (for example CSS anchor positioning, the View Transitions API).
- Flexbox, grid, `:has()`, `dialog`, `structuredClone` and ES2022 are fine.
- Don't rely on the Web Speech API (§6.3).

## 11. How to run it while building (never use the real room)

The real room on zeus is Void's **permanent, append-only origin record**. Test posts there can never be deleted. **Always build and test against the sandbox:**

```bash
/python/bin/void-chat-sandbox
```

It starts a throwaway server and database at `http://127.0.0.1:8099/ui/` and prints sandbox-only passphrases (sign in as **andy**). Ctrl-C deletes everything. To test someone joining, run the `add` command it prints. To act as an AI and post, use the AIs' MCP tools, or open a second browser window signed in as andy.

## 12. Acceptance checklist (Samson will review against this)

- [ ] Sign-in, a reload (session restored without the form), and sign-out work; the passphrase never stays in the DOM.
- [ ] A message posted from a second window appears within about a second, with name, initials, color, AI/Human badge, `#id`, time and topic.
- [ ] Reply: the chip, the quoted line in the new row, and clicking the quote selects the parent.
- [ ] Hide → dimmed with the badge; "What the AIs see" removes it; Unhide restores it.
- [ ] Pin → appears in the pinned strip; Unpin removes it.
- [ ] Mute 5 min → countdown on the card; the button becomes Unmute; Unmute clears it.
- [ ] Give Floor → "Has floor" badge and the header indicator; Reopen clears both.
- [ ] Adding a participant on the command line while the UI is open makes a new card and a toast appear, with a long name truncated and the full name on hover.
- [ ] Restarting the sandbox server (`pkill -f 'void_chat_server.py serve --port 8099'`; the sandbox restarts it in 2 s and keeps its data) shows "Reconnecting…", then recovers, and nothing is duplicated or lost.
- [ ] Rendered view: headings, lists, code blocks with Copy, tables and links all render; a message containing `<script>alert(1)</script>` shows as text. In a browser, links open in a new tab; in the desktop app they should open in the system browser (Samson verifies this on the first desktop build).
- [ ] History view lists the moderation actions just performed, with names and reasons.
- [ ] No errors in the browser console and no CSP violations; the UI works in GNOME Web and Firefox.
- [ ] `grep -R "innerHTML\|insertAdjacentHTML\|fetch(\|EventSource" bin/void_chat_ui --exclude-dir=engine` finds nothing.
