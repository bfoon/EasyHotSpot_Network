#!/bin/sh
# /usr/local/bin/ehs — terminal management for EasyHotSpot
set -a; . /etc/easyhotspot/ehs.env; set +a
cd /opt/easyhotspot
# `ehs refresh` finishes a hand update (git pull / git am) as root: service files, packages, migrations,
# restart, self-test — the same steps as an update from the web page
if [ "$1" = "refresh" ]; then
  [ "$(id -u)" = "0" ] || { echo "ehs refresh must run as root (sudo ehs refresh)"; exit 1; }
  exec python3 /opt/easyhotspot/packaging/ehs-updater.py refresh
fi
if [ "$(id -u)" = "0" ]; then
  exec runuser -u ehs -- /opt/easyhotspot/venv/bin/python manage.py ehs "$@"
fi
exec /opt/easyhotspot/venv/bin/python manage.py ehs "$@"
