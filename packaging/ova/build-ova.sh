#!/usr/bin/env bash
# Builds the EasyHotSpot appliance. Needs: packer, and VirtualBox (default) or qemu-kvm (`./build-ova.sh qemu`).
set -euo pipefail
cd "$(dirname "$0")"
BUILDER="${1:-virtualbox}"
BASE="https://cdimage.debian.org/debian-cd/current/amd64/iso-cd"
ISO="$(curl -fsSL "$BASE/SHA256SUMS" | awk '/netinst.iso$/ && !/edu|mac/ {print $2; exit}')"
SUM="$(curl -fsSL "$BASE/SHA256SUMS" | awk -v f="$ISO" '$2==f {print $1}')"
VER="$(grep -m1 '^VERSION' ../../easyhotspot/settings.py | cut -d'"' -f2)"
echo "Debian ISO: $ISO  ·  EasyHotSpot $VER  ·  builder: $BUILDER"
packer init .
case "$BUILDER" in
  qemu) packer build -only=qemu.ehs -var "iso_url=$BASE/$ISO" -var "iso_checksum=sha256:$SUM" -var "version=$VER" . ;;
  *)    packer build -only=virtualbox-iso.ehs -var "iso_url=$BASE/$ISO" -var "iso_checksum=sha256:$SUM" -var "version=$VER" . ;;
esac
