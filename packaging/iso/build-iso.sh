#!/usr/bin/env bash
# =============================================================================
#  EasyHotSpot installer ISO — Debian 13 (netinst) that installs a dedicated EasyHotSpot box by itself.
#
#    packaging/iso/build-iso.sh [out-dir]          (needs: curl, xorriso, python3, git — any Debian/Ubuntu PC,
#                                                   or GitHub: Actions → "EasyHotSpot ISO" → Run workflow)
#
#  What the ISO does, booted from a USB stick or a VM:
#    1. Its boot menu: "Install EasyHotSpot — erase the whole first disk" (no questions at all) or
#       "Install EasyHotSpot — I choose the disk" (asks only where to install). Neither starts by itself.
#    2. Debian 13, minimal: no desktop, SSH, the box's own Linux user "ehsadmin" (password easyhotspot — change it).
#    3. At the first start, with the internet on its first cable port: EasyHotSpot itself (install.sh --image, then
#       the appliance first boot: database, admin user, the other ports become the hotspot when nothing answers DHCP
#       on them). The screen shows the progress, then only the EasyHotSpot console.
#  The EasyHotSpot code is inside the ISO (the commit it was built from); the box brings itself up to date after.
# =============================================================================
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
OUT="${1:-$ROOT/dist}"
BASE="${EHS_DEBIAN_ISO_BASE:-https://cdimage.debian.org/debian-cd/current/amd64/iso-cd}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$OUT"

command -v xorriso >/dev/null || { echo "xorriso is needed: sudo apt-get install -y xorriso"; exit 1; }

echo "==> Newest Debian netinst"
curl -fsSL "$BASE/SHA512SUMS" -o "$WORK/SHA512SUMS"
ISO="$(awk '/netinst\.iso$/ && !/edu|mac/ {print $2; exit}' "$WORK/SHA512SUMS")"
[ -n "$ISO" ] || { echo "no netinst ISO listed at $BASE"; exit 1; }
CACHE="${EHS_ISO_CACHE:-$HOME/.cache/ehs-iso}"
mkdir -p "$CACHE"
if ! { [ -f "$CACHE/$ISO" ] && (cd "$CACHE" && grep " $ISO\$" "$WORK/SHA512SUMS" | sha512sum -c --status); }; then
  echo "    downloading $ISO"
  curl -fL --retry 3 -sS -o "$CACHE/$ISO" "$BASE/$ISO"
  (cd "$CACHE" && grep " $ISO\$" "$WORK/SHA512SUMS" | sha512sum -c -) || { echo "checksum does not match"; exit 1; }
fi

VER="$(grep -m1 '^VERSION' "$ROOT/easyhotspot/settings.py" | cut -d'"' -f2)"
SHA="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo local)"
DEB="$(echo "$ISO" | sed -E 's/debian-([0-9.]+)-.*/\1/')"
NAME="EasyHotSpot-${VER}-stable-${SHA}-debian${DEB}-amd64.iso"
echo "==> $NAME"

echo "==> Unpacking the boot menus"
mkdir -p "$WORK/x"
xorriso -osirrox on -indev "$CACHE/$ISO" -extract /isolinux "$WORK/x/isolinux" \
  -extract /boot/grub/grub.cfg "$WORK/x/grub.cfg" -extract /md5sum.txt "$WORK/x/md5sum.txt" >/dev/null 2>&1
chmod -R u+w "$WORK/x"

echo "==> The EasyHotSpot code ($SHA) and the unattended answers"
mkdir -p "$WORK/ehs"
if git -C "$ROOT" rev-parse HEAD >/dev/null 2>&1; then
  git -C "$ROOT" archive --format=tar.gz -o "$WORK/ehs/easyhotspot.tar.gz" HEAD
  git -C "$ROOT" rev-parse HEAD > "$WORK/ehs/COMMIT"
  git -C "$ROOT" config --get remote.origin.url | sed -E 's#(\.git)?$##; s#^.*github\.com[:/]##' > "$WORK/ehs/REPO" || true
else
  tar --exclude=.git --exclude=venv --exclude=dist -C "$ROOT" -czf "$WORK/ehs/easyhotspot.tar.gz" .
fi
cp "$HERE/preseed.cfg" "$HERE/ehs-iso-firstboot.sh" "$HERE/ehs-iso-firstboot.service" "$WORK/ehs/"
# "I choose the disk": the same answers without the disk ones, so the installer asks only that
awk '/^d-i partman/{skip=1} skip{if ($0 !~ /\\$/) skip=0; next} {print}' "$HERE/preseed.cfg" | sed '1s/.*/# EasyHotSpot installer ISO — "I choose the disk": asks only where to install./' \
  > "$WORK/ehs/preseed-disk.cfg"

python3 - "$WORK/x" <<'PY'
import re, sys, pathlib
x = pathlib.Path(sys.argv[1])
AUTO = "auto=true priority=critical preseed/file=/cdrom/ehs/preseed.cfg"
DISK = "auto=true preseed/file=/cdrom/ehs/preseed-disk.cfg"
# BIOS (isolinux): our two entries first, ours the default (no timeout: nothing starts by itself)
txt = x / "isolinux" / "txt.cfg"
if txt.exists():
    body = txt.read_text()
    body = re.sub(r"^\s*menu default\s*$\n?", "", body, flags=re.M)
    ours = ("label ehs-auto\n\tmenu label Install EasyHotSpot - ^erase the whole first disk\n\tmenu default\n"
            "\tkernel /install.amd/vmlinuz\n\tappend vga=788 initrd=/install.amd/initrd.gz " + AUTO + " --- quiet\n"
            "label ehs-disk\n\tmenu label Install EasyHotSpot - I ^choose the disk\n"
            "\tkernel /install.amd/vmlinuz\n\tappend vga=788 initrd=/install.amd/initrd.gz " + DISK + " --- quiet\n")
    txt.write_text(ours + body)
for name in ("gtk.cfg", "menu.cfg"):
    f = x / "isolinux" / name
    if f.exists():
        f.write_text(re.sub(r"^\s*menu default\s*$\n?", "", f.read_text(), flags=re.M) if name == "gtk.cfg"
                     else f.read_text())
cfg = x / "isolinux" / "isolinux.cfg"
if cfg.exists():
    cfg.write_text(re.sub(r"^timeout .*$", "timeout 0", cfg.read_text(), flags=re.M))
# the chosen line in EasyHotSpot's green, and a menu wide enough: Debian's cut "erase the whole first disk" off
WIDE = {"hshift": 6, "width": 68, "margin": 5}
for name in ("stdmenu.cfg", "menu.cfg"):
    f = x / "isolinux" / name
    if f.exists():
        t = re.sub(r"^(menu color (?:hot)?sel\b.*?#[0-9a-fA-F]{8}) #[0-9a-fA-F]{8}", r"\1 #ff1f8a5a", f.read_text(), flags=re.M)
        t = re.sub(r"^(\s*menu (hshift|width|margin)) \d+", lambda m: f"{m[1]} {WIDE[m[2]]}", t, flags=re.M)
        f.write_text(t)
# UEFI (GRUB): the same two entries above Debian's own ("e" and "c" are GRUB's own keys: edit and command line)
g = x / "grub.cfg"
body = g.read_text()
ours = ("menuentry --hotkey=i 'Install EasyHotSpot - erase the whole first disk' {\n"
        "    set background_color=black\n    linux    /install.amd/vmlinuz vga=788 " + AUTO + " --- quiet\n"
        "    initrd   /install.amd/initrd.gz\n}\n"
        "menuentry --hotkey=d 'Install EasyHotSpot - I choose the disk' {\n"
        "    set background_color=black\n    linux    /install.amd/vmlinuz vga=788 " + DISK + " --- quiet\n"
        "    initrd   /install.amd/initrd.gz\n}\n")
i = body.find("menuentry")
g.write_text((body[:i] + ours + body[i:]) if i >= 0 else body + ours)
PY

# Easy on the boot menu: the same picture serves BIOS (isolinux) and UEFI (GRUB's theme)
[ -f "$WORK/x/isolinux/splash.png" ] && cp "$HERE/splash.png" "$WORK/x/isolinux/splash.png"

echo "==> Writing the ISO"
( cd "$WORK" && find ehs -type f -exec md5sum {} + | sed 's#  ehs/#  ./ehs/#' >> x/md5sum.txt )
for f in isolinux/txt.cfg isolinux/gtk.cfg isolinux/isolinux.cfg isolinux/menu.cfg isolinux/stdmenu.cfg isolinux/splash.png; do
  [ -f "$WORK/x/$f" ] && sed -i "\#  \./$f\$#d" "$WORK/x/md5sum.txt" && (cd "$WORK/x" && md5sum "$f" | sed 's#  #  ./#') >> "$WORK/x/md5sum.txt"
done
sed -i "\#  \./boot/grub/grub.cfg\$#d" "$WORK/x/md5sum.txt"
(cd "$WORK/x" && md5sum grub.cfg | sed 's#  grub.cfg#  ./boot/grub/grub.cfg#') >> "$WORK/x/md5sum.txt"
rm -f "$OUT/$NAME"
# only the changed files are replaced: the boot images (isolinux.bin, the EFI image) stay the very same nodes, so
# Debian's BIOS and UEFI boot records are replayed exactly as they were
MAPS=(-map "$WORK/ehs" /ehs -map "$WORK/x/grub.cfg" /boot/grub/grub.cfg -map "$WORK/x/md5sum.txt" /md5sum.txt)
for f in txt.cfg gtk.cfg isolinux.cfg menu.cfg stdmenu.cfg splash.png; do
  [ -f "$WORK/x/isolinux/$f" ] && MAPS+=(-map "$WORK/x/isolinux/$f" "/isolinux/$f")
done
xorriso -indev "$CACHE/$ISO" -outdev "$OUT/$NAME" "${MAPS[@]}" -boot_image any replay
(cd "$OUT" && sha256sum "$NAME" > "$NAME.sha256")
ls -lh "$OUT/$NAME"
echo "==> Done: $OUT/$NAME"
echo "    USB stick:  sudo dd if=$OUT/$NAME of=/dev/sdX bs=4M status=progress oflag=sync   (or balenaEtcher / Rufus in DD mode)"
