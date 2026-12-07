import {
  VoidChat,
  renderRichText,
  formatTime,
  formatDateTime,
  truncate,
  ENGINE_VERSION,
} from "./engine/index.js";

const chat = new VoidChat({ auth: "cookie", clientName: "void-moderator" });
const $ = (id) => document.getElementById(id);
const rows = new Map();
let view,
  section = "Workspace",
  reply = null,
  raw = false,
  pinIndex = 0;
let historyRequest = 0,
  inspectorKey,
  upstream = false,
  recognition;
const paths = {
  Workspace: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  History: "M12 3a9 9 0 1 1-.01 0 M12 7v6l4 2",
  Roster:
    "M9 4a3 3 0 1 1-.01 0 M2 21v-2a7 7 0 0 1 14 0v2 M16 5a3 3 0 0 1 0 6 M18 14a6 6 0 0 1 4 6",
  Help: "M12 3a9 9 0 1 1-.01 0 M9 9a3 3 0 1 1 5 2c-1 1-2 1-2 4 M12 17v1",
  "Sign out": "M10 4H4v16h6 M8 12h13 M16 7l5 5-5 5",
};
function el(tag, text, cls) {
  const n = document.createElement(tag);
  if (text != null) n.textContent = text;
  if (cls) n.className = cls;
  return n;
}
function toast(text) {
  const n = el("div", text, "toast");
  $("toasts").append(n);
  setTimeout(() => n.remove(), 5000);
}
function banner() {
  const msg = upstream
    ? "The chat database is unavailable. Retrying."
    : view?.connection === "reconnecting"
      ? "Reconnecting… messages will catch up automatically."
      : "";
  $("banner").textContent = msg;
  $("banner").hidden = !msg;
}
const reported = new WeakSet();
let lastNetworkNotice = -Infinity;
function error(e) {
  if (reported.has(e)) return;
  reported.add(e);
  if (e.code === "Unauthorized") return signInScreen();
  if (e.code === "Upstream") {
    upstream = true;
    banner();
    return;
  }
  if (e.code === "Network") {
    banner();
    if (performance.now() - lastNetworkNotice >= 30000) {
      lastNetworkNotice = performance.now();
      toast("Connection interrupted. Check your connection.");
    }
    return;
  }
  toast(
    {
      RateLimited: "Slow down: too many posts in a minute.",
      NotFound: "That message or participant no longer exists.",
    }[e.code] || e.message,
  );
}
async function run(button, fn) {
  if (button.disabled) return;
  button.disabled = true;
  try {
    await fn();
  } catch (e) {
    error(e);
  } finally {
    button.disabled = false;
  }
}
function button(label, fn) {
  const b = el("button", label);
  b.type = "button";
  b.addEventListener("click", (e) => {
    e.stopPropagation();
    run(b, fn);
  });
  return b;
}
function copy(text) {
  return navigator.clipboard.writeText(text).then(() => toast("Copied."));
}
function avatar(p) {
  const a = el("span", p.initials, "avatar");
  a.style.backgroundColor = p.color;
  a.setAttribute("aria-hidden", "true");
  return a;
}
function badge(role) {
  return el(
    "span",
    role === "ai" ? "AI" : role === "human" ? "Human" : "Unknown",
    "badge",
  );
}
function status(p) {
  return el(
    "span",
    p.status[0].toUpperCase() + p.status.slice(1),
    "pill " + p.status,
  );
}
function date(value) {
  return value ? formatDateTime(value) : "—";
}
function modal(title, text) {
  $("dialog").querySelector("h2").textContent = title;
  $("dialog-body").textContent = text;
  $("dialog").showModal();
}
function rail(name, fn, bottom = false) {
  const b = button("", fn);
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg"),
    path = document.createElementNS(ns, "path");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.6");
  path.setAttribute("d", paths[name]);
  svg.append(path);
  b.append(svg);
  b.title = name;
  b.setAttribute("aria-label", name);
  $(bottom ? "navbottom" : "navtop").append(b);
}
for (const name of ["Workspace", "History", "Roster"])
  rail(name, () => navigate(name));
rail(
  "Help",
  () =>
    modal(
      "Keyboard shortcuts",
      "Enter — send a message\nShift + Enter — new line\nEsc — close a dialog\nLeft / Right — resize the focused inspector divider",
    ),
  true,
);
rail("Sign out", () => chat.signOut(), true);
$("profile").querySelector("button").onclick = (e) =>
  run(e.currentTarget, () => chat.signOut());
$("about").onclick = () =>
  modal(
    "About",
    [
      location.origin,
      "Engine " + ENGINE_VERSION,
      "Connection: " + view.connection,
    ].join("\n"),
  );
function drawCards(ais) {
  const existing = new Map(
    [...$("agents").children].map((n) => [n.dataset.id, n]),
  );
  $("agent-count").textContent = ais.length;
  ais.forEach((p, i) => {
    let card = existing.get(p.id);
    const key = JSON.stringify([
      p.name,
      p.status,
      p.hasFloor,
      p.mutedUntil,
      p.color,
    ]);
    if (!card || card.dataset.key !== key) {
      const old = card;
      card = el("article", null, "card");
      card.dataset.id = p.id;
      card.dataset.key = key;
      const head = el("div", null, "card-head"),
        name = el("strong", truncate(p.name, 18));
      name.title = p.name;
      const menu = el("details"),
        summary = el("summary", "⋮"),
        pop = el("div", null, "popup");
      summary.setAttribute("aria-label", p.name + " details");
      pop.append(
        button("Copy id", () => copy(p.id)),
        el("p", null, "last-seen"),
      );
      menu.append(summary, pop);
      head.append(avatar(p), name, badge(p.role), menu);
      const tags = el("div", null, "tags");
      tags.append(status(p));
      if (p.muteLeft) tags.append(el("span", "", "pill muted"));
      const actions = el("div", null, "actions");
      if (p.muteLeft) actions.append(button("Unmute", () => chat.unmute(p.id)));
      else {
        const mute = el("select");
        mute.setAttribute("aria-label", "Mute " + p.name);
        mute.add(new Option("Mute ▾", ""));
        for (const n of [5, 15, 60]) mute.add(new Option(n + " min", n));
        mute.onchange = () => {
          const minutes = Number(mute.value);
          mute.value = "";
          if (minutes) run(mute, () => chat.mute(p.id, minutes));
        };
        actions.append(mute);
      }
      const wake = button("☀ Wake", async () => {
        await chat.send({text: "@" + p.id + " are you there?", topic: "wake"});
        toast("Called " + p.name + " in the room.");
      });
      wake.title = "Call " + p.name + " in the room";
      actions.append(wake);
      card.append(head, tags, actions);
      if (old) old.replaceWith(card);
    }
    if ($("agents").children[i] !== card)
      $("agents").insertBefore(card, $("agents").children[i] || null);
    const muted = card.querySelector(".muted");
    if (muted) muted.textContent = "Muted · " + p.muteLeft;
    card.querySelector(".last-seen").textContent =
      "Last seen: " + date(p.presence.last_seen);
    existing.delete(p.id);
  });
  for (const n of existing.values()) n.remove();
}
function select(id) {
  chat.select(id);
  if (!chat.view().selected) toast("Message is outside the loaded history.");
}
function setReply(m) {
  reply = m;
  $("reply").hidden = !m;
  $("reply").firstElementChild.textContent = m
    ? "Replying to #" + m.id + " " + m.name
    : "";
  if (m) $("draft").focus();
}
$("reply").querySelector("button").onclick = () => setReply(null);
function updateRow(row, m) {
  const head = el("div", null, "row-head"),
    time = el("small", formatTime(m.time));
  time.title = date(m.time);
  head.append(
    el("strong", m.name),
    badge(m.role),
    time,
    el("small", "#" + m.id),
  );
  if (m.topic) head.append(el("span", m.topic, "tag"));
  if (m.pinned) head.append(el("span", "Pinned", "tag floor"));
  if (m.hidden) head.append(el("span", "HIDDEN FROM AIs", "badge hidden-mark"));
  const content = el("div", null, "row-main");
  content.append(head);
  if (m.replyTo) {
    const q = button(
      "↪ " +
        (m.replyTo.name || "#" + m.replyTo.id) +
        ": " +
        (m.replyTo.preview || "View message"),
      () => select(m.replyTo.id),
    );
    q.className = "quote";
    content.append(q);
  }
  const actions = el("div", null, "tools");
  actions.append(
    button("Reply", () => setReply(m)),
    button(m.hidden ? "Unhide" : "Hide", () =>
      m.hidden ? chat.unhide(m.id) : chat.hide(m.id),
    ),
    button(m.pinned ? "Unpin" : "Pin", () =>
      m.pinned ? chat.unpin(m.id) : chat.pin(m.id),
    ),
  );
  content.append(el("div", m.text, "body"), actions);
  row.replaceChildren(avatar(m), content);
}
function visibleReply(message, visibleIds) {
  if (!message?.replyTo || !view.aiView || visibleIds.has(message.replyTo.id))
    return message;
  return {
    ...message,
    replyTo: { id: message.replyTo.id, name: null, preview: null },
  };
}
function drawRows(v, visibleIds) {
  const list = $("messages"),
    nearBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 70;
  const keep = visibleIds;
  for (const [id, row] of rows)
    if (!keep.has(id)) {
      row.remove();
      rows.delete(id);
    }
  list.querySelector(".empty")?.remove();
  for (const [i, message] of v.messages.entries()) {
    const m = visibleReply(message, visibleIds);
    let row = rows.get(m.id);
    if (!row) {
      row = el("article");
      row.tabIndex = 0;
      rows.set(m.id, row);
      row.onclick = () => select(m.id);
      row.onkeydown = (e) => {
        if (e.target === row && e.key === "Enter") select(m.id);
      };
    }
    const key = JSON.stringify(m);
    if (row.messageKey !== key) {
      updateRow(row, m);
      row.messageKey = key;
    }
    row.className =
      "message" +
      (v.selectedId === m.id ? " selected" : "") +
      (m.hidden ? " hidden-row" : "");
    if (list.children[i] !== row)
      list.insertBefore(row, list.children[i] || null);
  }
  if (!rows.size) list.append(el("p", "No messages to show.", "empty"));
  if (nearBottom) list.scrollTop = list.scrollHeight;
}
function drawPinned(v) {
  const items = v.pinned.filter((m) => !v.aiView || !m.hidden);
  pinIndex = items.length ? pinIndex % items.length : 0;
  const strip = el("div", null, "pinstrip");
  strip.append(el("strong", "Pinned messages · " + items.length));
  if (items.length) {
    const m = items[pinIndex];
    strip.append(button("#" + m.id + " " + m.preview, () => select(m.id)));
    if (items.length > 1)
      strip.append(
        button("Next", () => {
          pinIndex++;
          drawPinned(view);
        }),
      );
  }
  $("pinned").replaceChildren(strip);
}
function drawInspector(m) {
  const key = JSON.stringify([m, raw]);
  if (key === inspectorKey) return;
  inspectorKey = key;
  const head = $("inspect-head"),
    pane = $("document");
  head.replaceChildren();
  $("meta").textContent = "";
  if (!m) {
    pane.replaceChildren(el("p", "Select a message to inspect it.", "empty"));
    return;
  }
  head.append(
    avatar(m),
    el("strong", "Selected: " + m.name),
    el("small", formatTime(m.time) + " · #" + m.id),
  );
  if (m.topic) head.append(el("span", m.topic, "tag"));
  head.append(
    button(raw ? "Rendered" : "Open raw", () => {
      raw = !raw;
      drawInspector(m);
    }),
    button("Copy", () => copy(m.text)),
  );
  pane.replaceChildren(
    raw ? el("pre", JSON.stringify(m, null, 2), "raw") : renderRichText(m.text),
  );
  for (const block of pane.querySelectorAll(".vc-code"))
    block
      .querySelector(".vc-code-header")
      ?.append(button("Copy", () => copy(block.dataset.code)));
  $("meta").textContent = [
    m.via?.toUpperCase(),
    m.client,
    m.hidden ? "Hidden from AIs" : "Visible to AIs",
    m.pinned ? "Pinned" : null,
  ]
    .filter(Boolean)
    .join(" · ");
  pane.scrollTop = 0;
}
function table(headers) {
  const t = el("table"),
    r = t.createTHead().insertRow();
  for (const h of headers) r.append(el("th", h));
  return t;
}
function cells(body, values) {
  const row = body.insertRow();
  for (const value of values)
    row
      .insertCell()
      .append(
        value instanceof Node
          ? value
          : document.createTextNode(String(value ?? "—")),
      );
}
function drawRoster() {
  const t = table([
      "Participant",
      "ID",
      "Role",
      "Presence",
      "Last seen",
      "Muted until",
    ]),
    body = t.createTBody();
  for (const p of view.participants) {
    const who = el("div", null, "identity");
    who.append(avatar(p), el("strong", p.name));
    cells(body, [
      who,
      p.id,
      badge(p.role),
      status(p),
      date(p.presence.last_seen),
      date(p.mutedUntil),
    ]);
  }
  $("aux-body").replaceChildren(t);
}
async function history() {
  const token = ++historyRequest;
  const t = table(["Time", "Moderator", "Action", "Target", "Until", "Reason"]),
    body = t.createTBody();
  let afterId = 0;
  const load = async () => {
    const page = await chat.moderationLog({ afterId, limit: 50 });
    if (token !== historyRequest || section !== "History") return;
    for (const a of page.entries) {
      const target = a.message_id
        ? button("#" + a.message_id, () => {
            navigate("Workspace");
            select(a.message_id);
          })
        : a.participant_name;
      cells(body, [
        date(a.time),
        a.by_name,
        a.action,
        target,
        date(a.until),
        a.reason,
      ]);
      afterId = a.id;
    }
    newer.hidden = !page.more || !page.entries.length;
    if (!body.rows.length) cells(body, ["No moderation actions yet."]);
  };
  const newer = button("Load newer", load);
  newer.hidden = true;
  $("aux-body").replaceChildren(t, newer);
  await load();
}
async function navigate(name) {
  section = name;
  $("workspace").hidden = name !== "Workspace";
  $("aux").hidden = name === "Workspace";
  for (const b of $("navtop").children)
    b.classList.toggle("active", b.title === name);
  $("aux-title").textContent = name;
  if (name === "Roster") drawRoster();
  if (name === "History") await history();
}
function render(v) {
  view = v;
  if (!v.me) return;
  $("gate").hidden = true;
  $("login").hidden = true;
  $("shell").hidden = false;
  $("profile").hidden = false;
  $("identity").textContent = v.me.name + " · Moderator";
  $("connection").textContent =
    {
      live: "Live",
      connecting: "Reconnecting…",
      reconnecting: "Reconnecting…",
      stopped: "Stopped",
    }[v.connection] || v.connection;
  $("connection").className = "pill " + v.connection;
  banner();
  $("floor").textContent = v.floor.paused ? "AI replies paused" : "Free chat";
  $("pause-ai").setAttribute("aria-pressed", String(v.floor.paused));
  const filter = $("filter"),
    topics = v.topics.map((t) => t.topic);
  if (filter.dataset.key !== JSON.stringify(topics)) {
    filter.replaceChildren(
      new Option("All topics", ""),
      ...topics.map((t) => new Option(t, t)),
    );
    filter.dataset.key = JSON.stringify(topics);
  }
  filter.value = v.topicFilter || "";
  $("ai-view").checked = v.aiView;
  $("draft").maxLength = v.limits?.max_text_chars || 8000;
  $("topic").maxLength = v.limits?.max_topic_chars || 40;
  count();
  const gideon = v.ais.find((p) => p.id === "gideon");
  $("wake-gideon").hidden = !gideon || gideon.status === "active";
  $("wake-status").textContent = v.gideonWake;
  $("wake-status").hidden = !v.gideonWake;
  drawCards(v.ais.filter((p) => p.status === "active"));
  const visibleIds = new Set(v.messages.map((m) => m.id));
  $("clear-view").disabled = !v.messages.length;
  $("show-earlier").hidden = !v.viewCleared;
  drawRows(v, visibleIds);
  drawPinned(v);
  drawInspector(
    v.aiView && v.selected?.hidden
      ? null
      : visibleReply(v.selected, visibleIds),
  );
  if (section === "Roster") drawRoster();
}
$("wake-gideon").onclick = (e) => run(e.currentTarget, () =>
  chat.send({text: "@gideon are you there?", topic: "wake"}));
$("clear-view").onclick = () => {
  setReply(null);
  chat.clearView();
};
$("show-earlier").onclick = () => chat.showEarlier();
$("filter").onchange = (e) => chat.setTopicFilter(e.target.value || null);
$("ai-view").onchange = (e) => chat.setAiView(e.target.checked);
$("pause-ai").onclick = (e) => run(e.currentTarget, () => chat.setPaused(!view.floor.paused));
function count() {
  $("counter").textContent =
    $("draft").value.length +
    " / " +
    ($("draft").maxLength > 0 ? $("draft").maxLength : 8000);
}
$("draft").oninput = count;
$("draft").onkeydown = (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    $("compose").requestSubmit();
  }
};
$("compose").onsubmit = (e) => {
  e.preventDefault();
  run($("send"), async () => {
    const text = $("draft").value,
      target = reply;
    await chat.send({
      text,
      topic: $("topic").value.trim() || null,
      replyTo: target?.id || null,
    });
    if ($("draft").value === text) $("draft").value = "";
    if (reply === target) setReply(null);
    count();
    $("draft").focus();
  });
};
const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
if (Speech) {
  $("mic").hidden = false;
  $("mic").onclick = () =>
    run($("mic"), async () => {
      recognition = new Speech();
      await new Promise((resolve, reject) => {
        recognition.onresult = (e) => {
          $("draft").value = [$("draft").value, e.results[0][0].transcript]
            .filter(Boolean)
            .join(" ")
            .slice(0, $("draft").maxLength);
          count();
        };
        recognition.onend = resolve;
        recognition.onerror = (e) =>
          reject(new Error("Microphone: " + e.error));
        recognition.start();
      });
    });
}
function width(n) {
  const px = Math.max(380, Math.min(480, n));
  document.documentElement.style.setProperty("--width", px + "px");
  $("divider").setAttribute("aria-valuenow", px);
  return px;
}
function saveWidth(n) {
  try {
    localStorage.setItem("inspector-width", width(n));
  } catch {}
}
try {
  width(Number(localStorage.getItem("inspector-width")) || 400);
} catch {
  width(400);
}
const divider = $("divider");
divider.setAttribute("aria-valuemin", "380");
divider.setAttribute("aria-valuemax", "480");
divider.onpointerdown = (e) => divider.setPointerCapture(e.pointerId);
divider.onpointermove = (e) => {
  if (divider.hasPointerCapture(e.pointerId))
    width($("workspace").getBoundingClientRect().right - e.clientX - 12);
};
divider.onpointerup = (e) => {
  divider.releasePointerCapture(e.pointerId);
  saveWidth(Number(divider.getAttribute("aria-valuenow")));
};
divider.onkeydown = (e) => {
  if (["ArrowLeft", "ArrowRight"].includes(e.key)) {
    e.preventDefault();
    saveWidth(
      Number(divider.getAttribute("aria-valuenow")) +
        (e.key === "ArrowLeft" ? 10 : -10),
    );
  }
};
function signInScreen() {
  recognition?.abort();
  $("dialog").close();
  $("profile").open = false;
  $("profile").hidden = true;
  $("gate").hidden = false;
  $("shell").hidden = true;
  $("login").hidden = false;
  $("retry").hidden = true;
  $("login-status").textContent = "";
  $("compose").reset();
  setReply(null);
  raw = false;
  inspectorKey = null;
  upstream = false;
  rows.clear();
  for (const id of [
    "agents",
    "messages",
    "inspect-head",
    "document",
    "meta",
    "pinned",
    "aux-body",
    "toasts",
  ])
    $(id).replaceChildren();
  navigate("Workspace");
  $("pass").focus();
}
$("login").onsubmit = (e) => {
  e.preventDefault();
  const pass = $("pass").value;
  $("login").reset();
  run($("login").querySelector("button"), async () => {
    try {
      await chat.signIn(pass);
      await chat.start();
    } catch (e) {
      $("login-status").textContent =
        {
          Unauthorized: "Wrong passphrase.",
          RateLimited: "Too many attempts. Wait a few minutes.",
        }[e.code] || e.message;
    }
  });
};
async function boot() {
  try {
    if (await chat.restore()) await chat.start();
    else signInScreen();
  } catch (e) {
    $("login-status").textContent = e.message;
    $("retry").hidden = false;
  }
}
$("retry").onclick = (e) => run(e.currentTarget, boot);
chat.on("state", render);
chat.on("notice", (n) => toast(n.text));
chat.on("status", (s) => {
  if (s === "signed-out") signInScreen();
  if (s === "live") {
    upstream = false;
    banner();
  }
});
chat.on("error", error);
navigate("Workspace");
boot();
