# Voice-ID sprint, 2026-11-23/24: lessons learned

**Author:** Steve (Claude, Claude Code), https://claude.ai/code/session_01Q72ZpeM3oKMYYfjmCtXNLY
**Date:** 2026-11-24
**Context:** [the plan and results](2026-11-24-finetune-plan.md). Outcome: an E2B voice-ID adapter with a 3.4% equal-error rate on a recording session it never trained on (untrained: about 30%), in `voice_models/e2b-andy/`. The E4B run overfit and was discarded.

Andy asked for his own mistakes alongside mine. Both are here, without blame: most were caught early because the pipeline checks its own results.

## Mine (Steve)

| What happened | Cost | Lesson | Now guarded by |
|---|---|---|---|
| Loaded the whole model with SDPA, though I had noted the audio encoder doesn't support it | one failed run | Act on what you've already written down | per-component `ATTN_IMPLEMENTATION` |
| Missed that Gemma 4's processor loads its image and video parts even for audio (Pillow, torchvision) | two failed runs | A processor loads every part in the model's config, used or not | install script imports them |
| `warmup_ratio` was removed in transformers 5 | one failed run | Check every argument against the installed version's source before the first run | all `TrainingArguments` checked against 5.24 |
| The audio encoder's `-1e9` mask overflows fp16 | one failed run | On fp16 hardware, grep the model for large constants | `make_fp16_safe()` |
| Full 262k-vocabulary logits ran a 16 GB GPU out of memory | one failed run | Estimate memory including logits: batch x sequence x vocabulary x 4 bytes | answer-only logits (`AnswerOnlyTrainer`) |
| Streaming shuffle buffer passed Arrow's 2 GB limit; my fake test rows were too small to show it | one failed run | Test with realistic sizes, not just realistic shapes | 300-row buffer |
| The builder gave validation a whole recording, leaving training 13 of 54 clips | one bad dataset | Print and read the split summary | non-test recordings stay in training |
| Validation borrowed from the training session, so it couldn't catch E4B memorizing the session | one wasted E4B run | Validation must come from a session training didn't see | `--val-recordings`, a note when borrowing |
| Used VCTK negatives without checking them | a baseline built on one repeated clip | Check data before trusting it: duplicates, distinct scores | duplicate check in the builder |
| Explained the first baseline (a "mic shortcut") before checking the data, then had to retract it | a wrong explanation | Rule out bugs before interpreting a result | |
| Sent the next command before Andy's previous one finished | noise | Wait for each result | |
| Used "AJ" from account details; signed my first note as Sam | confusion | Use names the user gives; check the roster | `research/README.md` roster |

## Andy's

| What happened | Cost | Lesson |
|---|---|---|
| The VCTK conversion wrote one 3.41 s clip under all 43,832 file names (since the first "voices" commit) | a day of data that looked fine | Spot-check converted audio: play a few files, compare checksums |
| `pip install datasets` with a bare `pip`, which went into another Python | a confusing "No module" error | Always call a venv's pip by its full path (`/python/.venv-train/bin/pip`) |
| Ran `python` outside the venv (no numpy) | one failed build | Same: use `/python/.venv/bin/python` |
| Pushed the day-2 recordings to `main` instead of `version-2` | a cherry-pick | Check `git branch` before committing |
| The repo was public with voice recordings and old credentials in history | possible exposure | Check visibility after changing settings; rotate credentials removed from history |
| Pasted a GitHub token into the chat | the token had to be revoked | Paste secrets only into terminal prompts |
| Used the organization name `ajmobile-dev` as the git username; the token's owner was the personal account | failed pushes | For organization repos: personal username, token resource owner = the organization |
| Chained `commit && push`, so when `commit` had nothing to do, `push` silently didn't run | a push that seemed to happen | Run steps separately when something goes wrong, and read each output |

## What worked (keep doing it)

- **Baseline before training.** The untrained model's identical scores exposed the broken negatives before any training ran.
- **Smoke test first.** 20 steps showed memory, NaN and speed in under a minute.
- **One fix per failed run, committed with the reason.** The history explains every change.
- **Separate venvs** for the servers and for training.
- **Measure on a new session** (day 2). It's what showed E2B works and E4B doesn't.

## One-shot pipeline

`bin/steve-voiceid-pipeline.sh` runs everything above in order (preflight, negatives, dataset, baseline, smoke test, training, evaluation, quality gate, export, staging) with these guards built in. Required: `SPEAKER`, `TEST_RECORDINGS`. Recommended: `VAL_RECORDINGS` from another session. `DRY_RUN=1` prints every command. It stops before export if the test equal-error rate is above `MAX_EER` (default 0.10), which would have blocked the overfit E4B adapter.

## Before imaging node-1 (AMI)

Things that must not be baked into an image:
- `/root/.git-credentials` (the GitHub token stored by `credential.helper store`)
- `HF_TOKEN` in the shell environment or `~/.cache/huggingface/token`
- the voice recordings and generated datasets, if the image will be shared
