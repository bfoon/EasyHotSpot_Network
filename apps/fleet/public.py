"""/onroad/ — what may be reached without signing in: phones that send where they are, and a customer's link to one vehicle.

/onroad/in/ takes a place only for the secret code of a phone of the garage, and answers nothing else. A link shows one vehicle until
its hour is over: no number plate, no driver, no other vehicle, no way back it came."""
import os
from functools import lru_cache

from django.conf import settings
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import path
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.views.decorators.csrf import csrf_exempt

from . import geo, intake, protocols
from .models import Share

SAFE = {"X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store", "X-Frame-Options": "DENY"}


@csrf_exempt
def take(request):
    try:
        rows = protocols.web(request.get_full_path(), request.body[:65_000])
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError, protocols.Bad):
        rows = []
    ok = False
    for who, fix in rows[:200]:
        if who.startswith("ehs-"):                                 # a number (IMEI) can be guessed: those come through the trackers' door
            ok = intake.take(who, fix, "phone") is not None or ok
    return HttpResponse(status=200 if ok else 400)


def _share(token):
    x = Share.objects.select_related("vehicle").filter(token=token, until__gt=timezone.now(), vehicle__active=True).first() if len(token) >= 20 else None
    if x is None:
        raise Http404
    return x


def _now(x):
    v = x.vehicle
    d = {"title": x.title, "kind": v.kind, "color": v.color, "until": x.until.isoformat(), "at": v.at.isoformat() if v.at else None, "lat": v.lat, "lon": v.lon, "kmh": round(v.kmh), "course": v.course, "to": [x.lat, x.lon] if x.lat is not None else None}
    if v.lat is not None and x.lat is not None:
        km = geo.dist(v.lat, v.lon, x.lat, x.lon) / 1000
        d["km"], d["min"] = round(km, 1), max(1, round(km * 1.35 / 32 * 60)) if km > .15 else 0      # roads are longer than a line
    return d


@lru_cache(maxsize=2)
def _files(_at):
    d = os.path.join(settings.BASE_DIR, "static")
    out = []
    for f in ("vendor/leaflet/leaflet.css", "vendor/leaflet/leaflet.js", "fleet/cars.js"):
        with open(os.path.join(d, f), encoding="utf-8") as h:
            out.append(mark_safe(h.read().replace("</script", "<\\/script")))
    return out


def page(request, token):
    x = _share(token)
    css, js, cars = _files(os.path.getmtime(os.path.join(settings.BASE_DIR, "static", "fleet", "cars.js")))
    from apps.core.models import ApplianceSettings
    r = render(request, "fleet/onroad.html", {"boot": _now(x), "css": css, "js": js, "cars": cars, "name": ApplianceSettings.get().business_name})
    for k, v in SAFE.items():
        r[k] = v
    return r


def now(request, token):
    r = JsonResponse(_now(_share(token)))
    for k, v in SAFE.items():
        r[k] = v
    return r


def tile(request, token, z, x, y):
    _share(token)
    from apps.core import maptiles
    return maptiles.tile(request, "streets", z, x, y)


urlpatterns = [path("in/", take), path("<str:token>/", page), path("<str:token>/now.json", now), path("<str:token>/t/<int:z>/<int:x>/<int:y>.png", tile)]
