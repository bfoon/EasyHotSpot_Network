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
def device_names(keys, privacy=None, by_name=False):
    """Device IP → what a person recognises: the voucher or member on it, the router's user, a host name.
    ``by_name``: the device's own name first (the drill-down shows the voucher beside it already)."""
    from apps.hotspot.models import Session
    privacy = AnalyticsSettings.get().privacy if privacy is None else privacy
    ips = [k for k in keys if _is_ip(k)]
    out = {}
    if privacy:
        for i, k in enumerate(sorted(set(keys), key=lambda k: keys.index(k)), 1):
            out[k] = {"label": f"Device {i}", "addr": _mask(k)}
        return out
    sessions = {}
    for s in (Session.objects.filter(ip__in=ips).select_related("voucher", "member").order_by("started_at")):
        sessions[s.ip] = s
        if not by_name:
            out[s.ip] = {"label": s.label, "addr": s.ip}
    try:
        from apps.network.models import StaticLease
        from apps.network.services import read_leases
        wanted = set(ips)
        for ls in read_leases():
            if ls["ip"] in wanted and ls["hostname"]:
                out.setdefault(ls["ip"], {"label": ls["hostname"], "addr": ls["ip"]})
        for ls in StaticLease.objects.filter(ip__in=ips).exclude(name=""):
            if by_name:
                out[ls.ip] = {"label": ls.name, "addr": ls.ip}          # a name someone gave it wins
            else:
                out.setdefault(ls.ip, {"label": ls.name, "addr": ls.ip})
    except Exception:          # no DHCP server here (dev box), or the lease file is being rewritten
        pass
    for ip, s in sessions.items():
        if by_name:
            out.setdefault(ip, {"label": s.hostname or "", "addr": ip})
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


# ---------------------------------------------------------------------- drill-down: who × device × where × what
DRILL = {"voucher": "Vouchers", "device": "Devices", "country": "Countries", "service": "Services",
         "address": "Internet addresses"}
POS = {"voucher": 0, "device": 1, "country": 2, "service": 3}
# what a level opens by default, and which split its rows show as a coloured bar
NEXT = {"country": "voucher", "voucher": "device", "device": "service", "service": "country", "address": None}
MIX = {"voucher": "country", "device": "country", "country": "voucher", "service": "country", "address": None}


def parse_path(raw):
    """"country:US;voucher:K7Q2" → [("country", "US"), ("voucher", "K7Q2")] — known dimensions, each once, at most 5."""
    out, seen = [], set()
    for part in str(raw or "").split(";"):
        dim, _, key = part.partition(":")
        dim, key = dim.strip(), key.strip()[:60]
        if dim in DRILL and key and dim not in seen and "address" not in seen:
            out.append((dim, key))
            seen.add(dim)
    return out[:5]


def path_text(path):
    return ";".join(f"{d}:{k}" for d, k in path)


def _cube_regex(path):
    import re
    parts = ["[^|]*"] * 4
    for dim, key in path:
        if dim in POS:
            parts[POS[dim]] = re.escape(key)
    return "^" + r"\|".join(parts) + "$"


def _cube(key_range, source, path, now):
    """The cube rows of the period for ``path`` (address filters aside), summed per key → [(parts, b, d, u, n)]."""
    q = _rows("cube", key_range, source, now)
    if any(d in POS for d, _ in path):
        q = q.filter(key__regex=_cube_regex(path))
    out = []
    for r in q.values("key").annotate(b=Sum("bytes"), d=Sum("down"), u=Sum("up"), n=Sum("flows")):
        parts = r["key"].split("|")
        if len(parts) == 4:
            out.append((parts, r["b"] or 0, r["d"] or 0, r["u"] or 0, r["n"] or 0))
    return out


def next_dims(path):
    """The dimensions still open below ``path`` (an internet address is the bottom; its service is not known)."""
    used = {d for d, _ in path}
    if "address" in used:
        return []
    return [d for d in DRILL if d not in used and not (d == "address" and "service" in used)]


def _mix_dim(by, path):
    used = {d for d, _ in path} | {by}
    for d in [MIX.get(by)] + ["country", "voucher", "service", "device"]:
        if d and d not in used:
            return d
    return None


def drill(key_range, source, path, by, now=None, limit=60):
    """One level of the drill-down: the rows of ``by`` inside ``path``, biggest first, each with its share of the
    level and a split of its traffic by another dimension (``mix``: its countries, its vouchers…)."""
    now = now or timezone.now()
    if by == "address":
        return _drill_address(key_range, source, path, now, limit)
    pos, mix_dim = POS[by], _mix_dim(by, path)
    groups, mixes, total = {}, {}, [0, 0, 0, 0]
    for parts, b, d, u, n in _cube(key_range, source, path, now):
        total = [total[0] + b, total[1] + d, total[2] + u, total[3] + n]
        g = groups.setdefault(parts[pos], [0, 0, 0, 0])
        g[0] += b
        g[1] += d
        g[2] += u
        g[3] += n
        if mix_dim:
            m = mixes.setdefault(parts[pos], collections.Counter())
            m[parts[POS[mix_dim]] if parts[0] != "*" else "*"] += b
    ranked = sorted(groups.items(), key=lambda kv: -kv[1][0])
    items = []
    for key, (b, d, u, n) in ranked[:limit]:
        items.append({"key": key, "bytes": b, "down": d, "up": u, "flows": n,
                      "share": round(100 * b / total[0], 1) if total[0] else 0,
                      "mix": [{"key": k, "share": round(100 * v / b, 1) if b else 0}
                              for k, v in (mixes.get(key) or {}).most_common(4) if v] if mix_dim else []})
    rest = sum(v[0] for _, v in ranked[limit:])
    label(by, items)
    if mix_dim:
        keys = sorted({m["key"] for i in items for m in i["mix"]})
        names = {x["key"]: x for x in label(mix_dim, [{"key": k} for k in keys])}
        for i in items:
            for m in i["mix"]:
                x = names.get(m["key"], {})
                m["label"], m["flag"] = x.get("label") or m["key"], x.get("flag", "")
    return {"by": by, "items": items, "rest": rest, "mix_dim": mix_dim,
            "total": {"bytes": total[0], "down": total[1], "up": total[2], "flows": total[3]}}


def _drill_address(key_range, source, path, now, limit):
    """The internet addresses reached inside ``path`` (from dev_rem: device|address). A voucher means its devices,
    a country the addresses in it; a service cannot be told apart at this level."""
    devices = {k for d, k in path if d == "device"}
    if "voucher" in {d for d, _ in path} and not devices:
        devices = {parts[1] for parts, *_ in _cube(key_range, source, [p for p in path if p[0] in POS], now)}
        if not devices:
            return {"by": "address", "items": [], "rest": 0, "mix_dim": None,
                    "total": {"bytes": 0, "down": 0, "up": 0, "flows": 0}}
    cc = next((k for d, k in path if d == "country"), None)
    groups, total = {}, [0, 0, 0, 0]
    for r in (_rows("dev_rem", key_range, source, now).values("key")
              .annotate(b=Sum("bytes"), d=Sum("down"), u=Sum("up"), n=Sum("flows"))):
        dev, _, remote = r["key"].partition("|")
        if dev == "*" or (devices and dev not in devices):
            continue
        if cc and (geo.country(remote) or "??") != cc:
            continue
        g = groups.setdefault(remote, [0, 0, 0, 0])
        for i, k in enumerate(("b", "d", "u", "n")):
            g[i] += r[k] or 0
            total[i] += r[k] or 0
    ranked = sorted(groups.items(), key=lambda kv: -kv[1][0])
    items = [{"key": k, "bytes": b, "down": d, "up": u, "flows": n, "mix": [],
              "share": round(100 * b / total[0], 1) if total[0] else 0} for k, (b, d, u, n) in ranked[:limit]]
    label("address", items)
    return {"by": "address", "items": items, "rest": sum(v[0] for _, v in ranked[limit:]), "mix_dim": None,
            "total": {"bytes": total[0], "down": total[1], "up": total[2], "flows": total[3]}}


def matrix(key_range, source, path, rows_dim, cols_dim, now=None, n_rows=12, n_cols=8):
    """Who × where in one picture: the biggest ``rows_dim`` (vouchers, devices) against the biggest ``cols_dim``
    (countries…), the bytes in each cell — the rest of each row and column summed."""
    now = now or timezone.now()
    if rows_dim not in POS or cols_dim not in POS or rows_dim == cols_dim:
        return {"rows": [], "cols": [], "cells": []}
    pr, pc = POS[rows_dim], POS[cols_dim]
    rows_t, cols_t, cells = collections.Counter(), collections.Counter(), collections.Counter()
    for parts, b, *_ in _cube(key_range, source, path, now):
        if parts[0] == "*":
            continue
        rows_t[parts[pr]] += b
        cols_t[parts[pc]] += b
        cells[(parts[pr], parts[pc])] += b
    rk = [k for k, _ in rows_t.most_common(n_rows)]
    ck = [k for k, _ in cols_t.most_common(n_cols)]
    rows = label(rows_dim, [{"key": k, "bytes": rows_t[k]} for k in rk])
    cols = label(cols_dim, [{"key": k, "bytes": cols_t[k]} for k in ck])
    grid = [[cells[(r, c)] for c in ck] + [rows_t[r] - sum(cells[(r, c)] for c in ck)] for r in rk]
    return {"rows": rows, "cols": cols, "cells": grid, "rows_dim": rows_dim, "cols_dim": cols_dim}


def path_series(key_range, source, path, now=None):
    """The traffic of ``path`` over time ([[unix time, bytes]], buckets as in api_series)."""
    now = now or timezone.now()
    _, length, step = RANGES[rng(key_range)]
    if length > datetime.timedelta(hours=collect.MINUTE_HOURS):
        step = max(step, 3600)
    since = now - length
    start = int(since.timestamp()) // step * step
    buckets = {t: 0 for t in range(start, int(now.timestamp()) + 1, step)}
    devices = {k for d, k in path if d == "device"}
    address = next((k for d, k in path if d == "address"), None)
    if address:
        q = _rows("dev_rem", key_range, source, now)
        q = q.filter(key__in=[f"{d}|{address}" for d in devices]) if devices else q.filter(key__endswith="|" + address)
    elif any(d in POS for d, _ in path):
        q = _rows("cube", key_range, source, now).filter(key__regex=_cube_regex(path))
    else:
        q = _rows("total", key_range, source, now)
    for at, b in q.values_list("at", "bytes"):
        t = int(at.timestamp()) // step * step
        if t in buckets:
            buckets[t] += b
    return {"step": step, "points": [[t, b] for t, b in buckets.items()]}


# ---------------------------------------------------------------------- names for the drill-down
def voucher_names(keys, privacy=None):
    """who token → {"label", "sub", "href"}: a voucher (its plan), @member, ~trial, #router user, - nobody."""
    from apps.hotspot.models import Member, Voucher
    privacy = AnalyticsSettings.get().privacy if privacy is None else privacy
    codes = [k for k in keys if k and k[0] not in "@~#-*"]
    users = [k[1:] for k in keys if k.startswith("@")]
    vouchers = {v.code: v for v in Voucher.objects.filter(code__in=codes).select_related("plan")}
    members = {m.username: m for m in Member.objects.filter(username__in=users)}
    out = {}
    n = 0
    for k in keys:
        if k == "-":
            out[k] = {"label": "Not logged in", "sub": "staff, cameras, the box itself, devices let through", "href": ""}
        elif k == "~trial":
            out[k] = {"label": "Free trial", "sub": "devices on the free minutes", "href": ""}
        elif k.startswith("#"):
            out[k] = {"label": k[1:], "sub": "a user of the router", "href": ""}
        elif k.startswith("@"):
            m = members.get(k[1:])
            n += 1
            out[k] = ({"label": f"Member {n}", "sub": "member", "href": ""} if privacy else
                      {"label": (m.full_name if m and m.full_name else k[1:]), "sub": f"member @{k[1:]}",
                       "href": f"/hotspot/members/{m.pk}/" if m else ""})
        else:
            v = vouchers.get(k)
            n += 1
            out[k] = ({"label": f"Voucher {n}", "sub": v.plan.name if v else "voucher", "href": ""} if privacy else
                      {"label": k, "sub": (f"{v.plan.name} · {v.get_status_display().lower()}" if v else "voucher gone"),
                       "href": f"/hotspot/vouchers/{v.pk}/" if v else ""})
    return out


def label(dim, items):
    """Adds what a person reads to drill rows: label, sub line, flag, a link to the thing itself."""
    small = [i for i in items if i["key"] == "*"]
    for i in small:
        i.update({"label": "Small flows", "sub": "too small to itemise — counted so the totals stay right", "href": "",
                  "flag": "", "small": True})
    items_all, items = items, [i for i in items if i["key"] != "*"]
    keys = [i["key"] for i in items]
    if dim == "voucher":
        names = voucher_names(keys)
        for i in items:
            i.update(names.get(i["key"], {"label": i["key"], "sub": "", "href": ""}))
    elif dim == "device":
        names = device_names([k for k in keys if k != "*"], by_name=True)
        for i in items:
            n = names.get(i["key"], {})
            i["label"] = n.get("label") or n.get("addr") or i["key"]
            i["sub"] = n.get("addr", "") if n.get("label") else ""
            i["href"] = f"/network/leases/?find={i['key']}" if _is_ip(i["key"]) else ""
    elif dim == "country":
        for i in items:
            k = i["key"]
            i["label"] = "Unknown" if k in ("??", "") else "Your own network" if k == geo.LOCAL else geo.name(k)
            i["flag"], i["sub"], i["href"] = geo.flag(k) if k not in ("??", geo.LOCAL) else "", k, ""
    elif dim == "service":
        for i in items:
            i["label"], i["sub"], i["href"] = i["key"], "", ""
    elif dim == "address":
        for i in items:
            cc = geo.country(i["key"]) or "??"
            i["label"], i["flag"] = i["key"], geo.flag(cc) if cc != "??" else ""
            i["sub"] = geo.name(cc) if cc not in ("??", "") else "unknown place"
            i["href"] = f"/security/events/?ip={i['key']}&hours=168"
    return items_all


def focus(key_range, source, path, now=None):
    """What one place in the drill is made of: its totals, how many vouchers, devices, countries and services it
    spans, the biggest of each, and one sentence that says it."""
    now = now or timezone.now()
    used = {d for d, _ in path}
    if "address" in used:
        lvl = _drill_address(key_range, source, path, now, 1)
        t = lvl["total"]
        return {"total": t, "parts": {}, "sentence": ""}
    tot = [0, 0, 0, 0]
    per = {d: collections.Counter() for d in POS}
    for parts, b, d, u, n in _cube(key_range, source, path, now):
        tot = [tot[0] + b, tot[1] + d, tot[2] + u, tot[3] + n]
        if parts[0] == "*":
            continue
        for dim, i in POS.items():
            per[dim][parts[i]] += b
    out = {}
    for dim, c in per.items():
        if dim in used:
            continue
        top = label(dim, [{"key": k, "bytes": v, "share": round(100 * v / tot[0], 1) if tot[0] else 0}
                          for k, v in c.most_common(3)])
        out[dim] = {"count": len(c), "top": top}
    return {"total": {"bytes": tot[0], "down": tot[1], "up": tot[2], "flows": tot[3]}, "parts": out,
            "sentence": _sentence(key_range, path, tot[0], out)}


def _human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000.0


def _subject(dim, x):
    """How a sentence names one step of the drill (x: a labelled row)."""
    lab = x.get("label") or x["key"]
    if dim == "voucher":
        k = x["key"]
        if k == "-":
            return "Devices not logged in", "on no voucher"
        if k == "~trial":
            return "Free-trial devices", "on the free trial"
        if k.startswith("@"):
            return lab, f"for {lab}"
        return f"Voucher {lab}", f"on voucher {lab}"
    if dim == "device":
        return lab, f"on {lab}"
    if dim == "country":
        return f"Traffic with {lab}", f"with {lab}"
    if dim == "service":
        return lab, f"as {lab}"
    return lab, f"with {lab}"


def _sentence(key_range, path, total, parts):
    """One sentence for the focus: 'Voucher K7Q2 used 4.1 GB with The Gambia in the last 24 hours, mostly Web (secure)
    — across 2 devices.'"""
    if not total:
        return "Nothing was recorded here in this period."
    label_ = RANGES[rng(key_range)][0]
    when = "in the last hour" if label_ == "Last hour" else f"in the last {label_.lower()}"
    named = [(d, label(d, [{"key": k}])[0]) for d, k in path]
    if named:
        subject = _subject(*named[-1])[0]
        quals = [_subject(d, x)[1] for d, x in named[:-1]]
    else:
        subject, quals = "Everyone", []
    text = f"{subject} used {_human(total)}" + "".join(f" {q}" for q in quals) + f" {when}"
    bits = []
    c = parts.get("country")
    if c and c["top"]:
        t = next((i for i in c["top"] if not i.get("small")), None)
        if t:
            bits.append(f"{t['share']:.0f}% of it with {t['label']}" if c["count"] > 1 else f"all of it with {t['label']}")
    sv = parts.get("service")
    if sv and sv["top"]:
        t = next((i for i in sv["top"] if not i.get("small")), None)
        if t:
            bits.append(f"mostly {t['label']}")
    if bits:
        text += ", " + ", ".join(bits)
    tail = []
    for dim, one, many in (("voucher", "voucher", "vouchers"), ("device", "device", "devices")):
        p = parts.get(dim)
        if p and p["count"] > 1:
            tail.append(f"{p['count']} {many}")
    if tail:
        text += " — across " + " and ".join(tail)
    return text + "."
