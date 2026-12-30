"""A project's terminal: the page and its small API. Administrators and developers; a shell inside a running web app
(real data) is for administrators."""
import json

from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import path, re_path

from apps.core.models import audit, role_of

from .githttp import WRITE_ROLES
from .models import Repo
from .services import projscan, terminal, trust
from .services import git as G

ADMIN = ("superadmin", "admin")


def _repo(request, name):
    if role_of(request.user) not in WRITE_ROLES:
        raise Http404()
    return get_object_or_404(Repo, name=name, is_config=False)


def page(request, name):
    repo = _repo(request, name)
    ws = terminal.workspace(repo, request.user)
    missing = terminal.ready()
    try:
        scan = projscan.scan(repo)
    except G.GitError:
        scan = {"tool": "", "groups": [], "scripts": [], "wants": []}
    tools = terminal.tools() if not missing else []
    boss = role_of(request.user) in ADMIN
    return render(request, "forge/terminal.html", {
        "repo": repo, "missing": missing, "is_admin": boss, "boot": {
            "name": repo.name, "tools": tools, "tool": scan["tool"] or (ws.tool if ws else "") or "linux", "scan": scan,
            "tabs": terminal.tabs(ws, request.user) if ws else [], "live": terminal.live_parts(repo) if boss else [],
            "services": [{"key": k, "name": n, "hint": h} for k, (n, h) in terminal.SERVICES.items()],
            "wanted": ws.services if ws else [], "host": trust.here(request)[0], "keep_hours": terminal.KEEP // 3600}})


def _own(ws, sid, user):
    from apps.core import webterm
    if ws is None:
        raise LookupError("no such session")
    d = webterm.own(sid, user)
    if not webterm._meta(d).get("title", "").startswith(f"proj:{ws.key}:"):
        raise LookupError("no such session")
    return d


def tab(request, name, op, sid=""):
    """start · <sid>/out · <sid>/in · <sid>/size · <sid>/stop · <sid>/text"""
    from apps.core import webterm
    repo = _repo(request, name)
    try:
        if op == "start" and request.method == "POST":
            if terminal.ready():
                raise terminal.TerminalError("Docker is not set up on this box yet.")
            p = request.POST
            size = (max(20, min(int(p.get("cols") or 100), 500)), max(5, min(int(p.get("rows") or 30), 200)))
            if p.get("app"):
                if role_of(request.user) not in ADMIN:
                    raise terminal.TerminalError("Only administrators open a shell in a running app.")
                new = terminal.open_live(repo, request.user, p["app"], p.get("part", ""), *size)
                audit(request, "terminal-app", repo, app=p["app"], part=p.get("part", ""))
                return JsonResponse({"sid": new, "tool": "live", "label": f"{p['app']} · {p.get('part', '')}"})
            new, t = terminal.open_tab(repo, request.user, p.get("tool", ""), *size)
            audit(request, "terminal-project", repo, tool=t["key"])
            return JsonResponse({"sid": new, "tool": t["key"], "label": t["name"]})
        d = _own(terminal.workspace(repo, request.user), sid, request.user)
        if op == "out":
            data, off, done = webterm.read(d, max(0, int(request.GET.get("o") or 0)), wait=min(float(request.GET.get("w") or 1), 2))
            return JsonResponse({"data": webterm.encode(data), "o": off, "done": done})
        if op == "text":
            r = HttpResponse(webterm.transcript(d), content_type="text/plain; charset=utf-8")
            r["Content-Disposition"] = f'attachment; filename="{repo.name}-terminal.txt"'
            return r
        if request.method != "POST":
            raise Http404()
        if op == "in":
            webterm.write(d, str(json.loads(request.body or b"{}").get("data", "")))
        elif op == "size":
            webterm.resize(d, max(20, min(int(request.POST.get("cols") or 100), 500)), max(5, min(int(request.POST.get("rows") or 30), 200)))
        elif op == "stop":
            webterm.stop(d)
        return JsonResponse({"ok": True})
    except LookupError as e:
        return JsonResponse({"error": str(e), "done": True}, status=404)
    except (terminal.TerminalError, ValueError) as e:
        return JsonResponse({"error": str(e)}, status=400)


def state(request, name):
    repo = _repo(request, name)
    ws = terminal.workspace(repo, request.user)
    if request.method != "POST":
        return JsonResponse(terminal.state(ws, request.user))
    act = request.POST.get("action")
    try:
        ws = ws or terminal.workspace(repo, request.user, make=True)
        if act == "service":
            terminal.service(ws, request.POST.get("name", ""), request.POST.get("on") == "1")
        elif act == "door":
            number, open_ = terminal.open_door(ws, request.POST.get("port") or 0)
            return JsonResponse({"door": number, "apply": not open_})
        elif act == "door_close":
            terminal.close_door(ws, request.POST.get("port") or 0)
        elif act in ("stop", "remove"):
            terminal.stop(ws, remove=act == "remove")
            audit(request, f"workspace-{act}", repo)
        else:
            raise terminal.TerminalError("Unknown.")
        return JsonResponse({"ok": True})
    except (terminal.TerminalError, ValueError) as e:
        return JsonResponse({"error": str(e)}, status=400)


def preview_auth(request):
    """nginx asks before it shows a page being developed: only to the person whose terminal it runs in."""
    who = request.user
    hit = terminal.door(who, request.META.get("HTTP_X_EHS_DOOR", "")) if who.is_authenticated and role_of(who) in WRITE_ROLES else None
    if hit is None:
        return HttpResponse(status=403)
    r = HttpResponse(status=204)
    if str(hit[1]).startswith("app:"):                      # a web app that is live
        from apps.ide import live
        way = live.way(hit[1][4:])
        if way is None:
            return HttpResponse(status=403)
        r["X-EHS-To"], r["X-EHS-Live"] = way
        return r
    r["X-EHS-WS"], r["X-EHS-Port"] = hit[0], str(hit[1])
    r["X-EHS-To"] = f"http://unix:/run/ehs-ws/{hit[0]}/in.sock:"
    return r


N = r"(?P<name>[a-z0-9][a-z0-9._-]{0,59})"
urlpatterns = [
    path("preview-auth/", preview_auth), re_path(rf"^r/{N}/terminal/$", page), re_path(rf"^r/{N}/terminal/state/$", state),
    re_path(rf"^r/{N}/terminal/(?P<op>start)/$", tab),
    re_path(rf"^r/{N}/terminal/(?P<sid>[A-Za-z0-9-]{{1,60}})/(?P<op>out|in|size|stop|text)/$", tab)]
