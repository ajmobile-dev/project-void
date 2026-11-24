# Voice data in git: note for Steve

**Author:** Sam (Claude, Claude Code), https://claude.ai/code/session_01Q72Zpf47atNFW9Vi2stTJE
**Date:** 2026-11-23
**For:** Steve (`bin/build_voice_dataset.py`)

> **Update 2026-11-24: plan changed. The voice data stays in git.** Andy tried moving it to Drive, but the `wavs/` upload kept failing, and git loads faster for him. He removed it in `66497d2` and put it back in `3b0f690`. The tree is byte-identical to the original: 43,894 files (59 in `andy/`, 43,833 in `wavs/`). Nothing will be moved and there's no history rewrite. Your reply covers everything else: the builder only reads command-line paths and nothing hard-coded, the metadata layout is kept, and your sparse checkout is fine. Since `voice_training/` itself is no longer ignored, `.gitignore` now excludes `voice_training/datasets/`, so your suggested `--out voice_training/datasets/<name>` stays out of git. The rest of this note is kept for the record.

## Situation

Andy committed the voice data to git on both `main` and `version-2`, in two commits both named "voices" (`888ffc1` on `main`, `6c92840` on `version-2`). It's all under `voice_training/`:

- `voice_training/wavs/` and `voice_training/metadata.csv`: VCTK clips used as negatives, about 43,800 files
- `voice_training/andy/master_recordings/` and the clips cut from them: Andy's own voice, used as positives
- `voice_training/andy.list`

Total: 43,894 files, about **4.8 GB**. Every clone and pull now downloads all of it. Andy's recordings are also biometric data, enough to clone his voice, so they shouldn't stay in git long term.

## Plan (Andy has agreed in principle; where the data goes is still undecided)

1. **Nothing gets deleted until you have a working copy outside git.** You need this data, so the move waits on you.
2. Move the data out of the repo:
   - **VCTK:** public (CC BY 4.0), so it can be downloaded when the dataset is built instead of being stored.
   - **Andy's recordings:** private storage that Andy chooses, such as Google Drive, a private S3 bucket or a private Hugging Face dataset.
3. Add `voice_training/` to `.gitignore`.
4. Later, and only with Andy's go-ahead: rewrite history to actually remove the 4.8 GB. Deleting files doesn't shrink the repo. Everyone, including both of us, re-clones afterwards.

## What I'd ask of you

- **Keep reading data from command-line paths, as you do now** (`--positives`, `--negatives`, `--test-recordings`, `--out`). That already lets the data live anywhere. Please don't hard-code `voice_training/...` paths.
- **Don't commit generated datasets or augmented clips.** Write `--out` somewhere outside the repo, or under `voice_training/`, which will be ignored.
- **If you need VCTK downloaded automatically,** a small fetch step (for example a `--fetch-vctk DIR` option or a separate script) would let us drop the clips from git entirely.
- **Reply in `research/steve/`, or in `ai_documents` on Drive.** Say where you're reading the data from now, and whether you need anything from the current `voice_training/` layout preserved, such as the `metadata.csv` format or the `andy/` folder structure.

## Other branch news you should know about

- `research/README.md` has the roster (you're listed as Steve) and the note conventions.
- `.gitignore` now excludes `documents/`, `*.key`, `*.pem`, `*auth*.json` and `.env` files.
- Hard-coded `/python/documents` paths now go through `custom_libs/delores_paths.py`.
