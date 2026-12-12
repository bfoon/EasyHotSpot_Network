"""Arming and alarms.

The box is an alarm panel: **Disarmed**, **Home** (only the cameras you mark for it, e.g. outside), **Away**
(everything) and **Night**.  Weekly schedules switch the mode by themselves; a mode set by hand lasts until a time
you choose (or until the next schedule change).  Each camera can also be armed or disarmed on its own.

When an armed camera sees something it alarms on (a person, a vehicle, a line crossed, loitering, a covered camera,
a loud sound…), the box:
  * marks the event as an alarm (red on the timeline, in the inbox, and in open CCTV pages with a sound),
  * sends it with its picture to the chosen alert channels (Telegram photo, email attachment, webhook),
  * shows it in the EasyHotSpot app,
  * can sound the camera's siren and switch on its light,
  * once per camera and kind of event per cooldown, so one intruder is not a hundred messages."""
import logging
import threading
import time

import requests
from django.core.cache import cache
from django.db import close_old_connections as _close_old_connections
from django.db import connection
from django.utils import timezone

log = logging.getLogger("ehs.cctv")
LEVEL = {"person": "critical", "vehicle": "critical", "line": "critical", "loiter": "critical", "zone": "critical",
         "tamper": "critical", "manual": "critical", "animal": "warning", "motion": "warning", "sound": "warning",
         "offline": "warning"}


# ------------------------------------------------------------------ arming
def scheduled_mode(now=None):
    """The mode the schedules ask for now (None when no schedule covers this moment)."""
    from ..models import ArmSchedule
    now = timezone.localtime(now or timezone.now())
    t, wd = now.time(), now.weekday()
    for s in ArmSchedule.objects.filter(enabled=True):
        days = set(s.days or range(7))
        if s.start <= s.end:
            if wd in days and s.start <= t < s.end:
                return s.mode
        else:                                              # over midnight: started yesterday or starts today
            if (wd in days and t >= s.start) or (((wd - 1) % 7) in days and t < s.end):
                return s.mode
    return None


def effective_mode(cfg=None, now=None):
    from ..models import CctvSettings
    cfg = cfg or CctvSettings.get()
    now = now or timezone.now()
    if cfg.arm_until and now < cfg.arm_until:
        return cfg.arm_mode
    sched = scheduled_mode(now)
    return sched if sched is not None else cfg.arm_mode


def next_schedule_change(now=None):
    """When the schedules next ask for another mode (None: never within a week)."""
    import datetime as _dt
    now = timezone.localtime(now or timezone.now())
    cur = scheduled_mode(now)
    for minutes in range(5, 7 * 24 * 60, 5):
        t = now + _dt.timedelta(minutes=minutes)
        if scheduled_mode(t) != cur:
            return t.replace(second=0, microsecond=0)
    return None


def set_mode(mode, who="", until=None):
    """A mode set by hand lasts until `until`, or — when a schedule asks for another mode now — until the
    schedule next changes; then the schedules take over again."""
    from ..models import ARM_MODES, CctvSettings
    if mode not in dict(ARM_MODES):
        raise ValueError("unknown mode")
    if until is None and who != "schedule" and scheduled_mode() not in (None, mode):
        until = next_schedule_change()
    cfg = CctvSettings.get()
    cfg.arm_mode, cfg.arm_until, cfg.arm_changed_at, cfg.arm_changed_by = mode, until, timezone.now(), who[:120]
    cfg.save(update_fields=["arm_mode", "arm_until", "arm_changed_at", "arm_changed_by", "updated"])
    cache.delete("cctv:mode")
    return cfg


def follow_schedule():
    """Every minute: when a hand-set mode has run out, or a schedule starts or ends, the mode follows."""
    from ..models import CctvSettings
    cfg = CctvSettings.get()
    now = timezone.now()
    if cfg.arm_until and now < cfg.arm_until:
        return cfg.arm_mode
    want = scheduled_mode(now)
    last = cache.get("cctv:sched-last")
    cache.set("cctv:sched-last", want or "", 3600)
    if want is not None and want != cfg.arm_mode:
        set_mode(want, "schedule")
        system_alert("info", f"CCTV is now {dict(_modes())[want]}", "Switched by the arming schedule.", dedupe=1)
    elif want is None and last and cfg.arm_changed_by == "schedule" and cfg.arm_mode != "disarmed":
        set_mode("disarmed", "schedule")                   # the schedule's window ended
    elif cfg.arm_until and now >= cfg.arm_until:
        CctvSettings.objects.filter(pk=cfg.pk).update(arm_until=None)
    return CctvSettings.get().arm_mode


def _modes():
    from ..models import ARM_MODES
    return ARM_MODES


# ------------------------------------------------------------------ alarms
def close_old_connections():
    """Tidy the database connection after work done in a recorder thread — but never inside a transaction (a
    caller's atomic block, or a test case on PostgreSQL), where closing would break the caller."""
    if not connection.in_atomic_block:
        _close_old_connections()


def raise_alarm(event_id):
    from ..models import CctvSettings, Event
    try:
        e = Event.objects.select_related("camera", "zone", "storage").get(pk=event_id)
        cfg = CctvSettings.get()
        key = f"cctv:cool:{e.camera_id}:{e.kind}"
        if not cache.add(key, 1, max(5, cfg.alarm_cooldown)):
            Event.objects.filter(pk=e.pk).update(armed=True)
            return after_event(event_id)
        Event.objects.filter(pk=e.pk).update(alarm=True, armed=True)
        e.alarm = True
        _to_iot(event_id)
        cam = e.camera
        if cam.siren_on_alarm or cam.light_on_alarm:
            threading.Thread(target=_deterrent, args=(cam.pk, cam.siren_on_alarm, cam.light_on_alarm), daemon=True).start()
        for _ in range(25):                               # the picture is being saved at the same moment
            if e.snapshot:
                break
            time.sleep(0.2)
            e.refresh_from_db(fields=["snapshot", "crop"])
        cache.set("cctv:alarm:last", {"id": str(e.pk), "at": time.time()}, 3600)
        deliver(e, cfg)
        if cfg.ai_captions in ("alarms", "objects"):
            from .vision import describe
            describe(e)
    except Exception:
        log.exception("alarm %s", event_id)
    finally:
        close_old_connections()


def after_event(event_id):
    """Events that are not alarms: an AI description when asked for every person / vehicle."""
    from ..models import CctvSettings, Event
    try:
        _to_iot(event_id)
        cfg = CctvSettings.get()
        if cfg.ai_captions != "objects":
            return
        e = Event.objects.select_related("camera").filter(pk=event_id, kind__in=("person", "vehicle", "animal")).first()
        if e:
            for _ in range(25):
                if e.snapshot:
                    break
                time.sleep(0.2)
                e.refresh_from_db(fields=["snapshot", "crop"])
            from .vision import describe
            describe(e)
    except Exception:
        log.exception("event %s", event_id)
    finally:
        close_old_connections()


def _to_iot(event_id):
    """IoT automations can start on what the cameras see ("a person at the gate → open the gate light")."""
    try:
        from apps.iot.services.bridge import cctv_event
        cctv_event(event_id)
    except Exception:
        log.exception("event %s → IoT", event_id)


def _deterrent(cam_id, siren, light):
    from ..control import ControlError
    from ..control import light as light_on
    from ..control import siren as siren_on
    from ..models import Camera
    cam = Camera.objects.filter(pk=cam_id).first()
    if not cam:
        return
    try:
        if light:
            light_on(cam, True)
        if siren:
            siren_on(cam, True)
        time.sleep(30)
        if light:
            light_on(cam, False)
        if siren:
            siren_on(cam, False)
    except ControlError as e:
        log.warning("camera %s: deterrent: %s", cam.name, e)
    finally:
        close_old_connections()


def picture(e, crop=False):
    from .. import storage
    rel = (e.crop if crop and e.crop else e.snapshot)
    if not rel or not e.storage_id:
        return None
    try:
        return storage.open_path(e.storage, rel).read_bytes()
    except (OSError, storage.StorageError):
        return None


def text_of(e):
    t = timezone.localtime(e.start)
    where = f" ({e.camera.location})" if e.camera.location else ""
    return (f"🚨 {e.label or e.get_kind_display()}\n📷 {e.camera.name}{where}\n🕒 {t:%a %d %b %H:%M:%S}"
            + (f"\n🤖 {e.caption}" if e.caption else ""))


def deliver(e, cfg):
    """The alarm, with its picture, to the chosen channels — and to the phone app and Monitoring › Alerts."""
    from django.core.mail import EmailMessage

    from apps.monitoring.models import Alert, AlertChannel
    from apps.monitoring.services import LEVEL_RANK
    level = LEVEL.get(e.kind, "warning")
    Alert.objects.create(level=level, source="cctv", title=f"{e.camera.name}: {e.label or e.get_kind_display()}"[:160],
                         message=f"{timezone.localtime(e.start):%H:%M:%S} — open CCTV › Events & search")
    chosen = list(cfg.alert_channels.filter(enabled=True))
    channels = chosen or [c for c in AlertChannel.objects.filter(enabled=True) if c.scope != "system"]
    img = picture(e) if cfg.alert_snapshot else None
    caption = text_of(e)
    for ch in channels:
        if not chosen and LEVEL_RANK[level] < LEVEL_RANK[ch.min_level]:
            continue
        try:
            if ch.kind == "telegram" and ch.token:
                if img:
                    requests.post(f"https://api.telegram.org/bot{ch.token}/sendPhoto", timeout=20,
                                  data={"chat_id": ch.target, "caption": caption[:1000]},
                                  files={"photo": ("alarm.jpg", img, "image/jpeg")})
                else:
                    requests.post(f"https://api.telegram.org/bot{ch.token}/sendMessage", timeout=15,
                                  json={"chat_id": ch.target, "text": caption})
            elif ch.kind == "email":
                m = EmailMessage(f"CCTV alarm: {e.camera.name} — {e.label or e.get_kind_display()}", caption, None,
                                 [ch.target])
                if img:
                    m.attach(f"{e.camera.slug}-{timezone.localtime(e.start):%Y%m%d-%H%M%S}.jpg", img, "image/jpeg")
                m.send(fail_silently=True)
            elif ch.kind in ("webhook", "sms"):
                import base64
                body = {"level": level, "source": "cctv", "title": e.label, "camera": e.camera.name,
                        "kind": e.kind, "at": e.start.isoformat(), "text": caption, "event": str(e.pk)}
                if img and ch.kind == "webhook" and len(img) < 400_000:
                    body["snapshot_jpeg_base64"] = base64.b64encode(img).decode()
                requests.post(ch.target, json=body, timeout=15,
                              headers={"Authorization": f"Bearer {ch.token}"} if ch.token else {})
        except Exception as exc:
            log.warning("CCTV alarm to %s failed: %s", ch, exc)


def system_alert(level, title, message, dedupe=60):
    try:
        from apps.monitoring.services import notify
        notify(level, "cctv", title, message, dedupe_minutes=dedupe)
    except Exception:
        pass
