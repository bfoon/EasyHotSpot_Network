#!/bin/bash
# EasyHotSpot dnsmasq guard — runs before every start of dnsmasq (systemd ExecStartPre) and by hand:
#
#   dnsmasq-guard.sh          fix what stops dnsmasq starting, quietly (the boot and every restart)
#   dnsmasq-guard.sh --show   say why dnsmasq does not run and what was fixed   (sudo ehs dns)
#
# A bad line in the generated file used to stop DHCP and DNS for the whole box (and fill the screen with
# "Failed to start dnsmasq.service" at boot). The guard tests the configuration first and turns off only the line
# dnsmasq refuses, so the rest keeps working; the next Apply writes the file again.
CONF=${EHS_DNSMASQ_CONF:-/etc/dnsmasq.d/easyhotspot.conf}
MAIN=${EHS_DNSMASQ_MAIN:-/etc/dnsmasq.conf}
LOG=${EHS_DNSMASQ_GUARD_LOG:-/var/log/easyhotspot/dnsmasq-guard.log}
SHOW=0; [ "$1" = "--show" ] && SHOW=1
mkdir -p "$(dirname "$LOG")" /var/lib/misc 2>/dev/null
say() { echo "$(date '+%F %T') $*" >> "$LOG"; [ $SHOW = 1 ] && echo "  • $*"; }

[ -f "$MAIN" ] || : > "$MAIN"
[ -n "$EHS_DNSMASQ_MAIN" ] || grep -q '^conf-dir=/etc/dnsmasq.d' "$MAIN" || echo "conf-dir=/etc/dnsmasq.d/,*.conf" >> "$MAIN"
[ -f "$CONF" ] || printf "# filled in by EasyHotSpot on first apply\nport=0\n" > "$CONF"

# 1. the DHCP event script must exist and be executable (dnsmasq refuses to start otherwise)
script=$(sed -n 's/^dhcp-script=//p' "$CONF" | head -n1)
if [ -n "$script" ]; then
  if [ -f "$script" ]; then
    [ -x "$script" ] || { chmod 755 "$script"; say "made $script executable"; }
  else
    sed -i 's|^dhcp-script=|# EHS guard: missing script — dhcp-script=|' "$CONF"; say "dhcp-script $script is missing: turned off"
  fi
fi

# 2. port 53 held by another program (systemd-resolved's stub, a second dnsmasq, bind…)
if command -v ss >/dev/null; then
  holder=$(ss -Hlnup 'sport = :53' 2>/dev/null | grep -v dnsmasq | grep -o 'users:(("[^"]*"' | head -n1 | cut -d'"' -f2)
  if [ "$holder" = "systemd-resolve" ] || [ "$holder" = "systemd-resolved" ]; then
    mkdir -p /etc/systemd/resolved.conf.d
    printf "[Resolve]\nDNSStubListener=no\n" > /etc/systemd/resolved.conf.d/90-easyhotspot.conf
    systemctl restart systemd-resolved 2>/dev/null
    say "systemd-resolved held port 53: its stub listener is now off"
  elif [ -n "$holder" ]; then
    say "port 53 is held by \"$holder\" — dnsmasq cannot answer DNS until it stops"
  fi
fi

# DHCP: another DHCP server on this box (isc-dhcp-server, kea, a second dnsmasq) stops ours
if command -v ss >/dev/null; then
  h67=$(ss -Hlnup 'sport = :67' 2>/dev/null | grep -v dnsmasq | grep -o 'users:(("[^"]*"' | head -n1 | cut -d'"' -f2)
  [ -n "$h67" ] && say "port 67 (DHCP) is held by \"$h67\" — stop it: sudo systemctl disable --now $h67"
fi

# 3. the configuration itself: turn off each line dnsmasq refuses (at most 10), keep the rest
for _ in 1 2 3 4 5 6 7 8 9 10; do
  out=$(dnsmasq --test -C "$MAIN" 2>&1) && { [ $SHOW = 1 ] && echo "  ✔ configuration accepted by dnsmasq"; break; }
  line=$(echo "$out" | sed -n 's/.* at line \([0-9][0-9]*\) of \(.*\)$/\1/p' | head -n1)
  file=$(echo "$out" | sed -n 's/.* at line [0-9][0-9]* of \(.*\)$/\1/p' | head -n1)
  missing=$(echo "$out" | sed -n 's/.*cannot read \([^:]*\).*/\1/p' | head -n1)
  if [ -n "$line" ] && [ -f "$file" ]; then
    bad=$(sed -n "${line}p" "$file")
    sed -i "${line}s|^|# EHS guard: refused by dnsmasq — |" "$file"
    say "turned off line $line of $file: $bad"
  elif [ -n "$missing" ]; then
    sed -i "s|^\(conf-file=$missing\)|# EHS guard: missing — \1|" "$CONF"
    say "turned off conf-file $missing (file missing)"
    grep -q "^conf-file=$missing" "$CONF" && break
  else
    say "dnsmasq refuses the configuration: $(echo "$out" | head -n2 | tr '\n' ' ')"
    break
  fi
done

if [ $SHOW = 1 ]; then
  echo
  echo "  dnsmasq: $(systemctl is-active dnsmasq 2>/dev/null)"
  echo "  last words of dnsmasq:"
  journalctl -u dnsmasq -b -n 8 --no-pager -o cat 2>/dev/null | sed 's/^/    /'
  echo "  guard log: $LOG"
fi
exit 0
