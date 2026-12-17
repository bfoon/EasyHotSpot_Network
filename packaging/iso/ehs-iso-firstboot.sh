#!/bin/bash
# EasyHotSpot installer ISO — first start. The Debian installer copied the EasyHotSpot code to
# /opt/easyhotspot-src; here, with real systemd and the internet up, the box becomes an EasyHotSpot appliance:
#   install.sh --image        packages (skipped ones reported to TapTap), the code, system settings, the console
#   ehs-appliance-firstboot   database, secrets, the admin user (admin / easyhotspot), WAN = the port with internet,
#                             the other ports the hotspot when nothing answers DHCP on them
#
# Getting online by itself, whatever the Debian installer left: every cable port is switched on (a port that is down
# cannot even say whether a cable is in), every port with a cable asks for DHCP, a box that has an address but no
# name lookup gets name servers, and the screen says every 30 seconds exactly what it sees — so the monitor is a
# diagnosis, never a frozen screen. Alt+F2 opens a login (ehsadmin / easyhotspot) to look for yourself.
set -u
SRC=/opt/easyhotspot-src
LOG=/var/log/easyhotspot-iso-firstboot.log
mkdir -p /var/log
exec > >(tee -a "$LOG") 2>&1
say() { printf "\033[1;32m  EasyHotSpot:\033[0m %s\n" "$*"; }
warn() { printf "\033[1;33m  EasyHotSpot:\033[0m %s\n" "$*"; }
say "first start — installing EasyHotSpot on this box ($(date -R))"

cables() {                                             # the box's wired ports (not Wi-Fi, not virtual)
  local d
  for d in /sys/class/net/*; do
    [ -e "$d/device" ] && [ ! -d "$d/wireless" ] && basename "$d"
  done
}

ip_ok() {                                              # the internet by address: no name lookup needed
  local h
  for h in 1.1.1.1 8.8.8.8 9.9.9.9; do
    curl -s --max-time 5 -o /dev/null "http://$h/" && return 0
    ping -c1 -W3 "$h" >/dev/null 2>&1 && return 0
  done
  return 1
}

dns_ok() { getent hosts deb.debian.org >/dev/null 2>&1 || getent hosts github.com >/dev/null 2>&1; }

dhcp() {                                               # one DHCP try on a port, with what this Debian has
  local i="$1"
  if command -v dhcpcd >/dev/null; then dhcpcd -4 -1 -t 20 "$i" >/dev/null 2>&1
  elif command -v dhclient >/dev/null; then timeout 30 dhclient -4 -1 "$i" >/dev/null 2>&1
  else                                                 # systemd-networkd is always there
    mkdir -p /run/systemd/network
    printf "[Match]\nName=%s\n\n[Network]\nDHCP=ipv4\n" "$i" > "/run/systemd/network/90-ehs-firstboot-$i.network"
    systemctl restart systemd-networkd >/dev/null 2>&1; sleep 15
  fi
}

fix_dns() {                                            # online by address, names do not resolve: name servers
  local gw ns
  gw="$(ip -4 route show default 2>/dev/null | awk '{print $3; exit}')"
  ns="$(grep -h '^nameserver' /etc/resolv.conf 2>/dev/null | awk '{print $2}' | head -3)"
  [ -L /etc/resolv.conf ] && rm -f /etc/resolv.conf     # a link to a resolver that is not running
  { echo "# EasyHotSpot first start: name servers (EasyHotSpot's own resolver takes over after the install)"
    for s in $ns $gw 1.1.1.1 8.8.8.8; do echo "nameserver $s"; done | awk '!seen[$0]++' | head -4
  } > /etc/resolv.conf
}

status() {                                             # one line per port: what the screen shows while it waits
  local i link a
  for i in $(cables); do
    link="no cable"; [ "$(cat "/sys/class/net/$i/carrier" 2>/dev/null)" = 1 ] && link="cable in"
    a="$(ip -4 -o addr show "$i" 2>/dev/null | awk '{print $4}' | head -1)"
    printf "      %-10s %-9s %s\n" "$i" "$link" "${a:-no address}"
  done
  printf "      gateway %s   name servers %s\n" "$(ip -4 route show default 2>/dev/null | awk '{print $3; exit}' || true)" \
    "$(grep -h '^nameserver' /etc/resolv.conf 2>/dev/null | awk '{print $2}' | tr '\n' ' ')"
}

n=0
until ip_ok && dns_ok; do
  if ip_ok; then
    warn "online, but names do not resolve — setting name servers"
    fix_dns
    dns_ok && break
  fi
  for i in $(cables); do ip link set "$i" up 2>/dev/null; done
  sleep 4                                              # a port just switched on needs a moment to see its cable
  for i in $(cables); do
    [ "$(cat "/sys/class/net/$i/carrier" 2>/dev/null)" = 1 ] || continue
    ip -4 addr show "$i" | grep -q " inet " && continue
    dhcp "$i" &
  done
  wait
  ip_ok && ! dns_ok && fix_dns
  ip_ok && dns_ok && break
  n=$((n + 1))
  warn "no internet yet (try $n) — plug a cable from a router with internet (DHCP) into any port of the box. Alt+F2: login ehsadmin / easyhotspot"
  status
  sleep 20
done
say "online through $(ip -4 route show default | awk '{print $5; exit}') — installing (packages, then EasyHotSpot; 10–30 minutes on a slow line)"

export EHS_ADMIN_PASSWORD=easyhotspot
EHS_RELEASE_SHA="$(cat "$SRC/COMMIT" 2>/dev/null)"; EHS_RELEASE_REPO="$(cat "$SRC/REPO" 2>/dev/null)"
export EHS_RELEASE_SHA EHS_RELEASE_REPO
until bash "$SRC/install.sh" --image; do
  warn "the install stopped (see $LOG) — trying again in 2 minutes. TapTap was told what failed."
  sleep 120
done
# the network from here on is EasyHotSpot's (systemd-networkd): the uplink keeps DHCP through systemd-networkd until
# the Setup wizard / first boot gives it its role
UP="$(ip -4 route show default 2>/dev/null | awk '{print $5; exit}')"
if [ -n "$UP" ] && [ ! -f /etc/systemd/network/10-ehs-bootstrap.network ]; then
  printf "[Match]\nName=%s\n\n[Network]\nDHCP=ipv4\n" "$UP" > /etc/systemd/network/10-ehs-bootstrap.network
fi
rm -f /run/systemd/network/90-ehs-firstboot-*.network
if [ -f /etc/network/interfaces ] && grep -qE '^(auto|allow-hotplug|iface) +[^l]' /etc/network/interfaces; then
  cp -a /etc/network/interfaces /etc/network/interfaces.before-easyhotspot
  printf "# EasyHotSpot: the network is systemd-networkd's (before: interfaces.before-easyhotspot)\nauto lo\niface lo inet loopback\n" \
    > /etc/network/interfaces
fi
systemctl enable --now systemd-networkd systemd-resolved >/dev/null 2>&1 || true
mkdir -p /etc/easyhotspot && touch /etc/easyhotspot/.firstboot
bash /opt/easyhotspot/packaging/ova/ehs-appliance-firstboot.sh || warn "the first setup reported a problem — see the console menu"
rm -f /etc/easyhotspot/.iso-firstboot
systemctl disable ehs-iso-firstboot.service >/dev/null 2>&1 || true
say "done. Web UI: http://$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}')/  (admin / easyhotspot — change it)"
sleep 5
# the desktop-free console from here on (appliance mode was prepared by install.sh)
systemctl daemon-reload
systemctl restart getty@tty1.service >/dev/null 2>&1 || true
exit 0
