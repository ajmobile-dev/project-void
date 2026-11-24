#!/usr/bin/env bash
# Delores setup, part 2 of 2: project requirements. Run as root after part 1
# (setup1-sysreqs.sh) and a reboot.
#
#   - NVIDIA driver: RPM Fusion akmod-nvidia, open kernel modules by default
#     (required for Blackwell, supported on Turing and newer; NVIDIA_OPEN=0 for
#     older GPUs), with nouveau and nova_core blocked
#   - CUDA toolkit: from the newest NVIDIA repository that actually has it, with
#     its driver packages excluded so they can't conflict with RPM Fusion's;
#     nvcc set up to accept Fedora's GCC 16
#   - Python 3.12 venv in /python/.venv with gemma4_server.py's packages and
#     the Hugging Face download tools (huggingface_hub, hf_transfer)
#   - /etc/profile.d/ajmobile_env.sh (PYTHONPATH, PATH, DELORES_DOCUMENTS_DIR,
#     LLAMA_SERVER_URL)
#
# Then reboot, check nvidia-smi and nvcc --version, and build llama.cpp with
# /python/bin/build_llama_cpp.sh.
#
# Options (environment variables):
#   NVIDIA_OPEN=0         use the proprietary kernel module (Maxwell/Pascal/Volta)
#   CUDA_PACKAGE=name     CUDA package to install (default: cuda-toolkit)
set -euo pipefail

LOG=/var/log/delores-setup2.log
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
[[ -d /python/.git ]] || die "/python is not set up; run setup1-sysreqs.sh first"
say "Delores setup part 2: Fedora $FEDORA ($ARCH), log: $LOG"

# 1. Make sure we are running the newest installed kernel (the module is built for it)
RUNNING="$(uname -r)"
NEWEST="$(rpm -q kernel-core --qf '%{VERSION}-%{RELEASE}.%{ARCH}\n' | sort -V | tail -1)"
if [[ "$RUNNING" != "$NEWEST" ]]; then
    die "running kernel $RUNNING but newest installed is $NEWEST. Reboot, then run this script again (part 1's update installs new kernels)."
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
# Added by setup2-projectreqs.sh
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

say "Creating the Python 3.12 venv in /python/.venv"
[[ -x /python/.venv/bin/python ]] || python3.12 -m venv /python/.venv
/python/.venv/bin/python -m pip install -q --upgrade pip
/python/.venv/bin/python -m pip install -q Pyro5 requests numpy colorama huggingface_hub hf_transfer
grep -qxF 'source /python/.venv/bin/activate' /etc/bashrc || echo 'source /python/.venv/bin/activate' >> /etc/bashrc

cat > /etc/profile.d/ajmobile_env.sh <<'EOF'
# Added by setup2-projectreqs.sh
export PYTHONPATH="/python/custom_libs"
export PYTHON_BIN="/python/bin"
export PATH="/python/bin:${PATH}"
export DELORES_DOCUMENTS_DIR="/python/documents"
export LLAMA_SERVER_URL="http://127.0.0.1:8080"
export HF_HUB_ENABLE_HF_TRANSFER=1
EOF


say "Installing the boot-time GPU check (delores-gpu-check.service)"
install -m 0755 /python/bin/delores-gpu-check /usr/local/sbin/delores-gpu-check
cat > /etc/systemd/system/delores-gpu-check.service <<'EOF'
# Added by setup2-projectreqs.sh
[Unit]
Description=Delores: verify the NVIDIA driver and record GPU hardware
Documentation=file:///python/bin/delores-gpu-check
After=akmods.service systemd-modules-load.service network-online.target
Wants=akmods.service network-online.target
Before=multi-user.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/delores-gpu-check
# Rebuilding the module after a kernel change can take several minutes
TimeoutStartSec=20min

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable delores-gpu-check.service

say "Done"
cat <<EOF
Installed:
  driver module : $(modinfo -k "$RUNNING" -F version nvidia) for kernel $RUNNING
  CUDA toolkit  : $(/usr/local/cuda/bin/nvcc --version 2>/dev/null | grep -o 'release [0-9.]*' || echo 'see /usr/local/cuda')

Next:
  1. reboot
  2. nvidia-smi                 (should list the GPU)
  3. source /etc/profile.d/cuda.sh && nvcc --version
  4. bash /python/bin/build_llama_cpp.sh
Full log: $LOG
EOF
