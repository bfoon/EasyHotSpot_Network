"""Adding and testing cameras: ask the camera itself (ONVIF), fill in what its maker's preset knows, check every
address with ffprobe, and show a picture before anything is saved."""
import base64
import logging
import time

from django.utils import timezone

from .. import brands
from ..nvr import ffmpeg as ff
from ..onvif import PORTS, Onvif, OnvifError

log = logging.getLogger("ehs.cctv")


class CameraError(RuntimeError):
    pass


class _Tmp:
    """A camera that is not saved yet (for the brand presets)."""

    def __init__(self, d):
        self.brand, self.host = d.get("brand") or "onvif", (d.get("host") or "").strip()
        self.username, self._pw = (d.get("username") or "").strip(), d.get("password") or ""
        self.rtsp_port, self.http_port = int(d.get("rtsp_port") or 554), int(d.get("http_port") or 80)
        self.channel = int(d.get("channel") or 1)

    def get_password(self):
        return self._pw


def survey_onvif(host, port, user, pw):
    ports = [int(port)] if port else []
    ports += [p for p in PORTS if p not in ports]
    last = "no ONVIF answer"
    for i, p in enumerate(ports):
        o = Onvif(host, p, user, pw, timeout=4 if i == 0 else 2)
        try:
            o.sync_clock()
        except OnvifError as e:
            last = str(e)
            continue
        try:
            s = o.survey()
            s["port"] = p
            return s
        except OnvifError as e:
            return {"error": str(e), "port": p}
    return {"error": last}


def probe(d):
    """Everything about a camera before it is added.  d: brand, host, username, password, ports, channel, or
    main_url / sub_url typed by hand."""
    cam = _Tmp(d)
    out = {"onvif": None, "tried": [], "main_url": "", "sub_url": "", "snapshot_url": "", "info": {}, "caps": {},
           "picture": None, "brand": cam.brand}
    main, sub = (d.get("main_url") or "").strip(), (d.get("sub_url") or "").strip()
    if cam.host and not main and cam.brand not in ("mjpeg", "usb", "go2rtc", "generic_rtsp"):
        s = survey_onvif(cam.host, d.get("onvif_port"), cam.username, cam._pw)
        out["onvif"] = s
        if s and not s.get("error"):
            info = s["info"]
            out["info"].update({"maker": info.get("manufacturer", ""), "model": info.get("model", ""),
                                "firmware": info.get("firmwareversion", ""), "serial": info.get("serialnumber", ""),
                                "mac": s.get("mac", "")})
            guess = brands.guess_from_text(info.get("manufacturer", "")) or brands.guess_from_mac(s.get("mac"))
            if cam.brand == "onvif" and guess:
                out["brand"] = cam.brand = guess
            profs = [p for p in s["profiles"] if p.get("uri")]
            profs.sort(key=lambda p: -(p.get("width") or 0) * (p.get("height") or 0))
            if profs:
                main = profs[0]["uri"]
                if len(profs) > 1:
                    sub = profs[-1]["uri"]
            if s.get("snapshot"):
                out["snapshot_url"] = s["snapshot"]
            out["caps"] = {"ptz": s.get("ptz"), "ir": bool(s.get("ir_modes")), "ir_modes": s.get("ir_modes"),
                           "relays": s.get("relays"), "audio_in": s.get("audio_in"), "audio_out": bool(s.get("audio_out")),
                           "presets": s.get("presets")}
            out["onvif_store"] = {"xaddr": s.get("xaddr"), "profiles": [{k: p.get(k) for k in ("token", "name", "encoding",
                                  "width", "height", "fps", "source", "audio", "ptz")} for p in s["profiles"]],
                                  "source": s.get("source"), "port": s.get("port"), "clock": s.get("clock")}
    b = brands.BY_KEY.get(cam.brand) or {}
    if not main:
        bm, bs, bsnap = brands.urls_for(cam)
        main, sub = bm, sub or bs
        out["snapshot_url"] = out["snapshot_url"] or bsnap
    elif cam.brand in brands.BY_KEY and not out["snapshot_url"]:
        out["snapshot_url"] = brands.urls_for(cam)[2]
    if not main:
        raise CameraError("Give the camera's address (or its stream address).")
    if main.startswith("/dev/video") or cam.brand == "go2rtc":
        out.update(main_url=main, sub_url=sub, ok=True, info=dict(out["info"], codec="", note="checked when it starts"))
        return out
    pm = ff.probe(main)
    out["tried"].append({"role": "main", "url": brands.redact(main), **pm})
    if "error" in pm and cam.brand not in ("onvif", "generic_rtsp", "mjpeg") and b.get("main"):
        alt = main.replace("h264Preview", "Preview") if "h264Preview" in main else ""
        if alt:
            pm2 = ff.probe(alt)
            out["tried"].append({"role": "main", "url": brands.redact(alt), **pm2})
            if "error" not in pm2:
                main, pm = alt, pm2
                sub = sub.replace("h264Preview", "Preview")
    if "error" in pm:
        out["ok"] = False
        out["error"] = pm["error"]
        return out
    out["main_url"] = main
    out["info"].update({"codec": pm["codec"], "width": pm["width"], "height": pm["height"], "fps": pm["fps"],
                        "audio": pm["audio"]})
    ps = None
    if sub and sub != main:
        ps = ff.probe(sub)
        out["tried"].append({"role": "sub", "url": brands.redact(sub), **ps})
        if "error" not in ps:
            out["sub_url"] = sub
            out["info"]["sub"] = {"width": ps["width"], "height": ps["height"], "fps": ps["fps"], "codec": ps["codec"]}
    for attempt in range(2):                 # a camera that allows one connection at a time needs a moment
        try:
            jpg = ff.grab(out["sub_url"] or main, width=640, timeout=15)
            out["picture"] = "data:image/jpeg;base64," + base64.b64encode(jpg).decode()
            out.pop("picture_error", None)
            break
        except Exception as e:
            out["picture_error"] = str(e)[:200]
            time.sleep(1.5)
    out["ok"] = True
    out["main_shown"], out["sub_shown"] = brands.redact(out["main_url"]), brands.redact(out["sub_url"])
    return out


def apply_probe(cam, p):
    """Store what a probe found on a camera (not saved here)."""
    cam.main_url = p.get("main_url") or cam.main_url
    cam.sub_url = p.get("sub_url", cam.sub_url)
    cam.snapshot_url = p.get("snapshot_url") or cam.snapshot_url
    if p.get("brand"):
        cam.brand = p["brand"]
    if p.get("onvif_store"):
        cam.onvif = p["onvif_store"]
        cam.onvif_port = p["onvif_store"].get("port") or cam.onvif_port
    caps = dict(cam.caps or {}, **(p.get("caps") or {}))
    b = brands.BY_KEY.get(cam.brand) or {}
    caps["ir"] = bool(caps.get("ir") or b.get("ir") not in ("", None, "onvif"))
    caps["light"] = bool(b.get("light")) or bool(caps.get("relays"))
    caps["siren"] = bool(b.get("siren")) or bool(caps.get("relays"))
    caps["audio_in"] = bool(caps.get("audio_in") or (p.get("info") or {}).get("audio"))
    cam.caps = caps
    cam.info = dict(cam.info or {}, **(p.get("info") or {}), probed_at=timezone.now().isoformat())


def camera_json(cam, full=False, live=None):
    from django.core.cache import cache
    st = cache.get(f"cctv:live:{cam.slug}") if live is None else live
    out = {"id": str(cam.pk), "slug": cam.slug, "name": cam.name, "location": cam.location, "enabled": cam.enabled,
           "order": cam.order, "status": (st or {}).get("status") or cam.status, "note": cam.status_note,
           "last_seen": cam.last_seen.isoformat() if cam.last_seen else None, "brand": cam.brand,
           "brand_label": (brands.BY_KEY.get(cam.brand) or {}).get("label", cam.brand),
           "record_mode": cam.record_mode, "recording": bool((st or cam.stats or {}).get("recording")),
           "armed": cam.armed(), "armed_override": cam.armed_override, "night_mode": cam.night_mode,
           "night_state": cam.night_state, "caps": cam.caps or {}, "stream": cam.stream, "stream_sub": cam.stream_sub,
           "audio": bool((cam.info or {}).get("audio")) and cam.record_audio, "rotate": cam.rotate,
           "width": (cam.info or {}).get("width"), "height": (cam.info or {}).get("height"),
           "motion": (st or {}).get("motion", 0), "fps": (st or {}).get("fps", 0),
           "privacy": [z.points for z in cam.zones.all() if z.kind == "privacy" and z.enabled]}
    if full:
        out.update({"source": cam.source, "host": cam.host, "http_port": cam.http_port, "rtsp_port": cam.rtsp_port,
                    "onvif_port": cam.onvif_port, "channel": cam.channel, "username": cam.username,
                    "has_password": bool(cam.password_enc), "main_url": brands.redact(cam.main_url),
                    "sub_url": brands.redact(cam.sub_url), "snapshot_url": brands.redact(cam.snapshot_url),
                    "info": cam.info or {}, "stats": st or cam.stats or {}, "record_hours": cam.record_hours or [],
                    "record_audio": cam.record_audio, "storage": str(cam.storage_id) if cam.storage_id else None,
                    "keep_days": cam.keep_days, "keep_event_days": cam.keep_event_days, "detect": cam.detect,
                    "sensitivity": cam.sensitivity, "min_area": cam.min_area, "objects": cam.look_for or [],
                    "detect_sound": cam.detect_sound, "sound_db": cam.sound_db,
                    "night_from": cam.night_from.strftime("%H:%M") if cam.night_from else "",
                    "night_to": cam.night_to.strftime("%H:%M") if cam.night_to else "", "ir_light": cam.ir_light,
                    "arm_modes": cam.arm_modes or ["away", "night"], "alarm_on": cam.alarm_kinds(),
                    "siren_on_alarm": cam.siren_on_alarm, "light_on_alarm": cam.light_on_alarm,
                    "presets": (cam.caps or {}).get("presets") or [],
                    "zones": [zone_json(z) for z in cam.zones.all()]})
    return out


def zone_json(z):
    return {"id": str(z.pk), "name": z.name, "kind": z.kind, "points": z.points, "objects": z.only or [],
            "direction": z.direction, "loiter_seconds": z.loiter_seconds, "alarm": z.alarm, "color": z.color,
            "enabled": z.enabled, "sensitivity": z.sensitivity}
