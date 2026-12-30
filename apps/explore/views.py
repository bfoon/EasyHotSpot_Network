"""/explore/ — Easy's workbench: a question becomes charts, maps, networks, files or a deep look, and Play moves them all."""
import datetime

from django.contrib import messages
from django.db.models import Q
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from apps.buddy import brain, mind
from apps.core.models import audit, role_of

from . import deep, load, views_data, words
from .models import Analysis, Board

BOSS = ("superadmin", "admin")
RANGES = [(60, "1 hour"), (360, "6 hours"), (1440, "24 hours"), (10080, "7 days"), (43200, "30 days")]
IDEAS = [("bi-cpu", "What is using the processor?"), ("bi-diagram-2", "Play the network of the last 24 hours"), ("bi-search-heart", "Deep analysis of the box"), ("bi-geo-alt", "Map of my devices"),
         ("bi-grid-3x3", "When are the busiest hours?"), ("bi-hdd", "What fills the disk?"), ("bi-files", "Largest files"), ("bi-globe", "Internet traffic of the last 7 days")]


def boards(user):
    return Board.objects.filter(Q(user=user) | Q(shared=True)).select_related("user")


def index(request):
    b = boards(request.user).filter(pk=request.GET["board"]).first() if _uuid(request.GET.get("board")) else None
    from apps.mikrotik.models import MikroTik
    from apps.core.modules import is_enabled
    ideas = list(IDEAS)
    if is_enabled("mikrotik") and (m := MikroTik.objects.filter(enabled=True).first()):
        ideas.insert(3, ("bi-search-heart", f"Deep analysis of {m.name}"))
    return render(request, "explore/index.html", {"q": (request.GET.get("q") or "")[:300], "board": b, "boards": boards(request.user)[:40], "ideas": ideas, "ranges": RANGES, "can": role_of(request.user) in BOSS,
                                                  "looks": Analysis.objects.filter(state="done")[:8], "look": request.GET.get("look") if _uuid(request.GET.get("look")) else ""})


def _uuid(v):
    import uuid
    try:
        return uuid.UUID(str(v or ""))
    except ValueError:
        return None


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


@never_cache
def draw(request):
    """?q= a question · ?board= a kept board · ?job= what the AI chose; ?minutes= or ?from=&to= another time for the same views"""
    G, a = request.GET, brain.Ask(request.user, request.GET.get("q", ""))
    now = timezone.localtime()
    out = {"title": "", "say": "", "panels": []}
    got = {"since": now - datetime.timedelta(days=1), "until": now, "at": None, "dated": False, "when": "the last 24 hours"}
    if _uuid(G.get("board")):
        b = get_object_or_404(boards(request.user), pk=G["board"])
        panels, got["since"], out["title"] = words.clean(b.panels), now - datetime.timedelta(minutes=b.minutes), b.title
        got["dated"] = True
    elif G.get("job"):
        d = mind.read(request.user, G["job"])
        if d is None or d["state"] != "done":
            return JsonResponse({"job": G["job"]} if d else {**out, "say": "I forgot what I was thinking about. Ask me again?"})
        panels, out["title"] = words.clean(d.get("panels")), d.get("text", "")
        got["since"] = now - datetime.timedelta(minutes=d.get("minutes") or 1440)
        if not panels:
            return JsonResponse({**out, "title": "", "say": d.get("text") or "I did not find a view for that."})
    else:
        got = words.read(a, a.text)
        panels, out["title"] = words.clean(got["panels"]), got["title"]
    if not panels:
        cfg, _w, _y = mind.engine()
        if cfg is not None and a.text and role_of(request.user) in BOSS:
            from .tasks import design
            j = mind.job(request.user)
            design.delay(request.user.pk, j, a.text)
            return JsonResponse({"job": j, "say": "Let me think which view fits."})
        return JsonResponse({**out, "say": "I did not understand that one. Say what you want to see and for which time, like “processor and memory, last 7 days”."})
    f, t, m = _num(G.get("from")), _num(G.get("to")), _num(G.get("minutes"))
    oldest = now.timestamp() - 400 * 86400
    if f and t and oldest < f < t - 60:
        got["since"], got["until"] = (datetime.datetime.fromtimestamp(min(v, now.timestamp()), tz=timezone.get_current_timezone()) for v in (f, t))
    elif m:
        got["since"], got["until"], got["at"] = now - datetime.timedelta(minutes=max(15, min(400 * 1440, m))), now, None
    c = {"since": got["since"], "until": max(got["until"], got["since"] + datetime.timedelta(minutes=2)), "at": got["at"], "dated": got["dated"], "role": a.role, "user": request.user}
    out["panels"] = views_data.draw(panels, c)
    for p in out["panels"]:
        if p["type"] == "deep":
            x = deep.begin(request.user, p["of"])
            p.update({"id": str(x.pk), "title": f"A deep look at {x.title}"} if x else {"type": "text", "text": "I do not know that one any more."})
    out.update({"from": c["since"].timestamp(), "to": c["until"].timestamp(), "at": got["at"].timestamp() if got["at"] else None, "ticks": views_data.ticks(c["since"], c["until"])})
    return JsonResponse(out)


@never_cache
def look(request, pk):
    a = get_object_or_404(Analysis, pk=pk)
    late = a.state == "run" and timezone.now() - a.updated > datetime.timedelta(minutes=5)
    return JsonResponse({"state": "failed" if late else a.state, "title": a.title, "steps": a.steps, "score": a.score, "at": a.created.timestamp(), **({k: v for k, v in a.data.items() if k != "charts"} if a.state == "done" else {}),
                         "past": [[x.created.timestamp(), x.score] for x in reversed(Analysis.objects.filter(kind=a.kind, ref=a.ref, state="done", score__isnull=False, created__lte=a.created)[:20])]})


@never_cache
def look_charts(request, pk):
    """The charts of a deep look, for the 24 hours before it."""
    a = get_object_or_404(Analysis, pk=pk, state="done")
    c = {"since": a.created - datetime.timedelta(days=1), "until": a.created, "at": None, "dated": False, "role": role_of(request.user), "user": request.user}
    return JsonResponse({"from": c["since"].timestamp(), "to": c["until"].timestamp(), "panels": views_data.draw(words.clean(a.data.get("charts")), c), "ticks": views_data.ticks(c["since"], c["until"])})


@require_POST
def explain(request, pk):
    a = get_object_or_404(Analysis, pk=pk, state="done")
    cfg, _where, why = mind.engine()
    if cfg is None:
        return JsonResponse({"error": why or "No AI is set up for me. Look at my settings."})
    from .tasks import explain as go
    j = mind.job(request.user)
    go.delay(request.user.pk, j, str(a.pk))
    return JsonResponse({"job": j})


@never_cache
def now(request):
    r = load.now()
    return JsonResponse({"cpu": r["cpu"], "mem": r["mem"], "rows": [[load.label(k)[0], pct, load.gb(mb), load.label(k)[1], mb] for k, pct, mb in r["rows"]]})


@require_POST
def keep(request):
    if role_of(request.user) not in BOSS:
        return HttpResponseForbidden("Read-only account")
    if request.POST.get("a") == "delete":
        b = get_object_or_404(Board, pk=request.POST.get("id"), user=request.user)
        audit(request, "board.delete", b)
        b.delete()
        messages.success(request, "The board is gone.")
        return redirect("/explore/")
    import json
    try:
        d = json.loads(request.body)
        panels, mins = words.clean(d["panels"]), int(d.get("minutes") or 1440)
        title = " ".join(str(d.get("title") or "").split())[:80]
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"error": "That did not arrive whole."}, status=400)
    if not panels or not title:
        return JsonResponse({"error": "Give it a name, and at least one view."}, status=400)
    b, _new = Board.objects.update_or_create(user=request.user, title=title, defaults={"panels": panels, "minutes": max(15, min(mins, 400 * 1440)), "shared": bool(d.get("shared"))})
    audit(request, "board.keep", b)
    return JsonResponse({"ok": True, "url": f"/explore/?board={b.pk}"})


urlpatterns = [path("", index), path("draw/", draw), path("now.json", now), path("look/<uuid:pk>/", look), path("look/<uuid:pk>/charts/", look_charts), path("look/<uuid:pk>/explain/", explain), path("keep/", keep)]
