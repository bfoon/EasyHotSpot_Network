"""/agents/ — Easy's agents: say what should be done or watched, see the team, let it work. For administrators; each sees
their own jobs (the owner sees all)."""
import json

from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import path
from django.utils import timezone

from apps.core.models import audit, role_of

from . import crew, eyes, plan
from .models import AgentSettings, Helper, Order


def _need(request):
    if role_of(request.user) not in crew.BOSS:
        raise Http404()


def _mine(request):
    q = Order.objects.select_related("user")
    return q if role_of(request.user) == "superadmin" else q.filter(user=request.user)


def _models():
    from apps.ai.models import AiSettings, Member
    s = AiSettings.get()
    if not s.enabled or not s.ready:
        return {"ok": False, "why": "The AI is not set up yet. The ready-made watchers work without it: they tell you in plain words.", "who": []}
    return {"ok": True, "why": "", "who": [] if s.local_only else [{"id": str(m.pk), "name": m.name} for m in Member.objects.filter(on=True).order_by("order")]}


def _helper(h, full=False, minds={}):                                # noqa: B006 — only read
    woke = h.state.get("woke") or {}
    x = {"id": str(h.pk), "n": h.n, "name": h.name, "job": h.job, "status": h.status, "said": h.get_status_display(), "look": h.look, "doing": h.doing, "question": h.question, "task": h.task,
         "after": h.after, "looks": h.looks, "wakes": h.wakes, "tokens": h.tokens, "next": h.next_at.isoformat() if h.next_at else None, "eyes": [eyes.words(c) for c in h.eyes.get("any", [])], "every": h.eyes.get("every"),
         "think": h.think, "project": h.project, "woke": woke.get("what", ""), "mind": minds.get(h.who, ""), "limit": h.limit, "boss": h.boss, "size": h.size, "alarm": bool(h.state.get("alarm"))}
    if full:
        now = [{"name": eyes.METRICS[c["m"]][0], "v": eyes.show(c["m"], (h.state.get("eye", {}).get(str(i)) or {}).get("v")), "learn": _learn(c, h, i)} for i, c in enumerate(h.eyes.get("any", [])) if c.get("m") in eyes.METRICS]
        x.update(steps=h.steps, result=h.result, memory=h.memory, now=now, kits=h.kits)
    return x


def _learn(c, h, i):
    """How far it is with learning what is normal for this hour (0–100), only for “unusual”."""
    if c.get("op") != "unusual":
        return None
    n = (h.state.get("eye", {}).get(str(i)) or {}).get("usual", {}).get(str(timezone.localtime().hour), [0])[0]
    return min(100, round(n / 30 * 100))


def _order(o, full=False):
    from apps.ai.huddle import rows as talk
    from apps.ai.models import Member
    minds = {str(m.pk): m.name for m in Member.objects.all()}
    x = {"id": str(o.pk), "title": o.title or o.wish[:60], "wish": o.wish, "say": o.say, "status": o.status, "said": o.get_status_display(), "tokens": o.tokens, "limit": o.limit, "act": o.act, "level": o.level, "error": o.error,
         "created": o.created.isoformat(), "ended": o.ended.isoformat() if o.ended else None, "links": o.links, "by": o.user.get_username(), "helpers": [_helper(h, full, minds) for h in o.helpers.all()]}
    if full:
        rows = list(o.notes.order_by("-id")[:80])[::-1]
        x.update(result=o.result, notes=[{"id": n.pk, "at": n.created.isoformat(), "n": n.n, "name": n.name, "kind": n.kind, "level": n.level, "text": n.text, "to": n.to} for n in rows], talk=talk(room=str(o.pk), n=30))
    return x


def _meter():
    a = AgentSettings.get()
    used, looks, wakes = a.today()
    return {"used": used, "looks": looks, "wakes": wakes, "day": a.day_tokens}


def home(request):
    _need(request)
    return render(request, "agents/home.html", {"boot": {"ai": _models(), "ready": _ready(), "wish": request.GET.get("wish", "")[:2000], **_list(request)}})


def _ready():
    from apps.core.modules import enabled_keys
    on = enabled_keys()
    return [{"key": k, "icon": v[0], "title": v[1], "say": v[2], "looks": [plan.looks(i + 1) for i in range(len(v[4]))], "ai": any(h.get("think", True) or h["job"] != "watch" for h in v[4])} for k, v in plan.READY.items() if v[3] is None or v[3] in on]


def _list(request):
    q = _mine(request).prefetch_related("helpers")
    return {"open": [_order(o) for o in q.filter(status__in=("plan", "ready", "run"))[:40]], "over": [_order(o) for o in q.filter(status__in=("done", "failed", "stopped"))[:30]], "meter": _meter()}


def rows(request):
    _need(request)
    return JsonResponse(_list(request))


def page(request, pk):
    _need(request)
    o = get_object_or_404(_mine(request), pk=pk)
    return render(request, "agents/order.html", {"o": o, "boot": {"order": _order(o, True), "ai": _models(), "policy": _policy(), "mail": o.user.email if o.user_id == request.user.pk else ""}})


def _policy():
    from apps.ai.models import AiSettings
    return AiSettings.get().action_mode


def state(request, pk):
    _need(request)
    return JsonResponse(_order(get_object_or_404(_mine(request), pk=pk), True))


def _bad(text):
    return JsonResponse({"error": text}, status=400)


def new(request):
    """A job in words, or a ready-made team."""
    _need(request)
    if request.method != "POST":
        raise Http404()
    try:
        b = json.loads(request.body or b"{}")
    except ValueError:
        return _bad("That was not understood.")
    if _mine(request).filter(status__in=("plan", "ready", "run")).count() >= 40:
        return _bad("There are 40 open jobs already. Stop some first.")
    if b.get("day") is not None:
        try:
            AgentSettings.objects.filter(pk=AgentSettings.get().pk).update(day_tokens=max(0, min(int(b["day"]), 100_000_000)))
        except (TypeError, ValueError):
            return _bad("Give a number.")
        audit(request, "agents-budget", None, tokens=b["day"])
        return JsonResponse(_meter())
    if b.get("key"):
        if b["key"] not in plan.READY:
            return _bad("There is no such team.")
        return JsonResponse({"id": str(plan.ready(request.user, b["key"]).pk)})
    wish = str(b.get("wish") or "").strip()
    if len(wish) < 4:
        return _bad("Say in a sentence what should be done.")
    m = _models()
    if not m["ok"]:
        return _bad(m["why"])
    who = str(b.get("who") or "")
    o = plan.ask(request.user, wish, who if who in {x["id"] for x in m["who"]} else "")
    audit(request, "agents-new", None, wish=wish[:200])
    return JsonResponse({"id": str(o.pk)})


def act(request, pk):
    _need(request)
    if request.method != "POST":
        raise Http404()
    o = get_object_or_404(_mine(request), pk=pk)
    try:
        b = json.loads(request.body or b"{}")
        a = str(b.get("a"))
        h = get_object_or_404(Helper, pk=b["helper"], order=o) if b.get("helper") else None
    except (ValueError, AttributeError):
        return _bad("That was not understood.")
    text = str(b.get("text") or "").strip()
    if a == "start":
        if not o.helpers.exists() or not crew.start(o, bool(b.get("act")), bool(b.get("mail")) and bool(request.user.email)):
            return _bad("It has begun already.")
        audit(request, "agents-start", None, title=o.title, act=bool(b.get("act")))
    elif a == "stop":
        crew.stop(o)
        audit(request, "agents-stop", None, title=o.title)
    elif a == "again":
        crew.again(o)
    elif a == "delete":
        crew.stop(o)
        o.delete()
        return JsonResponse({"gone": True})
    elif a == "change" and text:
        if Order.objects.filter(pk=o.pk, status="ready").update(status="plan", error="") != 1:
            return _bad("The team is at work already.")
        from .tasks import plan as later
        later.delay(str(o.pk), text)
    elif a == "say" and text and o.status == "run":              # a word to everybody
        crew.note(o, None, text[:4000], "you")
    elif a == "answer" and h and text:
        if not crew.answer(h, text):
            return _bad("This question is answered already.")
    elif a in ("pause", "resume") and h:
        crew.pause(h, a == "pause")
    elif a == "task" and h and text and o.status == "ready":
        Helper.objects.filter(pk=h.pk).update(task=text[:4000])
    elif a == "drop" and h and o.status == "ready":
        if o.helpers.count() < 2:
            return _bad("One has to stay.")
        for x in o.helpers.exclude(pk=h.pk):
            if h.n in x.after:
                Helper.objects.filter(pk=x.pk).update(after=sorted({*(n for n in x.after if n != h.n), *h.after}))
        h.delete()
    elif a == "now" and h and h.job == "watch" and h.status == "watch":      # wake it by hand
        h.state["woke"] = {"at": "", "what": "The person woke you up by hand: do your part now and report what you see.", "clock": True}
        Helper.objects.filter(pk=h.pk, status="watch").update(status="queue", state=h.state, wakes=h.wakes + 1, doing="Woken up by you")
        crew.kick()
    else:
        return _bad("That cannot be done now.")
    return JsonResponse(_order(Order.objects.select_related("user").get(pk=o.pk), True))


urlpatterns = [path("", home), path("rows/", rows), path("new/", new), path("<uuid:pk>/", page), path("<uuid:pk>/state/", state), path("<uuid:pk>/act/", act)]
