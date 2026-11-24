#!/usr/bin/env python3
"""
Stream an unofficial Hugging Face Common Voice mirror (Parquet-based)
and export random unique-speaker negative clips as 16-bit PCM WAV files.

Requirements (Python 3.12):
    pip install datasets soundfile numpy scipy torchcodec
"""

import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
import soundfile as sf
from scipy.signal import resample_poly
from math import gcd
from datasets import load_dataset


def extract_audio_array_and_rate(audio_obj) -> tuple[np.ndarray, int]:
    """Handle both legacy dict audio objects and newer torchcodec AudioDecoder objects."""
    if isinstance(audio_obj, dict):
        array = np.asarray(audio_obj["array"], dtype=np.float32)
        sample_rate = int(audio_obj["sampling_rate"])
        return array, sample_rate

    if hasattr(audio_obj, "get_all_samples"):
        samples = audio_obj.get_all_samples()
        data = samples.data
        if hasattr(data, "cpu"):
            data = data.cpu().numpy()
        array = np.asarray(data, dtype=np.float32)
        # Convert (channels, samples) to mono 1D array if needed
        if array.ndim == 2:
            array = np.mean(array, axis=0)
        sample_rate = int(samples.sample_rate)
        return array, sample_rate

    raise TypeError(f"Unsupported audio object type: {type(audio_obj)}")


def resample_audio(audio: np.ndarray, orig_sr: int, target_sr: int) -> np.ndarray:
    """Explicitly resample 1D float32 audio to target_sr."""
    if orig_sr == target_sr:
        return audio
    divisor = gcd(orig_sr, target_sr)
    up = target_sr // divisor
    down = orig_sr // divisor
    return resample_poly(audio, up, down).astype(np.float32)


def export_negative_clips(
    repo_id: str,
    language: str,
    split: str,
    num_clips: int,
    target_sr: int,
    min_duration: float,
    max_duration: float,
    output_dir: Path,
    seed: int,
    buffer_size: int,
    unique_speakers: bool,
    exclude_client_ids: set[str],
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = output_dir / "manifest.jsonl"

    print(f"Streaming '{repo_id}' (config='{language}', split='{split}')...")
    dataset = load_dataset(
        repo_id,
        language,
        split=split,
        streaming=True,
    )

    shuffled_stream = dataset.shuffle(seed=seed, buffer_size=buffer_size)

    seen_speakers: set[str] = set(exclude_client_ids)
    saved_count = 0
    inspected_count = 0

    with manifest_path.open("w", encoding="utf-8") as manifest_file:
        for row in shuffled_stream:
            if saved_count >= num_clips:
                break

            inspected_count += 1
            client_id = str(row.get("client_id") or f"unknown_{inspected_count}")

            if unique_speakers and client_id in seen_speakers:
                continue

            audio_field = row.get("audio")
            if audio_field is None:
                continue

            try:
                audio_array, orig_sr = extract_audio_array_and_rate(audio_field)
            except Exception as exc:
                print(f"[Skip] Failed to decode row {inspected_count}: {exc}")
                continue

            if audio_array.ndim > 1:
                audio_array = np.mean(audio_array, axis=-1)

            duration_sec = len(audio_array) / float(orig_sr)
            if duration_sec < min_duration or duration_sec > max_duration:
                continue

            # Resample explicitly to avoid streaming cast_column issues
            if orig_sr != target_sr:
                audio_array = resample_audio(audio_array, orig_sr, target_sr)

            # Clip to [-1.0, 1.0] to prevent integer overflow when writing PCM_16
            audio_array = np.clip(audio_array, -1.0, 1.0)

            speaker_hash = hashlib.sha1(client_id.encode("utf-8")).hexdigest()[:10]
            filename = f"neg_{saved_count:05d}_{speaker_hash}.wav"
            wav_path = output_dir / filename

            sf.write(
                file=str(wav_path),
                data=audio_array,
                samplerate=target_sr,
                subtype="PCM_16",
            )

            seen_speakers.add(client_id)
            saved_count += 1

            record = {
                "file": filename,
                "client_id": client_id,
                "duration_sec": round(len(audio_array) / float(target_sr), 3),
                "sample_rate": target_sr,
                "sentence": row.get("sentence", ""),
                "up_votes": row.get("up_votes"),
                "down_votes": row.get("down_votes"),
            }
            manifest_file.write(json.dumps(record, ensure_ascii=False) + "\n")

            if saved_count % 10 == 0 or saved_count == num_clips:
                print(f"Exported {saved_count}/{num_clips} clips (inspected {inspected_count} rows)...")

    print(f"Done. Saved {saved_count} 16-bit WAV clips and manifest to: {output_dir.resolve()}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Stream an unofficial HF Common Voice mirror and export random 16-bit WAV clips."
    )
    parser.add_argument(
        "--repo-id",
        type=str,
        default="fsicoli/common_voice_22_0",
        help="Parquet-based Hugging Face mirror dataset ID (default: fsicoli/common_voice_22_0)",
    )
    parser.add_argument(
        "--language",
        type=str,
        default="en",
        help="Language configuration code, e.g. 'en', 'es', 'fr' (default: en)",
    )
    parser.add_argument(
        "--split",
        type=str,
        default="train",
        help="Dataset split to stream, e.g. 'train', 'validation', 'test', 'other' (default: train)",
    )
    parser.add_argument(
        "--num-clips",
        type=int,
        default=100,
        help="Number of negative clips to export (default: 100)",
    )
    parser.add_argument(
        "--sample-rate",
        type=int,
        default=16000,
        help="Output WAV sample rate in Hz (default: 16000)",
    )
    parser.add_argument(
        "--min-duration",
        type=float,
        default=1.0,
        help="Minimum clip duration in seconds (default: 1.0)",
    )
    parser.add_argument(
        "--max-duration",
        type=float,
        default=10.0,
        help="Maximum clip duration in seconds (default: 10.0)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("negative_clips_wav"),
        help="Directory to save 16-bit WAV files and manifest.jsonl (default: ./negative_clips_wav)",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for stream reservoir shuffling (default: 42)",
    )
    parser.add_argument(
        "--buffer-size",
        type=int,
        default=1000,
        help="Reservoir shuffle buffer size (default: 1000)",
    )
    parser.add_argument(
        "--allow-duplicate-speakers",
        action="store_true",
        help="Allow multiple clips from the same client_id (default: enforce 1 clip per speaker)",
    )
    parser.add_argument(
        "--exclude-speakers-file",
        type=Path,
        default=None,
        help="Optional newline-delimited file of client_ids to exclude (e.g., from another split)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    exclude_ids: set[str] = set()
    if args.exclude_speakers_file and args.exclude_speakers_file.exists():
        exclude_ids = {
            line.strip()
            for line in args.exclude_speakers_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        }

    export_negative_clips(
        repo_id=args.repo_id,
        language=args.language,
        split=args.split,
        num_clips=args.num_clips,
        target_sr=args.sample_rate,
        min_duration=args.min_duration,
        max_duration=args.max_duration,
        output_dir=args.output_dir,
        seed=args.seed,
        buffer_size=args.buffer_size,
        unique_speakers=not args.allow_duplicate_speakers,
        exclude_client_ids=exclude_ids,
    )


if __name__ == "__main__":
    main()
