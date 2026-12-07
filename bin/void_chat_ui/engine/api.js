// void-chat UI engine: REST callers. Contract: docs/contracts/void-chat-api-v1.md (v1.1).
// Author: Samson (Claude). Plain ES module, no dependencies; runs in WebKitGTK (Tauri), any modern browser and Node 22.

/** An API refusal or failure. `code` is the contract's error code (Unauthorized, Forbidden, NotFound, BadRequest,
 *  RateLimited, Upstream) or "Network" when the server couldn't be reached. */
export class VoidChatError extends Error {
  constructor(code, message, status = 0) {
    super(message);
    this.name = "VoidChatError";
    this.code = code;
    this.status = status;
  }
}

/**
 * Low-level HTTP client. One instance per signed-in session.
 * auth: "cookie" (a UI served from /ui/: same-origin HttpOnly cookie) or "bearer" (desktop/Node: token in memory).
 */
export class VoidChatApi {
  constructor({ baseUrl = "", auth = "cookie", fetchImpl = globalThis.fetch?.bind(globalThis) } = {}) {
    if (!fetchImpl) throw new Error("fetch is not available");
    if (auth !== "cookie" && auth !== "bearer") throw new Error('auth must be "cookie" or "bearer"');
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    this.auth = auth;
    this._fetch = fetchImpl;
    this._token = null; // bearer mode only; never persisted by the engine
  }

  get signedIn() {
    return this.auth === "bearer" ? this._token !== null : undefined; // cookie mode: unknown until a call succeeds
  }

  headers(extra = {}, write = false) {
    const h = { Accept: "application/json", ...extra };
    if (this.auth === "bearer" && this._token) h.Authorization = `Bearer ${this._token}`;
    if (this.auth === "cookie" && write) h["X-Void-Chat"] = "1"; // CSRF guard for cookie writes (contract §2.2)
    return h;
  }

  async request(method, path, body) {
    const write = method !== "GET" && method !== "HEAD";
    const init = {
      method,
      headers: this.headers(body !== undefined ? { "Content-Type": "application/json" } : {}, write),
      credentials: "same-origin",
      cache: "no-store",
    };
    if (body !== undefined) init.body = JSON.stringify(body);
    let resp;
    try {
      resp = await this._fetch(this.baseUrl + path, init);
    } catch (e) {
      throw new VoidChatError("Network", `cannot reach the chat server (${e?.message || e})`, 0);
    }
    if (resp.status === 204) return null;
    let data = null;
    try {
      data = await resp.json();
    } catch {
      /* non-JSON body */
    }
    if (!resp.ok) {
      const err = data?.error || {};
      const fallback = { 401: "Unauthorized", 403: "Forbidden", 404: "NotFound", 409: "FloorHeld", 429: "RateLimited" };
      throw new VoidChatError(err.code || fallback[resp.status] || (resp.status >= 500 ? "Upstream" : "BadRequest"),
        err.message || `HTTP ${resp.status}`, resp.status);
    }
    return data;
  }

  // --- session (contract §2) ---
  async signIn(passphrase) {
    const data = await this.request("POST", "/api/v1/session",
      this.auth === "cookie" ? { passphrase, cookie: true } : { passphrase });
    if (this.auth === "bearer") this._token = data.token;
    return data.participant;
  }
  async whoAmI() {
    return (await this.request("GET", "/api/v1/session")).participant;
  }
  async signOut() {
    try {
      await this.request("DELETE", "/api/v1/session");
    } finally {
      this._token = null;
    }
  }

  // --- room & messages (§4) ---
  room() { return this.request("GET", "/api/v1/room"); }
  messages({ afterId = 0, limit = 100, topic = null, includeHidden = true } = {}) {
    const q = new URLSearchParams({ after_id: String(afterId), limit: String(limit), include_hidden: String(includeHidden) });
    if (topic) q.set("topic", topic);
    return this.request("GET", `/api/v1/messages?${q}`);
  }
  message(id) { return this.request("GET", `/api/v1/messages/${encodeURIComponent(id)}`); }
  post({ text, replyTo = null, topic = null, client = null }) {
    const body = { text, reply_to: replyTo, topic };
    if (client) body.client = client;
    return this.request("POST", "/api/v1/messages", body);
  }

  // --- moderation (§4.4, §4.5) ---
  hide(id, reason = null) { return this.request("POST", `/api/v1/messages/${encodeURIComponent(id)}/hide`, { reason }); }
  unhide(id, reason = null) { return this.request("POST", `/api/v1/messages/${encodeURIComponent(id)}/unhide`, { reason }); }
  pin(id, reason = null) { return this.request("POST", `/api/v1/messages/${encodeURIComponent(id)}/pin`, { reason }); }
  unpin(id, reason = null) { return this.request("POST", `/api/v1/messages/${encodeURIComponent(id)}/unpin`, { reason }); }
  mute(participantId, minutes, reason = null) {
    return this.request("POST", `/api/v1/participants/${encodeURIComponent(participantId)}/mute`, { minutes, reason });
  }
  unmute(participantId, reason = null) {
    return this.request("POST", `/api/v1/participants/${encodeURIComponent(participantId)}/unmute`, { reason });
  }
  floor() { return this.request("GET", "/api/v1/floor"); }
  setFloor(paused, reason = null) { return this.request("PUT", "/api/v1/floor", { paused, reason }); }
  moderationLog({ afterId = 0, limit = 50 } = {}) {
    return this.request("GET", `/api/v1/moderation?after_id=${Number(afterId) || 0}&limit=${Number(limit) || 50}`);
  }
}
