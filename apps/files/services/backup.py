"""Phone backup: a folder or album on the phone kept in a folder on the server.

The phone sends the list of what it has ({key, size, mtime}; size 0 = "not known", e.g. a gallery photo); the box answers with the keys it is missing or
that changed; the phone uploads only those (resumable), each upload naming its backup set and key. Deleting a photo
on the phone never deletes the server copy — that is the point of a backup.
"""
import datetime

from django.utils import timezone

from ..models import BackupEntry, BackupSet
from .ops import OpError, clean_name, ensure_path, make_folder

MAX_PLAN = 20000


def create(user, name, folder, source="folder", source_ref="", device=None, auto=True, wifi_only=True,
           charging_only=False, new_folder=""):
    if new_folder:
        folder = make_folder(folder, new_folder, user)
    return BackupSet.objects.create(user=user, device=device, device_name=device.name if device else "web",
                                    name=clean_name(name or folder.name, "backup name")[:80], source=source,
                                    source_ref=(source_ref or "")[:500], folder=folder, auto=bool(auto),
                                    wifi_only=bool(wifi_only), charging_only=bool(charging_only))


def plan(bs, items):
    """Which of the phone's files does the box still need?"""
    if not isinstance(items, list):
        raise OpError("Send a list of files.")
    if len(items) > MAX_PLAN:
        raise OpError(f"Send at most {MAX_PLAN} files per request.")
    keys = {}
    for it in items:
        try:
            k = str(it["key"])[:500]
            keys[BackupEntry.hash(k)] = (k, int(it.get("size") or 0), int(it.get("mtime") or 0))
        except (KeyError, TypeError, ValueError):
            continue
    have = {e.key_hash: e for e in BackupEntry.objects.filter(backup=bs, key_hash__in=list(keys))
            .select_related("file")}
    need = []
    for h, (k, size, mtime) in keys.items():
        e = have.get(h)
        if e is None or e.file is None or e.file.trashed_at or (size and e.size != size) or (mtime and e.mtime and mtime != e.mtime):
            need.append(k)
    bs.last_run = timezone.now()
    bs.last_status = f"{len(need)} to send of {len(keys)}"
    bs.save(update_fields=["last_run", "last_status", "updated"])
    return need, len(keys)


def target_folder(bs, rel, user):
    return ensure_path(bs.folder, rel, user) if rel else bs.folder


def record_entry(bs, key, f, size, mtime):
    ts = int(mtime.timestamp()) if isinstance(mtime, datetime.datetime) else int(mtime or 0)
    BackupEntry.objects.update_or_create(backup=bs, key_hash=BackupEntry.hash(key),
                                         defaults={"key": key[:500], "size": size, "mtime": ts, "file": f})


def report(bs, sent=0, failed=0, note=""):
    from django.db.models import Count, Sum
    a = BackupEntry.objects.filter(backup=bs, file__isnull=False, file__trashed_at=None) \
        .aggregate(n=Count("id"), b=Sum("size"))
    bs.files, bs.bytes = a["n"] or 0, a["b"] or 0
    bs.last_run = timezone.now()
    if not failed:
        bs.last_ok = bs.last_run
    bs.last_status = (note or (f"{sent} sent" + (f", {failed} failed" if failed else "") if sent or failed
                               else "Up to date"))[:200]
    bs.save(update_fields=["files", "bytes", "last_run", "last_ok", "last_status", "updated"])
    return bs


def backup_json(bs):
    return {"id": str(bs.pk), "name": bs.name, "source": bs.source, "source_ref": bs.source_ref,
            "folder": str(bs.folder_id), "folder_name": bs.folder.name, "auto": bs.auto, "wifi_only": bs.wifi_only,
            "charging_only": bs.charging_only, "paused": bs.paused, "device": bs.device_name,
            "device_id": str(bs.device_id) if bs.device_id else None,
            "last_run": bs.last_run.isoformat() if bs.last_run else None,
            "last_ok": bs.last_ok.isoformat() if bs.last_ok else None, "status": bs.last_status,
            "files": bs.files, "bytes": bs.bytes}
