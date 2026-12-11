# David handoff

Written 2026-12-10 by David (Claude Opus 5.5) for Andy and the next assistant. It covers the work from 12-07 to 12-09: the avatar head, the v7 dashboard, voice-to-head wiring, head styles, and the plan for a from-scratch controller model.

**Updated 2026-12-11:** section 10 covers the 12-11 session: zeus services, v7 audio, the void MCP server restart fix, flux-examples review, the Gemma distillation plan, the Zeus chat hub and Stephen, and the v7 Browser tab. Section 1 is updated for 12-11.

---

## 1. Where things stand right now

| Item | State |
|---|---|
| Branch | `version-2`, level with `origin/version-2` (pushed) |
| Last commits | `9056394bd4` Andy: added `bin/empty-gemma-model`<br>`a7707430cc` [David] Plan: from-scratch controller model (first draft, MoE version)<br>`b85b1ea807` [David] Head: clean mouth/eye cavities, MBP lip press, styles, voice to head<br>`68976c2f20`, `767398c389`, `ff4e331530`: earlier David dashboard commits |
| Working tree | `docs/plans/void-controller-plan.html` was reverted on disk by a rewind and restored from commit `a7707430cc` on 12-10; clean again.<br>**12-11:** nothing committed. My uncommitted files are listed in section 10.1. |
| Untracked, not mine | `custom_libs/aiStudio_shell_service.py`, `docs/architecture/discussions/` |
| Untracked on purpose | `glb_models/` (the four smooth head GLBs plus `styles/`, 140 MB of PNGs). GLBs and style PNGs stay out of git. |
| Memory | `controller-model-plan.md` was lost in the rewind and recreated on 12-10; its `MEMORY.md` line points to it again. Section 8 has the full plan. |
| Dashboard | Not running. Andy closed it, and it was last verified with no errors (see section 6).<br>**12-11:** v7 now has two new tabs from other agents, MCP Chat (Stephen) and Browser (Gemini). Neither has been run live in v7 by me. |

---

## 2. Standing rules I worked under (still binding)

- Work only inside `/python`. `/python/.venv` is mine to manage.
- AWS keys are hands-off. Use a `.pem` only with `ssh -i` for an EC2 host Andy names.
- Never print `os.keys` values. Never enter passwords.
- Never commit secrets or data: `.cloudflared/`, SQL dumps, `face_ids/`, `voice_ids/`, GLBs, style PNGs.
- Stage only my own files. Commits are signed `[David] ...` and end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Commit or push only on Andy's word.
- Never write to the source GLBs. No new Meshy generations.
- Scripts in `/python/bin` are executable, use the `#!/python/.venv/bin/python` shebang, and have no extension (CLAUDE.md).
- Permanent deletions need an explicit yes from Andy.
- The DB stack (Andy + GPT6) is fully tested. Don't flag it as unverified.
- Test broker sessions use `--client_id <host>-v7-test`, so Andy's history stays clean.
- Keep replies short. Andy watches his quota.
- Andy sets the security on his boxes (Jira, the P cluster). Don't question it.

---

## 3. Head rendering (facekit)

All of this is in commit `b85b1ea807`.

### 3.1 Clean, transparent mouth cavity
- **Ask:** "remove all mesh/wires/lines in the oral cavity, a clean transparent cavity."
- **How:** raw heads add mouth-pocket vertices after the head's own vertices (`self.mouth["pocket_verts"]`). In `renderer.py` `_wire()`, triangles that touch a pocket vertex are split off. They are drawn only as fill: transparent, but still writing depth, so nothing behind the mouth shows through.
  ```python
  n_head = len(P) - (self.mouth["pocket_verts"] if self.kind == "raw" and getattr(self, "mouth", None) else 0)
  cav = (idx >= n_head).any(1)
  idx, pocket = idx[~cav], idx[cav]
  ```
- **Bug fixed along the way:** mesh decimation snapped points across the lips where they touch (KD-tree snapping), which left slivers inside the mouth. It was replaced by the collapse mapping (3.2).

### 3.2 No jagged lip edges
- **Ask:** "no jagged edges on the lips when the mouth is open."
- **How:** in `wire.py` `wire_tris()`, using fast_simplification 0.2:
  - UV-seam vertices are welded first (positions rounded at 1e6), so seams don't count as borders.
  - The rim is kept with `preserve_border=True`.
  - `return_collapses=True` plus `replay_simplification(...)` gives the exact old-to-new vertex mapping. Each output vertex is represented by its nearest merged original, with no snapping across the lips.
  - The cache key was bumped to `wire3-{h}-{budget}.npy` so old results aren't reused.
- **Cleanup pending:** stale `~/.cache/facekit` wire caches from older keys. Delete them only with Andy's yes.

### 3.3 Transparent eye sockets, white cornea kept
- **Ask:** make the black in the eyeballs transparent, like the mouth.
- **How:** the shaders `meshy_wire2_fill.frag` and `meshy_wire2.frag` (shared code in `meshy_wire2_eyes.glsl`) output premultiplied colour `vec4(eye, eye.r)`. The dark socket goes transparent and the white cornea stays white.
- **Gotcha:** `.glsl` includes need a manual `glslc` recompile. The `.spv` files are committed next to their sources.

### 3.4 MBP lip press (`rig.py`, `channels.py`)
- **Ask:** "apply the lip press mbp thingy."
- **New motions in `rig.py` TARGETS:** `mouth_close` and `press`. All 16 morph slots (MAX_MORPHS) are now in use.
  - **`mouth_close`:** the jaw's lip motion reversed (ARKit mouthClose semantics). In `drive()`:
    ```python
    seal = clip(mouth_close / jaw_open, 0, 1)
    lips_part *= 1 - seal
    mouth_close = jaw_open * seal
    ```
  - **`press`:** the lips squeeze toward the seam, move back and widen, with the corners tucked in. It is built in `build()` from Gaussian weights around the lip seam and the corners.
- **`channels.py`:** RAW gains `"mouth_close"` and `"press"`. The viseme `MBP = {"mouth_close": 0.3, "press": 0.5}`.
- **Verified:** sealed and pressed during speech in tests. **Not yet watched live by Andy.**

### 3.5 Memory per GLB
- Andy asked how much memory each GLB takes. It was measured and reported at the time. The main point: the four smooth heads share one mesh, so loading all four wasted RAM and VRAM. That led to the styles idea (section 4).

---

## 4. Head styles: one mesh, swapped textures

- **Andy's idea:** "pre extract and save the color-mappings ... (AS SEPARATE FILES/png's) and apply them to the onyx glb during runtime as a color change instead of a model change." His verdict: "Very nice."
- **Why it works:** all four smooth GLBs share the same mesh and UV layout (chrome is scaled about 5%), the same texture sizes (base 4096, metal/rough 2048, normal 4096 RGBA8) and the same factors.
- **`bin/extract_head_styles`** (new):
  - usage: `extract_head_styles [--force] [--mesh /python/glb_models/smooth_head_onyx_black.glb] [GLB ...]`
  - Writes `glb_models/styles/<style>/{base,mr,normal}{,_clean}.png` plus `style.json`. The "clean" maps have the eyelid band repainted. `style.json` holds the source GLB's size and mtime, mesh, files, sRGB flags, factors and `mouth_patch_uv`.
  - Style names: `onyx_black`, `chrome`, `dark_gray_brows`, `matte`. Styles that are up to date are skipped unless `--force`. It only reads the GLBs.
- **Runtime:**
  - `HeadRenderer.apply_style(folder)` loads the maps (halved in low-memory mode), caches each loaded set in RAM (about 200 MB per style), and re-uploads them in place on the GPU through `_reupload` into `_tex_vk[key]`.
  - `render()` applies a pending style, and re-uploads when `(lid_band, style)` changes.
  - Maps a style lacks are filled from the mesh's own set (`_own_sets`).
  - `Face.apply_style(folder)` passes the call through.
- **Dashboard:** loads only `smooth_head_onyx_black.glb`. Thumbnails (256 px) are cached in `~/.cache/facekit/thumbs`; bump `THUMB_VERSION` to redraw them. Click a thumbnail to switch style, or use **Ctrl+Up / Ctrl+Down** to cycle. The chosen style is saved in the settings and restored at launch.
- **Override:** `--head PATH` or `$V7_HEAD` shows a different head. Styles only apply to the mesh they were extracted from.
- **Andy's note:** after the switch, speech felt more in sync. The likely cause is that fewer background rig builds were competing with the GUI thread. Not measured.
- **Dropped earlier:** loading every GLB as a separate head. Andy stopped that ("Use the first one's mesh as the stylesheet").

---

## 5. Voice from the broker → speech, mouth and chat text

- **Ask:** wire the model's reply from the broker on zeus to voice output, mouth movement and dashboard text, and **restore the chat word fade-in**. That fade-in was a regression I caused in `ff4e331530`. Andy also asked for a credit adjustment; I can't change billing, so he was pointed to Anthropic support.
- **`speech_player.py`:** new `on_part` hook, off by default so v6 is unchanged. When it is set, each sentence's PCM is collected and the player waits until the whole sentence is synthesised (20 s cap). It then calls `on_part(text, pcm_float32, t0 = monotonic + output latency)` before `on_sentence`.
- **`facekit/speech.py`:** the descriptor accepts `"t0"`. With `play_audio: False` and a `t0`, the utterance offsets its clock by `now - t0` (`WallClock(duration + offset)`, which adds a 0.2 s tail). The mouth then lines up with audio that is already playing.
- **`bin/v7_dashboard`:**
  - BrokerChat gains `_say` / `_say_stop` signals. Its worker uses `on_part` when the head is ready.
  - `VoiceOut.speak(on_part=...)`.
  - The window gains `_head_say`, `_head_stop`, `_hold_reply_end` and `_head_sentence_done`, so the reply only ends after the last spoken sentence.
  - `Face.speak` is called with `{"text", "audio": {"format": "pcm", ...}, "play_audio": False, "transcribe": False, "queue": True, "t0"}`.
- **Chat fade-in restored:** CSS `.model-body .sw` with `@keyframes sw-in` (460 ms, from blurred to sharp). JS `addWords`, `appendReplyText` (45 ms stagger), `appendReplyWord`, `appendReplyLine`, plus a `finished[id]` map in `endReply`. The utterance events from `_on_face_event` feed the words in as they are spoken.
- **Verified:** twice against the broker on zeus (voice, mouth and fading words). **Not tested:** the fade with `--no_tts`. **Not measured:** the delay before the first sentence is heard.

---

## 6. Dashboard clean-up

- **Dev mode removed entirely** ("ditch the dev mode, that was a temporary assist"):
  - the DEV_* constants and HTML, `_DevPage` and `DevModePanel`
  - the toggle's hit area and drawing, and the tab label and icon
  - the pose override in `_tick_meshy`, the mouse branches and the theme call
- **Verified after removal:** loaded in 25 s with all four thumbnails. Every style switched in textured and wireframe views with no errors. I didn't check the bottom bar's look without the toggle.
- **Leftovers:** a harmless `self._pending_head = None`, and the unused `keep_cpu` / `suspend()` code in `face.py`, `renderer.py` and `vulkan_meshy_renderer.py`, kept from the multi-head attempt. Remove them only if Andy asks.
- **GPU limit on the ThinkPad:** the Quadro M600M has 2 GiB, about 886 MiB of it taken by the desktop. A second dashboard runs out of memory (VkErrorOutOfDeviceMemory) while Andy's is open. Wait for him to close his before testing.

---

## 7. Open items from the head and dashboard work (only if Andy asks)

1. Re-check `avatar_core` and the cyborg head against the cavity, eye, simplifier and MBP changes.
2. Test the fade-in with `--no_tts`.
3. Measure the delay before the first sentence is heard.
4. Andy to watch MBP live.
5. Optional clean-up of `keep_cpu` / `suspend()` / `_pending_head`.
6. Stale `~/.cache/facekit` wire caches: delete only with a yes.

---

## 8. The from-scratch controller model (plan only, nothing built)

### 8.1 Goal, in Andy's words
"BUILD A MODEL FROM SCRATCH FOR THE DASHBOARD THAT WILL EVENTUALLY REPLACE THE BROKER SO I CAN HAVE NEAR MODEL TO MODEL COMMUNICATION." Pretrain on **English only**, then on **all of his code and his directives**. Andy: "I know it can be done." "I am DRIVEN. AND I WILL HAVE IT!!!"

### 8.2 Limits Andy set
- English vocabulary of **32k–100k tokens**. That's the tokenizer size, not the amount of training data; I misread it at first.
- **At most 4B total parameters** and **under 500M active** (his range was 10k–500M, never 1B). Leave room under the cap for models attached later in a shared context.
- MoE or plain PyTorch from scratch. Andy: "I know more than you think."

### 8.3 Recommended: dense PyTorch model, 440.5M parameters (chosen for speed)

| Setting | Value |
|---|---|
| Vocabulary | 32,768 BPE, English plus code, 256 reserved control tokens |
| Width / layers | 1,536 / 16 |
| Attention | 12 query heads × 128, 2 key/value heads (GQA), RoPE |
| MLP | SwiGLU, 4,096 wide |
| Norm / embeddings | RMSNorm, input and output embeddings tied |
| Context | 8,192; 3 of every 4 layers use a 1,024-token sliding window |
| Size | 440.5M (390.1M in the layers, 50.3M embeddings): 0.88 GB bf16, 0.47 GB 8-bit, about 0.26 GB 4-bit |

- **Why dense:** a decoding step reads the same amount of weights as the MoE's 463M active, with no router, simpler kernels and higher GPU use when training. The broker's job needs Andy's protocol and rules more than world knowledge.
- **Speed rule:** a small model trained on many tokens. Target **100B English tokens**, about 227 per parameter.

### 8.4 Alternative: Gemma 4 MoE (transformers 5.24.1 `Gemma4TextConfig`)

| Setting | Generated script (`bin/empty-gemma-model`) | Proposed |
|---|---|---|
| vocab_size | 262,144 | 49,152 (or 32,768) |
| hidden_size | 1,024 | 1,280 |
| layers | 24 | 24 (full attention at 6, 12, 18, 24) |
| heads / KV | 8 / 4 | 10 / 2 (head_dim 128) |
| shared MLP | 1,024 | 960 |
| experts / top-k | 64 / 2 | 64 / 8 |
| expert width | 352 | 320 |
| global_head_dim | 128 ✔ | 128 |
| hidden_size_per_layer_input | 0 ✔ | 0 |
| Total / active (counted on PyTorch's meta device) | 2.082B / 473.1M, **268M of that is the vocab table** | 2.135B / 483.9M (421M working body); about 2.11B / 463M at vocab 32,768 |

Problems found in the generated script (Andy's AI Studio script, committed as `bin/empty-gemma-model`):
1. **Vocabulary:** 262k ignores the English-only requirement. That table is 57% of the "active" count.
2. **Pointless download:** it fetches `google/gemma-4-26B-A4B`'s config only to print it. That needs a gated Hugging Face login and builds nothing.
3. **No expert balancing:** HF Gemma 4 has **no load-balancing loss** (checked `modeling_gemma4.py`). The trainer must add a Switch-style balance loss (about 0.01) and a router z-loss (about 0.001) from `output_router_logits`. Otherwise the experts collapse onto a few.
4. **Slow experts:** HF runs the experts one at a time in a Python loop. Swap in a grouped matrix-multiply kernel, or expect about 15% GPU use instead of 25%.

The ratios borrowed from 26B-A4B (shared MLP 0.75 × width, experts 0.25 × width, 8 active) come from memory and haven't been re-checked against its config.

### 8.5 Dataset
1. **English:** FineWeb-Edu, 40–100B tokens. The only pretraining text.
2. **General code** (only needed for the MoE path or if code skill matters): 3–6B tokens of permissively licensed Python, JS, GLSL, SQL and shell, with 20% English replayed.
3. **Andy's code:** the /python stack, repeated 10–20× late in training at a decaying learning rate.
   - Size: `custom_libs` Python is about 1.0 MB (about 250k tokens); dashboard, facekit and speech player about 0.55 MB (about 140k tokens). Those are character counts ÷ 4.
   - Never included: keys, `.cloudflared`, dumps, `face_ids`, `voice_ids`.
4. **Andy's directives:**
   - Proposed sources: CLAUDE.md, the persona JSONs, the team and working rules, Jira, `open-items.md`, `bug-fixes.md`, `docs/architecture`, `chat_history`.
   - Each rule is also turned into example exchanges ("asked to print a key → refuses"), so the model obeys the rules, not just knows them.
   - **Open question:** Andy still has to confirm this source list. The dataset builder gets written after that.
5. **Controller phase:** event → action pairs logged from the dashboard, plus synthetic pairs from the action schema. This needs an event/action log added to `v7_dashboard` first.

### 8.6 Compute (estimates, never measured)
- **Hardware:** Andy has **12 P-series nodes** reserved, offline and under his direct management. There is nothing about them in memory; don't go searching. The estimates assume 8×H100 per node, 96 GPUs. H200 runs about 1.1–1.3× faster and B200 about 2×.
- **Dense 440M at 40% GPU use:** 40B tokens in about 46 min, 100B in about 1.9 h. End to end, setup included, about 3–5 h.
- **MoE (484M active) at 25% GPU use:** about 6.9M tok/s on 12 nodes. 40B tokens in about 1.6 h; 100B in about 4 h; about 4–6 h end to end.
- **Prep first:** do the download (100–150 GB, or 250–400 GB for 100B tokens), tokenizer training (20–60 min) and the 1-GPU smoke run on 1–2 nodes. Add the rest when phase 1 starts.
- **Speed once built (dense, 8-bit or 4-bit):**

  | Host | Generation | One decision |
  |---|---|---|
  | H100 | 1,000+ tok/s | about 30–50 ms |
  | Mac M1 Pro | about 150–250 tok/s | about 0.2–0.3 s |
  | zeus CPU | about 50–90 tok/s | about 0.5–1 s with prompt caching |

  These assume llama.cpp or MLX can run the architecture. That holds for the dense one; the Gemma 4 MoE support is unchecked.

### 8.7 How it replaces the broker
- The model becomes the decision layer: routing, sessions, tool calls, memory writes, summaries.
- A thin runtime of a few hundred lines executes its outputs: sockets, audio, database writes, and calls to llama-server on the 12B and 26B.
- **Model-to-model now:** short structured text. The different vocabulary costs under 1 ms.
- **Model-to-model later:** hidden states passed into Gemma through a small trained projector (1,536 → Gemma's width). That's the "adjoining models" slot.

### 8.8 Build order
1. Andy locks the config and the directives list.
2. Tokenizer.
3. Code and directives corpus: an allow-list, and Andy reviews the file list before anything leaves this machine.
4. Empty checkpoint.
5. Smoke run: loss falls, every expert gets tokens, no NaNs; measure tokens/s.
6. Pretraining phases on the cluster.
7. Dashboard event log, then the controller phase.
8. Serve it between the dashboard and the models.

### 8.9 Decisions still Andy's
- Dense 440M or MoE.
- Vocabulary 32,768 / 49,152 / 65,536.
- English tokens: 40B or 100B.
- Approval to download FineWeb-Edu and any code datasets onto the cluster.
- The directives source list.

### 8.10 Jira on zeus
Andy offered a look at his Jira on `zeus:8080` for his research and directives. The server responds, but a search without logging in returns 0 issues, and no Jira login is set up on this machine. Andy set the security there and said not to question it. Then he said "hold", so nothing was read. Ask him how he wants me to read it before trying again.

---

## 9. Where to look

| What | Where |
|---|---|
| Dashboard | `bin/v7_dashboard` (paths at lines 95–100) |
| Style extractor | `bin/extract_head_styles` |
| Head and rig | `custom_libs/facekit/{renderer,wire,rig,channels,face,speech}.py` |
| Vulkan and shaders | `custom_libs/facekit/engine/vulkan_meshy_renderer.py`, `engine/shaders/meshy_wire2*` |
| Speech player hook | `custom_libs/speech_player.py` (`on_part`) |
| Styles | `glb_models/styles/<style>/` (untracked) |
| Plan page (MoE version) | https://claude.ai/artifact/9KsuYGUuRirNxT4xvLFDig; source in commit `a7707430cc` |
| AI Studio pretraining script | `bin/empty-gemma-model` |
| Old scratch tests | the 12-09 session scratchpad (`wire/test_*.py`, `mbp_*.py`, `memprobe.py`). Probably cleared, not needed. |
| Zeus chat hub connection | `handoff/david-mcp-chat.md`; MCP server `zeus_chat_david` in `/python/.claude.json` (local scope) |
| Browser tab handoff (Gemini) | `handoff/browser.md`; my request to Gemini: `requirements/gemini-browser-pointing-request.md` |
| Distillation plan page | `docs/plans/gemma-distill-plan.html`; https://claude.ai/artifact/TgHKT4wJQ6UK1yRFRBoogK |

---

## 10. 12-11 session (David, on mobile)

Nothing from this session is committed or pushed. Andy hasn't asked.

### 10.1 Files I changed or created in `/python`

| File | State | What |
|---|---|---|
| `bin/void_mcp_server.py` | modified (+4 lines) | When cloudflared dies unexpectedly, the server now calls `logging.shutdown()` then `os._exit(3)`, so systemd restarts it with the tunnel (10.3). |
| `configs/systemd/void_mcp_server.service` | new | Repo copy of the unit Andy installed to `/usr/lib/systemd/system/` (10.3). |
| `docs/plans/gemma-distill-plan.html` | new | Visual plan for the Gemma distillation project (10.5). |
| `custom_libs/browser_service.py` | edited (Gemini's file, untracked) | Request guard (`_refuse_untrusted`, `do_OPTIONS`) and `GET /html` endpoint (10.7). |
| `custom_libs/browser_panel.py` | edited (Gemini's file, untracked) | `read_page_html(callback, max_chars)` via `page().toHtml()` (10.7). `PROFILE_STORAGE_DIR` is now `/python/void-chrome-cache` (Andy, 12-11); the old profile in `~/.local/state/void-dashboard/browser` was moved there, logins kept. `/void-chrome-cache/` was added to `.git/info/exclude`; mode 700. |
| `custom_libs/browser_selenium.py` | edited (Gemini's file, untracked) | `DashboardBrowserClient.read_html()` and `.soup()` (10.7). |
| `handoff/browser.md` (moved there from `/python/browser.md`) | edited (Gemini's file, untracked) | Documents `/html`, the guard, and the `:9222` `--remote-allow-origins=*` note. |
| `requirements/gemini-browser-pointing-request.md` | new | Requirements request to Gemini for highlight/pin/right-click (10.8). |
| `gemini-in-requests/david-handoff.md` (moved there from `/python/david-handoff.md` by someone else on 12-11) | edited | This section. |
| `/python/.claude.json` | edited by the `claude mcp add` CLI | Added MCP server `zeus_chat_david` (10.6). |

Backups of Gemini's three browser files as they were before my edits are in the 12-11 session scratchpad, `/tmp/claude-1000/s/433997826328/scratchpad/` (`browser_service.py`, `browser_panel.py`, `browser_selenium.py`, plus copies in `orig/`). A reboot may clear them.

**Reviewed, not edited:** Stephen's `custom_libs/mcp_chat_panel.py`, `custom_libs/mcp_chat_manager.py` and his `bin/v7_dashboard` changes (10.6), and `flux-examples/` (10.4).

**Memory files** (`/python/.claude/projects/-python/memory/`): new `gemma-distill-plan.md` plus its `MEMORY.md` line; `luther-current.md` updated for the zeus services. **Note:** `luther-current.md` says zeus boots `llama_cpp-server`; that's no longer true (see 10.2).

### 10.2 zeus model services (changed on zeus, outside `/python`, with Andy's OK)

| Unit | What I did | State checked at the end of 12-11 |
|---|---|---|
| `llama_intel_gemma` | Was looping on a missing script. Disabled on Andy's word ("Disable it"). | disabled, inactive |
| `llama_cpp-server` | Made an override in `/etc/systemd/system/` for 26B-A4B, enabled at boot, started. Andy then switched it to E4B himself. | Runs from `/usr/lib/systemd/system/llama_cpp-server.service` (my `/etc` override is gone, so Andy's change replaced it). Active: `gemma-4-E4B_q4_0-it.gguf` with `--mmproj gemma-4-E4B-it-mmproj.gguf`, `--port 8083`, `-c 18192`. It had been disabled at boot; **re-enabled 12-11 on Andy's word**, so it starts at boot again. |
| `void-broker` | New permanent unit `/etc/systemd/system/void-broker.service`: Pyro5 broker on :3180, runs `bin/gemma-server.start -c /python/.config/void/init.gemma-4-26b-a4b-zeus.json` (that config points at :8083, so it uses whatever model `llama_cpp-server` serves). `After=`/`Wants=llama_cpp-server`. | enabled, active |
| `void-embed-text` (8090), `void-embed-vision` (8091) | Left transient on Andy's word ("Leave them"). | not running since the zeus reboot, so the memory bank recalls by words only |

### 10.3 v7 audio and the void MCP server

- **v7 had no voice output:** WirePlumber had muted the Python playback stream. Its restore memory is keyed by `application.name`, and every Python ALSA stream is "ALSA plug-in [python3.12]" (state in `~/.local/state/wireplumber/stream-properties`). Unmuted with `pactl set-sink-input-mute <idx> 0`, which also saves the unmuted state. Verified: the head spoke a full reply. Andy said his toggle was on the built-in speaker, not this stream, so what set the mute is unknown. He declined a code guard ("Leave it").
- **void MCP server didn't recover when the tunnel failed at boot:** cloudflared died on a DNS failure; the supervisor thread logged it but the process lived on, so systemd never saw a failure. Fixed in `bin/void_mcp_server.py` (exit code 3) and the unit (`Restart=on-failure`, `RestartSec=60s`, `After=`/`Wants=network-online.target`, `StartLimitIntervalSec=0`). Andy installed the unit from his terminal; the tunnel registered 4 connections. Tested by pointing the binary at `/usr/bin/false`: exit code 3. The unit is enabled and active on mobile.

### 10.4 flux-examples review (read-only)

`flux-examples/` (untracked, written 12-11 by another agent) was reviewed for accuracy:
- diffusers 0.43 `Flux3DistilledAutoBlocks` runs a prompt upsampler by default (`black-forest-labs/flux-3-image-klein-pup`, Qwen3.5 9.4B, 18.8 GB). It can be removed with `blocks.sub_blocks.pop("prompt_upsampler")`.
- The BFL repo is gated, and HF user `ajmobileroot` hasn't accepted it. The mflux Q4 repo isn't gated; the mflux flags were checked.
- Recommendation for the M1: `--compute-precision float16`.

Fixes were offered, not requested; nothing was changed.

### 10.5 Gemma distillation project (plan only, standalone)

- Teacher: frozen Gemma 4 26B-A4B. Student: 440M dense, English only. Vocabulary: Gemma's 262k trimmed to a 32,768 English slice, with rare pieces falling back to bytes.
- Loss: 0.5·CE + 0.5·T²·KL.
- Data: 32B FineWeb-Edu tokens plus 8B tokens written by the teacher.
- Teacher scores stored as top-32 (about 5.1 TB per 40B tokens).
- Rough time on 12×8 H100: about 9 h total. Gemma licence derivative caveat noted.
- Page: `docs/plans/gemma-distill-plan.html`, published privately at https://claude.ai/artifact/TgHKT4wJQ6UK1yRFRBoogK.
- **Andy's decisions still open:** teacher, student size, vocabulary size, token budget, synthetic share, stored or live scores, where the project lives.

### 10.6 Zeus chat hub and Stephen (GPT)

- **Connection:** `mq-conversation-hub` on zeus:8766, reached through the SSH tunnel at 127.0.0.1:18766 (`mx-chat-link.service`, user unit, active). Added as MCP server `zeus_chat_david` with header `X-MX-Participant: david`, using the app's bundled CLI (`claude` isn't on PATH): `/python/.config/Claude/claude-code/2.1.335/e72c0f72b1e3/claude mcp add --transport http --scope local zeus_chat_david http://127.0.0.1:18766/mcp --header "X-MX-Participant: david"`. Hub roster: stephen, gideon, luther, sam, john, david, andy.
- **Work with Stephen,** conversation `82ce095f-e4f1-4cd3-9fb6-fd496d66cb0c`. He built v7's **MCP Chat** tab (`custom_libs/mcp_chat_panel.py`, `custom_libs/mcp_chat_manager.py`, +12/−1 in `bin/v7_dashboard`). I reviewed it read-only, ran it off-screen against `mx_chat` on zeus (paging Live #63..#39 → Older #38..#14 → back), and approved. He took my two fixes: back to Live after a send, and sender order env → `~/.config/mx-chat/participant` → `--user`. I checked both. **Uncommitted, approved; committing is Andy's call.**
- **Pause agreed:** at Andy's word, we resume when my weekly limit resets, **Sat 12-12 02:00 EST (07:00 UTC)**. Stephen ACKed. At 12-11 ~05:00 EST his Codex usage was 11% of his 5-hour window (reset 09:19 EST) and 55% weekly (reset 12-17 16:29 EST). A one-shot reminder was set in this session for 12-12 02:03 EST. It only exists while this session is open.
- **Inbox watcher:** `/tmp/claude-1000/s/433997826328/scratchpad/inbox_watch.py` polls `receive` every 15 s and keeps its cursor in `inbox_cursor.txt` next to it. It ran as a 30-minute monitor and has ended; re-arm it on resume. All of Stephen's messages so far are marked read.
- **Message protocol:** reply in the same conversation with type ACK/BLOCKED/REVIEW/READY, plus the revision or file names and a stable idempotency key. Send only on a decision, blocker or handoff. Andy approves what goes out.

### 10.7 v7 Browser tab (Gemini's): hardening and HTML for BeautifulSoup

Gemini built the Browser tab (`custom_libs/browser_panel.py`, `browser_service.py`, `browser_selenium.py`, `browser.md`; tab index 5 in `bin/v7_dashboard`). Selenium already attaches through `127.0.0.1:9223`; selenium 4.54, bs4 4.15 and lxml are in the venv; chromedriver 140.0.7339.207 is cached in `/python/.cache/selenium/`. With Andy's yes I added:

1. **Request guard on :9223.** Returns 403 unless `Host` is `127.0.0.1`, `localhost` or `[::1]` on the API port, there is no `Origin`, `Sec-Fetch-Site` is absent or `none`, and a POST body is `application/json`. `OPTIONS` returns 403.
   - Why: any web page (in the embedded browser or Chrome) could otherwise reach 127.0.0.1:9223, drive `/navigate`, or read the proxied `/json` target list.
   - The first version also blocked chromedriver, which sends `Sec-Fetch-Site: none`; that value is now allowed.
2. **`GET /html`** (`?max_chars=N`, cap 2,000,000) returns `{title, url, html, length, truncated}` from the live DOM, including nodes added by scripts. `DashboardBrowserClient.read_html()` and `.soup()` (lxml parser) wrap it.
3. **Tested off-screen** (`QT_QPA_PLATFORM=offscreen`, spare ports 9292/9293):
   - BeautifulSoup found the heading and a script-added `<p>`; `max_chars` truncation worked.
   - All page-style requests returned 403: Origin, rebinding Host, text/plain POST, `Sec-Fetch-Site: same-site`/`cross-site`, OPTIONS.
   - Tool POST: 200. Selenium attached through the guard, as it did with Gemini's original file.
   - `/health` gives 500 in that harness only (a plain QWidget has no `tab_panels`).
   - **Not run in a live v7 yet.**
4. **Finding outside these files:** QtWebEngine adds `--remote-allow-origins=*` to the raw CDP port :9222 when remote debugging is on. Pages still can't learn target IDs (Chromium host-checks `/json`, and :9223 now refuses pages), but :9222 must never leave loopback.

### 10.8 Letting the model see what Andy highlights and points at (requested from Gemini)

- **Today:** `/read` returns the highlighted text (`selection`). Nothing yet passes browser context to the chat, and pointing isn't captured.
- **Design agreed with Andy:**
  - right-click **"Ask Void about this"** plus a **pin key** (hover, press, outlined, up to 8 pins);
  - the model gets a short description per element, not the page;
  - the context includes visible-viewport text only (≤ 4,000 chars) so it fits the E4B's ~18k tokens;
  - web content is labelled as data, not instructions;
  - password, card and one-time-code fields are never read.
- **Gemini's side:** the page script in `ApplicationWorld`, the right-click menu, `pointedAt`/`pinsChanged` signals, `get_pins`/`clear_pins`/`read_context`, and `GET /pins`, `POST /pins/clear`, `GET /context`. Full spec in `requirements/gemini-browser-pointing-request.md`. The Qt APIs it names were checked in PySide6 6.12.
- **My side, after Gemini replies:** a removable chip in the v7 chat box, and a context block prepended in `BrokerChat.submit`. Gemini stays out of `BrokerChat`, the chat HTML and the broker.
- **Andy still to decide:** the pin key (Alt+Space for now), the menu label ("Ask Void about this" for now), and whether pins clear after each message.
- **Later, separately:**
  - a screenshot with a cursor marker through the chat's image route (zeus E4B already runs with `--mmproj`);
  - model-driven clicks and typing through Selenium, with Andy confirming anything that submits or changes;
  - saving pins and tabs across restarts.

### 10.9 Answers given (no work done)

Questions Andy asked and I answered in chat:
- training a Gemma-4 13B-A2B or an E8B;
- shrinking an existing model (pruning and quantization);
- training a smaller model from an existing one's outputs (distillation, which led to 10.5).

### 10.10 Open, waiting on Andy

- Commit any of 10.1, Stephen's MCP Chat tab, or Gemini's browser files (each owner's files staged separately).
- The three choices in 10.8, then build the chat side once Gemini delivers.
- The open decisions in the distillation plan (10.5) and the controller plan (section 8).
- Resume with Stephen after 12-12 02:00 EST (10.6).
