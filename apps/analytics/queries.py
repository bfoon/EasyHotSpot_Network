"""Reading the traffic back for the pages: timelines, top lists, the heat map, the flow diagram and insights."""
import collections
import datetime
import ipaddress

from django.db.models import Q, Sum
from django.utils import timezone

from . import collect, geo
from .models import AnalyticsSettings, TrafficStat

RANGES = {          # key: (label, length, bucket seconds for the timeline)
    "1h": ("Last hour", datetime.timedelta(hours=1), 60),
    "6h": ("6 hours", datetime.timedelta(hours=6), 300),
    "24h": ("24 hours", datetime.timedelta(hours=24), 900),
    "7d": ("7 days", datetime.timedelta(days=7), 3 * 3600),
    "30d": ("30 days", datetime.timedelta(days=30), 12 * 3600),
    "90d": ("90 days", datetime.timedelta(days=90), 86400),
}


def rng(key):
    return key if key in RANGES else "24h"


def sources():
    """[(key, label)] — "all", the box, and each router that has sent anything."""
    from apps.mikrotik.models import MikroTik
    have = set(TrafficStat.objects.values_list("source", flat=True).distinct()[:50])
    out = [("all", "Everything")]
    if "box" in have:
        out.append(("box", "This box"))
    names = dict(MikroTik.objects.values_list("pk", "name"))
    for s in sorted(have):
        if s.startswith("mt:"):
            out.append((s, names.get(_uuid(s[3:]), "A MikroTik")))
    return out


def _uuid(s):
    import uuid
    try:
        return uuid.UUID(s)
    except ValueError:
        return s


def _src(q, source):
    return q if source in (None, "", "all") else q.filter(source=source)


def _rows(kind, key_range, source, now=None):
    """Rows covering the range: minute rows when the range is short (or for the current hour), hourly before."""
    now = now or timezone.now()
    label, length, _ = RANGES[rng(key_range)]
    since = now - length
    base = _src(TrafficStat.objects.filter(kind=kind), source)
    if length <= datetime.timedelta(hours=collect.MINUTE_HOURS):
        return base.filter(period="m", at__gte=since)
    collect.rollup(now)
    hour0 = now.replace(minute=0, second=0, microsecond=0)
    return base.filter(Q(period="h", at__gte=since, at__lt=hour0) | Q(period="m", at__gte=hour0))


def top(kind, key_range="24h", source="all", limit=10, now=None):
    q = (_rows(kind, key_range, source, now).values("key")
         .annotate(b=Sum("bytes"), d=Sum("down"), u=Sum("up"), n=Sum("flows")).order_by("-b"))
    items = [{"key": r["key"], "bytes": r["b"] or 0, "down": r["d"] or 0, "up": r["u"] or 0, "flows": r["n"] or 0}
             for r in q[:limit]]
    tot_kind = "in_total" if kind.startswith("in_") else "total"
    total = (_rows(tot_kind, key_range, source, now).aggregate(b=Sum("bytes"))["b"]
             or sum(i["bytes"] for i in items) or 1)
    for i in items:
        i["share"] = round(100 * i["bytes"] / total, 1)
    return items


def timeline(key_range="24h", source="all", now=None, kind="total"):
    """[[unix time, down, up, bytes]] per bucket, gaps filled with zeros."""
    now = now or timezone.now()
    _, length, step = RANGES[rng(key_range)]
    since = now - length
    if length <= datetime.timedelta(hours=collect.TOTAL_HOURS):
        q = _src(TrafficStat.objects.filter(kind=kind, period="m", at__gte=since), source)
    else:
        collect.rollup(now)
        hour0 = now.replace(minute=0, second=0, microsecond=0)
        q = _src(TrafficStat.objects.filter(kind=kind).filter(
            Q(period="h", at__gte=since, at__lt=hour0) | Q(period="m", at__gte=hour0)), source)
    start = int(since.timestamp()) // step * step
    buckets = collections.OrderedDict((t, [0, 0, 0]) for t in range(start, int(now.timestamp()) + 1, step))
    for at, b, d, u in q.values_list("at", "bytes", "down", "up"):
        t = int(at.timestamp()) // step * step
        if t in buckets:
            x = buckets[t]
            x[0] += d
            x[1] += u
            x[2] += b
    return {"step": step, "points": [[t, *v] for t, v in buckets.items()]}


def totals(key_range="24h", source="all", now=None):
    agg = _rows("total", key_range, source, now).aggregate(b=Sum("bytes"), d=Sum("down"), u=Sum("up"), n=Sum("flows"))
    tl = timeline(key_range, source, now)
    peak = max(((p[3] * 8 / tl["step"], p[0]) for p in tl["points"]), default=(0, 0))
    devices = _rows("device", key_range, source, now).values("key").distinct().count()
    countries = _rows("country", key_range, source, now).exclude(key__in=("??", geo.LOCAL)).values("key").distinct().count()
    knocks = _rows("in_total", key_range, source, now).aggregate(n=Sum("flows"))["n"] or 0
    return {"bytes": agg["b"] or 0, "down": agg["d"] or 0, "up": agg["u"] or 0, "flows": agg["n"] or 0,
            "peak_bps": int(peak[0]), "peak_at": peak[1], "devices": devices, "countries": countries, "knocks": knocks}


def heatmap(source="all", weeks=4, now=None):
    """Average traffic per weekday × hour over the last weeks (local time): rows Monday…Sunday, 24 columns."""
    now = now or timezone.now()
    since = now - datetime.timedelta(weeks=weeks)
    grid = [[0] * 24 for _ in range(7)]
    seen = [[set() for _ in range(24)] for _ in range(7)]
    collect.rollup(now)
    q = _src(TrafficStat.objects.filter(kind="total").filter(Q(period="h", at__gte=since) |
                                                             Q(period="m", at__gte=now - datetime.timedelta(hours=2))), source)
    hourly = collections.Counter()
    for period, at, b in q.values_list("period", "at", "bytes"):
        lt = timezone.localtime(at)
        hourly[lt.replace(minute=0, second=0, microsecond=0)] += b
    for h, b in hourly.items():
        grid[h.weekday()][h.hour] += b
        seen[h.weekday()][h.hour].add(h.date())
    return [[int(grid[d][h] / max(len(seen[d][h]), 1)) for h in range(24)] for d in range(7)]


def flow_diagram(key_range="24h", source="all", n=6, now=None):
    """Devices → services → countries, for the ribbons: the top n of each and the bytes between them."""
    ds = top("dev_svc", key_range, source, 200, now)
    sc = top("svc_cc", key_range, source, 200, now)
    dev, svc, cc = collections.Counter(), collections.Counter(), collections.Counter()
    for r in ds:
        d, _, s = r["key"].partition("|")
        dev[d] += r["bytes"]
        svc[s] += r["bytes"]
    for r in sc:
        s, _, c = r["key"].partition("|")
        cc[c] += r["bytes"]
    keep = ({k for k, _ in dev.most_common(n)}, {k for k, _ in svc.most_common(n)}, {k for k, _ in cc.most_common(n)})
    links = collections.Counter()
    for r in ds:
        d, _, s = r["key"].partition("|")
        links[("d:" + (d if d in keep[0] else "*"), "s:" + (s if s in keep[1] else "*"))] += r["bytes"]
    for r in sc:
        s, _, c = r["key"].partition("|")
        links[("s:" + (s if s in keep[1] else "*"), "c:" + (c if c in keep[2] else "*"))] += r["bytes"]
    return {"links": [{"from": a, "to": b, "bytes": v} for (a, b), v in links.most_common(80) if v]}


# ---------------------------------------------------------------------- who is who
def device_names(keys, privacy=None):
    """Device IP → what a person recognises: the voucher or member on it, the router's user, a host name."""
    from apps.hotspot.models import Session
    privacy = AnalyticsSettings.get().privacy if privacy is None else privacy
    ips = [k for k in keys if _is_ip(k)]
    out = {}
    if privacy:
        for i, k in enumerate(sorted(set(keys), key=lambda k: keys.index(k)), 1):
            out[k] = {"label": f"Device {i}", "addr": _mask(k)}
        return out
    for s in (Session.objects.filter(ip__in=ips).select_related("voucher", "member").order_by("started_at")):
        out[s.ip] = {"label": s.label, "addr": s.ip}
    try:
        from apps.network.models import StaticLease
        from apps.network.services import read_leases
        wanted = set(ips)
        for ls in read_leases():
            if ls["ip"] in wanted and ls["hostname"]:
                out.setdefault(ls["ip"], {"label": ls["hostname"], "addr": ls["ip"]})
        for ls in StaticLease.objects.filter(ip__in=ips).exclude(name=""):
            out.setdefault(ls.ip, {"label": ls.name, "addr": ls.ip})
    except Exception:          # no DHCP server here (dev box), or the lease file is being rewritten
        pass
    own = _own_addresses()
    for k in keys:
        if k in own:
            out[k] = {"label": "This box", "addr": k}
        out.setdefault(k, {"label": "", "addr": k})
    return out


def _own_addresses():
    try:
        from apps.network.models import Network
        return {n.cidr.split("/")[0] for n in Network.objects.all()}
    except Exception:
        return set()


def _is_ip(k):
    try:
        ipaddress.ip_address(k)
        return True
    except ValueError:
        return False


def _mask(k):
    if _is_ip(k) and "." in k:
        return ".".join(k.split(".")[:3]) + ".x"
    return "…"


# ---------------------------------------------------------------------- insights
def _fmt(b):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(b) < 1000 or unit == "TB":
            return f"{b:.0f} {unit}" if unit == "B" else f"{b:.1f} {unit}"
        b /= 1000


def insights(key_range="24h", source="all", now=None):
    """Short, plain sentences about the period — what stands out."""
    now = now or timezone.now()
    out = []
    t = totals(key_range, source, now)
    if not t["bytes"]:
        return [{"icon": "bi-hourglass-split", "tone": "muted",
                 "text": "No traffic counted yet for this period. Numbers appear a minute after the module is on."}]
    svc = top("service", key_range, source, 3, now)
    if svc:
        s = svc[0]
        out.append({"icon": "bi-pie-chart", "tone": "info",
                    "text": f"{s['key']} carried {s['share']:.0f}% of all traffic ({_fmt(s['bytes'])})."})
    dev = top("device", key_range, source, 3, now)
    if dev and dev[0]["share"] >= 15:
        name = device_names([dev[0]["key"]])[dev[0]["key"]]
        who = name["label"] or name["addr"]
        out.append({"icon": "bi-person-bounding-box", "tone": "warn" if dev[0]["share"] >= 35 else "info",
                    "text": f"One device — {who} — used {dev[0]['share']:.0f}% of the traffic ({_fmt(dev[0]['bytes'])})."})
    if t["peak_bps"]:
        at = timezone.localtime(datetime.datetime.fromtimestamp(t["peak_at"], tz=datetime.timezone.utc))
        out.append({"icon": "bi-graph-up-arrow", "tone": "info",
                    "text": f"Busiest moment: {t['peak_bps'] / 1e6:.1f} Mbit/s at {at:%H:%M}"
                            f"{'' if key_range in ('1h', '6h', '24h') else f' on {at:%a %d %b}'}."})
    cc = top("country", key_range, source, 4, now)
    abroad = [c for c in cc if c["key"] not in ("??", geo.LOCAL)]
    if abroad:
        out.append({"icon": "bi-globe2", "tone": "info",
                    "text": f"Most traffic goes to {geo.name(abroad[0]['key'])} ({abroad[0]['share']:.0f}%) — "
                            f"{t['countries']} countr{'y' if t['countries'] == 1 else 'ies'} in all."})
    if t["down"] and t["up"]:
        ratio = t["down"] / max(t["up"], 1)
        if ratio < 1.5:
            out.append({"icon": "bi-cloud-upload", "tone": "warn",
                        "text": f"Uploads are unusually high ({_fmt(t['up'])} up for {_fmt(t['down'])} down): "
                                "backups, cameras or an infected device sending out?"})
    length = RANGES[rng(key_range)][1]
    before = _rows("total", key_range, source, now - length).aggregate(b=Sum("bytes"))["b"] or 0
    if before and length <= datetime.timedelta(days=7):
        change = (t["bytes"] - before) / before * 100
        if abs(change) >= 20:
            out.append({"icon": "bi-arrow-up-right" if change > 0 else "bi-arrow-down-right",
                        "tone": "info", "text": f"{abs(change):.0f}% {'more' if change > 0 else 'less'} traffic than the "
                                                f"{RANGES[rng(key_range)][0].lower()} before."})
    if t["knocks"]:
        top_in = top("in_country", key_range, source, 1, now)
        where = f", most from {geo.name(top_in[0]['key'])}" if top_in and top_in[0]["key"] not in ("??",) else ""
        out.append({"icon": "bi-door-closed", "tone": "warn" if t["knocks"] > 500 else "muted",
                    "text": f"{t['knocks']} connection attempts from the internet to the box{where}."})
    return out
