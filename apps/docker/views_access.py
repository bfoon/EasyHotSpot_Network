"""Docker › API & access: every key and every project the AI was let into, on one page, with one switch for all."""
from django.contrib import messages
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.core.models import audit

from .models import AccessCall, AppAccess, DockerSettings, WebApp
from .services import access as A
from .services import appdb, share
from .services.engine import DockerError
from .views import WRITERS, _can, _ctx

DAYS = [(0, "no end"), (1, "a day"), (7, "a week"), (30, "a month"), (365, "a year")]


def _projects():
    from apps.core.modules import is_enabled
    if not is_enabled("forge"):
        return []
    from apps.forge.models import Repo
    return Repo.objects.filter(web_apps=None).order_by("name")


def index(request):
    if request.method == "POST":
        if not _can(request, WRITERS):
            return HttpResponseForbidden("Your account cannot change this.")
        a = request.POST.get("a")
        if a in ("stop", "resume"):
            DockerSettings.objects.filter(pk=DockerSettings.get().pk).update(access_stopped=a == "stop")
            share.changed()
            audit(request, f"access_{a}", None)
            messages.success(request, "Stopped: no key, no AI and no public address reaches anything on this box."
                             if a == "stop" else "Access works again, as it was.")
        elif a in ("on", "off", "delete"):
            row = get_object_or_404(AppAccess, pk=request.POST.get("pk"))
            audit(request, f"access_{a}", row, target=row.target)
            if a == "delete":
                row.delete()
            else:
                AppAccess.objects.filter(pk=row.pk).update(enabled=a == "on")
            messages.success(request, f"{row.name}: {'on again' if a == 'on' else 'stopped' if a == 'off' else 'removed'}.")
        return redirect("/docker/access/")
    rows = AppAccess.objects.select_related("app", "repo")
    return render(request, "docker/access.html", _ctx(request, "access", rows=rows, labels={k: t for k, t, _d, _i in A.SCOPES},
                                                      public=[a for a in WebApp.objects.exclude(share="off") if a.shared != "off"],
                                                      calls=AccessCall.objects.select_related("access", "access__app", "access__repo")[:25]))


def _fill(request, row):
    p = request.POST
    row.name = p.get("name", "").strip()[:60] or ("The box's AI" if row.kind == "ai" else "My app")
    row.scopes = [k for k in A.SCOPE_KEYS if k in p.getlist("scope")]
    if "data_write" in row.scopes and "data" not in row.scopes:
        row.scopes.append("data")
    if "commit" in row.scopes and "code" not in row.scopes:
        row.scopes.append("code")
    row.tables = [t[:63] for t in p.getlist("table")][:200]
    row.commit_to = "live" if p.get("commit_to") == "live" else "branch"
    row.ask_first = p.get("ask_first") == "on"
    row.rate = max(1, min(int(p.get("rate") or 120), 6000))
    row.origins, row.only_from = p.get("origins", "")[:2000], p.get("only_from", "")[:2000]
    if "days" in p and p["days"] != "keep":
        d = int(p.get("days") or 0)
        row.expires = timezone.now() + timezone.timedelta(days=min(d, 3650)) if d else None
    if not row.scopes:
        raise DockerError("Tick at least one thing it may do.")


def _form(request, row, target="", key="", **kw):
    chosen = list(row.tables or [])
    return render(request, "docker/access_form.html", _ctx(
        request, "access", row=row, target=target, scopes=A.SCOPES, days=DAYS, chosen=chosen, new_key=key,
        apps=WebApp.objects.all(), projects=_projects(), **kw))


def new(request):
    if not _can(request, WRITERS):
        return HttpResponseForbidden("Your account cannot give access.")
    kind = "ai" if (request.POST.get("kind") or request.GET.get("kind")) == "ai" else "key"
    row = AppAccess(kind=kind, scopes=["view", "code", "commit"] if kind == "ai" else ["site"], name="")
    target = request.POST.get("target") or request.GET.get("for") or ""
    if request.method != "POST":
        return _form(request, row, target)
    row.app = WebApp.objects.filter(name=target).first()
    if row.app is None:
        row.repo = next((r for r in _projects() if r.name == target), None)
    try:
        if row.app is None and row.repo is None:
            raise DockerError("Choose an app or a project.")
        _fill(request, row)
        if kind == "ai" and AppAccess.objects.filter(kind="ai", app=row.app, repo=row.repo).exists():
            raise DockerError(f"The box's AI has access to {target} already: change it there.")
    except (DockerError, ValueError) as e:
        messages.error(request, str(e))
        return _form(request, row, target)
    row.created_by = request.user.get_username()
    key = A.new_key(row) if kind == "key" else ""
    row.save()
    audit(request, "access_new", row, target=target, scopes=row.scopes, kind=kind)
    if key:
        return _form(request, row, target, key, saved=True, log=[], base=_base(request, row))
    messages.success(request, f"The box's AI may work on {target} now. Ask it on AI › Ask the AI.")
    return redirect(f"/docker/access/{row.pk}/")


def _base(request, row):
    return {"here": f"{request.scheme}://{request.get_host()}/gw/{row.target}",
            "public": row.app.share_api if row.app_id and row.app.shared != "off" else ""}


def detail(request, pk):
    row = get_object_or_404(AppAccess.objects.select_related("app", "repo"), pk=pk)
    key = ""
    if request.method == "POST":
        if not _can(request, WRITERS):
            return HttpResponseForbidden("Your account cannot change this.")
        a = request.POST.get("a")
        try:
            if a == "new_key" and row.kind == "key":
                key = A.new_key(row)
                messages.success(request, "A new key: the old one stopped working just now.")
            else:
                _fill(request, row)
                messages.success(request, "Saved: it counts from the next call.")
            row.save()
            audit(request, f"access_{a or 'save'}", row, target=row.target, scopes=row.scopes)
        except (DockerError, ValueError) as e:
            messages.error(request, str(e))
        if not key:
            return redirect(f"/docker/access/{row.pk}/")
    return _form(request, row, row.target, key, saved=True, log=row.log.all()[:30], base=_base(request, row))


def tables(request):
    """The tables of an app's database, to tick."""
    if not _can(request, WRITERS):
        return HttpResponseForbidden("no")
    app = get_object_or_404(WebApp, name=request.GET.get("app", ""))
    try:
        t = appdb.tables(app)
    except DockerError as e:
        return JsonResponse({"error": str(e), "tables": []})
    return JsonResponse({"tables": [{"name": k, "rows": v["rows"], "columns": list(v["columns"])} for k, v in t.items()]})
