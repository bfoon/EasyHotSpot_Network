"""/fleet/ — the map that lives, any day once more, the garage, reports. For administrators, and whom they name."""
import csv
import datetime
import json
import re
import secrets

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import path
from django.utils import timezone

from apps.core.models import ApplianceSettings, audit, role_of

from . import intake, relay, trips
from .geo import dist
from .models import Care, Cost, Driver, Event, FleetSettings, Order, Point, Share, Trip, Vehicle, Zone, code
from .stop import may_stop

ADMINS = ("superadmin", "admin")


def may(u):
    return u.is_authenticated and u.is_active and (role_of(u) in ADMINS or u.pk in FleetSettings.get().managers)


def boss(u):
    return role_of(u) in ADMINS


# ------------------------------------------------------------------ what the page reads
def _car(v, now):
    s = v.state or {}
    age = (now - v.at).total_seconds() if v.at else None
    st = "none" if v.at is None else "gone" if s.get("gone") else "drive" if v.kmh >= 5 and age < 600 else "idle" if v.ign and age < 1200 else "stand"
    return {"id": str(v.pk), "name": v.name, "plate": v.plate, "kind": v.kind, "color": v.color, "active": v.active, "driver": v.driver.name if v.driver else "", "driver_id": str(v.driver_id or ""), "phone": v.driver.phone if v.driver else "",
            "lat": v.lat, "lon": v.lon, "kmh": round(v.kmh), "course": round(v.course), "ign": v.ign, "bat": v.bat, "volts": v.volts, "fuel": v.fuel, "at": v.at.isoformat() if v.at else None, "seen": v.seen.isoformat() if v.seen else None,
            "moved": v.moved.isoformat() if v.moved else None, "st": st, "most": v.speed or None, "odo": round(v.odo), "stop": bool(v.stop_cmd and v.go_cmd)}


def _event(e):
    return {"id": e.pk, "v": str(e.vehicle_id), "kind": e.kind, "name": intake.KINDS.get(e.kind, e.kind), "level": e.level, "at": e.at.isoformat(), "lat": e.lat, "lon": e.lon, "text": e.text, "done": e.done}


def _live():
    now = timezone.now()
    vs = list(Vehicle.objects.select_related("driver").filter(active=True))
    today = {}
    x, _y = trips._span(timezone.localdate(), timezone.localdate())      # noqa: SLF001
    for t in Trip.objects.filter(start__gte=x).values("vehicle", "km"):
        today[t["vehicle"]] = today.get(t["vehicle"], 0) + t["km"]
    return {"now": now.isoformat(), "cars": [{**_car(v, now), "today": round(today.get(v.pk, 0), 1), "in": _where(v)} for v in vs], "events": [_event(e) for e in Event.objects.filter(at__gte=now - datetime.timedelta(days=3))[:60]],
            "door": cache.get("fleet:door"), "strangers": [{"imei": k, **r} for k, r in sorted((cache.get(intake.STRANGERS) or {}).items(), key=lambda r: -r[1]["at"])][:12]}


def _where(v):
    ids = (v.state or {}).get("in") or []
    return next((z.name for z in intake.zones() if str(z.pk) in ids), "")


def _garage():
    today, out = timezone.localdate(), []
    for v in Vehicle.objects.select_related("driver").prefetch_related("care"):
        out.append({**_car(v, timezone.now()), "tracker": v.tracker or "", "proto": v.proto, "shift": v.shift, "private": v.private, "speed": v.speed, "tank": v.tank, "stop_cmd": v.stop_cmd, "go_cmd": v.go_cmd, "km0": v.km0,
                    **{k: getattr(v, k).isoformat() if getattr(v, k) else "" for k in ("insurance", "inspection", "tax")}, "per100": trips.drinks(v),
                    "care": [{"id": str(c.pk), "name": c.name, "every_km": c.every_km, "every_days": c.every_days, "last_km": c.last_km, "last_day": c.last_day.isoformat(), "km": trips.care_left(c, v, today)[0], "days": trips.care_left(c, v, today)[1]} for c in v.care.all()]})
    return {"garage": out, "drivers": [{"id": str(d.pk), "name": d.name, "phone": d.phone, "license": d.license, "license_until": d.license_until.isoformat() if d.license_until else "", "active": d.active} for d in Driver.objects.all()],
            "zones": [{"id": str(z.pk), "name": z.name, "kind": z.kind, "lat": z.lat, "lon": z.lon, "r": z.r, "shape": z.shape, "tell_in": z.tell_in, "tell_out": z.tell_out} for z in Zone.objects.all()],
            "costs": [{"id": str(c.pk), "v": str(c.vehicle_id), "kind": c.kind, "day": c.day.isoformat(), "amount": float(c.amount), "liters": c.liters, "full": c.full, "odo": c.odo, "note": c.note} for c in Cost.objects.all()[:80]],
            "shares": [{"id": str(s.pk), "v": str(s.vehicle_id), "title": s.title, "until": s.until.isoformat(), "token": s.token} for s in Share.objects.filter(until__gt=timezone.now())]}


def _set(request):
    s = FleetSettings.get()
    b, far = relay.base(request)
    from django.contrib.auth import get_user_model
    out = {"port": s.port, "wan": s.wan, "speed": s.speed, "work_from": s.work_from.strftime("%H:%M"), "work_to": s.work_to.strftime("%H:%M"), "work_days": s.work_days, "fuel_price": float(s.fuel_price), "keep_days": s.keep_days, "names": s.names,
           "traccar_url": s.traccar_url, "traccar": bool(s.traccar_enc), "traccar_note": s.traccar_note, "outside": s.outside, "outside_note": s.outside_note, "base": b, "far": far}
    if boss(request.user):
        out["managers"] = s.managers
        out["people"] = [[u.pk, u.get_full_name() or u.username] for u in get_user_model().objects.filter(is_active=True).order_by("username")[:200]]
    return out


def _day(d):
    """One day of everybody: ribbons, ways and what happened, for the time machine."""
    x, y = trips._span(d, d)                                       # noqa: SLF001
    out = {}
    for t in Trip.objects.filter(start__lt=y, end__gte=x).select_related("driver").order_by("start"):
        out.setdefault(str(t.vehicle_id), []).append({"id": t.pk, "s": int((t.start - x).total_seconds()), "e": int((t.end - x).total_seconds()), "a": t.a, "b": t.b, "km": round(t.km, 1), "top": round(t.top), "idle": t.idle, "score": t.score, "open": t.open, "private": t.private,
                                                      "driver": t.driver.name if t.driver else "", "line": t.line, "note": t.note})
    return {"day": d.isoformat(), "from": x.isoformat(), "ways": out, "events": [_event(e) for e in Event.objects.filter(at__gte=x, at__lt=y).order_by("at")[:500]]}


# ------------------------------------------------------------------ pages
def page(request):
    if not may(request.user):
        return render(request, "fleet/no.html", {"title": "Fleet"}, status=403)
    FleetSettings.get()
    return render(request, "fleet/home.html", {"title": "Fleet", "boot": {**_live(), **_garage(), "set": _set(request), "boss": boss(request.user), "kinds": Vehicle.KINDS, "zkinds": Zone.KINDS, "ckinds": Cost.KINDS, "currency": ApplianceSettings.get().currency}})


def _date(v, name="date"):
    try:
        return datetime.date.fromisoformat(str(v))
    except ValueError:
        raise ValueError(f"That is not a {name}.") from None


def _range(request):
    b = _date(request.GET["to"]) if request.GET.get("to") else timezone.localdate()
    a = _date(request.GET["from"]) if request.GET.get("from") else b - datetime.timedelta(days=29)
    if not datetime.timedelta(0) <= b - a <= datetime.timedelta(days=400):
        raise ValueError("Choose at most a year.")
    return a, b


def _s(v, n):
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def _n(v, a, b, name="number"):
    try:
        x = float(v or 0)
    except (TypeError, ValueError):
        raise ValueError(f"Please write a {name}.") from None
    if not a <= x <= b:
        raise ValueError(f"The {name} must be between {a:g} and {b:g}.")
    return x


def _vehicle(b):
    v = Vehicle.objects.get(pk=b["id"]) if b.get("id") else Vehicle()
    v.name, v.plate = _s(b.get("name"), 60), _s(b.get("plate"), 20)
    if not v.name:
        raise ValueError("Give it a name.")
    v.kind = b["kind"] if b.get("kind") in dict(Vehicle.KINDS) else "car"
    v.color = b["color"] if re.fullmatch(r"#[0-9a-fA-F]{6}", str(b.get("color"))) else "#2f7fd1"
    t = re.sub(r"\s", "", str(b.get("tracker") or ""))
    if b.get("phone"):
        t = v.tracker if (v.tracker or "").startswith("ehs-") else code()
    elif t and not re.fullmatch(r"\d{10,16}|ehs-[A-Za-z0-9]{10,30}", t):
        raise ValueError("The number of a tracker (IMEI) has 10 to 16 digits. It stands on the tracker or its box.")
    if t != (v.tracker or ""):
        v.lat = v.lon = v.at = v.seen = None
        v.proto, v.state, v.tracker = "", {}, t or None
    v.driver = Driver.objects.filter(pk=b["driver_id"]).first() if b.get("driver_id") else None
    v.active, v.private = b.get("active") is not False, bool(b.get("private"))
    v.speed, v.tank, v.shift = int(_n(b.get("speed"), 0, 300, "speed")), int(_n(b.get("tank"), 0, 5000, "size of the tank")), int(_n(b.get("shift"), -14, 14, "shift"))
    v.stop_cmd, v.go_cmd = (re.sub(r"[^\x20-\x7e]", "", _s(b.get(k), 60)) for k in ("stop_cmd", "go_cmd"))
    for k in ("insurance", "inspection", "tax"):
        setattr(v, k, _date(b[k]) if b.get(k) else None)
    if b.get("odo") not in (None, ""):
        v.km0 = _n(b["odo"], 0, 5_000_000, "number of kilometres") - v.km
    v.save()
    cache.delete("fleet:zones")
    return v


def _post(request, b):
    u, do = request.user, b.get("do")
    if do == "vehicle":
        v = _vehicle(b)
        rows = cache.get(intake.STRANGERS) or {}
        if rows.pop(v.tracker, None):
            cache.set(intake.STRANGERS, rows, 7 * 86400)
        audit(request, "fleet.vehicle", v)
    elif do == "vehicle-del":
        if not boss(u):
            raise PermissionError
        v = Vehicle.objects.get(pk=b["id"])
        audit(request, "fleet.vehicle-del", v, name=v.name)
        Point.objects.filter(vehicle=v)._raw_delete("default")     # noqa: SLF001 — a million rows, nothing hangs on them
        v.delete()
    elif do == "driver":
        d = Driver.objects.get(pk=b["id"]) if b.get("id") else Driver()
        d.name, d.phone, d.license, d.active = _s(b.get("name"), 80), _s(b.get("phone"), 30), _s(b.get("license"), 40), b.get("active") is not False
        d.license_until = _date(b["license_until"]) if b.get("license_until") else None
        if not d.name:
            raise ValueError("What is the driver's name?")
        d.save()
    elif do == "driver-del":
        Driver.objects.filter(pk=b["id"]).delete()
    elif do == "zone":
        z = Zone.objects.get(pk=b["id"]) if b.get("id") else Zone()
        shape = [[_n(p[0], -90, 90), _n(p[1], -180, 180)] for p in (b.get("shape") or [])[:100]]
        z.name, z.kind, z.tell_in, z.tell_out = _s(b.get("name"), 60) or "A place", b["kind"] if b.get("kind") in dict(Zone.KINDS) else "client", bool(b.get("tell_in")), bool(b.get("tell_out"))
        if len(shape) >= 3:
            z.shape, z.lat, z.lon = shape, sum(p[0] for p in shape) / len(shape), sum(p[1] for p in shape) / len(shape)
        elif b.get("lat") is not None:
            z.shape, z.lat, z.lon, z.r = [], _n(b["lat"], -90, 90), _n(b["lon"], -180, 180), int(_n(b.get("r") or 150, 20, 50_000, "size"))
        if z.lat is None:
            raise ValueError("Show on the map where it is.")
        z.save()
        cache.delete("fleet:zones")
    elif do == "zone-del":
        Zone.objects.filter(pk=b["id"]).delete()
        cache.delete("fleet:zones")
    elif do == "cost":
        v = Vehicle.objects.get(pk=b["v"])
        c = Cost(vehicle=v, by=u, kind=b["kind"] if b.get("kind") in dict(Cost.KINDS) else "other", day=_date(b.get("day") or timezone.localdate()), amount=round(_n(b.get("amount"), 0, 1e10, "amount"), 2), note=_s(b.get("note"), 200))
        if c.kind == "fuel":
            c.liters, c.full = _n(b.get("liters"), 0, 5000, "number of litres") or None, bool(b.get("full"))
            if not c.amount and c.liters:
                c.amount = round(c.liters * float(FleetSettings.get().fuel_price), 2)
        c.odo = _n(b["odo"], 0, 5_000_000, "number of kilometres") if b.get("odo") not in (None, "") else round(v.odo) if v.odo else None
        was = trips.drinks(v)
        c.save()
        if c.kind == "fuel":
            now = trips.drinks(v)
            if v.tank and c.liters and c.liters > v.tank * 1.08:
                intake.tell(v, "fuel", f"{c.liters:g} litres were written down, but the tank holds {v.tank}.", 1, quiet=0)
            elif c.full and was and now and now > was * 1.3:
                intake.tell(v, "fuel", f"It suddenly drinks {now:g} litres for 100 km; before it was {was:g}.", 1, quiet=0)
        audit(request, "fleet.cost", v, kind=c.kind, amount=str(c.amount))
    elif do == "cost-del":
        Cost.objects.filter(pk=b["id"]).delete()
        audit(request, "fleet.cost-del", None)
    elif do == "care":
        v = Vehicle.objects.get(pk=b["v"])
        c = v.care.get(pk=b["id"]) if b.get("id") else Care(vehicle=v, last_km=v.odo)
        if b.get("made"):
            c.last_km, c.last_day = v.odo, timezone.localdate()
        else:
            c.name, c.every_km, c.every_days = _s(b.get("name"), 60) or "Service", int(_n(b.get("every_km"), 0, 1_000_000)), int(_n(b.get("every_days"), 0, 10_000))
            if not c.every_km and not c.every_days:
                raise ValueError("Every how many kilometres, or days?")
        c.save()
        cache.delete(f"fleet:told:{v.pk}:care")
    elif do == "care-del":
        Care.objects.filter(pk=b["id"]).delete()
    elif do == "share":
        v = Vehicle.objects.get(pk=b["v"])
        to = (_n(b["lat"], -90, 90), _n(b["lon"], -180, 180)) if b.get("lat") is not None else (None, None)
        x = Share.objects.create(vehicle=v, token=secrets.token_urlsafe(18), until=timezone.now() + datetime.timedelta(hours=_n(b.get("hours") or 4, 1, 168, "number of hours")), title=_s(b.get("title"), 80), lat=to[0], lon=to[1], by=u)
        audit(request, "fleet.share", v)
        return {"link": f"{relay.base(request)[0]}/{x.token}/"}
    elif do == "share-del":
        Share.objects.filter(pk=b["id"]).delete()
    elif do == "trip":
        t = Trip.objects.get(pk=b["id"])
        if "private" in b:
            t.private = bool(b["private"])
        if "note" in b:
            t.note = _s(b["note"], 200)
        if "driver_id" in b:
            t.driver = Driver.objects.filter(pk=b["driver_id"]).first() if b["driver_id"] else None
        t.save()
    elif do == "seen":
        Event.objects.filter(pk__in=[int(i) for i in b.get("ids") or []][:200]).update(done=True)
    elif do in ("stop", "go"):
        if not boss(u):
            raise PermissionError
        v = Vehicle.objects.get(pk=b["v"])
        why = may_stop(v) if do == "stop" else "" if v.go_cmd else "There is no command to release it."
        if why:
            raise ValueError(why)
        Order.objects.filter(vehicle=v, status="wait").update(status="no", note="Replaced by a newer one.")
        Order.objects.create(vehicle=v, what=do, by=u)
        intake.tell(v, "order", f"{u.get_username()} asked to {'keep the engine from starting' if do == 'stop' else 'release the engine'}.", 1, quiet=0)
        audit(request, f"fleet.engine-{do}", v)
    elif do == "set":
        if not boss(u):
            raise PermissionError
        return _save_set(request, b)
    else:
        raise ValueError("Unknown.")
    return {}


def _save_set(request, b):
    s = FleetSettings.get()
    s.port = int(_n(b.get("port") or 5023, 1024, 65535, "port"))
    if s.port in (1883, 3128, 5432, 5555, 6379, 8000, 8081, 8091, 8092, 8555, 11434):
        raise ValueError("The box itself uses that port. Take another, for example 5023.")
    s.wan, s.names = bool(b.get("wan")), bool(b.get("names"))
    s.speed, s.keep_days = int(_n(b.get("speed"), 0, 300, "speed")), int(_n(b.get("keep_days") or 180, 7, 3650, "number of days"))
    s.work_from, s.work_to = (datetime.time.fromisoformat(str(b.get(k) or d)) for k, d in (("work_from", "06:00"), ("work_to", "21:00")))
    s.work_days = [d for d in range(1, 8) if d in (b.get("work_days") or [])]
    s.work_days = [] if len(s.work_days) == 7 else s.work_days
    s.fuel_price = round(_n(b.get("fuel_price"), 0, 1e7, "price"), 2)
    s.managers = [int(i) for i in b.get("managers") or []][:50]
    url = _s(b.get("traccar_url"), 200).rstrip("/")
    if url and not re.match(r"https?://[\w.:\-\[\]]+(/[\w./\-]*)?$", url):
        raise ValueError("The address of the Traccar server begins with https://")
    if url != s.traccar_url and not b.get("traccar_token"):
        s.traccar_enc = ""                                         # a token goes only to the server it is for
    s.traccar_url = url
    if b.get("traccar_token"):
        s.set_token(str(b["traccar_token"])[:400])
    was = s.outside
    s.save()
    audit(request, "fleet.settings", s, wan=s.wan, port=s.port)
    more = {}
    if bool(b.get("outside")) != was:
        why = relay.switch(bool(b.get("outside")))
        if why:
            more["say"] = f"Links from anywhere did not open: {why}"
    from apps.core.services.apply import recheck_dirty
    recheck_dirty()                                                # the port opens with the next Apply
    return more


def api(request):
    if not may(request.user):
        return JsonResponse({"error": "Only administrators, and whom they name, see the fleet."}, status=403)
    try:
        if request.method != "POST":
            q = request.GET
            if q.get("day"):
                return JsonResponse(_day(_date(q["day"])))
            if q.get("report"):
                return JsonResponse(trips.report(*_range(request)))
            if q.get("near"):
                lat, lon = (_n(x, -180, 180) for x in q["near"].split(",")[:2])
                rows = [{"id": str(v.pk), "km": round(dist(v.lat, v.lon, lat, lon) / 1000, 1)} for v in Vehicle.objects.filter(active=True).exclude(lat=None)]
                return JsonResponse({"near": sorted(rows, key=lambda r: r["km"])})
            if q.get("all"):
                return JsonResponse({**_live(), **_garage(), "set": _set(request)})
            return JsonResponse(_live())
        b = json.loads(request.body or b"{}")
        if not isinstance(b, dict):
            raise ValueError("bad request")
        with transaction.atomic():
            more = _post(request, b)
        return JsonResponse({**_live(), **_garage(), "set": _set(request), **more})
    except PermissionError:
        return JsonResponse({"error": "Only an administrator can do that."}, status=403)
    except IntegrityError:
        return JsonResponse({"error": "Another vehicle has this tracker already."}, status=400)
    except (Vehicle.DoesNotExist, Driver.DoesNotExist, Zone.DoesNotExist, Trip.DoesNotExist, Care.DoesNotExist):
        return JsonResponse({"error": "It is not there any more."}, status=404)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as e:
        text = str(e)
        return JsonResponse({"error": text if type(e) is ValueError and not re.search(r"isoformat|convert|literal|badly formed|Expecting", text) else "Please look at what you wrote."}, status=400)


def _cell(v):
    """A sheet program must not take a name for a formula."""
    v = "" if v is None else v
    return "'" + v if isinstance(v, str) and v[:1] in "=+-@\t\r" else v


def sheet(request):
    if not may(request.user):
        return HttpResponse(status=403)
    try:
        a, b = _range(request)
    except ValueError as e:
        return HttpResponse(str(e), status=400)
    r = HttpResponse(content_type="text/csv; charset=utf-8")
    r["Content-Disposition"] = f'attachment; filename="fleet-{a}-{b}.csv"'
    r.write("\ufeff")
    w = csv.writer(r)
    x, y = trips._span(a, b)                                       # noqa: SLF001
    w.writerow(["Vehicle", "Plate", "Driver", "From", "Start", "To", "End", "Km", "Top km/h", "Idle min", "Score", "Private", "Note"])
    for t in Trip.objects.filter(start__gte=x, start__lt=y).select_related("vehicle", "driver").defer("line").order_by("start").iterator():
        s, e = timezone.localtime(t.start), timezone.localtime(t.end)
        w.writerow([_cell(c) for c in (t.vehicle.name, t.vehicle.plate, t.driver.name if t.driver else "", t.a, f"{s:%Y-%m-%d %H:%M}", t.b, f"{e:%Y-%m-%d %H:%M}", round(t.km, 1), round(t.top), t.idle // 60, t.score, "yes" if t.private else "", t.note)])
    return r


urlpatterns = [path("", page), path("api/", api), path("trips.csv", sheet)]
