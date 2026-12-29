"""Documents, spreadsheets and presentations are files of the file server: shared, versioned, encrypted like any other.

Their content is JSON (.ehdoc, .ehsheet, .ehslides, .ehdesign). Saving while you work keeps one version for your session (a save
within 10 minutes of your last one replaces it); a new session, or another person, starts a new version — so the
file's history (Files › Details › Versions) holds real steps, not every keystroke.
"""
import datetime
import json

from django.db import transaction
from django.utils import timezone

from apps.files import access, media, storage
from apps.files.models import File, FileVersion, Folder
from apps.files.services import ops

KINDS = {"doc": ".ehdoc", "sheet": ".ehsheet", "slides": ".ehslides", "design": ".ehdesign"}
EXT_KIND = {v.lstrip("."): k for k, v in KINDS.items()}
MIME = "application/json"
SESSION = datetime.timedelta(minutes=10)
MAX_BYTES = 40 * 1024 * 1024


class OfficeError(ValueError):
    pass


def _guard(user, via=""):
    """The ransomware shield froze this account: saving waits for an admin (Shield › Malware protection)."""
    try:
        ops.guard(user, via)
    except ops.Frozen as e:
        raise OfficeError(str(e)) from None


def kind_of(f):
    ext = media.ext_of(f.name)
    if ext == "xlsx" and f.pk:
        from apps.knock.hooks import in_sheets
        return "sheet" if in_sheets(f) else ""
    return EXT_KIND.get(ext, "")


def native(f):
    return media.ext_of(f.name) in EXT_KIND


def editor_url(f):
    k = kind_of(f)
    return f"/files/office/{k}/{f.pk}/" if k else ""


def get_file(user, fid, need="view"):
    import uuid
    try:
        uuid.UUID(str(fid))
    except ValueError:
        raise OfficeError("That file is gone.")
    f = File.objects.filter(pk=fid, trashed_at=None).select_related("folder", "blob", "blob__drive").first()
    if f is None:
        raise OfficeError("That file is gone (or not shared with you).")
    lv = access.file_level(user, f)
    if not access.can(lv, "view"):
        raise OfficeError("That file is gone (or not shared with you).")
    if need != "view" and not access.can(lv, need):
        raise PermissionError("You can only view this file.")
    return f, lv


def folder_for(user, fid=None):
    """Where a new file goes: the folder asked for when the person may add there, else their own files."""
    if fid:
        d = Folder.objects.filter(pk=fid, trashed_at=None).first()
        if d is not None and access.can(access.folder_level(user, d), "edit"):
            return d
    return access.personal_root(user)


def _store(folder, data, mime):
    drive = storage.pick_drive(folder, len(data))
    storage.ensure_drive_dirs(drive)
    blob, _same = storage.store_bytes(drive, data, mime)
    return blob


def create(user, folder, name, data, mime=MIME, via="office"):
    """A new file in `folder` (any kind: an office JSON, a PDF made by the PDF tools…). → File"""
    if len(data) > MAX_BYTES * 4:
        raise OfficeError("That is too large.")
    _guard(user)
    name = ops.free_name(folder, ops.clean_name(name))
    blob = _store(folder, data, mime)
    with transaction.atomic():
        f = File.objects.create(folder=folder, name=name, kind=media.kind_of(name, mime), mime=mime, size=blob.size,
                                blob=blob, owner=user)
        FileVersion.objects.create(file=f, no=1, blob=blob, size=blob.size, by=user)
    ops.event(user, "upload", f, bytes_=blob.size, via=via)
    return f


def new_office(user, folder, kind, name, content):
    if kind not in KINDS:
        raise OfficeError("Unknown kind of document.")
    name = (name or "Untitled").strip()
    if not name.lower().endswith(KINDS[kind]):
        name += KINDS[kind]
    return create(user, folder, name, dump(content))


def dump(content):
    return json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode()


def load(f):
    raw = storage.read_bytes(f.blob) if f.size else b"{}"
    if not native(f):
        from apps.knock import book
        return book.load(raw)
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        raise OfficeError("This file is damaged (it is not an EasyOffice document).")
    return data if isinstance(data, dict) else {}


def save(f, user, content, rev=None, note="editing", via="office"):
    """Save new content. rev: the version the editor started from — when someone else saved since, refuse (the editor
    offers to reload or to save a copy). → (file, rev)"""
    from apps.knock import hooks
    if hooks.locked(f):
        raise OfficeError(hooks.LOCKED)
    if native(f):
        data = dump(content)
    else:                                                         # a questionnaire from Kura: only the cells that changed
        from apps.knock import book
        data = book.patch(storage.read_bytes(f.blob), content)
    if len(data) > MAX_BYTES:
        raise OfficeError("This document is larger than 40 MB. Split it, or move pictures into Files.")
    _guard(user, via)
    with transaction.atomic():
        f = File.objects.select_for_update().get(pk=f.pk)
        if rev is not None and int(rev) != f.version_no:
            last = f.versions.select_related("by").first()
            who = (last.by.get_full_name() or last.by.username) if last and last.by else "someone"
            raise Conflict(f"{who} saved this file while you were working on it.")
        blob = _store(f.folder, data, MIME if native(f) else f.mime)
        last = f.versions.first()
        now = timezone.now()
        if (last and last.no == f.version_no and last.by_id == getattr(user, "pk", None) and last.note == note[:120]
                and now - last.updated < SESSION):                   # the same editing session: one version
            old = last.blob
            if old.pk != blob.pk:
                FileVersion.objects.filter(pk=last.pk).update(blob=blob, size=blob.size, updated=now)
                f.blob, f.size, f.updated = blob, blob.size, now
                f.save(update_fields=["blob", "size", "updated"])
                storage.drop_ref(old)
                hooks.saved(f, note)
            else:
                storage.drop_ref(blob)
        else:
            ops.new_version(f, blob, user, note=note)
            f.refresh_from_db()
    return f, f.version_no


class Conflict(OfficeError):
    pass
