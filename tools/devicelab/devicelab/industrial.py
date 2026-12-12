"""Meters and clouds: a Modbus TCP energy meter, a Tuya / Smart Life cloud stand-in, and the lab's own MQTT broker."""
import hashlib
import hmac
import json
import random
import socket
import struct
import threading
import time
import urllib.parse
import uuid

from . import httplite, mqttlite
from .base import Device
from .httplite import send


class ModbusMeter(Device):
    kind = "modbus"
    group = "Meters & clouds"
    label = "Energy meter (Modbus TCP)"
    models = {"Eastron SDM120": {"label": "Eastron SDM120-Modbus (via a TCP gateway) — single-phase meter"},
              "Generator controller": {"label": "Generator controller (Modbus TCP) — running, fuel, battery, hours"}}
    defaults = {"port": 5020, "unit": 1}

    def __init__(self, lab, cfg):
        super().__init__(lab, cfg)
        self.v, self.a, self.kwh = 230.0, 2.0, 1532.4
        self.fuel, self.run, self.hours = 72, False, 1844
        self.coils = [False] * 16
        self.srv = None

    def registers(self, fc):
        """Input registers (FC4) / holding registers (FC3) as {address: 16-bit word}."""
        regs = {}
        if self.cfg["model"] == "Eastron SDM120":
            for addr, val in ((0, self.v), (6, self.a), (12, self.v * self.a), (70, 50.0), (342, self.kwh)):
                hi, lo = struct.unpack(">HH", struct.pack(">f", float(val)))
                regs[addr], regs[addr + 1] = hi, lo
        else:
            regs.update({0: int(self.run), 1: self.fuel, 2: 132 if self.run else 128, 3: self.hours & 0xFFFF,
                         4: 2300 if self.run else 0})
        return regs

    def start(self):
        super().start()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((self.lab.settings.get("bind") or "0.0.0.0", int(self.cfg["port"] or 0)))
        except OSError as e:
            self.log(f"port {self.cfg['port']}: {e}", "error")
            return
        s.listen(4)
        self.srv = s
        self.cfg["port"] = s.getsockname()[1]
        self.log(f"Modbus TCP on port {self.cfg['port']}, unit {self.cfg['unit']}")
        self.thread(self._accept)
        self.thread(self._drift)

    def stop(self):
        super().stop()
        if self.srv:
            self.srv.close()
            self.srv = None

    def _drift(self):
        while not self.stopped.wait(3):
            self.v = round(random.uniform(221, 239), 1)
            self.a = round(max(0.1, self.a + random.uniform(-0.4, 0.4)), 2)
            self.kwh = round(self.kwh + self.v * self.a / 1_200_000, 3)
            if self.run:
                self.fuel = max(0, self.fuel - (1 if random.random() < 0.05 else 0))

    def _accept(self):
        while not self.stopped.is_set():
            try:
                c, addr = self.srv.accept()
            except OSError:
                break
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _serve(self, c):
        try:
            while not self.stopped.is_set():
                head = c.recv(7)
                if len(head) < 7:
                    break
                tid, proto, length, unit = struct.unpack(">HHHB", head)
                pdu = c.recv(length - 1)
                fc = pdu[0]
                if fc in (3, 4):
                    addr, count = struct.unpack(">HH", pdu[1:5])
                    regs = self.registers(fc)
                    data = b"".join(struct.pack(">H", regs.get(addr + i, 0)) for i in range(count))
                    resp = bytes([fc, len(data)]) + data
                elif fc in (1, 2):
                    addr, count = struct.unpack(">HH", pdu[1:5])
                    bits = [self.coils[(addr + i) % 16] for i in range(count)]
                    by = bytearray((count + 7) // 8)
                    for i, b in enumerate(bits):
                        if b:
                            by[i // 8] |= 1 << (i % 8)
                    resp = bytes([fc, len(by)]) + bytes(by)
                elif fc == 5:
                    addr, val = struct.unpack(">HH", pdu[1:5])
                    self.coils[addr % 16] = val == 0xFF00
                    if self.cfg["model"] != "Eastron SDM120" and addr == 0:
                        self.run = val == 0xFF00
                    self.log(f"box: coil {addr} → {'ON' if val == 0xFF00 else 'OFF'}", "event")
                    resp = pdu[:5]
                    self.changed()
                else:
                    resp = bytes([fc | 0x80, 1])
                c.sendall(struct.pack(">HHHB", tid, 0, len(resp) + 1, unit) + resp)
        except OSError:
            pass
        finally:
            c.close()

    def actions(self):
        if self.cfg["model"] == "Eastron SDM120":
            return [("load", "Big load (AC on)"), ("idle", "Light load"), ("sag", "Voltage drop (190 V)")]
        return [("start", "Generator starts"), ("stop", "Generator stops"), ("fuel", "Fuel low (9 %)")]

    def act(self, key, **kw):
        if key == "load":
            self.a = 12.5
        elif key == "idle":
            self.a = 0.8
        elif key == "sag":
            self.v = 190.0
        elif key in ("start", "stop"):
            self.run = key == "start"
        elif key == "fuel":
            self.fuel = 9
        else:
            return super().act(key, **kw)
        self.log(key, "event")
        self.changed()
        return None

    def preset(self):
        u = int(self.cfg["unit"])
        if self.cfg["model"] == "Eastron SDM120":
            return [{"thing": self.name, "unit": u, "fc": 4, "address": a, "type": "f32", "scale": 1, "prop": p}
                    for a, p in ((0, "voltage"), (6, "current"), (12, "power"), (342, "energy"))]
        return [{"thing": self.name, "unit": u, "fc": 3, "address": 0, "type": "u16", "scale": 1, "prop": "state"},
                {"thing": self.name, "unit": u, "fc": 3, "address": 1, "type": "u16", "scale": 1, "prop": "fuel"},
                {"thing": self.name, "unit": u, "fc": 3, "address": 2, "type": "u16", "scale": 0.1,
                 "prop": "voltage"}]

    def describe(self):
        return [f"Modbus TCP {self.lab.my_ip()}:{self.cfg['port']} unit {self.cfg['unit']}. On the box: Sense › "
                f"Gateways › Add › Modbus TCP, preset “{self.cfg['model']}”.",
                "Registers: " + json.dumps(self.preset())]


TUYA_DEVICES = [("Main door sensor", "mcs", [("doorcontact_state", False), ("battery_percentage", 90)]),
                ("Hall PIR", "pir", [("pir", "none"), ("battery_percentage", 77)]),
                ("Store smoke alarm", "ywbj", [("smoke_sensor_status", "normal"), ("battery_state", "high")]),
                ("Office plug", "cz", [("switch_1", True), ("cur_power", 455), ("cur_voltage", 2301)]),
                ("Alarm siren", "sgbj", [("alarm_switch", False)]),
                ("SOS button", "sos", [("sos_state", False), ("battery_percentage", 100)])]


class TuyaCloud(Device):
    kind = "tuya"
    group = "Meters & clouds"
    label = "Tuya / Smart Life cloud"
    models = {"Smart Life account": {"label": "A Smart Life account with sensors, plugs and a siren (Tuya OpenAPI)"}}
    defaults = {"port": 8099, "access_id": "lab-tuya-id", "access_secret": "lab-tuya-secret"}

    def __init__(self, lab, cfg):
        super().__init__(lab, cfg)
        self.devs = [{"id": "bf" + uuid.uuid5(uuid.NAMESPACE_DNS, n).hex[:20], "name": n, "category": cat,
                      "online": True, "product_name": n, "status": [{"code": k, "value": v} for k, v in st]}
                     for n, cat, st in TUYA_DEVICES]
        self.tokens = set()
        self.srv = None

    def start(self):
        super().start()
        try:
            self.srv = httplite.serve(self, self.lab.settings.get("bind") or "0.0.0.0", int(self.cfg["port"] or 0))
            self.cfg["port"] = self.srv.server_address[1]
            self.log(f"Tuya cloud stand-in on http://{self.lab.my_ip()}:{self.cfg['port']}")
        except OSError as e:
            self.log(f"port {self.cfg['port']}: {e}", "error")

    def stop(self):
        if self.srv:
            self.srv.shutdown()
            self.srv.server_close()
            self.srv = None
        super().stop()

    def _signed(self, h, token):
        cid, t, nonce, sig = (h.headers.get(k, "") for k in ("client_id", "t", "nonce", "sign"))
        body = h.body.decode() if h.body else ""
        content = hashlib.sha256(body.encode()).hexdigest()
        sts = f"{h.command}\n{content}\n\n{h.path}"
        want = hmac.new(self.cfg["access_secret"].encode(), f"{cid}{token}{t}{nonce}{sts}".encode(),
                        hashlib.sha256).hexdigest().upper()
        return cid == self.cfg["access_id"] and hmac.compare_digest(want, sig)

    def http(self, h):
        u = urllib.parse.urlparse(h.path)
        tok = h.headers.get("access_token", "")
        if u.path == "/v1.0/token":
            if not self._signed(h, ""):
                return send(h, 200, {"success": False, "code": 1004, "msg": "sign invalid"})
            t = uuid.uuid4().hex
            self.tokens.add(t)
            return send(h, 200, {"success": True, "result": {"access_token": t, "expire_time": 7200,
                                                             "refresh_token": uuid.uuid4().hex, "uid": "lab-uid"}})
        if tok not in self.tokens:
            return send(h, 200, {"success": False, "code": 1010, "msg": "token invalid"})
        if not self._signed(h, tok):
            return send(h, 200, {"success": False, "code": 1004, "msg": "sign invalid"})
        if u.path == "/v1.0/iot-01/associated-users/devices":
            return send(h, 200, {"success": True, "result": {"devices": self.devs, "has_more": False,
                                                             "last_row_key": ""}})
        if u.path.startswith("/v1.0/devices/") and u.path.endswith("/commands"):
            did = u.path.split("/")[3]
            d = next((x for x in self.devs if x["id"] == did), None)
            for c in json.loads(h.body or b"{}").get("commands", []):
                self._set(d, c["code"], c["value"])
                self.log(f"box: {d['name']} {c['code']} = {c['value']}", "event")
            return send(h, 200, {"success": True, "result": True})
        send(h, 200, {"success": False, "code": 1108, "msg": "uri path invalid"})

    def _set(self, d, code, value):
        for s in d["status"]:
            if s["code"] == code:
                s["value"] = value
        self.changed()

    def actions(self):
        return [("door", "Main door opens"), ("doorclose", "Main door closes"), ("pir", "Hall PIR movement"),
                ("smoke", "Store smoke ALARM"), ("smokeok", "Smoke clear"), ("sos", "SOS pressed"),
                ("offline", "Plug goes offline")]

    def act(self, key, **kw):
        d = {x["name"]: x for x in self.devs}
        m = {"door": ("Main door sensor", "doorcontact_state", True), "doorclose": ("Main door sensor",
                                                                                    "doorcontact_state", False),
             "pir": ("Hall PIR", "pir", "pir"), "smoke": ("Store smoke alarm", "smoke_sensor_status", "alarm"),
             "smokeok": ("Store smoke alarm", "smoke_sensor_status", "normal"), "sos": ("SOS button", "sos_state", True)}
        if key in m:
            n, code, v = m[key]
            self._set(d[n], code, v)
        elif key == "offline":
            d["Office plug"]["online"] = not d["Office plug"]["online"]
        else:
            return super().act(key, **kw)
        self.log(key, "event")
        return None

    def describe(self):
        return [f"On the box: Sense › Gateways › Add › Tuya — data centre “custom”, address "
                f"http://{self.lab.my_ip()}:{self.cfg['port']}, Access ID {self.cfg['access_id']}, "
                f"Secret {self.cfg['access_secret']}."]


class LabBroker(Device):
    kind = "broker"
    group = "Meters & clouds"
    label = "Lab MQTT broker"
    models = {"Built-in": {"label": "The lab's own MQTT broker (when there is no box or mosquitto)"}}
    defaults = {"port": 1883, "user": "", "password": ""}

    def start(self):
        super().start()
        try:
            self.b = mqttlite.Broker(self.lab.settings.get("bind") or "0.0.0.0", int(self.cfg["port"] or 0),
                                     self.cfg.get("user", ""), self.cfg.get("password", ""), name=self.name).start()
            self.cfg["port"] = self.b.port
        except OSError as e:
            self.log(f"port {self.cfg['port']}: {e}", "error")
            self.set_status("error")

    def stop(self):
        if getattr(self, "b", None):
            self.b.stop()
        super().stop()

    def describe(self):
        n = len(getattr(self, "b", None).clients) if getattr(self, "b", None) else 0
        return [f"MQTT broker on {self.lab.my_ip()}:{self.cfg['port']} — {n} client(s). To use it, set the lab's "
                f"MQTT address to 127.0.0.1:{self.cfg['port']} and point the box's MQTT gateway at "
                f"{self.lab.my_ip()}:{self.cfg['port']}."]
