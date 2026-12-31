"""A place comes in: is it true, what does it change, does somebody have to know?"""
import datetime
import logging

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import geo
from .models import Event, FleetSettings, Point, Vehicle, Zone

log = logging.getLogger("ehs.fleet")
STRANGERS = "fleet:strangers"
FRESH = datetime.timedelta(minutes=10)                             # older ones fill the past and alarm nobody
KINDS = {"speed": "Too fast", "brake": "Hard braking", "accel": "Hard start", "corner": "Hard corner", "in": "Arrived", "out": "Left", "no": "Not allowed place", "night": "Drives outside working hours", "tow": "Moves without its engine", "power": "Tracker without power",
         "sos": "Help button", "lowbat": "Tracker battery low", "shock": "Shaken", "crash": "Crash?", "gone": "Silent", "care": "Service due", "papers": "Papers end", "fuel": "Fuel does not add up", "back": "Talks again", "order": "Engine command"}


def who(imei):
    """The vehicle of this tracker, or None: then it stands on the list of strangers."""
    v = Vehicle.objects.select_related("driver").filter(tracker=imei, active=True).first()
    if v is None:
        rows = cache.get(STRANGERS) or {}
        old = rows.get(imei) or {"n": 0}
        rows[imei] = {"at": timezone.now().timestamp(), "n": old["n"] + 1}
        cache.set(STRANGERS, dict(sorted(rows.items(), key=lambda r: -r[1]["at"])[:30]), 7 * 86400)
    return v


def working(s, at):
    t = timezone.localtime(at)
    a, b = s.work_from, s.work_to
    day = not s.work_days or t.isoweekday() in s.work_days
    return day and (a <= t.time() <= b if a <= b else t.time() >= a or t.time() <= b)


def tell(v, kind, text, level=0, at=None, quiet=60, lat=None, lon=None):
    """Write it down, and let people know when it matters. quiet: the same thing again within so many minutes is not said twice."""
    if quiet and not cache.add(f"fleet:told:{v.pk}:{kind}", 1, quiet * 60):
        return None
    e = Event.objects.create(vehicle=v, driver=v.driver, kind=kind, level=level, at=at or timezone.now(), lat=v.lat if lat is None else lat, lon=v.lon if lon is None else lon, text=text[:200])
    if level:
        from apps.monitoring.services import notify
        where = f"\nhttps://www.openstreetmap.org/?mlat={e.lat:.5f}&mlon={e.lon:.5f}#map=16/{e.lat:.5f}/{e.lon:.5f}" if e.lat is not None else ""
        try:
            notify("critical" if level > 1 else "warning", "fleet", f"{v.name}: {KINDS.get(kind, kind)}", f"{text}{where}\n/fleet/", dedupe_minutes=0)
        except Exception:                                          # noqa: BLE001 — it is written down in any case
            log.exception("fleet notice")
    return e


def take(imei, fix, proto=""):
    """→ the vehicle, or None (a stranger). fix: protocols.py; None or {}: it only said hello."""
    v = who(imei)
    if v is None:
        return None
    now, s = timezone.now(), FleetSettings.get()
    up = {"seen": now, **({"proto": proto} if proto and proto != v.proto else {})}
    if v.state.pop("gone", None):
        tell(v, "back", "It talks again.", quiet=0)
        up["state"] = v.state
    fix = fix or {}
    for k in ("bat", "volts", "fuel"):
        if fix.get(k) is not None:
            up[k] = fix[k]
    alarm = fix.get("alarm")
    if fix.get("lat") is None or fix.get("at") is None:
        if fix.get("ign") is not None:
            up["ign"] = fix["ign"]
        Vehicle.objects.filter(pk=v.pk).update(**up)
        if alarm in ("sos", "power", "crash"):
            _alarm(v, alarm, now)
        return v
    at, lat, lon = fix["at"] - datetime.timedelta(hours=v.shift), fix["lat"], fix["lon"]
    true = (fix.get("valid") is not False and -90 <= lat <= 90 and -180 <= lon <= 180 and not (abs(lat) < .001 and abs(lon) < .001) and now - datetime.timedelta(days=30) < at < now + datetime.timedelta(minutes=10)
            and 0 <= fix.get("speed", 0) < 400)
    if not true:
        Vehicle.objects.filter(pk=v.pk).update(**up)
        if alarm in ("sos", "crash"):                              # in a garage without satellites help is needed, too
            _alarm(v, alarm, now)
        return v
    kmh, live = float(fix.get("speed") or 0), v.at is None or at > v.at
    if live and v.at is not None:
        gap = max(1.0, (at - v.at).total_seconds())
        d = geo.dist(v.lat, v.lon, lat, lon)
        if d / gap * 3.6 > 260 and d > 300 and v.state.get("jump", 0) < 3:      # it did not fly: believed only when it stays there
            v.state["jump"] = v.state.get("jump", 0) + 1
            Vehicle.objects.filter(pk=v.pk).update(**up, state=v.state)
            return v
        v.state.pop("jump", None)
    hidden = v.private and not working(s, at)
    if hidden:
        Vehicle.objects.filter(pk=v.pk).update(**up)
        if alarm in ("sos", "crash"):
            _alarm(v, alarm, at, lat, lon)
        return v
    try:
        with transaction.atomic():
            Point.objects.create(vehicle=v, at=at, lat=lat, lon=lon, kmh=kmh, course=int(fix.get("course") or 0), ign=fix.get("ign"))
    except IntegrityError:
        Vehicle.objects.filter(pk=v.pk).update(**up)               # sent twice
        return v
    if not live:
        if v.dirty is None or at < v.dirty:
            up["dirty"] = at
        Vehicle.objects.filter(pk=v.pk).update(**up)
        return v
    old = (v.at, v.kmh, v.lat, v.lon, v.ign)
    up.update(at=at, lat=lat, lon=lon, kmh=kmh, course=float(fix.get("course") or 0))
    if fix.get("ign") is not None:
        up["ign"] = fix["ign"]
    if kmh >= 6:
        up["moved"] = at
    if v.dirty is None:
        up["dirty"] = at if old[0] is None else old[0]
    for k, x in up.items():
        setattr(v, k, x)
    if now - at <= FRESH:
        _rules(v, s, old, alarm)
        up["state"] = v.state
    elif "jump" not in v.state:
        up["state"] = v.state
    Vehicle.objects.filter(pk=v.pk).update(**up)
    return v


def _alarm(v, a, at, lat=None, lon=None):
    text = {"sos": "Somebody pressed the help button.", "power": "The tracker lost the power of the vehicle: a loose cable, or somebody pulls it out.", "crash": "The tracker felt a hard knock.", "tow": "It moves, but its engine is off.", "shock": "Somebody shakes it.",
            "lowbat": "The tracker's own battery is nearly empty.", "brake": "Braked hard.", "accel": "Started hard.", "corner": "Took a corner hard."}.get(a)
    if text:
        tell(v, a, text, {"sos": 2, "crash": 2, "power": 1, "tow": 1}.get(a, 0), at, quiet={"sos": 5, "brake": 1, "accel": 1, "corner": 1, "power": 240, "lowbat": 1440}.get(a, 30), lat=lat, lon=lon)


def _rules(v, s, old, alarm):
    st, t = v.state, v.at
    if alarm:
        _alarm(v, alarm, t)
    # too fast: only when it lasts, and once until it is over
    most = v.speed or s.speed
    if most and v.kmh > most + 5:
        f = st.get("fast") or {"at": t.timestamp(), "top": 0, "n": 0}
        f["top"], f["n"] = max(f["top"], v.kmh), f["n"] + 1
        if not f.get("told") and f["n"] >= 2 and t.timestamp() - f["at"] >= 10:
            f["told"] = 1
            tell(v, "speed", f"{f['top']:.0f} km/h where {most} is allowed.", 1 if v.kmh > most * 1.25 else 0, t, quiet=5)
        st["fast"] = f
    else:
        st.pop("fast", None)
    # how it is driven, from two places close together
    if old[0] is not None:
        gap = (t - old[0]).total_seconds()
        if 1 <= gap <= 4 and not alarm:
            a = (v.kmh - old[1]) / 3.6 / gap
            if a < -4.6 and old[1] > 25:
                tell(v, "brake", f"From {old[1]:.0f} to {v.kmh:.0f} km/h in {gap:.0f} seconds.", 0, t, quiet=1)
            elif a > 3.6:
                tell(v, "accel", f"From {old[1]:.0f} to {v.kmh:.0f} km/h in {gap:.0f} seconds.", 0, t, quiet=1)
        # pulled away: the engine is off, but the place changes
        if v.ign is False and old[4] is False and v.moved and (st.get("still") or 0):
            if geo.dist(st["still"][0], st["still"][1], v.lat, v.lon) > 250 and v.kmh > 4:
                tell(v, "tow", "It moves, but its engine is off. Is somebody towing it away?", 2, t, quiet=120)
        if v.kmh < 3 and v.ign is False and not st.get("still"):
            st["still"] = [v.lat, v.lon]
        elif v.ign:
            st.pop("still", None)
    if v.kmh > 15 and not working(s, t):
        tell(v, "night", f"It drives at {timezone.localtime(t):%H:%M}, outside working hours.", 1, t, quiet=480)
    # places
    was, now = set(st.get("in") or []), []
    for z in zones():
        if geo.inside(z, v.lat, v.lon):
            now.append(str(z.pk))
            if str(z.pk) not in was and "in" in st:
                if z.kind == "no":
                    tell(v, "no", f"It is at {z.name}, where it must not go.", 2, t, quiet=30)
                else:
                    tell(v, "in", f"Arrived: {z.name}", 1 if z.tell_in else 0, t, quiet=0)
        elif str(z.pk) in was and z.kind != "no":
            tell(v, "out", f"Left: {z.name}", 1 if z.tell_out else 0, t, quiet=0)
    st["in"] = now


def zones():
    got = cache.get("fleet:zones")
    if got is None:
        got = list(Zone.objects.all())
        cache.set("fleet:zones", got, 60)
    return got
