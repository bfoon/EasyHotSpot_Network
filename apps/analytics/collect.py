"""Collecting traffic for the analytics pages.

Two sources, one shape (Aggregate → TrafficStat rows per minute):
* this box — every minute the agent's flow meter hands over what its customers sent and received, per device,
  internet address and port (agent/flows.py);
* MikroTik routers — the Traffic Flow collector (apps/mikrotik/services/netflow.py) passes on each router's minute.

Each minute keeps the top TOP entries of every kind and every country.  Hourly rows are made from the minutes
(rollup) and kept `keep_days`; minute rows are kept MINUTE_HOURS (totals TOTAL_HOURS, for the fine timelines).

Who and where, together (the Explorer's drill-down, queries.drill):
  cube     "who|device|country|service" — who is the voucher (or @member, ~trial, #router user, - nobody logged
           in) the device was on at that minute, from the active hotspot sessions;
  dev_rem  "device|internet address" — the deepest level: which addresses a device reached.
Both have many combinations: a minute keeps the biggest WIDE[kind] and sums the rest into one TAIL row, so totals
stay right whatever is cut.
"""
import datetime
import logging

from django.core.cache import cache
from django.db.models import Sum
from django.utils import timezone

from . import geo
from .models import AnalyticsSettings, TrafficStat

log = logging.getLogger("ehs.analytics")
TOP = 25
TOP_HOUR = 60
MINUTE_HOURS = 6
TOTAL_HOURS = 48
PROTO_NUM = {"tcp": 6, "udp": 17, "icmp": 1, "gre": 47, "esp": 50}
KINDS = ("total", "device", "remote", "service", "country", "proto", "dev_svc", "svc_cc",
         "in_total", "in_country", "in_addr", "in_port", "cube", "dev_rem")
ALL_KEPT = ("total", "country", "proto", "in_total", "in_country")      # never cut to the top N
WIDE = {"cube": (300, 800), "dev_rem": (120, 300)}                       # (per minute, per hour) — then one tail row
TAIL = {"cube": "*|*|*|*", "dev_rem": "*|*"}
NOBODY = "-"


def _part(v, n):
    return str(v or "").replace("|", "/")[:n]


def cube_key(who, device, cc, svc):
    return f"{_part(who, 24) or NOBODY}|{_part(device, 39)}|{_part(cc, 2) or '??'}|{_part(svc, 24)}"


def who_map(nas=None):
    """Device address → who it was logged in as right now: the voucher code, @member, ~trial or #user of the router.
    ``nas``: a MikroTik's id (its customers' sessions) — None for this box's own hotspot."""
    from apps.hotspot.models import Session
    q = Session.objects.filter(status="active")
    q = q.filter(nas_id=nas) if nas else q.filter(nas__isnull=True)
    out = {}
    for ip, code, user, trial, nas_user in q.values_list("ip", "voucher__code", "member__username", "trial",
                                                          "nas_user").order_by("started_at"):
        out[ip] = code or (f"@{user}" if user else "~trial" if trial else f"#{nas_user}" if nas_user else NOBODY)
    return out


def service(proto, port):
    from apps.mikrotik.services.netflow import service as name
    return name(proto if isinstance(proto, int) else PROTO_NUM.get(str(proto).lower(), str(proto).upper()), port)


class Aggregate:
    def __init__(self):
        self.c = {k: {} for k in KINDS}

    def add(self, kind, key, b, down=0, up=0, packets=0, flows=0):
        r = self.c[kind].setdefault(key, [0, 0, 0, 0, 0])
        r[0] += b
        r[1] += down
        r[2] += up
        r[3] += packets
        r[4] += flows

    def flow(self, direction, device, remote, proto, port, up, down, packets=0, flows=0, who=NOBODY):
        b = up + down
        if not b and not flows:
            return
        proto_name = str(proto).upper() if not isinstance(proto, int) else {6: "TCP", 17: "UDP", 1: "ICMP"}.get(proto, str(proto))
        if direction == "out":
            svc = service(proto, port)
            cc = geo.country(remote) if remote != "*" else ""
            row = (b, down, up, packets, flows)
            self.add("total", "all", *row)
            self.add("device", device, *row)
            if remote != "*":
                self.add("remote", remote, *row)
            self.add("service", svc, *row)
            self.add("country", cc or "??", *row)
            self.add("proto", proto_name, *row)
            self.add("dev_svc", f"{device}|{svc}", *row)
            self.add("svc_cc", f"{svc}|{cc or '??'}", *row)
            self.add("cube", cube_key(who, device, cc, svc), *row)
            if remote != "*":
                self.add("dev_rem", f"{_part(device, 39)}|{_part(remote, 45)}", *row)
        else:
            cc = geo.country(remote) if remote != "*" else ""
            row = (b, down, up, packets, flows)
            self.add("in_total", "all", *row)
            self.add("in_country", cc or "??", *row)
            if remote != "*":
                self.add("in_addr", remote, *row)
            self.add("in_port", f"{proto_name} {port}", *row)

    def rows(self, source, at, period="m", top=TOP):
        out = []
        for kind, items in self.c.items():
            ranked = sorted(items.items(), key=lambda kv: -kv[1][0])
            if kind in WIDE:
                ranked = fold(kind, ranked, WIDE[kind][0])
            elif kind not in ALL_KEPT:
                ranked = ranked[:top]
            for key, (b, d, u, p, n) in ranked:
                out.append(TrafficStat(source=source, period=period, at=at, kind=kind, key=str(key)[:96], bytes=b,
                                       down=d, up=u, packets=p, flows=n))
        return out


def fold(kind, ranked, keep):
    """[(key, [bytes, down, up, packets, flows])] biggest first → the first ``keep``, and the rest (with any tail row
    already there) summed into TAIL[kind]."""
    tail_key = TAIL[kind]
    tail = [0, 0, 0, 0, 0]
    head = []
    for key, v in ranked:
        if key == tail_key or len(head) >= keep:
            tail = [a + (b or 0) for a, b in zip(tail, v)]
        else:
            head.append((key, v))
    if any(tail):
        head.append((tail_key, tail))
    return head


def _minute(now=None):
    return (now or timezone.now()).replace(second=0, microsecond=0)


def enabled():
    try:
        from apps.core.modules import enabled_keys
        return "analytics" in enabled_keys()
    except Exception:
        return False


def store(source, agg, at=None):
    rows = agg.rows(source, _minute(at))
    if rows:
        TrafficStat.objects.bulk_create(rows, batch_size=500)
    return len(rows)


def collect_box(now=None):
    """Once a minute: the agent's numbers since the last call → this minute's rows for source "box"."""
    s = AnalyticsSettings.get()
    if not s.box_flows:
        return 0
    from agent import client as agent
    r = agent.call("flows_take", timeout=90) or {}
    agg = Aggregate()
    try:
        who = who_map()
    except Exception:                                   # never lose the minute because of the sessions
        who = {}
    for f in r.get("flows") or []:
        try:
            direction, device, remote, proto, port, up, down, packets, flows = f[:9]
            agg.flow(direction, device, remote, proto, int(port or 0), int(up), int(down), int(packets), int(flows),
                     who=who.get(device, NOBODY))
        except (TypeError, ValueError):
            continue
    cache.set("analytics:meter", {"events": r.get("events"), "connections": r.get("connections"),
                                   "at": timezone.now().isoformat()}, 600)
    return store("box", agg, now)


def from_router_minute(pk, minute_numbers, at=None):
    """The Traffic Flow collector's minute for one router (netflow.Minute) → rows for source "mt:<pk>".
    Routers' flows give bytes per device / address / service, not the direction."""
    s = AnalyticsSettings.get()
    if not s.routers:
        return 0
    m = minute_numbers
    agg = Aggregate()
    b, packets, flows = m.total
    agg.add("total", "all", b, packets=packets, flows=flows)
    for k, v in m.client.items():
        agg.add("device", k, v, packets=m.client_p.get(k, 0))
    countries = {}
    for k, v in m.remote.items():
        agg.add("remote", k, v)
        cc = geo.country(k) or "??"
        countries[cc] = countries.get(cc, 0) + v
    for cc, v in countries.items():
        agg.add("country", cc, v)
    for k, v in m.app.items():
        agg.add("service", k, v)
    combos = getattr(m, "combo", None) or {}
    if combos:                                          # who and where together (the Explorer's drill-down)
        try:
            who = who_map(nas=pk)
        except Exception:
            who = {}
        for (client, remote, svc), v in combos.items():
            cc = (geo.country(remote) or "??") if remote != "*" else "??"
            agg.add("cube", cube_key(who.get(client, NOBODY), client, cc, svc), v, flows=1)
            if remote != "*":
                agg.add("dev_rem", f"{_part(client, 39)}|{_part(remote, 45)}", v, flows=1)
    return store(f"mt:{pk}", agg, at)


# ---------------------------------------------------------------------- hourly history and tidying up
def rollup(now=None, force=False):
    """Hours whose minutes are all in → hourly rows (top TOP_HOUR per kind). Idempotent; cheap when done."""
    now = now or timezone.now()
    if not force and not cache.add("analytics:rollup", 1, 50):
        return 0
    current = now.replace(minute=0, second=0, microsecond=0)
    # look back as far as minutes are kept: after a pause (power cut, the worker down) the hours in between are
    # still made, from whatever minutes are left
    oldest = current - datetime.timedelta(hours=TOTAL_HOURS)
    made = 0
    hours = (TrafficStat.objects.filter(period="m", at__gte=oldest, at__lt=current)
             .dates("at", "day"))           # cheap existence check before the per-hour work
    if not hours:
        return 0
    h = oldest
    while h < current:
        nxt = h + datetime.timedelta(hours=1)
        for source in (TrafficStat.objects.filter(period="m", at__gte=h, at__lt=nxt).values_list("source", flat=True)
                       .distinct()):
            if TrafficStat.objects.filter(period="h", source=source, at=h).exists():
                continue
            rows = []
            q = (TrafficStat.objects.filter(period="m", source=source, at__gte=h, at__lt=nxt)
                 .values("kind", "key").annotate(b=Sum("bytes"), d=Sum("down"), u=Sum("up"), p=Sum("packets"), n=Sum("flows")))
            per_kind = {}
            for r in q:
                per_kind.setdefault(r["kind"], []).append(r)
            for kind, items in per_kind.items():
                items.sort(key=lambda r: -(r["b"] or 0))
                if kind in WIDE:
                    kept = fold(kind, [(r["key"], [r["b"], r["d"], r["u"], r["p"], r["n"]]) for r in items], WIDE[kind][1])
                    items = [{"key": k, "b": v[0], "d": v[1], "u": v[2], "p": v[3], "n": v[4]} for k, v in kept]
                elif kind not in ALL_KEPT:
                    items = items[:TOP_HOUR]
                rows += [TrafficStat(source=source, period="h", at=h, kind=kind, key=r["key"], bytes=r["b"] or 0,
                                     down=r["d"] or 0, up=r["u"] or 0, packets=r["p"] or 0, flows=r["n"] or 0)
                         for r in items]
            TrafficStat.objects.bulk_create(rows, batch_size=500)
            made += len(rows)
        h = nxt
    return made


def prune(now=None):
    now = now or timezone.now()
    keep = AnalyticsSettings.get().keep_days
    n = TrafficStat.objects.filter(period="m", at__lt=now - datetime.timedelta(hours=TOTAL_HOURS)).delete()[0]
    n += (TrafficStat.objects.filter(period="m", at__lt=now - datetime.timedelta(hours=MINUTE_HOURS))
          .exclude(kind__in=("total", "in_total")).delete()[0])
    n += TrafficStat.objects.filter(period="h", at__lt=now - datetime.timedelta(days=keep)).delete()[0]
    return n
