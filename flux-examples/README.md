# FLUX 3 Image Klein Examples

Quick scripts for **FLUX 3 Image Klein** (`black-forest-labs/flux-3-image-klein`):
- **CUDA / Linux (`diffusers 0.43+`):** `txt2img_flux3_klein.py` and `img2img_flux3_klein.py`
- **Apple Silicon / macOS (`mflux` MLX 4-bit):** `mlx_flux3_klein.py`

## Prerequisites

1. Accept the gated model license on Hugging Face:
   - Diffusers (BF16): https://huggingface.co/black-forest-labs/flux-3-image-klein
   - MLX 4-bit (Mac): https://huggingface.co/mflux-community/flux-3-image-klein-mflux-q4
2. Authenticate with your Hugging Face token:
   ```bash
   export HF_TOKEN="hf_..."
   # or: hf auth login
   ```

---

## Apple Silicon (MacBook Pro / MLX 4-bit)

Install `mflux` (`>=0.23.0`) on macOS:

```bash
uv tool install --upgrade mflux
# or: pip install -U mflux
```

`mlx_flux3_klein.py` defaults to the 4-bit MLX checkpoint, `768x768`, and `--low-ram` (unloads the text encoder before denoising) so it fits cleanly inside 16 GB unified memory.

> **Prompting tip:** `mflux` does not run BFL's prompt upsampler, so write full scene captions (framing, subject, background, lighting, style).

### Text-to-Image (MLX)

```bash
./mlx_flux3_klein.py \
  --prompt "A wide-angle wildlife photograph of a red fox in a snowy forest at golden hour, soft snow falling, crisp detail" \
  --width 768 --height 768 --steps 16 \
  --output outputs/fox_mlx.png
```

### Image-to-Image / Multi-Reference Editing (MLX)

```bash
./mlx_flux3_klein.py \
  --image outputs/fox_mlx.png \
  --prompt "The same red fox in the same snowy clearing, now at night under a full moon with cool blue moonlight" \
  --output outputs/fox_mlx_night.png
```

---

## CUDA / Linux (Diffusers `ModularPipeline`)

Run on a CUDA GPU with sufficient VRAM (24 GB+ recommended for full BF16; use `--offload` on smaller CUDA GPUs).
> **Note:** On `mobile` (`torch 2.15.0+cpu` / Quadro M600M 2 GB), these scripts import cleanly, but actual inference should run on a CUDA GPU host (e.g., EC2 `g6e`/`g7e`).

### Text-to-Image (Diffusers)

```bash
./txt2img_flux3_klein.py \
  --prompt "A wide-angle wildlife photograph of a red fox in a snowy forest at golden hour" \
  --width 1024 --height 1024 --steps 16 \
  --output outputs/fox.png
```

Add `--offload` on tighter VRAM budgets:

```bash
./txt2img_flux3_klein.py --offload --output outputs/fox.png
```

### Image-to-Image / Multi-Reference Editing (Diffusers)

Single reference:

```bash
./img2img_flux3_klein.py \
  --image outputs/fox.png \
  --prompt "The same red fox in the same snowy clearing, now at night under a full moon with cool blue moonlight" \
  --output outputs/fox_night.png
```

Multiple references (up to 10):

```bash
./img2img_flux3_klein.py \
  --image outputs/fox.png \
  --image outputs/bench.png \
  --prompt "The red fox from the first image sitting on the wooden bench from the second image in a snowy setting" \
  --output outputs/combined.png
```
