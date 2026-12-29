"""Zip files: make them from any files and folders, look inside (also a zip in a zip), take out all or some of it, add to
one, remove from one. Zips with a password are written with AES-256 (7-Zip, WinRAR, WinZip and macOS tools open them).
Tar archives (.tar, .tar.gz, .tar.bz2, .tar.xz) are read the same way.

An archive from outside is never trusted: names cannot leave the folder they are unpacked into, links and devices in a
tar are skipped, and what claims to unpack to far more than it is (a "zip bomb") is refused — counted while unpacking,
not taken from what the archive says."""
import io
import os
import tarfile
import tempfile
import zipfile
import zlib
from pathlib import Path

from django.utils import timezone

from .. import media, storage
from ..access import quota_bytes, used_bytes
from ..models import File, FilesSettings, FileVersion
from . import ops
from .ops import OpError

ENTRIES_MAX = 20000
RATIO = 200                                  # unpacked : packed, beyond 200 MB
NEST_MAX = 5
SEP = "!/"                                   # "photos/old.zip!/2019/a.jpg": a.jpg in the zip old.zip
TAR = (".tar", ".tgz", ".tar.gz", ".tbz2", ".tar.bz2", ".txz", ".tar.xz")
ZIPS = (".zip", ".jar", ".apk", ".epub", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".cbz", ".kmz")
DAMAGED = (zipfile.BadZipFile, tarfile.TarError, zlib.error, EOFError, ValueError, KeyError, NotImplementedError, OSError)


class NeedPassword(OpError):
    pass


def is_archive(name):
    return name.lower().endswith(TAR + (".zip", ".jar", ".apk", ".epub", ".cbz", ".kmz"))


def _aes():
    try:
        import pyzipper
        return pyzipper
    except ImportError:
        raise OpError("Zips with a password need an update of the box's software first (System › Updates).") from None


# ------------------------------------------------------------------ new files made by a tool
def room_for(user, size):
    q = quota_bytes(user)
    if q and used_bytes(user) + size > q:
        raise OpError(f"Not enough space left in your allowance ({q // 1024 ** 3} GB). Delete something or ask an "
                      "administrator for more.")
    if size > FilesSettings.get().max_file_gb * 1024 ** 3:
        raise OpError(f"Files larger than {FilesSettings.get().max_file_gb} GB are not accepted (File server settings).")


def temp(folder, size):
    """(drive, path) for a file being made: on the drive it will stay on."""
    drive = storage.pick_drive(folder, size)
    storage.ensure_drive_dirs(drive)
    return drive, drive.root / "tmp" / f"tool-{os.urandom(8).hex()}.part"


def keep(user, folder, name, drive, tmp, via="tool", replace=None, note=""):
    """The finished temporary file becomes a file of the file server (or a new version of `replace`)."""
    size = Path(tmp).stat().st_size
    room_for(user, size)
    name = ops.clean_name(name, "file name")
    mime = media.mime_of(name)
    from types import SimpleNamespace
    up = SimpleNamespace(user=user, folder=folder, drive=drive, name=name, size=size, mime=mime, via=via, tmp_path=Path(tmp),
                         pk=None, id=None, replace=replace, backup=None, backup_id=None, link=None, link_id=None, mtime=None, state="", error="", save=lambda **_k: None)
    scan = ops._scan(up)                               # what comes out of an archive is checked like an upload
    blob, _dup = storage.store_file(drive, tmp, mime)
    if replace is not None:
        f = ops.new_version(replace, blob, user, note=note or "changed by a tool")
    else:
        f = File.objects.create(folder=folder, name=ops.free_name(folder, name), kind=media.kind_of(name, mime), mime=mime,
                                size=blob.size, blob=blob, owner=user)
        FileVersion.objects.create(file=f, no=1, blob=blob, size=blob.size, by=user)
        if blob.meta:
            media.apply_blob_meta(f, blob)
            f.save()
    if scan:                                           # (the ransomware watch looks at uploads, not at the box's own tools)
        from apps.security.services import antimalware
        antimalware.mark(f, scan)
    ops.event(user, "upload" if replace is None else "edit", f, bytes_=blob.size, via=via)
    if not blob.preview:
        from ..tasks import make_previews
        make_previews.delay(str(blob.pk))
    return f


# ------------------------------------------------------------------ making
def unique(entries):
    """Two entries of the same name in one zip: the second becomes "name (2)"."""
    seen, out = set(), []
    for p, f in entries:
        q, i = p, 2
        while q.lower() in seen:
            head, slash, last = p.rpartition("/")
            stem, dot, ext = last.rpartition(".")
            q = head + slash + (f"{stem} ({i}).{ext}" if dot and stem else f"{last} ({i})")
            i += 1
        seen.add(q.lower())
        out.append((q, f))
    return out


def _writer(path, password, level, mode="w"):
    if password:
        z = _aes().AESZipFile(path, mode, allowZip64=True, compression=zipfile.ZIP_DEFLATED, encryption=_aes().WZ_AES)
        z.setpassword(password.encode())
        z.setencryption(_aes().WZ_AES, nbits=256)
        return z
    return zipfile.ZipFile(path, mode, allowZip64=True, compression=zipfile.ZIP_DEFLATED, compresslevel=level or None)


def _put(z, path, f, level, tick):
    packed = level == 0 or (f.kind in ("image", "video", "audio", "archive") and media.ext_of(f.name) not in ("bmp", "svg", "tar", "wav", "tif", "tiff"))
    info = getattr(z, "zipinfo_cls", zipfile.ZipInfo)(path, date_time=max(timezone.localtime(f.updated).timetuple()[:6], (1980, 1, 1, 0, 0, 0)))
    info.compress_type = zipfile.ZIP_STORED if packed else zipfile.ZIP_DEFLATED
    if not packed and level:
        try:
            info.compress_level = level              # Python 3.13+
        except AttributeError:
            info._compresslevel = level
    with storage.open_blob(f.blob) as r, z.open(info, "w", force_zip64=f.size > 2 ** 31 - 1) as w:
        while True:
            b = r.read(1024 * 1024)
            if not b:
                break
            w.write(b)
            tick(len(b))


def make(user, entries, dirs, folder, name, password="", level=6, tick=lambda n: None):
    """entries: [(path in the zip, File)]; dirs: folders that are empty and should still be there."""
    entries = unique([(p, f) for p, f in entries if not (f.blob.meta or {}).get("malware")])
    if not entries and not dirs:
        raise OpError("There is nothing to put into the zip.")
    size = sum(f.size for _, f in entries)
    drive, tmp = temp(folder, size + 512 * len(entries))
    if not name.lower().endswith(".zip"):
        name += ".zip"
    try:
        with _writer(tmp, password, level) as z:
            for d in dirs:
                z.writestr(d.rstrip("/") + "/", b"")
            for p, f in entries:
                _put(z, p, f, level, tick)
        return keep(user, folder, name, drive, tmp)
    finally:
        Path(tmp).unlink(missing_ok=True)


def rewrite(user, f, drop=(), add=(), password="", tick=lambda n: None):
    """The same zip with some entries taken out and files added → a new version of it (the one before stays)."""
    if not f.name.lower().endswith(".zip"):
        raise OpError("Only .zip files can be changed. Unpack the archive and zip it again.")
    drop = [d for d in drop if d]
    gone = lambda n: any(n == d or n.rstrip("/") == d.rstrip("/") or n.startswith(d.rstrip("/") + "/") for d in drop)  # noqa: E731
    drive, tmp = temp(f.folder, f.size + sum(x.size for _, x in add))
    try:
        with opened(f.blob, f.name, "", password) as src:
            locked = any(e["locked"] for e in src.entries)
            if locked and not password:
                raise NeedPassword("This zip has a password. Type it first.")
            here = {e["path"].lower() for e in src.entries if not gone(e["path"])}
            count = Budget(f.size)
            with _writer(tmp, password if locked else "", 6) as z:
                for e in src.entries:
                    if gone(e["path"]):
                        continue
                    if e["dir"]:
                        z.writestr(e["path"].rstrip("/") + "/", b"")
                        continue
                    info = getattr(z, "zipinfo_cls", zipfile.ZipInfo)(e["path"], date_time=e["at"])
                    info.compress_type = zipfile.ZIP_STORED if e["packed"] >= e["size"] else zipfile.ZIP_DEFLATED
                    with src.open(e) as r, z.open(info, "w", force_zip64=e["size"] > 2 ** 31 - 1) as w:
                        for b in chunks(r):
                            count(len(b))
                            w.write(b)
                            tick(len(b))
                for p, x in unique(list(add)):
                    q, i = p, 2
                    while q.lower() in here:
                        stem, dot, ext = p.rpartition(".")
                        q, i = (f"{stem} ({i}).{ext}" if dot and stem else f"{p} ({i})"), i + 1
                    here.add(q.lower())
                    _put(z, q, x, 6, tick)
        return keep(user, f.folder, f.name, drive, tmp, replace=f, note="contents changed")
    except DAMAGED as e:
        if isinstance(e, OpError):
            raise
        raise _broken(e) from e
    finally:
        Path(tmp).unlink(missing_ok=True)


# ------------------------------------------------------------------ reading
def chunks(r, n=256 * 1024):
    while True:
        b = r.read(n)
        if not b:
            return
        yield b


class Budget:
    """Counts what really comes out. More than 200 times the archive (and over 200 MB) is not a real archive."""

    def __init__(self, packed):
        self.max = max(200 * 1024 * 1024, packed * RATIO)
        self.n = 0

    def __call__(self, n):
        self.n += n
        if self.n > self.max:
            raise OpError("This archive unpacks to far more than is normal. It is stopped to protect the box.")


def _broken(e):
    t = str(e).lower()
    if "password" in t:
        return NeedPassword("That password does not open this archive." if "bad" in t or "incorrect" in t else "This archive has a password. Type it first.")
    if isinstance(e, NotImplementedError):
        return OpError("This archive is packed in a way the box cannot read.")
    return OpError("This archive is damaged and cannot be read.")


class _Zip:
    def __init__(self, fileobj, password):
        self.z = zipfile.ZipFile(fileobj)
        infos = self.z.infolist()
        self.aes = any(i.compress_type == 99 for i in infos)
        if self.aes:
            self.z = _aes().AESZipFile(fileobj)
            infos = self.z.infolist()
        self.pw = password.encode() if password else None
        self.total = len(infos)
        self.entries = [{"path": i.filename.replace("\\", "/"), "size": i.file_size, "packed": i.compress_size, "dir": i.is_dir(),
                         "locked": bool(i.flag_bits & 1), "at": i.date_time if i.date_time[1] and i.date_time[2] else (1980, 1, 1, 0, 0, 0),
                         "_i": i} for i in infos[:ENTRIES_MAX]]

    def open(self, e):
        if e["locked"] and not self.pw:
            raise NeedPassword("This archive has a password. Type it first.")
        try:
            return self.z.open(e["_i"], pwd=self.pw if e["locked"] else None)
        except RuntimeError as err:
            raise _broken(err) from None

    def close(self):
        self.z.close()


class _Tar:
    def __init__(self, fileobj, _password):
        self.t = tarfile.open(fileobj=fileobj, mode="r:*")
        self.entries, self.total = [], 0
        for m in self.t:
            self.total += 1
            if len(self.entries) < ENTRIES_MAX and (m.isfile() or m.isdir()):       # links and devices are left out
                at = timezone.datetime.fromtimestamp(max(m.mtime, 315532800)).timetuple()[:6]
                self.entries.append({"path": m.name.lstrip("./") if m.name.startswith("./") else m.name, "size": m.size, "packed": m.size,
                                     "dir": m.isdir(), "locked": False, "at": at, "_i": m})
            if self.total > ENTRIES_MAX * 5:
                raise OpError("There are too many files in this archive.")

    def open(self, e):
        return self.t.extractfile(e["_i"])

    def close(self):
        self.t.close()


class opened:
    """with opened(blob, name, "photos/old.zip!/sub.zip", password) as a: a.entries, a.open(entry)
    `inner` names archives inside the archive, one in the other."""

    def __init__(self, blob, name, inner="", password=""):
        self.blob, self.name, self.password = blob, name, password
        self.inner = [p for p in str(inner or "").split(SEP) if p]
        if len(self.inner) > NEST_MAX:
            raise OpError("That is nested too deep.")
        self.stack = []

    def _open(self, fileobj, name):
        kind = _Tar if name.lower().endswith(TAR) else _Zip
        a = kind(fileobj, self.password)
        self.stack.append(a)
        return a

    def __enter__(self):
        if (self.blob.meta or {}).get("malware"):
            raise OpError("Shield holds this file: a virus was found in it.")
        try:
            base = io.BufferedReader(storage.open_blob(self.blob), 1 << 17)
            self.stack.append(base)
            a = self._open(base, self.name)
            count = Budget(self.blob.size)
            for p in self.inner:
                e = find(a, p)
                spool = tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024)
                self.stack.append(spool)
                with a.open(e) as r:
                    for b in chunks(r):
                        count(len(b))
                        spool.write(b)
                spool.seek(0)
                a = self._open(spool, p)
            return a
        except OpError:
            self.__exit__()
            raise
        except (*DAMAGED, RuntimeError) as e:
            self.__exit__()
            raise _broken(e) from e

    def __exit__(self, *exc):
        for x in reversed(self.stack):
            try:
                x.close()
            except Exception:                            # noqa: BLE001
                pass
        self.stack = []


def find(a, path):
    for e in a.entries:
        if e["path"] == path and not e["dir"]:
            return e
    raise OpError("That is not in the archive.")


def listing(blob, name, inner="", password=""):
    with opened(blob, name, inner, password) as a:
        return {"entries": [{"path": e["path"], "size": e["size"], "dir": e["dir"], "locked": e["locked"], "archive": is_archive(e["path"]),
                             "at": "%04d-%02d-%02dT%02d:%02d" % tuple(e["at"][:5])} for e in a.entries],
                "total": a.total, "locked": any(e["locked"] for e in a.entries),
                "bytes": sum(e["size"] for e in a.entries), "cut": a.total > len(a.entries)}


def read_one(blob, name, inner, path, password="", limit=64 * 1024 * 1024):
    """One file of the archive in memory (to look at it, or to save it on the computer)."""
    with opened(blob, name, inner, password) as a:
        out = io.BytesIO()
        try:
            with a.open(find(a, path)) as r:
                for b in chunks(r):
                    out.write(b)
                    if out.tell() > limit:
                        raise OpError(f"That file is larger than {limit // 1024 ** 2} MB. Unpack it into a folder instead.")
        except (*DAMAGED, RuntimeError) as e:
            if isinstance(e, OpError):
                raise
            raise _broken(e) from e
        return out.getvalue()


def _parts(path):
    """The folders and the name an entry gets here. ".." and drive letters are dropped: nothing leaves the folder."""
    return [p for p in str(path).replace("\\", "/").split("/") if p.strip(" .") and not (len(p) == 2 and p[1] == ":")]


def extract(user, f, dest, inner="", password="", only=None, tick=lambda n: None):
    """Unpack into `dest`. only: paths of files or folders (none = everything). → (files made, skipped names)"""
    made, skipped, folders = [], [], {}
    want = [p.rstrip("/") for p in (only or [])]
    with opened(f.blob, f.name, inner, password) as a:
        rows = [e for e in a.entries if not want or any(e["path"].rstrip("/") == w or e["path"].startswith(w + "/") for w in want)]
        if not rows:
            raise OpError("There is nothing to unpack.")
        room_for_all = sum(e["size"] for e in rows)
        q = quota_bytes(user)
        if q and used_bytes(user) + room_for_all > q:
            raise OpError("Unpacked, this is more than what is left of your space. Take out only what you need.")
        # what was chosen comes out where you see it: "a/b/c.txt" chosen inside "a/b" becomes "c.txt"
        base = os.path.commonpath([w.rpartition("/")[0] for w in want]) if want else ""
        count = Budget(f.size)
        try:
            for e in rows:
                parts = _parts(e["path"][len(base):] if base and e["path"].startswith(base) else e["path"])
                if not parts:
                    continue
                key = tuple(parts if e["dir"] else parts[:-1])
                if key not in folders:
                    folders[key] = ops.ensure_path(dest, "/".join(key), user) if key else dest
                if e["dir"]:
                    continue
                drive, tmp = temp(folders[key], e["size"])
                try:
                    with a.open(e) as r, open(tmp, "wb") as w:
                        for b in chunks(r, 1024 * 1024):
                            count(len(b))
                            w.write(b)
                            tick(len(b))
                    try:
                        made.append(keep(user, folders[key], parts[-1], drive, tmp))
                    except ops.Frozen:
                        raise
                    except OpError as err:                # a virus in one file does not stop the others
                        skipped.append(f"{parts[-1]}: {err}")
                finally:
                    Path(tmp).unlink(missing_ok=True)
        except (*DAMAGED, RuntimeError) as e:
            if isinstance(e, OpError):
                raise
            raise _broken(e) from e
    if not made and skipped:
        raise OpError(skipped[0])
    return made, skipped
