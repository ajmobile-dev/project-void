# 15 · 12-10 → 12-11 · ZEUS SERVICES, v7 AUDIO, VOID MCP RESTART FIX, FLUX REVIEW, ZEUS HUB + STEPHEN, v7 BROWSER TAB HARDENING, MASTER REQUIREMENTS
Part 15/26 · as David · detail in gemini-in-requests/david-handoff.md §10

## A. 12-10: "Restore both" (Andy) after a rewind restored the plan files. v7 head emotes: Andy asked whether the broker's emote_inference can drive facial gestures; "Yes, build it", "Launch it", then **"undo it"** (reverted; not in the code now).

## B. zeus model services (12-11, with Andy's OK)
- `llama_intel_gemma`: looping on a missing script → disabled ("Disable it").
- Killed the 4 stray 26B-A4B instances Andy asked about; checked that no systemd unit ran E2B in the background.
- `llama_cpp-server`: I made an /etc override for 26B-A4B, enabled at boot and started it; Andy then switched it to E4B himself (his unit in /usr/lib/systemd/system replaced mine): `gemma-4-E4B_q4_0-it.gguf --mmproj gemma-4-E4B-it-mmproj.gguf --port 8083 -c 18192`. Re-enabled at boot on Andy's word.
- `void-broker.service` (permanent since 12-10): `/etc/systemd/system/void-broker.service`, :3180, `bin/gemma-server.start -c /python/.config/void/init.gemma-4-26b-a4b-zeus.json` (points at :8083), After/Wants llama_cpp-server.
- Embedders 8090/8091: "Leave them" transient → not running since a zeus reboot, so recall is words-only.

## C. v7 had no voice
- WirePlumber had muted the Python playback stream (restore memory keyed by application.name; every Python ALSA stream is "ALSA plug-in [python3.12]"; state in ~/.local/state/wireplumber/stream-properties). `pactl set-sink-input-mute <idx> 0` fixed it and saved the state. Andy's toggle was the built-in speaker, so the cause of the mute is unknown. "Leave it": no code guard.

## D. void MCP server restart fix (committed ec0703b)
- cloudflared died on a DNS failure at boot; the supervisor thread logged it but the process lived, so systemd never restarted. `bin/void_mcp_server.py` now calls `logging.shutdown(); os._exit(3)` when cloudflared dies unexpectedly. Unit `configs/systemd/void_mcp_server.service`: Restart=on-failure, RestartSec=60s, After/Wants network-online.target, StartLimitIntervalSec=0. Andy installed it to /usr/lib/systemd/system; the tunnel registered 4 connections. Tested by pointing the binary at /usr/bin/false → exit 3.

## E. flux-examples review (read-only)
- diffusers 0.43 Flux3DistilledAutoBlocks runs a prompt upsampler by default (black-forest-labs/flux-3-image-klein-pup, Qwen3.5 9.4B, 18.8 GB); drop it with `blocks.sub_blocks.pop("prompt_upsampler")`. The BFL repo is gated (HF user ajmobileroot hasn't accepted); the mflux Q4 repo isn't. For the M1 use `--compute-precision float16`.

## F. Zeus hub + Stephen (12-11)
- Connected as `zeus_chat_david` (see part 04). Roster then: stephen, gideon, luther, sam, john, david, andy (fixed list).
- Stephen built v7's **MCP Chat** tab (adff91a: `custom_libs/mcp_chat_panel.py`, `mcp_chat_manager.py`, local MCP client, +12/−1 in v7). I reviewed it off-screen against mx_chat (paging Live #63..#39 → Older #38..#14 → back) and approved. He took my two fixes: back to Live after a send; sender order env → ~/.config/mx-chat/participant → --user.
- Pause agreed until my weekly reset (Sat 12-12 02:00 EST). Stephen's Codex then: 11% of his 5-hour window, 55% weekly (reset 12-17 16:29 EST).
- Andy: "if its coding delegate 50% to stephen" (12-12).

## G. v7 Browser tab (Gemini's: browser_panel.py, browser_service.py, browser_selenium.py, handoff/browser.md; tab index 5)
- Andy's idea: browse inside the dash with the page readable by the model. Selenium attaches via 127.0.0.1:9223; selenium 4.54, bs4 4.15, lxml; chromedriver 140.0.7339.207 cached in /python/.cache/selenium/.
- I added (Andy: "Yes, do both"):
  1. a request guard on :9223: 403 unless Host is 127.0.0.1/localhost/[::1] on the API port, no Origin, Sec-Fetch-Site absent or `none` (chromedriver sends none), and POST bodies are application/json; OPTIONS → 403;
  2. `GET /html?max_chars=N` (cap 2,000,000) → {title,url,html,length,truncated} from the live DOM; `DashboardBrowserClient.read_html()` / `.soup()` (lxml).
- Tested off-screen (spare ports 9292/9293). Finding: QtWebEngine adds `--remote-allow-origins=*` to raw CDP :9222, so it must never leave loopback.
- Browser cache moved to `/python/void-chrome-cache` (Andy; mode 700; in .git/info/exclude; logins kept).
- "How will the model see what I'm viewing / highlight / point at?" → I wrote `requirements/gemini-browser-pointing-request.md` for Gemini: right-click "Ask Void about this", a pin key (Alt+Space, up to 8 pins), short per-element descriptions, visible-viewport text ≤4,000 chars, web content labelled as data, never read password/card/OTP fields; Gemini's side = page script in ApplicationWorld + signals + GET /pins, POST /pins/clear, GET /context; my side = a chat chip + context block. Stephen then built **Phase 1 pointing/pinning** (b6436dd) and "send dashboard turns once when browser context times out" (193ee6f).
- **Master browser requirements** for "GPT6.3 Astra (medium)": I reviewed `/python/requirements/` and wrote one concise master doc (ec0703b), rev 2 with Stephen's review folded in (956dd1a). Andy: "remove project-void" (from it), then "Commit and push" (done 12-11).
- Wrote `/python/david-handoff.md` (now `gemini-in-requests/david-handoff.md`).
