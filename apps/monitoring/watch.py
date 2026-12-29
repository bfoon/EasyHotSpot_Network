"""Monitoring & alerts (/monitoring/): what its picture of time needs. One range for everything: the hills of people
online, the lines, the charts and the alerts all come from here, cut into the same steps, so they stand under each other."""
import datetime

from django.utils import timezone

from .models import Alert, MetricHourly, MetricSample, WanEvent

RANGES = [(60, "Last hour"), (360, "6 hours"), (1440, "24 hours"), (10080, "7 days"), (43200, "30 days")]
STEPS = 240                                    # points across the picture, at most
RAW = 48 * 60                                  # minutes the single samples are kept; older ones are one a hour
SKY = 400                                      # alerts in the picture, at most
OPEN, SEEN = 300, 60                           # alerts in the list
RANK = {"critical": 0, "warning": 1, "info": 2}
# where to go for an alert of a service (the keys of apps/notices/services/rules.py)
PLACE = {"wan": "/network/wans/", "system": "/system/health/", "docker": "/docker/", "forge": "/forge/", "codesec": "/codesec/",
         "device": "/devices/", "mikrotik": "/mikrotik/", "hotspot": "/hotspot/sessions/", "billing": "/billing/sales/",
         "security": "/security/incidents/", "cctv": "/cctv/", "iot": "/iot/", "printing": "/printing/", "vm": "/vm/",
         "updates": "/system/updates/", "ai": "/ai/"}


def service(source):
    """(name, icon, page) of what an alert is about."""
    from apps.notices.services.rules import SERVICES, line_of
    key = line_of(source)
    for k, label, icon, _names in SERVICES:
        if k == key:
            return label, icon, PLACE.get(k, "")
    return (source or "Other").replace("-", " ").capitalize(), "bi-bell", ""


def minutes_of(v):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return 1440
    return v if v in dict(RANGES) else 1440


# ---------------------------------------------------------------- the list
def groups():
    """What nobody has looked at yet, the same news once: [{alert, n, first, ids, …}], the worst on top."""
    out = {}
    for a in Alert.objects.filter(acknowledged=False)[:OPEN]:
        g = out.get((a.source, a.title))
        if g:
            g["ids"].append(str(a.pk))
            g["n"], g["first"] = g["n"] + 1, a.created
            if RANK.get(a.level, 1) < RANK.get(g["level"], 1):
                g["level"] = a.level
            continue
        label, icon, url = service(a.source)
        out[(a.source, a.title)] = {"a": a, "ids": [str(a.pk)], "n": 1, "first": a.created, "level": a.level, "service": label, "icon": icon, "url": url}
    return sorted(out.values(), key=lambda g: (RANK.get(g["level"], 1), -g["a"].created.timestamp()))


def seen():
    out = []
    for a in Alert.objects.filter(acknowledged=True)[:SEEN]:
        label, icon, _ = service(a.source)
        out.append({"a": a, "service": label, "icon": icon})
    return out


def word(found):
    """The headline and the counts, of things and not of messages: a line that failed five times is one thing."""
    n = {lv: sum(g["level"] == lv for g in found) for lv in RANK}
    last = Alert.objects.exclude(level="info").values_list("created", flat=True).first()
    return {**n, "total": len(found), "last": last,
            "fresh": bool(last and timezone.now() - last < datetime.timedelta(minutes=1))}


def mark(ids, value):
    """Seen, or not after all. → how many changed"""
    import uuid
    good = []
    for i in ids[:1000]:
        try:
            good.append(uuid.UUID(i.strip()))
        except ValueError:
            continue
    return Alert.objects.filter(pk__in=good, acknowledged=not value).update(acknowledged=value)


# ---------------------------------------------------------------- the picture
def curves(keys, since, now):
    """{key: [a value or None for each step]}. An empty step stays empty: the box was off or did not measure."""
    minutes = (now - since).total_seconds() / 60
    hourly = minutes > RAW
    n = min(STEPS, round(minutes / 60)) if hourly else min(STEPS, max(30, round(minutes / 2)))      # two samples a step: one that comes late leaves no hole
    span, t0 = (now - since).total_seconds() / n, since.timestamp()
    total = {k: [0.0] * n for k in keys}
    count = {k: [0] * n for k in keys}
    if hourly:
        rows = MetricHourly.objects.filter(key__in=keys, hour__gte=since - datetime.timedelta(hours=1), hour__lte=now).values_list("key", "hour", "avg")
        shift = 1800                           # an hour's average belongs in its middle
    else:
        rows = MetricSample.objects.filter(key__in=keys, ts__gte=since, ts__lte=now).values_list("key", "ts", "value")
        shift = 0
    for k, at, v in rows.iterator(chunk_size=5000):
        i = int((at.timestamp() + shift - t0) / span)
        if i < 0 or i > n or v is None:
            continue
        i = min(i, n - 1)
        total[k][i] += v
        count[k][i] += 1
    return {k: [round(total[k][i] / count[k][i], 2) if count[k][i] else None for i in range(n)] for k in keys}


def outages(name, up, since, now):
    """When a line was down: [[from, to]…] in seconds. Only what the log of the lines says, nothing guessed."""
    before = WanEvent.objects.filter(wan=name, at__lt=since).first()
    down = since if before and before.state == "down" else None
    out = []
    for at, state in WanEvent.objects.filter(wan=name, at__gte=since, at__lte=now).order_by("at").values_list("at", "state"):
        if state == "down" and down is None:
            down = at
        elif state == "up" and down is not None:
            out.append((down, at))
            down = None
    if down is not None and not up:            # still down (when the line works again, the log missed its end: left out)
        out.append((down, now))
    return [[round(a.timestamp()), round(b.timestamp())] for a, b in out]


def scene(minutes, now=None):
    from apps.network.models import WanLink
    now = now or timezone.now()
    since = now - datetime.timedelta(minutes=minutes)
    wans = list(WanLink.objects.all())
    keys = {"cpu", "mem", "disk", "sessions"}
    for w in wans:
        keys |= {f"wan:{w.name}:rtt", f"if:{w.iface}:rx", f"if:{w.iface}:tx"}
    c = curves(keys, since, now)
    lines = []
    for w in wans:
        gone = outages(w.name, w.is_up, since, now)
        lines.append({"name": w.name, "up": w.is_up, "on": w.enabled, "down": gone, "lost": sum(b - a for a, b in gone),
                      "rtt": c[f"wan:{w.name}:rtt"], "rx": c[f"if:{w.iface}:rx"], "tx": c[f"if:{w.iface}:tx"]})
    names, alerts = {}, []
    rows = Alert.objects.filter(created__gte=since, created__lte=now).values_list("pk", "created", "level", "title", "source", "acknowledged")
    for pk, at, level, title, source, ack in rows[:SKY]:
        if source not in names:
            names[source] = service(source)[0]
        alerts.append({"id": str(pk), "t": round(at.timestamp()), "l": level, "title": title, "s": names[source], "seen": ack})
    return {"from": since.timestamp(), "to": now.timestamp(), "minutes": minutes, "cpu": c["cpu"], "mem": c["mem"], "disk": c["disk"],
            "people": c["sessions"], "lines": lines, "alerts": alerts, "more": max(0, rows.count() - SKY)}
