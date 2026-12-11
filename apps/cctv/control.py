"""Talk to a camera: night vision (IR), the white light, the siren, PTZ, relays and its clock.

ONVIF first (any brand); where ONVIF has no word for it (white light, siren) or the camera's ONVIF is broken, the
maker's own web API: Hikvision ISAPI, Dahua CGI (Amcrest, Lorex, IMOU), Reolink JSON API, Axis VAPIX, Foscam CGI.
Every call has a short time limit: a camera that does not answer never holds anything up."""
import json
import logging

import requests

from . import brands
from .onvif import Onvif, OnvifError

log = logging.getLogger("ehs.cctv")
TIMEOUT = 6


class ControlError(RuntimeError):
    pass


def _onvif(cam):
    o = Onvif(cam.host, cam.onvif_port or 80, cam.username, cam.get_password(), timeout=TIMEOUT)
    x = (cam.onvif or {}).get("xaddr")
    if x:
        o.xaddr.update(x)
    try:
        o.sync_clock()
    except OnvifError:
        pass
    return o


def _http(cam, method, path, **kw):
    b = brands.BY_KEY.get(cam.brand) or {}
    url = f"http://{cam.host}:{cam.http_port or 80}{path}"
    auth = (requests.auth.HTTPDigestAuth if b.get("auth") == "digest" else requests.auth.HTTPBasicAuth)(
        cam.username, cam.get_password())
    try:
        r = requests.request(method, url, auth=auth, timeout=TIMEOUT, **kw)
        if r.status_code == 401 and b.get("auth") != "digest":
            r = requests.request(method, url, auth=requests.auth.HTTPDigestAuth(cam.username, cam.get_password()),
                                 timeout=TIMEOUT, **kw)
    except requests.RequestException as e:
        raise ControlError(f"the camera did not answer ({e.__class__.__name__})") from None
    if r.status_code >= 400:
        raise ControlError(f"the camera answered {r.status_code}")
    return r


def _profile(cam):
    p = ((cam.onvif or {}).get("profiles") or [{}])[0]
    return p.get("token", ""), (cam.onvif or {}).get("source") or p.get("source", "")


# ------------------------------------------------------------------ night vision
def night(cam, mode):
    """mode: auto | day (colour, IR off) | night (infrared on)."""
    b = brands.BY_KEY.get(cam.brand) or {}
    how = b.get("ir") or ""
    errors = []
    if (cam.onvif or {}).get("source"):
        try:
            _onvif(cam).ir_set(_profile(cam)[1], {"auto": "AUTO", "day": "ON", "night": "OFF"}[mode])
            return "onvif"
        except (OnvifError, KeyError) as e:
            errors.append(f"ONVIF: {e}")
    try:
        if how == "hikvision":
            v = {"auto": "auto", "day": "day", "night": "night"}[mode]
            _http(cam, "PUT", f"/ISAPI/Image/channels/{cam.channel or 1}/IrcutFilter",
                  data=f"<IrcutFilter><IrcutFilterType>{v}</IrcutFilterType></IrcutFilter>",
                  headers={"Content-Type": "application/xml"})
            return "isapi"
        if how == "dahua":
            v = {"auto": 1, "day": 0, "night": 2}[mode]
            _http(cam, "GET", f"/cgi-bin/configManager.cgi?action=setConfig&VideoInOptions[{(cam.channel or 1) - 1}]"
                              f".DayNightColor={v}")
            return "dahua"
        if how == "reolink":
            v = {"auto": "Auto", "day": "Off", "night": "On"}[mode]
            _reolink(cam, "SetIrLights", {"IrLights": {"channel": (cam.channel or 1) - 1, "state": v}})
            return "reolink"
        if how == "axis":
            v = {"auto": "auto", "day": "yes", "night": "no"}[mode]
            _http(cam, "GET", f"/axis-cgi/param.cgi?action=update&ImageSource.I0.DayNight.IrCutFilter={v}")
            return "vapix"
        if how == "foscam":
            pw, u = cam.get_password(), cam.username
            cmd = {"auto": "setInfraLedConfig&mode=0", "day": "setInfraLedConfig&mode=1&closeInfraLed",
                   "night": "setInfraLedConfig&mode=1"}[mode]
            _http(cam, "GET", f"/cgi-bin/CGIProxy.fcgi?cmd={cmd}&usr={u}&pwd={pw}")
            if mode != "auto":
                _http(cam, "GET", f"/cgi-bin/CGIProxy.fcgi?cmd={'openInfraLed' if mode == 'night' else 'closeInfraLed'}"
                                  f"&usr={u}&pwd={pw}")
            return "foscam"
    except ControlError as e:
        errors.append(str(e))
    raise ControlError("; ".join(errors) or "this camera has no night-vision control the box knows")


def wanted_night(cam, now=None, sun=None):
    """What night vision should be right now for this camera: auto, day or night."""
    from django.utils import timezone
    now = now or timezone.localtime()
    if cam.night_mode in ("auto", "day", "night"):
        return cam.night_mode
    if cam.night_mode == "hours" and cam.night_from and cam.night_to:
        t = now.time()
        a, b = cam.night_from, cam.night_to
        on = (a <= t < b) if a < b else (t >= a or t < b)
        return "night" if on else "day"
    if cam.night_mode == "schedule":
        rise, set_ = sun or sun_times(now.date())
        if rise and set_:
            return "day" if rise <= now < set_ else "night"
        return "auto"
    return "auto"


def sun_times(day, lat=None, lon=None):
    """Sunrise and sunset (aware datetimes) — NOAA's simple formula, good to a minute or two."""
    import datetime
    import math

    from django.utils import timezone

    from .models import CctvSettings
    if lat is None or lon is None:
        s = CctvSettings.get()
        lat, lon = s.latitude, s.longitude
    if lat is None or lon is None:
        lat, lon = 13.45, -16.58               # Banjul: the box's home if nothing else is known
    n = day.timetuple().tm_yday
    g = 2 * math.pi / 365 * (n - 1)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g) - 0.014615 * math.cos(2 * g)
                    - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    lr = math.radians(lat)
    cos_h = (math.cos(math.radians(90.833)) / (math.cos(lr) * math.cos(decl)) - math.tan(lr) * math.tan(decl))
    if cos_h > 1 or cos_h < -1:
        return None, None                      # polar day / night
    ha = math.degrees(math.acos(cos_h))
    noon = 720 - 4 * lon - eqt
    base = datetime.datetime(day.year, day.month, day.day, tzinfo=datetime.timezone.utc)
    rise = base + datetime.timedelta(minutes=noon - 4 * ha)
    set_ = base + datetime.timedelta(minutes=noon + 4 * ha)
    return timezone.localtime(rise), timezone.localtime(set_)


# ------------------------------------------------------------------ light and siren
def light(cam, on, seconds=60):
    how = (brands.BY_KEY.get(cam.brand) or {}).get("light")
    if how == "reolink":
        _reolink(cam, "SetWhiteLed", {"WhiteLed": {"channel": (cam.channel or 1) - 1, "state": 1 if on else 0,
                                                   "mode": 0 if on else 1, "bright": 100}})
        return
    if how == "hikvision":
        mode = "colorVuWhiteLight" if on else "irLight"
        _http(cam, "PUT", f"/ISAPI/Image/channels/{cam.channel or 1}/supplementLight",
              data=f"<SupplementLight><supplementLightMode>{mode}</supplementLightMode></SupplementLight>",
              headers={"Content-Type": "application/xml"})
        return
    if how == "dahua":
        _http(cam, "GET", f"/cgi-bin/coaxialControlIO.cgi?action=control&channel={cam.channel or 1}"
                          f"&info[0].Type=1&info[0].IO={1 if on else 2}")
        return
    relays = (cam.caps or {}).get("relays") or []
    if relays:
        _onvif(cam).relay(relays[-1], on)
        return
    raise ControlError("this camera has no light the box can switch")


def siren(cam, on, seconds=10):
    how = (brands.BY_KEY.get(cam.brand) or {}).get("siren")
    if how == "reolink":
        if on:
            _reolink(cam, "AudioAlarmPlay", {"alarm_mode": "times", "manual_switch": 0, "times": 2,
                                             "channel": (cam.channel or 1) - 1})
        return
    if how == "hikvision":
        _http(cam, "PUT", f"/ISAPI/Event/triggers/notifications/AudioAlarm/{cam.channel or 1}/test" if on else
              "/ISAPI/Event/triggers/notifications/AudioAlarm/1/stop",
              headers={"Content-Type": "application/xml"})
        return
    if how == "dahua":
        _http(cam, "GET", f"/cgi-bin/coaxialControlIO.cgi?action=control&channel={cam.channel or 1}"
                          f"&info[0].Type=2&info[0].IO={1 if on else 2}")
        return
    relays = (cam.caps or {}).get("relays") or []
    if relays:
        _onvif(cam).relay(relays[0], on)
        return
    raise ControlError("this camera has no siren the box can sound")


def _reolink(cam, cmd, param):
    body = [{"cmd": cmd, "action": 0, "param": param}]
    r = _http(cam, "POST", f"/cgi-bin/api.cgi?cmd={cmd}&user={cam.username}&password={cam.get_password()}",
              data=json.dumps(body), headers={"Content-Type": "application/json"})
    try:
        res = r.json()[0]
    except (ValueError, IndexError, KeyError):
        raise ControlError("unexpected answer from the camera") from None
    if res.get("code") != 0:
        raise ControlError((res.get("error") or {}).get("detail") or "the camera refused")
    return res


# ------------------------------------------------------------------ PTZ
def ptz(cam, action, x=0.0, y=0.0, zoom=0.0, preset=None, name=None):
    token = _profile(cam)[0]
    if not token:
        raise ControlError("no ONVIF profile: PTZ needs ONVIF")
    o = _onvif(cam)
    try:
        if action == "move":
            o.ptz_move(token, max(-1, min(1, x)), max(-1, min(1, y)), max(-1, min(1, zoom)))
        elif action == "stop":
            o.ptz_stop(token)
        elif action == "goto":
            o.ptz_goto(token, preset)
        elif action == "save":
            return o.ptz_save(token, name or "Preset")
        elif action == "presets":
            return o.ptz_presets(token)
    except OnvifError as e:
        raise ControlError(str(e)) from None
    return None


def set_clock(cam, ntp_server=None):
    try:
        _onvif(cam).set_clock(ntp_server)
    except OnvifError as e:
        raise ControlError(str(e)) from None


def reboot(cam):
    try:
        _onvif(cam).reboot()
    except OnvifError as e:
        raise ControlError(str(e)) from None


def snapshot(cam, timeout=TIMEOUT):
    """A JPEG straight from the camera's snapshot address (when it has one)."""
    if not cam.snapshot_url:
        raise ControlError("no snapshot address")
    url = cam.snapshot_url
    auth = None
    if cam.username and "user=" not in url and "usr=" not in url:
        auth = requests.auth.HTTPDigestAuth(cam.username, cam.get_password())
    try:
        r = requests.get(url, auth=auth, timeout=timeout)
        if r.status_code == 401 and cam.username:
            r = requests.get(url, auth=requests.auth.HTTPBasicAuth(cam.username, cam.get_password()), timeout=timeout)
    except requests.RequestException as e:
        raise ControlError(f"no picture ({e.__class__.__name__})") from None
    if r.status_code != 200 or not r.content.startswith(b"\xff\xd8"):
        raise ControlError(f"no picture (HTTP {r.status_code})")
    return r.content
