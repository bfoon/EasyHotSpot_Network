"""Shelly over plain HTTP (Gen1, Plus, Pro, Gen3): each device on the list is read every few seconds and switched
directly — no cloud, no MQTT needed.  Battery sensors (Door/Window, Flood, H&T, Motion) sleep, so they tell the box
through their "action URLs" (Sense › Gateways › Webhook shows the address to paste)."""
import logging

import requests

from ..services import signals
from . import GatewayError, Worker

log = logging.getLogger("ehs.iot")
TIMEOUT = 4


def hosts(gw):
    raw = (gw.cfg("hosts") or gw.host or "").replace(",", "\n")
    return [h.strip() for h in raw.splitlines() if h.strip()]


def _auth(gw, gen):
    if not gw.username and not gw.get_password():
        return None
    return (requests.auth.HTTPDigestAuth if gen >= 2 else requests.auth.HTTPBasicAuth)(gw.username or "admin",
                                                                                      gw.get_password())


def props_gen1(st):
    p = {}
    relays = st.get("relays") or []
    if relays:
        p["state"] = relays[0].get("ison")
    meters = st.get("meters") or st.get("emeters") or []
    if meters:
        p["power"] = meters[0].get("power")
        if meters[0].get("voltage") is not None:
            p["voltage"] = meters[0]["voltage"]
    sensor = st.get("sensor") or {}
    if "state" in sensor:
        p["contact"] = "open" if sensor["state"] == "open" else "closed"
    if "flood" in st:
        p["water_leak"] = st["flood"]
    if "smoke" in st:
        p["smoke"] = st["smoke"]
    if isinstance(st.get("tmp"), dict) and st["tmp"].get("tC") is not None:
        p["temperature"] = st["tmp"]["tC"]
    if isinstance(st.get("hum"), dict) and st["hum"].get("value") is not None:
        p["humidity"] = st["hum"]["value"]
    if isinstance(st.get("bat"), dict) and st["bat"].get("value") is not None:
        p["battery"] = st["bat"]["value"]
    inputs = st.get("inputs") or []
    if inputs and not relays:
        p["input"] = bool(inputs[0].get("input"))
    return {k: v for k, v in p.items() if v is not None}


def props_gen2(st):
    p = {}
    for comp, s in st.items():
        if not isinstance(s, dict):
            continue
        if comp == "switch:0":
            p["state"] = s.get("output")
            p["power"] = s.get("apower")
            p["voltage"] = s.get("voltage")
            if (s.get("aenergy") or {}).get("total") is not None:
                p["energy"] = round(s["aenergy"]["total"] / 1000, 3)
        elif comp == "input:0" and s.get("state") is not None:
            p["input"] = s["state"]
        elif comp.startswith("temperature:") and s.get("tC") is not None:
            p["temperature"] = s["tC"]
        elif comp.startswith("humidity:") and s.get("rh") is not None:
            p["humidity"] = s["rh"]
        elif comp.startswith("devicepower:"):
            p["battery"] = (s.get("battery") or {}).get("percent")
        elif comp.startswith("smoke:"):
            p["smoke"] = s.get("alarm")
        elif comp.startswith("flood:"):
            p["water_leak"] = s.get("alarm")
    return {k: v for k, v in p.items() if v is not None}


def read(gw, host):
    """(gen, info, props) of one device."""
    try:
        r = requests.get(f"http://{host}/rpc/Shelly.GetStatus", timeout=TIMEOUT, auth=_auth(gw, 2))
        if r.status_code == 200:
            info = {}
            try:
                d = requests.get(f"http://{host}/rpc/Shelly.GetDeviceInfo", timeout=TIMEOUT, auth=_auth(gw, 2)).json()
                info = {"model": d.get("model", ""), "name": d.get("name") or d.get("id", ""), "gen": d.get("gen", 2),
                        "mac": d.get("mac", ""), "firmware": d.get("ver", "")}
            except (requests.RequestException, ValueError):
                info = {"gen": 2}
            return 2, info, props_gen2(r.json())
        r = requests.get(f"http://{host}/status", timeout=TIMEOUT, auth=_auth(gw, 1))
        if r.status_code == 401:
            raise GatewayError(f"{host}: wrong user name or password")
        r.raise_for_status()
        st = r.json()
        return 1, {"gen": 1, "mac": (st.get("mac") or "")}, props_gen1(st)
    except (requests.RequestException, ValueError) as e:
        raise GatewayError(f"{host} did not answer ({e.__class__.__name__})") from None


class ShellyWorker(Worker):
    def __init__(self, gw):
        super().__init__(gw)
        self.interval = max(2, int(gw.cfg("interval") or 5))
        self.bad = {}

    def poll(self):
        hs = hosts(self.gw)
        if not hs:
            raise GatewayError("add the addresses of your Shelly devices")
        for h in hs:
            try:
                gen, info, props = read(self.gw, h)
                t = signals.ingest(self.gw, f"shelly-http:{h}", props or {"online": True},
                                   name=info.get("name") or f"Shelly {h}", info=dict(info, via="Shelly HTTP", host=h))
                if t:
                    signals.set_online(t, True)
                self.bad.pop(h, None)
            except GatewayError as e:
                self.bad[h] = str(e)
                t = signals.thing_for(self.gw, f"shelly-http:{h}", create=False)
                if t:
                    signals.set_online(t, False)

    def note(self):
        n = len(hosts(self.gw))
        return f"{n - len(self.bad)} of {n} answering" + (f" — {next(iter(self.bad.values()))}" if self.bad else "")


def command(thing, cmd, value=None):
    gw = thing.gateway
    host = (thing.info or {}).get("host") or thing.ext_id.split(":", 1)[-1]
    gen = int((thing.info or {}).get("gen") or 1)
    if cmd not in ("on", "off", "toggle"):
        raise GatewayError(f"a Shelly switch takes on / off / toggle, not {cmd}")
    try:
        if gen >= 2:
            url = f"http://{host}/rpc/Switch.Toggle?id=0" if cmd == "toggle" else \
                f"http://{host}/rpc/Switch.Set?id=0&on={'true' if cmd == 'on' else 'false'}"
        else:
            url = f"http://{host}/relay/0?turn={cmd}"
        r = requests.get(url, timeout=TIMEOUT, auth=_auth(gw, gen))
    except requests.RequestException as e:
        raise GatewayError(f"{host} did not answer ({e.__class__.__name__})") from None
    if r.status_code >= 400:
        raise GatewayError(f"{host} answered {r.status_code}")
    return f"{thing.name}: {cmd}"
