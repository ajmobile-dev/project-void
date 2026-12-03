// void-chat UI engine, public entry point. Import only from here:
//   import { VoidChat, renderRichText, colorOf } from "./engine/index.js";
// Contract: docs/contracts/void-chat-api-v1.md (v1.1). Types: ./index.d.ts. Author: Samson (Claude).
export { VoidChat } from "./client.js";
export { VoidChatApi, VoidChatError } from "./api.js";
export { EventStream } from "./events.js";
export {
  colorOf, initialsOf, truncate, formatTime, formatDateTime, muteLeft, previewOf,
  parseRichText, parseInline, renderRichText,
} from "./render.js";
export const ENGINE_VERSION = "1.1.0";
