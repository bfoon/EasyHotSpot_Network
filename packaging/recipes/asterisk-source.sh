#!/bin/bash
# =============================================================================
#  Recipe: Asterisk (EHS Talk's call server) built from Asterisk's own source.
#
#  Used when the release has no asterisk package at all — Debian 12 "bookworm" (asterisk was dropped before that
#  release), and any release where neither the archive, backports nor a TapTap hotfix gives one. Started by
#  packaging/ehs-pkg.py in the background (systemd-run --unit ehs-recipe-asterisk-source, nice 10, idle I/O):
#
#      recipes/asterisk-source.sh <package> <path to ehs-pkg.py>
#
#  What EHS Talk needs from it, the same as the Debian package gives: `asterisk` on the PATH, user and group
#  "asterisk", /etc/asterisk, /var/log/asterisk/cdr-custom, the asterisk.service unit, PJSIP, the HTTP/WebSocket
#  server, SRTP (WebRTC), Opus pass-through and cdr_custom.  The files EHS Talk already wrote in /etc/asterisk are
#  never replaced: Asterisk's sample files are only added where nothing is there.
#
#  Takes 20–60 minutes on a small box. Build tools it had to add are removed again at the end.
# =============================================================================
set -uo pipefail
PKG="${1:-asterisk}"
PKGTOOL="${2:-/opt/easyhotspot/packaging/ehs-pkg.py}"
SERIES="${EHS_ASTERISK_SERIES:-22}"          # long-term support series
BASE="https://downloads.asterisk.org/pub/telephony/asterisk"
WORK=/var/cache/easyhotspot/build-asterisk
LOG=/var/log/easyhotspot/recipe-asterisk.log
export DEBIAN_FRONTEND=noninteractive
mkdir -p "$WORK" /var/log/easyhotspot
exec > >(tee -a "$LOG") 2>&1
echo "=== asterisk from source, series $SERIES — $(date -Is)"

done_with() {
  local rc=$1
  echo "=== finished with code $rc — $(date -Is)"
  /usr/bin/python3 -I "$PKGTOOL" recipe-done "$PKG" "$rc" || true
  exit "$rc"
}

APT=(apt-get install -y -q --no-install-recommends -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold
     -o DPkg::Lock::Timeout=900)
BUILD_DEPS="build-essential pkg-config autoconf automake libtool bzip2 patch wget subversion
  libedit-dev libjansson-dev libxml2-dev uuid-dev libsqlite3-dev libssl-dev libsrtp2-dev libopus-dev libogg-dev
  libcurl4-openssl-dev libspeexdsp-dev libncurses-dev libnewt-dev zlib1g-dev libpopt-dev"
RUNTIME_DEPS="libedit2 libjansson4 libxml2 libuuid1 libsqlite3-0 libsrtp2-1 libopus0 libogg0 libcurl4 libspeexdsp1
  libncurses6 libnewt0.52 zlib1g libpopt0"

# what it adds now, it removes at the end (only those)
ADDED=""
for p in $BUILD_DEPS; do
  dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep "install ok installed" >/dev/null || ADDED="$ADDED $p"
done
echo "--- build tools: $BUILD_DEPS"
"${APT[@]}" $BUILD_DEPS $RUNTIME_DEPS || {
  # the runtime library names differ a little between releases: try one by one, keep going
  for p in $BUILD_DEPS $RUNTIME_DEPS; do "${APT[@]}" "$p" >/dev/null 2>&1 || echo "  (could not add $p)"; done
}
command -v gcc >/dev/null && command -v make >/dev/null || { echo "no compiler — cannot build"; done_with 31; }

cd "$WORK" || done_with 32
TAR="asterisk-${SERIES}-current.tar.gz"
echo "--- downloading $BASE/$TAR"
curl -fsSL --retry 3 --max-time 900 -o "$TAR.part" "$BASE/$TAR" || done_with 33
if curl -fsSL --max-time 60 -o "$TAR.sha256" "$BASE/asterisk-${SERIES}-current.sha256" 2>/dev/null; then
  want="$(awk '{print $1; exit}' "$TAR.sha256")"
  have="$(sha256sum "$TAR.part" | awk '{print $1}')"
  if [ -n "$want" ] && [ "$want" != "$have" ]; then echo "sha256 does not match ($have ≠ $want)"; done_with 34; fi
  echo "    sha256 checked"
fi
mv -f "$TAR.part" "$TAR"
rm -rf src && mkdir src && tar -xzf "$TAR" -C src --strip-components=1 || done_with 35
cd src || done_with 35

echo "--- configure"
./configure --with-jansson-bundled --with-pjproject-bundled --libdir=/usr/lib >/dev/null || done_with 36
make menuselect.makeopts >/dev/null || done_with 37
# what EHS Talk uses, and nothing that needs to call home
# (one at a time: a module this series does not have must not undo the others)
for m in res_pjsip res_pjsip_session res_http_websocket res_pjsip_transport_websocket res_srtp res_format_attr_opus \
         format_ogg_opus cdr_custom app_dial app_voicemail; do
  menuselect/menuselect --enable "$m" menuselect.makeopts >/dev/null 2>&1 || echo "  (no $m in this series)"
done
for m in BUILD_NATIVE chan_sip res_phoneprov; do
  menuselect/menuselect --disable "$m" menuselect.makeopts >/dev/null 2>&1 || true
done
echo "--- make (this is the long part)"
make -j"$(nproc)" >/dev/null || { echo "make failed — last lines:"; make 2>&1 | tail -20; done_with 38; }
make install >/dev/null || done_with 39
ldconfig

echo "--- user, folders, service"
getent group asterisk >/dev/null || groupadd --system asterisk
id asterisk >/dev/null 2>&1 || useradd --system --gid asterisk --home-dir /var/lib/asterisk --shell /usr/sbin/nologin asterisk
mkdir -p /etc/asterisk /var/log/asterisk/cdr-custom /var/lib/asterisk /var/spool/asterisk /var/run/asterisk
# Asterisk's sample configuration, added only where EHS Talk (or someone) has not written the file already
SAMPLES="$(mktemp -d)"
make samples DESTDIR="$SAMPLES" >/dev/null 2>&1 || true
if [ -d "$SAMPLES/etc/asterisk" ]; then
  for f in "$SAMPLES"/etc/asterisk/*; do
    [ -e "/etc/asterisk/$(basename "$f")" ] || cp -a "$f" /etc/asterisk/
  done
fi
rm -rf "$SAMPLES"
grep -q '^runuser' /etc/asterisk/asterisk.conf 2>/dev/null || {
  printf '[options]\nrunuser = asterisk\nrungroup = asterisk\n' >> /etc/asterisk/asterisk.conf
}
chown -R asterisk:asterisk /var/log/asterisk /var/lib/asterisk /var/spool/asterisk /var/run/asterisk
chown -R root:asterisk /etc/asterisk && chmod -R g+r /etc/asterisk
if [ -f contrib/systemd/asterisk.service ]; then
  install -m 0644 contrib/systemd/asterisk.service /etc/systemd/system/asterisk.service
else
  cat > /etc/systemd/system/asterisk.service <<'UNIT'
[Unit]
Description=Asterisk PBX (EasyHotSpot Talk)
After=network.target
[Service]
Type=simple
ExecStart=/usr/sbin/asterisk -f -C /etc/asterisk/asterisk.conf
ExecReload=/usr/sbin/asterisk -rx 'core reload'
Restart=on-failure
[Install]
WantedBy=multi-user.target
UNIT
fi
systemctl daemon-reload
# like the package: installed, started only when EHS Talk is switched on (Apply does that)
command -v asterisk >/dev/null || ln -sf /usr/sbin/asterisk /usr/local/bin/asterisk
asterisk -V || done_with 40

mkdir -p /var/lib/easyhotspot && asterisk -V > /var/lib/easyhotspot/asterisk-from-source.txt

echo "--- removing the build tools it added:${ADDED:- none}"
if [ -n "$ADDED" ]; then
  apt-mark auto $ADDED >/dev/null 2>&1 || true
  apt-get purge -y -q $(for p in $ADDED; do case "$p" in *-dev|build-essential|autoconf|automake|libtool|subversion) echo "$p";; esac; done) >/dev/null 2>&1 || true
fi
rm -rf "$WORK/src"
done_with 0
