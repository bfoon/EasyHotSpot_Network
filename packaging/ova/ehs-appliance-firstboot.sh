#!/bin/bash
# First boot of the EasyHotSpot appliance (OVA). Runs once, then disables itself.
#  1. fresh SSH keys + machine id
#  2. database, secrets, admin user (install.sh --firstboot)
#  3. auto-setup: Adapter 1 (first NIC) = WAN when it gets a DHCP lease; other NICs become the
#     hotspot bridge ONLY if no DHCP server answered on them (a NIC that got a lease is an existing
#     network — VirtualBox NAT, your office LAN — and must not receive our DHCP server).
#     Management is allowed from the WAN subnet when it is private.
set -u
exec > >(tee -a /var/log/easyhotspot-firstboot.log) 2>&1
echo "=== EasyHotSpot first boot $(date -Is)"
[ -s /etc/machine-id ] || systemd-machine-id-setup
ls /etc/ssh/ssh_host_*_key >/dev/null 2>&1 || ssh-keygen -A
# SSH the one way this Debian runs it (socket OR service — starting both fights over port 22: "Failed to listen")
if [ "$(systemctl is-enabled ssh.socket 2>/dev/null)" = enabled ]; then
  systemctl restart ssh.socket 2>/dev/null || true
else
  systemctl restart ssh.service 2>/dev/null || systemctl restart ssh 2>/dev/null || true
fi
export EHS_ADMIN_PASSWORD=easyhotspot
bash /opt/easyhotspot/install.sh --firstboot || { echo "firstboot install failed"; exit 1; }   # bash: no exec bit needed

NICS="$(ls /sys/class/net | grep -E '^(en|eth)' | sort)"
FIRST="$(echo "$NICS" | head -1)"
v4() { ip -4 -o addr show dev "$1" 2>/dev/null | awk '{print $4}' | head -1; }
# give DHCP up to 90 s on the first adapter (Wi-Fi bridging can be slow)
for i in $(seq 1 45); do [ -n "$(v4 "$FIRST")" ] && break; sleep 2; done
if [ -n "$(v4 "$FIRST")" ]; then WAN="$FIRST"; else WAN="$(ip -4 route show default | awk '{print $5; exit}')"; fi
[ -z "$WAN" ] && WAN="$FIRST"
HS=""; SKIPPED=""
for n in $NICS; do
  [ "$n" = "$WAN" ] && continue
  if [ -n "$(v4 "$n")" ]; then SKIPPED="$SKIPPED $n"; else HS="$HS${HS:+,}$n"; fi
done
WANNET="$(v4 "$WAN")"
echo "WAN=$WAN ($WANNET) hotspot=${HS:-none} left-alone=${SKIPPED:-none}"
cd /opt/easyhotspot || exit 1
set -a; . /etc/easyhotspot/ehs.env; set +a
runuser -u ehs -- venv/bin/python manage.py shell -c "
import ipaddress
from apps.network.services import quick_setup, detect_interfaces
from apps.firewall.models import FirewallSettings
detect_interfaces()
hs = [x for x in '$HS'.split(',') if x]
if hs: quick_setup(business='My Hotspot', wan_ifaces=['$WAN'], hotspot_ifaces=hs, lan_ifaces=[],
            hotspot_cidr='10.20.0.1/22', lan_cidr='10.10.0.1/24')
if not hs:
    from apps.network.models import WanLink
    from apps.core.models import ApplianceSettings
    WanLink.objects.get_or_create(iface='$WAN', defaults={'name': 'wan1', 'proto': 'dhcp'})
    print('no free port for the hotspot yet: set VirtualBox Adapter 2 to an Internal Network (or bridge it to the NIC going to your access points), then run the Setup wizard')
net = '$WANNET'
if net:
    n = ipaddress.IPv4Interface(net).network
    if n.is_private:
        fs = FirewallSettings.get(); fs.mgmt_allow_from = str(n); fs.save()
        print('management allowed from', n)
" || echo "auto-setup skipped"
if [ -n "$HS" ]; then
  runuser -u ehs -- venv/bin/python manage.py ehs apply --no-safe || echo "first apply failed — use the web UI"
fi
KEY="$(runuser -u ehs -- venv/bin/python manage.py shell -c "from apps.core import gate; print('KEY=' + gate.state().get('code', ''))" 2>/dev/null | sed -n 's/^KEY=//p')"
cat > /etc/issue <<ISSUE
EasyHotSpot appliance — \4{$WAN}
Web UI: http://\4{$WAN}/   the first page asks for this key: ${KEY:-run  sudo ehs gate}
Console menu option 14 checks the internet connection.

ISSUE
systemctl disable ehs-appliance-firstboot.service
rm -f /etc/easyhotspot/.firstboot
echo "=== first boot done $(date -Is)"
