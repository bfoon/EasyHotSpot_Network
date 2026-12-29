"""Plain text files (notes, lists, settings, code, Markdown, CSV…) changed in the browser. Every save is a version."""
import datetime

from django.db import transaction
from django.utils import timezone

from .. import media, storage
from ..models import File, FileVersion
from . import ops

EXT = {"txt", "md", "log", "csv", "tsv", "json", "xml", "yml", "yaml", "ini", "conf", "cfg", "toml", "env", "py", "js", "ts",
       "html", "css", "sh", "sql", "java", "kt", "dart", "c", "cpp", "h", "go", "rs", "php", "rb", "srt", "vtt", "rsc", "svg",
       "ics", "vcf", "geojson", "gpx", "kml"}
MAX = 2 * 1024 * 1024
SESSION = datetime.timedelta(minutes=10)


def editable(f):
    return media.ext_of(f.name) in EXT and f.size <= MAX


def read(f):
    """→ (text, how it is written) — the encoding and line ends are kept when it is saved again"""
    raw = storage.read_bytes(f.blob) if f.size else b""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        enc = "utf-16"
    elif raw.startswith(b"\xef\xbb\xbf"):
        enc = "utf-8-sig"
    elif b"\x00" in raw[:8192]:
        raise ops.OpError("This looks like a binary file, not text.")
    else:
        enc = "utf-8"
    try:
        text = raw.decode(enc)
    except UnicodeDecodeError:
        enc = "cp1252"
        text = raw.decode(enc, "replace")
    crlf = "\r\n" in text
    return text.replace("\r\n", "\n"), {"enc": enc, "crlf": crlf}


def save(f, user, text, rev, note="edited here", via="web"):
    if not editable(f):
        raise ops.OpError("This file cannot be changed as text.")
    ops.guard(user, via)
    text = str(text).replace("\r\n", "\n")
    _old, how = read(f)
    data = (text.replace("\n", "\r\n") if how["crlf"] else text)
    try:
        data = data.encode(how["enc"])
    except UnicodeEncodeError:                               # a letter the old encoding does not have
        data = data.encode("utf-8")
    if len(data) > MAX:
        raise ops.OpError("Text files up to 2 MB can be changed here.")
    return store(f, user, data, rev, note, via)


def store(f, user, data, rev, note, via="web"):
    """New content of a file. A sitting of work by the same person is one version. → File"""
    with transaction.atomic():
        f = File.objects.select_for_update().get(pk=f.pk)
        if rev is not None and int(rev) != f.version_no:
            raise Changed("Someone else saved this file while you were working on it. Copy your text, then reload.")
        from apps.knock import hooks
        if hooks.locked(f):
            raise ops.OpError(hooks.LOCKED)
        drive = storage.pick_drive(f.folder, len(data))
        storage.ensure_drive_dirs(drive)
        blob, _same = storage.store_bytes(drive, data, f.mime)
        last, now = f.versions.first(), timezone.now()
        if (last and last.no == f.version_no and last.no > 1 and last.note == note[:120] and last.by_id == getattr(user, "pk", None)
                and now - last.updated < SESSION):
            old = last.blob
            if old.pk == blob.pk:
                storage.drop_ref(blob)
                return f
            FileVersion.objects.filter(pk=last.pk).update(blob=blob, size=blob.size, updated=now)
            f.blob, f.size, f.updated = blob, blob.size, now
            f.save(update_fields=["blob", "size", "updated"])
            storage.drop_ref(old)
            hooks.saved(f, note)
        else:
            f = ops.new_version(f, blob, user, note=note)
            ops.event(user if via != "link" else None, "edit", f, bytes_=blob.size, via=via)
    return f


class Changed(ops.OpError):
    pass
