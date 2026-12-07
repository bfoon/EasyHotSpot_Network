#!/bin/sh
# /usr/local/bin/ehs — terminal management for EasyHotSpot
set -a; . /etc/easyhotspot/ehs.env; set +a
cd /opt/easyhotspot
if [ "$(id -u)" = "0" ]; then
  exec runuser -u ehs -- /opt/easyhotspot/venv/bin/python manage.py ehs "$@"
fi
exec /opt/easyhotspot/venv/bin/python manage.py ehs "$@"
