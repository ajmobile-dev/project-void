# facekit

One face component for any head GLB, raw (unrigged) or rigged. It runs standalone (`FaceView`) or in place of
the dashboard's renderer. The GLB is never changed: everything is built in memory when it loads.

```python
from facekit import Face, FaceView

face = Face("head.glb")                 # auto_blink=True for idle blinking
face.set("smile", 0.6)                  # groups: blink, smile, frown, brow_up
face.set_many({"jaw": 0.3, "brow_up_L": 0.5, "viseme_OO": 0.8})
face.animate("head_yaw", 0.3, 0.8)      # channel, target, seconds (eased)
face.blink()                            # one blink, about 0.28 s
face.look_at((0.2, 0.1, 1.5))           # point in model space, (yaw, pitch) in rad, or None
face.express("happy", 0.8)              # neutral happy sad surprised angry thinking smirk
face.set_morph("hairBangsSway", 0.5)    # one of the model's own morph targets (face.morph_names())
face.speak({"text": "Hello."}, "hello.wav")   # descriptor + audio (path or bytes); returns an id
face.stop_speaking(); face.reset(0.3)
img = face.render(w, h)                 # QImage, or None if nothing changed / still loading
img = face.render(w, h, pose)           # dashboard pose dict, added to the channels
```

## Channels (`facekit.CHANNELS`)
Angles are in radians; everything else runs 0..1. `L` is the model's own left (+X), as in `eyeBlinkLeft`.

| group | channels |
|---|---|
| head | `head_yaw`, `head_pitch`, `head_roll` |
| eyes | `gaze_yaw`, `gaze_pitch`, `blink_L`, `blink_R`, `squint`, `wide` |
| brows | `brow_up_L`, `brow_up_R`, `brow_down` |
| mouth | `jaw`, `lips_part`, `mouth_close`, `smile_L/R`, `frown_L/R`, `pucker`, `funnel` |
| fine lips | `press`, `roll_lower`, `shrug_lower`, `stretch_L/R`, `upper_up_L/R` (ARKit-style rigs only) |
| speech | `viseme_SIL MBP FV TH TDNL SZ SHCH KGNG ER UH AA EE OO OH`. Each one adds its recipe of the channels above. |

`face.supported()` lists the channels the loaded model can show. A channel the model can't show is ignored.

## How the channels reach a model
- **Raw head** (no morphs, no skin), e.g. `smooth_head_onyx_black.glb`:
  - `features.py` finds the eyes and the lip seam from the sculpt.
  - `rig.py` builds 14 morph targets and cuts the mouth open.
  - `paint.py` repaints the lower-lid band.
  - The eyeballs are skinned to two eye joints, which carry the gaze.
  - Head turns rotate the model, including roll.
- **Rigged GLB**: channels drive the model's own morph targets by name (`channels.RIGGED`, ARKit names first)
  and its `Neck`/`Head` bones. Gaze uses `eyeLook*` shapes when the model has them.
- **Dashboard pose** (`{"bones", "morphs", "yaw", "pitch"}`): on a rigged GLB it passes straight through to
  the renderer. On a raw head its names become channels (`channels.ALIASES`, `channels.from_bones`).
- Drop-in attributes match the old renderer: `render(w, h, pose, mode)`, `zoom`, `failed`, `_ready`,
  `wire_supported`, `close()`.

## Standalone app: control from another program
```
/python/.venv/bin/python -m facekit.app [model.glb] [--port 8765] [--wander] [--no-idle] [--cpu]
```
`--cpu` renders without the GPU (Mesa's lavapipe Vulkan driver, anti-aliasing off). It suits light rigged
heads: `avatar_core.glb` runs at about 16 frames/s at 720x900 on the ThinkPad. The 830k-vertex onyx head
gets about 3 frames/s.
A window with the head (idle sway and blinks on), captions while it speaks, and an HTTP control server on
`127.0.0.1:8765`. Another address needs `--host` and `--token` (callers send `Authorization: Bearer <token>`).
Keys: drag/wheel view, W wireframe, R replay, Space blink, Esc stop.

Every command is `POST /v1/<command>` with a JSON object (`GET` works for `info`, `state`, `frame.png`, `events`):

| command | arguments | does |
|---|---|---|
| `info` | | model, kind, channels with ranges, supported channels, expressions, morphs, commands |
| `state` | | channel values, view, idle, speaking, current word |
| `set` | `{name, value}` or `{values: {...}}` | set channels (groups: blink smile frown brow_up) |
| `animate` | `{name, target, seconds}` or `{values, seconds}` | ease channels |
| `blink` | `{seconds?}` | one blink |
| `look_at` | `{target: null \| [yaw, pitch] \| [x, y, z], seconds?}` | point the eyes |
| `express` | `{name, amount?, seconds?}` | expression preset |
| `reset` | `{seconds?}` | everything to rest |
| `set_morph` | `{name, value}` or `{values}` | the model's own morph targets |
| `view` | `{yaw?, pitch?, zoom?, wire?}` | camera |
| `idle` | `{sway?, blink?, wander?}` | idle motion on/off |
| `speak` | `{descriptor?, text?, audio_path? \| audio_base64?}`, or multipart `descriptor` + `text` + `audio` | lip-sync and play |
| `stop` / `replay` | | stop speaking / say the last utterance again |
| `frame` | | the last frame as PNG (`GET /v1/frame.png`) |

Bad input returns 400 with `{"error": "..."}`. `GET /v1/events` is a Server-Sent Events stream:
`speech_queued`, `speech_start` (with the timed words), `word` (as each word is spoken), `speech_end`
(`reason`: done, stopped or error) and `error`.

```bash
curl -s localhost:8765/v1/express -d '{"name": "happy"}'
curl -s localhost:8765/v1/speak -d '{"descriptor": {"text": "Hello there."}, "audio_path": "/tmp/hello.wav"}'
curl -s localhost:8765/v1/speak -F descriptor='{"text": "Hello there."}' -F audio=@hello.wav
curl -sN localhost:8765/v1/events
```
Python (`client.py` uses only the standard library, so it can be copied anywhere):
```python
from facekit.client import FaceClient
face = FaceClient("http://127.0.0.1:8765")
face.express("happy"); face.look_at((0.2, 0.0))
uid = face.speak({"text": "Hello there."}, audio=open("hello.wav", "rb").read())   # or a path
face.wait_until_done(uid)
```
Command line: `python -m facekit.client speak --audio hello.wav --text "Hello there." --wait`.

## Speaking: the descriptor
`speak(descriptor, audio)` works like the dashboard's speak: the words are timed (Whisper, or the given
times), turned into phonemes with espeak-ng and then into the 14 visemes, and the mouth follows the audio
clock. The rules are the dashboard's: MBP seal (never skipped), silence gate, jaw cap 0.55, stress nods,
mouth_close <= jaw. The descriptor is JSON, and every key is optional:

```json
{
  "id": "utt-1",
  "text": "Hello there.",
  "words":   [{"start": 0.0, "end": 0.42, "word": "Hello"}],
  "visemes": [{"time": 0.0, "viseme": "TDNL"}, {"time": 0.1, "viseme": "OH"}],
  "marks":   [{"time": 0, "type": "word", "value": "Hello"}, {"time": 0, "type": "viseme", "value": "k"}],
  "audio": {"format": "wav", "sample_rate": 24000, "channels": 1, "sample_width": 2},
  "expression": {"smile": 0.3},
  "transcribe": true, "play_audio": true, "queue": false, "offset_ms": 0
}
```
- **Timing.** The first available source is used:
  1. `visemes` or `marks`: Amazon Polly speech marks (times in ms); Polly and Oculus/OVR viseme names work.
  2. `words` with times.
  3. `text` timed by Whisper (or spread over the voice's loudness when Whisper is missing).
  4. A Whisper transcription.
  5. The voice's loudness alone.
- **Audio.** A path or bytes:
  - WAV
  - raw PCM (set `audio.format: "pcm"` and the rate, channels and sample width)
  - mp3, ogg or flac (decoded with libsndfile, or ffmpeg)

  With no audio, the descriptor's times run silently. Use `"play_audio": false` when the caller plays the
  sound itself.
- **Other keys.**
  - `queue: true` waits for the current utterance instead of cutting it off.
  - `expression` holds those channels while the voice runs. Lower-face channels are damped by whichever
    sound owns the mouth.

## In the dashboard (step 4)
`/python/workspace/vulkan_window.py --facekit` (or `DASHBOARD_FACEKIT=1`) draws the head with `Face` and
speaks through `Face.speak`. Without the flag, the dashboard runs exactly as before.
- **What stays:** captions, the chat word stream, replay, `--speak`/`--speak-bytes`/`--text` and
  `--exit-after-speech`. The dashboard's animator still supplies idle sway, blinks and drag.
- **What's added:**
  - `--descriptor <json or .json path>`: speak with a descriptor.
  - `OverlayWindow.speak_descriptor(descriptor, audio)`: the same from code.
  - `--cpu`: render on the CPU. This also works without `--facekit`.

## Per-model profile: `<model>.profile.json` next to the GLB
Values are detected automatically, then corrected by hand (keys are documented in `profile.py`):
- `eyes`: the eye-opening curves, editable in `vulkan_viewer/raw_view.py`.
- `gaze`: angle limits.
- `limits`, `gain`: per-channel range and strength.
- `map`: which morphs each channel drives on a rigged GLB.
- `head.neck_share`.
- `visemes`: `"default"` or `"arkit"`. Without it, rigs with `mouthPressLeft` get the ARKit set, which shapes
  the lips with press, roll, stretch and upper-lip instead of mouth_close.

Lasso edits from the viewer are saved to `<model>.edits.json`, beside the profile. Set `$FACEKIT_PROFILES` to keep
all profiles in one folder instead. Feature detection results are a throwaway cache in `~/.cache/facekit`
(or `$FACEKIT_CACHE`).

## Files
| file | what it does |
|---|---|
| `face.py` | the `Face` class |
| `view.py` | `FaceView` widget |
| `speech.py` | descriptor, audio decoding, phoneme/viseme timeline, per-frame speech solver |
| `control.py` | every movement as a named JSON command (thread-safe), used by the server |
| `server.py`, `app.py`, `client.py` | HTTP control server, the standalone app, the Python client |
| `channels.py` | channel, viseme and name tables |
| `renderer.py` | `HeadRenderer`: the dashboard's Vulkan renderer plus roll, eye joints, re-uploads and the raw-head build |
| `rig.py`, `features.py`, `paint.py`, `profile.py` | raw-head build steps |
| `engine/` | copies of the dashboard's `vulkan_meshy_renderer.py`, `meshy_animation.py`, `meshy_visemes.py` and
  their shaders, so facekit needs nothing from `/python/workspace`. facekit's copies are the master. |

## Run
```
/python/.venv/bin/python -m facekit [model.glb]                 # window: auto blink, eyes wander
/python/.venv/bin/python -m facekit [model.glb ...] --check DIR # check images + supported channels + fps
```
These run from any folder: `/python/custom_libs` is on `PYTHONPATH`. The model defaults to `$FACEKIT_MODEL`,
else `/python/glb_models/smooth_head_onyx_black.glb`.

## Memory
- The GPU morph buffer stays dense (T × V × 32 bytes) because the dashboard's shader reads it that way.
- The CPU copy is sparse (`renderer.SparseDeltas`).
- The renderer log line `face rig: ...` gives how many vertices each target moves. That is the case for a
  sparse GPU layout later, which needs a shader change in the dashboard.
