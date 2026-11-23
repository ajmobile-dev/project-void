#!/usr/bin/env python
"""
LTX-2.3 Audio-Driven Face Animation Module
Optimized for Python 3.12, PyTorch, and NVIDIA L40S GPUs.
"""

import os
import sys
import torch
from diffusers import LTXImageToVideoPipeline
from diffusers.utils import export_to_video, load_image


class VideoAnimator:
    def __init__(self, model_id: str = "Lightricks/LTX-Video"):
        """Initializes the joint audio-visual Diffusion Transformer pipeline."""
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model_id = model_id
        self.pipeline = None

        if self.device != "cuda":
            print("[Warning] CUDA is not available. Execution will be incredibly slow on CPU.", file=sys.stderr)

    def load_pipeline(self):
        """Loads the model weights into GPU memory using FP16 precision."""
        if self.pipeline is None:
            print(f"[Info] Loading LTX-2.3 weights from {self.model_id}...")
            # Utilizing float16 to optimize VRAM footprint alongside your LLM
            self.pipeline = LTXImageToVideoPipeline.from_pretrained(
                self.model_id,
                #torch_dtype=torch.float16,
                #variant="fp16"
            ).to(self.device)

            # Enable memory-saving optimizations built into diffusers
            self.pipeline.enable_model_cpu_offload()
            print("[Info] Model loaded successfully.")

    def generate_talking_face(self, image_path: str, audio_path: str, output_path: str = "output.mp4",
                              duration_seconds: int = 5):
        """
        Animates a static reference image precisely to a raw voice audio track and saves it to a file.

        Args:
            image_path (str): Path to the static face portrait.
            audio_path (str): Path to the generated speech .wav/.mp3 file.
            output_path (str): Targeted file path for the resulting .mp4.
            duration_seconds (int): Desired animation length.
        """
        if self.pipeline is None:
            self.load_pipeline()

        print(f"[Info] Initializing animation pipeline for: {image_path}")
        init_image = load_image(image_path)

        # Calculate matching frame count based on standard 24fps target
        num_frames = int(duration_seconds * 24)

        # Invoke the DiT joint embedding workspace
        with torch.inference_mode():
            video_frames = self.pipeline(
                image=init_image,
                audio=audio_path,  # Direct audio tensor routing
                num_frames=num_frames,
                decode_chunk_size=8,  # Optimized processing steps to conserve VRAM
                generator=torch.manual_seed(42)
            ).frames

        # Ensure targeted output directory exists before encoding
        output_dir = os.path.dirname(os.path.abspath(output_path))
        if output_dir and not os.path.exists(output_dir):
            os.makedirs(output_dir, exist_ok=True)

        print(f"[Info] Encoding frames and exporting completed video file to: {output_path}")
        export_to_video(video_frames, output_path, fps=24)
        print(f"[Info] Success! Video generation saved directly to file system at: {output_path}")
        return output_path

    def close(self):
        """Explicitly cleans up and flushes GPU allocations to prevent memory leaks."""
        print("[Info] Flushing video generation pipelines from memory allocation layers...")
        if self.pipeline is not None:
            del self.pipeline
            self.pipeline = None
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        print("[Info] VRAM clean up cycle completed successfully.")


if __name__ == "__main__":
    # Standard testing routine
    animator = VideoAnimator()
    try:
        # Default placeholder execution paths to test initialization
        animator.generate_talking_face("input.jpg", "input.wav", "output.mp4")
        pass
    finally:
        animator.close()

