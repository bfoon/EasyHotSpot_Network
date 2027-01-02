"""AI assistant › AI team: the models, who runs first, how they do, and a question to all of them."""
import json

from django.core.cache import cache
from django.db.models import Max
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import path
from django.utils import timezone

from apps.core.models import audit, role_of

from . import desk, huddle, llm, services, team
from .models import BASE_URLS, PROVIDERS, AiSettings, Member

ADMIN = ("superadmin", "admin")


def _busy():
    from apps.meetings.crew import busy
    return cache.get_or_set("ai:team:busy", busy, 2)


def _json(m):
    now, today = timezone.now(), team._today(m)
    rest = max(0, int((m.rest_until - now).total_seconds())) if team.resting(m) else 0
    return {"id": str(m.pk), "name": m.name, "provider": m.provider, "service": m.get_provider_display(), "base_url": m.base_url, "model": m.model, "key": bool(m.api_key_enc), "on": m.on, "good": m.good,
            "fur": m.fur, "shape": m.shape, "wear": m.wear, "limit": m.day_limit, "pin": m.price_in, "pout": m.price_out, "rest": rest, "why": m.rest_why if rest else "", "full": team.full(m),
            "speed": m.speed, "tokens": today, "answers": m.answers_today if today else 0, "cost": round(m.cost_today, 4) if today else 0, "cost_all": round(m.cost_all, 2), "last": m.last_ok.isoformat() if m.last_ok else "",
            "at": _busy().get(str(m.pk), ""), "local": llm.is_local({"provider": m.provider, "base_url": m.endpoint}), "left": round(100 * desk.left(m))}


def state(s=None):
    s = s or AiSettings.get()
    return {"members": [_json(m) for m in Member.objects.all()], "enabled": s.enabled, "local_only": s.local_only, "budget": s.daily_token_budget, "used": s.tokens_today if s.budget_day == timezone.localdate() else 0}


def page(request):
    team.adopt()
    s = AiSettings.get()
    shelf = [{"key": k, "group": g, "name": n, "model": m, "get": u, "others": o, "pin": a, "pout": b, "about": t, "url": BASE_URLS.get(k, "")} for k, g, n, m, u, o, a, b, t in team.SHELF]
    return render(request, "ai/team.html", {"title": "AI team", "boot": {**state(s), "shelf": shelf, "jobs": Member.JOBS, "local_model": s.local_chat_model, "last": huddle.rows(n=6) if role_of(request.user) in ADMIN else [], "may": role_of(request.user) in ADMIN}})


def _num(b, k, most, kind=int):
    try:
        return max(kind(0), min(kind(b.get(k) or 0), kind(most)))
    except (TypeError, ValueError):
        raise ValueError("Numbers please.") from None


def _fill(m, b):
    if b.get("provider") not in dict(PROVIDERS):
        raise ValueError("Choose a service.")
    url = str(b.get("base_url") or "").strip().rstrip("/")[:200]
    if url and not url.startswith(("http://", "https://")):
        raise ValueError("The address must begin with https:// (or http:// for a computer in your network).")
    moved = (m.provider, m.base_url) != (b["provider"], url)
    m.provider, m.base_url, m.model, m.name = b["provider"], url, str(b.get("model") or "").strip()[:100], str(b.get("name") or "").strip()[:40]
    if m.provider == "custom" and not url:
        raise ValueError("Write the address of the server.")
    key = str(b.get("key") or "").strip()
    if key:
        m.set_key(key)
    elif moved or not m.api_key_enc:                             # a key goes only to the service it is for
        m.api_key_enc = ""
        same = next((x for x in Member.objects.filter(provider=m.provider).exclude(pk=m.pk) if x.endpoint == m.endpoint and x.api_key_enc), None)
        if same:
            m.api_key_enc = same.api_key_enc
    m.good = [j for j, _ in Member.JOBS if j in (b.get("good") or [])]
    m.fur = b["fur"] if b.get("fur") in team.FURS else "mint"
    m.shape = b["shape"] if b.get("shape") in team.SHAPES else "fluffy"
    m.wear = b["wear"] if b.get("wear") in ("none", "scarf", "kufi", "glasses", "bow", "flower") else "none"
    m.day_limit, m.price_in, m.price_out = _num(b, "limit", 2_000_000_000), _num(b, "pin", 10_000, float), _num(b, "pout", 10_000, float)
    return m


def api(request):
    if request.method != "POST":
        j = request.GET.get("ask", "")
        if j:
            d = cache.get(f"ai:council:{j}")
            if d and d.get("kind") == "share":
                d = {**d, "talk": huddle.rows(room=j, n=30)}
            return JsonResponse({k: v for k, v in d.items() if k != "user"}) if d and d["user"] == request.user.pk else JsonResponse({"error": "This question is over."}, status=404)
        return JsonResponse({**state(), "talk": huddle.rows(_num(request.GET, "since", 2 ** 62)) if role_of(request.user) in ADMIN else []})
    try:
        b = json.loads(request.body or b"{}")
        if not isinstance(b, dict):
            raise ValueError("bad request")
        do = b.get("do")
        if do in ("ask", "share"):
            text = str(b.get("text") or "").strip()[:12_000]
            if not text:
                raise ValueError("Ask something.")
            return JsonResponse({"ask": (huddle if do == "share" else team).start(request.user, text)})
        if role_of(request.user) not in ADMIN:
            return JsonResponse({"error": "Only an administrator can change the team."}, status=403)
        if do == "models":                                       # before it is saved, too
            m = _fill(Member.objects.filter(pk=b["id"]).first() if b.get("id") else Member(), b)
            return JsonResponse({"models": team.models_of(m)})
        if do == "save":
            m = Member.objects.get(pk=b["id"]) if b.get("id") else Member(order=(Member.objects.aggregate(x=Max("order"))["x"] or 0) + 1)
            _fill(m, b)
            if not m.model:
                raise ValueError("Which model? Press “Show the models” or type its name.")
            m.name = m.name or m.model[:40]
            m.rest_until, m.rest_why, m.fails = None, "", 0      # it gets a new chance
            m.save()
            audit(request, "ai-team-save", m, provider=m.provider, model=m.model)
        elif do == "order":
            for n, pk in enumerate(b["ids"]):
                Member.objects.filter(pk=pk).update(order=n)
            audit(request, "ai-team-order", AiSettings.get())
        elif do in ("on", "off", "wake", "delete"):
            m = Member.objects.get(pk=b["id"])
            if do == "delete":
                audit(request, "ai-team-delete", m)
                m.delete()
            elif do == "wake":
                Member.objects.filter(pk=m.pk).update(rest_until=None, rest_why="", fails=0)
            else:
                Member.objects.filter(pk=m.pk).update(on=do == "on")
                audit(request, f"ai-team-{do}", m)
        elif do == "enable":
            s = AiSettings.get()
            s.enabled = bool(b.get("on"))
            s.save()
            audit(request, "ai-settings", s, enabled=s.enabled)
        elif do == "test":
            text, ms = team.test(Member.objects.get(pk=b["id"]))
            return JsonResponse({"text": text, "ms": ms, **state()})
        else:
            raise ValueError("Unknown.")
        if do != "enable":
            team.mirror()
        return JsonResponse(state())
    except (llm.LLMError, services.AiUnavailable) as e:
        return JsonResponse({"error": str(e)[:500], **state()}, status=400)
    except (ValueError, KeyError, TypeError, Member.DoesNotExist) as e:
        return JsonResponse({"error": str(e) if isinstance(e, ValueError) else "This model is not there any more."}, status=400)


urlpatterns = [path("team/", page), path("team/api/", api)]
