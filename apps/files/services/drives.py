"""Drives: add one (extra disk, network share, folder), watch them, and move files between them."""
import datetime
import re

from django.db.models import Count, Sum
from django.utils import timezone
from django.utils.text import slugify

from .. import storage
from ..models import Blob, Drive, DriveSnapshot, File, FileVersion, Folder
from .ops import OpError, folder_tree_ids

COLORS = ["#0b7a4b", "#0c4da2", "#c98900", "#7b4bb7", "#1a9aa0"]


def _agent(cmd, timeout=60, **kw):
    from agent.client import AgentError, call
    try:
        return call(cmd, timeout=timeout, **kw)
    except AgentError as e:
        raise OpError(str(e)) from None


def _slug(name):
    base = (slugify(name) or "drive")[:24].strip("-") or "drive"
    s, i = base, 2
    while Drive.objects.filter(slug=s).exists():
        s, i = f"{base}-{i}", i + 1
    return s


def _color():
    used = set(Drive.objects.values_list("color", flat=True))
    return next((c for c in COLORS if c not in used), COLORS[Drive.objects.count() % len(COLORS)])


def disks():
    return _agent("files_disks", timeout=30) or []


def add_disk(name, device, erase=False, fstype="ext4", encrypted=True, confirm_size=None):
    if erase:
        d = next((x for x in disks() if x["path"] == device or any(p["path"] == device for p in x["parts"])), None)
        size = d["size"] if d and d["path"] == device else next((p["size"] for p in (d or {}).get("parts", [])
                                                                   if p["path"] == device), 0)
        if str(confirm_size or "").strip() != str(round(size / 1e9)):
            raise OpError(f"To erase it, type its size in GB ({round(size / 1e9)}).")
    slug = _slug(name)
    res = _agent("files_prepare", timeout=1900, device=device, slug=slug, format=bool(erase), fstype=fstype,
                 label=slug[:16])
    return _register(name, "disk", res["path"], res.get("source") or device, slug, encrypted)


def add_share(name, kind, source, username="", password="", domain="", version="", encrypted=True):
    slug = _slug(name)
    res = _agent("files_mount_share", timeout=90, kind=kind, source=source, slug=slug, username=username,
                 password=password, domain=domain, version=version)
    return _register(name, kind, res["path"], source, slug, encrypted)


def add_local(name, path, encrypted=True):
    path = (path or "").strip()
    if not path:
        path = storage.default_box_path() + "-" + _slug(name)
        import os
        os.makedirs(path, exist_ok=True)
    else:
        res = _agent("files_local_dir", path=path)
        path = res["path"]
    return _register(name, "local", path, "", _slug(name), encrypted)


def _register(name, kind, path, source, slug, encrypted):
    d = Drive.objects.create(name=(name or "Drive").strip()[:60], kind=kind, path=path, source=source[:300], slug=slug,
                             encrypted=encrypted, color=_color(), is_default=not Drive.objects.exists())
    try:
        storage.ensure_drive_dirs(d)
    except OSError as e:
        d.status, d.status_note = "missing", f"cannot write: {e}"
        d.save()
    check(d)
    return d


def make_default(d):
    if d.status != "ok" or d.read_only:
        raise OpError("Only a working drive that is not read-only can be the default.")
    Drive.objects.exclude(pk=d.pk).update(is_default=False)
    d.is_default = True
    d.save(update_fields=["is_default", "updated"])


def check(d):
    ok, note = storage.drive_ok(d)
    if not ok and d.kind in ("disk", "smb", "nfs") and d.slug:
        try:
            _agent("files_remount", slug=d.slug)
            ok, note = storage.drive_ok(d)
        except OpError:
            pass
    was = d.status
    if d.status != "retired":
        d.status = "ok" if ok else "missing"
    d.status_note, d.checked_at = note[:200], timezone.now()
    if d.kind == "disk" and d.source.startswith("/dev/"):
        try:
            d.health = _agent("files_smart", device=re.sub(r"p?\d+$", "", d.source) if re.search(r"\d$", d.source)
                              else d.source) or {}
        except OpError:
            pass
    d.save(update_fields=["status", "status_note", "checked_at", "health", "updated"])
    if was == "ok" and d.status == "missing":
        _alert("critical", f"File server drive “{d.name}” is not reachable",
               f"{d.status_note}. Files stored on it cannot be opened until it is back.")
    return d


def retire(d):
    if Blob.objects.filter(drive=d).exists():
        raise OpError("Move its files to another drive first (Move files away).")
    if d.kind in ("disk", "smb", "nfs") and d.slug:
        try:
            _agent("files_unmount", slug=d.slug, forget=True)
        except OpError:
            pass
    d.status, d.is_default = "retired", False
    d.save(update_fields=["status", "is_default", "updated"])


def stats(d):
    u = storage.disk_usage(d)
    a = Blob.objects.filter(drive=d).aggregate(b=Sum("size"), s=Sum("stored_size"), n=Count("id"))
    logical = File.objects.filter(blob__drive=d, trashed_at=None).aggregate(b=Sum("size"), n=Count("id"))
    stored = a["s"] or 0
    return {"total": u["total"], "used": u["used"], "free": u["free"], "files_bytes": stored,
            "other_bytes": max(0, u["used"] - stored), "blobs": a["n"] or 0, "files": logical["n"] or 0,
            "logical": logical["b"] or 0, "saved": max(0, (logical["b"] or 0) - (a["b"] or 0)),
            "pct": round(u["used"] * 100 / (u["used"] + u["free"]), 1) if u["used"] + u["free"] else 0,   # like df
            "forecast_days": forecast(d, u)}


def forecast(d, u=None):
    """Days until the drive is full at the pace of the last 30 days (None when it is not growing)."""
    u = u or storage.disk_usage(d)
    rows = list(DriveSnapshot.objects.filter(drive=d, day__gte=timezone.localdate() - datetime.timedelta(days=30))
                .values_list("day", "disk_used"))
    if len(rows) < 3:
        return None
    x0 = rows[0][0]
    xs = [(r[0] - x0).days for r in rows]
    ys = [r[1] for r in rows]
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if not den:
        return None
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den      # bytes per day
    if slope <= 1024 ** 2:
        return None
    return int(max(0, u["free"] - d.reserve_gb * 1024 ** 3) / slope)


def snapshot_all():
    today = timezone.localdate()
    for d in Drive.objects.exclude(status="retired"):
        u = storage.disk_usage(d)
        a = Blob.objects.filter(drive=d).aggregate(s=Sum("stored_size"))
        DriveSnapshot.objects.update_or_create(drive=d, day=today, defaults={
            "used": a["s"] or 0, "disk_used": u["used"], "disk_total": u["total"],
            "files": File.objects.filter(blob__drive=d, trashed_at=None).count()})
        if u["total"] and u["used"] / u["total"] > 0.9:
            _alert("warning", f"File server drive “{d.name}” is {round(u['used'] * 100 / u['total'])}% full",
                   "Add a drive (File server › Drives) or clean up. New files spill to other drives when allowed.")


def move_folder_to(folder, drive, user=None):
    """Every file in the folder (and below) gets its body on `drive`; the folder keeps new files there too."""
    if drive.status != "ok" or drive.read_only:
        raise OpError("Choose a working drive.")
    folder.drive = drive
    folder.save(update_fields=["drive", "updated"])
    moved = 0
    for v in FileVersion.objects.filter(file__folder_id__in=folder_tree_ids(folder, True)).select_related("blob", "file"):
        if v.blob.drive_id == drive.pk:
            continue
        old = v.blob
        new = storage.copy_blob_to(old, drive)
        v.blob = new
        v.save(update_fields=["blob"])
        if v.file.blob_id == old.pk:
            File.objects.filter(pk=v.file_id).update(blob=new)
        storage.drop_ref(old)
        moved += 1
    return moved


def evacuate(d):
    """Move everything off a drive (before retiring it)."""
    target = next((x for x in Drive.objects.filter(status="ok", read_only=False).exclude(pk=d.pk)
                   .order_by("-is_default")), None)
    if target is None:
        raise OpError("Add another drive first: there is nowhere to move the files.")
    moved = 0
    for v in FileVersion.objects.filter(blob__drive=d).select_related("blob", "file"):
        old = v.blob
        new = storage.copy_blob_to(old, target)
        v.blob = new
        v.save(update_fields=["blob"])
        if v.file.blob_id == old.pk:
            File.objects.filter(pk=v.file_id).update(blob=new)
        storage.drop_ref(old)
        moved += 1
    Folder.objects.filter(drive=d).update(drive=None)
    return moved


def drive_json(d, full=True):
    out = {"id": str(d.pk), "name": d.name, "kind": d.kind, "kind_label": d.get_kind_display(), "path": d.path,
           "source": d.source, "encrypted": d.encrypted, "default": d.is_default, "read_only": d.read_only,
           "status": d.status, "note": d.status_note, "color": d.color, "health": d.health or {},
           "checked": d.checked_at.isoformat() if d.checked_at else None, "reserve_gb": d.reserve_gb}
    if full:
        out.update(stats(d))
    return out


def _alert(level, title, message):
    try:
        from apps.monitoring.services import notify
        notify(level, "files", title, message, dedupe_minutes=360)
    except Exception:
        pass
