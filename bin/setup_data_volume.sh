#!/usr/bin/env bash
# Put /python on its own EBS data volume.
#
#   bash setup_data_volume.sh /dev/nvme2n1
#
# 1. Checks the device is a blank, unmounted EBS volume (refuses anything with a
#    partition table, filesystem or data, and the local NVMe instance store).
# 2. Formats it XFS (label delores-data) and copies the current /python onto it.
# 3. Verifies the copy, moves the old /python aside to /python.old-on-root, and
#    mounts the volume at /python via /etc/fstab (by UUID, with nofail so the
#    machine still boots without it).
#
# The old copy is kept until you delete it:  rm -rf /python.old-on-root
# Stop llama-server, gemma4_server.py and anything else using /python first.
# Run as root.
set -euo pipefail

say() { printf '\n=== %s ===\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

DEV="${1:-}"
MOUNT=/python
STAGE=/mnt/delores-data
OLD=/python.old-on-root
LABEL=delores-data

[[ $EUID -eq 0 ]] || die "run as root"
[[ -n "$DEV" ]] || die "usage: $0 /dev/nvmeXn1   (the new blank EBS volume; see lsblk)"
[[ -b "$DEV" ]] || die "$DEV is not a block device"

say "Checking $DEV is safe to format"
NAME="$(basename "$DEV")"
MODEL="$(cat "/sys/block/$NAME/device/model" 2>/dev/null | xargs || true)"
echo "model: ${MODEL:-unknown}, size: $(lsblk -dno SIZE "$DEV")"
[[ "$MODEL" == *"Elastic Block Store"* ]] \
    || die "$DEV is not an EBS volume (model: '${MODEL:-unknown}'). Instance store is wiped on stop; refusing."
[[ -z "$(lsblk -no MOUNTPOINTS "$DEV" | tr -d '[:space:]')" ]] || die "$DEV (or a partition on it) is mounted"
[[ "$(lsblk -no NAME "$DEV" | wc -l)" -eq 1 ]] || die "$DEV has partitions; refusing"
if blkid -p "$DEV" >/dev/null 2>&1; then
    die "$DEV already has a filesystem or partition table ($(blkid -p -o export "$DEV" | grep -E '^(TYPE|PTTYPE)=' | tr '\n' ' ')); refusing"
fi
if [[ -n "$(head -c 1048576 "$DEV" | tr -d '\0' | head -c 1)" ]]; then
    die "$DEV has non-zero data in its first MiB; refusing"
fi
mountpoint -q "$MOUNT" && die "$MOUNT is already a separate mount; nothing to do"
[[ -d "$MOUNT" ]] || die "$MOUNT does not exist"
[[ ! -e "$OLD" ]] || die "$OLD already exists; remove or rename it first"
if pgrep -af "$MOUNT/" | grep -v "$0" | grep -q .; then
    pgrep -af "$MOUNT/" | grep -v "$0" || true
    die "processes are running from $MOUNT; stop them first"
fi

say "Installing tools"
dnf -y install xfsprogs rsync >/dev/null

say "Formatting $DEV as XFS (label $LABEL)"
mkfs.xfs -q -L "$LABEL" "$DEV"
UUID="$(blkid -s UUID -o value "$DEV")"
echo "UUID=$UUID"

say "Copying $MOUNT to the new volume ($(du -sh "$MOUNT" | cut -f1))"
mkdir -p "$STAGE"
mount -o noatime "$DEV" "$STAGE"
rsync -aHAXx --info=progress2 "$MOUNT"/ "$STAGE"/

say "Verifying the copy"
diff <(cd "$MOUNT" && find . -xdev | sort) <(cd "$STAGE" && find . -xdev | sort) \
    || die "file lists differ; the new volume is still mounted at $STAGE for inspection, $MOUNT is untouched"
SRC_BYTES="$(du -sb --apparent-size "$MOUNT" | cut -f1)"
DST_BYTES="$(du -sb --apparent-size "$STAGE" | cut -f1)"
[[ "$SRC_BYTES" == "$DST_BYTES" ]] \
    || die "sizes differ ($SRC_BYTES vs $DST_BYTES bytes); $MOUNT is untouched, new volume at $STAGE"
echo "same files, same size ($SRC_BYTES bytes)"
umount "$STAGE"

say "Switching $MOUNT to the new volume"
FSTAB_LINE="UUID=$UUID $MOUNT xfs defaults,noatime,nofail,x-systemd.device-timeout=30s 0 2"
grep -q "[[:space:]]$MOUNT[[:space:]]" /etc/fstab && die "/etc/fstab already has an entry for $MOUNT"
cp /etc/fstab /etc/fstab.bak-delores
echo "$FSTAB_LINE" >> /etc/fstab
mv "$MOUNT" "$OLD"
mkdir "$MOUNT"
systemctl daemon-reload
mount "$MOUNT"
mountpoint -q "$MOUNT" || die "mount failed; fstab backup at /etc/fstab.bak-delores, old data at $OLD"
rmdir "$STAGE" 2>/dev/null || true

say "Done"
df -h "$MOUNT"
cat <<EOF

/python is now on $DEV (UUID $UUID), mounted at boot from /etc/fstab.
The old copy is at $OLD. Once everything works (and after a reboot test):
  rm -rf $OLD
EOF
