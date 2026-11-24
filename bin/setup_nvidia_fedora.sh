#!/usr/bin/env bash
# Set up the NVIDIA driver and the CUDA toolkit on a Fedora server (written for
# Fedora 45 on AWS GPU instances, such as the T4 on g4dn and Blackwell on g7/g7e).
#
#   - Delores base: SELinux disabled (policy files kept), Python 3.12, the repo
#     checked out in /python (voice_training/ skipped unless VOICE_DATA=1), a venv
#     in /python/.venv, and /etc/profile.d/ajmobile_env.sh.
#   - Driver: RPM Fusion akmod-nvidia, open kernel modules by default
#     (required for Blackwell, supported on Turing and newer; set NVIDIA_OPEN=0
#     for older GPUs).
#   - CUDA toolkit: NVIDIA's repository for this Fedora release, or the newest
#     older one if NVIDIA hasn't published it yet. Driver packages are excluded
#     from that repository so they can't conflict with RPM Fusion's.
#   - Blocks the nouveau and nova_core drivers, which grab the GPU first.
#   - Makes nvcc accept GCC 16 (NVCC_APPEND_FLAGS=-allow-unsupported-compiler).
#   - Installs the build tools llama.cpp needs (gcc-c++, cmake, git).
#
# Run as root. If dnf just installed a newer kernel, reboot first, then run this.
# Reboot again when it finishes, then check with: nvidia-smi && nvcc --version
#
# Options (environment variables):
#   NVIDIA_OPEN=0         use the proprietary kernel module (Maxwell/Pascal/Volta)
#   CUDA_PACKAGE=name     CUDA package to install (default: cuda-toolkit)
#   REPO_URL, REPO_BRANCH  repo to check out in /python (default: ai-python, version-2)
#   VOICE_DATA=1          also check out voice_training/ (about 4.8 GB)
#   GITHUB_TOKEN=...      read-only fine-grained token for a private repo (used
#                         in memory only; unset it afterwards)
#   GITHUB_TOKEN_SSM=name SSM Parameter Store SecureString holding that token,
#                         read with the instance's IAM role (for unattended runs)
set -euo pipefail

LOG=/var/log/delores-nvidia-setup.log
exec > >(tee -a "$LOG") 2>&1
say() { printf '\n=== %s ===\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

NVIDIA_OPEN="${NVIDIA_OPEN:-1}"
CUDA_PACKAGE="${CUDA_PACKAGE:-cuda-toolkit}"

[[ $EUID -eq 0 ]] || die "run as root"
source /etc/os-release
[[ "${ID:-}" == fedora ]] || die "this script is for Fedora (found: ${ID:-unknown})"
FEDORA="$VERSION_ID"
ARCH="$(uname -m)"
say "Fedora $FEDORA ($ARCH), log: $LOG"

# 0. Delores base setup: SELinux off, Python 3.12, the repo in /python, venv, environment
say "SELinux: disabled (keeping the targeted policy files, which rpmbuild still needs)"
if command -v getenforce >/dev/null && [[ "$(getenforce)" != Disabled ]]; then
    setenforce 0 || true
fi
if [[ -f /etc/selinux/config ]]; then
    sed -i -e 's/^SELINUX=.*/SELINUX=disabled/' -e 's/^SELINUXTYPE=.*/SELINUXTYPE=targeted/' /etc/selinux/config
fi
grubby --update-kernel=ALL --args="selinux=0"

say "Installing Python 3.12 and git"
dnf -y install python3-pip python3.12 python3.12-devel git

REPO_URL="${REPO_URL:-https://github.com/ajmobile-dev/ai-python.git}"
REPO_BRANCH="${REPO_BRANCH:-version-2}"

# GitHub access for a private repo. The token is passed to git through
# environment variables only for these commands: never written to a git
# config, never on a command line (so not visible in `ps`).
if [[ -z "${GITHUB_TOKEN:-}" && -n "${GITHUB_TOKEN_SSM:-}" ]]; then
    say "Reading the GitHub token from SSM parameter $GITHUB_TOKEN_SSM"
    command -v aws >/dev/null || dnf -y install awscli2
    GITHUB_TOKEN="$(aws ssm get-parameter --name "$GITHUB_TOKEN_SSM" --with-decryption \
        --query Parameter.Value --output text)" || die "could not read $GITHUB_TOKEN_SSM (check the instance role)"
fi
git_auth() {
    if [[ -n "${GITHUB_TOKEN:-}" ]]; then
        GIT_TERMINAL_PROMPT=0 GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=http.https://github.com/.extraheader \
        GIT_CONFIG_VALUE_0="AUTHORIZATION: basic $(printf 'x-access-token:%s' "$GITHUB_TOKEN" | base64 -w0)" \
            git "$@"
    else
        git "$@"
    fi
}
say "Checking out $REPO_URL ($REPO_BRANCH) into /python (voice_training/ skipped unless VOICE_DATA=1)"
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
    || die "could not fetch $REPO_URL; for a private repo set GITHUB_TOKEN or GITHUB_TOKEN_SSM"
git_auth -C /python checkout -q -B "$REPO_BRANCH" FETCH_HEAD
git -C /python branch -q --set-upstream-to="origin/$REPO_BRANCH" 2>/dev/null || true
mkdir -p /python/documents /python/core_models

say "Creating the Python 3.12 venv in /python/.venv"
[[ -x /python/.venv/bin/python ]] || python3.12 -m venv /python/.venv
/python/.venv/bin/python -m pip install -q --upgrade pip
/python/.venv/bin/python -m pip install -q Pyro5 requests numpy colorama
grep -qxF 'source /python/.venv/bin/activate' /etc/bashrc || echo 'source /python/.venv/bin/activate' >> /etc/bashrc

cat > /etc/profile.d/ajmobile_env.sh <<'EOF'
# Added by setup_nvidia_fedora.sh
export PYTHONPATH="/python/custom_libs"
export PYTHON_BIN="/python/bin"
export PATH="/python/bin:${PATH}"
export DELORES_DOCUMENTS_DIR="/python/documents"
export LLAMA_SERVER_URL="http://127.0.0.1:8080"
EOF

# 1. Make sure we are running the newest installed kernel (the module is built for it)
RUNNING="$(uname -r)"
NEWEST="$(rpm -q kernel-core --qf '%{VERSION}-%{RELEASE}.%{ARCH}\n' | sort -V | tail -1)"
if [[ "$RUNNING" != "$NEWEST" ]]; then
    die "running kernel $RUNNING but newest installed is $NEWEST. Reboot, then run this script again."
fi

# 2. Confirm there is an NVIDIA GPU
dnf -y install pciutils >/dev/null
lspci -nn | grep -i 'nvidia' || die "no NVIDIA GPU found by lspci"

# 3. Secure Boot would block an unsigned module
if command -v mokutil >/dev/null && mokutil --sb-state 2>/dev/null | grep -qi 'enabled'; then
    die "Secure Boot is enabled. Disable it, or set up akmods module signing first."
fi

say "Checking SELinux policy files (rpmbuild needs them even when SELinux is off)"
SELINUXTYPE="$(sed -n 's/^SELINUXTYPE=//p' /etc/selinux/config 2>/dev/null || true)"
SELINUXTYPE="${SELINUXTYPE:-targeted}"
if [[ ! -e "/etc/selinux/${SELINUXTYPE}/contexts/files/file_contexts" ]]; then
    echo "Missing /etc/selinux/${SELINUXTYPE}/contexts/files/file_contexts; reinstalling the policy"
    dnf -y install "selinux-policy-${SELINUXTYPE}" || true
    [[ -e "/etc/selinux/${SELINUXTYPE}/contexts/files/file_contexts" ]] || \
        dnf -y reinstall selinux-policy "selinux-policy-${SELINUXTYPE}"
    [[ -e "/etc/selinux/${SELINUXTYPE}/contexts/files/file_contexts" ]] || \
        die "SELinux policy files still missing; akmods cannot build the driver without them"
fi

say "Installing build tools and kernel headers"
dnf -y install kernel-devel-"$RUNNING" kernel-headers gcc gcc-c++ make cmake git ccache \
    dkms akmods mokutil curl

say "Enabling RPM Fusion (free and nonfree)"
dnf -y install \
    "https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-${FEDORA}.noarch.rpm" \
    "https://mirrors.rpmfusion.org/nonfree/fedora/rpmfusion-nonfree-release-${FEDORA}.noarch.rpm"

if [[ "$NVIDIA_OPEN" == 1 ]]; then
    say "Selecting NVIDIA open kernel modules"
    echo '%_with_kmod_nvidia_open 1' > /etc/rpm/macros.nvidia-kmod
else
    say "Selecting NVIDIA proprietary kernel module"
    rm -f /etc/rpm/macros.nvidia-kmod
fi

say "Blocking nouveau and nova_core"
cat > /etc/modprobe.d/blacklist-nouveau-nova.conf <<'EOF'
blacklist nouveau
blacklist nova_core
options nouveau modeset=0
EOF
grubby --update-kernel=ALL --args="rd.driver.blacklist=nouveau,nova_core modprobe.blacklist=nouveau,nova_core"

say "Installing the NVIDIA driver from RPM Fusion"
dnf -y install akmod-nvidia xorg-x11-drv-nvidia-cuda

say "Building the kernel module for $RUNNING (takes a few minutes)"
akmods --force --kernels "$RUNNING"
modinfo -k "$RUNNING" nvidia >/dev/null 2>&1 || die "nvidia module did not build; see /var/cache/akmods/nvidia/*.log"
echo "module built: $(modinfo -k "$RUNNING" -F version nvidia) (license: $(modinfo -k "$RUNNING" -F license nvidia))"
dracut -f --kver "$RUNNING"

say "Adding NVIDIA's CUDA repository"
CUDA_REPO_FILE=/etc/yum.repos.d/cuda-nvidia.repo
# The driver comes from RPM Fusion; never take driver packages from NVIDIA's repository
EXCLUDES="nvidia-driver* nvidia-kmod* kmod-nvidia* akmod-nvidia* dkms-nvidia* xorg-x11-drv-nvidia* libnvidia* nvidia-settings* nvidia-persistenced* nvidia-modprobe* nvidia-xconfig* nvidia-libXNVCtrl* cuda-drivers*"
# Use the newest NVIDIA repository that actually contains $CUDA_PACKAGE (a new
# Fedora's repository can exist before it is fully populated)
FOUND=""
for v in $(seq "$FEDORA" -1 $((FEDORA - 4))); do
    url="https://developer.download.nvidia.com/compute/cuda/repos/fedora${v}/${ARCH}/cuda-fedora${v}.repo"
    curl -fsSL "$url" -o "$CUDA_REPO_FILE" || continue
    sed -i "/^\[/a excludepkgs=${EXCLUDES}" "$CUDA_REPO_FILE"
    repo_id="$(sed -n 's/^\[\(.*\)\]$/\1/p' "$CUDA_REPO_FILE" | head -1)"
    if dnf -q -y --refresh repoquery --repo "$repo_id" "$CUDA_PACKAGE" 2>/dev/null | grep -q .; then
        FOUND="$v"; break
    fi
    echo "NVIDIA's Fedora $v repository has no $CUDA_PACKAGE; trying an older one"
done
if [[ -z "$FOUND" ]]; then
    rm -f "$CUDA_REPO_FILE"
    die "no NVIDIA CUDA repository for Fedora $FEDORA or the 4 releases before it has $CUDA_PACKAGE"
fi
[[ "$FOUND" == "$FEDORA" ]] || echo "NOTE: using NVIDIA's Fedora $FOUND repository"

say "Installing $CUDA_PACKAGE"
dnf -y install "$CUDA_PACKAGE"

say "Configuring CUDA paths and GCC 16 compatibility"
cat > /etc/profile.d/cuda.sh <<'EOF'
# Added by setup_nvidia_fedora.sh
export PATH=/usr/local/cuda/bin${PATH:+:$PATH}
export CUDA_HOME=/usr/local/cuda
# Fedora's GCC is newer than nvcc officially supports
export NVCC_APPEND_FLAGS="-allow-unsupported-compiler${NVCC_APPEND_FLAGS:+ $NVCC_APPEND_FLAGS}"
EOF
echo /usr/local/cuda/lib64 > /etc/ld.so.conf.d/cuda.conf
ldconfig

if systemctl list-unit-files nvidia-persistenced.service >/dev/null 2>&1; then
    systemctl enable nvidia-persistenced.service || true
fi

say "Done"
cat <<EOF
Installed:
  driver module : $(modinfo -k "$RUNNING" -F version nvidia) for kernel $RUNNING
  CUDA toolkit  : $(/usr/local/cuda/bin/nvcc --version 2>/dev/null | grep -o 'release [0-9.]*' || echo 'see /usr/local/cuda')

Next:
  1. reboot
  2. nvidia-smi                 (should list the GPU)
  3. source /etc/profile.d/cuda.sh && nvcc --version
Full log: $LOG
EOF
