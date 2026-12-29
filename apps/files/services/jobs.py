"""File tools at work: each one is a FileJob the page can follow and stop. The person's rights were checked when the job
was asked for (api_tools.py), and are checked again when it runs."""
import datetime
import logging
import time

from django.utils import timezone

from .. import access, storage
from ..models import File, FileJob, Folder
from . import archives, ops, toolbox
from .ops import OpError

log = logging.getLogger("ehs.files.tools")
AT_ONCE = 3


class Stopped(Exception):
    pass


class Meter:
    """Progress in bytes. Writes to the database at most once a second, and hears there when the person pressed Stop."""

    def __init__(self, job, total):
        self.job, self.total, self.n, self.at = job, max(1, total), 0, 0.0

    def __call__(self, n):
        self.n += n
        if time.monotonic() - self.at < 1:
            return
        self.at = time.monotonic()
        FileJob.objects.filter(pk=self.job.pk, state="running").update(progress=min(99, self.n * 100 // self.total), updated=timezone.now())
        if FileJob.objects.filter(pk=self.job.pk, state="stopped").exists():
            raise Stopped


def start(user, kind, title, params, password=""):
    from apps.devices.models import encrypt
    ops.guard(user, "web")
    if FileJob.objects.filter(user=user, state__in=("waiting", "running"),
                              updated__gt=timezone.now() - datetime.timedelta(hours=1)).count() >= AT_ONCE:
        raise OpError("Three file tools are working for you already. Wait until one is ready.")
    if password:
        params = {**params, "password_enc": encrypt(password)}
    job = FileJob.objects.create(user=user, kind=kind, title=title[:200], params=params)
    from ..tasks import run_tool
    run_tool.delay(str(job.pk))
    job.refresh_from_db()
    return job


def as_json(job):
    return {"id": str(job.pk), "kind": job.kind, "title": job.title, "state": job.state, "progress": job.progress,
            "message": job.message, "result": job.result, "at": job.created.isoformat()}


# ------------------------------------------------------------------ what a job works on
def files_of(user, ids, need="view"):
    out = []
    for f in File.objects.filter(pk__in=ids, trashed_at=None).select_related("folder", "blob", "blob__drive", "owner"):
        lv = access.file_level(user, f)
        if access.can(lv, need) and (need == "view" or access.can_change_file(user, f, lv)):
            out.append(f)
    order = {str(i): n for n, i in enumerate(ids)}
    out.sort(key=lambda f: order.get(str(f.pk), 0))
    if len(out) != len(set(ids)):
        raise OpError("Some of these files are gone, or you may not " + ("open" if need == "view" else "change") + " them.")
    held = next((f for f in out if (f.blob.meta or {}).get("malware")), None)
    if held:
        raise OpError(f"“{held.name}” is held by Shield: a virus was found in it.")
    return out


def folder_of(user, fid, need="edit"):
    d = Folder.objects.filter(pk=fid, trashed_at=None).select_related("parent").first()
    lv = access.folder_level(user, d) if d else None
    if not lv:
        raise OpError("That folder is gone (or not shared with you).")
    if not access.can(lv, need) or (need != "view" and access.top(d).space == "chat"):
        raise OpError("You cannot add files to that folder.")
    return d


def walk(user, file_ids, folder_ids):
    """Files and whole folders → ([(path in the zip, File)], [paths of empty folders])"""
    entries = [(f.name, f) for f in files_of(user, file_ids)]
    empty = []

    def down(d, prefix, depth):
        if depth > 30:
            raise OpError("Folders are nested too deep.")
        n = 0
        for f in d.files.filter(trashed_at=None).select_related("folder", "blob", "blob__drive"):
            entries.append((prefix + f.name, f))
            n += 1
        for s in d.children.filter(trashed_at=None):
            down(s, f"{prefix}{s.name}/", depth + 1)
            n += 1
        if not n:
            empty.append(prefix)
        if len(entries) > archives.ENTRIES_MAX:
            raise OpError(f"More than {archives.ENTRIES_MAX} files at once is too much. Take smaller folders.")
    for i in folder_ids:
        d = folder_of(user, i, "view")
        down(d, d.name + "/", 0)
    return entries, empty


# ------------------------------------------------------------------ the kinds of jobs
def _made(files, folder=None, message="", skipped=()):
    first = files[0] if files else None
    return {"files": [str(f.pk) for f in files[:200]], "n": len(files), "name": first.name if len(files) == 1 else "",
            "folder": str(folder.pk if folder else first.folder_id if first else ""), "skipped": list(skipped)[:20]}, message


def _zip(job, p, pw):
    dest = folder_of(job.user, p["to"])
    entries, empty = walk(job.user, p.get("files") or [], p.get("folders") or [])
    size = sum(f.size for _, f in entries)
    f = archives.make(job.user, entries, empty, dest, p.get("name") or "Archive.zip", pw, p.get("level", 6), Meter(job, size))
    return _made([f], dest, f"{len(entries)} files, {ops_size(size)} → {ops_size(f.size)}" + (", locked with a password" if pw else ""))


def _unzip(job, p, pw):
    f = files_of(job.user, [p["file"]])[0]
    dest = folder_of(job.user, p["to"])
    if p.get("own_folder"):
        stem = f.name
        for end in archives.TAR + (".zip",):
            if stem.lower().endswith(end):
                stem = stem[:-len(end)]
                break
        dest = ops.make_folder(dest, stem or f.name, job.user)
    try:
        made, skipped = archives.extract(job.user, f, dest, p.get("inner") or "", pw, p.get("only"), Meter(job, p.get("bytes") or f.size * 2))
    except Exception:
        if p.get("own_folder") and not dest.files.exists() and not dest.children.exists():
            dest.delete()
        raise
    return _made(made, dest, f"{len(made)} files unpacked", skipped)


def _rezip(job, p, pw):
    f = files_of(job.user, [p["file"]], "edit")[0]
    add = []
    if p.get("files") or p.get("folders"):
        entries, _ = walk(job.user, p.get("files") or [], p.get("folders") or [])
        at = p.get("at") or ""
        add = [(at + path, x) for path, x in entries if x.pk != f.pk]
    f = archives.rewrite(job.user, f, p.get("drop") or [], add, pw, Meter(job, f.size + sum(x.size for _, x in add)))
    return _made([f], None, "The zip was changed. The one before is under Versions.")


def _pictures(job, p, _pw):
    files = files_of(job.user, p["files"], "edit" if p.get("how") == "version" else "view")
    if p.get("to"):
        folder = folder_of(job.user, p["to"])
    else:
        folder = None
        for d in {f.folder_id for f in files}:
            folder_of(job.user, d)
    made, skipped, a, b = toolbox.pictures(job.user, files, p, folder, Meter(job, sum(f.size for f in files)))
    less = f", {ops_size(a)} → {ops_size(b)}" if a else ""
    return _made(made, folder, f"{len(made)} picture{'s' if len(made) != 1 else ''} done{less}", skipped)


def _split(job, p, _pw):
    f = files_of(job.user, [p["file"]])[0]
    folder_of(job.user, f.folder_id)
    dest, made = toolbox.split(job.user, f, p["mb"], Meter(job, f.size))
    return _made(made, dest, f"{len(made)} parts")


def _join(job, p, _pw):
    files = files_of(job.user, p["files"])
    folder_of(job.user, files[0].folder_id)
    f = toolbox.join(job.user, files, Meter(job, sum(x.size for x in files)))
    return _made([f], None, f"{len(files)} parts put together")


KINDS = {"zip": _zip, "unzip": _unzip, "rezip": _rezip, "pictures": _pictures, "split": _split, "join": _join}


def ops_size(n):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u == "B" or n >= 100 else f"{n:.1f} {u}"
        n /= 1024


def run(job_id):
    from apps.devices.models import decrypt
    if not FileJob.objects.filter(pk=job_id, state="waiting").update(state="running", updated=timezone.now()):
        return                                                    # stopped before it began, or running already
    job = FileJob.objects.select_related("user").get(pk=job_id)
    pw = decrypt(job.params["password_enc"]) if job.params.get("password_enc") else ""
    state, result, message = "done", {}, ""
    try:
        ops.guard(job.user, "web")
        result, message = KINDS[job.kind](job, job.params, pw)
    except Stopped:
        state, message = "stopped", "Stopped"
    except archives.NeedPassword as e:
        state, message, result = "failed", str(e), {"password": True}
    except (OpError, storage.StorageError) as e:
        state, message = "failed", str(e)
    except Exception:                                              # noqa: BLE001
        log.exception("file tool %s", job.kind)
        state, message = "failed", "Something went wrong. It is in the box's error log."
    params = {k: v for k, v in job.params.items() if k != "password_enc"}
    FileJob.objects.filter(pk=job.pk).update(state=state, message=message[:300], result=result, params=params,
                                             progress=100 if state == "done" else job.progress, updated=timezone.now())
