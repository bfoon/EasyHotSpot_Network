"""Smart-home gateways and devices: a Zigbee2MQTT bridge with Zigbee sensors, Tasmota and Shelly relays, an ESPHome
board (Home Assistant discovery) and an ESP32 that calls a webhook."""
import json
import random
import threading
import time
import urllib.parse

from . import httplite, mqttlite
from .base import Device
from .httplite import send

# Zigbee devices as Zigbee2MQTT describes them
ZIGBEE = {
    "door": {"vendor": "Aqara", "model": "MCCGQ11LM", "description": "Door and window sensor",
             "props": ["contact", "battery", "voltage", "device_temperature"], "state": {"contact": True, "battery": 100}},
    "motion": {"vendor": "Aqara", "model": "RTCGQ11LM", "description": "Human body movement and illuminance sensor",
               "props": ["occupancy", "illuminance_lux", "battery"], "state": {"occupancy": False, "battery": 97,
                                                                               "illuminance_lux": 120}},
    "smoke": {"vendor": "Heiman", "model": "HS1SA", "description": "Smoke detector",
              "props": ["smoke", "battery", "tamper", "battery_low"], "state": {"smoke": False, "battery": 100}},
    "leak": {"vendor": "Aqara", "model": "SJCGQ11LM", "description": "Water leak sensor",
             "props": ["water_leak", "battery"], "state": {"water_leak": False, "battery": 100}},
    "gas": {"vendor": "Heiman", "model": "HS1CG", "description": "Combustible gas sensor", "props": ["gas"],
            "state": {"gas": False}},
    "sos": {"vendor": "Heiman", "model": "HS1EB-E", "description": "Panic / emergency button",
            "props": ["action", "battery"], "state": {"battery": 100}},
    "button": {"vendor": "Aqara", "model": "WXKG11LM", "description": "Wireless mini switch",
               "props": ["action", "battery"], "state": {"battery": 100}},
    "vibration": {"vendor": "Aqara", "model": "DJT11LM", "description": "Vibration sensor",
                  "props": ["vibration", "strength", "battery"], "state": {"vibration": False, "battery": 100}},
    "climate": {"vendor": "SONOFF", "model": "SNZB-02", "description": "Temperature and humidity sensor",
                "props": ["temperature", "humidity", "battery"], "state": {"temperature": 26.4, "humidity": 58,
                                                                           "battery": 100}},
    "relay": {"vendor": "SONOFF", "model": "BASICZBR3", "description": "Zigbee smart switch", "props": ["state"],
              "state": {"state": "OFF"}, "set": True},
    "plug": {"vendor": "Tuya", "model": "TS011F_plug_1", "description": "Smart plug with power monitoring",
             "props": ["state", "power", "energy", "voltage", "current"],
             "state": {"state": "ON", "power": 46, "energy": 3.21, "voltage": 231, "current": 0.2}, "set": True},
    "siren": {"vendor": "Heiman", "model": "HS2WD-E", "description": "Smart siren", "props": ["warning", "battery"],
              "state": {"battery": 100}, "set": True},
    "lock": {"vendor": "Yale", "model": "YRD226HA2619", "description": "Touchscreen deadbolt",
             "props": ["state", "lock_state", "battery"], "state": {"state": "LOCK", "lock_state": "locked",
                                                                   "battery": 88}, "set": True},
}
DEFAULT_ZIGBEE = [("Front door", "door"), ("Back door", "door"), ("Reception motion", "motion"),
                  ("Kitchen smoke", "smoke"), ("Server room water", "leak"), ("Reception panic", "sos"),
                  ("Server room climate", "climate"), ("Outside lights", "relay"), ("Gate siren", "siren"),
                  ("Desk button", "button")]


class _Mqtt(Device):
    """A device that lives on MQTT (the box's broker, or any)."""
    group = "Smart home (MQTT)"

    def start(self):
        super().start()
        s = self.lab.settings
        host = s.get("mqtt_host") or s.get("box") or "127.0.0.1"
        will = self.will() if hasattr(self, "will") else None
        self.mq = mqttlite.Client(host, s.get("mqtt_port") or 1883, s.get("mqtt_user") or "", s.get("mqtt_pass") or "",
                                  client_id=f"lab-{self.kind}-{self.name}"[:23].replace(" ", "_"), name=self.name,
                                  will=will)
        self.mq.on_message = self.on_message
        self.mq.on_connect = self.on_connect
        for t in self.topics():
            self.mq.subscribe(t)
        self.mq.start()
        self.thread(self._periodic)

    def stop(self):
        if getattr(self, "mq", None):
            self.mq.stop()
        super().stop()

    def topics(self):
        return []

    def on_connect(self):
        pass

    def on_message(self, topic, payload):
        pass

    def pub(self, topic, payload, retain=True):
        if isinstance(payload, (dict, list)):
            payload = json.dumps(payload)
        self.mq.publish(topic, payload, retain)

    def _periodic(self):
        while not self.stopped.wait(60):
            self.tick()

    def tick(self):
        pass


class Zigbee2MQTT(_Mqtt):
    kind = "z2m"
    label = "Zigbee2MQTT bridge"
    models = {"SONOFF ZBDongle-E": {"label": "Zigbee2MQTT with a SONOFF ZBDongle-E"},
              "SLZB-06": {"label": "Zigbee2MQTT on an SMLIGHT SLZB-06 (network coordinator)"}}
    defaults = {"base": "zigbee2mqtt"}

    def __init__(self, lab, cfg):
        super().__init__(lab, cfg)
        if "devices" not in self.cfg:
            self.cfg["devices"] = [{"name": n, "type": t, "ieee": f"0x00158d000{random.randint(1000000, 9999999)}"}
                                   for n, t in DEFAULT_ZIGBEE]
        self.devices = self.cfg["devices"]
        self.state = {d["name"]: dict(ZIGBEE[d["type"]]["state"]) for d in self.devices}

    def base(self):
        return self.cfg.get("base") or "zigbee2mqtt"

    def will(self):
        return (f"{self.base()}/bridge/state", b'{"state":"offline"}')

    def topics(self):
        return [f"{self.base()}/+/set"]

    def on_connect(self):
        b = self.base()
        self.pub(f"{b}/bridge/state", {"state": "online"})
        devs = [{"type": "Coordinator", "friendly_name": "Coordinator", "ieee_address": "0x00124b0000000001"}]
        for d in self.devices:
            z = ZIGBEE[d["type"]]
            devs.append({"type": "EndDevice" if "set" not in z else "Router", "friendly_name": d["name"],
                         "ieee_address": d["ieee"], "power_source": "Battery" if "battery" in z["props"] else "Mains",
                         "interview_completed": True, "supported": True,
                         "definition": {"vendor": z["vendor"], "model": z["model"], "description": z["description"],
                                        "exposes": [{"type": "binary" if p in ("contact", "occupancy", "smoke")
                                                     else "numeric", "property": p, "name": p} for p in z["props"]]}})
        self.pub(f"{b}/bridge/devices", devs)
        for d in self.devices:
            self.pub(f"{b}/{d['name']}/availability", {"state": "online"})
            self.report(d["name"])
        self.log(f"bridge online with {len(self.devices)} Zigbee devices")

    def report(self, name, extra=None):
        st = dict(self.state[name], linkquality=random.randint(60, 220), **(extra or {}))
        self.pub(f"{self.base()}/{name}", st, retain="action" not in (extra or {}))

    def set(self, name, **kv):
        self.state[name].update(kv)
        self.report(name)
        self.log(f"{name}: " + ", ".join(f"{k}={v}" for k, v in kv.items()), "event")
        self.changed()

    def on_message(self, topic, payload):
        name = topic[len(self.base()) + 1:-4]
        dev = next((d for d in self.devices if d["name"] == name), None)
        if not dev:
            return
        try:
            j = json.loads(payload)
        except ValueError:
            j = {"state": payload.decode()}
        z = ZIGBEE[dev["type"]]
        if "warning" in j:
            mode = (j["warning"] or {}).get("mode", "burglar")
            self.log(f"box: {name} siren {'STOP' if mode == 'stop' else 'ON 🔊 (' + mode + ')'}", "event")
            self.set(name, state="OFF" if mode == "stop" else "ON")
            return
        if "state" in j:
            want = str(j["state"]).upper()
            if dev["type"] == "lock":
                self.set(name, state=want, lock_state="locked" if want == "LOCK" else "unlocked")
            elif "set" in z:
                cur = self.state[name].get("state", "OFF")
                new = ("OFF" if cur == "ON" else "ON") if want == "TOGGLE" else want
                self.log(f"box: {name} → {new}", "event")
                self.set(name, state=new, **({"power": random.randint(30, 60) if new == "ON" else 0}
                                             if dev["type"] == "plug" else {}))

    def actions(self):
        a = []
        for d in self.devices:
            n, t = d["name"], d["type"]
            if t == "door":
                a += [(f"{n}|open", f"{n}: open"), (f"{n}|close", f"{n}: close")]
            elif t == "motion":
                a.append((f"{n}|motion", f"{n}: movement"))
            elif t in ("smoke", "leak", "gas", "vibration"):
                a += [(f"{n}|alarm", f"{n}: ALARM"), (f"{n}|clear", f"{n}: clear")]
            elif t == "sos":
                a.append((f"{n}|press", f"{n}: PRESS"))
            elif t == "button":
                a += [(f"{n}|single", f"{n}: click"), (f"{n}|double", f"{n}: double"), (f"{n}|hold", f"{n}: hold")]
            elif t == "climate":
                a += [(f"{n}|hot", f"{n}: 33 °C"), (f"{n}|cool", f"{n}: 24 °C")]
            elif t in ("relay", "plug"):
                a.append((f"{n}|toggle", f"{n}: switch"))
            if "battery" in ZIGBEE[t]["props"]:
                a.append((f"{n}|lowbat", f"{n}: battery low"))
            a.append((f"{n}|offline", f"{n}: unplug / out of range"))
        return a

    def act(self, key, **kw):
        n, _, what = key.partition("|")
        dev = next((d for d in self.devices if d["name"] == n), None)
        if not dev:
            return super().act(key, **kw)
        t = dev["type"]
        prop = {"smoke": "smoke", "leak": "water_leak", "gas": "gas", "vibration": "vibration"}.get(t)
        if what == "open":
            self.set(n, contact=False)
        elif what == "close":
            self.set(n, contact=True)
        elif what == "motion":
            self.set(n, occupancy=True)
            threading.Timer(60 if not kw.get("fast") else 2, lambda: self.set(n, occupancy=False)).start()
        elif what == "alarm":
            self.set(n, **{prop: True})
        elif what == "clear":
            self.set(n, **{prop: False})
        elif what == "press":
            self.report(n, {"action": "emergency"})
            self.log(f"{n}: EMERGENCY button", "event")
        elif what in ("single", "double", "hold"):
            self.report(n, {"action": what})
            self.log(f"{n}: {what}", "event")
        elif what == "hot":
            self.set(n, temperature=33.1)
        elif what == "cool":
            self.set(n, temperature=24.2)
        elif what == "toggle":
            cur = self.state[n].get("state", "OFF")
            self.set(n, state="OFF" if cur == "ON" else "ON")
        elif what == "lowbat":
            self.set(n, battery=7)
        elif what == "offline":
            self.pub(f"{self.base()}/{n}/availability", {"state": "offline"})
            self.log(f"{n}: offline", "event")
            threading.Timer(120, lambda: self.pub(f"{self.base()}/{n}/availability", {"state": "online"})).start()
        return None

    def random_event(self):
        d = random.choice(self.devices)
        if d["type"] == "door":
            self.act(f"{d['name']}|open")
            threading.Timer(random.randint(4, 30), self.act, args=(f"{d['name']}|close",)).start()
        elif d["type"] == "motion":
            self.act(f"{d['name']}|motion")
        elif d["type"] == "climate":
            t = round(self.state[d["name"]]["temperature"] + random.uniform(-0.6, 0.6), 1)
            self.set(d["name"], temperature=t)
        elif d["type"] == "button":
            self.act(f"{d['name']}|single")

    def tick(self):
        for d in self.devices:
            if d["type"] == "climate":
                st = self.state[d["name"]]
                st["temperature"] = round(st["temperature"] + random.uniform(-0.3, 0.3), 1)
                st["humidity"] = max(20, min(95, st["humidity"] + random.randint(-1, 1)))
            self.report(d["name"])

    def describe(self):
        s = self.lab.settings
        return [f"{len(self.devices)} Zigbee devices on MQTT {s.get('mqtt_host') or s.get('box')}:{s.get('mqtt_port', 1883)}"
                f" (base topic {self.base()}). On the box: Sense › Gateways › Add › MQTT (empty address = the box's "
                f"broker). They appear under Devices as new."]


class Tasmota(_Mqtt):
    kind = "tasmota"
    label = "Tasmota device"
    models = {"Sonoff S31": {"label": "Sonoff S31 plug with Tasmota (energy)", "defaults": {"energy": True}},
              "Sonoff TH16": {"label": "Sonoff TH16 relay with Tasmota (temperature)", "defaults": {"temp": True}},
              "Sonoff Basic": {"label": "Sonoff Basic R2 relay with Tasmota"}}

    def __init__(self, lab, cfg):
        super().__init__(lab, cfg)
        self.topic = self.cfg.setdefault("topic", "tasmota_" + "".join(random.choice("0123456789ABCDEF")
                                                                        for _ in range(6)))
        self.power = "OFF"
        self.w = 0.0

    def will(self):
        return (f"tele/{self.topic}/LWT", b"Offline")

    def topics(self):
        return [f"cmnd/{self.topic}/POWER", f"cmnd/{self.topic}/POWER1"]

    def on_connect(self):
        self.pub(f"tele/{self.topic}/LWT", "Online")
        self._state()
        self.tick()

    def on_message(self, topic, payload):
        p = payload.decode().upper() or "TOGGLE"
        new = ("OFF" if self.power == "ON" else "ON") if p in ("TOGGLE", "2") else ("ON" if p in ("ON", "1") else "OFF")
        self.log(f"box: power {new}", "event")
        self.set_power(new)

    def set_power(self, v):
        self.power = v
        self.pub(f"stat/{self.topic}/POWER", v, retain=False)
        self.pub(f"stat/{self.topic}/RESULT", {"POWER": v}, retain=False)
        self._state()
        self.changed()

    def _state(self):
        self.pub(f"tele/{self.topic}/STATE", {"Time": time.strftime("%Y-%m-%dT%H:%M:%S"), "POWER": self.power,
                                              "Wifi": {"RSSI": random.randint(40, 90)}}, retain=False)

    def tick(self):
        j = {"Time": time.strftime("%Y-%m-%dT%H:%M:%S")}
        if self.cfg.get("energy"):
            p = random.randint(40, 1200) if self.power == "ON" else 0
            self.w += p / 60000
            j["ENERGY"] = {"Total": round(self.w, 3), "Power": p, "Voltage": random.randint(225, 236),
                           "Current": round(p / 230, 3)}
        if self.cfg.get("temp"):
            j["DS18B20"] = {"Temperature": round(random.uniform(24, 31), 1)}
        self.pub(f"tele/{self.topic}/SENSOR", j, retain=False)

    def actions(self):
        return [("on", "Switch on (button on the device)"), ("off", "Switch off"), ("report", "Send readings now")]

    def act(self, key, **kw):
        if key in ("on", "off"):
            return self.set_power(key.upper())
        if key == "report":
            return self.tick()
        return super().act(key, **kw)

    def describe(self):
        return [f"Tasmota topic {self.topic} on MQTT — appears on the box by itself (MQTT gateway)."]


class ShellyPlus(_Mqtt):
    kind = "shelly"
    label = "Shelly Plus 1PM"
    models = {"Plus 1PM": {"label": "Shelly Plus 1PM — relay with power metering (HTTP + MQTT)"},
              "Pro 1PM": {"label": "Shelly Pro 1PM — DIN relay (HTTP + MQTT)"}}
    defaults = {"port": 0, "mqtt": True}

    def __init__(self, lab, cfg):
        super().__init__(lab, cfg)
        self.dev_id = self.cfg.setdefault("dev_id", "shellyplus1pm-" + "".join(random.choice("0123456789abcdef")
                                                                                for _ in range(12)))
        self.output = False
        self.apower = 0.0
        self.total = 0.0
        self.srv = None

    def will(self):
        return (f"{self.dev_id}/online", b"false")

    def start(self):
        if self.cfg.get("mqtt", True):
            super().start()
        else:
            Device.start(self)
        try:
            self.srv = httplite.serve(self, self.lab.settings.get("bind") or "0.0.0.0", int(self.cfg.get("port") or 0))
            self.cfg["port"] = self.srv.server_address[1]
            self.log(f"HTTP on port {self.cfg['port']}")
        except OSError as e:
            self.log(f"HTTP port: {e}", "error")

    def stop(self):
        if self.srv:
            self.srv.shutdown()
            self.srv.server_close()
            self.srv = None
        super().stop()

    def topics(self):
        return [f"{self.dev_id}/rpc"]

    def rpc_status(self):
        return {"switch:0": {"id": 0, "source": "lab", "output": self.output, "apower": self.apower, "voltage": 230.1,
                             "current": round(self.apower / 230, 3), "aenergy": {"total": round(self.total, 3)},
                             "temperature": {"tC": 41.2}}, "input:0": {"id": 0, "state": False},
                "sys": {"mac": self.dev_id.split("-")[-1].upper(), "uptime": int(time.time()) % 100000}}

    def on_connect(self):
        self.pub(f"{self.dev_id}/online", "true")
        self.notify()

    def notify(self):
        if getattr(self, "mq", None):
            self.pub(f"{self.dev_id}/events/rpc", {"src": self.dev_id, "dst": f"{self.dev_id}/events",
                                                   "method": "NotifyStatus", "params": {"ts": time.time(),
                                                                                       "switch:0": self.rpc_status()["switch:0"]}},
                     retain=False)
        self.changed()

    def switch(self, on, src="button"):
        self.output = bool(on)
        self.apower = round(random.uniform(60, 900), 1) if on else 0.0
        self.log(f"{src}: switch {'ON' if on else 'OFF'}", "event")
        self.notify()

    def on_message(self, topic, payload):
        try:
            j = json.loads(payload)
        except ValueError:
            return
        m, p = j.get("method"), j.get("params") or {}
        if m == "Switch.Set":
            self.switch(p.get("on"), "box (MQTT)")
        elif m == "Switch.Toggle":
            self.switch(not self.output, "box (MQTT)")
        if j.get("src") and getattr(self, "mq", None):
            self.pub(f"{j['src']}/rpc", {"id": j.get("id"), "src": self.dev_id, "result": {"was_on": not self.output}},
                     retain=False)

    def tick(self):
        self.total += self.apower / 60
        self.notify()

    def http(self, h):
        u = urllib.parse.urlparse(h.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path == "/rpc/Shelly.GetStatus":
            return send(h, 200, self.rpc_status())
        if u.path == "/rpc/Shelly.GetDeviceInfo":
            return send(h, 200, {"name": self.name, "id": self.dev_id, "mac": self.dev_id.split("-")[-1].upper(),
                                 "model": "SNSW-001P16EU", "gen": 2, "ver": "1.4.4", "app": "Plus1PM"})
        if u.path == "/rpc/Switch.Set":
            self.switch(q.get("on") in ("true", "1"), "box (HTTP)")
            return send(h, 200, {"was_on": not self.output})
        if u.path == "/rpc/Switch.Toggle":
            self.switch(not self.output, "box (HTTP)")
            return send(h, 200, {"was_on": not self.output})
        send(h, 404, {"code": 404, "message": "No handler"})

    def actions(self):
        return [("on", "Switch on (wall switch)"), ("off", "Switch off")]

    def act(self, key, **kw):
        if key in ("on", "off"):
            return self.switch(key == "on")
        return super().act(key, **kw)

    def describe(self):
        return [f"{self.dev_id}: HTTP {self.lab.my_ip()}:{self.cfg['port']} (box gateway “Shelly (HTTP)”, address "
                f"{self.lab.my_ip()}:{self.cfg['port']})" + (" and MQTT (found by itself)" if self.cfg.get("mqtt", True)
                                                              else "")]


class ESPHome(_Mqtt):
    kind = "esphome"
    label = "ESPHome board"
    models = {"Gate controller": {"label": "ESP32 gate controller (ESPHome): contact, relay, temperature"},
              "Generator monitor": {"label": "ESP32 generator monitor (ESPHome): running, fuel low, temperature"}}

    def __init__(self, lab, cfg):
        super().__init__(lab, cfg)
        self.node = self.cfg.setdefault("node", "gate-" + "".join(random.choice("0123456789abcdef") for _ in range(6)))
        self.vals = {"gate": "OFF", "relay": "OFF", "temp": 29.5}

    def will(self):
        return (f"{self.node}/status", b"offline")

    def topics(self):
        return [f"{self.node}/switch/relay/command"]

    def on_connect(self):
        n, dev = self.node, {"identifiers": [self.node], "name": self.name, "manufacturer": "espressif",
                             "model": "esp32dev", "sw_version": "2024.12.0 (ESPHome)"}
        gen = self.cfg["model"] == "Generator monitor"
        self.pub(f"homeassistant/binary_sensor/{n}/gate/config", {
            "name": "Running" if gen else "Gate", "unique_id": f"{n}-gate", "device_class": "running" if gen else "door",
            "state_topic": f"{n}/binary_sensor/gate/state", "availability_topic": f"{n}/status", "device": dev})
        self.pub(f"homeassistant/switch/{n}/relay/config", {
            "name": "Relay", "unique_id": f"{n}-relay", "state_topic": f"{n}/switch/relay/state",
            "command_topic": f"{n}/switch/relay/command", "availability_topic": f"{n}/status", "device": dev})
        self.pub(f"homeassistant/sensor/{n}/temp/config", {
            "name": "Temperature", "unique_id": f"{n}-temp", "device_class": "temperature", "unit_of_measurement": "°C",
            "state_topic": f"{n}/sensor/temperature/state", "availability_topic": f"{n}/status", "device": dev})
        self.pub(f"{n}/status", "online")
        self.publish_all()

    def publish_all(self):
        n = self.node
        self.pub(f"{n}/binary_sensor/gate/state", self.vals["gate"])
        self.pub(f"{n}/switch/relay/state", self.vals["relay"])
        self.pub(f"{n}/sensor/temperature/state", f"{self.vals['temp']:.1f}")
        self.changed()

    def on_message(self, topic, payload):
        v = payload.decode().upper()
        self.vals["relay"] = "ON" if v == "ON" else "OFF"
        self.log(f"box: relay {self.vals['relay']}", "event")
        self.publish_all()

    def tick(self):
        self.vals["temp"] = round(self.vals["temp"] + random.uniform(-0.4, 0.4), 1)
        self.publish_all()

    def actions(self):
        return [("gate:on", "Gate opens"), ("gate:off", "Gate closes"), ("relay", "Relay (local button)"),
                ("hot", "Temperature 45 °C")]

    def act(self, key, **kw):
        if key.startswith("gate:"):
            self.vals["gate"] = "ON" if key.endswith("on") else "OFF"
            self.log(f"gate {'OPEN' if self.vals['gate'] == 'ON' else 'closed'}", "event")
        elif key == "relay":
            self.vals["relay"] = "OFF" if self.vals["relay"] == "ON" else "ON"
        elif key == "hot":
            self.vals["temp"] = 45.0
        else:
            return super().act(key, **kw)
        self.publish_all()
        return None

    def describe(self):
        return [f"ESPHome node {self.node} with Home Assistant discovery on MQTT — found by itself."]


class WebhookESP32(Device):
    kind = "webhook"
    group = "Webhook devices"
    label = "ESP32 (webhook)"
    models = {"Gate & fence": {"label": "ESP32 gate + electric fence monitor (calls a webhook)"},
              "Tank & pump": {"label": "ESP32 water tank level + pump (calls a webhook)"}}
    defaults = {"port": 0}

    def __init__(self, lab, cfg):
        super().__init__(lab, cfg)
        self.vals = {"contact": "closed", "fence": "normal", "level": 64, "state": "off"}
        self.srv = None

    def url(self):
        s = self.lab.settings
        port = s.get("web_port") or 80
        return f"http://{s.get('box') or '127.0.0.1'}{'' if int(port) == 80 else ':' + str(port)}/iot/hook/" \
               f"{s.get('hook_token') or 'TOKEN'}/"

    def start(self):
        super().start()
        try:
            self.srv = httplite.serve(self, self.lab.settings.get("bind") or "0.0.0.0", int(self.cfg.get("port") or 0))
            self.cfg["port"] = self.srv.server_address[1]
        except OSError as e:
            self.log(f"HTTP port: {e}", "error")
        self.thread(self._heartbeat)

    def stop(self):
        if self.srv:
            self.srv.shutdown()
            self.srv.server_close()
            self.srv = None
        super().stop()

    def _heartbeat(self):
        self.post()
        while not self.stopped.wait(60):
            if self.cfg["model"] == "Tank & pump":
                self.vals["level"] = max(0, min(100, self.vals["level"] + (3 if self.vals["state"] == "on" else -1)))
            self.post()

    def post(self, **extra):
        if not self.lab.settings.get("hook_token"):
            self.log("no webhook token: create a Webhook gateway on the box and paste its token", "warn")
            return
        body = {"device": self.name, "area": self.cfg.get("area", "")}
        if self.cfg["model"] == "Tank & pump":
            body.update({"kind": "sensor", "level": self.vals["level"], "state": self.vals["state"]})
        else:
            body.update({"kind": "door", "contact": self.vals["contact"], "input": self.vals["fence"] != "normal"})
        body.update(extra)
        st, txt = httplite.call(self.url(), body, timeout=6)
        if st != 200:
            self.log(f"webhook → {st} {txt[:80]}", "warn")

    def http(self, h):
        u = urllib.parse.urlparse(h.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        cmd = q.get("cmd", "")
        if cmd in ("on", "off", "open"):
            if cmd == "open":
                self.log("box: OPEN THE GATE", "event")
                self.vals["contact"] = "open"
                threading.Timer(8, lambda: (self.vals.update(contact="closed"), self.post())).start()
            else:
                self.vals["state"] = cmd
                self.log(f"box: pump {cmd}", "event")
            self.post()
            return send(h, 200, {"ok": True})
        send(h, 400, {"error": "cmd=on|off|open"})

    def actions(self):
        if self.cfg["model"] == "Tank & pump":
            return [("low", "Tank nearly empty"), ("full", "Tank full"), ("pump", "Pump on/off")]
        return [("open", "Gate opens"), ("close", "Gate closes"), ("fence", "Electric fence cut!"),
                ("fence_ok", "Fence normal")]

    def act(self, key, **kw):
        v = self.vals
        if key == "open":
            v["contact"] = "open"
        elif key == "close":
            v["contact"] = "closed"
        elif key == "fence":
            v["fence"] = "cut"
        elif key == "fence_ok":
            v["fence"] = "normal"
        elif key == "low":
            v["level"] = 8
        elif key == "full":
            v["level"] = 100
        elif key == "pump":
            v["state"] = "off" if v["state"] == "on" else "on"
        else:
            return super().act(key, **kw)
        self.log(f"{key}", "event")
        self.post()
        self.changed()
        return None

    def describe(self):
        return [f"Calls {self.url()}", f"Command address for the box (device settings › advanced): "
                f'{{"command_url": "http://{self.lab.my_ip()}:{self.cfg["port"]}/?cmd={{cmd}}"}}']
