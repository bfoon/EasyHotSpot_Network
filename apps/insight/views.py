"""/insight/ — the morning insight: read it, set it up, draw the fields, write down prices. Everybody has their own."""
import datetime
import json
import re

from django.core.cache import cache
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import path
from django.utils import timezone

from apps.buddy import news
from apps.buddy.countries import COUNTRIES, NAMES
from apps.core.models import ApplianceSettings, audit, role_of

from . import farm, make, sell, talk
from .models import InsightSettings, Issue, Planting, Plot, Price, Profile

ADMINS = ("superadmin", "admin")


def _me(u):
    p, new = Profile.objects.get_or_create(user=u)
    if new:
        from apps.buddy.models import BuddySettings
        p.country = (BuddySettings.get().country or "GM").upper()
        from apps.devices.models import Site
        s = Site.objects.exclude(latitude=None).exclude(longitude=None).first()
        if s:
            p.lat, p.lon, p.place = s.latitude, s.longitude, s.name[:80]
        p.save()
    return p


def _issue(x):
    return x and {"id": str(x.pk), "status": x.status, "at": x.created.isoformat(), "note": x.note, "mail_note": x.mail_note, "d": x.data if x.status == "ready" else {}}


def _plots(u):
    return [{"id": str(q.pk), "name": q.name, "shape": q.shape, "lat": q.lat, "lon": q.lon, "ha": q.ha, "water": q.water, "soil": q.soil,
             "plantings": [{"id": str(r.pk), "crop": r.crop, "name": farm.name(r.crop), "sown": r.sown.isoformat(), "ended": r.ended.isoformat() if r.ended else None, "kg": r.kg} for r in q.plantings.all()[:12]]} for q in u.plots.prefetch_related("plantings")]


def _state(u):
    p, s = _me(u), InsightSettings.get()
    rows = Issue.objects.filter(user=u)
    return {"me": {"on": p.on, "time": p.time.strftime("%H:%M") if hasattr(p.time, "strftime") else str(p.time)[:5], "about": p.about, "words": p.words, "country": p.country, "place": p.place, "lat": p.lat, "lon": p.lon, "farm": p.farm, "shop": p.shop,
                   "rain_from": p.rain_from, "rain_to": p.rain_to, "mail": p.mail, "nets": {k: p.nets.get(k, True) for k in talk.NETS}, "paper": _in_paper(u)},
            "issue": _issue(rows.filter(status="ready").first()), "making": _issue(rows.exclude(status="ready").first() if rows.first() and rows.first().status != "ready" else None),
            "days": [{"id": str(i.pk), "at": i.created.isoformat()} for i in rows.filter(status="ready")[:14]], "plots": _plots(u), "youtube": bool(s.youtube_enc),
            "prices": [{"id": str(x.pk), "crop": x.crop, "name": farm.name(x.crop), "kg": float(x.kg), "day": x.day.isoformat(), "place": x.place} for x in Price.objects.filter(user=u)[:12]]}


def _in_paper(u):
    from apps.buddy import notices
    from apps.buddy.models import BuddyPerson
    b = BuddyPerson.objects.filter(user=u).first()
    return any(x["kind"] == "insight" for x in notices.clean(b.paper if b else {})["side"])


def _paper(u, on):
    from apps.buddy import notices
    from apps.buddy.models import BuddyPerson
    b, _new = BuddyPerson.objects.get_or_create(user=u)
    c = notices.clean(b.paper)
    side = [x for x in c["side"] if x["kind"] != "insight"]
    b.paper = {**c, "side": ([{"kind": "insight", "title": notices.KINDS["insight"]}] + side)[:notices.BLOCKS] if on else side}
    b.save(update_fields=["paper", "updated"])


def page(request):
    from apps.core.modules import is_enabled
    return render(request, "insight/home.html", {"title": "Morning insight", "boot": {
        **_state(request.user), "countries": COUNTRIES, "nets": talk.NETS, "crops": [[k, v[0], v[8] == "tree"] for k, v in farm.CROPS.items()], "water": Plot.WATER, "soil": Plot.SOIL, "admin": role_of(request.user) in ADMINS,
        "currency": ApplianceSettings.get().currency, "email": request.user.email, "shop": sell.may(request.user), "buddy": is_enabled("buddy")}})


def _s(v, n):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def _f(v, a, b):
    v = float(v)
    if not a <= v <= b:
        raise ValueError("That number is out of range.")
    return v


def _date(v):
    d = datetime.date.fromisoformat(str(v))
    if not datetime.date(1990, 1, 1) <= d <= timezone.localdate() + datetime.timedelta(days=366):
        raise ValueError("That date is too far away.")
    return d


def _setup(request, b):
    u, p = request.user, _me(request.user)
    p.on, p.about, p.farm, p.shop, p.mail = bool(b.get("on")), _s(b.get("about"), 600), bool(b.get("farm")), bool(b.get("shop")), bool(b.get("mail"))
    p.words = list(dict.fromkeys(w for w in (_s(x, 40) for x in b.get("words") or []) if len(w) > 1))[:8]
    p.country = b["country"] if b.get("country") in NAMES else p.country
    p.place = _s(b.get("place"), 80)
    p.lat, p.lon = (_f(b["lat"], -90, 90), _f(b["lon"], -180, 180)) if b.get("lat") is not None and b.get("lon") is not None else (None, None)
    p.rain_from, p.rain_to = int(_f(b.get("rain_from") or 6, 1, 12)), int(_f(b.get("rain_to") or 10, 1, 12))
    p.nets = {k: bool((b.get("nets") or {}).get(k, True)) for k in talk.NETS}
    was, p.time = p.time, datetime.time.fromisoformat(str(b.get("time") or "06:30"))
    now = timezone.localtime()
    if p.on and (p.day != now.date() or str(was)[:5] != str(p.time)[:5]):
        p.day = now.date() if p.time <= now.time() else None       # set in the afternoon for half past six: tomorrow
    p.save()
    _paper(u, bool(b.get("paper")))
    if role_of(u) in ADMINS and "youtube" in b and b["youtube"] is not None:
        s = InsightSettings.get()
        s.set_youtube(_s(b["youtube"], 200))
        s.save()
    audit(request, "insight.setup", p, on=p.on)


def _plot(u, b):
    q = Plot.objects.get(pk=b["id"], user=u) if b.get("id") else Plot(user=u)
    if not b.get("id") and u.plots.count() >= 60:
        raise ValueError("Sixty plots are enough for one person.")
    shape = [[_f(x[0], -90, 90), _f(x[1], -180, 180)] for x in (b.get("shape") or [])[:200]]
    if len(shape) >= 3:
        q.shape, q.ha = shape, farm.area(shape)
        q.lat, q.lon = sum(x[0] for x in shape) / len(shape), sum(x[1] for x in shape) / len(shape)
    elif b.get("lat") is not None:
        q.shape, q.lat, q.lon = [], _f(b["lat"], -90, 90), _f(b["lon"], -180, 180)
    if b.get("ha") not in (None, "") and len(shape) < 3:
        q.ha = _f(b["ha"], 0, 100_000)
    if q.lat is None:
        raise ValueError("Show on the map where the plot is.")
    q.name = _s(b.get("name"), 60) or f"Plot {u.plots.count() + 1}"
    q.water = b["water"] if b.get("water") in dict(Plot.WATER) else "rain"
    q.soil = b["soil"] if b.get("soil") in dict(Plot.SOIL) else "loam"
    q.save()


def api(request):
    u = request.user
    if request.method != "POST":
        if request.GET.get("issue"):
            x = Issue.objects.filter(user=u, pk=request.GET["issue"]).first()
            return JsonResponse({"issue": _issue(x)})
        if request.GET.get("place"):
            return _find(u, _s(request.GET["place"], 80))
        return JsonResponse(_state(u))
    try:
        b = json.loads(request.body or b"{}")
        if not isinstance(b, dict):
            raise ValueError("bad request")
        do, more = b.get("do"), {}
        if do == "setup":
            _setup(request, b)
        elif do == "now":
            if not cache.add(f"insight:now:{u.pk}", 1, 20):
                raise ValueError("One moment, it is on its way.")
            _me(u)
            x, mine = make.order(u)
            if mine:
                from .tasks import write
                write.delay(str(x.pk))
        elif do == "plot":
            _plot(u, b)
        elif do == "plot-del":
            Plot.objects.filter(pk=b["id"], user=u).delete()
        elif do == "plant":
            q = Plot.objects.get(pk=b["plot"], user=u)
            if b.get("crop") not in farm.CROPS:
                raise ValueError("Which crop?")
            sown = _date(b.get("sown") or timezone.localdate())
            ended = _date(b["ended"]) if b.get("ended") else None
            if ended and ended < sown:
                raise ValueError("It cannot be harvested before it was sown.")
            if not ended:                                          # one crop at a time: what stood there is over
                q.plantings.filter(ended=None).update(ended=sown)
            Planting.objects.create(plot=q, crop=b["crop"], sown=sown, ended=ended)
        elif do == "harvest":
            r = Planting.objects.get(pk=b["id"], plot__user=u)
            r.ended, r.kg = _date(b.get("ended") or timezone.localdate()), _f(b["kg"], 0, 1e9) if b.get("kg") not in (None, "") else None
            r.save()
        elif do == "plant-del":
            Planting.objects.filter(pk=b["id"], plot__user=u).delete()
        elif do == "price":
            if b.get("crop") not in farm.CROPS:
                raise ValueError("Which crop?")
            Price.objects.create(user=u, crop=b["crop"], kg=round(_f(b["kg"], .01, 1e9), 2), day=_date(b.get("day") or timezone.localdate()), place=_s(b.get("place"), 80))
        elif do == "price-del":
            Price.objects.filter(pk=b["id"], user=u).delete()
        else:
            raise ValueError("Unknown.")
        return JsonResponse({**_state(u), **more})
    except (Plot.DoesNotExist, Planting.DoesNotExist):
        return JsonResponse({"error": "It is not there any more."}, status=404)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as e:
        return JsonResponse({"error": str(e) if type(e) is ValueError and not re.search(r"isoformat|convert|literal|badly formed", str(e)) else "Please look at what you wrote."}, status=400)


def _find(u, q):
    """A place by its name, from OpenStreetMap: only when somebody presses the button, at most once a second."""
    if not cache.add("insight:find", 1, 1):
        return JsonResponse({"error": "One moment."}, status=429)
    from urllib.parse import quote_plus
    try:
        rows = json.loads(news.fetch(f"https://nominatim.openstreetmap.org/search?format=json&limit=5&q={quote_plus(q)}", headers={"User-Agent": "EasyHotSpot/1 +https://github.com/bfoon/EasyHotSpot_Network"})[0])
        return JsonResponse({"places": [{"name": str(r["display_name"])[:120], "lat": float(r["lat"]), "lon": float(r["lon"])} for r in rows]})
    except (news.NoNews, ValueError, KeyError, TypeError) as e:
        return JsonResponse({"error": f"The search did not work ({e}). Click on the map." if isinstance(e, news.NoNews) else "The search did not work. Click on the map."}, status=400)


urlpatterns = [path("", page), path("api/", api)]
