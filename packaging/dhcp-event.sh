#!/bin/sh
# dnsmasq dhcp-script hook: $1=add|old|del $2=mac $3=ip $4=hostname
# Logged for the device inventory; kept minimal so DHCP is never slowed down.
echo "$(date +%s) $1 $2 $3 ${4:-}" >> /var/lib/misc/ehs-dhcp-events.log 2>/dev/null || true
