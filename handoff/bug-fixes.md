# Vulkan Facial Animation & Lip-Sync Bug-Fix Specification

**Target Asset:** `/python/workspace/meshy_handoff/rigged/cyborg_avatar_rigged.glb` (31.3 MB, glTF 2.0)  
**Target Renderer:** `/python/workspace/vulkan_window.py` (Rightmost Column — Vulkan 3D Meshy Renderer)  
**Origin:** Optimal synthesis of the Meshy / Gemma 4 Argon viseme draft, live screencast visual/audio audit (`Screencast_20261206_015610.webm`), and direct binary inspection of `cyborg_avatar_rigged.glb`.

---

## 1. Live Rig Audit — Root Cause of the Single-Shape "Flappy" Mouth

Inspecting `/python/workspace/meshy_handoff/rigged/cyborg_avatar_rigged.glb` directly explains every visual artifact observed in the screencast:

* **Current GLB Inventory:**
  * `Meshes`: 1 (`Mesh0`, 1 primitive) · `Skins`: 1 · `Nodes`: 5 (including `Head`, `Neck`) · `Animations`: 0
  * **Existing Morph Targets (ONLY 4):** `['jawOpen', 'mouthClose', 'eyeBlinkLeft', 'eyeBlinkRight']`
* **Observed Screencast Defects & Exact Causes:**
  1. **Single-shape vertical jaw flap (no rounding/spreading):** The GLB currently has **only** `jawOpen` and `mouthClose` for the mouth—no `mouthFunnel`, `mouthPucker`, `mouthSmile`, `mouthStretch`, `mouthRollLower`, or `mouthUpperUp`. Any pipeline sending full ARKit names silently drops every shape except `jawOpen`.
  2. **Missing bilabial closures (`M`, `B`, `P`):** Words like *"Pretty"*, *"meet"*, *"myself"*, and *"Samantha"* stayed continuously open because RMS-driven envelopes never force a hard `60–80 ms` closure on `M/B/P`.
  3. **Post-line stray openings:** Brief mouth pops during silent pauses after lines finish (e.g., after *"Hello, I'm here"* and *"Yes"*) caused by breath/noise-floor bleed without a VAD/silence gate.
  4. **Dynamic range skew:** Quiet nasal syllables (*"Um..."*) under-trigger while short unstressed words (*"Cause I"*, *"Yes"*) over-open nearly as wide as stressed open vowels.
  5. **Empty mouth interior & static upper lip:** Wide openings expose a flat dark void with zero upper teeth hint and no upper-lip lift.
* **What Already Works Well (Do Not Break):**
  * Macro phrase onset/offset timing is tightly locked to audio.
  * The hinged jaw/chin arc in left and right profile views rotates cleanly like a real mandible rather than stretching the lower lip alone.

---

## 2. Five Bugs Fixed From the Meshy / Gemma 4 Argon Draft

| # | Bug in Draft | Fix Applied Here |
| :--- | :--- | :--- |
| **1** | Claimed **14** visemes, listed only **10** (missing Silence, Schwa, Velars, and `S/Z` vs. `SH/CH` split). | Completed all **14 visemes** so unstressed syllables (*"the"*, *"um"*) stop falling back to wide `AA/AH`. |
| **2** | Conversational `jawOpen` set to **`0.7–1.0`** (scream/yawn range). | Capped conversational `AA/AH` at **`0.45–0.65`** and `OH/AO` at **`0.35–0.50`**; reserve `0.75+` strictly for shouting/gasping emotes. |
| **3** | Bilabials drove `mouthClose: 0.9–1.0` + `jawOpen: 0.05–0.15`, which causes lip-mesh interpenetration on non-corrective rigs. | Drive bilabials with `jawOpen: 0.0`, `mouthPressLeft/Right: 0.35–0.50`, `mouthRollLower: 0.15–0.25`; apply `mouthClose` **only** proportionally when `jawOpen > 0`, and never above `jawOpen` (see Section 7.1 — on this rig `mouthClose` is the exact negative of the `jawOpen` lip delta, so a "seal lock" with the jaw shut drives the lower lip *through* the upper lip). |
| **4** | Blind additive emote clamping $\text{clamp}(\text{BaseEmote}_i + \text{SpeechViseme}_i, 0, 1)$ twists the mouth when a smiling emote collides with an `OO` pucker. | Keep **upper-face emotes** (brows, eyes, cheeks) at `100%`, and **attenuate antagonistic lower-face emotes** by viseme lock priority during speech. |
| **5** | Put an **LLM in the per-phoneme timestamp loop** (Step 4). | **Forbidden for live speech.** LLMs hallucinate millisecond timestamps and add huge latency. Split responsibilities cleanly (Section 5). |

---

## 3. Complete 14-Viseme Phoneme-to-Shape Reference

Each row specifies **both**:
* **Full ARKit Target Recipe** (once the 8 priority morph targets in Section 6 are baked into `cyborg_avatar_rigged.glb`), and
* **4-Target Immediate Fallback** (usable **today** on the unmodified `cyborg_avatar_rigged.glb` containing `jawOpen` and `mouthClose`).

| # | Viseme ID | Phonemes (ARPAbet / IPA) | Examples | Lock Priority | Full ARKit Recipe (Conversational) | 4-Target Immediate Fallback (`jawOpen`, `mouthClose`) |
| :-: | :--- | :--- | :--- | :---: | :--- | :--- |
| **1** | `SIL` | Silence / Pause | *(rest)* | High | All speech weights `0.0` | `jawOpen: 0.00`, `mouthClose: 0.00` |
| **2** | `MBP` | `M, B, P` (`/m, b, p/`) | *Mom, Ball, Pretty* | **CRITICAL (1.0)** | `jawOpen: 0.00`, `mouthPressL/R: 0.45`, `mouthRollLower: 0.20`, `mouthClose: 0.00` | `jawOpen: 0.00`, `mouthClose: 0.00` *(rest pose is already sealed; snap to it, unfiltered, and hold 60–80 ms)* |
| **3** | `FV` | `F, V` (`/f, v/`) | *Five, Valve, Self* | **HIGH (0.9)** | `jawOpen: 0.10`, `mouthRollLower: 0.45`, `mouthShrugLower: 0.55`, `mouthUpperUpL/R: 0.18` | `jawOpen: 0.10`, `mouthClose: 0.08` *(chin drops, lower lip stays up at the teeth)* |
| **4** | `TH` | `TH, DH` (`/θ, ð/`) | *Think, That* | Med (0.6) | `jawOpen: 0.18`, `tongueOut: 0.45` *(if present)*, `mouthUpperUpL/R: 0.10` | `jawOpen: 0.16`, `mouthClose: 0.05` |
| **5** | `TDNL` | `T, D, N, L` (`/t, d, n, l/`) | *Top, Nice, Light* | Med (0.5) | `jawOpen: 0.14`, `mouthUpperUpL/R: 0.12` | `jawOpen: 0.14`, `mouthClose: 0.05` |
| **6** | `SZ` | `S, Z` (`/s, z/`) | *Sun, Sound, Yes* | High (0.8) | `jawOpen: 0.08`, `mouthStretchL/R: 0.30`, `mouthUpperUpL/R: 0.15` | `jawOpen: 0.10`, `mouthClose: 0.06` |
| **7** | `SHCH` | `SH, ZH, CH, JH` (`/ʃ, ʒ, tʃ, dʒ/`) | *Ship, Actually, Joy* | High (0.8) | `jawOpen: 0.14`, `mouthFunnel: 0.55`, `mouthPucker: 0.25`, `mouthUpperUpL/R: 0.15` | `jawOpen: 0.15`, `mouthClose: 0.10` |
| **8** | `KGNG` | `K, G, NG, HH` (`/k, g, ŋ, h/`) | *Cause, Gave, Doing* | Low (0.4) | `jawOpen: 0.22`, `mouthStretchL/R: 0.10` | `jawOpen: 0.22`, `mouthClose: 0.00` |
| **9** | `ER` | `ER, R` (`/ɹ, ɝ/`) | *Her, Bird, Really* | Med (0.6) | `jawOpen: 0.22`, `mouthFunnel: 0.45`, `mouthPucker: 0.35` | `jawOpen: 0.22`, `mouthClose: 0.05` |
| **10** | `UH` | `AH, EH, UH` (`/ə, ʌ, ɛ, ʊ/`) | *The, Um, Good* | Low (0.4) | `jawOpen: 0.24`, `mouthStretchL/R: 0.10` | `jawOpen: 0.24`, `mouthClose: 0.00` |
| **11** | `AA` | `AA, AE, AW, AY` (`/ɑ, æ, aʊ, aɪ/`) | *Father, Cat, I* | High (0.7) | `jawOpen: 0.52` *(cap 0.65)*, `mouthStretchL/R: 0.15`, `mouthUpperUpL/R: 0.10` | `jawOpen: 0.52`, `mouthClose: 0.00` |
| **12** | `EE` | `IY, IH, EY` (`/i, ɪ, eɪ/`) | *Meet, Really, Say* | High (0.7) | `jawOpen: 0.26`, `mouthSmileL/R: 0.42`, `mouthStretchL/R: 0.45` | `jawOpen: 0.26`, `mouthClose: 0.00` |
| **13** | `OO` | `UW, W` (`/u, w/`) | *You, Doing, Too* | High (0.85) | `jawOpen: 0.18`, `mouthPucker: 0.85`, `mouthFunnel: 0.35` | `jawOpen: 0.18`, `mouthClose: 0.15` |
| **14** | `OH` | `OW, AO, OY` (`/oʊ, ɔ, ɔɪ/`) | *Hello, Go, Thought* | High (0.75) | `jawOpen: 0.42` *(cap 0.50)*, `mouthFunnel: 0.72`, `mouthPucker: 0.30` | `jawOpen: 0.40`, `mouthClose: 0.00` |

> **Diphthong Rule:** Split compound vowels across their duration (`AY` → `AA` 65% + `EE` 35%; `AW` → `AA` 60% + `OO` 40%; `OW` → `OH` 65% + `OO` 35%; `OY` → `OH` 55% + `EE` 45%).

---

## 4. Speech Physics, Coarticulation & Emote Blending Math

### 4.1 Rule 1 — Lookahead Coarticulation & Asymmetrical Filter
1. **Anticipation (Lookahead `40–70 ms`):** Before a rounded (`OO`, `OH`, `ER`, `SHCH`) or spread (`EE`) vowel begins, start ramping its lip-shape weights (`mouthPucker`, `mouthFunnel`, `mouthSmile`, `mouthStretch`) during the preceding consonant—*unless* the current phoneme is a `CRITICAL` bilabial (`MBP`), which holds lip seal until release.
2. **Bilabial Lock Floor:** Every `MBP` phoneme **MUST** hold full closure (`jawOpen = 0.0`, `mouthClose/mouthPress` locked) for at least **`60 ms`**, even in fast speech, so the eye registers the consonant hit.
3. **Asymmetrical Smoothing (Per-Target Exponential Filter at 60 FPS):**
   * **Attack (weight rising):** $\tau_{\text{attack}} = 25\text{ ms}$ (snappy consonant/syllable onset).
   * **Decay (weight falling):** $\tau_{\text{decay}} = 60\text{ ms}$ (smooth, organic relaxation).
   * **Exception for `MBP` closure:** Force $\tau_{\text{attack}} = 15\text{ ms}$ on `mouthClose` / `jawOpen → 0` so closures never lag behind the audio plosive.

### 4.2 Rule 2 — Dynamic Range Compression & Silence Gate (Fixes Stray Pops & Quiet `"Um"`)
* **VAD / Noise Gate:** Gate speech animation off whenever RMS stays below the calibrated silence floor (or TTS playback is inactive), with a `100 ms` holdover tail decaying smoothly to `SIL`. This eliminates the `0:12.6` and `0:21.0` post-line breath pops.
* **Non-Linear Energy Compression (when modulating with audio amplitude):**
  $$\text{gain} = \operatorname{clamp}\!\left(\left(\frac{\text{rms} - \text{floor}}{\text{ceil} - \text{floor}}\right)^{0.65},\ 0.0,\ 1.0\right)$$
  The `0.65` gamma lifts quiet nasal syllables (*"Um..."*) into visible motion while preventing short stressed bursts (*"Yes"*, *"Cause I"*) from slamming `jawOpen` to `1.0`.

### 4.3 Rule 3 — Split Upper/Lower Emote Layering (No Mouth Twist)
Never blindly add `BaseEmote + SpeechViseme` on lower-face targets:
* **Upper Face (`eyeBlink*`, `brow*`, `eyeSquint*`, `cheek*`):** Always pass through at `100%` of `BaseEmote` plus procedural micro-blinks (`2.5–5.0 s` interval, `140 ms` blink duration) and subtle `Head`/`Neck` micro-sway.
* **Lower Face (Mouth & Jaw):** Attenuate the baseline emotion mouth offset by the active viseme's `LockPriority` ($L \in [0, 1]$):
  $$\text{Final}_i = \operatorname{clamp}\!\Big(\text{BaseEmote}_i \cdot (1 - 0.70 \cdot L) + \text{SpeechViseme}_i,\ 0.0,\ 1.0\Big)$$
  Result: A smiling avatar stays warm during relaxed vowels (`L = 0.4`), but `MBP` (`L = 1.0`) and `OO` (`L = 0.85`) override the smile corners cleanly without grimacing.

---

## 5. Real-Time Pipeline Architecture (No LLM in the Frame Loop)

| Stage | Owner | Cadence / Latency | Responsibility |
| :--- | :--- | :--- | :--- |
| **1. Emotion Baseline** | LLM (`emote_inference`) | Once per turn / sentence | Emits high-level `BaseEmote` weights (e.g., `happy: 0.35`, `focused: 0.5`). **Never** emits per-syllable timestamps. |
| **2. Phoneme Timeline** | TTS Phonemizer / Forced Aligner *(or 3-band Formant + VAD Classifier fallback)* | Deterministic, **`< 5 ms`** | Emits exact audio-locked `(start_ms, end_ms, viseme_id, lock_priority)` events synchronized to the live audio playback clock. |
| **3. Viseme Solver & Blender** | Vulkan Renderer Engine (`60 FPS`) | Per frame (`~16.6 ms`) | Evaluates active viseme + `50 ms` lookahead coarticulation → applies Rule 3 emote attenuation → runs `25 ms / 60 ms` asymmetrical filter → uploads final morph weights to GPU. |

> **Offline Testing Mode Only:** An LLM may still be used *offline* to author scripted JSON viseme test timelines for QA phrases (e.g., *"Pretty good actually, it's really nice to meet you"*), using the 14-viseme table in Section 3.

---

## 6. Priority Upgrade Backlog for `cyborg_avatar_rigged.glb`

### Phase A — Immediate Runtime Fixes (Zero Mesh Changes Required)
1. Implement the 14-viseme solver using the **4-Target Immediate Fallback** column (`jawOpen`, `mouthClose`, `eyeBlinkLeft`, `eyeBlinkRight`).
2. Enforce the **`60–80 ms` `MBP` bilabial seal lock**, **VAD/silence noise gate**, **`0.65` gamma compression**, and **conversational `jawOpen` cap (`0.55`)** — this is the single cap for Phase A; the `0.65` / `0.50` caps in Section 3 apply only after Phase B. The current code peaks at `0.90` (`meshy_animation.py:53`, `* 0.9`).
3. Drive subtle `Head` / `Neck` pitch/yaw cadence tied to phrase stress so speech doesn't look statue-stiff.

### Phase B — Offline GLB Morph Target Upgrade (Unlocks True Lip-Sync)
Bake these **8 high-leverage morph targets** into `/python/workspace/meshy_handoff/rigged/cyborg_avatar_rigged.glb` (preserving the existing clean hinged `jawOpen` and `eyeBlink*` targets):
1. `mouthFunnel` (`OH`, `SHCH`, `ER`)
2. `mouthPucker` (`OO`, `OH`, `ER`)
3. `mouthSmileLeft` & `mouthSmileRight` (`EE`, emotional baseline)
4. `mouthStretchLeft` & `mouthStretchRight` (`EE`, `SZ`, `AA`)
5. `mouthRollLower` (`MBP`, `FV`)
6. `mouthUpperUpLeft` & `mouthUpperUpRight` (`FV`, `SZ`, `AA` — eliminates rigid upper lip)
7. `mouthPressLeft` & `mouthPressRight` (`MBP` crisp lip contact)
8. **Recessed Upper Teeth & Shaded Inner Mouth Cavity:** Add a subtle recessed upper dental arch and shaded interior behind the lip seam so wide vowels (`AA`, `OH`) read as 3D anatomy instead of a flat black void.

### Phase C — Verification QA Phrase Checklist
Before signing off on any lip-sync update, record and visually verify these 4 stress phrases from front and 3/4 profile angles:
* *"Pretty good, nice to meet you, I'm Samantha."* — verifies **bilabial `P/M` hard seals** (`Pretty`, `meet`, `I'm`, `Samantha`).
* *"How are you doing? Good, how about you?"* — verifies **`OO` / `OH` lip rounding & coarticulation** (`you`, `doing`, `about`).
* *"Um... yes, actually, I gave it to myself."* — verifies **quiet nasal lift (`Um`)**, **no post-line breath pop after `yes`**, and **`FV` / `SHCH` shaping** (`actually`, `gave`, `myself`).
* *Silent 2-second idle pause after speech* — verifies **zero stray openings** and natural procedural eye blinks.

---

## 7. Reviewer Addendum — Corrections Verified Against the Code (2026-12-06)

Reviewed: `workspace/meshy_animation.py` (incl. uncommitted Captions/Whisper work), `workspace/vulkan_window.py`, `workspace/vulkan_meshy_renderer.py`, `workspace/shaders/meshy_model.vert/.frag`, `workspace/meshy_handoff/tools/build_rigged_avatar.py`. These items override anything above that conflicts.

### 7.1 `mouthClose` is a corrective shape — rule: `0 ≤ mouthClose ≤ jawOpen`
`build_rigged_avatar.py:293` builds `mouthClose = base − (jawOpen − base) × lip_w`, i.e. the exact negative of the jaw's lower-lip delta (ARKit semantics). Net lower-lip opening = `jawOpen − mouthClose`. With `jawOpen = 0`, any `mouthClose > 0` rotates the lower lip *up past rest* into the upper lip (max delta 0.105 units). The rest pose is already a closed seal, so:
* `MBP` = `jawOpen 0, mouthClose 0`, snapped (no filter) — table row fixed.
* Every fallback row must satisfy `mouthClose ≤ jawOpen`; clamp it in the solver as a final step, after filtering, every frame.
* Use `mouthClose` only for "chin drops, lips stay near-closed" (`FV`, `SZ`, `OO`).

### 7.2 The renderer silently drops morph targets beyond 8
`vulkan_meshy_renderer.py:27` `MAX_MORPHS = 8`, `:119` slices `targets[:MAX_MORPHS]`, and both shaders declare `vec4 morphWeights[2]`. Phase B adds 11–13 targets (4 existing + 11 in 6.B, plus `mouthShrugLower` and `tongueOut` used in Section 3 recipes) → up to 17. Before baking Phase B:
1. `MAX_MORPHS = 16`, `morphWeights[4]` in **both** `meshy_model.vert` and `meshy_model.frag`, `UBO_SIZE = 784`; recompile SPIR-V (`glslc`). The `assert len(blob) == UBO_SIZE` at `:634` will catch a mismatch.
2. Either add `mouthShrugLower` to the 6.B list and drop `tongueOut` from the `TH` recipe, or keep 16 and document which one is excluded. Do not exceed 16.
3. In `render()` (`:630`), log once per unknown morph name in `pose["morphs"]` so dropped ARKit names are visible instead of silent.

### 7.3 Frame rate is 30, not 60
`vulkan_window.py:70` `MESHY_FRAME_MS = 33`; measured 31 fps on the Quadro M600M. A 60 ms `MBP` hold is ~2 frames and a 15 ms attack is less than one frame. Make the solver frame-rate independent:
* Filter with `alpha = 1 − exp(−dt / τ)` (replace `min(1, dt × rate)` at `meshy_animation.py:382–383`).
* **No-skip rule:** each frame, query the timeline over `(t_prev, t_now + dt/2]`; if any `MBP` window overlaps, output the closed pose for this frame. Otherwise short bilabials fall between frames and vanish.
* Try `MESHY_FRAME_MS = 16` and report measured fps; keep 33 if the readback can't sustain it.

### 7.4 Stage 2 (phoneme timeline) — use what is already installed
No phonemizer exists in the code; `g2p_en`, `phonemizer`, `nltk` are **not** installed. Available now: `faster_whisper` (word timestamps, already computed in `CaptionJob` **before** playback starts) and `/usr/bin/espeak-ng`. Build Phase A as:
1. Word spans from `Captions` (text timed by Whisper).
2. Per word, `espeak-ng -q --ipa -v en-us "<word>"` (cache per word; batch the whole line in one call for speed) → IPA phonemes (e.g. `pɹˈɪɾi` for *pretty*).
3. Spread phonemes across the word span: vowels weight 2, consonants 1, `MBP` minimum 60 ms (steal time from the neighbouring vowel).
4. Map IPA → viseme with an explicit table; note espeak emits `ɾ` (flap → `TDNL`), `ɹ` (→ `ER`), `ː` length marks and stress marks `ˈ ˌ` (strip, but use stress to scale vowel `jawOpen` ±15%).
5. Put the solver in a new `workspace/meshy_visemes.py`; `MeshyAnimator.pose()` asks it for weights at `voice.elapsed`. Keep `set_jaw()` / `set_blink()` overrides working.
The whole timeline is known before audio starts, so lookahead coarticulation is a simple timeline query, not a prediction.

### 7.5 Silence gate: use word spans first, RMS second
Outside every Whisper word span (± 40 ms) → `SIL`, with the 100 ms decay. This removes post-line pops independently of loudness. Current code has no absolute floor: `meshy_animation.py:51–53` normalises to the clip's 95th-percentile RMS and subtracts 12 %, so any breath above 12 % of peak opens the jaw. If RMS is still used for gain, take `floor` from the clip's 20th-percentile RMS (or −50 dBFS, whichever is higher).

### 7.6 What the 0.65-gamma gain may touch
Gain scales only the `jawOpen` of vowel visemes, mapped to `0.6 + 0.4 × gain` (a quiet vowel still shapes; silence is handled by 7.5). It never scales `MBP` closures or `mouthClose`.

### 7.7 Audio/visual clock
`VoicePlayer.elapsed` (`meshy_animation.py:157–159`) is a `QElapsedTimer` started at `sink.start()`, not the audio clock; device buffer latency (typically 20–100 ms on PipeWire) shifts every viseme late or early — enough to miss a 60 ms seal. Use `sink.processedUSecs()/1e6 − sink.bufferSize()/(rate × channels × 2)` while a sink exists, keep the timer as the no-audio fallback, and add a tunable `LIPSYNC_OFFSET_MS` (default 0). Verify with a clap/"pa-pa-pa" recording.

### 7.8 Smaller items
* Head nod is tied to the jaw (`meshy_animation.py:387`, `+0.05 × jaw`); with crisp visemes this bobs the head per syllable. Drive pitch from phrase/word stress (Phase A item 3) and drop the jaw coupling.
* Blink is 220 ms (`0.07 + 0.04 + 0.11`) vs. 140 ms in 4.3; use `0.05 / 0.03 / 0.07` (150 ms). Interval 2.5–4.5 s is fine.
* Rule 3 (emote layering) has no targets to act on until Phase B (no brow/cheek/smile morphs exist) and no `emote_inference` caller exists in this code; implement the math but expect it to be inert in Phase A.
* Diphthong rule overrides the single-viseme rows for `AY, AW, OW, OY`.
* `meshy_handoff/AvatarAnimationController.hpp` has the only existing phoneme mapping; the Python app does not use it. Its `mouthClose ≤ jawOpen` handling (lines 132–136) agrees with 7.1 and may be reused, but do **not** port its vowel ranges: `jawOpen = vol × 1.4` clamped to `1.0` (line 124) breaks the 0.55 cap. Section 3 is the mapping to implement.
* `meshy_animation.py` / `vulkan_window.py` have uncommitted changes (Captions, Whisper) — commit them before starting Phase A so the review baseline is fixed.

### 7.9 Acceptance numbers (add to Phase C)
* `jawOpen` max ≤ 0.55 over all four QA phrases (the stats line in `vulkan_window.py:2118` already prints it).
* Every `M/B/P` in the QA phrases shows ≥ 2 consecutive frames with `jawOpen − mouthClose ≤ 0.02`; log these per phoneme.
* `mouthClose > jawOpen` never occurs (assert in the solver in debug runs).
* In the 2 s idle after speech, `jawOpen` stays 0.00.
