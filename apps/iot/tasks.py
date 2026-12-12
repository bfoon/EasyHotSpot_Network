"""IoT background jobs (Celery).  The gateways themselves run in ehs-iot; these keep time and order."""
import datetime
import logging

from celery import shared_task
from django.core.cache import cache
from django.utils import timezone

log = logging.getLogger("ehs.iot")


@shared_task
def minute():
    """Time triggers, waits that are due (when ehs-iot is down), Wi-Fi presence, silent sensors, arm-mode changes
    made elsewhere (CCTV pages, schedules), the morning attendance report."""
    from .services import arming, attendance, rules
    out = {}
    rules.tick_time()
    hb = cache.get("iot:engine")
    if not hb:
        out["due"] = rules.run_due()
    try:
        out["presence"] = attendance.presence_tick()
    except Exception as e:
        log.info("presence: %s", e)
    out["silent"] = silent_things()
    arming.announce(arming.mode(), "the CCTV or a schedule")
    morning_report()
    return out


def silent_things():
    """Attendance machines that stopped calling (5 min) and security sensors silent for too long: offline."""
    from .models import IotSettings, Thing
    from .services import signals
    cfg = IotSettings.get()
    now = timezone.now()
    n = 0
    for t in Thing.objects.filter(enabled=True, last_seen__isnull=False).exclude(state__online=False):
        limit = 5 if t.kind == "attendance" else (cfg.offline_minutes if t.zone != "info" else None)
        if not limit or (now - t.last_seen).total_seconds() < limit * 60:
            continue
        signals.set_online(t, False, note="silent")
        n += 1
        if t.zone != "info" or t.kind == "attendance":
            from apps.monitoring.services import notify
            notify("warning", "iot", f"{t.name} is not reporting",
                   f"Nothing heard since {timezone.localtime(t.last_seen):%d %b %H:%M}. Battery, range or power?",
                   dedupe_minutes=360)
    return n


def morning_report():
    from .models import IotSettings
    from .services.attendance import send_report
    cfg = IotSettings.get()
    if not cfg.daily_report:
        return
    now = timezone.localtime()
    at = cfg.daily_report_at
    if isinstance(at, str):
        at = datetime.time.fromisoformat(at)
    if (now.hour, now.minute) != (at.hour, at.minute) or now.weekday() > 5:
        return
    if cache.add(f"iot:report:{now:%Y%m%d}", 1, 7200):
        send_report()


@shared_task
def housekeeping():
    """Nightly: old readings, rule runs, punches and acknowledged incidents removed; commands that were never
    picked up dropped."""
    from .models import Incident, IotSettings, Punch, Reading, RuleRun, TerminalCommand
    cfg = IotSettings.get()
    now = timezone.now()
    out = {
        "readings": Reading.objects.filter(at__lt=now - datetime.timedelta(days=cfg.keep_readings_days)).delete()[0],
        "runs": RuleRun.objects.filter(at__lt=now - datetime.timedelta(days=30)).delete()[0],
        "punches": Punch.objects.filter(at__lt=now - datetime.timedelta(days=cfg.keep_punches_days)).delete()[0],
        "incidents": Incident.objects.filter(created__lt=now - datetime.timedelta(days=365)).delete()[0],
        "commands": TerminalCommand.objects.filter(created__lt=now - datetime.timedelta(days=7)).delete()[0],
    }
    return out
