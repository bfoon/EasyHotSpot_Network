"""The files of a desk. With a container they live in its workspace, and the box keeps a copy beside it (for searching,
checking and the AI: no root, no container needed for that); without one the copy is the real thing, taken from the
box's Git. Whoever changes a file — you, the AI, a command in the terminal — an earlier version stays in the history."""
import base64
import contextlib
import fcntl
import hashlib
import json
import os
import shutil
import zlib
from pathlib import Path

from django.conf import settings

from agent.client import AgentError, call
from apps.forge.services import git as G
from apps.forge.services import leaks, terminal

from .models import Desk, Snap

LIMIT = 1_500_000
SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", ".next", ".nuxt", ".gradle", ".dart_tool", ".home", ".cache"}
IMAGES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp", "ico": "image/x-icon", "svg": "image/svg+xml", "avif": "image/avif"}


class FileError(Exception):
    pass


class Changed(FileError):
    """Somebody else changed the file meanwhile."""
    def __init__(self, text, sha):
        super().__init__("This file changed meanwhile.")
        self.text, self.sha = text, sha


def desk(repo, user):
    ws = terminal.workspace(repo, user, make=True)
    return Desk.objects.select_related("ws__repo", "ws__user").get_or_create(ws=ws)[0]


def boxed(d):
    """Does this desk work in a container?"""
    return not d.light and terminal.ready() == ""


def home(d):
    p = Path(settings.DATA_DIR) / "ide" / d.ws.key
    if not p.is_dir():
        p.mkdir(parents=True, mode=0o750, exist_ok=True)
    return p


def root(d):
    return home(d) / "work"


def clean(path):
    p = [x for x in str(path or "").replace("\\", "/").split("/") if x]
    if not p or len(p) > 40 or any(x in (".", "..") or "\0" in x or len(x.encode()) > 250 for x in p) or p[0] == ".git" or len("/".join(p)) > 480:
        raise FileError("That is not a file name.")
    return "/".join(p)


def local(d, path):
    """The copy of a file, never outside the copy (a link in there leads nowhere: links are not copied)."""
    top, p = root(d), root(d) / clean(path)
    if top.resolve() not in p.parent.resolve().parents and p.parent.resolve() != top.resolve():
        raise FileError("That is not in the project.")
    return p


@contextlib.contextmanager
def alone(d):
    with open(home(d) / ".lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def _agent(cmd, d, timeout=40, **kw):
    try:
        return call(cmd, id=d.ws.key, repo=d.ws.repo.name, timeout=timeout, **kw)
    except AgentError as e:
        raise FileError(str(e)) from None


def sha(data):
    return hashlib.sha1(data).hexdigest()


# ------------------------------------------------------------------ the copy
def _index(d):
    try:
        return json.loads((home(d) / "index.json").read_text())
    except (OSError, ValueError):
        return None


def _keep_index(d, ix):
    tmp = home(d) / ".index.new"
    tmp.write_text(json.dumps(ix))
    os.replace(tmp, home(d) / "index.json")


def _put(p, data):
    if p.is_dir() and not p.is_symlink():
        shutil.rmtree(p)
    for up in list(p.parents)[::-1]:                              # a folder where a file was
        if up.is_file():
            up.unlink()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name[:80]}.ehs-new")
    tmp.write_bytes(data)
    os.replace(tmp, p)


def _drop(d, path):
    p = local(d, path)
    p.unlink(missing_ok=True)
    for up in p.parents:
        if up == root(d):
            break
        try:
            up.rmdir()
        except OSError:
            break


def sync(d):
    """Bring the copy up to date with the container. → {"files": {path: [at, size]}, "dirs": [...], "full"}"""
    if not boxed(d):
        return _walk(d)
    with alone(d):
        r = _agent("ws_files", d)
        now, old = r["files"], _index(d)
        first = old is None
        old = old or {}
        want = [p for p, v in now.items() if v[1] <= LIMIT and list(old.get(p) or []) != list(v)]
        for p in [p for p in old if p not in now]:
            if (f := local(d, p)).is_file():
                snap(d, p, f.read_bytes(), "before")
                snap(d, p, None, "outside")
            _drop(d, p)
        i = 0
        while i < len(want):
            part, total = [], 0
            while i < len(want) and len(part) < 400 and (not part or total + now[want[i]][1] < 8_000_000):
                part.append(want[i])
                total += now[want[i]][1]
                i += 1
            for p, x in _agent("ws_read", d, paths=part, limit=LIMIT, timeout=90).items():
                data, f = base64.b64decode(x["data"]), local(d, p)
                if not first and f.is_file():
                    was = f.read_bytes()
                    if was != data:
                        snap(d, p, was, "before")
                        snap(d, p, data, "outside")
                _put(f, data)
        _keep_index(d, now)
        return r


def _walk(d):
    """A desk without a container: its files are here. The first time they come from the box's Git."""
    if not root(d).is_dir():
        checkout(d, d.branch or d.ws.repo.default_branch)
    files, dirs = {}, []
    for at, ds, fs in os.walk(root(d)):
        rel = os.path.relpath(at, root(d))
        ds[:] = sorted(x for x in ds if x not in SKIP)
        if rel != ".":
            dirs.append(rel)
        for f in fs:
            p = f if rel == "." else f"{rel}/{f}"
            try:
                st = os.lstat(os.path.join(at, f))
            except OSError:
                continue
            files[p] = [st.st_mtime_ns, st.st_size]
        if len(files) > 20000:
            return {"files": files, "dirs": dirs, "full": True}
    return {"files": files, "dirs": dirs, "full": False}


def checkout(d, branch):
    """The files of a branch from the box's Git, in place of what is there (light desks only)."""
    r = d.ws.repo
    head = G.resolve(r, branch)
    new = home(d) / "work.new"
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir(parents=True)
    if head:
        by = {}
        for p, (blob, size) in leaks.files_at(r, head).items():
            if size <= 20_000_000 and ".." not in p.split("/"):
                by.setdefault(blob, []).append(p)
        for blob, data in leaks.blobs(r, list(by)):
            for p in by[blob]:
                f = new / p
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(data)
    old = home(d) / "work.old"
    shutil.rmtree(old, ignore_errors=True)
    if root(d).is_dir():
        os.rename(root(d), old)
    os.rename(new, root(d))
    shutil.rmtree(old, ignore_errors=True)
    d.branch, d.base = branch, head or ""
    d.save(update_fields=["branch", "base", "updated"])


# ------------------------------------------------------------------ one file
def kind(path, data):
    ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    if ext in IMAGES and ext != "svg":
        return "image"
    if b"\0" in data[:8000]:
        return "binary"
    try:
        data.decode()
        return "text"
    except UnicodeDecodeError:
        return "binary"


def read(d, path):
    p = local(d, path)
    try:
        if p.stat().st_size > LIMIT:
            return {"kind": "large", "size": p.stat().st_size}
        data = p.read_bytes()
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        ix = _index(d) or {}
        if clean(path) in ix:
            return {"kind": "large", "size": ix[clean(path)][1]}
        raise FileError(f"{path} is not there.") from None
    k = kind(path, data)
    return {"kind": k, "size": len(data), "sha": sha(data), **({"text": data.decode()} if k == "text" else {})}


def text_of(d, path):
    r = read(d, path)
    if r["kind"] != "text":
        raise FileError(f"{path} is not a text file.")
    return r["text"]


def write(d, path, data, base=None, by="you", turn=None):
    """Save a file. ``base``: the hash of what the writer had read ("" for a new file); when the file is another one by
    now, nothing is written. → its new hash"""
    path = clean(path)
    data = data.encode() if isinstance(data, str) else data
    if len(data) > 5_000_000:
        raise FileError("That file is too large to edit here.")
    with alone(d):
        f, box = local(d, path), boxed(d)
        if box:                                                 # a command may have changed it a moment ago
            now = _agent("ws_read", d, paths=[path], limit=5_000_000).get(path)
            was = base64.b64decode(now["data"]) if now else None
        else:
            was = f.read_bytes() if f.is_file() else None
        if base is not None and (sha(was) if was is not None else "") != base and was != data:
            if was is not None and kind(path, was) != "text":
                raise FileError("This file changed meanwhile.")
            raise Changed(was.decode() if was is not None else None, sha(was) if was is not None else "")
        if was == data:
            return sha(data)
        if box:
            at = _agent("ws_write", d, files={path: base64.b64encode(data).decode()})[path]
            ix = _index(d) or {}
            ix[path] = [at, len(data)]
            _keep_index(d, ix)
        _put(f, data)
        snap(d, path, was, "before")
        snap(d, path, data, by, turn)
        return sha(data)


def remove(d, path, by="you", turn=None):
    path = clean(path)
    with alone(d):
        f = local(d, path)
        gone = [path] if f.is_file() else [os.path.relpath(os.path.join(a, x), root(d)) for a, _d, fs in os.walk(f) for x in fs] if f.is_dir() else []
        if boxed(d):
            _agent("ws_delete", d, path=path)
            ix = _index(d) or {}
            _keep_index(d, {k: v for k, v in ix.items() if k != path and not k.startswith(path + "/")})
        elif not f.exists():
            raise FileError(f"{path} is not there.")
        for p in gone[:300]:
            data = local(d, p).read_bytes()
            if len(data) <= LIMIT:
                snap(d, p, data, "before")
                snap(d, p, None, by, turn)
        shutil.rmtree(f) if f.is_dir() else f.unlink(missing_ok=True)


def move(d, src, dst, by="you", turn=None):
    src, dst = clean(src), clean(dst)
    if src == dst or dst.startswith(src + "/"):
        raise FileError("A folder cannot go into itself.")
    with alone(d):
        a, b = local(d, src), local(d, dst)
        if b.exists():
            raise FileError(f"{dst} exists already.")
        if boxed(d):
            _agent("ws_move", d, src=src, dst=dst)
            ix = _index(d) or {}
            _keep_index(d, {(dst + k[len(src):] if k == src or k.startswith(src + "/") else k): v for k, v in ix.items()})
        elif not a.exists():
            raise FileError(f"{src} is not there.")
        if a.exists():
            if a.is_file() and a.stat().st_size <= LIMIT:
                data = a.read_bytes()
                snap(d, src, data, "before")
                snap(d, src, None, by, turn)
                snap(d, dst, None, "before")
                snap(d, dst, data, by, turn)
            b.parent.mkdir(parents=True, exist_ok=True)
            os.rename(a, b)


def folder(d, path):
    path = clean(path)
    if boxed(d):
        _agent("ws_mkdir", d, path=path)
    local(d, path + "/x").parent.mkdir(parents=True, exist_ok=True)


# ------------------------------------------------------------------ every version of every file
def _blob(d, h):
    return home(d) / "hist" / h[:2] / h


def snap(d, path, data, by, turn=None):
    """Remember a version; the same one twice in a row is kept once (and "before" only when it is not known yet)."""
    if by != "before":
        from .flow import touch
        touch(d)                                                # the live stream counts its quiet seconds from here
    h = sha(data) if data is not None else ""
    last = Snap.objects.filter(desk=d, path=path).only("sha").first()
    if last is not None and last.sha == h and (by == "before" or turn is None):
        return
    if by == "before" and data is None and last is None and turn is None:
        pass                                                    # "it was not there": undo needs to know
    if data is not None and not _blob(d, h).is_file():
        _blob(d, h).parent.mkdir(parents=True, exist_ok=True)
        _blob(d, h).write_bytes(zlib.compress(data, 6))
    Snap.objects.create(desk=d, path=path, sha=h, size=len(data or b""), by=by, turn=turn)


def version(d, h):
    if not h or not _blob(d, h).is_file():
        return None
    return zlib.decompress(_blob(d, h).read_bytes())


def undo(d, turn):
    """Take back what the AI did in one turn. Files changed again since stay as they are. → (back, left alone)"""
    back, left = [], []
    for path in dict.fromkeys(turn.snaps.order_by("id").values_list("path", flat=True)):
        mine = list(turn.snaps.filter(path=path).order_by("id"))
        before = Snap.objects.filter(desk=d, path=path, id__lt=mine[0].id).order_by("-id").first()
        f = local(d, path)
        now = sha(f.read_bytes()) if f.is_file() else ""
        if now != mine[-1].sha:
            left.append(path)
            continue
        old = version(d, before.sha) if before and before.sha else None
        if old is None:
            if f.is_file():
                remove(d, path)
        else:
            write(d, path, old)
        back.append(path)
    return back, left


def sweep(d, keep=150):
    """Not for ever: the last versions of each file, and the texts nobody points to go."""
    for path in Snap.objects.filter(desk=d).order_by().values_list("path", flat=True).distinct():
        old = list(Snap.objects.filter(desk=d, path=path).values_list("pk", flat=True)[keep:])
        if old:
            Snap.objects.filter(pk__in=old).delete()
    used = set(Snap.objects.filter(desk=d).values_list("sha", flat=True))
    for f in (home(d) / "hist").glob("*/*"):
        if f.name not in used:
            f.unlink(missing_ok=True)


def forget(key):
    shutil.rmtree(Path(settings.DATA_DIR) / "ide" / key, ignore_errors=True)


def run(d, line, seconds=120, limit=120_000, tool=""):
    """A command in the container of this desk. → {"rc", "out", "cut", "late"}"""
    if not boxed(d):
        raise FileError("There is no container here to run commands in.")
    return _agent("ws_exec", d, line=line, tool=tool, limit=limit, seconds=seconds, env=databases(d), timeout=seconds + 40)


def databases(d):
    """The addresses of the databases beside it, as the terminal has them (packaging/ehs-projshell)."""
    e, on = {}, d.ws.services
    if "postgres" in on:
        e.update({"DATABASE_URL": "postgres://dev:dev@localhost:5432/dev", "PGHOST": "localhost", "PGUSER": "dev", "PGPASSWORD": "dev", "PGDATABASE": "dev",
                  "POSTGRES_HOST": "localhost", "POSTGRES_USER": "dev", "POSTGRES_PASSWORD": "dev", "POSTGRES_DB": "dev", "POSTGRES_PORT": "5432"})
    if "mariadb" in on:
        e.update({"MYSQL_HOST": "127.0.0.1", "MYSQL_USER": "dev", "MYSQL_PASSWORD": "dev", "MYSQL_DATABASE": "dev"})
        e.setdefault("DATABASE_URL", "mysql://dev:dev@127.0.0.1:3306/dev")
    if "redis" in on:
        e["REDIS_URL"] = "redis://localhost:6379/0"
    if "mongo" in on:
        e["MONGO_URL"] = "mongodb://localhost:27017/dev"
    return e
