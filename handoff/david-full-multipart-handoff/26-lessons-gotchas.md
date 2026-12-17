# 26 · LESSONS + GOTCHAS (hard-won; each cost real time)
Part 26/26 · terse; apply without re-deriving

## Process (Andy-facing)
- Ask before building when the spec is ambiguous; give a recommendation, not a menu. Push back with evidence before building something wrong (he wants blunt, no buttering).
- Follow reference images literally; save every reference to docs/references/<topic>/ the moment it arrives.
- Verify on screen (`--screenshot FILE` on v8; glb_box/astra_view key S) before saying "done"; say plainly what was NOT checked.
- Name what you replace and where the backup is. Keep originals untouched (copy → edit the copy).
- Tell Andy before opening a window or clicking anything in his UI (I once clicked "+" unannounced — apologised).
- Test with inputs that can actually fail (not ones that pass by construction).
- Keep replies short; usage is a real constraint (weekly limit hit 12-02; 5-hour limit hit 12-16 13:04). Background long jobs; don't poll.
- One command per code block; no leading cd, no env prefixes/chains in commands he runs (allowlist-friendly).

## Processes / OS
- Never `pkill -f <pattern>` that matches your own shell — kill by PID only.
- Pyro readiness = a real ping (`_pyroBind`/method call), not just an open port.
- PR_SET_PDEATHSIG is per-THREAD: set it from a thread that lives as long as the parent, or children die early.
- Qt WebEngine under Vulkan: Chromium needs `--disable-gpu` and pinned driver libs (part 17/18).
- zeus has passwordless sudo; run approved steps over ssh myself. EC2 is a spot instance: IP changes — use the `ec2instance` hosts entry.
- macbook llama-server is :8080 (not 3180); zeus llama-server :8083, zeus :3180 is the Pyro broker. "Address" for a connection tab = a llama-server.

## Models / inference
- Never put square brackets in text sent toward the broker's prompt path (parsed as directives).
- Gemma with response_format: set thinking_budget 0 or the JSON breaks.
- 12B audio: put text BEFORE audio in the content list.
- AI Studio free tier: 16k tokens/min → 429s; gemma-4-31b-it default.
- E4B tool calling is decent (14/15 on postgres tools); E2B weaker; 26B doesn't fit the 16 GB Mac.
- Hub MCP tool count is 7; a different count means the wrong server/version.

## Audio
- Jabra buffers ~0.2 s; echo/barge-in thresholds measured in part 08.
- "Speech recognition not working" → check the PipeWire/Pulse source mute + level first (BRIO was muted at 8%).
- Empty recordings in hands-free = room noise or reply leakage; not a bug by itself.

## Front end (v8)
- Every page-called Python method needs `@Slot`; losing one silently kills features (cancel → mic stopped after barge-in).
- Loops that reschedule themselves: schedule the next pass FIRST, then do the work in try/catch.
- In app.js use `var`/function declarations for state read during early init (const/let → TDZ errors).
- Route auto-sends through the specific tab's sender (sendMain), never the generic submit().
- Column 3 is the rendering column: only the head + (by Andy's 12-17 choice) the prompt box at its foot. No panels.

## Security / ethics (non-negotiable)
- Never print os.keys values, .config/mx-chat/*.key, AWS keys; AWS /aws/keys hands-off; never touch the do_not_touch instance.
- No face ID on public CCTV; decline identifying/profiling unenrolled strangers.
- Warn when Andy's photos expose secrets (Wi-Fi passwords, WPS PINs, serials/MACs).
- Don't run downloaded one-click scripts (read them, redo steps by hand); downloads need his OK.
