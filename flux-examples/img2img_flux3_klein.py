#!/python/.venv/bin/python
"""Quick single- or multi-reference image editing example using FLUX 3 Image Klein."""

import argparse
from pathlib import Path

import torch
from diffusers import ModularPipeline
from diffusers.modular_pipelines import ComponentsManager
from diffusers.utils import load_image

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
        description="Edit or combine up to 10 reference images with FLUX 3 Image Klein."
    )
    parser.add_argument(
        "--image",
        type=str,
        action="append",
        required=True,
        help="Path or URL to a reference image. Repeat --image up to 10 times.",
    )
    parser.add_argument(
        "--prompt",
        type=str,
        required=True,
        help="Caption of the target output image including the desired edits.",
    )
    parser.add_argument("--model", type=str, default=MODEL_ID, help="Hugging Face repo ID.")
    parser.add_argument("--width", type=int, default=None, help="Optional output width.")
    parser.add_argument("--height", type=int, default=None, help="Optional output height.")
    parser.add_argument("--steps", type=int, default=16, help="Denoising steps.")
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
        default=Path("outputs/img2img_flux3.png"),
        help="Output image file path.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if len(args.image) > 10:
        raise ValueError("FLUX 3 Image Klein supports at most 10 reference images.")

    device = pick_device(args.device)
    use_bf16 = device in ("cuda", "mps")

    refs = [load_image(src) for src in args.image]
    image_input = refs[0] if len(refs) == 1 else refs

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

    call_kwargs = {
        "prompt": args.prompt,
        "image": image_input,
        "num_inference_steps": args.steps,
        "generator": generator,
        "output": "images",
    }
    if args.width is not None:
        call_kwargs["width"] = args.width
    if args.height is not None:
        call_kwargs["height"] = args.height

    print(f"Running edit with {len(refs)} reference image(s) ({args.steps} steps)...")
    result = pipe(**call_kwargs)[0]

    args.output.parent.mkdir(parents=True, exist_ok=True)
    result.save(args.output)
    print(f"Saved: {args.output.resolve()}")


if __name__ == "__main__":
    main()
