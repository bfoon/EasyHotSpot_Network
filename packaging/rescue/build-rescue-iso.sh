#!/usr/bin/env bash
# =============================================================================
#  EasyHotSpot Rescue ISO — a live Debian 13 stick that opens a broken box's disk and fixes it.
#
#    sudo packaging/rescue/build-rescue-iso.sh [out-dir]
#      needs Debian 13 (or the debian:trixie container) with: live-build xorriso git python3 — as root
#      GitHub: Actions → "EasyHotSpot Rescue ISO" → Run workflow (builds it in a container, ~15 minutes)
#
#  Boot menu:  EasyHotSpot Rescue · … run from memory (take the stick out after start) · … safe graphics ·
#              Memory test (memtest86+)
#  On screen:  the rescue menu (ehs-rescue): doctor, repairs on the disk, missions for the box's next start,
#              save the box, report + QR, fsck, remote help over SSH, shells.
#  Inside:     the EasyHotSpot code of this commit (to put the code back), the missions, firmware for common
#              network cards and disks, smartctl, testdisk, ddrescue, nft, tcpdump.
# =============================================================================
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
OUT="${1:-$ROOT/dist}"
MIRROR="${EHS_DEBIAN_MIRROR:-http://deb.debian.org/debian}"
[ "$(id -u)" = 0 ] || { echo "run as root (live-build needs it): sudo $0"; exit 1; }
command -v lb >/dev/null || { echo "live-build is needed: apt-get install -y live-build xorriso"; exit 1; }
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
WORK="${EHS_RESCUE_WORK:-$(mktemp -d /var/tmp/ehs-rescue.XXXX)}"
# Never recursively remove a caller-owned workspace or a mounted chroot.
if [ -z "${EHS_RESCUE_WORK:-}" ]; then
  trap 'if [ -z "${EHS_RESCUE_KEEP:-}" ]; then rm -rf --one-file-system -- "$WORK"; fi' EXIT
fi

VER="$(grep -m1 '^VERSION' "$ROOT/easyhotspot/settings.py" | cut -d'"' -f2)"
SHA="$(git -C "$ROOT" rev-parse --short=12 HEAD 2>/dev/null || echo local)"
NAME="EasyHotSpot-Rescue-${VER}-${SHA}-amd64.iso"
echo "==> $NAME (work: $WORK)"

cd "$WORK"
lb config \
  --mode debian --distribution trixie --architectures amd64 \
  --mirror-bootstrap "$MIRROR" --mirror-chroot "$MIRROR" --mirror-binary "$MIRROR" \
  --mirror-chroot-security http://security.debian.org/debian-security \
  --mirror-binary-security http://security.debian.org/debian-security \
  --archive-areas "main contrib non-free non-free-firmware" \
  --binary-images iso-hybrid --bootloaders "grub-efi,syslinux" --debian-installer none \
  --memtest memtest86+ --firmware-binary true --firmware-chroot true \
  --iso-volume "EHS_RESCUE" --iso-application "EasyHotSpot Rescue" --iso-publisher "Easy Solutions" \
  --bootappend-live "boot=live components quiet username=rescue hostname=ehs-rescue locales=en_US.UTF-8 keyboard-layouts=us" \
  --apt-recommends false --cache true >/dev/null

# ---------------------------------------------------------------- packages
cat > config/package-lists/rescue.list.chroot <<'EOF'
linux-image-amd64
live-boot
live-config
live-config-systemd
systemd-sysv
sudo
whiptail
qrencode
bash-completion
less
nano
vim-tiny
htop
pv
jq
python3
rsync
curl
wget
ca-certificates
openssh-server
iproute2
iputils-ping
dnsutils
ethtool
tcpdump
nftables
traceroute
mtr-tiny
systemd-resolved
dhcpcd-base
wpasupplicant
iw
lvm2
cryptsetup
mdadm
e2fsprogs
xfsprogs
btrfs-progs
dosfstools
exfatprogs
ntfs-3g
parted
gdisk
fdisk
smartmontools
nvme-cli
hdparm
gddrescue
testdisk
postgresql-client
pciutils
usbutils
lshw
dmidecode
firmware-linux-free
firmware-misc-nonfree
firmware-realtek
firmware-bnx2
firmware-bnx2x
firmware-iwlwifi
firmware-atheros
firmware-intel-misc
amd64-microcode
intel-microcode
EOF

# ---------------------------------------------------------------- the rescue itself
INC="$WORK/config/includes.chroot"
mkdir -p "$INC/opt/ehs-rescue/missions" "$INC/usr/local/sbin" "$INC/etc/systemd/network" \
         "$INC/etc/systemd/system/getty@tty1.service.d" "$INC/etc/sudoers.d" "$INC/root" "$INC/etc/profile.d"
install -m 0755 "$HERE/chroot/ehs-rescue" "$INC/usr/local/sbin/ehs-rescue"
install -m 0644 "$HERE/chroot/rescue-lib.sh" "$INC/opt/ehs-rescue/rescue-lib.sh"
install -m 0755 "$HERE/chroot/ehs-rescue-missions" "$INC/opt/ehs-rescue/ehs-rescue-missions"
install -m 0644 "$HERE/chroot/ehs-rescue-missions.service" "$INC/opt/ehs-rescue/ehs-rescue-missions.service"
install -m 0644 "$HERE"/missions/*.sh "$INC/opt/ehs-rescue/missions/"
[ -f "$ROOT/packaging/dnsmasq-guard.sh" ] && install -m 0755 "$ROOT/packaging/dnsmasq-guard.sh" "$INC/opt/ehs-rescue/dnsmasq-guard.sh"
# the code of this commit: "Put the EasyHotSpot code back"
if git -C "$ROOT" rev-parse HEAD >/dev/null 2>&1; then
  git -C "$ROOT" archive --format=tar.gz -o "$INC/opt/ehs-rescue/easyhotspot.tar.gz" HEAD
  git -C "$ROOT" rev-parse HEAD > "$INC/opt/ehs-rescue/COMMIT"
else
  tar --exclude=.git --exclude=venv --exclude=dist --exclude=node_modules -C "$ROOT" -czf "$INC/opt/ehs-rescue/easyhotspot.tar.gz" .
  echo local > "$INC/opt/ehs-rescue/COMMIT"
fi
# every cable port asks for an address by itself
cat > "$INC/etc/systemd/network/80-rescue-wired.network" <<'EOF'
[Match]
Type=ether
[Network]
DHCP=yes
LinkLocalAddressing=ipv4
[DHCPv4]
UseDomains=yes
EOF
# the screen: logged in as root, straight into the menu
cat > "$INC/etc/systemd/system/getty@tty1.service.d/rescue.conf" <<'EOF'
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin root --noclear %I $TERM
EOF
cat > "$INC/root/.bash_profile" <<'EOF'
[ -f ~/.bashrc ] && . ~/.bashrc
if [ "$(tty)" = /dev/tty1 ] && [ -z "${EHS_RESCUE_SHELL:-}" ]; then
  export EHS_RESCUE_SHELL=1
  setterm -blank 0 -powersave off 2>/dev/null
  /usr/local/sbin/ehs-rescue
fi
EOF
echo 'rescue ALL=(ALL) NOPASSWD: ALL' > "$INC/etc/sudoers.d/rescue"; chmod 0440 "$INC/etc/sudoers.d/rescue"
cat > "$INC/etc/profile.d/ehs-rescue.sh" <<'EOF'
[ "$(id -u)" = 0 ] || return 0 2>/dev/null
echo; echo "  EasyHotSpot Rescue — type  ehs-rescue  for the menu"; echo
EOF
cat > "$INC/etc/issue" <<'EOF'

  EasyHotSpot Rescue  —  \4
  The menu is on the first screen (Alt+F1). Remote help: menu → 8.

EOF
mkdir -p config/hooks/normal
cat > config/hooks/normal/9000-ehs-rescue.hook.chroot <<'EOF'
#!/bin/sh
set -e
systemctl enable systemd-networkd systemd-resolved 2>/dev/null || true
systemctl disable ssh ssh.socket 2>/dev/null || true          # remote help switches it on, with a fresh password
sed -i 's/^#\?PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config
sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config
rm -f /etc/ssh/ssh_host_*                                      # each stick makes its own at start
cat > /etc/systemd/system/ehs-rescue-hostkeys.service <<'UNIT'
[Unit]
Description=EasyHotSpot Rescue SSH host keys
Before=ssh.service ssh.socket
ConditionPathExists=!/etc/ssh/ssh_host_ed25519_key
[Service]
Type=oneshot
ExecStart=/usr/bin/ssh-keygen -A
[Install]
WantedBy=multi-user.target
UNIT
systemctl enable ehs-rescue-hostkeys.service
EOF
chmod 755 config/hooks/normal/9000-ehs-rescue.hook.chroot

echo "==> Building (this takes a while)"
if ! lb build 2>&1 | tee "$WORK/build.log"; then
  echo "live-build failed"
  exit 1
fi
shopt -s nullglob
images=("$WORK"/*.iso)
ISO_IN="${images[0]:-}"
[ -n "$ISO_IN" ] || { echo "live-build made no ISO — last lines:"; tail -n 40 "$WORK/build.log"; exit 1; }

echo "==> Our boot menu"
mkdir -p "$WORK/menu"
xorriso -osirrox on -indev "$ISO_IN" -extract /boot/grub/grub.cfg "$WORK/menu/grub.cfg" >/dev/null 2>&1 || true
xorriso -osirrox on -indev "$ISO_IN" -extract /isolinux/live.cfg "$WORK/menu/live.cfg" >/dev/null 2>&1 || true
chmod -R u+w "$WORK/menu"
python3 "$HERE/menu.py" "$WORK/menu/grub.cfg" "$WORK/menu/live.cfg"
MAP=()
[ -s "$WORK/menu/grub.cfg" ] && MAP+=(-map "$WORK/menu/grub.cfg" /boot/grub/grub.cfg)
[ -s "$WORK/menu/live.cfg" ] && MAP+=(-map "$WORK/menu/live.cfg" /isolinux/live.cfg)
xorriso -indev "$ISO_IN" -outdev "$OUT/$NAME" "${MAP[@]}" -boot_image any replay
(cd "$OUT" && sha256sum "$NAME" > "$NAME.sha256")
echo "==> $OUT/$NAME ($(du -h "$OUT/$NAME" | cut -f1))"
