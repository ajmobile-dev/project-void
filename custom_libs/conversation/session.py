"""
ConversationSession: one conversation (design §3 quid 7E5A1C000010, §7).

  - The timeline: every utterance, reply, perception, document, tool call/result and notice, numbered by
    seq in commit order, persisted through IConversationStore, optionally indexed for memory search.
  - Two lanes that run at the same time (REQ-6): speaking (one reply at a time, barge-in, deadline) and
    perceiving (one camera/image description at a time; extra video is dropped, never queued).
  - Prompts are always built from the timeline (PromptAssembler) and trimmed by the gateway's budget.

Locking (design §7.3): self._lock guards in-memory state and the store write and is never held during
inference. The speaking lane is ownership by turn_id (self._speaker) under self._cv, so a turn can be
ended (interrupt, deadline, client gone) from any thread, and the lane is released at once.
"""

from __future__ import annotations

import json
import threading
import time

import numpy
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Optional

from .assembler import PromptAssembler
from .clean import without_event_lines
from .condense import CancelScope, Cancelled, Condenser
from .embeddings import MemoryIndexer
from .gateway import IInferenceGateway, IStreamHandle
from .media import audio_part, image_part, jpeg_frames
from .model import (ConversationError, EntryKind, EntryStatus, Modality, SessionConfig, SessionRecord,
                    TimelineEntry, embedded_traits, ev_committed, ev_error, ev_sentence, ev_started, ev_token,
                    new_id, with_traits)
from .revisit import asks_to_resume, was_said
from .store import IConversationStore

RECENT_WINDOW = 24          # entries this recent are assumed to be in the prompt; recall looks further back


@dataclass
class Turn:
    turn_id: str
    reply: TimelineEntry
    lane: str = "speech"
    handle: Optional[IStreamHandle] = None
    started_at: float = field(default_factory=time.time)
    emitted: str = ""                       # text generated so far
    end_status: Optional[EntryStatus] = None
    end_text: str = ""
    end_code: str = ""                      # error code when FAILED
    end_message: str = ""
    ended: threading.Event = field(default_factory=threading.Event)
    scope: CancelScope = field(default_factory=CancelScope)      # ends the turn's condensing
    meta: dict = field(default_factory=dict)                     # stored with the reply when the turn ends


class ConversationSession:
    def __init__(self, record: SessionRecord, store: IConversationStore, gateway: IInferenceGateway,
                 assembler: Optional[PromptAssembler] = None, indexer: Optional[MemoryIndexer] = None,
                 entries: Optional[list[TimelineEntry]] = None, seq_floor: int = 0,
                 clock: Callable[[], float] = time.time, condenser: Optional[Condenser] = None,
                 client_gone: Optional[Callable[[], bool]] = None):
        self.record = record
        self.session_id = record.session_id
        self.store, self.gateway = store, gateway
        self.assembler = assembler or PromptAssembler()
        self.indexer = indexer
        self.clock = clock
        self.condenser = condenser or (Condenser(gateway) if hasattr(gateway, "count_tokens") else None)
        self._persona_cache: tuple[str, str] = ("", "")       # (persona block, its condensed version)
        self._lock = threading.RLock()
        self._cv = threading.Condition(self._lock)
        self._entries: list[TimelineEntry] = sorted(entries or [], key=lambda e: e.seq)
        self._seq = max([seq_floor] + [e.seq for e in self._entries])
        self._speaker: Optional[str] = None          # turn_id that owns the speaking lane
        self._turns: dict[str, Turn] = {}
        self._ended_turns: dict[str, TimelineEntry] = {}
        self._offered: list[dict] = []               # interrupted speech in the latest prompt: what a reply may revisit
        self._watch: dict[str, list[dict]] = {}      # reply entry id -> what was offered to it (the last few replies)
        self._perceiving = False
        self._looking = False                        # the perception in flight is an image someone shared
        self._scopes: set[CancelScope] = set()       # condensing outside a speaking turn (tool requests)
        self._client_gone = client_gone
        self.closed = False
        self.last_used = clock()
        self.last_telemetry: dict = {}
        if indexer:
            for e in self._entries:
                indexer.submit(e)

    # =========================================================================
    # Timeline (all writes go through here, under the lock)
    # =========================================================================
    @property
    def config(self) -> SessionConfig:
        return self.record.config

    def _check_open(self):
        if self.closed:
            raise ConversationError("SessionClosed", self.session_id)

    def _made_by(self, media: bool = False) -> dict:
        """{"model": name} of the model answering now, for an entry's meta; {} if the gateway can't tell."""
        try:
            name = self.gateway.model_name(media) if hasattr(self.gateway, "model_name") else ""
        except Exception:
            name = ""
        return {"model": name} if name else {}

    def _append(self, entry: TimelineEntry) -> TimelineEntry:
        with self._lock:
            self._check_open()
            self._seq += 1
            entry.seq, entry.session_id = self._seq, self.session_id
            if entry.is_final:
                entry.committed_at = self.clock()      # the session's clock, not the record's creation time
            self.store.append(entry)
            self._entries.append(entry)
            self.last_used = self.clock()
        if self.indexer:
            self.indexer.submit(entry)
        return entry

    def _finalize(self, entry: TimelineEntry, status: EntryStatus, text: str, meta: Optional[dict] = None) -> bool:
        """PENDING -> final, once. Returns False if it was already final."""
        with self._lock:
            if entry.is_final:
                return False
            entry.status, entry.text, entry.committed_at = status, text, self.clock()
            if meta:
                entry.meta.update(meta)
            self.store.update_status(self.session_id, entry.entry_id, status, text, entry.committed_at, meta)
        if self.indexer:
            self.indexer.submit(entry)
        return True

    def add(self, kind, modality, actor: str, text: str, meta: Optional[dict] = None,
            observed_at: Optional[float] = None, turn_id: str = "") -> TimelineEntry:
        """Records anything the model should know about, without inference (contract add_event)."""
        e = TimelineEntry(session_id=self.session_id, kind=kind, modality=modality, actor=str(actor or "system"),
                          text=str(text or "").strip(), meta=dict(meta or {}), turn_id=turn_id,
                          observed_at=float(observed_at) if observed_at else self.clock())
        if e.kind is EntryKind.REPLY:
            raise ConversationError("InvalidArgument", "REPLY entries are written by turns, not add_event")
        return self._append(e)

    def _visible(self, upto_seq: Optional[int] = None) -> list[TimelineEntry]:
        """Rendered entries within the retention window, up to a seq (the turn's context snapshot)."""
        horizon = self.clock() - self.config.history_retention_s if self.config.history_retention_s > 0 else 0
        with self._lock:
            return [e for e in self._entries
                    if e.rendered and (upto_seq is None or e.seq <= upto_seq)
                    and (e.committed_at or e.observed_at) >= horizon]

    # =========================================================================
    # Prompt
    # =========================================================================
    def _recall(self, query: str, visible: list[TimelineEntry]) -> list[TimelineEntry]:
        k = int(self.config.recall_k)
        if not (self.indexer and k > 0 and query.strip()):
            return []
        recent = {e.entry_id for e in visible[-RECENT_WINDOW:]}
        upto = visible[-1].seq if visible else 0
        hits = self.indexer.recall(self.session_id, query, k, upto, recent, self.config.recall_min_score)
        by_id = {e.entry_id: e for e in visible}
        found = [by_id[i] for i, _ in hits if i in by_id]
        return sorted(found, key=lambda e: e.seq)

    def _memories(self, query: str, visible: list[TimelineEntry], cut_off: Optional[TimelineEntry] = None) -> list[str]:
        """Lines from the memory bank, when the broker has one (memory_bank.BankIndexer): other conversations,
        documents, and this one beyond its recent window."""
        k = int(self.config.recall_k)
        if not (hasattr(self.indexer, "recall_memories") and k > 0 and query.strip()):
            return []
        recent = {e.entry_id for e in visible[-RECENT_WINDOW:]}
        if cut_off is not None:
            recent.add("u:" + cut_off.entry_id)     # its unspoken rest is in the prompt already
        found = self.indexer.recall_memories(self.session_id, self.record.persona_id, query, k, recent,
                                             self.config.recall_min_score)
        if cut_off is None and asks_to_resume(query) and hasattr(self.indexer, "latest_unspoken"):
            latest = self.indexer.latest_unspoken(self.session_id, self.record.persona_id)
            if latest is not None and latest.id not in {m.id for m in found if m.source == "unspoken"}:
                found = [latest, *found]
        with self._lock:
            self._offered += [{"session_id": m.session_id, "entry_id": m.id, "unspoken": m.text}
                              for m in found if m.source == "unspoken"]
        return [m.prompt_line() for m in found]

    def _prompt_entries(self, upto_seq: int, cameras: int) -> list[TimelineEntry]:
        """The visible entries, with only the newest `cameras` video descriptions of each camera."""
        entries, seen, out = self._visible(upto_seq), {}, []
        for e in reversed(entries):
            if e.kind is EntryKind.PERCEPTION and e.modality is Modality.VIDEO:
                seen[e.actor] = seen.get(e.actor, 0) + 1
                if seen[e.actor] > cameras:
                    continue
            out.append(e)
        return out[::-1]

    def _prompt(self, upto_seq: int, new_lines: list[str], media: Optional[list[dict]], scene: Optional[dict],
                query: str, max_new_tokens: int, cameras: Optional[int] = None,
                scope: Optional[CancelScope] = None) -> tuple[list[dict], int]:
        visible = self._prompt_entries(upto_seq, int(self.config.camera_entries_in_prompt if cameras is None else cameras))
        recalled = self._recall(query, visible)
        # Only when asked for: with it always in view, E4B answered unrelated questions with it (1 of 18, 2026-11-30).
        cut_off = next((e for e in reversed(visible) if e.kind is EntryKind.REPLY and e.meta.get("unspoken")
                        and not e.meta.get("was_revisited") and e.status is EntryStatus.INTERRUPTED), None) \
            if asks_to_resume(query) else None
        if query.strip():
            with self._lock:
                self._offered = [{"session_id": self.session_id, "entry_id": cut_off.entry_id,
                                  "unspoken": cut_off.meta["unspoken"]}] if cut_off is not None else []
        memories = self._memories(query, visible, cut_off)
        messages = self.assembler.assemble(self.config, visible, new_lines, media, scene, recalled, memories,
                                           now=self.clock(), persona=self._persona_text(scope), cut_off=cut_off)
        budgeted, safe_max, telemetry = self.gateway.budget(messages, max_new_tokens)
        telemetry = dict(telemetry or {}, recalled=len(recalled) + len(memories))
        with self._lock:
            self.last_telemetry = telemetry
        return budgeted, safe_max

    def _persona_text(self, scope: Optional[CancelScope] = None) -> Optional[str]:
        """The persona block, condensed once (and cached) when it takes too much of the context."""
        frac = float(self.config.condense_persona_fraction)
        if not self.condenser or frac <= 0:
            return None
        block = self.assembler.persona_block(self.config)
        cached_block, cached = self._persona_cache
        if block == cached_block:
            return cached
        limit = int(self.gateway.context_tokens() * frac)
        text, info = block, {}
        if self.condenser.count(block) > limit:
            text, info = self.condenser.fit(block, int(limit * 0.8), mode="instructions", scope=scope)
        if info:
            print(f"[conversation] {self.session_id}: persona condensed {info['from_tokens']} -> {info['to_tokens']} tokens",
                  flush=True)
        self._persona_cache = (block, text)
        return text

    def _condense_input(self, entry: TimelineEntry, scope: CancelScope) -> dict:
        """A message too big for the context is streamlined for the prompt; the timeline keeps the original.
        Returns the meta that changed. Cancelled: the prompt gets a short cut instead, without the model."""
        frac = float(self.config.condense_input_fraction)
        if not self.condenser or frac <= 0 or not entry.text:
            return {}
        limit = int(self.gateway.context_tokens() * frac)
        if self.condenser.count(entry.text) <= limit:
            return {}
        try:
            text, info = self.condenser.fit(entry.text, int(limit * 0.8), mode="input", who=entry.actor, scope=scope)
        except Cancelled:
            meta = {"prompt_text": self.condenser.cut(entry.text, max(64, limit // 10)), "condense_cancelled": True}
            entry.meta.update(meta)
            raise
        meta = {"prompt_text": text, "condensed": info} if info else {}
        entry.meta.update(meta)
        return meta

    def _condense_entry(self, entry: TimelineEntry, scope: CancelScope) -> None:
        """_condense_input for an entry that is already in the timeline: what changed is stored too."""
        meta: dict = {}
        try:
            meta = self._condense_input(entry, scope)
        except Cancelled:
            meta = {k: entry.meta[k] for k in ("prompt_text", "condense_cancelled")}
            raise
        finally:
            if meta:
                with self._lock:
                    self.store.update_status(self.session_id, entry.entry_id, entry.status, entry.text,
                                             entry.committed_at, meta)

    def _sampling(self, options: dict, penalties: str = "chat") -> dict:
        return {"temperature": float(options.get("temperature", self.config.temperature)),
                "top_p": float(options.get("top_p", self.config.top_p)), "penalties": penalties}

    # =========================================================================
    # Speaking lane
    # =========================================================================
    def _take_lane(self, turn_id: str, wait_s: float):
        deadline = self.clock() + wait_s
        with self._cv:
            while self._speaker is not None:
                left = deadline - self.clock()
                if left <= 0 or self.closed:
                    raise ConversationError("SessionBusy" if not self.closed else "SessionClosed",
                                            f"another reply is in progress ({self._speaker})")
                self._cv.wait(min(left, 1.0))
            self._check_open()
            self._speaker = turn_id

    def _end_turn(self, turn: Turn, status: EntryStatus, text: str, code: str = "", message: str = "") -> TimelineEntry:
        """Ends a turn from any thread, once: finalizes the reply, releases the lane, stops generation."""
        with self._cv:
            first = turn.end_status is None
            if first:
                turn.end_status, turn.end_text, turn.end_code, turn.end_message = status, text, code, message
        if first:
            meta = {**turn.meta, **({"error": code} if code else {})}
            if status is EntryStatus.INTERRUPTED:
                meta = {**meta, "interrupted_at_char": len(text), **self._unspoken(without_event_lines(turn.emitted), text)}
            self._finalize(turn.reply, status, text, meta or None)
            self._note_revisits(turn.reply)
            turn.scope.cancel()
            if turn.handle is not None:
                turn.handle.cancel()
            with self._cv:
                if self._speaker == turn.turn_id:
                    self._speaker = None
                self._turns.pop(turn.turn_id, None)
                self._ended_turns[turn.turn_id] = turn.reply
                if len(self._ended_turns) > 64:
                    self._ended_turns.pop(next(iter(self._ended_turns)))
                self._cv.notify_all()
            turn.ended.set()
        return turn.reply

    def speak(self, input_entry: Optional[TimelineEntry], new_lines: list[str], media: Optional[list[dict]] = None,
              options: Optional[dict] = None, scene: Optional[dict] = None, query: str = "",
              condense: bool = False) -> Iterator[dict]:
        """One speaking turn. Yields TurnEvent dicts; always ends with turn_committed or error."""
        options = dict(options or {})
        turn_id = new_id()
        try:
            self._take_lane(turn_id, float(options.get("speech_wait_s", self.config.speech_wait_s)))
        except ConversationError as e:
            yield ev_error(turn_id, e.code, str(e))
            return

        turn: Optional[Turn] = None
        timer: Optional[threading.Timer] = None
        try:
            if input_entry is not None:
                input_entry.turn_id = turn_id
                self._append(input_entry)
            with self._lock:
                upto = self._seq
            reply = self._append(TimelineEntry(
                session_id=self.session_id, kind=EntryKind.REPLY, modality=Modality.TEXT,
                actor=self.config.assistant_name, status=EntryStatus.PENDING, turn_id=turn_id,
                context_upto_seq=upto, meta={"input_modality": input_entry.modality.value if input_entry else "NONE", **self._made_by()}))
            turn = Turn(turn_id=turn_id, reply=reply, scope=CancelScope(self._client_gone))
            with self._lock:
                self._turns[turn_id] = turn
            yield ev_started(turn_id, input_entry.entry_id if input_entry else "", reply.entry_id, upto)

            max_new = int(options.get("max_new_tokens", self.config.max_new_tokens))
            if condense and input_entry is not None:
                self._condense_entry(input_entry, turn.scope)
            if self._tools_on(input_entry, options) and self._tool_step(turn, new_lines, scene, query, max_new):
                with self._lock:                 # the tool's call and result belong in this prompt
                    upto = reply.context_upto_seq = self._seq
                turn.meta["context_upto_seq"] = upto
            if self._wait_for_image(turn):
                with self._lock:                 # what arrived meanwhile belongs in this prompt
                    upto = reply.context_upto_seq = self._seq
                turn.meta["context_upto_seq"] = upto
            if self._looking:
                new_lines = [*new_lines, "[notice] The image shared just now is still being looked at. You have not seen it yet."]
            messages, safe_max = self._prompt(upto, new_lines, media, scene, query, max_new, scope=turn.scope)
            self._watch_reply(reply)
            timeout = float(options.get("turn_timeout_s", self.config.turn_timeout_s))
            timer = threading.Timer(timeout, lambda: self._end_turn(
                turn, EntryStatus.FAILED, without_event_lines(turn.emitted).strip(), "InferenceFailed",
                f"no complete reply within turn_timeout_s ({timeout:g} s)"))
            timer.daemon = True
            timer.start()
            emit_tokens = bool(options.get("emit_tokens", False))
            index = 0
            proactive = bool(input_entry is not None and input_entry.meta.get("proactive"))     # may choose to say nothing
            for attempt in range(1 if proactive else 2):         # a reply that says nothing is asked for once more
                turn.handle = self.gateway.stream(messages, safe_max, "chat", self._sampling(options),
                                                  int(options.get("min_sentence_chars", self.config.min_sentence_chars)),
                                                  timeout)
                if turn.end_status is not None:
                    turn.handle.cancel()
                    break
                for kind, text in turn.handle:
                    if turn.end_status is not None:
                        break
                    if kind == "token":
                        turn.emitted += text
                        if emit_tokens:
                            yield ev_token(turn_id, text)
                    elif kind == "sentence" and (text := without_event_lines(text).strip()):
                        yield ev_sentence(turn_id, index, text)
                        index += 1
                reason = str(getattr(turn.handle, "finish_reason", "") or "")
                if reason:
                    turn.meta["finish_reason"] = reason
                if turn.end_status is not None or index or without_event_lines(turn.emitted).strip():
                    break
                turn.meta["empty_attempts"] = [*turn.meta.get("empty_attempts", []), {
                    "finish_reason": reason, "raw": turn.emitted[:500],
                    "reasoning": str(getattr(turn.handle, "reasoning", "") or "")[:500]}]
                print(f"[conversation] WARN {self.session_id}: empty reply, attempt {attempt + 1}, finish_reason={reason or '?'}",
                      flush=True)
                turn.emitted = ""
            if turn.end_status is None:
                self._end_turn(turn, EntryStatus.COMMITTED, without_event_lines(turn.emitted).strip())
        except Cancelled:                        # the turn ended, or its client left, while condensing
            if turn is not None:
                self._end_turn(turn, EntryStatus.INTERRUPTED, without_event_lines(turn.emitted).strip())
        except GeneratorExit:
            # The client stopped reading (closed the iterator): keep what was generated, as interrupted.
            if turn is not None:
                self._end_turn(turn, EntryStatus.INTERRUPTED, without_event_lines(turn.emitted).strip())
            raise
        except Exception as e:
            code = getattr(e, "code", "InferenceFailed")
            if turn is not None and turn.end_status is None:
                self._end_turn(turn, EntryStatus.FAILED, without_event_lines(turn.emitted).strip(), code, f"{type(e).__name__}: {e}")
            yield ev_error(turn_id, code, f"{type(e).__name__}: {e}")
            return
        finally:
            if timer is not None:
                timer.cancel()
            if turn is not None and turn.end_status is None:
                self._end_turn(turn, EntryStatus.FAILED, without_event_lines(turn.emitted).strip(), "InferenceFailed", "turn ended unexpectedly")
            with self._cv:                       # never leave the lane held by this turn
                if self._speaker == turn_id:
                    self._speaker = None
                    self._cv.notify_all()

        if turn.end_status is EntryStatus.FAILED:
            yield ev_error(turn_id, turn.end_code or "InferenceFailed", turn.end_message or "the reply failed")
        else:
            yield ev_committed(turn_id, turn.reply)

    def _wait_for_image(self, turn: Turn) -> bool:
        """A question about an image often comes before its description is ready. Waits for it, a few seconds at
        most; interrupting the turn ends the wait. True if there was something to wait for."""
        deadline = time.monotonic() + float(self.config.image_wait_s)
        with self._cv:
            if not self._looking:
                return False
            while self._looking and turn.end_status is None and (left := deadline - time.monotonic()) > 0:
                turn.scope.check()
                self._cv.wait(min(left, 0.5))
        turn.scope.check()
        return True

    def interrupt(self, turn_id: str, spoken_text: str) -> TimelineEntry:
        """Barge-in: keep only what was actually spoken. Idempotent. Also for a reply that is already finished
        (the model writes faster than anyone speaks), if it is the newest one."""
        with self._lock:
            turn = self._turns.get(turn_id)
            done = self._ended_turns.get(turn_id)
        if turn is None:
            if done is not None:
                return self._shorten(done, spoken_text)
            raise ConversationError("TurnNotFound", turn_id)
        return self._end_turn(turn, EntryStatus.INTERRUPTED, str(spoken_text or "").strip())

    # =========================================================================
    # Inputs that speak
    # =========================================================================
    def submit_text(self, text: str, speaker: str = "", options: Optional[dict] = None) -> Iterator[dict]:
        options = dict(options or {})
        modality = str(options.get("modality", "text")).lower()
        text = str(text or "").strip()
        if modality == "proactive" or not text:
            entry = TimelineEntry(session_id=self.session_id, kind=EntryKind.NOTICE, modality=Modality.SYSTEM,
                                  actor="system", text="Nobody asked anything. Speak first only if something is "
                                  "worth saying (someone arrived, something changed); keep it short.",
                                  meta={"proactive": True})
        else:
            entry = TimelineEntry(session_id=self.session_id, kind=EntryKind.UTTERANCE,
                                  modality=Modality.SPEECH if modality == "speech" else Modality.TEXT,
                                  actor=speaker or self.config.user_name, text=text,
                                  observed_at=float(options.get("observed_at") or self.clock()),
                                  # heard_by: the speech-to-text model that wrote these words down
                                  meta={"model": str(options["heard_by"])} if options.get("heard_by") else {})
        return self.speak(entry, [], None, options, options.get("scene"), query=text[:2000],
                          condense=entry.kind is EntryKind.UTTERANCE)

    @staticmethod
    def _unspoken(generated: str, spoken: str) -> dict:
        """{"generated", "unspoken"} for an interrupted reply's meta: everything the model wrote, and the part that
        was never said aloud. {} when all of it was, or when the spoken text isn't its beginning."""
        words, said = str(generated or "").split(), str(spoken or "").split()
        if len(said) >= len(words) or words[:len(said)] != said:
            return {}
        return {"generated": str(generated).strip(), "unspoken": " ".join(words[len(said):]), "was_revisited": False}

    def _watch_reply(self, reply: TimelineEntry) -> None:
        with self._lock:
            self._watch[reply.entry_id] = [dict(o) for o in self._offered]
            while len(self._watch) > 8:
                self._watch.pop(next(iter(self._watch)))

    def _note_revisits(self, reply: TimelineEntry) -> None:
        """Sets was_revisited on the interrupted speech this reply really says, by its words; and takes it back if the
        reply is itself cut before saying it. Never breaks a turn."""
        try:
            with self._lock:
                watched = list(self._watch.get(reply.entry_id, ()))
            for o in watched:
                said = reply.rendered and was_said(o["unspoken"], reply.text)
                if said == o.get("said", False):
                    continue
                o["said"] = said
                meta = {"was_revisited": said, "revisited_by": reply.entry_id if said else "",
                        "revisited_at": self.clock() if said else 0}
                with self._lock:
                    entry = next((e for e in self._entries if e.entry_id == o["entry_id"]), None)
                    if entry is not None:
                        entry.meta.update(meta)
                        self.store.update_status(self.session_id, entry.entry_id, entry.status, entry.text,
                                                 entry.committed_at, meta)
                if entry is None and hasattr(self.indexer, "mark_revisited"):
                    self.indexer.mark_revisited(o["session_id"], o["entry_id"], meta)
        except Exception as e:
            print(f"[conversation] WARN {self.session_id}: was_revisited not recorded: {type(e).__name__}: {e}", flush=True)

    def _shorten(self, reply: TimelineEntry, spoken_text: str) -> TimelineEntry:
        """Cuts a finished reply down to its beginning that was spoken. It can only get shorter, never be rewritten;
        meta keeps everything the model wrote ("generated") and the part never said aloud ("unspoken")."""
        spoken = str(spoken_text or "").split()
        with self._lock:
            newest = next((e for e in reversed(self._entries) if e.kind is EntryKind.REPLY), None)
            if newest is not reply or not reply.rendered:        # an older reply, erased, or failed
                return reply
            words = reply.text.split()
            if words[:len(spoken)] != spoken:
                if reply.status is EntryStatus.INTERRUPTED:     # cut before: that stands
                    return reply
                raise ConversationError("InvalidArgument", "spoken_text is not the beginning of the reply")
            if len(spoken) == len(words):
                return reply
            text = " ".join(spoken)
            meta = {"interrupted_at_char": len(text), **self._unspoken(reply.meta.get("generated", reply.text), text)}
            reply.status, reply.text = EntryStatus.INTERRUPTED, text
            reply.meta.update(meta)
            self.store.update_status(self.session_id, reply.entry_id, reply.status, text, reply.committed_at, meta)
        if hasattr(self.indexer, "amend"):
            self.indexer.amend(reply)
        self._note_revisits(reply)
        return reply

    def submit_audio(self, raw: bytes, sample_rate: int, dtype: str, shape, speaker: str = "",
                     options: Optional[dict] = None) -> Iterator[dict]:
        options = dict(options or {})
        if not self.gateway.supports("audio"):
            raise ConversationError("ModalityUnsupported", "the model has no audio input")
        part = audio_part(raw, sample_rate, dtype, shape)
        transcript = str(options.get("transcript") or "").strip()
        media, heard = [part], {}
        if not transcript and hasattr(self.gateway, "transcribe"):   # two models: the words go to the brain
            transcript, heard = str(self.gateway.transcribe(part)).strip(), self._made_by(True)
        if transcript and hasattr(self.gateway, "transcribe"):
            media = None
        entry = TimelineEntry(session_id=self.session_id, kind=EntryKind.UTTERANCE, modality=Modality.AUDIO,
                              actor=speaker or self.config.user_name, text=transcript or "[spoke; audio attached]",
                              meta={**heard, "sample_rate": int(sample_rate),
                                    "seconds": round(float(numpy.prod(tuple(shape))) / max(1, int(sample_rate)), 2)})
        return self.speak(entry, [], media, options, options.get("scene"), query=transcript)

    # =========================================================================
    # Tools inside spoken turns (SessionConfig.tools_in_turns)
    # =========================================================================
    def _tools_on(self, input_entry: Optional[TimelineEntry], options: dict) -> bool:
        """Typed or spoken words from a person, with tools switched on, and a gateway that can route."""
        mode = str(options.get("tools", self.config.tools_in_turns) or "off").lower()
        return (mode == "auto" and input_entry is not None and input_entry.kind is EntryKind.UTTERANCE
                and not input_entry.meta.get("proactive") and callable(getattr(self.gateway, "route_tool", None)))

    def _record_tool(self, fn: str, args: dict, result: Any, status: str, turn_id: str) -> list[TimelineEntry]:
        """TOOL_CALL and TOOL_RESULT on the timeline (the prompt shows both to the model)."""
        body = result if isinstance(result, str) else json.dumps(result, default=str)
        keep = int(self.config.tool_result_chars)
        return [
            self._append(TimelineEntry(
                session_id=self.session_id, kind=EntryKind.TOOL_CALL, modality=Modality.TOOL,
                actor=f"tool:{fn}", text=f"Executed `{fn}({json.dumps(args, default=str)})`.",
                turn_id=turn_id, meta={"function": fn, "arguments": args, **self._made_by()})),
            self._append(TimelineEntry(
                session_id=self.session_id, kind=EntryKind.TOOL_RESULT, modality=Modality.TOOL,
                actor=f"tool:{fn}", text=body[:keep], turn_id=turn_id,
                meta={"function": fn, "status": status or "success", "truncated": len(body) > keep})),
        ]

    def _tool_step(self, turn: "Turn", new_lines: list[str], scene: Optional[dict], query: str, max_new: int) -> bool:
        """Routes the turn once. True when a tool ran (its call and result are on the timeline). Any failure only
        costs the tool: the spoken reply goes ahead without it."""
        with self._lock:
            upto = self._seq
        t0 = time.monotonic()
        try:
            messages, safe_max = self._prompt(upto, new_lines, None, scene, query, max_new, scope=turn.scope)
            result = self.gateway.route_tool(messages, safe_max) or {}
        except Cancelled:
            raise
        except Exception as e:
            turn.meta["tool_step"] = {"error": f"{type(e).__name__}: {e}"[:300], "seconds": round(time.monotonic() - t0, 2)}
            print(f"[conversation] WARN {self.session_id}: tool routing failed, replying without a tool: {e}", flush=True)
            return False
        fn = result.get("function_name")
        called = bool(result.get("called") and fn and fn != "none")
        turn.meta["tool_step"] = {"called": called, "function": fn if called else None,
                                  "seconds": round(time.monotonic() - t0, 2)}
        if called:
            self._record_tool(fn, result.get("arguments") or {}, result.get("result"), result.get("status", "success"),
                              turn.turn_id)
        return called

    def submit_tool_request(self, text: str, speaker: str = "", options: Optional[dict] = None) -> dict:
        """The existing tool router, with this session's history. Records UTTERANCE, TOOL_CALL, TOOL_RESULT, REPLY."""
        options = dict(options or {})
        turn_id = new_id()
        self._take_lane(turn_id, float(options.get("speech_wait_s", self.config.speech_wait_s)))
        scope = CancelScope(self._client_gone)
        with self._lock:
            self._scopes.add(scope)
        try:
            utt = TimelineEntry(session_id=self.session_id, kind=EntryKind.UTTERANCE, modality=Modality.TEXT,
                                actor=speaker or self.config.user_name, text=str(text or "").strip(), turn_id=turn_id)
            self._condense_input(utt, scope)
            utt = self._append(utt)
            max_new = int(options.get("max_new_tokens", self.config.max_new_tokens))
            messages, safe_max = self._prompt(utt.seq, [], None, options.get("scene"), utt.text, max_new, scope=scope)
            result = self.gateway.tool_call(messages, safe_max)
            entries = [utt]
            fn = result.get("function_name")
            if result.get("called") and fn:
                entries += self._record_tool(fn, result.get("arguments") or {}, result.get("result"),
                                             result.get("status", "success"), turn_id)
            response = without_event_lines(str(result.get("response") or "")).strip()
            entries.append(self._append(TimelineEntry(
                session_id=self.session_id, kind=EntryKind.REPLY, modality=Modality.TEXT,
                actor=self.config.assistant_name, text=response, turn_id=turn_id, context_upto_seq=utt.seq,
                meta=self._made_by(),
                status=EntryStatus.COMMITTED if response else EntryStatus.FAILED)))
            self._watch_reply(entries[-1])
            self._note_revisits(entries[-1])
            return {"turn_id": turn_id, "entries": [e.to_dict() for e in entries], "response": response}
        except Cancelled:
            raise ConversationError("SessionClosed", f"{self.session_id}: the tool request was stopped while condensing")
        finally:
            with self._cv:
                self._scopes.discard(scope)
                if self._speaker == turn_id:
                    self._speaker = None
                    self._cv.notify_all()

    # =========================================================================
    # Perceiving lane (never blocks speech; extra camera input is dropped, not queued)
    # =========================================================================
    def _perceive(self, new_lines: list[str], media: list[dict], scene: Optional[dict], options: dict,
                  make_entry: Callable[[str], Optional[TimelineEntry]], cameras: Optional[int] = None,
                  arrived: str = "", who: str = "", wait_s: float = 0.0) -> tuple[Optional[TimelineEntry], bool]:
        """(entry or None, ran). ran is False when another perception was in flight (the input is dropped).
        arrived: an image someone shared; this goes into the timeline at once, and replies wait for its description.
        wait_s: wait this long for a perception in flight instead of dropping (camera frames: 0, they keep coming;
        a document summary waits, or a PDF dropped while a picture was being described got no summary)."""
        with self._cv:
            self._check_open()
            if self._perceiving and wait_s > 0:
                self._cv.wait_for(lambda: not self._perceiving, timeout=wait_s)
            if self._perceiving:
                return None, False
            self._perceiving, self._looking = True, bool(arrived)
            upto = self._seq
        try:
            if arrived:
                self.add(EntryKind.NOTICE, Modality.IMAGE, who, arrived)
            max_new = int(options.get("max_new_tokens", 160))
            messages, safe_max = self._prompt(upto, new_lines, media, scene, "", max_new, cameras)
            text = self.gateway.complete(messages, safe_max, "vision", self._sampling(
                {"temperature": options.get("temperature", 0.2), **options}, penalties="media"),
                float(options.get("turn_timeout_s", self.config.turn_timeout_s)))
            text = without_event_lines(text or "").strip()
            if not text:
                return None, True
            entry = make_entry(text)
            if entry is not None:
                entry.meta.update(self._made_by(bool(media)))
            return (self._append(entry) if entry is not None else None), True
        finally:
            with self._cv:
                self._perceiving = self._looking = False
                self._cv.notify_all()

    def _frame_cap(self, wanted: int) -> int:
        """budget() charges a fixed estimate per image. Too many frames would drop the whole history and
        leave 16 tokens for the answer (8 frames on an 8,192 context), so frames get a share of the context."""
        if not hasattr(self.gateway, "image_tokens"):
            return max(1, wanted)
        media_ctx = getattr(self.gateway, "media_context_tokens", self.gateway.context_tokens)
        room = int(media_ctx() * float(self.config.media_context_fraction))
        return max(1, min(wanted, room // max(1, self.gateway.image_tokens())))

    def _ignorable(self, text: str) -> bool:
        t = text.lower().strip(" \t\n.!\"'*`[]()")
        return any(t == p or (p in t and len(t) <= len(p) + 12) for p in
                   (str(x).lower() for x in self.config.perception_ignore))

    def submit_video(self, motion_jpeg: bytes, scene: Optional[dict] = None, options: Optional[dict] = None) -> dict:
        options = dict(options or {})
        if not self.gateway.supports("vision"):
            raise ConversationError("ModalityUnsupported", "the model has no vision input")
        frames = jpeg_frames(motion_jpeg, self._frame_cap(int(options.get("max_frames", self.config.max_video_frames))))
        media = [image_part(f, "jpeg") for f in frames]
        prompt = str(options.get("prompt") or self.config.perception_prompt)
        lines = [f"[camera] {len(frames)} frames from the camera, in order, oldest first.", prompt]
        source = str(options.get("source", "camera"))
        entry, ran = self._perceive(lines, media, scene, options, lambda text: None if self._ignorable(text) else
            TimelineEntry(session_id=self.session_id, kind=EntryKind.PERCEPTION, modality=Modality.VIDEO, actor=source,
                          text=text, meta={"frames": len(frames), "scene": scene or {}}),
            cameras=0)         # a clip is described on its own, so an old description can't be repeated
        # speak: a hint for the client that something changed enough to talk about. Today that is the
        # client's own scene["arrived"]; a perception filter (Steve's PresenceTracker) plugs in here.
        speak = bool(entry and scene and scene.get("arrived"))
        return {"dropped": not ran, "entry": entry.to_dict() if entry else None, "speak": speak}

    def submit_image(self, image: bytes, prompt: str = "", speaker: str = "", options: Optional[dict] = None) -> dict:
        options = dict(options or {})
        if not self.gateway.supports("vision"):
            raise ConversationError("ModalityUnsupported", "the model has no vision input")
        who = speaker or self.config.user_name
        prompt = str(prompt or "Describe this image.").strip()
        lines = [f"[{who} shared an image] {prompt}"]
        part = image_part(image)                 # refuses what isn't an image
        try:
            entry, ran = self._perceive(lines, [part], options.get("scene"), options, lambda text: TimelineEntry(
                session_id=self.session_id, kind=EntryKind.PERCEPTION, modality=Modality.IMAGE, actor="image",
                text=f"{who} shared an image ({prompt}): {text}", meta={"prompt": prompt, "shared_by": who}),
                arrived=f"{who} shared an image.", who=who)
        except Exception:
            if not self.closed:
                self._unseen(who)
            raise
        if not ran:
            raise ConversationError("SessionBusy", "a camera or image description is already running")
        if entry is None:
            self._unseen(who)
            raise ConversationError("InferenceFailed", "the model returned no description")
        if hasattr(self.indexer, "remember_image"):
            self.indexer.remember_image(image, entry)
        return {"entry": entry.to_dict()}

    def _unseen(self, who: str) -> None:
        self.add(EntryKind.NOTICE, Modality.IMAGE, who, f"The image {who} shared could not be looked at.")

    def submit_document(self, filename: str, text: str, speaker: str = "", options: Optional[dict] = None) -> dict:
        options = dict(options or {})
        who = speaker or self.config.user_name
        bank = self.gateway.add_document(filename, text)
        if not bank.get("accepted"):
            if hasattr(self.indexer, "remember_document"):      # too big to hold whole: searchable in long-term memory
                entry = self.add(EntryKind.DOCUMENT, Modality.DOCUMENT, who, f"{who} shared {filename}, too big to read at once; "
                                 "the parts that matter are recalled from long-term memory.", {"filename": filename})
                self.indexer.remember_document(filename, text, who, self.session_id)
                return {"accepted": False, "remembered": True, "file_tokens": int(bank.get("file_tokens", 0)),
                        "entry": entry.to_dict(), "summary_entry": None,
                        "message": f"{filename} is too big to read at once; it is kept in long-term memory, searchable."}
            return {"accepted": False, "file_tokens": int(bank.get("file_tokens", 0)), "entry": None,
                    "summary_entry": None, "message": bank.get("message", "")}
        entry = self.add(EntryKind.DOCUMENT, Modality.DOCUMENT, who,
                         f"{who} shared {filename} ({int(bank.get('file_tokens', 0)):,} tokens, in the Context Bank).",
                         {"filename": filename, "file_tokens": int(bank.get("file_tokens", 0))})
        if hasattr(self.indexer, "remember_document"):
            self.indexer.remember_document(filename, text, who, self.session_id)
        summary = None
        if options.get("summarize"):
            summary, _ = self._perceive([f"Summarize {filename} from the Context Bank in three sentences."], [], None,
                                     options, lambda t: TimelineEntry(
                                         session_id=self.session_id, kind=EntryKind.PERCEPTION,
                                         modality=Modality.DOCUMENT, actor="document", text=f"Summary of {filename}: {t}",
                                         meta={"filename": filename}),
                                     wait_s=float(options.get("turn_timeout_s", self.config.turn_timeout_s)))
        return {"accepted": True, "file_tokens": int(bank.get("file_tokens", 0)), "entry": entry.to_dict(),
                "summary_entry": summary.to_dict() if summary else None, "message": bank.get("message", "")}

    # =========================================================================
    # Configuration, reading, lifecycle
    # =========================================================================
    def update_config(self, overrides: Optional[dict]) -> bool:
        """Applies client settings (contract: open_session options) to a live session. True if anything changed."""
        with self._lock:
            new = self.config.merged(overrides)
            new.persona_id, new.client_id = self.record.persona_id, self.record.client_id
            if new == self.config:
                return False
            self.record.config = new
            self.store.update_config(self.session_id, new)
            return True

    def set_traits(self, traits: dict) -> TimelineEntry:
        """The persona's trait values changed. The persona JSON is the source of truth, so the values are
        updated inside it (one set of numbers in the prompt), and a notice tells the model what moved."""
        traits = {str(k): v for k, v in dict(traits or {}).items()}
        with self._lock:
            self._check_open()
            current = embedded_traits(self.config.instructions)
            old = dict(current if current is not None else self.config.traits)
            if current is not None:
                self.config.instructions, self.config.traits = with_traits(self.config.instructions, traits), {}
            else:
                self.config.traits = traits
            self.store.update_config(self.session_id, self.config)
            moved = [f"{k} {old[k]} -> {v}" if k in old else f"{k} {v}" for k, v in traits.items() if old.get(k) != v]
            moved += [f"{k} removed" for k in old if k not in traits]
            return self.add(EntryKind.NOTICE, Modality.SYSTEM, "system",
                            "Your personality trait values just changed: " + (", ".join(moved) or "none") +
                            ". Reflect this shift naturally.", {"traits": traits})

    def set_instructions(self, instructions: Any) -> TimelineEntry:
        """The persona file changed: replaces the whole persona from the next inference on."""
        with self._lock:
            self._check_open()
            self.config.instructions, self.config.traits = instructions, {}
            self.store.update_config(self.session_id, self.config)
            return self.add(EntryKind.NOTICE, Modality.SYSTEM, "system",
                            "Your persona instructions were updated. Follow the current version.")

    def set_facts(self, facts: list) -> TimelineEntry:
        facts = [str(f).strip() for f in (facts or []) if str(f).strip()]
        with self._lock:
            self.config.facts = facts
            self.store.update_config(self.session_id, self.config)
        return self.add(EntryKind.NOTICE, Modality.SYSTEM, "system", f"Standing facts updated ({len(facts)}).",
                        {"facts": facts})

    def history(self, since_seq: int = 0, limit: int = 200) -> list[dict]:
        horizon = self.clock() - self.config.history_retention_s if self.config.history_retention_s > 0 else 0
        with self._lock:
            rows = [e for e in self._entries if e.seq > since_seq and (e.committed_at or e.observed_at) >= horizon]
        return [e.to_dict() for e in rows[: max(0, int(limit))]]

    def apply_retention(self) -> int:
        """Moves entries older than history_retention_s to the archive (contract §4.4)."""
        if self.config.history_retention_s <= 0:
            return 0
        before = self.clock() - self.config.history_retention_s
        with self._lock:
            n = self.store.archive_before(self.session_id, before)
            if n:
                self._entries = [e for e in self._entries if not (e.is_final and e.committed_at < before)]
        return n

    def clear(self) -> int:
        with self._lock:
            n = self.store.clear(self.session_id)
            self._entries = [e for e in self._entries if not e.is_final]
        if self.indexer:
            self.indexer.index.drop_session(self.session_id)
        return n

    def status(self) -> dict:
        with self._lock:
            return {"session_id": self.session_id, "state": "closed" if self.closed else "active",
                    "persona_id": self.record.persona_id, "client_id": self.record.client_id,
                    "last_seq": self._seq, "entries": len(self._entries),
                    "inflight_turns": list(self._turns), "speaking": self._speaker, "perceiving": self._perceiving,
                    "token_telemetry": dict(self.last_telemetry), "last_used": self.last_used}

    def last_seq(self) -> int:
        with self._lock:
            return self._seq

    def close(self) -> None:
        with self._lock:
            turns, scopes = list(self._turns.values()), list(self._scopes)
        for scope in scopes:
            scope.cancel()
        for t in turns:
            self._end_turn(t, EntryStatus.INTERRUPTED, without_event_lines(t.emitted).strip())
        with self._cv:
            self.closed = True
            self.record.closed_at = self.clock()
            self.store.close_session(self.session_id, self.record.closed_at)
            self._cv.notify_all()
