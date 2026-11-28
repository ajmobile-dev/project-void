# Prerequisite installers

One command sets up any machine Project Void runs on. Each file here is also in `bin/`, so either
path works.

```bash
bash /python/bin/setup-prereqs.sh
```

`setup-prereqs.sh` detects the machine and runs one of these:

| Machine | Script | What it installs |
|---|---|---|
| EC2 G series (g4dn T4, g5 A10G, g6 L4, g6e L40S, g7/g7e Blackwell), any Linux x86-64 with an NVIDIA GPU | `setup-prereqs-nvidia-ec2.sh` | CUDA 13 PyTorch, onnxruntime-gpu, TensorRT, bitsandbytes, llama-cpp-python and llama-server built for sm 75, 86, 89 and 120, Ditto, Steve's voice-training venv |
| Linux x86-64 without an NVIDIA GPU (ThinkPad, zeus, CPU VMs); Fedora or Ubuntu | `setup-prereqs-cpu-x86_64.sh` | CPU PyTorch (no CUDA libraries), onnxruntime, llama-cpp-python and llama-server for this CPU |
| macOS 14+ on Apple silicon | `setup-prereqs-apple.sh` | Homebrew packages, PyTorch with Metal (MPS), onnxruntime (CoreML), llama-cpp-python with Metal, llama-server from Homebrew |

All three install the same shared stack into `/python/.venv` (Python 3.12): Pyro5 services, cloud APIs,
transformers, speech (RealtimeSTT, Pocket-TTS, XTTS, Whisper, speaker ID), vision (OpenCV, MediaPipe,
insightface, face_recognition), UI (PyQt6, PySide6, OpenGL, imgui) and documents. Each run finishes by importing
every module the code uses and listing anything missing.

## macOS: /python

The repo on the Mac is the python user's home, `/Users/python`. The disk root on macOS is read-only, so
`mkdir /python` fails even with sudo. `setup-prereqs-apple.sh` adds `python<TAB>Users/python` to
`/etc/synthetic.conf` instead (sudo asks for the password once; SIP stays on) and asks macOS to create the link
at once; otherwise it appears after the next reboot. Run the script in Terminal on the Mac, not over ssh, so sudo
can ask. It also reuses an existing Homebrew, Xcode command-line tools and Python 3.12, and lists only the shell
setup lines your login files lack.

## Running Gemma on the Mac

Measured on the MacBook Pro (M1 Pro, 16 GB), 2026-11-28. Every layer runs on the GPU, with flash attention
and an f16 KV cache. f16 writes 30-40% faster than q8_0 on this Mac.

| Script | Model | Writes | Image question |
|---|---|---|---|
| `bin/start-apple_gemma-e2b` | Gemma 4 E2B + projector | 75 tokens/s | about 5 s |
| `bin/start-apple_gemma-e4b` | Gemma 4 E4B + projector | 45 tokens/s | about 7 s |

Both serve `http://127.0.0.1:8080` (`PORT`, `HOST`, `CTX`, `NO_VISION=1` change that) and use Homebrew's
llama-server. The 12B also fits (18 tokens/s). The 26B does not fit in 16 GB.

To start Gemma at every boot as a launchd service (the macOS counterpart of a systemd unit), run in Terminal on the
Mac. It installs E4B, which passed all 33 `bin/gemma4_server_harness.py` cases; add `MODEL=e2b` after `sudo` for the
faster, less accurate E2B:

```bash
sudo /python/bin/install-apple_gemma-service
```

`status`, `logs`, `restart` and `uninstall` manage it; `--help` lists the systemctl equivalents.

## EC2 G series: the order

1. `bin/setup1-sysreqs.sh` (Sam's, root): Fedora update, base packages, repo in `/python`. Reboot.
2. `bin/setup2-projectreqs.sh` (Sam's, root): NVIDIA driver from RPM Fusion, CUDA toolkit, the boot-time
   `delores-gpu-check` service. Reboot. (`setup-prereqs-nvidia-ec2.sh` runs this for you if the driver is missing.)
3. `bin/setup-prereqs.sh`: everything else.

For an image built on a machine without a GPU, use `ALLOW_NO_GPU=1`. The image then carries the CUDA builds,
and `delores-gpu-check` loads and verifies the driver on whichever instance boots it (Sam's design).

## Files

| File | Contents |
|---|---|
| `prereqs-torch.txt` | torch 2.15.0, torchvision 0.29.2, torchaudio 2.11.1. Installed first, then held fixed for every other layer |
| `prereqs-core.txt` | Pyro5, broker and API clients, web, documents, databases, smart home (no GPU) |
| `prereqs-media.txt` | Audio, speech, video, images, UI, LivePortrait/Ditto helpers |
| `prereqs-ml.txt` | transformers 5.24.1, peft 0.22, trl 1.19, datasets 5.2, accelerate 1.16, diffusers, speechbrain, pyannote, insightface |
| `prereqs-linux.txt` | pulsectl, pyalsaaudio, PyGObject |
| `prereqs-nvidia.txt` / `prereqs-cpu.txt` / `prereqs-apple.txt` | The platform's onnxruntime, plus TensorRT, bitsandbytes and NVML on NVIDIA |
| `prereqs-nodeps.txt` | `ggml`, installed without dependencies (PyPI's ggml 0.0.3 pins pandas 0.24.2) |
| `prereqs-git.txt` | face_recognition's model files from git |
| `prereqs-lib.sh` | The shared functions |
| `fetch_core_models.py` | Restores `/python/core_models` from `core_models.list` and `core_models.sources` |
| `instructions.txt` | Andy's brief and the list of setup scripts these were built from |

## Options (environment variables)

| Variable | Effect |
|---|---|
| `PROFILE=broker` | Core packages only, no torch (Sam's rule for the broker tier) |
| `FRESH=1` | Delete and recreate the venv first |
| `VENV=…`, `PYTHON=…` | Another venv or interpreter (default `/python/.venv`, `python3.12`) |
| `SKIP_SYSTEM=1` | Don't install OS packages (no sudo needed) |
| `SKIP_LLAMA_SERVER=1`, `SKIP_DLIB=1` | Skip the llama-server build, or face_recognition (dlib compiles for 5-15 minutes) |
| `WITH_DITTO=1` (default on NVIDIA), `DITTO_WEIGHTS=1` | Clone ditto-talkinghead, and download its checkpoints |
| `WITH_VOICE_TRAIN=1` (default on NVIDIA) | Steve's `/python/.venv-train` |
| `WITH_CHATTERBOX=1` | chatterbox-tts in `/python/.venv-chatterbox`: it pins torch 2.6, transformers 5.2 and diffusers 0.29 |
| `WITH_TENSORFLOW=1` | tensorflow and deepface (`bin/webcam_recognizer` only) |
| `WITH_STABLE_AUDIO=1` | Clone and install Stability-AI/stable-audio-3 (not on PyPI) |
| `CUDA_ARCH='75;86;89;120'`, `ALLOW_NO_GPU=1` | NVIDIA: GPU architectures to build for; image builds without a GPU |
| `PORTABLE=1` | CPU: build llama.cpp for every x86-64 CPU instead of this one |
| `LINK_PYTHON=0` | Apple: don't create the `/python` link to `/Users/python` |
| `TARGET=apple\|nvidia\|cpu`, `DRY_RUN=1` | `setup-prereqs.sh`: force a target, or only print which script it would run |

## Models

`core_models/` (132 GB on zeus) stays out of git. `core_models.list` (every file) and `core_models.sources`
(the Hugging Face repo of each folder) are in git.

```bash
python3 /python/bin/fetch_core_models.py
```

```bash
python3 /python/bin/fetch_core_models.py --download
```

The CodeGemma repos are gated: run `hf auth login` and accept the licence on the model page first. After adding
models, `--update-list` rewrites `core_models.list` from the disk.

## How the package set was checked (2026-11-27 and 28)

* **Resolution on all three platforms:** each full package set resolves together in one pass.
  * NVIDIA Linux: 346 packages (pip, Python 3.12).
  * CPU Linux: 318 packages (pip, Python 3.12).
  * Apple silicon on macOS 14: 323 packages (uv).
  * Versions are the same everywhere: torch 2.15.0, transformers 5.24.1, numpy 2.5.5, RealtimeSTT 1.2.0.
* **Full run on zeus** (Ubuntu 26.04, i5-8600K, no GPU): `bin/setup-prereqs.sh` picked the CPU script and ran every step.
  * It installed the OS packages with apt and the whole stack into `/python/.venv`.
  * It built dlib CPU-only, llama-cpp-python 0.3.38 with OpenBLAS and `-march=native`, and llama-server.
  * All 105 required modules import.
  * `pip check` reports only `ggml`, which is installed with `--no-deps` on purpose.
  * The pegasus tests still pass (176 passed, 1 skipped).
* **Two bugs that run found, now fixed:**
  * dlib builds CUDA code whenever it finds a CUDA toolkit, even with no GPU. Each installer now sets `DLIB_USE_CUDA`.
  * Installing the layers in separate pip calls let `coqui-tts` pull in protobuf 7, which broke `grpcio-status`. All layers now resolve in one pip call.
* **Full run on the MacBook Pro** (2026-11-28; M1 Pro, macOS 27.2.1): `bin/setup-prereqs.sh` picked the Apple script and finished in about 8 minutes.
  * `/etc/synthetic.conf` gave `/python` → `/Users/python` at once, with no reboot.
  * It replaced the old `.venv` link to a deleted venv with a new Python 3.12.16 venv.
  * All 102 required modules import, torch 2.15.0 runs on `mps`, and face_recognition works (dlib without CUDA).
  * llama-cpp-python is built with Metal; llama-server comes from Homebrew.
  * `pip check` reports only `ggml`, as on zeus.
  * The `objc: Class ... is implemented in both` warnings are harmless: opencv and av each bundle ffmpeg's libavdevice, and glfw and imgui-bundle each bundle GLFW.
* **Not run:** the NVIDIA script. It needs that hardware, so treat its first run on an EC2 G instance as the real test.
