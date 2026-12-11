# Handoff: `flux-examples` (FLUX 3 Image Klein)

- **Date:** 2026-12-11
- **Location:** `/python/flux-examples/`
- **Origin Host:** `mobile` (Fedora 44, Python 3.12.16, `git` branch `version-2`, HEAD `9056394bd4`)
- **Models:**
  - CUDA / Diffusers: `black-forest-labs/flux-3-image-klein` (5.6B, step-distilled, 16 steps default, no CFG)
  - Apple Silicon / MLX: `mflux-community/flux-3-image-klein-mflux-q4` (4-bit quantized MLX)

---

## What Was Built

| File | Target | Purpose |
| :--- | :--- | :--- |
| `txt2img_flux3_klein.py` | CUDA / Linux | Executable CLI for text-to-image using `diffusers.ModularPipeline`. Supports `--prompt`, `--model`, `--width`, `--height`, `--steps`, `--seed`, `--device`, `--offload`, and `--output`. |
| `img2img_flux3_klein.py` | CUDA / Linux | Executable CLI for single- or multi-reference image editing (up to 10 `--image` paths/URLs) using `diffusers.ModularPipeline`. |
| `mlx_flux3_klein.py` | Apple Silicon (`r-mbp`) | Executable CLI wrapper for `mflux-generate-flux3` and `mflux-generate-flux3-edit` tuned for 16 GB unified memory (4-bit MLX checkpoint, `768x768` default, `--low-ram` enabled by default, `--dry-run` supported). |
| `README.md` | All | Quick-start guide covering Hugging Face auth, `mflux` installation on macOS, VRAM offloading, and CLI examples. |

---

## Verified State

- **Environment checked on `mobile`:**
  - `/python/.venv/bin/python` (3.12.16)
  - `diffusers 0.43.0` (confirmed `Flux3DistilledModularPipeline`, `ModularPipeline`, and `ComponentsManager.enable_auto_cpu_offload` are present)
  - `transformers 5.24.1`, `accelerate 1.16.0`, `huggingface_hub 2.5.0`, `PIL 13.0.0`
  - `torch 2.15.0+cpu` (`bitsandbytes` not installed)
- **Checks run:**
  - All three scripts marked executable (`chmod +x`).
  - `txt2img_flux3_klein.py` and `img2img_flux3_klein.py` passed import and `--help` CLI verification.
  - `mlx_flux3_klein.py` passed `--help` and `--dry-run` verification for both txt2img and multi-image edit modes.
- **Not yet run:**
  - End-to-end model download and inference have **not** been executed yet (`mobile` is CPU-only / 2 GB Quadro M600M; MLX inference requires Apple Silicon).

---

## Implementation Notes

- **Diffusers dtype split:** On CUDA/MPS, `pipe.load_components(dtype={"vae": torch.float32, "default": torch.bfloat16})` keeps the VAE in FP32 to prevent decoding artifacts while running the transformer and text encoder in BF16.
- **Diffusers low-VRAM offloading:** Passing `--offload` initializes `ComponentsManager()` and calls `components_manager.enable_auto_cpu_offload(device="cuda")`.
- **Apple Silicon 16 GB tuning (`mlx_flux3_klein.py`):**
  - Uses `#!/usr/bin/env python3` for macOS portability.
  - Defaults to `mflux-community/flux-3-image-klein-mflux-q4` + `--low-ram` (unloads the text encoder before the denoising loop; recent `mflux` also decodes the VAE in bf16 row strips using ~1.6 GB at 1024×1024).
  - Note: `mflux` does **not** run BFL's prompt upsampler, so write full descriptive scene captions.
- **License:** FLUX 3 Image Klein is a gated Hugging Face repo under the FLUX Kommunity License.

---

## Next Steps

### On MacBook Pro (`r-mbp`, M1 Pro 16 GB)
1. Install or upgrade `mflux` (`>=0.23.0`):
   ```bash
   uv tool install --upgrade mflux
   # or: pip install -U mflux
   ```
2. Accept the gated license on Hugging Face and authenticate (`hf auth login`).
3. Smoke-test text-to-image:
   ```bash
   ./flux-examples/mlx_flux3_klein.py --output flux-examples/outputs/mlx_test.png
   ```
4. Smoke-test editing:
   ```bash
   ./flux-examples/mlx_flux3_klein.py \
     --image flux-examples/outputs/mlx_test.png \
     --prompt "The same starship disco lounge with cool neon blue and magenta laser beams cutting through light haze" \
     --output flux-examples/outputs/mlx_test_edit.png
   ```

### On CUDA GPU Host (e.g., EC2 `g6e` / `g7e`)
1. Ensure CUDA-enabled PyTorch is installed and Hugging Face auth is configured.
2. Smoke-test text-to-image:
   ```bash
   ./flux-examples/txt2img_flux3_klein.py --output flux-examples/outputs/fox.png
   ```
   *(Add `--offload` if VRAM is under ~24 GB.)*
3. Smoke-test image-to-image / multi-reference editing:
   ```bash
   ./flux-examples/img2img_flux3_klein.py \
     --image flux-examples/outputs/fox.png \
     --prompt "The same red fox in the same snowy clearing at night under a full moon" \
     --output flux-examples/outputs/fox_night.png
   ```
