"""Folder and file operations: names, uploads, versions, moving, copying, trash, share links, activity."""
import datetime
import re
import unicodedata
from pathlib import Path

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .. import media, storage
from ..access import can_use, quota_bytes, used_bytes
from ..models import (BackupEntry, Blob, File, FileEvent, FilesSettings, FileVersion, Folder, ShareLink, Upload)

BAD = re.compile(r'[\x00-\x1f\x7f/\\]')


class OpError(ValueError):
    pass


# ------------------------------------------------------------------ names
def clean_name(name, what="name"):
    name = unicodedata.normalize("NFC", str(name or "")).strip()
    name = BAD.sub("_", name).strip(" .") if name not in (".", "..") else ""
    if not name:
        raise OpError(f"Give it a {what}.")
    if len(name) > 200:
        stem, dot, ext = name.rpartition(".")
        name = (stem[:190 - len(ext)] + dot + ext) if dot and len(ext) < 12 else name[:200]
    return name


def _taken(folder, name, exclude=None):
    f = File.objects.filter(folder=folder, name__iexact=name, trashed_at=None)
    d = Folder.objects.filter(parent=folder, name__iexact=name, trashed_at=None)
    if exclude is not None:
        f, d = f.exclude(pk=exclude.pk), d.exclude(pk=exclude.pk)
    return f.exists() or d.exists()


def free_name(folder, name, exclude=None):
    """"Report.pdf" → "Report (2).pdf" when the folder already has one."""
    if not _taken(folder, name, exclude):
        return name
    stem, dot, ext = name.rpartition(".")
    if not dot or not stem:
        stem, ext, dot = name, "", ""
    for i in range(2, 10000):
        cand = f"{stem} ({i}){dot}{ext}"
        if not _taken(folder, cand, exclude):
            return cand
    raise OpError("Too many files with that name.")


def event(user, action, f=None, folder=None, bytes_=0, via="", name=""):
    FileEvent.objects.create(user=user if (user and user.is_authenticated) else None, action=action, file=f,
                             folder=folder or (f.folder if f else None), bytes=bytes_ or 0, via=via[:10],
                             name=(name or (f.name if f else (folder.name if folder else "")))[:200])


# ------------------------------------------------------------------ folders
def make_folder(parent, name, user, color="", unique=True):
    name = clean_name(name, "folder name")
    if unique:
        name = free_name(parent, name)
    elif _taken(parent, name):
        raise OpError(f"There is already something called “{name}” here.")
    return Folder.objects.create(name=name, parent=parent, owner=user, space=parent.space, color=color[:9])


def ensure_path(root, rel, user):
    """Folders for "Camera/2026/July" under `root`, made when missing (phone backup keeps the phone's layout)."""
    f = root
    for part in [p for p in str(rel or "").replace("\\", "/").split("/") if p.strip() and p not in (".", "..")][:12]:
        part = clean_name(part, "folder name")
        nxt = Folder.objects.filter(parent=f, name__iexact=part, trashed_at=None).first()
        f = nxt or Folder.objects.create(name=part, parent=f, owner=user, space=f.space)
    return f


def breadcrumbs(folder):
    from ..access import chain
    return [{"id": str(f.pk), "name": f.name} for f in reversed(chain(folder))]


def is_inside(folder, maybe_parent):
    from ..access import chain
    return any(f.pk == maybe_parent.pk for f in chain(folder))


def folder_tree_ids(folder, include_trashed=False):
    ids, todo = [], [folder.pk]
    while todo:
        ids += todo
        qs = Folder.objects.filter(parent_id__in=todo)
        if not include_trashed:
            qs = qs.filter(trashed_at=None)
        todo = list(qs.values_list("pk", flat=True))
    return ids


def folder_size(folder):
    from django.db.models import Count, Sum
    ids = folder_tree_ids(folder)
    a = File.objects.filter(folder_id__in=ids, trashed_at=None).aggregate(s=Sum("size"), n=Count("id"))
    return a["s"] or 0, a["n"] or 0, len(ids) - 1


# ------------------------------------------------------------------ uploads
def start_upload(user, folder, name, size, mime="", sha256="", replace=None, via="web", backup=None, backup_key="",
                 link=None, mtime=None):
    s = FilesSettings.get()
    guard(user, via)
    name = clean_name(name, "file name")
    size = int(size)
    if size < 0:
        raise OpError("Bad size.")
    if size > s.max_file_gb * 1024 ** 3:
        raise OpError(f"Files larger than {s.max_file_gb} GB are not accepted (File server settings).")
    if user is not None and user.is_authenticated:
        q = quota_bytes(user)
        if q and used_bytes(user) + size > q:
            raise OpError(f"Not enough space left in your allowance ({q // 1024 ** 3} GB). Delete something or ask "
                          "an administrator for more.")
    drive = storage.pick_drive(folder, size)
    storage.ensure_drive_dirs(drive)
    up = Upload.objects.create(user=user if (user and user.is_authenticated) else None, folder=folder, drive=drive,
                               name=name, size=size, mime=media.mime_of(name, mime), sha256=(sha256 or "")[:64].lower(),
                               replace=replace, via=via[:10], backup=backup, backup_key=backup_key[:500], link=link,
                               mtime=mtime)
    up.tmp_path.parent.mkdir(parents=True, exist_ok=True)
    up.tmp_path.touch()
    return up


def write_chunk(up, offset, stream, length):
    """Append `length` bytes read from `stream` at `offset`. Chunks must come in order; a resend of a chunk the
    box already has is accepted and skipped (the phone lost the answer, not the data)."""
    if up.state != "open":
        raise OpError("This upload is already finished.")
    if offset > up.received:
        raise OpError(f"Missing data: the box has {up.received} bytes, this chunk starts at {offset}.")
    if offset + length > up.size:
        raise OpError("More data than the file size given.")
    skip = up.received - offset
    p = up.tmp_path
    with open(p, "r+b", buffering=4 * 1024 * 1024) as f:
        f.seek(up.received)
        left = length
        while left > 0:
            b = stream.read(min(4 * 1024 * 1024, left))
            if not b:
                break
            left -= len(b)
            if skip > 0:
                cut = min(skip, len(b))
                b, skip = b[cut:], skip - cut
            if b:
                f.write(b)
        f.truncate()
        got = f.tell()
    up.received = got                    # what did arrive of a broken chunk is kept: the resend starts after it
    Upload.objects.filter(pk=up.pk).update(received=got, updated=timezone.now())
    if length and left:
        raise OpError("The connection dropped in the middle of a chunk — send the rest again.")
    return got


def guard(user, via=""):
    """The ransomware shield froze this account: no writes until an admin looks (reading still works)."""
    if via in ("link", "shield") or user is None:
        return
    try:
        from apps.security.services import ransomware
        if ransomware.frozen(user):
            raise Frozen(ransomware.FROZEN_MSG)
    except ImportError:
        return


class Frozen(OpError):
    pass


def _scan(up):
    try:
        from apps.security.services import antimalware
    except ImportError:
        return None
    if up.via == "shield":
        return None
    try:
        return antimalware.check_upload(up)
    except OpError:
        raise
    except Exception:                       # noqa: BLE001 - a broken scanner must not lose the person's file
        import logging
        logging.getLogger("ehs.files").exception("virus check of %s", up.name)
        return None


def _after_scan(f, up, scan):
    if not scan:
        return
    try:
        from apps.security.services import antimalware, ransomware
        antimalware.mark(f, scan)
        ransomware.observe(f, up, scan)
    except Exception:                       # noqa: BLE001
        import logging
        logging.getLogger("ehs.files").exception("after the virus check of %s", f.name)


def _safe_days():
    try:
        from apps.security.models import MalwareSettings
        s = MalwareSettings.get()
        return s.safe_days if s.ransomware else 0
    except Exception:                       # noqa: BLE001
        return 0


def finish_upload(up):
    """The last byte is in: store it (deduplicated, encrypted when the drive is), make or update the File."""
    if up.state == "done" and up.result_id:
        return up.result
    if up.received != up.size:
        raise OpError(f"The file is not complete yet ({up.received} of {up.size} bytes).")
    up.state = "processing"
    up.save(update_fields=["state", "updated"])
    scan = _scan(up)                        # a virus is held here, before it is stored (OpError)
    try:
        try:
            blob, dup = storage.store_file(up.drive, up.tmp_path, up.mime, expect_sha=up.sha256)
        except storage.ChecksumMismatch as e:
            raise OpError(str(e)) from None
        f = _attach(up, blob)
        up.state, up.result = "done", f
        up.save(update_fields=["state", "result", "updated"])
    except Exception as e:
        up.state, up.error = "failed", str(e)[:300]
        up.save(update_fields=["state", "error", "updated"])
        raise
    _after_scan(f, up, scan)
    if not blob.preview:
        from ..tasks import make_previews
        make_previews.delay(str(blob.pk))
    return f


def _attach(up, blob):
    from .backup import record_entry
    with transaction.atomic():
        target = up.replace
        if target is None and up.backup_id:
            target = File.objects.filter(folder=up.folder, name__iexact=up.name, trashed_at=None).first()
            if target is not None and up.backup.entries.filter(file=target).exclude(key_hash=BackupEntry.hash(up.backup_key[:500])).exists():
                target = None                   # another photo of this phone has that name: both stay
        if target is not None and not target.trashed_at:
            f = new_version(target, blob, up.user, note=f"from {up.via}")
        else:
            name = free_name(up.folder, up.name)
            f = File.objects.create(folder=up.folder, name=name, kind=media.kind_of(name, up.mime), mime=up.mime,
                                    size=blob.size, blob=blob, owner=up.user,
                                    taken_at=up.mtime if media.kind_of(name, up.mime) in ("image", "video") else None)
            FileVersion.objects.create(file=f, no=1, blob=blob, size=blob.size, by=up.user)
        if blob.meta:
            media.apply_blob_meta(f, blob)
            f.save()
        if up.mtime and f.blob_id == blob.pk:       # the same folder brought in again: what has this date needs no second look
            f.meta = {**(f.meta or {}), "sent": {"t": int(up.mtime.timestamp()), "b": str(blob.pk)}}
            File.objects.filter(pk=f.pk).update(meta=f.meta)
        if up.backup_id:
            record_entry(up.backup, up.backup_key, f, up.size, up.mtime)
    event(up.user, "upload", f, bytes_=blob.size, via=up.via)
    return f


def new_version(f, blob, user, note="", live=False):
    """live: the content comes from the service the file is linked to (apps/knock)."""
    from apps.knock import hooks
    if f.blob_id == blob.pk:
        storage.drop_ref(blob)              # same content again: nothing new to keep
        return f
    if not live and hooks.locked(f):
        storage.drop_ref(blob)
        raise OpError(hooks.LOCKED)
    f.version_no += 1
    FileVersion.objects.create(file=f, no=f.version_no, blob=blob, size=blob.size, by=user, note=note[:120])
    f.blob, f.size = blob, blob.size
    f.updated = timezone.now()
    f.save()
    keep = FilesSettings.get().versions_kept
    young = timezone.now() - datetime.timedelta(days=_safe_days())
    for old in f.versions.order_by("-no")[keep + 1:]:
        if old.created >= young:            # the ransomware shield: a burst of bad versions can't push out good ones
            continue
        b = old.blob
        old.delete()
        storage.drop_ref(b)
    if not live:
        hooks.saved(f, note)
    return f


def restore_version(f, v, user):
    storage.add_ref(v.blob)
    return new_version(f, v.blob, user, note=f"restored version {v.no}")


def cancel_upload(up):
    up.tmp_path.unlink(missing_ok=True)
    up.delete()


# ------------------------------------------------------------------ copies (no bytes move: same blob)
def copy_file(f, folder, user, name=None, owner=None):
    blob = f.blob
    if blob.drive.status != "ok":
        raise OpError("That file's drive is not reachable.")
    storage.add_ref(blob)
    nf = File.objects.create(folder=folder, name=free_name(folder, clean_name(name or f.name)), kind=f.kind, mime=f.mime,
                             size=f.size, blob=blob, owner=owner or user, taken_at=f.taken_at, width=f.width,
                             height=f.height, duration=f.duration, meta=f.meta, description=f.description)
    FileVersion.objects.create(file=nf, no=1, blob=blob, size=f.size, by=user, note="copy")
    return nf


def copy_folder(src, dest_parent, user, _depth=0):
    if _depth > 30:
        raise OpError("Folders are nested too deep.")
    nf = make_folder(dest_parent, src.name, user, color=src.color)
    for f in src.files.filter(trashed_at=None):
        copy_file(f, nf, user)
    for sub in src.children.filter(trashed_at=None):
        copy_folder(sub, nf, user, _depth + 1)
    return nf


def move_file(f, folder):
    if f.folder_id == folder.pk:
        return f
    f.folder, f.name = folder, free_name(folder, f.name, exclude=f)
    f.save(update_fields=["folder", "name", "updated"])
    return f


def move_folder(d, dest):
    if d.parent_id is None:
        raise OpError("Top folders cannot be moved.")
    if is_inside(dest, d):
        raise OpError("A folder cannot go inside itself.")
    from ..access import top
    if top(dest).pk != top(d).pk:
        space = top(dest).space
        Folder.objects.filter(pk__in=folder_tree_ids(d, True)).update(space=space)
    d.parent, d.name = dest, free_name(dest, d.name, exclude=d)
    d.save(update_fields=["parent", "name", "updated"])
    return d


def rename_file(f, name):
    f.name = free_name(f.folder, clean_name(name), exclude=f) if name.lower() != f.name.lower() else clean_name(name)
    f.kind = media.kind_of(f.name, f.mime)
    f.save(update_fields=["name", "kind", "updated"])
    return f


def rename_folder(d, name):
    if d.parent_id is None and d.space == "personal":
        raise OpError("“My files” keeps its name.")
    name = clean_name(name, "folder name")
    if d.parent_id and name.lower() != d.name.lower():
        name = free_name(d.parent, name, exclude=d)
    d.name = name
    d.save(update_fields=["name", "updated"])
    return d


# ------------------------------------------------------------------ trash
def trash_file(f, user):
    f.trashed_at, f.trashed_by = timezone.now(), user
    f.save(update_fields=["trashed_at", "trashed_by", "updated"])
    ShareLink.objects.filter(file=f).update(revoked=True)


def trash_folder(d, user):
    if d.parent_id is None:
        raise OpError("Top folders cannot be deleted here.")
    d.trashed_at, d.trashed_by = timezone.now(), user
    d.save(update_fields=["trashed_at", "trashed_by", "updated"])


def restore_file(f):
    if f.folder.trashed_at:
        raise OpError("Restore the folder it was in first.")
    f.name, f.trashed_at, f.trashed_by = free_name(f.folder, f.name, exclude=f), None, None
    f.save(update_fields=["name", "trashed_at", "trashed_by", "updated"])


def restore_folder(d):
    d.name, d.trashed_at, d.trashed_by = free_name(d.parent, d.name, exclude=d), None, None
    d.save(update_fields=["name", "trashed_at", "trashed_by", "updated"])


def purge_file(f):
    blobs = [v.blob for v in f.versions.select_related("blob")]
    f.delete()
    for b in blobs:
        storage.drop_ref(b)


def purge_folder(d):
    ids = folder_tree_ids(d, include_trashed=True)
    for f in File.objects.filter(folder_id__in=ids):
        purge_file(f)
    d.delete()


def trash_for(user):
    files = File.objects.filter(trashed_by=user).exclude(trashed_at=None).select_related("folder")
    folders = Folder.objects.filter(trashed_by=user).exclude(trashed_at=None)
    return folders, files


def purge_old(days):
    cut = timezone.now() - datetime.timedelta(days=days)
    n = 0
    for d in Folder.objects.filter(trashed_at__lt=cut):
        purge_folder(d)
        n += 1
    for f in File.objects.filter(trashed_at__lt=cut):
        purge_file(f)
        n += 1
    return n


# ------------------------------------------------------------------ share links
def make_link(user, f=None, folder=None, password="", days=7, max_downloads=None, allow_upload=False,
              allow_download=True, **more):
    from apps.devices.models import encrypt
    s = FilesSettings.get()
    if not s.links_enabled:
        raise OpError("Share links are turned off (File server settings).")
    tok = ShareLink.new_token()
    x = ShareLink(file=f, folder=folder, token_hash=ShareLink.hash(tok), token_enc=encrypt(tok), created_by=user)
    if not (more.get("until") or more.get("minutes")):
        more["days"] = days
    link_options(x, {"password": password, "max_downloads": max_downloads, "upload": allow_upload,
                     "download": allow_download, **more})
    x.save()
    return x


def _yes(v):
    return v not in (False, None, 0, "", "0", "false", "off")


def _count(v, most, what):
    try:
        n = int(v or 0)
    except (TypeError, ValueError):
        raise OpError(f"{what}: give a number.") from None
    if n < 0:
        raise OpError(f"{what}: give a number above zero.")
    return min(n, most) or None


def link_options(x, p):
    """What a visitor of this link may do, for how long and from where. Only what is in `p` changes."""
    from django.contrib.auth.hashers import make_password
    from . import devices
    if p.get("mode"):                                        # one choice instead of three switches
        if p["mode"] not in ("view", "download", "edit"):
            raise OpError("Choose view, download or edit.")
        p = {**p, "download": p["mode"] != "view", "edit": p["mode"] == "edit"}
    if "edit" in p:
        x.allow_edit = _yes(p["edit"])
    if "download" in p:
        x.allow_download = _yes(p["download"])
    if x.allow_edit:
        x.allow_download = True                              # who changes a file has it anyway
    if "upload" in p:
        x.allow_upload = bool(_yes(p["upload"]) and x.folder_id)
    if any(k in p for k in ("until", "minutes", "days")):
        x.expires_at = _link_end(p)
    if "max_downloads" in p:
        x.max_downloads = _count(p["max_downloads"], 1_000_000, "Downloads at most")
    if "max_views" in p:
        x.max_views = _count(p["max_views"], 1_000_000, "Opened at most")
    if "max_devices" in p:
        x.max_devices = _count(p["max_devices"], 1000, "Devices at most")
    if "networks" in p:
        try:
            x.networks = devices.parse_networks(p["networks"])
        except ValueError as e:
            raise OpError(str(e)) from None
    if "password" in p:
        x.password = make_password(str(p["password"])) if p["password"] else ""
    for k in ("watermark", "notify"):
        if k in p:
            setattr(x, k, _yes(p[k]))
    for k, n in (("label", 80), ("note", 300)):
        if k in p:
            setattr(x, k, str(p[k] or "").strip()[:n])


def _link_end(p):
    from django.utils.dateparse import parse_datetime
    most = FilesSettings.get().link_max_days
    now = timezone.now()
    end = None
    if p.get("until"):
        end = parse_datetime(str(p["until"]))
        if end is None:
            raise OpError("That is not a date and time.")
        if timezone.is_naive(end):
            end = timezone.make_aware(end)
        if end <= now:
            raise OpError("Choose a time that is still to come.")
    else:
        try:
            minutes = int(p.get("minutes") or 0) or int(p.get("days") or 0) * 1440
        except (TypeError, ValueError):
            raise OpError("How long should it last?") from None
        if minutes > 0:
            end = now + datetime.timedelta(minutes=min(minutes, 5_256_000))
    if most:
        last = now + datetime.timedelta(days=most)
        end = min(end, last) if end else last
    return end


def link_by_token(tok):
    if not tok or len(tok) > 64:
        return None
    return ShareLink.objects.filter(token_hash=ShareLink.hash(tok)).select_related("file", "folder").first()


# ------------------------------------------------------------------ serialising
def file_json(f, user=None, level=None):
    from ..access import display_name
    starred = user is not None and f.starred_by.filter(pk=user.pk).exists()
    blob = f.blob
    from apps.knock.hooks import badge
    return {
        "id": str(f.pk), "name": f.name, "kind": f.kind, "mime": f.mime, "size": f.size,
        "folder": str(f.folder_id), "created": f.created.isoformat(), "updated": f.updated.isoformat(),
        "taken": f.taken_at.isoformat() if f.taken_at else None, "w": f.width, "h": f.height,
        "duration": f.duration, "owner": display_name(f.owner) if f.owner_id else "", "owner_id": f.owner_id,
        "starred": starred, "version": f.version_no, "description": f.description,
        "thumb": bool(blob and blob.preview == "yes"), "encrypted": bool(blob and blob.encrypted),
        "inline": media.inline_ok(f.mime), "trashed": f.trashed_at.isoformat() if f.trashed_at else None,
        "level": level, "risk": (f.meta or {}).get("risk", ""),
        "held": bool(blob and (blob.meta or {}).get("malware")), "knock": badge(f),
    }


def folder_json(d, level=None, counts=False):
    out = {"id": str(d.pk), "name": d.name, "space": d.space, "color": d.color, "icon": d.icon,
           "parent": str(d.parent_id) if d.parent_id else None, "updated": d.updated.isoformat(),
           "trashed": d.trashed_at.isoformat() if d.trashed_at else None, "level": level,
           "drive": d.drive.name if d.drive_id else None, "description": d.description}
    if counts:
        out["files"] = File.objects.filter(folder=d, trashed_at=None).count()
        out["folders"] = Folder.objects.filter(parent=d, trashed_at=None).count()
    return out


def search(user, q="", kind="", limit=200):
    from ..access import visible_files, visible_folder_ids
    files = visible_files(user)
    if kind:
        files = files.filter(kind=kind)
    folders = Folder.objects.none()
    if q:
        terms = [t for t in q.split() if t][:6]
        for t in terms:
            files = files.filter(Q(name__icontains=t) | Q(description__icontains=t))
        folders = Folder.objects.filter(pk__in=visible_folder_ids(user), trashed_at=None)
        for t in terms:
            folders = folders.filter(name__icontains=t)
    return list(folders[:50]), list(files.select_related("blob", "owner").order_by("-updated")[:limit])


def usage_by_kind(file_qs):
    from django.db.models import Count, Sum
    return {r["kind"]: {"bytes": r["b"] or 0, "files": r["n"]} for r in
            file_qs.values("kind").annotate(b=Sum("size"), n=Count("id"))}


def tmp_dir_size(drive):
    tot = 0
    try:
        for p in Path(drive.root / "tmp").iterdir():
            tot += p.stat().st_size
    except OSError:
        pass
    return tot


def stale_uploads(hours=48):
    cut = timezone.now() - datetime.timedelta(hours=hours)
    n = 0
    for up in Upload.objects.filter(updated__lt=cut).exclude(state="done").select_related("drive"):
        cancel_upload(up)
        n += 1
    Upload.objects.filter(state="done", updated__lt=cut).delete()
    return n


def user_can_use(user):
    return can_use(user)


def blob_for_drive_stats():
    from django.db.models import Count, Sum
    return {str(r["drive"]): {"bytes": r["b"] or 0, "stored": r["s"] or 0, "blobs": r["n"]}
            for r in Blob.objects.values("drive").annotate(b=Sum("size"), s=Sum("stored_size"), n=Count("id"))}
