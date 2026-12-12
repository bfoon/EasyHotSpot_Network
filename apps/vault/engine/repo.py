"""
The repository: a deduplicating, sealed store of snapshots (no Django in here — `ehs vault recover` and the tests
use it bare).

    config                 who may open it (the master key wrapped by the password and by the recovery key)
    data/ab/<pack>         packs: many sealed pieces one after the other (few big files suit USB disks and shares)
    index/<name>           which piece sits where (sealed)
    snapshots/<id>         one backup: when, what, and the list of pieces holding its file list (sealed)

Every backup is a complete picture (restore needs only that snapshot) but stores only pieces the repository has
never seen — from any file, any computer, any day.  "Incremental" therefore costs nothing extra to restore, and a
"full" backup re-reads every file yet stores almost nothing new.
"""
import collections
import json
import os
import secrets
import stat
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import chunker, crypto
from .backends import BackendError

VERSION = 1
PACK = 32 * 1024 * 1024


class RepoError(Exception):
    pass


def _pack_path(name):
    return f"data/{name[:2]}/{name}"


class Repo:
    def __init__(self, backend, master, cfg, cache_dir=None, workers=None):
        self.b, self.keys, self.cfg = backend, crypto.Keys(master), cfg
        self.id = cfg["id"]
        self.idx = {}                         # piece id -> (pack, offset, length)
        self.index_files = set()
        self.lock = threading.RLock()
        self.cache_dir = Path(cache_dir) / self.id if cache_dir else None
        self.workers = workers or min(4, (os.cpu_count() or 2))
        self.pool = ThreadPoolExecutor(self.workers, thread_name_prefix="vault")
        self.up = ThreadPoolExecutor(3 if backend.remote else 1, thread_name_prefix="vault-up")
        self.pack_size = cfg.get("pack", PACK)
        self._buf, self._buf_name, self._buf_entries = bytearray(), secrets.token_hex(16), []
        self._open_packs = {}                 # packs not yet (fully) written: name -> bytes
        self._unindexed = {}                  # pack -> entries waiting for the next index file
        self._uploads = []
        self._pack_cache = collections.OrderedDict()
        self.stats = collections.Counter()

    # ------------------------------------------------------------ create / open
    @classmethod
    def init(cls, backend, password, **kw):
        if backend.exists("config"):
            raise RepoError("There is already a backup repository here — open it instead.")
        master, recovery = crypto.new_master(), crypto.new_recovery_key()
        cfg = {"version": VERSION, "id": secrets.token_hex(12), "created": int(time.time()),
               "slots": [crypto.wrap(master, password, "password"), crypto.wrap(master, recovery, "recovery")]}
        backend.put("config", json.dumps(cfg, indent=1).encode())
        return cls(backend, master, cfg, **kw), recovery

    @classmethod
    def open(cls, backend, password=None, recovery=None, **kw):
        try:
            cfg = json.loads(backend.get("config"))
        except BackendError:
            raise RepoError("No backup repository found there.") from None
        if cfg.get("version", 0) > VERSION:
            raise RepoError("This repository was made by a newer EasyHotSpot — update this box first.")
        master = None
        for slot in cfg["slots"]:
            secret = password if slot["kind"] == "password" else crypto.norm_recovery(recovery) if recovery else None
            if not secret:
                continue
            try:
                master = crypto.unwrap(slot, secret)
                break
            except crypto.KeyError_:
                continue
        if master is None:
            raise RepoError("Wrong password or recovery key.")
        r = cls(backend, master, cfg, **kw)
        r.load_index()
        return r

    def change_password(self, new_password):
        master = self.keys.master
        slots = [s for s in self.cfg["slots"] if s["kind"] != "password"] + [crypto.wrap(master, new_password, "password")]
        self.cfg["slots"] = slots
        self.b.put("config", json.dumps(self.cfg, indent=1).encode())

    def new_recovery_key(self):
        rec = crypto.new_recovery_key()
        self.cfg["slots"] = [s for s in self.cfg["slots"] if s["kind"] != "recovery"] + \
                            [crypto.wrap(self.keys.master, rec, "recovery")]
        self.b.put("config", json.dumps(self.cfg, indent=1).encode())
        return rec

    # ------------------------------------------------------------ sealed small files (index, snapshots)
    def _cached(self, name):
        if self.cache_dir and self.b.remote:
            p = self.cache_dir / name
            if p.exists():
                return p.read_bytes()
            data = self.b.get(name)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            return data
        return self.b.get(name)

    def _read_obj(self, name):
        return json.loads(crypto.decompress(self.keys.open(self._cached(name), name.split("/")[0].encode())))

    def _write_obj(self, name, obj):
        self.b.put(name, self.keys.seal(crypto.compress(crypto.dumps(obj)), name.split("/")[0].encode()))

    def load_index(self):
        names = [n for n, _s in self.b.list("index")]
        new = [n for n in names if n not in self.index_files]
        for obj in self.pool.map(self._read_obj, new):
            for pack, entries in obj["packs"].items():
                for h, off, ln in entries:
                    self.idx[bytes.fromhex(h)] = (pack, off, ln)
        self.index_files = set(names)
        if self.cache_dir and self.b.remote and (self.cache_dir / "index").exists():
            keep = {n.split("/")[-1] for n in names}
            for p in (self.cache_dir / "index").iterdir():
                if p.name not in keep:
                    p.unlink(missing_ok=True)

    # ------------------------------------------------------------ pieces
    def _prepare(self, data):
        cid = self.keys.chunk_id(data)
        if cid in self.idx:
            return cid, None, len(data)
        return cid, self.keys.seal(crypto.compress(data), cid), len(data)

    def _append(self, cid, sealed):
        with self.lock:
            if cid in self.idx:
                return 0
            off = len(self._buf)
            self._buf += sealed
            self.idx[cid] = (self._buf_name, off, len(sealed))
            self._buf_entries.append([cid.hex(), off, len(sealed)])
            self._open_packs[self._buf_name] = self._buf
            if len(self._buf) >= self.pack_size:
                self._close_pack()
            return len(sealed)

    def _close_pack(self):
        if not self._buf_entries:
            return
        name, data, entries = self._buf_name, bytes(self._buf), self._buf_entries
        self._open_packs[name] = data
        self._buf, self._buf_name, self._buf_entries = bytearray(), secrets.token_hex(16), []

        def send():
            self.b.put(_pack_path(name), data)
            with self.lock:
                self._unindexed[name] = entries
                self._open_packs.pop(name, None)
        while len(self._uploads) >= 4:                       # at most 4 packs in memory
            self._uploads.pop(0).result()
        self._uploads.append(self.up.submit(send))
        self.stats["packs"] += 1

    def put(self, data):
        cid, sealed, _n = self._prepare(data)
        return cid, (self._append(cid, sealed) if sealed is not None else 0)

    def put_stream(self, fh):
        """Cut a file object into pieces and store the new ones.  Returns (ids, bytes read, bytes newly stored)."""
        ids, size, new, window = [], 0, 0, collections.deque()

        def drain(n):
            nonlocal size, new
            while len(window) > n:
                cid, sealed, ln = window.popleft().result()
                ids.append(cid.hex())
                size += ln
                if sealed is not None:
                    new += self._append(cid, sealed)
        for piece in chunker.chunks(fh):
            window.append(self.pool.submit(self._prepare, piece))
            drain(self.workers * 2)
        drain(0)
        return ids, size, new

    def flush(self):
        """Everything stored so far is on the destination and findable."""
        with self.lock:
            self._close_pack()
        for f in self._uploads:
            f.result()
        self._uploads = []
        with self.lock:
            if self._unindexed:
                name = f"index/{secrets.token_hex(12)}"
                self._write_obj(name, {"packs": self._unindexed})
                self.index_files.add(name)
                self._unindexed = {}

    def _pack_bytes(self, pack, off, ln):
        data = self._open_packs.get(pack)
        if data is not None:
            return bytes(data[off:off + ln])
        if not self.b.remote:
            return self.b.get(_pack_path(pack), off, ln)
        with self.lock:                                       # remote: whole packs, a few kept (restores read in order)
            data = self._pack_cache.get(pack)
            if data is not None:
                self._pack_cache.move_to_end(pack)
        if data is None:
            data = self.b.get(_pack_path(pack))
            with self.lock:
                self._pack_cache[pack] = data
                while len(self._pack_cache) > 6:
                    self._pack_cache.popitem(last=False)
        return data[off:off + ln]

    def get(self, cid):
        if isinstance(cid, str):
            cid = bytes.fromhex(cid)
        loc = self.idx.get(cid)
        if loc is None:
            raise RepoError(f"a piece is missing from the repository ({cid.hex()[:12]})")
        data = crypto.decompress(self.keys.open(self._pack_bytes(*loc), cid))
        return data

    # ------------------------------------------------------------ snapshots
    def snapshots(self):
        names = sorted(n for n, _s in self.b.list("snapshots"))
        out = list(self.pool.map(self._read_obj, names))
        out.sort(key=lambda s: (s["time"], s["id"]))
        return out

    def snapshot(self, sid):
        return self._read_obj(f"snapshots/{sid}")

    def delete_snapshot(self, sid):
        self.b.delete(f"snapshots/{sid}")
        if self.cache_dir:
            (self.cache_dir / "snapshots" / sid).unlink(missing_ok=True)

    def entries(self, snap):
        """The file list of a snapshot, one dict per file / folder / link."""
        tail = b""
        for cid in snap["tree"]:
            data = tail + self.get(cid)
            lines = data.split(b"\n")
            tail = lines.pop()
            for ln in lines:
                if ln:
                    yield json.loads(ln)
        if tail:
            yield json.loads(tail)

    def writer(self, **meta):
        return SnapshotWriter(self, **meta)

    # ------------------------------------------------------------ restore
    def restore(self, snap, dest, include=None, strip="", progress=None, entries=None):
        """Write files back under `dest`.  `include`: paths or folder prefixes inside the snapshot (None = all)."""
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        inc = [i.strip("/") for i in (include or []) if i.strip("/")]
        st = collections.Counter()
        dirs, files = [], []

        def wanted(p):
            return not inc or any(p == i or p.startswith(i + "/") for i in inc)

        def target(p):
            rel = p[len(strip):].lstrip("/") if strip and p.startswith(strip) else p
            parts = [x for x in rel.split("/") if x not in ("", ".")]
            if not parts or ".." in parts:
                return None
            return dest.joinpath(*parts)

        for e in (entries if entries is not None else self.entries(snap)):
            if not wanted(e["p"]):
                continue
            t = target(e["p"])
            if t is None:
                continue
            if e["t"] == "d":
                t.mkdir(parents=True, exist_ok=True)
                dirs.append((t, e))
            elif e["t"] == "l":
                t.parent.mkdir(parents=True, exist_ok=True)
                try:
                    if t.is_symlink() or t.exists():
                        t.unlink()
                    os.symlink(e.get("l", ""), t)
                    st["links"] += 1
                except OSError:
                    st["errors"] += 1
            else:
                files.append((t, e))

        def one(item):
            t, e = item
            try:
                t.parent.mkdir(parents=True, exist_ok=True)
                tmp = t.with_name(t.name + ".ehs-restore")
                with open(tmp, "wb") as fh:
                    for cid in e.get("c", []):
                        fh.write(self.get(cid))
                os.replace(tmp, t)
                _meta(t, e)
                return e.get("s", 0), None
            except (OSError, RepoError, BackendError, ValueError) as ex:
                return 0, f"{e['p']}: {ex}"

        errors = []
        for n, err in self.pool.map(one, files):
            if err:
                errors.append(err)
                st["errors"] += 1
            else:
                st["files"] += 1
                st["bytes"] += n
            if progress and (st["files"] + st["errors"]) % 50 == 0:
                progress(st["files"], len(files), st["bytes"])
        for t, e in reversed(dirs):
            _meta(t, e)
        return {"files": st["files"], "bytes": st["bytes"], "links": st["links"], "errors": errors[:50],
                "error_count": st["errors"], "total": len(files)}

    def read_file(self, entry):
        for cid in entry.get("c", []):
            yield self.get(cid)

    # ------------------------------------------------------------ health
    def check(self, read=0.0, progress=None):
        """Structure always; with read>0 that share of the packs is read back and every piece in them verified
        (read=1: everything).  Returns {"ok", "problems", "packs", "read_packs", "pieces"}."""
        problems = []
        have = dict(self.b.list("data"))
        packs = collections.defaultdict(list)
        for cid, (pack, off, ln) in self.idx.items():
            packs[pack].append((off, ln, cid))
        for pack, items in packs.items():
            size = have.get(_pack_path(pack))
            if size is None:
                problems.append(f"pack {pack[:10]} is missing ({len(items)} pieces)")
            elif max(o + l for o, l, _c in items) > size:
                problems.append(f"pack {pack[:10]} is cut short")
        used = set()
        for s in self.snapshots():
            try:
                for cid in s["tree"]:
                    used.add(bytes.fromhex(cid))
                for e in self.entries(s):
                    for c in e.get("c", ()):
                        used.add(bytes.fromhex(c))
            except (RepoError, BackendError, ValueError) as ex:
                problems.append(f"snapshot {s['id'][:8]} cannot be read: {ex}")
        missing = [c for c in used if c not in self.idx]
        if missing:
            problems.append(f"{len(missing)} pieces used by backups are not in the repository")
        names = sorted(p for p in packs if _pack_path(p) in have)
        n = len(names) if read >= 1 else int(len(names) * read + 0.999) if read > 0 else 0
        pick = names if n >= len(names) else sorted(names, key=lambda _x: secrets.randbits(32))[:n]
        pieces = 0

        def verify(pack):
            bad, cnt = [], 0
            try:
                data = self.b.get(_pack_path(pack))
            except BackendError as ex:
                return [f"pack {pack[:10]}: {ex}"], 0
            for off, ln, cid in packs[pack]:
                try:
                    plain = crypto.decompress(self.keys.open(data[off:off + ln], cid))
                    if self.keys.chunk_id(plain) != cid:
                        raise ValueError("content does not match its id")
                    cnt += 1
                except Exception as ex:                       # noqa: BLE001 - any failure is a damaged piece
                    bad.append(f"pack {pack[:10]} piece {cid.hex()[:10]}: {ex}")
            return bad, cnt
        for i, (bad, cnt) in enumerate(self.pool.map(verify, pick)):
            problems += bad[:5]
            pieces += cnt
            if progress:
                progress(i + 1, len(pick))
        return {"ok": not problems, "problems": problems[:40], "packs": len(names), "read_packs": len(pick),
                "pieces": pieces, "snapshots_pieces": len(used)}

    def used_ids(self, snaps):
        used = set()
        for s in snaps:
            for cid in s["tree"]:
                used.add(bytes.fromhex(cid))
            for e in self.entries(s):
                for c in e.get("c", ()):
                    used.add(bytes.fromhex(c))
        return used

    def prune(self, min_live=0.6, min_age=0):
        """Give back the room of deleted snapshots: packs nothing uses are removed, mostly-unused packs are rewritten.
        `min_age` (seconds): packs younger than that are left alone (a backup may be writing them right now)."""
        self.load_index()
        used = self.used_ids(self.snapshots())
        packs = collections.defaultdict(list)
        for cid, loc in self.idx.items():
            packs[loc[0]].append((cid, loc))
        have = dict(self.b.list("data"))
        freed, removed, rewritten, drop = 0, 0, 0, []
        for pack, items in packs.items():
            total = sum(l[2] for _c, l in items)
            live = [(c, l) for c, l in items if c in used]
            live_bytes = sum(l[2] for _c, l in live)
            if _pack_path(pack) not in have:
                continue
            if live and live_bytes >= total * min_live:
                continue
            if min_age and not live and not self._old_enough(pack, min_age):
                continue
            if live:                                          # rescue what is still used into new packs
                raw = self.b.get(_pack_path(pack))
                for cid, (_p, off, ln) in live:
                    del self.idx[cid]
                    self._append(cid, raw[off:off + ln])
                rewritten += 1
            for cid, _l in items:
                if cid not in used:
                    self.idx.pop(cid, None)
            drop.append(pack)
            freed += total - live_bytes
        self.flush()
        # one fresh index replaces all the old ones, then the emptied packs go
        old = set(self.index_files)
        byp = collections.defaultdict(list)
        for cid, (pack, off, ln) in self.idx.items():
            byp[pack].append([cid.hex(), off, ln])
        if old:
            name = f"index/{secrets.token_hex(12)}"
            self._write_obj(name, {"packs": byp})
            for n in old:
                self.b.delete(n)
            self.index_files = {name}
        for pack in drop:
            self.b.delete(_pack_path(pack))
            removed += 1
        known = {_pack_path(p) for p in byp}
        for name, size in have.items():                       # leftovers of interrupted backups
            if name not in known and name.split("/")[-1] not in drop and self._old_enough(name.split("/")[-1], max(min_age, 86400)):
                self.b.delete(name)
                freed += size
                removed += 1
        return {"freed": freed, "packs_removed": removed, "packs_rewritten": rewritten, "pieces": len(self.idx)}

    def _old_enough(self, pack, age):
        if not age:
            return True
        root = getattr(self.b, "root", None)
        if root is None:
            return False                                      # remote: cannot tell — leave it for a later run
        try:
            return time.time() - (Path(root) / _pack_path(pack)).stat().st_mtime > age
        except OSError:
            return False

    def size(self):
        return sum(s for _n, s in self.b.list("data"))

    def mirror_to(self, dst, delete=True, progress=None):
        """Copy the sealed repository as it is to another destination (no key needed there, nothing re-read):
        only the files the copy lacks travel."""
        sent = nbytes = removed = 0
        mine, theirs = {}, {}
        for pre in ("data", "index", "snapshots"):
            mine.update(self.b.list(pre))
            theirs.update(dst.list(pre))
        if not dst.exists("config"):
            dst.put("config", self.b.get("config"))
        todo = [n for n in sorted(mine, key=lambda n: (n.startswith("snapshots"), n.startswith("index"), n))
                if theirs.get(n) != mine[n]]

        def copy(n):
            data = self.b.get(n)
            dst.put(n, data)
            return len(data)
        for i, ln in enumerate(self.up.map(copy, todo)):
            sent += 1
            nbytes += ln
            if progress:
                progress(i + 1, len(todo))
        if delete:
            for n in theirs:
                if n not in mine:
                    try:
                        dst.delete(n)
                        removed += 1
                    except BackendError:
                        pass                                   # a partner that keeps deleted data for N days says no
        return {"files": sent, "bytes": nbytes, "removed": removed}

    def close(self):
        self.pool.shutdown(wait=False)
        self.up.shutdown(wait=False)
        self.b.close()


def _meta(path, e):
    try:
        if "o" in e:
            os.chmod(path, e["o"] & 0o7777)
        if "m" in e:
            os.utime(path, (e["m"], e["m"]))
    except OSError:
        pass


class SnapshotWriter:
    """Builds one snapshot.  Feed it folders (add_tree), single streams (add_stream: a database dump, a file a
    computer uploads) or entries of the previous snapshot that did not change (reuse)."""

    def __init__(self, repo, host="", job="", tags=None, parent=None, full=False, excludes=None):
        self.r, self.meta = repo, {"host": host, "job": job, "tags": tags or []}
        self.full, self.parent = full, parent
        self.excludes = [x.strip().lower() for x in (excludes or []) if x.strip()]
        self.lines, self.st, self.errors = [], collections.Counter(), []
        self.old = {}
        self.t0 = time.time()
        self.progress = None
        if parent:
            try:
                self.old = {e["p"]: e for e in repo.entries(parent) if e["t"] == "f"}
            except (RepoError, BackendError, ValueError):
                self.old = {}

    def _skip(self, name, rel):
        import fnmatch
        n, r = name.lower(), rel.lower()
        return any(fnmatch.fnmatch(n, x) or fnmatch.fnmatch(r, x) or r.startswith(x.rstrip("/") + "/") for x in self.excludes)

    def _add(self, e):
        self.lines.append(json.dumps(e, separators=(",", ":"), ensure_ascii=False))

    def reuse(self, e):
        self._add(e)
        self.st["files"] += 1
        self.st["bytes"] += e.get("s", 0)
        self.st["unchanged"] += 1

    def add_dir(self, path, mode=0o755, mtime=None):
        self._add({"p": path, "t": "d", "o": mode, "m": int(mtime or time.time())})

    def add_stream(self, path, fh, mtime=None, mode=0o644, extra=None):
        ids, size, new = self.r.put_stream(fh)
        e = {"p": path, "t": "f", "s": size, "m": int(mtime or time.time()), "o": mode, "c": ids, **(extra or {})}
        self._add(e)
        self.st["files"] += 1
        self.st["bytes"] += size
        self.st["read"] += size
        self.st["new"] += new
        self.st["changed"] += 1
        return e

    def add_tree(self, name, root, one_fs=False):
        root = Path(root)
        if not root.is_dir():
            self.errors.append(f"{name}: {root} is not there")
            return
        self.add_dir(name, mtime=root.stat().st_mtime)
        dev = root.stat().st_dev
        stack = [(root, name)]
        while stack:
            d, rel = stack.pop()
            try:
                items = sorted(os.scandir(d), key=lambda x: x.name)
            except OSError as ex:
                self.errors.append(f"{rel}: {ex.strerror or ex}")
                continue
            for it in items:
                p = f"{rel}/{it.name}"
                if self._skip(it.name, p[len(name) + 1:]):
                    self.st["skipped"] += 1
                    continue
                try:
                    s = it.stat(follow_symlinks=False)
                except OSError as ex:
                    self.errors.append(f"{p}: {ex.strerror or ex}")
                    continue
                if stat.S_ISLNK(s.st_mode):
                    self._add({"p": p, "t": "l", "l": os.readlink(it.path), "m": int(s.st_mtime)})
                elif stat.S_ISDIR(s.st_mode):
                    if one_fs and s.st_dev != dev:
                        continue
                    self._add({"p": p, "t": "d", "o": s.st_mode & 0o7777, "m": int(s.st_mtime)})
                    stack.append((Path(it.path), p))
                elif stat.S_ISREG(s.st_mode):
                    old = self.old.get(p)
                    if old and not self.full and old.get("s") == s.st_size and old.get("m") == int(s.st_mtime) \
                            and old.get("n") == s.st_mtime_ns % 1000000000:
                        self.reuse(old)
                        continue
                    try:
                        with open(it.path, "rb", buffering=0) as fh:
                            self.add_stream(p, fh, mtime=s.st_mtime, mode=s.st_mode & 0o7777,
                                            extra={"n": s.st_mtime_ns % 1000000000})
                    except OSError as ex:
                        self.errors.append(f"{p}: {ex.strerror or ex}")
                    if self.progress and self.st["files"] % 25 == 0:
                        self.progress(dict(self.st))

    def finish(self, extra=None):
        import io
        body = ("\n".join(self.lines) + "\n").encode()
        tree, _size, new = self.r.put_stream(io.BytesIO(body))
        self.st["new"] += new
        self.r.flush()
        sid = f"{int(self.t0 * 1000):013d}-{secrets.token_hex(6)}"
        took = max(time.time() - self.t0, 0.001)
        snap = {"id": sid, "time": round(self.t0, 3), **self.meta, "tree": tree, "mode": "full" if self.full else "incremental",
                "parent": self.parent["id"] if self.parent else None,
                "stats": {"files": self.st["files"], "bytes": self.st["bytes"], "read": self.st["read"],
                          "stored": self.st["new"], "changed": self.st["changed"], "unchanged": self.st["unchanged"],
                          "skipped": self.st["skipped"], "errors": len(self.errors), "seconds": round(took, 2)},
                "errors": self.errors[:30], **(extra or {})}
        self.r._write_obj(f"snapshots/{sid}", snap)
        return snap


def keep_by_policy(snaps, policy, now=None):
    """Which snapshots a keep-rule keeps (the others may go).  policy: last, hourly, daily, weekly, monthly, yearly
    (how many of each), days (keep everything younger).  Snapshots marked "hold" always stay."""
    now = now or time.time()
    keep = set()
    snaps = sorted(snaps, key=lambda s: -s["time"])
    for s in snaps[:max(int(policy.get("last") or 0), 1)]:
        keep.add(s["id"])
    for name, fmt in (("hourly", "%Y%m%d%H"), ("daily", "%Y%m%d"), ("weekly", "%G%V"), ("monthly", "%Y%m"), ("yearly", "%Y")):
        n, seen = int(policy.get(name) or 0), []
        for s in snaps:
            if len(seen) >= n:
                break
            k = time.strftime(fmt, time.localtime(s["time"]))
            if k not in seen:
                seen.append(k)
                keep.add(s["id"])
    days = int(policy.get("days") or 0)
    for s in snaps:
        if s.get("hold") or (days and now - s["time"] < days * 86400):
            keep.add(s["id"])
    return keep
