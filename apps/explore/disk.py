"""Files: in the file server (only what this person may open) and on the box's own disk (administrators: name, size, age,
owner and what it is; never what is inside, and nothing root keeps from the box's ordinary user)."""
import datetime
import os
import shutil
import stat
import time

from django.core.cache import cache
from django.utils import timezone

SKIP = {"/proc", "/sys", "/dev", "/run", "/tmp/.X11-unix"}
NOISE = ("/.git/", "/node_modules/", "/__pycache__/", "/site-packages/", "/usr/share/doc/", "/usr/share/man/", "/usr/share/locale/", "/usr/share/zoneinfo/", "/var/lib/dpkg/info/")
ABOUT = [("/etc/easyhotspot", "EasyHotSpot's own settings"), ("/etc", "Settings of the system"), ("/var/log", "A log"), ("/opt/easyhotspot/venv", "A part EasyHotSpot needs"), ("/opt/easyhotspot", "EasyHotSpot itself"),
         ("/var/lib/easyhotspot", "EasyHotSpot's data"), ("/var/lib/postgresql", "The database"), ("/var/lib/docker", "Docker"), ("/var/cache", "A copy that can be fetched again"), ("/usr", "A program of the system"),
         ("/boot", "Needed to start the box"), ("/home", "A person's folder on the box"), ("/lib", "A program of the system"), ("/var/backups", "A backup"), ("/mnt", "Another disk"), ("/media", "Another disk"), ("/srv", "Shared data")]


def size(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u in ("B", "KB") or n >= 100 else f"{n:.1f} {u}"
        n /= 1024


def when(t):
    return timezone.localtime(t).strftime("%d %b %Y, %H:%M")


# ------------------------------------------------------------------ the file server
def _mine(user):
    from apps.files import access
    return access.visible_files(user) if access.can_use(user) else None


def row(f):
    return {"name": f.name, "where": place(f.folder), "size": f.size, "show": size(f.size), "at": when(f.updated), "kind": f.get_kind_display(), "owner": f.owner.get_username() if f.owner_id else "",
            "url": f"/files/f/{f.folder_id}/?file={f.pk}", "about": f"/files/f/{f.folder_id}/?details={f.pk}"}


def place(folder):
    names, f, n = [], folder, 0
    while f is not None and n < 12:
        names.append(f.name)
        f, n = f.parent, n + 1
    return " › ".join(reversed(names))


def stored(user, words="", order="new", kind="", most=40, since=None):
    """Files of the file server this person may open. order: new · big · old · opened"""
    from apps.files.services import ops
    q = _mine(user)
    if q is None:
        return None
    if kind:
        q = q.filter(kind=kind)
    if since:
        q = q.filter(updated__gte=since)
    if words:
        ids = [f.pk for f in ops.search(user, words, kind)[1]]
        q = q.filter(pk__in=ids[:200])
    q = q.select_related("folder", "owner").order_by({"big": "-size", "old": "updated", "opened": "-opened_at"}.get(order, "-updated"))
    return [row(f) for f in q[:most]]


def by_kind(user):
    from apps.files.models import KINDS
    from apps.files.services import ops
    q = _mine(user)
    if q is None:
        return []
    names = dict(KINDS)
    return sorted(([names.get(k, k), v["bytes"], v["files"]] for k, v in ops.usage_by_kind(q.order_by()).items()), key=lambda r: -r[1])


# ------------------------------------------------------------------ the box's own disk
def about(path):
    return next((t for p, t in ABOUT if path == p or path.startswith(p + "/")), "A file on the box")


def _walk(root, end):
    todo = [root]
    dev = os.stat(root).st_dev
    while todo and time.monotonic() < end:
        d = todo.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        if e.path not in SKIP and st.st_dev == dev:
                            todo.append(e.path)
                    elif stat.S_ISREG(st.st_mode):
                        yield e.path, st
        except OSError:
            continue


def _who(uid):
    import pwd
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def system(words="", order="new", most=40, budget=7.0, root="/"):
    """Files on the disk by name, size or age. → (rows, looked at everything?)"""
    ws, end, got, n = words.lower().split(), time.monotonic() + budget, [], 0
    for path, st in _walk(root, end):
        n += 1
        low = path.lower()
        if ws and not all(w in low for w in ws):
            continue
        if any(x in low for x in NOISE):
            continue
        # a name that fits comes before a folder that fits
        fit = sum(w in low.rsplit("/", 1)[-1] for w in ws)
        got.append((fit, {"big": st.st_size, "old": -st.st_mtime}.get(order, st.st_mtime), path, st))
        if len(got) > 4000:
            got = sorted(got, key=lambda x: (-x[0], -x[1]))[:most]
    out = [{"name": os.path.basename(p), "where": os.path.dirname(p), "size": st.st_size, "show": size(st.st_size), "kind": about(p), "owner": _who(st.st_uid),
            "at": when(datetime.datetime.fromtimestamp(st.st_mtime, tz=timezone.get_current_timezone())), "url": "", "about": ""} for _f, _s, p, st in sorted(got, key=lambda x: (-x[0], -x[1]))[:most]]
    return out, time.monotonic() < end


def space(user, root="/"):
    """What fills the disk, as boxes in boxes: [{"name", "size", "url", "parts": [[name, size]…]}]"""
    def look():
        tot, end = {}, time.monotonic() + 8
        for p, st in _walk(root, end):
            a = os.path.relpath(p, root).split("/")
            k = a[0] if len(a) < 2 else "/".join(a[:3 if a[0] in ("var", "opt", "usr") and len(a) > 3 else 2]) if len(a) > 2 else a[0]
            tot[k] = tot.get(k, 0) + st.st_blocks * 512
        du = shutil.disk_usage(root)
        return {"parts": tot, "used": du.used, "free": du.free, "total": du.total}
    d = cache.get_or_set("explore:space:" + root, look, 900)
    names = {"var/lib/easyhotspot": ("EasyHotSpot's data", "/system/cleanup/"), "var/log": ("Logs", "/system/cleanup/"), "var/lib/docker": ("Docker", "/docker/"), "opt/easyhotspot": ("EasyHotSpot itself", ""), "var/cache": ("Copies of downloads", "/system/cleanup/")}
    out = {}
    for k, v in d["parts"].items():
        hit = next((h for h in names if k == h or k.startswith(h)), None)
        n, u = names[hit] if hit else ({"usr": "Programs of the system", "boot": "Starting the box", "etc": "Settings", "home": "People's folders", "lib": "Programs of the system"}.get(k.split("/")[0], "/" + k), "")
        g = out.setdefault(n, {"name": n, "size": 0, "url": u, "parts": []})
        g["size"] += v
        g["parts"].append(["/" + k, v])
    rest = d["used"] - sum(g["size"] for g in out.values())
    if rest > d["total"] * .005:
        out["-"] = {"name": "Only root may look: database, Docker, machines", "size": rest, "url": "/system/cleanup/", "parts": []}
    rows = sorted(out.values(), key=lambda g: -g["size"])[:14]
    for g in rows:
        g["parts"] = sorted(g["parts"], key=lambda p: -p[1])[:8]
        g["show"] = size(g["size"])
    return {"rows": rows, "free": d["free"], "total": d["total"], "used": d["used"]}
