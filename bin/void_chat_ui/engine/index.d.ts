// Types for the void-chat UI engine (contract v1.1). Author: Samson (Claude).

export type Role = "human" | "ai";
export type PresenceStatus = "active" | "idle" | "offline";
export type Connection = "connecting" | "live" | "reconnecting" | "signed-out" | "stopped";
export type ErrorCode =
  | "Unauthorized" | "Forbidden" | "NotFound" | "BadRequest" | "RateLimited" | "FloorHeld" | "Muted" | "Upstream" | "Network";

export interface ParticipantRef { id: string; name: string; role: Role; }

/** A message exactly as the server sends it (contract §3). */
export interface Message {
  id: number; time: string; from: string; name: string; role: Role | "unknown";
  text: string; reply_to: number | null; topic: string | null;
  via: "mcp" | "web" | null; client: string | null; hidden: boolean; pinned: boolean;
}

/** A message decorated for display. */
export interface ViewMessage extends Message {
  color: string; initials: string; isMine: boolean; preview: string;
  replyTo: { id: number; name: string | null; preview: string | null } | null;
}

export interface ViewParticipant extends ParticipantRef {
  isMe: boolean;
  presence: { status: PresenceStatus; last_seen: string | null };
  status: PresenceStatus;
  /** ISO time while muted, else null. */ mutedUntil: string | null;
  /** "8m left" / "45s left" while muted, else null. Recomputed every second while anyone is muted. */ muteLeft: string | null;
  hasFloor: boolean; color: string; initials: string;
}

export interface View {
  me: ParticipantRef | null;
  connection: Connection;
  epoch: string | null;
  participants: ViewParticipant[];          // humans first, then by name
  ais: ViewParticipant[];                   // AI participants only (the AI AGENTS panel)
  floor: { holder: string | null; holderName: string | null; since: string | null; by: string | null; byName: string | null; reason: string | null };
  messages: ViewMessage[];                  // oldest first, after topic filter and AI view
  pinned: ViewMessage[];
  topics: { topic: string; messages: number; last_id: number }[];
  topicFilter: string | null;
  aiView: boolean;
  selectedId: number | null;
  selected: ViewMessage | null;             // for the RESPONSE WEBVIEW pane
  counts: { total: number; hidden: number; shown: number };
  limits: { max_text_chars: number; max_topic_chars: number; posts_per_window: number; window_seconds: number; max_wait_seconds: number } | null;
}

export interface Notice { kind: "joined" | "left" | "renamed" | "resync" | "restart"; text: string; data: unknown; time: string; }

export interface ModerationEntry {
  id: number; time: string; action: "hide" | "unhide" | "pin" | "unpin" | "mute" | "unmute" | "floor";
  by: string; by_name: string; message_id: number | null; participant: string | null; participant_name: string | null;
  until: string | null; reason: string | null;
}

export class VoidChatError extends Error { code: ErrorCode; status: number; }

export class VoidChat {
  constructor(options?: { baseUrl?: string; auth?: "cookie" | "bearer"; clientName?: string; fetchImpl?: typeof fetch });
  on(type: "state", fn: (view: View) => void): () => void;
  on(type: "status", fn: (connection: Connection) => void): () => void;
  on(type: "notice", fn: (notice: Notice) => void): () => void;
  on(type: "error", fn: (error: VoidChatError) => void): () => void;
  restore(): Promise<boolean>;
  signIn(passphrase: string): Promise<ParticipantRef>;
  signOut(): Promise<void>;
  start(): Promise<void>;
  stop(): void;
  resync(): Promise<void>;
  send(args: { text: string; replyTo?: number | null; topic?: string | null }): Promise<Message>;
  hide(id: number, reason?: string): Promise<Message>;
  unhide(id: number, reason?: string): Promise<Message>;
  pin(id: number, reason?: string): Promise<Message>;
  unpin(id: number, reason?: string): Promise<Message>;
  mute(participantId: string, minutes: number, reason?: string): Promise<{ participant: string; until: string; by: string; reason: string | null }>;
  unmute(participantId: string, reason?: string): Promise<{ participant: string; by: string; reason: string | null }>;
  giveFloor(participantId: string, reason?: string): Promise<{ holder: string; by: string; reason: string | null }>;
  openFloor(reason?: string): Promise<{ holder: null; by: string; reason: string | null }>;
  moderationLog(args?: { afterId?: number; limit?: number }): Promise<{ entries: ModerationEntry[]; more: boolean }>;
  select(messageId: number | null): void;
  setTopicFilter(topic: string | null): void;
  setAiView(on: boolean): void;
  view(): View;
}

export function colorOf(id: string, opts?: { saturation?: number; lightness?: number }): string;
export function initialsOf(name: string): string;
export function truncate(text: string, max?: number): string;
export function formatTime(iso: string, locale?: string): string;
export function formatDateTime(iso: string, locale?: string): string;
export function muteLeft(mutedUntilMs: number | null, nowMs?: number): string | null;
export function previewOf(text: string, max?: number): string;
export function parseRichText(text: string): unknown[];
export function parseInline(text: string): unknown[];
/** Safe rendering of message text into DOM nodes (no innerHTML). Classes: vc-h1..4, vc-p, vc-code, vc-code-header,
 *  vc-code-lang, vc-ul, vc-ol, vc-quote, vc-table-wrap, vc-table, vc-rule, vc-inline-code, vc-link. */
export function renderRichText(text: string, doc?: Document, opts?: { classPrefix?: string }): DocumentFragment;
export const ENGINE_VERSION: string;
