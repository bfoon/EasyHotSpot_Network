"""AI assistant › The door: outside first, the box first, or only the box. And what suits this box."""
import json

from django.core.cache import cache
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import render
from django.urls import path

from apps.core.models import audit, role_of

from . import local, way
from .models import AiSettings


def state(s=None):
    from apps.meetings.models import EarSettings
    s = s or AiSettings.get()
    return {"all": way.now(s), "docs": way.now(s, "docs"), "closed": s.local_only, "chosen": {"all": bool(way.of(s)), "docs": bool(s.local_only or s.docs_first)}, "patience": s.patience, "enabled": s.enabled,
            "outside": way.outside(s), "model": s.local_chat_model, "running": bool(local.running()), "said": way.said(s), "advice": way.advice(s), "measure": cache.get(way.MEASURE) or {},
            "meetings": bool(EarSettings.get().outside_ai and way.of(s, "docs") != "only" and not s.allow_cloud_docs)}


def page(request):
    if role_of(request.user) not in way.BOSS:
        return HttpResponseForbidden("Only an administrator chooses which AI the box uses.")
    return render(request, "ai/way.html", {"title": "The door", "boot": state()})


def api(request):
    if role_of(request.user) not in way.BOSS:
        return JsonResponse({"error": "Only an administrator chooses which AI the box uses."}, status=403)
    if request.method != "POST":
        return JsonResponse(state())
    try:
        b = json.loads(request.body or b"{}")
        if not isinstance(b, dict):
            raise ValueError("bad request")
        do, s, text = b.get("do"), AiSettings.get(), ""
        if do == "choose":
            what, to = str(b.get("what")), str(b.get("way"))
            if what not in ("all", "docs") or to not in way.NAMES:
                raise ValueError("There are three ways: outside first, box first, or only the box.")
            if not b.get("sure") and not (what == "docs" and s.local_only) and way.risky(s, what, to):
                way.check(to, s)
                return JsonResponse({"ask": way.warn(s, what, to), "what": what, "way": to})
            text = way.done(way.choose(what, to, request), what, to)
        elif do == "say":
            got = way.answer(request.user, str(b.get("text") or "")[:300])
            if got is None:
                got = {"text": "I did not understand that. Say for example: “close this box to local AI only”, “use outside AI first”, or “use the box's AI first for documents”.", "chips": [], "links": []}
            return JsonResponse({**state(), "say": got})
        elif do == "patience":
            n = b.get("seconds")
            if not isinstance(n, int) or not 0 <= n <= 7200:
                raise ValueError("Seconds please.")
            AiSettings.objects.filter(pk=s.pk).update(patience=n)
            audit(request, "ai-way", s, patience=n)
        elif do == "measure":
            if (cache.get(way.MEASURE) or {}).get("state") != "run":
                from .tasks import measure
                cache.set(way.MEASURE, {"state": "run"}, 500)
                measure.delay()
        else:
            raise ValueError("Unknown.")
        return JsonResponse({**state(), "text": text})
    except way.Cannot as e:
        return JsonResponse({"error": str(e), "link": e.link}, status=400)
    except (ValueError, TypeError) as e:
        return JsonResponse({"error": str(e)[:300]}, status=400)


urlpatterns = [path("way/", page), path("way/api/", api)]
