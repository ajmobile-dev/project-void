#!/usr/bin/env bash
# Delores setup, part 1 of 2: system requirements. Run as root on a fresh
# Fedora server (written for Fedora 45, on AWS or a local VM).
#
#   - SELinux disabled (the targeted policy files are kept: rpmbuild needs them
#     to build the NVIDIA driver in part 2)
#   - full system update (usually installs a new kernel, hence the reboot)
#   - base packages: git, Python 3.12, build tools, tmux
#   - the project repo checked out in /python (voice_training/ skipped unless
#     VOICE_DATA=1). For a private repo you are asked for a GitHub token.
#
# Then reboot and run part 2:  bash /python/bin/setup2-projectreqs.sh
#
# Options (environment variables):
#   REPO_URL, REPO_BRANCH  repo to check out (default: project-void, master)
#   VOICE_DATA=1           also check out voice_training/ (about 4.8 GB)
#   GITHUB_TOKEN=...       read-only fine-grained token (skips the prompt)
#   GITHUB_TOKEN_SSM=name  SSM SecureString holding the token (unattended runs)
#   REBOOT=1               reboot automatically at the end
set -euo pipefail

LOG=/var/log/delores-setup1.log
exec > >(tee -a "$LOG") 2>&1
say() { printf '\n=== %s ===\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "run as root"
source /etc/os-release
[[ "${ID:-}" == fedora ]] || die "this script is for Fedora (found: ${ID:-unknown})"
say "Delores setup part 1: Fedora $VERSION_ID ($(uname -m)), log: $LOG"

say "SELinux: disabled (keeping the targeted policy files)"
if command -v getenforce >/dev/null && [[ "$(getenforce)" != Disabled ]]; then
    setenforce 0 || true
fi
if [[ -f /etc/selinux/config ]]; then
    sed -i -e 's/^SELINUX=.*/SELINUX=disabled/' -e 's/^SELINUXTYPE=.*/SELINUXTYPE=targeted/' /etc/selinux/config
fi
grubby --update-kernel=ALL --args="selinux=0"

say "Updating the system"
dnf -y upgrade --refresh

say "Installing base packages"
dnf -y install selinux-policy-targeted git curl pciutils tmux \
    python3-pip python3.12 python3.12-devel gcc gcc-c++ make cmake ccache
if [[ ! -e /etc/selinux/targeted/contexts/files/file_contexts ]]; then
    dnf -y reinstall selinux-policy selinux-policy-targeted
fi

# ---------------------------------------------------------------- repository
REPO_URL="${REPO_URL:-https://github.com/ajmobile-dev/project-void.git}"
REPO_BRANCH="${REPO_BRANCH:-master}"

if [[ -z "${GITHUB_TOKEN:-}" && -n "${GITHUB_TOKEN_SSM:-}" ]]; then
    say "Reading the GitHub token from SSM parameter $GITHUB_TOKEN_SSM"
    command -v aws >/dev/null || dnf -y install awscli2
    GITHUB_TOKEN="$(aws ssm get-parameter --name "$GITHUB_TOKEN_SSM" --with-decryption \
        --query Parameter.Value --output text)" || die "could not read $GITHUB_TOKEN_SSM (check the instance role)"
fi

# The token reaches git only through environment variables for each command:
# never written to a git config, never on a command line (so not in `ps`).
git_auth() {
    if [[ -n "${GITHUB_TOKEN:-}" ]]; then
        GIT_TERMINAL_PROMPT=0 GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=http.https://github.com/.extraheader \
        GIT_CONFIG_VALUE_0="AUTHORIZATION: basic $(printf 'x-access-token:%s' "$GITHUB_TOKEN" | base64 -w0)" \
            git "$@"
    else
        GIT_TERMINAL_PROMPT=0 git "$@"
    fi
}

# A private repo needs a token. Ask for one if we can't read the repo without it.
if ! git_auth ls-remote --heads "$REPO_URL" "$REPO_BRANCH" >/dev/null 2>&1; then
    [[ -t 0 ]] || die "cannot read $REPO_URL; set GITHUB_TOKEN or GITHUB_TOKEN_SSM for unattended runs"
    cat <<'EOF'

The repository is private. GitHub does not accept your account password for git;
paste a personal access token instead (Settings > Developer settings >
Fine-grained tokens; repository project-void only, Contents: Read-only).
It is used for this checkout only and is not saved anywhere.
EOF
    for attempt in 1 2 3; do
        read -rsp "GitHub token: " GITHUB_TOKEN; echo
        git_auth ls-remote --heads "$REPO_URL" "$REPO_BRANCH" >/dev/null 2>&1 && break
        echo "That token was rejected (attempt $attempt of 3)."
        GITHUB_TOKEN=""
    done
    [[ -n "$GITHUB_TOKEN" ]] || die "no working token; nothing was checked out"
fi

say "Checking out $REPO_URL ($REPO_BRANCH) into /python"
mkdir -p /python
if [[ ! -d /python/.git ]]; then
    git -C /python init -q
    git -C /python remote add origin "$REPO_URL"
fi
# Partial clone: file contents are downloaded only for files actually checked out
git -C /python config remote.origin.promisor true
git -C /python config remote.origin.partialclonefilter blob:none
if [[ "${VOICE_DATA:-0}" == 1 ]]; then
    git -C /python sparse-checkout disable 2>/dev/null || true
else
    git -C /python sparse-checkout set --no-cone '/*' '!/voice_training/'
fi
git_auth -C /python fetch --depth 1 --filter=blob:none origin "$REPO_BRANCH" \
    || die "could not fetch $REPO_URL"
git_auth -C /python checkout -q -B "$REPO_BRANCH" FETCH_HEAD
git -C /python branch -q --set-upstream-to="origin/$REPO_BRANCH" 2>/dev/null || true
unset GITHUB_TOKEN
mkdir -p /python/documents /python/core_models
echo "checked out: $(git -C /python log -1 --format='%h %s')"

say "Part 1 done"
cat <<EOF
Next:
  1. reboot
  2. bash /python/bin/setup2-projectreqs.sh
Log: $LOG
EOF
if [[ "${REBOOT:-0}" == 1 ]]; then
    echo "Rebooting in 5 seconds (REBOOT=1)"; sleep 5; systemctl reboot
fi
