"""MediaService: download YouTube audio/video, trim silences, clip audio, inspect and convert media.

Pegasus service 6 (Media). Consolidates bin/download-youtube.audio,
download-youtube.video, download-44100k-youtube.audio (three near-copies of
the same script), _youtube-download.video (pytubefix), trim_screencast.py,
clip_audio, mp3-get.sample_rate and convert_avif_to_png.sh.

Changes:
* One download method with options (audio WAV at a chosen rate and channel
  count, or MP4 video), saved under the data root. The old scripts used the
  video title as the file path, so a title containing "/" broke the download.
* Media tools run with argument lists (no shell), and inputs must be under
  the data root.

Author: Beck (Claude, Claude Code), 2026-11-27.
"""

from __future__ import annotations

import re
import shutil
import subprocess

from pegasus.common import BeckService, expose, paths, service_method
from pegasus.common.jobs import JobRunner


def safe_name(title: str, limit: int = 120) -> str:
    name = re.sub(r"[^\w\-. ]+", "_", title).strip(" ._") or "download"
    return name[:limit]


def speech_segments(silences: list[tuple[float, float]], total: float, pad: float) -> list[tuple[float, float]]:
    """Non-silent (start, end) spans, padded and merged (the trim_screencast algorithm)."""
    segments: list[tuple[float, float]] = []
    cursor = 0.0

    def add(start: float, end: float) -> None:
        if segments and start <= segments[-1][1]:
            segments[-1] = (segments[-1][0], max(segments[-1][1], end))
        else:
            segments.append((start, end))

    for s_start, s_end in silences:
        if s_start > cursor:
            add(max(0.0, cursor - pad) if cursor > 0 else 0.0, min(total, s_start + pad))
        cursor = s_end
    if cursor < total:
        add(max(0.0, cursor - pad), total)
    return segments or [(0.0, total)]


def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    if shutil.which(cmd[0]) is None:
        raise FileNotFoundError(f"[missing_tool] {cmd[0]} is not installed")
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


@expose
class MediaService(BeckService):
    object_id = "pegasus.media"

    def __init__(self) -> None:
        super().__init__()
        self._jobs = JobRunner(max_concurrent=2)

    @service_method
    def video_info(self, url: str) -> dict:
        """Title, duration, uploader and available formats of a YouTube URL (no download)."""
        import yt_dlp

        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True}) as ydl:
            info = ydl.extract_info(url, download=False)
        return {"title": info.get("title"), "duration_s": info.get("duration"), "uploader": info.get("uploader"),
                "upload_date": info.get("upload_date"), "id": info.get("id")}

    @service_method
    def download(self, url: str, output_dir: str = "downloads", kind: str = "audio", sample_rate: int = 44100,
                 channels: int = 1, background: bool = False) -> dict:
        """Download as WAV audio (kind='audio') or MP4 video (kind='video'); optionally as a background job."""
        if kind not in ("audio", "video"):
            raise ValueError("[bad_argument] kind must be 'audio' or 'video'")
        if background:
            return self._jobs.start("download", lambda: self._download(url, output_dir, kind, sample_rate, channels))
        return self._download(url, output_dir, kind, sample_rate, channels)

    def _download(self, url, output_dir, kind, sample_rate, channels) -> dict:
        import yt_dlp

        out = paths.ensure_dir(output_dir)
        opts = {"quiet": True, "no_warnings": True, "restrictfilenames": True,
                "outtmpl": str(out / "%(title).120B [%(id)s].%(ext)s")}
        if kind == "audio":
            opts.update(format="bestaudio/best",
                        postprocessors=[{"key": "FFmpegExtractAudio", "preferredcodec": "wav"}],
                        postprocessor_args=["-ar", str(int(sample_rate)), "-ac", str(int(channels))])
        else:
            opts.update(format="bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b", merge_output_format="mp4")
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            path = ydl.prepare_filename(info)
        if kind == "audio":
            path = path.rsplit(".", 1)[0] + ".wav"
        return {"url": url, "title": info.get("title"), "file": path, "kind": kind}

    @service_method
    def job_status(self, job_id: str) -> dict:
        return self._jobs.status(job_id)

    @service_method
    def probe(self, path: str) -> dict:
        """Duration, format and streams (ffprobe); replaces mp3-get.sample_rate."""
        import json

        src = paths.resolve(path, must_exist=True)
        proc = _run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(src)])
        if proc.returncode:
            raise ValueError(f"[unreadable_media] {proc.stderr.strip()[:300]}")
        data = json.loads(proc.stdout)
        streams = [{"type": s.get("codec_type"), "codec": s.get("codec_name"),
                    "sample_rate": int(s["sample_rate"]) if s.get("sample_rate") else None,
                    "channels": s.get("channels"), "width": s.get("width"), "height": s.get("height")}
                   for s in data.get("streams", [])]
        fmt = data.get("format", {})
        return {"path": str(src), "format": fmt.get("format_name"),
                "duration_s": float(fmt["duration"]) if fmt.get("duration") else None, "streams": streams}

    @service_method
    def clip(self, path: str, start_s: float, duration_s: float, output_file: str) -> dict:
        """Cut [start, start+duration] from an audio or video file without re-encoding (clip_audio)."""
        src, dst = paths.resolve(path, must_exist=True), paths.resolve(output_file)
        dst.parent.mkdir(parents=True, exist_ok=True)
        proc = _run(["ffmpeg", "-y", "-ss", f"{start_s:.3f}", "-t", f"{duration_s:.3f}", "-i", str(src), "-c", "copy",
                     str(dst)])
        if proc.returncode:
            raise RuntimeError(f"[ffmpeg_failed] {proc.stderr.strip()[-300:]}")
        return {"output_file": str(dst), "start_s": start_s, "duration_s": duration_s}

    @service_method
    def remove_silences(self, path: str, output_file: str | None = None, noise_db: str = "-35dB",
                        min_silence_s: float = 1.2, pad_s: float = 0.25) -> dict:
        """Cut silent stretches out of a screencast and render MP4 (trim_screencast.py)."""
        src = paths.resolve(path, must_exist=True)
        dst = paths.resolve(output_file) if output_file else src.with_name(src.stem + ".trimmed.mp4")
        if not re.fullmatch(r"-?\d+(\.\d+)?dB", noise_db):
            raise ValueError("[bad_argument] noise_db like '-35dB'")
        total = self.probe(str(src))["duration_s"]
        det = _run(["ffmpeg", "-i", str(src), "-af", f"silencedetect=noise={noise_db}:d={min_silence_s}", "-f", "null",
                    "-"])
        starts = [float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)", det.stderr)]
        ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", det.stderr)]
        if len(starts) > len(ends):
            ends.append(total)
        segs = speech_segments(list(zip(starts, ends, strict=False)), total, pad_s)
        parts, inputs = [], []
        for i, (a, b) in enumerate(segs):
            parts.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}];")
            parts.append(f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{i}];")
            inputs.append(f"[v{i}][a{i}]")
        graph = "".join(parts) + "".join(inputs) + f"concat=n={len(segs)}:v=1:a=1[outv][outa]"
        proc = _run(["ffmpeg", "-y", "-i", str(src), "-filter_complex", graph, "-map", "[outv]", "-map", "[outa]",
                     "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac",
                     "-b:a", "192k", "-movflags", "+faststart", str(dst)])
        if proc.returncode:
            raise RuntimeError(f"[ffmpeg_failed] {proc.stderr.strip()[-300:]}")
        kept = sum(b - a for a, b in segs)
        return {"output_file": str(dst), "segments": len(segs), "original_s": round(total, 2),
                "kept_s": round(kept, 2)}

    @service_method
    def convert_image(self, path: str, to: str = "png") -> dict:
        """Convert an image (e.g. AVIF) to PNG/JPEG with Pillow, falling back to ffmpeg."""
        src = paths.resolve(path, must_exist=True)
        if to not in ("png", "jpg", "jpeg", "webp"):
            raise ValueError("[bad_argument] to must be png, jpg or webp")
        dst = src.with_suffix("." + to)
        try:
            from PIL import Image

            try:
                import pillow_avif  # noqa: F401  (registers AVIF if installed)
            except ImportError:
                pass
            with Image.open(src) as img:
                img.convert("RGB" if to in ("jpg", "jpeg") else img.mode).save(dst)
        except Exception:
            proc = _run(["ffmpeg", "-y", "-i", str(src), str(dst)])
            if proc.returncode:
                raise RuntimeError(f"[convert_failed] {proc.stderr.strip()[-300:]}") from None
        return {"input": str(src), "output": str(dst)}
