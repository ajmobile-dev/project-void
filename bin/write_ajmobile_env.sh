#!/usr/bin/env bash
# Write /etc/profile.d/ajmobile_env.sh, the Delores shell environment, and
# make interactive shells activate the /python/.venv venv.
#
# Run as root. Safe to run again: the file is rewritten, nothing is duplicated.
# setup2-projectreqs.sh runs this; run it by hand on machines set up earlier.
# New login shells pick it up; for the current one: source /etc/profile.d/ajmobile_env.sh
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "ERROR: run as root" >&2; exit 1; }

ENV_FILE=/etc/profile.d/ajmobile_env.sh
cat > "$ENV_FILE" <<'EOF'
# Delores environment. Written by /python/bin/write_ajmobile_env.sh; edit that
# script rather than this file, or your changes are lost on the next run.
export PYTHONPATH="/python/custom_libs"
export PYTHON_BIN="/python/bin"
export PATH="/python/bin:${PATH}"
# Instruction templates, word lists and persona docs (kept outside git)
export DELORES_DOCUMENTS_DIR="/python/documents"
# The local llama-server that custom_libs/gemma4_server.py talks to
export LLAMA_SERVER_URL="http://127.0.0.1:8080"
# Faster Hugging Face downloads (bin/hf_download_to_core_models)
export HF_HUB_ENABLE_HF_TRANSFER=1
## FEEL FREE TO ADD ANY ENVIRONMENT VARIABLES YOU DEEM NECESSARY ####
EOF
chmod 0644 "$ENV_FILE"

# Activate the venv in interactive shells, once
if [[ -x /python/.venv/bin/python ]]; then
    grep -qxF 'source /python/.venv/bin/activate' /etc/bashrc \
        || echo 'source /python/.venv/bin/activate' >> /etc/bashrc
else
    echo "NOTE: /python/.venv doesn't exist yet; the venv activation line was not added"
fi

mkdir -p /python/documents /python/core_models
echo "wrote $ENV_FILE"
