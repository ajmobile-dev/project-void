#!/usr/bin/env bash
set -euo pipefail

INPUT="${1:-video_1.webm}"
OUTPUT="${2:-${INPUT%.*}_demo_clean.mp4}"

if [[ ! -f "${INPUT}" ]]; then
    echo "[ERROR] Input file not found: ${INPUT}" >&2
    exit 1
fi
if ! command -v ffmpeg >/dev/null 2>&1; then
    echo "[ERROR] ffmpeg not found in PATH." >&2
    exit 1
fi

# Exact keep segments (start_sec:end_sec) verified against audio + UI events.
# Excludes: 00:00-01:29.5 startup, inference waits, and 04:17.5-06:35.2 failed .py drop/PDF print.
SEGMENTS=(
    "89.5:95.8"      # 01:29.5 - 01:35.8  Andy introduces Sam
    "116.5:136.5"    # 01:56.5 - 02:16.5  Scarlett greets Sam + NEUR slider (100% -> 39%)
    "156.5:182.2"    # 02:36.5 - 03:02.2  Scarlett responds + Andy says Sam is Claude AI
    "226.3:257.5"    # 03:46.3 - 04:17.5  Scarlett roasts Claude AI
    "395.2:400.5"    # 06:35.2 - 06:40.5  Andy: "I'm going to send you a document..."
    "427.3:451.5"    # 07:07.3 - 07:31.5  Scarlett replies + output.pdf drag-and-drop + Andy's prompt
    "503.3:549.0"    # 08:23.3 - 09:09.0  Scarlett reviews code + Andy: "That's your source code..."
    "575.5:584.0"    # 09:35.5 - 09:44.0  AGGR slider adjustment (100% -> 30%)
    "605.5:655.5"    # 10:05.5 - 10:55.5  Scarlett reacts to own blueprints + "You're going to see me."
    "663.0:676.0"    # 11:03.0 - 11:16.0  SELECT CAM dropdown -> Live webcam turns on
    "699.3:735.2"    # 11:39.3 - 12:15.2  Scarlett responds + "Do you see anything in your feed?"
    "767.3:788.5"    # 12:47.3 - 13:08.5  Scarlett describes Andy w/ mic + "Spicy."
)

FILTER_SCRIPT="$(mktemp /tmp/ffmpeg_demo_filter.XXXXXX.txt)"
trap 'rm -f "${FILTER_SCRIPT}"' EXIT

CONCAT_INPUTS=""
IDX=0
for seg in "${SEGMENTS[@]}"; do
    ST="${seg%%:*}"
    EN="${seg##*:}"
    # 30ms audio fade-in and 40ms fade-out eliminate clicks/pops across splice points
    FADE_OUT_ST="$(awk -v s="${ST}" -v e="${EN}" 'BEGIN { d = e - s - 0.04; if (d < 0) d = 0; printf "%.3f", d }')"

    {
        printf '[0:v]trim=start=%s:end=%s,setpts=PTS-STARTPTS[v%d];\n' "${ST}" "${EN}" "${IDX}"
        printf '[0:a]atrim=start=%s:end=%s,asetpts=PTS-STARTPTS,afade=t=in:st=0:d=0.03,afade=t=out:st=%s:d=0.04[a%d];\n' \
            "${ST}" "${EN}" "${FADE_OUT_ST}" "${IDX}"
    } >> "${FILTER_SCRIPT}"

    CONCAT_INPUTS+="[v${IDX}][a${IDX}]"
    IDX=$((IDX + 1))
done

printf '%sconcat=n=%d:v=1:a=1[outv][outa]\n' "${CONCAT_INPUTS}" "${IDX}" >> "${FILTER_SCRIPT}"

echo "[INFO] Splicing ${IDX} segments from ${INPUT} -> ${OUTPUT} ..."
ffmpeg -y -i "${INPUT}" \
    -filter_complex_script "${FILTER_SCRIPT}" \
    -map "[outv]" -map "[outa]" \
    -c:v libx264 -preset fast -crf 18 -pix_fmt yuv420p \
    -fps_mode cfr -r 30 \
    -c:a aac -b:a 192k -ar 48000 \
    -movflags +faststart \
    "${OUTPUT}"

echo "[DONE] Saved clean demo MP4: ${OUTPUT}"
ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 "${OUTPUT}" \
    | awk '{ printf "[INFO] Final duration: %d:%05.2f (%.2fs)\n", int($1/60), $1%60, $1 }'
