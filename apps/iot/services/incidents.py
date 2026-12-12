"""Incidents: the moment a person must look.

When a door opens while armed, smoke is seen, a panic button is pressed or an automation says "show me":
  1. the cameras that watch the place are found — linked by hand, else from the CCTV floor plan (the cameras whose
     field of view covers the sensor, then the nearest ones), else the cameras of the same area / group;
  2. every open EasyHotSpot screen (and the phone app) brings those cameras up live, with a sound — or full screen;
  3. PTZ cameras turn to the sensor's preset, a picture is taken from each camera and an alarm is put on the CCTV
     timeline, so playback jumps straight to the moment;
  4. one message with all the pictures goes to Telegram / email / webhook."""
import base64
import logging
import math
import time

import requests
from django.core.cache import cache
from django.utils import timezone

from . import pool

log = logging.getLogger("ehs.iot")


# ------------------------------------------------------------------ which cameras watch a thing
def _cctv_on():
    from apps.core.modules import is_enabled
    return is_enabled("cctv")


def covers(pc, x, y, aspect=1.0):
    """Does the camera placed at `pc` (x, y, angle, fov, range on the plan) see the point (x, y)?
    Positions are shares of the plan's width / height; `aspect` = height / width of the plan picture."""
    dx, dy = (x - pc.x), (y - pc.y) * aspect
    dist = math.hypot(dx, dy)
    if dist > max(0.02, pc.range):
        return False
    if dist < 0.01:
        return True
    ang = math.degrees(math.atan2(dy, dx))
    diff = (ang - pc.angle + 540) % 360 - 180
    return abs(diff) <= max(5.0, pc.fov) / 2


def cameras_for(thing, limit=4):
    """The cameras that watch a thing, best first."""
    from apps.cctv.models import Camera, PlanCamera
    linked = list(thing.cameras.filter(enabled=True))
    if linked:
        return linked[:limit]
    found = []
    if thing.plan_id and thing.plan_x is not None and thing.plan_y is not None:
        plan = thing.plan
        aspect = (plan.height / plan.width) if plan and plan.width and plan.height else 1.0
        pcs = list(PlanCamera.objects.filter(plan_id=thing.plan_id, camera__enabled=True).select_related("camera"))
        seeing = [pc for pc in pcs if covers(pc, thing.plan_x, thing.plan_y, aspect)]
        near = sorted(pcs, key=lambda pc: math.hypot(pc.x - thing.plan_x, (pc.y - thing.plan_y) * aspect))
        for pc in seeing + [pc for pc in near if math.hypot(pc.x - thing.plan_x, (pc.y - thing.plan_y) * aspect) < 0.3]:
            if pc.camera not in found:
                found.append(pc.camera)
    if not found and thing.area:
        a = thing.area.strip().lower()
        for c in Camera.objects.filter(enabled=True):
            loc, nm = (c.location or "").strip().lower(), c.name.lower()
            if a and (loc == a or a in nm or (loc and loc in a)):
                found.append(c)
    return found[:limit]


# ------------------------------------------------------------------ open an incident
def open_incident(title, *, detail="", level="critical", thing=None, cameras="auto", rule=None, source="rule",
                  dedupe=None, takeover=None, popup=True, sound=True, notify=True, pictures=True, area=""):
    """Returns the incident, or None when the same one was opened moments ago (cool-down)."""
    from ..models import Incident, IotSettings
    cfg = IotSettings.get()
    if dedupe and not cache.add(f"iot:inc:{dedupe}", 1, max(5, cfg.incident_cooldown)):
        return None
    cams = []
    if _cctv_on():
        from apps.cctv.models import Camera
        if cameras == "auto":
            cams = cameras_for(thing) if thing else []
        elif cameras:
            ids = [str(c.pk) if hasattr(c, "pk") else str(c) for c in cameras]
            cams = list(Camera.objects.filter(pk__in=[i for i in ids if len(i) > 12]) |
                        Camera.objects.filter(slug__in=[i for i in ids if len(i) <= 12]))
    inc = Incident.objects.create(
        title=title[:200], detail=detail, level=level, source=source, thing=thing, rule=rule,
        area=area or (thing.area if thing else "") or (cams[0].location if cams else ""),
        takeover=cfg.takeover and level == "critical" if takeover is None else bool(takeover),
        popup=popup and cfg.popup, sound=sound and cfg.popup_sound)
    if cams:
        inc.cameras.set(cams)
    cache.set("iot:incident:last", {"id": str(inc.pk), "at": time.time()}, 3600)
    pool.submit(follow_up, str(inc.pk), notify, pictures)
    return inc


def follow_up(incident_id, notify=True, pictures=True):
    """The slow part: cameras turned, pictures taken, the CCTV timeline marked, the message sent."""
    from ..models import Incident, IotSettings
    inc = Incident.objects.select_related("thing").get(pk=incident_id)
    cfg = IotSettings.get()
    cams = list(inc.cameras.all())
    if inc.thing and inc.thing.ptz_preset:
        for c in cams:
            if (c.caps or {}).get("ptz"):
                try:
                    from apps.cctv import control
                    control.ptz(c, "goto", preset=inc.thing.ptz_preset)
                except Exception as e:
                    log.info("PTZ %s: %s", c.name, e)
        time.sleep(1.5)                                   # let it get there before the picture
    pics, events = [], []
    if pictures and cams:
        for c in cams:
            eid, img = mark_cctv(c, inc, cfg.cctv_events)
            if eid:
                events.append(eid)
            if img:
                pics.append((c.name, img))
        if events:
            Incident.objects.filter(pk=inc.pk).update(cctv_events=events)
    if notify:
        deliver(inc, pics if cfg.send_pictures else [], cfg)


def picture(cam):
    """A JPEG from a camera now: from the streaming engine when it runs, else straight from the camera."""
    try:
        from apps.cctv.nvr import engine as eng
        data = eng.frame_jpeg(cam.stream, timeout=4)
        if data:
            return data
    except Exception:
        pass
    try:
        from apps.cctv import control
        return control.snapshot(cam)
    except Exception:
        return None


def mark_cctv(cam, inc, as_alarm=True, kind="manual"):
    """A CCTV event for the incident on this camera, with its picture: red on the timeline, in Events & search, in
    the CCTV alarm inbox.  Returns (event id, jpeg)."""
    from apps.cctv import storage
    from apps.cctv.models import Event
    img = picture(cam)
    try:
        st = storage.for_camera(cam)
        e = Event(camera=cam, kind=kind, label=inc.title[:200], armed=True, alarm=as_alarm, end=timezone.now(),
                  storage=st, note=inc.detail[:500], attrs={"iot": str(inc.pk)})
        e.index_text()
        e.save()
        if img:
            rel = storage.snap_rel(cam, e.start, f"{e.pk}.jpg")
            p = st.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(img)
            Event.objects.filter(pk=e.pk).update(snapshot=rel)
        return str(e.pk), img
    except Exception as ex:
        log.info("CCTV event for %s: %s", cam.name, ex)
        return None, img


def channels(cfg, level):
    from apps.monitoring.models import AlertChannel
    from apps.monitoring.services import LEVEL_RANK
    chosen = list(cfg.alert_channels.filter(enabled=True))
    if chosen:
        return chosen
    return [c for c in AlertChannel.objects.filter(enabled=True)
            if c.scope != "system" and LEVEL_RANK[level] >= LEVEL_RANK[c.min_level]]


def text_of(inc):
    icon = {"critical": "🚨", "warning": "⚠️", "info": "ℹ️"}.get(inc.level, "🔔")
    t = timezone.localtime(inc.created)
    cams = ", ".join(c.name for c in inc.cameras.all())
    return (f"{icon} {inc.title}" + (f"\n{inc.detail}" if inc.detail else "") +
            (f"\n📍 {inc.area}" if inc.area else "") + (f"\n📷 {cams}" if cams else "") + f"\n🕒 {t:%a %d %b %H:%M:%S}")


def deliver(inc, pics, cfg):
    from django.core.mail import EmailMessage

    from apps.monitoring.models import Alert
    Alert.objects.create(level=inc.level, source="iot", title=inc.title[:160],
                         message=(inc.detail or "")[:500] + " — open Sense › Security desk")
    text = text_of(inc)
    sent = []
    for ch in channels(cfg, inc.level):
        try:
            if ch.kind == "telegram" and ch.token:
                base = f"https://api.telegram.org/bot{ch.token}"
                if len(pics) == 1:
                    requests.post(f"{base}/sendPhoto", timeout=20, data={"chat_id": ch.target, "caption": text[:1000]},
                                  files={"photo": ("camera.jpg", pics[0][1], "image/jpeg")})
                elif pics:
                    import json
                    media = [{"type": "photo", "media": f"attach://p{i}", **({"caption": text[:1000]} if i == 0 else {})}
                             for i in range(len(pics[:10]))]
                    requests.post(f"{base}/sendMediaGroup", timeout=30,
                                  data={"chat_id": ch.target, "media": json.dumps(media)},
                                  files={f"p{i}": (f"p{i}.jpg", p[1], "image/jpeg") for i, p in enumerate(pics[:10])})
                else:
                    requests.post(f"{base}/sendMessage", timeout=15, json={"chat_id": ch.target, "text": text})
            elif ch.kind == "email":
                m = EmailMessage(f"{inc.get_level_display()}: {inc.title}", text, None, [ch.target])
                for name, img in pics:
                    m.attach(f"{name}-{timezone.localtime(inc.created):%Y%m%d-%H%M%S}.jpg", img, "image/jpeg")
                m.send(fail_silently=True)
            elif ch.kind in ("webhook", "sms"):
                body = {"level": inc.level, "source": "iot", "title": inc.title, "detail": inc.detail,
                        "area": inc.area, "at": inc.created.isoformat(), "incident": str(inc.pk), "text": text}
                if ch.kind == "webhook":
                    body["pictures"] = [{"camera": n, "jpeg_base64": base64.b64encode(i).decode()}
                                        for n, i in pics if len(i) < 400_000][:4]
                requests.post(ch.target, json=body, timeout=15,
                              headers={"Authorization": f"Bearer {ch.token}"} if ch.token else {})
            sent.append(str(ch))
        except Exception as exc:
            log.warning("incident to %s failed: %s", ch, exc)
    from ..models import Incident
    Incident.objects.filter(pk=inc.pk).update(delivered=sent)


def acknowledge(inc, who, note=""):
    from ..models import Incident, Thing
    Incident.objects.filter(pk=inc.pk).update(acknowledged_at=timezone.now(), acknowledged_by=who[:120],
                                              note=note or inc.note)
    if inc.thing_id:
        Thing.objects.filter(pk=inc.thing_id).update(alarm_active=False)
    if inc.cctv_events:
        try:
            from apps.cctv.models import Event
            Event.objects.filter(pk__in=inc.cctv_events, acknowledged_at=None).update(
                acknowledged_at=timezone.now(), acknowledged_by=who[:120])
        except Exception:
            pass
