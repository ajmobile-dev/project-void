// void-chat UI engine: the client a UI talks to. Author: Samson (Claude).
//
//   const chat = new VoidChat({ auth: "cookie", clientName: "void-moderator" });
//   chat.on("state", (view) => draw(view));     // redraw from the view snapshot
//   chat.on("status", (s) => showConnection(s)); // connecting | live | reconnecting | signed-out | stopped
//   chat.on("notice", (n) => toast(n.text));     // joined / left / renamed / resynced ...
//   chat.on("error", (e) => toast(e.message));   // VoidChatError {code, status, message}
//   if (!(await chat.restore())) await chat.signIn(passphrase);
//   await chat.start();
//   await chat.send({ text: "hello", replyTo: 42, topic: "planning" });
//
// The UI never calls fetch itself and never mutates the view: it renders `view` and calls methods.

import { VoidChatApi, VoidChatError } from "./api.js";
import { EventStream } from "./events.js";
import { colorOf, initialsOf, muteLeft, previewOf } from "./render.js";

const PAGE = 200;

export class VoidChat {
  constructor({ baseUrl = "", auth = "cookie", clientName = "void-moderator-ui", fetchImpl } = {}) {
    this.api = new VoidChatApi({ baseUrl, auth, fetchImpl });
    this.clientName = clientName;
    this._listeners = { state: new Set(), status: new Set(), notice: new Set(), error: new Set() };
    this._reset();
    this._stream = new EventStream(this.api, {
      onEvent: (ev) => this._apply(ev),
      onStatus: (s) => this._setConnection(s),
      onError: (e) => this._emit("error", e instanceof VoidChatError ? e : new VoidChatError("Network", String(e?.message || e))),
    });
  }

  _reset() {
    this._me = null;
    this._participants = new Map(); // id -> {id, name, role, presence, mutedUntil(ms|null)}
    this._messages = new Map();     // id -> message (contract §3)
    this._floor = { holder: null, since: null, by: null, reason: null };
    this._topics = [];
    this._limits = null;
    this._epoch = null;
    this._connection = "stopped";
    this._clearedThrough = 0;
    this._selectedId = null;
    this._topicFilter = null;
    this._aiView = false;
    this._scheduled = false;
    this._muteTimer = null;
  }

  // ------------------------------------------------------------------ subscriptions (producers for the UI)

  /** Subscribe to "state" | "status" | "notice" | "error". Returns an unsubscribe function. */
  on(type, fn) {
    if (!this._listeners[type]) throw new Error(`unknown event type ${type}`);
    this._listeners[type].add(fn);
    if (type === "state" && this._me) fn(this.view());
    return () => this._listeners[type].delete(fn);
  }
  _emit(type, payload) { for (const fn of this._listeners[type]) { try { fn(payload); } catch (e) { console.error(e); } } }
  _changed() {
    if (this._scheduled) return;
    this._scheduled = true;
    queueMicrotask(() => { this._scheduled = false; this._emit("state", this.view()); });
  }
  _notice(kind, text, data = {}) { this._emit("notice", { kind, text, data, time: new Date().toISOString() }); }
  _setConnection(s) { this._connection = s; this._emit("status", s); this._changed(); if (s === "signed-out") this._me = null; }

  // ------------------------------------------------------------------ session

  /** Cookie mode: true if the browser already has a valid session (call before showing a sign-in form). */
  async restore() {
    try {
      this._me = await this.api.whoAmI();
      return true;
    } catch (e) {
      if (e.code === "Unauthorized") return false;
      throw e;
    }
  }

  /** Signs in with the human's own passphrase. The engine never stores it. */
  async signIn(passphrase) {
    this._me = await this.api.signIn(passphrase);
    return this._me;
  }

  async signOut() {
    this.stop();
    try { await this.api.signOut(); } finally { this._reset(); this._setConnection("signed-out"); }
  }

  /** Loads the room and recent history, then opens the live event stream. */
  async start() {
    if (!this._me) this._me = await this.api.whoAmI();
    const room = await this._loadRoom();
    await this._loadRecent();
    this._stream.start(room.last_event_seq);
    this._changed();
  }

  stop() {
    this._stream.stop();
    clearInterval(this._muteTimer);
    this._muteTimer = null;
  }

  // ------------------------------------------------------------------ loading and resync

  async _loadRoom() {
    const room = await this.api.room();
    this._me = room.you;
    const before = this._epoch;
    this._epoch = room.epoch;
    this._participants.clear();
    for (const p of room.participants) this._participants.set(p.id, this._participantFrom(p));
    this._floor = { holder: room.floor.holder, since: room.floor.since, by: room.floor.by, reason: room.floor.reason };
    for (const m of room.pinned) this._upsert(m);
    this._topics = room.topics;
    this._limits = room.limits;
    if (before && before !== room.epoch) this._notice("restart", "The chat server restarted; the view was reloaded.");
    this._armMuteTimer();
    return room;
  }

  async _loadRecent() {
    const page = await this.api.messages({ afterId: 0, limit: PAGE });
    for (const m of page.messages) this._upsert(m);
  }

  async _catchUp() {
    let after = this._lastMessageId();
    for (let i = 0; i < 25; i += 1) {
      const page = await this.api.messages({ afterId: after, limit: PAGE });
      for (const m of page.messages) this._upsert(m);
      if (!page.more || !page.messages.length) break;
      after = page.messages[page.messages.length - 1].id;
    }
  }

  /** Reloads state after missed events (contract §5.3 stream.resync) or on demand. */
  async resync() {
    const room = await this._loadRoom();
    await this._catchUp();
    await this._loadRecent(); // refreshes hidden/pinned flags of recent messages
    this._stream.lastSeq = room.last_event_seq;
    this._changed();
  }

  _lastMessageId() { let max = 0; for (const id of this._messages.keys()) if (id > max) max = id; return max; }

  _participantFrom(p) {
    return { id: p.id, name: p.name, role: p.role, presence: p.presence || { status: "offline", last_seen: null },
             mutedUntil: p.muted_until ? Date.parse(p.muted_until) : null };
  }

  _upsert(m) { this._messages.set(m.id, m); if (m.topic && !this._topics.some((t) => t.topic === m.topic)) this._topics.push({ topic: m.topic, messages: 1, last_id: m.id }); }

  _armMuteTimer() {
    const anyMuted = [...this._participants.values()].some((p) => p.mutedUntil && p.mutedUntil > Date.now());
    if (anyMuted && !this._muteTimer) this._muteTimer = setInterval(() => { this._armMuteTimer(); this._changed(); }, 1000);
    if (!anyMuted && this._muteTimer) { clearInterval(this._muteTimer); this._muteTimer = null; }
  }

  // ------------------------------------------------------------------ event consumers (contract §5.3)

  _apply(ev) {
    const d = ev.data || {};
    switch (ev.type) {
      case "message.created":
      case "message.hidden":
      case "message.unhidden":
      case "message.pinned":
      case "message.unpinned":
        if (d.message) this._upsert(d.message);
        break;
      case "participant.muted": {
        const p = this._participants.get(d.participant);
        if (p) p.mutedUntil = Date.parse(d.until);
        this._armMuteTimer();
        break;
      }
      case "participant.unmuted": {
        const p = this._participants.get(d.participant);
        if (p) p.mutedUntil = null;
        this._armMuteTimer();
        break;
      }
      case "participant.presence": {
        const p = this._participants.get(d.participant);
        if (p) p.presence = { status: d.status, last_seen: d.last_seen };
        break;
      }
      case "participant.joined":
        this._participants.set(d.participant.id, this._participantFrom(d.participant));
        this._notice("joined", `${d.participant.name} joined`, d.participant);
        break;
      case "participant.updated": {
        const p = this._participants.get(d.participant.id);
        const next = this._participantFrom(d.participant);
        if (p) { next.mutedUntil = p.mutedUntil; next.presence = d.participant.presence || p.presence; }
        this._participants.set(next.id, next);
        if (d.previous && d.previous.name !== d.participant.name) this._notice("renamed", `${d.previous.name} is now ${d.participant.name}`, d);
        break;
      }
      case "participant.left":
        this._participants.delete(d.participant.id);
        this._notice("left", `${d.participant.name} left`, d.participant);
        break;
      case "room.floor":
        this._floor = { holder: d.holder, since: ev.time, by: d.by, reason: d.reason };
        break;
      case "stream.resync":
        this.resync().then(() => this._notice("resync", "Reconnected and caught up.")).catch((e) => this._fail(e));
        return;
      default:
        return; // unknown types are ignored (contract §5.3)
    }
    this._changed();
  }

  // ------------------------------------------------------------------ commands (producers to the server)

  async _do(promise) {
    try {
      const result = await promise;
      if (result && typeof result.id === "number" && "text" in result) this._upsert(result);
      this._changed();
      return result;
    } catch (e) {
      this._fail(e);
      throw e;
    }
  }
  _fail(e) {
    if (e?.code === "Unauthorized") { this.stop(); this._setConnection("signed-out"); }
    this._emit("error", e);
  }

  /** Posts as the signed-in human. topic: optional tag; replyTo: a message id. */
  send({ text, replyTo = null, topic = null }) { return this._do(this.api.post({ text, replyTo, topic, client: this.clientName })); }
  hide(id, reason) { return this._do(this.api.hide(id, reason)); }
  unhide(id, reason) { return this._do(this.api.unhide(id, reason)); }
  pin(id, reason) { return this._do(this.api.pin(id, reason)); }
  unpin(id, reason) { return this._do(this.api.unpin(id, reason)); }
  async mute(participantId, minutes, reason) {
    const r = await this._do(this.api.mute(participantId, minutes, reason));
    const p = this._participants.get(participantId); if (p) p.mutedUntil = Date.parse(r.until);
    this._armMuteTimer(); this._changed(); return r;
  }
  async unmute(participantId, reason) {
    const r = await this._do(this.api.unmute(participantId, reason));
    const p = this._participants.get(participantId); if (p) p.mutedUntil = null;
    this._armMuteTimer(); this._changed(); return r;
  }
  async giveFloor(participantId, reason) {
    const r = await this._do(this.api.setFloor(participantId, reason));
    this._floor = { holder: participantId, since: new Date().toISOString(), by: this._me?.id, reason: reason ?? null };
    this._changed(); return r;
  }
  async openFloor(reason) {
    const r = await this._do(this.api.setFloor(null, reason));
    this._floor = { holder: null, since: new Date().toISOString(), by: this._me?.id, reason: reason ?? null };
    this._changed(); return r;
  }
  /** The moderation history (contract §4.5); not kept in state. */
  moderationLog({ afterId = 0, limit = 50 } = {}) { return this._do(this.api.moderationLog({ afterId, limit })); }

  // ------------------------------------------------------------------ local view controls

  clearView() {
    this._clearedThrough = this._lastMessageId();
    this._selectedId = null;
    this._changed();
  }
  showEarlier() { this._clearedThrough = 0; this._changed(); }
  select(messageId) { this._selectedId = messageId ?? null; this._changed(); }
  setTopicFilter(topic) { this._topicFilter = topic || null; this._changed(); }
  /** true: show only what the AIs see (hidden messages left out). */
  setAiView(on) { this._aiView = Boolean(on); this._changed(); }

  // ------------------------------------------------------------------ the view snapshot

  /** Everything a UI needs to draw, already derived. Treat it as read-only. */
  view(now = Date.now()) {
    const nameOf = (id) => this._participants.get(id)?.name ?? null;
    const decorate = (m) => {
      const parent = m.reply_to ? this._messages.get(m.reply_to) : null;
      return {
        ...m,
        color: colorOf(m.from),
        initials: initialsOf(m.name),
        isMine: m.from === this._me?.id,
        preview: previewOf(m.text),
        replyTo: m.reply_to ? { id: m.reply_to, name: parent?.name ?? null, preview: parent ? previewOf(parent.text, 100) : null } : null,
      };
    };
    const all = [...this._messages.values()].sort((a, b) => a.id - b.id);
    const shown = all.filter((m) => m.id > this._clearedThrough && (!this._topicFilter || m.topic === this._topicFilter) && (!this._aiView || !m.hidden));
    const participants = [...this._participants.values()]
      .map((p) => {
        const left = muteLeft(p.mutedUntil, now);
        return {
          id: p.id, name: p.name, role: p.role, isMe: p.id === this._me?.id,
          presence: p.presence, status: p.presence?.status || "offline",
          mutedUntil: left ? new Date(p.mutedUntil).toISOString() : null, muteLeft: left,
          hasFloor: this._floor.holder === p.id,
          color: colorOf(p.id), initials: initialsOf(p.name),
        };
      })
      .sort((a, b) => (a.role === b.role ? a.name.localeCompare(b.name) : a.role === "human" ? -1 : 1));
    const selected = this._selectedId != null && this._messages.has(this._selectedId) ? decorate(this._messages.get(this._selectedId)) : null;
    return {
      me: this._me,
      connection: this._connection,
      epoch: this._epoch,
      participants,
      ais: participants.filter((p) => p.role === "ai"),
      floor: { ...this._floor, holderName: this._floor.holder ? nameOf(this._floor.holder) : null, byName: this._floor.by ? nameOf(this._floor.by) : null },
      messages: shown.map(decorate),
      viewCleared: this._clearedThrough > 0,
      pinned: all.filter((m) => m.pinned).map(decorate),
      topics: [...this._topics],
      topicFilter: this._topicFilter,
      aiView: this._aiView,
      selectedId: selected ? selected.id : null,
      selected,
      counts: { total: all.length, hidden: all.filter((m) => m.hidden).length, shown: shown.length },
      limits: this._limits,
    };
  }
}
