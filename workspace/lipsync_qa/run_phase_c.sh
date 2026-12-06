#!/usr/bin/env bash
# Phase C lip-sync QA (bug-fixes.md 6C + 7.9). Usage: run_phase_c.sh <label>
# Writes lipsync_qa/results_<label>.txt with the acceptance lines of each run.
LABEL="${1:-run}"
Q=/python/workspace/lipsync_qa
OUT="$Q/results_${LABEL}.txt"
: > "$OUT"
run_qa() {
  local name="$1"; shift
  for p in $(pgrep -x python || true); do
    if tr '\0' ' ' < "/proc/$p/cmdline" 2>/dev/null | grep -q 'vulkan_window\.py'; then kill "$p" 2>/dev/null || true; fi
  done
  sleep 0.4
  export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
  sock=$(ls -1 "$XDG_RUNTIME_DIR"/wayland-* 2>/dev/null | grep -v '\.lock$' | head -n 1 || true)
  [ -n "$sock" ] && export WAYLAND_DISPLAY="$(basename "$sock")"
  nohup /python/.venv/bin/python /python/workspace/vulkan_window.py "$@" --exit-after-speech --lipsync-debug >/tmp/vulkan_window.log 2>&1 </dev/null &
  local pid=$!
  sleep 2.5; kill -0 "$pid" 2>/dev/null || echo "DIED EARLY" >> "$OUT"
  timeout 60 tail --pid=$pid -f /dev/null
  kill -0 "$pid" 2>/dev/null && echo "STILL RUNNING after 60 s" >> "$OUT"
  { echo "===== $name"
    grep -E '^\[voice\] (done|idle|audio clock)|^\[visemes\]|^\[meshy\] WARNING|Traceback|Error' /tmp/vulkan_window.log | grep -v portal; } >> "$OUT"
}
run_qa "QA0 scarlett.wav (Whisper only)" --speak /python/voice_samples/ready/scarlett.wav
run_qa "QA1 bilabials" --speak $Q/qa1_bilabials.wav --text "Pretty good, nice to meet you, I'm Samantha."
run_qa "QA2 rounding" --speak $Q/qa2_rounding.wav --text "How are you doing? Good, how about you?"
run_qa "QA3 nasal/FV (bytes)" --speak-bytes $Q/qa3_nasal_fv.wav --text "Um... yes, actually, I gave it to myself."
cat "$OUT"
