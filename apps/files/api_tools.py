"""File tools — /api/v1/files/tools/…: zip and unzip at any level, look inside archives, pictures, names, sorting, clean-up,
comparing, parts, and plain text files changed in the browser. Long work is a job (services/jobs.py) the page follows."""
import hashlib
import re

from django.http import Http404, HttpResponse
from django.urls import path

from . import access, media, storage
from .api import Denied, _cd, _data, _file, _folder, _uuid, _via, api
from .models import FileJob, Folder
from .services import archives, jobs, ops, textfile, toolbox
from .services.ops import OpError, file_json, folder_json


def _ids(p, key, most=2000):
    v = p.get(key) or []
    if not isinstance(v, list) or len(v) > most:
        raise OpError(f"At most {most} at a time.")
    return list(dict.fromkeys(_uuid(i) for i in v))


def _to(request, p, fallback):
    """Where the result goes: the folder asked for, else next to the source when one may add there, else My files."""
    if p.get("to"):
        return _folder(request, p["to"], "edit")[0]
    d = fallback
    if d is not None and access.can(access.folder_level(request.fuser, d), "edit") and access.top(d).space != "chat":
        return d
    return access.personal_root(request.fuser)


def _started(job):
    return {"job": jobs.as_json(job)}


# ------------------------------------------------------------------ jobs
@api("GET")
def job_list(request):
    return {"jobs": [jobs.as_json(j) for j in FileJob.objects.filter(user=request.fuser)[:20]]}


@api("GET", "POST")
def job_one(request, jid):
    j = FileJob.objects.filter(pk=_uuid(jid), user=request.fuser).first()
    if j is None:
        raise Http404()
    if request.method == "POST":                                 # stop it
        FileJob.objects.filter(pk=j.pk, state__in=("waiting", "running")).update(state="stopped", message="Stopped")
        j.refresh_from_db()
    return _started(j)


# ------------------------------------------------------------------ zips
@api("POST")
def zip_make(request):
    p = _data(request)
    files, folders = _ids(p, "files"), _ids(p, "folders", 200)
    if not files and not folders:
        raise OpError("Choose what to put into the zip.")
    first = _file(request, files[0])[0] if files else None
    top = _folder(request, folders[0])[0] if folders else None
    dest = _to(request, p, first.folder if first else top.parent)
    name = str(p.get("name") or "").strip()
    if not name:
        name = top.name if top and not files and len(folders) == 1 else first.name.rsplit(".", 1)[0] if first and len(files) == 1 and not folders else dest.name
    level = {"store": 0, "fast": 1, "normal": 6, "small": 9}.get(p.get("level"), 6)
    return _started(jobs.start(request.fuser, "zip", f"Zip “{name}”", {
        "files": files, "folders": folders, "to": str(dest.pk), "name": ops.clean_name(name), "level": level}, str(p.get("password") or "")[:200]))


def _archive(request, fid, need="view"):
    f, lv = _file(request, fid, need)
    if not archives.is_archive(f.name):
        raise OpError("The box opens .zip and .tar archives (also .tar.gz, .tar.bz2, .tar.xz). For .rar and .7z, download the file.")
    return f, lv


@api("POST")
def zip_list(request, fid):
    p = _data(request)
    f, lv = _archive(request, fid)
    out = archives.listing(f.blob, f.name, p.get("inner"), str(p.get("password") or ""))
    out["can_edit"] = access.can_change_file(request.fuser, f, lv) and f.name.lower().endswith(".zip")
    return out


@api("POST")
def zip_entry(request, fid):
    """One file inside the archive: {path, inner, password, how: "peek"|"show"|"get"|"check"}"""
    p = _data(request)
    f, _ = _archive(request, fid)
    data = archives.read_one(f.blob, f.name, p.get("inner"), str(p.get("path") or ""), str(p.get("password") or ""))
    name = str(p.get("path")).rstrip("/").rpartition("/")[2] or "file"
    kind, mime = media.kind_of(name), media.mime_of(name)
    if p.get("how") == "peek":
        from . import peek
        out = peek.peek(peek.Mem(data), name, kind)
        return {**out, "name": name, "kind": kind, "size": len(data)}
    show = p.get("how") == "show" and media.inline_ok(mime)
    r = HttpResponse(data, content_type=mime if show else "application/octet-stream")
    r["Content-Disposition"] = _cd(name, show)
    r["X-Content-Type-Options"] = "nosniff"
    r["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return r


@api("POST")
def unzip(request, fid):
    p = _data(request)
    f, _ = _archive(request, fid)
    dest = _to(request, p, f.folder)
    only = p.get("only") or None
    if only is not None and (not isinstance(only, list) or len(only) > 5000):
        raise OpError("Too many at once.")
    return _started(jobs.start(request.fuser, "unzip", f"Unpack “{f.name}”", {
        "file": str(f.pk), "to": str(dest.pk), "inner": str(p.get("inner") or ""), "only": [str(x) for x in only] if only else None,
        "own_folder": bool(p.get("own_folder", True)), "bytes": int(p.get("bytes") or 0)}, str(p.get("password") or "")[:200]))


@api("POST")
def zip_change(request, fid):
    """Take entries out of a .zip ({drop: [paths]}) or put files in ({files, folders, at: "folder/in/the/zip/"})."""
    p = _data(request)
    f, lv = _archive(request, fid, "edit")
    if not access.can_change_file(request.fuser, f, lv):
        raise Denied()
    drop = [str(x) for x in (p.get("drop") or [])][:5000]
    files, folders = _ids(p, "files"), _ids(p, "folders", 200)
    if not (drop or files or folders):
        raise OpError("Choose what to add or to take out.")
    at = "/".join(archives._parts(p.get("at") or ""))
    return _started(jobs.start(request.fuser, "rezip", f"Change “{f.name}”", {
        "file": str(f.pk), "drop": drop, "files": files, "folders": folders, "at": at + "/" if at else ""}, str(p.get("password") or "")[:200]))


# ------------------------------------------------------------------ pictures, parts
@api("POST")
def pictures(request):
    p = _data(request)
    files = _ids(p, "files", 500)
    if not files:
        raise OpError("Choose pictures.")
    keep = {k: p[k] for k in ("size", "percent", "format", "quality", "rotate", "gray", "clean", "mark", "mark_at", "how", "suffix") if p.get(k)}
    for k in ("size", "percent", "quality", "rotate"):
        if k in keep:
            try:
                keep[k] = int(keep[k])
            except (TypeError, ValueError):
                raise OpError("Give a number.") from None
    first = _file(request, files[0])[0]
    own = access.can(access.folder_level(request.fuser, first.folder), "edit") and access.top(first.folder).space != "chat"
    to = str(_to(request, p, first.folder).pk) if p.get("to") or not own else ""
    return _started(jobs.start(request.fuser, "pictures", f"{len(files)} picture{'s' if len(files) != 1 else ''}", {**keep, "files": files, "to": to}))


@api("POST")
def split(request):
    p = _data(request)
    f, _ = _file(request, p.get("file"))
    try:
        mb = int(p.get("mb") or 0)
    except (TypeError, ValueError):
        mb = 0
    if mb < 1:
        raise OpError("How large may one part be?")
    return _started(jobs.start(request.fuser, "split", f"Cut “{f.name}”", {"file": str(f.pk), "mb": mb}))


@api("POST")
def join(request):
    files = _ids(_data(request), "files", 999)
    if len(files) < 2:
        raise OpError("Choose all the parts (.001, .002, …).")
    return _started(jobs.start(request.fuser, "join", "Put parts together", {"files": files}))


# ------------------------------------------------------------------ at once
@api("POST")
def rename(request):
    p = _data(request)
    files = jobs.files_of(request.fuser, _ids(p, "files", 1000), "edit")
    try:
        names = toolbox.new_names(files, p)
    except ValueError as e:
        raise OpError(str(e) or "Give a number to start with.") from None
    if not p.get("apply"):
        return {"names": [[f.name, n] for f, n in names]}
    done = 0
    for f, n in names:
        if n != f.name:
            ops.rename_file(f, n)
            done += 1
    return {"done": done}


@api("POST")
def sort_folder(request):
    p = _data(request)
    d, _ = _folder(request, p.get("folder"), "edit")
    if access.top(d).space == "chat":
        raise Denied("Not in a chat.")
    n, places = toolbox.sort_into(request.fuser, d, p.get("by"))
    return {"moved": n, "folders": places}


@api("GET")
def cleanup(request):
    c = toolbox.cleanup(request.fuser)
    row = lambda f: dict(file_json(f, None, "manage"), folder_name=f.folder.name)      # noqa: E731
    return {"doubles": [{"size": g["size"], "files": [row(f) for f in g["files"]]} for g in c["doubles"]],
            "large": [row(f) for f in c["large"]], "old": [row(f) for f in c["old"]],
            "empty": [dict(folder_json(d, "manage"), path=" › ".join(x["name"] for x in ops.breadcrumbs(d))) for d in c["empty"]]}


@api("POST")
def compare(request):
    p = _data(request)
    a, _ = _file(request, p.get("a"))
    b, _ = _file(request, p.get("b"))
    if max(a.size, b.size) > 60 * 1024 ** 2:
        raise OpError("Files up to 60 MB can be compared.")
    return {**toolbox.compare(a, b), "a": a.name, "b": b.name}


@api("GET", "POST")
def fingerprint(request, fid):
    """The SHA-256 of a file; POST {check} says whether a fingerprint someone gave is the same."""
    f, _ = _file(request, fid)
    out = {"name": f.name, "size": f.size, "sha256": f.blob.sha256}
    if request.method == "POST":
        want = re.sub(r"[^0-9a-f]", "", str(_data(request).get("check") or "").lower())
        algo = {32: "md5", 40: "sha1", 64: "sha256", 128: "sha512"}.get(len(want))
        if not algo:
            raise OpError("That is not a fingerprint (32, 40, 64 or 128 letters and digits).")
        if algo == "sha256":
            have = f.blob.sha256
        else:
            h = hashlib.new(algo)
            with storage.open_blob(f.blob) as r:
                for b in archives.chunks(r, 1024 * 1024):
                    h.update(b)
            have = h.hexdigest()
        out.update(algo=algo, same=have == want)
    return out


# ------------------------------------------------------------------ text files
@api("GET", "POST")
def text_file(request, fid):
    f, lv = _file(request, fid, "view" if request.method == "GET" else "edit")
    if request.method == "GET":
        if not textfile.editable(f):
            raise OpError("This file cannot be changed as text.")
        text, _how = textfile.read(f)
        from apps.knock.hooks import locked
        return {"id": str(f.pk), "name": f.name, "text": text, "rev": f.version_no, "folder": str(f.folder_id),
                "can_edit": access.can_change_file(request.fuser, f, lv) and not locked(f)}
    if not access.can_change_file(request.fuser, f, lv):
        raise Denied()
    p = _data(request)
    if p.get("rev") is None:
        raise OpError("Reload the page.")
    f = textfile.save(f, request.fuser, str(p.get("text") or ""), p["rev"], via=_via(request))
    return {"rev": f.version_no}


@api("POST")
def text_new(request):
    p = _data(request)
    d, _ = _folder(request, p.get("folder"), "edit")
    if access.top(d).space == "chat":
        raise Denied("Not in a chat.")
    name = ops.clean_name(p.get("name") or "Note.txt")
    if media.ext_of(name) not in textfile.EXT:
        name += ".txt"
    from apps.office import store
    try:
        f = store.create(request.fuser, d, name, str(p.get("text") or "").encode(), media.mime_of(name), via=_via(request))
    except store.OfficeError as e:
        raise OpError(str(e)) from None
    return {"file": file_json(f, request.fuser, "manage")}


@api("GET")
def pick(request):
    """A folder's contents for the "choose files" dialog: ?folder=&kinds=image,pdf"""
    u = request.fuser
    kinds = [k for k in (request.GET.get("kinds") or "").split(",") if k]
    fid, q = request.GET.get("folder"), request.GET.get("q", "").strip()[:80]
    if q:
        dirs, rows = ops.search(u, q, limit=100)
        rows = [f for f in rows if not kinds or f.kind in kinds]
        return {"crumbs": [], "folders": [folder_json(d) for d in dirs], "files": [file_json(f) for f in rows]}
    if not fid:
        return {"crumbs": [], "files": [], "folders": [folder_json(d) for d in
                [access.personal_root(u), *access.team_roots(u), *access.shared_with(u)[0]]]}
    d, _ = _folder(request, fid)
    rows = d.files.filter(trashed_at=None).select_related("blob", "owner").order_by("name")
    if kinds:
        rows = rows.filter(kind__in=kinds)
    return {"crumbs": ops.breadcrumbs(d), "folders": [folder_json(x) for x in Folder.objects.filter(parent=d, trashed_at=None).order_by("name")],
            "files": [file_json(f) for f in rows[:1000]]}


U = "<str:fid>"
urlpatterns = [
    path("jobs", job_list), path("jobs/<str:jid>", job_one), path("pick", pick),
    path("zip", zip_make), path(f"zip/{U}", zip_list), path(f"zip/{U}/entry", zip_entry), path(f"zip/{U}/extract", unzip),
    path(f"zip/{U}/change", zip_change),
    path("pictures", pictures), path("split", split), path("join", join), path("rename", rename), path("sort", sort_folder),
    path("cleanup", cleanup), path("compare", compare), path(f"fingerprint/{U}", fingerprint),
    path("text", text_new), path(f"text/{U}", text_file),
]
