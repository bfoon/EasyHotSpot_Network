#!/bin/bash
# EasyHotSpot: dnsmasq in the foreground, watched by systemd directly (Type=simple).
# Debian's own start waits for a PID file and runs resolvconf hooks; on a slow start (a big blocklist) or a hook that
# waits, systemd showed "activating" for minutes and then started over. In the foreground it is "running" the
# moment it runs, and stops cleanly with SIGTERM.
mkdir -p /run/dnsmasq /var/lib/misc
U=""
if id dnsmasq >/dev/null 2>&1; then U="-u dnsmasq"; chown dnsmasq: /run/dnsmasq 2>/dev/null; fi
exec /usr/sbin/dnsmasq -k -x /run/dnsmasq/dnsmasq.pid $U -C /etc/dnsmasq.conf
