"""A deep look at one thing: the box, a MikroTik, a device, a TP-Link, an internet line, the TapTap connection.

It only looks. It compares now with what is usual for that thing, runs the doctor of a router without letting it repair,
and puts the reasons first, each with the page where it is solved. Runs in the background worker; the page shows each
step as it is done."""
import datetime
import statistics

from django.utils import timezone

from apps.buddy.brain import ago, join, n1

from . import disk, load
from .models import Analysis
from .views_data import _downs, metric

DAY = datetime.timedelta(days=1)
COST = {"bad": 18, "warn": 6}


class Look:
    def __init__(self, a):
        self.a, self.findings, self.facts, self.charts, self.now = a, [], [], [], timezone.now()

    def say(self, level, title, detail="", url="", label="Open"):
        """level: bad · warn · info · good"""
        self.findings.append({"level": level, "title": title[:200], "detail": str(detail)[:900], "url": url, "label": label})

    def fact(self, k, v):
        if v not in (None, ""):
            self.facts.append([k, str(v)])

    def chart(self, **spec):
        self.charts.append(spec)

    def step(self, text, fn):
        """One thing to look at; the page shows it while it runs."""
        self.a.steps.append([text, "now"])
        self.a.save(update_fields=["steps", "updated"])
        n = len(self.findings)
        try:
            skipped = fn(self) is False
        except Exception as e:                             # noqa: BLE001 — one look that fails leaves the others
            load.log.info("deep look: %s: %s", text, e)
            from apps.mikrotik.services.routeros import router_message
            self.say("info", f"{text}: I could not finish this", router_message(e) if self.a.kind == "router" else type(e).__name__)
            skipped = True
        new = {f["level"] for f in self.findings[n:]}
        self.a.steps[-1][1] = "skip" if skipped else "bad" if "bad" in new else "warn" if "warn" in new else "ok"
        self.a.save(update_fields=["steps", "updated"])


# ------------------------------------------------------------------ what is usual
def usual(key, now, hours=1):
    """(now, usual at this hour of the day, spread) of a measurement, or None when it is too young to know."""
    from apps.monitoring.models import MetricHourly, MetricSample
    cur = list(MetricSample.objects.filter(key=key, ts__gte=now - datetime.timedelta(hours=hours)).values_list("value", flat=True))
    h = timezone.localtime(now).hour
    past = [v for t, v in MetricHourly.objects.filter(key=key, hour__gte=now - 28 * DAY, hour__lt=now - datetime.timedelta(hours=2)).values_list("hour", "avg") if abs(timezone.localtime(t).hour - h) in (0, 1, 23)]
    if not cur or len(past) < 8:
        return None
    return statistics.fmean(cur), statistics.median(past), max(2.0, statistics.pstdev(past))


def unusual(x, key, name, unit, url, more=1.6, floor=0):
    u = usual(key, x.now)
    if not u:
        return
    cur, mid, sd = u
    x.fact(f"{name} this hour", f"{cur:,.0f}{unit} (usual at this time: {mid:,.0f}{unit})")
    if cur > floor and cur > mid + 3 * sd and cur > mid * more:
        x.say("warn", f"{name} is much higher than usual: {cur:,.0f}{unit}", f"At this time of day it is usually {mid:,.0f}{unit}.", url)


def days_left(now, limit=95):
    """When the disk is full, if it goes on like the last two weeks: (days or None, % a day)."""
    from apps.monitoring.models import MetricHourly
    p = [((t - now).total_seconds() / 86400, v) for t, v in MetricHourly.objects.filter(key="disk", hour__gte=now - 14 * DAY).values_list("hour", "avg")]
    if len(p) < 48 or p and max(x for x, _ in p) - min(x for x, _ in p) < 3:
        return None, None
    mx, my = statistics.fmean(x for x, _ in p), statistics.fmean(y for _, y in p)
    slope = sum((x - mx) * (y - my) for x, y in p) / max(1e-9, sum((x - mx) ** 2 for x, _ in p))
    cur = max(p)[1]
    return ((limit - cur) / slope if slope > .02 and cur < limit else None), slope


def dur(sec):
    return f"{sec:.0f} seconds" if sec < 90 else f"{sec / 60:.0f} minutes" if sec < 5400 else f"{sec / 3600:.1f} hours" if sec < 172800 else f"{sec / 86400:.1f} days"


# ------------------------------------------------------------------ the box
def b_cpu(x):
    now = x.now
    r = load.race(now - DAY, now, steps=96)
    v = [c for c in r["cpu"] if c is not None]
    if v:
        x.fact("Processor, last 24 hours", f"{statistics.fmean(v):.0f}% on average, {max(v):.0f}% at the busiest quarter of an hour")
        tops = [(k, statistics.fmean([c or 0 for c in r["v"][k]])) for k in r["v"]]
        tops = sorted(tops, key=lambda t: -t[1])[:3]
        x.fact("It worked most for", join([f"{r['names'][k]} ({p:.0f}%)" for k, p in tops if p >= .5]) if tops else "")
        if statistics.fmean(v) > 75:
            x.say("bad", f"The processor was busy all day: {statistics.fmean(v):.0f}% on average", f"Most of it: {r['names'][tops[0][0]]}." if tops else "", r["urls"].get(tops[0][0], "") if tops else "")
    unusual(x, "cpu", "Processor", "%", "/system/resources/", floor=40)
    busy = load.busiest(now - 2 * DAY, now, 5)
    hot = [b for b in busy if b[1] >= load.BUSY]
    if hot:
        who = {}
        for _t, _c, name, _p, url in hot:
            who[name] = url
        x.say("warn", f"The processor went over {load.BUSY}% {len(hot)} times in two days", "Each time it was: " + join(list(who)) + f". The highest was {hot[0][1]:.0f}% on {timezone.localtime(hot[0][0]):%d %b at %H:%M}.", next((u for u in who.values() if u), "/system/resources/"))
        _together(x, hot)
    x.chart(view="race", what="cpu")
    x.chart(view="lines", of=["cpu", "mem"])


def _together(x, hot):
    """Alerts that came within three minutes of a busy moment: perhaps one is the reason for the other."""
    from apps.monitoring.models import Alert
    w, hit = datetime.timedelta(minutes=3), {}
    for t, *_ in hot:
        for title in set(Alert.objects.filter(created__gte=t - w, created__lte=t + w).exclude(level="info").values_list("title", flat=True)[:10]):
            hit[title] = hit.get(title, 0) + 1
    for title, n in sorted(hit.items(), key=lambda h: -h[1])[:2]:
        if n >= 2:
            x.say("info", f"“{title}” came {n} times together with a busy processor", "That may be a coincidence, or the busy processor is the reason for it.", "/monitoring/")


def b_mem(x):
    import psutil
    m, s = psutil.virtual_memory(), psutil.swap_memory()
    x.fact("Memory", f"{m.percent:.0f}% of {m.total / 2 ** 30:.1f} GB in use" + (f", {s.used / 2 ** 30:.1f} GB swapped to disk" if s.used > 3e8 else ""))
    rows = sorted(load.now()["rows"], key=lambda r: -r[2])[:3]
    if rows:
        x.fact("The most memory", join([f"{load.label(r[0])[0]} ({load.gb(r[2])})" for r in rows]))
    if m.percent >= 90:
        x.say("bad", f"The memory is {m.percent:.0f}% full", f"The most: {load.label(rows[0][0])[0]}, {load.gb(rows[0][2])}." if rows else "", "/system/resources/")
    elif s.total and s.used / s.total > .5:
        x.say("warn", "More than half of the swap space is used", "The box ran short of memory at some time. That makes everything slower.", "/system/resources/")


def b_disk(x):
    import shutil
    d = shutil.disk_usage("/")
    pct = 100 * d.used / d.total
    left, slope = days_left(x.now)
    x.fact("Disk", f"{pct:.0f}% of {disk.size(d.total)} used, {disk.size(d.free)} free" + (f", {slope:+.1f}% a day" if slope is not None else ""))
    if pct >= 90:
        x.say("bad", f"The disk is {pct:.0f}% full", "The database stops when it is full.", "/system/cleanup/", "Clean up")
    if left is not None and left < 45:
        x.say("bad" if left < 7 else "warn", f"The disk will be full in about {max(1, left):.0f} days", f"It fills by {slope:.1f}% a day, going by the last two weeks.", "/system/cleanup/", "Clean up")
    x.chart(view="lines", of=["disk"])


def b_health(x):
    from apps.core import health
    r = health.report(history=False)
    v = r.get("verdict") or {}
    week = x.now.timestamp() - 7 * 86400
    ev = {}
    for e in r.get("events", []):
        if e.get("at", 0) > week and e.get("severity") in ("critical", "warning"):
            k = ev.setdefault(e.get("title", "?"), [e, 0])
            k[1] += e.get("count") or 1
    if v.get("level") == "critical" and not ev:
        x.say("bad", v.get("title", ""), v.get("text", ""), "/system/health/")
    for title, (e, n) in sorted(ev.items(), key=lambda t: (t[1][0].get("severity") != "critical", -t[1][1]))[:6]:
        x.say("bad" if e["severity"] == "critical" else "warn", title + (f" ({n} times this week)" if n > 1 else ""), e.get("advice", ""), "/system/health/")
    off = [c for c in (r.get("checks") or []) + (r.get("app") or []) if c.get("ok") is False]
    if off:
        x.say("warn", f"{n1(len(off), 'protection')} against sleep and freezes {'is' if len(off) == 1 else 'are'} not set", join([c.get("title", "") for c in off[:8]]) + ".", "/system/health/", "Set them")


def b_lines(x):
    from apps.network.models import WanLink
    ws = list(WanLink.objects.filter(enabled=True))
    for w in ws:
        _line(x, w, 7)
    if not ws:
        return False


def _line(x, w, days):
    from apps.monitoring.models import WanEvent
    since = x.now - days * DAY
    ev = [(at, s == "up") for at, s in WanEvent.objects.filter(wan=w.name, at__gte=since - 30 * DAY).order_by("at").values_list("at", "state")]
    gone = _downs(ev, since, x.now, not w.is_up)
    lost = sum(b - a for a, b in gone)
    x.fact(f"Line {w.name}, {days} days", f"up {100 - 100 * lost / (days * 86400):.2f}% of the time" + (f", down {n1(len(gone), 'time')} for {dur(lost)} together" if gone else ", never down"))
    if not w.is_up:
        x.say("bad", f"The internet line {w.name} is down now", "", "/network/wans/")
    if len(gone) >= 3:
        hours = [timezone.localtime(datetime.datetime.fromtimestamp(a, tz=datetime.timezone.utc)).hour for a, _ in gone]
        often = max(set(hours), key=hours.count)
        x.say("warn", f"{w.name} went down {len(gone)} times in {days} days", f"{dur(lost)} together." + (f" {hours.count(often)} times between {often}:00 and {(often + 1) % 24}:00: ask the provider what they do then." if hours.count(often) >= 3 else ""), "/network/wans/")


def b_alerts(x):
    from django.db.models import Count
    from apps.monitoring.models import Alert
    q = Alert.objects.filter(created__gte=x.now - 7 * DAY).exclude(level="info").order_by()
    rows = list(q.values("title", "level").annotate(n=Count("id")).order_by("-n")[:4])
    x.fact("Warnings this week", sum(q.values("title").annotate(n=Count("id")).values_list("n", flat=True)))
    for r in rows:
        if r["n"] >= 4:
            last = Alert.objects.filter(title=r["title"]).first()
            x.say("bad" if r["level"] == "critical" else "warn", f"Again and again: “{r['title']}”, {r['n']} times this week", f"{last.message[:300]} The last one came {ago(last.created)}.".strip(), "/monitoring/")


def b_things(x):
    from apps.core.modules import is_enabled
    if is_enabled("devices"):
        from apps.devices.models import Device
        d = list(Device.objects.filter(monitor=True, status="down").order_by("down_since")[:20])
        x.fact("Devices watched", f"{Device.objects.filter(monitor=True).count()}, {len(d)} not answering")
        if d:
            x.say("warn", f"{n1(len(d), 'device does', 'devices do')} not answer", join([f"{e.name}" + (f" (since {ago(e.down_since)})" if e.down_since else "") for e in d[:6]]) + ".", "/devices/")
    if is_enabled("mikrotik"):
        from apps.mikrotik.models import MikroTik
        for m in MikroTik.objects.filter(enabled=True).exclude(status="online"):
            x.say("bad", f"The router {m.name} is {m.status}", m.error, f"/mikrotik/{m.pk}/")


def b_care(x):
    from apps.core.modules import is_enabled
    if is_enabled("backup"):
        from apps.backup.models import BackupFile
        b = BackupFile.objects.order_by("-created").first()
        x.fact("Last settings backup", ago(b.created) if b else "none")
        if not b or x.now - b.created > 14 * DAY:
            x.say("warn", "There is no fresh backup of the settings", "The last one is over two weeks old." if b else "There is none at all.", "/backup/", "Make one")
    if is_enabled("security"):
        from apps.security.models import Incident, SecuritySettings
        n = Incident.objects.filter(status__in=("open", "investigating")).count()
        x.fact("Security score", f"{SecuritySettings.get().posture_score} of 100")
        if n:
            x.say("warn", f"{n1(n, 'security incident is', 'security incidents are')} open", "", "/security/incidents/")


# ------------------------------------------------------------------ a MikroTik
def _mt(a):
    from apps.mikrotik.models import MikroTik
    return MikroTik.objects.get(pk=a.ref)


def r_reach(x):
    m = _mt(x.a)
    x.fact("Router", f"{m.board or 'MikroTik'}, RouterOS {m.version or '?'}")
    x.fact("Address", m.host)
    x.fact("Running for", m.uptime)
    x.fact("Last answer", ago(m.last_seen) if m.last_seen else "never")
    if m.status != "online":
        x.say("bad", f"The box cannot talk to {m.name}", m.error, f"/mikrotik/{m.pk}/")
    if m.uptime and m.status == "online" and not any(c in m.uptime for c in "wd"):
        x.say("info", f"{m.name} started again less than a day ago", f"It runs for {m.uptime}. If nobody restarted it, look at its power.", f"/mikrotik/{m.pk}/")


def r_load(x):
    m = _mt(x.a)
    key = f"mt:{m.pk.hex[:8]}"
    x.fact("Processor and memory now", f"{m.cpu}%, {m.mem}%")
    v = [c for c in metric(key + ":cpu", x.now - DAY, x.now) if c is not None]
    if v:
        x.fact("Processor, last 24 hours", f"{statistics.fmean(v):.0f}% on average, {max(v):.0f}% at most")
        if statistics.fmean(v) > 70:
            x.say("bad", f"The router's processor was at {statistics.fmean(v):.0f}% on average", "Customers feel that as slow pages. Many queues, firewall rules without FastTrack, or an attack do this.", f"/mikrotik/{m.pk}/traffic/")
        elif max(v) > 90:
            x.say("warn", f"The router's processor reached {max(v):.0f}%", "Short moments are normal. If customers complain at the same time, look at the traffic then.", f"/mikrotik/{m.pk}/traffic/")
    unusual(x, key + ":cpu", "Its processor", "%", f"/mikrotik/{m.pk}/", floor=35)
    if m.mem >= 90:
        x.say("warn", f"The router's memory is {m.mem}% full", "", f"/mikrotik/{m.pk}/")
    if m.temperature:
        x.fact("Temperature", f"{m.temperature:.0f} °C")
        if m.temperature >= 75:
            x.say("warn", f"The router is hot: {m.temperature:.0f} °C", "Give it air.", f"/mikrotik/{m.pk}/")
    x.chart(view="lines", of=[f"router:{m.pk}:cpu", f"router:{m.pk}:mem"])


def r_doctor(x):
    m = _mt(x.a)
    if m.status != "online":
        return False
    from apps.mikrotik.services import router_doctor
    rep = router_doctor.examine(m, policy="none")          # it only looks: repairing is a button on the router's page
    n = 0
    for f in rep["findings"]:
        if f["level"] in ("fail", "warn"):
            n += 1
            x.say("bad" if f["level"] == "fail" else "warn", f["title"], " ".join(t for t in (f.get("detail"), f.get("howto")) if t), f"/mikrotik/{m.pk}/doctor/", "Repair it" if f.get("fixable") else "Router doctor")
    x.fact("Router doctor", f"{len(rep['findings'])} tests, {n} to look at")


def r_ports(x):
    m = _mt(x.a)
    if m.status != "online":
        return False
    from apps.mikrotik.services import netmon
    s = netmon.snapshot(m)
    up = [i for i in s["interfaces"] if i["running"]]
    x.fact("Ports in use", f"{len(up)} of {len(s['interfaces'])}")
    busy = sorted(up, key=lambda i: -(i["rx_bps"] + i["tx_bps"]))[:3]
    x.fact("Busiest now", join([f"{i['name']} ({(i['rx_bps'] + i['tx_bps']) / 1e6:.1f} Mbit/s)" for i in busy if i["rx_bps"] + i["tx_bps"] > 1e5]) if busy else "")
    for i in s["interfaces"]:
        if i["errors"] > 1000:
            x.say("warn", f"Port {i['name']} counted {i['errors']:,} broken packets", "Usually the cable or its plug. Change the cable first.", f"/mikrotik/{m.pk}/network/")
        if i["link_downs"] >= 20:
            x.say("warn", f"Port {i['name']} lost its connection {i['link_downs']} times since the router started", "A loose plug, a bad cable, or the thing at the other end restarts.", f"/mikrotik/{m.pk}/network/")


def r_people(x):
    from django.db.models import Count
    from apps.mikrotik.models import RadiusEvent
    m = _mt(x.a)
    x.fact("Customers now", m.hotspot_users)
    q = dict(RadiusEvent.objects.filter(router=m, kind="auth", created__gte=x.now - DAY).order_by().values_list("ok").annotate(n=Count("id")))
    good, bad = q.get(True, 0), q.get(False, 0)
    if good + bad:
        x.fact("Logins, last 24 hours", f"{good} let in, {bad} refused")
        if bad > 10 and bad > good:
            why = RadiusEvent.objects.filter(router=m, kind="auth", ok=False, created__gte=x.now - DAY).exclude(detail="").order_by().values_list("detail").annotate(n=Count("id")).order_by("-n").first()
            x.say("warn", f"More logins are refused than let in ({bad} of {good + bad})", f"The most common reason: {why[0]}." if why else "", "/mikrotik/log/")
    x.chart(view="lines", of=[f"router:{m.pk}:people"])


def r_security(x):
    m = _mt(x.a)
    s = m.security or {}
    if not s.get("findings") and not s.get("score"):
        x.say("info", "No security check of this router yet", "", f"/mikrotik/{m.pk}/security/", "Check it")
        return None
    x.fact("Security", f"{s.get('score')} of 100, grade {s.get('grade')}")
    c = s.get("counts") or {}
    n = c.get("critical", 0) + c.get("high", 0)
    if n:
        x.say("bad" if c.get("critical") else "warn", f"{n1(n, 'serious gap', 'serious gaps')} in its security", join([f["title"] for f in s["findings"] if f.get("level") in ("critical", "high")][:3]) + ".", f"/mikrotik/{m.pk}/security/")


def r_changes(x):
    from apps.mikrotik.models import RouterChange
    from apps.monitoring.models import Alert
    m = _mt(x.a)
    n = Alert.objects.filter(source="mikrotik", title__startswith=m.name, title__contains="configuration changed", created__gte=x.now - DAY).count()
    x.fact("Changes from the box, 7 days", RouterChange.objects.filter(router=m, created__gte=x.now - 7 * DAY).count())
    if n >= 6:
        x.say("info", f"Its configuration changed {n} times in 24 hours", "Vouchers that are added to the router count as changes. If nobody works on the router, look at what changes.", f"/mikrotik/{m.pk}/versions/", "See the versions")


def t_link(x):
    from apps.core.modules import is_enabled
    if not is_enabled("taptap"):
        return False
    from apps.taptap.models import FleetCheckin, TapTapHandoff, TapTapLink
    k, c = TapTapLink.get(), FleetCheckin.get()
    if not k.enabled:
        x.say("info", "The TapTap connection is switched off", "", "/taptap/")
        return None
    x.fact("TapTap knows it as", k.router_name)
    x.fact("Last talk with TapTap", ago(k.last_poll_at) if k.last_poll_at else "never")
    x.fact("Commands from TapTap", f"{k.commands_seen:,}")
    late = not k.last_poll_at or x.now - k.last_poll_at > datetime.timedelta(minutes=10)
    if late or not k.last_poll_ok:
        x.say("bad", "TapTap is not reached", k.last_error or "No talk for more than ten minutes.", "/taptap/")
    if c.enabled and c.last_at and not c.last_ok:
        x.say("warn", "The check-in with TapTap failed", c.last_error, "/taptap/")
    if abs(c.clock_offset) > 60:
        x.say("warn", f"The clocks of the box and TapTap differ by {dur(abs(c.clock_offset))}", "Vouchers then end at the wrong time.", "/taptap/")
    n = TapTapHandoff.objects.filter(created__gte=x.now - 7 * DAY, status__in=("failed", "refused")).count()
    if n:
        x.say("warn", f"{n1(n, 'command', 'commands')} from TapTap did not work this week", "", "/taptap/")
    return None


# ------------------------------------------------------------------ a device
def _dev(a):
    from apps.devices.models import Device
    return Device.objects.select_related("site", "parent").get(pk=a.ref)


def d_now(x):
    d = _dev(x.a)
    x.fact("What it is", " ".join(t for t in (d.get_kind_display(), d.vendor, d.model) if t))
    x.fact("Address", d.ip)
    x.fact("Place", d.site.name if d.site_id else "")
    x.fact("Hangs on", d.parent.name if d.parent_id else "")
    x.fact("Firmware", d.firmware)
    if d.status == "down":
        x.say("bad", f"{d.name} does not answer", (f"Since {ago(d.down_since)}. " if d.down_since else "") + (f"{d.parent.name}, where it hangs, is down too: begin there." if d.parent_id and d.parent.status == "down" else ""), f"/devices/{d.pk}/view/")
    kids = list(d.children.filter(status="down").values_list("name", flat=True)[:6])
    if kids and d.status != "down":
        x.say("warn", f"{n1(len(kids), 'device', 'devices')} behind it {'does' if len(kids) == 1 else 'do'} not answer", join(kids) + ".", "/devices/topology/")


def d_pings(x):
    d = _dev(x.a)
    p = list(d.pings.filter(ts__gte=x.now - 7 * DAY).order_by("ts").values_list("ts", "rtt", "loss"))
    if len(p) < 30:
        return False
    r = sorted(v for _t, v, _l in p if v is not None)
    miss = sum(v is None for _t, v, _l in p)
    x.fact("Answered, 7 days", f"{100 * len(r) / len(p):.2f}% of {len(p):,} questions")
    if r:
        mid, slow = r[len(r) // 2], r[int(len(r) * .95)]
        x.fact("Answer time", f"{mid:.1f} ms usually, {slow:.1f} ms in the slowest 5%")
        if slow > max(50, mid * 8):
            x.say("warn", f"Its answers are uneven: {mid:.0f} ms usually, {slow:.0f} ms at bad moments", "On a radio link that means disturbance or a weak signal; on a cable, a full line.", f"/devices/{d.pk}/view/")
    if miss / len(p) > .02 and d.status != "down":
        x.say("warn", f"It missed {100 * miss / len(p):.1f}% of the questions", "A device in order misses almost none.", f"/devices/{d.pk}/view/")
    by = {}
    for t, v, _l in p:
        h = by.setdefault(timezone.localtime(t).hour, [0, 0])
        h[0] += v is None
        h[1] += 1
    worst = max(by, key=lambda h: by[h][0] / by[h][1])
    if by[worst][0] >= 10 and by[worst][0] / max(1, miss) > .3:
        x.say("info", f"Most of it happens between {worst}:00 and {(worst + 1) % 24}:00", "Look what else runs then: power, a pump, a full line.", f"/devices/{d.pk}/view/")
    x.chart(view="lines", of=[f"device:{d.pk}"])


def d_events(x):
    from .views_data import device_downs
    d = _dev(x.a)
    gone = device_downs(x.now - 14 * DAY, x.now).get(d.pk, [])
    x.fact("Down, 14 days", f"{n1(len(gone), 'time')}, {dur(sum(b - a for a, b in gone))} together" if gone else "never")
    if len(gone) >= 5:
        x.say("warn", f"It went down {len(gone)} times in two weeks", "Often its power supply. Look whether others in the same place went down at the same time.", f"/devices/{d.pk}/view/")
    if d.backup_kind != "none":
        b = d.config_backups.first()
        if not b or b.error:
            x.say("warn", "The backup of its settings does not work", b.error if b else "There is none yet.", f"/devices/{d.pk}/view/")


def p_all(x):
    from apps.devices.models import TPLinkRouter
    d = TPLinkRouter.objects.select_related("router").get(pk=x.a.ref)
    x.fact("What it is", f"TP-Link {d.model} {d.hardware}".strip())
    x.fact("Address", d.ip)
    x.fact("Firmware", d.firmware)
    x.fact("Behind the router", d.router.name if d.router_id else "")
    x.fact("Last seen", ago(d.last_seen) if d.last_seen else "never")
    x.fact("Clients", len(d.clients or []))
    if d.down_since:
        x.say("bad", f"It is gone since {ago(d.down_since)}", d.error, f"/devices/tplink/{d.pk}/")
    elif d.error:
        x.say("warn", "The box cannot read it", d.error, f"/devices/tplink/{d.pk}/")


# ------------------------------------------------------------------ a line
def l_all(x):
    from apps.network.models import WanLink
    w = WanLink.objects.get(pk=x.a.ref)
    x.fact("On", f"{w.iface}, {w.get_proto_display()}")
    _line(x, w, 30)
    r = sorted(v for v in metric(f"wan:{w.name}:rtt", x.now - 2 * DAY + datetime.timedelta(hours=2), x.now) if v is not None)
    if r:
        x.fact("Answer time", f"{r[len(r) // 2]:.0f} ms usually, {r[int(len(r) * .95)]:.0f} ms in the slowest 5%")
        if r[int(len(r) * .95)] > 250:
            x.say("warn", f"The line gets slow: {r[int(len(r) * .95)]:.0f} ms in the slowest 5% of the time", "Usually when it is full. The smart queue helps, or a bigger line.", "/network/wans/")
    rx = [v for v in metric(f"if:{w.iface}:rx", x.now - DAY, x.now) if v is not None]
    if rx and w.down_kbps:
        full = 100 * sum(v > w.down_kbps * 850 for v in rx) / len(rx)
        x.fact("Full (over 85%)", f"{full:.0f}% of the last 24 hours")
        if full > 10:
            x.say("warn", f"The line was nearly full {full:.0f}% of the day", f"It carries {w.down_kbps / 1000:.0f} Mbit/s.", "/network/wans/")
    x.chart(view="lines", of=[f"line:{w.pk}:in", f"line:{w.pk}:out"])
    x.chart(view="lines", of=[f"line:{w.pk}:ping"])


PLANS = {
    "box": [("The processor and who uses it", b_cpu), ("Memory", b_mem), ("The disk, and when it is full", b_disk), ("Sleep, freezes and services", b_health), ("Internet lines", b_lines), ("Alerts that come again", b_alerts), ("Routers and devices", b_things), ("Backup and security", b_care)],
    "router": [("Does it answer", r_reach), ("Processor, memory and heat", r_load), ("The router doctor's tests", r_doctor), ("Ports and cables", r_ports), ("Customers and logins", r_people), ("Security", r_security), ("What changed", r_changes)],
    "device": [("What it is and whether it answers", d_now), ("Every answer of the last week", d_pings), ("When it was down, and its backup", d_events)],
    "tplink": [("What it says about itself", p_all)],
    "line": [("The line, 30 days", l_all)],
    "taptap": [("The connection to TapTap", t_link)],
}


def title_of(kind, ref):
    if kind == "box":
        return "The box"
    if kind == "taptap":
        return "TapTap connection"
    from apps.devices.models import Device, TPLinkRouter
    from apps.mikrotik.models import MikroTik
    from apps.network.models import WanLink
    o = {"router": MikroTik, "device": Device, "tplink": TPLinkRouter, "line": WanLink}[kind].objects.filter(pk=ref).first()
    return (o.name or str(o)) if o else None


def begin(user, of):
    """of: "box:" or "router:<id>" → an Analysis that runs, or None. One that still runs, or is just done, is used again."""
    kind, _, ref = of.partition(":")
    title = title_of(kind, ref) if kind in PLANS else None
    if not title:
        return None
    a = Analysis.objects.filter(kind=kind, ref=ref, created__gte=timezone.now() - datetime.timedelta(minutes=5)).exclude(state="failed").first()
    if a is not None and a.state == "done" and timezone.now() - a.updated > datetime.timedelta(seconds=15):
        a = None
    if a is None:
        a = Analysis.objects.create(user=user, kind=kind, ref=ref, title=title[:120])
        from .tasks import analyse
        analyse.delay(str(a.pk))
    return a


def run(a):
    x = Look(a)
    plan = list(PLANS[a.kind])
    if a.kind == "router" and "taptap" in a.title.lower():
        plan.append(("The connection to TapTap", t_link))
    for text, fn in plan:
        x.step(text, fn)
    order = {"bad": 0, "warn": 1, "info": 2, "good": 3}
    x.findings.sort(key=lambda f: order[f["level"]])
    bad, warn = (sum(f["level"] == lv for f in x.findings) for lv in ("bad", "warn"))
    looked = sum(s[1] != "skip" for s in a.steps)
    a.score = max(5, 100 - bad * COST["bad"] - warn * COST["warn"]) if looked else None
    was = Analysis.objects.filter(kind=a.kind, ref=a.ref, state="done", score__isnull=False).exclude(pk=a.pk).first()
    say = "Nothing here needs you." if not bad and not warn else f"Begin with this: {x.findings[0]['title']}."
    if len(a.steps) - looked:
        say += f" {n1(len(a.steps) - looked, 'thing')} could not be looked at."
    a.data = {"findings": x.findings[:40], "facts": x.facts, "charts": x.charts, "say": say, "was": [was.score, ago(was.created)] if was else None,
              "head": "All is well" if not bad and not warn else f"{n1(bad, 'problem')}" + (f" and {n1(warn, 'thing')} to look at" if warn else "") if bad else f"{n1(warn, 'thing')} to look at"}
    a.state = "done"
    a.save()
    old = Analysis.objects.filter(kind=a.kind, ref=a.ref).values_list("pk", flat=True)[30:]
    Analysis.objects.filter(pk__in=list(old)).delete()
    return a


def in_words(a):
    """The result as text: for a model that explains it, and for the assistant."""
    d = a.data
    return "\n".join([f"Deep look at {a.title}: score {a.score} of 100. {d.get('head', '')}.", *[f"- [{f['level']}] {f['title']}. {f['detail']}" for f in d.get("findings", [])[:14]], *[f"- {k}: {v}" for k, v in d.get("facts", [])[:16]]])
