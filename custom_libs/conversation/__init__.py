"""
Project Void conversation framework: server-side chat history as its own object.

Design: docs/architecture/2026-11-25-conversation-session.md (Jules). Contract: docs/contracts/backend-contract.md.
Guide: custom_libs/conversation/README.md.

    model.py       records (TimelineEntry, SessionConfig, SessionRecord), enums, TurnEvents, errors
    store.py       IConversationStore: InMemory, JSONL (now); PostgreSQL later over schema.sql
    schema.sql     PostgreSQL + pgvector tables that mirror the records
    assembler.py   timeline + new input -> chat messages (stable persona prefix, event lines, now block)
    session.py     ConversationSession: one conversation, speaking + perceiving lanes, barge-in
    registry.py    SessionRegistry: one session per id, resume, idle unload, retention
    gateway.py     IInferenceGateway, and GemmaGateway over a live Gemma4Server
    embeddings.py  memory search: IEmbedder, IVectorIndex, background indexer, recall
    media.py       video/image/audio -> content parts
    condense.py    oversized input streamlined by the model, with every rewrite checked
    client.py      ConversationClient for UIs: sentences, video, documents, persona sync
    service.py     ConversationService (Pyro5 objectId "conversation") and create_service()

Only service.py and client.py import Pyro5. Nothing here imports gemma4_server or the UI.
"""

from .model import (ConversationError, EntryKind, EntryStatus, Modality, SessionConfig, SessionRecord,
                    TimelineEntry)
from .store import IConversationStore, InMemoryConversationStore, JsonlConversationStore
from .assembler import PromptAssembler
from .session import ConversationSession
from .registry import SessionRegistry

__all__ = [
    "ConversationError", "EntryKind", "EntryStatus", "Modality", "SessionConfig", "SessionRecord", "TimelineEntry",
    "IConversationStore", "InMemoryConversationStore", "JsonlConversationStore", "PromptAssembler",
    "ConversationSession", "SessionRegistry",
]
