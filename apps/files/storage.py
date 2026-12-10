"""
Where bytes go. Nothing outside this module touches a drive's directory.

Layout on every drive:   <mount>/ehs-files/blobs/ab/cd/<blob id>     one stored body
                         <mount>/ehs-files/thumbs/<blob id>-s|m       small / medium previews
                         <mount>/ehs-files/tmp/<upload id>.part       uploads on their way in
                         <mount>/ehs-files/.ehs-drive                 marker: proves the drive is really mounted

Encrypted bodies (drives with encryption on): "EHSF1" + 8-byte nonce prefix, then the plain text in 1 MiB chunks,
each sealed with AES-256-GCM (nonce = prefix + chunk number, associated data = blob id + chunk number + last-chunk
flag, so chunks cannot be swapped, dropped or cut short). Every blob has its own random key, itself encrypted with
the box's secret. Any byte range can be read without decrypting the rest — videos seek and resume normally.
"""
import base64
import hashlib
import io
import os
import shutil
import struct
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.db.models import F

MAGIC = b"EHSF1"
CHUNK = 1024 * 1024
TAG = 16
HEADER = len(MAGIC) + 8
MARKER = ".ehs-drive"


class StorageError(RuntimeError):
    pass


# ------------------------------------------------------------------ drives
def default_box_path():
    return str(Path(settings.DATA_DIR) / "files")


def ensure_drive_dirs(drive):
    root = drive.root
    for sub in ("blobs", "thumbs", "tmp"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    m = root / MARKER
    try:
        mark = m.read_text().strip()
    except OSError:
        mark = ""
    if mark != str(drive.id):
        from .models import Drive
        try:
            known = bool(mark) and Drive.objects.filter(pk=mark).exists()
        except Exception:                       # not even an id: not ours
            known = False
        if not known:                           # new, or left behind by a drive that was removed
            m.write_text(f"{drive.id}\n")
    return root


def drive_ok(drive):
    """Mounted, ours and writable? A disk that did not mount leaves an empty directory behind: writing into it
    would fill the box's own disk, so the marker file must be there."""
    root = drive.root
    try:
        mark = (root / MARKER).read_text().strip()
    except OSError:
        return False, "not mounted or not reachable"
    if mark != str(drive.id):
        return False, "a different drive is mounted here"
    if drive.read_only:
        return True, "read only"
    try:
        probe = root / "tmp" / ".probe"
        probe.write_bytes(b"ok")
        probe.unlink()
    except OSError as e:
        return False, f"cannot write: {e.strerror or e}"
    return True, ""


def disk_usage(drive):
    try:
        u = shutil.disk_usage(drive.path)
        return {"total": u.total, "used": u.used, "free": u.free}
    except OSError:
        return {"total": 0, "used": 0, "free": 0}


def default_drive():
    from .models import Drive
    d = Drive.objects.filter(is_default=True).exclude(status="retired").first() or \
        Drive.objects.exclude(status="retired").first()
    if d is None:
        d = Drive.objects.create(name="Box disk", kind="local", path=default_box_path(), is_default=True, slug="box")
    try:
        ensure_drive_dirs(d)
    except OSError:
        pass
    return d


def writable_drives():
    from .models import Drive
    return [d for d in Drive.objects.filter(status="ok", read_only=False)]


def _system_disk(drive):
    """Is this drive on the same disk as the box itself (its database, logs, updates)?"""
    try:
        return os.stat(drive.path).st_dev == os.stat(settings.DATA_DIR).st_dev
    except OSError:
        return drive.kind == "local"


def reserve_bytes(drive):
    """Space the file server never uses on a drive. On the box's own disk: at least 10% and 5 GB, so uploads can
    never fill the disk the database needs (a full disk stops the database, and the box with it)."""
    r = drive.reserve_gb * 1024 ** 3
    if _system_disk(drive):
        total = disk_usage(drive)["total"]
        r = max(r, int(total * 0.10), 5 * 1024 ** 3)
    return r


def pending_bytes(drive):
    """Bytes still to arrive for uploads already started on this drive (they will need the room too)."""
    from django.db.models import F, Sum
    from .models import Upload
    return Upload.objects.filter(drive=drive, state__in=("open", "processing")) \
        .aggregate(s=Sum(F("size") - F("received")))["s"] or 0


def free_for_files(drive):
    u = disk_usage(drive)
    return max(0, u["free"] - reserve_bytes(drive) - pending_bytes(drive))


def pick_drive(folder, size=0):
    """The drive a new file in `folder` goes to: the folder's (or the nearest folder above with one), the owner's,
    or the default — unless it is too full and spill-over is on, then the writable drive with the most room."""
    from .models import FilesSettings, Member
    want, f = None, folder
    while f is not None and want is None:
        want = f.drive
        f = f.parent
    if want is None and folder is not None:
        top = folder
        while top.parent_id:
            top = top.parent
        if top.owner_id:
            m = Member.objects.filter(user_id=top.owner_id).select_related("drive").first()
            want = m.drive if m else None
    if want is None or want.status != "ok" or want.read_only:
        want = default_drive()
    full = disk_usage(want)
    tight = full["total"] and (full["used"] + size) / full["total"] > 0.92
    if (tight or free_for_files(want) < size) and FilesSettings.get().spill_over:
        best = max(writable_drives(), key=free_for_files, default=None)
        if best is not None and free_for_files(best) > size:
            want = best
    if free_for_files(want) < size:
        raise StorageError("There is not enough free space for this file. On the box's own disk the file server "
                           "always leaves 10% free for the system — add a drive (File server › Drives).")
    return want


# ------------------------------------------------------------------ keys
def _wrap(key):
    from apps.devices.models import encrypt
    return encrypt(base64.b64encode(key).decode())


def _unwrap(blob):
    from apps.devices.models import decrypt
    raw = decrypt(blob.key_enc)
    if not raw:
        raise StorageError("This file's key cannot be read (was the box's secret changed?).")
    return base64.b64decode(raw)


def _aad(blob_id, i, last):
    return blob_id.bytes + struct.pack(">IB", i, 1 if last else 0)


def _nonce(prefix, i):
    return prefix + struct.pack(">I", i)


def blob_path(blob):
    return blob.drive.root / blob.rel


# ------------------------------------------------------------------ writing
def hash_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(4 * CHUNK), b""):
            h.update(b)
    return h.hexdigest()


class ChecksumMismatch(StorageError):
    pass


def store_file(drive, tmp_path, mime="", expect_sha=""):
    """Turn a finished upload into a Blob on `drive`: reuse an identical one (deduplication), otherwise move it in
    place (plain drives) or encrypt it into place. The upload is read once: on an encrypted drive the fingerprint
    is taken while encrypting. The temporary file is gone afterwards either way."""
    from .models import Blob
    tmp_path = Path(tmp_path)
    size = tmp_path.stat().st_size
    blob = Blob(drive=drive, size=size, mime=mime[:120], encrypted=drive.encrypted, refs=1)
    dest = drive.root / blob.rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = None
    if blob.encrypted:
        key = os.urandom(32)
        blob.key_enc = _wrap(key)
        part = Path(str(dest) + ".part")
        sha = _encrypt_file(tmp_path, part, key, blob.id)        # one read: encrypt + fingerprint
    else:
        sha = hash_file(tmp_path)
    if expect_sha and sha != expect_sha:
        tmp_path.unlink(missing_ok=True)
        if part:
            part.unlink(missing_ok=True)
        raise ChecksumMismatch("The file arrived damaged (checksum differs). Send it again.")
    with transaction.atomic():
        same = Blob.objects.select_for_update().filter(drive=drive, sha256=sha, size=size).first()
        if same and blob_path(same).exists():
            Blob.objects.filter(pk=same.pk).update(refs=F("refs") + 1)
            tmp_path.unlink(missing_ok=True)
            if part:
                part.unlink(missing_ok=True)
            same.refresh_from_db()
            return same, True
    blob.sha256 = sha
    if part:
        os.replace(part, dest)
        tmp_path.unlink(missing_ok=True)
    else:
        os.replace(tmp_path, dest)                                 # same disk: a rename, no copy
    blob.stored_size = dest.stat().st_size
    blob.save()
    return blob, False


def store_bytes(drive, data, mime=""):
    tmp = drive.root / "tmp" / f"mem-{os.urandom(8).hex()}.part"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_bytes(data)
    return store_file(drive, tmp, mime)


def _encrypt_file(src, out, key, blob_id):
    """Encrypt `src` into `out` in 1 MiB chunks; returns the plain text's SHA-256 (taken in the same pass)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    a = AESGCM(key)
    prefix = os.urandom(8)
    size = Path(src).stat().st_size
    n = max(1, -(-size // CHUNK))
    h = hashlib.sha256()
    with open(src, "rb", buffering=4 * CHUNK) as fi, open(out, "wb", buffering=4 * CHUNK) as fo:
        fo.write(MAGIC + prefix)
        for i in range(n):
            b = fi.read(CHUNK)
            h.update(b)
            fo.write(a.encrypt(_nonce(prefix, i), b, _aad(blob_id, i, i == n - 1)))
        fo.flush()
        os.fsync(fo.fileno())
    return h.hexdigest()


def add_ref(blob):
    from .models import Blob
    Blob.objects.filter(pk=blob.pk).update(refs=F("refs") + 1)


def drop_ref(blob):
    """One file version less uses this blob; the last one out deletes the body and its previews."""
    from .models import Blob
    if blob is None:
        return
    with transaction.atomic():
        b = Blob.objects.select_for_update().filter(pk=blob.pk).first()
        if b is None:
            return
        if b.refs > 1:
            Blob.objects.filter(pk=b.pk).update(refs=F("refs") - 1)
            return
        if b.files.exists() or b.versions.exists():      # still used somewhere: never delete under a file
            Blob.objects.filter(pk=b.pk).update(refs=max(1, b.files.count() + b.versions.count()))
            return
        path = blob_path(b)
        b.delete()
    for p in (path, *thumb_paths(blob)):
        try:
            p.unlink()
        except OSError:
            pass


def copy_blob_to(blob, drive):
    """The same content on another drive (moving a folder to a new drive)."""
    tmp = drive.root / "tmp" / f"mv-{os.urandom(8).hex()}.part"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    with open_blob(blob) as src, open(tmp, "wb") as dst:
        shutil.copyfileobj(src, dst, 4 * CHUNK)
    return store_file(drive, tmp, blob.mime)[0]


# ------------------------------------------------------------------ reading
class _PlainReader(io.RawIOBase):
    def __init__(self, path):
        self.f = open(path, "rb")

    def readable(self):
        return True

    def seekable(self):
        return True

    def seek(self, pos, whence=0):
        return self.f.seek(pos, whence)

    def tell(self):
        return self.f.tell()

    def read(self, n=-1):
        return self.f.read(n)

    def readinto(self, b):
        return self.f.readinto(b)

    def close(self):
        self.f.close()
        super().close()


class _CryptReader(io.RawIOBase):
    """Seekable reader over an encrypted blob: decrypts only the chunks it is asked for."""

    def __init__(self, blob):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        self.blob, self.size, self.pos = blob, blob.size, 0
        self.a = AESGCM(_unwrap(blob))
        self.f = open(blob_path(blob), "rb")
        head = self.f.read(HEADER)
        if head[:len(MAGIC)] != MAGIC:
            raise StorageError("damaged file (unknown format)")
        self.prefix = head[len(MAGIC):]
        self.n = max(1, -(-self.size // CHUNK))
        self._ci, self._cd = -1, b""

    def readable(self):
        return True

    def seekable(self):
        return True

    def seek(self, pos, whence=0):
        self.pos = {0: pos, 1: self.pos + pos, 2: self.size + pos}[whence]
        return self.pos

    def tell(self):
        return self.pos

    def _chunk(self, i):
        if i != self._ci:
            self.f.seek(HEADER + i * (CHUNK + TAG))
            ct = self.f.read(CHUNK + TAG)
            try:
                self._cd = self.a.decrypt(_nonce(self.prefix, i), ct, _aad(self.blob.id, i, i == self.n - 1))
            except Exception:
                raise StorageError("This file is damaged or was tampered with.") from None
            self._ci = i
        return self._cd

    def read(self, n=-1):
        if self.pos >= self.size:
            return b""
        want = self.size - self.pos if n is None or n < 0 else min(n, self.size - self.pos)
        out = bytearray()
        while want > 0:
            i, off = divmod(self.pos, CHUNK)
            c = self._chunk(i)[off:off + want]
            if not c:
                break
            out += c
            self.pos += len(c)
            want -= len(c)
        return bytes(out)

    def readinto(self, b):
        d = self.read(len(b))
        b[:len(d)] = d
        return len(d)

    def close(self):
        self.f.close()
        super().close()


def open_blob(blob):
    if not blob_path(blob).exists():
        raise StorageError("This file's drive is not reachable right now.")
    return _CryptReader(blob) if blob.encrypted else _PlainReader(blob_path(blob))


def read_bytes(blob, limit=None):
    with open_blob(blob) as r:
        return r.read(limit if limit else -1)


# ------------------------------------------------------------------ previews (encrypted like their file)
def thumb_paths(blob):
    root = blob.drive.root / "thumbs"
    return [root / f"{blob.id.hex}-s", root / f"{blob.id.hex}-m"]


def save_thumb(blob, size, data):
    p = blob.drive.root / "thumbs" / f"{blob.id.hex}-{size}"
    p.parent.mkdir(parents=True, exist_ok=True)
    if blob.encrypted:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        nonce = os.urandom(12)
        data = MAGIC + nonce + AESGCM(_unwrap(blob)).encrypt(nonce, data, blob.id.bytes + size.encode())
    tmp = Path(str(p) + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, p)


def load_thumb(blob, size):
    p = blob.drive.root / "thumbs" / f"{blob.id.hex}-{size}"
    try:
        data = p.read_bytes()
    except OSError:
        return None
    if blob.encrypted:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        try:
            data = AESGCM(_unwrap(blob)).decrypt(data[5:17], data[17:], blob.id.bytes + size.encode())
        except Exception:
            return None
    return data
