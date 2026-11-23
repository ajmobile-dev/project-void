#!/usr/bin/env python3
"""
Laptop Pyro5 client for Audio2faceServer.py on void-media (0.0.0.0-aware).
Rewrites 0.0.0.0 (or tunneled private) URI hosts to --ns-host automatically
and muxes returned (jpeg_bytes, pcm_bytes, frame_idx) packets into an MP4.
"""

import argparse
import math
import os
import struct
import subprocess
import tempfile
import time
import Pyro5
import Pyro5.api

Pyro5.config.SERIALIZER = "marshal"


def load_pcm_16k(audio_path: str | None, duration_sec: float = 3.0) -> bytes:
    if audio_path:
        if not os.path.isfile(audio_path):
            raise FileNotFoundError(f"Audio file not found: {audio_path}")
        proc = subprocess.run(
            [
                "ffmpeg", "-v", "error", "-i", audio_path,
                "-f", "f32le", "-acodec", "pcm_f32le", "-ar", "16000", "-ac", "1", "pipe:1",
            ],
            capture_output=True,
            check=True,
        )
        return proc.stdout

    n_samples = int(16000 * duration_sec)
    samples = []
    for i in range(n_samples):
        t = i / 16000.0
        env = max(0.0, math.sin(2.0 * math.pi * 1.25 * t)) ** 1.5
        val = env * (0.20 * math.sin(2.0 * math.pi * 190.0 * t) + 0.12 * math.sin(2.0 * math.pi * 740.0 * t))
        samples.append(val)
    return struct.pack(f"<{n_samples}f", *samples)


def resolve_service_uri(ns_host: str, ns_port: int, name: str, rewrite_host: str | None) -> Pyro5.api.URI:
    connect_host = "127.0.0.1" if ns_host in ("", "0.0.0.0") else ns_host
    with Pyro5.api.locate_ns(host=connect_host, port=ns_port) as ns:
        remote_uri = ns.lookup(name)
    # Always rewrite unroutable 0.0.0.0 URIs to the reachable Name Server host
    target_host = rewrite_host or (connect_host if remote_uri.host == "0.0.0.0" else None)
    if target_host:
        return Pyro5.api.URI(f"PYRO:{remote_uri.object}@{target_host}:{remote_uri.port}")
    return remote_uri


def main() -> None:
    parser = argparse.ArgumentParser(description="Test Audio2Face-3D over Pyro5 and save synced MP4")
    parser.add_argument("--audio", default=None, help="Path to input WAV/MP3/FLAC (omit for 3s test tone)")
    parser.add_argument("--out", default="a2f_test.mp4", help="Output MP4 path (default: a2f_test.mp4)")
    parser.add_argument("--emotion", default="joy", help="Emotion tag (neutral, joy, anger, surprise, auto...)")
    parser.add_argument("--batch-size", type=int, default=4, help="Frames per Pyro5 RPC batch (default: 4)")
    parser.add_argument("--ns-host", default="127.0.0.1", help="Reachable Name Server host (127.0.0.1 via SSH tunnel, or 3.151.204.233 direct)")
    parser.add_argument("--ns-port", type=int, default=9090, help="Pyro5 Name Server port (default: 9090)")
    parser.add_argument("--name", default="delores.talking_head", help="Registered Pyro5 service name")
    parser.add_argument(
        "--no-rewrite",
        action="store_true",
        help="Keep advertised URI host unless it is 0.0.0.0",
    )
    parser.add_argument("--save-frame0", default=None, help="Optional path to also save raw frame 0 JPEG")
    args = parser.parse_args()

    pcm_16k = load_pcm_16k(args.audio)
    in_sec = (len(pcm_16k) // 4) / 16000.0
    print(f"[Client] Input audio ready: {in_sec:.2f}s ({len(pcm_16k):,} bytes 16kHz f32le)")

    rewrite = None if args.no_rewrite else args.ns_host
    uri = resolve_service_uri(args.ns_host, args.ns_port, args.name, rewrite)
    print(f"[Client] Connected URI: {uri}")

    jpeg_frames: list[bytes] = []
    out_pcm = bytearray()

    t0 = time.perf_counter()
    with Pyro5.api.Proxy(uri) as svc:
        sid = svc.start_session(emotion=args.emotion, prebuffer_seconds=0.15)
        try:
            chunk_bytes = 8000 * 4
            total_chunks = max(1, (len(pcm_16k) + chunk_bytes - 1) // chunk_bytes)
            for idx in range(total_chunks):
                chunk = pcm_16k[idx * chunk_bytes : (idx + 1) * chunk_bytes]
                svc.push_audio_chunk(
                    sid,
                    chunk,
                    sample_rate=16000,
                    is_last=(idx == total_chunks - 1),
                )

            for item in svc.stream_session_frames(sid, batch_size=args.batch_size):
                packets = item if args.batch_size > 1 else [item]
                for jpg_b, pcm_b, _frame_idx in packets:
                    jpeg_frames.append(jpg_b)
                    out_pcm.extend(pcm_b)
        except Exception:
            svc.abort_session(sid)
            raise

    dt = time.perf_counter() - t0
    if not jpeg_frames:
        raise RuntimeError("No frames returned from server.")

    out_sec = (len(out_pcm) // 4) / 16000.0
    fps = max(1, round(len(jpeg_frames) / max(out_sec, 1e-6)))
    total_mb = (sum(len(f) for f in jpeg_frames) + len(out_pcm)) / (1024 * 1024)
    print(
        f"[Client] Received {len(jpeg_frames)} frames ({fps} FPS detected) in {dt:.2f}s "
        f"({len(jpeg_frames)/dt:.1f} WAN FPS, {total_mb:.2f} MB transferred)"
    )

    if args.save_frame0:
        with open(args.save_frame0, "wb") as f:
            f.write(jpeg_frames[0])
        print(f"[Client] Saved raw frame 0 -> {args.save_frame0}")

    with tempfile.NamedTemporaryFile(suffix=".f32", delete=False) as tmp_pcm:
        tmp_pcm.write(out_pcm)
        tmp_pcm_path = tmp_pcm.name

    try:
        proc = subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-framerate", str(fps), "-f", "image2pipe", "-vcodec", "mjpeg", "-i", "pipe:0",
                "-f", "f32le", "-ar", "16000", "-ac", "1", "-i", tmp_pcm_path,
                "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k", "-shortest", args.out,
            ],
            input=b"".join(jpeg_frames),
            capture_output=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg mux failed: {proc.stderr.decode(errors='ignore')}")
    finally:
        os.unlink(tmp_pcm_path)

    print(f"[Done] Saved synced video -> {os.path.abspath(args.out)}")


if __name__ == "__main__":
    main()
