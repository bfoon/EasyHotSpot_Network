#!/usr/bin/env bash
# =============================================================================
#  EasyHotSpot installer — turns an Ubuntu 22.04/24.04 or Debian 12/13 box (physical or VM, desktop or server)
#  into a dedicated hotspot gateway / network appliance.
#
#    sudo ./install.sh                 # install everything now (asks before removing a desktop)
#    sudo ./install.sh --unattended    # same, no questions (a desktop is removed: the box becomes an appliance)
#    sudo ./install.sh --keep-desktop  # install, but leave the desktop / login screen alone
#    sudo ./install.sh --no-networkmanager  # NetworkManager off (only Net Guard's last rescue); default: it stays
#                                      # and runs every card EasyHotSpot has not been given
#    sudo ./install.sh --upgrade       # update code, keep data (backup first)
#    sudo ./install.sh --repair        # finish an install that stopped (what a TapTap hotfix runs): packages
#                                      # again, then every step that is not done yet
#    sudo ./install.sh --image         # OVA build: packages, code, configs only (no services running)
#    sudo ./install.sh --firstboot     # inside the new VM: database, secrets, admin, start services
#
#  Packages never stop the install one by one: packaging/ehs-pkg.py fixes what stops apt (half-finished dpkg,
#  installation-disc sources, missing components, a dead mirror, a clock in the past, a broken third-party
#  repository), tries other names, backports and recipes, and SKIPS what still fails — reported to TapTap after
#  the install, so TapTap can send a hotfix (a repository, a .deb, a recipe…) and the box installs it by itself.
#  Only when a package the box cannot run without fails does the install stop — and then a "lifeline" keeps
#  talking to TapTap until a hotfix lets it finish.
#
#  Environment: EHS_ADMIN_PASSWORD, EHS_PORTAL_HOST (default login.hotspot), EHS_CURRENCY (default GMD),
#               EHS_TAPTAP_URL (default https://taptapnetwork.com)
# =============================================================================
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
APP=/opt/easyhotspot
ETC=/etc/easyhotspot
VAR=/var/lib/easyhotspot
LOG=/var/log/easyhotspot
MODE=interactive
KEEP_DESKTOP=0
REPAIR=0
NM_POLICY=""
for a in "$@"; do case "$a" in
  --unattended) MODE=unattended;; --upgrade) MODE=upgrade;; --image) MODE=image;; --firstboot) MODE=firstboot;;
  --repair) MODE=repair;; --keep-desktop) KEEP_DESKTOP=1;; --no-networkmanager) NM_POLICY=off;;
esac; done

g() { printf "\033[32m==>\033[0m %s\n" "$*"; }
w() { printf "\033[33m!!\033[0m %s\n" "$*"; }
die() { printf "\033[31mERROR:\033[0m %s\n" "$*"; exit 1; }
[ "$(id -u)" = 0 ] || die "run as root (sudo ./install.sh)"
. /etc/os-release
case "$ID ${ID_LIKE:-}" in *debian*|*ubuntu*) ;; *) die "Ubuntu or Debian required (found $ID)";; esac
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a NEEDRESTART_SUSPEND=1
mkdir -p "$LOG" "$VAR" "$ETC"
PKG="$APP/packaging/ehs-pkg.py"

django() { (set -a; . "$ETC/ehs.env"; set +a; cd "$APP"; runuser -u ehs -- "$APP/venv/bin/python" manage.py "$@"); }

# ------------------------------------------------------------------ phases
preflight() {
  # Before anything: a dpkg another run left half-way, sources that point at the installation disc, and the one
  # program the package engine needs (python3) — with nothing but bash.
  g "Getting the package manager ready"
  dpkg --force-confdef --force-confold --configure -a >/dev/null 2>&1 || true
  if [ -f /etc/apt/sources.list ] && grep -qE '^\s*deb(-src)?\s+(\[[^]]*\]\s+)?cdrom:' /etc/apt/sources.list; then
    sed -i -E 's/^(\s*deb(-src)?\s+(\[[^]]*\]\s+)?cdrom:.*)$/# \1   # off: EasyHotSpot (installation disc)/' /etc/apt/sources.list
  fi
  if ! command -v python3 >/dev/null 2>&1; then
    apt-get update -q -o DPkg::Lock::Timeout=600 || true
    apt-get install -y -q --no-install-recommends -o DPkg::Lock::Timeout=600 python3 \
      || die "python3 could not be installed — check the internet connection and /etc/apt/sources.list, then run again"
  fi
}

stage_code() {
  # the code goes to /opt first: a hotfix, the lifeline and `install.sh --repair` all run from there
  mkdir -p "$APP"
  if [ "$SRC" != "$APP" ]; then
    if command -v rsync >/dev/null 2>&1; then
      rsync -a --exclude var --exclude '.git' --exclude '__pycache__' --exclude '*.pyc' --exclude venv \
        --exclude RELEASE.json "$SRC"/ "$APP"/
    else
      (cd "$SRC" && tar --exclude=.git --exclude=venv --exclude=__pycache__ --exclude=var --exclude=RELEASE.json -cf - .) \
        | (cd "$APP" && tar -xf -)
    fi
  fi
  # every script runnable, whatever the checkout did to its mode (a zip, Windows, git without +x)
  find "$APP" -path "$APP/venv" -prune -o -type f \( -name '*.sh' -o -path "$APP/packaging/*.py" \) \
    -exec chmod 0755 {} + 2>/dev/null || true
  # TapTap's hotfix key, when this release ships one (else the first check-in pins the one TapTap names)
  if [ -s "$APP/packaging/taptap-hotfix.pub" ]; then
    python3 -I "$PKG" pin "$(tr -d '[:space:]' < "$APP/packaging/taptap-hotfix.pub")" >/dev/null || true
  fi
}

install_packages() {
  g "Installing system packages (one that will not install is skipped and reported to TapTap)"
  local rc=0
  EHS_TAPTAP_URL="${EHS_TAPTAP_URL:-}" python3 -I "$PKG" install --run "install.sh:$MODE" || rc=$?
  if [ "$rc" = 20 ]; then
    python3 -I "$PKG" status || true
    python3 -I "$PKG" lifeline-on || true
    python3 -I "$PKG" lifeline --once >/dev/null 2>&1 || true
    cat <<STOP

  ┌──────────────────────────────────────────────────────────────┐
  │  EasyHotSpot could not install a package it cannot run       │
  │  without (listed above).                                     │
  └──────────────────────────────────────────────────────────────┘
   TapTap has been told, with the reason. A lifeline checks with TapTap
   every 5 minutes: when support (or TapTap's playbook) sends a fix — a
   repository, a package, a mirror — this box applies it and finishes the
   install by itself (install.sh --repair). Nothing for you to do.

   See it yourself:   sudo python3 $PKG status
   Try again now:     sudo bash $APP/install.sh --repair

STOP
    exit 3
  fi
  [ "$rc" = 10 ] && w "some optional packages were skipped — TapTap gets the list; the modules that need them say so"
  return 0
}

stamp_release() {
  # Which commit is installed — the automatic updater compares it with the repository.
  local sha="${EHS_RELEASE_SHA:-}" repo="${EHS_RELEASE_REPO:-}"
  if [ -z "$sha" ] && command -v git >/dev/null && git -C "$SRC" rev-parse HEAD >/dev/null 2>&1; then
    sha="$(git -C "$SRC" rev-parse HEAD)"
    repo="$(git -C "$SRC" config --get remote.origin.url | sed -E 's#(\.git)?$##; s#^.*github\.com[:/]##')"
  fi
  if [ -n "$sha" ]; then
    printf '{"sha": "%s", "repo": "%s", "installed_at": "%s", "trigger": "install.sh"}\n' \
      "$sha" "$repo" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$APP/RELEASE.json"
    chmod 0644 "$APP/RELEASE.json"
  fi
}

sync_code() {
  g "Installing application to $APP"
  mkdir -p "$APP"
  if [ "$SRC" != "$APP" ]; then
    rsync -a --delete --exclude var --exclude '.git' --exclude '__pycache__' --exclude '*.pyc' --exclude venv \
      --exclude RELEASE.json "$SRC"/ "$APP"/
  fi
  stamp_release
  [ -x "$APP/venv/bin/python" ] || python3 -m venv "$APP/venv"
  "$APP/venv/bin/pip" install -q --upgrade pip wheel
  "$APP/venv/bin/pip" install -q -r "$APP/requirements.txt"
  install -m 0755 "$APP/packaging/ehs-wrapper.sh" /usr/local/bin/ehs
  print_server_files
  # EasyHotSpot Lab simulator (the same code also runs on any Linux machine: ehs-sim --help)
  printf '#!/bin/sh\nPYTHONPATH=%s/simulator exec %s/venv/bin/python -m ehs_sim "$@"\n' "$APP" "$APP" > /usr/local/bin/ehs-sim
  chmod 0755 /usr/local/bin/ehs-sim
  chown -R root:root "$APP"
  # every script runnable, whatever the checkout did to its mode (a zip, Windows, git without +x)
  find "$APP" -path "$APP/venv" -prune -o -type f \( -name '*.sh' -o -path "$APP/packaging/*.py" \) \
    -exec chmod 0755 {} + 2>/dev/null || true
}

create_users() {
  id ehs >/dev/null 2>&1 || useradd --system --home "$VAR" --shell /usr/sbin/nologin ehs
  # pipelines run their steps as this user: no home, no shell, no access to the box's settings
  id ehs-ci >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin --gid ehs ehs-ci
  # the console's shell exists before its user is made (useradd warns about a missing shell otherwise)
  [ -x /usr/local/sbin/ehs-console ] || printf '#!/bin/sh\nexec /usr/local/bin/ehs menu\n' | install -m 0755 /dev/stdin /usr/local/sbin/ehs-console
  grep -q /usr/local/sbin/ehs-console /etc/shells 2>/dev/null || echo /usr/local/sbin/ehs-console >> /etc/shells
  id ehsconsole >/dev/null 2>&1 || useradd --create-home --shell /usr/local/sbin/ehs-console --groups ehs ehsconsole
  console_password
  mkdir -p "$ETC/tls" "$VAR"/{static,media,backups} "$LOG" /usr/share/easyhotspot /etc/wireguard
  chown -R ehs:ehs "$VAR" "$LOG"
  # nginx (www-data) serves static/ and media/ straight from disk; everything else stays private
  chmod 0711 "$VAR"; chmod 0755 "$VAR/static" "$VAR/media"; chmod 0700 "$VAR/backups"
  # the package report is the engine's (root), the web app reads it for the TapTap check-in
  [ -f "$VAR/pkg-report.json" ] && { chown root:ehs "$VAR/pkg-report.json"; chmod 0644 "$VAR/pkg-report.json"; }
  shield_dirs
  [ -f /usr/share/ieee-data/oui.txt ] && ln -sf /usr/share/ieee-data/oui.txt /usr/share/easyhotspot/oui.txt || true
}

console_password() {
  # The console's Shell runs as ehsconsole. It had no password, so `sudo` there could never work. It gets one only
  # when it has none (a password someone set stays): EHS_SHELL_PASSWORD, or "easyhotspot" — change it with `passwd`.
  # Reaching the Shell needs the console PIN or an admin login first; tty1's autologin does not use the password.
  local st
  st="$(passwd -S ehsconsole 2>/dev/null | awk '{print $2}')"
  if [ "$st" = "L" ] || [ "$st" = "NP" ]; then
    echo "ehsconsole:${EHS_SHELL_PASSWORD:-easyhotspot}" | chpasswd
    w "console shell user ehsconsole: password ${EHS_SHELL_PASSWORD:+(EHS_SHELL_PASSWORD)}${EHS_SHELL_PASSWORD:-easyhotspot} — change it: passwd"
  fi
  getent group sudo >/dev/null && usermod -a -G sudo ehsconsole || true
  getent group video >/dev/null && usermod -a -G video ehsconsole || true   # the console draws on the monitor
}

shield_dirs() {
  # EasyHotSpot Shield: Suricata runs as root with group ehs (logs readable by the collector)
  getent group systemd-journal >/dev/null && usermod -a -G systemd-journal ehs || true
  getent group video >/dev/null && usermod -a -G video ehs || true          # CCTV: USB cameras on the box
  mkdir -p "$LOG/suricata" "$VAR/suricata/rules" "$ETC/suricata"
  chown root:ehs "$LOG/suricata"; chmod 2750 "$LOG/suricata"
  chown -R root:root "$VAR/suricata"; chmod 0755 "$VAR/suricata" "$VAR/suricata/rules"
  # the distribution's own suricata unit would sniff eth0 with its default config: EasyHotSpot runs its own
  systemctl disable --now suricata >/dev/null 2>&1 || true
  systemctl mask suricata >/dev/null 2>&1 || true
  cat > /etc/logrotate.d/easyhotspot-shield <<'ROT'
/var/log/easyhotspot/suricata/*.json /var/log/easyhotspot/suricata/*.log {
    daily
    rotate 4
    maxsize 200M
    compress
    delaycompress
    missingok
    notifempty
    create 0640 root ehs
    sharedscripts
    postrotate
        systemctl kill -s HUP ehs-suricata.service >/dev/null 2>&1 || true
    endscript
}
ROT
}

write_system_config() {
  g "Tuning the kernel for routing"
  cat > /etc/sysctl.d/90-easyhotspot.conf <<'SYS'
net.ipv4.ip_forward = 1
net.ipv4.conf.all.rp_filter = 2
net.ipv4.conf.default.rp_filter = 2
net.netfilter.nf_conntrack_max = 262144
net.core.default_qdisc = fq_codel
net.ipv4.tcp_congestion_control = bbr
net.ipv4.neigh.default.gc_thresh1 = 4096
net.ipv4.neigh.default.gc_thresh2 = 8192
net.ipv4.neigh.default.gc_thresh3 = 16384
SYS
  printf "ifb\nsch_cake\nsch_htb\nsch_fq_codel\nnf_conntrack\ntcp_bbr\nwireguard\nnfnetlink_queue\nnft_queue\n" > /etc/modules-load.d/easyhotspot.conf

  # dnsmasq reads only our generated file; leases live where dnsmasq may write them
  mkdir -p /etc/dnsmasq.d /var/lib/misc
  grep -q '^conf-dir=/etc/dnsmasq.d' /etc/dnsmasq.conf 2>/dev/null || echo "conf-dir=/etc/dnsmasq.d/,*.conf" >> /etc/dnsmasq.conf
  [ -f /etc/dnsmasq.d/easyhotspot.conf ] || printf "# filled in by EasyHotSpot on first apply\nport=0\n" > /etc/dnsmasq.d/easyhotspot.conf
  # dnsmasq that can't stay down: the guard before every start, in the foreground, always restarted (sudo ehs dns)
  mkdir -p /etc/systemd/system/dnsmasq.service.d /var/lib/easyhotspot/dns
  cp "$SRC/packaging/systemd/dnsmasq-easyhotspot.conf" /etc/systemd/system/dnsmasq.service.d/95-easyhotspot.conf
  rm -f /etc/systemd/system/dnsmasq.service.d/80-easyhotspot-guard.conf
  touch /var/lib/misc/easyhotspot.leases; chmod 0644 /var/lib/misc/easyhotspot.leases

  g "Configuring web server"
  PORTAL_HOST="${EHS_PORTAL_HOST:-login.hotspot}"
  sed "s/__PORTAL_HOST__/$PORTAL_HOST/" "$APP/packaging/nginx/easyhotspot.conf" > /etc/nginx/sites-available/easyhotspot.conf
  ln -sf /etc/nginx/sites-available/easyhotspot.conf /etc/nginx/sites-enabled/easyhotspot.conf
  rm -f /etc/nginx/sites-enabled/default

  g "Installing services"
  install -m 0644 "$APP"/packaging/systemd/ehs-*.service /etc/systemd/system/
  install -m 0755 /dev/stdin /usr/local/sbin/ehs-console <<'CON'
#!/bin/sh
exec /usr/local/bin/ehs menu
CON
  grep -q /usr/local/sbin/ehs-console /etc/shells || echo /usr/local/sbin/ehs-console >> /etc/shells
  [ -d /home/ehsconsole ] && touch /home/ehsconsole/.hushlogin        # no Linux greeting before the picture
  # the front screen of the Box Pro starts by itself when it is in the box
  mkdir -p /etc/udev/rules.d && install -m 0644 "$APP"/packaging/udev/71-ehs-screen.rules /etc/udev/rules.d/
  udevadm control --reload-rules >/dev/null 2>&1 || true
  mkdir -p /etc/systemd/system/getty@tty1.service.d
  install -m 0644 "$APP/packaging/console/getty-override.conf" /etc/systemd/system/getty@tty1.service.d/override.conf
  cat > /etc/sudoers.d/easyhotspot <<'SUDO'
ehsconsole ALL=(root) NOPASSWD: /usr/bin/systemctl reboot, /usr/bin/systemctl poweroff
SUDO
  chmod 0440 /etc/sudoers.d/easyhotspot
  # nginx/ssh wait for their per-box TLS certificate / host keys (made on first boot of an imported OVA)
  mkdir -p /etc/systemd/system/nginx.service.d /etc/systemd/system/ssh.service.d
  printf "[Unit]\nConditionPathExists=/etc/easyhotspot/tls/cert.pem\n" > /etc/systemd/system/nginx.service.d/easyhotspot.conf
  printf "[Unit]\nConditionPathExists=/etc/ssh/ssh_host_ed25519_key\n" > /etc/systemd/system/ssh.service.d/easyhotspot.conf
  network_handover
}

network_handover() {
  # Two network managers share the box. EasyHotSpot's systemd-networkd runs every card EasyHotSpot sets up (WANs,
  # LANs, the hotspot bridge and its ports); NetworkManager — where it is installed — keeps running everything else:
  # the Wi-Fi or cable the box came online with, a USB modem, a card plugged in later. It is told to leave
  # EasyHotSpot's cards alone (/etc/NetworkManager/conf.d/90-easyhotspot.conf, kept up to date by Net Guard, which
  # also starts NetworkManager again whenever it stops). `--no-networkmanager` keeps it off instead: then the uplink
  # it was giving is copied for systemd-networkd first (Wi-Fi name and key, a fixed address).
  local policy="${NM_POLICY:-}"
  [ -z "$policy" ] && [ -f "$ETC/networkmanager" ] && policy="$(cat "$ETC/networkmanager")"
  if [ -z "$policy" ]; then
    if systemctl list-unit-files NetworkManager.service 2>/dev/null | grep "^NetworkManager" >/dev/null; then
      policy=keep; else policy=off; fi
  fi
  echo "$policy" > "$ETC/networkmanager"
  systemctl mask systemd-networkd-wait-online.service >/dev/null 2>&1 || true
  systemctl unmask systemd-networkd systemd-networkd.socket >/dev/null 2>&1 || true
  systemctl enable systemd-networkd >/dev/null 2>&1 || true
  systemctl enable systemd-resolved >/dev/null 2>&1 || true
  if [ "$policy" = keep ]; then
    g "NetworkManager stays: it runs your uplink and other cards, EasyHotSpot runs the cards you give it in Setup"
    python3 -I "$APP/packaging/ehs-netguard.py" nm-conf >/dev/null || w "could not write NetworkManager's share"
    systemctl unmask NetworkManager >/dev/null 2>&1 || true
    systemctl enable NetworkManager >/dev/null 2>&1 || true
    systemctl disable NetworkManager-wait-online >/dev/null 2>&1 || true      # boot never waits for links
  else
    if systemctl is-active --quiet NetworkManager; then
      g "Handing the network from NetworkManager to systemd-networkd (--no-networkmanager)"
      python3 -I "$APP/packaging/ehs-netguard.py" migrate-nm || w "could not copy NetworkManager's uplink"
    fi
    systemctl disable NetworkManager NetworkManager-wait-online >/dev/null 2>&1 || true
  fi
  # netplan writing systemd-networkd files (Ubuntu server) would fight EasyHotSpot's own: off. Netplan that only
  # feeds NetworkManager (Ubuntu desktop) stays — NetworkManager needs it.
  if [ -d /etc/netplan ] && ls /etc/netplan/*.yaml >/dev/null 2>&1; then
    if [ "$policy" = keep ] && grep -qs "renderer: *NetworkManager" /etc/netplan/*.yaml \
         && ! grep -qs "renderer: *networkd" /etc/netplan/*.yaml; then
      g "netplan feeds NetworkManager only: left as it is"
    else
      mkdir -p "$VAR/netplan-before" && cp -a /etc/netplan/*.yaml "$VAR/netplan-before/" 2>/dev/null || true
      for f in /etc/netplan/*.yaml; do mv -f "$f" "$f.ehs-off"; done
      g "netplan off (its files kept in $VAR/netplan-before)"
    fi
  fi
  # cloud images: cloud-init would write its own network files again at every boot
  if [ -d /etc/cloud/cloud.cfg.d ]; then
    printf "# EasyHotSpot: the box's network is systemd-networkd's (EasyHotSpot writes it)\nnetwork: {config: disabled}\n" \
      > /etc/cloud/cloud.cfg.d/99-easyhotspot-network.cfg
  fi
  systemctl daemon-reload || true
  systemctl enable ehs-netguard >/dev/null 2>&1 || true
}

start_netguard() {
  # with NetworkManager kept (the default) Net Guard never pulls it from under this session: start it now
  if [ "$(cat "$ETC/networkmanager" 2>/dev/null)" != off ] || ! systemctl is-active --quiet NetworkManager; then
    systemctl restart ehs-netguard >/dev/null 2>&1 || true
  else
    g "Net Guard starts with the next boot (NetworkManager still carries this session)"
  fi
}

appliance_takeover() {
  [ "$KEEP_DESKTOP" = 1 ] && { echo desktop > "$ETC/appliance"; g "Desktop left as it is (--keep-desktop)"; return 0; }
  if [ -s "$VAR/takeover/state" ]; then              # decided before (done, waiting for a restart, or put back)
    g "Appliance takeover: $(cat "$VAR/takeover/state")"
    return 0
  fi
  local dm=""
  for d in gdm3 gdm lightdm sddm lxdm xdm slim nodm; do
    systemctl list-unit-files "$d.service" 2>/dev/null | grep "^$d" >/dev/null && { dm="$d"; break; }
  done
  local desk
  desk="$(dpkg-query -W -f='${Package} ${Status}\n' 2>/dev/null | awk '$4=="installed"{print $1}' \
          | grep -cE '^(task-.*desktop|gnome-shell|plasma-workspace|xfce4-session|lxde-core|lxqt-core|cinnamon|mate-session-manager|xserver-xorg-core|xwayland|ubuntu-desktop.*)$' || true)"
  if [ -z "$dm" ] && [ "${desk:-0}" = 0 ]; then
    # no desktop: still a console-only appliance (one console, never sleeps, quiet boot)
    bash "$APP/packaging/ehs-takeover.sh" prepare
    return 0
  fi
  if [ "$MODE" = interactive ] && [ -t 0 ]; then
    cat <<ASK

  This computer has a desktop${dm:+ (login screen: $dm)}. EasyHotSpot works best as a dedicated box:
  the desktop is removed, the screen shows only the EasyHotSpot console, the box never sleeps.
  (The list of what is removed is kept:  ehs desktop restore  puts it back.)

ASK
    read -r -p "  Turn this computer into a dedicated EasyHotSpot box? [Y/n] " ans
    case "${ans:-y}" in [nN]*) echo desktop > "$ETC/appliance"; g "Desktop kept (sudo ehs desktop remove, later)"; return 0;; esac
  fi
  bash "$APP/packaging/ehs-takeover.sh" prepare
}

print_server_files() {
  # Print server: the release-enforcing CUPS backend (root-only so CUPS runs it as root), its token
  # directory and the upload area for web / phone printing.  CUPS itself starts only when the Printing
  # module is turned on (then Apply).
  if [ -d /usr/lib/cups/backend ]; then
    install -m 0700 -o root -g root "$APP/packaging/cups/ehs-backend" /usr/lib/cups/backend/ehs
  fi
  install -d -m 0700 /var/spool/ehs-print/release
  install -d -m 0750 -o ehs -g ehs "$VAR/print-uploads" 2>/dev/null || install -d -m 0750 "$VAR/print-uploads"
}

cctv_engine() {
  # CCTV streaming engine (go2rtc, one static program from its GitHub release). Optional: without it the recorder
  # talks to the cameras directly and live view falls back to pictures. Never fatal (an offline box still installs).
  local ver=1.9.15 arch dst=/usr/local/lib/easyhotspot/go2rtc
  [ -x "$dst" ] && return 0
  case "$(uname -m)" in x86_64) arch=amd64;; aarch64) arch=arm64;; armv7l) arch=arm;; *) return 0;; esac
  mkdir -p /usr/local/lib/easyhotspot
  if curl -fsSL --max-time 300 -o "$dst.download" "https://github.com/AlexxIT/go2rtc/releases/download/v$ver/go2rtc_linux_$arch"; then
    chmod 0755 "$dst.download" && "$dst.download" -version >/dev/null 2>&1 && mv -f "$dst.download" "$dst" \
      && g "CCTV streaming engine go2rtc $ver installed" || { rm -f "$dst.download"; w "go2rtc did not run here"; }
  else
    rm -f "$dst.download"; w "CCTV streaming engine not downloaded (offline?) — CCTV › Settings can install it later"
  fi
}

enable_services() {
  systemctl daemon-reload || true
  systemctl enable postgresql redis-server lldpd chrony nginx dnsmasq ssh >/dev/null 2>&1 || true
  systemctl enable ehs-agent ehs-web ehs-worker ehs-worker-fast ehs-beat ehs-rosapi ehs-secd ehs-ai-worker >/dev/null 2>&1 || true
  systemctl enable ehs-update-verify ehs-netguard ehs-discover >/dev/null 2>&1 || true
  # CCTV recorder: off until the CCTV module is switched on (Apply then starts it)
  [ -f "$ETC/cctv-enabled" ] || systemctl disable --now ehs-nvr >/dev/null 2>&1 || true
  # print server is off until the Printing module is switched on (Apply then starts it)
  if ! [ -f "$ETC/print-enabled" ]; then
    for u in cups.path cups.socket cups cups-browsed ehs-printd; do systemctl disable --now "$u" >/dev/null 2>&1 || true; done
  fi
  # the call server is off until EHS Talk is switched on (Apply then starts it)
  [ -f "$ETC/talk-enabled" ] || systemctl disable --now asterisk >/dev/null 2>&1 || true
}

keep_uplink_alive() {
  # NetworkManager kept: it keeps the uplink itself — a networkd file for the same card would make them fight
  [ "$(cat "$ETC/networkmanager" 2>/dev/null)" = keep ] && return 0
  UPLINK="$(ip -4 route show default 2>/dev/null | awk '{print $5; exit}')"
  if [ -n "$UPLINK" ] && [ ! -f /etc/systemd/network/10-ehs-bootstrap.network ]; then
    g "Keeping $UPLINK online during handover (DHCP bootstrap)"
    printf "[Match]\nName=%s\n\n[Network]\nDHCP=ipv4\n" "$UPLINK" > /etc/systemd/network/10-ehs-bootstrap.network
  fi
}

runtime_setup() {
  systemctl start postgresql redis-server
  if [ ! -f "$ETC/ehs.env" ]; then
    g "Creating database"
    DBPASS="$(openssl rand -hex 16)"
    runuser -u postgres -- psql -qtc "SELECT 1 FROM pg_roles WHERE rolname='ehs'" | grep -q 1 || \
      runuser -u postgres -- psql -qc "CREATE ROLE ehs LOGIN PASSWORD '$DBPASS'"
    runuser -u postgres -- psql -qc "ALTER ROLE ehs PASSWORD '$DBPASS'"
    runuser -u postgres -- psql -qtc "SELECT 1 FROM pg_database WHERE datname='easyhotspot'" | grep -q 1 || \
      runuser -u postgres -- createdb -O ehs easyhotspot
    mkdir -p "$ETC"
    cat > "$ETC/ehs.env" <<ENV
EHS_SECRET_KEY=$(openssl rand -hex 32)
EHS_DEBUG=0
EHS_ALLOWED_HOSTS=*
EHS_DATABASE_URL=postgres://ehs:$DBPASS@127.0.0.1:5432/easyhotspot
EHS_REDIS_URL=redis://127.0.0.1:6379/0
EHS_AGENT_SOCKET=/run/easyhotspot/agent.sock
EHS_DATA_DIR=$VAR
EHS_CONFIG_DIR=$ETC
EHS_STATIC_ROOT=$VAR/static
EHS_MEDIA_ROOT=$VAR/media
EHS_DRY_RUN=0
EHS_CURRENCY=${EHS_CURRENCY:-GMD}
EHS_TIME_ZONE=$(timedatectl show -p Timezone --value 2>/dev/null || echo UTC)
ENV
  fi
  chown root:ehs "$ETC" "$ETC/ehs.env"; chmod 0750 "$ETC"; chmod 0640 "$ETC/ehs.env"

  g "Migrating database"
  django migrate --noinput
  django collectstatic --noinput -v0
  chmod -R a+rX "$VAR/static" "$VAR/media"

  ADMIN_PW="${EHS_ADMIN_PASSWORD:-$(openssl rand -base64 12 | tr -d '/+=' | cut -c1-12)}"
  if ! django shell -c "from django.contrib.auth import get_user_model as g; import sys; sys.exit(0 if g().objects.filter(username='admin').exists() else 1)"; then
    django shell -c "from django.contrib.auth import get_user_model as g; g().objects.create_superuser('admin','', '$ADMIN_PW')"
    echo "$ADMIN_PW" > "$ETC/initial-admin-password"; chmod 0600 "$ETC/initial-admin-password"
    # a new box: its first page is the setup gate, opened with a key that only this screen shows (EHS_SETUP_GATE=0: none)
    [ "${EHS_SETUP_GATE:-1}" = 0 ] || django ehs gate open >/dev/null || w "the setup gate did not open — sign in as admin instead"
  else
    ADMIN_PW="(unchanged)"
  fi

  if [ ! -f "$ETC/tls/cert.pem" ]; then
    openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=easyhotspot" \
      -keyout "$ETC/tls/key.pem" -out "$ETC/tls/cert.pem" 2>/dev/null
    chmod 0600 "$ETC/tls/key.pem"
  fi
  for m in ifb sch_cake sch_htb nf_conntrack tcp_bbr wireguard nfnetlink_queue; do modprobe "$m" 2>/dev/null || true; done
  sysctl -q --system || true
  enable_services
  systemctl restart ehs-agent
  systemctl restart ehs-web ehs-worker ehs-worker-fast ehs-beat ehs-rosapi ehs-secd ehs-ai-worker
  systemctl restart dnsmasq || w "dnsmasq will start after the first apply"
  nginx -t -q && systemctl reload-or-restart nginx
}

report_to_taptap() {
  # The install is done: the box's own check-in carries the package report (and any skipped package) to TapTap now,
  # instead of in 10 minutes. The lifeline (if an earlier run needed it) hands over to the check-in.
  python3 -I "$PKG" lifeline-off >/dev/null 2>&1 || true
  chown root:ehs "$VAR/pkg-report.json" 2>/dev/null && chmod 0644 "$VAR/pkg-report.json" 2>/dev/null || true
  django shell -c "from apps.taptap.fleet import checkin; checkin(force=True, timeout=15)" >/dev/null 2>&1 \
    && g "TapTap has the install report" || w "TapTap not reachable now — the report goes with the next check-in"
}

summary() {
  UPLINK="$(ip -4 route show default 2>/dev/null | awk '{print $5; exit}')"
  IP="$(ip -4 addr show "$UPLINK" 2>/dev/null | awk '/inet /{print $2}' | cut -d/ -f1 | head -1)"
  local skipped key
  key="$(django shell -c "from apps.core import gate; print('KEY=' + (gate.state().get('code', '') if gate.is_open() else ''))" 2>/dev/null | sed -n 's/^KEY=//p')"
  skipped="$(python3 -I -c "import json;r=json.load(open('$VAR/pkg-report.json'));print(', '.join(r.get('failed',[])+[p+' (building)' for p in r.get('building',[])]))" 2>/dev/null || true)"
  cat <<DONE

  ┌──────────────────────────────────────────────────────────────┐
  │  EasyHotSpot is installed                                    │
  └──────────────────────────────────────────────────────────────┘
   Web UI      http://${IP:-<this-box>}/        (and https://)
$(if [ -n "$key" ]; then printf '   Key         %s        type it on the first page: you choose what the box is for,\n               and your own name and password.  (Again later: sudo ehs gate)' "$key"
  else printf '   Username    admin\n   Password    %s' "$ADMIN_PW"; fi)
   Terminal    ehs status · ehs setup · ehs menu · ehs packages · ehs netguard

   On a Windows or Linux computer the EHS Connect app finds this box by itself.
DONE
  [ -n "$skipped" ] && printf "   Skipped     %s\n               TapTap has the list and can send a fix; the box retries by itself.\n" "$skipped"
  if [ -f "$ETC/.takeover-pending" ]; then
    printf "\n   \033[1mRestart the box\033[0m to finish: the desktop goes and the screen shows the EasyHotSpot console.\n"
    if [ "$MODE" = interactive ] && [ -t 0 ]; then
      read -r -p "   Restart now? [Y/n] " ans
      case "${ans:-y}" in [nN]*) ;; *) systemctl reboot;; esac
    elif [ "$MODE" = unattended ] && [ "$REPAIR" = 0 ]; then
      shutdown -r +1 "EasyHotSpot: restarting in 1 minute to finish turning this computer into an appliance" || true
    fi
  fi
  echo
}

full_install() {
  preflight; stage_code; install_packages; create_users; sync_code; write_system_config; appliance_takeover
  cctv_engine; keep_uplink_alive; runtime_setup; start_netguard; report_to_taptap; summary
}

# --------------------------------------------------------------------- run
case "$MODE" in
  upgrade)
    [ -f "$ETC/ehs.env" ] || die "not installed yet"
    ehs backup create || w "pre-upgrade backup failed"
    sync_code
    install -m 0644 "$APP"/packaging/systemd/ehs-*.service /etc/systemd/system/ && systemctl daemon-reload
    systemctl enable ehs-update-verify ehs-netguard >/dev/null 2>&1 || true
    django migrate --noinput
    django collectstatic --noinput -v0
    chmod 0711 "$VAR"; chmod -R a+rX "$VAR/static" "$VAR/media"
    python3 -I "$PKG" install --run "install.sh:upgrade" || true
    print_server_files
    shield_dirs
    cctv_engine
    systemctl enable ehs-worker-fast ehs-rosapi ehs-secd ehs-ai-worker >/dev/null 2>&1 || true
    systemctl restart ehs-agent ehs-web ehs-worker ehs-worker-fast ehs-beat ehs-rosapi ehs-secd ehs-ai-worker
    start_netguard
    report_to_taptap
    g "Upgraded to $(grep -m1 '^VERSION' "$APP/easyhotspot/settings.py" | cut -d'"' -f2)"
    ;;
  image)
    preflight; stage_code; install_packages; create_users; sync_code; write_system_config; cctv_engine; enable_services
    KEEP_DESKTOP=0; bash "$APP/packaging/ehs-takeover.sh" prepare >/dev/null 2>&1 || true
    rm -f "$ETC/.takeover-pending"                      # an OVA has no desktop to remove
    ;;
  firstboot)
    create_users; runtime_setup; start_netguard; report_to_taptap; summary
    ;;
  repair)
    # a hotfix, the lifeline or someone by hand: everything again, without questions; done steps are quick no-ops.
    # Never restarts the box by itself (customers may be online): a pending desktop removal waits for the next start.
    MODE=unattended; REPAIR=1
    full_install
    ;;
  *)
    full_install
    ;;
esac
