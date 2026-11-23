#!/bin/bash
set -euxo pipefail

# Find the unmounted local NVMe instance store (not the root EBS volume)
ROOT_DEV=$(lsblk -no PKNAME "$(findmnt -no SOURCE /)" | head -n1)
NVME_DEV=$(lsblk -dpno NAME,TYPE | awk '$2=="disk"{print $1}' | grep -v "/dev/${ROOT_DEV}" | head -n1)

if [ -n "${NVME_DEV:-}" ]; then
  mkfs.xfs -f "$NVME_DEV"
  mkdir -p /mnt/nvme
  mount -o noatime,discard "$NVME_DEV" /mnt/nvme
  chown fedora:fedora /mnt/nvme
fi
