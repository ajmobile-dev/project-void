#!/usr/bin/env python3
"""Apple Silicon (MLX) runner for FLUX 3 Image Klein via mflux.

Wraps `mflux-generate-flux3` (text-to-image) and `mflux-generate-flux3-edit`
(1-10 reference images) with defaults tuned for 16 GB Apple Silicon Macs:
  - 4-bit pre-quantized MLX checkpoint (`mflux-community/flux-3-image-klein-mflux-q4`)
  - `--low-ram` enabled by default to unload the text encoder before denoising

Install on macOS:
    uv tool install --upgrade mflux
    # or: pip install -U mflux
"""

import argparse
import platform
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_MODEL = "mflux-community/flux-3-image-klein-mflux-q4"
DEFAULT_BASE_MODEL = "flux3-image-klein"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run FLUX 3 Image Klein natively on Apple Silicon via mflux (MLX)."
    )
    parser.add_argument(
        "--prompt",
        type=str,
        default=(
            "A cinematic wide-angle photograph of a retro 1970s starship lounge "
            "transformed into a glowing disco dance floor, warm tungsten spotlights "
            "reflecting off a suspended mirror ball, rich 35mm film grain, crisp detail."
        ),
        help=(
            "Full scene caption (framing, subject, background, lighting, style). "
            "Note: mflux does not run BFL's prompt upsampler, so write full captions."
        ),
    )
    parser.add_argument(
        "--image",
        type=str,
        action="append",
        default=[],
        help="Optional reference image path (repeat up to 10 times for editing mode).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=DEFAULT_MODEL,
        help="Hugging Face MLX repo ID or local path (default: 4-bit Klein).",
    )
    parser.add_argument(
        "--base-model",
        type=str,
        default=DEFAULT_BASE_MODEL,
        help="Base model architecture hint for mflux.",
    )
    parser.add_argument("--width", type=int, default=768, help="Output width in pixels.")
    parser.add_argument("--height", type=int, default=768, help="Output height in pixels.")
    parser.add_argument(
        "--steps",
        type=int,
        default=16,
        help="Denoising steps (16 is default for distilled Klein).",
    )
    parser.add_argument("--seed", type=int, default=42, help="Random seed.")
    parser.add_argument(
        "--no-low-ram",
        action="store_true",
        help="Disable --low-ram (keep text encoder resident; only for 32 GB+ Macs).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("outputs/mlx_flux3.png"),
        help="Output image file path.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the resolved mflux command without executing it.",
    )
    return parser.parse_args()


def build_command(args: argparse.Namespace) -> list[str]:
    if len(args.image) > 10:
        raise ValueError("FLUX 3 Image Klein supports at most 10 reference images.")

    binary = "mflux-generate-flux3-edit" if args.image else "mflux-generate-flux3"
    cmd = [
        binary,
        "--model",
        args.model,
        "--base-model",
        args.base_model,
        "--prompt",
        args.prompt,
        "--width",
        str(args.width),
        "--height",
        str(args.height),
        "--steps",
        str(args.steps),
        "--seed",
        str(args.seed),
        "--output",
        str(args.output),
    ]

    if args.image:
        cmd.append("--image-paths")
        cmd.extend(args.image)

    if not args.no_low_ram:
        cmd.append("--low-ram")

    return cmd


def main() -> int:
    args = parse_args()
    cmd = build_command(args)

    print("Command:", shlex.join(cmd))
    if args.dry_run:
        return 0

    if platform.system() != "Darwin" or platform.machine() != "arm64":
        print(
            f"Warning: Detected {platform.system()} ({platform.machine()}). "
            "mflux/MLX is intended for Apple Silicon Macs.",
            file=sys.stderr,
        )

    binary = cmd[0]
    if shutil.which(binary) is None:
        print(
            f"Error: `{binary}` not found in PATH.\n"
            "Install mflux (>=0.23.0) on your MacBook Pro with:\n"
            "  uv tool install --upgrade mflux\n"
            "  # or: pip install -U mflux\n"
            "Then accept the gated license and run: hf auth login",
            file=sys.stderr,
        )
        return 1

    args.output.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(cmd, check=False)
    if result.returncode == 0:
        print(f"Saved: {args.output.resolve()}")
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
