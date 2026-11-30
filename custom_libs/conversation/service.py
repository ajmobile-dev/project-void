"""
ConversationService: the Pyro5 face of the conversation framework (contract docs/contracts/backend-contract.md §3,
objectId "conversation", registered by bin/gemma-server.start in the same daemon as Gemma4Server).

With client.py, the only modules in this package that import Pyro5. Every method takes and returns serpent-safe values,
unwraps Pyro5 bytes, and raises errors as plain RuntimeError("[Code] message"), so clients can match the
code (contract §3.7) and Pyro5 can always serialize them.

create_service() is the composition root: store + gateway + persona configs + optional memory search.
"""

from __future__ import annotations

import functools
import inspect
import json
import os
import select
import socket
from pathlib import Path
from typing import Any, Optional

import Pyro5.api

from .assembler import PromptAssembler
from .embeddings import HttpEmbedder, InMemoryVectorIndex, MemoryIndexer
from .gateway import GemmaGateway
from .media import unwrap_bytes
from .model import ConversationError, EntryKind, Modality, SessionConfig
from .registry import SessionRegistry
from .store import IConversationStore, JsonlConversationStore


def client_gone() -> bool:
    """True when the client of the Pyro5 call running on this thread has closed its connection. Looks at the
    socket without reading from it; a client that waits for an answer sends nothing. False when unsure."""
    sock = getattr(getattr(Pyro5.api.current_context, "client", None), "sock", None)
    if sock is None:
        return False
    try:
        if sock.fileno() < 0:
            return True
        poller = select.poll()
        poller.register(sock, select.POLLIN)
        return bool(poller.poll(0)) and sock.recv(1, socket.MSG_PEEK) == b""
    except (ConnectionError, BrokenPipeError):
        return True
    except (OSError, ValueError):
        return False


def _as_runtime_error(e: Exception) -> RuntimeError:
    if isinstance(e, ConversationError):
        return RuntimeError(str(e))
    if isinstance(e, RuntimeError) and str(e).startswith("["):
        return RuntimeError(str(e))
    code = "InvalidArgument" if isinstance(e, (ValueError, TypeError, KeyError)) else "InferenceFailed"
    return RuntimeError(f"[{code}] {type(e).__name__}: {e}")


def _boundary(func):
    """Pyro5-safe errors for a service method (and for the iterator it returns)."""
    def wrap_iter(it):
        try:
            yield from it
        except GeneratorExit:
            raise
        except Exception as e:
            raise _as_runtime_error(e) from e

    @functools.wraps(func)
    def wrapper(*a, **kw):
        try:
            result = func(*a, **kw)
        except Exception as e:
            raise _as_runtime_error(e) from e
        return wrap_iter(result) if inspect.isgenerator(result) else result
    return wrapper


def _bounded(cls):
    for name, attr in list(vars(cls).items()):
        if not name.startswith("_") and inspect.isfunction(attr):
            setattr(cls, name, _boundary(attr))
    return cls


@Pyro5.api.expose
@_bounded
class ConversationService:
    def __init__(self, registry: SessionRegistry):
        self._registry = registry

    # --- lifecycle -------------------------------------------------------------
    def open_session(self, persona_id: str = "default", client_id: str = "default", options: dict = None) -> dict:
        session, resumed = self._registry.open(persona_id, client_id, options)
        return {"session_id": session.session_id, "resumed": resumed, "last_seq": session.last_seq()}

    def resume_session(self, session_id: str) -> dict:
        s = self._registry.get(session_id)
        return {"session_id": s.session_id, "resumed": True, "last_seq": s.last_seq(), "status": s.status()}

    def get_session_status(self, session_id: str) -> dict:
        return self._registry.get(session_id).status()

    def clear_session(self, session_id: str) -> dict:
        return {"cleared": self._registry.get(session_id).clear()}

    def close_session(self, session_id: str) -> dict:
        self._registry.close(session_id)
        return {"closed": True}

    def list_sessions(self) -> list:
        """Loaded sessions (admin/debugging)."""
        return [s.status() for s in self._registry.loaded()]

    # --- inputs that speak (iterators of TurnEvent dicts) ------------------------
    def submit_text(self, session_id: str, text: str, speaker: str = "", options: dict = None):
        return self._registry.get(session_id).submit_text(text, speaker, options)

    def submit_audio(self, session_id: str, audio, sample_rate: int, dtype: str, shape: list,
                     speaker: str = "", options: dict = None):
        return self._registry.get(session_id).submit_audio(unwrap_bytes(audio), int(sample_rate), str(dtype),
                                                           list(shape), speaker, options)

    def submit_tool_request(self, session_id: str, text: str, options: dict = None) -> dict:
        options = dict(options or {})
        return self._registry.get(session_id).submit_tool_request(text, options.get("speaker", ""), options)

    # --- inputs that update what the model knows ---------------------------------
    def submit_video(self, session_id: str, motion_jpeg, scene: dict = None, options: dict = None) -> dict:
        return self._registry.get(session_id).submit_video(unwrap_bytes(motion_jpeg), scene, options)

    def submit_image(self, session_id: str, image_bytes, prompt: str = "", options: dict = None) -> dict:
        options = dict(options or {})
        return self._registry.get(session_id).submit_image(unwrap_bytes(image_bytes), prompt,
                                                           options.get("speaker", ""), options)

    def submit_document(self, session_id: str, filename: str, text: str, options: dict = None) -> dict:
        options = dict(options or {})
        return self._registry.get(session_id).submit_document(filename, text, options.get("speaker", ""), options)

    def add_event(self, session_id: str, kind: str = "NOTICE", modality: str = "SYSTEM", actor: str = "system",
                  text: str = "", meta: dict = None) -> dict:
        """System or user events the model should know about, without inference: a door opened, a timer
        fired, someone arrived, a setting changed, voice ID matched a speaker, ..."""
        entry = self._registry.get(session_id).add(EntryKind(str(kind).upper()), Modality(str(modality).upper()),
                                                   actor, text, meta, (meta or {}).get("observed_at"))
        return {"entry": entry.to_dict()}

    def set_traits(self, session_id: str, traits: dict) -> dict:
        return {"entry": self._registry.get(session_id).set_traits(traits).to_dict()}

    def set_instructions(self, session_id: str, instructions) -> dict:
        """The persona file changed: the whole new persona (dict or str), used from the next inference on."""
        return {"entry": self._registry.get(session_id).set_instructions(instructions).to_dict()}

    def set_facts(self, session_id: str, facts: list) -> dict:
        """Standing facts the model always sees in its persona block (replaces the list)."""
        return {"entry": self._registry.get(session_id).set_facts(facts).to_dict()}

    # --- control and reading -----------------------------------------------------
    def interrupt(self, session_id: str, turn_id: str, spoken_text: str = "") -> dict:
        return {"entry": self._registry.get(session_id).interrupt(turn_id, spoken_text).to_dict()}

    def get_history(self, session_id: str, since_seq: int = 0, limit: int = 200) -> list:
        return self._registry.get(session_id).history(int(since_seq), int(limit))

    def ping(self) -> dict:
        return {"ok": True, "loaded_sessions": len(self._registry.loaded())}


# =============================================================================
# Composition root
# =============================================================================

def _persona_loader(default_instruction_path: Optional[str], persona_dir: Optional[str]):
    def load(path: Path) -> Any:
        text = path.read_text(encoding="utf-8")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text.strip()

    def instructions_for(persona_id: str) -> Any:
        if persona_dir:
            for name in (f"{persona_id}.json", f"{persona_id}.txt", f"{persona_id}.md"):
                p = Path(persona_dir) / name
                if p.is_file():
                    return load(p)
        if persona_id == "default" and default_instruction_path and Path(default_instruction_path).is_file():
            return load(Path(default_instruction_path))
        raise ConversationError("InvalidArgument", f"unknown persona {persona_id!r} (no file in {persona_dir})")
    return instructions_for


def create_service(gemma_server: Any, data_dir: Optional[str] = None, default_instruction_path: Optional[str] = None,
                   persona_dir: Optional[str] = None, defaults: Optional[dict] = None,
                   store: Optional[IConversationStore] = None, embed_url: Optional[str] = None,
                   embed_model: str = "embedding", gateway: Any = None, database: Optional[str] = None,
                   vision_url: Optional[str] = None, recall_scope: str = "all") -> ConversationService:
    """
    Builds the conversation stack on top of a live Gemma4Server.
      data_dir      JSONL logs (default $VOID_DATA_DIR or $DELORES_DATA_DIR + /conversations, else /python/data/conversations)
      defaults      SessionConfig fields for every new session (assistant_name, max_new_tokens, facts, ...)
      embed_url     an OpenAI-compatible embeddings endpoint; enables memory recall (recall_k defaults to 4)
      database      a PostgreSQL DSN: conversations and long-term memory go there (memory_bank) instead of JSONL;
                    writes are handed off through a local journal in data_dir.
                    embed_url then adds search by meaning; without it memories are found by words
      vision_url    an image-embedding endpoint for the memory bank (memory_bank.embedders)
      recall_scope  what the memory bank recalls from: 'all' conversations, the same 'persona', or this 'session'
      gateway       another IInferenceGateway, e.g. DualGateway(dual_server) (default: GemmaGateway(gemma_server))
    """
    gateway = gateway or GemmaGateway(gemma_server)
    bank = None
    if store is None and database:
        from memory_bank import MemoryBank                    # psycopg is needed only with a database
        from memory_bank.embedders import TextEmbedder, VisionEmbedder
        bank = MemoryBank(database, TextEmbedder(embed_url, embed_model) if embed_url else None,
                          VisionEmbedder(vision_url) if vision_url else None,
                          journal=str(Path(data_dir or os.environ.get("VOID_DATA_DIR") or "/python/data") / "memory-journal.jsonl"))
        store = bank.store
        store.current_model = getattr(gateway, "model_name", None)
    if store is None:
        if not data_dir:
            root = os.environ.get("VOID_DATA_DIR") or os.environ.get("DELORES_DATA_DIR")
            data_dir = str(Path(root) / "conversations") if root else "/python/data/conversations"
        store = JsonlConversationStore(data_dir)
    instructions_for = _persona_loader(default_instruction_path, persona_dir)
    base_defaults = dict(defaults or {})
    indexer = None
    if bank is not None:
        from memory_bank import BankIndexer
        indexer = BankIndexer(bank, recall_scope)
        base_defaults.setdefault("recall_k", 4)
    elif embed_url:
        indexer = MemoryIndexer(HttpEmbedder(embed_url, embed_model), InMemoryVectorIndex())
        base_defaults.setdefault("recall_k", 4)

    def config_for(persona_id: str, client_id: str) -> SessionConfig:
        cfg = SessionConfig.from_dict(base_defaults)
        cfg.instructions = instructions_for(persona_id)
        return cfg

    registry = SessionRegistry(store, gateway, config_for, PromptAssembler(), indexer)
    registry.client_gone = client_gone
    return ConversationService(registry)
