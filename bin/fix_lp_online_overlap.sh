#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Project Delores — Fix Online TRT overlap_v2 (70 vs 10) & Short-Clip Flush
# Target: /python/custom_libs/LP_voice2face.py
# ==============================================================================

LP_FILE="${LP_FILE:-/python/custom_libs/LP_voice2face.py}"
PY_EXEC="${PY_EXEC:-python3}"
DRY_RUN=0

for arg in "$@"; do
    case "$arg" in
        --dry-run) DRY_RUN=1 ;;
        -h|--help)
            echo "Usage: $0 [--dry-run]"
            echo "Env overrides: LP_FILE, PY_EXEC"
            exit 0
            ;;
        *)
            echo "[ERROR] Unknown argument: $arg" >&2
            exit 1
            ;;
    esac
done

TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
echo "=== Project Delores LP_voice2face Online Overlap Fix (${TIMESTAMP}) ==="
echo "  LP_FILE : ${LP_FILE}"
[[ "$DRY_RUN" -eq 1 ]] && echo "  MODE    : DRY RUN"

"$PY_EXEC" - "$LP_FILE" "$DRY_RUN" "$TIMESTAMP" <<'PYEOF'
import os, py_compile, shutil, sys
from pathlib import Path

lp_path = Path(sys.argv[1])
dry_run = bool(int(sys.argv[2]))
ts = sys.argv[3]

if not lp_path.is_file():
    raise FileNotFoundError(f"Not found: {lp_path}")

original = lp_path.read_text(encoding="utf-8")
text = original

# 1. Ensure safe_get_eye_info catches TensorRT blaze_face NoneType AttributeError too
if "except IndexError:" in text:
    text = text.replace(
        "except IndexError:",
        "except (IndexError, AttributeError, TypeError, ValueError):",
        1,
    )

# 2. Do NOT override overlap_v2=70 in convert2face() when self.is_online_trt is True
old_c2f_setup = (
    "            setup_kwargs = dict(\n"
    "                sampling_timesteps=self.sampling_timesteps,\n"
    "                max_size=1024,\n"
    "                crop_scale=float(crop_scale),\n"
    "                emo=emo_param,\n"
    "                overlap_v2=int(overlap_v2),\n"
    "            )\n"
    "            if self.is_online_trt:\n"
    "                setup_kwargs[\"online_mode\"] = True\n"
    "                setup_kwargs[\"fade_type\"] = \"\"\n"
    "            else:\n"
    "                setup_kwargs[\"fade_type\"] = \"d_info\""
)
new_c2f_setup = (
    "            setup_kwargs = dict(\n"
    "                sampling_timesteps=self.sampling_timesteps,\n"
    "                max_size=1024,\n"
    "                crop_scale=float(crop_scale),\n"
    "                emo=emo_param,\n"
    "            )\n"
    "            if self.is_online_trt:\n"
    "                # Preserve v0.4_hubert_cfg_trt_online.pkl native overlap_v2=70 (seq_frames=80, valid_clip_len=10)\n"
    "                setup_kwargs[\"online_mode\"] = True\n"
    "                setup_kwargs[\"fade_type\"] = \"\"\n"
    "            else:\n"
    "                setup_kwargs[\"overlap_v2\"] = int(overlap_v2)\n"
    "                setup_kwargs[\"fade_type\"] = \"d_info\""
)
if old_c2f_setup in text:
    text = text.replace(old_c2f_setup, new_c2f_setup, 1)
elif "# Preserve v0.4_hubert_cfg_trt_online.pkl native overlap_v2=70" not in text:
    raise RuntimeError("Could not locate convert2face() setup_kwargs block")

# 3. Guarantee >= 10 frames (6400 samples) fed in convert2face() online mode + trim trailing pad frames
old_c2f_loop = (
    "                                total = len(speech_16k)\n"
    "                                while fed < total:"
)
new_c2f_loop = (
    "                                total = max(len(speech_16k), 6400) if len(speech_16k) > 0 else 0\n"
    "                                while fed < total:"
)
if old_c2f_loop in text:
    text = text.replace(old_c2f_loop, new_c2f_loop, 1)

old_c2f_trim = (
    "                        if frame_rgb is None:\n"
    "                            break\n"
    "\n"
    "                        frame_bgr = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR)"
)
new_c2f_trim = (
    "                        if frame_rgb is None:\n"
    "                            break\n"
    "\n"
    "                        if self.is_online_trt and idx >= num_frames:\n"
    "                            continue\n"
    "\n"
    "                        frame_bgr = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR)"
)
if old_c2f_trim in text:
    text = text.replace(old_c2f_trim, new_c2f_trim, 1)

# 4. Do NOT override overlap_v2=70 in start_session() when self.is_online_trt is True
old_sess_setup = (
    "            self.sdk.setup(\n"
    "                self.source_image,\n"
    "                \"/tmp/unused_memory_stream.mp4\",\n"
    "                online_mode=True,\n"
    "                sampling_timesteps=self.sampling_timesteps,\n"
    "                max_size=1024,\n"
    "                crop_scale=float(crop_scale),\n"
    "                emo=emo_param,\n"
    "                overlap_v2=10,\n"
    "                fade_type=\"\",  # Do not fade back to neutral between chunks\n"
    "            )"
)
new_sess_setup = (
    "            sess_setup_kwargs = dict(\n"
    "                online_mode=True,\n"
    "                sampling_timesteps=self.sampling_timesteps,\n"
    "                max_size=1024,\n"
    "                crop_scale=float(crop_scale),\n"
    "                emo=emo_param,\n"
    "                fade_type=\"\",  # Do not fade back to neutral between chunks\n"
    "            )\n"
    "            if not self.is_online_trt:\n"
    "                sess_setup_kwargs[\"overlap_v2\"] = 10\n"
    "            self.sdk.setup(\n"
    "                self.source_image,\n"
    "                \"/tmp/unused_memory_stream.mp4\",\n"
    "                **sess_setup_kwargs,\n"
    "            )"
)
if old_sess_setup in text:
    text = text.replace(old_sess_setup, new_sess_setup, 1)
elif "sess_setup_kwargs = dict(" not in text:
    raise RuntimeError("Could not locate start_session() self.sdk.setup block")

# 5. Pad ultra-short replies (<0.4s / <6400 samples) to 10 frames on is_last=True so d0 warmup + pass 2 always emit
old_flush = (
    "                if is_last:\n"
    "                    # Flush any remaining audio padded to exact 6480-sample windows\n"
    "                    while sess[\"fed_mid_samples\"] < sess[\"total_pushed_samples\"]:"
)
new_flush = (
    "                if is_last:\n"
    "                    # Ensure >= 6400 samples (10 frames) so online d0 warmup + flush always emit frames\n"
    "                    target_fed = (\n"
    "                        max(sess[\"total_pushed_samples\"], 6400)\n"
    "                        if sess[\"total_pushed_samples\"] > 0\n"
    "                        else 0\n"
    "                    )\n"
    "                    while sess[\"fed_mid_samples\"] < target_fed:"
)
if old_flush in text:
    text = text.replace(old_flush, new_flush, 1)
elif "target_fed = (" not in text:
    raise RuntimeError("Could not locate push_audio_chunk() is_last flush loop")

if text == original:
    print(f"[OK]   Already up to date: {lp_path}")
    sys.exit(0)

if dry_run:
    print(f"[DRY]  Would update: {lp_path} ({len(original)} -> {len(text)} bytes)")
    sys.exit(0)

mode = lp_path.stat().st_mode
bak = lp_path.with_name(f"{lp_path.name}.bak.{ts}")
shutil.copy2(lp_path, bak)
try:
    lp_path.write_text(text, encoding="utf-8")
    os.chmod(lp_path, mode)
    py_compile.compile(str(lp_path), doraise=True)
    print(f"[DONE] Patched {lp_path} (backup: {bak.name}) & py_compile passed.")
except Exception:
    shutil.copy2(bak, lp_path)
    raise
PYEOF
