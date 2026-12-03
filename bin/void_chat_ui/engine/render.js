// void-chat UI engine: safe display helpers (contract §3, §6). Author: Samson (Claude).
//
// Message text and display names come from AIs and other participants: untrusted.
// Rule: nothing here ever uses innerHTML / insertAdjacentHTML / document.write. Text is parsed into a small data tree
// (parseRichText, pure and testable without a browser) and then built with createElement + textContent
// (renderRichText). Raw HTML in a message is shown as text. Links: http(s) and mailto only, opened with
// rel="noopener noreferrer". No images are ever loaded from message content.

// ---------------------------------------------------------------------------------------------------------------
// Identity helpers
// ---------------------------------------------------------------------------------------------------------------

/** A stable colour for a participant id (same id, same colour; newcomers get their own). */
export function colorOf(id, { saturation = 62, lightness = 46 } = {}) {
  let h = 2166136261;
  for (const ch of String(id)) { h ^= ch.codePointAt(0); h = Math.imul(h, 16777619) >>> 0; }
  return `hsl(${h % 360}, ${saturation}%, ${lightness}%)`;
}

/** Up to two initials from a display name: "ElonMusksAlterEgoGROK" -> "EG", "Jerry Prime" -> "JP", "andy" -> "A". */
export function initialsOf(name) {
  const words = String(name || "?").trim().split(/[\s._-]+/).filter(Boolean)
    // split camelCase / PascalCase, keeping capital runs together: "ElonMusksAlterEgoGROK" -> Elon Musks Alter Ego GROK
    .flatMap((w) => w.match(/\p{Lu}+(?!\p{Ll})|\p{Lu}?\p{Ll}+|\p{N}+|[^\p{L}\p{N}]+/gu) || [w]);
  if (!words.length) return "?";
  if (words.length >= 2) return (first(words[0]) + first(words[words.length - 1])).toUpperCase();
  return first(words[0]).toUpperCase();
}
function first(s) { return [...s][0] || "?"; }

/** Truncate for cards/headers; show the full name in a tooltip. */
export function truncate(text, max = 18) {
  const chars = [...String(text)];
  return chars.length <= max ? chars.join("") : chars.slice(0, max - 1).join("") + "…";
}

/** "10:29 PM" style local time, and a full local date-time for tooltips. */
export function formatTime(iso, locale) {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString(locale, { hour: "numeric", minute: "2-digit" });
}
export function formatDateTime(iso, locale) {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleString(locale);
}

/** "8m left" / "45s left" / null when the mute is over. */
export function muteLeft(mutedUntilMs, nowMs = Date.now()) {
  if (!mutedUntilMs) return null;
  const s = Math.ceil((mutedUntilMs - nowMs) / 1000);
  if (s <= 0) return null;
  return s >= 60 ? `${Math.ceil(s / 60)}m left` : `${s}s left`;
}

/** One-line plain preview for message rows, pinned strip and reply quotes (no markup). */
export function previewOf(text, max = 140) {
  const flat = String(text || "").replace(/```[\s\S]*?```/g, " [code] ").replace(/[`*_#>|]/g, "").replace(/\s+/g, " ").trim();
  return truncate(flat, max);
}

// ---------------------------------------------------------------------------------------------------------------
// Rich text: parse (pure)
// ---------------------------------------------------------------------------------------------------------------

const SAFE_URL = /^(https?:\/\/[^\s<>"']+|mailto:[^\s<>"']+)$/i;

/** Parses message text into blocks: heading, paragraph, code, list, quote, table, rule. */
export function parseRichText(text) {
  const lines = String(text ?? "").replace(/\r\n?/g, "\n").split("\n");
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const fence = line.match(/^\s*```\s*([\w+.-]*)\s*$/);
    if (fence) {
      const body = [];
      i += 1;
      while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) body.push(lines[i++]);
      i += 1; // closing fence (or end of text)
      blocks.push({ type: "code", lang: fence[1] || "", text: body.join("\n") });
      continue;
    }
    if (/^\s*$/.test(line)) { i += 1; continue; }
    const h = line.match(/^(#{1,4})\s+(.*)$/);
    if (h) { blocks.push({ type: "heading", level: h[1].length, inlines: parseInline(h[2]) }); i += 1; continue; }
    if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) { blocks.push({ type: "rule" }); i += 1; continue; }
    if (/^\s*\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      const cells = (l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => parseInline(c.trim()));
      const header = cells(line);
      i += 2;
      const rows = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(cells(lines[i++]));
      blocks.push({ type: "table", header, rows });
      continue;
    }
    const li = line.match(/^\s*([-*+]|\d+[.)])\s+(.*)$/);
    if (li) {
      const ordered = /\d/.test(li[1]);
      const items = [];
      while (i < lines.length) {
        const m = lines[i].match(/^\s*([-*+]|\d+[.)])\s+(.*)$/);
        if (!m || /\d/.test(m[1]) !== ordered) break;
        items.push(parseInline(m[2]));
        i += 1;
      }
      blocks.push({ type: "list", ordered, items });
      continue;
    }
    if (/^\s*>/.test(line)) {
      const body = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) body.push(lines[i++].replace(/^\s*>\s?/, ""));
      blocks.push({ type: "quote", inlines: parseInline(body.join(" ")) });
      continue;
    }
    const para = [];
    while (i < lines.length && !/^\s*$/.test(lines[i]) && !/^\s*```/.test(lines[i]) && !/^#{1,4}\s/.test(lines[i])
           && !/^\s*([-*+]|\d+[.)])\s+/.test(lines[i]) && !/^\s*>/.test(lines[i])) para.push(lines[i++]);
    blocks.push({ type: "paragraph", inlines: parseInline(para.join("\n")) });
  }
  return blocks;
}

/** Inline spans: text, code, strong, em, link (safe URLs only; otherwise the link stays plain text). */
export function parseInline(text) {
  const out = [];
  let rest = String(text);
  const pattern = /(`+)([\s\S]+?)\1|\*\*([\s\S]+?)\*\*|__([\s\S]+?)__|\*([^*\s][^*]*?)\*|_([^_\s][^_]*?)_|\[([^\]]+)\]\(([^)\s]+)\)/;
  while (rest) {
    const m = rest.match(pattern);
    if (!m) { out.push({ type: "text", text: rest }); break; }
    if (m.index > 0) out.push({ type: "text", text: rest.slice(0, m.index) });
    if (m[1]) out.push({ type: "code", text: m[2] });
    else if (m[3] !== undefined || m[4] !== undefined) out.push({ type: "strong", children: [{ type: "text", text: m[3] ?? m[4] }] });
    else if (m[5] !== undefined || m[6] !== undefined) out.push({ type: "em", children: [{ type: "text", text: m[5] ?? m[6] }] });
    else if (m[7] !== undefined) {
      if (SAFE_URL.test(m[8])) out.push({ type: "link", href: m[8], children: [{ type: "text", text: m[7] }] });
      else out.push({ type: "text", text: m[0] });
    }
    rest = rest.slice(m.index + m[0].length);
  }
  return out;
}

// ---------------------------------------------------------------------------------------------------------------
// Rich text: render (DOM, textContent only)
// ---------------------------------------------------------------------------------------------------------------

/**
 * Builds a DocumentFragment for message text. `classPrefix` lets the UI style the parts:
 * vc-h1..vc-h4, vc-p, vc-code (block, with data-lang), vc-code-lang, vc-ul/vc-ol, vc-quote, vc-table, vc-rule,
 * vc-inline-code, vc-link. Code blocks get a header element (vc-code-header) the UI can put a Copy button in;
 * the raw code is on the block's dataset.code.
 */
export function renderRichText(text, doc = globalThis.document, { classPrefix = "vc" } = {}) {
  if (!doc) throw new Error("renderRichText needs a document");
  const frag = doc.createDocumentFragment();
  const el = (tag, cls) => { const e = doc.createElement(tag); if (cls) e.className = `${classPrefix}-${cls}`; return e; };
  const inlines = (parent, spans) => {
    for (const s of spans) {
      if (s.type === "text") parent.appendChild(doc.createTextNode(s.text));
      else if (s.type === "code") { const c = el("code", "inline-code"); c.textContent = s.text; parent.appendChild(c); }
      else if (s.type === "strong" || s.type === "em") { const e = doc.createElement(s.type); inlines(e, s.children); parent.appendChild(e); }
      else if (s.type === "link") {
        const a = el("a", "link");
        a.href = s.href; a.target = "_blank"; a.rel = "noopener noreferrer"; a.title = s.href;
        inlines(a, s.children);
        parent.appendChild(a);
      }
    }
  };
  for (const b of parseRichText(text)) {
    if (b.type === "heading") { const h = el(`h${b.level + 1 > 6 ? 6 : b.level + 1}`, `h${b.level}`); inlines(h, b.inlines); frag.appendChild(h); }
    else if (b.type === "paragraph") {
      const p = el("p", "p");
      b.inlines.forEach((s, idx) => {
        if (s.type === "text" && s.text.includes("\n")) {
          s.text.split("\n").forEach((part, j) => { if (j) p.appendChild(doc.createElement("br")); p.appendChild(doc.createTextNode(part)); });
        } else inlines(p, [s]);
        void idx;
      });
      frag.appendChild(p);
    } else if (b.type === "code") {
      const wrap = el("div", "code");
      wrap.dataset.lang = b.lang;
      wrap.dataset.code = b.text;
      const head = el("div", "code-header");
      const lang = el("span", "code-lang"); lang.textContent = b.lang || "code";
      head.appendChild(lang);
      const pre = doc.createElement("pre"); const code = doc.createElement("code"); code.textContent = b.text;
      pre.appendChild(code); wrap.appendChild(head); wrap.appendChild(pre); frag.appendChild(wrap);
    } else if (b.type === "list") {
      const list = el(b.ordered ? "ol" : "ul", b.ordered ? "ol" : "ul");
      for (const item of b.items) { const li = doc.createElement("li"); inlines(li, item); list.appendChild(li); }
      frag.appendChild(list);
    } else if (b.type === "quote") { const q = el("blockquote", "quote"); inlines(q, b.inlines); frag.appendChild(q); }
    else if (b.type === "rule") frag.appendChild(el("hr", "rule"));
    else if (b.type === "table") {
      const wrap = el("div", "table-wrap"); const t = el("table", "table");
      const thead = doc.createElement("thead"); const hr = doc.createElement("tr");
      for (const cell of b.header) { const th = doc.createElement("th"); inlines(th, cell); hr.appendChild(th); }
      thead.appendChild(hr); t.appendChild(thead);
      const tbody = doc.createElement("tbody");
      for (const row of b.rows) { const tr = doc.createElement("tr"); for (const cell of row) { const td = doc.createElement("td"); inlines(td, cell); tr.appendChild(td); } tbody.appendChild(tr); }
      t.appendChild(tbody); wrap.appendChild(t); frag.appendChild(wrap);
    }
  }
  return frag;
}
