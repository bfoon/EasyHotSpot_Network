"""MQTT: the box's own broker (mosquitto) or any broker on the network.

Understood without setting anything up:
  * Zigbee2MQTT — the device list (bridge/devices), every sensor's JSON, availability; commands to /set.
    Thousands of Zigbee models: Aqara, Sonoff, Tuya, IKEA, Philips, Heiman, Frient…
  * Tasmota — tele/<t>/SENSOR, STATE, LWT and stat/<t>/POWER; commands to cmnd/<t>/POWER.
  * Shelly — Gen2+ (<id>/events/rpc, <id>/online, RPC commands) and Gen1 (shellies/<id>/…).
  * Home Assistant MQTT discovery — ESPHome, Tasmota (HA mode), OpenMQTTGateway, rtl_433, Frigate…
  * Any JSON — a message whose keys are the box's words (contact, occupancy, temperature…) becomes a thing; other
    topics are listed under the gateway ("heard") so a thing can be made from them in two clicks."""
import json
import logging
import re
import threading
import time

from django.utils import timezone

from ..services import signals
from . import GatewayError, Worker

log = logging.getLogger("ehs.iot")

Z2M_ALIAS = {"lock_state": "lock", "carbon_monoxide": "co", "sos": "panic", "illuminance_lux": "illuminance",
             "presence": "occupancy", "water": "water_leak", "leak": "water_leak", "alarm_1": "input",
             "power_outage_count": None, "device_temperature": None, "voltage": "voltage"}
KNOWN = {"contact", "occupancy", "smoke", "gas", "co", "water_leak", "panic", "tamper", "vibration", "glass_break",
         "temperature", "humidity", "power", "energy", "voltage", "current", "battery", "state", "lock", "action",
         "door", "access", "input", "illuminance", "pressure", "pm25"}
HA_BINARY = {"door": "contact", "window": "contact", "opening": "contact", "garage_door": "contact",
             "motion": "occupancy", "occupancy": "occupancy", "presence": "occupancy", "smoke": "smoke", "gas": "gas",
             "carbon_monoxide": "co", "moisture": "water_leak", "safety": "panic", "tamper": "tamper",
             "vibration": "vibration", "problem": "input", "lock": "lock"}
HA_SENSOR = {"temperature", "humidity", "power", "energy", "voltage", "current", "battery", "illuminance", "pressure",
             "pm25"}
HA_ABBR = {"stat_t": "state_topic", "cmd_t": "command_topic", "dev_cla": "device_class", "uniq_id": "unique_id",
           "val_tpl": "value_template", "pl_on": "payload_on", "pl_off": "payload_off", "dev": "device",
           "avty_t": "availability_topic", "pl_avail": "payload_available", "pl_not_avail": "payload_not_available",
           "json_attr_t": "json_attributes_topic", "unit_of_meas": "unit_of_measurement", "pl_lock": "payload_lock",
           "pl_unlk": "payload_unlock", "stat_locked": "state_locked", "stat_unlocked": "state_unlocked",
           "obj_id": "object_id"}
HA_DEV_ABBR = {"ids": "identifiers", "mf": "manufacturer", "mdl": "model", "sw": "sw_version", "name": "name"}


def _json(payload):
    try:
        return json.loads(payload)
    except (ValueError, TypeError):
        return None


def _text(payload):
    if isinstance(payload, bytes):
        try:
            return payload.decode("utf-8", "replace").strip()
        except Exception:
            return ""
    return str(payload or "").strip()


def flavours(gw):
    return gw.cfg("flavours") or ["zigbee2mqtt", "tasmota", "shelly", "homeassistant", "json"]


def subscriptions(gw):
    f = set(flavours(gw))
    subs = []
    if "zigbee2mqtt" in f:
        subs.append(f"{gw.cfg('z2m_base', 'zigbee2mqtt')}/#")
    if "tasmota" in f:
        subs += ["tele/+/SENSOR", "tele/+/STATE", "tele/+/LWT", "stat/+/POWER", "stat/+/POWER1", "stat/+/POWER2",
                 "stat/+/RESULT"]
    if "shelly" in f:
        subs += ["+/online", "+/events/rpc", "shellies/#"]
    if "homeassistant" in f:
        subs += [f"{gw.cfg('ha_prefix', 'homeassistant')}/#"]
    for t in (gw.cfg("topics") or "").splitlines():
        if t.strip():
            subs.append(t.strip())
    if "json" in f and not (gw.cfg("topics") or "").strip():
        subs.append("#") if gw.cfg("listen_all", True) else None
    out = []
    for s in subs:
        if s and s not in out:
            out.append(s)
    return out


class Router:
    """Turns messages into things and states.  No network here: the worker (and the tests) feed it."""

    def __init__(self, gw):
        self.gw = gw
        self.f = set(flavours(gw))
        self.z2m = gw.cfg("z2m_base", "zigbee2mqtt")
        self.ha_prefix = gw.cfg("ha_prefix", "homeassistant")
        self.ha = {}                    # state topic → [(ext_id, prop, spec)]
        self.avail = {}                 # availability topic → (ext_id, on, off)
        self.heard = {}
        self.claimed = {}               # topic → thing ids that read it (things made from "heard" topics)
        self.subscribe = None           # set by the worker: subscribe more topics (Home Assistant state topics)
        self.reload_claims()

    def reload_claims(self):
        from ..models import Thing
        self.claimed = {}
        for t in Thing.objects.filter(gateway=self.gw).exclude(config={}):
            topic = (t.config or {}).get("topic")
            if topic:
                self.claimed.setdefault(topic, []).append(t.pk)
            ha = (t.config or {}).get("ha") or {}
            for ent in ha.get("entities", []):
                if ent.get("state_topic"):
                    self.ha.setdefault(ent["state_topic"], []).append((t.ext_id, ent["prop"], ent))

    # -------------------------------------------------------------- entry
    def handle(self, topic, payload):
        text = _text(payload)
        if topic in self.claimed:
            return self.claimed_topic(topic, text)
        if topic in self.ha:
            return self.ha_state(topic, text)
        if topic in self.avail:
            ext, on, off = self.avail[topic]
            t = signals.thing_for(self.gw, ext, create=False)
            if t:
                signals.set_online(t, text == on)
            return "ha-avail"
        if "zigbee2mqtt" in self.f and topic.startswith(self.z2m + "/"):
            return self.zigbee2mqtt(topic[len(self.z2m) + 1:], text)
        if "homeassistant" in self.f and topic.startswith(self.ha_prefix + "/") and topic.endswith("/config"):
            return self.ha_config(topic, text)
        if "tasmota" in self.f and re.match(r"^(tele|stat)/[^/]+/", topic):
            return self.tasmota(topic, text)
        if "shelly" in self.f and (topic.startswith("shellies/") or re.match(r"^[^/]+/(online|events/rpc)$", topic)):
            r = self.shelly(topic, text)
            if r:
                return r
        if "json" in self.f:
            return self.generic(topic, text)
        return None

    # -------------------------------------------------------------- Zigbee2MQTT
    def zigbee2mqtt(self, rest, text):
        if rest == "bridge/devices":
            devs = _json(text) or []
            n = 0
            for d in devs if isinstance(devs, list) else []:
                if d.get("type") == "Coordinator" or not d.get("friendly_name"):
                    continue
                df = d.get("definition") or {}
                feats = set()
                for e in df.get("exposes") or []:
                    for x in [e] + list(e.get("features") or []):
                        if x.get("property"):
                            feats.add(Z2M_ALIAS.get(x["property"], x["property"]))
                info = {"maker": df.get("vendor", ""), "model": df.get("model", ""), "about": df.get("description", ""),
                        "ieee": d.get("ieee_address", ""), "via": "Zigbee2MQTT", "power": d.get("power_source", "")}
                from ..catalog import guess_kind
                signals.thing_for(self.gw, f"z2m:{d['friendly_name']}", name=d["friendly_name"],
                                  kind=guess_kind({p: None for p in feats if p}), info=info)
                n += 1
            return f"z2m-devices:{n}"
        if rest.startswith("bridge/") or rest.endswith(("/set", "/get")) or "/set/" in rest:
            return None
        if rest.endswith("/availability"):
            name = rest[: -len("/availability")]
            j = _json(text)
            st = (j or {}).get("state") if isinstance(j, dict) else text
            t = signals.thing_for(self.gw, f"z2m:{name}", create=False)
            if t:
                signals.set_online(t, str(st).lower() == "online")
            return "z2m-avail"
        j = _json(text)
        if not isinstance(j, dict):
            return None
        props = {}
        for k, v in j.items():
            k2 = Z2M_ALIAS.get(k, k)
            if k2 is None or isinstance(v, (dict, list)):
                continue
            if k2 == "contact" and isinstance(v, bool):
                v = "closed" if v else "open"           # Zigbee2MQTT: contact true = magnet near = closed
            if k2 in KNOWN:
                props[k2] = v
        if j.get("action") in ("", None):
            props.pop("action", None)
        elif str(j.get("action")).lower() in ("emergency", "sos", "panic", "alarm"):
            props["panic"] = True                    # SOS / panic buttons report an "emergency" action
        if not props:
            return None
        signals.ingest(self.gw, f"z2m:{rest}", props, name=rest, info={"via": "Zigbee2MQTT"})
        return "z2m-state"

    # -------------------------------------------------------------- Tasmota
    def tasmota(self, topic, text):
        kind, dev, *rest = topic.split("/")
        sub = "/".join(rest)
        ext = f"tas:{dev}"
        if kind == "tele" and sub == "LWT":
            t = signals.thing_for(self.gw, ext, name=dev, kind="switch", info={"via": "Tasmota"})
            signals.set_online(t, text.lower() == "online")
            return "tas-lwt"
        props = {}
        if kind == "stat" and sub.startswith("POWER"):
            props["state"] = text
        else:
            j = _json(text)
            if not isinstance(j, dict):
                return None
            for k, v in j.items():
                if k.startswith("POWER") and isinstance(v, str):
                    props["state"] = v
                elif k == "ENERGY" and isinstance(v, dict):
                    for a, b in (("Power", "power"), ("Total", "energy"), ("Voltage", "voltage"), ("Current", "current")):
                        if a in v:
                            props[b] = v[a]
                elif isinstance(v, dict):
                    for a, b in (("Temperature", "temperature"), ("Humidity", "humidity"), ("Pressure", "pressure"),
                                 ("Illuminance", "illuminance"), ("PM2.5", "pm25")):
                        if a in v:
                            props[b] = v[a]
                elif k.startswith("Switch") and isinstance(v, str):
                    props["input"] = v
        if not props:
            return None
        signals.ingest(self.gw, ext, props, name=dev, info={"via": "Tasmota"})
        return "tasmota"

    # -------------------------------------------------------------- Shelly
    def shelly(self, topic, text):
        if topic.startswith("shellies/"):
            parts = topic.split("/")
            if len(parts) < 3 or parts[-1] in ("command", "announce") or parts[1] == "command":
                return None
            dev, rest = parts[1], "/".join(parts[2:])
            ext = f"shelly:{dev}"
            props = {}
            if rest == "online":
                t = signals.thing_for(self.gw, ext, name=dev, info={"via": "Shelly"}, props={"state": None})
                signals.set_online(t, text == "true")
                return "shelly1-online"
            if re.match(r"^relay/\d+$", rest):
                props["state"] = text
            elif re.match(r"^relay/\d+/power$", rest):
                props["power"] = text
            elif rest == "sensor/state":
                props["contact"] = "open" if text == "open" else "closed"
            elif rest == "sensor/flood":
                props["water_leak"] = text
            elif rest == "sensor/smoke":
                props["smoke"] = text
            elif rest == "sensor/motion":
                props["occupancy"] = text
            elif rest == "sensor/temperature":
                props["temperature"] = text
            elif rest == "sensor/humidity":
                props["humidity"] = text
            elif rest == "sensor/battery":
                props["battery"] = text
            elif rest == "sensor/vibration":
                props["vibration"] = text
            elif re.match(r"^input/\d+$", rest):
                props["input"] = text
            elif re.match(r"^input_event/\d+$", rest):
                j = _json(text) or {}
                ev = {"S": "single", "L": "long", "SS": "double", "SSS": "triple"}.get(j.get("event"), "")
                if ev:
                    props["action"] = ev
            if not props:
                return None
            signals.ingest(self.gw, ext, props, name=dev, info={"via": "Shelly"})
            return "shelly1"
        dev, rest = topic.split("/", 1)
        ext = f"shelly:{dev}"
        if rest == "online":
            if not dev.lower().startswith("shelly"):
                return None
            t = signals.thing_for(self.gw, ext, name=dev, info={"via": "Shelly", "gen": 2}, props={"state": None})
            signals.set_online(t, text == "true")
            return "shelly2-online"
        j = _json(text)
        if not isinstance(j, dict) or j.get("method") not in ("NotifyStatus", "NotifyFullStatus", "NotifyEvent"):
            return None
        params = j.get("params") or {}
        props = {}
        if j["method"] == "NotifyEvent":
            for ev in params.get("events") or []:
                e = {"single_push": "single", "double_push": "double", "triple_push": "triple",
                     "long_push": "long"}.get(ev.get("event"))
                if e:
                    props["action"] = e
        for comp, st in params.items():
            if not isinstance(st, dict):
                continue
            if comp.startswith("switch:") and comp != "switch:0":
                continue
            if "output" in st:
                props["state"] = st["output"]
            if "apower" in st:
                props["power"] = st["apower"]
            if "voltage" in st and comp.startswith("switch"):
                props["voltage"] = st["voltage"]
            if (st.get("aenergy") or {}).get("total") is not None:
                props["energy"] = round(st["aenergy"]["total"] / 1000, 3)
            if comp.startswith("input:") and "state" in st and st["state"] is not None:
                props["input"] = st["state"]
            if comp.startswith("temperature:") and "tC" in st:
                props["temperature"] = st["tC"]
            if comp.startswith("humidity:") and "rh" in st:
                props["humidity"] = st["rh"]
            if comp.startswith("devicepower:"):
                props["battery"] = (st.get("battery") or {}).get("percent")
            if comp.startswith("smoke:") and "alarm" in st:
                props["smoke"] = st["alarm"]
            if comp.startswith("flood:") and "alarm" in st:
                props["water_leak"] = st["alarm"]
        props = {k: v for k, v in props.items() if v is not None}
        if not props:
            return None
        signals.ingest(self.gw, ext, props, name=dev, info={"via": "Shelly", "gen": 2})
        return "shelly2"

    # -------------------------------------------------------------- Home Assistant discovery (ESPHome…)
    def ha_config(self, topic, text):
        parts = topic.split("/")
        comp = parts[1] if len(parts) >= 4 else ""
        j = _json(text)
        if not isinstance(j, dict) or comp not in ("binary_sensor", "sensor", "switch", "light", "lock", "siren",
                                                   "button", "event"):
            return None
        c = {HA_ABBR.get(k, k): v for k, v in j.items()}
        base = c.get("~", "")
        for k in list(c):
            if isinstance(c[k], str) and k.endswith("_topic") and "~" in c[k]:
                c[k] = c[k].replace("~", base)
        dev = {HA_DEV_ABBR.get(k, k): v for k, v in (c.get("device") or {}).items()}
        ids = dev.get("identifiers")
        dev_id = (ids[0] if isinstance(ids, list) and ids else ids) or c.get("unique_id") or parts[-2]
        ext = f"ha:{dev_id}"
        cls = c.get("device_class") or ""
        if comp == "binary_sensor":
            prop = HA_BINARY.get(cls, "input")
        elif comp == "sensor":
            prop = cls if cls in HA_SENSOR else None
            if prop is None:
                return None                              # other numbers (signal, uptime…) are not things
        elif comp == "lock":
            prop = "lock"
        else:
            prop = "state"
        ent = {"comp": comp, "prop": prop, "state_topic": c.get("state_topic", ""),
               "command_topic": c.get("command_topic", ""), "tpl": c.get("value_template", ""),
               "on": str(c.get("payload_on", "ON")), "off": str(c.get("payload_off", "OFF")),
               "lock": str(c.get("payload_lock", "LOCK")), "unlock": str(c.get("payload_unlock", "UNLOCK")),
               "locked": str(c.get("state_locked", "LOCKED")), "uid": c.get("unique_id", "")}
        name = dev.get("name") or c.get("name") or dev_id
        from ..catalog import guess_kind
        t = signals.thing_for(self.gw, ext, name=name, kind=guess_kind({prop: None}),
                              info={"via": "Home Assistant discovery", "maker": dev.get("manufacturer", ""),
                                    "model": dev.get("model", ""), "firmware": dev.get("sw_version", "")})
        cfg = dict(t.config or {})
        ha = dict(cfg.get("ha") or {})
        ents = [e for e in ha.get("entities", []) if e.get("uid") != ent["uid"] or not ent["uid"]]
        ents.append(ent)
        ha["entities"] = ents
        cfg["ha"] = ha
        from ..models import Thing
        Thing.objects.filter(pk=t.pk).update(config=cfg)
        if ent["state_topic"]:
            lst = self.ha.setdefault(ent["state_topic"], [])
            lst[:] = [x for x in lst if not (x[0] == ext and x[1] == prop)] + [(ext, prop, ent)]
            if self.subscribe:
                self.subscribe(ent["state_topic"])
        if c.get("availability_topic"):
            self.avail[c["availability_topic"]] = (ext, str(c.get("payload_available", "online")),
                                                   str(c.get("payload_not_available", "offline")))
            if self.subscribe:
                self.subscribe(c["availability_topic"])
        # the kind follows the most telling entity
        kinds = {e["prop"] for e in ents}
        k = guess_kind({p: None for p in kinds})
        if not t.reviewed and k != t.kind:
            Thing.objects.filter(pk=t.pk).update(kind=k)
        return "ha-config"

    def ha_state(self, topic, text):
        for ext, prop, ent in self.ha.get(topic, []):
            v = template(ent.get("tpl"), text)
            if v is None:
                continue
            if ent["comp"] == "binary_sensor":
                on = str(v) == ent["on"]
                v = ("open" if on else "closed") if prop == "contact" else ("unlocked" if on else "locked") \
                    if prop == "lock" else on
            elif ent["comp"] in ("switch", "light", "siren"):
                v = "on" if str(v) == ent["on"] else "off" if str(v) == ent["off"] else v
            elif ent["comp"] == "lock":
                v = "locked" if str(v) == ent["locked"] else "unlocked"
            signals.ingest(self.gw, ext, {prop: v})
        return "ha-state"

    # -------------------------------------------------------------- anything else
    def claimed_topic(self, topic, text):
        from ..models import Thing
        for t in Thing.objects.filter(pk__in=self.claimed.get(topic, [])):
            cfg = t.config or {}
            props = read_mapped(cfg, text)
            if props:
                signals.update(t, props)
        return "claimed"

    def generic(self, topic, text):
        j = _json(text)
        if isinstance(j, dict):
            props = {k.lower(): v for k, v in j.items() if k.lower() in KNOWN and not isinstance(v, (dict, list))}
            if props:
                name = topic.rsplit("/", 1)[-1] if not topic.endswith(("/state", "/status")) else topic.split("/")[-2]
                signals.ingest(self.gw, f"mqtt:{topic}", props, name=name, info={"via": "MQTT", "topic": topic})
                return "json"
        self.heard[topic] = {"sample": text[:200], "at": time.time()}
        return "heard"

    def flush_heard(self):
        if not self.heard:
            return
        from ..models import Gateway
        g = Gateway.objects.filter(pk=self.gw.pk).first()
        if not g:
            return
        h = dict(g.heard or {})
        h.update(self.heard)
        if len(h) > 300:
            h = dict(sorted(h.items(), key=lambda kv: -kv[1].get("at", 0))[:300])
        Gateway.objects.filter(pk=g.pk).update(heard=h)
        self.heard = {}


def template(tpl, text):
    """The simple Home Assistant templates: {{ value }}, {{ value_json.a.b }}, {{ value_json['a'] }}, with an
    optional `| float` / `| int` / `| round(n)`.  Anything else: the raw value."""
    if not tpl:
        return text
    m = re.search(r"\{\{\s*value(_json)?((?:\.[A-Za-z0-9_]+|\[['\"][^'\"]+['\"]\])*)\s*(\|[^}]*)?\}\}", tpl)
    if not m:
        return text
    if not m.group(1):
        v = text
    else:
        v = _json(text)
        for part in re.findall(r"\.([A-Za-z0-9_]+)|\[['\"]([^'\"]+)['\"]\]", m.group(2) or ""):
            key = part[0] or part[1]
            if not isinstance(v, dict) or key not in v:
                return None
            v = v[key]
    flt = (m.group(3) or "")
    if "float" in flt or "round" in flt or "int" in flt:
        try:
            v = float(v)
            v = int(v) if "int" in flt else v
        except (TypeError, ValueError):
            pass
    return v


def read_mapped(cfg, text):
    """A thing made from a "heard" topic: {topic, key (JSON path, empty = the whole payload), prop, map}."""
    prop = cfg.get("prop") or "state"
    key = cfg.get("key") or ""
    v = text
    if key:
        j = _json(text)
        for part in key.split("."):
            if not isinstance(j, dict) or part not in j:
                return {}
            j = j[part]
        v = j
    mp = cfg.get("map") or {}
    if str(v) in mp:
        v = mp[str(v)]
    return {prop: v}


# ------------------------------------------------------------------ the connection
def connect_args(gw):
    from ..models import IotSettings
    if not gw.host or gw.host in ("127.0.0.1", "localhost", "box"):
        s = IotSettings.get()
        return "127.0.0.1", gw.port or 1883, gw.username or s.broker_user, gw.get_password() or s.broker_password()
    return gw.host, gw.port or 1883, gw.username, gw.get_password()


def _client(cid):
    import paho.mqtt.client as mqtt
    try:
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cid)
    except AttributeError:                      # paho-mqtt 1.x
        return mqtt.Client(client_id=cid)


class MqttWorker(Worker):
    def work(self):
        host, port, user, pw = connect_args(self.gw)
        router = Router(self.gw)
        cli = _client(f"ehs-iot-{str(self.gw.pk)[:8]}")
        if user:
            cli.username_pw_set(user, pw or None)
        if self.gw.cfg("tls"):
            cli.tls_set()
        state = {"ok": False, "err": "", "n": 0}
        lock = threading.Lock()

        def on_connect(c, ud, flags, rc, *a):
            code = getattr(rc, "value", rc)
            if code == 0:
                state["ok"] = True
                for s in subscriptions(self.gw):
                    c.subscribe(s)
                for t in list(router.ha) + list(router.avail):
                    c.subscribe(t)
                self.status("ok", f"connected to {host}:{port}")
            else:
                state["err"] = f"the broker refused the connection ({rc})"

        def on_disconnect(c, ud, *a):
            state["ok"] = False

        def on_message(c, ud, msg):
            with lock:
                state["n"] += 1
                signals.safe(router.handle)(msg.topic, msg.payload)

        router.subscribe = lambda t: cli.subscribe(t)
        cli.on_connect, cli.on_disconnect, cli.on_message = on_connect, on_disconnect, on_message
        try:
            cli.connect(host, int(port), keepalive=30)
        except OSError as e:
            raise GatewayError(f"cannot reach the broker {host}:{port} ({e})") from None
        cli.loop_start()
        try:
            last_flush = time.time()
            while not self.stopped.is_set():
                self.wait(2)
                if state["err"]:
                    raise GatewayError(state["err"])
                if time.time() - last_flush > 10:
                    last_flush = time.time()
                    with lock:
                        signals.safe(router.flush_heard)()
                        if state["ok"]:
                            self.status("ok", f"connected to {host}:{port} · {state['n']} messages")
                    from ..models import Gateway
                    g = Gateway.objects.filter(pk=self.gw.pk).only("config").first()
                    if g and g.config != self.gw.config:
                        self.gw.config = g.config
                        with lock:
                            router.reload_claims()
                            for t in list(router.claimed):
                                cli.subscribe(t)
                if not state["ok"] and not cli.is_connected():
                    self.status("error", "disconnected — trying again")
        finally:
            cli.loop_stop()
            try:
                cli.disconnect()
            except Exception:
                pass


def publish(gw, topic, payload, retain=False):
    import paho.mqtt.publish as pub
    host, port, user, pw = connect_args(gw)
    auth = {"username": user, "password": pw} if user else None
    if isinstance(payload, (dict, list)):
        payload = json.dumps(payload)
    try:
        pub.single(topic, payload, hostname=host, port=int(port), auth=auth, retain=retain,
                   client_id=f"ehs-cmd-{int(time.time() * 1000) % 100000}", keepalive=10)
    except Exception as e:
        raise GatewayError(f"MQTT: {e}") from None


def command_message(thing, cmd, value=None):
    """(topic, payload) for a command — no network, for the tests too."""
    gw, ext = thing.gateway, thing.ext_id
    if ext.startswith("z2m:"):
        base = gw.cfg("z2m_base", "zigbee2mqtt")
        name = ext[4:]
        if cmd in ("on", "off", "toggle"):
            if thing.kind == "siren":
                return f"{base}/{name}/set", ({"warning": {"mode": "burglar", "level": "very_high", "strobe": True,
                                                           "duration": int(value or 60)}} if cmd == "on" else
                                              {"warning": {"mode": "stop"}})
            return f"{base}/{name}/set", {"state": cmd.upper()}
        if cmd in ("lock", "unlock"):
            return f"{base}/{name}/set", {"state": cmd.upper()}
        if cmd == "siren":
            return f"{base}/{name}/set", {"warning": {"mode": "burglar", "duration": int(value or 60)}}
    if ext.startswith("tas:"):
        if cmd in ("on", "off", "toggle"):
            return f"cmnd/{ext[4:]}/POWER", cmd.upper()
    if ext.startswith("shelly:"):
        dev = ext[7:]
        if (thing.info or {}).get("gen") == 2:
            if cmd in ("on", "off"):
                return f"{dev}/rpc", {"id": 1, "src": "ehs-iot", "method": "Switch.Set",
                                      "params": {"id": 0, "on": cmd == "on"}}
            if cmd == "toggle":
                return f"{dev}/rpc", {"id": 1, "src": "ehs-iot", "method": "Switch.Toggle", "params": {"id": 0}}
        if cmd in ("on", "off", "toggle"):
            return f"shellies/{dev}/relay/0/command", cmd
    if ext.startswith("ha:"):
        for e in ((thing.config or {}).get("ha") or {}).get("entities", []):
            if not e.get("command_topic"):
                continue
            if cmd in ("on", "off") and e["comp"] in ("switch", "light", "siren"):
                return e["command_topic"], e["on"] if cmd == "on" else e["off"]
            if cmd in ("lock", "unlock") and e["comp"] == "lock":
                return e["command_topic"], e[cmd]
            if e["comp"] == "button":
                return e["command_topic"], "PRESS"
    cfg = thing.config or {}
    if cfg.get("command_topic"):
        payload = (cfg.get("commands") or {}).get(cmd, cmd.upper())
        return cfg["command_topic"], payload
    raise GatewayError(f"{thing.name} does not take “{cmd}” over MQTT (no command topic known)")


def command(thing, cmd, value=None):
    topic, payload = command_message(thing, cmd, value)
    publish(thing.gateway, topic, payload)
    return f"{thing.name}: {cmd} → {topic}"
