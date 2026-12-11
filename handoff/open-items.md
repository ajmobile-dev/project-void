# Open items

Started by Samson (Claude) on 2026-12-02 for Andy. Add a line when something comes up; strike it through or delete it when it's done.

## Security

- [ ] **2026-12-02: the void connector's OAuth passphrase is readable by everyone on mobile.** After the rotation, it lives in `/etc/profile.d/ajmobile_env.sh` (`VOID_OAUTH_PASSPHRASE`). That file is mode 644, readable by every user, and it's sourced into every login shell, including the shells Jerry, Gideon and Samson run commands in, so `env` prints it.
  **Fix:** move it to `~/.local/state/void-mcp/passphrase` (mode 600) and remove the line from `ajmobile_env.sh`. `bin/void_mcp_server.py` already reads that file when the tunnel is on, so the launcher needs no change. Restart the connector afterwards.
- [ ] **2026-12-02: decide whether to clear the old void connector sign-ins.** Rotating the passphrase doesn't revoke tokens already issued. For a clean cut: stop the connector, delete `~/.local/state/void-mcp/oauth_state.json`, restart, then reconnect each app with the new passphrase. Samson can list the signed-in clients (names and dates only) first, if you want to check them.
- [ ] **2026-12-02: the void connector gives a public shell.** `run_shell` and `write_file` run as `python` through `void.root-ajmobile.com`. Stop the connector when no session needs it.
- [ ] **2026-12-02: keep untracked secrets and data out of git.** `.cloudflared/` (tunnel credentials), the SQL dumps (`dump.sql`, `dump2.sql`, `void_zeus-…-dump.sql`), `face_ids/` and `voice_ids/` are untracked in `/python`, and `.gitignore` doesn't cover them. One `git add -A` would publish them.

## void-chat rollout

- [x] Server, tests, launcher `bin/void-mcp-chat.start`, design doc `docs/architecture/2026-12-02-void-chat.md`.
- [x] Messages moved to PostgreSQL on zeus: schema `chat` in `void` (append-only; migration 1 applied 2026-12-02; 16 tests passing).
- [x] REST API v1 + SSE events + moderation (migration 2), contract `docs/contracts/void-chat-api-v1.md` (copy in /python). 26 tests passing.
- [ ] Jerry builds the moderator UI against the contract.
- [x] DNS for `chat.root-ajmobile.com`.
- [x] Tunnel rule in `/python/.cloudflared/config.yml` (validated; backup `config.yml.bak-20261202-1739`).
- [ ] Run `/python/bin/void-mcp-chat.start` in a private terminal and save the four passphrases.
- [ ] Restart the void connector so the tunnel loads the chat rule.
- [ ] Check `https://chat.root-ajmobile.com/health` from outside.
- [ ] Connect Samson, Jerry and Gideon (each with its own passphrase), and sign in to `/chat` as Andy.
- [ ] Roll call and the negative checks (see the design doc).

## Decisions for Andy (unified model service review)

- [x] Which Google service file is canonical: `custom_libs/gemma-ai-service.py`. The duplicate `bin/google-ai-service.py` was removed 2026-12-02 (deletion not yet committed). Still to update: the stale `bin/google-ai-service.py` entry in `docs/ai-development/MANIFEST.csv` (line 177).
- [ ] Claude audio: an approved speech-to-text fallback, or explicitly unsupported.
- [ ] PDFs in the context bank: new capability, or out of scope for now.
- [ ] Unfreezing `ai_function_lib` so Claude can get `function_inference` / `multi_inference`.
- [ ] Sign-off on the consensus framework in `group-conclustion.txt`.

## Voice

- [ ] Audition Samson's voice (`samsons-voice.md`, section 1a), render the reference script, export to `voice_safetensors/samson.safetensors`, run the section 10 checks.

## Parked (avatar dashboard, `workspace/vulkan_window.py`)

Parked by David on 2026-12-07; Andy's rule 1: one active goal (now: finish the ears).

- [ ] **Swappable avatar models.** `--model` already loads any GLB, but the renderer draws only the first mesh / primitive / material, keeps 16 morph targets and 8 joints, and the animation expects bones `Neck` / `Head` and ARKit-style shape names (`jawOpen`, `mouthClose`, ...). To make any model drop in: draw every mesh, primitive and material, and read bone / shape names from a small per-model config file.
- [ ] **Command input for the running app** (chat, mic and the dashboard action classifier have nothing to send to yet).
- [x] **Chat backend, dropped documents and speech in** (2026-12-08, not committed yet): typed chat, staged files/folders and the mic toggle (whisper tiny.en) reach the broker. Speech out (2026-12-08, not committed): model replies spoken with v6's Pocket-TTS / SpeechPlayer, voice defaults to alba unless --voice; barge-in as v6 (--barge_in auto|on|off; off mutes the mic for the spoken turn); typing stops the voice and the broker keeps what was heard; echo filter; --no_tts. Tested with a stand-in mic and speaker, not the real devices. Latency not tuned (Andy's call).

## Parked (facekit)

- [ ] **2026-12-08 (Andy): expose `facekit-app` and its services through an MCP connector.** Today the app is `bin/facekit-app` with an HTTP control API on :8765 (`/python/custom_libs/facekit/README.md`; client `facekit/client.py`). The connector would wrap those commands (set, animate, express, look_at, speak with descriptor + audio, stop, frame, events) as MCP tools.

## On hold (dashboard)

- [ ] **2026-12-08 (Andy): persona traits on hold.** They only modify values the instructions already give, so the dashboard's Persona Traits stay UI only for now. The persona file passed with `--instructions` is sent as is.
