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
# Hugging Face cache (models downloaded by transformers/training). Point it at a
# data volume if one is mounted. Log in with `hf auth login`; never put the
# token in this file.
export HF_HOME="/python/hf_repo"
# Xet downloads are ON (Andy, 2026-11-25): newer huggingface_hub no longer uses
# hf_transfer, so disabling Xet would leave the slow plain-HTTP path.
# To turn it off for one command: HF_HUB_DISABLE_XET=1 hf download ...
# Quieter logs from Python ML libraries; output not buffered (better in journald)
export PYTHONUNBUFFERED=1
export HF_HUB_VERBOSITY=error
export HF_HUB_DISABLE_SYMLINKS_WARNING=1
export HF_HUB_DISABLE_EXPERIMENTAL_WARNING=1
export TRANSFORMERS_VERBOSITY=error
export TRANSFORMERS_NO_ADVISORY_WARNINGS=1
export DATASETS_VERBOSITY=error
export TF_CPP_MIN_LOG_LEVEL=2
export LLAMA_ARG_LOG_VERBOSE=false
export PS1="\[\e[1;37m\][\u@\h \W]\$ \[\e[0m\]"
## FEEL FREE TO ADD ANY ENVIRONMENT VARIABLES YOU DEEM NECESSARY ####
# Secrets (AWS, Gemini, Hugging Face, GitHub) do NOT belong here: use the
# instance's IAM role for AWS, `hf auth login` for Hugging Face, and SSM
# Parameter Store for API keys.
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
