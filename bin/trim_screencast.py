#!/usr/bin/env python
import re
import subprocess
import sys
from pathlib import Path


def remove_silences_to_mp4(
        input_file: str,
        output_file: str = "output_flowing.mp4",
        noise_db: str = "-35dB",
        min_silence_sec: float = 1.2,
        pad_sec: float = 0.25,
):
    # 1. Probe total duration
    probe_cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", input_file
    ]
    total_duration = float(subprocess.check_output(probe_cmd, text=True).strip())

    # 2. Detect silence intervals using FFmpeg silencedetect
    detect_cmd = [
        "ffmpeg", "-i", input_file,
        "-af", f"silencedetect=noise={noise_db}:d={min_silence_sec}",
        "-f", "null", "-"
    ]
    proc = subprocess.run(detect_cmd, stderr=subprocess.PIPE, text=True)

    starts = [float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)", proc.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", proc.stderr)]
    if len(starts) > len(ends):
        ends.append(total_duration)

    # 3. Invert silence intervals into active speech segments (with padding)
    speech_segments = []
    cursor = 0.0
    for s_start, s_end in zip(starts, ends):
        if s_start > cursor:
            seg_start = max(0.0, cursor - pad_sec if cursor > 0 else 0.0)
            seg_end = min(total_duration, s_start + pad_sec)
            if speech_segments and seg_start <= speech_segments[-1][1]:
                speech_segments[-1] = (speech_segments[-1][0], max(speech_segments[-1][1], seg_end))
            else:
                speech_segments.append((seg_start, seg_end))
        cursor = s_end

    if cursor < total_duration:
        seg_start = max(0.0, cursor - pad_sec)
        if speech_segments and seg_start <= speech_segments[-1][1]:
            speech_segments[-1] = (speech_segments[-1][0], total_duration)
        else:
            speech_segments.append((seg_start, total_duration))

    if not speech_segments:
        print("No silences detected; copying directly to MP4.")
        speech_segments = [(0.0, total_duration)]

    # 4. Build filter_complex to trim and concatenate both Video and Audio
    filter_parts = []
    concat_inputs = []
    for idx, (st, en) in enumerate(speech_segments):
        filter_parts.append(f"[0:v]trim=start={st:.3f}:end={en:.3f},setpts=PTS-STARTPTS[v{idx}];")
        filter_parts.append(f"[0:a]atrim=start={st:.3f}:end={en:.3f},asetpts=PTS-STARTPTS[a{idx}];")
        concat_inputs.append(f"[v{idx}][a{idx}]")

    n = len(speech_segments)
    filter_complex = "".join(filter_parts) + "".join(concat_inputs) + f"concat=n={n}:v=1:a=1[outv][outa]"

    # 5. Render to MP4 (H.264 + AAC)
    render_cmd = [
        "ffmpeg", "-y", "-i", input_file,
        "-filter_complex", filter_complex,
        "-map", "[outv]", "-map", "[outa]",
        "-c:v", "libx264", "-preset", "fast", "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        output_file
    ]
    print(f"Keeping {n} speech segments and exporting to {output_file}...")
    subprocess.run(render_cmd, check=True)
    print(f"Done! Saved to {output_file}")


if __name__ == "__main__":
    in_path = sys.argv[1] if len(sys.argv) > 1 else "/root/Videos/Screencasts/Screencast_20261115_220202.webm"
    out_path = sys.argv[2] if len(sys.argv) > 2 else str(Path(in_path).with_suffix(".mp4"))
    remove_silences_to_mp4(in_path, out_path)