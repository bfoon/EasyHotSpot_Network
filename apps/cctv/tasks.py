"""CCTV background jobs (Celery).  The cameras themselves run in ehs-nvr; these keep the rest in order."""
import logging
import time

from celery import shared_task
from django.core.cache import cache
from django.utils import timezone

log = logging.getLogger("ehs.cctv")


@shared_task
def minute():
    """Arming schedules, night vision, and a word if the recorder service stopped."""
    from .services import alarms
    alarms.follow_schedule()
    night_vision()
    hb = cache.get("cctv:nvr")
    from .models import Camera
    if Camera.objects.filter(enabled=True).exists() and (not hb or time.time() - hb.get("at", 0) > 180):
        if not cache.get("cctv:nvr-warned"):
            cache.set("cctv:nvr-warned", 1, 3600)
            alarms.system_alert("critical", "The CCTV recorder is not running",
                                "Cameras are not recorded. Press Apply, or on the box: systemctl restart ehs-nvr",
                                dedupe=60)
    return {"mode": alarms.effective_mode()}


def night_vision():
    """Switch infrared / colour when a camera's schedule says so (only when it changes)."""
    from . import control
    from .models import Camera
    sun = control.sun_times(timezone.localdate())
    for cam in Camera.objects.filter(enabled=True).exclude(night_mode="auto", night_state__in=("", "auto")):
        want = control.wanted_night(cam, sun=sun)
        if want is None or want == cam.night_state:
            continue
        if not (cam.caps or {}).get("ir") and not (cam.onvif or {}).get("source"):
            continue
        try:
            control.night(cam, want)
            Camera.objects.filter(pk=cam.pk).update(night_state=want)
        except control.ControlError as e:
            key = f"cctv:night-err:{cam.pk}"
            if not cache.get(key):
                cache.set(key, 1, 6 * 3600)
                log.info("night vision for %s: %s", cam.name, e)


@shared_task
def housekeeping():
    """Every 10 minutes: disks checked, age limits applied, old events removed."""
    from . import storage
    from .models import Storage
    for st in Storage.objects.exclude(status="retired"):
        storage.check(st)
    return storage.retention()


@shared_task
def render_exhibit(exhibit_id):
    from .services.evidence import render
    render(exhibit_id)


@shared_task
def describe_events(ids):
    from .models import Event
    from .services.vision import describe
    n = 0
    for e in Event.objects.filter(pk__in=ids[:50]).select_related("camera", "storage"):
        if describe(e, force=True):
            n += 1
    return {"described": n}
