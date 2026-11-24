#!/usr/bin/env bash
# Voice-ID fine-tune, start to finish, in one run:
#
#   0. preflight      repo, venvs, GPU (runs steve-install-pip-requirements.sh if a venv is missing)
#   1. negatives      stream other speakers from Hugging Face (skipped if already there)
#   2. dataset        build_voice_dataset.py (train / val / test, augmentation, balance)
#   3. baseline       untrained model on the test set (the bar to beat)
#   4. smoke test     20 training steps: memory, no NaN
#   5. train          full LoRA (E2B) or QLoRA (E4B) run with early stopping
#   6. evaluate       test set (threshold tuned on val) + the same clips with reverb and noise
#   7. quality gate   stop before export if the test equal-error rate is above MAX_EER
#   8. export         fp16 adapter to voice_models/<run>/ (optionally a copy of the base model)
#   9. stage          git add the adapter and negatives; you review, commit and push
#
# Output: voice_runs/<run>/ (full run, checkpoints, eval) and voice_models/<run>/ (what goes in git).
# The base model comes from Hugging Face; EXPORT_BASE=1 also copies it to /python/export/ for sftp.
#
# Required:
#   SPEAKER=andy                      name the model answers with
#   TEST_RECORDINGS="andy-day2-quiet andy-day2-tv andy-day2-far"
#                                     positive recordings held out for test (a session not trained on)
# Recommended:
#   VAL_RECORDINGS="andy-day2-tv"     validation recordings from another session than training, so
#                                     early stopping can't reward memorizing the session (E4B lesson)
# Optional (defaults in brackets):
#   MODEL=e2b|e4b                     [e2b]; e4b trains as QLoRA on a 16 GB GPU
#   POSITIVES=voice_training/<SPEAKER>/positive
#   NEGATIVES="voxpopuli:400 librispeech:200"   sources:clip-counts to stream
#   RUN=<MODEL>-<SPEAKER>             run / export name
#   LR=                               learning rate [1e-4 for E2B and E4B]
#   AUGMENT=5  NEG_RATIO=3  MAX_SEC=5.5  PER_SPEAKER=3  TEST_FRAC=0.25
#   MAX_EER=0.10                      quality gate on the test equal-error rate
#   SKIP_BASELINE=1  SKIP_SMOKE=1     skip those steps
#   EXPORT_BASE=1                     copy the base model out of the HF cache to /python/export/
#   STAGE=0                           don't git add at the end
#   PULL=0                            don't git pull first
#   DRY_RUN=1                         print every command without running anything
#   REPO=/python  MAIN_VENV=/python/.venv  TRAIN_VENV=/python/.venv-train
#
# Example:
#   SPEAKER=andy TEST_RECORDINGS="andy-day3-quiet andy-day3-tv andy-day3-far" \
#   VAL_RECORDINGS="andy-day2-tv" MODEL=e2b bash bin/steve-voiceid-pipeline.sh
#
# Rerunning after an interruption is safe: negatives and the dataset are reused or rebuilt,
# and training resumes from its newest checkpoint.
set -euo pipefail

say()  { printf '\n=== [%s] %s ===\n' "$(date +%H:%M:%S)" "$*"; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
run()  { printf '+ %s\n' "$*"; [[ "$DRY_RUN" == 1 ]] || "$@"; }

REPO="${REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
MAIN_VENV="${MAIN_VENV:-/python/.venv}"
TRAIN_VENV="${TRAIN_VENV:-/python/.venv-train}"
SPEAKER="${SPEAKER:-}"
TEST_RECORDINGS="${TEST_RECORDINGS:-}"
VAL_RECORDINGS="${VAL_RECORDINGS:-}"
MODEL="${MODEL:-e2b}"
POSITIVES="${POSITIVES:-voice_training/${SPEAKER}/positive}"
NEGATIVES="${NEGATIVES:-voxpopuli:400 librispeech:200}"
RUN="${RUN:-${MODEL}-${SPEAKER}}"
LR="${LR:-1e-4}"
AUGMENT="${AUGMENT:-5}"; NEG_RATIO="${NEG_RATIO:-3}"; MAX_SEC="${MAX_SEC:-5.5}"
PER_SPEAKER="${PER_SPEAKER:-3}"; TEST_FRAC="${TEST_FRAC:-0.25}"
MAX_EER="${MAX_EER:-0.10}"
SKIP_BASELINE="${SKIP_BASELINE:-0}"; SKIP_SMOKE="${SKIP_SMOKE:-0}"
EXPORT_BASE="${EXPORT_BASE:-0}"; STAGE="${STAGE:-1}"; PULL="${PULL:-1}"; DRY_RUN="${DRY_RUN:-0}"

[[ -n "$SPEAKER" ]] || die "set SPEAKER (the name the model answers with)"
[[ -n "$TEST_RECORDINGS" ]] || die "set TEST_RECORDINGS (positive recordings from a session not used in training)"
case "$MODEL" in
    e2b) MODEL_ID=google/gemma-4-e2b-it; QLORA=() ;;
    e4b) MODEL_ID=google/gemma-4-e4b-it; QLORA=(--qlora) ;;
    *)   die "MODEL must be e2b or e4b (got $MODEL)" ;;
esac
[[ "$SPEAKER" =~ ^[a-z0-9_-]+$ ]] || die "SPEAKER should be lowercase letters, digits, - or _ (got $SPEAKER)"
read -r -a TEST_ARR <<< "$TEST_RECORDINGS"
read -r -a VAL_ARR <<< "$VAL_RECORDINGS"
VAL_ARGS=(); (( ${#VAL_ARR[@]} )) && VAL_ARGS=(--val-recordings "${VAL_ARR[@]}")
DATASET="voice_training/datasets/${SPEAKER}"
PY="$TRAIN_VENV/bin/python"
cd "$REPO"

# Known negative sources (checked on node-1, 2026-11-24): name -> repo config split
neg_source() {
    case "$1" in
        voxpopuli)   echo "facebook/voxpopuli en train" ;;
        librispeech) echo "openslr/librispeech_asr clean train.100" ;;
        *) die "unknown negative source '$1' (known: voxpopuli, librispeech)" ;;
    esac
}

say "0. Preflight: $RUN ($MODEL_ID${QLORA:+, QLoRA}), speaker '$SPEAKER'"
[[ -d .git ]] || die "$REPO is not a git checkout"
[[ "$PULL" == 1 ]] && run git pull --ff-only
[[ -d "$POSITIVES" || "$DRY_RUN" == 1 ]] || die "positives folder $POSITIVES not found"
if [[ ! -x "$PY" || ! -x "$MAIN_VENV/bin/python" ]]; then
    run bash bin/steve-install-pip-requirements.sh
fi
run "$PY" -c "import torch; assert torch.cuda.is_available(), 'no CUDA GPU'; print('GPU:', torch.cuda.get_device_name())"
[[ "$DRY_RUN" == 1 || -n "${HF_TOKEN:-}" || -f "${HF_HOME:-$HOME/.cache/huggingface}/token" ]] \
    || echo "WARNING: no HF_TOKEN or saved Hugging Face login; the gated Gemma 4 download may fail"

say "1. Negatives: $NEGATIVES"
NEG_DIRS=()
for spec in $NEGATIVES; do
    name="${spec%%:*}"; count="${spec##*:}"
    read -r repo config split <<< "$(neg_source "$name")"
    dir="voice_training/negatives/$name"
    NEG_DIRS+=("$dir")
    have=0; [[ -f "$dir/manifest.jsonl" ]] && have=$(wc -l < "$dir/manifest.jsonl")
    if (( have >= count )); then
        echo "$dir: $have clips already, reusing"
    else
        run "$PY" bin/stream_voice_negatives.py --repo "$repo" --config "$config" --split "$split" \
            --num-clips "$count" --per-speaker "$PER_SPEAKER" --out "$dir"
    fi
done

say "2. Dataset: $DATASET"
run "$MAIN_VENV/bin/python" bin/build_voice_dataset.py --speaker "$SPEAKER" --positives "$POSITIVES" \
    --negatives "${NEG_DIRS[@]}" --test-recordings "${TEST_ARR[@]}" "${VAL_ARGS[@]}" \
    --max-sec "$MAX_SEC" --augment "$AUGMENT" --neg-ratio "$NEG_RATIO" \
    --max-per-speaker "$PER_SPEAKER" --test-frac "$TEST_FRAC" --out "$DATASET"

if [[ "$SKIP_BASELINE" != 1 ]]; then
    say "3. Baseline: untrained $MODEL on the test set"
    run "$PY" bin/eval_voice_model.py --model "$MODEL_ID" "${QLORA[@]}" --dataset "$DATASET" \
        --split test --out "voice_runs/baseline-${RUN}"
fi

if [[ "$SKIP_SMOKE" != 1 ]]; then
    say "4. Smoke test: 20 steps"
    run rm -rf "voice_runs/${RUN}-smoke"
    run "$PY" bin/train_voice_lora.py --model "$MODEL_ID" "${QLORA[@]}" --lr "$LR" --dataset "$DATASET" \
        --out "voice_runs/${RUN}-smoke" --max-steps 20
fi

say "5. Train: voice_runs/$RUN"
run "$PY" bin/train_voice_lora.py --model "$MODEL_ID" "${QLORA[@]}" --lr "$LR" --dataset "$DATASET" \
    --out "voice_runs/$RUN"

say "6. Evaluate"
run "$PY" bin/eval_voice_model.py --adapter "voice_runs/$RUN/adapter" "${QLORA[@]}" --dataset "$DATASET" \
    --split test --tune-on val
run "$PY" bin/eval_voice_model.py --adapter "voice_runs/$RUN/adapter" "${QLORA[@]}" --dataset "$DATASET" \
    --split test --degrade reverb+noise

say "7. Quality gate: test equal-error rate <= $MAX_EER"
if [[ "$DRY_RUN" != 1 ]]; then
    "$PY" - "voice_runs/$RUN/eval/metrics-test.json" "$MAX_EER" <<'EOF'
import json, sys
m = json.load(open(sys.argv[1]))
eer = m["equal_error_on_this_split"]
rate = max(eer["false_accept_rate"] or 0, eer["false_reject_rate"] or 0)
t = m["at_threshold"]
print(f"tuned threshold {t['threshold']}: false accepts {t['false_accepts']}/{t['negatives']}, "
      f"false rejects {t['false_rejects']}/{t['positives']}")
print(f"equal-error rate {rate:.3f} at threshold {eer['threshold']}")
if rate > float(sys.argv[2]):
    sys.exit(f"Quality gate failed: {rate:.3f} > {sys.argv[2]}. Not exporting. Check for session "
             f"overfitting (perfect val, poor test) and the data before retraining.")
EOF
fi

say "8. Export: voice_models/$RUN"
run "$PY" bin/export_voice_adapter.py --run "voice_runs/$RUN" --name "$RUN"
if [[ "$EXPORT_BASE" == 1 ]]; then
    snap=$(ls -d "${HF_HOME:-$HOME/.cache/huggingface}/hub/models--${MODEL_ID/\//--}/snapshots/"*/ 2>/dev/null | head -1 || true)
    [[ -n "$snap" || "$DRY_RUN" == 1 ]] || die "base model not found in the HF cache"
    run mkdir -p /python/export
    run cp -rL "${snap:-<hf-cache-snapshot>}" "/python/export/$(basename "$MODEL_ID")"
fi

if [[ "$STAGE" == 1 ]]; then
    say "9. Stage for git"
    run git add "voice_models/$RUN"
    run git add -f "${NEG_DIRS[@]}"
    [[ "$DRY_RUN" == 1 ]] || git diff --cached --stat | tail -1
    echo "Review, then: git commit -m \"Add $RUN voice-ID adapter\" && git push"
fi

say "Done: adapter in voice_models/$RUN (base model: $MODEL_ID)"
