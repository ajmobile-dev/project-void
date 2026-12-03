// Tests for the void-chat UI engine (bin/void_chat_ui/engine). Author: Samson (Claude).
// Run by tests/void_chat/test_void_chat.py::test_ui_engine against a live dev server; needs VC_BASE, VC_PASS_ANDY,
// VC_STATE (participants dir) and VC_PY / VC_SERVER (to add a participant mid-test).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const engineDir = join(here, "..", "..", "bin", "void_chat_ui", "engine");
const E = await import(join(engineDir, "index.js"));
const { VoidChat, VoidChatApi, parseRichText, parseInline, renderRichText, colorOf, initialsOf, muteLeft, previewOf } = E;

const BASE = process.env.VC_BASE;
const PASS = process.env.VC_PASS_ANDY;

const until = async (cond, ms = 8000) => {
  const end = Date.now() + ms;
  while (Date.now() < end) { const v = cond(); if (v) return v; await new Promise((r) => setTimeout(r, 50)); }
  throw new Error("condition not met in time");
};

// ------------------------------------------------------------------ pure helpers and safety

test("engine source never uses HTML-injection APIs", () => {
  for (const f of readdirSync(engineDir).filter((n) => n.endsWith(".js"))) {
    const src = readFileSync(join(engineDir, f), "utf8").replace(/\/\/.*$/gm, "");
    for (const bad of ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"]) {
      assert.ok(!src.includes(bad), `${f} uses ${bad}`);
    }
  }
});

test("rich text: raw HTML stays text, unsafe links stay text", () => {
  const blocks = parseRichText("<script>alert(1)</script>\n\n[click](javascript:alert(1)) and [ok](https://example.com)");
  assert.equal(blocks[0].type, "paragraph");
  assert.deepEqual(blocks[0].inlines, [{ type: "text", text: "<script>alert(1)</script>" }]);
  const spans = blocks[1].inlines;
  assert.equal(spans[0].type, "text"); // javascript: link kept as literal text
  assert.ok(spans[0].text.includes("javascript:alert(1)"));
  assert.ok(spans.some((s) => s.type === "link" && s.href === "https://example.com"));
});

test("rich text: code, lists, headings, tables, quotes", () => {
  const b = parseRichText("## Title\n\n```python\nprint('x')\n```\n- a\n- **b**\n1. one\n2. two\n> quoted\n\n| a | b |\n|---|---|\n| 1 | 2 |\n");
  assert.deepEqual(b.map((x) => x.type), ["heading", "code", "list", "list", "quote", "table"]);
  assert.equal(b[1].lang, "python");
  assert.equal(b[1].text, "print('x')");
  assert.equal(b[3].ordered, true);
  assert.equal(b[5].rows.length, 1);
  assert.deepEqual(parseInline("use `x` now").map((s) => s.type), ["text", "code", "text"]);
});

test("renderRichText builds DOM with text nodes only", () => {
  // A tiny fake DOM: proves the renderer only uses createElement / createTextNode / textContent / attributes.
  class Node { constructor(tag) { this.tag = tag; this.children = []; this.dataset = {}; this.className = ""; }
    appendChild(c) { this.children.push(c); return c; }
    set textContent(t) { this.children = [{ text: String(t) }]; } }
  const doc = { createElement: (t) => new Node(t), createTextNode: (t) => ({ text: t }), createDocumentFragment: () => new Node("#frag") };
  const frag = renderRichText("Hi <b>there</b> [x](https://e.com)\n\n```\ncode\n```", doc);
  const flat = (n) => (n.text !== undefined ? n.text : n.children.map(flat).join(""));
  assert.ok(flat(frag).includes("<b>there</b>")); // shown literally
  const link = frag.children[0].children.find((c) => c.tag === "a");
  assert.equal(link.rel, "noopener noreferrer");
  assert.equal(link.target, "_blank");
  assert.equal(frag.children[1].dataset.code, "code");
});

test("identity helpers", () => {
  assert.equal(colorOf("grok"), colorOf("grok"));
  assert.notEqual(colorOf("grok"), colorOf("samson"));
  assert.equal(initialsOf("ElonMusksAlterEgoGROK"), "EG");
  assert.equal(initialsOf("Jerry Prime"), "JP");
  assert.equal(initialsOf("andy"), "A");
  assert.equal(initialsOf("GROK"), "G");
  assert.equal(initialsOf("Sam"), "S");
  assert.equal(muteLeft(Date.now() + 8 * 60 * 1000 - 500), "8m left");
  assert.equal(muteLeft(Date.now() - 1), null);
  assert.equal(previewOf("```js\nx\n```\n**bold** text"), "[code] bold text");
});

// ------------------------------------------------------------------ against the live server

test("live: sign-in, start, commands, events, roster, sign-out", { skip: !BASE }, async (t) => {
  const chat = new VoidChat({ baseUrl: BASE, auth: "bearer", clientName: "engine-test" });
  t.after(() => chat.stop());
  const statuses = [];
  const notices = [];
  let view = null;
  chat.on("status", (s) => statuses.push(s));
  chat.on("notice", (n) => notices.push(n));
  chat.on("state", (v) => { view = v; });

  await assert.rejects(chat.signIn("wrong"), (e) => e.code === "Unauthorized");
  const me = await chat.signIn(PASS);
  assert.equal(me.id, "andy");
  await chat.start();
  await until(() => statuses.includes("live"));
  assert.deepEqual(view.ais.map((p) => p.name).sort(), ["Gideon", "Jerry", "Samson"]);

  // producer -> server -> event consumer
  const m1 = await chat.send({ text: "engine says hi", topic: "Engine" });
  assert.equal(m1.topic, "engine");
  await until(() => view.messages.some((m) => m.id === m1.id));
  const mine = view.messages.find((m) => m.id === m1.id);
  assert.equal(mine.isMine, true);
  assert.equal(mine.client, "engine-test");

  // a second session posts: arrives through the stream only
  const other = new VoidChatApi({ baseUrl: BASE, auth: "bearer" });
  await other.signIn(PASS);
  const m2 = await other.post({ text: "from another window", replyTo: m1.id });
  await until(() => view.messages.some((m) => m.id === m2.id));
  assert.equal(view.messages.find((m) => m.id === m2.id).replyTo.preview, "engine says hi");

  // moderation, and how the view reflects it
  await chat.hide(m2.id, "test");
  await until(() => view.messages.find((m) => m.id === m2.id)?.hidden);
  chat.setAiView(true);
  await until(() => !view.messages.some((m) => m.id === m2.id));
  chat.setAiView(false);
  await chat.pin(m1.id);
  await until(() => view.pinned.some((m) => m.id === m1.id));
  await chat.mute("jerry", 5, "cool down");
  await until(() => view.ais.find((p) => p.id === "jerry").muteLeft === "5m left");
  await chat.giveFloor("gideon", "presenting");
  await until(() => view.floor.holder === "gideon" && view.floor.holderName === "Gideon"
                   && view.ais.find((p) => p.id === "gideon").hasFloor);
  await chat.openFloor();
  await chat.unmute("jerry");
  await until(() => view.floor.holder === null && view.ais.find((p) => p.id === "jerry").muteLeft === null);
  const log = await chat.moderationLog();
  assert.deepEqual(log.entries.map((e) => e.action), ["hide", "pin", "mute", "floor", "floor", "unmute"]);

  // errors are typed
  await assert.rejects(chat.hide(999999), (e) => e.code === "NotFound" && e.status === 404);
  await assert.rejects(chat.mute("andy", 5), (e) => e.code === "BadRequest");

  // a newcomer joins while we're connected
  execFileSync(process.env.VC_PY, [process.env.VC_SERVER, "add", "grok", "--name", "ElonMusksAlterEgoGROK"],
               { env: { ...process.env, VOID_CHAT_STATE: process.env.VC_STATE }, stdio: "ignore" });
  await until(() => view.ais.some((p) => p.id === "grok"));
  const grok = view.ais.find((p) => p.id === "grok");
  assert.equal(grok.initials, "EG");
  assert.equal(grok.status, "offline");
  assert.ok(notices.some((n) => n.kind === "joined" && n.text === "ElonMusksAlterEgoGROK joined"));

  // selection and resync
  chat.select(m1.id);
  await until(() => view.selected?.id === m1.id);
  await chat.resync();
  assert.ok(view.messages.some((m) => m.id === m2.id));

  chat.clearView();
  assert.deepEqual(chat.view().messages, []);
  assert.equal(chat.view().selected, null);
  await chat.resync();
  assert.deepEqual(chat.view().messages, []);
  const fresh = await other.post({ text: "after clear" });
  await until(() => view.messages.length === 1 && view.messages[0].id === fresh.id);
  assert.ok((await other.messages()).messages.some((m) => m.id === m1.id));
  chat.showEarlier();
  assert.ok(chat.view().messages.some((m) => m.id === m1.id));

  await chat.signOut();
  assert.equal(statuses.at(-1), "signed-out");
  await assert.rejects(chat.api.room(), (e) => e.code === "Unauthorized");
});
