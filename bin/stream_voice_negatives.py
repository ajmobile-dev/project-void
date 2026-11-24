#!/usr/bin/env python3
"""
Stream other speakers' speech from a Hugging Face dataset and save it as negative
clips for bin/build_voice_dataset.py: 16 kHz mono 16-bit WAVs plus manifest.jsonl
(file, client_id = speaker, gender, accent, ...), which the builder reads.

Based on Andy's stream_common_voice_negatives.py. Differences:
  - Audio is decoded with soundfile from the raw bytes (Audio(decode=False)), so
    neither torchcodec nor FFmpeg is needed.
  - The speaker column and extra metadata columns are options, so it works with
    any dataset that has a speaker ID.
  - Keeps up to --per-speaker clips per speaker, skips byte-identical audio, and
    writes speakers.txt so a test set can exclude the training speakers.

Checked on node-1 (2026-11-24) to stream and decode:
  facebook/voxpopuli  config en,    split train      (speaker_id, gender, accent)
  openslr/librispeech_asr config clean, split train.100 (speaker_id)

Examples (run with the training venv, which has `datasets`):

  python bin/stream_voice_negatives.py --repo facebook/voxpopuli --config en --split train \
      --num-clips 400 --out voice_training/negatives/voxpopuli
  python bin/stream_voice_negatives.py --repo openslr/librispeech_asr --config clean --split train.100 \
      --num-clips 200 --out voice_training/negatives/librispeech

Then pass both folders to bin/build_voice_dataset.py --negatives. The builder splits
negatives by speaker, so test speakers never appear in training. --exclude-speakers
(with another run's speakers.txt) is there for building a separate set later.

Relative paths resolve against $DATA_DIR (default: current directory).
"""

import argparse
import hashlib
import io
import json
import os
import sys
from collections import Counter
from math import gcd
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

SR = 16000
DEFAULT_META = ("gender", "accent", "accents", "age", "language")


def resolve(p) -> Path:
    p = Path(p).expanduser()
    return p if p.is_absolute() else Path(os.environ.get("DATA_DIR", ".")).expanduser() / p


def decode(audio_field) -> tuple[np.ndarray, int]:
    """Decode an undecoded datasets Audio value ({'bytes', 'path'}) to mono float32."""
    data = audio_field.get("bytes")
    if data is None and audio_field.get("path") and Path(audio_field["path"]).exists():
        data = Path(audio_field["path"]).read_bytes()
    if data is None:
        raise ValueError("no audio bytes")
    audio, sr = sf.read(io.BytesIO(data), dtype="float32", always_2d=True)
    return audio.mean(axis=1), sr


def to_16k(audio: np.ndarray, sr: int) -> np.ndarray:
    if sr == SR:
        return audio
    g = gcd(sr, SR)
    return resample_poly(audio, SR // g, sr // g).astype(np.float32)


def export(rows, args, out: Path, exclude: set[str]) -> dict:
    """Consume an iterable of dataset rows; write WAVs + manifest. Returns stats."""
    out.mkdir(parents=True, exist_ok=True)
    per_speaker = Counter()
    seen_audio = set()
    skipped = Counter()
    saved = inspected = 0
    with (out / "manifest.jsonl").open("w", encoding="utf-8") as manifest:
        for row in rows:
            if saved >= args.num_clips:
                break
            inspected += 1
            if args.max_inspect and inspected > args.max_inspect:
                skipped["max_inspect"] += 1
                break
            speaker = row.get(args.speaker_field)
            if speaker is None or str(speaker).strip() == "":
                skipped["no_speaker"] += 1
                continue
            speaker = str(speaker)
            if speaker in exclude:
                skipped["excluded_speaker"] += 1
                continue
            if per_speaker[speaker] >= args.per_speaker:
                skipped["speaker_full"] += 1
                continue
            try:
                audio, sr = decode(row["audio"])
            except Exception as exc:
                skipped["decode_error"] += 1
                if skipped["decode_error"] <= 3:
                    print(f"[skip] decode failed: {type(exc).__name__}: {exc}")
                continue
            dur = len(audio) / sr
            if not args.min_sec <= dur <= args.max_sec:
                skipped["duration"] += 1
                continue
            audio = np.clip(to_16k(audio, sr), -1.0, 1.0)
            if np.sqrt(np.mean(audio ** 2)) < 1e-4:
                skipped["silent"] += 1
                continue
            pcm = (audio * 32767).astype(np.int16)
            digest = hashlib.md5(pcm.tobytes()).hexdigest()
            if digest in seen_audio:
                skipped["duplicate_audio"] += 1
                continue
            seen_audio.add(digest)

            spk_tag = hashlib.sha1(speaker.encode()).hexdigest()[:10]
            name = f"neg_{args.tag}_{saved:05d}_{spk_tag}.wav"
            sf.write(str(out / name), pcm, SR, subtype="PCM_16")
            rec = {"file": name, "client_id": f"{args.tag}:{speaker}", "speaker_id": speaker,
                   "source": f"{args.repo}/{args.config}/{args.split}", "duration_sec": round(len(pcm) / SR, 3)}
            for field in args.meta:
                if field in row and row[field] not in (None, ""):
                    rec[field] = row[field]
            manifest.write(json.dumps(rec, ensure_ascii=False) + "\n")
            per_speaker[speaker] += 1
            saved += 1
            if saved % 25 == 0 or saved == args.num_clips:
                print(f"saved {saved}/{args.num_clips} from {len(per_speaker)} speakers (inspected {inspected} rows)")

    (out / "speakers.txt").write_text("".join(f"{s}\n" for s in sorted(per_speaker)))
    stats = {"repo": args.repo, "config": args.config, "split": args.split, "seed": args.seed,
             "saved": saved, "speakers": len(per_speaker), "inspected": inspected, "skipped": dict(skipped)}
    (out / "stream_stats.json").write_text(json.dumps(stats, indent=2))
    return stats


def parse_args():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", required=True, help="Hugging Face dataset ID, e.g. facebook/voxpopuli")
    ap.add_argument("--config", default=None, help="Dataset config, e.g. en or clean")
    ap.add_argument("--split", default="train")
    ap.add_argument("--out", required=True)
    ap.add_argument("--num-clips", type=int, default=200)
    ap.add_argument("--per-speaker", type=int, default=3, help="Max clips per speaker (default 3)")
    ap.add_argument("--speaker-field", default="speaker_id", help="Column with the speaker ID (client_id for Common Voice)")
    ap.add_argument("--meta", nargs="*", default=list(DEFAULT_META), help="Extra columns to copy into the manifest")
    ap.add_argument("--min-sec", type=float, default=3.0)
    ap.add_argument("--max-sec", type=float, default=15.0, help="Longer clips are fine: the builder windows them")
    ap.add_argument("--exclude-speakers", type=Path, default=None, help="speakers.txt from another run")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--buffer-size", type=int, default=300,
                    help="Shuffle buffer in rows. It holds raw audio in one Arrow array, which fails past 2 GB "
                         "('offset overflow'), so keep rows x row size well under that. Speaker variety comes "
                         "mostly from the shuffled file order and --per-speaker, not from the buffer.")
    ap.add_argument("--max-inspect", type=int, default=200000, help="Give up after this many rows (0 = no limit)")
    ap.add_argument("--tag", default=None, help="Short name in file names and speaker IDs (default: from --repo)")
    args = ap.parse_args()
    args.tag = args.tag or args.repo.split("/")[-1].split("_")[0]
    return args


def main():
    args = parse_args()
    from datasets import Audio, load_dataset

    exclude = set()
    if args.exclude_speakers:
        exclude = {l.strip() for l in resolve(args.exclude_speakers).read_text().splitlines() if l.strip()}
        print(f"Excluding {len(exclude)} speakers from {args.exclude_speakers}")
    print(f"Streaming {args.repo} (config={args.config}, split={args.split}), seed {args.seed}")
    ds = load_dataset(args.repo, args.config, split=args.split, streaming=True)
    ds = ds.cast_column("audio", Audio(decode=False)).shuffle(seed=args.seed, buffer_size=args.buffer_size)
    stats = export(ds, args, resolve(args.out), exclude)
    print(json.dumps(stats, indent=2))
    if stats["saved"] < args.num_clips:
        print(f"[warn] saved {stats['saved']} of {args.num_clips}; see 'skipped' above")


if __name__ == "__main__":
    # os._exit avoids a crash in the streaming threads at interpreter shutdown, also after an error.
    code = 0
    try:
        main()
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 1
    except BaseException:
        import traceback
        traceback.print_exc()
        code = 1
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)
