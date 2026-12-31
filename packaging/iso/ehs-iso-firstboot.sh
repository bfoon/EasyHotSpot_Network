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
RUN=/run/ehs-first
mkdir -p /var/log "$RUN"
# Text goes to the log and the journal, and to the screen only while nothing is drawn there (ehs-first-screen.py)
exec > >(while IFS= read -r l; do printf "%s\n" "$l" >> "$LOG"; printf "%s\n" "$l"
           [ -e "$RUN/drawn" ] || printf "%s\r\n" "$l" > /dev/console; done 2>/dev/null) 2>&1
say() { printf "\033[1;32m  EasyHotSpot:\033[0m %s\n" "$*"; }
warn() { printf "\033[1;33m  EasyHotSpot:\033[0m %s\n" "$*"; }
show() {                                               # what the picture says: step, tone, headline, sentence
  printf "%s\n%s\n%s\n%s\n" "$1" "$2" "$3" "$4" > "$RUN/state.new" && mv "$RUN/state.new" "$RUN/state"
}
CARD=""; bash "$SRC/packaging/ehs-gpu.sh" check >/dev/null 2>&1 && CARD=--card
show "Internet" green "Hello" "I am waking up for the first time. Let me look for the internet."
PAINTER=""
if python3 -c "import PIL.ImageFont" 2>/dev/null; then
  python3 "$SRC/packaging/iso/ehs-first-screen.py" "$SRC" $CARD >/dev/null 2>>"$LOG" < /dev/null &
  PAINTER=$!
fi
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
    timeout 5 ping -c1 -W3 "$h" >/dev/null 2>&1 && return 0
  done
  return 1
}

dns_ok() { local h; for h in deb.debian.org github.com taptapnetwork.com; do timeout 8 getent hosts "$h" >/dev/null 2>&1 && return 0; done; return 1; }

taptap_ok() {                                          # TapTap answers (fleet, update fingerprints, hotfixes)
  curl -fsS --max-time 15 -o /dev/null "https://taptapnetwork.com/" 2>/dev/null
}

own_name() {                                           # every box its own name (TapTap, EHS Connect, the network)
  local cur mac name
  cur="$(hostname 2>/dev/null)"
  [ "$cur" = easyhotspot ] || return 0                 # a name someone chose stays
  mac="$(cat /sys/class/net/"$(cables | head -n1)"/address 2>/dev/null | tr -d ':' | tail -c 5)"
  [ -n "$mac" ] || return 0
  name="easyhotspot-$mac"
  hostnamectl set-hostname "$name" 2>/dev/null || echo "$name" > /etc/hostname
  sed -i "s/\beasyhotspot\(\.local\)\?\b/$name/g" /etc/hosts 2>/dev/null
  grep -q "$name" /etc/hosts || echo "127.0.1.1 $name" >> /etc/hosts
  say "this box is called $name"
}

dhcp() {                                               # one DHCP try on a port, with what this Debian has
  local i="$1"
  if command -v dhcpcd >/dev/null; then timeout 40 dhcpcd -4 -1 -t 20 "$i" >/dev/null 2>&1
  elif command -v dhclient >/dev/null; then timeout 30 dhclient -4 -1 "$i" >/dev/null 2>&1
  else                                                 # systemd-networkd is always there
    mkdir -p /run/systemd/network
    printf "[Match]\nName=%s\n\n[Network]\nDHCP=ipv4\n" "$i" > "/run/systemd/network/90-ehs-firstboot-$i.network"
    systemctl restart systemd-networkd >/dev/null 2>&1; sleep 15
  fi
}

resolved_servers() {                                   # the same servers for systemd-resolved, once it is there
  local ns
  ns="$(grep -h '^nameserver' /etc/resolv.conf 2>/dev/null | awk '{print $2}' | grep -v '^127\.' | tr '\n' ' ')"
  mkdir -p /etc/systemd/resolved.conf.d
  printf "# EasyHotSpot first start: the servers DHCP gave, and public ones as the fallback\n[Resolve]\nDNS=%s\nFallbackDNS=1.1.1.1 8.8.8.8 9.9.9.9\n" \
    "${ns:-1.1.1.1 8.8.8.8}" > /etc/systemd/resolved.conf.d/90-ehs-firstboot.conf
  systemctl is-active --quiet systemd-resolved && systemctl restart systemd-resolved
  return 0
}

keep_dns() {                                           # before every install try: names must still resolve
  dns_ok && return 0
  warn "names stopped resolving — setting the name servers again"
  if systemctl is-active --quiet systemd-resolved; then
    systemctl restart systemd-resolved; sleep 2
    dns_ok && return 0
    resolvectl dns "$(ip -4 route show default | awk '{print $5; exit}')" 1.1.1.1 8.8.8.8 >/dev/null 2>&1
    dns_ok && return 0
  fi
  fix_dns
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
  pids=()
  for i in $(cables); do
    [ "$(cat "/sys/class/net/$i/carrier" 2>/dev/null)" = 1 ] || continue
    ip -4 addr show "$i" | grep -q " inet " && continue
    dhcp "$i" &
    pids+=("$!")
  done
  # only these: a bare `wait` would also wait for the log's tee (bash 5.1+), which never ends — the old freeze
  [ "${#pids[@]}" -gt 0 ] && wait "${pids[@]}"
  ip_ok && ! dns_ok && fix_dns
  ip_ok && dns_ok && break
  n=$((n + 1))
  show "Internet" amber "I need the internet" "Plug a cable from your router into any port of the box. I look again every few seconds."
  warn "no internet yet (try $n) — plug a cable from a router with internet (DHCP) into any port of the box. Alt+F2: login ehsadmin / easyhotspot"
  status
  sleep 20
done
own_name
if taptap_ok; then say "TapTap answers — the box reports to it while it installs and takes its updates through it"
else warn "TapTap does not answer yet (taptapnetwork.com) — installing anyway; the box reports to TapTap once it can"; fi
say "online through $(ip -4 route show default | awk '{print $5; exit}') — installing (packages, then EasyHotSpot; 10–30 minutes on a slow line)"

resolved_servers
show "Programs for the box" green "Making myself at home" "I am fetching the programs I need. This takes 10 to 30 minutes on a slow line. You can leave me alone."

# a progress line every 3 minutes; it stops (with its sleep) the moment the script ends
( trap 'kill "$s" 2>/dev/null; exit 0' TERM
  while :; do sleep 180 & s=$!; wait "$s"; say "still installing — $(date +%H:%M), $(df -h / | awk 'NR==2{print $3" used"}')"; done ) &
TICKER=$!
trap 'kill $TICKER $PAINTER 2>/dev/null' EXIT

export EHS_ADMIN_PASSWORD=easyhotspot
EHS_RELEASE_SHA="$(cat "$SRC/COMMIT" 2>/dev/null)"; EHS_RELEASE_REPO="$(cat "$SRC/REPO" 2>/dev/null)"
export EHS_RELEASE_SHA EHS_RELEASE_REPO
try=1
until keep_dns && bash "$SRC/install.sh" --image; do   # bash: no exec bit needed
  warn "the install stopped (try $try, see $LOG) — trying again in 2 minutes. TapTap was told what failed."
  status
  show "Programs for the box" amber "Something did not arrive" "I try again in 2 minutes by myself. This was try $try. Is the internet still there?"
  try=$((try + 1)); sleep 120
  show "Programs for the box" green "Trying again" "I am fetching what is still missing."
done
keep_dns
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
kill "$TICKER" 2>/dev/null
# the box's first setup: database, secrets, the admin user, the ports. Tried 3 times; if it still fails, the next start
# tries again (the flag stays) and the screen says so — "done" only when it is.
ok=0
show "Database and your account" green "Getting my things in order" "I make the database, your account and the first network settings."
for t in 1 2 3; do
  mkdir -p /etc/easyhotspot && touch /etc/easyhotspot/.firstboot
  keep_dns
  if bash /opt/easyhotspot/packaging/ova/ehs-appliance-firstboot.sh && [ -f /etc/easyhotspot/ehs.env ] \
     && systemctl is-active --quiet ehs-web; then
    ok=1; break
  fi
  warn "the first setup did not finish (try $t of 3) — trying again in 1 minute. Details: /var/log/easyhotspot-firstboot.log"
  show "Database and your account" amber "That did not finish" "I try again in a minute. This was try $t of 3."
  sleep 60
done
# the newest stable code and TapTap: the ISO carried the code of the day it was built; the box now reports to TapTap
# (it shows on the fleet at once) and installs the newest update the same way as later ones: a snapshot first, the
# self-test after, and back by itself if anything fails. Never fatal: the box works with the ISO's code too.
if [ "$ok" = 1 ]; then
  show "Newest update" green "Nearly there" "I am looking for the newest version of myself."
  cd /opt/easyhotspot && set -a && . /etc/easyhotspot/ehs.env && set +a
  say "reporting to TapTap…"
  timeout 120 runuser -u ehs -- venv/bin/python manage.py shell -c \
    "from apps.taptap import fleet; r = fleet.checkin(force=True); print('  TapTap check-in:', 'done' if r else r)" 2>&1 | tail -n 3
  say "looking for a newer EasyHotSpot (the box updates itself before it is handed over)…"
  if timeout 3600 /usr/local/bin/ehs update now --yes --wait; then say "EasyHotSpot is up to date"
  else warn "the update did not finish now — the box tries again by itself (System › Updates shows it)"; fi
  cd / || true
fi
# the driver of an NVIDIA graphics card. Never fatal; it works after a restart, which happens at the end
AGAIN=0
if [ "$ok" = 1 ] && [ -n "$CARD" ]; then
  show "Graphics card" green "A graphics card, how nice" "I am building its driver. This can take 10 minutes."
  timeout 3600 bash /opt/easyhotspot/packaging/ehs-gpu.sh; rc=$?
  if [ "$rc" = 10 ]; then AGAIN=1
  elif [ "$rc" != 0 ]; then warn "the graphics card's driver is not installed. The box works without it. Later: sudo bash /opt/easyhotspot/packaging/ehs-gpu.sh"; fi
fi
KEY="$(cd /opt/easyhotspot 2>/dev/null && set -a && . /etc/easyhotspot/ehs.env && set +a && runuser -u ehs -- venv/bin/python manage.py shell -c "from apps.core import gate; print('KEY=' + gate.state().get('code', ''))" 2>/dev/null | sed -n 's/^KEY=//p')"
WEB="http://$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}')/"
if [ "$ok" = 1 ]; then
  rm -f /etc/easyhotspot/.iso-firstboot
  systemctl disable ehs-iso-firstboot.service >/dev/null 2>&1 || true
  say "done. Web UI: $WEB  Its first page asks for this key: $KEY. The EasyHotSpot console comes up now."
  if [ "$AGAIN" = 1 ]; then show "Ready" done "I am ready" "Open $WEB and type this key: $KEY I restart once now, for the graphics card."
  else show "Ready" done "I am ready" "Open $WEB and type this key: $KEY"; fi
  say "Linux: ehsadmin / easyhotspot (SSH) · console shell: ehsconsole / easyhotspot — change both with passwd."
else
  warn "EasyHotSpot is installed but its first setup failed 3 times. It tries again at the next start."
  warn "Look: Alt+F2, login ehsadmin / easyhotspot, then: sudo tail -60 /var/log/easyhotspot-firstboot.log"
  show "Database and your account" red "I need help" "The first setup failed 3 times. I try again at the next start. To look: Alt+F2, sign in as ehsadmin, then: sudo tail -60 /var/log/easyhotspot-firstboot.log"
fi
if [ -e "$RUN/drawn" ]; then sleep 25; else sleep 5; fi       # time to read the address
[ -n "$PAINTER" ] && kill "$PAINTER" 2>/dev/null && wait "$PAINTER" 2>/dev/null
systemctl daemon-reload
# --no-block: getty@tty1 is ordered after this very service — waiting for it here would wait for ourselves (the
# screen stayed on "done" for ever)
if [ "$AGAIN" = 1 ]; then systemctl --no-block reboot
else systemctl restart --no-block getty@tty1.service >/dev/null 2>&1 || true; fi
exit 0
