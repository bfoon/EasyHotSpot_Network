"""The office's computers.  A computer with the backup client (static/vault/ehs-backup.py, one Python file) asks the
box what to back up and when, sends the list of its files, then only the files the box does not have yet; the box
cuts, deduplicates and seals them.  Computers without the client are read by the box (shared folder or SSH)."""
import json
import tarfile
import time

from django.utils import timezone

from apps.devices.models import encrypt

from ..engine.backends import BackendError
from ..engine.repo import RepoError
from ..models import Job, Machine, Run, default_keep, default_schedule
from .dest import VaultError, _slug, data_dir, open_repo
from . import jobs as J


def add(name, method, destination, config=None, password="", schedule=None, keep=None):
    name = (name or "").strip()[:60]
    if not name or Machine.objects.filter(name__iexact=name).exists():
        raise VaultError("Give the computer a name that is not used yet.")
    if method not in dict(Machine.METHODS):
        raise VaultError("Unknown method.")
    cfg = dict(config or {})
    if method == "smb" and not str(cfg.get("share", "")).startswith("//"):
        raise VaultError("Write the shared folder as //computer/share.")
    if method == "ssh" and (not cfg.get("host") or not cfg.get("user") or not cfg.get("paths")):
        raise VaultError("Type the address, the user name and at least one folder.")
    m = Machine(name=name, method=method, config=cfg, secret_enc=encrypt(password or ""),
                slug=_slug(name, Machine, "pc-"))
    token = m.new_token() if method == "client" else None
    m.save()
    Job.objects.create(name=f"Computer: {name}", machine=m, destination=destination, sources=[{"kind": "machine"}],
                       schedule=schedule or {**default_schedule(), "at": "12:30" if method == "client" else "00:30"},
                       keep=keep or default_keep(), excludes="\n".join(cfg.get("excludes") or []))
    return m, token


def machine_json(m):
    j = getattr(m, "job", None)
    cfg = {k: v for k, v in m.config.items() if not k.startswith("_")}
    return {"id": m.pk, "name": m.name, "method": m.method, "method_label": m.get_method_display(), "os": m.os,
            "config": cfg, "last_seen": m.last_seen.isoformat() if m.last_seen else None, "last_ip": m.last_ip,
            "info": m.info, "job": J.job_json(j) if j else None}


# ------------------------------------------------------------------ the client's conversation
def _session_dir(run):
    return data_dir("sessions", str(run.pk))


def checkin(m, info, ip=""):
    m.last_seen, m.last_ip = timezone.now(), ip[:45]
    m.os = str(info.get("os", ""))[:40] or m.os
    m.info = {k: info.get(k) for k in ("host", "version", "user", "free") if info.get(k) is not None}
    j = m.job
    now = timezone.now()
    if j.next_run is None and j.enabled:
        j.next_run = J.next_run(j.schedule, now)
        j.save(update_fields=["next_run"])
    due = bool(j.enabled and (m.run_now or (j.next_run and j.next_run <= now)))
    m.save()
    return {"name": m.name, "paths": m.config.get("paths") or [], "excludes": j.excludes.splitlines(), "due": due,
            "schedule": J.schedule_text(j.schedule), "next": j.next_run.isoformat() if j.next_run else None,
            "poll_seconds": 300, "enabled": j.enabled}


def begin(m, full=False):
    j = m.job
    Run.objects.filter(job=j, status="running", started__lt=timezone.now() - timezone.timedelta(hours=12)) \
        .update(status="failed", ended=timezone.now())
    run = Run.objects.create(job=j, destination=j.destination, kind="backup", title=j.name, trigger="client",
                             args={"full": bool(full)})
    d = _session_dir(run)
    repo = open_repo(j.destination)
    try:
        mine = [s for s in repo.snapshots() if s.get("job") == j.label]
        parent = mine[-1] if mine else None
        old = {}
        if parent and not full:
            old = {e["p"]: e for e in repo.entries(parent) if e["t"] == "f"}
        (d / "old.json").write_text(json.dumps(old))
        (d / "meta.json").write_text(json.dumps({"parent": parent["id"] if parent else None, "t0": time.time(),
                                                 "full": bool(full) or not parent}))
        (d / "entries.jsonl").write_text("")
        (d / "want.json").write_text("{}")
    finally:
        repo.close()
    Machine.objects.filter(pk=m.pk).update(run_now=False)
    run.say(f"{m.name} started its backup.")
    return run


def _run_of(m, run_id):
    run = Run.objects.filter(pk=run_id, job=m.job, status="running").first()
    if not run:
        raise VaultError("That backup session is over — start again.")
    return run


def plan(m, run_id, entries):
    """The client lists files (path, size, mtime…); the box answers which ones it needs."""
    run = _run_of(m, run_id)
    d = _session_dir(run)
    old = json.loads((d / "old.json").read_text())
    want = json.loads((d / "want.json").read_text())
    need, lines, reused, rbytes = [], [], 0, 0
    for e in entries[:20000]:
        rel = str(e.get("p", "")).replace("\\", "/").strip("/")
        if not rel or ".." in rel.split("/"):
            continue
        p = f"{m.slug}/{rel}"
        t = e.get("t", "f")
        if t == "d":
            lines.append({"p": p, "t": "d", "m": int(e.get("m") or 0)})
        elif t == "l":
            lines.append({"p": p, "t": "l", "l": str(e.get("l", "")), "m": int(e.get("m") or 0)})
        else:
            o = old.get(p)
            if o and o.get("s") == e.get("s") and o.get("m") == int(e.get("m") or 0):
                lines.append(o)
                reused += 1
                rbytes += o.get("s", 0)
            else:
                want[rel] = {"s": e.get("s", 0), "m": int(e.get("m") or 0), "o": e.get("o", 0o644)}
                need.append(rel)
    with open(d / "entries.jsonl", "a") as fh:
        for ln in lines:
            fh.write(json.dumps(ln, separators=(",", ":"), ensure_ascii=False) + "\n")
    (d / "want.json").write_text(json.dumps(want))
    st = run.progress
    run.tick(files=st.get("files", 0) + reused, bytes=st.get("bytes", 0) + rbytes,
             unchanged=st.get("unchanged", 0) + reused)
    return need


def upload(m, run_id, stream):
    """A tar stream of the files the box asked for."""
    run = _run_of(m, run_id)
    d = _session_dir(run)
    want = json.loads((d / "want.json").read_text())
    repo = open_repo(m.job.destination)
    files = nbytes = new = 0
    try:
        w = repo.writer()
        with tarfile.open(fileobj=stream, mode="r|") as tar:
            for ti in tar:
                rel = ti.name.replace("\\", "/").strip("/")
                if not ti.isfile() or rel not in want:
                    continue
                meta = want[rel]
                e = w.add_stream(f"{m.slug}/{rel}", tar.extractfile(ti), mtime=meta["m"], mode=int(meta.get("o") or 0o644))
                files += 1
                nbytes += e["s"]
        repo.flush()
        new = w.st["new"]
        with open(d / "entries.jsonl", "a") as fh:
            for ln in w.lines:
                fh.write(ln + "\n")
    except (tarfile.TarError, RepoError, BackendError, OSError) as e:
        raise VaultError(f"upload failed: {e}") from None
    finally:
        repo.close()
    st = run.progress
    run.tick(files=st.get("files", 0) + files, bytes=st.get("bytes", 0) + nbytes, new=st.get("new", 0) + new,
             changed=st.get("changed", 0) + files)
    return {"files": files, "bytes": nbytes, "stored": new}


def finish(m, run_id, errors=None):
    run = _run_of(m, run_id)
    d = _session_dir(run)
    meta = json.loads((d / "meta.json").read_text())
    j = m.job
    repo = open_repo(j.destination)
    try:
        w = repo.writer(host=m.name, job=j.label, tags=[j.name], full=meta["full"])
        w.t0 = meta["t0"]
        w.parent = {"id": meta["parent"]} if meta["parent"] else None
        w.lines = [ln for ln in (d / "entries.jsonl").read_text().splitlines() if ln]
        if not w.lines:
            raise VaultError("The computer sent no files — check the folders chosen for it.")
        st = run.progress
        w.st.update({"files": st.get("files", 0), "bytes": st.get("bytes", 0), "new": st.get("new", 0),
                     "changed": st.get("changed", 0), "unchanged": st.get("unchanged", 0), "read": st.get("bytes", 0)})
        w.errors = [str(x)[:200] for x in (errors or [])][:200]
        w.add_dir(m.slug)
        snap = w.finish(extra={"roots": {m.slug: f"(computer {m.name})"}, "name": j.name})
        J.after_snapshot(j, repo, snap, run)
    except (VaultError, RepoError, BackendError, OSError) as e:
        j.last_status, j.last_note = "failed", str(e)[:300]
        j.save()
        run.finish("failed", f"Failed: {e}")
        raise VaultError(str(e)) from None
    finally:
        repo.close()
        import shutil
        shutil.rmtree(d, ignore_errors=True)
    return run


def tar_stream(repo, snap, include, strip=""):
    """A tar file of part of a snapshot, produced piece by piece (nothing big is held in memory)."""
    inc = [i.strip("/") for i in include if i.strip("/")]
    for e in repo.entries(snap):
        p = e["p"]
        if inc and not any(p == i or p.startswith(i + "/") for i in inc):
            continue
        name = p[len(strip):].lstrip("/") if strip and p.startswith(strip) else p
        if not name:
            continue
        ti = tarfile.TarInfo(name)
        ti.mtime, ti.mode = e.get("m", 0), e.get("o", 0o644 if e["t"] == "f" else 0o755) & 0o7777
        if e["t"] == "d":
            ti.type = tarfile.DIRTYPE
            yield ti.tobuf(tarfile.PAX_FORMAT)
        elif e["t"] == "l":
            ti.type, ti.linkname = tarfile.SYMTYPE, e.get("l", "")
            yield ti.tobuf(tarfile.PAX_FORMAT)
        else:
            ti.size = e.get("s", 0)
            yield ti.tobuf(tarfile.PAX_FORMAT)
            for chunk in repo.read_file(e):
                yield chunk
            pad = -ti.size % 512
            if pad:
                yield b"\0" * pad
    yield b"\0" * 1024
