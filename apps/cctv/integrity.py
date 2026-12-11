"""Tamper-evident recordings.

Every segment of a camera is linked to the one before it:

    chain = HMAC-SHA256(key, prev | camera | start | end | size | sha256-of-the-file)

The key comes from the box's secret, so nobody without the box can make a valid chain.  Changing a file changes its
hash; changing a time, removing a segment or slipping one in breaks the links after it.  Segments removed by
retention keep their row (the file is gone, the link stays), so the chain stays checkable for a year."""
import hashlib
import hmac

GENESIS = "genesis"


def file_sha256(path, chunk=4 * 1024 * 1024):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _key():
    from .models import CctvSettings
    return CctvSettings.get().chain_key()


def link(prev, slug, start, end, size, sha, key=None):
    msg = f"{prev}|{slug}|{start.isoformat()}|{end.isoformat()}|{int(size)}|{sha}"
    return hmac.new(key or _key(), msg.encode(), hashlib.sha256).hexdigest()


def seal(rec, key=None):
    """Fill prev and chain of a new recording (before it is saved).  The chain follows the order the recorder sealed
    the segments (one camera at a time), so a segment kept late (motion decided after a later one) still links."""
    from .models import Recording
    last = (Recording.objects.filter(camera_id=rec.camera_id).exclude(chain="").order_by("-id")
            .values_list("chain", flat=True).first())
    rec.prev = last or hashlib.sha256(f"{GENESIS}:{rec.camera.slug}".encode()).hexdigest()
    rec.chain = link(rec.prev, rec.camera.slug, rec.start, rec.end, rec.size, rec.sha256, key)
    return rec


def verify(camera, start=None, end=None, files=True, limit=20000):
    """Check the chain (and the files) of one camera between two times."""
    from django.db.models import Max, Min

    from .models import Recording
    key = _key()
    base = Recording.objects.filter(camera=camera).exclude(chain="")
    win = base
    if start:
        win = win.filter(end__gt=start)
    if end:
        win = win.filter(start__lt=end)
    span = win.aggregate(a=Min("id"), b=Max("id"))
    if span["a"] is None:
        return {"ok": True, "checked": 0, "files_checked": 0, "problems": [], "gaps": [], "first": None, "last": None,
                "head": None}
    in_window = set(win.values_list("id", flat=True)[:limit])
    rows = list(base.filter(id__gte=span["a"], id__lte=span["b"]).select_related("storage").order_by("id")[:limit])
    prev_chain = base.filter(id__lt=span["a"]).order_by("-id").values_list("chain", flat=True).first()
    problems, checked, files_ok = [], 0, 0
    for r in rows:
        checked += 1
        if link(r.prev, camera.slug, r.start, r.end, r.size, r.sha256, key) != r.chain:
            problems.append({"at": r.start.isoformat(), "id": r.id, "what": "details changed (time, size or hash)"})
        if prev_chain is not None and r.prev != prev_chain:
            problems.append({"at": r.start.isoformat(), "id": r.id,
                             "what": "a recording before this one was removed or inserted"})
        if files and r.deleted_at is None and r.id in in_window:
            f = r.file()
            try:
                if not f or not f.exists():
                    problems.append({"at": r.start.isoformat(), "id": r.id, "what": "file missing"})
                elif file_sha256(f) != r.sha256:
                    problems.append({"at": r.start.isoformat(), "id": r.id, "what": "file content changed"})
                else:
                    files_ok += 1
            except OSError as e:
                problems.append({"at": r.start.isoformat(), "id": r.id, "what": f"cannot read: {e.strerror or e}"})
        prev_chain = r.chain
    gaps, prev_end = [], None
    for r in sorted((r for r in rows if r.id in in_window), key=lambda r: r.start):
        if prev_end is not None and (r.start - prev_end).total_seconds() > 90:
            gaps.append({"from": prev_end.isoformat(), "to": r.start.isoformat(),
                         "seconds": int((r.start - prev_end).total_seconds())})
        prev_end = max(prev_end, r.end) if prev_end else r.end
    timed = sorted((r for r in rows if r.id in in_window), key=lambda r: r.start)
    return {"ok": not problems, "checked": checked, "files_checked": files_ok, "problems": problems[:200],
            "gaps": gaps[:200], "first": timed[0].start.isoformat() if timed else None,
            "last": timed[-1].end.isoformat() if timed else None, "head": rows[-1].chain if rows else None}
