"""
Data types for the conversation framework (design: docs/architecture/2026-11-25-conversation-session.md, §3, §6).

Everything here is plain data: no Pyro5, HTTP or UI imports. Each record has to_dict() / from_dict()
with only str, int, float, bool, list, dict and None, so the same shape goes over Pyro5, into the JSONL
store, and later into PostgreSQL (custom_libs/conversation/schema.sql maps every field to a column).
"""

from __future__ import annotations

import copy
import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from enum import Enum
from typing import Any, Optional


def new_id() -> str:
    return uuid.uuid4().hex


# =============================================================================
# Enumerations (stored by name; the names are part of the wire and storage format)
# =============================================================================

class EntryKind(str, Enum):
    UTTERANCE = "UTTERANCE"      # someone said or typed something
    REPLY = "REPLY"              # the assistant's answer
    PERCEPTION = "PERCEPTION"    # what the model saw or heard (camera, image, audio scene)
    DOCUMENT = "DOCUMENT"        # a file was shared (its body lives in the Context Bank)
    TOOL_CALL = "TOOL_CALL"      # a function was called
    TOOL_RESULT = "TOOL_RESULT"  # what the function returned
    NOTICE = "NOTICE"            # a system or user event the model should know about


class Modality(str, Enum):
    TEXT = "TEXT"
    SPEECH = "SPEECH"
    VIDEO = "VIDEO"
    IMAGE = "IMAGE"
    AUDIO = "AUDIO"
    DOCUMENT = "DOCUMENT"
    TOOL = "TOOL"
    SYSTEM = "SYSTEM"


class EntryStatus(str, Enum):
    PENDING = "PENDING"          # a reply being generated
    COMMITTED = "COMMITTED"
    INTERRUPTED = "INTERRUPTED"  # barge-in: only what was spoken is kept
    FAILED = "FAILED"            # never shown to the model (contract D4)


RENDERED_STATUSES = (EntryStatus.COMMITTED, EntryStatus.INTERRUPTED)


def _enum(cls, value):
    if isinstance(value, cls):
        return value
    try:
        return cls(str(value).upper())
    except ValueError:
        raise ConversationError("ModalityUnsupported" if cls is Modality else "InvalidArgument",
                                f"unknown {cls.__name__} {value!r}") from None


# =============================================================================
# Errors: RuntimeError whose message starts with a bracketed code (contract §3.7)
# =============================================================================

class ConversationError(RuntimeError):
    """Raised as RuntimeError("[Code] message") so the code survives Pyro5 serialization."""

    def __init__(self, code: str, message: str = ""):
        self.code = code
        super().__init__(f"[{code}] {message}".rstrip())


# =============================================================================
# TimelineEntry (contract §3.6; table chat_history)
# =============================================================================

@dataclass
class TimelineEntry:
    session_id: str
    kind: EntryKind
    modality: Modality
    actor: str
    text: str = ""
    status: EntryStatus = EntryStatus.COMMITTED
    entry_id: str = field(default_factory=new_id)
    seq: int = 0                      # assigned by the session under its lock; strictly increasing
    observed_at: float = field(default_factory=time.time)
    committed_at: float = 0.0         # set when the status becomes final
    turn_id: str = ""
    context_upto_seq: int = 0         # REPLY only: last seq included in its prompt
    token_count: int = 0              # 0 = unknown
    meta: dict = field(default_factory=dict)

    def __post_init__(self):
        self.kind = _enum(EntryKind, self.kind)
        self.modality = _enum(Modality, self.modality)
        self.status = _enum(EntryStatus, self.status)
        self.text = "" if self.text is None else str(self.text)
        self.meta = dict(self.meta or {})
        if self.status is not EntryStatus.PENDING and not self.committed_at:
            self.committed_at = time.time()

    @property
    def is_final(self) -> bool:
        return self.status is not EntryStatus.PENDING

    @property
    def rendered(self) -> bool:
        """Only COMMITTED and INTERRUPTED entries ever reach a prompt."""
        return self.status in RENDERED_STATUSES

    def to_dict(self) -> dict:
        d = asdict(self)
        d["kind"], d["modality"], d["status"] = self.kind.value, self.modality.value, self.status.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "TimelineEntry":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in known})


# =============================================================================
# SessionConfig (table chat_sessions.config, jsonb)
# =============================================================================

@dataclass
class SessionConfig:
    persona_id: str = "default"
    client_id: str = "default"
    assistant_name: str = "Assistant"
    user_name: str = "User"
    # The persona block (message 1). Must not contain timestamps: it is the prompt-cache prefix.
    instructions: Any = ""            # str, or a dict/list rendered as JSON (e.g. a persona JSON file)
    facts: list = field(default_factory=list)       # standing facts the model should always know
    traits: dict = field(default_factory=dict)      # personality sliders, e.g. {"openness": 70}
    # Generation defaults (per-call options override them)
    max_new_tokens: int = 256
    timezone: str = ""                              # the person's IANA zone, e.g. "America/New_York"; blank =
                                                    # VOID_TIMEZONE, then the broker host's own zone (void_time)
    temperature: float = 0.7
    top_p: float = 0.95
    min_sentence_chars: int = 18
    # Lanes, deadlines, lifetime
    speech_wait_s: float = 30.0
    turn_timeout_s: float = 120.0
    idle_timeout_s: float = 3600.0                  # unload from memory after this long without calls
    history_retention_s: float = 43200.0            # contract D2: 12 hours, then out of prompts and get_history
    # Media
    media_history_frames: int = 0                   # raw frames kept in history (0 = text descriptions only)
    max_video_frames: int = 8
    perception_prompt: str = (
        "Describe briefly what you see in these camera frames, in order, oldest first: who is there and "
        "what they are doing. One or two sentences."
    )
    # A clip arrives every few seconds. All descriptions are stored, but only the newest few per camera go into
    # the prompt, so they can't push the dialogue out. (Asking the model whether anything changed does not
    # work: E4B answered "no change" to a red circle becoming a blue square, 3 of 3, 2026-11-29.)
    camera_entries_in_prompt: int = 3
    # Descriptions that are just one of these are not recorded.
    perception_ignore: list = field(default_factory=lambda: ["no change", "no output generated"])
    image_wait_s: float = 4.0                       # a reply waits at most this long for an image being described
    media_context_fraction: float = 0.5             # camera frames may take at most this share of the context
    # Oversized text is streamlined by the model, map-reduce (condense.py). Fractions of the context; 0 = off.
    condense_input_fraction: float = 0.5        # a new message bigger than this is condensed for the prompt
    condense_persona_fraction: float = 0.35     # instructions bigger than this are condensed once, then cached
    # Tools inside spoken turns: "off", or "auto" = route every typed or spoken turn through the tool router
    # (function_inference, ai_function_lib) first; a tool's call and result go on the timeline before the reply.
    # Off by default: on a small CPU model the routing pass costs seconds per turn. Per call: options["tools"].
    tools_in_turns: str = "off"
    tool_result_chars: int = 4000                   # what a tool returned, kept on the timeline (and so in the prompt)
    # Memory search (needs an embedder on the broker; 0 = off)
    recall_k: int = 0                               # entries recalled from outside the prompt window
    recall_min_score: float = 0.35

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> "SessionConfig":
        d = dict(d or {})
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in known})

    def merged(self, overrides: Optional[dict]) -> "SessionConfig":
        """A copy with per-session overrides applied (unknown keys are ignored)."""
        d = self.to_dict()
        for k, v in (overrides or {}).items():
            if k in d and v is not None:
                d[k] = v
        return SessionConfig.from_dict(d)


def embedded_traits(instructions: Any) -> Optional[dict]:
    """The persona's own trait values: the first nested dict called "traits" in its JSON
    (personality.adopt.traits in the project's personas), or None. Not a copy."""
    if isinstance(instructions, dict):
        if isinstance(instructions.get("traits"), dict):
            return instructions["traits"]
        for v in instructions.values():
            found = embedded_traits(v)
            if found is not None:
                return found
    return None


def with_traits(instructions: Any, traits: dict) -> Any:
    """A copy of the persona with its own trait values replaced."""
    out = copy.deepcopy(instructions)
    target = embedded_traits(out)
    if target is not None:
        target.clear()
        target.update(traits)
    return out


# =============================================================================
# SessionRecord (table chat_sessions)
# =============================================================================

@dataclass
class SessionRecord:
    session_id: str
    persona_id: str
    client_id: str
    config: SessionConfig
    created_at: float = field(default_factory=time.time)
    closed_at: float = 0.0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["config"] = self.config.to_dict()
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "SessionRecord":
        return cls(
            session_id=d["session_id"], persona_id=d.get("persona_id", "default"),
            client_id=d.get("client_id", "default"), config=SessionConfig.from_dict(d.get("config")),
            created_at=float(d.get("created_at") or time.time()), closed_at=float(d.get("closed_at") or 0.0),
        )


# =============================================================================
# TurnEvent (contract §3.5): items yielded by submit_text / submit_audio
# =============================================================================

def ev_started(turn_id, input_entry_id, reply_entry_id, context_upto_seq) -> dict:
    return {"type": "turn_started", "turn_id": turn_id, "input_entry_id": input_entry_id,
            "reply_entry_id": reply_entry_id, "context_upto_seq": context_upto_seq}


def ev_token(turn_id, text) -> dict:
    return {"type": "token", "turn_id": turn_id, "text": text}


def ev_sentence(turn_id, index, text) -> dict:
    return {"type": "sentence", "turn_id": turn_id, "index": index, "text": text}


def ev_committed(turn_id, entry: TimelineEntry) -> dict:
    return {"type": "turn_committed", "turn_id": turn_id, "entry_id": entry.entry_id,
            "status": entry.status.value, "text": entry.text}


def ev_error(turn_id, code, message) -> dict:
    return {"type": "error", "turn_id": turn_id, "code": code, "message": message}
