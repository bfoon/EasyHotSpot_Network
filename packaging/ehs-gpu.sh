#!/bin/bash
# =============================================================================
#  EasyHotSpot: the driver for an NVIDIA graphics card (the local AI answers much faster on it, and the screens show
#  how busy and how hot it is).
#
#    sudo bash /opt/easyhotspot/packaging/ehs-gpu.sh          look for a card, install its driver
#    sudo bash /opt/easyhotspot/packaging/ehs-gpu.sh check    only say what is in the box
#
#  The installer ISO runs it at the first start. It never stops an install: without a card, or when something fails,
#  it says so and the box works without it.
#  Leaves with 0: ready · 3: no NVIDIA card · 10: installed, restart the box · 1: it did not work.
#    RTX 20 and newer (Turing and later): NVIDIA's own Debian repository, open kernel modules
#    older cards, and Ubuntu: the distribution's driver
# =============================================================================
set -uo pipefail
SYS="${EHS_SYS:-/sys}"
say() { printf "\033[32m==>\033[0m %s\n" "$*"; }
warn() { printf "\033[33m!!\033[0m %s\n" "$*"; }

cards() {                                              # the PCI numbers of NVIDIA display cards
  local d c
  for d in "$SYS"/bus/pci/devices/*; do
    [ "$(cat "$d/vendor" 2>/dev/null)" = 0x10de ] || continue
    c="$(cat "$d/class" 2>/dev/null)"
    case "$c" in 0x0300*|0x0302*) cat "$d/device";; esac
  done
}

secure_boot() {                                        # on: Linux refuses a driver built on this box
  local f
  for f in "$SYS"/firmware/efi/efivars/SecureBoot-*; do
    [ -e "$f" ] && [ "$(od -An -t u1 -j 4 -N 1 "$f" 2>/dev/null | tr -d ' ')" = 1 ] && return 0
  done
  return 1
}

CARDS="$(cards)"
[ -n "$CARDS" ] || { say "No NVIDIA graphics card in this box"; exit 3; }
FIRST="$(echo "$CARDS" | head -n1)"
NEW=0; [ $((FIRST)) -ge $((0x1e00)) ] && NEW=1         # 0x1e00: the first Turing card
say "NVIDIA graphics card found (number ${FIRST#0x})"
secure_boot && warn "Secure Boot is on: the driver will not load. Switch Secure Boot off in the box's BIOS setup."
[ "${1:-}" = check ] && exit 0
if command -v nvidia-smi >/dev/null && nvidia-smi >/dev/null 2>&1; then say "Its driver already works"; exit 0; fi
[ "$(id -u)" = 0 ] || { warn "run it with sudo"; exit 1; }
[ "$(uname -m)" = x86_64 ] || { warn "only for ordinary (amd64) boxes"; exit 1; }
. /etc/os-release
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a
get() { apt-get install -y -q --no-install-recommends -o DPkg::Lock::Timeout=900 "$@"; }

if [ "$(df -Pm /usr | awk 'NR==2{print $4}')" -lt 6000 ]; then warn "less than 6 GB free: the driver is not installed"; exit 1; fi
apt-get update -q -o DPkg::Lock::Timeout=900 || true
if [ "$ID" = debian ]; then
  get "linux-headers-$(uname -r)" || true
  get linux-headers-amd64 dkms || { warn "the parts to build the driver did not install"; exit 1; }
  if [ "$NEW" = 1 ]; then
    if [ ! -e /etc/apt/sources.list.d/ehs-nvidia.sources ]; then
      REPO="https://developer.download.nvidia.com/compute/cuda/repos/debian${VERSION_ID}/x86_64"
      curl -fsSL --retry 3 -o /usr/share/keyrings/ehs-nvidia.gpg "$REPO/cuda-archive-keyring.gpg" \
        || { warn "NVIDIA's download site does not answer"; exit 1; }
      printf "Types: deb\nURIs: %s/\nSuites: /\nSigned-By: /usr/share/keyrings/ehs-nvidia.gpg\n" "$REPO" \
        > /etc/apt/sources.list.d/ehs-nvidia.sources
      apt-get update -q -o DPkg::Lock::Timeout=900 || true
    fi
    get nvidia-driver-cuda nvidia-kernel-open-dkms || { warn "the driver did not install"; rm -f /etc/apt/sources.list.d/ehs-nvidia.sources; exit 1; }
  else
    # needs "non-free" in the sources: the EasyHotSpot ISO switches it on
    get nvidia-driver nvidia-smi || { warn "the driver did not install (is non-free on in /etc/apt/sources.list?)"; exit 1; }
  fi
else
  get ubuntu-drivers-common && ubuntu-drivers install || { warn "the driver did not install"; exit 1; }
fi
# proof before anybody restarts: a module was built for a kernel of this box
if ! find /lib/modules -name 'nvidia*.ko*' 2>/dev/null | grep -q .; then warn "the driver was not built (see /var/lib/dkms)"; exit 1; fi
command -v update-initramfs >/dev/null && update-initramfs -u >/dev/null 2>&1
say "Driver installed. Restart the box to use the card."
exit 10
