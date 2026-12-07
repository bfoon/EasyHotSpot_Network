#!/bin/sh
# Install the EasyHotSpot relay on a Linux VPS (Debian / Ubuntu):
#   unzip ehs-relay.zip (System → Phone app & tunnel → ehs-relay.zip) ; cd ehs-relay ; sudo sh install-relay.sh relay.example.com
set -e
HOST="${1:?usage: install-relay.sh <public name or IP of this server>}"
SECRET="$(head -c 24 /dev/urandom | base64 | tr -d '/+=' | cut -c1-32)"
install -d /opt/ehs-relay
install -m 0644 "$(dirname "$0")/ehs_relay.py" /opt/ehs-relay/ehs_relay.py
[ -f /etc/ehs-relay.env ] || printf 'EHS_RELAY_HOST=%s\nEHS_RELAY_SECRET=%s\n' "$HOST" "$SECRET" > /etc/ehs-relay.env
chmod 0600 /etc/ehs-relay.env
install -m 0644 "$(dirname "$0")/ehs-relay.service" /etc/systemd/system/ehs-relay.service
systemctl daemon-reload
systemctl enable --now ehs-relay
command -v ufw >/dev/null && ufw allow 51831/tcp && ufw allow 40000:40999/udp || true
. /etc/ehs-relay.env
echo
echo "  Relay running.  In the box: System → Phone app & tunnel → Relay: My own relay"
echo "    Relay control address:  http://$HOST:51831"
echo "    Relay secret:           $EHS_RELAY_SECRET"
echo "  Open TCP 51831 and UDP 40000-40999 in your cloud firewall."
