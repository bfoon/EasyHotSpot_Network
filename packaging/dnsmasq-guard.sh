#!/bin/bash
# EasyHotSpot dnsmasq guard — DHCP & DNS that can't stay down.
#
#   dnsmasq-guard.sh            before every start of dnsmasq (systemd ExecStartPre): fix what would stop it
#   dnsmasq-guard.sh --repair   the same, by the box's self-healing when dnsmasq hangs "activating" or keeps failing
#   dnsmasq-guard.sh --healthy  dnsmasq has run well for 2 minutes: remember this configuration as the last good one
#   dnsmasq-guard.sh --show     say why dnsmasq does not run, what was fixed, and at which step it is   (sudo ehs dns)
#
# Every failed start climbs one step, and a good run of 2 minutes brings it back to zero:
#   start 1-2   the usual fixes: a refused line turned off, the DHCP script, port 53/67 held by another program,
#               a dnsmasq left over from before (it holds the ports, the real one can't start)
#   start 3-4   the big blocklist (DNS filtering) left out — loading it is what makes a slow box hang "activating"
#   start 5-6   the last configuration that ran well is put back (the new one is kept as easyhotspot.conf.refused)
#   start 7+    safe mode: DNS only, no DHCP — the box answers names, the routers hand out addresses
# The next Apply writes the full configuration again; if it fails again, the steps start again.
CONF=${EHS_DNSMASQ_CONF:-/etc/dnsmasq.d/easyhotspot.conf}
MAIN=${EHS_DNSMASQ_MAIN:-/etc/dnsmasq.conf}
LOG=${EHS_DNSMASQ_GUARD_LOG:-/var/log/easyhotspot/dnsmasq-guard.log}
STATE=${EHS_DNSMASQ_STATE:-/var/lib/easyhotspot/dns}
MODE=start
case "$1" in --show) MODE=show ;; --repair) MODE=repair ;; --healthy) MODE=healthy ;; esac
SHOW=0; [ $MODE = show ] && SHOW=1
mkdir -p "$(dirname "$LOG")" "$STATE" /var/lib/misc 2>/dev/null
say() { echo "$(date '+%F %T') $*" >> "$LOG"; [ $SHOW = 1 ] && echo "  • $*"; NOTE="$*"; }
NOTE=""
fails=$(cat "$STATE/fails" 2>/dev/null); fails=${fails:-0}
case "$fails" in ''|*[!0-9]*) fails=0 ;; esac

status() {   # what the box's pages show under "DHCP & DNS"
  local state="$1" note="$2"
  printf '{"at": %s, "state": "%s", "fails": %s, "step": %s, "note": "%s"}\n' "$(date +%s)" "$state" "$fails" \
    "$(step)" "$(echo "$note" | tr -d '"\\' | tr '\n' ' ' | cut -c1-300)" > "$STATE/status.json.tmp" 2>/dev/null &&
    mv "$STATE/status.json.tmp" "$STATE/status.json"
}
step() { if [ "$fails" -ge 7 ]; then echo 4; elif [ "$fails" -ge 5 ]; then echo 3; elif [ "$fails" -ge 3 ]; then echo 2; else echo 1; fi; }

# ------------------------------------------------------------------ dnsmasq ran well: remember it
if [ $MODE = healthy ]; then
  [ -n "$EHS_DNSMASQ_TEST" ] || systemctl is-active --quiet dnsmasq || exit 0
  if grep -qE "^# EHS guard: (safe mode|fallback)" "$CONF" 2>/dev/null; then fallback=1
  else fallback=0; cp -f "$CONF" "$STATE/good.conf" 2>/dev/null; rm -f "$STATE/fallback_at"; fi
  off=$(grep -c "^# EHS guard:" "$CONF" 2>/dev/null)
  [ "$fails" != 0 ] && say "dnsmasq runs well again (after $fails failed start(s))"
  fails=0; echo 0 > "$STATE/fails"
  # running on a fallback (the last good file, or safe mode): the full configuration gets another chance every 6 hours
  now=$(date +%s); fb=$(cat "$STATE/fallback_at" 2>/dev/null); tried=$(cat "$STATE/retried_at" 2>/dev/null)
  if [ $fallback = 1 ] && [ -n "$fb" ] && [ -s "$CONF.refused" ] && [ $((now - fb)) -ge 3600 ] && [ $((now - ${tried:-0})) -ge 21600 ]; then
    cp -f "$CONF.refused" "$CONF"; echo "$now" > "$STATE/retried_at"; rm -f "$STATE/fallback_at" "$STATE/tested"
    say "trying the full configuration again (it ran on a fallback for $(( (now - fb) / 60 )) min)"
    status starting "trying the full configuration again"
    [ -n "$EHS_DNSMASQ_TEST" ] || systemctl --no-block restart dnsmasq
    exit 0
  fi
  if [ "${off:-0}" -gt 0 ]; then status ok "runs; $off line(s) left out by the guard until the next Apply (sudo ehs dns)"
  else status ok "runs"; fi
  exit 0
fi

[ -f "$MAIN" ] || : > "$MAIN"
[ -n "$EHS_DNSMASQ_MAIN" ] || grep -q '^conf-dir=/etc/dnsmasq.d' "$MAIN" || echo "conf-dir=/etc/dnsmasq.d/,*.conf" >> "$MAIN"
[ -f "$CONF" ] || printf "# filled in by EasyHotSpot on first apply\nport=0\n" > "$CONF"

# only real starts count (the self-healing's --repair fixes, it doesn't climb)
if [ $MODE = start ]; then fails=$((fails + 1)); echo "$fails" > "$STATE/fails"; fi

# ------------------------------------------------------------------ 1. the usual fixes
# a dnsmasq left over (started by hand, an old crash): it holds ports 53/67 and the real one can't start
if [ $MODE != show ] && [ -z "$EHS_DNSMASQ_TEST" ]; then
  main_pid=$(systemctl show -p MainPID --value dnsmasq 2>/dev/null)
  for pid in $(pgrep -x dnsmasq 2>/dev/null); do
    [ "$pid" = "$main_pid" ] && continue
    grep -q libvirt "/proc/$pid/cmdline" 2>/dev/null && continue
    kill "$pid" 2>/dev/null && say "stopped a dnsmasq left over from before (pid $pid) — it held the ports"
  done
fi

# the DHCP event script must exist and be executable (dnsmasq refuses to start otherwise)
script=$(sed -n 's/^dhcp-script=//p' "$CONF" | head -n1)
if [ -n "$script" ]; then
  if [ -f "$script" ]; then
    [ -x "$script" ] || { chmod 755 "$script"; say "made $script executable"; }
  else
    sed -i 's|^dhcp-script=|# EHS guard: missing script — dhcp-script=|' "$CONF"; say "dhcp-script $script is missing: turned off"
  fi
fi

# port 53 held by another program (systemd-resolved's stub, bind…). --no-block: waiting for another service from
# inside dnsmasq's own start can hang both (that is one way it sat "activating")
if command -v ss >/dev/null; then
  holder=$(ss -Hlnup 'sport = :53' 2>/dev/null | grep -v dnsmasq | grep -o 'users:(("[^"]*"' | head -n1 | cut -d'"' -f2)
  if [ "$holder" = "systemd-resolve" ] || [ "$holder" = "systemd-resolved" ]; then
    mkdir -p /etc/systemd/resolved.conf.d
    printf "[Resolve]\nDNSStubListener=no\n" > /etc/systemd/resolved.conf.d/90-easyhotspot.conf
    systemctl --no-block restart systemd-resolved 2>/dev/null
    say "systemd-resolved held port 53: its stub listener is now off"
  elif [ -n "$holder" ]; then
    say "port 53 is held by \"$holder\" — dnsmasq cannot answer DNS until it stops"
  fi
  h67=$(ss -Hlnup 'sport = :67' 2>/dev/null | grep -v dnsmasq | grep -o 'users:(("[^"]*"' | head -n1 | cut -d'"' -f2)
  [ -n "$h67" ] && say "port 67 (DHCP) is held by \"$h67\" — stop it: sudo systemctl disable --now $h67"
fi

# ------------------------------------------------------------------ 2-4. climbing the steps
# the full file as the box wrote it is kept once, before any step changes it — the 6-hourly retry puts it back
if [ $MODE != show ] && [ "$fails" -ge 3 ] && ! grep -qE "^# EHS guard: (blocklist|fallback|safe mode)" "$CONF"; then
  cp -f "$CONF" "$CONF.refused" 2>/dev/null
fi
if [ $MODE != show ] && [ "$fails" -ge 3 ]; then
  if grep -q '^conf-file=' "$CONF"; then
    sed -i 's|^conf-file=|# EHS guard: blocklist left out while dnsmasq could not start — conf-file=|' "$CONF"
    say "start $fails failed in a row: the DNS blocklist is left out (loading it can take minutes on a small box)"
  fi
fi
if [ $MODE != show ] && [ "$fails" -ge 5 ] && [ "$fails" -lt 7 ] && [ -s "$STATE/good.conf" ] && ! grep -q "^# EHS guard: fallback" "$CONF"; then
  { echo "# EHS guard: fallback — the last configuration that ran well, after $fails failed starts"
    grep -v "^# EHS guard: fallback" "$STATE/good.conf"; } > "$CONF"; date +%s > "$STATE/fallback_at"
  say "start $fails failed in a row: the last configuration that ran well is back (the new one: $CONF.refused)"
fi
if [ $MODE != show ] && [ "$fails" -ge 7 ] && ! grep -q "^# EHS guard: safe mode" "$CONF"; then
  servers=$(grep -hE '^server=[0-9.]+$' "$CONF.refused" "$CONF" 2>/dev/null | sort -u)
  { echo "# EHS guard: safe mode — DNS only, no DHCP, after $fails failed starts. The next Apply writes the full file."
    echo "port=53"; echo "bind-dynamic"; echo "no-resolv"; echo "cache-size=2000"
    if [ -n "$servers" ]; then echo "$servers"; else printf "server=1.1.1.1\nserver=8.8.8.8\n"; fi
  } > "$CONF"
  date +%s > "$STATE/fallback_at"
  say "start $fails failed in a row: safe mode — DNS only, no DHCP (the routers hand out addresses meanwhile)"
fi

# ------------------------------------------------------------------ the configuration itself
# tested once per version of the files (a big blocklist makes every test slow), and never longer than a minute
sig=$( { cat "$MAIN" "$CONF" 2>/dev/null; for f in $(sed -n 's/^conf-file=//p' "$CONF" "$MAIN" 2>/dev/null); do stat -c '%n %s %Y' "$f" 2>/dev/null; done; } | md5sum | cut -c1-32)
if [ "$(cat "$STATE/tested" 2>/dev/null)" = "$sig" ] && [ $SHOW = 0 ]; then
  :
else
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    out=$(timeout 60 dnsmasq --test -C "$MAIN" 2>&1); rc=$?
    if [ $rc = 0 ]; then echo "$sig" > "$STATE/tested"; [ $SHOW = 1 ] && echo "  ✔ configuration accepted by dnsmasq"; break; fi
    if [ $rc = 124 ]; then
      if grep -q '^conf-file=' "$CONF"; then
        sed -i 's|^conf-file=|# EHS guard: blocklist too slow to load — conf-file=|' "$CONF"
        say "dnsmasq needed over a minute just to read its files: the DNS blocklist is left out"
        continue
      fi
      say "dnsmasq needed over a minute to read its configuration"; break
    fi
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
fi

case $(step) in
  1) [ $MODE = show ] || status starting "${NOTE:-starting}" ;;
  2) status starting "step 2: without the DNS blocklist. ${NOTE}" ;;
  3) status starting "step 3: the last configuration that ran well. ${NOTE}" ;;
  4) status safe "safe mode: DNS only, no DHCP. ${NOTE}" ;;
esac

if [ $SHOW = 1 ]; then
  echo
  echo "  dnsmasq: $(systemctl is-active dnsmasq 2>/dev/null)  ·  failed starts in a row: $fails  ·  step $(step) of 4"
  [ -f "$STATE/good.conf" ] && echo "  last configuration that ran well: kept ($(date -r "$STATE/good.conf" '+%d %b %H:%M' 2>/dev/null))"
  n=$(grep -c "^# EHS guard:" "$CONF" 2>/dev/null); [ "${n:-0}" -gt 0 ] && echo "  left out by the guard: $n line(s) — the next Apply writes them again"
  echo "  last words of dnsmasq:"
  journalctl -u dnsmasq -b -n 8 --no-pager -o cat 2>/dev/null | sed 's/^/    /'
  echo "  guard log: $LOG"
fi
exit 0
