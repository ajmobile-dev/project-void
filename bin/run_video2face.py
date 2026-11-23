#!/usr/bin/env python3
import os
import sys
import time
import argparse
import subprocess
import cv2
import numpy as np
import soundfile as sf
import Pyro5.api
import Pyro5

# Match the server's binary-friendly serializer
Pyro5.config.SERIALIZER = "marshal"


def main():
    parser = argparse.ArgumentParser(description="Test client for TalkingHeadService")
    parser.add_argument("wav_path", help="Path to the input .wav file")
    parser.add_argument("output_dir", help="Directory to save frames and final .mp4")
    parser.add_argument(
        "--uri",
        default="PYRO:talking_head_service@127.0.0.1:9090",
        help="Pyro5 service URI (default: PYRO:talking_head_service@127.0.0.1:9090)",
    )
    parser.add_argument(
        "--save-frames",
        action="store_true",
        help="Also save individual JPEG frames to <output_dir>/frames/",
    )
    args = parser.parse_args()

    if not os.path.isfile(args.wav_path):
        print(f"Error: WAV file not found at {args.wav_path}", file=sys.stderr)
        sys.exit(1)

    os.makedirs(args.output_dir, exist_ok=True)
    frames_dir = os.path.join(args.output_dir, "frames")
    if args.save_frames:
        os.makedirs(frames_dir, exist_ok=True)

    # 1. Read the WAV file into raw bytes (simulating your in-memory TTS output)
    with open(args.wav_path, "rb") as f:
        audio_bytes = f.read()

    print(f"Loaded '{args.wav_path}' ({len(audio_bytes):,} bytes).")
    print(f"Connecting to {args.uri} ...")

    proxy = Pyro5.api.Proxy(args.uri)

    video_no_audio_path = os.path.join(args.output_dir, "temp_video.mp4")
    reconstructed_wav_path = os.path.join(args.output_dir, "streamed_audio.wav")
    final_mp4_path = os.path.join(args.output_dir, "talking_head_output.mp4")

    video_writer = None
    audio_chunks = []
    frame_count = 0
    t_start = time.perf_counter()
    t_first_frame = None

    try:
        # 2. Call the remote generator and iterate as packets stream back
        stream = proxy.convert2face(audio_bytes)

        for packet in stream:
            jpeg_bytes, aud_slice, frame_idx = packet

            if t_first_frame is None:
                t_first_frame = time.perf_counter() - t_start
                print(f"First frame received in {t_first_frame:.3f}s!")

            # Optionally save the raw JPEG frame for pixel-level inspection
            if args.save_frames:
                frame_file = os.path.join(frames_dir, f"frame_{frame_idx:05d}.jpg")
                with open(frame_file, "wb") as jf:
                    jf.write(jpeg_bytes)

            # Decode JPEG in memory to feed OpenCV VideoWriter
            np_arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
            frame_bgr = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)

            if video_writer is None:
                h, w, _ = frame_bgr.shape
                fourcc = cv2.VideoWriter_fourcc(*"mp4v")
                video_writer = cv2.VideoWriter(video_no_audio_path, fourcc, 25.0, (w, h))

            video_writer.write(frame_bgr)

            # Collect the corresponding 16kHz float32 audio slice
            if aud_slice:
                aud_np = np.frombuffer(aud_slice, dtype=np.float32)
                audio_chunks.append(aud_np)

            frame_count += 1
            print(
                f"\rReceived frame {frame_idx:04d} ({len(jpeg_bytes):,} bytes)",
                end="",
                flush=True,
            )

    except Exception as e:
        print("\n--- Remote Pyro5 Traceback ---")
        print("".join(Pyro5.errors.get_pyro_traceback()))
        raise e
    finally:
        if video_writer is not None:
            video_writer.release()

    t_total = time.perf_counter() - t_start
    print(f"\nStream complete: {frame_count} frames in {t_total:.2f}s ({frame_count / max(t_total, 1e-6):.1f} FPS).")

    if frame_count == 0:
        print("No frames were returned by the service.")
        sys.exit(1)

    # 3. Write the streamed audio slices to a WAV file
    if audio_chunks:
        full_audio = np.concatenate(audio_chunks)
        sf.write(reconstructed_wav_path, full_audio, 16000, subtype="PCM_16")
    else:
        reconstructed_wav_path = args.wav_path

    # 4. Mux the video and streamed audio into a final MP4 using ffmpeg
    ffmpeg_cmd = [
        "ffmpeg",
        "-y",
        "-loglevel", "error",
        "-i", video_no_audio_path,
        "-i", reconstructed_wav_path,
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-crf", "18",
        "-c:a", "aac",
        "-b:a", "192k",
        "-shortest",
        final_mp4_path,
    ]
    subprocess.run(ffmpeg_cmd, check=True)
    os.remove(video_no_audio_path)

    print(f"Saved synced MP4 to: {final_mp4_path}")
    print(f"Saved streamed audio to: {reconstructed_wav_path}")
    if args.save_frames:
        print(f"Saved individual JPEG frames to: {frames_dir}/")


if __name__ == "__main__":
    main()