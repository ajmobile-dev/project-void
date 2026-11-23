#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -lt 1 ]; then
    echo "Usage: $0 <input.avif | directory>"
    exit 1
fi

convert_file() {
    local input="$1"
    local output="${input%.*}.png"

    if command -v avifdec >/dev/null 2>&1; then
        avifdec "$input" "$output"
    elif command -v magick >/dev/null 2>&1; then
        magick "$input" "$output"
    elif command -v ffmpeg >/dev/null 2>&1; then
        ffmpeg -y -i "$input" "$output"
    else
        echo "Error: Install libavif (avifdec), ImageMagick (magick), or ffmpeg." >&2
        exit 1
    fi
    echo "Converted: $input -> $output"
}

TARGET="$1"

if [ -d "$TARGET" ]; then
    shopt -s nullglob nocaseglob
    for f in "$TARGET"/*.avif; do
        convert_file "$f"
    done
elif [ -f "$TARGET" ]; then
    convert_file "$TARGET"
else
    echo "Error: Target '$TARGET' not found." >&2
    exit 1
fi
