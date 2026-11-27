"""ImageGenService: text-to-image with diffusers.

Pegasus service 15 (Image generation, GPU host). Replaces bin/create_img,
which always rendered 1920x1080 with Stable Diffusion 1.4 (trained at 512)
into the current directory, disabled the safety checker silently, and
installed signal handlers that hard-killed the process.

Changes: size, steps, seed and model are arguments; the PNG comes back as
bytes and can also be saved under the data root; the safety checker stays
on unless ``safety_checker=False`` is passed explicitly; the pipeline is
cached between calls.

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import io
import re
import threading

from pegasus.common import BeckService, expose, paths, service_method, wrap_bytes

DEFAULT_MODEL = "CompVis/stable-diffusion-v1-4"


@expose
class ImageGenService(BeckService):
    object_id = "pegasus.image_gen"
    tier = "gpu"

    def __init__(self) -> None:
        super().__init__()
        self._pipes: dict = {}
        self._lock = threading.Lock()

    def _pipe(self, model: str, safety_checker: bool):
        key = (model, safety_checker)
        with self._lock:
            if key not in self._pipes:
                import torch
                from diffusers import DiffusionPipeline

                cuda = torch.cuda.is_available()
                kwargs = {"torch_dtype": torch.float16 if cuda else torch.float32}
                if not safety_checker:
                    kwargs.update(safety_checker=None, requires_safety_checker=False)
                self._pipes[key] = DiffusionPipeline.from_pretrained(paths.model_ref(model), **kwargs).to(
                    "cuda" if cuda else "cpu")
            return self._pipes[key]

    @service_method
    def generate(self, prompt: str, width: int = 512, height: int = 512, steps: int = 30, seed: int | None = None,
                 model: str = DEFAULT_MODEL, guidance: float = 7.5, negative_prompt: str = "",
                 save_as: str | None = None, safety_checker: bool = True) -> dict:
        """Generate one image; returns PNG bytes (and the saved path if save_as is given)."""
        import torch

        if width % 8 or height % 8 or not (64 <= width <= 2048 and 64 <= height <= 2048):
            raise ValueError("[bad_argument] width/height must be multiples of 8 between 64 and 2048")
        pipe = self._pipe(model, safety_checker)
        gen = torch.Generator(device=pipe.device).manual_seed(seed) if seed is not None else None
        result = pipe(prompt, width=width, height=height, num_inference_steps=steps, guidance_scale=guidance,
                      negative_prompt=negative_prompt or None, generator=gen)
        image = result.images[0]
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        out = {"prompt": prompt, "model": model, "width": width, "height": height, "seed": seed,
               "nsfw_flagged": bool(getattr(result, "nsfw_content_detected", None) and result.nsfw_content_detected[0]),
               "png": wrap_bytes(buf.getvalue())}
        if save_as:
            name = save_as if save_as.endswith(".png") else re.sub(r"[^a-z0-9_]+", "_", save_as.lower()) + ".png"
            target = paths.resolve(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            image.save(target)
            out["saved"] = str(target)
        return out
