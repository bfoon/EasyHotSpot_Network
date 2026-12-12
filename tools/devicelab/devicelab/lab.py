"""The lab: its settings (where the box is, the MQTT broker, the webhook token), the simulated devices, saving and
loading, and the "traffic" switch that makes things happen by themselves."""
import json
import os
import random
import socket
import threading

from . import bus
from .doors import DahuaTerminal, HikTerminal
from .industrial import LabBroker, ModbusMeter, TuyaCloud
from .smart import ESPHome, ShellyPlus, Tasmota, WebhookESP32, Zigbee2MQTT
from .zk import ZKMachine

KINDS = {c.kind: c for c in (ZKMachine, HikTerminal, DahuaTerminal, Zigbee2MQTT, Tasmota, ShellyPlus, ESPHome,
                             WebhookESP32, ModbusMeter, TuyaCloud, LabBroker)}
DEFAULTS = {"box": "192.168.10.1", "web_port": 80, "zk_port": 8081, "mqtt_host": "", "mqtt_port": 1883,
            "mqtt_user": "ehs", "mqtt_pass": "", "hook_token": "", "bind": "0.0.0.0", "traffic": 0, "advertise": ""}


def config_path():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "ehs-devicelab.json")


class Lab:
    def __init__(self, settings=None):
        self.settings = dict(DEFAULTS, **(settings or {}))
        self.devices = []
        self.traffic_stop = threading.Event()
        self._ip = None

    # -------------------------------------------------------------- devices
    def add(self, kind, **cfg):
        cls = KINDS[kind]
        d = cls(self, cfg)
        names = {x.name for x in self.devices}
        base, i = d.name, 2
        while d.name in names:
            d.name = d.cfg["name"] = f"{base} {i}"
            i += 1
        self.devices.append(d)
        bus.log("lab", f"added {d.label}: {d.name}")
        return d

    def remove(self, d):
        d.stop()
        self.devices.remove(d)

    def get(self, name):
        return next((d for d in self.devices if d.name == name), None)

    def start_all(self):
        for d in sorted(self.devices, key=lambda x: x.kind != "broker"):    # the broker first
            if not d.running:
                d.start()
        if int(self.settings.get("traffic") or 0):
            self.traffic(int(self.settings["traffic"]))

    def stop_all(self):
        self.traffic_stop.set()
        for d in self.devices:
            if d.running:
                d.stop()

    def traffic(self, every):
        """Every ~`every` seconds something happens on a random device."""
        self.traffic_stop.clear()

        def run():
            while not self.traffic_stop.wait(max(2, random.expovariate(1 / max(2, every)))):
                live = [d for d in self.devices if d.running and d.kind != "broker"]
                if live:
                    try:
                        random.choice(live).random_event()
                    except Exception as e:
                        bus.log("lab", f"traffic: {e}", "warn")
        threading.Thread(target=run, daemon=True, name="traffic").start()

    # -------------------------------------------------------------- where am I
    def my_ip(self):
        if self.settings.get("advertise"):
            return self.settings["advertise"]
        if self._ip:
            return self._ip
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect((self.settings.get("box") or "8.8.8.8", 9))
            self._ip = s.getsockname()[0]
            s.close()
        except OSError:
            self._ip = "127.0.0.1"
        return self._ip

    # -------------------------------------------------------------- save / load
    def to_json(self):
        return {"settings": self.settings, "devices": [d.to_cfg() for d in self.devices]}

    def save(self, path=None):
        path = path or config_path()
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_json(), f, indent=1, default=str)
        return path

    @classmethod
    def load(cls, path=None):
        path = path or config_path()
        lab = cls()
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                j = json.load(f)
            lab.settings.update(j.get("settings") or {})
            for c in j.get("devices") or []:
                k = c.pop("kind", None)
                if k in KINDS:
                    lab.add(k, **c)
            if j.get("demo") and not lab.devices:
                lab.demo()
        return lab

    def demo(self):
        """One of everything — the quickest way to see a box light up."""
        if not self.devices:
            self.add("zk", model="MB460", name="Front desk terminal")
            self.add("zk", model="SpeedFace-V5L", name="Branch office terminal", mode="push", lan_port=4371)
            self.add("hikvision", model="DS-K1T671M", name="Main door (Hikvision)", port=8010)
            self.add("dahua", model="ASC1202C-D", name="Store doors (Dahua)", port=8020)
            self.add("z2m", name="Zigbee2MQTT")
            self.add("tasmota", model="Sonoff S31", name="Fridge plug")
            self.add("shelly", name="Water heater", port=8030)
            self.add("esphome", name="Gate controller")
            self.add("webhook", model="Gate & fence", name="Fence monitor", area="Main gate", port=8040)
            self.add("modbus", model="Eastron SDM120", name="Main meter")
            self.add("tuya", name="Smart Life")
        return self
