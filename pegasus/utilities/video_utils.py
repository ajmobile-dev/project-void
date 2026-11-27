"""VideoUtils: read video metadata and sample frames.

Replaces scrap/scrap.py, which played every .mp4 in a folder with
``cv2.imshow`` (a desktop-only X11 window, which the project's Wayland/Qt
rules avoid). As a service, the useful part is probing a file and returning
sampled frames as JPEG bytes that a client can display itself.

Author: Beck (Claude, Claude Code), 2026-11-26.
"""

from __future__ import annotations

from pegasus.common import BeckService, expose, paths, service_method, wrap_bytes


@expose
class VideoUtils(BeckService):
    object_id = "pegasus.video"
    tier = "media"

    @service_method
    def probe(self, path: str) -> dict:
        """Frame count, fps, size and duration of a video file (OpenCV)."""
        import cv2

        cap = cv2.VideoCapture(str(paths.resolve(path, must_exist=True)))
        if not cap.isOpened():
            raise ValueError(f"[unreadable_video] {path}")
        try:
            frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            fps = float(cap.get(cv2.CAP_PROP_FPS)) or 0.0
            return {
                "path": path,
                "frames": frames,
                "fps": fps,
                "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
                "duration_s": round(frames / fps, 3) if fps else None,
            }
        finally:
            cap.release()

    @service_method
    def sample_frames(self, path: str, count: int = 4, jpeg_quality: int = 85) -> list[dict]:
        """Evenly spaced frames as base64 JPEG (serpent bytes format)."""
        import cv2

        cap = cv2.VideoCapture(str(paths.resolve(path, must_exist=True)))
        try:
            total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            if total <= 0 or count <= 0:
                return []
            step = max(total // count, 1)
            out = []
            for idx in range(0, total, step)[:count]:
                cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
                ok, frame = cap.read()
                if not ok:
                    continue
                ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality])
                if ok:
                    out.append({"frame": idx, "jpeg": wrap_bytes(buf.tobytes())})
            return out
        finally:
            cap.release()
