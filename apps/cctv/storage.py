"""
Where recordings go.  Nothing outside this module decides paths on a storage pool.

Layout on every pool:   <mount>/ehs-cctv/.ehs-cctv                          marker: proves the pool is really mounted
                        <mount>/ehs-cctv/rec/<camera>/<YYYY-MM-DD>/<HH>/<epoch>.mp4
                        <mount>/ehs-cctv/snap/<camera>/<YYYY-MM-DD>/<event>.jpg (and -crop.jpg)
                        <mount>/ehs-cctv/exports/<case>/…                   evidence exhibits
                        <mount>/ehs-cctv/tmp/<camera>/                      segments being written
A pool never fills: above its limit (or under its free-space reserve) the oldest recordings are overwritten, except
those kept for a case.  On the box's own disk at least 10 % and 5 GB always stay free for the database.
"""
import datetime
import os
import re
import shutil
from pathlib import Path

from django.conf import settings
from django.db.models import Count, Sum
from django.utils import timezone
from django.utils.text import slugify

MARKER = ".ehs-cctv"
COLORS = ["#0c4da2", "#0b7a4b", "#c98900", "#7b4bb7", "#1a9aa0"]


class StorageError(RuntimeError):
    pass


def default_path():
    return str(Path(settings.DATA_DIR) / "cctv")


def ensure_dirs(st):
    root = st.root
    for sub in ("rec", "snap", "exports", "tmp"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    m = root / MARKER
    try:
        mark = m.read_text().strip()
    except OSError:
        mark = ""
    if mark != str(st.id):
        from .models import Storage
        try:
            known = bool(mark) and Storage.objects.filter(pk=mark).exists()
        except Exception:
            known = False
        if not known:
            m.write_text(f"{st.id}\n")
    return root


def check_ok(st):
    """Mounted, ours and writable?  A disk that did not mount leaves an empty folder: writing into it would fill
    the box's own disk, so the marker must be there."""
    try:
        mark = (st.root / MARKER).read_text().strip()
    except OSError:
        return False, "not mounted or not reachable"
    if mark != str(st.id):
        return False, "a different disk is mounted here"
    try:
        probe = st.root / "tmp" / ".probe"
        probe.parent.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(b"ok")
        probe.unlink()
    except OSError as e:
        return False, f"cannot write: {e.strerror or e}"
    return True, ""


def usage(st):
    try:
        u = shutil.disk_usage(st.path)
        return {"total": u.total, "used": u.used, "free": u.free}
    except OSError:
        return {"total": 0, "used": 0, "free": 0}


def system_disk(st):
    try:
        return os.stat(st.path).st_dev == os.stat(settings.DATA_DIR).st_dev
    except OSError:
        return st.kind == "local"


def reserve_bytes(st, u=None):
    u = u or usage(st)
    r = st.reserve_gb * 1024 ** 3
    if system_disk(st):
        r = max(r, int(u["total"] * 0.10), 5 * 1024 ** 3)
    return r


def bytes_to_free(st, u=None):
    """How much must go so the pool is under its limit and keeps its reserve (0 = nothing)."""
    u = u or usage(st)
    if not u["total"]:
        return 0
    over_pct = u["used"] - u["total"] * min(st.max_pct, 99) / 100
    under_reserve = reserve_bytes(st, u) - u["free"]
    return int(max(0, over_pct, under_reserve))


def default_storage():
    from .models import Storage
    st = Storage.objects.filter(is_default=True).exclude(status="retired").first() or \
        Storage.objects.exclude(status="retired").first()
    if st is None:
        st = Storage.objects.create(name="Box disk", kind="local", path=default_path(), is_default=True, slug="box")
    try:
        ensure_dirs(st)
    except OSError:
        pass
    return st


def for_camera(cam):
    """The pool a camera writes to now: its own when working, else the default, else any working one."""
    from .models import Storage
    if cam.storage_id and cam.storage and cam.storage.status in ("ok", "full"):
        return cam.storage
    d = default_storage()
    if d.status in ("ok", "full"):
        return d
    return Storage.objects.filter(status__in=("ok", "full")).first() or d


# ------------------------------------------------------------------ paths
def rec_rel(cam, start):
    t = timezone.localtime(start)
    return f"rec/{cam.slug}/{t:%Y-%m-%d}/{t:%H}/{int(start.timestamp())}.mp4"


def snap_rel(cam, when, name):
    t = timezone.localtime(when)
    return f"snap/{cam.slug}/{t:%Y-%m-%d}/{name}"


def tmp_dir(st, cam):
    d = st.root / "tmp" / cam.slug
    d.mkdir(parents=True, exist_ok=True)
    return d


def safe_rel(rel):
    rel = str(rel or "")
    if not re.match(r"^(rec|snap|exports)/[A-Za-z0-9_./-]+$", rel) or ".." in rel:
        raise StorageError("bad path")
    return rel


def open_path(st, rel):
    return st.root / safe_rel(rel)


# ------------------------------------------------------------------ retention
def delete_recording(r, why):
    try:
        f = r.file()
        if f and f.exists():
            f.unlink()
    except OSError:
        pass
    r.deleted_at, r.deleted_why = timezone.now(), why[:20]
    r.save(update_fields=["deleted_at", "deleted_why"])


def retention(now=None):
    """Age limits per camera, then room on every pool.  Returns how many segments went, and why."""
    from .models import Camera, CctvSettings, Event, Recording, Storage
    now = now or timezone.now()
    out = {"age": 0, "full": 0, "events": 0}
    for cam in Camera.objects.all():
        if cam.keep_days:
            old = Recording.objects.filter(camera=cam, deleted_at=None, protected=False, events=0,
                                           start__lt=now - datetime.timedelta(days=cam.keep_days))
            for r in old.select_related("storage")[:5000]:
                delete_recording(r, "age")
                out["age"] += 1
        keep_ev = max(cam.keep_event_days, cam.keep_days or 0)
        if keep_ev:
            old = Recording.objects.filter(camera=cam, deleted_at=None, protected=False, events__gt=0,
                                           start__lt=now - datetime.timedelta(days=keep_ev))
            for r in old.select_related("storage")[:5000]:
                delete_recording(r, "age")
                out["age"] += 1
    for st in Storage.objects.exclude(status="retired"):
        need = bytes_to_free(st)
        rounds = 0
        while need > 0 and rounds < 50:
            batch = list(Recording.objects.filter(storage=st, deleted_at=None, protected=False)
                         .select_related("storage").order_by("start")[:200])
            if not batch:
                break
            for r in batch:
                delete_recording(r, "full")
                out["full"] += 1
                need -= r.size
                if need <= 0:
                    break
            rounds += 1
        if bytes_to_free(st) > 0 and st.status == "ok":
            st.status, st.status_note = "full", "full of protected recordings — add space or release a case"
            st.save(update_fields=["status", "status_note", "updated"])
        elif st.status == "full" and bytes_to_free(st) == 0:
            st.status, st.status_note = "ok", ""
            st.save(update_fields=["status", "status_note", "updated"])
    days = CctvSettings.get().keep_events_days
    if days:
        cutoff = now - datetime.timedelta(days=days)
        for ev in Event.objects.filter(start__lt=cutoff, starred=False).select_related("storage")[:5000]:
            for rel in (ev.snapshot, ev.crop):
                if rel and ev.storage:
                    try:
                        open_path(ev.storage, rel).unlink(missing_ok=True)
                    except (OSError, StorageError):
                        pass
            ev.delete()
            out["events"] += 1
    # deleted rows stay a year (the chain keeps its links); then only the newest is needed as an anchor
    Recording.objects.filter(deleted_at__lt=now - datetime.timedelta(days=400)).delete()
    return out


# ------------------------------------------------------------------ adding pools
def _agent(cmd, timeout=60, **kw):
    from agent.client import AgentError, call
    try:
        return call(cmd, timeout=timeout, **kw)
    except AgentError as e:
        raise StorageError(str(e)) from None


def _slug(name):
    from .models import Storage
    base = "cctv-" + ((slugify(name) or "disk")[:18].strip("-") or "disk")
    s, i = base, 2
    while Storage.objects.filter(slug=s).exists():
        s, i = f"{base}-{i}", i + 1
    return s


def disks():
    return _agent("files_disks", timeout=30) or []


def add_disk(name, device, erase=False, confirm_size=None):
    if erase:
        d = next((x for x in disks() if x["path"] == device or any(p["path"] == device for p in x["parts"])), None)
        size = d["size"] if d and d["path"] == device else next((p["size"] for p in (d or {}).get("parts", [])
                                                                   if p["path"] == device), 0)
        if str(confirm_size or "").strip() != str(round(size / 1e9)):
            raise StorageError(f"To erase it, type its size in GB ({round(size / 1e9)}).")
    slug = _slug(name)
    res = _agent("files_prepare", timeout=1900, device=device, slug=slug, format=bool(erase), fstype="ext4",
                 label=slug[:16], folder="ehs-cctv")
    return _register(name, "disk", res["path"], res.get("source") or device, slug)


def add_share(name, kind, source, username="", password="", domain="", version=""):
    slug = _slug(name)
    res = _agent("files_mount_share", timeout=90, kind=kind, source=source, slug=slug, username=username,
                 password=password, domain=domain, version=version, folder="ehs-cctv")
    return _register(name, kind, res["path"], source, slug)


def add_local(name, path):
    path = (path or "").strip()
    slug = _slug(name)
    if not path:
        path = default_path() + "-" + slug
        os.makedirs(path, exist_ok=True)
    else:
        path = _agent("files_local_dir", path=path, folder="ehs-cctv")["path"]
    return _register(name, "local", path, "", slug)


def add_files_drive(name, drive_id):
    from apps.files.models import Drive
    d = Drive.objects.filter(pk=drive_id).exclude(status="retired").first()
    if not d:
        raise StorageError("Choose a working File-server drive.")
    try:
        (Path(d.path) / "ehs-cctv").mkdir(exist_ok=True)
    except OSError as e:
        raise StorageError(f"The box cannot write there: {e.strerror or e}") from None
    return _register(name or d.name, "files", d.path, f"File server drive “{d.name}”", "")


def _register(name, kind, path, source, slug):
    from .models import Storage
    used = set(Storage.objects.values_list("color", flat=True))
    color = next((c for c in COLORS if c not in used), COLORS[Storage.objects.count() % len(COLORS)])
    st = Storage.objects.create(name=(name or "Recordings").strip()[:60], kind=kind, path=path, source=source[:300],
                                slug=slug, color=color, is_default=not Storage.objects.exclude(status="retired").exists())
    try:
        ensure_dirs(st)
    except OSError as e:
        st.status, st.status_note = "missing", f"cannot write: {e}"
        st.save()
    check(st)
    return st


def check(st):
    ok, note = check_ok(st)
    if not ok and st.kind in ("disk", "smb", "nfs") and st.slug:
        try:
            _agent("files_remount", slug=st.slug)
            ok, note = check_ok(st)
        except StorageError:
            pass
    was = st.status
    if st.status != "retired":
        st.status = ("full" if bytes_to_free(st) > 0 and was == "full" else "ok") if ok else "missing"
    st.status_note, st.checked_at = note[:200], timezone.now()
    if st.kind == "disk" and st.source.startswith("/dev/"):
        try:
            dev = re.sub(r"p?\d+$", "", st.source) if re.search(r"\d$", st.source) else st.source
            st.health = _agent("files_smart", device=dev) or {}
        except StorageError:
            pass
    st.save(update_fields=["status", "status_note", "checked_at", "health", "updated"])
    if was in ("ok", "full") and st.status == "missing":
        from .services.alarms import system_alert
        system_alert("critical", f"CCTV recordings disk “{st.name}” is not reachable",
                     f"{st.status_note}. Cameras recording to it switch to the default disk until it is back.")
    return st


def make_default(st):
    from .models import Storage
    if st.status not in ("ok", "full"):
        raise StorageError("Only a working disk can be the default.")
    Storage.objects.exclude(pk=st.pk).update(is_default=False)
    st.is_default = True
    st.save(update_fields=["is_default", "updated"])


def retire(st):
    from .models import Recording
    if Recording.objects.filter(storage=st, deleted_at=None).exists() and st.status == "ok":
        raise StorageError("It still holds recordings. They are removed by age, or remove it when it is empty.")
    if st.kind in ("disk", "smb", "nfs") and st.slug:
        try:
            _agent("files_unmount", slug=st.slug, forget=True)
        except StorageError:
            pass
    st.status, st.is_default = "retired", False
    st.save(update_fields=["status", "is_default", "updated"])


def stats(st):
    from .models import Recording
    u = usage(st)
    a = Recording.objects.filter(storage=st, deleted_at=None).aggregate(b=Sum("size"), n=Count("id"))
    oldest = Recording.objects.filter(storage=st, deleted_at=None).order_by("start").values_list("start", flat=True).first()
    rec = a["b"] or 0
    days = (timezone.now() - oldest).total_seconds() / 86400 if oldest else 0
    per_day = rec / days if days > 0.25 else 0
    room = max(0, u["total"] * min(st.max_pct, 99) / 100 - (u["used"] - rec)) if u["total"] else 0
    return {"total": u["total"], "used": u["used"], "free": u["free"], "rec_bytes": rec, "segments": a["n"] or 0,
            "other_bytes": max(0, u["used"] - rec), "pct": round(u["used"] * 100 / u["total"], 1) if u["total"] else 0,
            "oldest": oldest.isoformat() if oldest else None, "per_day": int(per_day),
            "holds_days": round(room / per_day, 1) if per_day else None, "reserve": reserve_bytes(st, u)}


def _camera_model():
    from .models import Camera
    return Camera


def storage_json(st, full=True):
    out = {"id": str(st.pk), "name": st.name, "kind": st.kind, "kind_label": st.get_kind_display(), "path": st.path,
           "source": st.source, "default": st.is_default, "status": st.status, "note": st.status_note,
           "color": st.color, "health": st.health or {}, "reserve_gb": st.reserve_gb, "max_pct": st.max_pct,
           "checked": st.checked_at.isoformat() if st.checked_at else None,
           "cameras": st.cameras.count() + (_camera_model().objects.filter(storage=None).count() if st.is_default else 0)}
    if full:
        out.update(stats(st))
    return out
