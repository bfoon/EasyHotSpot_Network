#!/bin/sh
# EasyHotSpot backup client - setup for macOS and Linux.
#
#   curl -fsSL http://BOX/api/v1/vault/client/setup.sh | sh -s -- http://BOX TOKEN
#
# Finds Python 3.8 or newer and installs it when it is missing (apt, dnf, yum, zypper, pacman, apk; Homebrew or the
# Command Line Tools on a Mac), puts the client in ~/.ehs-backup, connects it to the box, makes cron run it every
# 15 minutes and starts the first backup.  Run it again at any time: it updates the client.
set -e
BOX="${1:-__BOX__}"
TOKEN="${2:-}"
DIR="$HOME/.ehs-backup"
case "$BOX" in __*) BOX="" ;; esac
tty_read() { if [ -r /dev/tty ]; then read -r "$1" </dev/tty; else read -r "$1"; fi; }
while [ -z "$BOX" ]; do printf "Address of the EasyHotSpot box (for example http://192.168.1.1): "; tty_read BOX; done
case "$BOX" in http://*|https://*) ;; *) BOX="http://$BOX" ;; esac
BOX="${BOX%/}"
while [ -z "$TOKEN" ]; do printf "Paste this computer's token (on the box: Backup & recovery > Computers & servers): "; tty_read TOKEN; done

findpy() {
  PY=""
  for p in python3 python3.13 python3.12 python3.11 python3.10 python3.9 python3.8 python; do
    if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1; then
      PY="$(command -v "$p")"; return 0
    fi
  done
  return 1
}
asroot() { if [ "$(id -u)" = 0 ]; then "$@"; else sudo "$@"; fi; }

echo "[1/4] Looking for Python 3.8 or newer ..."
if ! findpy; then
  echo "      Python is not installed - installing it now."
  if [ "$(uname)" = Darwin ]; then
    if command -v brew >/dev/null 2>&1; then brew install python3
    else
      xcode-select --install 2>/dev/null || true
      echo "      A window asks to install the Command Line Tools (they include Python): install them, then run this again."
      exit 1
    fi
  elif command -v apt-get >/dev/null 2>&1; then asroot apt-get update -qq && asroot apt-get install -y python3
  elif command -v dnf >/dev/null 2>&1; then asroot dnf install -y python3
  elif command -v yum >/dev/null 2>&1; then asroot yum install -y python3
  elif command -v zypper >/dev/null 2>&1; then asroot zypper --non-interactive install python3
  elif command -v pacman >/dev/null 2>&1; then asroot pacman -Sy --noconfirm python
  elif command -v apk >/dev/null 2>&1; then asroot apk add python3
  fi
  findpy || { echo "Python could not be installed automatically - install Python 3.8 or newer, then run this again."; exit 1; }
fi
echo "      Using $PY"

echo "[2/4] Fetching the backup client from $BOX ..."
mkdir -p "$DIR"
fetch() {
  if command -v curl >/dev/null 2>&1; then curl -fsSL -o "$2" "$1" 2>/dev/null
  else wget -qO "$2" "$1" 2>/dev/null; fi
}
for url in "$BOX/api/v1/vault/client/ehs-backup.py" "$BOX/static/vault/ehs-backup.py"; do
  if fetch "$url" "$DIR/ehs-backup.py.new" && grep -q "EasyHotSpot backup client" "$DIR/ehs-backup.py.new"; then
    mv "$DIR/ehs-backup.py.new" "$DIR/ehs-backup.py"; break
  fi
  rm -f "$DIR/ehs-backup.py.new"
done
[ -f "$DIR/ehs-backup.py" ] || { echo "The box does not answer at $BOX - check the address and the network."; exit 1; }

echo "[3/4] Connecting this computer to the box ..."
"$PY" "$DIR/ehs-backup.py" setup "$BOX" "$TOKEN"
"$PY" "$DIR/ehs-backup.py" install

echo "[4/4] First backup ..."
"$PY" "$DIR/ehs-backup.py" run --force || true
echo
echo "Done. The client is in $DIR; cron runs it every 15 minutes (log: ~/.ehs-backup.log)."
echo "Choose what to back up on the box: Backup & recovery > Computers & servers."
if [ "$(uname)" = Darwin ]; then
  echo "On a Mac, give \"cron\" Full Disk Access (System Settings > Privacy & Security) so it may read Documents and Desktop."
fi
