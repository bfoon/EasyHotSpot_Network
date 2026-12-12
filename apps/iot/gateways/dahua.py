"""Dahua (and Amcrest, IMOU, Lorex…): door controllers, face terminals (ASI…) and alarm inputs of cameras / NVRs,
through the device's event stream (/cgi-bin/eventManager.cgi?action=attach).

  Code=AccessControl  → granted / refused with the user, the method; an attendance punch
  Code=DoorStatus     → door open / closed;   BreakIn → FORCED OPEN;   DoorNotClosed → HELD OPEN
  Code=AlarmLocal     → alarm input N active / normal
  Commands: open the door."""
import json
import logging
import re

import requests
from django.utils import timezone

from ..services import signals
from . import GatewayError, Worker
from .hikvision import parts

log = logging.getLogger("ehs.iot")
TIMEOUT = (6, 60)
METHOD = {0: "pin", 1: "card", 2: "card", 3: "pin", 4: "finger", 6: "finger", 15: "face", 16: "face", 21: "face"}


def parse_line(text):
    """'Code=AccessControl;action=Pulse;index=0;data={…}' → dict."""
    m = re.match(r"\s*Code=([^;]+);action=([^;]+);index=(\d+)(?:;data=(.*))?", text, re.S)
    if not m:
        return None
    data = {}
    if m.group(4):
        try:
            data = json.loads(m.group(4).strip())
        except ValueError:
            data = {}
    return {"code": m.group(1), "action": m.group(2), "index": int(m.group(3)), "data": data}


def handle_event(gw, text):
    from ..services import attendance
    ev = parse_line(text)
    if not ev:
        return None
    code, act, idx, d = ev["code"], ev["action"], ev["index"], ev["data"]
    door = idx + 1
    ext = f"dahua:{gw.host}:door{door}"
    name = gw.cfg("door_names", {}).get(str(door)) or (gw.name if door == 1 else f"{gw.name} door {door}")
    info = {"via": "Dahua", "host": gw.host, "door": door}
    if code == "AccessControl":
        ok = str(d.get("Status", 1)) in ("1", "True", "true")
        uid = str(d.get("UserID") or "")
        card = str(d.get("CardNo") or "")
        who = d.get("CardName") or d.get("Name") or ""
        method = METHOD.get(int(d.get("Method") or 0), "other") if str(d.get("Method", "")).isdigit() else "other"
        t = signals.thing_for(gw, ext, name=name, kind="access", info=info)
        person = attendance.person_for(uid, card)
        signals.update(t, {"access": "granted" if ok else "denied"},
                       ctx={"person": person.name if person else (who or f"#{uid or card}"), "method": method,
                            "pin": uid, "card": card})
        if gw.cfg("attendance", True) and (uid or card):
            direction = {"Entry": "in", "Exit": "out"}.get(d.get("Type", ""), "auto")
            attendance.record_punch(pin=uid, card=card, at=timezone.now(), thing=t, method=method, granted=ok,
                                    direction=direction, name=who, raw=f"dahua {d.get('Method')} {d.get('Type', '')}")
        return "access"
    if code == "DoorStatus":
        st = str(d.get("Status", "")).lower()
        signals.ingest(gw, ext, {"door": "open" if st == "open" else "closed"}, name=name, kind="access", info=info)
        return "door"
    if code in ("BreakIn", "DoorNotClosed"):
        if act in ("Start", "Pulse"):
            signals.ingest(gw, ext, {"door": "forced" if code == "BreakIn" else "held"}, name=name, kind="access",
                           info=info)
        return "door"
    if code == "AlarmLocal":
        signals.ingest(gw, f"dahua:{gw.host}:in{idx + 1}", {"input": act == "Start"}, name=f"Alarm input {idx + 1}",
                       kind="input", info={"via": "Dahua", "host": gw.host, "input": idx + 1})
        return "io"
    if code in ("VideoBlind", "VideoTamper"):
        signals.ingest(gw, f"dahua:{gw.host}:tamper{idx + 1}", {"tamper": act == "Start"},
                       name=f"Camera {idx + 1} covered", kind="input")
        return "tamper"
    return "other"


def base(gw):
    return f"http://{gw.host}:{gw.port or 80}"


def _auth(gw):
    return requests.auth.HTTPDigestAuth(gw.username, gw.get_password())


class DahuaWorker(Worker):
    def work(self):
        if not self.gw.host:
            raise GatewayError("no address")
        url = base(self.gw) + "/cgi-bin/eventManager.cgi?action=attach&codes=[All]&heartbeat=5"
        try:
            r = requests.get(url, auth=_auth(self.gw), stream=True, timeout=TIMEOUT)
        except requests.RequestException as e:
            raise GatewayError(f"the device did not answer ({e.__class__.__name__})") from None
        if r.status_code == 401:
            raise GatewayError("wrong user name or password")
        if r.status_code >= 400:
            raise GatewayError(f"the device answered {r.status_code}")
        self.status("ok", "listening to the event stream")
        n = 0
        try:
            for headers, body in parts(r.iter_content(chunk_size=2048)):
                if self.stopped.is_set():
                    break
                text = body.decode("utf-8", "replace")
                if text.strip() == "Heartbeat":
                    continue
                signals.safe(handle_event)(self.gw, text)
                n += 1
                if n % 20 == 1:
                    self.status("ok", f"listening · {n} events")
        except requests.RequestException as e:
            raise GatewayError(f"the event stream stopped ({e.__class__.__name__})") from None
        finally:
            r.close()
        if not self.stopped.is_set():
            raise GatewayError("the device closed the event stream")


def command(thing, cmd, value=None):
    gw = thing.gateway
    door = (thing.info or {}).get("door") or 1
    if cmd in ("open", "unlock"):
        path = f"/cgi-bin/accessControl.cgi?action=openDoor&channel={door}&Type=Remote"
    elif cmd in ("close", "lock"):
        path = f"/cgi-bin/accessControl.cgi?action=closeDoor&channel={door}"
    else:
        raise GatewayError(f"a Dahua door takes open / close, not {cmd}")
    try:
        r = requests.get(base(gw) + path, auth=_auth(gw), timeout=8)
    except requests.RequestException as e:
        raise GatewayError(f"the door controller did not answer ({e.__class__.__name__})") from None
    if r.status_code >= 400 or "OK" not in r.text:
        raise GatewayError(f"the door controller answered {r.status_code}: {r.text[:80]}")
    return f"{thing.name}: {cmd}"
