#!/python/.venv/bin/python
"""Quick text-to-image example using FLUX 3 Image Klein (distilled) with Diffusers."""

import argparse
from pathlib import Path

import torch
from diffusers import ModularPipeline
from diffusers.modular_pipelines import ComponentsManager

MODEL_ID = "black-forest-labs/flux-3-image-klein"


def pick_device(requested: str) -> str:
    if requested != "auto":
        return requested
    if torch.cuda.is_available():
        return "cuda"
    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate an image from text with FLUX 3 Image Klein."
    )
    parser.add_argument(
        "--prompt",
        type=str,
        default=(
            "A cinematic wide-angle photograph of a retro 1970s starship lounge "
            "transformed into a glowing disco dance floor, warm tungsten spotlights "
            "reflecting off a suspended mirror ball, rich film grain, crisp detail."
        ),
        help="Full scene description (subject, setting, lighting, composition, style).",
    )
    parser.add_argument("--model", type=str, default=MODEL_ID, help="Hugging Face repo ID.")
    parser.add_argument("--width", type=int, default=1024, help="Output width in pixels.")
    parser.add_argument("--height", type=int, default=1024, help="Output height in pixels.")
    parser.add_argument(
        "--steps",
        type=int,
        default=16,
        help="Denoising steps (16 is default for distilled Klein).",
    )
    parser.add_argument("--seed", type=int, default=42, help="Random seed (-1 for random).")
    parser.add_argument(
        "--device",
        type=str,
        default="auto",
        choices=["auto", "cuda", "mps", "cpu"],
        help="Execution device.",
    )
    parser.add_argument(
        "--offload",
        action="store_true",
        help="Enable automatic CPU offloading via ComponentsManager for lower-VRAM GPUs.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("outputs/txt2img_flux3.png"),
        help="Output image file path.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    device = pick_device(args.device)
    use_bf16 = device in ("cuda", "mps")

    print(f"Loading {args.model} on {device} (offload={args.offload})...")
    components_manager = ComponentsManager() if args.offload else None
    pipe = ModularPipeline.from_pretrained(
        args.model,
        components_manager=components_manager,
    )

    dtype = {"vae": torch.float32, "default": torch.bfloat16} if use_bf16 else torch.float32
    pipe.load_components(dtype=dtype)

    if args.offload and device == "cuda":
        components_manager.enable_auto_cpu_offload(device="cuda")
    else:
        pipe.to(device)

    generator = None
    if args.seed >= 0:
        gen_device = device if device != "mps" else "cpu"
        generator = torch.Generator(device=gen_device).manual_seed(args.seed)

    print(f"Generating {args.width}x{args.height} ({args.steps} steps)...")
    image = pipe(
        prompt=args.prompt,
        width=args.width,
        height=args.height,
        num_inference_steps=args.steps,
        generator=generator,
        output="images",
    )[0]

    args.output.parent.mkdir(parents=True, exist_ok=True)
    image.save(args.output)
    print(f"Saved: {args.output.resolve()}")


if __name__ == "__main__":
    main()
