"""Whole folders on their way in (static/files/folders.js).

1. POST folders/<id>/plan   what of this is here already? Nothing is changed.
2. POST folders/<id>/tree   the folders, all at once, empty ones too.
3. POST uploads/pack        many small files in one request: 4 bytes length, JSON [{folder, name, size, mtime, replace, again}], then their
                            bytes one after the other. Large files go the usual way (uploads), so a dropped connection carries on.

A folder that is brought in again only sends what is new or changed: a file is the same when its size and its date are those of
the time it was sent (File.meta["sent"]), or when its SHA-256 is. Two sizes alone never make a file "the same"."""
import io
import json

from django.core.cache import cache

from . import storage
from .access import quota_bytes, used_bytes
from .api import Denied, _data, _file, _folder, _mtime, _via, api
from .models import File, FilesSettings, Folder
from .services import ops
from .services.ops import OpError

DEEP = 40                                                                # folders inside each other (also in "Download all")
MOST = 4000                                                              # files in one question, folders in one order
PACK, PACK_FILES = 8 * 1024 * 1024, 60


def called(name, what="folder name"):
    """What a name becomes here; one that cannot be a name (only dots) is not a reason to refuse the rest"""
    try:
        return ops.clean_name(name, what)
    except OpError:
        return "_"


def parts(path):
    """"Photos/2026/" → ("Photos", "2026"): each as it will be called here, never out of the folder"""
    out = [called(p) for p in str(path or "").replace("\\", "/").split("/") if p.strip() and p.strip() not in (".", "..")]
    if len(out) > DEEP:
        raise OpError(f"Folders deeper than {DEEP} levels are not accepted: {'/'.join(out[:3])}/…")
    return tuple(out)


def find(root, paths):
    """→ {("photos", "2026"): folder id} of those that are there. One question to the database for each level."""
    want, got = {tuple(p.lower() for p in x[:i]) for x in paths for i in range(1, len(x) + 1)}, {(): root.pk}
    for depth in range(1, max((len(x) for x in want), default=0) + 1):
        level = [x for x in want if len(x) == depth and x[:-1] in got]
        if not level:
            break
        up = {got[x[:-1]]: x[:-1] for x in level}
        for pk, parent, name in Folder.objects.filter(parent_id__in=list(up), trashed_at=None).order_by("-created").values_list("pk", "parent_id", "name"):
            if (k := (*up[parent], name.lower())) in want:
                got[k] = pk                                              # (the oldest, when two have the same name)
    return got


def grow(root, paths, user, fresh=False):
    """The folders of these paths, made where they are missing. fresh: the first one of a path is a new folder, also when one of that
    name is there ("Photos (2)"). → ({path: id}, [ids of the top folders that were made])"""
    paths = list(dict.fromkeys(paths))
    have, made, top = ({(): root.pk} if fresh else find(root, paths)), {}, []
    folders = {root.pk: root}
    for x in sorted(paths, key=len):
        for i in range(1, len(x) + 1):
            k = tuple(p.lower() for p in x[:i])
            if k in have:
                continue
            up = have[k[:-1]]
            parent = folders.get(up) or folders.setdefault(up, Folder.objects.get(pk=up))
            d = Folder.objects.create(name=ops.free_name(parent, x[i - 1]) if i == 1 else x[i - 1], parent=parent, owner=user, space=parent.space)
            have[k] = d.pk
            folders[d.pk] = d
            if i == 1:
                top.append(d)
    for x in paths:
        made[x] = str(have[tuple(p.lower() for p in x)])
    return made, top


@api("POST")
def plan(request, fid):
    """{files: [[path of the folder, name, size, mtime], …], roots: ["Photos"]} → what is here already.
    here: {number: [file id, "same" | "look" | "other", sha256 to look at]}; not in it: new."""
    root, _ = _folder(request, fid, "edit")
    p, u = _data(request), request.fuser
    rows = p.get("files") if isinstance(p.get("files"), list) else []
    if len(rows) > MOST:
        raise OpError(f"Ask for at most {MOST} files at once.")
    want = []
    for r in rows:
        try:
            want.append((parts(r[0]), called(r[1], "file name"), int(r[2]), int(r[3] or 0)))
        except (TypeError, ValueError, IndexError, KeyError) as e:
            if isinstance(e, OpError):
                raise
            raise OpError("Bad list of files.") from None
    roots = [parts(x)[:1] for x in (p.get("roots") or [])[:200]]
    got = find(root, {*(x[0] for x in want), *roots})
    ids = {got[k] for k in (tuple(s.lower() for s in x[0]) for x in want) if k in got}
    there = {}
    for f in File.objects.filter(folder_id__in=ids, trashed_at=None).select_related("blob").order_by("-created"):
        there[(f.folder_id, f.name.lower())] = f
    here = {}
    for i, (path, name, size, mtime) in enumerate(want):
        f = there.get((got.get(tuple(s.lower() for s in path)), name.lower()))
        if f is None:
            continue
        sent = (f.meta or {}).get("sent") or {}
        if f.size != size:
            here[i] = [str(f.pk), "other"]
        elif size == 0 or mtime and sent.get("t") == mtime and sent.get("b") == str(f.blob_id):
            here[i] = [str(f.pk), "same"]
        else:
            here[i] = [str(f.pk), "look", f.blob.sha256 if f.blob else ""]
    q = quota_bytes(u)
    drive = storage.pick_drive(root, 0)
    return {"here": here, "roots": {x[0]: str(got[(x[0].lower(),)]) for x in roots if x and (x[0].lower(),) in got},
            "max": FilesSettings.get().max_file_gb * 1024 ** 3, "left": max(0, q - used_bytes(u)) if q else None,
            "free": None if FilesSettings.get().spill_over else max(0, storage.free_for_files(drive)), "pack": {"bytes": PACK, "files": PACK_FILES}}


@api("POST")
def tree(request, fid):
    root, _ = _folder(request, fid, "edit")
    p, u = _data(request), request.fuser
    dirs = p.get("dirs") if isinstance(p.get("dirs"), list) else []
    if len(dirs) > MOST:
        raise OpError(f"At most {MOST} folders at once.")
    asked = [(str(x), parts(x)) for x in dirs]
    made, top = grow(root, [x for _, x in asked if x], u, fresh=bool(p.get("fresh")))
    for d in top:
        ops.event(u, "folder", folder=d, via=_via(request))
    return {"ids": {s: made[x] if x else str(root.pk) for s, x in asked}, "made": [str(d.pk) for d in top]}


@api("POST")
def pack(request):
    size = int(request.META.get("CONTENT_LENGTH") or 0)
    if not 4 < size <= PACK + 1024 * 1024:
        raise OpError(f"A pack has at most {PACK // 1024 ** 2} MB.")
    n = int.from_bytes(request.read(4), "big")
    if not 2 <= n <= 1024 * 1024:
        raise OpError("Bad pack.")
    try:
        rows = json.loads(request.read(n))
        sizes = [int(r["size"]) for r in rows]
    except (ValueError, TypeError, KeyError, UnicodeDecodeError):
        raise OpError("Bad pack.") from None
    if not rows or len(rows) > PACK_FILES or min(sizes) < 0 or 4 + n + sum(sizes) != size:
        raise OpError("Bad pack.")
    out, folders = [], {}
    for r, length in zip(rows, sizes):
        body = request.read(length) if length else b""
        if len(body) != length:
            raise OpError("The connection dropped in the middle of a pack. Send it again.")
        try:
            out.append({"id": str(_one(request, r, body, folders).pk)})
        except ops.Frozen:
            raise
        except (OpError, storage.StorageError) as e:
            out.append({"error": str(e)})
        except Exception as e:                                           # noqa: BLE001 — one bad file must not lose the others
            from django.core.exceptions import PermissionDenied
            from django.http import Http404
            if not isinstance(e, (Denied, PermissionDenied, Http404)):
                import logging
                logging.getLogger("ehs.files").exception("a file of a pack: %s", str(r.get("name"))[:200])
            known = isinstance(e, (Denied, PermissionDenied, Http404))
            out.append({"error": str(e)} if known and str(e) else {"error": "It could not be stored.", "later": not known})
    return {"files": out}


def _one(request, r, body, folders):
    u, mtime, replace = request.fuser, _mtime(r.get("mtime")), None
    if r.get("replace"):
        replace, _ = _file(request, r["replace"], "edit")
        d = replace.folder
    else:
        k = str(r.get("folder"))
        d = folders.get(k) or folders.setdefault(k, _folder(request, k, "edit")[0])
    if r.get("again") and not replace and (f := arrived(d, r.get("name"), len(body), mtime, u)):
        return f                                                         # it had arrived; only the answer was lost
    up = ops.start_upload(u, d, r.get("name"), len(body), mime=str(r.get("mime") or "")[:120], replace=replace, via=_via(request), mtime=mtime)
    if body:
        ops.write_chunk(up, 0, io.BytesIO(body), len(body))
    return ops.finish_upload(up)


def arrived(folder, name, size, mtime, user):
    if mtime is None:
        return None
    for f in File.objects.filter(folder=folder, name__iexact=ops.clean_name(name, "file name"), size=size, owner=user, trashed_at=None)[:3]:
        sent = (f.meta or {}).get("sent") or {}
        if sent.get("t") == int(mtime.timestamp()) and sent.get("b") == str(f.blob_id):
            return f
    return None


# ------------------------------------------------------------------ visitors of a share link
def for_link(x, batch, path, who=""):
    """The folder for a file that a visitor sends together with its folders. What one visitor sends at one time (batch) stays together, in
    a new folder: it never mixes with what is there, and the visitor learns nothing about that."""
    way = parts(path)
    if not way:
        return x.folder
    if len(way) > 15:
        raise OpError("These folders are too deep.")
    batch = "".join(c for c in str(batch or "") if c.isalnum())[:32]
    if len(batch) < 8:
        raise OpError("Bad request.")
    base = f"ehs:files:linkdir:{x.pk}:{batch}:"
    here = x.folder
    for i, name in enumerate(way):
        key = base + ops_hash("/".join(way[:i + 1]).lower())
        with_id = cache.get(key)
        d = Folder.objects.filter(pk=with_id, trashed_at=None).first() if with_id else None
        if d is None:
            if not cache.add(key + ":lock", 1, 10):                      # two files of one new folder at the same time
                import time
                for _ in range(40):
                    time.sleep(.1)
                    if (with_id := cache.get(key)):
                        break
                d = Folder.objects.filter(pk=with_id, trashed_at=None).first() if with_id else None
            if d is None:
                n = f"ehs:files:linkdirs:{x.pk}"
                cache.add(n, 0, 86400)
                if cache.incr(n) > 2000:
                    raise OpError("This link took many folders today. Try again tomorrow.")
                first = f"{who} - {name}" if who and i == 0 else name
                d = ops.make_folder(here, first, x.created_by) if i == 0 else Folder.objects.create(name=name, parent=here, owner=x.created_by, space=here.space)
                cache.set(key, str(d.pk), 86400)
            cache.delete(key + ":lock")
        here = d
    return here


def ops_hash(s):
    import hashlib
    return hashlib.sha256(s.encode()).hexdigest()[:32]
