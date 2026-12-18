#!/bin/bash
# EasyHotSpot Rescue — the work behind the menu (ehs-rescue). Every function takes the box's root folder (the
# box's disk, mounted) as $1, so each piece can be tried on a copy: tests/test_rescue.py does exactly that.
#
#   rs_find                      the boxes on this computer's disks:  PART|hostname|version|commit
#   rs_mount PART                the box's disk at /mnt/box (+ /dev /proc /sys /run for its own programs)
#   rs_umount
#   rs_info ROOT                 key=value: hostname, version, commit, update state, last start…
#   rs_doctor ROOT               one line per check:  OK|WARN|BAD  title  —  detail   (FIX:key when one exists)
#   rs_fix ROOT KEY              repair one thing now, on the disk (perms, space, update, dns, services, code)
#   rs_mission ROOT NAME [K=V…]  leave a mission the box carries out itself at its next start
#   rs_report ROOT DEST          everything a person needs to see what happened, in one .tar.gz (no secrets)
#   rs_save ROOT DEST            the box's settings, secrets and database files — before anything drastic
RS_HOME=${EHS_RESCUE_HOME:-/opt/ehs-rescue}          # on the stick: missions/, ehs-rescue-missions, the code bundle
RS_MNT=${EHS_RESCUE_MNT:-/mnt/box}
APP=opt/easyhotspot
UPD=var/lib/easyhotspot-updates

rs_run() {                    # a program of the box itself, inside its disk (skipped when testing on a copy)
  local root=$1; shift
  if [ -n "${EHS_RESCUE_NOCHROOT:-}" ]; then "$@"; else chroot "$root" "$@"; fi
}

# ------------------------------------------------------------------ finding and mounting
rs_find() {
  local live part fs dir
  command -v vgchange >/dev/null && vgchange -ay >/dev/null 2>&1
  live=$(findmnt -no SOURCE /run/live/medium 2>/dev/null | sed 's/[0-9]*$//; s/p$//')
  while read -r part fs; do
    [ -n "$fs" ] || continue
    case "$fs" in ext2|ext3|ext4|xfs|btrfs) ;; *) continue ;; esac
    [ -n "$live" ] && [[ "/dev/$part" == "$live"* ]] && continue
    dir=$(mktemp -d /tmp/rs-probe.XXXX)
    if mount -o ro "/dev/$part" "$dir" 2>/dev/null; then
      if [ -f "$dir/$APP/manage.py" ]; then
        echo "/dev/$part|$(rs_get "$dir" hostname)|$(rs_get "$dir" version)|$(rs_get "$dir" commit)"
      fi
      umount "$dir"
    fi
    rmdir "$dir"
  done < <(lsblk -rno NAME,FSTYPE 2>/dev/null; ls /dev/mapper 2>/dev/null | grep -v control | while read -r m; do
             echo "mapper/$m $(blkid -o value -s TYPE "/dev/mapper/$m" 2>/dev/null)"; done)
}

rs_mount() {
  local part=$1
  mkdir -p "$RS_MNT"
  mountpoint -q "$RS_MNT" && rs_umount
  mount "$part" "$RS_MNT" || return 1
  # a box with its own /boot/efi or /var on other partitions: mount them too, from its fstab
  if [ -f "$RS_MNT/etc/fstab" ]; then
    awk '$1 !~ /^#/ && $2 ~ /^\/(boot|boot\/efi|var|home)$/ {print $1, $2}' "$RS_MNT/etc/fstab" | while read -r src mp; do
      case "$src" in UUID=*) src="/dev/disk/by-uuid/${src#UUID=}" ;; esac
      [ -e "$src" ] && mount "$src" "$RS_MNT$mp" 2>/dev/null
    done
  fi
  for d in dev dev/pts proc sys run; do mkdir -p "$RS_MNT/$d"; mount --bind "/$d" "$RS_MNT/$d"; done
  echo "$part" > /run/ehs-rescue-part
}

rs_umount() {
  sync
  for d in run sys proc dev/pts dev; do umount "$RS_MNT/$d" 2>/dev/null; done
  for mp in var home boot/efi boot; do umount "$RS_MNT/$mp" 2>/dev/null; done
  umount "$RS_MNT" 2>/dev/null || umount -l "$RS_MNT"
  rm -f /run/ehs-rescue-part
}

# ------------------------------------------------------------------ what the box is
rs_get() {
  local r=$1 what=$2
  case "$what" in
    hostname) cat "$r/etc/hostname" 2>/dev/null | head -n1 ;;
    version)  sed -n 's/^VERSION *= *"\(.*\)".*/\1/p' "$r/$APP/easyhotspot/settings.py" 2>/dev/null | head -n1 ;;
    commit)
      if [ -f "$r/$APP/RELEASE.json" ]; then
        python3 -c 'import json,sys;print((json.load(open(sys.argv[1])).get("sha") or "")[:12])' "$r/$APP/RELEASE.json" 2>/dev/null
      elif [ -f "$r/$APP/.git/HEAD" ]; then
        h=$(cat "$r/$APP/.git/HEAD"); case "$h" in ref:*) cat "$r/$APP/.git/${h#ref: }" 2>/dev/null | cut -c1-12 ;; *) echo "${h:0:12}" ;; esac
      fi ;;
    update)   python3 -c 'import json,sys;d=json.load(open(sys.argv[1]));print(d.get("state",""),d.get("action",""),(d.get("error") or "")[:120])' \
                "$r/$UPD/status.json" 2>/dev/null ;;
  esac
}

rs_info() {
  local r=$1
  echo "hostname=$(rs_get "$r" hostname)"
  echo "version=$(rs_get "$r" version)"
  echo "commit=$(rs_get "$r" commit)"
  echo "update=$(rs_get "$r" update)"
  echo "snapshots=$(ls "$r/$UPD/rollback" 2>/dev/null | grep -c '\.code\.tar\.gz$')"
  echo "disk_free=$(df -h --output=avail "$r" 2>/dev/null | tail -n1 | tr -d ' ')"
  echo "missions=$(ls "$r/etc/easyhotspot/rescue/missions" 2>/dev/null | grep -c '\.sh$')"
}

# ------------------------------------------------------------------ the doctor
_ok()   { echo "OK|$1|${2:-}|"; }
_warn() { echo "WARN|$1|${2:-}|${3:-}"; }
_bad()  { echo "BAD|$1|${2:-}|${3:-}"; }

rs_doctor() {
  local r=$1 pct st jdir u miss=""
  # the disk
  pct=$(df --output=pcent "$r" 2>/dev/null | tail -n1 | tr -dc 0-9)
  if [ -n "$pct" ] && [ "$pct" -ge 97 ]; then _bad "Disk space" "$pct % used — services and the database stop when it is full" space
  elif [ -n "$pct" ] && [ "$pct" -ge 90 ]; then _warn "Disk space" "$pct % used" space
  else _ok "Disk space" "${pct:-?} % used"; fi
  # the code
  if [ ! -f "$r/$APP/manage.py" ]; then _bad "EasyHotSpot code" "missing from /opt/easyhotspot" code
  elif [ ! -x "$r/$APP/venv/bin/python" ]; then _bad "Python environment" "/opt/easyhotspot/venv is missing — reinstall the code, then refresh" code
  else _ok "EasyHotSpot code" "version $(rs_get "$r" version) $(rs_get "$r" commit)"; fi
  [ -f "$r/etc/easyhotspot/ehs.env" ] && _ok "Settings and secrets" "/etc/easyhotspot/ehs.env" \
    || _bad "Settings and secrets" "/etc/easyhotspot/ehs.env is missing — restore it from a backup (Save the box)" ""
  # scripts that lost their run permission (copied from Windows, a bad unzip)
  local noexec
  noexec=$(for f in "$r/$APP"/packaging/*.sh "$r/$APP"/packaging/*.py "$r/usr/local/bin/ehs"; do
             [ -f "$f" ] && head -c2 "$f" 2>/dev/null | grep -q '#!' && [ ! -x "$f" ] && basename "$f"; done | head -n5 | tr '\n' ' ')
  [ -n "$noexec" ] && _warn "Script permissions" "not runnable: $noexec" perms || _ok "Script permissions" ""
  # the last update
  st=$(rs_get "$r" update)
  case "$st" in
    running*|rebooting*) _bad "Last update" "stuck: $st" update ;;
    failed*)             _warn "Last update" "$st" update ;;
    rolled_back*)        _warn "Last update" "rolled back: ${st#rolled_back }" "" ;;
    "")                  _ok "Last update" "no update recorded" ;;
    *)                   _ok "Last update" "$st" ;;
  esac
  [ -f "$r/$UPD/pending.json" ] && _warn "Update after restart" "an update waits to be checked at the next start (pending.json)" update
  # the services that must start with the box
  for u in ehs-agent ehs-web nginx postgresql dnsmasq; do
    if [ -L "$r/etc/systemd/system/$u.service" ] && [ "$(readlink "$r/etc/systemd/system/$u.service")" = /dev/null ]; then
      miss="$miss $u(masked)"
    elif ! ls "$r"/etc/systemd/system/multi-user.target.wants/"$u"*.service >/dev/null 2>&1 \
         && ! ls "$r"/etc/systemd/system/*.wants/"$u"*.service >/dev/null 2>&1; then
      miss="$miss $u"
    fi
  done
  [ -n "$miss" ] && _bad "Services at start" "not switched on:$miss" services || _ok "Services at start" "agent, web, nginx, database, DHCP/DNS"
  # DHCP/DNS configuration, tested by the box's own dnsmasq
  if [ -x "$r/usr/sbin/dnsmasq" ] && [ -f "$r/etc/dnsmasq.d/easyhotspot.conf" ]; then
    local t; t=$(rs_run "$r" /usr/sbin/dnsmasq --test 2>&1)
    echo "$t" | grep -q "syntax check OK" && _ok "DHCP/DNS configuration" "dnsmasq accepts it" \
      || _bad "DHCP/DNS configuration" "$(echo "$t" | head -n1)" dns
  fi
  # what the last start said (the box's journal, read from its disk)
  jdir="$r/var/log/journal"
  if [ -d "$jdir" ] && command -v journalctl >/dev/null; then
    local failed oom
    failed=$(journalctl -D "$jdir" -b 0 -o cat --no-pager 2>/dev/null | grep -o 'Failed to start [^ ]*' | sort | uniq -c | sort -rn | head -n4 | awk '{print $5"×"$1}' | tr '\n' ' ')
    oom=$(journalctl -D "$jdir" -b 0 -k -o cat --no-pager 2>/dev/null | grep -ciE 'out of memory|kernel panic|hung_task|watchdog: bug')
    [ -n "$failed" ] && _warn "Last start" "services that failed: $failed" "" || _ok "Last start" "no service failed"
    [ "${oom:-0}" -gt 0 ] && _warn "Kernel" "$oom memory/freeze reports in the last start (System › Box health)" ""
  fi
  # the disk's own health
  local part dev
  part=$(cat /run/ehs-rescue-part 2>/dev/null)
  if [ -n "$part" ] && command -v smartctl >/dev/null; then
    dev=/dev/$(lsblk -no PKNAME "$part" 2>/dev/null | head -n1)
    if [ "$dev" != /dev/ ]; then
      smartctl -H "$dev" 2>/dev/null | grep -qiE 'PASSED|OK$' && _ok "Disk health (SMART)" "$dev passed" \
        || _warn "Disk health (SMART)" "$dev did not report PASSED — copy the data off soon (Save the box)" ""
    fi
  fi
  # leftovers of an earlier rescue
  local w; w=$(ls "$r/etc/easyhotspot/rescue/missions" 2>/dev/null | grep -c '\.sh$')
  [ "$w" -gt 0 ] && _warn "Rescue missions" "$w waiting for the box's next start" ""
  return 0
}

# ------------------------------------------------------------------ repairs, on the disk
rs_fix() {
  local r=$1 key=$2
  case "$key" in
    perms)
      for d in "$r/$APP/packaging" "$r/$APP/agent" "$r/$APP/simulator"; do
        [ -d "$d" ] || continue
        find "$d" -type f | while read -r f; do head -c2 "$f" 2>/dev/null | grep -q '#!' && chmod 755 "$f"; done
      done
      [ -f "$r/$APP/install.sh" ] && chmod 755 "$r/$APP/install.sh"
      [ -f "$r/usr/local/bin/ehs" ] && chmod 755 "$r/usr/local/bin/ehs"
      echo "scripts are runnable again" ;;
    space)
      local before after
      before=$(df --output=avail -k "$r" | tail -n1)
      [ -d "$r/var/log/journal" ] && journalctl -D "$r/var/log/journal" --vacuum-size=200M >/dev/null 2>&1
      rm -rf "$r/$UPD/staging" "$r/var/cache/apt/archives/"*.deb 2>/dev/null
      find "$r/var/log" -type f \( -name '*.gz' -o -name '*.[0-9]' \) -delete 2>/dev/null
      # update snapshots: the newest one stays (a rollback stays possible)
      if [ -d "$r/$UPD/rollback" ]; then
        ls -1t "$r/$UPD/rollback"/*.code.tar.gz 2>/dev/null | tail -n +2 | while read -r f; do
          rm -f "$f" "${f%.code.tar.gz}.db"; done
      fi
      after=$(df --output=avail -k "$r" | tail -n1)
      echo "freed $(( (after - before) / 1024 )) MB" ;;
    update)
      python3 - "$r/$UPD/status.json" <<'PY'
import json, sys, time
p = sys.argv[1]
try:
    d = json.load(open(p))
except Exception:
    d = {}
d.update(state="failed", error="stopped by EasyHotSpot Rescue (it was stuck)", ended=time.time())
json.dump(d, open(p, "w"))
PY
      rm -f "$r/$UPD/.lock" "$r/$UPD/pending.json"
      rm -f "$r"/etc/systemd/system/multi-user.target.wants/ehs-update-verify.service
      echo "the stuck update is marked failed; the box starts without finishing it" ;;
    dns)
      rs_mission "$r" dns >/dev/null
      if [ ! -f "$r/$APP/packaging/dnsmasq-guard.sh" ] && [ -f "$RS_HOME/dnsmasq-guard.sh" ]; then
        install -m 0755 "$RS_HOME/dnsmasq-guard.sh" "$r/$APP/packaging/dnsmasq-guard.sh"     # an older box
      fi
      if [ -f "$r/$APP/packaging/dnsmasq-guard.sh" ] && [ -z "${EHS_RESCUE_NOCHROOT:-}" ]; then
        chroot "$r" /bin/bash /opt/easyhotspot/packaging/dnsmasq-guard.sh --show
      else
        sed -i 's|^\(dhcp-script=.*\)|# EHS rescue — \1|' "$r/etc/dnsmasq.d/easyhotspot.conf" 2>/dev/null
        echo "dhcp-script turned off; the next Apply writes the file again"
      fi ;;
    services)
      local u unit
      mkdir -p "$r/etc/systemd/system/multi-user.target.wants"
      for u in ehs-agent ehs-web nginx dnsmasq redis-server postgresql; do
        [ "$(readlink "$r/etc/systemd/system/$u.service" 2>/dev/null)" = /dev/null ] && rm -f "$r/etc/systemd/system/$u.service"
        for unit in "$r/etc/systemd/system/$u.service" "$r/lib/systemd/system/$u.service" "$r/usr/lib/systemd/system/$u.service"; do
          [ -f "$unit" ] && { ln -sf "${unit#$r}" "$r/etc/systemd/system/multi-user.target.wants/$u.service"; break; }
        done
      done
      echo "the box's services start with it again" ;;
    code)
      local bundle="$RS_HOME/easyhotspot.tar.gz" tmp
      [ -f "$bundle" ] || { echo "this stick carries no EasyHotSpot code"; return 1; }
      tmp=$(mktemp -d)
      tar -xzf "$bundle" -C "$tmp" || return 1
      mkdir -p "$r/$APP"
      # like an update: the code is replaced, the box's own data, settings and Python environment stay
      (cd "$tmp" && tar --exclude=./venv --exclude=./var --exclude=./.env --exclude=./.git -cf - .) | (cd "$r/$APP" && tar -xf -)
      rm -rf "$tmp"
      rs_fix "$r" perms >/dev/null
      rs_mission "$r" refresh >/dev/null
      echo "code $(cat "$RS_HOME/COMMIT" 2>/dev/null | cut -c1-12) put back; the box finishes it at its next start (refresh)" ;;
    *) echo "unknown repair: $key"; return 2 ;;
  esac
}

# ------------------------------------------------------------------ missions for the box's next start
rs_install_runner() {
  local r=$1
  mkdir -p "$r/usr/local/sbin" "$r/etc/systemd/system/multi-user.target.wants" "$r/etc/easyhotspot/rescue/missions"
  install -m 0755 "$RS_HOME/ehs-rescue-missions" "$r/usr/local/sbin/ehs-rescue-missions"
  install -m 0644 "$RS_HOME/ehs-rescue-missions.service" "$r/etc/systemd/system/ehs-rescue-missions.service"
  ln -sf /etc/systemd/system/ehs-rescue-missions.service \
    "$r/etc/systemd/system/multi-user.target.wants/ehs-rescue-missions.service"
}

rs_mission() {
  local r=$1 name=$2; shift 2
  local src="$RS_HOME/missions/$name.sh" n dst kv
  [ -f "$src" ] || { echo "no such mission: $name"; return 2; }
  rs_install_runner "$r"
  n=$(ls "$r/etc/easyhotspot/rescue/missions" | grep -c '\.sh$')
  dst="$r/etc/easyhotspot/rescue/missions/$(printf '%02d' $((n + 1)))-$name.sh"
  cp "$src" "$dst"
  for kv in "$@"; do
    local k=${kv%%=*} v=${kv#*=}
    v=${v//\\/\\\\}; v=${v//|/\\|}; v=${v//&/\\&}; v=${v//\'/}
    sed -i "s|@$k@|$v|g" "$dst"
  done
  chmod 700 "$dst"
  echo "$dst"
}

# ------------------------------------------------------------------ reports and saving the box
rs_report() {
  local r=$1 dest=$2 name tmp
  name="ehs-rescue-$(rs_get "$r" hostname)-$(date +%Y%m%d-%H%M%S)"
  tmp=$(mktemp -d); mkdir -p "$tmp/$name"
  {
    echo "EasyHotSpot Rescue report — $(date -R)"; echo
    rs_info "$r"; echo
    rs_doctor "$r" | awk -F'|' '{printf "%-5s %-26s %s\n", $1, $2, $3}'
  } > "$tmp/$name/summary.txt"
  lsblk -o NAME,SIZE,FSTYPE,MOUNTPOINT,MODEL > "$tmp/$name/disks.txt" 2>&1
  ip -br link > "$tmp/$name/ports.txt" 2>&1
  if [ -d "$r/var/log/journal" ]; then
    journalctl -D "$r/var/log/journal" --list-boots --no-pager > "$tmp/$name/boots.txt" 2>&1
    journalctl -D "$r/var/log/journal" -b 0 -p warning --no-pager > "$tmp/$name/last-start-warnings.txt" 2>&1
    journalctl -D "$r/var/log/journal" -b -1 -p err --no-pager > "$tmp/$name/start-before-errors.txt" 2>&1
  fi
  mkdir -p "$tmp/$name/box"
  cp -r "$r/var/log/easyhotspot"* "$tmp/$name/box/" 2>/dev/null
  cp "$r/$UPD/status.json" "$tmp/$name/box/update-status.json" 2>/dev/null
  cp -r "$r/$UPD/logs" "$tmp/$name/box/update-logs" 2>/dev/null
  cp "$r/etc/dnsmasq.d/easyhotspot.conf" "$tmp/$name/box/dnsmasq.conf" 2>/dev/null
  cp -r "$r/etc/systemd/network" "$tmp/$name/box/networkd" 2>/dev/null
  # never: secrets, keys, the database
  find "$tmp/$name" \( -name '*.env' -o -name '*key*' -o -name '*secret*' -o -name '*.pem' \) -exec rm -rf {} + 2>/dev/null
  mkdir -p "$dest"
  tar -czf "$dest/$name.tar.gz" -C "$tmp" "$name"
  rm -rf "$tmp"
  echo "$dest/$name.tar.gz"
}

rs_save() {
  local r=$1 dest=$2 name
  name="ehs-save-$(rs_get "$r" hostname)-$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$dest/$name"
  tar -czf "$dest/$name/settings.tar.gz" -C "$r" etc/easyhotspot etc/systemd/network etc/dnsmasq.d etc/hostname 2>/dev/null
  # the database files themselves: the box is switched off, so they are consistent — put back with the same
  # PostgreSQL version (or restore the newest update snapshot, a pg_dump, with pg_restore)
  [ -d "$r/var/lib/postgresql" ] && tar -czf "$dest/$name/postgresql-files.tar.gz" -C "$r" var/lib/postgresql etc/postgresql 2>/dev/null
  ls -1t "$r/$UPD/rollback"/*.db 2>/dev/null | head -n1 | xargs -r -I{} cp {} "$dest/$name/"
  (cd "$dest/$name" && sha256sum ./* > SHA256SUMS)
  echo "$dest/$name"
}
