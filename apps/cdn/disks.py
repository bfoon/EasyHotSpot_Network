"""The disks lent to the TapTap CDN.

Every file lives whole on one disk (`CdnObject.disk`). The owner chooses the disks and how much of each to lend; the box
does the rest:

- **placement**: popular files (updates, apps, what customers ask for) go to the fastest disk, big quiet ones to the
  biggest; a disk is never filled below what it must keep free.
- **health**: a disk whose marker is gone (unplugged, not mounted) is "not there" — its files are not offered until it
  is back; after an hour TapTap is told they are gone. A disk whose SMART health fails is emptied onto the others.
- **tidying**, when the line is quiet: a disk being removed is emptied first (its files move, or are dropped when no
  other disk has room); a popular file on a slow disk moves to the fast one.

Pieces are encrypted with TapTap's keys, which live only in memory: a disk taken out of the box reads as noise.
"""
import logging
import os
import shutil
import tempfile
import threading
import time
from datetime import timedelta

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from .models import CdnDisk, CdnObject, CdnSettings

log = logging.getLogger("ehs.cdn")

GB = 1 << 30
TAG = 16                                   # what encryption adds to every piece
MARKER = ".ehs-cdn-disk"
LOW_DISK = 2 * GB                          # never below this much free on any disk
MISSING_GRACE = timedelta(hours=1)         # a disk away longer than this: TapTap is told its files are gone
SMART_EVERY = timedelta(hours=6)
BENCH_MB = 32
HOT_HITS = 3                               # customers' downloads in a week that make a file popular
USABLE = ("ok", "draining", "failing")     # files can still be read from these


class DiskError(RuntimeError):
    pass


def default_path():
    return os.environ.get("EHS_CDN_DIR") or str(settings.DATA_DIR / "cdn")


# ─────────────────────────── the pool: one Store over many disks ───────────────────────────
class Pool:
    """Encrypted pieces over the CDN's disks: <disk>/<oid[:2]>/<oid>/<n>. Same calls as core.Store."""

    def __init__(self):
        self._lock = threading.Lock()
        self._where = {}
        self._roots = []
        self._at = 0.0

    def _refresh(self, force=False):
        if time.monotonic() - self._at < (1 if force else 30):
            return                                   # forced: at most once a second (a fill asks for every piece)
        roots = {d.pk: d.path for d in CdnDisk.objects.filter(status__in=USABLE)}
        where = {oid: roots[dk] for oid, dk in CdnObject.objects.exclude(disk=None).values_list("oid", "disk_id")
                 if dk in roots}
        with self._lock:
            self._where, self._roots, self._at = where, list(roots.values()), time.monotonic()

    def forget(self):
        self._at = 0.0

    def root(self, oid):
        self._refresh()
        r = self._where.get(oid)
        if r is None:
            self._refresh(force=True)
            r = self._where.get(oid)
        if r is None:                                # not placed (filled before it had a disk): look for it
            r = next((x for x in self._roots if os.path.isdir(os.path.join(x, oid[:2], oid))), None)
        return r

    def dir(self, oid):
        r = self.root(oid)
        return os.path.join(r, oid[:2], oid) if r else None

    def path(self, oid, i):
        d = self.dir(oid)
        return os.path.join(d, str(int(i))) if d else None

    def _read(self, oid, i, data):
        """A piece's bytes (data=True) or whether it is there. A miss looks once more with what the database says
        now: a file moved, or a disk changed in another process."""
        for again in (False, True):
            d = self.dir(oid)
            if d:
                p = os.path.join(d, str(int(i)))
                try:
                    if not data:
                        if os.path.exists(p):
                            return True
                    else:
                        with open(p, "rb") as f:
                            return f.read()
                except OSError:
                    pass
            if not again:
                self._refresh(force=True)
        return None if data else False

    def has(self, oid, i):
        return self._read(oid, i, False)

    def get(self, oid, i):
        return self._read(oid, i, True)

    def put(self, oid, i, data):
        r = self.root(oid)
        if not r or not os.path.isdir(r):
            raise OSError(f"no CDN disk for {oid[:12]} (not placed, or its disk is not there)")
        _write(os.path.join(r, oid[:2], oid), i, data)

    def count(self, oid):
        d = self.dir(oid)
        try:
            return sum(1 for n in os.listdir(d) if n.isdigit()) if d else 0
        except OSError:
            return 0

    def drop(self, oid):
        d = self.dir(oid)
        if d:
            shutil.rmtree(d, ignore_errors=True)

    def used(self):
        return sum(used_bytes(d) for d in CdnDisk.objects.exclude(status="missing"))

    def free(self):
        return sum(room(d) for d in CdnDisk.objects.filter(status="ok"))

    def place(self, o):
        """The disk `o` is filled on (chosen now if it has none). None: no disk has room for it."""
        d = place(o)
        self.forget()
        return d


def _write(d, i, data):
    os.makedirs(d, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".p")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, os.path.join(d, str(int(i))))


_POOL = Pool()


def pool():
    return _POOL


# ─────────────────────────── how full, how fast ───────────────────────────
def used_bytes(d):
    """What the CDN keeps on `d`, from the database (walking millions of pieces every sync would wear the disk)."""
    total = 0
    for size, chunk, have, state in CdnObject.objects.filter(disk=d).exclude(state="dropped") \
            .values_list("size", "chunk", "have", "state"):
        pieces = max(1, -(-size // chunk)) if size else 0
        total += size + TAG * pieces if state == "ready" else have * (chunk + TAG)
    return total


def disk_usage(d):
    try:
        u = shutil.disk_usage(d.path)
        return {"total": u.total, "used": u.used, "free": u.free}
    except OSError:
        return {"total": 0, "used": 0, "free": 0}


def system_disk(d):
    try:
        return os.stat(d.path).st_dev == os.stat(settings.DATA_DIR).st_dev
    except OSError:
        return d.kind == "box"


def keep_bytes(d, u=None):
    """What must stay free on that disk: the owner's choice, never under 2 GB — and a tenth of the box's own disk,
    which the hotspot, its database and its logs need."""
    u = u or disk_usage(d)
    k = max(d.keep_free_gb * GB, LOW_DISK)
    if system_disk(d):
        k = max(k, int(u["total"] * 0.10))
    return k


def room(d, u=None):
    """Bytes the CDN may still put on `d`: within what is lent, and leaving what must stay free."""
    if d.status != "ok":
        return 0
    u = u or disk_usage(d)
    return max(0, min(d.space_gb * GB - used_bytes(d), u["free"] - keep_bytes(d, u)))


def total_gb():
    return sum(CdnDisk.objects.filter(status__in=("ok", "missing")).values_list("space_gb", flat=True))


def speed(d):
    """How fast it reads, MB/s: measured, else a guess from what it is."""
    if d.read_mbps:
        return d.read_mbps
    return 400 if d.ssd else 120 if d.ssd is False else 80


def roles():
    """{disk id: "hot" | "bulk" | "any"} for the working disks. The owner's choice wins. "auto" disks, when the
    fastest is clearly faster (2×) than the slowest: the fast ones (at least half the fastest's speed) keep popular
    files, the slow ones big quiet files. All alike: any file anywhere, by room."""
    ds = list(CdnDisk.objects.filter(status="ok"))
    out = {d.pk: d.role if d.role != "auto" else "any" for d in ds}
    autos = [d for d in ds if d.role == "auto"]
    if len(ds) < 2 or not autos:
        return out
    fastest = max(ds, key=speed)
    slowest = min(ds, key=speed)
    if speed(fastest) < 2 * speed(slowest):
        return out                                   # all alike: files simply spread by room
    for d in autos:
        out[d.pk] = "hot" if 2 * speed(d) >= speed(fastest) else "bulk"
    return out


def hot(o, now=None):
    """A file customers or the updater want soon: on the fast disk."""
    now = now or timezone.now()
    if o.priority >= 100 or o.kind in ("release", "app"):
        return True
    return o.hits >= HOT_HITS and bool(o.last_used) and o.last_used >= now - timedelta(days=7)


def heat(o):
    return (o.priority >= 100) * 1000 + o.hits + (50 if o.kind in ("release", "app") else 0)


def left_to_fill(o):
    return max(0, o.size - (o.have or 0) * o.chunk) + TAG * max(1, o.pieces)


def place(o, avoid=None):
    """Choose `o`'s disk (kept when it already has a working one). None: no disk has room."""
    if o.disk_id and avoid is None:
        d = CdnDisk.objects.filter(pk=o.disk_id).first()
        if d and d.status == "ok":
            return d
        if d and d.status == "missing":
            return None                              # wait for it: its pieces are there
    need = left_to_fill(o)
    cands = [d for d in CdnDisk.objects.filter(status="ok").exclude(pk=getattr(avoid, "pk", None))
             if room(d) >= need]
    if not cands:
        return None
    r = roles()
    want = "hot" if hot(o) else "bulk"
    pref = [d for d in cands if r.get(d.pk) == want] or [d for d in cands if r.get(d.pk) == "any"] or cands
    best = max(pref, key=lambda d: (room(d) / max(1, d.space_gb * GB), speed(d)))
    if avoid is None:
        if o.disk_id and o.disk_id != best.pk:
            _remove_dir(o)                           # a start on a disk that went away: begins again here
        CdnObject.objects.filter(pk=o.pk).update(disk=best)
        o.disk = best
    return best


def _remove_dir(o):
    d = CdnDisk.objects.filter(pk=o.disk_id).first()
    if d and d.status in USABLE:
        shutil.rmtree(os.path.join(d.path, o.oid[:2], o.oid), ignore_errors=True)


# ─────────────────────────── is it there, is it well ───────────────────────────
def marker_ok(d):
    try:
        with open(os.path.join(d.path, MARKER)) as f:
            return f.read().strip() == str(d.pk)
    except OSError:
        return False


def mark(d):
    """Write its marker: from now on, a folder without it is a disk that is not there (an unmounted disk leaves an
    empty folder, and filling that would fill the box's own disk)."""
    if not os.path.isdir(d.path):
        raise DiskError("The box cannot reach that folder.")
    try:
        with open(os.path.join(d.path, MARKER), "w") as f:
            f.write(f"{d.pk}\n")
        probe = os.path.join(d.path, ".probe")
        with open(probe, "wb") as f:
            f.write(b"ok")
        os.unlink(probe)
    except OSError as e:
        raise DiskError(f"The box cannot write there: {e.strerror or e}") from None
    CdnDisk.objects.filter(pk=d.pk).update(marked=True)
    d.marked = True


def check(d, now=None, smart=True):
    """Is it there (its marker), writable, healthy? Updates its status; → the disk."""
    now = now or timezone.now()
    was = d.status
    there = marker_ok(d)
    if not there and not d.marked and d.kind in ("box", "folder"):
        try:                                         # the CDN's folder from before disks could be chosen
            if d.kind == "box":
                os.makedirs(d.path, mode=0o700, exist_ok=True)
            mark(d)
            there = True
        except (OSError, DiskError):
            pass
    if not there:
        if d.status != "missing":
            d.health = {**d.health, "before": d.status}
            d.status, d.missing_since = "missing", now
            d.note = "Not there — unplugged, or it did not mount. Its files come back with it."
            log.warning("cdn: disk %s is not there", d.name)
            _alert("warning", "TapTap CDN: a disk is not there", f"{d.name} is unplugged or did not mount. Its "
                                                               f"files are not offered until it is back.")
        if d.missing_since and now - d.missing_since > MISSING_GRACE:
            gone = CdnObject.objects.filter(disk=d, state__in=("ready", "filling", "queued"))
            if gone.exists():
                gone.update(state="dropped", have=0, disk=None, dropped_reported=False,
                            error="Its disk was away for over an hour.")
    else:
        if was == "missing":
            before = d.health.pop("before", "ok")
            d.status = before if before in ("ok", "draining", "failing") else "ok"
            d.missing_since = None
            d.note = "" if d.status == "ok" else d.note
            _came_back(d)
            log.info("cdn: disk %s is back", d.name)
        if smart and d.device and (not d.checked_at or now - d.checked_at >= SMART_EVERY):
            _smart(d)
    d.checked_at = now if there else d.checked_at
    CdnDisk.objects.filter(pk=d.pk).update(status=d.status, missing_since=d.missing_since, note=d.note[:200],
                                           health=d.health, checked_at=d.checked_at)
    return d


def _came_back(d):
    """Pieces of files now kept elsewhere (or dropped while it was away) are removed; the others are counted again."""
    mine = {o.oid: o for o in CdnObject.objects.filter(disk=d)}
    try:
        for top in os.listdir(d.path):
            if len(top) != 2:
                continue
            for oid in os.listdir(os.path.join(d.path, top)):
                if oid not in mine:
                    shutil.rmtree(os.path.join(d.path, top, oid), ignore_errors=True)
    except OSError:
        pass
    for o in mine.values():
        n = sum(1 for x in _ls(os.path.join(d.path, o.oid[:2], o.oid)) if x.isdigit())
        if o.state == "ready" and n < o.pieces:
            CdnObject.objects.filter(pk=o.pk).update(state="queued", have=n, error="Some pieces were missing.")


def _ls(p):
    try:
        return os.listdir(p)
    except OSError:
        return []


def _smart(d):
    try:
        from agent.client import call
        h = call("files_smart", timeout=40, device=d.device) or {}
    except Exception as e:                           # noqa: BLE001 — no agent here: health unknown
        log.debug("cdn: SMART for %s: %s", d.name, e)
        return
    h = {k: v for k, v in h.items() if k in ("available", "passed", "temp", "hours", "reallocated", "pending", "wear")}
    d.health = {**{k: v for k, v in d.health.items() if k == "before"}, **h}
    bad = h.get("passed") is False or (h.get("pending") or 0) > 0 or (h.get("reallocated") or 0) > 50 \
        or (h.get("wear") or 0) >= 95
    if bad and d.status == "ok":
        d.status = "failing"
        d.note = "Its health check (SMART) warns it may fail: no new files, and what it keeps moves to the others."
        log.warning("cdn: disk %s is failing — emptying it", d.name)
        _alert("warning", "TapTap CDN: a disk may fail", f"{d.name}: its health check warns. The box moves the "
                                                            f"CDN's files off it — replace it when you can.")


def _alert(level, title, message):
    try:
        from apps.monitoring.services import notify
        notify(level, "cdn", title, message, dedupe_minutes=360)
    except Exception:                                # noqa: BLE001 — the page shows it anyway
        pass


def check_all(now=None, smart=True):
    for d in CdnDisk.objects.all():
        check(d, now, smart=smart)
    _POOL.forget()


def bench(d):
    """Write and read 32 MB on it: MB/s both ways (what the box serves from it)."""
    if not marker_ok(d):
        raise DiskError("That disk is not there.")
    p = os.path.join(d.path, ".bench")
    block = os.urandom(1 << 20)
    try:
        t = time.monotonic()
        with open(p, "wb") as f:
            for _ in range(BENCH_MB):
                f.write(block)
            f.flush()
            os.fsync(f.fileno())
        w = BENCH_MB / max(0.001, time.monotonic() - t)
        with open(p, "rb") as f:
            try:
                os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)   # read the disk, not the memory
            except (AttributeError, OSError):
                pass
            t = time.monotonic()
            while f.read(1 << 20):
                pass
        r = BENCH_MB / max(0.001, time.monotonic() - t)
    except OSError as e:
        raise DiskError(f"The box cannot write there: {e.strerror or e}") from None
    finally:
        try:
            os.unlink(p)
        except OSError:
            pass
    d.read_mbps, d.write_mbps, d.benched_at = int(min(r, 99999)), int(min(w, 99999)), timezone.now()
    CdnDisk.objects.filter(pk=d.pk).update(read_mbps=d.read_mbps, write_mbps=d.write_mbps, benched_at=d.benched_at)
    return d


# ─────────────────────────── moving files, emptying disks ───────────────────────────
def move(o, dst):
    """Copy `o`'s pieces to `dst`, then switch it over and remove the old ones. Readers keep the old copy meanwhile."""
    src = CdnDisk.objects.get(pk=o.disk_id)
    a = os.path.join(src.path, o.oid[:2], o.oid)
    b = os.path.join(dst.path, o.oid[:2], o.oid)
    tmp = os.path.join(dst.path, o.oid[:2], f".moving-{o.oid}")
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, mode=0o700)
    try:
        for n in _ls(a):
            if n.isdigit():
                shutil.copyfile(os.path.join(a, n), os.path.join(tmp, n))
        if sum(1 for n in _ls(tmp) if n.isdigit()) != sum(1 for n in _ls(a) if n.isdigit()):
            raise OSError("not every piece was copied")
        shutil.rmtree(b, ignore_errors=True)
        os.replace(tmp, b)
    except OSError:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    CdnObject.objects.filter(pk=o.pk).update(disk=dst)
    _POOL.forget()
    shutil.rmtree(a, ignore_errors=True)
    log.info("cdn: %s moved from %s to %s", o.name, src.name, dst.name)


def tidy(budget_s=120, now=None):
    """When the line is quiet: empty the disks being removed or failing, then bring one popular file to the fast
    disk. → what was done, in words."""
    from . import core as K
    end = time.monotonic() + budget_s
    did = []
    for d in CdnDisk.objects.filter(status__in=("draining", "failing")):
        for o in CdnObject.objects.filter(disk=d).exclude(state="dropped").order_by("-priority", "-hits"):
            if time.monotonic() > end:
                return did
            if o.state != "ready":                    # half-filled: it simply starts again elsewhere
                _remove_dir(o)
                CdnObject.objects.filter(pk=o.pk).update(disk=None, have=0, state="queued")
                continue
            dst = place(o, avoid=d)
            try:
                if dst is None:
                    raise OSError("no room")
                move(o, dst)
                did.append(f"moved {o.name} to {dst.name}")
            except OSError:
                K.drop(o, _POOL)
                CdnObject.objects.filter(pk=o.pk).update(disk=None)
                did.append(f"dropped {o.name} (no room elsewhere)")
        if d.status == "draining" and not CdnObject.objects.filter(disk=d).exclude(state="dropped").exists():
            did.append(finish_removal(d))
    if time.monotonic() > end:
        return did
    r = roles()
    hots = [d for d in CdnDisk.objects.filter(status="ok") if r.get(d.pk) == "hot"]
    bulks = [d for d in CdnDisk.objects.filter(status="ok") if r.get(d.pk) == "bulk"]
    if hots and bulks:
        hot_ids, bulk_ids = [d.pk for d in hots], [d.pk for d in bulks]
        want = [o for o in CdnObject.objects.filter(state="ready", disk__in=bulk_ids) if hot(o, now)]
        want.sort(key=heat, reverse=True)
        for o in want[:1]:
            dst = next((d for d in hots if room(d) >= left_to_fill(o) + o.size), None)
            if dst is None:                           # make room: the coldest file on the fast disk goes to a big one
                cold = sorted((x for x in CdnObject.objects.filter(state="ready", disk__in=hot_ids)
                               if not hot(x, now)), key=heat)
                if cold:
                    big = place(cold[0], avoid=CdnDisk.objects.get(pk=cold[0].disk_id))
                    if big is not None and big.pk in bulk_ids:
                        move(cold[0], big)
                        did.append(f"moved {cold[0].name} to {big.name} (quiet file)")
                continue
            move(o, dst)
            did.append(f"moved {o.name} to {dst.name} (popular file)")
    return did


def finish_removal(d):
    """The last file has left: the disk is released (a disk the box mounted for the CDN is unmounted, safe to unplug)."""
    for top in _ls(d.path):                         # only what the CDN put there
        if len(top) == 2 and all(c in "0123456789abcdef" for c in top):
            shutil.rmtree(os.path.join(d.path, top), ignore_errors=True)
    for n in (MARKER, ".bench", ".probe"):
        try:
            os.unlink(os.path.join(d.path, n))
        except OSError:
            pass
    try:
        os.rmdir(d.path)                             # only when nothing else is in it
    except OSError:
        pass
    if d.kind == "disk" and d.slug:
        try:
            from agent.client import call
            call("files_unmount", timeout=90, slug=d.slug, forget=True)
        except Exception as e:                       # noqa: BLE001
            log.warning("cdn: unmounting %s: %s", d.name, e)
    name = d.name
    d.delete()
    _sync_total()
    return f"{name} was emptied and released"


def _sync_total():
    s = CdnSettings.get()
    t = total_gb()
    if s.space_gb != t:
        CdnSettings.objects.filter(pk=s.pk).update(space_gb=t)


# ─────────────────────────── adding a disk ───────────────────────────
def _agent(cmd, timeout=60, **kw):
    from agent.client import AgentError, call
    try:
        return call(cmd, timeout=timeout, **kw)
    except AgentError as e:
        raise DiskError(str(e)) from None


def system_disks():
    """What the box sees (the root agent's list): disks, their partitions, which can be used."""
    return _agent("files_disks", timeout=30) or []


def _device_of(path, listing):
    """The disk a folder is on (for SMART and SSD), from the agent's list: the longest mount that contains it."""
    best, dev, ssd, rm = "", "", None, False
    for dk in listing:
        for p in [dk] + list(dk.get("parts") or []):
            for m in p.get("mounts") or []:
                if m and (path == m or path.startswith(m.rstrip("/") + "/")) and len(m) > len(best):
                    best, dev, ssd, rm = m, dk.get("path") or "", dk.get("ssd"), bool(dk.get("removable"))
    return dev, ssd, rm


def _new(name, kind, path, source, space_gb, keep_free_gb=5, slug="", listing=None):
    if CdnDisk.objects.filter(path=path).exclude(status="draining").exists():
        raise DiskError("That disk is already in the CDN.")
    try:
        listing = listing if listing is not None else system_disks()
    except DiskError:
        listing = []
    dev, ssd, rm = _device_of(path, listing)
    d = CdnDisk.objects.create(name=(name or "Disk").strip()[:60], kind=kind, path=path, source=source[:300],
                               device=dev, slug=slug, space_gb=max(1, int(space_gb or 1)),
                               keep_free_gb=max(0, int(keep_free_gb or 0)), ssd=ssd, removable=rm)
    try:
        mark(d)
        bench(d)
    except DiskError:
        d.delete()
        raise
    check(d)
    _sync_total()
    _POOL.forget()
    return d


def add_box(space_gb, keep_free_gb=5, name="Box disk"):
    path = default_path()
    os.makedirs(path, mode=0o700, exist_ok=True)
    return _new(name, "box", path, "The box's own disk", space_gb, keep_free_gb)


def add_drive(drive_id, space_gb, keep_free_gb=5):
    from apps.files.models import Drive
    dr = Drive.objects.filter(pk=drive_id, kind__in=("disk", "local")).exclude(status="retired").first()
    if not dr:
        raise DiskError("Choose a working File-server drive on this box (not a network share).")
    _agent("files_local_dir", path=dr.path, folder="ehs-cdn")
    return _new(dr.name, "drive", os.path.join(dr.path, "ehs-cdn"), f"File-server drive “{dr.name}”", space_gb,
                keep_free_gb)


def add_device(name, device, space_gb, keep_free_gb=5, erase=False, confirm_size=None, fstype="ext4"):
    """A disk (or partition) seen by the box, mounted for the CDN. erase=True formats it: its size, typed back in
    GB, confirms that."""
    listing = system_disks()
    hit = None
    for dk in listing:
        if dk["path"] == device:
            hit = (dk, dk)
        for p in dk.get("parts") or []:
            if p["path"] == device:
                hit = (dk, p)
    if hit is None:
        raise DiskError("The box does not see that disk (unplugged?).")
    dk, it = hit
    if dk.get("system") or not it.get("usable"):
        raise DiskError("That disk is in use by the system or already mounted.")
    if erase and str(confirm_size or "").strip() != str(round(it["size"] / 1e9)):
        raise DiskError(f"To erase it, type its size in GB ({round(it['size'] / 1e9)}).")
    slug = _slug(name)
    res = _agent("files_prepare", timeout=1900, device=device, slug=slug, format=bool(erase), fstype=fstype,
                 label=slug[:16], folder="ehs-cdn")
    what = " ".join(x for x in (dk.get("model") or "", f"{round(it['size'] / 1e9)} GB") if x)
    try:
        return _new(name or what, "disk", os.path.join(res["path"], "ehs-cdn"), f"{what} ({device})", space_gb,
                    keep_free_gb, slug=slug, listing=system_disks())
    except DiskError:
        _agent("files_unmount", slug=slug, forget=True)
        raise


def add_folder(name, path, space_gb, keep_free_gb=5):
    """A folder on a disk that is already mounted (e.g. /mnt/data)."""
    path = os.path.normpath((path or "").strip())
    if not path.startswith("/"):
        raise DiskError("Give the folder's full path, e.g. /mnt/data.")
    _agent("files_local_dir", path=path, folder="ehs-cdn")
    return _new(name or os.path.basename(path) or path, "folder", os.path.join(path, "ehs-cdn"),
                f"Folder {path}", space_gb, keep_free_gb)


def _slug(name):
    from django.utils.text import slugify
    base = "cdn-" + ((slugify(name or "") or "disk")[:20].strip("-") or "disk")
    s, i = base, 2
    while CdnDisk.objects.filter(slug=s).exists():
        s, i = f"{base}-{i}", i + 1
    return s[:30]


def remove(d, now_drop=False):
    """Stop using `d`: its files move to the other disks when the line is quiet (or are dropped right away)."""
    if now_drop:
        from . import core as K
        for o in CdnObject.objects.filter(disk=d).exclude(state="dropped"):
            K.drop(o, _POOL)
            CdnObject.objects.filter(pk=o.pk).update(disk=None)
        return finish_removal(d)
    CdnDisk.objects.filter(pk=d.pk).update(status="draining", note="Its files move to the other disks, then it is "
                                                                    "released.")
    _sync_total()
    return f"{d.name} is being emptied"


def keep(d):
    """Changed one's mind: a disk being emptied stays."""
    if d.status == "draining":
        CdnDisk.objects.filter(pk=d.pk).update(status="ok", note="")
        _sync_total()


def summary():
    """For TapTap and the page: the disks, short."""
    r = roles()
    out = []
    for d in CdnDisk.objects.all():
        u = disk_usage(d)
        out.append({"name": d.name, "gb": d.space_gb, "used": used_bytes(d), "free": room(d, u), "status": d.status,
                    "ssd": d.ssd, "mbps": d.read_mbps, "role": r.get(d.pk, "")})
    return out


def first_disk_for(s):
    """Boxes that took part before disks could be chosen: their folder becomes the first CDN disk."""
    if CdnDisk.objects.exists():
        return None
    path = s.folder or default_path()
    d = CdnDisk.objects.create(name="Box disk" if path == default_path() else os.path.basename(path) or "Disk",
                               kind="box" if path == default_path() else "folder", path=path,
                               source="The box's own disk" if path == default_path() else f"Folder {path}",
                               space_gb=s.space_gb or 50)
    CdnObject.objects.filter(Q(disk=None)).exclude(state="dropped").update(disk=d)
    return d
