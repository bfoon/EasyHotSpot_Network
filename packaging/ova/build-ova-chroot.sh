#!/usr/bin/env bash
# =============================================================================
# Build the EasyHotSpot VirtualBox appliance (.ova) on any Ubuntu/Debian Linux
# host — no VirtualBox, no Packer, no hardware virtualisation needed.
#   sudo packaging/ova/build-ova-chroot.sh [output-dir]
# Needs: debootstrap, qemu-utils, grub-pc-bin, rsync, parted (installed if missing).
# Result: EasyHotSpot-<version>.ova  (Ubuntu 24.04 LTS (virtual kernel), 2 vCPU, 2 GB, 16 GB thin disk,
#         NIC1 = WAN, NIC2 = hotspot)
# =============================================================================
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="${1:-$PWD}"
VER="$(grep -m1 '^VERSION' "$ROOT/easyhotspot/settings.py" | cut -d'"' -f2)"
NAME="EasyHotSpot-$VER"
SUITE="${SUITE:-noble}"
MIRROR="${MIRROR:-http://archive.ubuntu.com/ubuntu}"
SIZE="${SIZE:-16G}"
WORK="$(mktemp -d /tmp/ehs-ova.XXXX)"
IMG="$WORK/disk.raw"
MNT="$WORK/root"
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }

need() { command -v "$1" >/dev/null || NEED="$NEED $2"; }
NEED=""; need debootstrap debootstrap; need qemu-img qemu-utils; need rsync rsync; need sfdisk fdisk; need zerofree zerofree
[ -d /usr/lib/grub/i386-pc ] || NEED="$NEED grub-pc-bin"
[ -n "$NEED" ] && { apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -y -q $NEED; }

cleanup() {
  set +e
  for m in dev/pts dev proc sys run; do umount -l "$MNT/$m" 2>/dev/null; done
  umount -l "$MNT" 2>/dev/null
  [ -n "${PART:-}" ] && losetup -d "$PART" 2>/dev/null
  [ -n "${DISK:-}" ] && losetup -d "$DISK" 2>/dev/null
}
trap cleanup EXIT

echo "==> disk image ($SIZE)"
truncate -s "$SIZE" "$IMG"
echo 'label: dos
start=2048, type=83, bootable' | sfdisk -q "$IMG"
DISK="$(losetup -f --show "$IMG")"
PART="$(losetup -f --show -o $((2048*512)) "$IMG")"
mkfs.ext4 -q -L ehsroot "$PART"
UUID="$(blkid -s UUID -o value "$PART")"
mkdir -p "$MNT" && mount "$PART" "$MNT"

echo "==> debootstrap $SUITE"
mkdir -p /var/cache/ehs-debootstrap
debootstrap --cache-dir=/var/cache/ehs-debootstrap --arch=amd64 --components=main,universe --include=systemd-sysv,locales,ca-certificates \
  "$SUITE" "$MNT" "$MIRROR" >/dev/null
cat > "$MNT/etc/apt/sources.list" <<SRC
deb $MIRROR $SUITE main universe
deb $MIRROR $SUITE-updates main universe
deb http://security.ubuntu.com/ubuntu $SUITE-security main universe
SRC
for m in dev dev/pts proc sys run; do mkdir -p "$MNT/$m"; mount --bind "/$m" "$MNT/$m"; done
rm -f "$MNT/etc/resolv.conf"   # a dangling link to systemd-resolved inside the chroot
cp -L /etc/resolv.conf "$MNT/etc/resolv.conf" 2>/dev/null || echo "nameserver 1.1.1.1" > "$MNT/etc/resolv.conf"
# a build host behind a TLS-intercepting proxy: trust its CA during the build only
CA="${REQUESTS_CA_BUNDLE:-}"
[ -n "$CA" ] && [ -f "$CA" ] && cp "$CA" "$MNT/tmp/build-ca.crt"
printf '#!/bin/sh\nexit 101\n' > "$MNT/usr/sbin/policy-rc.d"; chmod +x "$MNT/usr/sbin/policy-rc.d"

echo "==> kernel, bootloader, appliance packages"
# slim appliance: no docs, man pages or non-English translations (kept out of future installs too)
mkdir -p "$MNT/etc/dpkg/dpkg.cfg.d"
cat > "$MNT/etc/dpkg/dpkg.cfg.d/01-easyhotspot-slim" <<'SLIM'
path-exclude=/usr/share/doc/*
path-include=/usr/share/doc/*/copyright
path-exclude=/usr/share/man/*
path-exclude=/usr/share/info/*
path-exclude=/usr/share/lintian/*
path-exclude=/usr/share/locale/*
path-include=/usr/share/locale/en*
path-include=/usr/share/locale/locale.alias
SLIM
cat > "$MNT/tmp/stage.sh" <<'STAGE'
set -e
export DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
echo easyhotspot > /etc/hostname
printf "127.0.0.1 localhost\n127.0.1.1 easyhotspot\n" > /etc/hosts
locale-gen en_US.UTF-8 >/dev/null
apt-get update -q
apt-get install -y -q --no-install-recommends linux-image-virtual grub-pc initramfs-tools \
  systemd-resolved udev kmod iproute2 iputils-ping less nano sudo >/dev/null
STAGE
chroot "$MNT" bash /tmp/stage.sh

echo "==> EasyHotSpot (install.sh --image)"
mkdir -p "$MNT/opt/easyhotspot"
rsync -a --exclude var --exclude .git --exclude '__pycache__' --exclude '*.pyc' "$ROOT"/ "$MNT/opt/easyhotspot/"
chroot "$MNT" env PIP_NO_CACHE_DIR=1 PIP_CERT=/tmp/build-ca.crt REQUESTS_CA_BUNDLE=/tmp/build-ca.crt SSL_CERT_FILE=/tmp/build-ca.crt \
  HTTPS_PROXY="${HTTPS_PROXY:-}" https_proxy="${https_proxy:-}" NO_PROXY="${NO_PROXY:-}" \
  bash /opt/easyhotspot/install.sh --image
[ -f "$MNT/tmp/build-ca.crt" ] && rm -f "$MNT/tmp/build-ca.crt"
# The PostgreSQL package picks the next free port when the build host already runs PostgreSQL on 5432;
# the appliance must always use 5432.
for c in "$MNT"/etc/postgresql/*/main/postgresql.conf; do
  [ -f "$c" ] && sed -i -E 's/^port = [0-9]+/port = 5432/' "$c"
done

echo "==> appliance first boot + boot config"
install -m 0755 "$ROOT/packaging/ova/ehs-appliance-firstboot.sh" "$MNT/usr/local/sbin/ehs-appliance-firstboot"
install -m 0644 "$ROOT/packaging/ova/ehs-appliance-firstboot.service" "$MNT/etc/systemd/system/"
chroot "$MNT" systemctl enable ehs-appliance-firstboot.service >/dev/null
mkdir -p "$MNT/etc/easyhotspot" && touch "$MNT/etc/easyhotspot/.firstboot"
printf "[Match]\nName=en* eth*\n\n[Network]\nDHCP=ipv4\n\n[DHCPv4]\nRouteMetric=200\n" > "$MNT/etc/systemd/network/10-ehs-bootstrap.network"
echo "UUID=$UUID / ext4 errors=remount-ro,noatime 0 1" > "$MNT/etc/fstab"
cat > "$MNT/etc/default/grub" <<'GRUB'
GRUB_DEFAULT=0
GRUB_TIMEOUT=2
GRUB_DISTRIBUTOR="EasyHotSpot"
GRUB_CMDLINE_LINUX_DEFAULT="quiet net.ifnames=1"
GRUB_CMDLINE_LINUX="console=tty0 console=ttyS0,115200"
GRUB_TERMINAL="console serial"
GRUB_SERIAL_COMMAND="serial --unit=0 --speed=115200"
GRUB_DISABLE_OS_PROBER=true
GRUB
# root login only on the console; ssh by key or for the 'ehsadmin' user created below
chroot "$MNT" bash -c 'id ehsadmin >/dev/null 2>&1 || useradd -m -s /bin/bash -G sudo ehsadmin; echo "ehsadmin:easyhotspot" | chpasswd; chage -d 0 ehsadmin'
chroot "$MNT" bash -c "rm -f /etc/ssh/ssh_host_*; : > /etc/machine-id; rm -f /var/lib/dbus/machine-id"
chroot "$MNT" update-initramfs -u -k all >/dev/null
chroot "$MNT" grub-install --target=i386-pc --modules="part_msdos ext2" "$DISK" >/dev/null 2>&1 || \
  grub-install --target=i386-pc --boot-directory="$MNT/boot" --modules="part_msdos ext2" "$DISK"
# update-grub cannot see the disk through a loop device inside a chroot (it writes a menu without kernels),
# so the boot menu is written here; on the running VM, kernel upgrades regenerate it normally.
cat > "$MNT/boot/grub/grub.cfg" <<GCFG
serial --unit=0 --speed=115200
terminal_input console serial
terminal_output console serial
set timeout=2
set default=0
insmod part_msdos
insmod ext2
search --no-floppy --fs-uuid --set=root $UUID
menuentry 'EasyHotSpot' {
  linux /boot/vmlinuz root=UUID=$UUID ro net.ifnames=1 console=tty0 console=ttyS0,115200 quiet
  initrd /boot/initrd.img
}
menuentry 'EasyHotSpot (recovery)' {
  linux /boot/vmlinuz root=UUID=$UUID ro single console=tty0 console=ttyS0,115200
  initrd /boot/initrd.img
}
GCFG
rm -f "$MNT/usr/sbin/policy-rc.d" "$MNT/tmp/stage.sh"
ln -sf ../run/systemd/resolve/stub-resolv.conf "$MNT/etc/resolv.conf"
chroot "$MNT" systemctl enable systemd-resolved >/dev/null 2>&1 || true
chroot "$MNT" apt-get clean
rm -rf "$MNT"/var/lib/apt/lists/* "$MNT"/tmp/* "$MNT"/var/log/*.log "$MNT"/root/.cache "$MNT"/var/cache/debconf/*-old \
       "$MNT"/var/cache/apt/*.bin "$MNT"/usr/share/man/* "$MNT"/usr/share/info/* "$MNT"/usr/share/lintian/*
find "$MNT/usr/share/doc" -type f ! -name copyright -delete 2>/dev/null || true
find "$MNT/usr/share/locale" -mindepth 1 -maxdepth 1 ! -name 'en*' ! -name locale.alias -exec rm -rf {} + 2>/dev/null || true
find "$MNT/opt/easyhotspot" -name tests -path '*site-packages*' -prune -exec rm -rf {} + 2>/dev/null || true
rm -f "$MNT"/boot/*.old "$MNT"/boot/initrd.img.old "$MNT"/boot/vmlinuz.old
for m in dev/pts dev proc sys run; do umount -l "$MNT/$m" 2>/dev/null; done
umount "$MNT"
echo "==> zero free space (makes the VMDK much smaller)"
e2fsck -fy "$PART" >/dev/null 2>&1 || true
zerofree "$PART"
cleanup; trap - EXIT

echo "==> VMDK + OVA"
qemu-img convert -O vmdk -o subformat=streamOptimized "$IMG" "$WORK/$NAME-disk001.vmdk"
"$ROOT/packaging/ova/make-ova.sh" "$WORK/$NAME-disk001.vmdk" "$VER" "$IMG" "$OUT"
rm -rf "$WORK"
