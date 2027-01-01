"""Running backups: sources, schedules, what to keep, second copies, checks, restore drills, restore, readiness."""
import datetime
import hashlib
import io
import json
import os
import random
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.utils import timezone

from apps.devices.models import decrypt

from ..engine.backends import BackendError
from ..engine.repo import RepoError, keep_by_policy
from ..models import Destination, Job, Run, Snap, VaultSettings
from .dest import VaultError, _agent, backend, data_dir, open_repo, refresh

BOX_DATA_SKIP = ["vault", "backups", "ears", "files", "forge/work", "forge/logs", "cctv/rec", "cctv/tmp", "cctv/live", "tmp",
                 "cache", "*.sock", "*.pid", "db.sqlite3*", "celerybeat*", "static"]
SOURCE_KINDS = {
    "state": "This box: settings, database, keys",
    "boxdata": "This box: its other data (designs, floor plans, certificates…)",
    "files": "File server: everything people stored",
    "cctv": "CCTV: recordings",
    "forge": "Code & pipelines: every repository",
    "folder": "A folder on the box or on a connected drive",
}


class Busy(VaultError):
    pass


def hostname():
    from apps.core.models import ApplianceSettings
    return ApplianceSettings.get().hostname or "easyhotspot"


def alert(level, title, message, dedupe=120):
    try:
        from apps.monitoring.services import notify
        notify(level, "vault", title, message, dedupe_minutes=dedupe)
    except Exception:                                          # noqa: BLE001 - an alert never breaks a backup
        pass


# ------------------------------------------------------------------ schedule
def next_run(schedule, after=None):
    after = timezone.localtime(after or timezone.now())
    every = (schedule or {}).get("every", "manual")
    if every in ("manual", "", None):
        return None
    if every == "interval":
        return after + datetime.timedelta(minutes=max(int(schedule.get("minutes") or 60), 5))
    try:
        hh, mm = [int(x) for x in str(schedule.get("at") or "01:30").split(":")[:2]]
    except ValueError:
        hh, mm = 1, 30
    if every == "hourly":
        t = after.replace(minute=mm % 60, second=0, microsecond=0)
        return t if t > after else t + datetime.timedelta(hours=1)
    days = [int(d) for d in (schedule.get("days") or range(7))] if every in ("daily", "weekly") else list(range(7))
    t = after.replace(hour=hh % 24, minute=mm % 60, second=0, microsecond=0)
    for _ in range(400):
        if t > after and ((every == "monthly" and t.day == min(int(schedule.get("day") or 1), 28)) or
                          (every != "monthly" and t.weekday() in days)):
            return t
        t += datetime.timedelta(days=1)
    return None


def schedule_text(s):
    every = (s or {}).get("every", "manual")
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    if every == "interval":
        return f"every {s.get('minutes', 60)} minutes"
    if every == "hourly":
        return f"every hour at :{str(s.get('at', '00:00')).split(':')[-1]}"
    if every in ("daily", "weekly"):
        d = sorted(int(x) for x in (s.get("days") or range(7)))
        return f"{'every day' if len(d) == 7 else ', '.join(names[x] for x in d)} at {s.get('at', '01:30')}"
    if every == "monthly":
        return f"day {s.get('day', 1)} of each month at {s.get('at', '01:30')}"
    return "only when started by hand" + (" or when its disk is plugged in" if (s or {}).get("on_connect") else "")


# ------------------------------------------------------------------ the box's own state
def _pg_dump_cmd():
    db = settings.DATABASES["default"]
    if "postgres" not in db["ENGINE"]:
        return None, None
    env = {**os.environ, "PGPASSWORD": db.get("PASSWORD") or ""}
    cmd = ["pg_dump", "--no-owner", "--no-privileges", "--clean", "--if-exists", "-d", db["NAME"]]
    for flag, key in (("-h", "HOST"), ("-p", "PORT"), ("-U", "USER")):
        if db.get(key):
            cmd += [flag, str(db[key])]
    return cmd, env


def add_state(w, run=None):
    """state/…: the portable settings file (restores on any version), the exact database, the secret key."""
    from apps.backup.services import build_archive
    now = time.time()
    w.add_dir("state")
    data, meta = build_archive(True, "vault")
    w.add_stream("state/settings.ehsb", io.BytesIO(data), mtime=now)
    cmd, env = _pg_dump_cmd()
    if cmd:
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
            w.add_stream("state/database.sql", p.stdout, mtime=now)
            err = p.stderr.read().decode(errors="replace")
            if p.wait() != 0:
                w.errors.append(f"database: {err.strip()[-200:]}")
        except FileNotFoundError:
            w.errors.append("database: pg_dump is not installed (apt install postgresql-client)")
    else:
        name = settings.DATABASES["default"]["NAME"]
        if name and os.path.exists(str(name)):
            tmp = tempfile.NamedTemporaryFile(suffix=".sqlite3", dir=data_dir("tmp"), delete=False)
            tmp.close()
            try:
                src, dst = sqlite3.connect(f"file:{name}?mode=ro", uri=True), sqlite3.connect(tmp.name)
                src.backup(dst)
                src.close()
                dst.close()
                with open(tmp.name, "rb") as fh:
                    w.add_stream("state/database.sqlite3", fh, mtime=now)
            finally:
                os.unlink(tmp.name)
    envf = os.environ.get("EHS_ENV_FILE", "/etc/easyhotspot/ehs.env")
    try:
        secret = Path(envf).read_bytes()
    except OSError:
        secret = f"EHS_SECRET_KEY={settings.SECRET_KEY}\n".encode()
    w.add_stream("state/secrets.env", io.BytesIO(secret), mtime=now, mode=0o600)
    about = {"hostname": meta["hostname"], "version": settings.VERSION, "created": meta["created"],
             "database": settings.DATABASES["default"]["ENGINE"].split(".")[-1]}
    w.add_stream("state/about.json", io.BytesIO(json.dumps(about, indent=1).encode()), mtime=now)


# ------------------------------------------------------------------ other computers (pulled)
def _ssh(machine):
    import paramiko
    c = machine.config
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        cli.connect(c.get("host", ""), port=int(c.get("port") or 22), username=c.get("user", ""),
                    password=decrypt(machine.secret_enc) or None, timeout=20, banner_timeout=20, allow_agent=False,
                    look_for_keys=False)
    except Exception as e:                                     # noqa: BLE001 - paramiko raises many kinds
        raise VaultError(f"{machine.name}: cannot sign in over SSH ({e})") from None
    return cli


def add_ssh(w, machine, run=None):
    cli = _ssh(machine)
    roots, c, name = {}, machine.config, machine.slug
    w.add_dir(name)
    try:
        sftp = cli.open_sftp()
        for path in c.get("paths") or []:
            path = path.rstrip("/") or "/"
            top = f"{name}/{path.strip('/').replace('/', '_') or 'root'}"
            roots[top] = path
            w.add_dir(top)
            stack = [(path, top)]
            while stack:
                d, rel = stack.pop()
                try:
                    items = sorted(sftp.listdir_attr(d), key=lambda a: a.filename)
                except OSError as ex:
                    w.errors.append(f"{d}: {ex}")
                    continue
                for a in items:
                    p, full = f"{rel}/{a.filename}", f"{d.rstrip('/')}/{a.filename}"
                    if w._skip(a.filename, p[len(top) + 1:]):
                        w.st["skipped"] += 1
                    elif stat.S_ISDIR(a.st_mode or 0):
                        w._add({"p": p, "t": "d", "o": (a.st_mode or 0o755) & 0o7777, "m": int(a.st_mtime or 0)})
                        stack.append((full, p))
                    elif stat.S_ISLNK(a.st_mode or 0):
                        try:
                            w._add({"p": p, "t": "l", "l": sftp.readlink(full) or "", "m": int(a.st_mtime or 0)})
                        except OSError:
                            pass
                    elif stat.S_ISREG(a.st_mode or 0):
                        old = w.old.get(p)
                        if old and not w.full and old.get("s") == a.st_size and old.get("m") == int(a.st_mtime or 0):
                            w.reuse(old)
                            continue
                        try:
                            with sftp.open(full, "rb") as fh:
                                fh.prefetch(a.st_size)
                                w.add_stream(p, fh, mtime=a.st_mtime, mode=(a.st_mode or 0o644) & 0o7777)
                        except OSError as ex:
                            w.errors.append(f"{full}: {ex}")
                        if run and w.st["files"] % 25 == 0:
                            run.tick(files=w.st["files"], bytes=w.st["bytes"])
        for i, cmd in enumerate(c.get("commands") or []):       # e.g. a database dump: its output is stored as a file
            fname = (cmd.get("name") or f"command-{i + 1}.out").replace("/", "_")
            _in, out, err = cli.exec_command(cmd.get("cmd", ""), timeout=3600)
            w.add_stream(f"{name}/commands/{fname}", out)
            if out.channel.recv_exit_status() != 0:
                w.errors.append(f"{fname}: {err.read().decode(errors='replace').strip()[-200:]}")
    finally:
        cli.close()
    return roots


def add_smb(w, machine, run=None):
    c = machine.config
    if not machine.slug:
        raise VaultError("no mount name")
    try:
        res = _agent("files_remount", slug=machine.slug)
        mnt = res.get("path") if isinstance(res, dict) else None
    except VaultError:
        mnt = None
    if not mnt:
        mnt = _agent("files_mount_share", timeout=90, kind="smb", source=c.get("share", ""), slug=machine.slug,
                     username=c.get("user", ""), password=decrypt(machine.secret_enc), domain=c.get("domain", ""),
                     version=c.get("version", ""), folder="")["path"]
    mnt = c.get("_path") or mnt                                # tests point this at a folder
    roots = {}
    subs = [s.strip("/\\").replace("\\", "/") for s in (c.get("paths") or [""])] or [""]
    w.add_dir(machine.slug)
    for sub in subs:
        top = f"{machine.slug}/{sub.replace('/', '_') or 'share'}"
        roots[top] = f"{c.get('share', '')}/{sub}".rstrip("/")
        w.add_tree(top, os.path.join(mnt, sub) if sub else mnt)
    return roots


# ------------------------------------------------------------------ feeding a snapshot
def feed(job, w, run=None):
    """Put the job's sources into the snapshot writer.  Returns {top folder in the snapshot: where it came from}."""
    roots = {}
    if job.machine_id:
        m = job.machine
        if m.method == "ssh":
            return add_ssh(w, m, run)
        if m.method == "smb":
            return add_smb(w, m, run)
        raise VaultError("This computer sends its backups itself (it has the backup client).")
    base_ex = list(w.excludes)
    for src in job.sources:
        kind = src.get("kind")
        if run:
            run.say(f"Reading: {SOURCE_KINDS.get(kind, kind)} {src.get('path', '')}".rstrip())
        if kind == "state":
            add_state(w, run)
            roots["state"] = "(this box)"
        elif kind == "boxdata":
            w.excludes = base_ex + BOX_DATA_SKIP
            w.add_tree("box-data", settings.DATA_DIR)
            w.excludes = base_ex
            roots["box-data"] = str(settings.DATA_DIR)
        elif kind == "files":
            from apps.files.models import Drive
            for dr in Drive.objects.all():
                top = f"files-{dr.pk}"
                w.add_tree(top, dr.root)
                roots[top] = str(dr.root)
        elif kind == "cctv":
            from apps.cctv import storage as cst
            from apps.cctv.models import Recording, Storage
            if src.get("what") == "all":
                stores = list(Storage.objects.exclude(status="retired"))
                for st in stores:
                    w.add_tree(f"cctv-{st.pk}", st.root)
                    roots[f"cctv-{st.pk}"] = str(st.root)
                if not stores:
                    w.add_tree("cctv-0", cst.default_path())
                    roots["cctv-0"] = cst.default_path()
            else:                                               # only what is locked as evidence
                w.add_dir("cctv-evidence")
                roots["cctv-evidence"] = "(protected recordings)"
                for rec in Recording.objects.filter(protected=True, deleted_at=None).select_related("camera", "storage"):
                    p = f"cctv-evidence/{rec.camera.slug}/{timezone.localtime(rec.start):%Y-%m-%d/%H%M%S}-{rec.pk}.mp4"
                    old = w.old.get(p)
                    if old and old.get("s") == rec.size and not w.full:
                        w.reuse(old)
                        continue
                    try:
                        with open(cst.open_path(rec), "rb") as fh:
                            w.add_stream(p, fh, mtime=rec.start.timestamp(), extra={"sha256": rec.sha256})
                    except (OSError, Exception) as ex:          # noqa: BLE001
                        w.errors.append(f"{p}: {ex}")
                cases = Path(settings.DATA_DIR) / "cctv" / "cases"
                if cases.is_dir():
                    w.add_tree("cctv-cases", cases)
                    roots["cctv-cases"] = str(cases)
        elif kind == "forge":
            p = Path(settings.DATA_DIR) / "forge" / "repos"
            if p.is_dir():
                w.add_tree("code", p)
                roots["code"] = str(p)
        elif kind == "folder":
            path = (src.get("path") or "").rstrip("/")
            if not path.startswith("/"):
                w.errors.append(f"folder: {path!r} is not a full path")
                continue
            top = "dir-" + (src.get("name") or path.strip("/").replace("/", "_"))[:60]
            w.add_tree(top, path)
            roots[top] = path
    return roots


# ------------------------------------------------------------------ catalogue
def sync_catalogue(dest, repo=None):
    own = repo is None
    repo = repo or open_repo(dest)
    try:
        snaps = repo.snapshots()
    finally:
        if own:
            repo.close()
    have = {s.sid: s for s in Snap.objects.filter(destination=dest)}
    jobs = {j.label: j for j in Job.objects.all()}
    for s in snaps:
        if s["id"] in have:
            continue
        j = jobs.get(s.get("job"))
        Snap.objects.create(destination=dest, sid=s["id"], job=j, job_name=s.get("name") or (j.name if j else s.get("job", "")),
                            host=s.get("host", ""), time=datetime.datetime.fromtimestamp(s["time"], datetime.timezone.utc),
                            mode=s.get("mode", ""), stats=s.get("stats", {}), roots=s.get("roots", {}))
    ids = {s["id"] for s in snaps}
    Snap.objects.filter(destination=dest).exclude(sid__in=ids).delete()
    return len(snaps)


def _lock(dest, seconds=6 * 3600):
    return cache.add(f"vault:lock:{dest.pk}", 1, seconds)


def _unlock(dest):
    cache.delete(f"vault:lock:{dest.pk}")


def apply_keep(job, repo, run=None):
    """Remove the snapshots the job's keep-rule no longer wants (their room comes back at the nightly clean-up)."""
    mine = [s for s in repo.snapshots() if s.get("job") == job.label]
    hold = set(Snap.objects.filter(destination=job.destination, hold=True).values_list("sid", flat=True))
    for s in mine:
        s["hold"] = s["id"] in hold
    keep = keep_by_policy(mine, job.keep or {})
    gone = 0
    for s in mine:
        if s["id"] not in keep:
            try:
                repo.delete_snapshot(s["id"])
                gone += 1
            except BackendError:
                pass                                            # a partner box keeps it until its lock runs out
    if gone and run:
        run.say(f"{gone} old snapshot{'s' if gone != 1 else ''} removed by the keep rule.")
    return gone


def copy_to_mirrors(dest, repo, run=None):
    out = []
    for m in dest.mirrors.all():
        try:
            res = repo.mirror_to(backend(m))
            m.mirrored, m.status, m.status_note = timezone.now(), "ok", ""
            m.save()
            sync_catalogue(m)
            refresh(m)
            out.append((m.name, True, res))
            if run:
                run.say(f"Second copy “{m.name}”: {res['files']} files, {res['bytes'] / 1e6:.1f} MB sent.")
        except (VaultError, BackendError, RepoError, OSError) as e:
            m.status, m.status_note = "missing", str(e)[:300]
            m.save()
            out.append((m.name, False, str(e)))
            if run:
                run.say(f"Second copy “{m.name}” failed: {e}")
    return out


def after_snapshot(job, repo, snap, run, roots=None):
    """Shared by box-run jobs and computers that push: catalogue, keep rule, second copies, job state."""
    dest = job.destination
    st = snap["stats"]
    run.snapshot, run.stats = snap["id"], {**st, "mode": snap["mode"]}
    apply_keep(job, repo, run)
    sync_catalogue(dest, repo)
    copies = copy_to_mirrors(dest, repo, run)
    refresh(dest, repo)
    now = timezone.now()
    job.last_ok, job.last_status = now, "warn" if (st["errors"] or any(not ok for _n, ok, _r in copies)) else "ok"
    if snap["mode"] == "full":
        job.last_full = now
    job.last_note = (f"{st['files']} files, {st['bytes'] / 1e6:.1f} MB — {st['stored'] / 1e6:.1f} MB new"
                     + (f", {st['errors']} could not be read" if st["errors"] else ""))
    job.next_run = next_run(job.schedule, now)
    job.save()
    for e in snap.get("errors", [])[:10]:
        run.say(f"Skipped: {e}")
    run.finish(job.last_status, f"Done: {job.last_note}. Snapshot {snap['id'][-12:]}.")
    return run


def run_job(job, mode="auto", trigger="manual", user="", run=None):
    dest = job.destination
    if not _lock(dest):
        raise Busy(f"“{dest.name}” is busy with another backup or check — try again in a moment.")
    run = run or Run.objects.create(job=job, destination=dest, kind="backup", title=job.name, trigger=trigger, user=user)
    repo = None
    try:
        repo = open_repo(dest)
        mine = [s for s in repo.snapshots() if s.get("job") == job.label]
        parent = mine[-1] if mine else None
        full = mode == "full" or (mode == "auto" and bool(parent) and job.full_every and
                                  (not job.last_full or (timezone.now() - job.last_full).days >= job.full_every))
        if not parent:
            job.last_full = timezone.now()
        run.say(f"{'Full backup: every file is read again' if full else 'Backup: only what changed is read'}"
                f" → {dest.name}.")
        w = repo.writer(host=hostname(), job=job.label, tags=[job.name], parent=parent, full=full,
                        excludes=job.excludes.splitlines())
        w.progress = lambda st: run.tick(files=st["files"], bytes=st["bytes"], new=st["new"])
        roots = feed(job, w, run)
        if not w.lines:
            raise VaultError("Nothing to back up: the job has no source that exists.")
        snap = w.finish(extra={"roots": roots, "name": job.name})
        return after_snapshot(job, repo, snap, run, roots)
    except (VaultError, BackendError, RepoError, OSError) as e:
        job.last_status, job.last_note = "failed", str(e)[:300]
        job.next_run = next_run(job.schedule)
        job.save()
        run.finish("failed", f"Failed: {e}")
        alert("critical", f"Backup “{job.name}” failed", str(e))
        return run
    finally:
        if repo:
            repo.close()
        _unlock(dest)


def due_jobs(now=None):
    now = now or timezone.now()
    out = []
    for j in Job.objects.filter(enabled=True).select_related("destination", "machine"):
        if j.machine_id and j.machine.method == "client":
            continue                                            # it asks the box when it is due
        if j.next_run is None:
            nr = next_run(j.schedule, now)
            if nr:
                Job.objects.filter(pk=j.pk).update(next_run=nr)
            continue
        if j.next_run <= now:
            out.append(j)
    return out


# ------------------------------------------------------------------ check, clean-up, drill
def check(dest, read=None, run=None, trigger="schedule"):
    if not _lock(dest, 3 * 3600):
        raise Busy(f"“{dest.name}” is busy.")
    run = run or Run.objects.create(destination=dest, kind="check", title=f"Check {dest.name}", trigger=trigger)
    repo = None
    try:
        repo = open_repo(dest)
        pct = VaultSettings.get().check_pct if read is None else read
        res = repo.check(read=pct / 100.0, progress=lambda i, n: run.tick(done=i, total=n))
        dest.check_note = (f"{res['read_packs']} of {res['packs']} packs read back, {res['pieces']} pieces verified"
                           if res["ok"] else "; ".join(res["problems"][:3]))[:300]
        if res["ok"]:
            dest.checked_ok = timezone.now()
        dest.save()
        run.stats = res
        for p in res["problems"]:
            run.say(p)
        if not res["ok"]:
            alert("critical", f"Backup repository “{dest.name}” is damaged", dest.check_note)
        return run.finish("ok" if res["ok"] else "failed", dest.check_note)
    except (VaultError, BackendError, RepoError, OSError) as e:
        return run.finish("failed", f"Failed: {e}")
    finally:
        if repo:
            repo.close()
        _unlock(dest)


def prune(dest, run=None, trigger="schedule"):
    if not _lock(dest, 3 * 3600):
        raise Busy(f"“{dest.name}” is busy.")
    run = run or Run.objects.create(destination=dest, kind="prune", title=f"Clean up {dest.name}", trigger=trigger)
    repo = None
    try:
        repo = open_repo(dest)
        for j in dest.jobs.all():
            apply_keep(j, repo, run)
        res = repo.prune(min_age=3600)
        sync_catalogue(dest, repo)
        refresh(dest, repo)
        run.stats = res
        return run.finish("ok", f"{res['freed'] / 1e6:.1f} MB given back, {res['packs_removed']} packs removed.")
    except (VaultError, BackendError, RepoError, OSError) as e:
        return run.finish("failed", f"Failed: {e}")
    finally:
        if repo:
            repo.close()
        _unlock(dest)


def drill(dest=None, trigger="schedule"):
    """Prove restores work: take the newest snapshot of every job, really restore a random handful of files to a
    scratch folder and compare each with what the snapshot says; for the box's state, open the settings file."""
    runs = []
    for d in ([dest] if dest else Destination.objects.filter(status="ok", mirror_of=None)):
        run = Run.objects.create(destination=d, kind="drill", title=f"Restore drill {d.name}", trigger=trigger)
        repo, tmp, bad, tested = None, Path(tempfile.mkdtemp(dir=data_dir("tmp"))), [], 0
        try:
            repo = open_repo(d)
            newest = {}
            for s in repo.snapshots():
                newest[s.get("job")] = s
            for s in newest.values():
                ents = [e for e in repo.entries(s) if e["t"] == "f"]
                pick = random.sample(ents, min(len(ents), 20))
                pick = [e for e in pick if e.get("s", 0) < 300 * 1024 * 1024]
                pick += [e for e in ents if e["p"] == "state/settings.ehsb" and e not in pick]
                t0 = time.time()
                res = repo.restore(s, tmp / s["id"], entries=pick)
                for e in pick:
                    f = tmp / s["id"] / e["p"]
                    if not f.exists() or f.stat().st_size != e.get("s", 0):
                        bad.append(f"{e['p']} did not come back whole")
                    elif e.get("sha256") and _sha(f) != e["sha256"]:
                        bad.append(f"{e['p']} came back changed")
                    elif e["p"] == "state/settings.ehsb":
                        from apps.backup.services import read_backup
                        try:
                            read_backup(f, None)
                        except Exception as ex:                # noqa: BLE001
                            bad.append(f"the settings file cannot be opened: {ex}")
                tested += len(pick)
                bad += res["errors"]
                run.say(f"{s.get('name') or s.get('job')}: {len(pick)} files restored and compared in {time.time() - t0:.1f} s.")
                if not bad:
                    Snap.objects.filter(destination=d, sid=s["id"]).update(drilled=timezone.now())
            run.stats = {"tested": tested, "problems": bad[:20]}
            if bad:
                alert("critical", f"Restore drill failed on “{d.name}”", "; ".join(bad[:3]))
            runs.append(run.finish("failed" if bad else "ok", "; ".join(bad[:5]) or f"{tested} files restored and verified."))
        except (VaultError, BackendError, RepoError, OSError) as e:
            runs.append(run.finish("failed", f"Failed: {e}"))
        finally:
            if repo:
                repo.close()
            shutil.rmtree(tmp, ignore_errors=True)
    return runs


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


# ------------------------------------------------------------------ browse & restore
def tree_cache(dest, sid, repo=None):
    """The snapshot's file list as a local file (one JSON per line), made once."""
    p = data_dir("cache", "tree") / f"{dest.repo_id}-{sid}.jsonl"
    if not p.exists():
        own = repo is None
        repo = repo or open_repo(dest)
        try:
            snap = repo.snapshot(sid)
            tmp = p.with_suffix(".part")
            with open(tmp, "w") as fh:
                for e in repo.entries(snap):
                    e.pop("c", None)
                    fh.write(json.dumps(e, separators=(",", ":"), ensure_ascii=False) + "\n")
            os.replace(tmp, p)
        finally:
            if own:
                repo.close()
    return p


def browse(dest, sid, path="", query=""):
    path, q, out, seen = path.strip("/"), query.strip().lower(), [], {}
    depth = path.count("/") + 1 if path else 0
    with open(tree_cache(dest, sid)) as fh:
        for line in fh:
            e = json.loads(line)
            p = e["p"]
            if q:
                if q in p.rsplit("/", 1)[-1].lower() and (not path or p.startswith(path + "/")):
                    out.append({"path": p, "name": p, "type": e["t"], "size": e.get("s", 0), "mtime": e.get("m")})
                    if len(out) >= 500:
                        break
                continue
            if path and not p.startswith(path + "/"):
                continue
            parts = p.split("/")
            if len(parts) == depth + 1:
                out.append({"path": p, "name": parts[-1], "type": e["t"], "size": e.get("s", 0), "mtime": e.get("m")})
            elif e["t"] == "f":
                top = "/".join(parts[:depth + 1])
                seen[top] = seen.get(top, 0) + e.get("s", 0)
    for o in out:
        if o["type"] == "d" and not q:
            o["size"] = seen.get(o["path"], 0)
    out.sort(key=lambda o: (o["type"] != "d", o["name"].lower()))
    return out


def restore(dest, sid, paths, mode="folder", folder="", user="", run=None):
    """mode: "original" (back where it came from, replacing), "folder" (a folder on the box)."""
    snap_row = Snap.objects.filter(destination=dest, sid=sid).first()
    run = run or Run.objects.create(destination=dest, kind="restore", title=f"Restore from {dest.name}", user=user,
                                    job=snap_row.job if snap_row else None, snapshot=sid)
    repo = None
    try:
        repo = open_repo(dest)
        snap = repo.snapshot(sid)
        roots = snap.get("roots", {})
        paths = [p.strip("/") for p in paths if p.strip("/")] or list(roots) or [""]
        total = {"files": 0, "bytes": 0, "error_count": 0, "errors": []}
        t0 = time.time()
        prog = lambda done, n, b: run.tick(files=done, total=n, bytes=b)
        if mode == "original":
            for p in paths:
                top = p.split("/")[0]
                orig = roots.get(top, "")
                if not orig.startswith("/"):
                    raise VaultError(f"“{top}” did not come from a folder of this box — restore it to a folder instead.")
                res = repo.restore(snap, orig, include=[p], strip=top, progress=prog)
                _sum(total, res)
            where = "where they came from"
        else:
            folder = (folder or "").strip() or str(data_dir("restored") / f"{timezone.localtime():%Y%m%d-%H%M%S}")
            if not folder.startswith("/") or ".." in folder.split("/"):
                raise VaultError("Type the full path of a folder.")
            try:
                os.makedirs(folder, exist_ok=True)
            except OSError as e:
                raise VaultError(f"The box cannot write to {folder}: {e.strerror or e}") from None
            _sum(total, repo.restore(snap, folder, include=[p for p in paths if p], progress=prog))
            where = folder
        took = max(time.time() - t0, 0.01)
        run.stats = {**total, "seconds": round(took, 2), "where": where, "mbps": round(total["bytes"] / took / 1e6, 1)}
        for e in total["errors"][:10]:
            run.say(e)
        return run.finish("warn" if total["error_count"] else "ok",
                          f"{total['files']} files ({total['bytes'] / 1e6:.1f} MB) restored to {where} in {took:.1f} s.")
    except (VaultError, BackendError, RepoError, OSError) as e:
        return run.finish("failed", f"Failed: {e}")
    finally:
        if repo:
            repo.close()


def _sum(total, res):
    total["files"] += res["files"]
    total["bytes"] += res["bytes"]
    total["error_count"] += res["error_count"]
    total["errors"] += res["errors"]


def restore_state(dest, sid, what="settings", user="", apply=True):
    """Bring the box itself back from a snapshot that holds "state".
    what: "settings" (the portable file: works across versions, keeps history tables that are in it),
          "database" (the exact database — a full disaster recovery onto a fresh box of the same version),
          "key" (only the secret key)."""
    run = Run.objects.create(destination=dest, kind="restore", title=f"Recover this box ({what})", user=user, snapshot=sid)
    tmp = Path(tempfile.mkdtemp(dir=data_dir("tmp")))
    repo = None
    try:
        repo = open_repo(dest)
        snap = repo.snapshot(sid)
        res = repo.restore(snap, tmp, include=["state"])
        if not res["files"]:
            raise VaultError("This snapshot does not hold the box's state.")
        st = tmp / "state"
        about = json.loads((st / "about.json").read_text()) if (st / "about.json").exists() else {}
        run.say(f"State of “{about.get('hostname', '?')}” (version {about.get('version', '?')}) from {about.get('created', '')[:16]}.")
        key = ""
        for ln in (st / "secrets.env").read_text().splitlines() if (st / "secrets.env").exists() else []:
            if ln.startswith("EHS_SECRET_KEY="):
                key = ln.split("=", 1)[1].strip()
        if what in ("database", "key") and key and key != settings.SECRET_KEY:
            _agent("vault_secret_set", key=key, restart=what == "key")
            run.say("The old box's secret key is back in place (saved passwords of routers, cameras and shares work again).")
        if what == "settings":
            from apps.backup.services import restore_backup
            meta = restore_backup(st / "settings.ehsb", None, apply=apply)
            run.say(f"Settings restored (made by version {meta.get('version')}).")
        elif what == "database":
            if about.get("version") and about["version"] != settings.VERSION:
                raise VaultError(f"The exact database was made by version {about['version']} and this box runs "
                                 f"{settings.VERSION}. Update (or install) the same version first, or restore the settings.")
            keep = _vault_rows()
            _load_database(st, run)
            _put_vault_rows(keep)
            run.say("Database restored. The services restart now.")
            try:
                _agent("vault_secret_set", key=key or settings.SECRET_KEY, restart=True)
            except VaultError:
                pass
        return run.finish("ok", "Done.")
    except (VaultError, BackendError, RepoError, OSError, ValueError, subprocess.CalledProcessError) as e:
        return run.finish("failed", f"Failed, nothing more was changed: {e}")
    finally:
        if repo:
            repo.close()
        shutil.rmtree(tmp, ignore_errors=True)


def _vault_rows():
    """The destinations this box knows now must survive loading an older database (or the next backup has nowhere to go)."""
    from django.core import serializers
    return serializers.serialize("json", list(Destination.objects.filter(mirror_of=None)) +
                                 list(Destination.objects.exclude(mirror_of=None)))


def _put_vault_rows(data):
    from django.core import serializers
    connection.close()
    for obj in serializers.deserialize("json", data):
        if not Destination.objects.filter(repo_id=obj.object.repo_id, kind=obj.object.kind, path=obj.object.path).exists():
            obj.object.pk = None
            obj.object.mirror_of = None if obj.object.mirror_of_id and not Destination.objects.filter(
                pk=obj.object.mirror_of_id).exists() else obj.object.mirror_of
            obj.object.save()


def _load_database(st, run):
    cmd, env = _pg_dump_cmd()
    if cmd and (st / "database.sql").exists():
        psql = ["psql", "--quiet", "--single-transaction", "-v", "ON_ERROR_STOP=1"] + cmd[cmd.index("-d"):]
        connection.close()
        with open(st / "database.sql", "rb") as fh:
            p = subprocess.run(psql, stdin=fh, env=env, capture_output=True, timeout=3600)
        if p.returncode != 0:
            raise VaultError(f"the database refused the dump: {p.stderr.decode(errors='replace').strip()[-300:]}")
    elif not cmd and (st / "database.sqlite3").exists():
        name = str(settings.DATABASES["default"]["NAME"])
        connection.close()
        src, dst = sqlite3.connect(str(st / "database.sqlite3")), sqlite3.connect(name)
        src.backup(dst)
        src.close()
        dst.close()
    else:
        raise VaultError("this snapshot's database is of another kind than this box's")


# ------------------------------------------------------------------ how ready are we
def readiness():
    now = timezone.now()
    s = VaultSettings.get()
    jobs = list(Job.objects.filter(enabled=True).select_related("destination", "machine"))
    dests = list(Destination.objects.all())
    primaries = [d for d in dests if not d.mirror_of_id]
    items = []

    def add(key, pts, ok, title, hint):
        items.append({"key": key, "points": pts, "ok": bool(ok), "title": title, "hint": hint})
    state = [j for j in jobs if any(x.get("kind") == "state" for x in j.sources)]
    fresh = [j for j in state if j.last_ok and (now - j.last_ok).total_seconds() < 26 * 3600]
    add("state", 25, fresh, "This box is backed up every day",
        "Make a job with “This box: settings, database, keys” on a daily schedule.")
    off = [d for d in dests if d.offsite and d.status == "ok" and
           ((d.mirror_of_id and d.mirrored and (now - d.mirrored).days < 3) or
            (not d.mirror_of_id and any(j.last_ok and (now - j.last_ok).days < 3 for j in d.jobs.all())))]
    add("offsite", 20, off, "A copy lives somewhere else",
        "Add a second copy on a partner box, an SFTP server, or a disk you take home.")
    add("key", 15, primaries and all(d.recovery_saved for d in primaries), "Recovery keys are written down",
        "Open each destination, print or copy its recovery key, and confirm.")
    add("check", 15, primaries and all(d.checked_ok and (now - d.checked_ok).days < 8 for d in primaries),
        "Repositories were checked this week", "The nightly check does it; press Check now on a destination.")
    drilled = Snap.objects.filter(drilled__gte=now - datetime.timedelta(days=8)).exists()
    add("drill", 15, drilled, "A restore was really tried this week", "Press Run a restore drill.")
    late = [j for j in jobs if j.last_status == "failed" or
            (j.schedule.get("every", "manual") != "manual" and
             (not j.last_ok or (now - j.last_ok).total_seconds() > s.alert_hours * 3600))]
    add("jobs", 10, jobs and not late, "No job is failing or late",
        ", ".join(j.name for j in late[:4]) or "Create a job.")
    return {"score": sum(i["points"] for i in items if i["ok"]), "items": items,
            "late": [j.pk for j in late]}


def job_json(j):
    last = j.runs.first()
    return {"id": j.pk, "name": j.name, "enabled": j.enabled, "sources": j.sources, "excludes": j.excludes,
            "destination": j.destination_id, "destination_name": j.destination.name, "schedule": j.schedule,
            "schedule_text": schedule_text(j.schedule), "full_every": j.full_every, "keep": j.keep,
            "next_run": j.next_run.isoformat() if j.next_run else None,
            "last_ok": j.last_ok.isoformat() if j.last_ok else None, "last_status": j.last_status,
            "last_note": j.last_note, "machine": j.machine_id, "snapshots": j.snaps.count(),
            "running": bool(last and last.status == "running"), "run": last.pk if last else None}


def run_json(r, log=False):
    out = {"id": r.pk, "kind": r.kind, "kind_label": r.get_kind_display(), "title": r.title, "status": r.status,
           "trigger": r.trigger, "started": r.started.isoformat(), "ended": r.ended.isoformat() if r.ended else None,
           "stats": r.stats, "progress": r.progress, "snapshot": r.snapshot, "job": r.job_id, "user": r.user,
           "destination": r.destination.name if r.destination_id else ""}
    if log:
        out["log"] = r.log
    return out


def snap_json(s):
    return {"id": s.sid, "destination": s.destination_id, "destination_name": s.destination.name, "job": s.job_id,
            "job_name": s.job_name, "host": s.host, "time": s.time.isoformat(), "mode": s.mode, "stats": s.stats,
            "roots": s.roots, "hold": s.hold, "note": s.note, "drilled": s.drilled.isoformat() if s.drilled else None,
            "has_state": "state" in (s.roots or {})}
