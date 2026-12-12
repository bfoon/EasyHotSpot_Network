"""Door controllers and face terminals: Hikvision (ISAPI event stream) and Dahua (eventManager stream).
People are let in or refused by face, finger or card; doors open, close, are forced or held open; alarm inputs
trip; the box can open a door."""
import datetime
import json
import queue
import random
import threading
import time
import urllib.parse

from . import httplite
from .base import Device, sample_people
from .httplite import send


class _Stream:
    """Fan-out of events to every listener (the box keeps one long connection; a browser may add another)."""

    def __init__(self):
        self.qs = []
        self.lock = threading.Lock()

    def add(self):
        q = queue.Queue()
        with self.lock:
            self.qs.append(q)
        return q

    def drop(self, q):
        with self.lock:
            if q in self.qs:
                self.qs.remove(q)

    def put(self, item):
        with self.lock:
            for q in self.qs:
                q.put(item)

    @property
    def listeners(self):
        return len(self.qs)


class _Doorish(Device):
    group = "Door controllers & face terminals"
    defaults = {"port": 0, "user": "admin", "password": "Lab12345", "doors": 1}  # port 0 = any free port

    def __init__(self, lab, cfg):
        super().__init__(lab, cfg)
        self.cfg.setdefault("people", sample_people(8, seed=11))
        self.people = self.cfg["people"]
        self.stream = _Stream()
        self.srv = None
        self.door_state = {}
        self.serial = 0

    def start(self):
        super().start()
        self.auth = httplite.Auth(self.cfg["user"], self.cfg["password"], realm=self.realm)
        try:
            self.srv = httplite.serve(self, self.lab.settings.get("bind") or "0.0.0.0", int(self.cfg["port"] or 0))
        except OSError as e:
            self.log(f"cannot listen on port {self.cfg['port']}: {e}", "error")
            self.set_status("error")
            return
        self.cfg["port"] = self.srv.server_address[1]
        self.log(f"listening on HTTP port {self.cfg['port']} (user {self.cfg['user']}, password {self.cfg['password']})")
        self.thread(self._heartbeat)

    def stop(self):
        super().stop()
        if self.srv:
            self.srv.shutdown()
            self.srv.server_close()
            self.srv = None

    def _heartbeat(self):
        while not self.stopped.wait(8):
            self.stream.put(("heartbeat", None))

    def doors(self):
        return range(1, int(self.cfg.get("doors") or 1) + 1)

    def actions(self):
        a = [("face:ok", "Face — let in"), ("face:no", "Face — refused"), ("card:ok", "Card — let in"),
             ("card:no", "Unknown card")]
        if "finger" in self.spec.get("methods", []):
            a.insert(2, ("finger:ok", "Finger — let in"))
        for d in self.doors():
            a += [(f"door{d}:open", f"Door {d} opens"), (f"door{d}:closed", f"Door {d} closes"),
                  (f"door{d}:forced", f"Door {d} FORCED"), (f"door{d}:held", f"Door {d} held open")]
        return a + [("input1:on", "Alarm input 1 trips"), ("input1:off", "Alarm input 1 normal")]

    def act(self, key, **kw):
        what, _, how = key.partition(":")
        if what in ("face", "finger", "card", "pin"):
            p = next((x for x in self.people if x["pin"] == str(kw.get("pin"))), None) or random.choice(self.people)
            ok = how == "ok"
            if not ok and what == "card":
                p = {"pin": "", "name": "", "card": random.randint(10**7, 10**8)}
            self.verify(p, what, ok, int(kw.get("door") or 1))
            if ok:
                threading.Timer(1.0, self.door, args=(int(kw.get("door") or 1), "open")).start()
                threading.Timer(5.0, self.door, args=(int(kw.get("door") or 1), "closed")).start()
            return None
        if what.startswith("door"):
            return self.door(int(what[4:] or 1), how)
        if what.startswith("input"):
            return self.alarm_input(int(what[5:] or 1), how == "on")
        return super().act(key, **kw)

    def random_event(self):
        r = random.random()
        if r < 0.75:
            self.act(random.choice(["face:ok", "card:ok"] + (["finger:ok"] if "finger" in self.spec.get("methods", [])
                                                              else [])))
        elif r < 0.9:
            self.act("face:no")
        else:
            self.act("door1:held")

    def describe(self):
        return [f"{self.spec.get('label', self.cfg['model'])} at {self.lab.my_ip()}:{self.cfg['port']} — user "
                f"{self.cfg['user']} / {self.cfg['password']}. On the box: Sense › Gateways › Add › "
                f"{self.brand} — address {self.lab.my_ip()}, port {self.cfg['port']}. "
                f"[{self.stream.listeners} listening]"]


class HikTerminal(_Doorish):
    kind = "hikvision"
    label = "Hikvision terminal"
    brand = "Hikvision"
    realm = "DS-2CD2"
    models = {
        "DS-K1T671M": {"label": "Hikvision DS-K1T671M — face terminal, 1 door", "methods": ["face", "card"],
                       "defaults": {"doors": 1}},
        "DS-K1T341AMF": {"label": "Hikvision DS-K1T341AMF — face + fingerprint terminal",
                         "methods": ["face", "finger", "card"], "defaults": {"doors": 1}},
        "DS-K2604T": {"label": "Hikvision DS-K2604T — 4-door access controller (cards)", "methods": ["card"],
                      "defaults": {"doors": 4}},
    }
    CODES = {("face", True): 75, ("face", False): 76, ("finger", True): 38, ("finger", False): 39,
             ("card", True): 1, ("card", False): 9, ("pin", True): 104, ("pin", False): 105}
    DOOR = {"open": 21, "closed": 22, "forced": 23, "held": 24}

    def _event(self, ace):
        self.serial += 1
        return {"ipAddress": self.lab.my_ip(), "portNo": self.cfg["port"], "protocol": "HTTP",
                "macAddress": "44:19:b6:00:00:01", "channelID": 1,
                "dateTime": datetime.datetime.now().astimezone().replace(microsecond=0).isoformat(),
                "activePostCount": 1, "eventType": "AccessControllerEvent", "eventState": "active",
                "eventDescription": "Access Controller Event",
                "AccessControllerEvent": dict({"deviceName": self.name, "serialNo": self.serial}, **ace)}

    def verify(self, p, method, ok, door=1):
        ace = {"majorEventType": 5, "subEventType": self.CODES[(method, ok)], "doorNo": door,
               "currentVerifyMode": {"face": "face", "finger": "fp", "card": "card", "pin": "employeeNoAndPw"}[method]}
        if p.get("pin"):
            ace.update(name=p["name"], employeeNoString=p["pin"], attendanceStatus="checkIn" if random.random() < .6
                       else "checkOut")
        if method == "card":
            ace["cardNo"] = str(p.get("card", ""))
        self.stream.put(("json", self._event(ace)))
        self.log(f"door {door}: {p.get('name') or 'unknown'} by {method} — {'granted' if ok else 'REFUSED'}", "event")

    def door(self, d, how):
        self.door_state[d] = how
        self.stream.put(("json", self._event({"majorEventType": 5, "subEventType": self.DOOR[how], "doorNo": d})))
        self.log(f"door {d}: {how}", "event")
        self.changed()

    def alarm_input(self, n, on):
        xml = (f'<?xml version="1.0" encoding="UTF-8"?>\r\n<EventNotificationAlert version="2.0" '
               f'xmlns="http://www.isapi.org/ver20/XMLSchema"><ipAddress>{self.lab.my_ip()}</ipAddress>'
               f'<portNo>{self.cfg["port"]}</portNo><protocol>HTTP</protocol><channelID>1</channelID>'
               f'<dateTime>{datetime.datetime.now().astimezone().replace(microsecond=0).isoformat()}</dateTime>'
               f'<activePostCount>1</activePostCount><eventType>IO</eventType>'
               f'<eventState>{"active" if on else "inactive"}</eventState><eventDescription>IO alarm</eventDescription>'
               f'<inputIOPortID>{n}</inputIOPortID></EventNotificationAlert>')
        self.stream.put(("xml", xml))
        self.log(f"alarm input {n}: {'ACTIVE' if on else 'normal'}", "event")

    def http(self, h):
        path = urllib.parse.urlparse(h.path).path
        if not self.auth.ok(h):
            return
        if path == "/ISAPI/System/deviceInfo":
            return send(h, 200, f"<DeviceInfo><deviceName>{self.name}</deviceName><model>{self.cfg['model']}</model>"
                                f"<serialNumber>{self.cfg['model']}20261212LAB</serialNumber>"
                                f"<firmwareVersion>V3.2.30</firmwareVersion></DeviceInfo>", "application/xml")
        if path.startswith("/ISAPI/AccessControl/RemoteControl/door/") and h.command == "PUT":
            d = int(path.rsplit("/", 1)[-1] or 1)
            cmd = (h.body.decode(errors="replace").split("<cmd>")[-1].split("</cmd>")[0] or "open").strip()
            self.log(f"box: door {d} → {cmd} 🔓", "event")
            if cmd == "open":
                threading.Timer(0.5, self.door, args=(d, "open")).start()
                threading.Timer(5, self.door, args=(d, "closed")).start()
            return send(h, 200, "<ResponseStatus><statusCode>1</statusCode><statusString>OK</statusString>"
                                "</ResponseStatus>", "application/xml")
        if path == "/ISAPI/Event/notification/alertStream":
            return self._alert_stream(h)
        send(h, 404, "<ResponseStatus><statusCode>4</statusCode></ResponseStatus>", "application/xml")

    def _alert_stream(self, h):
        q = self.stream.add()
        self.log(f"{h.client_address[0]} listens to the event stream")
        self.changed()
        try:
            h.send_response(200)
            h.send_header("Content-Type", "multipart/mixed; boundary=MIME_boundary")
            h.send_header("Connection", "keep-alive")
            h.end_headers()
            while self.running:
                try:
                    kind, item = q.get(timeout=2)
                except queue.Empty:
                    continue
                if kind == "heartbeat":
                    body = (f'<EventNotificationAlert version="2.0"><ipAddress>{self.lab.my_ip()}</ipAddress>'
                            f'<eventType>videoloss</eventType><eventState>inactive</eventState>'
                            f'<eventDescription>videoloss alarm</eventDescription></EventNotificationAlert>').encode()
                    ct = 'application/xml; charset="UTF-8"'
                elif kind == "xml":
                    body, ct = item.encode(), 'application/xml; charset="UTF-8"'
                else:
                    body, ct = json.dumps(item).encode(), 'application/json; charset="UTF-8"'
                h.wfile.write(b"--MIME_boundary\r\nContent-Type: " + ct.encode() + b"\r\nContent-Length: " +
                              str(len(body)).encode() + b"\r\n\r\n" + body + b"\r\n")
                h.wfile.flush()
        finally:
            self.stream.drop(q)
            h.close_connection = True
            self.changed()


class DahuaTerminal(_Doorish):
    kind = "dahua"
    label = "Dahua terminal"
    brand = "Dahua"
    realm = "Login to 7F0LAB"
    models = {
        "ASI7213X-T1": {"label": "Dahua ASI7213X-T1 — face terminal", "methods": ["face", "card"],
                        "defaults": {"doors": 1}},
        "ASI6214S": {"label": "Dahua ASI6214S — face + fingerprint", "methods": ["face", "finger", "card"],
                     "defaults": {"doors": 1}},
        "ASC1202C-D": {"label": "Dahua ASC1202C-D — 2-door controller", "methods": ["card"], "defaults": {"doors": 2}},
    }
    METHOD = {"card": 1, "pin": 0, "finger": 4, "face": 15}

    def verify(self, p, method, ok, door=1):
        data = {"UserID": p.get("pin", ""), "CardName": p.get("name", ""), "CardNo": str(p.get("card", "")),
                "Method": self.METHOD[method], "Status": 1 if ok else 0, "Type": "Entry", "Door": door - 1,
                "UTC": int(time.time())}
        self.stream.put(("line", f"Code=AccessControl;action=Pulse;index={door - 1};data={json.dumps(data)}"))
        self.log(f"door {door}: {p.get('name') or 'unknown'} by {method} — {'granted' if ok else 'REFUSED'}", "event")

    def door(self, d, how):
        self.door_state[d] = how
        if how in ("open", "closed"):
            line = f"Code=DoorStatus;action=Pulse;index={d - 1};data={json.dumps({'Status': 'Open' if how == 'open' else 'Close'})}"
        else:
            line = f"Code={'BreakIn' if how == 'forced' else 'DoorNotClosed'};action=Start;index={d - 1}"
        self.stream.put(("line", line))
        self.log(f"door {d}: {how}", "event")
        self.changed()

    def alarm_input(self, n, on):
        self.stream.put(("line", f"Code=AlarmLocal;action={'Start' if on else 'Stop'};index={n - 1}"))
        self.log(f"alarm input {n}: {'ACTIVE' if on else 'normal'}", "event")

    def http(self, h):
        u = urllib.parse.urlparse(h.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        if not self.auth.ok(h):
            return
        if u.path == "/cgi-bin/eventManager.cgi" and q.get("action") == "attach":
            return self._attach(h)
        if u.path == "/cgi-bin/accessControl.cgi" and q.get("action") in ("openDoor", "closeDoor"):
            d = int(q.get("channel") or 1)
            self.log(f"box: door {d} → {q['action']} 🔓", "event")
            if q["action"] == "openDoor":
                threading.Timer(0.5, self.door, args=(d, "open")).start()
                threading.Timer(5, self.door, args=(d, "closed")).start()
            return send(h, 200, "OK\r\n")
        if u.path == "/cgi-bin/magicBox.cgi":
            return send(h, 200, f"deviceType={self.cfg['model']}\r\nserialNumber=7F0LAB{self.cfg['port']}\r\n")
        send(h, 404, "Error\r\nBad Request!\r\n")

    def _attach(self, h):
        q = self.stream.add()
        self.log(f"{h.client_address[0]} listens to the event stream")
        self.changed()
        try:
            h.send_response(200)
            h.send_header("Content-Type", "multipart/x-mixed-replace; boundary=myboundary")
            h.end_headers()
            while self.running:
                try:
                    kind, item = q.get(timeout=2)
                except queue.Empty:
                    continue
                body = (b"Heartbeat" if kind == "heartbeat" else item.encode()) + b"\r\n"
                h.wfile.write(b"--myboundary\r\nContent-Type: text/plain\r\nContent-Length: " +
                              str(len(body)).encode() + b"\r\n\r\n" + body)
                h.wfile.flush()
        finally:
            self.stream.drop(q)
            h.close_connection = True
            self.changed()
