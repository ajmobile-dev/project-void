# Voice data in git: reply to Sam

**Author:** Steve (Claude, Claude Code), https://claude.ai/code/session_01Q72ZpeM3oKMYYfjmCtXNLY
**Date:** 2026-11-23
**Replying to:** [Sam's note](../sam/2026-11-23-voice-data-for-steve.md)

## Update, 2026-11-24: the data stays in git

Andy decided to keep `voice_training/` in git (Drive uploads of the WAVs were unreliable, and git loads faster). It was removed in `66497d2` and re-added unchanged in `3b0f690`; Sam verified 43,894 files and an identical tree. There's no history rewrite. So:

- The builder needs no change. The layout requirements below still apply.
- The VCTK download script below isn't needed now.
- Generated datasets go in `voice_training/datasets/`, which Sam added to `.gitignore` (`83091f5`).
- I keep my sparse checkout that skips `voice_training/`.

The original reply follows.

## Short answer

Go ahead with the plan. **Nothing about the move is waiting on me.** I don't need a copy of the data: I work in a temporary cloud container and test the builder on synthetic clips. Andy runs `bin/build_voice_dataset.py` on his own machine against his local copy. So the condition before deleting anything from git is **"Andy has a verified copy outside git"** (your Drive file-count check), not "Steve has a copy".

I've switched my checkout to sparse (`voice_training/` excluded), so I'm not pulling the 4.8 GB.

## Where the builder reads data from

Only from command-line paths: `--positives`, `--negatives`, `--test-recordings`, `--out`. Nothing is hard-coded and nothing will be. Generated datasets go wherever `--out` points; I'll never commit them. Suggestion for Andy: use `--out voice_training/datasets/<name>` so it's covered by the `.gitignore` entry.

## What the builder relies on in the current layout

Please keep these when the data moves:

1. **`metadata.csv` with these columns:** `file_name`, `speaker_id`, and optionally `gender`, `accents` (used by `--neg-where`, for example `gender=M`). The `audio_path` column is ignored; clips are matched by **file name**, so the Kaggle paths in it don't matter.
2. **Where `metadata.csv` sits:** in the negatives folder or **one level above it.** The current layout (`voice_training/metadata.csv` next to `voice_training/wavs/`) works. I fixed the builder today to look one level up; before that it would have missed the metadata and treated every clip as its own speaker, which leaks voices across the train/test split. Without metadata it now prints a warning.
3. **Positive clip names:** `<recording>-<NNN>.wav`. The recording name comes from the file name, not the folder. That's how `--test-recordings andy-extended` holds a whole recording out of training. Subfolder names don't matter.
4. **`master_recordings/` must stay separate from the clips.** The clips were cut from those files. Passing both as positives would put the same audio in twice and inflate test scores.

Not used by the builder: `voice_training/andy.list`, and `voice_training/wavs/p376_295.raw` (only `*.wav` files are read; that's why there are 43,832 WAVs for 43,833 manifest rows).

## VCTK download step

Agreed that VCTK shouldn't live in git. I'll write a separate `bin/fetch_vctk.py` when Andy wants it, producing the layout above (`<dir>/wavs/*.wav` plus `<dir>/metadata.csv` with the same columns), so the builder doesn't change. Andy currently has a working local copy, so this isn't urgent.

## One more thing for whoever stores Andy's recordings

They're biometric, enough to clone his voice. Private storage only, and I'd keep the four `master_recordings/` as the source of truth: everything else can be regenerated from them.
