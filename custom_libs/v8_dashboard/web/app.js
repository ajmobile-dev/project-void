/* v8 dashboard: a copy of the Gideon desk page (custom_libs/gideon_desk/app.js) with the dash's panel tabs,
   hub notices and hidden context blocks added (search for 'v8'). */
'use strict';

const $ = s => document.querySelector(s);
const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
const esc = MD.esc;

const ICON = {
  alertShield: '<svg viewBox="0 0 24 24"><path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6Z"/><path d="M12 8v5M12 16.5v.5"/></svg>',
  check: '<svg viewBox="0 0 24 24"><path d="m5 12 5 5L20 7"/></svg>',
  chev: '<svg class="chev" viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg>',
  shield: '<svg viewBox="0 0 24 24"><path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6Z"/><path d="M12 8v5M12 16h.01"/></svg>',
  copy: '<svg viewBox="0 0 24 24"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/></svg>',
  execute: '<svg viewBox="0 0 24 24"><path d="m4 17 6-5-6-5M12 19h8"/></svg>',
  edit: '<svg viewBox="0 0 24 24"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>',
  read: '<svg viewBox="0 0 24 24"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9Z"/><path d="M14 3v6h6M8 13h8M8 17h5"/></svg>',
  search: '<svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/></svg>',
  fetch: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></svg>',
  delete: '<svg viewBox="0 0 24 24"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/></svg>',
  other: '<svg viewBox="0 0 24 24"><path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4Z"/></svg>',
};
const SPARK = `<svg viewBox="0 0 32 32"><defs><linearGradient id="sg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#4f8ff7"/><stop offset=".55" stop-color="#9b72cb"/><stop offset="1" stop-color="#e0707c"/></linearGradient></defs><path d="M16 3 L28 16 L16 29 L4 16 Z" fill="none" stroke="url(#sg)" stroke-width="3" stroke-linejoin="round"/><circle cx="16" cy="16" r="4" fill="url(#sg)"/></svg>`;
const KIND = { execute: 'Run command', edit: 'Edit file', read: 'Read', search: 'Search', fetch: 'Fetch', delete: 'Delete', move: 'Move', think: 'Think', other: 'Tool' };
const STATUS = { pending: 'Pending', in_progress: 'Running', completed: 'Done', failed: 'Failed', waiting: 'Needs your OK' };
const MODE_LABEL = { default: 'Ask first', 'accept-edits': 'Accept edits', auto: 'Auto', plan: 'Plan' };

let bridge = null;
let AGENT = 'Gideon';
let BACKEND_TAG = '';   // gemini, ai_studio or void (the branding event)
const PANEL = document.body.dataset.pickers === 'panel';
const placeholder = () => (input.dataset.placeholder || 'Ask {agent}').replace('{agent}', AGENT);
const S = {
  sessionId: '', busy: false, replay: false, models: [], modes: [], model: '', mode: 'default',
  turn: null, blocks: new Map(), tools: new Map(), perms: new Map(), title: 'Gideon',
  lastUser: null, usage: null,
};

/* ---------------- bridge ---------------- */
new QWebChannel(qt.webChannelTransport, ch => {
  bridge = ch.objects.bridge;
  bridge.event.connect(raw => { try { onEvent(JSON.parse(raw)); } catch (e) { console.error(e); } });
  bridge.ready();
});

function onEvent(ev) {
  switch (ev.type) {
    case 'hello':
      AGENT = ev.agent || AGENT;
      document.querySelectorAll('[data-agent]').forEach(n => { n.textContent = AGENT; });
      input.placeholder = placeholder();
      setTitle(S.title === 'Gideon' ? AGENT : S.title);
      $('#helloText').textContent = ev.user ? `Hello, ${ev.user}` : '';
      $('#helloText').closest('h1').classList.toggle('hidden', !ev.user);
      $('#avatar').textContent = ev.user ? ev.user[0].toUpperCase() : '';
      $('#avatar').classList.toggle('hidden', !ev.user);
      showCwd(ev.cwd);
      break;
    case 'cwd': showCwd(ev.cwd); break;   // the folder chip picked a new working folder
    case 'backend': $('#backend').textContent = ev.api === 'Vulkan' ? 'Vulkan renderer' : `${ev.api} renderer`; break;
    case 'agent_up': setStatus(''); break;
    case 'agent_status':   // the Void desk's local model loading (void_acp)
      setStatus(ev.ready ? '' : ev.text, !!ev.error);
      if (ev.ready && ev.model) { S.model = ev.model; renderPickers(); toast(ev.text); }
      if (ev.error) notice(ev.text, true);
      break;
    case 'loading': clearChat(); S.replay = true; setStatus('Loading chat…'); setApp('empty', false); break;
    case 'session': onSession(ev); break;
    case 'autoprompt': input.value = ev.text; autosize(); submit(); break;
    case 'update': onUpdate(ev.update); break;
    case 'permission': onPermission(ev); break;
    case 'permission_done': onPermissionDone(ev); break;
    case 'turn_end': onTurnEnd(ev); break;
    case 'sessions': renderRecent(ev.sessions, ev.current, ev.archived || []); break;
    case 'search_results': renderSearch(ev); break;
    case 'instructions': renderInstr(ev); break;
    case 'toast': toast(ev.text); break;
    // v8: the dash (bin/v8_dashboard)
    case 'hub_sent': onHubSent(ev); break;
    case 'prefill': input.value = ev.text; autosize(); input.focus(); input.setSelectionRange(input.value.length, input.value.length); break;
    case 'panel':
      if ((ev.name || '') !== S.panel) selectTab(ev.name || 'dashboard', true);
      break;
    case 'mx_roster': case 'mx_page': case 'mx_floor': case 'mx_sent': mxEvent(ev); break;
    case 'conn_mode': case 'conn_path': case 'conn_state': case 'conn_closed': case 'conn_transcript': case 'conn_auto': case 'conn_chunk':
      connEvent(ev); break;
    case 'columns': $('#app').style.setProperty('--stage-w', `${ev.stage}px`); break;   // the right-hand column's width
    case 'settings': renderSettings(ev); break;
    case 'theme': document.body.classList.toggle('dark', !!ev.dark); break;
    case 'branding': {   // one page for the three back ends: the dash says which one this is
      $('.logo .tag').textContent = ev.tag || '';
      BACKEND_TAG = ev.tag || '';
      if (ev.tag) { const c = $('.crumb .crumb-dim'); c.textContent = ev.tag; c.classList.add('backend-tag'); }   // gemini, ai_studio or void
      $('#welcome .sub').textContent = ev.sub || '';
      const tools = document.querySelector('.tools'); if (tools) tools.closest('.field').classList.toggle('hidden', !ev.tools);
      break;
    }
    case 'agent_name': AGENT = ev.name; document.querySelectorAll('[data-agent]').forEach(n => { n.textContent = ev.name; }); input.placeholder = placeholder(); break;
    case 'deleted': toast(ev.error ? 'Could not delete: ' + ev.error : 'Chat deleted'); break;
    case 'transcript': onTranscript(ev); break;
    case 'autonomy': S.autonomy = !!ev.on; setApp('autonomy', S.autonomy); renderPickers(); break;
    case 'voice_settings': V.onSettings(ev); break;
    case 'voices': V.onVoices(ev); break;
    case 'tts_start': V.onStart(ev); break;
    case 'tts_audio': V.onAudio(ev); break;
    case 'tts_phrase_end': V.onPhraseEnd(ev); break;
    case 'tts_done': V.onDone(ev); break;
    case 'tts_error': toast('Voice: ' + ev.error); break;
    case 'model': if (ev.ok) { S.model = ev.model; renderPickers(); } break;
    case 'thinking': onThinking(ev); break;
    case 'staged': renderStaged(ev.paths || []); break;
    case 'mode': if (ev.ok) { S.mode = ev.mode; renderPickers(); } break;
    case 'agent_down': setBusy(false); notice(ev.detail, true); setStatus(`${AGENT} stopped`, true); break;
    case 'error': setBusy(false); notice(ev.detail, true); break;
  }
}

/* ---------------- session + chat ---------------- */
function onSession(ev) {
  if (!ev.replay) { clearChat(); setTitle(AGENT); }
  S.sessionId = ev.sessionId;
  S.models = ev.models; S.modes = ev.modes; S.model = ev.model; S.mode = ev.mode;
  if (ev.replay) { endTurn(); S.replay = false; scrollDown(true); }
  setStatus('');
  renderPickers();
  setBusy(false);
  $('#input').focus();
}

function clearChat() {
  $('#chat').innerHTML = '';
  S.turn = null; S.blocks.clear(); S.tools.clear(); S.perms.clear(); S.lastUser = null;
  setApp('empty', true);
}

function setApp(cls, on) { $('#app').classList.toggle(cls, on); }
function setStatus(text, warn) { const s = $('#status'); s.textContent = text || ''; s.classList.toggle('warn', !!warn); }
function setTitle(t) { S.title = t; document.title = t === AGENT ? AGENT : `${t} — ${AGENT}`; const c = $('#chatTitle'); if (c) c.textContent = t; }

function setBusy(on) {
  S.busy = on;
  setApp('busy', tabBusy());
  $('#newChatBtn').disabled = false;
  updateSend();
}

function addUser(text) {
  setApp('empty', false);
  const row = el('div', 'user-row');
  const msg = el('div', 'user-msg');
  setUserText(msg, text);
  row.appendChild(msg);
  $('#chat').appendChild(row);
  S.lastUser = msg;
  S.turn = null;
  return msg;
}

function ensureTurn() {
  if (S.turn) return S.turn;
  setApp('empty', false);
  const turn = el('div', 'turn' + (S.replay ? '' : ' live'));
  turn.innerHTML = `<div class="spark">${SPARK}</div><div class="turn-body"></div>`;
  $('#chat').appendChild(turn);
  S.turn = { root: turn, body: turn.querySelector('.turn-body'), thinking: null, text: [] };
  S.lastUser = null;
  return S.turn;
}

function showThinking() {
  const t = ensureTurn();
  if (t.thinking) return;
  t.thinking = el('div', 'thinking', '<div class="thinking-line"></div><div class="thinking-line"></div>');
  t.body.appendChild(t.thinking);
}
function hideThinking() { const t = S.turn; if (t && t.thinking) { t.thinking.remove(); t.thinking = null; } }

function append(node) {
  const t = ensureTurn();
  hideThinking();
  t.body.appendChild(node);
  return node;
}

function endTurn(ev) {
  const t = S.turn;
  if (!t) return;
  hideThinking();
  t.root.classList.remove('live');
  if (ev && ev.stopReason === 'cancelled') t.body.appendChild(el('div', 'notice', 'Stopped.'));
  if (ev && ev.stopReason === 'error') t.body.appendChild(el('div', 'notice err', esc(shortError(ev.detail) || 'Something went wrong.')));
  const raw = t.text.map(b => b.raw).join('\n\n').trim();
  if (raw && !S.replay) {
    const foot = el('div', 'turn-foot');
    const copy = el('button', 'small-btn', ICON.copy + 'Copy');
    copy.addEventListener('click', () => { bridge.copy(raw); toast('Copied'); });
    foot.appendChild(copy);
    const u = ev && ev.usage;
    if (u && u.totalTokens) foot.appendChild(el('span', 'usage', `${u.inputTokens.toLocaleString()} in · ${u.outputTokens.toLocaleString()} out${u.cachedReadTokens ? ` · ${u.cachedReadTokens.toLocaleString()} cached` : ''}`));
    t.body.appendChild(foot);
  }
  S.turn = null;
  S.blocks.clear();   // text blocks belong to one turn: Gemma/Void message ids (step-1, step-2…) repeat every turn
}

function onTurnEnd(ev) {
  endTurn(ev);
  setBusy(false);
  setStatus('');
  for (const [, p] of S.perms) settlePerm(p, 'cancelled');
  scrollDown();
}

/* ---------------- streamed updates ---------------- */
let renderQueued = new Set();
function queueRender(block) {
  renderQueued.add(block);
  if (renderQueued.size === 1) requestAnimationFrame(() => {
    const stick = nearBottom();
    for (const b of renderQueued) { b.node.innerHTML = MD.render(b.raw); fadeWords(b); }
    renderQueued = new Set();
    if (stick) scrollDown(true);
  });
}

/* Reply and thought words fade in one by one (blur to sharp, as v7 did). The block is redrawn from its markdown as
   chunks arrive, so each word keeps a fixed start time: a redraw resumes its fade where it was (negative delay)
   instead of restarting it, and words whose fade has finished go back to plain text. Loaded chats show at once. */
const FADE_MS = 460;
function fadeStep(backlog) { return backlog > 1500 ? 12 : backlog > 600 ? 25 : 45; }   // catch up on fast streams
function fadeWords(b) {
  const now = performance.now();
  const starts = b.starts || (b.starts = []);
  const walk = document.createTreeWalker(b.node, NodeFilter.SHOW_TEXT);
  const texts = [];
  while (walk.nextNode()) texts.push(walk.currentNode);
  let i = 0;
  for (const tn of texts) {
    const parts = tn.nodeValue.split(/(\s+)/);
    if (!parts.some(x => x && !/^\s+$/.test(x))) continue;
    const frag = document.createDocumentFragment();
    for (const part of parts) {
      if (!part) continue;
      if (/^\s+$/.test(part)) { frag.appendChild(document.createTextNode(part)); continue; }
      if (starts[i] === undefined) {
        const last = starts.length ? starts[starts.length - 1] : -Infinity;
        starts[i] = S.replay ? -Infinity : Math.max(now, last + fadeStep(last - now));
      }
      const age = now - starts[i++];
      if (age >= FADE_MS) { frag.appendChild(document.createTextNode(part)); continue; }
      const sp = document.createElement('span');
      sp.className = 'sw';
      sp.style.animationDelay = (-age) + 'ms';
      sp.textContent = part;
      frag.appendChild(sp);
    }
    tn.parentNode.replaceChild(frag, tn);
  }
}

function textBlock(key, cls) {
  let b = S.blocks.get(key);
  if (!b) {
    b = { raw: '', node: el('div', 'md') };
    if (cls === 'thought') {
      const d = el('details', 'thoughts');   // open by default: the thoughts show misunderstandings early
      d.open = true;
      d.innerHTML = '<summary>Thinking</summary>';
      d.appendChild(b.node);
      append(d);
    } else {
      append(b.node);
      S.turn.text.push(b);
    }
    S.blocks.set(key, b);
  }
  return b;
}

let anonBlock = 0;
function onUpdate(u) {
  const kind = u.sessionUpdate;
  if (kind === 'user_message_chunk') {
    const text = (u.content && u.content.text) || '';
    if (S.lastUser && !u.newMessage) setUserText(S.lastUser, (S.lastUser.dataset.raw || '') + text); else { endTurn(); addUser(text); }
    return;
  }
  if (kind === 'agent_message_chunk' || kind === 'agent_thought_chunk') {
    const text = (u.content && u.content.text) || '';
    if (!text) return;
    ensureTurn();
    const thought = kind === 'agent_thought_chunk';
    const key = (thought ? 't:' : 'm:') + (u.messageId || `anon${anonBlock}`);
    const b = textBlock(key, thought ? 'thought' : 'text');
    b.raw += text;
    queueRender(b);
    return;
  }
  if (kind === 'tool_call' || kind === 'tool_call_update') { anonBlock++; upsertTool(u); return; }
  if (kind === 'plan') { renderPlan(u.entries || []); return; }
  if (kind === 'session_info_update' && u.title) {
    const item = document.querySelector(`.recent-item[data-id="${CSS.escape(S.sessionId)}"]`);
    if (item && item.dataset.renamed) return;          // the user's name wins over the agent's
    setTitle(u.title);
    if (item) item.textContent = u.title;
    return;
  }
  if (kind === 'usage_update' && $('#tokenCount')) {
    $('#tokenCount').textContent = `${(u.used || 0).toLocaleString()} / ${(u.size || 0).toLocaleString()}`;
    return;
  }
  if (kind === 'current_mode_update' && u.currentModeId) { S.mode = u.currentModeId; renderPickers(); }
}

function toolTitle(u) {
  const a = u.args || u.rawInput || {};
  if (u.kind === 'execute' && a.CommandLine) return a.CommandLine;
  return u.title || u.name || 'tool';
}

function toolOutput(u) {
  if (u.rawOutput) {
    if (typeof u.rawOutput === 'string') return u.rawOutput;
    if (u.rawOutput.output != null) return String(u.rawOutput.output);
    return JSON.stringify(u.rawOutput, null, 2);
  }
  if (Array.isArray(u.content)) {
    return u.content.map(c => (c.content && c.content.text) || c.text || (c.type === 'diff' ? `--- ${c.path}\n${c.newText || ''}` : '')).filter(Boolean).join('\n');
  }
  return '';
}

function upsertTool(u) {
  let t = S.tools.get(u.toolCallId);
  if (!t) {
    const node = el('div', 'tool');
    node.innerHTML = `<button class="tool-head"><span class="tool-icon"></span><span class="tool-text"><div class="tool-kind"></div><div class="tool-title"></div></span><span class="tool-status"></span>${ICON.chev}</button>
      <div class="tool-body"><div class="lbl">Input</div><pre class="t-in"></pre><div class="lbl o-lbl hidden">Output</div><pre class="t-out hidden"></pre></div>`;
    node.querySelector('.tool-head').addEventListener('click', () => node.classList.toggle('open'));
    t = { node, data: {} };
    S.tools.set(u.toolCallId, t);
    append(node);
  }
  Object.assign(t.data, Object.fromEntries(Object.entries(u).filter(([, v]) => v != null)));
  const d = t.data;
  const kind = d.kind || 'other';
  const status = t.asking ? 'waiting' : (d.status || 'pending');
  t.node.className = `tool s-${status}${t.asking ? ' asking' : ''}${t.node.classList.contains('open') ? ' open' : ''}`;
  t.node.querySelector('.tool-icon').innerHTML = ICON[kind] || ICON.other;
  t.node.querySelector('.tool-kind').textContent = KIND[kind] || d.name || 'Tool';
  t.node.querySelector('.tool-title').textContent = toolTitle(d);
  t.node.querySelector('.tool-title').title = toolTitle(d);
  t.node.querySelector('.tool-status').textContent = STATUS[status] || status;
  t.node.querySelector('.t-in').textContent = JSON.stringify(d.rawInput || d.args || {}, null, 2);
  const out = toolOutput(d);
  t.node.querySelector('.t-out').textContent = out.length > 40000 ? out.slice(0, 40000) + '\n… (cut)' : out;
  t.node.querySelector('.t-out').classList.toggle('hidden', !out);
  t.node.querySelector('.o-lbl').classList.toggle('hidden', !out);
  if (status === 'in_progress' && S.busy) setStatus('Working…');
  return t;
}

function renderPlan(entries) {
  let p = S.turn && S.turn.plan;
  if (!p) { p = append(el('div', 'plan')); ensureTurn().plan = p; }
  p.innerHTML = entries.map(e => `<div class="plan-item ${esc(e.status || '')}"><span class="plan-dot"></span><span>${esc(e.content || '')}</span></div>`).join('');
}

/* ---------------- approval cards ---------------- */
function permWhat(u) {
  const a = u.args || u.rawInput || {};
  switch (u.kind) {
    case 'execute': return { verb: 'run this command', body: a.CommandLine || u.title };
    case 'edit': return { verb: 'write to a file', path: a.Path || a.TargetFile || (u.locations && u.locations[0] && u.locations[0].path), body: a.Content ?? a.CodeContent ?? a.ReplacementContent ?? '' };
    case 'delete': return { verb: 'delete', path: a.Path || u.title };
    case 'fetch': return { verb: 'open a web address', body: a.Url || a.url || u.title };
    case 'read': return { verb: 'read', path: a.Path || a.AbsolutePath || u.title };
    default: return { verb: `use ${u.name || 'a tool'}`, body: JSON.stringify(a, null, 2) };
  }
}

function onPermission(ev) {
  const call = ev.toolCall || {};
  const t = upsertTool(call);
  t.asking = true;
  upsertTool({ toolCallId: call.toolCallId });
  const what = permWhat(t.data);
  const box = el('div', 'perm');
  box.innerHTML = `<div class="perm-q">${ICON.shield}<span>${esc(AGENT)} wants to <strong>${esc(what.verb)}</strong></span></div>` +
    (what.path ? `<div class="perm-path">${esc(what.path)}</div>` : '') +
    (what.body ? `<pre>${esc(String(what.body).slice(0, 20000))}</pre>` : '') +
    '<div class="perm-actions"></div>';
  const actions = box.querySelector('.perm-actions');
  const opts = [...(ev.options || [])].sort((a, b) => (a.kind || '').startsWith('allow') - (b.kind || '').startsWith('allow'));
  for (const o of opts) {
    const allow = (o.kind || '').startsWith('allow');
    const b = el('button', 'btn ' + (allow ? 'fill' : 'outline'));
    b.textContent = o.name || o.optionId;
    b.addEventListener('click', () => {
      actions.querySelectorAll('button').forEach(x => { x.disabled = true; });
      bridge.answer_permission(ev.id, o.optionId);
    });
    actions.appendChild(b);
  }
  t.node.appendChild(box);
  const p = { id: ev.id, tool: t, box, options: ev.options || [] };
  S.perms.set(ev.id, p);
  setStatus('Waiting for your OK', true);
  t.node.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}

function settlePerm(p, optionId) {
  S.perms.delete(p.id);
  const opt = p.options.find(o => o.optionId === optionId);
  const allowed = opt && (opt.kind || '').startsWith('allow');
  const label = optionId === 'cancelled' ? 'Cancelled' : allowed ? 'Allowed' : 'Denied';
  p.box.replaceWith(el('div', 'perm-result ' + (allowed ? 'allowed' : 'denied'), esc(label)));
  p.tool.asking = false;
  upsertTool({ toolCallId: p.tool.data.toolCallId });
  if (S.perms.size === 0) setStatus(S.busy ? 'Working…' : '');
}

function onPermissionDone(ev) { const p = S.perms.get(ev.id); if (p) settlePerm(p, ev.optionId); }

/* ---------------- sidebar + pickers ---------------- */
let showArchived = false;
let lastThreads = null;
const TICON = {
  more: '<svg viewBox="0 0 24 24"><circle cx="12" cy="5" r="1.4"/><circle cx="12" cy="12" r="1.4"/><circle cx="12" cy="19" r="1.4"/></svg>',
  rename: '<svg viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16v4z"/><path d="M13.5 6.5l4 4"/></svg>',
  archive: '<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="4" rx="1"/><path d="M5 8v11h14V8M10 12h4"/></svg>',
  unarchive: '<svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="4" rx="1"/><path d="M5 8v11h14V8M12 18v-6M9.5 14.5L12 12l2.5 2.5"/></svg>',
  delete: '<svg viewBox="0 0 24 24"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6"/></svg>',
  chev: '<svg viewBox="0 0 24 24"><path d="M9 6l6 6-6 6"/></svg>',
};

function renderRecent(list, current, archived) {
  lastThreads = { list, current, archived };
  if (searchQuery()) return;          // search results stay up until the box is cleared
  const nav = $('#recent');
  nav.innerHTML = '';
  for (const s of list) nav.appendChild(threadRow(s, current, false));
  if (archived.length) {
    const t = el('button', 'archived-toggle' + (showArchived ? ' open' : ''), `${TICON.chev}<span>Archived (${archived.length})</span>`);
    t.addEventListener('click', e => { e.stopPropagation(); showArchived = !showArchived; renderRecent(list, current, archived); });
    nav.appendChild(t);
    if (showArchived) for (const s of archived) nav.appendChild(threadRow(s, current, true));
  }
  if (S.sessionId && current === S.sessionId) {
    const mine = list.concat(archived).find(s => s.id === current);
    if (mine && mine.renamed) setTitle(mine.title);
  }
}

function threadRow(s, current, archived) {
  const row = el('div', 'recent-row' + (s.id === current ? ' active' : '') + (archived ? ' archived' : ''));
  const b = el('button', 'recent-item' + (s.id === current ? ' active' : ''));
  b.textContent = s.title;
  b.title = s.title;
  b.dataset.id = s.id;
  if (s.renamed) b.dataset.renamed = '1';
  b.addEventListener('click', () => openChat(s.id));   // turns over like a card (12-17)
  const more = el('button', 'row-more', TICON.more);
  more.title = 'More options';
  more.addEventListener('click', e => { e.stopPropagation(); openThreadMenu(more, s, archived); });
  row.append(b, more);
  return row;
}

function openThreadMenu(anchor, s, archived) {
  closeMenus();
  let m = $('#threadMenu');
  if (!m) { m = el('div', 'menu thread-menu hidden'); m.id = 'threadMenu'; document.body.appendChild(m); m.addEventListener('click', e => e.stopPropagation()); }
  m.innerHTML = '';
  const busyHere = S.busy && s.id === S.sessionId;
  const add = (icon, label, cls, fn) => {
    const it = el('button', 'thread-item' + (cls ? ' ' + cls : ''), `${TICON[icon]}<span>${label}</span>`);
    it.addEventListener('click', () => { closeMenus(); fn(); });
    m.appendChild(it);
  };
  add('rename', 'Rename', '', () => startRename(s));
  if (archived) add('unarchive', 'Unarchive', '', () => bridge.archive_chat(s.id, false));
  else if (!busyHere) add('archive', 'Archive', '', () => bridge.archive_chat(s.id, true));
  if (!busyHere) add('delete', 'Delete', 'danger', () => confirmDelete(s));
  m.classList.remove('hidden');
  const r = anchor.getBoundingClientRect();
  const top = Math.min(r.bottom + 4, window.innerHeight - m.offsetHeight - 8);
  m.style.top = top + 'px';
  m.style.left = Math.min(r.left, window.innerWidth - m.offsetWidth - 8) + 'px';
}

function startRename(s) {
  const b = document.querySelector(`.recent-item[data-id="${CSS.escape(s.id)}"]`);
  if (!b) return;
  const inp = el('input', 'rename-input');
  inp.value = s.title;
  inp.maxLength = 120;
  b.replaceWith(inp);
  inp.focus();
  inp.select();
  let done = false;
  const finish = save => {
    if (done) return;
    done = true;
    const v = inp.value.trim();
    if (save && v && v !== s.title) bridge.rename_chat(s.id, v);
    else if (lastThreads) renderRecent(lastThreads.list, lastThreads.current, lastThreads.archived);
  };
  inp.addEventListener('keydown', e => {
    if (e.key === 'Enter') { e.preventDefault(); finish(true); }
    if (e.key === 'Escape') { e.preventDefault(); finish(false); }
  });
  inp.addEventListener('blur', () => finish(true));
  inp.addEventListener('click', e => e.stopPropagation());
}

function confirmDelete(s) {
  let d = $('#confirm');
  if (!d) {
    d = el('div', 'modal-back hidden');
    d.id = 'confirm';
    d.innerHTML = '<div class="modal" role="dialog" aria-modal="true"><h2>Delete chat?</h2><p class="modal-text"></p>' +
      '<div class="modal-actions"><button class="btn outline" data-act="cancel">Cancel</button><button class="btn danger" data-act="ok">Delete</button></div></div>';
    document.body.appendChild(d);
  }
  d.querySelector('.modal-text').innerHTML = `This will delete <b>${esc(s.title)}</b> for good. It can't be undone.`;
  const close = () => { d.classList.add('hidden'); document.removeEventListener('keydown', onKey, true); };
  const onKey = e => { if (e.key === 'Escape') { e.preventDefault(); close(); } };
  d.onclick = e => {
    const act = e.target.closest('[data-act]');
    if (e.target === d || (act && act.dataset.act === 'cancel')) close();
    else if (act && act.dataset.act === 'ok') { close(); bridge.delete_chat(s.id); }
  };
  document.addEventListener('keydown', onKey, true);
  d.classList.remove('hidden');
  d.querySelector('[data-act="cancel"]').focus();
}

function modelShort(id) {
  const m = S.models.find(x => x.id === id);
  if (!id) return 'Select model';
  const name = m ? m.name : id;
  if (PANEL) return name;
  return name.replace(/^Gemini\s*\d*\s*/, '').replace(/[()]/g, '').trim() || name;
}

/* Thinking level: the back end's ACP option (agy: low/medium/high/extra; AI Studio: per model; Void: llama-server's
   thinking budget, which reloads the model). The chip shows the level; the menu lists what this model takes. */
S.thinking = { options: [], value: '' };
function onThinking(ev) {
  S.thinking = { options: ev.options || [], value: ev.value || '' };
  if (ev.error) toast('Thinking level: ' + ev.error);
  const cur = S.thinking.options.find(o => o.value === S.thinking.value);
  $('#thinkName').textContent = cur ? `Thinking: ${cur.name}` : (S.thinking.options.length ? 'Thinking' : 'Thinking: default');
  $('#thinkBtn').classList.toggle('dim', !S.thinking.options.length);
  const m = $('#thinkMenu'); m.innerHTML = '';
  m.appendChild(el('div', 'menu-head', 'Thinking level'));
  for (const o of S.thinking.options) {
    const it = el('button', 'menu-item' + (o.value === S.thinking.value ? ' on' : ''), `<span class="mi-text"><div class="mi-name">${esc(o.name)}</div></span><span class="check">${ICON.check}</span>`);
    it.addEventListener('click', e => {
      e.stopPropagation(); closeMenus();
      if (o.value === S.thinking.value) return;
      $('#thinkName').textContent = `Thinking: ${o.name}…`;
      bridge.set_thinking(o.value);
    });
    m.appendChild(it);
  }
  if (BACKEND_TAG === 'void') m.appendChild(el('div', 'menu-head', 'Changing it reloads the local model (about a minute)'));
}

/* Files staged for the model (from + or the Filesystem tab): a chip each, x takes it out again */
function renderStaged(paths) {
  const row = $('#stagedRow'); row.innerHTML = '';
  row.classList.toggle('hidden', !paths.length);
  for (const p of paths) {
    const name = p.replace(/\/+$/, '').split('/').pop() || p;
    const c = el('span', 'staged-chip', `<svg viewBox="0 0 24 24"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9Z"/><path d="M14 3v6h6"/></svg><span class="sc-name"></span><button class="sc-x" title="Take it out">×</button>`);
    c.title = p;
    c.querySelector('.sc-name').textContent = name;
    c.querySelector('.sc-x').addEventListener('click', e => { e.stopPropagation(); bridge.unstage(p); });
    row.appendChild(c);
  }
}

function renderPickers() {
  if (secondaryActive()) return tabFields();   // the prompt box shows the selected tab's own settings
  $('#modelName').textContent = modelShort(S.model);
  $('#modeName').textContent = S.autonomy ? 'Full autonomy' : (MODE_LABEL[S.mode] || S.mode);
  const mm = $('#modelMenu');
  mm.innerHTML = '';
  for (const m of S.models) {
    const it = el('button', 'menu-item' + (m.id === S.model ? ' on' : ''), `<span class="mi-text"><div class="mi-name">${esc(m.name)}</div><div class="mi-desc">${esc(m.id)}</div></span><span class="check">${ICON.check}</span>`);
    it.addEventListener('click', () => { closeMenus(); bridge.set_model(m.id); });
    mm.appendChild(it);
  }
  /* The panel's model picker is drawn in the page: a native <select> pop-up does not open in this web view. */
  const sel = $('#modelSelect');
  if (sel) {
    const cur = S.models.find(m => m.id === S.model);
    $('#modelSelectName').textContent = cur ? cur.name : '<select model>';
    sel.classList.toggle('empty', !cur);
    const list = $('#modelList');
    list.innerHTML = '';
    if (!S.models.length) list.appendChild(el('div', 'menu-head', 'No models yet'));
    for (const m of S.models) {
      const it = el('button', 'menu-item' + (m.id === S.model ? ' on' : ''),
        `<span class="mi-text"><div class="mi-name">${esc(m.name)}</div><div class="mi-desc">${esc(m.id)}</div></span><span class="check">${ICON.check}</span>`);
      it.setAttribute('role', 'option');
      it.addEventListener('click', e => { e.stopPropagation(); closeMenus(); bridge.set_model(m.id); });
      list.appendChild(it);
    }
    sel.onclick = e => { e.stopPropagation(); toggleMenu('#modelList'); };
  }
  /* the prompt box's own model picker (same list, same call) */
  const cur = S.models.find(m => m.id === S.model);
  $('#promptModelName').textContent = cur ? cur.name : (S.model || 'Select model');
  const pm = $('#promptModelMenu');
  pm.innerHTML = '';
  if (!S.models.length) pm.appendChild(el('div', 'menu-head', 'No models yet'));
  for (const m of S.models) {
    const it = el('button', 'menu-item' + (m.id === S.model ? ' on' : ''), `<span class="mi-text"><div class="mi-name">${esc(m.name)}</div><div class="mi-desc">${esc(m.id)}</div></span><span class="check">${ICON.check}</span>`);
    it.addEventListener('click', e => { e.stopPropagation(); closeMenus(); bridge.set_model(m.id); });
    pm.appendChild(it);
  }
  const md = $('#modeMenu');
  md.innerHTML = '';
  for (const m of S.modes) {
    const it = el('button', 'menu-item' + (m.id === S.mode && !S.autonomy ? ' on' : ''), `<span class="mi-text"><div class="mi-name">${esc(MODE_LABEL[m.id] || m.name)}</div><div class="mi-desc">${esc(m.description)}</div></span><span class="check">${ICON.check}</span>`);
    it.addEventListener('click', () => { closeMenus(); if (S.autonomy) bridge.set_autonomy(false); bridge.set_mode(m.id); });
    md.appendChild(it);
  }
  /* Full autonomy: the desk approves every permission request itself, so no cards appear. */
  const fa = el('button', 'menu-item autonomy-item' + (S.autonomy ? ' on' : ''),
    `<span class="mi-icon">${ICON.alertShield}</span><span class="mi-text"><div class="mi-name">Full autonomy</div><div class="mi-desc">No permission cards: ${esc(AGENT)} runs commands, writes files and fetches without asking</div></span><span class="check">${ICON.check}</span>`);
  fa.addEventListener('click', () => {
    closeMenus();
    if (S.mode === 'plan') bridge.set_mode('default');   // plan mode refuses changes outright
    bridge.set_autonomy(true);
  });
  md.appendChild(fa);
}

function closeMenus() { document.querySelectorAll('.menu').forEach(m => m.classList.add('hidden')); }
function toggleMenu(id) { const m = $(id); const open = m.classList.contains('hidden'); closeMenus(); if (open) m.classList.remove('hidden'); }
$('#modelBtn').addEventListener('click', e => { e.stopPropagation(); if (PANEL) $('#app').classList.toggle('panel-closed'); else toggleMenu('#modelMenu'); });
$('#modeBtn').addEventListener('click', e => { e.stopPropagation(); if (PANEL) $('#app').classList.remove('panel-closed'); else toggleMenu('#modeMenu'); });
$('#moreBtn').addEventListener('click', e => { e.stopPropagation(); $('#app').classList.toggle('panel-closed'); });
$('#promptModelBtn').addEventListener('click', e => { e.stopPropagation(); toggleMenu('#promptModelMenu'); });
// In the reference but not wired to the back ends yet: say so rather than do nothing
// + picks files (a Qt dialog) and stages them on the Filesystem tab: they go with the next message, once per chat
$('#attachBtn').addEventListener('click', e => { e.stopPropagation(); bridge.attach_files(); });
$('#dirChip').addEventListener('click', e => { e.stopPropagation(); bridge.pick_folder(); });

function showCwd(cwd) {
  S.cwd = cwd;
  $('#cwd').textContent = cwd;
  if (secondaryActive()) return;      // the chip shows the selected tab's folder
  $('#dirName').textContent = String(cwd || '').replace(/\/+$/, '').split('/').pop() || '/';
  $('#dirChip').title = `Working folder: ${cwd} (click to change)`;
}
$('#thinkBtn').addEventListener('click', e => {
  e.stopPropagation();
  if (!S.thinking.options.length) { toast('This model has no thinking levels to choose from'); return; }
  toggleMenu('#thinkMenu');
});
document.addEventListener('click', closeMenus);
$('#menuBtn').addEventListener('click', () => $('#app').classList.toggle('collapsed'));
// v8: the middle column is narrow, so the chat history starts folded to its icons (the menu button opens it)
if (window.innerWidth < 1400) $('#app').classList.add('collapsed');   // 12-16: still folded with the Dashboard tab's extra inch
// v8: Run settings starts closed (it opens over the chat); Select model opens it, and so does sending with no model
if (window.innerWidth <= 1400) $('#app').classList.add('panel-closed');
$('#newChatBtn').addEventListener('click', () => { if (S.busy) bridge.cancel(); bridge.new_chat(); });

/* ---------------- links + copy inside messages ---------------- */
$('#chat').addEventListener('click', e => {
  const a = e.target.closest('[data-href]');
  if (a) { e.preventDefault(); bridge.open_link(a.dataset.href); return; }
  const c = e.target.closest('.copy-code');
  if (c) { bridge.copy(c.closest('.code').querySelector('pre').textContent); toast('Code copied'); }
});

/* ---------------- composer ---------------- */
const input = $('#input');
function autosize() { input.style.height = 'auto'; input.style.height = Math.min(input.scrollHeight, window.innerHeight * 0.4) + 'px'; }
function updateSend() { $('#sendBtn').disabled = !tabBusy() && !(typeof V !== 'undefined' && V.speaking()) && (!input.value.trim() || !(secondaryActive() || S.sessionId)); }
input.addEventListener('input', () => { autosize(); updateSend(); });
input.addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); }
  if (e.key === 'Escape' && tabBusy()) { V.stop(true); stopTab(); }
  else if (e.key === 'Escape' && V.speaking()) V.stop(true);
});
$('#sendBtn').addEventListener('click', () => {
  if (tabBusy()) { V.stop(true); stopTab(); }
  else if (V.speaking()) V.stop(true);
  else submit();
});

function submit() {
  const text = input.value.trim();
  if (secondaryActive()) {            // Void desk: another tab is selected; the prompt box sends to it
    const t = connTab(CONN.active);
    if (!text || !t || t.state !== 'connected' || t.busy) return;
    input.value = ''; autosize();
    t.items = (t.items || []).concat([{ role: 'user', who: 'user', text }]); t.busy = true; t.live = '';
    connRenderChat(); setApp('busy', true); updateSend();
    bridge.conn_send(t.id, text);
    return;
  }
  if (!text || S.busy || !S.sessionId) return;
  if (!S.model) { toast('Select a model first'); const sel = $('#modelSelect'); if (sel) { $('#app').classList.remove('panel-closed'); sel.focus(); } return; }
  input.value = '';
  autosize();
  sendMain(text);
}
/* Send on the first tab's chat: typed there, or a message the dash sends it (another tab's, or @@ results). */
function sendMain(text) {
  addUser(text);
  ensureTurn();
  showThinking();
  setBusy(true);
  setStatus('Thinking…');
  scrollDown(true);
  bridge.send(text);
}

/* ---------------- microphone ---------------- */
const mic = { rec: null, stream: null, ctx: null, raf: 0, chunks: [], autoSend: false };
// Desks that set data-autosend-pause on #pill send the transcript by themselves after that many seconds of quiet.
const AUTOSEND_PAUSE = parseFloat($('#pill').dataset.autosendPause || '0') || 0;
function micState(s) {
  const b = $('#micBtn');
  b.classList.toggle('recording', s === 'recording');
  b.classList.toggle('working', s === 'working');
  $('#pill').classList.toggle('recording', s === 'recording');
  $('#pill').classList.toggle('autosend', s === 'recording' && AUTOSEND_PAUSE > 0);
  input.placeholder = s === 'recording' ? 'Listening… pause to send (the mic button turns live listening off)' : s === 'working' ? 'Transcribing…' : placeholder();
  b.title = s === 'recording' ? 'Listening' : s === 'working' ? 'Transcribing' : b.title;
  if (s === 'idle' && typeof V !== 'undefined') V.syncMic();
  if (s !== 'recording') $('#micRing').style.transform = 'scale(0)';
}

async function toggleMic() {
  if (mic.rec) { mic.autoSend = false; mic.rec.stop(); return; }
  if ($('#micBtn').classList.contains('working')) return;
  try {
    mic.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  } catch (e) { toast('Microphone unavailable: ' + e.message); return; }
  bridge.warm_mic();
  const mime = MediaRecorder.isTypeSupported('audio/webm;codecs=opus') ? 'audio/webm;codecs=opus' : '';
  const rec = new MediaRecorder(mic.stream, mime ? { mimeType: mime } : {});
  mic.rec = rec; mic.chunks = []; mic.autoSend = false;
  rec.ondataavailable = e => { if (e.data.size) mic.chunks.push(e.data); };
  rec.onstop = () => {
    mic.stream.getTracks().forEach(t => t.stop());
    cancelAnimationFrame(mic.raf);
    if (mic.ctx) { mic.ctx.close(); mic.ctx = null; }
    const blob = new Blob(mic.chunks, { type: rec.mimeType });
    mic.rec = null;
    micState('working');
    const r = new FileReader();
    r.onload = () => bridge.transcribe(String(r.result).split(',')[1] || '', rec.mimeType);
    r.readAsDataURL(blob);
  };
  rec.start(250);
  micState('recording');
  // level ring, pause detection and the live waveform
  mic.ctx = new AudioContext();
  const an = mic.ctx.createAnalyser();
  an.fftSize = 2048;
  an.smoothingTimeConstant = 0.72;
  mic.ctx.createMediaStreamSource(mic.stream).connect(an);
  const wave = new Float32Array(an.fftSize);
  const freq = new Uint8Array(an.frequencyBinCount);
  const vad = { floor: 0.01, voiced: 0, lastVoice: 0, started: performance.now(), prev: performance.now() };
  const draw = waveRenderer();
  const tick = (now) => {
    now = now || performance.now();
    const dt = Math.min(now - vad.prev, 100); vad.prev = now;
    an.getFloatTimeDomainData(wave);
    an.getByteFrequencyData(freq);
    let sum = 0, peak = 0;
    for (const v of wave) { sum += v * v; peak = Math.max(peak, Math.abs(v)); }
    const rms = Math.sqrt(sum / wave.length);
    // Noise floor follows quiet quickly and loud slowly; speech is well above it.
    vad.floor += (rms - vad.floor) * (rms < vad.floor ? 0.2 : 0.002);
    const speaking = rms > Math.max(0.012, vad.floor * 2.6);
    if (speaking) { vad.voiced += dt; vad.lastVoice = now; }
    let quiet = 0;   // 0..1 of the pause before auto-send
    if (AUTOSEND_PAUSE && vad.voiced > 250) {
      quiet = Math.min((now - vad.lastVoice) / (AUTOSEND_PAUSE * 1000), 1);
      if (quiet >= 1 && mic.rec && mic.rec.state === 'recording') { mic.autoSend = true; mic.rec.stop(); }
    } else if (AUTOSEND_PAUSE && !vad.voiced && now - vad.started > 12000 && mic.rec) {
      mic.autoSend = false; mic.rec.stop();   // nothing said for 12 s: stop quietly
    }
    $('#micRing').style.transform = `scale(${0.6 + Math.min(peak / 0.4, 1) * 0.7})`;
    draw(wave, freq, rms, speaking, quiet);
    if (mic.rec) mic.raf = requestAnimationFrame(tick);
  };
  tick();
}

/* Mirrored multicolor waveform: frequency bars above and below a centre line, with three glowing
   waveform ribbons layered on top. It follows the voice in real time. */
function waveRenderer() {
  const cv = $('#voiceWave');
  if (!cv) return () => {};
  const g = cv.getContext('2d');
  const BARS = 72, bars = new Float32Array(BARS);
  let level = 0, t = 0, peakAvg = 0.05, specMax = 80;
  const RIBBONS = [
    { c: '#4f8ff7', amp: 1.00, sh: 0.0, w: 2.2 },
    { c: '#9b72cb', amp: 0.75, sh: 0.9, w: 1.8 },
    { c: '#d96570', amp: 0.55, sh: 1.8, w: 1.5 },
  ];
  return (wave, freq, rms, speaking, quiet) => {
    const dpr = window.devicePixelRatio || 1;
    const W = Math.round(cv.clientWidth * dpr), H = Math.round(cv.clientHeight * dpr);
    if (!W || !H) return;
    if (cv.width !== W || cv.height !== H) { cv.width = W; cv.height = H; }
    t += 0.016;
    level += (Math.min(rms * 9, 1) - level) * 0.25;
    // automatic gain: quiet and loud voices both fill the strip
    let pk = 0; for (let i = 0; i < wave.length; i += 4) pk = Math.max(pk, Math.abs(wave[i]));
    peakAvg += (pk - peakAvg) * (pk > peakAvg ? 0.3 : 0.015);
    const gainW = Math.min(0.92 / Math.max(peakAvg, 0.02), 30);
    let fm = 0; for (let k = 0; k < freq.length; k++) fm = Math.max(fm, freq[k]);
    specMax += (fm - specMax) * (fm > specMax ? 0.3 : 0.01); specMax = Math.max(specMax, 60);
    const mid = H / 2;
    g.clearRect(0, 0, W, H);
    g.globalCompositeOperation = 'source-over';

    // mirrored spectrum bars, log-spaced over 80 Hz..8 kHz, coloured blue -> purple -> pink -> amber
    const grad = g.createLinearGradient(0, 0, W, 0);
    grad.addColorStop(0, '#4f8ff7'); grad.addColorStop(0.38, '#9b72cb');
    grad.addColorStop(0.72, '#d96570'); grad.addColorStop(1, '#f4b860');
    const nyq = (mic.ctx ? mic.ctx.sampleRate : 48000) / 2, bins = freq.length, gap = W / BARS, bw = Math.max(gap * 0.55, 1);
    for (let i = 0; i < BARS; i++) {
      const f0 = 80 * Math.pow(100, i / BARS), f1 = 80 * Math.pow(100, (i + 1) / BARS);
      const a = Math.floor(f0 / nyq * bins), b = Math.max(a + 1, Math.floor(f1 / nyq * bins));
      let m = 0; for (let k = a; k < b && k < bins; k++) m = Math.max(m, freq[k]);
      const v = Math.min(1, Math.pow(Math.max(m - 20, 0) / Math.max(specMax - 20, 1), 1.5));
      bars[i] += (v - bars[i]) * (v > bars[i] ? 0.55 : 0.12);
      const h = Math.max(bars[i] * (mid - 3 * dpr), 1.2 * dpr);
      const x = i * gap + (gap - bw) / 2;
      g.globalAlpha = 0.28 + bars[i] * 0.55;
      g.fillStyle = grad;
      g.beginPath();
      if (g.roundRect) g.roundRect(x, mid - h, bw, h * 2, bw / 2); else g.rect(x, mid - h, bw, h * 2);
      g.fill();
    }

    // waveform ribbons: the real signal, shifted and mirrored, added together for a glow
    g.globalAlpha = 1;
    g.globalCompositeOperation = 'lighter';
    const step = Math.max(1, Math.floor(wave.length / 180));
    for (const r of RIBBONS) {
      for (const dir of [1, -1]) {
        g.beginPath();
        for (let i = 0, n = 0; i < wave.length; i += step, n++) {
          const x = (i / (wave.length - 1)) * W;
          const env = Math.sin(Math.PI * i / wave.length);              // taper at both ends
          const wob = Math.sin(t * 2.2 + r.sh + i / wave.length * 7) * 0.08 * level;
          const y = mid + dir * (Math.max(-1, Math.min(1, wave[(i + Math.floor(r.sh * 97)) % wave.length] * gainW)) * r.amp + wob) * env * (mid - 2 * dpr);
          n ? g.lineTo(x, y) : g.moveTo(x, y);
        }
        g.strokeStyle = r.c;
        g.lineWidth = r.w * dpr;
        g.globalAlpha = (dir > 0 ? 0.8 : 0.45) * (0.2 + Math.min(level * 2, 1) * 0.8);
        g.shadowColor = r.c; g.shadowBlur = (6 + level * 14) * dpr;
        g.stroke();
      }
    }
    g.shadowBlur = 0;
    g.globalCompositeOperation = 'source-over';

    // pause countdown before auto-send
    if (quiet > 0.05) {
      g.globalAlpha = 0.9;
      g.fillStyle = grad;
      g.fillRect(0, H - 2 * dpr, W * quiet, 2 * dpr);
    }
    g.globalAlpha = 1;
  };
}
// The mic button is the live-listening switch: the same setting as Hands-free in the voice menu (one state, two
// controls). It shows that state before the click is saved and after the saved settings come back.
$('#micBtn').addEventListener('click', () => V.setHandsfree(!V.handsfree()));

function onTranscript(ev) {
  micState('idle');
  if (ev.error) { mic.autoSend = false; toast('Could not transcribe: ' + ev.error); return; }
  if (!ev.text) { mic.autoSend = false; toast("Didn't catch that"); return; }
  const v = input.value;
  input.value = v + (v && !/\s$/.test(v) ? ' ' : '') + ev.text;
  autosize(); updateSend(); input.focus();
  const auto = mic.autoSend; mic.autoSend = false;
  if (auto) {
    if (tabBusy()) toast('Still answering: press Enter to send when ready');
    else submit();
  }
}

/* ---------------- misc ---------------- */
function nearBottom() { const s = $('#scroller'); return s.scrollHeight - s.scrollTop - s.clientHeight < 120; }
function scrollDown(force) { const s = $('#scroller'); if (force || nearBottom()) s.scrollTop = s.scrollHeight; }
function notice(text, err) { const n = el('div', 'notice' + (err ? ' err' : ''), esc(text)); (S.turn ? S.turn.body : $('#chat')).appendChild(n); setApp('empty', false); scrollDown(); }
let toastTimer = 0;
function toast(text) { const t = $('#toast'); t.textContent = text; t.classList.remove('hidden'); clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.add('hidden'), 2200); }

input.focus();

/* ---------------- tabs + Instruction Sets (the same panel as v7's) ---------------- */
// v8: blocks in a prompt that the chat does not show: the instruction sets, the dash's context (staged files, the
// marked browser page) and the label of a turn the dash sent by itself (chats saved before 12-15 13:00 have them).
const BLOCK_RE = /^⟦(instruction-sets|dash-context|dash-turn)⟧([\s\S]*?)⟦\/\1⟧\s*/;
const CTX_TAIL_RE = /\s*⟦dash-context⟧[\s\S]*?⟦\/dash-context⟧\s*$/;
// v8: AI Studio's 429 is a page of JSON; one line is enough.
function shortError(text) {
  const t = String(text || '');
  if (!/\b429\b|RESOURCE_EXHAUSTED/.test(t)) return t;
  const what = /input_token_count/.test(t) ? 'input tokens per minute' : /requests?_per|request_count/i.test(t) ? 'requests' : 'quota';
  const limit = (t.match(/limit:\s*(\d+)/) || [])[1];
  const wait = (t.match(/retry in ([\d.]+)\s*s/i) || [])[1];
  return `AI Studio rate limit (${what}${limit ? ', ' + Number(limit).toLocaleString() : ''})` + (wait ? `: try again in ${Math.ceil(+wait)} s.` : '.');
}
function setUserText(msg, raw) {
  msg.dataset.raw = raw;
  let shown = raw, dash = '', m;
  const seen = new Set();
  while ((m = BLOCK_RE.exec(shown))) { seen.add(m[1]); if (m[1] === 'dash-turn') dash = m[2]; shown = shown.slice(m[0].length); }
  const tail = shown.match(CTX_TAIL_RE);
  if (tail) { seen.add('dash-context'); shown = shown.slice(0, tail.index); }
  msg.textContent = dash || shown;
  msg.classList.toggle('dash-msg', !!dash);
  msg.classList.toggle('with-instr', seen.has('instruction-sets'));
  msg.classList.toggle('with-ctx', seen.has('dash-context') && !dash);
}

// v8: three columns, as in v7. Left: the tabs. Middle: the view of the chosen tab. Right: the dash's rendering
// area (blank for now). Files, Browser and MCP Chat are v7's Qt panels: the dash lays the chosen one over #panelSlot,
// and this page tells it where the slot is. Settings is a page view.
const PANEL_TABS = new Set(['files', 'browser', 'hub', 'settings']);
const QT_PANELS = new Set(['files', 'browser', 'hub']);
const PANEL_TEXT = {
  files: ['Filesystem', 'Files in the Drag & Drop area go with your next message to <b data-agent></b>.'],
  browser: ['Browser', 'Check <b>PDF</b> beside DevTools to mark a page: while it is marked, each message carries it to <b data-agent></b>.'],
  hub: ['MCP Chat/Inbox', 'The Zeus hub, as an inbox: open a message and Reply, or write to anyone on the roster.'],
};
S.tab = 'dashboard';
S.panel = '';
S.dashView = 'chat';    // Dashboard's child on show: 'chat' or 'inbox' (the MCP Chat/Inbox, full height)
function placePanel() {
  if (!bridge || !QT_PANELS.has(S.panel)) return;
  const r = $('#panelSlot').getBoundingClientRect();
  if (r.width > 0 && r.height > 0) bridge.panel_rect(r.left, r.top, r.width, r.height);
}

function selectTab(name, fromDash) {
  if (!document.querySelector(`#tabs .tab[data-tab="${name}"]`)) name = 'dashboard';
  if (document.body.classList.contains('locked')) name = 'settings';   // a <new connection> tab: Settings only
  const secondary = document.body.classList.contains('secondary');
  if (secondary && !['dashboard', 'settings'].includes(name)) name = 'dashboard';
  if (name !== 'dashboard') {   // off Dashboard: its children fold away, the inbox closes and is unchecked
    S.dashView = 'chat';
    $('#inboxToggle').checked = false;
    $('#app').classList.remove('inbox-split');
  }
  $('#dashKids').classList.toggle('open', name === 'dashboard');
  S.tab = name;
  S.panel = PANEL_TABS.has(name) ? name : '';
  const inboxFull = name === 'dashboard' && S.dashView === 'inbox';
  const full = PANEL_TABS.has(name) || inboxFull || (secondary && name === 'dashboard');
  $('#connView').classList.toggle('hidden', !(secondary && name === 'dashboard'));
  $('#inboxFull').classList.toggle('hidden', !inboxFull);
  (inboxFull ? $('#inboxFull') : $('#inboxSlot')).appendChild($('#mx'));
  mxActive(inboxFull || (name === 'dashboard' && $('#inboxToggle').checked));
  document.querySelectorAll('#tabs .tab').forEach(t => t.classList.toggle('active', t.dataset.tab === name));
  document.querySelectorAll('#dashKids .tree-node').forEach(n => n.classList.toggle('on', name === 'dashboard' && n.dataset.node === S.dashView));
  const app = $('#app');
  app.classList.toggle('tab-instructions', name === 'instructions');
  app.classList.toggle('tab-panel', full);
  $('#instrView').classList.toggle('hidden', name !== 'instructions');
  $('#panelView').classList.toggle('hidden', !QT_PANELS.has(name));
  $('#settingsView').classList.toggle('hidden', name !== 'settings');
  if (PANEL_TEXT[name]) {
    $('#panelTitle').textContent = PANEL_TEXT[name][0];
    $('#panelSub').innerHTML = PANEL_TEXT[name][1];
    $('#panelSub').querySelectorAll('[data-agent]').forEach(n => { n.textContent = AGENT; });
  }
  if (bridge) bridge.set_drop_target(S.tab === 'instructions');
  if (bridge && bridge.set_tab) bridge.set_tab(S.tab);   // the window widens the middle column on the Dashboard tab
  if (!fromDash && bridge) bridge.open_panel(S.panel);
  requestAnimationFrame(placePanel);
  if (S.tab === 'dashboard') input.focus();
}
new ResizeObserver(placePanel).observe($('#panelSlot'));
new ResizeObserver(placePanel).observe($('#inboxSlot'));
window.addEventListener('resize', placePanel);

// ---- Dashboard's children (12-17) -------------------------------------------------------------------------
// Sibling views turn over like cards: down the tree flips one way, up the other. `swap` runs at the half-turn.
function flipView(dir, swap) {
  const node = S.dashView === 'inbox' ? $('#inboxFull') : $('main');
  node.style.setProperty('--flip-dir', dir < 0 ? -1 : 1);
  node.classList.remove('flip-in');
  node.classList.add('flip-out');
  setTimeout(() => {
    node.classList.remove('flip-out');
    swap();
    const now = S.dashView === 'inbox' ? $('#inboxFull') : $('main');
    now.style.setProperty('--flip-dir', dir < 0 ? -1 : 1);
    now.classList.add('flip-in');
    setTimeout(() => now.classList.remove('flip-in'), 260);
  }, 170);
}
function setDashView(view) {
  if (S.tab !== 'dashboard') { S.dashView = view; selectTab('dashboard'); return; }
  if (view === S.dashView) return;
  flipView(view === 'inbox' ? 1 : -1, () => { S.dashView = view; selectTab('dashboard'); });
}
document.querySelectorAll('#dashKids .tree-node').forEach(n => n.addEventListener('click', () => setDashView(n.dataset.node)));
// chat to chat: flip, then load the chosen chat (its place in the list sets the direction)
function openChat(id) {
  if (S.busy || id === S.sessionId) return;
  const ids = [...document.querySelectorAll('#recent [data-id]')].map(b => b.dataset.id);
  const dir = ids.indexOf(id) >= ids.indexOf(S.sessionId) ? 1 : -1;
  if (S.tab !== 'dashboard' || S.dashView !== 'chat') { S.dashView = 'chat'; selectTab('dashboard'); bridge.load_chat(id); return; }
  flipView(dir, () => bridge.load_chat(id));
}
// Show/hide inboxes: the MCP Chat/Inbox slides up from the bottom of the chat into a vertical split
$('#inboxToggle').addEventListener('change', e => {
  $('#app').classList.toggle('inbox-split', e.target.checked);
  if (S.dashView !== 'chat') S.dashView = 'chat';
  selectTab('dashboard');
});
(() => {   // drag the split's handle
  const handle = $('#inboxHandle');
  handle.addEventListener('mousedown', e => {
    e.preventDefault();
    const box = $('.center').getBoundingClientRect();
    const move = ev => {
      const h = Math.max(120, Math.min(box.height - 160, box.bottom - ev.clientY));
      $('#app').style.setProperty('--inbox-h', `${h}px`);
    };
    const up = () => { removeEventListener('mousemove', move); removeEventListener('mouseup', up); };
    addEventListener('mousemove', move); addEventListener('mouseup', up);
  });
})();

// Settings (a page view; the dash applies and saves them)
function renderSettings(ev) {
  document.querySelectorAll('#setTheme button').forEach(b => b.classList.toggle('on', b.dataset.theme === (ev.theme || 'light')));
  const o = Math.max(50, Math.min(100, Number(ev.opacity) || 100));
  $('#setOpacity').value = o; $('#setOpacityVal').textContent = o + '%';
  const info = $('#setInfo'); info.innerHTML = '';
  for (const [k, v] of ev.info || []) {
    const row = el('div', 'set-row');
    const key = el('span', 'set-key'); key.textContent = k;
    const val = el('span', 'set-val'); val.textContent = v;
    row.append(key, val);
    info.append(row);
  }
}
document.querySelectorAll('#setTheme button').forEach(b => b.addEventListener('click', () => {
  document.querySelectorAll('#setTheme button').forEach(x => x.classList.toggle('on', x === b));
  if (bridge) bridge.set_theme(b.dataset.theme);
}));
$('#setOpacity').addEventListener('input', e => {
  $('#setOpacityVal').textContent = e.target.value + '%';
  if (bridge) bridge.set_opacity(Number(e.target.value));
});

document.querySelectorAll('#tabs .tab').forEach(t => t.addEventListener('click', () => selectTab(t.dataset.tab)));

function renderInstr(st) {
  const list = $('#instrList');
  list.innerHTML = '';
  for (const f of st.files) {
    const row = el('div', 'instr-row' + (f.enabled ? '' : ' off') + (f.exists ? '' : ' missing'));
    row.title = f.exists ? f.path : f.path + ' (not found)';
    const cb = el('input');
    cb.type = 'checkbox';
    cb.checked = f.enabled;
    cb.addEventListener('change', () => bridge.set_instruction_enabled(f.path, cb.checked));
    const name = el('span', 'instr-name');
    name.textContent = f.name;
    const dir = el('span', 'instr-dir');
    dir.textContent = f.exists ? f.dir : 'not found · ' + f.dir;
    const rm = el('button', 'instr-x', '×');
    rm.title = 'Remove instruction file';
    rm.addEventListener('click', () => bridge.remove_instruction(f.path));
    row.append(cb, name, dir, rm);
    list.appendChild(row);
  }
  const on = st.files.filter(f => f.enabled).length;
  $('#instrCount').textContent = st.files.length ? `${on}/${st.files.length} enabled` : '0 files';
  $('#instrClearFiles').classList.toggle('hidden', !st.files.length);
  const ta = $('#instrText');
  if (document.activeElement !== ta) ta.value = st.supplemental_text;
  $('#instrClearText').classList.toggle('hidden', !ta.value.trim());
}
window.setDragActive = on => $('#instrList').classList.toggle('drag', !!on);

$('#instrAdd').addEventListener('click', () => bridge.pick_instruction_files());
$('#instrClearFiles').addEventListener('click', () => bridge.clear_instruction_files());
let instrTimer = 0;
$('#instrText').addEventListener('input', () => {
  const ta = $('#instrText');
  $('#instrClearText').classList.toggle('hidden', !ta.value.trim());
  clearTimeout(instrTimer);
  instrTimer = setTimeout(() => bridge.set_supplemental(ta.value), 400);
});
$('#instrText').addEventListener('blur', () => { clearTimeout(instrTimer); bridge.set_supplemental($('#instrText').value); });
$('#instrClearText').addEventListener('click', () => { const ta = $('#instrText'); ta.value = ''; clearTimeout(instrTimer); bridge.set_supplemental(''); $('#instrClearText').classList.add('hidden'); });
// the handle between the two halves, like v7's splitter
$('#instrHandle').addEventListener('mousedown', e => {
  e.preventDefault();
  const box = $('#instrSplit').getBoundingClientRect();
  const move = ev => { const f = Math.min(.8, Math.max(.2, (ev.clientY - box.top) / box.height)); $('#instrTop').style.flex = `0 0 ${f * 100}%`; };
  const up = () => { document.removeEventListener('mousemove', move); document.removeEventListener('mouseup', up); };
  document.addEventListener('mousemove', move);
  document.addEventListener('mouseup', up);
});

/* ---------------- chat search (SQLite: embeddings + words) ---------------- */
const searchBox = $('#chatSearch');
function searchQuery() { return searchBox ? searchBox.value.trim() : ''; }
let searchTimer = 0;
if (searchBox) {
  searchBox.addEventListener('input', () => {
    clearTimeout(searchTimer);
    $('#chatSearchClear').classList.toggle('hidden', !searchBox.value);
    if (!searchQuery()) { if (lastThreads) renderRecent(lastThreads.list, lastThreads.current, lastThreads.archived); return; }
    searchTimer = setTimeout(() => bridge.search_chats(searchQuery()), 300);
  });
  searchBox.addEventListener('keydown', e => { if (e.key === 'Escape') { searchBox.value = ''; searchBox.dispatchEvent(new Event('input')); } });
  $('#chatSearchClear').addEventListener('click', () => { searchBox.value = ''; searchBox.dispatchEvent(new Event('input')); searchBox.focus(); });
}
function renderSearch(ev) {
  if (ev.query !== searchQuery()) return;          // an older query
  const nav = $('#recent');
  nav.innerHTML = '';
  if (ev.error) { nav.appendChild(el('div', 'search-empty', 'Search failed')); return; }
  if (!ev.results.length) { nav.appendChild(el('div', 'search-empty', 'No matching chats')); return; }
  for (const r of ev.results) {
    const b = el('button', 'search-hit' + (r.chat_id === S.sessionId ? ' active' : ''));
    const t = el('div', 'search-title'); t.textContent = (r.archived ? '🗄 ' : '') + (r.title || 'Untitled');
    const sn = el('div', 'search-snip'); sn.textContent = `${r.author}: ${r.snippet}`;
    b.title = `${r.ts.replace('T', ' ').slice(0, 16)} UTC · match ${r.score}`;
    b.append(t, sn);
    b.addEventListener('click', () => openChat(r.chat_id));
    nav.appendChild(b);
  }
}


/* ---------------- spoken replies, hands-free, barge-in (docs/gideon-desk-voice.md) ----------------
   The bridge streams Gideon's reply as 24 kHz PCM (tts_audio). It is played here with WebAudio, so Chromium's
   echo canceller hears it as the reference and the hands-free mic hears the user, not Gideon. */
var V = (() => {
  const on = !!$('#voicePicker');
  const st = { enabled: false, handsfree: false, voice: '', available: false, voices: null, echo: false, echo_amount: 0 };
  let ctx = null, gain = null, fx = null;
  let utt = 0, nextAt = 0, done = true, sources = [], phrases = new Map(), endTimer = 0;

  function ensureCtx() {
    if (!ctx) {
      /* voice -> fx.input -> (dry + delay line with feedback) -> gain (master: Stop fades this) -> speakers */
      ctx = new AudioContext({ latencyHint: 'interactive' });
      gain = ctx.createGain(); gain.connect(ctx.destination);
      fx = { input: ctx.createGain(), delay: ctx.createDelay(0.5), wet: ctx.createGain(), fb: ctx.createGain(), tone: ctx.createBiquadFilter() };
      fx.input.connect(gain);
      fx.input.connect(fx.delay); fx.delay.connect(fx.tone); fx.tone.connect(fx.wet); fx.wet.connect(gain);
      fx.tone.connect(fx.fb); fx.fb.connect(fx.delay);
      fx.tone.type = 'highpass'; fx.tone.frequency.value = 280;     // a thinner, metallic repeat
      applyFx();
    }
    if (ctx.state === 'suspended') ctx.resume();
    return ctx;
  }
  const speaking = () => !!utt && (!done || (ctx && nextAt > ctx.currentTime + 0.02));
  function setSpeaking() {
    setApp('speaking', speaking());
    updateSend();
  }

  function onStart(ev) { stopPlayback(); utt = ev.utterance; done = false; nextAt = 0; phrases = new Map(); setSpeaking(); L.onSpeech(true); }

  function onAudio(ev) {
    if (ev.utterance !== utt) return;
    const c = ensureCtx();
    const bin = atob(ev.pcm), n = bin.length >> 1;
    const buf = c.createBuffer(1, n, ev.rate || 24000), ch = buf.getChannelData(0);
    for (let i = 0; i < n; i++) { let v = bin.charCodeAt(2 * i) | (bin.charCodeAt(2 * i + 1) << 8); if (v & 0x8000) v -= 0x10000; ch[i] = v / 32768; }
    const src = c.createBufferSource(); src.buffer = buf; src.connect(fx.input);
    if (gain.gain.value < 1) { gain.gain.cancelScheduledValues(c.currentTime); gain.gain.setValueAtTime(1, c.currentTime); }
    const at = Math.max(nextAt, c.currentTime + 0.06);
    src.start(at); nextAt = at + buf.duration;
    sources.push(src);
    src.onended = () => { sources = sources.filter(x => x !== src); checkEnd(); };
    const p = phrases.get(ev.phrase) || { text: ev.text, start: at, dur: 0, ended: false };
    p.dur = nextAt - p.start; phrases.set(ev.phrase, p);
    setSpeaking();
  }
  function onPhraseEnd(ev) { if (ev.utterance === utt && phrases.get(ev.phrase)) phrases.get(ev.phrase).ended = true; }
  function onDone(ev) {
    if (ev.utterance !== utt) return;
    if (ev.error) toast('Voice: ' + ev.error);
    done = true; checkEnd();
  }
  function checkEnd() {
    clearTimeout(endTimer);
    if (!utt || !done) return;
    const left = ctx ? nextAt - ctx.currentTime : 0;
    if (left > 0.02) { endTimer = setTimeout(checkEnd, left * 1000 + 30); return; }
    const u = utt; utt = 0; setSpeaking();
    bridge.spoken_done(u);
    L.onSpeech(false);
  }

  /* Echo: amount 0-0.25 is the delay in seconds. Short delays ring (the metallic, Jarvis-like sound); longer ones repeat. */
  function applyFx(echo = st.echo, amount = st.echo_amount) {
    if (!fx) return;
    const t = ctx.currentTime, a = Math.max(0, Math.min(0.25, +amount || 0)), live = echo && a > 0;
    fx.delay.delayTime.setTargetAtTime(Math.max(a, 0.001), t, 0.02);
    fx.wet.gain.setTargetAtTime(live ? 0.5 : 0, t, 0.02);
    fx.fb.gain.setTargetAtTime(live ? (a < 0.04 ? 0.55 : 0.35) : 0, t, 0.02);
  }
  function renderEcho() {
    const box = $('#echoCtl'); if (!box) return;
    box.classList.toggle('hidden', !st.available);
    box.classList.toggle('on', !!st.echo);
    $('#echoOn').checked = !!st.echo;
    if (document.activeElement !== $('#echoAmt')) $('#echoAmt').value = st.echo_amount;
    $('#echoVal').textContent = (+$('#echoAmt').value).toFixed(2);
  }
  if ($('#echoCtl')) {
    const send = () => bridge.set_echo($('#echoOn').checked, +$('#echoAmt').value);
    $('#echoOn').addEventListener('change', () => { st.echo = $('#echoOn').checked; renderEcho(); applyFx(); send(); });
    $('#echoAmt').addEventListener('input', () => {            // live while dragging, saved on release
      const v = +$('#echoAmt').value; $('#echoVal').textContent = v.toFixed(2); applyFx(st.echo, v);
    });
    $('#echoAmt').addEventListener('change', () => { st.echo_amount = +$('#echoAmt').value; send(); });
  }

  /* The words that really came out of the speakers, from the play clock. */
  function spokenSoFar() {
    if (!ctx) return '';
    const now = ctx.currentTime, out = [];
    for (const [, p] of [...phrases.entries()].sort((a, b) => a[0] - b[0])) {
      if (now <= p.start) break;
      const f = p.dur > 0 ? Math.min((now - p.start) / p.dur, 1) : 1;
      if (f >= 0.999) { out.push(p.text); continue; }
      const words = p.text.split(/\s+/).filter(Boolean), total = words.join(' ').length;
      let at = 0; const part = [];
      for (const w of words) { at += w.length; if (at / Math.max(total, 1) <= f) { part.push(w); at += 1; } else break; }
      if (part.length) out.push(part.join(' '));
      break;
    }
    return out.join(' ');
  }

  function stopPlayback() {
    clearTimeout(endTimer);
    if (!ctx) return;
    const t = ctx.currentTime;
    gain.gain.cancelScheduledValues(t); gain.gain.setValueAtTime(gain.gain.value, t); gain.gain.linearRampToValueAtTime(0, t + 0.08);
    for (const s of sources) { try { s.stop(t + 0.09); } catch (e) {} }
    sources = []; nextAt = 0;
  }
  /* Stop speaking now (Stop button, Esc, or barge-in). */
  function stop(interrupted) {
    if (!utt) return;
    const u = utt, said = spokenSoFar();
    stopPlayback(); utt = 0; done = true; setSpeaking();
    bridge.stop_speaking(u, said, !!interrupted);
    L.onSpeech(false);
  }

  /* ---- settings menu ---- */
  function onSettings(ev) {
    Object.assign(st, { enabled: ev.enabled, handsfree: ev.handsfree, voice: ev.voice, available: ev.available,
                        echo: !!ev.echo, echo_amount: +ev.echo_amount || 0 });
    renderEcho(); applyFx();
    if (!on) return;
    $('#voicePicker').classList.toggle('hidden', !st.available);
    setApp('voice-on', st.enabled);
    setApp('handsfree', st.handsfree);
    $('#voiceName').textContent = st.enabled ? (voiceLabel(tabVoice())) : 'Voice off';
    if (!st.enabled && utt) stop(false);
    L.setActive(st.handsfree);
    syncMic(); renderMenu();
  }
  function tabVoice() { return secondaryActive() ? (connTab(CONN.active).voice || st.voice) : st.voice; }
  function refreshName() { $('#voiceName').textContent = st.enabled ? voiceLabel(tabVoice()) : 'Voice off'; renderMenu(); }
  function voiceLabel(id) { const v = (st.voices || []).find(x => x.id === id); return v ? v.name : String(id).charAt(0).toUpperCase() + String(id).slice(1); }
  function onVoices(ev) { st.voices = ev.voices || []; if (ev.error) toast('Voices: ' + ev.error); renderMenu(); $('#voiceName').textContent = st.enabled ? voiceLabel(tabVoice()) : 'Voice off'; }
  const save = (patch) => { const n = Object.assign({}, st, patch); bridge.set_voice(n.enabled, n.handsfree, n.voice); };
  /* Live listening (hands-free) on or off, from the mic button or the menu: both controls change at once, then the
     setting is saved. Turning it on also turns spoken replies on, as the menu always did. */
  function setHandsfree(onOff) {
    onOff = !!onOff;
    if (onOff === st.handsfree) { syncMic(); return; }
    const patch = { handsfree: onOff, enabled: onOff ? true : st.enabled };
    Object.assign(st, patch);
    setApp('handsfree', st.handsfree);
    L.setActive(st.handsfree);
    syncMic(); renderMenu();
    save(patch);
  }
  function syncMic() {
    const b = $('#micBtn'), live = st.handsfree;
    b.classList.toggle('live', live);
    b.setAttribute('aria-pressed', live ? 'true' : 'false');
    if (!b.classList.contains('recording') && !b.classList.contains('working'))
      b.title = live ? 'Live listening is on: click to turn it off' : 'Turn on live listening';
  }
  function renderMenu() {
    if (!on) return;
    const m = $('#voiceMenu'); m.innerHTML = '';
    const toggle = (name, desc, val, fn) => {
      const it = el('button', 'menu-item' + (val ? ' on' : ''), `<span class="mi-text"><div class="mi-name">${esc(name)}</div><div class="mi-desc">${esc(desc)}</div></span><span class="switch"></span>`);
      it.addEventListener('click', e => { e.stopPropagation(); fn(); });
      m.appendChild(it);
    };
    toggle('Spoken replies', `${AGENT} reads replies aloud`, st.enabled, () => save({ enabled: !st.enabled }));
    toggle('Hands-free', `Listen all the time: talk to ask, talk over ${AGENT} to interrupt`, st.handsfree, () => setHandsfree(!st.handsfree));
    m.appendChild(el('div', 'menu-sep', ''));
    m.appendChild(el('div', 'menu-head', 'Voice'));
    if (st.voices === null) { m.appendChild(el('div', 'menu-head', 'Loading voices…')); return; }
    for (const v of st.voices) {
      const it = el('button', 'menu-item' + (v.id === tabVoice() ? ' on' : ''),
        `<span class="mi-text"><div class="mi-name">${esc(v.name)}</div><div class="mi-desc">${esc([v.gender, v.personality, v.tone].filter(Boolean).join(' · '))}</div></span><span class="check">${ICON.check}</span>`);
      it.addEventListener('click', e => {
        e.stopPropagation();
        if (secondaryActive()) {          // this tab's own voice
          connTab(CONN.active).voice = v.id; bridge.conn_voice(CONN.active, v.id);
          if (!st.enabled) save({ enabled: true });
          refreshName(); renderMenu(); return;
        }
        save({ voice: v.id, enabled: true });
      });
      m.appendChild(it);
    }
  }
  if (on) $('#voiceBtn').addEventListener('click', e => {
    e.stopPropagation();
    if (st.voices === null) { st.voices = undefined; bridge.list_voices(); }
    toggleMenu('#voiceMenu');
    $('#voiceMenu').style.maxHeight = Math.max(200, $('#voiceBtn').getBoundingClientRect().top - 24) + 'px';
  });

  const fxState = () => fx && { delay: +fx.delay.delayTime.value.toFixed(3), wet: +fx.wet.gain.value.toFixed(2), fb: +fx.fb.gain.value.toFixed(2) };
  return { onSettings, onVoices, onStart, onAudio, onPhraseEnd, onDone, stop, speaking, spokenSoFar, fxState, refreshName,
           setHandsfree, handsfree: () => st.handsfree, syncMic };
})();

/* Hands-free listener: one open mic (echo-cancelled), a voice detector, and raw PCM capture with 0.6 s of pre-roll,
   so the first word of an interruption is kept. While Gideon speaks the detector needs a louder, longer voice
   (barge-in); otherwise it starts capturing at once. A 1.5 s pause ends the question, which is transcribed and sent. */
var L = (() => {
  const RATE_OUT = 16000, PREROLL_S = 0.6, HOLD_IDLE_MS = 120, HOLD_SPEAKING_MS = 300, BARGE_FACTOR = 2.2;
  const PAUSE_S = AUTOSEND_PAUSE || 1.5, MAX_S = 60;
  let active = false, ctx = null, stream = null, proc = null, an = null, raf = 0, draw = null;
  let ring = [], ringLen = 0, capture = null, gideonSpeaking = false, guardUntil = 0;
  const TAIL_MS = 700, MIN_VOICED_MS = 300;   // room echo after Gideon stops; least real speech worth transcribing
  const vad = { floor: 0.008, voiced: 0, lastVoice: 0, prev: 0 };

  async function start() {
    if (ctx) return;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    } catch (e) { toast('Microphone unavailable: ' + e.message); active = false; V.setHandsfree(false); return; }
    if (!active) { stream.getTracks().forEach(t => t.stop()); stream = null; return; }
    bridge.warm_mic();
    ctx = new AudioContext();
    const srcNode = ctx.createMediaStreamSource(stream);
    an = ctx.createAnalyser(); an.fftSize = 2048; an.smoothingTimeConstant = 0.72;
    proc = ctx.createScriptProcessor(2048, 1, 1);
    srcNode.connect(an); srcNode.connect(proc); proc.connect(ctx.destination);   // output is silent (never written)
    proc.onaudioprocess = e => onBlock(e.inputBuffer.getChannelData(0));
    draw = waveRenderer();
    vad.prev = performance.now();
    frame();
  }
  function stop() {
    cancelAnimationFrame(raf);
    if (proc) { proc.onaudioprocess = null; proc.disconnect(); }
    if (stream) stream.getTracks().forEach(t => t.stop());
    if (ctx) ctx.close();
    ctx = stream = proc = an = null; ring = []; ringLen = 0; capture = null;
    if (!mic.rec) micState('idle');
  }

  function onBlock(x) {
    const blk = new Float32Array(x);
    if (capture) {
      capture.blocks.push(blk); capture.len += blk.length;
      if (capture.len / ctx.sampleRate > MAX_S) finish();
      return;
    }
    ring.push(blk); ringLen += blk.length;
    while (ring.length && ringLen - ring[0].length > PREROLL_S * ctx.sampleRate) ringLen -= ring.shift().length;
  }

  /* The loop reschedules itself first: an error in one frame is logged, and the mic keeps listening. */
  function frame(now) {
    if (!an) return;
    raf = requestAnimationFrame(frame);
    try { step(now || performance.now()); }
    catch (e) { console.error(e); try { bridge.voice_debug('listener error: ' + e.message); } catch (e2) {} }
  }
  function step(now) {
    const dt = Math.min(now - vad.prev, 100); vad.prev = now;
    const wave = new Float32Array(an.fftSize), freq = new Uint8Array(an.frequencyBinCount);
    an.getFloatTimeDomainData(wave); an.getByteFrequencyData(freq);
    let sum = 0; for (const v of wave) sum += v * v;
    const rms = Math.sqrt(sum / wave.length);
    if (!capture) vad.floor += (rms - vad.floor) * (rms < vad.floor ? 0.2 : 0.002);
    const guarded = gideonSpeaking || S.busy || now < guardUntil;   // Gideon is talking, writing, or just stopped
    const factor = guarded ? BARGE_FACTOR * 2.6 : 2.6;
    const loud = rms > Math.max(guarded ? 0.03 : 0.012, vad.floor * factor);
    if (loud) { vad.voiced += dt; vad.lastVoice = now; if (capture) capture.voicedMs += dt; } else if (!capture) vad.voiced = Math.max(0, vad.voiced - dt * 0.5);
    if (!capture && vad.voiced >= (guarded ? HOLD_SPEAKING_MS : HOLD_IDLE_MS)) begin(now);
    let quiet = 0;
    if (capture) {
      quiet = Math.min((now - vad.lastVoice) / (PAUSE_S * 1000), 1);
      if (quiet >= 1) finish();
      draw(wave, freq, rms, loud, quiet);
    }
  }

  function begin(now) {
    bridge.voice_debug(`voice detected${gideonSpeaking || V.speaking() ? ` over ${AGENT} (barge-in)` : ''}${S.busy ? ', reply still running' : ''}`);
    if (gideonSpeaking || V.speaking()) V.stop(true);          // barge-in: stop the voice now
    if (S.busy) bridge.cancel();                                // and the reply still being written
    capture = { blocks: ring.slice(), len: ringLen, voicedMs: vad.voiced }; ring = []; ringLen = 0;
    vad.lastVoice = now;
    micState('recording');
  }
  function finish() {
    const c = capture; capture = null; vad.voiced = 0;
    if (!c) return;
    if (c.voicedMs < MIN_VOICED_MS) { bridge.voice_debug(`dropped capture: ${Math.round(c.voicedMs)} ms of voice`); micState('idle'); return; }
    bridge.voice_debug(`capture: ${Math.round(c.voicedMs)} ms of voice, ${(c.len / ctx.sampleRate).toFixed(1)} s`);
    micState('working');
    const wav = encodeWav(c.blocks, c.len, ctx.sampleRate);
    mic.autoSend = true;
    bridge.transcribe(wav, 'audio/wav');
  }

  /* float blocks at the device rate -> base64 16 kHz mono WAV */
  function encodeWav(blocks, len, rate) {
    const src = new Float32Array(len); let o = 0; for (const b of blocks) { src.set(b, o); o += b.length; }
    const ratio = rate / RATE_OUT, n = Math.floor(len / ratio), pcm = new Int16Array(n);
    for (let i = 0; i < n; i++) {
      const a = Math.floor(i * ratio), b = Math.min(Math.floor((i + 1) * ratio), len);
      let s = 0; for (let k = a; k < b; k++) s += src[k];
      const v = s / Math.max(b - a, 1); pcm[i] = Math.max(-32768, Math.min(32767, Math.round(v * 32767)));
    }
    const buf = new ArrayBuffer(44 + n * 2), dv = new DataView(buf);
    const str = (p, t) => { for (let i = 0; i < t.length; i++) dv.setUint8(p + i, t.charCodeAt(i)); };
    str(0, 'RIFF'); dv.setUint32(4, 36 + n * 2, true); str(8, 'WAVE'); str(12, 'fmt ');
    dv.setUint32(16, 16, true); dv.setUint16(20, 1, true); dv.setUint16(22, 1, true); dv.setUint32(24, RATE_OUT, true);
    dv.setUint32(28, RATE_OUT * 2, true); dv.setUint16(32, 2, true); dv.setUint16(34, 16, true); str(36, 'data'); dv.setUint32(40, n * 2, true);
    new Int16Array(buf, 44).set(pcm);
    let bin = ''; const u8 = new Uint8Array(buf);
    for (let i = 0; i < u8.length; i += 0x8000) bin += String.fromCharCode.apply(null, u8.subarray(i, i + 0x8000));
    return btoa(bin);
  }

  function setActive(onOff) {
    if (onOff === active) return;
    active = onOff;
    if (active) start(); else stop();
  }
  function onSpeech(isSpeaking) { if (gideonSpeaking && !isSpeaking) guardUntil = performance.now() + TAIL_MS; gideonSpeaking = isSpeaking; vad.voiced = 0; }
  return { setActive, onSpeech, active: () => active, capturing: () => !!capture };
})();


/* ---------------- v8: hub messages ---------------- */
function onHubSent(ev) {
  if (S.turn) { S.turn.root.remove(); S.turn = null; }
  setBusy(false);
  setStatus('');
  notice(ev.ok ? `Sent to @${ev.name} on the hub.` : `Not sent to @${ev.name}: ${ev.error}`, !ev.ok);
}


// ---- MCP Chat/Inbox (12-17, Andy's reference docs/references/v8-tabs/mcp-inbox-20261217.png) -------------------
// The hub's message queue as a simple mail view: the list on top, the open message below, Compose / Reply / Forward.
const MX = { on: false, me: '', names: [], rows: [], floor: 0, pages: [-1], sel: '', checked: new Set(),
             stars: new Set(JSON.parse(localStorage.getItem('v8.mx.stars') || '[]')), timer: 0, compose: null };
const MX_COLORS = { david: '#b7791f', stephen: '#0f7a5a', gideon: '#3b6fd8', luther: '#8b5cf6', andy: '#c2410c', void: '#475569' };
const mxColor = n => MX_COLORS[n] || `hsl(${[...String(n)].reduce((a, c) => a * 31 + c.charCodeAt(0) >>> 0, 7) % 360} 45% 38%)`;
const mxCap = n => String(n || '?').replace(/^./, c => c.toUpperCase());
const mxEsc = t => String(t ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
function mxText(p) {
  if (p && typeof p === 'object' && typeof p.text === 'string') return p.text;
  return typeof p === 'string' ? p : JSON.stringify(p);
}
function mxTime(t) {
  const d = new Date(t); if (isNaN(d)) return String(t || '').slice(0, 16);
  const z = n => String(n).padStart(2, '0');
  return `${z(d.getMonth() + 1)}/${z(d.getDate())} ${z(d.getHours())}:${z(d.getMinutes())}`;
}
function mxActive(on) {
  if (on === MX.on) return;
  MX.on = on;
  clearInterval(MX.timer);
  if (!on || !bridge) return;
  bridge.mx_open();
  mxLoad();
  MX.timer = setInterval(() => { if (MX.pages.at(-1) === -1) mxLoad(); }, 5000);   // live page: every 5 s
}
const mxLoad = () => bridge && bridge.mx_fetch(MX.floor, MX.pages.at(-1));
function mxEvent(ev) {
  if (ev.type === 'mx_roster') {
    MX.me = ev.me || MX.me; MX.names = (ev.names || []).filter(n => n !== MX.me);
    $('#mxFrom').textContent = MX.me || '—';
    if (MX.compose) mxFillTo(MX.compose.to);
  } else if (ev.type === 'mx_floor') {
    MX.floor = ev.floor; MX.pages = [-1]; MX.sel = ''; mxLoad();
  } else if (ev.type === 'mx_sent') {
    if (ev.ok) { toast(`Sent to ${ev.to}`); mxCloseCompose(); mxLoad(); }
    else { toast(`Not sent: ${ev.error || 'error'}`); $('#mxSend').disabled = false; }
  } else if (ev.type === 'mx_page') {
    if (ev.floor !== MX.floor || ev.before !== MX.pages.at(-1)) return;   // a stale page
    const live = MX.pages.length === 1;
    $('#mxDot').className = 'mx-dot ' + (ev.error ? 'off' : live ? 'live' : 'hist');
    $('#mxStatus').textContent = ev.error ? 'Offline · retrying' : `${live ? 'Live' : 'History'} · ${ev.rows.length ? ev.rows.length + ' messages' : 'no messages'}`;
    $('#mxStatus').title = ev.error || '';
    $('#mxNewer').disabled = live; $('#mxOlder').disabled = !ev.older;
    if (ev.error) return;
    if (JSON.stringify(ev.rows) === JSON.stringify(MX.rows)) return;
    MX.rows = ev.rows;
    mxRenderList();
    mxRenderRead();
  }
}
function mxWho(r) {
  return `<b>${mxEsc(mxCap(r.sender))}</b> <span class="mx-route">(${mxEsc(r.sender)} → ${mxEsc(r.recipient)})</span>`;
}
function mxAvatar(name) { return `<span class="mx-av" style="background:${mxColor(name)}">${mxEsc(mxCap(name)[0])}</span>`; }
function mxRenderList() {
  const list = $('#mxList'); list.innerHTML = '';
  for (const r of MX.rows) {
    const row = el('div', 'mx-item' + (r.id === MX.sel ? ' sel' : '') + (MX.checked.has(r.id) ? ' checked' : ''));
    const text = mxText(r.payload).replace(/\s+/g, ' ');
    row.innerHTML = `<input type="checkbox" class="mx-check" ${MX.checked.has(r.id) ? 'checked' : ''}>
      <button class="mx-star${MX.stars.has(r.id) ? ' on' : ''}" title="Star">${MX.stars.has(r.id) ? '★' : '☆'}</button>
      ${mxAvatar(r.sender)}
      <div class="mx-main"><div class="mx-from">${mxWho(r)}</div>
        <div class="mx-snip">${mxEsc(text)} <span class="mx-state">${r.delivered_at ? 'Delivered' : 'Queued'} #${r.send_order}</span></div></div>
      <span class="mx-time">${mxTime(r.accepted_at)}</span>`;
    row.querySelector('.mx-check').addEventListener('click', e => {
      e.stopPropagation(); e.target.checked ? MX.checked.add(r.id) : MX.checked.delete(r.id); row.classList.toggle('checked', e.target.checked);
    });
    row.querySelector('.mx-star').addEventListener('click', e => {
      e.stopPropagation(); MX.stars.has(r.id) ? MX.stars.delete(r.id) : MX.stars.add(r.id);
      localStorage.setItem('v8.mx.stars', JSON.stringify([...MX.stars])); mxRenderList();
    });
    row.addEventListener('click', () => { MX.sel = MX.sel === r.id ? '' : r.id; mxRenderList(); mxRenderRead(); });
    list.appendChild(row);
  }
}
function mxRenderRead() {
  const r = MX.rows.find(x => x.id === MX.sel);
  $('#mxRead').classList.toggle('hidden', !r); $('#mxHandle').classList.toggle('hidden', !r);
  if (!r) return;
  const text = mxText(r.payload);
  const subject = (text.split('\n').find(l => l.trim()) || '(no text)').trim();
  const body = typeof r.payload === 'string' ? r.payload : JSON.stringify(r.payload, null, 2);
  $('#mxRead').innerHTML = `<div class="mx-rhead"><h3>${mxEsc(subject)}</h3>
      <button class="mx-btn" data-act="reply">↩&nbsp; Reply</button><button class="mx-btn icon" data-act="more" title="Copy the message">⋯</button>
      <span class="mx-vsep"></span><button class="mx-btn icon" data-act="close" title="Close the message">▁</button>
      <button class="mx-btn icon" data-act="full" title="Open MCP Chat/Inbox full height">↗</button></div>
    <div class="mx-rfrom">${mxAvatar(r.sender)}<div><div>${mxWho(r)}</div>
      <div class="mx-meta">${mxTime(r.accepted_at)} • ${r.delivered_at ? 'Delivered' : 'Queued'} #${r.send_order}${r.in_reply_to ? ' • reply' : ''}</div></div></div>
    <pre class="mx-payload">${mxEsc(body)}</pre>
    <div class="mx-ract"><button class="mx-btn" data-act="reply">↩&nbsp; Reply</button><button class="mx-btn" data-act="forward">↪&nbsp; Forward</button></div>`;
  $('#mxRead').querySelectorAll('[data-act]').forEach(b => b.addEventListener('click', () => {
    const a = b.dataset.act;
    if (a === 'reply') mxOpenCompose('reply', r);
    else if (a === 'forward') mxOpenCompose('forward', r);
    else if (a === 'more') { bridge.copy(body); toast('Copied the message'); }
    else if (a === 'close') { MX.sel = ''; mxRenderList(); mxRenderRead(); }
    else if (a === 'full') setDashView('inbox');
  }));
}
function mxFillTo(want) {
  const sel = $('#mxTo'); sel.innerHTML = '';
  const names = [...new Set([...(want ? [want] : []), ...MX.names])];
  for (const n of names) sel.appendChild(Object.assign(document.createElement('option'), { value: n, textContent: n }));
  if (want) sel.value = want;
}
function mxOpenCompose(kind, r) {
  const other = r ? (r.sender === MX.me ? r.recipient : r.sender) : '';
  MX.compose = { kind, to: kind === 'reply' ? other : '', parent: kind === 'reply' ? r.id : '', conversation: kind === 'reply' ? r.conversation_id : '' };
  mxFillTo(MX.compose.to);
  $('#mxKind').textContent = kind === 'reply' ? `Reply to #${r.send_order}` : kind === 'forward' ? `Forward #${r.send_order}` : 'New message';
  $('#mxText').value = kind === 'forward' ? `Forwarded from ${r.sender} (#${r.send_order}):\n${mxText(r.payload)}\n\n` : '';
  $('#mxComposer').classList.remove('hidden');
  $('#mxSend').disabled = false;
  $('#mxText').focus();
  bridge.mx_open();   // a fresh roster for the To list
}
function mxCloseCompose() { MX.compose = null; $('#mxComposer').classList.add('hidden'); }
$('#mxCompose').addEventListener('click', () => mxOpenCompose('compose', null));
$('#mxCancel').addEventListener('click', mxCloseCompose);
$('#mxSend').addEventListener('click', () => {
  const to = $('#mxTo').value, text = $('#mxText').value.trim();
  if (!to || !text) { toast(!to ? 'Pick who it goes to' : 'Write something first'); return; }
  $('#mxSend').disabled = true;
  bridge.mx_send(JSON.stringify({ ...MX.compose, to, text }));
});
$('#mxText').addEventListener('keydown', e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) $('#mxSend').click(); });
$('#mxClear').addEventListener('click', () => bridge.mx_clear());
$('#mxOlder').addEventListener('click', () => { if (MX.rows.length) { MX.pages.push(MX.rows.at(-1).send_order); MX.rows = []; mxLoad(); } });
$('#mxNewer').addEventListener('click', () => { if (MX.pages.length > 1) { MX.pages.pop(); MX.rows = []; mxLoad(); } });
(() => {   // the handle between the list and the open message
  $('#mxHandle').addEventListener('mousedown', e => {
    e.preventDefault();
    const box = $('#mxBody').getBoundingClientRect();
    const move = ev => $('#mx').style.setProperty('--mx-list-h', `${Math.max(80, Math.min(box.height - 120, ev.clientY - box.top))}px`);
    const up = () => { removeEventListener('mousemove', move); removeEventListener('mouseup', up); };
    addEventListener('mousemove', move); addEventListener('mouseup', up);
  });
})();


// ---- Void desktop connections (12-17, docs/references/v8-connections/connection-tabs-mockup.svg) ---------------
// One tab per connection. c1 is the desk's own (the chat and the prompt box); the others are driven by its model.
var CONN = { on: false, tabs: [], active: 'c1', next: 2 };   // var: read by updateSend before this line runs
function connTab(id) { return CONN.tabs.find(t => t.id === id); }
function connIsMain() { return CONN.active === 'c1'; }
function secondaryActive() { return !!(CONN && CONN.on && CONN.active !== 'c1'); }
function tabBusy() { return secondaryActive() ? !!(connTab(CONN.active) || {}).busy : S.busy; }
function stopTab() { if (secondaryActive()) bridge.conn_stop(CONN.active); else bridge.cancel(); }
function connEvent(ev) {
  if (ev.type === 'conn_mode') {
    CONN.on = !!ev.on;
    document.body.classList.toggle('conns', CONN.on);
    if (!CONN.on) return;
    if (!connTab('c1')) CONN.tabs.push({ id: 'c1', label: '', state: ev.locked ? 'new' : 'connected', path: '', data: null, items: [] });
    connRender();
  } else if (ev.type === 'conn_path') {
    const t = connTab(ev.id); if (!t) return;
    t.path = ev.path; t.error = '';
    connRender();
  } else if (ev.type === 'conn_state') {
    const t = connTab(ev.id); if (!t) return;
    Object.assign(t, { state: ev.state, error: ev.error || '' });
    if (ev.label) t.label = ev.label;
    if (ev.path) t.path = ev.path;
    if (ev.data) t.data = ev.data;
    if (ev.model) t.model = ev.model;
    if (ev.cwd) t.cwd = ev.cwd;
    if (ev.voice !== undefined) t.voice = ev.voice;
    if (ev.data && t.voice === undefined) t.voice = ev.data.voice || '';
    if (ev.id === CONN.active) tabFields();
    if (ev.error) toast(`${t.label || 'Connection'}: ${ev.error}`);
    connRender();
  } else if (ev.type === 'conn_closed') {
    if (ev.id === 'c1') {   // the first tab stays, as a <new connection>
      Object.assign(connTab('c1'), { state: 'new', label: '', data: null, error: '' });
      clearChat(); setApp('empty', true);
    } else {
      CONN.tabs = CONN.tabs.filter(t => t.id !== ev.id);
      if (CONN.active === ev.id) CONN.active = 'c1';
    }
    connRender();
  } else if (ev.type === 'conn_transcript') {
    const t = connTab(ev.id); if (!t) return;
    t.items = ev.items || []; t.busy = ev.busy;
    if (!t.busy) t.live = '';
    if (CONN.active === ev.id) { connRenderChat(); setApp('busy', tabBusy()); updateSend(); }
  } else if (ev.type === 'conn_chunk') {   // another tab's reply as it is written
    const t = connTab(ev.id); if (!t) return;
    t.live = (t.live || '') + ev.text;
    if (CONN.active === ev.id) connRenderChat();
  } else if (ev.type === 'conn_auto') {   // results of the first model's @@ lines go back to it as a message
    if (!connTab('c1') || connTab('c1').state !== 'connected') return;
    const go = () => { if (S.busy || !S.sessionId) return setTimeout(go, 400); sendMain(ev.text); };
    go();
  }
}
function connRender() {
  const bar = $('#connTabs'); bar.innerHTML = '';
  for (const t of CONN.tabs) {
    const b = el('div', 'conn-tab' + (t.id === CONN.active ? ' active' : ''));
    b.title = t.path || 'A new connection: choose its connect.json in Settings';
    b.innerHTML = `<svg viewBox="0 0 18 18"><path d="M2 4.5A1.5 1.5 0 0 1 3.5 3h3.086a1.5 1.5 0 0 1 1.06.44l1.415 1.414A.5.5 0 0 0 9.414 5H14.5A1.5 1.5 0 0 1 16 6.5v6a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 2 12.5v-8z"/></svg>
      <span class="conn-dot ${t.state}"></span><span class="conn-name"></span><span class="conn-x" title="Close this tab (ends its connection)">✕</span>`;
    b.querySelector('.conn-name').textContent = t.state === 'new' ? '<new connection>' : t.label;
    b.addEventListener('click', () => connActivate(t.id));
    b.querySelector('.conn-x').addEventListener('click', e => { e.stopPropagation(); connCloseTab(t); });
    bar.appendChild(b);
  }
  connApply();
}
function connActivate(id) {
  if (!connTab(id) || id === CONN.active) return connRender();
  if (V.speaking()) V.stop(false);     // the selected tab owns the speakers (and the mic: the prompt box sends to it)
  CONN.active = id;
  bridge.conn_active(id);
  connRender();
  const t = connTab(id);
  input.placeholder = id === 'c1' || !t.label ? placeholder() : `Ask ${t.label}`;
  setApp('busy', tabBusy()); updateSend();
  tabFields();
}
/* The prompt box's chips show the selected tab's own settings: host, folder, model, mode, thinking, voice. */
function hostOf(url) { try { const h = new URL(url).hostname; return ['127.0.0.1', 'localhost', '::1'].includes(h) ? 'This computer' : h; } catch (e) { return 'This computer'; } }
function tabFields() {
  const t = secondaryActive() ? connTab(CONN.active) : null;
  document.body.classList.toggle('tab-other', !!t);
  if (!t) {
    $('#hostName').textContent = 'This computer'; $('#hostChip').title = 'Tools run on this machine';
    showCwd(S.cwd || $('#cwd').textContent); renderPickers(); V.refreshName();
    return;
  }
  const url = (t.data || {}).llama_server_url || '';
  $('#hostName').textContent = hostOf(url); $('#hostChip').title = `${t.label}'s model runs on ${url || 'this machine'}`;
  const cwd = t.cwd || (t.data || {}).cwd || '';
  $('#dirName').textContent = String(cwd).replace(/\/+$/, '').split('/').pop() || '/';
  $('#dirChip').title = `${t.label}'s working folder: ${cwd} (click to change)`;
  $('#promptModelName').textContent = modelShort(t.model || '') || t.model || 'model';
  $('#modeName').textContent = 'Chat only';
  $('#thinkName').textContent = 'Thinking: set on the host';
  V.refreshName();
}
/* On a tab other than the first, the chips act for that tab (or say why they cannot). */
const tabOnly = (sel, fn) => $(sel).addEventListener('click', e => {
  if (!secondaryActive()) return;
  e.stopImmediatePropagation(); e.preventDefault(); fn(connTab(CONN.active));
}, true);
tabOnly('#dirChip', t => bridge.conn_folder(t.id));
tabOnly('#promptModelBtn', t => toast(`${t.label} uses the model loaded on ${hostOf((t.data || {}).llama_server_url)}: ${t.model || 'unknown'}`));
tabOnly('#thinkBtn', t => toast(`${t.label}'s thinking is set on its llama-server`));
tabOnly('#modeBtn', t => toast(`${t.label} chats only: tools that ask run on the first tab`));
tabOnly('#attachBtn', t => toast(`Files go with messages on the first tab only`));
function connCloseTab(t) {
  if (t.state === 'new') {   // nothing to end
    if (t.id === 'c1') return;
    CONN.tabs = CONN.tabs.filter(x => x !== t);
    if (CONN.active === t.id) CONN.active = 'c1';
    return connRender();
  }
  const what = t.id === 'c1' ? 'the first connection (the chat and its model)' : `the connection ${t.label}`;
  if (!confirm(`Close ${what}? Its back end stops.`)) return;
  bridge.conn_close(t.id);
}
// the page follows the active tab: locked, the first connection, or another one
function connApply() {
  if (!CONN.on) return;
  const t = connTab(CONN.active);
  const locked = !t || t.state !== 'connected';
  document.body.classList.toggle('locked', locked);
  document.body.classList.toggle('secondary', !locked && !connIsMain());
  // Settings > Connection, for the active tab
  $('#connPath').value = t ? t.path : '';
  const can = t && t.path && (t.state === 'new' || t.state === 'error');
  $('#connGo').disabled = !can;
  $('#connGo').textContent = t && t.state === 'connected' ? 'Connected' : t && t.state === 'connecting' ? 'Connecting…' : 'Connect';
  $('#connBrowse').disabled = !!t && t.state !== 'new' && t.state !== 'error';
  $('#connStateTag').textContent = t ? t.state : '';
  $('#connHint').textContent = t && t.error ? t.error
    : t && t.id !== 'c1' && connTab('c1').state !== 'connected' ? 'Connect the first tab first: its model is the one that talks to the others.'
    : 'Load a valid connection configuration profile to activate the dashboard.';
  $('#connHint').classList.toggle('err', !!(t && t.error));
  const data = $('#connData'); data.innerHTML = '';
  data.classList.toggle('hidden', !(t && t.data));
  if (t && t.data) {
    for (const [k, v] of Object.entries(t.data)) {
      const row = el('div', 'set-row');
      const key = el('span', 'set-key'); key.textContent = k;
      const val = el('span', 'set-val'); val.textContent = v === null ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v);
      row.append(key, val); data.append(row);
    }
    if (t.model) { const row = el('div', 'set-row'); row.innerHTML = '<span class="set-key">model</span><span class="set-val"></span>'; row.lastChild.textContent = t.model; data.append(row); }
  }
  $('#connViewTitle').textContent = t ? t.label : '';
  $('#connViewSub').textContent = t && !connIsMain() ? `${t.state}${t.model ? ' · ' + t.model : ''} · ${(t.data || {}).llama_server_url || ''}` : '';
  if (!locked && !connIsMain()) connRenderChat();
  let want = locked ? 'settings' : S.tab;
  if (!locked && t._justConnected) { t._justConnected = false; want = 'dashboard'; }   // just connected: to its chat
  selectTab(want);
}
function connRenderChat() {
  const t = connTab(CONN.active); const box = $('#connChat'); box.innerHTML = '';
  if (!t) return;
  if (!(t.items || []).length && !t.busy) box.appendChild(el('div', 'conn-msg note', `Nothing yet. Type below to talk to ${t.label}, or ask another tab to.`));
  const whoName = m => m.role === 'agent' ? t.label : m.who === 'user' || !m.who ? 'You' : m.who === 'dash' ? 'Dash (results)' : `From ${m.who}`;
  const msg = (m, text) => {
    const d = el('div', 'conn-msg ' + m.role + (m.who && m.who !== 'user' && m.role === 'user' ? ' relayed' : ''));
    if (m.role !== 'note') d.appendChild(el('span', 'who', whoName(m)));
    d.appendChild(document.createTextNode(text));
    box.appendChild(d);
  };
  for (const m of t.items || []) msg(m, String(m.text).replace(/^\[From [\w.\-]+\] /, ''));
  if (t.busy) t.live ? msg({ role: 'agent' }, t.live) : box.appendChild(el('div', 'conn-msg note', `${t.label} is answering…`));
  box.scrollTop = box.scrollHeight;
}
$('#connAdd').addEventListener('click', () => {
  const id = `c${CONN.next++}`;
  CONN.tabs.push({ id, label: '', state: 'new', path: '', data: null, items: [] });
  connActivate(id);
});
$('#connBrowse').addEventListener('click', () => bridge.conn_browse(CONN.active));
$('#connGo').addEventListener('click', () => {
  const t = connTab(CONN.active); if (!t || !t.path) return;
  t.state = 'connecting'; t.error = ''; t._justConnected = true;
  connRender();
  bridge.conn_connect(t.id, t.path);
});
