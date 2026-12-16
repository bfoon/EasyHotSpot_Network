#!/bin/bash
# =============================================================================
#  EasyHotSpot appliance takeover — turns the Linux it was installed on (Debian / Ubuntu, desktop or server) into
#  a dedicated EasyHotSpot box: no desktop, no login screen, only the EasyHotSpot console on the screen.
#
#    ehs-takeover.sh prepare    (install.sh) — what can be done while the desktop still runs:
#                                 · the internet NetworkManager was giving is copied for systemd-networkd (Wi-Fi too)
#                                 · boot to the console (multi-user.target), login screens masked
#                                 · one console only (tty1 = EasyHotSpot console), quiet boot, no screen blanking,
#                                   Ctrl-Alt-Del and laptop lid / sleep do nothing (a router never sleeps)
#                                 · the removal of the desktop itself runs now when nobody is using the desktop,
#                                   otherwise at the next start, before anything is on the screen
#    ehs-takeover.sh purge      remove the desktop packages (checked first: nothing EasyHotSpot needs goes with them)
#    ehs-takeover.sh ensure     (every update) take over a box that should be an appliance and is not yet
#    ehs-takeover.sh status
#    ehs-takeover.sh restore    put the desktop back (the list of what was removed is kept)
#
#  Skip it all at install time with:  sudo ./install.sh --keep-desktop
# =============================================================================
set -uo pipefail
APP=/opt/easyhotspot
DIR=/var/lib/easyhotspot/takeover
FLAG=/etc/easyhotspot/.takeover-pending
POLICY=/etc/easyhotspot/appliance                     # full (default: only the EasyHotSpot console) · desktop
LOG=/var/log/easyhotspot/takeover.log
mkdir -p "$DIR" /var/log/easyhotspot /etc/easyhotspot
g() { printf "\033[32m==>\033[0m %s\n" "$*"; echo "[$(date -Is)] $*" >> "$LOG"; }
w() { printf "\033[33m!!\033[0m %s\n" "$*"; echo "[$(date -Is)] !! $*" >> "$LOG"; }
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a

DMS="gdm3 gdm lightdm sddm lxdm xdm slim nodm"
# what a desktop is made of (installed package names matching this go; everything they alone pulled in follows)
TARGETS='^(task-.*desktop|task-(gnome|kde|xfce|lxde|lxqt|cinnamon|mate|gnome-flashback)-.*|(ubuntu|kubuntu|xubuntu|lubuntu|ubuntu-budgie|ubuntu-mate)-desktop(-minimal)?|gdm3|lightdm|lightdm-.*-greeter|sddm|lxdm|xdm|slim|nodm|gnome-shell|gnome-session(-bin|-common)?|gnome-core|gnome|gnome-software(-.*)?|gnome-initial-setup|kde-plasma-desktop|plasma-desktop|plasma-workspace|xfce4|xfce4-session|lxde|lxde-core|lxqt|lxqt-core|cinnamon|cinnamon-core|mate-desktop-environment(-core|-extras)?|mate-session-manager|budgie-desktop|xserver-xorg|xserver-xorg-core|xserver-xorg-video-.*|xserver-xorg-input-.*|xorg|xwayland|x11-apps|x11-session-utils|xinit|firefox|firefox-esr|thunderbird|chromium|libreoffice.*|evolution|totem|rhythmbox|shotwell|cheese|eog|evince|gimp|inkscape|vlc|simple-scan|aisleriot|gnome-mahjongg|gnome-mines|gnome-sudoku|gnome-games|gnome-.*-(game|games)|transmission-gtk|deja-dup|yelp|gnome-user-docs|gnome-getting-started-docs|ubuntu-docs|hunspell-.*|hyphen-.*|mythes-.*|language-pack-gnome-.*|packagekit|snapd|flatpak|network-manager-gnome|tracker|tracker-miner-fs|tracker-extract|localsearch|tinysparql|speech-dispatcher|orca|pulseaudio|pipewire-pulse|wireplumber|gvfs-backends|desktop-base|plymouth-theme-.*|fonts-noto-cjk.*|fonts-noto-color-emoji|fonts-noto-extra)$'

# never removed, whatever the desktop pulled in
KEEP_RE='^(linux-image|linux-headers|linux-firmware|firmware-|grub|shim|systemd|udev|dbus|network-manager$|modemmanager|wpasupplicant|openssh|sudo|python3|libc6|apt|dpkg|init|cryptsetup|lvm2|mdadm|btrfs|xfsprogs|e2fsprogs|console-setup|kbd|locales|tzdata|ca-certificates|cloud-init|qemu-guest-agent|open-vm-tools$|virtualbox-guest-utils$|intel-microcode|amd64-microcode)'

protected() {
  # everything in EasyHotSpot's manifest that is installed, and the KEEP_RE packages
  {
    grep -v '^\s*#' "$APP/packaging/packages.manifest" 2>/dev/null | awk 'NF>=2{print $2}'
    grep -v '^\s*#' "$APP/packaging/apt-packages.txt" 2>/dev/null
    dpkg-query -W -f='${Package}\n' 2>/dev/null | grep -E "$KEEP_RE"
  } | sed '/^\s*$/d' | sort -u
}

graphical_session() {
  local s t st
  for s in $(loginctl list-sessions --no-legend 2>/dev/null | awk '{print $1}'); do
    t="$(loginctl show-session "$s" -p Type --value 2>/dev/null)"; st="$(loginctl show-session "$s" -p State --value 2>/dev/null)"
    case "$t" in x11|wayland|mir) [ "$st" = "active" ] || [ "$st" = "online" ] && return 0;; esac
  done
  return 1
}

console_setup() {
  g "One console: the EasyHotSpot console on the screen, nothing else"
  systemctl set-default multi-user.target >/dev/null
  for dm in $DMS; do
    systemctl disable "$dm" >/dev/null 2>&1 || true
    systemctl mask "$dm" >/dev/null 2>&1 || true
  done
  systemctl mask display-manager.service >/dev/null 2>&1 || true
  # only tty1 (the console menu, getty@tty1 override from install.sh); no spare login prompts on tty2..6
  mkdir -p /etc/systemd/logind.conf.d
  cat > /etc/systemd/logind.conf.d/50-easyhotspot.conf <<'L'
# EasyHotSpot appliance: one console, a router never sleeps (laptops used as boxes: closing the lid does nothing)
[Login]
NAutoVTs=1
ReserveVT=0
HandleLidSwitch=ignore
HandleLidSwitchExternalPower=ignore
HandleLidSwitchDocked=ignore
HandleSuspendKey=ignore
HandleHibernateKey=ignore
IdleAction=ignore
L
  for t in sleep.target suspend.target hibernate.target hybrid-sleep.target suspend-then-hibernate.target \
           ctrl-alt-del.target; do
    systemctl mask "$t" >/dev/null 2>&1 || true
  done
  # kernel chatter off the console (the menu stays readable); errors still go to the journal
  printf "kernel.printk = 3 4 1 3\n" > /etc/sysctl.d/91-easyhotspot-console.conf
  sysctl -q -p /etc/sysctl.d/91-easyhotspot-console.conf 2>/dev/null || true
  # quiet text boot, no splash, the screen never goes blank (it is the box's status display)
  if [ -d /etc/default ] && command -v update-grub >/dev/null 2>&1; then
    mkdir -p /etc/default/grub.d
    [ -f "$DIR/grub.before" ] || cp -a /etc/default/grub "$DIR/grub.before" 2>/dev/null || true
    cat > /etc/default/grub.d/90-easyhotspot.cfg <<'G'
# EasyHotSpot appliance: text console, quiet, no splash, no screen blanking
GRUB_TIMEOUT=2
GRUB_TIMEOUT_STYLE=menu
GRUB_TERMINAL=console
GRUB_GFXPAYLOAD_LINUX=text
GRUB_CMDLINE_LINUX_DEFAULT="quiet loglevel=3 rd.udev.log_level=3 systemd.show_status=auto vt.global_cursor_default=1 consoleblank=0"
G
    update-grub >/dev/null 2>&1 || w "update-grub failed — the old boot menu stays"
  fi
  # light: the journal never fills the disk of a small box
  mkdir -p /etc/systemd/journald.conf.d
  printf "[Journal]\nSystemMaxUse=200M\nRuntimeMaxUse=50M\n" > /etc/systemd/journald.conf.d/50-easyhotspot.conf
  systemctl restart systemd-journald >/dev/null 2>&1 || true
  # services a desktop brings that a gateway has no use for (left installed when another package needs them)
  for u in NetworkManager-wait-online accounts-daemon colord \
           switcheroo-control power-profiles-daemon kerneloops whoopsie apport packagekit snapd snapd.socket \
           cups-browsed bluetooth fwupd-refresh.timer motd-news.timer \
           man-db.timer e2scrub_all.timer; do
    systemctl disable --now "$u" >/dev/null 2>&1 || true
  done
  # NetworkManager is not touched here: it runs beside EasyHotSpot (or is kept off with `ehs netguard nm off`)
  cat > /etc/issue <<'I'

  EasyHotSpot appliance — \n
  Web: http://\4/     Terminal: the console menu on this screen, or `ssh` with an admin account

I
  : > /etc/motd
}

prepare() {
  echo full > "$POLICY"
  [ -f "$DIR/packages-before.txt" ] || dpkg-query -W -f='${Package}\n' | sort > "$DIR/packages-before.txt"
  if systemctl is-active --quiet NetworkManager && [ "$(cat /etc/easyhotspot/networkmanager 2>/dev/null)" = off ]; then
    g "Copying the uplink NetworkManager was giving (Wi-Fi name and key, a fixed address) for systemd-networkd"
    /usr/bin/python3 -I "$APP/packaging/ehs-netguard.py" migrate-nm | tee -a "$LOG" || true
  fi
  console_setup
  touch "$FLAG"
  install -m 0644 "$APP/packaging/systemd/ehs-takeover.service" /etc/systemd/system/ehs-takeover.service
  systemctl daemon-reload
  systemctl enable ehs-takeover.service >/dev/null 2>&1 || true
  if graphical_session; then
    g "Someone is using the desktop now: it is removed at the next start, before anything shows on the screen"
    echo "deferred" > "$DIR/state"
  else
    g "Removing the desktop now (in the background — see $LOG)"
    echo "removing the desktop" > "$DIR/state"
    systemd-run --unit ehs-takeover-now --collect --quiet /bin/bash "$APP/packaging/ehs-takeover.sh" purge \
      || /bin/bash "$APP/packaging/ehs-takeover.sh" purge
  fi
}

purge() {
  exec 9>/run/ehs-takeover.lock; flock -n 9 || { w "another takeover is running"; return 0; }
  local before after targets prot sim lost t keep_t
  before="$(df -Pm / | awk 'NR==2{print $3}')"
  for dm in $DMS; do systemctl stop "$dm" >/dev/null 2>&1 || true; done
  mapfile -t targets < <(dpkg-query -W -f='${Package} ${Status}\n' 2>/dev/null | awk '$4=="installed"{print $1}' \
                         | grep -E "$TARGETS" | grep -vE "$KEEP_RE")
  if [ "${#targets[@]}" -eq 0 ]; then
    g "No desktop installed — nothing to remove"
  else
    prot="$(protected)"
    # what EasyHotSpot needs is kept by hand, so nothing it depends on is "no longer needed" afterwards
    echo "$prot" | xargs -r apt-mark manual >/dev/null 2>&1 || true
    # simulate first: a target whose removal would take something EasyHotSpot needs is left in place
    keep_t=()
    sim="$(apt-get -s purge "${targets[@]}" 2>/dev/null | awk '/^(Purg|Remv) /{print $2}')"
    lost="$(comm -12 <(echo "$sim" | sort -u) <(echo "$prot" | sort -u))"
    if [ -n "$lost" ]; then
      w "removing the whole desktop at once would take: $(echo $lost) — checking one package at a time"
      local ok=()
      for t in "${targets[@]}"; do
        if apt-get -s purge "$t" 2>/dev/null | awk '/^(Purg|Remv) /{print $2}' | grep -xF -f <(echo "$prot") >/dev/null; then
          keep_t+=("$t")
        else
          ok+=("$t")
        fi
      done
      targets=("${ok[@]}")
      [ "${#keep_t[@]}" -gt 0 ] && w "kept (EasyHotSpot needs what they bring): ${keep_t[*]}"
    fi
    if [ "${#targets[@]}" -gt 0 ]; then
      g "Removing the desktop: ${#targets[@]} packages (${targets[*]:0:12}…)"
      printf "%s\n" "${targets[@]}" >> "$DIR/removed-targets.txt"
      apt-get purge -y -q -o DPkg::Lock::Timeout=600 "${targets[@]}" >> "$LOG" 2>&1 || w "apt purge reported errors (see $LOG)"
      apt-get autoremove --purge -y -q -o DPkg::Lock::Timeout=600 >> "$LOG" 2>&1 || true
      apt-get clean >/dev/null 2>&1 || true
    fi
  fi
  # anything EasyHotSpot needs that went anyway comes straight back
  if [ -x "$APP/packaging/ehs-pkg.py" ]; then
    /usr/bin/python3 -I "$APP/packaging/ehs-pkg.py" install --run takeover --no-recipes >> "$LOG" 2>&1 || true
  fi
  dpkg-query -W -f='${Package}\n' | sort > "$DIR/packages-after.txt"
  comm -23 "$DIR/packages-before.txt" "$DIR/packages-after.txt" > "$DIR/removed.txt" 2>/dev/null || true
  after="$(df -Pm / | awk 'NR==2{print $3}')"
  console_setup >/dev/null 2>&1
  rm -f "$FLAG"
  systemctl disable ehs-takeover.service >/dev/null 2>&1 || true
  echo "done $(date -Is)" > "$DIR/state"
  printf '{"at":"%s","removed":%s,"freed_mb":%s,"kept":"%s"}\n' "$(date -u +%FT%TZ)" \
    "$(wc -l < "$DIR/removed.txt")" "$(( before - after ))" "${keep_t[*]:-}" > "$DIR/report.json"
  g "Desktop gone: $(wc -l < "$DIR/removed.txt") packages removed, $(( before - after )) MB freed. This is an EasyHotSpot box now."
  # back to the console menu on the screen (at boot this runs before getty@tty1 anyway)
  systemctl restart getty@tty1 >/dev/null 2>&1 || true
}

restore() {
  [ -s "$DIR/removed.txt" ] || [ -s "$DIR/removed-targets.txt" ] || { w "nothing recorded to put back"; }
  g "Putting the desktop back"
  for t in sleep.target suspend.target hibernate.target hybrid-sleep.target suspend-then-hibernate.target \
           ctrl-alt-del.target display-manager.service; do systemctl unmask "$t" >/dev/null 2>&1 || true; done
  for dm in $DMS; do systemctl unmask "$dm" >/dev/null 2>&1 || true; done
  rm -f /etc/systemd/logind.conf.d/50-easyhotspot.conf /etc/sysctl.d/91-easyhotspot-console.conf \
        /etc/systemd/journald.conf.d/50-easyhotspot.conf \
        /etc/default/grub.d/90-easyhotspot.cfg "$FLAG"
  command -v update-grub >/dev/null && update-grub >/dev/null 2>&1 || true
  local pkgs
  pkgs="$(cat "$DIR/removed-targets.txt" 2>/dev/null | sort -u)"
  [ -n "$pkgs" ] && apt-get install -y -q $pkgs || w "some desktop packages did not come back — see apt's message"
  for dm in $DMS; do systemctl enable "$dm" >/dev/null 2>&1 && break; done
  systemctl set-default graphical.target >/dev/null
  echo "restored $(date -Is)" > "$DIR/state"
  echo desktop > "$POLICY"                              # updates leave the desktop alone from now on
  g "Desktop back at the next start. EasyHotSpot keeps running beside NetworkManager."
}

ensure() {
  # every update calls this: a box that should be an appliance and is not yet becomes one (no question asked —
  # the owner chose it at install; `ehs desktop restore` or --keep-desktop is how to say no)
  local p st
  p="$(cat "$POLICY" 2>/dev/null || echo full)"
  st="$(cat "$DIR/state" 2>/dev/null || true)"
  [ "$p" = desktop ] && { g "Appliance mode: off (desktop kept)"; return 0; }
  case "$st" in
    done*) console_setup >/dev/null 2>&1; g "Appliance mode: on"; return 0;;   # settings a newer release added
    deferred|"removing the desktop") [ -f "$FLAG" ] && { g "Appliance mode: the desktop goes at the next start"; return 0; };;
  esac
  prepare
}

status() {
  echo "appliance mode: $(cat "$POLICY" 2>/dev/null || echo full)"
  echo "state: $(cat "$DIR/state" 2>/dev/null || echo 'not taken over')"
  echo "on the screen: tty1 → $(systemctl show getty@tty1 -p ExecStart --value 2>/dev/null | grep -o 'autologin [a-z]*' || echo 'a login prompt')"
  local dm
  for dm in $DMS; do systemctl is-active --quiet "$dm" 2>/dev/null && echo "login screen still running: $dm (gone after the next start)"; done
  [ -f "$DIR/report.json" ] && cat "$DIR/report.json"
  echo "boots to: $(systemctl get-default)"
  [ -f "$FLAG" ] && echo "desktop removal waits for the next start"
  return 0
}

case "${1:-status}" in
  prepare) prepare;;
  ensure) ensure;;
  purge) purge;;
  restore) restore;;
  *) status;;
esac
