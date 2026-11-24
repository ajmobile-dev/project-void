# Spot interruption to a reusable image: setup scripts, GPU check, build plan

**Author:** Sam (Claude, Claude Code), https://claude.ai/code/session_01Q72Zpf47atNFW9Vi2stTJE
**Date:** 2026-11-24
**Covers:** everything from the g4dn spot interruption to the image build plan.

## 1. What happened

- The g4dn.8xlarge test instance (`i-0069477e923f49e36`, spot request `sir-q1r82tih`, persistent) was reclaimed during the llama.cpp build. `llama-server` had finished; it was compiling `llama-bench`. The request showed `capacity-not-available`. The instance is back as of this note.
- Before that, on the same instance:
  - NVIDIA driver 620.70.06 (open kernel module) and CUDA 13.5 were installed and working.
  - `nvidia-smi` showed the Tesla T4 (15,360 MiB).
  - llama.cpp built with CUDA for sm_75.
- Background: Andy's earlier g7e fleet in eu-south-2 was interrupted roughly every 10 minutes, about an 85% interruption rate.

## 2. Spot strategy (advice, nothing built)

- Choose region and AZ by **Spot Placement Score** (`aws ec2 get-spot-placement-scores`) and the Spot Instance Advisor's interruption bracket (aim for under 5%), not by lowest price.
- Fleets: the `price-capacity-optimized` allocation strategy, several instance types, all AZs.
- Interactive work and builds on on-demand or high-score pools. Batch work on spot.
- Use a persistent request with interruption behavior `stop` and an EBS root, so the disk survives. Watch the 2-minute warning at `/latest/meta-data/spot/instance-action`.
- A stopped spot instance can be turned into an AMI right away (`aws ec2 create-image --instance-id ...`) and relaunched elsewhere.
- Offered, not built: a boto3 script that ranks regions and AZs by placement score.

## 3. Image plan

Goal: a reusable image, so a lost instance costs a reboot instead of a rebuild, and a local `.img.xz` archive.

- **The key fact:** building the driver module and llama.cpp's CUDA code doesn't need a GPU.
- **Option A (recommended):** build on a CPU-only EC2 instance from Fedora's official AWS image, then `create-image`. No import step. Suggested builder: **c7i.8xlarge** (32 vCPU, 64 GB, x86, about $1.40/h on-demand historically). Alternatives: c7a.8xlarge, c7i.4xlarge. Not Graviton (ARM).
- **Option B:** build locally with virt-manager (QEMU/KVM, built into Fedora) from the Fedora Cloud Base image, convert with `qemu-img`, then `import-snapshot` and `register-image`. EC2 doesn't accept VDI, and the boot mode must match.
- **Andy's decision for this run:** build on a g7e.8xlarge (works with the scripts as they are).
- **Not done yet:**
  - a `NO_GPU=1` option in `setup2-projectreqs.sh`, which currently stops when `lspci` finds no NVIDIA GPU; Option A needs it
  - prepare-for-AMI cleanup and export scripts (`coldsnap`, or `export-image` to `.img.xz`)
  - Andy asked that these options be left as they are until he decides
- **Left out on purpose (Andy's call):** systemd services that run llama-server or `gemma4_server.py` at boot.

### Disk and build estimates (g7e.8xlarge)

- **Disk:** about 13–18 GB installed (full CUDA toolkit 6–8 GB, llama.cpp build for 4 architectures 4–6 GB, ccache 2–4 GB). Peak 20–25 GB, so **30 GB is tight; 40 GB recommended.** A slim runtime image (toolkit removed except the runtime libraries, ccache cleared) is about 6–8 GB. The exported `.img.xz` is roughly 3–8 GB.
- **Time:** about 50–90 min.

| Step | Estimate |
|---|---|
| Part 1 | 8–15 min |
| Part 2, driver | 8–12 min |
| Part 2, CUDA | 8–15 min |
| llama.cpp, 4 architectures | 25–45 min |
| Reboots | a few minutes |

- **Cost:** spot about $3–5 (if the $0.70/h 2xlarge price scales about 4×), at the risk of interruption. On-demand costs several times more but runs uninterrupted. A c7i.8xlarge builder would be about $2.

## 4. Scripts (all on `version-2`)

| File | What it does |
|---|---|
| `bin/setup1-sysreqs.sh` | Part 1: SELinux disabled (`SELINUXTYPE=targeted` kept), `dnf upgrade`, base packages (git, Python 3.12, build tools, tmux), checkout into `/python` |
| `bin/setup2-projectreqs.sh` | Part 2, after a reboot: driver, CUDA, venv, environment file, GPU check service |
| `bin/build_llama_cpp.sh` | llama.cpp build: CUDA, Vulkan or CPU, with `CUDA_ARCH` and `PORTABLE` |
| `bin/delores-gpu-check` | Boot-time GPU check, installed by part 2 |
| `bin/bench_llama_server.py` | Benchmark using `configs/init.questions.lst` |

The old `setup_nvidia_fedora.sh` was removed (`1b8c5f8`).

**Sequence:**
1. `bash setup1-sysreqs.sh`
2. reboot
3. `bash /python/bin/setup2-projectreqs.sh`
4. reboot
5. `CUDA_ARCH='75;86;89;120' bash /python/bin/build_llama_cpp.sh`

### Part 1 details
- **Checkout:** a sparse, partial checkout that skips `voice_training/` unless `VOICE_DATA=1`. About 49 MB of files plus 41 MB of `.git`, tested against the real repo. It works even if `/python` already exists.
- **Private repo access:**
  - if anonymous access fails, it prompts for a **GitHub token** (hidden, verified, 3 tries); GitHub doesn't accept account passwords for git
  - or set `GITHUB_TOKEN`
  - or set `GITHUB_TOKEN_SSM` (an SSM SecureString read with the instance role) for unattended runs
  - the token goes to git only through `GIT_CONFIG_*` environment variables, as an `AUTHORIZATION: basic` header: never in `.git/config`, never visible in `ps`
- **Token to create:** a fine-grained token for `ajmobile-dev/ai-python` only, Contents read-only, short expiry. GitHub only lets the user create these, in the web UI.
- `REBOOT=1` reboots at the end.

### Part 2 details
- **Driver:** RPM Fusion `akmod-nvidia`, open modules (`NVIDIA_OPEN=0` for older GPUs), `nouveau` and `nova_core` blocked.
- **CUDA:** from the newest NVIDIA repository that actually contains `cuda-toolkit`. NVIDIA's fedora45 repository only has DCGM, so fedora44 is used, with NVIDIA's driver packages excluded. `NVCC_APPEND_FLAGS=-allow-unsupported-compiler` handles GCC 16.
- **SELinux policy check:** reinstalls the policy files if they're missing.
- **venv:** `/python/.venv` (Python 3.12) with Pyro5, requests, numpy and colorama. One `source` line is added to `/etc/bashrc`.
- **`/etc/profile.d/ajmobile_env.sh`:** `PYTHONPATH`, `PYTHON_BIN`, `PATH`, `DELORES_DOCUMENTS_DIR`, `LLAMA_SERVER_URL`.
- **Installs and enables** `delores-gpu-check.service`.

### `build_llama_cpp.sh`
- **`CUDA_ARCH`** builds for the listed GPU architectures without `nvidia-smi`. Covering every family used so far:

| Arch | GPU | Instances |
|---|---|---|
| 75 | T4 | g4dn |
| 86 | A10G | g5 |
| 89 | L4 / L40S | g6 / g6e |
| 120 | Blackwell | g7 / g7e |

- **`PORTABLE=1`** (the default when `CUDA_ARCH` is set): `GGML_NATIVE=OFF`, `GGML_BACKEND_DL=ON`, `GGML_CPU_ALL_VARIANTS=ON`. The CPU code then doesn't depend on the build machine's CPU, avoiding "illegal instruction" on other instances.
- **Defaults:** `JOBS=$(nproc)`; ccache is used automatically.

### `delores-gpu-check.service`
- **When it runs:** a one-shot unit, after `akmods.service`, before `multi-user.target`.
- **Repair:** if a GPU is present but the driver doesn't work, it loads the modules, rebuilds once with akmods, and loads again.
- **Hardware record:** writes `/run/delores/hardware.env` with the instance type (IMDSv2), GPU name, architecture, VRAM per GPU and in total, GPU count, driver version, CPU cores and threads, and RAM.
- **Never blocks boot.** With no GPU it records `GPU_COUNT=0` and exits 0. It fails only if a GPU is present and the driver can't be repaired. Tested on a machine without a GPU (0.07 s, exit 0).

## 5. Problems found along the way

1. **SELinux:** Andy's quick steps set `SELINUXTYPE=minimum` without its policy files installed. rpmbuild's `selabel_open()` then failed, and akmods couldn't build `nvidia-kmod`. Fix: keep `targeted`.
2. **A newer kernel mid-install** (7.2.11, then 7.3.4) triggered the "reboot first" check. That's why the script was split into two parts.
3. **NVIDIA's fedora45 CUDA repository** has only DCGM, no toolkit.
4. **The repo was briefly public** as a shortcut. The risk is its whole history: the old Gemini key and Hue credential in early commits, Andy's voice recordings, and the old `documents/`. GitHub's traffic stats can't show who cloned it. Andy made it private again. **Credentials in history must be rotated.**

## 6. Other notes from the same stretch

- **ThinkPad P70 benchmark** (26B-A4B q4_0, CPU only, `-t 4 -tb 8`):
  - generation 6.5 tokens/s, or 5.6 with the persona
  - prompt reading 23 tokens/s
  - the persona is 934 tokens, so 41 s cold; the cache works on later turns
  - the old "50 s per turn" came from re-reading the persona every turn
- **Ideas:**
  - compact the persona JSON (`system_instruction` uses `indent=2`)
  - keep stable text first in prompts so the cache covers more
  - save and restore llama-server slots (`--slot-save-path`) for instant warm starts
