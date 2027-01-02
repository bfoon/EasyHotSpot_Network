"""/buddy/ — Easy's own page (how he looks, talks and thinks), what the pages of the box ask him, and the newspaper."""
import datetime
import json
import os
import re

from django.contrib import messages
from django.core.cache import cache
from django.http import FileResponse, Http404, HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from apps.core.models import ApplianceSettings, audit, role_of

from . import brain, context, mind, news, notices, press, public, relay
from .countries import COUNTRIES, NAMES
from .models import ROLES, BuddyPerson, BuddySettings, Paper

ADMINS = ("superadmin", "admin")
FURS = [("mint", "Mint"), ("snow", "Snow"), ("berry", "Berry"), ("lilac", "Lilac"), ("sun", "Sun"), ("night", "Night")]
SHAPES = [("fluffy", "Fluffy"), ("puff", "Puff"), ("jelly", "Jelly")]
WEARS = [("none", "Nothing"), ("scarf", "Scarf"), ("kufi", "Kufi"), ("glasses", "Glasses"), ("bow", "Bow tie"), ("flower", "Flower")]
MOODS = [("happy", "Happy"), ("listen", "Listens"), ("think", "Thinks"), ("worried", "Worried"), ("proud", "Proud"), ("wave", "Wave"), ("dance", "Dance"), ("cheer", "Cheer"), ("yawn", "Yawn"), ("sneeze", "Sneeze"), ("paper", "Newspaper"), ("sleep", "Sleep")]
LANGS = [("en", "English"), ("fr", "French"), ("de", "German"), ("es", "Spanish"), ("pt", "Portuguese"), ("ar", "Arabic")]
ROLE_NAMES = {"superadmin": "Super admins", "admin": "Administrators", "operator": "Operators", "viewer": "Read-only", "files": "File server people", "cctv": "Guards", "dev": "Developers", "reseller": "Resellers"}


def _me(request):
    return BuddyPerson.objects.get_or_create(user=request.user)[0]


def _may(request):
    b = BuddySettings.get()
    return b.enabled and role_of(request.user) in b.roles


def _json(request):
    try:
        d = json.loads(request.body or b"{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


# ------------------------------------------------------------------ his page
def home(request):
    b, boss = BuddySettings.get(), role_of(request.user) in ADMINS
    if request.method == "POST":
        if not boss:
            return HttpResponseForbidden("Only an administrator can change this.")
        return _save(request, b)
    if not boss and not _may(request):
        return render(request, "buddy/home.html", {"b": b, "off": True, "title": b.name})
    _cfg, where, why = mind.engine(b)
    from apps.ai.models import AiSettings
    s = AiSettings.get()
    return render(request, "buddy/home.html", {"b": b, "p": _me(request), "boss": boss, "title": b.name, "furs": FURS, "shapes": SHAPES, "moods": MOODS, "wears": WEARS, "countries": COUNTRIES, "langs": LANGS, "roles": [(r, ROLE_NAMES[r], r in b.roles) for r in ROLES],
                                               "where": where, "why": why, "ai": s, "outside_ok": s.enabled and bool(s.model) and not s.local_only})


def _save(request, b):
    P = request.POST
    if P.get("a") == "switch":
        b.enabled = not b.enabled
        b.save()
        context.changed()
        audit(request, "buddy.on" if b.enabled else "buddy.off", b)
        messages.success(request, f"{b.name} is awake. Look at the bottom left corner." if b.enabled else f"{b.name} went to sleep.")
        return redirect("/buddy/")
    b.name = re.sub(r"[^\w '\-]", "", P.get("name", "")).strip()[:20] or "Easy"
    b.roles = [r for r in ROLES if r in P.getlist("roles")] or ["superadmin"]
    b.engine = P.get("engine") if P.get("engine") in ("box", "outside", "none") else b.engine
    b.model = re.sub(r"[^\w./:@\-]", "", P.get("model", ""))[:100]
    b.news, b.pictures = "news" in P, "pictures" in P
    b.country = P.get("country") if P.get("country") in dict(COUNTRIES) else b.country
    b.language = P.get("language") if P.get("language") in dict(LANGS) else b.language
    b.feeds = "\n".join(u.strip()[:300] for u in P.get("feeds", "").split("\n") if re.match(r"\s*https?://\S+\s*$", u))[:3000]
    b.save()
    context.changed()
    cache.delete("buddy:local")
    audit(request, "buddy.settings", b, engine=b.engine, roles=b.roles)
    messages.success(request, "Saved.")
    return redirect("/buddy/")


@require_POST
def me(request):
    """What one person likes; saved as they click."""
    p, d = _me(request), _json(request)
    for k, ok in (("fur", dict(FURS)), ("wear", dict(WEARS)), ("shape", dict(SHAPES)), ("size", {"s": 1, "m": 1, "l": 1}), ("voice", {"off": 1, "chirp": 1, "voice": 1})):
        if d.get(k) in ok:
            setattr(p, k, d[k])
    for k in ("movable", "inform", "spikes", "hidden"):
        if isinstance(d.get(k), bool):
            setattr(p, k, d[k])
    if isinstance(d.get("paper"), dict):
        was = notices.clean(p.paper)
        p.paper = notices.clean({**was, **d["paper"]})
        p.paper["mail"]["base"] = request.build_absolute_uri("/").rstrip("/") if not request.headers.get("X-EHS-Public") else was["mail"]["base"]
        if p.paper["mail"]["on"] and not was["mail"]["on"] and not p.paper_time:
            p.paper_time, p.paper_day = datetime.time(7), timezone.localdate() if timezone.localtime().hour >= 7 else None
        if p.paper["title"]:                                # the edition in hand gets the name too
            Paper.objects.filter(pk__in=Paper.objects.filter(user=request.user).values("pk")[:1]).update(title=p.paper["title"])
    if isinstance(d.get("topics"), list):
        p.topics = list(dict.fromkeys(re.sub(r"\s+", " ", str(t)).strip()[:60] for t in d["topics"] if str(t).strip()))[:12]
    if "paper_time" in d:
        try:
            p.paper_time = datetime.time.fromisoformat(d["paper_time"]) if d["paper_time"] else None
            if p.paper_time and p.paper_time <= timezone.localtime().time():
                p.paper_day = timezone.localdate()               # set in the afternoon for 7:00: tomorrow
            elif p.paper_time:
                p.paper_day = None
        except (ValueError, TypeError):
            return JsonResponse({"error": "That is not a time."}, status=400)
    p.save()
    context.changed(request.user)
    return JsonResponse({"ok": True, "topics": p.topics, **({"paper": notices.clean(p.paper)} if "paper" in d else {})})


# ------------------------------------------------------------------ asking
@require_POST
def ask(request):
    if not _may(request):
        return JsonResponse({"error": "off"}, status=403)
    d = _json(request)
    text = str(d.get("text") or "").strip()[:600]
    if not text:
        return JsonResponse({"error": "Say something."}, status=400)
    k = f"buddy:rate:{request.user.pk}:{int(timezone.now().timestamp() // 60)}"
    cache.add(k, 0, 90)
    if cache.incr(k) > 40:
        return JsonResponse({"text": "Slow down, I am only small!", "mood": "worried"})
    a = brain.Ask(request.user, text, str(d.get("page") or "")[:200])
    if "ai" in a.on:
        from apps.ai import way
        got = way.answer(request.user, text)               # "close this box to local AI only"
        if got is not None:
            mind.remember(request.user, text, got["text"])
            return JsonResponse({**got, "act": "nod"} if got.get("done") else got)
    cfg, _where, why = mind.engine()
    got = brain.quick(a, thinker=cfg is not None)
    if got is not None:
        if "paper" in got:
            from .tasks import press
            p = news.order(request.user, got.pop("paper"))
            press.delay(str(p.pk))
            got["paper"] = str(p.pk)
        if got.get("links"):                               # "open the second one"
            cache.set(f"buddy:links:{request.user.pk}", got["links"], 1800)
        mind.remember(request.user, text, got["text"])
        return JsonResponse(got)
    if cfg is None:
        return JsonResponse({"text": "I don't know that one." + (" " + why if why and a.role in ADMINS else "") + " Ask me about the box, or for news.", "mood": "sad", "chips": brain.starters(a), "links": [["My settings", "/buddy/"]] if a.role in ADMINS else []})
    from .tasks import think
    j = mind.job(request.user)
    think.delay(request.user.pk, j, text, a.page)
    return JsonResponse({"job": j})


@never_cache
def job(request, j):
    d = mind.read(request.user, j)
    if d is None:
        return JsonResponse({"state": "done", "text": "I forgot what I was thinking about. Ask me again?", "mood": "sad"})
    return JsonResponse({k: v for k, v in d.items() if k not in ("user", "error")})


# ------------------------------------------------------------------ keeping people informed
@never_cache
def pulse(request):
    """Every page asks now and then: what is new for me? All people share the same few cached lookups."""
    if not _may(request):
        return JsonResponse({"off": True})
    p, a, out = _me(request), brain.Ask(request.user), []
    u, today = request.user.pk, timezone.localdate().isoformat()

    def once(what, ttl=26 * 3600):
        return cache.add(f"buddy:told:{u}:{what}", 1, ttl)
    mood = "calm"
    if a.role in brain.SELL and "network" in a.on:
        down = [w["name"] for w in brain.wans() if not w["up"]]
        if down:
            mood = "worried"
        if p.inform and down and once("down:" + ",".join(down), 3 * 3600):
            cache.set(f"buddy:was:{u}", ",".join(down), 86400)
            out.append({"text": f"The internet line {brain.join(down)} just went down.", "mood": "worried", "links": [["Internet lines", "/network/wans/"]] if a.role in brain.SEE else []})
        elif p.inform and not down and (was := cache.get(f"buddy:was:{u}")):
            cache.delete(f"buddy:was:{u}")
            cache.delete(f"buddy:told:{u}:down:{was}")
            out.append({"text": f"{was} is back. The internet works again!", "mood": "happy", "act": "cheer"})
    if p.inform:
        if timezone.localtime().hour >= 5 and once(f"brief:{today}"):
            out.append({"text": brain.brief(a), "mood": "happy", "act": "wave", "brief": True})
            for x in brain.alerts(24) if a.role in brain.SEE else []:          # they are in the briefing: not again one by one
                once(f"a:{x['id']}", 2 * 86400)
        elif a.role in brain.SEE and "monitoring" in a.on:
            new = [x for x in brain.alerts(1) if once(f"a:{x['id']}", 2 * 86400)]
            if new:
                bad = any(x["level"] == "critical" for x in new)
                out.append({"text": new[0]["title"] + (f", and {brain.n1(len(new) - 1, 'more warning')}" if len(new) > 1 else "") + ".", "mood": "worried", "links": [["Look", "/monitoring/"]], "loud": bad})
        if "billing" in a.on and a.role in brain.SELL and not out:
            v, n = cache.get_or_set("buddy:today", lambda: brain.sold(brain.day0()), 60)
            if n and once(f"first:{today}"):
                out.append({"text": f"The first sale of today is in: {brain.money(v)}.", "mood": "proud", "act": "hop"})
            elif v and v > cache.get_or_set(f"buddy:best:{today}", _best, 12 * 3600) > 0 and once(f"best:{today}"):
                out.append({"text": f"{brain.money(v)} today: the best day of the last 30!", "mood": "proud", "act": "cheer", "links": [["Sales", "/billing/sales/"]]})
    if p.inform and "files" in a.on:
        from apps.meetings import brief
        out += brief.pulse(request.user, once)
    if p.spikes and a.role in brain.SEE and "monitoring" in a.on:
        from apps.explore import load
        if s := load.spike(request.user):
            mood = "worried"
            out.insert(0, s)
    if "agents" in a.on and a.role in ("superadmin", "admin"):
        from apps.agents.crew import news
        out = news(request.user) + out
    pp = Paper.objects.filter(user=request.user, status="ready", seen=False, created__date=timezone.localdate()).first()
    if pp and once(f"paper:{pp.pk}"):
        out.append({"text": "Your newspaper is here!", "mood": "proud", "act": "paper", "links": [["Read it", f"/buddy/paper/{pp.pk}/"]]})
    return JsonResponse({"items": out[:3], "mood": mood})


def _best():
    from django.db.models import Sum
    from django.db.models.functions import TruncDate

    from apps.billing.models import Sale
    r = Sale.objects.filter(created__gte=brain.day0(30), created__lt=brain.day0()).annotate(d=TruncDate("created")).values("d").annotate(s=Sum("amount")).order_by("-s").first()
    return float(r["s"] or 0) if r else 0


# ------------------------------------------------------------------ the newspaper
def paper(request, pk=None):
    if not _may(request):
        return HttpResponseForbidden("The newspaper is not switched on for your account.")
    b, p = BuddySettings.get(), _me(request)
    setup = notices.clean(p.paper)
    if request.method == "POST":
        ts = [t.strip() for t in re.split(r"[,\n]", request.POST.get("topics", "")) if t.strip()][:8] or p.topics
        if not b.news or not ts and not setup["split"] and all(x["kind"] == "box" for x in setup["side"]) and not notices.from_meetings(request.user, setup):
            messages.error(request, "Say what you want to read about." if b.news else "The newspaper is switched off.")
            return redirect("/buddy/paper/")
        if request.POST.get("keep"):
            p.topics = list(dict.fromkeys(t[:60] for t in ts))[:12]
            p.save(update_fields=["topics", "updated"])
        from .tasks import press as run
        x = news.order(request.user, ts)
        run.delay(str(x.pk))
        return redirect(f"/buddy/paper/{x.pk}/")
    mine = Paper.objects.filter(user=request.user)
    x = get_object_or_404(mine, pk=pk) if pk else mine.filter(status="ready").first() or mine.first()
    if x and x.status == "ready" and not x.seen:
        Paper.objects.filter(pk=x.pk).update(seen=True)
    c = public.context(x, public=False) if x else {}
    side, no = c.get("side", []), c.get("no", 0)
    data = None
    if x and x.status == "ready":
        now = timezone.localtime(x.created)
        data = {"id": str(x.pk), "title": x.title, "no": no, "time": f"{now:%H:%M}", "date": date_format(now, "l, j F Y"), "day": date_format(now, "j M Y"), "for": request.user.get_full_name() or request.user.username, "lead": x.lead, "note": x.note, "business": ApplianceSettings.get().business_name,
                "by": b.name, "lang": b.language, "country": NAMES.get(x.country, ""), "pages": [{"topic": g["topic"], "part": g.get("part", ""), "stories": [{**{k: r[k] for k in ("title", "source", "link", "say", "pic")}, "at": date_format(timezone.localtime(r["at"]), "j M, H:i") if r["at"] else "", "qr": press.matrix(r["link"]) if n == 0 else []}
                                                                for n, r in enumerate(g["stories"])]} for g in x.pages],
                "side": [{**g, "items": [{**i, "qr": press.matrix(i["link"])} if i.get("link") else i for i in g["items"]]} for g in side]}
    from apps.core.services import mail as post
    at, far = relay.base(setup["mail"]["base"] or request.build_absolute_uri("/").rstrip("/"))
    return render(request, "buddy/paper.html", {**c, "style": setup["style"], "x": x, "b": b, "p": p, "old": mine.filter(status="ready").exclude(pk=x.pk if x else None)[:12], "title": x.title if x else "Newspaper", "data": data,
                                                "setup": {"now": setup, "kinds": notices.KINDS, "icons": notices.ICONS, "suggest": notices.SUGGEST.get((b.country or "").upper(), {}), "country": b.country, "countries": COUNTRIES, "post": post.ready(), "email": request.user.email, "far": far, "boss": role_of(request.user) in ADMINS, "outside": b.outside,
                                                          "link": public.link(x, setup)[0] if x else "", "sent": _sent(x)},
                                                "designs": DESIGNS, "at": p.paper_time})


DESIGNS = [("broadsheet", "Broadsheet", "The classic paper"), ("street", "Street", "Loud and red"), ("market", "Market", "Calm, on salmon paper"), ("glossy", "Glossy", "A magazine with a cover"), ("gazette", "Gazette", "Notices first, in numbers"), ("wire", "Wire", "Off the teleprinter")]


def _at(s):
    try:
        return datetime.datetime.fromisoformat(s) if s else None
    except ValueError:
        return None


def _side(x, setup):
    """The side column as it is wanted now, filled with what this edition has. A block that is not wanted any more is gone at once."""
    have, out, today = {(g["kind"], g["title"]): g for g in x.notices}, [], timezone.localdate()
    if setup["meetings"] and (g := next((g for g in x.notices if g["kind"] == "meetings"), None)):
        from apps.meetings.brief import unseal
        if rows := unseal(g["sealed"]):
            out.append({"kind": "box", "title": g["title"], "note": "", "items": rows, "private": True})      # never behind a public link or in an email
    for w in setup["side"]:
        if w["kind"] == "box":
            if x.box:
                out.append({"kind": "box", "title": w["title"], "note": "", "items": [{"title": r["title"], "say": r["say"]} for r in x.box]})
            continue
        g = have.get((w["kind"], w["title"]))
        if g is None:
            continue
        if w["kind"] == "insight":                                 # about their own business: like the box's news, not for strangers
            if g["items"]:
                out.append({"kind": "box", "title": w["title"], "note": "", "items": [{"title": r["title"], "say": r["say"]} for r in g["items"]]})
            continue
        items = []
        for i in g["items"]:
            last = _at(i.get("due"))
            left = (last.date() - today).days if last else None
            items.append({**i, "last": date_format(last, "j M Y") if last else "", "left": left, "over": left is not None and left < 0})
        out.append({**g, "items": items})
    return out


def _sent(x):
    if x is None or not (x.mailed or x.mail_note):
        return ""
    return x.mail_note or f"Sent on {date_format(timezone.localtime(x.mailed), 'j M, H:i')}"


@require_POST
def paper_link(request, pk):
    """Open or close the public link of an edition, send it by email now, or (an administrator) let links open from anywhere."""
    b = BuddySettings.get()
    if not _may(request) or not b.news:
        return JsonResponse({"error": "The newspaper is switched off."}, status=403)
    x, do = get_object_or_404(Paper, pk=pk, user=request.user, status="ready"), _json(request).get("do")
    setup = public.setup_of(request.user)
    if not setup["mail"]["base"]:
        me_ = _me(request)
        setup["mail"]["base"] = request.build_absolute_uri("/").rstrip("/")
        me_.paper = setup
        me_.save(update_fields=["paper", "updated"])
    why = ""
    if do == "open":
        public.open_link(x, setup["mail"]["days"])
        audit(request, "newspaper-link", x)
    elif do == "close":
        Paper.objects.filter(user=request.user).exclude(token="").update(token="", link_until=None)     # also of the older ones
        x.refresh_from_db()
    elif do == "mail":
        if not cache.add(f"buddy:mail:{request.user.pk}", 1, 60):
            return JsonResponse({"error": "I sent one a moment ago. Wait a minute."}, status=429)
        why = public.mail(x)
    elif do in ("outside", "inside"):
        if role_of(request.user) not in ADMINS:
            return JsonResponse({"error": "Only an administrator can change this."}, status=403)
        why = relay.switch(do == "outside")
        audit(request, "newspaper-outside", b, on=do == "outside")
    else:
        return JsonResponse({"error": "Unknown."}, status=400)
    url, far = public.link(x, setup)
    return JsonResponse({"error": why} if why else {"ok": True, "url": url, "far": relay.base(setup["mail"]["base"])[1], "sent": _sent(x)}, status=400 if why else 200)


@require_POST
def paper_side(request, pk):
    """Fetch the side column of an edition again, after its reader changed it."""
    if not _may(request) or not BuddySettings.get().news:
        return JsonResponse({"error": "The newspaper is switched off."}, status=403)
    x = get_object_or_404(Paper, pk=pk, user=request.user, status="ready")
    if not cache.add(f"buddy:side:{request.user.pk}", 1, 8):
        return JsonResponse({"error": "One moment, I am still out."}, status=429)
    if Paper.objects.filter(pk=x.pk).exclude(side="busy").update(side="busy", updated=timezone.now()):
        from .tasks import press_side
        press_side.delay(str(x.pk))
    return JsonResponse({"ok": True})


@require_POST
def paper_pdf(request, pk):
    """The set pages come in, the file goes out."""
    if not _may(request):
        return JsonResponse({"error": "off"}, status=403)
    x = get_object_or_404(Paper, pk=pk, user=request.user, status="ready")
    if len(request.body) > 3_000_000:
        return JsonResponse({"error": "size"}, status=413)
    try:
        data = press.pdf(x, _json(request), news.folder(x))
    except press.CannotPrint as e:
        return JsonResponse({"error": str(e)}, status=422)
    r = HttpResponse(data, content_type="application/pdf")
    r["Content-Disposition"] = f'attachment; filename="{re.sub(r"[^A-Za-z0-9]+", "-", x.title).strip("-") or "newspaper"}-{timezone.localtime(x.created):%Y-%m-%d}.pdf"'
    return r


@never_cache
def paper_state(request, pk):
    x = get_object_or_404(Paper, pk=pk, user=request.user)
    return JsonResponse({"state": x.status, "side": x.side, "note": x.note, "heads": [r["title"] for g in x.pages for r in g["stories"][:2]][:4], "url": f"/buddy/paper/{x.pk}/"})


def paper_pic(request, pk, n):
    x = get_object_or_404(Paper, pk=pk, user=request.user)
    f = os.path.join(news.folder(x), f"{int(n)}.jpg")
    if not os.path.isfile(f):
        raise Http404
    r = FileResponse(open(f, "rb"), content_type="image/jpeg")
    r["Cache-Control"] = "private, max-age=86400"
    r["X-Content-Type-Options"] = "nosniff"
    return r


@never_cache
def find(request):
    """Ctrl K on every page: things on the box, next to the pages it knows itself."""
    from apps.explore.find import find as look
    q = (request.GET.get("q") or "").strip()[:80]
    a = brain.Ask(request.user, q)
    return JsonResponse({"hits": [{k: h[k] for k in ("kind", "name", "say", "url", "icon")} for h in look(a, q, most=7, with_pages=False) if h["url"]] if len(q) > 1 else []})


urlpatterns = [path("", home), path("find.json", find), path("me/", me), path("ask/", ask), path("job/<str:j>/", job), path("pulse/", pulse), path("paper/", paper), path("paper/<uuid:pk>/", paper), path("paper/<uuid:pk>/state.json", paper_state), path("paper/<uuid:pk>/side/", paper_side), path("paper/<uuid:pk>/link/", paper_link), path("paper/<uuid:pk>/paper.pdf", paper_pdf), path("paper/<uuid:pk>/<int:n>.jpg", paper_pic)]
