import datetime
import json
import logging
import time

import requests
from celery import shared_task
from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

log = logging.getLogger("ehs.fleet")


@shared_task(soft_time_limit=240, time_limit=260)
def tick():
    """Every minute: trips from the new places, who fell silent, names of places, and once a day what is due."""
    from . import intake, trips
    from .models import FleetSettings, Vehicle
    if not cache.add("fleet:tick", 1, 280):
        return "busy"
    try:
        now, s, n = timezone.now(), FleetSettings.get(), 0
        for v in Vehicle.objects.filter(active=True).exclude(dirty=None).select_related("driver"):
            try:
                n += trips.build(v, now)
            except Exception:                                      # noqa: BLE001
                log.exception("trips of %s", v.pk)
        for v in Vehicle.objects.filter(active=True, seen__lt=now - datetime.timedelta(minutes=45)):
            drove = v.kmh > 5 or v.ign
            if not v.state.get("gone") and (drove or v.seen < now - datetime.timedelta(hours=26)):
                Vehicle.objects.filter(pk=v.pk, seen=v.seen).update(state={**v.state, "gone": 1}, kmh=0)
                intake.tell(v, "gone", f"Nothing heard since {timezone.localtime(v.seen):%d %b, %H:%M}" + (", and it was driving." if drove else "."), 1 if drove else 0, now, quiet=0)
        if s.names:
            _names()
        local = timezone.localtime()
        if local.hour >= 7 and cache.add(f"fleet:due:{local:%Y%m%d}", 1, 2 * 86400):
            due()
        if local.hour == 3 and cache.add(f"fleet:prune:{local:%Y%m%d}", 1, 2 * 86400):
            prune()
        return n
    finally:
        cache.delete("fleet:tick")


def _names(most=5):
    """The street or village where trips began and ended, from OpenStreetMap: one question a second, each place once."""
    from apps.buddy import news

    from .models import Trip
    since = timezone.now() - datetime.timedelta(days=2)
    n = 0
    for t in Trip.objects.filter(open=False, end__gte=since).filter(Q(a="") | Q(b="")).order_by("-end")[:20]:
        if not t.line:
            continue
        up = {}
        for k, p in (("a", t.line[0]), ("b", t.line[-1])):
            if getattr(t, k):
                continue
            key = f"fleet:name:{p[0]:.3f}:{p[1]:.3f}"
            name = cache.get(key)
            if name is None:
                if n >= most:
                    continue
                n += 1
                try:
                    d = json.loads(news.fetch(f"https://nominatim.openstreetmap.org/reverse?format=json&zoom=16&lat={p[0]:.5f}&lon={p[1]:.5f}", headers={"User-Agent": "EasyHotSpot/1 +https://github.com/bfoon/EasyHotSpot_Network"})[0])
                    a = d.get("address") or {}
                    name = ", ".join(dict.fromkeys(x for x in (a.get("road") or a.get("hamlet"), a.get("suburb") or a.get("village") or a.get("town") or a.get("city") or a.get("county")) if x))[:110]
                except (news.NoNews, ValueError, AttributeError):
                    return                                         # no internet, or they are busy: next time
                cache.set(key, name, 60 * 86400)
                time.sleep(1.1)
            if name:
                up[k] = name
        if up:
            Trip.objects.filter(pk=t.pk).update(**up)


def due():
    """Service by kilometres or days, and papers that end."""
    from . import intake
    from .models import Driver, Vehicle
    from .trips import care_left
    today = timezone.localdate()
    for v in Vehicle.objects.filter(active=True).select_related("driver"):
        for c in v.care.all():
            km, days = care_left(c, v, today)
            if km is not None and km <= 300 or days is not None and days <= 7:
                over = km is not None and km <= 0 or days is not None and days <= 0
                what = f"{max(0, km):,.0f} km" if km is not None and km <= 300 else f"{max(0, days)} days"
                intake.tell(v, "care", f"{c.name}: {'it is time' if over else 'in ' + what}.", 1, quiet=7 * 1440 if not over else 3 * 1440)
        for f, name in (("insurance", "The insurance"), ("inspection", "The inspection"), ("tax", "The road tax")):
            d = getattr(v, f)
            if d and (d - today).days <= 14:
                intake.tell(v, "papers", f"{name} {'ended' if d < today else 'ends'} on {d:%d %b %Y}.", 1, quiet=3 * 1440)
    for p in Driver.objects.filter(active=True, license_until__lte=today + datetime.timedelta(days=14)):
        v = p.vehicles.first()
        if v:
            intake.tell(v, "papers", f"The licence of {p.name} {'ended' if p.license_until < today else 'ends'} on {p.license_until:%d %b %Y}.", 1, quiet=3 * 1440)


def prune():
    from .models import Event, FleetSettings, Order, Point, Share, Trip
    s, now = FleetSettings.get(), timezone.now()
    old = now - datetime.timedelta(days=s.keep_days)
    while True:                                                    # in portions: nobody waits for a big table
        ids = list(Point.objects.filter(at__lt=old).values_list("pk", flat=True)[:5000])
        if not ids:
            break
        Point.objects.filter(pk__in=ids).delete()
    Trip.objects.filter(end__lt=old).exclude(line=[]).update(line=[])      # the kilometres stay, the way goes
    Event.objects.filter(at__lt=now - datetime.timedelta(days=max(400, s.keep_days))).delete()
    Share.objects.filter(until__lt=now - datetime.timedelta(days=7)).delete()
    Order.objects.filter(created__lt=now - datetime.timedelta(days=90)).delete()


@shared_task(soft_time_limit=50, time_limit=60)
def traccar():
    """Every half minute, when the owner has a Traccar server: this box asks it, so nothing has to reach the box."""
    from . import intake, protocols
    from .models import FleetSettings
    s = FleetSettings.get()
    if not s.traccar_url or not s.traccar_enc or not cache.add("fleet:traccar", 1, 55):
        return None
    try:
        h, base = {"Authorization": f"Bearer {s.token()}", "Accept": "application/json"}, s.traccar_url.rstrip("/")
        r = [requests.get(f"{base}/api/{p}", headers=h, timeout=(6, 15), allow_redirects=False) for p in ("devices", "positions")]
        bad = next((x.status_code for x in r if x.status_code != 200), None)
        if bad:
            note = "It does not accept the token." if bad in (401, 403) else f"It answered {bad}."
        else:
            ids, n = {d["id"]: str(d.get("uniqueId") or "") for d in r[0].json()}, 0
            for p in r[1].json():
                who = ids.get(p.get("deviceId"))
                key = f"fleet:tp:{who}"
                if who and cache.get(key) != p.get("id"):
                    if intake.take(who[:40], protocols.traccar(p), "traccar"):
                        n += 1
                    cache.set(key, p.get("id"), 86400)
            note = ""
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as e:
        note = f"It cannot be reached ({type(e).__name__})."
    finally:
        cache.delete("fleet:traccar")
    if note != s.traccar_note:
        FleetSettings.objects.filter(pk=s.pk).update(traccar_note=note)
    return note or "ok"
