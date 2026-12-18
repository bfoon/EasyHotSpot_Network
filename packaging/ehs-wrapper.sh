#!/bin/sh
# /usr/local/bin/ehs — terminal management for EasyHotSpot
#
#   ehs packages [status|retry|skip PKG|unskip PKG|repos]   system packages: what failed, TapTap hotfixes
#   ehs netguard [status|log|restart|nm keep|nm off]         network & service self-repair; NetworkManager beside it
#   ehs desktop  [status|restore]                            the appliance takeover (desktop removed or back)
#   ehs dns      [restart|repair|full]                       why DHCP/DNS (dnsmasq) does not run; fix it
#   ehs refresh                                              finish a hand update (root)
#   ehs …                                                    everything else: the EasyHotSpot command line
PKGTOOL=/opt/easyhotspot/packaging/ehs-pkg.py
need_root() { [ "$(id -u)" = "0" ] || { echo "ehs $1 needs root (sudo ehs $*)"; exit 1; }; }
case "$1" in
  packages|pkg)
    shift
    case "${1:-status}" in
      status) exec /usr/bin/python3 -I "$PKGTOOL" status ;;
      retry)  need_root packages retry; exec /usr/bin/python3 -I "$PKGTOOL" install --retry-failed --run manual ;;
      repos)  need_root packages repos; exec /usr/bin/python3 -I "$PKGTOOL" repos --force ;;
      skip|unskip) need_root packages "$@"; exec /usr/bin/python3 -I "$PKGTOOL" "$1" "$2" ;;
      *) echo "ehs packages [status|retry|repos|skip PKG|unskip PKG]"; exit 2 ;;
    esac ;;
  netguard)
    case "${2:-status}" in
      status)  exec /usr/bin/python3 -I /opt/easyhotspot/packaging/ehs-netguard.py status ;;
      log)     exec journalctl -u ehs-netguard -n 80 --no-pager ;;
      restart) need_root netguard restart; exec systemctl restart ehs-netguard ;;
      nm)      [ -n "$3" ] && need_root netguard nm; exec /usr/bin/python3 -I /opt/easyhotspot/packaging/ehs-netguard.py nm "$3" ;;
      *) echo "ehs netguard [status|log|restart|nm [keep|off]]"; exit 2 ;;
    esac ;;
  dns|dnsmasq)
    need_root dns
    G=/opt/easyhotspot/packaging/dnsmasq-guard.sh; S=/var/lib/easyhotspot/dns; C=/etc/dnsmasq.d/easyhotspot.conf
    echo "EasyHotSpot DHCP/DNS (dnsmasq)"
    case "$2" in
      full)   # the full configuration back now (after the guard fell back to an older one or safe mode)
        if [ -s "$C.refused" ]; then cp -f "$C.refused" "$C"; echo 0 > "$S/fails"; rm -f "$S/fallback_at" "$S/tested"
             echo "  the full configuration is back"; else echo "  nothing to put back: dnsmasq runs on its full configuration"; fi ;;
      repair) /bin/bash "$G" --repair ;;
    esac
    /bin/bash "$G" --show
    if [ -n "$2" ] || ! systemctl is-active --quiet dnsmasq; then
      echo; echo "  starting dnsmasq…"
      systemctl reset-failed dnsmasq 2>/dev/null; systemctl restart --no-block dnsmasq
      for _ in 1 2 3 4 5 6 7 8 9 10; do sleep 2; systemctl is-active --quiet dnsmasq && break; done
      if systemctl is-active --quiet dnsmasq; then echo "  ✔ dnsmasq runs"; else
        echo "  ✘ dnsmasq doesn't run yet ($(systemctl is-active dnsmasq)) — the guard climbs a step at each start;"
        echo "    what dnsmasq said:"; journalctl -u dnsmasq -n 12 --no-pager -o cat | sed 's/^/    /'; fi
    fi
    exit 0 ;;
  desktop)
    case "${2:-status}" in
      status)  exec /bin/bash /opt/easyhotspot/packaging/ehs-takeover.sh status ;;
      restore) need_root desktop restore; exec /bin/bash /opt/easyhotspot/packaging/ehs-takeover.sh restore ;;
      remove)  need_root desktop remove; exec /bin/bash /opt/easyhotspot/packaging/ehs-takeover.sh prepare ;;
      *) echo "ehs desktop [status|remove|restore]"; exit 2 ;;
    esac ;;
esac
set -a; . /etc/easyhotspot/ehs.env; set +a
cd /opt/easyhotspot
# `ehs refresh` finishes a hand update (git pull / git am) as root: service files, packages, migrations,
# restart, self-test — the same steps as an update from the web page
if [ "$1" = "refresh" ]; then
  [ "$(id -u)" = "0" ] || { echo "ehs refresh must run as root (sudo ehs refresh)"; exit 1; }
  exec python3 /opt/easyhotspot/packaging/ehs-updater.py refresh
fi
if [ "$(id -u)" = "0" ]; then
  exec runuser -u ehs -- /opt/easyhotspot/venv/bin/python manage.py ehs "$@"
fi
exec /opt/easyhotspot/venv/bin/python manage.py ehs "$@"
