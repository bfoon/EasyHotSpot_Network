"""The threat map: where attacks come from (Shield's events, with each attacker's country), how many, what kind,
and what the box did about them — plus the knocks on the door the flow meter saw."""
import collections
import datetime

from django.db.models import Count, Max, Min, Sum
from django.utils import timezone

from . import geo
from .models import AnalyticsSettings

SEV = {1: "critical", 2: "high", 3: "medium", 4: "low", 5: "info"}


def home():
    """(lat, lon, x, y, label) of this site on the map."""
    from django.conf import settings
    s = AnalyticsSettings.get()
    if s.home_lat is not None and s.home_lon is not None:
        lat, lon, label = s.home_lat, s.home_lon, "This site"
    else:
        ll, cc = geo.home_from_timezone(settings.TIME_ZONE)
        if ll:
            lat, lon = ll
            label = geo.name(cc) if cc else "This site"
        else:
            lat, lon, label = 13.45, -16.58, "This site"
    x, y = geo.project(lat, lon)
    return {"lat": lat, "lon": lon, "x": x, "y": y, "label": label}


def _threats():
    """Attacks only: not drills, not "info" notes such as an admin signing in, not the box talking to itself."""
    from apps.security.models import SecurityEvent
    return (SecurityEvent.objects.filter(drill=False, severity__lte=4).exclude(src_ip=None)
            .exclude(src_ip__in=("127.0.0.1", "::1")))


def _events(hours):
    since = timezone.now() - datetime.timedelta(hours=hours)
    return _threats().filter(ts__gte=since)


def _outside(ip):
    cc = geo.country(ip)
    return cc and cc != geo.LOCAL


def summary(hours=24):
    from apps.security.models import BlockedHost
    q = _events(hours)
    by_ip = (q.values("src_ip").annotate(n=Sum("count"), worst=Min("severity"), last=Max("ts"))
             .order_by("-n")[:400])
    blocked = set(BlockedHost.objects.filter(active=True).values_list("ip", flat=True))
    countries = collections.defaultdict(lambda: {"events": 0, "attackers": 0, "worst": 5})
    attackers, inside = [], []
    for r in by_ip:
        ip = r["src_ip"]
        cc = geo.country(ip)
        row = {"ip": ip, "cc": cc, "country": geo.name(cc) if cc else "Unknown", "flag": geo.flag(cc),
               "events": r["n"] or 0, "severity": SEV.get(r["worst"], "info"), "last": r["last"],
               "blocked": ip in blocked}
        if cc == geo.LOCAL:
            inside.append(row)               # a customer's device: infected, scanning, quarantined…
            continue
        c = countries[cc or "??"]
        c["events"] += row["events"]
        c["attackers"] += 1
        c["worst"] = min(c["worst"], r["worst"] or 5)
        attackers.append(row)
    out_countries = []
    for cc, c in sorted(countries.items(), key=lambda kv: -kv[1]["events"]):
        p = geo.point(cc)
        out_countries.append({"cc": cc, "name": geo.name(cc) if cc != "??" else "Unknown", "flag": geo.flag(cc),
                              "events": c["events"], "attackers": c["attackers"], "severity": SEV.get(c["worst"]),
                              "x": p[0] if p else None, "y": p[1] if p else None})
    cats = list(q.values("category").annotate(n=Sum("count")).order_by("-n")[:10])
    sev = {SEV.get(r["severity"], "info"): r["n"] for r in q.values("severity").annotate(n=Sum("count"))}
    ports = list(q.exclude(dst_port=None).values("dst_port").annotate(n=Sum("count")).order_by("-n")[:10])
    timeline = collections.OrderedDict()
    now = timezone.now()
    step = 3600 if hours <= 48 else 6 * 3600
    start = int((now - datetime.timedelta(hours=hours)).timestamp()) // step * step
    for t in range(start, int(now.timestamp()) + 1, step):
        timeline[t] = {"critical": 0, "high": 0, "medium": 0, "low": 0, "info": 0}
    for ts, s, n in q.values_list("ts", "severity", "count"):
        t = int(ts.timestamp()) // step * step
        if t in timeline:
            timeline[t][SEV.get(s, "info")] += n or 1
    actions = {r["action"]: r["n"] for r in q.values("action").annotate(n=Count("id"))}
    return {"hours": hours, "home": home(), "countries": out_countries[:80], "attackers": attackers[:25],
            "inside": inside[:15], "categories": [{"key": c["category"] or "Other", "n": c["n"]} for c in cats],
            "severity": sev, "ports": [{"key": p["dst_port"], "n": p["n"]} for p in ports],
            "timeline": [[t, v] for t, v in timeline.items()], "step": step,
            "total": sum(sev.values()), "attacker_count": len(attackers), "blocked": len(blocked),
            "actions": actions}


def feed(since=None, limit=40):
    """The newest events (for the live map): each with where it came from."""
    q = _threats().order_by("-ts")
    if since:
        q = q.filter(ts__gt=since)
    out = []
    for e in q[:limit]:
        cc = geo.country(e.src_ip)
        p = geo.point(cc) if cc and cc != geo.LOCAL else None
        out.append({"id": str(e.pk), "ts": e.ts.isoformat(), "ip": e.src_ip, "cc": cc, "flag": geo.flag(cc),
                    "country": geo.name(cc) if cc else "Unknown", "x": p[0] if p else None, "y": p[1] if p else None,
                    "severity": SEV.get(e.severity, "info"), "category": e.category or "Other",
                    "signature": e.signature[:140], "action": e.action, "port": e.dst_port, "inside": cc == geo.LOCAL})
    return out
