#!/usr/bin/env bash
# =============================================================================
#  EasyHotSpot installer — turns an Ubuntu 22.04/24.04 or Debian 12/13 box
#  (physical or VM) into a hotspot gateway / network appliance.
#
#    sudo ./install.sh                 # install everything now
#    sudo ./install.sh --unattended    # same, no questions
#    sudo ./install.sh --upgrade       # update code, keep data (backup first)
#    sudo ./install.sh --image         # OVA build: packages, code, configs only (no services running)
#    sudo ./install.sh --firstboot     # inside the new VM: database, secrets, admin, start services
#
#  Environment: EHS_ADMIN_PASSWORD, EHS_PORTAL_HOST (default login.hotspot), EHS_CURRENCY (default GMD)
# =============================================================================
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
APP=/opt/easyhotspot
ETC=/etc/easyhotspot
VAR=/var/lib/easyhotspot
LOG=/var/log/easyhotspot
MODE=interactive
for a in "$@"; do case "$a" in
  --unattended) MODE=unattended;; --upgrade) MODE=upgrade;; --image) MODE=image;; --firstboot) MODE=firstboot;;
esac; done

g() { printf "\033[32m==>\033[0m %s\n" "$*"; }
w() { printf "\033[33m!!\033[0m %s\n" "$*"; }
die() { printf "\033[31mERROR:\033[0m %s\n" "$*"; exit 1; }
[ "$(id -u)" = 0 ] || die "run as root (sudo ./install.sh)"
. /etc/os-release
case "$ID" in debian|ubuntu) ;; *) die "Ubuntu or Debian required (found $ID)";; esac

PACKAGES="python3 python3-venv python3-pip rsync curl ca-certificates openssl sudo
  postgresql redis-server nginx dnsmasq nftables iproute2 conntrack ethtool
  iputils-ping iputils-arping fping traceroute mtr-tiny dnsutils lldpd ppp wireguard-tools
  chrony ieee-data openssh-server suricata logrotate
  $(grep -v '^#' "$(dirname "$0")/packaging/apt-packages.txt" 2>/dev/null | tr '\n' ' ')"

django() { (set -a; . "$ETC/ehs.env"; set +a; cd "$APP"; runuser -u ehs -- "$APP/venv/bin/python" manage.py "$@"); }

# ------------------------------------------------------------------ phases
install_packages() {
  g "Installing system packages"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -q
  # shellcheck disable=SC2086
  apt-get install -y -q --no-install-recommends $PACKAGES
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
}

create_users() {
  id ehs >/dev/null 2>&1 || useradd --system --home "$VAR" --shell /usr/sbin/nologin ehs
  # pipelines run their steps as this user: no home, no shell, no access to the box's settings
  id ehs-ci >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin --gid ehs ehs-ci
  id ehsconsole >/dev/null 2>&1 || useradd --create-home --shell /usr/local/sbin/ehs-console --groups ehs ehsconsole
  mkdir -p "$ETC/tls" "$VAR"/{static,media,backups} "$LOG" /usr/share/easyhotspot /etc/wireguard
  chown -R ehs:ehs "$VAR" "$LOG"
  # nginx (www-data) serves static/ and media/ straight from disk; everything else stays private
  chmod 0711 "$VAR"; chmod 0755 "$VAR/static" "$VAR/media"; chmod 0700 "$VAR/backups"
  shield_dirs
  [ -f /usr/share/ieee-data/oui.txt ] && ln -sf /usr/share/ieee-data/oui.txt /usr/share/easyhotspot/oui.txt || true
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
  # the box is the router: no NetworkManager / netplan fighting systemd-networkd, no slow boot waiting for links
  systemctl disable NetworkManager >/dev/null 2>&1 || true
  systemctl mask systemd-networkd-wait-online.service >/dev/null 2>&1 || true
  systemctl enable systemd-networkd >/dev/null 2>&1 || true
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
  systemctl enable ehs-update-verify >/dev/null 2>&1 || true
  # CCTV recorder: off until the CCTV module is switched on (Apply then starts it)
  [ -f "$ETC/cctv-enabled" ] || systemctl disable --now ehs-nvr >/dev/null 2>&1 || true
  # print server is off until the Printing module is switched on (Apply then starts it)
  if ! [ -f "$ETC/print-enabled" ]; then
    for u in cups.path cups.socket cups cups-browsed ehs-printd; do systemctl disable --now "$u" >/dev/null 2>&1 || true; done
  fi
}

keep_uplink_alive() {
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

summary() {
  UPLINK="$(ip -4 route show default 2>/dev/null | awk '{print $5; exit}')"
  IP="$(ip -4 addr show "$UPLINK" 2>/dev/null | awk '/inet /{print $2}' | cut -d/ -f1 | head -1)"
  cat <<DONE

  ┌──────────────────────────────────────────────────────────────┐
  │  EasyHotSpot is installed                                    │
  └──────────────────────────────────────────────────────────────┘
   Web UI      http://${IP:-<this-box>}/        (and https://)
   Username    admin
   Password    $ADMIN_PW
   Terminal    ehs status · ehs setup · ehs menu

   Next: open the web UI → Setup wizard → pick WAN/hotspot ports → Apply.
   (The password is also in $ETC/initial-admin-password — delete it after login.)
DONE
}

# --------------------------------------------------------------------- run
case "$MODE" in
  upgrade)
    [ -f "$ETC/ehs.env" ] || die "not installed yet"
    ehs backup create || w "pre-upgrade backup failed"
    sync_code
    install -m 0644 "$APP"/packaging/systemd/ehs-*.service /etc/systemd/system/ && systemctl daemon-reload
    systemctl enable ehs-update-verify >/dev/null 2>&1 || true
    django migrate --noinput
    django collectstatic --noinput -v0
    chmod 0711 "$VAR"; chmod -R a+rX "$VAR/static" "$VAR/media"
    command -v suricata >/dev/null || { export DEBIAN_FRONTEND=noninteractive; apt-get update -q && apt-get install -y -q --no-install-recommends suricata logrotate; }
    command -v lpadmin >/dev/null || { export DEBIAN_FRONTEND=noninteractive; apt-get update -q && apt-get install -y -q --no-install-recommends $(grep -v '^#' "$APP/packaging/apt-packages.txt" | tr '\n' ' '); }
    print_server_files
    shield_dirs
    cctv_engine
    systemctl enable ehs-worker-fast ehs-rosapi ehs-secd ehs-ai-worker >/dev/null 2>&1 || true
    systemctl restart ehs-agent ehs-web ehs-worker ehs-worker-fast ehs-beat ehs-rosapi ehs-secd ehs-ai-worker
    g "Upgraded to $(grep -m1 '^VERSION' "$APP/easyhotspot/settings.py" | cut -d'"' -f2)"
    ;;
  image)
    install_packages; create_users; sync_code; write_system_config; cctv_engine; enable_services
    ;;
  firstboot)
    create_users; runtime_setup; summary
    ;;
  *)
    install_packages; create_users; sync_code; write_system_config; cctv_engine; keep_uplink_alive; runtime_setup; summary
    ;;
esac
