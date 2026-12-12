import json
import logging
import time
from pathlib import Path

import psutil
import requests
from django.core.cache import cache
from django.core.mail import send_mail
from django.utils import timezone

from .models import Alert, AlertChannel, MetricSample, WanEvent

log = logging.getLogger("ehs.monitoring")
LEVEL_RANK = {"info": 0, "warning": 1, "critical": 2}
WAN_EVENTS = Path("/var/lib/easyhotspot/wan-events.jsonl")


def notify(level, source, title, message="", dedupe_minutes=10):
    import hashlib
    key = "alert:" + hashlib.sha1(f"{source}:{title}".encode()).hexdigest()
    if dedupe_minutes and cache.get(key):
        return None
    cache.set(key, 1, dedupe_minutes * 60)
    a = Alert.objects.create(level=level, source=source, title=title[:160], message=message)
    try:                                   # IoT automations can start on box alerts (WAN down, device offline…)
        from apps.iot.services.bridge import box_alert
        box_alert(level, source, title, message)
    except Exception:
        pass
    security = source in ("security", "ai") or source.startswith("security")
    for ch in AlertChannel.objects.filter(enabled=True):
        if LEVEL_RANK[level] < LEVEL_RANK[ch.min_level]:
            continue
        if ch.scope == ("system" if security else "security"):
            continue
        try:
            text = f"[{level.upper()}] {title}\n{message}"
            if ch.kind == "email":
                send_mail(f"EasyHotSpot: {title}", message or title, None, [ch.target], fail_silently=True)
            elif ch.kind == "telegram" and ch.token:
                requests.post(f"https://api.telegram.org/bot{ch.token}/sendMessage",
                              json={"chat_id": ch.target, "text": text}, timeout=10)
            elif ch.kind in ("webhook", "sms"):
                requests.post(ch.target, json={"level": level, "source": source, "title": title, "message": message,
                                               "text": text}, timeout=10,
                              headers={"Authorization": f"Bearer {ch.token}"} if ch.token else {})
        except Exception as exc:
            log.warning("alert channel %s failed: %s", ch, exc)
    return a


def _temp():
    try:
        temps = psutil.sensors_temperatures()
    except (AttributeError, OSError):
        return None
    vals = [t.current for arr in temps.values() for t in arr if t.current]
    return max(vals) if vals else None


def collect_system():
    now = timezone.now()
    rows = {
        "cpu": psutil.cpu_percent(interval=0.5),
        "mem": psutil.virtual_memory().percent,
        "disk": psutil.disk_usage("/").percent,
        "load": psutil.getloadavg()[0],
    }
    t = _temp()
    if t is not None:
        rows["temp"] = t
    # interface throughput (bits/s) from counter deltas
    counters = psutil.net_io_counters(pernic=True)
    prev = cache.get("ehs:netio")
    snap = {k: (v.bytes_recv, v.bytes_sent, time.time()) for k, v in counters.items()}
    if prev:
        for dev, (rx, tx, ts) in snap.items():
            if dev in prev and not dev.startswith(("lo", "ifb", "veth", "docker", "ehslab")) \
                    and not (dev.startswith("lb") and dev[2:].isdigit()):          # EasyHotSpot Lab ports
                prx, ptx, pts = prev[dev]
                dt = max(ts - pts, 1)
                rows[f"if:{dev}:rx"] = max(0, (rx - prx) * 8 / dt)
                rows[f"if:{dev}:tx"] = max(0, (tx - ptx) * 8 / dt)
    cache.set("ehs:netio", snap, 600)
    from apps.hotspot.models import Session
    rows["sessions"] = Session.objects.filter(status="active").count()
    MetricSample.objects.bulk_create([MetricSample(key=k, ts=now, value=float(v)) for k, v in rows.items()])
    cache.set("ehs:live", {"ts": now.isoformat(), **rows}, 120)
    if rows["disk"] > 90:
        notify("critical", "system", "Disk almost full", f"Root filesystem at {rows['disk']:.0f}%", 120)
    if rows.get("temp") and rows["temp"] > 85:
        notify("warning", "system", "Box is running hot", f"{rows['temp']:.0f}°C", 60)
    return rows


def collect_wan_state():
    from agent import client as agent
    from apps.network.models import WanLink
    try:
        state = agent.call("wan_state") or {}
    except agent.AgentError:
        state = {}
    now = timezone.now()
    for w in WanLink.objects.filter(enabled=True):
        st = state.get(w.name)
        if not st:
            continue
        w.is_up, w.last_rtt, w.last_loss = st.get("up", True), st.get("rtt"), st.get("loss")
        w.save(update_fields=["is_up", "last_rtt", "last_loss", "updated"])
        if st.get("rtt") is not None:
            MetricSample.objects.create(key=f"wan:{w.name}:rtt", ts=now, value=st["rtt"])
        MetricSample.objects.create(key=f"wan:{w.name}:loss", ts=now, value=st.get("loss") or 0)
    # ingest failover events written by the agent
    if WAN_EVENTS.exists():
        try:
            lines = WAN_EVENTS.read_text().splitlines()
            WAN_EVENTS.write_text("")
        except OSError:
            lines = []
        for line in lines:
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            at = timezone.datetime.fromtimestamp(e["time"], tz=timezone.get_current_timezone())
            WanEvent.objects.create(wan=e["wan"], state=e["state"], loss=e.get("loss"), rtt=e.get("rtt"), at=at)
            if e["state"] == "down":
                notify("critical", "wan", f"WAN {e['wan']} is DOWN", "Traffic moved to the remaining links.", 0)
            else:
                notify("info", "wan", f"WAN {e['wan']} is back UP", f"Latency {e.get('rtt')} ms", 0)
    return state


def series(key, minutes=60):
    since = timezone.now() - timezone.timedelta(minutes=minutes)
    if minutes > 48 * 60:
        from .models import MetricHourly
        return [(r.hour.timestamp(), r.avg) for r in MetricHourly.objects.filter(key=key, hour__gte=since).order_by("hour")]
    return [(r.ts.timestamp(), r.value) for r in MetricSample.objects.filter(key=key, ts__gte=since).order_by("ts")]


def rollup_and_prune():
    from django.db.models import Avg, Max
    from django.db.models.functions import TruncHour
    from .models import MetricHourly
    since = timezone.now() - timezone.timedelta(hours=3)
    for r in (MetricSample.objects.filter(ts__gte=since).annotate(h=TruncHour("ts"))
              .values("key", "h").annotate(a=Avg("value"), m=Max("value"))):
        MetricHourly.objects.update_or_create(key=r["key"], hour=r["h"], defaults={"avg": r["a"], "max": r["m"]})
    MetricSample.objects.filter(ts__lt=timezone.now() - timezone.timedelta(hours=48)).delete()
    MetricHourly.objects.filter(hour__lt=timezone.now() - timezone.timedelta(days=400)).delete()
    from apps.devices.models import DevicePing
    DevicePing.objects.filter(ts__lt=timezone.now() - timezone.timedelta(days=14)).delete()
