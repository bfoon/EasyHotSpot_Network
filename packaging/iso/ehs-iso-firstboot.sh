#!/bin/bash
# EasyHotSpot installer ISO — first start. The Debian installer copied the EasyHotSpot code to
# /opt/easyhotspot-src; here, with real systemd and the internet up, the box becomes an EasyHotSpot appliance:
#   install.sh --image        packages (skipped ones reported to TapTap), the code, system settings, the console
#   ehs-appliance-firstboot   database, secrets, the admin user (admin / easyhotspot), WAN = the port with internet,
#                             the other ports the hotspot when nothing answers DHCP on them
# No internet yet: it says so on the screen and tries again every 30 seconds, until it can.
set -u
SRC=/opt/easyhotspot-src
LOG=/var/log/easyhotspot-iso-firstboot.log
mkdir -p /var/log
exec > >(tee -a "$LOG") 2>&1
say() { printf "\n\033[1;32m  EasyHotSpot:\033[0m %s\n" "$*"; }
say "first start — installing EasyHotSpot on this box ($(date -R))"

online() { curl -fsS --max-time 8 -o /dev/null https://deb.debian.org/ || curl -fsS --max-time 8 -o /dev/null https://github.com/; }
n=0
until online; do
  [ $((n % 10)) -eq 0 ] && say "waiting for the internet — plug the box's first cable port into a network with internet (DHCP)."
  # every cable with a link gets DHCP while it waits (the installer configured only the one it used)
  for d in /sys/class/net/e*; do
    i="$(basename "$d")"
    [ "$(cat "$d/carrier" 2>/dev/null)" = 1 ] || continue
    ip -4 addr show "$i" | grep inet >/dev/null && continue
    ip link set "$i" up
    if command -v dhcpcd >/dev/null; then dhcpcd -1 -t 15 "$i" >/dev/null 2>&1 &
    elif command -v dhclient >/dev/null; then dhclient -1 -timeout 15 "$i" >/dev/null 2>&1 &
    fi
  done
  wait
  n=$((n + 1)); sleep 30
done
say "online — installing (packages, then EasyHotSpot itself; 10–30 minutes on a slow line)"

export EHS_ADMIN_PASSWORD=easyhotspot
EHS_RELEASE_SHA="$(cat "$SRC/COMMIT" 2>/dev/null)"; EHS_RELEASE_REPO="$(cat "$SRC/REPO" 2>/dev/null)"
export EHS_RELEASE_SHA EHS_RELEASE_REPO
until bash "$SRC/install.sh" --image; do
  say "the install stopped (see $LOG) — trying again in 2 minutes. TapTap was told what failed."
  sleep 120
done
# the network from here on is EasyHotSpot's (systemd-networkd): the uplink the installer set up with ifupdown
# keeps DHCP through systemd-networkd until the Setup wizard / first boot gives it its role
UP="$(ip -4 route show default 2>/dev/null | awk '{print $5; exit}')"
if [ -n "$UP" ] && [ ! -f /etc/systemd/network/10-ehs-bootstrap.network ]; then
  printf "[Match]\nName=%s\n\n[Network]\nDHCP=ipv4\n" "$UP" > /etc/systemd/network/10-ehs-bootstrap.network
fi
if [ -f /etc/network/interfaces ] && grep -qE '^(auto|allow-hotplug|iface) +[^l]' /etc/network/interfaces; then
  cp -a /etc/network/interfaces /etc/network/interfaces.before-easyhotspot
  printf "# EasyHotSpot: the network is systemd-networkd's (before: interfaces.before-easyhotspot)\nauto lo\niface lo inet loopback\n" \
    > /etc/network/interfaces
fi
systemctl enable --now systemd-networkd systemd-resolved >/dev/null 2>&1 || true
mkdir -p /etc/easyhotspot && touch /etc/easyhotspot/.firstboot
bash /opt/easyhotspot/packaging/ova/ehs-appliance-firstboot.sh || say "the first setup reported a problem — see the console menu"
rm -f /etc/easyhotspot/.iso-firstboot
systemctl disable ehs-iso-firstboot.service >/dev/null 2>&1 || true
say "done. Web UI: http://$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}')/  (admin / easyhotspot — change it)"
sleep 5
# the desktop-free console from here on (appliance mode was prepared by install.sh)
systemctl daemon-reload
systemctl restart getty@tty1.service >/dev/null 2>&1 || true
exit 0
