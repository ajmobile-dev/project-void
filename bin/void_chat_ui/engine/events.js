// void-chat UI engine: live event consumer (contract §5). Author: Samson (Claude).
// Reads GET /api/v1/events with fetch + a streaming body instead of EventSource, so it works the same in WebKitGTK,
// browsers and Node, can send a bearer token, and reports a precise connection status.

const BACKOFF_MS = [1000, 2000, 5000, 10000];

/**
 * Consumes the event stream and calls onEvent(envelope) for every event, in seq order.
 * Status values: "connecting" | "live" | "reconnecting" | "signed-out" | "stopped".
 */
export class EventStream {
  constructor(api, { onEvent, onStatus = () => {}, onError = () => {} }) {
    this.api = api;
    this.onEvent = onEvent;
    this.onStatus = onStatus;
    this.onError = onError;
    this.lastSeq = null; // set by start(); resumes from here after a reconnect
    this._abort = null;
    this._running = false;
    this._attempt = 0;
  }

  start(afterSeq) {
    if (this._running) return;
    this.lastSeq = afterSeq ?? null;
    this._running = true;
    this._loop();
  }

  stop() {
    this._running = false;
    this._abort?.abort();
    this.onStatus("stopped");
  }

  async _loop() {
    while (this._running) {
      this.onStatus(this._attempt === 0 ? "connecting" : "reconnecting");
      const outcome = await this._connectOnce();
      if (!this._running) return;
      if (outcome === "unauthorized") {
        this._running = false;
        this.onStatus("signed-out");
        return;
      }
      const wait = BACKOFF_MS[Math.min(this._attempt, BACKOFF_MS.length - 1)];
      this._attempt += 1;
      this.onStatus("reconnecting");
      await new Promise((r) => setTimeout(r, wait));
    }
  }

  async _connectOnce() {
    this._abort = new AbortController();
    const headers = this.api.headers({ Accept: "text/event-stream" });
    if (this.lastSeq !== null) headers["Last-Event-ID"] = String(this.lastSeq);
    let resp;
    try {
      resp = await this.api._fetch(`${this.api.baseUrl}/api/v1/events`, {
        method: "GET", headers, credentials: "same-origin", cache: "no-store", signal: this._abort.signal,
      });
    } catch (e) {
      if (this._running) this.onError(e);
      return "network";
    }
    if (resp.status === 401) return "unauthorized";
    if (!resp.ok || !resp.body) {
      this.onError(new Error(`event stream HTTP ${resp.status}`));
      return "http";
    }
    this._attempt = 0;
    this.onStatus("live");
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let data = [];
    let id = null;
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let nl;
        while ((nl = buffer.indexOf("\n")) >= 0) {
          let line = buffer.slice(0, nl);
          buffer = buffer.slice(nl + 1);
          if (line.endsWith("\r")) line = line.slice(0, -1);
          if (line === "") { // end of one event
            if (data.length) this._dispatch(id, data.join("\n"));
            data = [];
            id = null;
          } else if (line.startsWith(":")) {
            // comment / keep-alive
          } else if (line.startsWith("data:")) {
            data.push(line.slice(5).replace(/^ /, ""));
          } else if (line.startsWith("id:")) {
            id = line.slice(3).trim();
          } // "event:" and "retry:" are ignored: the type is inside the JSON envelope
        }
      }
    } catch (e) {
      if (this._running && e?.name !== "AbortError") this.onError(e);
    }
    return "closed";
  }

  _dispatch(id, text) {
    let envelope;
    try {
      envelope = JSON.parse(text);
    } catch {
      return;
    }
    if (typeof envelope?.seq === "number") this.lastSeq = envelope.seq;
    else if (id !== null && /^\d+$/.test(id)) this.lastSeq = Number(id);
    try {
      this.onEvent(envelope);
    } catch (e) {
      this.onError(e);
    }
  }
}
