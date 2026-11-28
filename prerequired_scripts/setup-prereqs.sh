#!/usr/bin/env bash
# Project Void prerequisites: one command for every machine. Detects the hardware and runs the
# matching installer next to this script, passing all environment options through.
#
#   macOS on Apple silicon                         -> setup-prereqs-apple.sh
#   Linux x86-64 with an NVIDIA GPU, or any EC2
#   G-series instance (g4dn, g5, g6, g6e, g7, g7e)  -> setup-prereqs-nvidia-ec2.sh
#   other Linux x86-64                             -> setup-prereqs-cpu-x86_64.sh
#
#   bash /python/bin/setup-prereqs.sh            # or: bash /python/prerequired_scripts/setup-prereqs.sh
#   TARGET=cpu bash setup-prereqs.sh             # force a target: apple | nvidia | cpu
#   DRY_RUN=1 bash setup-prereqs.sh              # only print what would run
#
# Every option is described at the top of the installer it runs and in prereqs-lib.sh.
#
# Author: Luther (Claude, Claude Code), 2026-11-27.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

detect() {
    if [[ "$(uname -s)" == Darwin ]]; then echo apple; return; fi
    [[ "$(uname -s)" == Linux ]] || { echo unsupported; return; }
    if lspci -nn 2>/dev/null | grep -qi nvidia || nvidia-smi -L >/dev/null 2>&1; then echo nvidia; return; fi
    # an EC2 G instance (IMDSv2): the GPU may not be visible to lspci in some images
    local token itype
    token="$(curl -fsS -m 1 -X PUT http://169.254.169.254/latest/api/token \
        -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' 2>/dev/null)" || true
    if [[ -n "$token" ]]; then
        itype="$(curl -fsS -m 1 -H "X-aws-ec2-metadata-token: $token" \
            http://169.254.169.254/latest/meta-data/instance-type 2>/dev/null)" || true
        [[ "$itype" == g* ]] && { echo nvidia; return; }
    fi
    echo cpu
}

TARGET="${TARGET:-$(detect)}"
case "$TARGET" in
    apple)  SCRIPT="$HERE/setup-prereqs-apple.sh" ;;
    nvidia) SCRIPT="$HERE/setup-prereqs-nvidia-ec2.sh" ;;
    cpu)    SCRIPT="$HERE/setup-prereqs-cpu-x86_64.sh" ;;
    *) echo "ERROR: unsupported machine ($(uname -s) $(uname -m)); set TARGET=apple|nvidia|cpu" >&2; exit 1 ;;
esac
echo "setup-prereqs: target $TARGET -> $(basename "$SCRIPT")"
[[ "${DRY_RUN:-0}" == 1 ]] && exit 0
exec bash "$SCRIPT" "$@"
