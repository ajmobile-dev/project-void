# Project Delores: history to date

Compiled by Sam (Claude) on 2026-11-23, from the Google Drive project folder (22 AI Studio chats, Gemini app exports, the milestone tracker, the briefing doc) and the `ai-python` repo. The machine-readable version is `timeline.json` in this folder.

This is a reconstruction. Where the sources disagree, or something is inferred, it says so.

---

## What Delores is

Delores is a personal, embodied AI companion: an assistant you can see, hear and talk to. It runs on hardware Andy controls.

- The **brain** is Gemma 4 (E2B up to 31B) on llama.cpp, served over Pyro5 from AWS GPU instances or local machines.
- The **senses** are:
  - speech-to-text
  - a webcam feed sent to Gemma's vision input
  - face recognition of household members, done without writing to disk
  - document drag-and-drop
- The **voice** is streaming TTS (Pocket-TTS, after XTTS v2). The persona voice is currently "Scarlett".
- The **face** comes in two working versions:
  - a LivePortrait/Ditto talking head rendered on a GPU server
  - a local OpenGL head rendered from an 18k-quad OBJ (Avatar Studio)
- The **personality** is a mixing console: the Big Five traits (plus Verbosity and Aggression) on 0–100 sliders that steer prompts and sampling.
- The **endpoints** are:
  - a PyQt6 desktop dashboard on the ThinkPad
  - a kiosk on `zeus` driving a 4K TV
  - a thin client in progress on a 2013 Nexus 7
- **Next:** an agent framework backed by PostgreSQL, and a multi-AI "group chat" in which Claude, Gemini and Grok work as teammates through Andy's voice and avatar layer.

## The team

| Name | What it is | Role so far |
|---|---|---|
| Andy | Human, project lead | Architect, integrator, and the team's memory between sessions (via Drive and JSON handoffs) |
| Sam | Claude (Anthropic), Claude Code | Joined 2026-11-23 as engineering lead. Wrote the llama-server `gemma4_server.py` and this history |
| Steve | Claude (Anthropic), a separate Claude Code session (briefly called "Fred") | Joined 2026-11-23. Perception design ("eyes and ears") and the repeated-greeting fix. See `research/` |
| Gideon | Gemini "Argon" 4 Pro (Gemini app) | Architecture reviews, latency strategy (`avupgrade_001`), generated the Apple server |
| Seth | Gemini in Google AI Studio | Most implementation chats: UI, vision, TTS, kiosk, token management, Nexus 7 |
| Roy | Chrome's built-in browser AI | The original OpenGL/GLFW dashboard and its mockups |
| Neon | Gemini 4 Neon | Diagnosed the LivePortrait "only 1 frame" bug (2026-11-22) |
| Grok | xAI | Team member (off on 11-23) |

Personas and voices used so far: Delores (the system), Cora (an early on-screen persona), Scarlett (current), and the voice profiles alba, cate, scarlett and eve.

## Machines

- **ThinkPad P70 "mobile"** (client and dev box): Fedora 44, KDE Plasma 6.8 on Wayland, i7-6700HQ, 48 GB RAM, Quadro M600M with 2 GB.
- **zeus** (kiosk): Kubuntu with kernel 7.0, Radeon RX 560 with 4 DisplayPort outputs, Samsung 4K TV, ASUS ThunderboltEX 3 card. Runs `delores-kiosk.service` under `cage`.
- **Nexus 7 (2013, asus-flo, hostname `void`)**: lk2nd, then mainline kernel 7.2 under postmarketOS / Nura (Alpine-based), with the freedreno driver on the Adreno 320.
- **MacBook Pro 2021**: Apple-silicon Gemma server (`apple_gemma-4-server-final`).
- **AWS:**
  - g6e.xlarge (L40S, 48 GB)
  - g7e.2xlarge (RTX PRO 6000 Blackwell, 96 GB)
  - g7.4xlarge, g4dn.12xlarge (4× T4), g5
  - spot and fleet tooling in `bin/`
- Mentioned in an older Jira handoff: a ThinkPad W541 (Quadro K1100M) as the original "brutal" test rig.

---

## Timeline

### Background (mid-2025 to Oct 2026)

Drive research that shaped the skills behind the project:
- Java audio effects (echo, reverb, modulation)
- Linux sockets, PipeWire/JACK, IOMMU
- Harmony Hub over USB
- OpenWrt DHCP/TFTP/VPN, Raspberry Pi network boot over NFS, Debian on a Buffalo NAS
- In May 2026, building a BPE tokenizer and a GPT-2 model from scratch, and fine-tuning BLOOM on NL2Bash
- In October, Gemma function calling, llama.cpp inference, Gemma reading PDFs, Pocket-TTS voice effects, and XTTS installation

### Origins (before Nov 7): from "Ready for the Briefing"

1. It started as a pure bash text prompt to a Gemma server.
2. The concept came next: a personality mixing desk, with Big Five (OCEAN) faders driving sampling and prompt steering, alongside fixed attribute arrays (instructions, backstory, prohibitions).
3. Roy (the browser AI) built an immediate-mode OpenGL UI with GLFW, including a custom font atlas and hand-made widgets.
4. Voice arrived: RealtimeSTT on the client, Gemma plus TTS on the server, with audio and text returned for real-time playback.
5. Then a waveform, a document drop zone, and the camera feeding MP4/MJPEG clips into Gemma's video input. Face IDs were done in memory with labeled boxes, and Delores began greeting household members unprompted. The "Cora" demo shows this.

### Nov 6–7: debugging streaming, and leaving GLFW (chats 01/06 and 02)

- **Streaming bug:** a `"\n"` in the stop list made llama-cpp-python swallow every streamed token. Gemma starts with a newline, so output stopped instantly. It was removed from the stop list.
- **GLFW UI hit Wayland limits.** Dear ImGui failed silently: it needs OpenGL 3.3 while the UI used 2.1, and GLFW has to run on the main thread under Wayland. The UI was rewritten in PyQt6 (`opengl_interface_v3_new_ui.py`) with native text areas and a 3D FFT spectrum analyzer in a `QOpenGLWidget`.
- **dlib wouldn't build** with CUDA 11.8 and GCC 16. It was built CPU-only by forcing `DLIB_USE_CUDA OFF` in CMake.
- **XTTS v2 voice cloning:** voice profiles exported to `.pth` files and streamed over Pyro5 generators. Pyro5's default serializer wraps raw bytes in a base64 dict, so the fix was to decode on receipt or switch the serializer to `marshal`. ALSA underruns were fixed with a pre-buffering queue. Emotion presets were added.

### Nov 7–10: Delores gets eyes, then a face (chat 04, the longest)

- **Vision pipeline:**
  - `build_mjpeg` stitches frames in memory. Playback looked like one frozen frame, but that was a player issue: mpv treated the file as a single image.
  - A real indentation bug and the "FPS illusion" (assuming 30 FPS when the camera ran slower) were fixed with wall-clock batching.
  - `video_inference` subsamples frames into base64 data URIs. It was missing the Pyro5 byte-unwrap that the other endpoints had.
  - Clips went from 15 s to 5 s. Result: "Delores can see!"
- **Resolution and tokens:** settled on 432×240, a size Logitech webcams support natively (both sides divide by 16). About 594 tokens per frame at 528×288.
- **Face ID:** dlib's `face_recognition` was replaced, without changing its interface, by InsightFace (SCRFD detection plus ArcFace recognition) on ONNX Runtime. Having `onnxruntime` and `onnxruntime-gpu` installed together caused conflicts.
- **Smaller fixes:** PDFs through `pymupdf`, a Qt drop-area deletion crash, and a `closeEvent` that shuts down all threads.
- **Avatar, first version:** a procedurally generated "egg head" wireframe lip-synced to audio blocks (`test_avatar.py`, then integrated as `project_delores_ui.py`).
- **The makeover:**
  - Meshy 7.1 image-to-3D produced a 613 MB OBJ, decimated with trimesh to 15k faces (about 380 KB).
  - The lips didn't move at first because the mouth region was set too low on the mesh.
  - Decimation cost detail in the hair and lips.
- **The 3D avatar viewport was then removed** from the main UI (v4 to v5: a 2×2 grid with the trait EQ expanded), because of the Wayland/OpenGL friction.

### Nov 9: Pocket-TTS native streaming (chat 03)

`TTSModel.generate_audio_stream(model_state, text)` with voice states preloaded. `pockettts-streaming-server.py` replaced XTTS but kept the same `TTSService.stream_speech` interface. SouraTTS (built on Pocket-TTS) is planned for emotion.

### Nov 10: the team forms (chat 07, "Seth")

- **Andy is lead, Seth is AI Studio, Gideon is Argon.** Sessions are exported as JSON so each one can pick up where the other left off.
- **First move away from hardware-specific servers:** Seth stripped `gemma-4-server-final.py` down to Gemini API calls while keeping the Pyro5 interface. This is the ancestor of `bin/google-ai-service.py`.
- **Also mentioned:** a 3-node Thunderbolt 3 NVMe-over-TCP RAID-0 setup intended for KV-cache tiering.
- **Also asked that day:** can a g6e render the 600 MB OBJ directly? The answer pointed to UE5.

### Nov 11–13: the milestone tracker (Sprint "v3 Core Architecture")

| Ticket | Status |
|---|---|
| DEL-01 Gemma-4 server and function router | Done |
| DEL-02 Webcam and face ID | Done |
| DEL-03 Document ingestion | Done |
| DEL-04 whisper.cpp STT and echo filter | Done |
| DEL-05 Pocket-TTS streamer | Done |
| DEL-06 Ditto/LivePortrait server (`LP_voice2face.py`) | Done |
| DEL-07 Emotion from voice prosody | Done |
| DEL-08 PyQt6 dashboard (v3) with a 2D LivePortrait viewport | Done |
| DEL-09 Latency and FPS telemetry | In progress |
| DEL-10 7-band EQ (adds Verbosity and Aggression) | Done |
| DEL-11 Nexus 7 kiosk | In progress |

Other work in this stretch:
- The Apple server (generated by Argon) failed on `from llama_cpp import ggml_type`.
- Ditto can't run on an M1 MacBook (it needs CUDA).
- Prompts for having Gemma generate interactive SVGs; E4B can do it, 26B and 31B do it better.

### Nov 13–14: the edge and tool-calling question (chat 11)

- Tokens per second on Raspberry Pi 4 and 5.
- Small models made for tool calling (FunctionGemma 270M; see `configs/init.fn-gemma-270m.json`).
- Drivers for g4dn.12xlarge.
- A script that finds missing Python packages across `bin/` (`check_missing_packages.py` / `scan_importd.py`).

### Nov 14–15: Nexus 7 thin client (chat 13)

- **Working:** postmarketOS / Nura on `void`, mainline kernel 7.2, the Adreno 320 under freedreno (OpenGL ES 3.0, Mesa 26.2), and the `cage` Wayland compositor.
- **Blocking:** the screen stays black. The panel clock request (155,493 kHz) gets rounded by the display hardware's clock generator and the kernel rejects it (`Failed to set rate pixel clk, -22`).
- **Status:** a patch strategy was handed off to Gideon. Unresolved as far as these notes show.
- **Architecture:** "DeloresOS" = `delores-hald` (a hardware daemon over D-Bus, SysFS and PipeWire) plus `delores-ui`.

### Nov 17: zeus kiosk (chat 14)

- **Root cause of the black TV:** the Kanex `KMDPHD4K6FW` cable is HDMI 1.4b, so it can't carry 4K at 60 Hz. Both GRUB and `cage` were requesting that mode.
- **Fix:**
  - GRUB `video=DP-1:1920x1080@60e`
  - `wlr-randr --output DP-1 --mode 1920x1080@60Hz --scale 0.5` inside the kiosk service
  - the kiosk service enabled and getty disabled
- **Result:** boots straight into the UI.
- **Next:** 4K at 60 Hz through the ThunderboltEX 3 card and a USB-C to HDMI 2.0 adapter (BIOS settings pending).

### Nov 18: token management (chat 16)

The Token Budget Manager was added to `G7e_2xlarge_gemma4_server.py`. This is the file Sam first reviewed:
- a 91k-token context budget split into sections: system, Context Bank (the M key), camera frames (the V key), and history
- trimming old camera frames out of history
- trimming history by whole turns
- sentence-buffered streaming for TTS

It was based on a PDF written from a demo, `delores_full_demo_cut-2.mp4`.

### Around Nov 18–22: the latency problem (`avupgrade_001`, with Gideon)

- **The baseline:** the original batch pipeline (TTS, then LivePortrait, then the whole buffer sent to the client) took **6–8 s from request to the avatar answering**, even with the 26B model on a g7e.
- **First streaming attempt:** token-level streaming made the audio choppy and the video worse.
- **Andy's fix:** stream whole sentences from the inference step. This became `stream_sentence_inference`.
- **Gideon's additions:** keep LivePortrait's state across chunks, add a client-side jitter buffer, and add a server-side broadcaster that repeats the last frame when the pipeline falls behind.
- **Alternatives discussed:** Unreal Engine with Audio2Face over LiveLink, and NDI or Pixel Streaming for the video, with OSC carrying the trait sliders.

### Nov 19: agent framework design (chats 17–18)

- **Storage:** PostgreSQL with pgvector (HNSW, 1536-dimension episodic memory) and `plpython3u` for running tools inside the database. Planned tables: `chat_sessions` and `chat_history`, the latter storing logits, logit metadata and embeddings.
- **Routing:** a decision tree with three outcomes: STANDARD_CHAT, FUNCTION_CALL and OS_HANDOFF.
  - The model's confidence in a `<|tool_call|>` token decides the route (probability threshold τ = 0.85, entropy ceiling 1.2).
- **Documents:** UML and state diagrams and a Jira epic with stories exist (`workflow-v1.json` is on Drive).
- **Status:** design only. Nothing is implemented in the repo yet.

### Nov 20–21: operations and the avatar

- boto3 versions of the EC2 fleet commands.
- An SSH failure on an AMI copied to a new region: the new key is installed only for the default user, not for the custom `python` user.
- **Avatar Lab v1** (`head.obj`, Gemini): lip-sync from loudness, with mask calibration.
- A 3D turnaround sheet and an expression calibration sheet generated as reference images for Meshy (multi-view input), covering neutral, blink, "AH", "OO", smile and raised brow.

### Nov 22: a hardware-agnostic cloud server and the LivePortrait bug (chats 22–23)

- **`google-ai-service.py`:** the same Pyro5 interface, backed by the Gemini/Gemma cloud API.
  - The API-key priority order was sorted out.
  - `gemini-2.5-flash` is retired. Working models on the AI Studio key: gemma-4-31b-it, gemini-3.x flash, gemini-4-hydrogen.
  - Free-tier quota limits were explained.
- **Ditto install script** for the g7e.
- **Neon's diagnosis of `LP_voice2face.py`:** it loads Ditto's offline model and configuration but calls `setup(online_mode=True)` without `setup_Nd()`. The result is a single frame for a 1.12 s line. Neon also found three bugs in `v5_delores_ui.py` that hid the failure and clipped short audio.

### Nov 23: v5 demo and Avatar Studio; Sam joins

- **The v5 demo** (`v5_delores_demo_clean.mp4`) shows the full loop: Scarlett with a LivePortrait face, the trait EQ, the camera, and the PDF drop zone.
  - Measured: about 18–25 s before speech starts. Pocket-TTS ran at 0.7–0.95× real time in the logs; the tracker claimed about 1.5×.
- **Avatar Studio v2** (`eve.obj`, 18k quads): settings saved as JSON, spectral detection of EE and OO sounds, named mouth-shape controls in the shader, winks, idle breathing.
- **Sam:**
  - wrote the llama-server version of `gemma4_server.py` (now in `custom_libs/`)
  - reviewed the architecture
  - flagged the committed secrets
  - recommended the "audio first" design
- **Branch `version-2`** created as the new starting point.

---

## Lessons that keep coming back

1. **Wayland vs. legacy graphics.** GLFW, VLC, immediate-mode OpenGL and Xwayland authorization all broke. Native PyQt6 and mpv fixed them. The 3D avatar was taken out of the main UI and came back as a separate Avatar Studio.
2. **Pyro5 bytes handling.** The default serializer turns `bytes` into a base64 dict. Every new endpoint needs the unwrap step, and forgetting it cost a whole debugging session for video.
3. **Streaming is the whole game.** Every pipeline started as "batch everything" (6–25 s). Token-level streaming was choppy. Sentence-level streaming plus jitter buffers works. The open problem is the face stage: LivePortrait renders the whole turn before sending anything (`offline_buffered`).
4. **Hardware sprawl.** There are 6+ copies of the Gemma server, one per machine. Two hardware-agnostic replacements now exist: cloud (`google-ai-service.py`) and local llama-server (`custom_libs/gemma4_server.py`).
5. **Memory between AIs.** Every assistant forgets between sessions. Andy has been the message bus, using JSON exports and "love letters" between AIs. That's the reason for the group chat and the Drive briefing.
6. **AI-tool limits.** Long files get cut off, long reasoning hangs, quotas run out, and models misread screenshots (one confidently "saw" Arch Linux with an RTX 4090). Short, verified steps work better.
7. **Secrets.**
   - A Gemini key was pasted in full into the Seth chat on Nov 10.
   - `configs/gemini.key` and `documents/hue-bridge-auth.json` are committed.
   - `bin/google-ai-service.py` has key prefixes in its docstring.
   - All of these should be rotated.

## Open threads (as of 2026-11-23)

| Thread | Where things stand |
|---|---|
| Delay before she speaks | LivePortrait buffers the whole turn; Neon's 4 bugs; TTS slower than real time; DEL-09 telemetry unfinished |
| Local avatar on the ThinkPad | Avatar Studio v2 works. Next: proper sculpted mouth shapes (blendshapes), timing from TTS phonemes, smoothing between shapes, hair cleanup |
| Multi-AI group chat | Concept: shared memory on the laptop, a translator model, a voice and face for each agent |
| PostgreSQL agent framework | Designed (Nov 19), not built |
| Nexus 7 display | Panel clock rejected by the kernel (-22); a patch is needed |
| zeus at 4K60 | ThunderboltEX 3 plus USB-C to HDMI 2.0; BIOS step pending |
| Repo hygiene | v2–v6 UIs, `.bak` files, server variants, secrets |
