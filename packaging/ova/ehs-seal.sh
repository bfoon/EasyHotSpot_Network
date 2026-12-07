#!/bin/sh
# Generalise the image before export: unique secrets are regenerated on first boot.
set -e
rm -f /etc/easyhotspot/tls/*.pem /etc/ssh/ssh_host_* /etc/machine-id /var/lib/dbus/machine-id
touch /etc/machine-id
rm -f /etc/sudoers.d/ehsbuild
userdel -r ehsbuild 2>/dev/null || true
rm -f /var/lib/easyhotspot/agent-state.json /etc/systemd/network/10-ehs-bootstrap.network
printf "[Match]\nName=en* eth*\n\n[Network]\nDHCP=ipv4\n" > /etc/systemd/network/10-ehs-bootstrap.network
touch /etc/easyhotspot/.firstboot
apt-get clean; rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/*
journalctl --rotate && journalctl --vacuum-time=1s || true
fstrim -av || true
