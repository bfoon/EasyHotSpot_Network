"""Tuya / Smart Life through the Tuya cloud (OpenAPI): every device of an app account — alarm hubs, door and PIR
sensors, smoke, water and gas detectors, SOS buttons, sirens, plugs and switches, climate sensors.

Set up once: iot.tuya.com › Cloud › create a project (Smart Home, the data centre of your app account) › Devices ›
Link App Account (scan the QR code with Smart Life) — then paste the project's Access ID and Access Secret here.
The device list with every status comes in one call, every 15 s by default (the free tier has limits)."""
import hashlib
import hmac
import json
import logging
import time
import uuid

import requests

from ..catalog import TUYA_REGIONS
from ..services import signals
from . import GatewayError, Worker

log = logging.getLogger("ehs.iot")
CATEGORY = {"mcs": "door", "pir": "motion", "ywbj": "smoke", "sj": "water", "rqbj": "gas", "cobj": "gas",
            "sos": "panic", "wsdcg": "climate", "cz": "switch", "kg": "switch", "pc": "switch", "tdq": "switch",
            "dj": "light", "dd": "light", "sgbj": "siren", "ms": "lock", "jtmspro": "lock", "zd": "vibration",
            "hps": "motion", "mal": "sensor", "zndb": "meter", "dlq": "switch"}
_tokens = {}


def sign(secret, client_id, t, nonce, method, path, body="", token=""):
    """Tuya's request signature (HMAC-SHA256 over client id, token, time, nonce and the request)."""
    content = hashlib.sha256((body or "").encode()).hexdigest()
    string_to_sign = f"{method.upper()}\n{content}\n\n{path}"
    msg = f"{client_id}{token}{t}{nonce}{string_to_sign}"
    return hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest().upper()


def _path(path, params):
    if not params:
        return path
    q = "&".join(f"{k}={params[k]}" for k in sorted(params) if params[k] not in (None, ""))
    return f"{path}?{q}" if q else path


class Tuya:
    def __init__(self, gw):
        self.gw = gw
        region = gw.cfg("region") or "eu"
        self.base = (gw.cfg("base_url") or "").rstrip("/") if region == "custom" else \
            TUYA_REGIONS.get(region, TUYA_REGIONS["eu"])
        if not self.base:
            raise GatewayError("give the address of the test cloud (custom data centre)")
        self.cid = gw.cfg("access_id") or gw.username
        self.secret = gw.get_password()
        if not self.cid or not self.secret:
            raise GatewayError("paste the Access ID and Access Secret of your Tuya cloud project")

    def _req(self, method, path, params=None, body=None, token=True):
        full = _path(path, params)
        data = json.dumps(body) if body is not None else ""
        t = str(int(time.time() * 1000))
        nonce = uuid.uuid4().hex
        tok = self.token() if token else ""
        h = {"client_id": self.cid, "t": t, "nonce": nonce, "sign_method": "HMAC-SHA256",
             "sign": sign(self.secret, self.cid, t, nonce, method, full, data, tok)}
        if tok:
            h["access_token"] = tok
        if data:
            h["Content-Type"] = "application/json"
        try:
            r = requests.request(method, self.base + full, headers=h, data=data or None, timeout=12)
            j = r.json()
        except (requests.RequestException, ValueError) as e:
            raise GatewayError(f"the Tuya cloud did not answer ({e.__class__.__name__})") from None
        if not j.get("success"):
            if j.get("code") in (1010, 1011, 1012) and token:
                _tokens.pop(self.cid, None)            # token gone: get a new one next time
            raise GatewayError(f"Tuya: {j.get('msg') or j.get('code')}")
        return j.get("result")

    def token(self):
        tk = _tokens.get(self.cid)
        if tk and tk["until"] > time.time() + 60:
            return tk["token"]
        res = self._req("GET", "/v1.0/token", {"grant_type": 1}, token=False)
        _tokens[self.cid] = {"token": res["access_token"], "until": time.time() + int(res.get("expire_time", 3600)),
                             "uid": res.get("uid", "")}
        return res["access_token"]

    def devices(self):
        out, last = [], ""
        for _ in range(20):
            res = self._req("GET", "/v1.0/iot-01/associated-users/devices", {"size": 100, "last_row_key": last})
            out += res.get("devices") or []
            if not res.get("has_more"):
                break
            last = res.get("last_row_key") or ""
        return out

    def send(self, device_id, code, value):
        return self._req("POST", f"/v1.0/devices/{device_id}/commands", body={"commands": [{"code": code,
                                                                                         "value": value}]})


def _scale(v, limit=100):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return round(v / 10, 1) if abs(v) > limit else v


def props_of(status):
    """Tuya data points → the box's words."""
    s = {x.get("code"): x.get("value") for x in status or [] if isinstance(x, dict)}
    p = {}
    if "doorcontact_state" in s:
        p["contact"] = "open" if s["doorcontact_state"] in (True, "true", "open") else "closed"
    for code in ("pir", "presence_state"):
        if code in s:
            p["occupancy"] = s[code] in ("pir", "presence", True, "true")
    for code, prop in (("smoke_sensor_status", "smoke"), ("smoke_sensor_state", "smoke"),
                       ("watersensor_state", "water_leak"), ("gas_sensor_status", "gas"), ("gas_sensor_state", "gas"),
                       ("co_status", "co"), ("co_state", "co")):
        if code in s:
            p[prop] = str(s[code]).lower() in ("alarm", "1", "true")
    if "sos_state" in s:
        p["panic"] = bool(s["sos_state"])
    if "temper_alarm" in s:
        p["tamper"] = bool(s["temper_alarm"])
    if "shock_state" in s:
        p["vibration"] = s["shock_state"] in ("vibration", "drop", "tilt")
    for code in ("va_temperature", "temp_current", "temp_value"):
        if code in s:
            p["temperature"] = _scale(s[code], 60)
            break
    for code in ("va_humidity", "humidity_value", "humidity"):
        if code in s:
            v = _scale(s[code], 100)
            if v is not None:
                p["humidity"] = v
            break
    if "battery_percentage" in s:
        p["battery"] = s["battery_percentage"]
    elif "battery_state" in s:
        p["battery"] = {"low": 10, "middle": 50, "high": 100}.get(s["battery_state"])
    for code in ("switch_1", "switch", "switch_led", "alarm_switch"):
        if code in s:
            p["state"] = bool(s[code])
            break
    if "cur_power" in s:
        p["power"] = _scale(s["cur_power"], -1)
    if "cur_voltage" in s:
        p["voltage"] = _scale(s["cur_voltage"], -1)
    if "cur_current" in s:
        try:
            p["current"] = round(float(s["cur_current"]) / 1000, 3)
        except (TypeError, ValueError):
            pass
    if "master_mode" in s:
        p["mode"] = s["master_mode"]
    return {k: v for k, v in p.items() if v is not None}


class TuyaWorker(Worker):
    def __init__(self, gw):
        super().__init__(gw)
        self.interval = max(10, int(gw.cfg("interval") or 15))
        self.n = 0

    def poll(self):
        api = Tuya(self.gw)
        devs = api.devices()
        self.n = len(devs)
        for d in devs:
            props = props_of(d.get("status"))
            t = signals.ingest(self.gw, f"tuya:{d['id']}", props or {"online": bool(d.get("online"))},
                               name=d.get("name") or d["id"], kind=CATEGORY.get(d.get("category", "")),
                               info={"via": "Tuya cloud", "model": d.get("product_name", ""),
                                     "category": d.get("category", ""),
                                     "codes": [x.get("code") for x in d.get("status") or []][:30]})
            if t:
                signals.set_online(t, bool(d.get("online")))

    def note(self):
        return f"{self.n} devices in the account"


def command(thing, cmd, value=None):
    api = Tuya(thing.gateway)
    codes = (thing.info or {}).get("codes") or []
    dev = thing.ext_id.split(":", 1)[1]
    if cmd in ("on", "off", "toggle"):
        code = next((c for c in ("switch_1", "switch", "switch_led", "alarm_switch") if c in codes), "switch_1")
        on = (not bool((thing.state or {}).get("state") == "on")) if cmd == "toggle" else cmd == "on"
        api.send(dev, code, on)
        return f"{thing.name}: {'on' if on else 'off'}"
    if cmd in ("arm", "disarm", "home") and "master_mode" in codes:
        api.send(dev, "master_mode", cmd)
        return f"{thing.name}: {cmd}"
    if cmd in ("siren",):
        api.send(dev, "alarm_switch" if "alarm_switch" in codes else "switch_1", True)
        return f"{thing.name}: siren"
    raise GatewayError(f"{thing.name} does not take {cmd} through Tuya")
