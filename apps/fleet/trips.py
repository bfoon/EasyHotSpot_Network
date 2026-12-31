"""From places to trips, and from trips to days, drivers and reports.

A trip begins when it drives and ends when it stood for five minutes. Trips are made anew from the points since the last closed
one, so places that a tracker sends hours later (no network on the way) find their trip, too."""
import datetime

from django.db.models import Count, Sum
from django.utils import timezone

from . import geo
from .models import Cost, Event, FleetSettings, Point, Trip, Vehicle

STAND = 300                        # seconds of standing that end a trip
SILENT = 900                       # seconds without a place: the trip ended there
POINTS = {"speed": 6, "brake": 3, "accel": 2, "corner": 2, "no": 10, "night": 3}


def cut(rows):
    """Points in order → [{"rows", "km", "top", "idle", "open"}]. rows: (at, lat, lon, km/h, ign)"""
    out, cur, prev, still = [], None, None, None

    def close(done):
        nonlocal cur
        r = cur["rows"]
        while len(r) > 2 and r[-1][3] < 6 and r[-2][3] < 6 and geo.dist(r[-1][1], r[-1][2], r[-2][1], r[-2][2]) < 40:
            r.pop()                                                # the standing at its end is not a part of it
        cur["open"] = not done
        cur["idle"] = sum(int((b[0] - a[0]).total_seconds()) for a, b in zip(r, r[1:]) if a[3] < 3 and b[3] < 3 and a[4] is not False and (b[0] - a[0]).total_seconds() <= SILENT)
        if cur["km"] >= .15:
            out.append(cur)
        cur = None
    for p in rows:
        if prev is not None:
            gap, d = (p[0] - prev[0]).total_seconds(), geo.dist(prev[1], prev[2], p[1], p[2])
            goes = p[3] >= 6 or (d > 60 and d / max(1, gap) * 3.6 >= 6)
        else:
            gap, d, goes = 0, 0, p[3] >= 6
        if cur and gap > SILENT:
            close(True)
            goes = p[3] >= 6
        if cur is None:
            if goes:
                first = prev if prev is not None and gap <= SILENT else None
                cur = {"rows": ([first] if first else []) + [p], "km": d / 1000 if first else 0.0, "top": p[3]}
                still = None
        else:
            cur["rows"].append(p)
            if p[3] >= 3 or prev[3] >= 3 or d > 40:                # a parked vehicle's place dances a little
                cur["km"] += d / 1000
            cur["top"] = max(cur["top"], p[3])
            if goes:
                still = None
            else:
                still = still or prev[0]
                if (p[0] - still).total_seconds() >= STAND:
                    close(True)
        prev = p
    if cur:
        close(False)
    return out


def build(v, now=None):
    """Make the trips of one vehicle since its first new point. → how many"""
    now = now or timezone.now()
    if v.dirty is None:
        return 0
    since = v.dirty - datetime.timedelta(minutes=30)
    last = v.trips.filter(open=False, end__lt=since).order_by("-end").first()
    first = v.trips.filter(end__gte=since).order_by("start").first()
    begin = min(since, first.start - datetime.timedelta(seconds=1)) if first else since
    if last:
        begin = max(begin, last.end)
    old = {t.start: t for t in v.trips.filter(start__gte=begin)}
    rows = list(Point.objects.filter(vehicle=v, at__gte=begin).order_by("at").values_list("at", "lat", "lon", "kmh", "ign")[:60_000])
    got = cut(rows)
    if got and got[-1]["open"] and (now - rows[-1][0]).total_seconds() > STAND + 60:      # it says nothing more: that was it
        got[-1]["open"] = False
    before = sum(t.km for t in old.values())
    keep, more = set(), 0.0
    for g in got:
        r = g["rows"]
        a, b = r[0], r[-1]
        t = next((x for s, x in old.items() if x.pk not in keep and abs((s - a[0]).total_seconds()) < 900), None) or Trip(vehicle=v, driver=v.driver)
        new = t.pk is None
        t.start, t.end, t.open, t.km, t.top, t.idle = a[0], b[0], g["open"], round(g["km"], 2), round(g["top"]), g["idle"]
        t.line = geo.thin([[round(p[1], 5), round(p[2], 5), int((p[0] - a[0]).total_seconds()), round(p[3])] for p in r])
        if new or not t.a:
            t.a = near(a[1], a[2])
        t.b = "" if t.open else t.b if t.b and not new and _same(t, b) else near(b[1], b[2])
        t.score = score(v, t)
        t.save()
        keep.add(t.pk)
        more += t.km
    Trip.objects.filter(vehicle=v, start__gte=begin).exclude(pk__in=keep).delete()
    Vehicle.objects.filter(pk=v.pk).update(km=max(0, v.km + more - before))
    # what came in while we counted is still to be done
    Vehicle.objects.filter(pk=v.pk, dirty=v.dirty).update(dirty=got[-1]["rows"][0][0] if got and got[-1]["open"] else None)
    return len(got)


def _same(t, b):
    return bool(t.line) and geo.dist(t.line[-1][0], t.line[-1][1], b[1], b[2]) < 150


def score(v, t):
    """100, less what was hard on people and vehicle, seen over the length of the trip."""
    n = {r["kind"]: r["n"] for r in Event.objects.filter(vehicle=v, at__gte=t.start, at__lte=t.end, kind__in=POINTS).order_by().values("kind").annotate(n=Count("pk"))}
    bad = sum(POINTS[k] * x for k, x in n.items())
    return max(0, round(100 - bad / max(1.0, (t.km / 12) ** .6) - min(10, t.idle / 180)))


def near(lat, lon):
    """The name of a place we know, or "" (tick() asks OpenStreetMap)."""
    from .intake import zones
    z = next((z for z in zones() if geo.inside(z, lat, lon)), None)
    return z.name if z else ""


# ------------------------------------------------------------------ sums
def _span(a, b):
    tz = timezone.get_current_timezone()
    return datetime.datetime.combine(a, datetime.time.min, tz), datetime.datetime.combine(b + datetime.timedelta(days=1), datetime.time.min, tz)


def report(a, b):
    """Days a … b → {"vehicles": […], "drivers": […], "days": […], "sum": {…}}"""
    x, y = _span(a, b)
    q, s = Trip.objects.filter(start__gte=x, start__lt=y), FleetSettings.get()

    def line(rows):
        km = sum(t.km for t in rows)
        sec = sum(max(0, int((t.end - t.start).total_seconds())) for t in rows)
        return {"km": round(km, 1), "trips": len(rows), "sec": sec, "idle": sum(t.idle for t in rows), "top": max((t.top for t in rows), default=0), "score": round(sum(t.score * max(.5, t.km) for t in rows) / sum(max(.5, t.km) for t in rows)) if rows else None,
                "private": round(sum(t.km for t in rows if t.private), 1)}
    trips = list(q.defer("line").select_related("driver"))
    cost, liters = {}, {}
    for r in Cost.objects.filter(day__gte=a, day__lte=b).order_by().values("vehicle", "kind").annotate(t=Sum("amount"), li=Sum("liters")):
        cost[r["vehicle"]] = cost.get(r["vehicle"], 0) + float(r["t"] or 0)
        if r["kind"] == "fuel":
            liters[r["vehicle"]] = float(r["li"] or 0)
    vs = []
    for v in Vehicle.objects.select_related("driver"):
        mine = [t for t in trips if t.vehicle_id == v.pk]
        if not mine and v.pk not in cost and not v.active:
            continue
        r = line(mine)
        c = cost.get(v.pk, 0)
        vs.append({"id": str(v.pk), "name": v.name, "plate": v.plate, **r, "cost": round(c, 2), "liters": round(liters.get(v.pk, 0), 1), "per_km": round(c / r["km"], 2) if c and r["km"] >= 1 else None, "per100": drinks(v)})
    by, days = {}, {}
    for t in trips:
        by.setdefault(t.driver.name if t.driver else "Nobody named", []).append(t)
        d = timezone.localtime(t.start).date().isoformat()
        days[d] = days.get(d, 0) + t.km
    d, out = a, []
    while d <= b and len(out) < 100:
        out.append({"d": d.isoformat(), "km": round(days.get(d.isoformat(), 0), 1)})
        d += datetime.timedelta(days=1)
    idle = sum(t.idle for t in trips)
    return {"vehicles": sorted(vs, key=lambda r: -r["km"]), "drivers": sorted(({"name": n, **line(r)} for n, r in by.items()), key=lambda r: -(r["score"] or 0)), "days": out,
            "sum": {**line(trips), "cost": round(sum(cost.values()), 2), "waste": round(idle / 3600 * 1.1 * float(s.fuel_price), 2) if s.fuel_price else None}}


def drinks(v):
    """Litres for 100 km, from one full tank to the next. None: not two of them yet."""
    rows = list(v.costs.filter(kind="fuel", liters__gt=0, odo__gt=0).order_by("odo")[:200])
    full = [i for i, r in enumerate(rows) if r.full]
    if len(full) < 2:
        return None
    a, b = full[max(0, len(full) - 5)], full[-1]
    km = rows[b].odo - rows[a].odo
    return round(sum(r.liters for r in rows[a + 1:b + 1]) / km * 100, 1) if km >= 30 else None


def day_ribbon(v, d):
    """The 24 hours of one vehicle: [[from minute, to minute, "drive"], …]"""
    x, y = _span(d, d)
    return [[max(0, int((t.start - x).total_seconds() // 60)), min(1440, int((t.end - x).total_seconds() // 60) + 1), t.pk] for t in v.trips.filter(start__lt=y, end__gte=x).order_by("start")]




def care_left(c, v, today=None):
    """→ (kilometres, days) until this work is due; None: it does not count that way."""
    today = today or timezone.localdate()
    return (round(c.last_km + c.every_km - v.odo) if c.every_km else None), ((c.last_day + datetime.timedelta(days=c.every_days) - today).days if c.every_days else None)
