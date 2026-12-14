#!/bin/sh
# EasyHotSpot — unstick updates.
#
# For a box whose Install says:  internal error: string indices must be integers, not 'str'
# (the versions pushed on 14 Dec 2026 at 03:58 and 04:20). Those versions still download updates, but their agent
# cannot start an install — not even of the version that fixes it. This script installs the newest version with the
# root updater directly, exactly as an Install from the page would (snapshot, migrations, restart, self-test, and a
# roll back by itself if anything fails). After that, updates work by themselves again.
#
# On the box, as the Linux user you installed it with (has sudo): over SSH, or at the box's keyboard press Alt+F2 and
# log in. (The console menu's own Shell is the console user, who can't sudo this.)
#   curl -fsSL https://raw.githubusercontent.com/bfoon/EasyHotSpot_Network/master/packaging/ehs-unstick-update.sh | sudo sh
# or with the file on the box:   sudo sh ehs-unstick-update.sh [COMMIT]
#
# The install runs as its own system job: if your SSH connection drops, it carries on (follow it: ehs update log).
set -eu
APP=${EHS_APP:-/opt/easyhotspot}
UPD=${EHS_UPDATES:-/var/lib/easyhotspot-updates}
[ "$(id -u)" = 0 ] || { echo "Run it as root (sudo)."; exit 1; }
[ -f "$APP/packaging/ehs-updater.py" ] || { echo "EasyHotSpot is not installed in $APP."; exit 1; }
# where updates come from, and the newest version there: the box's own update source (engine/update_source.py and
# a developer's EHS_UPDATE_* lines in /etc/easyhotspot/ehs.env), exactly as the updater and the agent see it
OUT=$(python3 - "$APP" "$UPD" "${1:-}" <<'PY'
import importlib.util, json, os, sys, urllib.parse, urllib.request
app, upd, want = sys.argv[1:4]
env = dict(os.environ)
try:
    for line in open("/etc/easyhotspot/ehs.env"):
        k, _, v = line.strip().partition("=")
        if k.startswith("EHS_UPDATE_"):
            env[k] = v.strip().strip('"').strip("'")
except OSError:
    pass
p = os.path.join(app, "engine", "update_source.py")
if os.path.exists(p):
    spec = importlib.util.spec_from_file_location("ehs_update_source", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    src = m.source(env)
else:
    src = {"repo": env.get("EHS_UPDATE_REPO") or "bfoon/EasyHotSpot_Network",
           "branch": env.get("EHS_UPDATE_BRANCH") or "master", "token": env.get("EHS_UPDATE_TOKEN", "")}
tok = os.path.join(upd, "token")           # the updater reads the token from here, as the agent leaves it
os.makedirs(upd, exist_ok=True)
if src.get("token"):
    fd = os.open(tok, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(src["token"])
sha = want
if not sha:
    print(f"Asking GitHub for the newest version of {src['repo']} · {src['branch']}…", file=sys.stderr)
    api = env.get("EHS_UPDATE_API", "https://api.github.com").rstrip("/")
    h = {"Accept": "application/vnd.github+json", "User-Agent": "EasyHotSpot-unstick"}
    if src.get("token"):
        h["Authorization"] = "Bearer " + src["token"]
    url = f"{api}/repos/{src['repo']}/commits?sha={urllib.parse.quote(src['branch'])}&per_page=1"
    try:
        sha = json.load(urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=30))[0]["sha"]
    except Exception as e:
        sys.exit(f"Could not ask GitHub ({e}). Is the box online? You can also give the commit id: sudo sh ehs-unstick-update.sh COMMIT")
print(src["repo"], sha)
PY
)
REPO=${OUT% *}
SHA=${OUT#* }

case "$SHA" in
  *[!0-9a-f]* | "") echo "Not a commit id: $SHA"; exit 1 ;;
esac
[ ${#SHA} -eq 40 ] || { echo "Give the full 40-character commit id (or none for the newest)."; exit 1; }

CUR=$(python3 -c "import json; print(json.load(open('$APP/RELEASE.json')).get('sha', ''))" 2>/dev/null || true)
if [ "$CUR" = "$SHA" ]; then
  echo "This box already runs $SHA. If its Install still fails, the fix is not pushed yet — push it, then run this again."
  exit 0
fi

echo "Installing ${SHA%"${SHA#????????}"} (this box runs ${CUR%"${CUR#????????}"})…  customers stay online; the admin pages pause for about a minute."
cp "$APP/packaging/ehs-updater.py" /run/ehs-updater.py
chmod 700 /run/ehs-updater.py
BEFORE=$(python3 -c "import json; print(json.load(open('$UPD/status.json')).get('started', ''))" 2>/dev/null || true)
[ -n "$BEFORE" ] || BEFORE=none
UNIT="ehs-update-unstick-$(date +%s)"
systemd-run --collect --no-block --unit="$UNIT" --property=TimeoutStopSec=1800 \
  /usr/bin/python3 /run/ehs-updater.py install --sha "$SHA" --repo "$REPO" --trigger hand

# follow the updater's own log until it has finished (it writes status.json as it goes)
python3 - "$UPD" "$BEFORE" <<'PY'
import json, os, sys, time
upd, before = sys.argv[1], sys.argv[2]
end, path, seen, st = time.time() + 3600, None, 0, {}
while time.time() < end:
    try:
        st = json.load(open(os.path.join(upd, "status.json")))
    except (OSError, ValueError):
        st = {}
    if st.get("action") == "install" and st.get("started") and st.get("started") != before:
        path = st.get("log")
        break
    time.sleep(1)
if not path:
    sys.exit("The updater did not start — see: journalctl -u 'ehs-update-unstick-*'")
while time.time() < end:
    try:
        lines = open(path, errors="replace").readlines()
    except OSError:
        lines = []
    for ln in lines[seen:]:
        print("   " + ln.rstrip())
    seen = len(lines)
    try:
        st = json.load(open(os.path.join(upd, "status.json")))
    except (OSError, ValueError):
        pass
    if st.get("log") == path and st.get("state") not in ("running", None):
        break
    time.sleep(1)
state = st.get("state")
print()
if state == "done":
    print("Done. Updates install by themselves again.")
elif state == "rebooting":
    print("The box restarts to finish; it is back in a minute or two.")
elif state == "rolled_back":
    sys.exit(f"The update did not take and the box went back to the version it had: {st.get('error') or ''}\n"
             "It works as before. The log above says why; Updates → History has it too.")
else:
    sys.exit(f"The update stopped ({state}): {st.get('error') or 'see the log above'}")
PY
