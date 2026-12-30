"""What each view shows: views (words.VIEWS) → data for static/js/ehs-explore.js. Every view of one page shares the same
time and steps, so one cursor and one Play button move them all."""
import datetime

from django.utils import timezone

from . import disk, load
from .words import METRICS

STEPS = 200


def _hour(d):
    return datetime.timedelta(hours=d)


def grid(since, until):
    """(old?, steps, seconds a step): single samples are kept two days, older ones are one an hour."""
    old = timezone.now() - since > _hour(47)
    sec = (until - since).total_seconds()
    return old, min(STEPS, max(2, round(sec / 3600))) if old else min(STEPS, max(20, round(sec / 60))), sec


def _sum(rows, since, n, sec, how="avg", shift=0):
    t0, tot, cnt = since.timestamp(), [0.0] * n, [0] * n
    for at, v in rows:
        i = int((at.timestamp() + shift - t0) / sec * n)
        if v is None or i < 0 or i > n:
            continue
        i = min(i, n - 1)
        tot[i] += float(v)
        cnt[i] += 1
    return [round(t, 2) if how == "sum" else round(t / c, 2) if c else None for t, c in zip(tot, cnt, strict=True)]


def metric(key, since, until):
    from apps.monitoring.models import MetricHourly, MetricSample
    old, n, sec = grid(since, until)
    if old:
        return _sum(MetricHourly.objects.filter(key=key, hour__gte=since - _hour(1), hour__lte=until).values_list("hour", "avg"), since, n, sec, shift=1800)
    return _sum(MetricSample.objects.filter(key=key, ts__gte=since, ts__lte=until).values_list("ts", "value").iterator(chunk_size=4000), since, n, sec)


def one(of, since, until):
    """[(name, unit, values)] of one thing: "cpu", "in" (every internet line), "router:<id>:cpu", "device:<id>", …"""
    from apps.network.models import WanLink
    old, n, sec = grid(since, until)
    if ":" in of:
        kind, pk, *k = of.split(":")
        k = k[0] if k else ""
        if kind == "router":
            from apps.mikrotik.models import MikroTik
            m = MikroTik.objects.filter(pk=pk).first()
            return [(m.name, "%" if k != "people" else "", metric(f"mt:{m.pk.hex[:8]}:{'hotspot_users' if k == 'people' else k}", since, until), {"cpu": "Processor", "mem": "Memory", "people": "Customers"}[k])] if m else []
        if kind == "device":
            from apps.devices.models import Device
            d = Device.objects.filter(pk=pk).first()
            return [(d.name, "ms", _sum(d.pings.filter(ts__gte=since, ts__lte=until).values_list("ts", "rtt").iterator(chunk_size=4000), since, n, sec), "Answer time")] if d else []
        w = WanLink.objects.filter(pk=pk).first()
        return [(w.name, METRICS[k][1], metric({"in": f"if:{w.iface}:rx", "out": f"if:{w.iface}:tx"}.get(k) or f"wan:{w.name}:{'rtt' if k == 'ping' else 'loss'}", since, until), METRICS[k][0])] if w else []
    name, unit, _w = METRICS[of]
    if of in ("in", "out", "ping", "loss"):
        return [(w.name, unit, metric(f"if:{w.iface}:{'rx' if of == 'in' else 'tx'}" if of in ("in", "out") else f"wan:{w.name}:{'rtt' if of == 'ping' else 'loss'}", since, until), name) for w in WanLink.objects.filter(enabled=True)[:6]]
    if of in ("sales", "vouchers"):
        from apps.billing.models import Sale
        from apps.core.models import ApplianceSettings
        return [(name, ApplianceSettings.get().currency if of == "sales" else "", _sum(Sale.objects.filter(created__gte=since, created__lte=until).values_list("created", "amount" if of == "sales" else "quantity"), since, _days(since, until), sec, "sum"), name)]
    if of == "alerts":
        from apps.monitoring.models import Alert
        return [(name, "", _sum(((t, 1) for t in Alert.objects.filter(created__gte=since, created__lte=until).values_list("created", flat=True)), since, _days(since, until), sec, "sum"), name)]
    return [(name, unit, metric({"people": "sessions"}.get(of, of), since, until), name)]


def _days(since, until):
    """Things that are counted get wide steps: a day each, or an hour for a day or two."""
    h = (until - since).total_seconds() / 3600
    return max(2, round(h / 24)) if h > 60 else max(2, min(48, round(h)))


# ------------------------------------------------------------------ the views
def v_lines(p, c):
    got = [x for of in p["of"] for x in one(of, c["since"], c["until"])]
    kinds, names = list(dict.fromkeys(x[3] for x in got)), list(dict.fromkeys(x[0] for x in got))
    count = p["of"][0] in ("sales", "vouchers", "alerts")
    if len(names) == 1 and len(kinds) > 1:                 # several numbers of one thing: the lines are called after the numbers
        got = [(x[3], *x[1:]) for x in got]
    title = ", ".join(kinds[:3]) + (f", {names[0]}" if len(names) == 1 and names[0] not in kinds else "")
    return {"type": "bars" if count else "lines", "title": title or "Nothing measured", "unit": got[0][1] if got else "", "series": [{"name": x[0], "v": x[2]} for x in got[:6]]}


def v_race(p, c):
    r = load.race(c["since"], c["until"], what=p["what"])
    return {"type": "race", "title": "Who used the " + ("processor" if p["what"] == "cpu" else "memory"), "unit": "%" if p["what"] == "cpu" else "MB", **r,
            "note": "" if any(x is not None for x in r["cpu"]) else "The box began to write this down with this version. Come back in a few minutes."}


def v_who(p, c):
    m, exact = load.at(c["at"] or c["until"])
    if m is None:
        return {"type": "text", "title": "Who used it then", "text": "Nothing was written down for that moment. The box keeps every half minute for two days, and one line for each hour after that."}
    t = timezone.localtime(m.ts if exact else m.hour)
    col = 1 if p["what"] == "cpu" else 2
    rows = sorted(m.top, key=lambda r: -r[col])[:8]
    return {"type": "rank", "title": f"At {t:%H:%M:%S on %d %b}" if exact else f"The hour from {t:%H:%M on %d %b}", "total": f"Processor {m.cpu:.0f}%" + (f", memory {m.mem:.0f}%" if exact else ""),
            "rows": [[load.label(r[0])[0], r[col], f"{r[1]:.0f}%" if col == 1 else load.gb(r[2]), load.label(r[0])[1]] for r in rows if r[col] > 0], "max": 100 if col == 1 else 0}


def v_data(p, c):
    """Which codes and members moved the most, over the sessions that touch this time."""
    from django.db.models import Count, F, Q, Sum

    from apps.hotspot.models import Session
    q = Session.objects.filter(started_at__lte=c["until"]).filter(Q(ended_at__isnull=True) | Q(ended_at__gte=c["since"])).order_by()
    rows = []
    for x in q.values("voucher__code", "member__username", "trial", "nas_user").annotate(b=Sum(F("bytes_up") + F("bytes_down")), n=Count("pk")).order_by("-b")[:10]:
        name = x["voucher__code"] or x["member__username"] or ("Free trials" if x["trial"] else x["nas_user"] or "Someone")
        rows.append([name, x["b"] or 0, f"{disk.size(x['b'])}, {x['n']} session{'' if x['n'] == 1 else 's'}", "/hotspot/sessions/"])
    return {"type": "rank", "title": "Who used the most data", "total": "Whole sessions that touch this time", "rows": [x for x in rows if x[1]], "max": 0}


def v_busy(p, c):
    rows = load.busiest(c["since"], c["until"])
    return {"type": "table", "title": "The busiest moments", "head": ["When", "Processor", "Most of it"], "empty": "The processor never went over 60% in this time.",
            "rows": [[{"t": at.timestamp(), "text": timezone.localtime(at).strftime("%d %b, %H:%M")}, f"{cpu:.0f}%", {"text": f"{name}, {pct:.0f}%", "url": url}] for at, cpu, name, pct, url in rows]}


def v_heat(p, c):
    """The usual week: each hour of each day, the average of the last eight."""
    from apps.monitoring.models import MetricHourly
    from apps.network.models import WanLink
    name, unit, _w = METRICS[p["of"]]
    keys = {"people": ["sessions"], "in": [f"if:{w.iface}:rx" for w in WanLink.objects.all()], "out": [f"if:{w.iface}:tx" for w in WanLink.objects.all()], "ping": [f"wan:{w.name}:rtt" for w in WanLink.objects.all()]}.get(p["of"], [p["of"]])
    tot, hours = {}, {}
    for h, v in MetricHourly.objects.filter(key__in=keys, hour__gte=timezone.now() - datetime.timedelta(days=56)).values_list("hour", "avg"):
        t = timezone.localtime(h)
        k = (t.weekday(), t.hour)
        tot[k] = tot.get(k, 0) + v
        hours.setdefault(k, set()).add(h)
    div = len(keys) if p["of"] == "ping" else 1
    v = [[round(tot[(d, h)] / len(hours[(d, h)]) / div, 1) if (d, h) in tot else None for h in range(24)] for d in range(7)]
    return {"type": "heat", "title": f"{name}: the usual week", "unit": unit, "v": v}


def _downs(events, since, until, now_down):
    """[[from, to]] in seconds, from (time, up?) in order."""
    out, start = [], None
    for at, up in events:
        if not up and start is None:
            start = max(at, since)
        elif up and start is not None:
            if at > since:
                out.append([round(start.timestamp()), round(min(at, until).timestamp())])
            start = None
    if start is not None and now_down:
        out.append([round(start.timestamp()), round(until.timestamp())])
    return [x for x in out if x[1] > x[0]]


def device_downs(since, until):
    """{device id: [[from, to]…]} from the device log."""
    from apps.devices.models import Device, DeviceEvent
    ev = {}
    for pk, at, kind in DeviceEvent.objects.filter(kind__in=("up", "down"), created__gte=since - datetime.timedelta(days=14), created__lte=until).order_by("created").values_list("device_id", "created", "kind"):
        ev.setdefault(pk, []).append((at, kind == "up"))
    down = set(Device.objects.filter(status="down").values_list("pk", flat=True))
    return {pk: _downs(e, since, until, pk in down) for pk, e in ev.items()}


def v_nodes(p, c):
    """The box, its internet lines, networks, routers and devices, and when each was down."""
    from apps.core.modules import is_enabled
    from apps.monitoring.models import WanEvent
    from apps.network.models import Network, WanLink
    since, until = c["since"], c["until"]
    N, E = [{"id": "box", "name": "This box", "kind": "box", "url": "/", "up": True, "down": [], "v": metric("cpu", since, until), "unit": "%", "of": "processor"}], []
    for w in WanLink.objects.filter(enabled=True):
        e = [(at, s == "up") for at, s in WanEvent.objects.filter(wan=w.name, at__gte=since - datetime.timedelta(days=30), at__lte=until).order_by("at").values_list("at", "state")]
        N.append({"id": f"w{w.pk}", "name": w.name, "kind": "line", "url": "/network/wans/", "up": w.is_up, "down": _downs(e, since, until, not w.is_up), "v": metric(f"if:{w.iface}:rx", since, until), "unit": "bps", "of": "coming in", "look": f"line:{w.pk}"})
        E.append([f"w{w.pk}", "box", "in"])
    nets = {}
    for x in Network.objects.all():
        N.append({"id": f"n{x.pk}", "name": x.name, "kind": "net", "url": "/network/networks/", "up": True, "down": [], "v": metric(f"if:{x.iface}:tx", since, until), "unit": "bps", "of": "going to it"})
        nets[f"n{x.pk}"] = x.cidr
        E.append(["box", f"n{x.pk}", ""])
    import ipaddress

    def home(ip):
        for nid, cidr in nets.items():
            try:
                if ip and ipaddress.ip_address(str(ip)) in ipaddress.ip_network(cidr, strict=False):
                    return nid
            except ValueError:
                continue
        return "box"
    dev = {}
    if is_enabled("devices"):
        from apps.devices.models import Device, Link
        downs = device_downs(since, until)
        ds = list(Device.objects.exclude(kind__in=("client", "gateway"))[:220])
        dev = {d.ip: f"d{d.pk}" for d in ds if d.ip}
        gone = set(Device.objects.filter(kind="gateway").values_list("pk", flat=True))
        have = {d.pk for d in ds}
        for d in ds:
            N.append({"id": f"d{d.pk}", "name": d.name, "kind": d.kind, "url": f"/devices/{d.pk}/view/", "up": d.status != "down", "down": downs.get(d.pk, []), "say": " ".join(x for x in (d.ip or "", d.vendor, d.model) if x), "look": f"device:{d.pk}", "n": d.clients_now})
            E.append([f"d{d.parent_id}" if d.parent_id in have else "box" if d.parent_id in gone else home(d.ip), f"d{d.pk}", d.uplink_kind])
        E += [[f"d{x.a_id}", f"d{x.b_id}", "extra"] for x in Link.objects.all() if x.a_id in have and x.b_id in have]
    if is_enabled("mikrotik"):
        from apps.mikrotik.models import MikroTik
        for m in MikroTik.objects.filter(enabled=True):
            more = {"v": metric(f"mt:{m.pk.hex[:8]}:hotspot_users", since, until), "unit": "", "of": "customers", "look": f"router:{m.pk}", "url": f"/mikrotik/{m.pk}/", "kind": "mikrotik", "say": f"{m.host} {m.board} {m.version}".strip(), "n": m.hotspot_users}
            twin = next((x for x in N if x["id"] == dev.get(str(m.host))), None)
            if twin:                                       # the same router is in the device list too: one point
                twin.update(more)
            else:
                N.append({"id": f"m{m.pk}", "name": m.name, "up": m.status == "online", "down": [], **more})
                E.append([home(m.host), f"m{m.pk}", ""])
    seen = {n["id"] for n in N}
    return {"type": "nodes", "title": "The network", "nodes": N, "edges": [e for e in E if e[0] in seen and e[1] in seen and e[0] != e[1]]}


def v_map(p, c):
    from apps.core.modules import is_enabled
    if not is_enabled("devices"):
        return {"type": "text", "title": "Map", "text": "Devices & topology is switched off."}
    from apps.devices.models import Device
    downs, P, no = device_downs(c["since"], c["until"]), [], 0
    for d in Device.objects.exclude(kind="client").select_related("site"):
        lat, lng = d.latitude or (d.site.latitude if d.site_id else None), d.longitude or (d.site.longitude if d.site_id else None)
        if lat is None or lng is None:
            no += 1
            continue
        P.append({"id": str(d.pk), "name": d.name, "kind": d.get_kind_display(), "lat": lat, "lng": lng, "up": d.status != "down", "down": downs.get(d.pk, []), "ip": d.ip or "", "url": f"/devices/{d.pk}/view/", "parent": str(d.parent_id or "")})
    if not P:
        return {"type": "text", "title": "Map", "text": "No device has a place on the map yet. Give them one on the site map.", "links": [["Open the site map", "/devices/map/"]]}
    return {"type": "map", "title": "Where your devices are", "points": P, "note": f"{no} without a place" if no else "", "links": [["Site map", "/devices/map/"]]}


def v_files(p, c):
    order = {"big": "largest", "old": "oldest", "opened": "last opened"}.get(p["order"], "newest")
    if p["in"] == "system":
        if c["role"] not in ("superadmin", "admin"):
            return {"type": "text", "title": "Files of the system", "text": "Only an administrator can look there."}
        rows, whole = disk.system(p["words"], p["order"])
        return {"type": "files", "title": f"On the box's disk, {order} first" + (f": {p['words']}" if p["words"] else ""), "rows": rows, "note": ("" if whole else "The disk is large: I looked for seven seconds. ") + "I tell you about them; I don't open files of the system."}
    from apps.core.modules import is_enabled
    if not is_enabled("files"):
        return {"type": "text", "title": "The file server is switched off", "text": "Photos, documents and videos of people live in the file server. Switch it on, and I can show them here.", "links": [["Modules", "/system/modules/"]]}
    since = c["since"] if c["dated"] else None
    rows = disk.stored(c["user"], p["words"], p["order"], p["kind"], since=since)
    if rows is None:
        return {"type": "text", "title": "Files", "text": "Your account does not use the file server."}
    return {"type": "files", "title": f"In the file server, {order} first" + (f": {p['words']}" if p["words"] else ""), "rows": rows, "note": ""}


def v_kinds(p, c):
    k = disk.by_kind(c["user"])
    return {"type": "rank", "title": "Your files by kind", "total": f"{sum(x[2] for x in k):,} files, {disk.size(sum(x[1] for x in k))}", "rows": [[n, b, f"{disk.size(b)} in {f:,}", "/files/"] for n, b, f in k], "max": 0}


def v_space(p, c):
    if c["role"] not in ("superadmin", "admin"):
        return {"type": "text", "title": "Disk", "text": "Only an administrator can look there."}
    s = disk.space(c["user"])
    return {"type": "space", "title": "What fills the disk", "total": f"{disk.size(s['used'])} of {disk.size(s['total'])} used, {disk.size(s['free'])} free", "rows": [{**g, "parts": [[n, z, disk.size(z)] for n, z in g["parts"]]} for g in s["rows"]], "links": [["Clean up", "/system/cleanup/"]]}


def v_deep(p, c):
    return {"type": "deep", "title": "A deep look", "of": p["of"]}


def ticks(since, until, most=120):
    """What happened, for the marks on the time line."""
    from apps.monitoring.models import Alert
    seen, out = {}, []
    for t, lv, title in Alert.objects.filter(created__gte=since, created__lte=until, level__in=("warning", "critical")).order_by("created").values_list("created", "level", "title")[:600]:
        if seen.get(title, 0) < 12:
            seen[title] = seen.get(title, 0) + 1
            out.append([round(t.timestamp()), lv, title])
    return out[:most]


def draw(panels, c):
    out = []
    for p in panels:
        try:
            d = globals()["v_" + p["view"]](p, c)
        except Exception:                                  # noqa: BLE001 — one view that fails leaves the others
            load.log.exception("explore: %s", p)
            d = {"type": "text", "title": "This one did not work", "text": "Something went wrong while I drew it. It is in the error log."}
        out.append({**d, "spec": p})
    return out
