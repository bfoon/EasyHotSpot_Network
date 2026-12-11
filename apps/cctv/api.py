"""
CCTV API — /api/v1/cctv/…  One API for the web pages (signed-in session + CSRF), the phone app (through its private
tunnel: "Authorization: Link <token>") and scripts ("Authorization: Token <api token>").

Who may do what:
  * administrators: everything (cameras, storage, settings);
  * CCTV operators (role "CCTV & alarms only") and read-only accounts: watch, play back, search, cases; operators
    also acknowledge alarms, arm / disarm and use PTZ.
"""
import datetime
import functools
import json
import re
import subprocess
import time

from django.core import signing
from django.core.cache import cache
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse, StreamingHttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt

from apps.core.models import audit, role_of

from . import brands, control, integrity, storage
from .models import (ARM_MODES, EVENT_KINDS, ArmSchedule, Camera, Case, CctvSettings, Event, Exhibit, FloorPlan,
                     PlanCamera, Recording, Storage, Zone)
from .nvr import ffmpeg as ff
from .services import alarms, cameras as camsvc, evidence, search

VIEW_ROLES = ("superadmin", "admin", "cctv", "viewer")
ACT_ROLES = ("superadmin", "admin", "cctv")
ADMIN_ROLES = ("superadmin", "admin")


class ApiError(Exception):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


# ------------------------------------------------------------------ plumbing
def api(*methods, admin=False, act=False):
    def deco(fn):
        @csrf_exempt
        @functools.wraps(fn)
        def view(request, *a, **kw):
            from apps.files.api import _authenticate
            if request.method not in methods + (("HEAD",) if "GET" in methods else ()):
                return JsonResponse({"error": "method not allowed"}, status=405)
            user, err = _authenticate(request)
            if user is None:
                return JsonResponse({"error": err}, status=401)
            role = role_of(user)
            request.cuser, request.crole = user, role
            if role not in VIEW_ROLES:
                return JsonResponse({"error": "Your account has no access to the cameras."}, status=403)
            if admin and role not in ADMIN_ROLES:
                return JsonResponse({"error": "Only an administrator can do that."}, status=403)
            if act and role not in ACT_ROLES and request.method != "GET":
                return JsonResponse({"error": "Your account can only watch."}, status=403)
            try:
                out = fn(request, *a, **kw)
            except ApiError as e:
                return JsonResponse({"error": str(e)}, status=e.status)
            except (control.ControlError, camsvc.CameraError, storage.StorageError, evidence.EvidenceError,
                    ValueError) as e:
                return JsonResponse({"error": str(e)}, status=400)
            except (Camera.DoesNotExist, Event.DoesNotExist, Case.DoesNotExist, Exhibit.DoesNotExist,
                    FloorPlan.DoesNotExist, Storage.DoesNotExist, Recording.DoesNotExist, Http404):
                return JsonResponse({"error": "Not found."}, status=404)
            if isinstance(out, (HttpResponse, StreamingHttpResponse)):
                return out
            return JsonResponse(out, safe=False)
        return view
    return deco


def _data(request):
    if request.content_type == "application/json":
        try:
            return json.loads(request.body or b"{}")
        except (ValueError, UnicodeDecodeError):
            raise ApiError("Bad JSON.") from None
    return request.POST


def _who(request):
    u = request.cuser
    return (u.get_full_name() or u.username) + (" (app)" if getattr(request, "via", "") == "app" else "")


def _dt(v, default=None):
    if not v:
        return default
    if isinstance(v, (int, float)) or re.match(r"^\d{9,13}(\.\d+)?$", str(v)):
        x = float(v)
        return datetime.datetime.fromtimestamp(x / 1000 if x > 1e11 else x, tz=datetime.timezone.utc)
    d = parse_datetime(str(v))
    if d is None:
        try:
            d = datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except ValueError:
            raise ApiError(f"Bad time: {v}") from None
    return d if timezone.is_aware(d) else timezone.make_aware(d)


def _cam(cid):
    return Camera.objects.get(pk=cid) if len(str(cid)) > 12 else Camera.objects.get(slug=cid)


def _iso(d):
    return d.isoformat() if d else None


def is_admin(request):
    return request.crole in ADMIN_ROLES


def stream_token(user, hours=6):
    return signing.dumps({"u": user.pk}, salt="cctv-stream", compress=True), hours * 3600


def check_stream_token(token, max_age=6 * 3600):
    try:
        return signing.loads(token, salt="cctv-stream", max_age=max_age).get("u")
    except signing.BadSignature:
        return None


def engine_state():
    hb = cache.get("cctv:nvr") or {}
    return {"nvr": bool(hb and time.time() - hb.get("at", 0) < 60), **(hb.get("engine") or {"running": False})}


# ------------------------------------------------------------------ overview
@api("GET")
def me(request):
    cfg = CctvSettings.get()
    tok, ttl = stream_token(request.cuser)
    return {"user": request.cuser.username, "role": request.crole, "admin": is_admin(request),
            "can_act": request.crole in ACT_ROLES, "mode": alarms.effective_mode(cfg), "modes": ARM_MODES,
            "arm_until": _iso(cfg.arm_until), "pin": bool(cfg.arm_pin_hash), "engine": engine_state(),
            "sound": cfg.browser_sound, "token": tok, "token_ttl": ttl, "kinds": EVENT_KINDS,
            "rtc_base": "/cctv/rtc/api/", "now": timezone.now().isoformat()}


@api("GET")
def overview(request):
    cfg = CctvSettings.get()
    cams = list(Camera.objects.prefetch_related("zones"))
    since = timezone.now() - datetime.timedelta(hours=24)
    by_kind = dict(Event.objects.filter(start__gte=since).values_list("kind").annotate(n=Count("id")))
    open_alarms = Event.objects.filter(alarm=True, acknowledged_at=None, false_alarm=False).count()
    sts = [storage.storage_json(s) for s in Storage.objects.exclude(status="retired")]
    return {"cameras": [camsvc.camera_json(c) for c in cams], "mode": alarms.effective_mode(cfg),
            "events_24h": by_kind, "alarms_open": open_alarms, "storage": sts, "engine": engine_state(),
            "groups": sorted({c.location for c in cams if c.location})}


# ------------------------------------------------------------------ cameras
@api("GET", "POST", act=True)
def cameras(request):
    if request.method == "GET":
        full = is_admin(request) and request.GET.get("full")
        return {"cameras": [camsvc.camera_json(c, full=bool(full)) for c in Camera.objects.prefetch_related("zones")]}
    if not is_admin(request):
        raise ApiError("Only an administrator can add cameras.", 403)
    d = _data(request)
    cam = Camera(name=(d.get("name") or "Camera").strip()[:80], location=(d.get("location") or "").strip()[:80],
                 order=Camera.objects.count())
    _update_camera(cam, d, created=True)
    audit(request, "cctv_camera_add", cam, host=cam.host, brand=cam.brand)
    return {"camera": camsvc.camera_json(cam, full=True)}


FIELDS = {"name": str, "location": str, "enabled": bool, "brand": str, "host": str, "http_port": int, "rtsp_port": int,
          "onvif_port": int, "channel": int, "username": str, "record_mode": str, "record_audio": bool,
          "keep_days": int, "keep_event_days": int, "detect": bool, "sensitivity": int, "min_area": float,
          "detect_sound": bool, "sound_db": float, "night_mode": str, "ir_light": str, "rotate": int,
          "siren_on_alarm": bool, "light_on_alarm": bool, "source": str}


def _update_camera(cam, d, created=False):
    for k, cast in FIELDS.items():
        if k in d and d[k] is not None:
            v = d[k]
            if cast in (int, float) and str(v).strip() == "":
                continue                                   # an empty box keeps the value (or the default)
            try:
                setattr(cam, k, cast(v) if cast is not bool else bool(v))
            except (TypeError, ValueError):
                raise ApiError(f"“{v}” is not a number ({k.replace('_', ' ')}).") from None
    if cam.record_mode not in {m for m, _ in Camera._meta.get_field("record_mode").choices}:
        raise ApiError("Unknown recording mode.")
    cam.sensitivity = max(1, min(10, cam.sensitivity))
    if "password" in d and d["password"] not in (None, "••••••"):
        cam.set_password(d["password"])
    for k in ("main_url", "sub_url", "snapshot_url"):
        v = (d.get(k) or "").strip()
        if v and "•" not in v:
            setattr(cam, k, v[:500])
        elif k in d and not v and not created:
            setattr(cam, k, "")
    if "objects" in d:
        cam.look_for = [o for o in d["objects"] if o in ("person", "vehicle", "animal")]
    if "arm_modes" in d:
        cam.arm_modes = [m for m in d["arm_modes"] if m in ("home", "away", "night")]
    if "alarm_on" in d:
        from .models import ALARMABLE
        cam.alarm_on = [k for k in d["alarm_on"] if k in ALARMABLE]
    if "record_hours" in d and isinstance(d["record_hours"], list):
        cam.record_hours = [[bool(h) for h in (day or [])[:24]] for day in d["record_hours"][:7]]
    for k in ("night_from", "night_to"):
        if k in d:
            setattr(cam, k, datetime.time.fromisoformat(d[k]) if d[k] else None)
    if "storage" in d:
        cam.storage = Storage.objects.filter(pk=d["storage"]).first() if d["storage"] else None
    if d.get("probe"):
        camsvc.apply_probe(cam, d["probe"])
    elif created and not cam.main_url:
        pr = camsvc.probe({**d, "password": d.get("password", "")})
        if not pr.get("ok"):
            raise ApiError(pr.get("error") or "The camera did not answer.")
        camsvc.apply_probe(cam, pr)
    if not cam.main_url:
        raise ApiError("The camera has no stream address yet — test it first.")
    if created and not cam.arm_modes:
        cam.arm_modes = ["away", "night"]
    cam.save()
    if created and cam.device_id is None and cam.host:
        try:
            from apps.devices.models import Device
            dev = Device.objects.filter(ip=cam.host).first()
            if dev is None and re.match(r"^\d+\.\d+\.\d+\.\d+$", cam.host):
                dev = Device.objects.create(name=cam.name, kind="camera", ip=cam.host,
                                            vendor=(cam.info or {}).get("maker", "")[:60],
                                            model=(cam.info or {}).get("model", "")[:80])
            Camera.objects.filter(pk=cam.pk).update(device=dev)
        except Exception:
            pass
    return cam


@api("GET", "POST", "DELETE", act=True)
def camera(request, cid):
    cam = _cam(cid)
    if request.method == "GET":
        return {"camera": camsvc.camera_json(cam, full=is_admin(request))}
    if not is_admin(request):
        raise ApiError("Only an administrator can change cameras.", 403)
    if request.method == "DELETE":
        audit(request, "cctv_camera_delete", cam)
        if request.GET.get("keep") != "1":
            for r in Recording.objects.filter(camera=cam, deleted_at=None, protected=False).select_related("storage"):
                storage.delete_recording(r, "removed")
        cam.enabled = False
        cam.save(update_fields=["enabled", "updated"])
        if not Recording.objects.filter(camera=cam, protected=True).exists():
            cam.delete()
        return {"ok": True}
    d = _data(request)
    _update_camera(cam, d)
    audit(request, "cctv_camera_edit", cam, fields=sorted(k for k in d if k != "password"))
    return {"camera": camsvc.camera_json(cam, full=True)}


@api("POST", admin=True)
def camera_order(request):
    for i, cid in enumerate(_data(request).get("ids") or []):
        Camera.objects.filter(pk=cid).update(order=i)
    return {"ok": True}


@api("POST", act=True)
def camera_action(request, cid):
    cam = _cam(cid)
    d = _data(request)
    a = d.get("action")
    admin_only = {"restart", "night", "clock", "reboot", "record", "presets_save", "light", "siren", "refresh"}
    if a in admin_only and not is_admin(request) and a not in ("light", "siren"):
        raise ApiError("Only an administrator can do that.", 403)
    if a == "restart":
        cache.set(f"cctv:cmd:{cam.slug}", "restart", 120)
        return {"ok": True, "message": "Reconnecting"}
    if a == "night":
        mode = d.get("mode")
        if mode not in dict(Camera.NIGHT):
            raise ApiError("Unknown night mode.")
        cam.night_mode = mode
        cam.save(update_fields=["night_mode", "updated"])
        want = control.wanted_night(cam)
        how = control.night(cam, want)
        Camera.objects.filter(pk=cam.pk).update(night_state=want)
        return {"ok": True, "state": want, "via": how}
    if a == "ptz":
        r = control.ptz(cam, d.get("op", "move"), float(d.get("x") or 0), float(d.get("y") or 0),
                        float(d.get("zoom") or 0), d.get("preset"), d.get("name"))
        if d.get("op") in ("presets", "save"):
            presets = control.ptz(cam, "presets")
            cam.caps = dict(cam.caps or {}, presets=presets)
            Camera.objects.filter(pk=cam.pk).update(caps=cam.caps)
            return {"presets": presets}
        return {"ok": True, "result": r}
    if a == "light":
        control.light(cam, bool(d.get("on")))
        return {"ok": True}
    if a == "siren":
        control.siren(cam, bool(d.get("on")))
        audit(request, "cctv_siren", cam, on=bool(d.get("on")))
        return {"ok": True}
    if a == "clock":
        from apps.network.models import Network
        ntp = None
        try:
            n = next((n for n in Network.objects.all() if n.zone in ("lan", "mgmt")), None)
            ntp = n.cidr.split("/")[0] if n else None
        except Exception:
            pass
        control.set_clock(cam, ntp)
        return {"ok": True, "message": "The camera's clock now follows the box"}
    if a == "reboot":
        control.reboot(cam)
        audit(request, "cctv_camera_reboot", cam)
        return {"ok": True}
    if a == "arm":
        v = d.get("armed")
        cam.armed_override = None if v in (None, "auto") else bool(v)
        cam.save(update_fields=["armed_override", "updated"])
        audit(request, "cctv_arm_camera", cam, armed=v)
        return {"ok": True, "armed": cam.armed()}
    if a == "record":
        cam.record_mode = d.get("mode") or cam.record_mode
        cam.save(update_fields=["record_mode", "updated"])
        return {"ok": True}
    if a == "bookmark":
        when = _dt(d.get("at"), timezone.now())
        e = Event(camera=cam, kind="bookmark", start=when, end=when, label=(d.get("note") or "Bookmark")[:200],
                  note=d.get("note") or "", starred=True, storage=storage.for_camera(cam))
        e.index_text()
        e.save()
        return {"event": event_json(e)}
    if a == "alarm":
        e = Event(camera=cam, kind="manual", label=(d.get("note") or "Manual alarm")[:200], armed=True,
                  end=timezone.now(), storage=storage.for_camera(cam))
        e.index_text()
        e.save()
        alarms.raise_alarm(str(e.pk))
        return {"event": event_json(e)}
    if a == "refresh":
        pr = camsvc.probe({"brand": cam.brand, "host": cam.host, "username": cam.username, "password": cam.get_password(),
                           "rtsp_port": cam.rtsp_port, "http_port": cam.http_port, "onvif_port": cam.onvif_port,
                           "channel": cam.channel, "main_url": "" if cam.source in ("onvif", "brand") else cam.main_url,
                           "sub_url": "" if cam.source in ("onvif", "brand") else cam.sub_url})
        if pr.get("ok"):
            camsvc.apply_probe(cam, pr)
            cam.save()
        return {"ok": bool(pr.get("ok")), "probe": _public_probe(pr), "camera": camsvc.camera_json(cam, full=True)}
    raise ApiError("Unknown action.")


@api("POST", admin=True)
def zones(request, cid):
    cam = _cam(cid)
    rows = _data(request).get("zones") or []
    keep = []
    for z in rows[:40]:
        kind = z.get("kind", "motion")
        if kind not in dict(Zone.KIND):
            continue
        pts = [[max(0.0, min(1.0, float(p[0]))), max(0.0, min(1.0, float(p[1])))] for p in (z.get("points") or [])][:32]
        if (kind == "line" and len(pts) < 2) or (kind != "line" and len(pts) < 3):
            continue
        obj = Zone.objects.filter(pk=z.get("id"), camera=cam).first() if z.get("id") else None
        obj = obj or Zone(camera=cam)
        obj.name = (z.get("name") or dict(Zone.KIND)[kind])[:60]
        obj.kind, obj.points = kind, pts[:2] if kind == "line" else pts
        obj.only = [o for o in z.get("objects") or [] if o in ("person", "vehicle", "animal")]
        obj.direction = z.get("direction") if z.get("direction") in ("any", "ab", "ba") else "any"
        obj.loiter_seconds = max(3, min(3600, int(z.get("loiter_seconds") or 20)))
        obj.alarm, obj.enabled = bool(z.get("alarm", True)), bool(z.get("enabled", True))
        obj.color = (z.get("color") or obj.color)[:9]
        obj.save()
        keep.append(obj.pk)
    Zone.objects.filter(camera=cam).exclude(pk__in=keep).delete()
    Camera.objects.filter(pk=cam.pk).update(updated=timezone.now())
    return {"zones": [camsvc.zone_json(z) for z in cam.zones.all()]}


def _jpeg(data, max_age=1):
    r = HttpResponse(data, content_type="image/jpeg")
    r["Cache-Control"] = f"private, max-age={max_age}"
    return r


@api("GET")
def snapshot(request, cid):
    """The picture now: from the engine, the analyser's last frame, the camera's own snapshot, or ffmpeg."""
    from .nvr import engine as eng
    from .nvr.worker import live_dir
    cam = _cam(cid)
    sub = request.GET.get("size") == "small"
    key = f"cctv:snap:{cam.slug}:{int(sub)}"
    hit = cache.get(key)
    if hit:
        return _jpeg(hit)
    data = eng.frame_jpeg(cam.stream_sub if sub else cam.stream, timeout=4) if engine_state().get("running") else None
    if not data:
        p = live_dir() / f"{cam.slug}.jpg"
        if p.exists() and time.time() - p.stat().st_mtime < 6:
            data = p.read_bytes()
    if not data and cam.snapshot_url:
        try:
            data = control.snapshot(cam, timeout=4)
        except control.ControlError:
            data = None
    if not data and cam.main_url and not cam.main_url.startswith("/dev/"):
        try:
            data = ff.grab(cam.sub_url or cam.main_url, width=640 if sub else None, timeout=10)
        except Exception:
            data = None
    if not data:
        raise ApiError("No picture from this camera right now.", 503)
    from .services.privacy import mask_jpeg
    data = mask_jpeg(cam, data)
    cache.set(key, data, 1)
    return _jpeg(data)


@api("POST", admin=True)
def probe(request):
    d = _data(request)
    if d.get("camera") and not d.get("password"):
        d["password"] = _cam(d["camera"]).get_password()
    return {"probe": _public_probe(camsvc.probe(d), full=True)}


def _public_probe(p, full=False):
    out = {k: v for k, v in p.items() if k not in ("main_url", "sub_url", "snapshot_url")}
    if full:                    # an administrator's own camera: the add step sends these back
        out.update(main_url=p.get("main_url", ""), sub_url=p.get("sub_url", ""), snapshot_url=p.get("snapshot_url", ""))
    out["main_shown"], out["sub_shown"] = brands.redact(p.get("main_url")), brands.redact(p.get("sub_url"))
    if out.get("onvif") and isinstance(out["onvif"], dict):
        out["onvif"] = {k: v for k, v in out["onvif"].items() if k in ("info", "mac", "clock", "error", "port", "ptz",
                                                                       "ir_modes", "relays", "audio_out", "audio_in")}
    return out


@api("POST", admin=True)
def discover(request):
    from .discovery import discover as run
    return {"found": run(wait=float(_data(request).get("wait") or 3))}


@api("GET")
def brand_list(request):
    return {"brands": brands.public()}


# ------------------------------------------------------------------ recordings & timeline
def _cam_ids(request):
    ids = [c for c in (request.GET.get("cameras") or "").split(",") if c]
    qs = Camera.objects.all()
    if ids:
        qs = qs.filter(Q(pk__in=[i for i in ids if len(i) > 12]) | Q(slug__in=ids))
    return list(qs.values_list("pk", flat=True))


@api("GET")
def timeline(request):
    """Recordings (merged into runs) and events per camera between two times."""
    end = _dt(request.GET.get("end"), timezone.now())
    start = _dt(request.GET.get("start"), end - datetime.timedelta(hours=24))
    if (end - start).days > 31:
        raise ApiError("At most 31 days at once.")
    out = {}
    for cid in _cam_ids(request):
        runs = []
        for s, e, mot, ev in (Recording.objects.filter(camera_id=cid, deleted_at=None, end__gt=start, start__lt=end)
                              .order_by("start").values_list("start", "end", "motion", "events")):
            kind = "event" if ev else ("motion" if mot > 0 else "rec")
            if runs and (s - runs[-1]["e"]).total_seconds() < 3 and runs[-1]["k"] == kind:
                runs[-1]["e"] = e
            else:
                runs.append({"s": s, "e": e, "k": kind})
        evs = Event.objects.filter(camera_id=cid, start__lt=end).filter(Q(end__gt=start) | Q(end=None, start__gte=start)
                                                                       | Q(start__gte=start)).order_by("start")[:3000]
        out[str(cid)] = {"rec": [{"s": _iso(r["s"]), "e": _iso(r["e"]), "k": r["k"]} for r in runs],
                         "events": [{"id": str(e.pk), "k": e.kind, "s": _iso(e.start), "e": _iso(e.end or e.start),
                                     "a": e.alarm, "l": e.label, "sc": e.score} for e in evs]}
    return {"start": _iso(start), "end": _iso(end), "cameras": out}


@api("GET")
def play(request):
    """Which recording holds this moment (or the next one after it), and where in it."""
    cam = _cam(request.GET.get("camera"))
    t = _dt(request.GET.get("t"), timezone.now())
    direction = request.GET.get("dir", "at")
    qs = Recording.objects.filter(camera=cam, deleted_at=None)
    if direction == "next":
        r = qs.filter(start__gte=t).order_by("start").first()
    elif direction == "prev":
        r = qs.filter(end__lte=t).order_by("-start").first()
    else:
        r = qs.filter(start__lte=t, end__gt=t).order_by("-start").first() or qs.filter(start__gt=t).order_by("start").first()
    if not r:
        return {"recording": None}
    offset = max(0.0, (t - r.start).total_seconds()) if r.start <= t else 0.0
    return {"recording": rec_json(r), "offset": round(offset, 3)}


def rec_json(r):
    return {"id": r.id, "start": _iso(r.start), "end": _iso(r.end), "duration": round(r.duration, 3), "codec": r.codec,
            "width": r.width, "height": r.height, "audio": r.has_audio, "size": r.size, "sha256": r.sha256,
            "url": f"/api/v1/cctv/recordings/{r.id}/video", "h264": f"/api/v1/cctv/recordings/{r.id}/h264"}


@api("GET")
def recording_video(request, rid):
    from apps.files.api import _range
    r = Recording.objects.select_related("storage", "camera").get(pk=rid, deleted_at=None)
    p = r.file()
    if not p or not p.exists():
        raise ApiError("The file of this recording is missing.", 410)
    size = p.stat().st_size
    rng = _range(request.META.get("HTTP_RANGE"), size)
    if rng == "bad":
        resp = HttpResponse(status=416)
        resp["Content-Range"] = f"bytes */{size}"
        return resp
    a, b = rng if rng else (0, size - 1)
    f = open(p, "rb")
    f.seek(a)

    def gen(left=b - a + 1):
        try:
            while left > 0:
                chunk = f.read(min(256 * 1024, left))
                if not chunk:
                    break
                left -= len(chunk)
                yield chunk
        finally:
            f.close()
    resp = StreamingHttpResponse(gen(), status=206 if rng else 200, content_type="video/mp4")
    resp["Content-Length"] = str(b - a + 1)
    if rng:
        resp["Content-Range"] = f"bytes {a}-{b}/{size}"
    resp["Accept-Ranges"] = "bytes"
    resp["Cache-Control"] = "private, max-age=86400"
    resp["X-Accel-Buffering"] = "no"
    if request.GET.get("download"):
        t = timezone.localtime(r.start)
        resp["Content-Disposition"] = f'attachment; filename="{r.camera.slug}-{t:%Y%m%d-%H%M%S}.mp4"'
    return resp


@api("GET")
def recording_h264(request, rid):
    """A browser-playable copy made on the fly (for H.265 recordings on browsers that cannot play them)."""
    r = Recording.objects.select_related("storage").get(pk=rid, deleted_at=None)
    p = r.file()
    if not p or not p.exists():
        raise ApiError("The file of this recording is missing.", 410)
    proc = subprocess.Popen(ff.transcode_h264(p, float(request.GET.get("t") or 0)), stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)

    def gen():
        try:
            while True:
                b = proc.stdout.read(128 * 1024)
                if not b:
                    break
                yield b
        finally:
            proc.kill()
    resp = StreamingHttpResponse(gen(), content_type="video/mp4")
    resp["X-Accel-Buffering"] = "no"
    return resp


@api("GET")
def thumb(request):
    """A small picture of a camera at a moment in the past (timeline hover, studio)."""
    cam = _cam(request.GET.get("camera"))
    t = _dt(request.GET.get("t"))
    r = Recording.objects.filter(camera=cam, deleted_at=None, start__lte=t, end__gt=t).select_related("storage").first()
    if not r:
        raise ApiError("No recording at that moment.", 404)
    key = f"cctv:thumb:{r.id}:{int((t - r.start).total_seconds())}:{request.GET.get('w', 320)}"
    data = cache.get(key)
    if not data:
        data = ff.thumb_at(r.file(), (t - r.start).total_seconds(), width=min(1920, int(request.GET.get("w") or 320)))
        cache.set(key, data, 600)
    return _jpeg(data, 3600)


@api("POST", act=True)
def verify(request):
    d = _data(request)
    cam = _cam(d.get("camera"))
    return integrity.verify(cam, _dt(d.get("start")), _dt(d.get("end")), files=bool(d.get("files", True)))


# ------------------------------------------------------------------ events & search
def event_json(e):
    return {"id": str(e.pk), "camera": str(e.camera_id), "camera_name": e.camera.name, "kind": e.kind,
            "kind_label": e.get_kind_display(), "start": _iso(e.start), "end": _iso(e.end), "label": e.label,
            "score": e.score, "attrs": e.attrs or {}, "zone": e.zone.name if e.zone_id and e.zone else "",
            "armed": e.armed, "alarm": e.alarm, "ack": _iso(e.acknowledged_at), "ack_by": e.acknowledged_by,
            "false_alarm": e.false_alarm, "starred": e.starred, "note": e.note, "caption": e.caption,
            "snapshot": f"/api/v1/cctv/events/{e.pk}/snapshot.jpg" if e.snapshot else None,
            "crop": f"/api/v1/cctv/events/{e.pk}/crop.jpg" if e.crop else None}


@api("GET")
def events(request):
    g = request.GET
    q = (g.get("q") or "").strip()
    f = search.parse(q) if q else {"objects": set(), "kinds": set(), "upper": set(), "lower": set(), "color": set(),
                                   "any_color": set(), "words": [], "chips": []}
    if g.get("kinds"):
        f["kinds"] = set(k for k in g["kinds"].split(",") if k in dict(EVENT_KINDS)) | f["kinds"]
    for part in ("upper", "lower", "color"):
        if g.get(part):
            f[part] = set(g[part].split(",")) | f[part]
    if g.get("objects"):
        f["objects"] = set(g["objects"].split(",")) | f["objects"]
    if g.get("start"):
        f["start"] = _dt(g["start"])
    if g.get("end"):
        f["end"] = _dt(g["end"])
    if g.get("alarm") == "1":
        f["alarm"] = True
    cams = _cam_ids(request) if g.get("cameras") else None
    extra = {}
    if g.get("starred") == "1":
        extra["starred"] = True
    if g.get("open") == "1":
        extra.update(alarm=True, acknowledged_at=None, false_alarm=False)
    page = max(0, int(g.get("page") or 0))
    size = min(200, int(g.get("size") or 60))
    rows, total = search.run(f, cameras=cams, limit=size, offset=page * size, extra=extra)
    chips = [{"k": k, "v": v} for k, v in f.get("chips") or []]
    return {"events": [dict(event_json(e), match=round(s, 2)) for s, e in rows], "total": total, "chips": chips,
            "page": page, "size": size}


@api("GET", "POST", act=True)
def event(request, eid):
    e = Event.objects.select_related("camera", "zone").get(pk=eid)
    if request.method == "GET":
        out = event_json(e)
        r = Recording.objects.filter(camera=e.camera, deleted_at=None, start__lte=e.start, end__gt=e.start).first()
        out["recording"] = rec_json(r) if r else None
        return {"event": out}
    d = _data(request)
    a = d.get("action")
    who = _who(request)
    if a == "ack":
        e.acknowledged_at, e.acknowledged_by = timezone.now(), who
    elif a == "false":
        e.false_alarm, e.acknowledged_at, e.acknowledged_by = True, timezone.now(), who
    elif a == "star":
        e.starred = bool(d.get("on", True))
    elif a == "note":
        e.note = (d.get("note") or "")[:2000]
    elif a == "describe":
        from .services.vision import describe
        describe(e, force=True)
        e.refresh_from_db()
        return {"event": event_json(e)}
    else:
        raise ApiError("Unknown action.")
    e.index_text()
    e.save()
    return {"event": event_json(e)}


@api("GET")
def event_picture(request, eid, which):
    e = Event.objects.select_related("storage").get(pk=eid)
    data = alarms.picture(e, crop=(which == "crop"))
    if not data:
        raise ApiError("No picture.", 404)
    return _jpeg(data, 86400)


@api("GET")
def event_similar(request, eid):
    e = Event.objects.get(pk=eid)
    return {"events": [dict(event_json(x), match=round(s, 2)) for s, x in search.similar(e)]}


@api("POST", act=True)
def describe_batch(request):
    from .tasks import describe_events
    ids = [str(i) for i in (_data(request).get("ids") or [])][:50]
    describe_events.delay(ids)
    return {"ok": True, "queued": len(ids)}


@api("GET", "POST", act=True)
def alarm_inbox(request):
    if request.method == "POST":
        d = _data(request)
        if d.get("action") == "ack_all":
            n = Event.objects.filter(alarm=True, acknowledged_at=None).update(acknowledged_at=timezone.now(),
                                                                                acknowledged_by=_who(request))
            return {"ok": True, "acknowledged": n}
        raise ApiError("Unknown action.")
    since = _dt(request.GET.get("since"), timezone.now() - datetime.timedelta(minutes=2))
    new = Event.objects.filter(alarm=True, start__gt=since).select_related("camera", "zone").order_by("start")[:20]
    openq = Event.objects.filter(alarm=True, acknowledged_at=None, false_alarm=False)
    return {"now": timezone.now().isoformat(), "new": [event_json(e) for e in new], "open": openq.count(),
            "mode": alarms.effective_mode()}


# ------------------------------------------------------------------ arming
@api("GET", "POST", act=True)
def arm(request):
    cfg = CctvSettings.get()
    if request.method == "POST":
        d = _data(request)
        mode = d.get("mode")
        if mode == "disarmed" and cfg.arm_pin_hash and is_admin(request) is False:
            from django.contrib.auth.hashers import check_password
            if not check_password(str(d.get("pin") or ""), cfg.arm_pin_hash):
                raise ApiError("Wrong PIN.", 403)
        until = None
        if d.get("minutes"):
            until = timezone.now() + datetime.timedelta(minutes=int(d["minutes"]))
        elif d.get("until"):
            until = _dt(d["until"])
        alarms.set_mode(mode, _who(request), until)
        audit(request, "cctv_arm", None, mode=mode, until=_iso(until))
        cfg = CctvSettings.get()
    cams = list(Camera.objects.filter(enabled=True))
    return {"mode": alarms.effective_mode(cfg), "set_mode": cfg.arm_mode, "until": _iso(cfg.arm_until),
            "changed_at": _iso(cfg.arm_changed_at), "changed_by": cfg.arm_changed_by, "modes": ARM_MODES,
            "scheduled": alarms.scheduled_mode(), "armed_cameras": [str(c.pk) for c in cams if c.armed()],
            "schedules": [schedule_json(s) for s in ArmSchedule.objects.all()], "pin": bool(cfg.arm_pin_hash)}


def schedule_json(s):
    return {"id": str(s.pk), "name": s.name, "mode": s.mode, "days": s.days, "start": s.start.strftime("%H:%M"),
            "end": s.end.strftime("%H:%M"), "enabled": s.enabled}


@api("POST", admin=True)
def schedules(request):
    keep = []
    for s in (_data(request).get("schedules") or [])[:30]:
        obj = ArmSchedule.objects.filter(pk=s.get("id")).first() if s.get("id") else None
        obj = obj or ArmSchedule()
        obj.name = (s.get("name") or "Schedule")[:60]
        obj.mode = s.get("mode") if s.get("mode") in dict(ARM_MODES) else "away"
        obj.days = sorted({int(x) for x in s.get("days") or [] if 0 <= int(x) <= 6})
        obj.start, obj.end = datetime.time.fromisoformat(s["start"]), datetime.time.fromisoformat(s["end"])
        obj.enabled = bool(s.get("enabled", True))
        obj.save()
        keep.append(obj.pk)
    ArmSchedule.objects.exclude(pk__in=keep).delete()
    alarms.follow_schedule()
    return {"schedules": [schedule_json(s) for s in ArmSchedule.objects.all()]}


# ------------------------------------------------------------------ storage
@api("GET", "POST", admin=True)
def storage_list(request):
    if request.method == "GET":
        storage.default_storage()
        return {"storage": [storage.storage_json(s) for s in Storage.objects.all()]}
    d = _data(request)
    kind = d.get("kind")
    if kind == "disk":
        st = storage.add_disk(d.get("name"), d.get("device"), bool(d.get("erase")), d.get("confirm_size"))
    elif kind in ("smb", "nfs"):
        st = storage.add_share(d.get("name"), kind, (d.get("source") or "").strip(), d.get("username", ""),
                               d.get("password", ""), d.get("domain", ""), d.get("version", ""))
    elif kind == "files":
        st = storage.add_files_drive(d.get("name"), d.get("drive"))
    else:
        st = storage.add_local(d.get("name"), d.get("path"))
    audit(request, "cctv_storage_add", st, kind=st.kind, source=st.source)
    return {"storage": storage.storage_json(st)}


@api("POST", admin=True)
def storage_action(request, sid):
    st = Storage.objects.get(pk=sid)
    d = _data(request)
    a = d.get("action")
    if a == "check":
        storage.check(st)
    elif a == "default":
        storage.make_default(st)
    elif a == "retire":
        storage.retire(st)
        audit(request, "cctv_storage_remove", st)
    elif a == "update":
        st.name = (d.get("name") or st.name)[:60]
        st.reserve_gb = max(0, int(d.get("reserve_gb", st.reserve_gb)))
        st.max_pct = max(50, min(99, int(d.get("max_pct", st.max_pct))))
        st.save()
    elif a == "clean":
        storage.retention()
    else:
        raise ApiError("Unknown action.")
    return {"storage": storage.storage_json(st)}


@api("GET", admin=True)
def disks(request):
    return {"disks": storage.disks()}


@api("GET", admin=True)
def files_drives(request):
    from apps.files.models import Drive
    return {"drives": [{"id": str(d.pk), "name": d.name, "path": d.path, "kind": d.get_kind_display(), "status": d.status}
                       for d in Drive.objects.exclude(status="retired")]}


# ------------------------------------------------------------------ floor plans
def plan_json(p, full=True):
    out = {"id": str(p.pk), "name": p.name, "building": p.building, "level": p.level, "width": p.width,
           "height": p.height, "meters": p.meters, "image": f"/api/v1/cctv/plans/{p.pk}/image" if p.image else None,
           "updated": _iso(p.updated)}
    if full:
        out["shapes"] = p.shapes or []
        out["cameras"] = [{"camera": str(pc.camera_id), "x": pc.x, "y": pc.y, "angle": pc.angle, "fov": pc.fov,
                           "range": pc.range} for pc in p.cameras.all()]
    return out


def _plans_dir():
    from pathlib import Path

    from django.conf import settings
    d = Path(settings.DATA_DIR) / "cctv" / "plans"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _save_plan_image(p, up):
    import io as _io

    from PIL import Image
    raw = up.read(40 * 1024 * 1024 + 1)
    if len(raw) > 40 * 1024 * 1024:
        raise ApiError("The plan is larger than 40 MB.")
    name = (up.name or "").lower()
    if name.endswith(".pdf") or raw[:4] == b"%PDF":
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            src = f"{td}/plan.pdf"
            open(src, "wb").write(raw)
            r = subprocess.run(["pdftoppm", "-png", "-r", "150", "-singlefile", src, f"{td}/out"], capture_output=True,
                               timeout=120)
            if r.returncode != 0:
                raise ApiError("This PDF could not be read (is poppler-utils installed?).")
            raw = open(f"{td}/out.png", "rb").read()
    if name.endswith(".svg") or raw.lstrip()[:5] in (b"<?xml", b"<svg "):
        raise ApiError("Save the SVG as PNG or PDF first (SVG files can carry scripts).")
    try:
        im = Image.open(_io.BytesIO(raw))
        im.load()
    except Exception:
        raise ApiError("This is not a picture the box can read (PNG, JPG, WebP, GIF or PDF).") from None
    im = im.convert("RGB")
    if max(im.size) > 6000:
        im.thumbnail((6000, 6000))
    fn = f"{p.pk}.jpg"
    im.save(_plans_dir() / fn, "JPEG", quality=88)
    p.image, p.width, p.height = fn, im.size[0], im.size[1]


@api("GET", "POST", act=True)
def plans(request):
    if request.method == "GET":
        return {"plans": [plan_json(p) for p in FloorPlan.objects.prefetch_related("cameras")]}
    if not is_admin(request):
        raise ApiError("Only an administrator can add floor plans.", 403)
    p = FloorPlan(name=(request.POST.get("name") or "Ground floor")[:80], building=(request.POST.get("building") or "")[:80],
                  level=int(request.POST.get("level") or 0))
    p.save()
    if request.FILES.get("image"):
        try:
            _save_plan_image(p, request.FILES["image"])
        except ApiError:
            p.delete()
            raise
    else:
        p.width, p.height = 1600, 1000                       # a blank plan to draw rooms on
    p.save()
    audit(request, "cctv_plan_add", p)
    return {"plan": plan_json(p)}


@api("GET", "POST", "DELETE", act=True)
def plan(request, pid):
    p = FloorPlan.objects.get(pk=pid)
    if request.method == "GET":
        return {"plan": plan_json(p)}
    if not is_admin(request):
        raise ApiError("Only an administrator can change floor plans.", 403)
    if request.method == "DELETE":
        if p.image:
            (_plans_dir() / p.image).unlink(missing_ok=True)
        p.delete()
        return {"ok": True}
    if request.FILES.get("image"):
        _save_plan_image(p, request.FILES["image"])
        p.save()
        return {"plan": plan_json(p)}
    d = _data(request)
    for k in ("name", "building"):
        if k in d:
            setattr(p, k, (d[k] or "")[:80])
    if "level" in d:
        p.level = int(d["level"] or 0)
    if "meters" in d:
        p.meters = float(d["meters"]) if d["meters"] else None
    if "shapes" in d:
        p.shapes = d["shapes"][:200]
    p.save()
    if "cameras" in d:
        keep = []
        for c in d["cameras"][:200]:
            cam = Camera.objects.filter(pk=c.get("camera")).first()
            if not cam:
                continue
            pc, _ = PlanCamera.objects.get_or_create(plan=p, camera=cam)
            pc.x, pc.y = max(0, min(1, float(c.get("x", 0.5)))), max(0, min(1, float(c.get("y", 0.5))))
            pc.angle = float(c.get("angle", 0)) % 360
            pc.fov = max(10, min(360, float(c.get("fov", 90))))
            pc.range = max(0.02, min(1.5, float(c.get("range", 0.18))))
            pc.save()
            keep.append(pc.pk)
        PlanCamera.objects.filter(plan=p).exclude(pk__in=keep).delete()
    return {"plan": plan_json(p)}


@api("GET")
def plan_image(request, pid):
    p = FloorPlan.objects.get(pk=pid)
    path = _plans_dir() / (p.image or "-")
    if not p.image or not path.exists():
        raise ApiError("No picture.", 404)
    r = FileResponse(open(path, "rb"), content_type="image/jpeg")
    r["Cache-Control"] = "private, max-age=86400"
    return r


# ------------------------------------------------------------------ cases & evidence
def case_json(c, full=False):
    out = {"id": str(c.pk), "number": c.number, "title": c.title, "status": c.status,
           "status_label": c.get_status_display(), "incident_at": _iso(c.incident_at), "location": c.location,
           "reference": c.reference, "requested_by": c.requested_by, "created": _iso(c.created),
           "created_by": str(c.created_by or ""), "exhibits": c.exhibits.count(), "description": c.description}
    if full:
        out["exhibit_list"] = [exhibit_json(x) for x in c.exhibits.all()]
        out["custody"] = [{"at": _iso(x.at), "who": x.who, "action": x.action, "detail": x.detail, "hash": x.hash}
                          for x in c.custody.all().order_by("-at", "-id")[:300]]
        out["custody_ok"] = evidence.custody_verify(c)
    return out


def exhibit_json(x):
    return {"id": str(x.pk), "no": x.no, "kind": x.kind, "title": x.title, "camera": str(x.camera_id or ""),
            "camera_name": x.camera_name, "start": _iso(x.start), "end": _iso(x.end), "status": x.status,
            "progress": x.progress, "error": x.error, "size": x.size, "sha256": x.sha256, "edits": x.edits,
            "notes": x.notes, "integrity": {k: (x.integrity or {}).get(k) for k in ("ok", "checked", "files_checked",
                                                                                     "problems", "gaps")},
            "sources": len(x.sources or []), "file": f"/api/v1/cctv/exhibits/{x.pk}/file" if x.file else None}


@api("GET", "POST", act=True)
def cases(request):
    if request.method == "GET":
        qs = Case.objects.all()
        if request.GET.get("status"):
            qs = qs.filter(status=request.GET["status"])
        return {"cases": [case_json(c) for c in qs[:500]]}
    d = _data(request)
    c = Case.objects.create(number=Case.next_number(), title=(d.get("title") or "New case")[:160],
                            description=d.get("description") or "", location=(d.get("location") or "")[:160],
                            reference=(d.get("reference") or "")[:80], requested_by=(d.get("requested_by") or "")[:120],
                            incident_at=_dt(d.get("incident_at")), created_by=request.cuser)
    evidence.custody(c, _who(request), "case opened", c.title, getattr(request, "client_ip", ""))
    audit(request, "cctv_case_open", c)
    return {"case": case_json(c, full=True)}


@api("GET", "POST", act=True)
def case(request, cid):
    c = Case.objects.get(pk=cid)
    if request.method == "GET":
        if request.GET.get("log") != "0":
            key = f"cctv:viewed:{c.pk}:{request.cuser.pk}"
            if cache.add(key, 1, 3600):
                evidence.custody(c, _who(request), "case viewed", "", getattr(request, "client_ip", ""))
        return {"case": case_json(c, full=True)}
    d = _data(request)
    changed = []
    for k in ("title", "description", "location", "reference", "requested_by"):
        if k in d:
            setattr(c, k, (d[k] or "")[:2000 if k == "description" else 160])
            changed.append(k)
    if "incident_at" in d:
        c.incident_at = _dt(d["incident_at"])
        changed.append("incident time")
    if d.get("status") in dict(Case.STATUS) and d["status"] != c.status:
        changed.append(f"status → {d['status']}")
        c.status = d["status"]
        if c.status == "closed":
            evidence.release_case(c)
    c.save()
    if changed:
        evidence.custody(c, _who(request), "case changed", ", ".join(changed), getattr(request, "client_ip", ""))
    return {"case": case_json(c, full=True)}


@api("POST", act=True)
def case_exhibit(request, cid):
    c = Case.objects.get(pk=cid)
    if c.status == "closed":
        raise ApiError("The case is closed. Open it again first.")
    d = _data(request)
    cam = _cam(d.get("camera"))
    kind = d.get("kind") if d.get("kind") in dict(Exhibit.KIND) else "clip"
    start = _dt(d.get("start"))
    end = _dt(d.get("end"), start)
    ex = evidence.new_exhibit(c, kind, cam, start, end, d.get("title") or "", d.get("edits") or {}, d.get("notes") or "",
                              request.cuser)
    from .tasks import render_exhibit
    render_exhibit.delay(str(ex.pk))
    ex.refresh_from_db()
    return {"exhibit": exhibit_json(ex)}


@api("GET", "POST", "DELETE", act=True)
def exhibit(request, xid):
    x = Exhibit.objects.select_related("case").get(pk=xid)
    if request.method == "GET":
        return {"exhibit": exhibit_json(x)}
    if request.method == "DELETE":
        if x.case.status != "open":
            raise ApiError("Exhibits of a case on hold or closed cannot be removed.")
        p = evidence.exhibit_path(x)
        if p:
            p.unlink(missing_ok=True)
        evidence.custody(x.case, _who(request), "exhibit removed", f"#{x.no} {x.title} SHA-256 {x.sha256}",
                         getattr(request, "client_ip", ""))
        x.delete()
        return {"ok": True}
    d = _data(request)
    if d.get("action") == "render":
        if "edits" in d:
            x.edits = d["edits"] or {}
        x.status, x.progress = "queued", 0
        x.save()
        evidence.custody(x.case, _who(request), "exhibit re-made", f"#{x.no} with new edits", getattr(request, "client_ip", ""),
                         exhibit=x)
        from .tasks import render_exhibit
        render_exhibit.delay(str(x.pk))
    elif "notes" in d or "title" in d:
        x.notes = d.get("notes", x.notes)
        x.title = (d.get("title") or x.title)[:160]
        x.save()
    return {"exhibit": exhibit_json(x)}


@api("GET", act=True)
def exhibit_file(request, xid):
    x = Exhibit.objects.select_related("case").get(pk=xid)
    p = evidence.exhibit_path(x)
    if not p:
        raise ApiError("Not ready.", 404)
    if request.GET.get("inline") != "1" or request.method == "GET" and not request.META.get("HTTP_RANGE"):
        evidence.custody(x.case, _who(request), "exhibit downloaded" if request.GET.get("inline") != "1" else "exhibit viewed",
                         f"#{x.no} {p.name}", getattr(request, "client_ip", ""), exhibit=x)
    ctype = {".mp4": "video/mp4", ".png": "image/png", ".zip": "application/zip"}.get(p.suffix, "application/octet-stream")
    r = FileResponse(open(p, "rb"), content_type=ctype, as_attachment=request.GET.get("inline") != "1",
                     filename=f"{x.case.number}-{p.name}")
    r["X-Content-SHA256"] = x.sha256
    return r


@api("GET", act=True)
def case_report(request, cid):
    c = Case.objects.get(pk=cid)
    evidence.custody(c, _who(request), "report made", "", getattr(request, "client_ip", ""))
    pdf = evidence.report_pdf(c, _who(request))
    r = HttpResponse(pdf, content_type="application/pdf")
    r["Content-Disposition"] = f'{"inline" if request.GET.get("inline") else "attachment"}; filename="{c.number}-report.pdf"'
    return r


@api("GET", act=True)
def case_package(request, cid):
    c = Case.objects.get(pk=cid)
    p = evidence.package(c, request.GET.get("originals") == "1", _who(request))
    sha = integrity.file_sha256(p)
    evidence.custody(c, _who(request), "package downloaded", f"{p.name} SHA-256 {sha}", getattr(request, "client_ip", ""))
    r = FileResponse(open(p, "rb"), content_type="application/zip", as_attachment=True, filename=p.name)
    r["X-Content-SHA256"] = sha
    return r


# ------------------------------------------------------------------ settings, engine, models
SETTINGS = {"pre_seconds": int, "post_seconds": int, "segment_seconds": int, "detect_fps": int, "detect_width": int,
            "engine": str, "webrtc": bool, "detector": str, "min_confidence": float, "latitude": float,
            "longitude": float, "alert_snapshot": bool, "alarm_cooldown": int, "browser_sound": bool,
            "ai_captions": str, "ai_daily_limit": int, "privacy_burn": bool, "keep_events_days": int, "org_name": str,
            "evidence_note": str}


@api("GET", "POST", admin=True)
def settings_view(request):
    cfg = CctvSettings.get()
    if request.method == "POST":
        d = _data(request)
        for k, cast in SETTINGS.items():
            if k in d:
                v = d[k]
                if v in ("", None) and cast is int:
                    continue
                try:
                    setattr(cfg, k, None if v in ("", None) and cast is float else (bool(v) if cast is bool else cast(v)))
                except (TypeError, ValueError):
                    raise ApiError(f"“{v}” is not a number ({k.replace('_', ' ')}).") from None
        cfg.segment_seconds = max(10, min(600, cfg.segment_seconds))
        cfg.detect_fps = max(1, min(15, cfg.detect_fps))
        cfg.detect_width = max(240, min(960, cfg.detect_width // 16 * 16))
        if "pin" in d:
            from django.contrib.auth.hashers import make_password
            cfg.arm_pin_hash = make_password(str(d["pin"])) if d["pin"] else ""
        cfg.save()
        if "channels" in d:
            cfg.alert_channels.set([c for c in d["channels"] if c])
        audit(request, "cctv_settings", None, fields=sorted(d))
    from apps.monitoring.models import AlertChannel

    from .nvr.objects import available
    out = {k: getattr(cfg, k) for k in SETTINGS}
    out.update({"channels": [str(c.pk) for c in cfg.alert_channels.all()], "pin": bool(cfg.arm_pin_hash),
                "all_channels": [{"id": str(c.pk), "label": str(c), "enabled": c.enabled} for c in AlertChannel.objects.all()],
                "detection": available(), "engine_state": engine_state(), "ai_ready": _ai_ready()})
    return {"settings": out}


def _ai_ready():
    try:
        from apps.ai.models import AiSettings
        return AiSettings.get().ready
    except Exception:
        return False


@api("GET", "POST", admin=True)
def engine(request):
    from agent.client import AgentError, call
    try:
        if request.method == "POST":
            res = call("cctv_engine_install", timeout=900)
            audit(request, "cctv_engine_install", None, version=res.get("version"))
        res = call("cctv_engine_status", timeout=20)
    except AgentError as e:
        raise ApiError(str(e)) from None
    return {"engine": res, "state": engine_state()}


@api("POST", admin=True)
def install_model(request):
    from .nvr.objects import install_mobilenet
    try:
        return {"detection": install_mobilenet()}
    except Exception as e:
        raise ApiError(f"The model could not be downloaded: {e}") from None


@api("GET")
def token(request):
    tok, ttl = stream_token(request.cuser, hours=12 if getattr(request, "via", "") == "app" else 6)
    return {"token": tok, "ttl": ttl}


@api("GET")
def live(request):
    """What every camera sees right now (for overlays and floor plans): status, movement, the boxes of what moves."""
    out = {}
    recent = timezone.now() - datetime.timedelta(seconds=20)
    hot = set(Event.objects.filter(start__gte=recent).exclude(kind__in=("online", "bookmark"))
              .values_list("camera_id", flat=True))
    alarm = set(Event.objects.filter(start__gte=recent, alarm=True).values_list("camera_id", flat=True))
    for c in Camera.objects.all().only("id", "slug", "status", "stats", "enabled", "armed_override", "arm_modes"):
        st = cache.get(f"cctv:live:{c.slug}") or {}
        m = cache.get(f"cctv:live:{c.slug}:m") or {}
        out[str(c.pk)] = {"status": st.get("status") or c.status, "rec": bool(st.get("recording")),
                          "motion": m.get("motion", 0), "boxes": m.get("boxes", []), "hot": c.pk in hot,
                          "alarm": c.pk in alarm}
    return {"cameras": out, "mode": alarms.effective_mode(), "now": timezone.now().isoformat()}
