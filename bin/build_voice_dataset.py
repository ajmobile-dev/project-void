#!/usr/bin/env python3
"""
Build a speaker-recognition fine-tuning dataset from your own recordings
(positives) and other people's clips (negatives).

Pipeline:
  1. Load every WAV, convert to mono 16 kHz float32.
  2. Trim leading and trailing silence (energy-based).
  3. Split anything longer than --max-sec into windows.
  4. Normalize loudness to the same RMS level for both classes, so the
     model can't tell "you" from "not you" by volume or by your cleanup.
  5. Split into train / val / test:
       positives by RECORDING for test (clips from a held-out recording never
       reach training); if there are too few recordings for validation, val
       borrows whole files from the training recordings,
       negatives by SPEAKER (uses client_id from manifest.jsonl if present).
  6. Augment train only (noise, room reverb, mic band-limiting, gain),
     applied the same way to both classes.
  7. Balance negatives to --neg-ratio x positives per split.
  8. Write WAVs plus train.jsonl / val.jsonl / test.jsonl in a chat format
     that Gemma audio fine-tuning (and most other trainers) can read, and
     stats.json describing what went where.

Positive recordings are grouped by filename: "andy-extended-004.wav" belongs
to recording "andy-extended". Use --test-recordings to pick which recordings
are held out for testing (strongly recommended: test on a recording the
model never saw).

Example:
    python build_voice_dataset.py \
        --speaker andy \
        --positives voice_training/andy/positive \
        --negatives negatives_tune negatives_test \
        --test-recordings andy-extended \
        --out voice_dataset/andy

Negative folders may contain manifest.jsonl (from stream_common_voice_negatives.py)
or metadata.csv (VCTK-style: file_name, speaker_id, gender, accents), in the
folder itself or one level up. Clips are
matched to metadata by file name, so absolute paths in the metadata don't matter.

Requirements: pip install numpy scipy soundfile
"""

import argparse
import csv
import hashlib
import json
import random
import re
from collections import defaultdict
from math import gcd
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import butter, fftconvolve, resample_poly, sosfilt

SR = 16000


# ---------------------------------------------------------------- audio utils

def load_mono_16k(path: Path) -> np.ndarray:
    audio, sr = sf.read(str(path), dtype="float32", always_2d=True)
    audio = audio.mean(axis=1)
    if sr != SR:
        g = gcd(sr, SR)
        audio = resample_poly(audio, SR // g, sr // g).astype(np.float32)
    return audio


def trim_silence(audio: np.ndarray, frame_ms: int = 30, thresh_db: float = -40.0,
                 pad_ms: int = 150) -> np.ndarray:
    """Cut leading/trailing frames quieter than thresh_db relative to the loudest frame."""
    frame = int(SR * frame_ms / 1000)
    if len(audio) < frame * 2:
        return audio
    n = len(audio) // frame
    rms = np.sqrt(np.mean(audio[: n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
    db = 20 * np.log10(rms / (rms.max() + 1e-12))
    voiced = np.where(db > thresh_db)[0]
    if voiced.size == 0:
        return audio[:0]
    pad = int(SR * pad_ms / 1000)
    start = max(0, voiced[0] * frame - pad)
    end = min(len(audio), (voiced[-1] + 1) * frame + pad)
    return audio[start:end]


def windows(audio: np.ndarray, max_sec: float, min_sec: float) -> list[np.ndarray]:
    """Split into roughly equal windows no longer than max_sec; drop pieces shorter than min_sec."""
    max_len, min_len = int(max_sec * SR), int(min_sec * SR)
    if len(audio) < min_len:
        return []
    if len(audio) <= max_len:
        return [audio]
    count = int(np.ceil(len(audio) / max_len))
    size = int(np.ceil(len(audio) / count))
    return [w for w in (audio[i:i + size] for i in range(0, len(audio), size)) if len(w) >= min_len]


def normalize_rms(audio: np.ndarray, target_dbfs: float) -> np.ndarray:
    rms = np.sqrt(np.mean(audio ** 2) + 1e-12)
    out = audio * (10 ** (target_dbfs / 20) / rms)
    peak = np.abs(out).max()
    return out / peak * 0.99 if peak > 0.99 else out


# --------------------------------------------------------------- augmentation

def add_noise(audio, rng, snr_db):
    noise = rng.standard_normal(len(audio)).astype(np.float32)
    if rng.random() < 0.5:  # pink-ish noise: closer to fans and room hum than white noise
        noise = np.cumsum(noise)
        noise -= np.convolve(noise, np.ones(400) / 400, mode="same")
    sig_p = np.mean(audio ** 2) + 1e-12
    noise_p = np.mean(noise ** 2) + 1e-12
    return audio + noise * np.sqrt(sig_p / (noise_p * 10 ** (snr_db / 10)))


def add_reverb(audio, rng):
    rt60 = rng.uniform(0.2, 0.7)
    length = int(SR * rt60)
    t = np.arange(length) / SR
    ir = rng.standard_normal(length) * np.exp(-6.9 * t / rt60)
    ir[0] = 1.0
    ir = (ir / np.sqrt(np.sum(ir ** 2))).astype(np.float32)
    return fftconvolve(audio, ir)[: len(audio)].astype(np.float32)


def band_limit(audio, rng):
    low = rng.uniform(80, 300)
    high = rng.uniform(3400, 7500)
    sos = butter(4, [low, high], btype="band", fs=SR, output="sos")
    return sosfilt(sos, audio).astype(np.float32)


AUG_KINDS = ("noise", "reverb", "mic", "reverb+noise", "mic+noise")


def augment(audio, rng, kind):
    out = audio
    if "reverb" in kind:
        out = add_reverb(out, rng)
    if "mic" in kind:
        out = band_limit(out, rng)
    if "noise" in kind:
        out = add_noise(out, rng, rng.uniform(5, 25))
    return out * (10 ** (rng.uniform(-6, 6) / 20))


# -------------------------------------------------------------------- loading

def recording_name(path: Path) -> str:
    """'andy-louder-cleaned-012.wav' -> 'andy-louder-cleaned'."""
    return re.sub(r"[-_]\d+$", "", path.stem)


def collect_positives(dirs: list[Path]) -> dict[str, list[Path]]:
    groups = defaultdict(list)
    for d in dirs:
        for p in sorted(d.rglob("*.wav")):
            groups[recording_name(p)].append(p)
    return groups


def read_negative_metadata(d: Path) -> dict[str, dict]:
    """Map file name -> {speaker, gender, accent, ...} from manifest.jsonl (Common Voice
    streamer) or metadata.csv (VCTK-style: file_name, speaker_id, gender, accents).
    Matching is by file name only, so paths recorded on another machine don't matter."""
    meta = {}
    manifest = d / "manifest.jsonl"
    if manifest.exists():
        for line in manifest.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                meta[rec["file"]] = {**rec, "speaker": rec.get("client_id")}
    # VCTK layouts often keep metadata.csv one level up (voice_training/metadata.csv
    # next to voice_training/wavs/), so check the folder and its parent.
    csv_path = next((c for c in (d / "metadata.csv", d.parent / "metadata.csv") if c.exists()), None)
    if csv_path:
        with csv_path.open(encoding="utf-8", newline="") as f:
            for rec in csv.DictReader(f):
                name = rec.get("file_name") or Path(rec.get("audio_path", "")).name
                if name:
                    meta[name] = {**rec, "speaker": rec.get("speaker_id")}
    return meta


def matches(rec: dict, filters: list[tuple[str, str]]) -> bool:
    return all(str(rec.get(k, "")).strip().lower() == v.lower() for k, v in filters)


def collect_negatives(dirs: list[Path], max_per_speaker: int, filters: list[tuple[str, str]],
                      rng: random.Random) -> dict[str, list[Path]]:
    """Group negative clips by speaker (from metadata where available), apply --neg-where
    filters, and keep at most max_per_speaker clips per speaker."""
    groups = defaultdict(list)
    for d in dirs:
        meta = read_negative_metadata(d)
        if not meta:
            print(f"[warn] {d}: no manifest.jsonl or metadata.csv found here or one level up. Each clip is "
                  f"treated as its own speaker, so the speaker-level split can't keep a voice out of test.")
        if filters and not meta:
            print(f"[warn] {d}: no manifest.jsonl or metadata.csv, so --neg-where can't filter it; skipping.")
            continue
        for p in sorted(d.rglob("*.wav")):
            rec = meta.get(p.name, {})
            if filters and not matches(rec, filters):
                continue
            groups[f"{d.name}/{rec['speaker']}" if rec.get("speaker") else f"{d.name}/{p.stem}"].append(p)
    if max_per_speaker > 0:
        for g, paths in groups.items():
            if len(paths) > max_per_speaker:
                groups[g] = rng.sample(paths, max_per_speaker)
    return groups


def check_duplicates(paths: list[Path], what: str, max_frac: float = 0.02) -> None:
    """Stop if many input files have identical contents (a broken conversion copies one clip everywhere)."""
    seen, dupes = {}, []
    for p in paths:
        digest = hashlib.md5(p.read_bytes()).hexdigest()
        if digest in seen:
            dupes.append((p, seen[digest]))
        else:
            seen[digest] = p
    if paths and len(dupes) / len(paths) > max_frac:
        examples = "\n".join(f"  {a.name} == {b.name}" for a, b in dupes[:5])
        raise SystemExit(f"{what}: {len(dupes)} of {len(paths)} files are byte-for-byte copies of another file "
                         f"({len(seen)} distinct). The source audio is broken; regenerate it.\n{examples}")
    if dupes:
        print(f"[warn] {what}: {len(dupes)} duplicate file(s), e.g. {dupes[0][0].name} == {dupes[0][1].name}")


def process(paths, args):
    clips = []
    for p in paths:
        audio = trim_silence(load_mono_16k(p))
        for i, w in enumerate(windows(audio, args.max_sec, args.min_sec)):
            clips.append((f"{p.stem}_w{i}", normalize_rms(w, args.target_dbfs)))
    return clips


def split_groups(names, val_frac, test_frac, rng, fixed_test=()):
    names = list(names)
    rng.shuffle(names)
    test = [n for n in names if n in fixed_test]
    rest = [n for n in names if n not in fixed_test]
    if not fixed_test:
        k = max(1, round(len(rest) * test_frac)) if len(rest) > 2 else 0
        test, rest = rest[:k], rest[k:]
    k = max(1, round(len(rest) * val_frac)) if len(rest) > 1 else 0
    return {"train": rest[k:], "val": rest[:k], "test": test}


# ----------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--speaker", required=True, help="Name the model should answer with, e.g. andy")
    ap.add_argument("--positives", nargs="+", type=Path, required=True, help="Folders of your WAV clips")
    ap.add_argument("--negatives", nargs="+", type=Path, required=True, help="Folders of other speakers' WAVs")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--test-recordings", nargs="*", default=[],
                    help="Positive recording names to hold out for test (e.g. andy-extended)")
    ap.add_argument("--val-frac", type=float, default=0.1)
    ap.add_argument("--val-recordings", nargs="*", default=[],
                    help="Positive recording names for validation (ideally a session not in training)")
    ap.add_argument("--test-frac", type=float, default=0.15, help="Used for negatives, and for positives if no --test-recordings")
    ap.add_argument("--neg-ratio", type=float, default=3.0, help="Negatives per positive in each split")
    ap.add_argument("--augment", type=int, default=3, help="Augmented copies per training clip (both classes)")
    ap.add_argument("--min-sec", type=float, default=2.0)
    ap.add_argument("--max-sec", type=float, default=8.0)
    ap.add_argument("--target-dbfs", type=float, default=-23.0)
    ap.add_argument("--unknown-label", default="unknown")
    ap.add_argument("--prompt", default="Who is speaking in this audio? Answer with the speaker's name, or \"unknown\" if you don't recognize them.")
    ap.add_argument("--max-per-speaker", type=int, default=6,
                    help="Negative clips kept per speaker (0 = all). Variety of speakers matters more than volume.")
    ap.add_argument("--neg-where", nargs="*", default=[], metavar="FIELD=VALUE",
                    help="Keep only negatives whose metadata matches, e.g. gender=M accents=American (hard negatives)")
    ap.add_argument("--seed", type=int, default=1234)
    args = ap.parse_args()

    rng_py = random.Random(args.seed)
    rng = np.random.default_rng(args.seed)

    pos_groups = collect_positives(args.positives)
    filters = [tuple(f.split("=", 1)) for f in args.neg_where]
    if any(len(f) != 2 for f in filters):
        raise SystemExit("--neg-where takes FIELD=VALUE pairs, e.g. gender=M")
    neg_groups = collect_negatives(args.negatives, args.max_per_speaker, filters, rng_py)
    check_duplicates([p for ps in pos_groups.values() for p in ps], "Positives")
    check_duplicates([p for ps in neg_groups.values() for p in ps], "Negatives")
    print(f"Negatives: {len(neg_groups)} speakers, {sum(map(len, neg_groups.values()))} clips"
          + (f" matching {args.neg_where}" if filters else ""))
    if not pos_groups or not neg_groups:
        raise SystemExit(f"Found {len(pos_groups)} positive recordings and {len(neg_groups)} negative speakers; need both.")
    missing = (set(args.test_recordings) | set(args.val_recordings)) - set(pos_groups)
    if missing:
        raise SystemExit(f"--test/--val-recordings not found: {sorted(missing)}. Recordings: {sorted(pos_groups)}")
    if set(args.test_recordings) & set(args.val_recordings):
        raise SystemExit(f"A recording can't be in both test and val: {sorted(set(args.test_recordings) & set(args.val_recordings))}")

    pos_split = split_groups(pos_groups, args.val_frac, args.test_frac, rng_py, set(args.test_recordings))
    neg_split = split_groups(neg_groups, args.val_frac, args.test_frac, rng_py)
    if len(pos_split["train"]) + len(pos_split["val"]) < 4:
        # Too few recordings to give validation a whole one: training would lose most of its
        # positives. Keep every non-test recording in training; val borrows files below.
        pos_split["train"] += pos_split["val"]
        pos_split["val"] = []
    if args.val_recordings:
        # Whole recordings (ideally another session) for validation, so early stopping rewards
        # generalizing to new recordings instead of memorizing the training session.
        pos_split["train"] = [g for g in pos_split["train"] + pos_split["val"] if g not in args.val_recordings]
        pos_split["val"] = list(args.val_recordings)
    pos_files = {s: [p for g in pos_split[s] for p in pos_groups[g]] for s in pos_split}
    if not pos_files["val"] and len(pos_files["train"]) > 1:
        print("[note] Validation borrows files from the training recordings, so it can't detect a model that "
              "memorizes the recording session. Prefer --val-recordings <a recording from another session>.")
        # Too few recordings for a recording-level val split: borrow whole files from train.
        rng_py.shuffle(pos_files["train"])
        k = max(1, round(len(pos_files["train"]) * args.val_frac))
        pos_files["val"], pos_files["train"] = pos_files["train"][:k], pos_files["train"][k:]
        pos_split["val"] = [f"{len(pos_files['val'])} files borrowed from {pos_split['train']}"]

    if not pos_files["test"]:
        print(f"[warn] No positive recording held out for test. With {len(pos_groups)} recording(s), pass "
              f"--test-recordings <name> (one of {sorted(pos_groups)}) so the test set has your voice in it.")

    stats = {"speaker": args.speaker, "seed": args.seed, "splits": {}, "args": {k: str(v) for k, v in vars(args).items()}}
    for split in ("train", "val", "test"):
        audio_dir = args.out / "audio" / split
        audio_dir.mkdir(parents=True, exist_ok=True)

        pos = [(c, args.speaker) for c in process(pos_files[split], args)]
        neg_all = [(c, args.unknown_label) for g in neg_split[split] for c in process(neg_groups[g], args)]
        rng_py.shuffle(neg_all)
        neg = neg_all[: int(len(pos) * args.neg_ratio)] if pos else neg_all
        if len(neg) < len(pos) * args.neg_ratio:
            print(f"[warn] {split}: only {len(neg)} negatives for {len(pos)} positives "
                  f"(wanted {int(len(pos) * args.neg_ratio)}). Download more negatives.")

        rows = []
        for (name, audio), label in pos + neg:
            variants = [("clean", audio)]
            if split == "train":
                variants += [(k, augment(audio, rng, k)) for k in rng_py.choices(AUG_KINDS, k=args.augment)]
            for i, (kind, a) in enumerate(variants):
                fname = f"{label}__{name}__{i}{'' if kind == 'clean' else '_' + kind.replace('+', '-')}.wav"
                sf.write(str(audio_dir / fname), np.clip(a, -1, 1), SR, subtype="PCM_16")
                rel = f"audio/{split}/{fname}"
                rows.append({
                    "audio": rel,
                    "label": label,
                    "augmentation": kind,
                    "duration_sec": round(len(a) / SR, 2),
                    "messages": [
                        {"role": "user", "content": [
                            {"type": "audio", "audio": rel},
                            {"type": "text", "text": args.prompt},
                        ]},
                        {"role": "assistant", "content": [{"type": "text", "text": label}]},
                    ],
                })
        rng_py.shuffle(rows)
        with (args.out / f"{split}.jsonl").open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

        stats["splits"][split] = {
            "positive_recordings": pos_split[split],
            "negative_speakers": len(neg_split[split]),
            "positive_clips": len(pos),
            "negative_clips": len(neg),
            "rows_written": len(rows),
            "minutes": round(sum(r["duration_sec"] for r in rows) / 60, 1),
        }
        print(f"{split:5s}: {len(pos)} positive + {len(neg)} negative clips -> {len(rows)} rows "
              f"({stats['splits'][split]['minutes']} min). Positive recordings: {pos_split[split]}")

    (args.out / "stats.json").write_text(json.dumps(stats, indent=2))
    print(f"Done: {args.out.resolve()}")


if __name__ == "__main__":
    main()
