"""Backup & recovery API — /api/v1/vault/…

  * pages and scripts: a signed-in administrator (session + CSRF) or "Authorization: Token <api token>";
    read-only accounts may look;
  * the office's computers: "Authorization: Machine <token>" on /client/…;
  * partner boxes: signed requests on /peer/o/… (see services/peer.py).
"""
import functools
import json

from django.http import Http404, HttpResponse, JsonResponse, StreamingHttpResponse
from django.urls import path, re_path
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from apps.core.models import audit, role_of
from apps.devices.models import encrypt

from .engine.backends import BackendError
from .engine.repo import RepoError
from .models import Destination, Job, Machine, Partner, Run, Snap, VaultSettings, default_keep, default_schedule
from .services import dest as D
from .services import jobs as J
from .services import machines as M
from .services import peer as P
from .services.dest import VaultError

ADMIN = ("superadmin", "admin")
VIEW = ADMIN + ("viewer",)


def body(request):
    try:
        return json.loads(request.body or b"{}")
    except ValueError:
        raise VaultError("bad JSON") from None


def api(*methods, admin=True):
    def deco(fn):
        @csrf_exempt
        @functools.wraps(fn)
        def view(request, *a, **kw):
            from apps.files.api import _authenticate
            if request.method not in methods:
                return JsonResponse({"error": "method not allowed"}, status=405)
            user, err = _authenticate(request)
            if user is None:
                return JsonResponse({"error": err}, status=401)
            role = role_of(user)
            if role not in VIEW or (role not in ADMIN and (admin or request.method != "GET")):
                return JsonResponse({"error": "Only an administrator can do that."}, status=403)
            request.vuser = user
            try:
                out = fn(request, *a, **kw)
            except J.Busy as e:
                return JsonResponse({"error": str(e)}, status=409)
            except (VaultError, RepoError, BackendError, ValueError, KeyError, TypeError) as e:
                return JsonResponse({"error": str(e) or e.__class__.__name__}, status=400)
            except (Destination.DoesNotExist, Job.DoesNotExist, Machine.DoesNotExist, Partner.DoesNotExist,
                    Run.DoesNotExist, Snap.DoesNotExist, Http404):
                return JsonResponse({"error": "Not found."}, status=404)
            return out if isinstance(out, (HttpResponse, StreamingHttpResponse)) else JsonResponse(out)
        return view
    return deco


def _bg(task, *args):
    """Start in the background (in tests and on a development machine it simply runs)."""
    task.delay(*args)


# ------------------------------------------------------------------ overview
@api("GET", admin=False)
def overview(request):
    dests = list(Destination.objects.all())
    jobs = list(Job.objects.select_related("destination", "machine"))
    latest = {}
    for s in Snap.objects.filter(destination__mirror_of=None).order_by("time"):
        latest[(s.destination_id, s.job_id or s.job_name)] = s
    protected = sum(s.stats.get("bytes", 0) for s in latest.values())
    logical = Snap.objects.filter(destination__mirror_of=None).count() and sum(
        s.stats.get("bytes", 0) for s in Snap.objects.filter(destination__mirror_of=None))
    stored = sum(d.used_bytes for d in dests if not d.mirror_of_id)
    return {"ready": J.readiness(), "destinations": [D.dest_json(d) for d in dests], "jobs": [J.job_json(j) for j in jobs],
            "runs": [J.run_json(r) for r in Run.objects.select_related("destination")[:12]],
            "totals": {"protected": protected, "logical": logical or 0, "stored": stored,
                       "snapshots": Snap.objects.filter(destination__mirror_of=None).count(),
                       "machines": Machine.objects.count(), "partners": Partner.objects.count()},
            "host": J.hostname(), "now": timezone.now().isoformat(), "admin": role_of(request.vuser) in ADMIN}


@api("GET", admin=False)
def sources(request):
    from apps.core.modules import enabled_keys
    on = set(enabled_keys())
    need = {"files": "files", "cctv": "cctv", "forge": "forge"}
    return {"kinds": [{"kind": k, "label": v} for k, v in J.SOURCE_KINDS.items() if need.get(k, "vault") in on | {"vault"}],
            "keep": default_keep(), "schedule": default_schedule()}


# ------------------------------------------------------------------ destinations
@api("GET", "POST", admin=False)
def destinations(request):
    if request.method == "GET":
        return {"destinations": [D.dest_json(d) for d in Destination.objects.all()]}
    b = body(request)
    mirror = Destination.objects.get(pk=b["mirror_of"]) if b.get("mirror_of") else None
    opts = {k: b.get(k) for k in ("path", "device", "erase", "source", "username", "share_password", "domain", "version",
                                  "drive", "host", "port", "user", "code") if b.get(k) not in (None, "")}
    d, rec = D.create(b.get("name"), b.get("kind", "local"), password=b.get("password", ""), existing=bool(b.get("existing")),
                      recovery=b.get("recovery", ""), offsite=b.get("offsite"), mirror_of=mirror, **opts)
    audit(request, "vault-destination-add", d)
    return {"destination": D.dest_json(d), "recovery_key": rec}


@api("GET", "POST", "DELETE")
def destination(request, pk):
    d = Destination.objects.get(pk=pk)
    if request.method == "DELETE":
        D.remove(d)
        return {"ok": True}
    if request.method == "GET":
        return {"destination": D.dest_json(D.refresh(d))}
    b = body(request)
    act = b.get("action")
    from . import tasks
    if act == "check":
        run = Run.objects.create(destination=d, kind="check", title=f"Check {d.name}", trigger="manual", status="queued")
        _bg(tasks.check_task, d.pk, int(b.get("read", 100)), run.pk)
        return {"run": run.pk}
    if act == "prune":
        run = Run.objects.create(destination=d, kind="prune", title=f"Clean up {d.name}", trigger="manual", status="queued")
        _bg(tasks.prune_task, d.pk, run.pk)
        return {"run": run.pk}
    if act == "drill":
        runs = J.drill(d, trigger="manual")
        return {"run": runs[0].pk if runs else None}
    if act == "sync":
        return {"snapshots": J.sync_catalogue(d), "destination": D.dest_json(D.refresh(d))}
    if act == "recovery_saved":
        d.recovery_saved = True
        d.save(update_fields=["recovery_saved"])
    elif act == "new_recovery":
        repo = D.open_repo(d)
        try:
            key = repo.new_recovery_key()
        finally:
            repo.close()
        d.recovery_saved = False
        d.save(update_fields=["recovery_saved"])
        audit(request, "vault-recovery-key", d)
        return {"recovery_key": key}
    elif act == "copy_now":
        src = d.mirror_of or d
        repo = D.open_repo(src)
        try:
            res = J.copy_to_mirrors(src, repo)
        finally:
            repo.close()
        return {"copies": [[n, ok, str(r)] for n, ok, r in res]}
    else:
        if "name" in b:
            d.name = str(b["name"]).strip()[:60] or d.name
        if "offsite" in b:
            d.offsite = bool(b["offsite"])
        d.save()
    return {"destination": D.dest_json(d)}


@api("GET")
def disks(request):
    from apps.cctv import storage as cst
    try:
        ds = cst.disks()
    except Exception as e:                                     # noqa: BLE001
        raise VaultError(str(e)) from None
    drives = []
    try:
        from apps.files.models import Drive
        drives = [{"id": x.pk, "name": x.name, "path": x.path} for x in Drive.objects.all()]
    except Exception:                                          # noqa: BLE001
        pass
    return {"disks": ds, "drives": drives}


# ------------------------------------------------------------------ jobs
def _job_fields(j, b):
    if "name" in b:
        j.name = str(b["name"]).strip()[:80] or j.name
    if "enabled" in b:
        j.enabled = bool(b["enabled"])
    if "sources" in b and not j.machine_id:
        srcs = []
        for s in b["sources"] or []:
            if s.get("kind") not in J.SOURCE_KINDS:
                raise VaultError("Unknown source.")
            if s["kind"] == "folder" and not str(s.get("path", "")).startswith("/"):
                raise VaultError("Write a folder as its full path, like /srv/data.")
            srcs.append({k: s[k] for k in ("kind", "path", "name", "what") if s.get(k)})
        if not srcs:
            raise VaultError("Choose at least one thing to back up.")
        j.sources = srcs
    if "excludes" in b:
        j.excludes = str(b["excludes"])[:4000]
    if "destination" in b:
        d = Destination.objects.get(pk=b["destination"])
        if d.mirror_of_id:
            raise VaultError("A second copy is filled automatically — choose the first destination.")
        j.destination = d
    if "schedule" in b:
        s = b["schedule"] or {}
        if s.get("every") not in ("manual", "interval", "hourly", "daily", "weekly", "monthly"):
            raise VaultError("Unknown schedule.")
        j.schedule = {"every": s["every"], "at": str(s.get("at") or "01:30")[:5], "minutes": int(s.get("minutes") or 60),
                      "days": [int(x) for x in (s.get("days") or range(7))][:7], "day": int(s.get("day") or 1),
                      "on_connect": bool(s.get("on_connect"))}
        j.next_run = J.next_run(j.schedule)
    if "keep" in b:
        j.keep = {k: max(int((b["keep"] or {}).get(k) or 0), 0) for k in ("last", "hourly", "daily", "weekly", "monthly",
                                                                         "yearly", "days")}
    if "full_every" in b:
        j.full_every = max(int(b["full_every"] or 0), 0)


@api("GET", "POST", admin=False)
def jobs(request):
    if request.method == "GET":
        return {"jobs": [J.job_json(j) for j in Job.objects.select_related("destination", "machine")]}
    b = body(request)
    j = Job(name="Backup", destination=Destination.objects.get(pk=b["destination"]))
    _job_fields(j, {"sources": [], **b} if "sources" not in b else b)
    j.save()
    audit(request, "vault-job-add", j)
    return {"job": J.job_json(j)}


@api("GET", "POST", "DELETE")
def job(request, pk):
    j = Job.objects.select_related("destination", "machine").get(pk=pk)
    if request.method == "DELETE":
        if j.machine_id:
            raise VaultError("Remove the computer instead.")
        j.delete()
        return {"ok": True}
    if request.method == "POST":
        b = body(request)
        if b.get("action") == "run":
            if j.machine_id and j.machine.method == "client":
                Machine.objects.filter(pk=j.machine_id).update(run_now=True)
                return {"queued": True, "note": "The computer starts at its next check (within 5 minutes)."}
            run = Run.objects.create(job=j, destination=j.destination, kind="backup", title=j.name, trigger="manual",
                                     user=request.vuser.get_username(), status="queued")
            from . import tasks
            _bg(tasks.run_job_task, j.pk, b.get("mode") or "auto", run.pk)
            return {"run": run.pk}
        _job_fields(j, b)
        j.save()
    return {"job": J.job_json(j), "runs": [J.run_json(r) for r in j.runs.all()[:20]]}


@api("GET", admin=False)
def runs(request):
    qs = Run.objects.select_related("destination")
    if request.GET.get("job"):
        qs = qs.filter(job_id=request.GET["job"])
    return {"runs": [J.run_json(r) for r in qs[:int(request.GET.get("limit") or 60)]]}


@api("GET", admin=False)
def run(request, pk):
    return {"run": J.run_json(Run.objects.select_related("destination").get(pk=pk), log=True)}


# ------------------------------------------------------------------ snapshots & restore
@api("GET", admin=False)
def snapshots(request):
    qs = Snap.objects.select_related("destination")
    for key in ("job", "destination"):
        if request.GET.get(key):
            qs = qs.filter(**{f"{key}_id": request.GET[key]})
    return {"snapshots": [J.snap_json(s) for s in qs[:500]]}


def _snap(request_or_dict):
    g = request_or_dict
    return Snap.objects.select_related("destination").get(destination_id=g.get("destination"), sid=g.get("snapshot"))


@api("POST")
def snapshot_action(request):
    b = body(request)
    s = _snap(b)
    if b.get("action") == "delete":
        if s.hold:
            raise VaultError("It is on hold — release it first.")
        repo = D.open_repo(s.destination)
        try:
            repo.delete_snapshot(s.sid)
        finally:
            repo.close()
        audit(request, "vault-snapshot-delete", s)
        s.delete()
        return {"ok": True}
    if "hold" in b:
        s.hold = bool(b["hold"])
    if "note" in b:
        s.note = str(b["note"])[:200]
    s.save()
    return {"snapshot": J.snap_json(s)}


@api("GET", admin=False)
def browse(request):
    s = _snap(request.GET)
    return {"items": J.browse(s.destination, s.sid, request.GET.get("path", ""), request.GET.get("q", "")),
            "snapshot": J.snap_json(s)}


@api("POST")
def restore(request):
    b = body(request)
    s = _snap(b)
    mode = b.get("mode", "folder")
    if mode == "original" and b.get("confirm") != "RESTORE":
        raise VaultError("Type RESTORE to put the files back over the present ones.")
    run = Run.objects.create(destination=s.destination, kind="restore", title=f"Restore from {s.destination.name}",
                             user=request.vuser.get_username(), job=s.job, snapshot=s.sid, status="queued")
    audit(request, "vault-restore", s, mode=mode)
    from . import tasks
    _bg(tasks.restore_task, s.destination_id, s.sid, list(b.get("paths") or []), mode, b.get("folder", ""), run.pk)
    return {"run": run.pk}


@api("POST")
def restore_state(request):
    b = body(request)
    s = _snap(b)
    if b.get("confirm") != "RECOVER":
        raise VaultError("Type RECOVER to replace this box's settings with the ones in the snapshot.")
    if role_of(request.vuser) != "superadmin" and b.get("what") == "database":
        raise VaultError("Only the main administrator can replace the whole database.")
    audit(request, "vault-recover", s, what=b.get("what"))
    r = J.restore_state(s.destination, s.sid, b.get("what") or "settings", user=request.vuser.get_username())
    return {"run": J.run_json(r, log=True)}


@api("GET")
def download(request):
    s = _snap(request.GET)
    repo = D.open_repo(s.destination)
    snap = repo.snapshot(s.sid)
    paths = [p for p in request.GET.getlist("path") if p]
    audit(request, "vault-download", s)

    def gen():
        try:
            yield from M.tar_stream(repo, snap, paths)
        finally:
            repo.close()
    resp = StreamingHttpResponse(gen(), content_type="application/x-tar")
    resp["Content-Disposition"] = f'attachment; filename="restore-{s.sid[-12:]}.tar"'
    return resp


# ------------------------------------------------------------------ the office's computers
@api("GET", "POST", admin=False)
def machines(request):
    if request.method == "GET":
        return {"machines": [M.machine_json(m) for m in Machine.objects.select_related("job", "job__destination")],
                "client": "/static/vault/ehs-backup.py"}
    b = body(request)
    m, token = M.add(b.get("name"), b.get("method", "client"), Destination.objects.get(pk=b["destination"]),
                     config=b.get("config") or {}, password=b.get("password", ""))
    audit(request, "vault-machine-add", m)
    return {"machine": M.machine_json(m), "token": token}


@api("POST", "DELETE")
def machine(request, pk):
    m = Machine.objects.get(pk=pk)
    if request.method == "DELETE":
        if m.method == "smb" and m.slug:
            try:
                D._agent("files_unmount", slug=m.slug, forget=True)
            except VaultError:
                pass
        m.delete()                                             # its snapshots stay until the keep rule or you remove them
        return {"ok": True}
    b = body(request)
    token = None
    if b.get("action") == "token":
        token = m.new_token()
    if "config" in b:
        m.config = {**m.config, **{k: v for k, v in (b["config"] or {}).items() if not k.startswith("_")}}
        m.job.excludes = "\n".join(m.config.get("excludes") or [])
        m.job.save(update_fields=["excludes"])
    if b.get("password"):
        m.secret_enc = encrypt(b["password"])
    m.save()
    return {"machine": M.machine_json(m), "token": token}


def client(fn):
    @csrf_exempt
    @functools.wraps(fn)
    def view(request):
        h = request.META.get("HTTP_AUTHORIZATION", "")
        m = Machine.by_token(h[8:].strip()) if h.startswith("Machine ") else None
        if m is None or m.method != "client" or not VaultSettings.get().host_enabled:
            return JsonResponse({"error": "Unknown computer — make a new token on the box (Backup › Computers)."}, status=401)
        try:
            out = fn(request, m)
        except (VaultError, RepoError, BackendError, ValueError, KeyError) as e:
            return JsonResponse({"error": str(e)}, status=400)
        return out if isinstance(out, (HttpResponse, StreamingHttpResponse)) else JsonResponse(out)
    return view


CLIENT_FILES = {"ehs-backup.py": ("vault/ehs-backup.py", "text/x-python"),
                "setup.bat": ("vault/ehs-backup-setup.bat", "application/x-bat"),
                "setup.sh": ("vault/ehs-backup-setup.sh", "text/x-shellscript")}


def client_file(request, name):
    """The backup client and its setup scripts, for computers that are not signed in (the token is what lets a
    computer back up, not these files).  The setup scripts come with this box's address filled in."""
    from django.contrib.staticfiles import finders
    if name not in CLIENT_FILES:
        raise Http404
    rel, ctype = CLIENT_FILES[name]
    path = finders.find(rel)
    if not path:
        raise Http404
    with open(path, encoding="utf-8", newline="") as fh:
        text = fh.read()
    if name.startswith("setup."):
        text = text.replace("__BOX__", request.build_absolute_uri("/").rstrip("/"), 1)
        text = text.replace("\r\n", "\n")
        if name.endswith(".bat"):
            text = text.replace("\n", "\r\n")                  # Windows runs batch files reliably only with CRLF
    resp = HttpResponse(text.encode("utf-8"), content_type=f"{ctype}; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{"ehs-backup-" + name if name.startswith("setup.") else name}"'
    resp["Cache-Control"] = "no-store"
    return resp


@client
def c_checkin(request, m):
    return M.checkin(m, body(request), getattr(request, "client_ip", "") or request.META.get("REMOTE_ADDR", ""))


@client
def c_begin(request, m):
    return {"run": M.begin(m, bool(body(request).get("full"))).pk}


@client
def c_plan(request, m):
    return {"need": M.plan(m, request.GET.get("run"), body(request).get("entries") or [])}


@client
def c_upload(request, m):
    return M.upload(m, request.GET.get("run"), request)


@client
def c_finish(request, m):
    r = M.finish(m, request.GET.get("run"), body(request).get("errors"))
    return {"status": r.status, "note": m.job.last_note, "snapshot": r.snapshot}


@client
def c_snapshots(request, m):
    return {"snapshots": [{"id": s.sid, "time": s.time.isoformat(), "files": s.stats.get("files", 0),
                           "bytes": s.stats.get("bytes", 0)} for s in Snap.objects.filter(job=m.job, destination__mirror_of=None)]}


@client
def c_download(request, m):
    sid = request.GET.get("snapshot") or "latest"
    qs = Snap.objects.filter(job=m.job, destination=m.job.destination)
    s = qs.first() if sid == "latest" else qs.filter(sid=sid).first()
    if not s:
        raise VaultError("No such snapshot of this computer.")
    sub = request.GET.get("path", "").replace("\\", "/").replace(":", "", 1).strip("/")
    repo = D.open_repo(s.destination)
    snap = repo.snapshot(s.sid)

    def gen():
        try:
            yield from M.tar_stream(repo, snap, [f"{m.slug}/{sub}".rstrip("/")], strip=m.slug)
        finally:
            repo.close()
    return StreamingHttpResponse(gen(), content_type="application/x-tar")


# ------------------------------------------------------------------ partners (boxes this box keeps backups for)
@api("GET", "POST")
def partners(request):
    if request.method == "GET":
        for p in Partner.objects.all():
            Partner.objects.filter(pk=p.pk).update(used_bytes=P.usage(p))
        return {"partners": [P.partner_json(p) for p in Partner.objects.all()],
                "url": request.build_absolute_uri("/").rstrip("/")}
    b = body(request)
    url = (b.get("url") or request.build_absolute_uri("/")).rstrip("/")
    p, code = P.make_partner(b.get("name"), b.get("quota_gb") or 200, b.get("immutable_days", 14), url)
    audit(request, "vault-partner-add", p)
    return {"partner": P.partner_json(p), "code": code}


@api("POST", "DELETE")
def partner(request, pk):
    p = Partner.objects.get(pk=pk)
    if request.method == "DELETE":
        b = body(request)
        if b.get("erase"):
            import shutil
            shutil.rmtree(P.root_of(p), ignore_errors=True)
        p.delete()
        return {"ok": True}
    b = body(request)
    if b.get("action") == "code":
        return {"code": P.code_for(p, (b.get("url") or request.build_absolute_uri("/")).rstrip("/"))}
    for k in ("quota_gb", "immutable_days"):
        if k in b:
            setattr(p, k, max(int(b[k] or 0), 0))
    if "enabled" in b:
        p.enabled = bool(b["enabled"])
    if "name" in b:
        p.name = str(b["name"])[:60] or p.name
    p.save()
    return {"partner": P.partner_json(p)}


@api("GET", "POST")
def settings_view(request):
    s = VaultSettings.get()
    if request.method == "POST":
        b = body(request)
        for k in ("host_enabled", "drill_weekly", "before_update"):
            if k in b:
                setattr(s, k, bool(b[k]))
        for k in ("upload_kbps", "alert_hours", "check_pct"):
            if k in b and str(b[k]).strip() != "":
                setattr(s, k, max(int(b[k]), 0))
        if "host_path" in b:
            hp = str(b["host_path"]).strip()
            if hp and not hp.startswith("/"):
                raise VaultError("Write the folder as a full path.")
            s.host_path = hp
        s.check_pct = min(s.check_pct, 100)
        s.save()
    return {"settings": {k: getattr(s, k) for k in ("host_enabled", "host_path", "upload_kbps", "alert_hours",
                                                    "drill_weekly", "check_pct", "before_update")}}


urlpatterns = [
    path("overview/", overview), path("sources/", sources), path("destinations/", destinations),
    path("destinations/<str:pk>/", destination), path("disks/", disks), path("jobs/", jobs), path("jobs/<str:pk>/", job),
    path("runs/", runs), path("runs/<str:pk>/", run), path("snapshots/", snapshots), path("snapshot/", snapshot_action),
    path("browse/", browse), path("restore/", restore), path("restore-state/", restore_state), path("download/", download),
    path("machines/", machines), path("machines/<str:pk>/", machine), path("partners/", partners),
    path("partners/<str:pk>/", partner), path("settings/", settings_view),
    path("client/checkin", c_checkin), path("client/begin", c_begin), path("client/plan", c_plan),
    path("client/upload", c_upload), path("client/finish", c_finish), path("client/snapshots", c_snapshots),
    path("client/download", c_download),
    re_path(r"^client/(?P<name>ehs-backup\.py|setup\.bat|setup\.sh)$", client_file),
    path("peer/o/", P.objects), path("peer/o/<path:name>", P.objects),
]
