"""Hikvision: access controllers, face / fingerprint terminals (DS-K…), and the alarm inputs of cameras, NVRs and
alarm hosts — all through the device's ISAPI event stream (one long HTTP connection the device keeps sending on).

  * Access events → the door thing ("Main door"): granted / denied with who and how (face, finger, card), door
    opened, closed, FORCED OPEN, HELD OPEN — and an attendance punch for granted people.
  * IO events → an alarm-input thing per input (a door contact or PIR wired to a camera's alarm input).
  * Commands: open a door (remote unlock)."""
import json
import logging
import re
import xml.etree.ElementTree as ET

import requests
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..services import signals
from . import GatewayError, Worker

log = logging.getLogger("ehs.iot")
TIMEOUT = (6, 90)                      # connect, read (the device sends a heartbeat every few seconds)
GRANTED = {1, 2, 38, 75, 104, 106, 112, 117, 151, 153, 155, 165, 181, 187}
DENIED = {3, 4, 5, 6, 7, 8, 9, 10, 39, 40, 76, 77, 105, 107, 113, 118, 152, 154, 156, 166, 182, 188}
DOOR = {21: "open", 22: "closed", 23: "forced", 24: "held"}
METHOD = {1: "card", 2: "card", 38: "finger", 39: "finger", 75: "face", 76: "face", 104: "pin", 105: "pin"}
ATT_DIR = {"checkIn": "in", "checkOut": "out", "breakIn": "break_in", "breakOut": "break_out",
           "overtimeIn": "ot_in", "overtimeOut": "ot_out"}


# ------------------------------------------------------------------ multipart event streams (Hikvision and Dahua)
def parts(chunks):
    """Split a multipart stream into (headers, body) as it arrives — works with any boundary, CRLF or LF."""
    buf = b""
    for chunk in chunks:
        if not chunk:
            continue
        buf += chunk
        while True:
            m = re.search(rb"(?:\r?\n)?--[^\r\n]+\r?\n", buf)
            if not m:
                break
            start = m.end()
            hdr_end = re.search(rb"\r?\n\r?\n", buf[start:])
            if not hdr_end:
                break
            hdr_txt = buf[start:start + hdr_end.start()].decode("latin-1")
            headers = {}
            for line in hdr_txt.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            body_start = start + hdr_end.end()
            length = headers.get("content-length")
            if length and length.strip().isdigit():
                end = body_start + int(length)
                if len(buf) < end:
                    break
                body = buf[body_start:end]
                buf = buf[end:]
            else:
                nxt = re.search(rb"\r?\n--[^\r\n]+\r?\n", buf[body_start:])
                if not nxt:
                    if len(buf) > 2_000_000:
                        buf = b""
                    break
                body = buf[body_start:body_start + nxt.start()]
                buf = buf[body_start + nxt.start():]
            yield headers, body
        if len(buf) > 4_000_000:                         # never grow without end on a broken stream
            buf = buf[-100_000:]


def chunks(r, n=4096):
    """What the device sent so far, as soon as it arrives.  (iter_content(4096) would wait for 4 KB first: an event
    stream without a length then sits in a buffer until enough events pile up.)"""
    raw = r.raw
    if hasattr(raw, "read1"):
        while True:
            b = raw.read1(n)
            if not b:
                return
            yield b
    else:                                            # very old urllib3
        yield from r.iter_content(chunk_size=1)


def _strip_ns(xml):
    xml = re.sub(rb'\sxmlns(:\w+)?="[^"]+"', b"", xml)
    return ET.fromstring(xml)


# ------------------------------------------------------------------ what an event means
def handle_event(gw, headers, body):
    """One part of the stream.  Returns a short word for the tests ("access", "io", "heartbeat"…)."""
    ctype = headers.get("content-type", "")
    host = gw.host
    if "image" in ctype:
        return None
    text = body.strip()
    if not text:
        return None
    if text.startswith(b"{"):
        try:
            j = json.loads(text)
        except ValueError:
            return None
        ev = j.get("AccessControllerEvent")
        if ev:
            return access_event(gw, j, ev)
        et = j.get("eventType", "")
        if et == "IO" or "inputIOPortID" in j:
            return io_event(gw, j.get("inputIOPortID") or j.get("dynInputIOPortID") or 1,
                            j.get("eventState", "active") == "active", host)
        return "other"
    if text.startswith(b"<"):
        try:
            root = _strip_ns(text)
        except ET.ParseError:
            return None
        f = {el.tag: (el.text or "").strip() for el in root.iter()}
        et = f.get("eventType", "")
        if et == "videoloss" and f.get("eventState") == "inactive":
            return "heartbeat"
        if et in ("IO", "io"):
            return io_event(gw, f.get("inputIOPortID") or f.get("dynInputIOPortID") or "1",
                            f.get("eventState") == "active", host)
        if et == "shelteralarm":
            t = signals.ingest(gw, f"hik:{host}:tamper{f.get('channelID', '1')}", {"tamper": f.get("eventState") == "active"},
                               name=f"Camera {f.get('channelID', '1')} covered", kind="input")
            return "tamper" if t else None
        return "other"
    return None


def io_event(gw, port, active, host):
    signals.ingest(gw, f"hik:{host}:in{port}", {"input": bool(active)}, name=f"Alarm input {port}", kind="input",
                   info={"via": "Hikvision ISAPI", "host": host, "input": port})
    return "io"


def access_event(gw, j, ev):
    from ..services import attendance
    major, minor = int(ev.get("majorEventType") or 0), int(ev.get("subEventType") or 0)
    door = ev.get("doorNo") or 1
    ext = f"hik:{gw.host}:door{door}"
    name = gw.cfg("door_names", {}).get(str(door)) or (f"{gw.name}" if str(door) == "1" else f"{gw.name} door {door}")
    at = parse_datetime(j.get("dateTime") or "") or timezone.now()
    who = ev.get("name") or ""
    emp = ev.get("employeeNoString") or str(ev.get("employeeNo") or "")
    card = ev.get("cardNo") or ""
    if major == 5 and minor in DOOR:
        signals.ingest(gw, ext, {"door": DOOR[minor]}, name=name, kind="access",
                       info={"via": "Hikvision ISAPI", "host": gw.host, "door": door})
        return "door"
    if major == 5 and (minor in GRANTED or minor in DENIED or emp or card):
        ok = minor in GRANTED or (minor not in DENIED and bool(emp))
        method = METHOD.get(minor) or ("face" if "face" in str(ev.get("currentVerifyMode", "")).lower() else
                                       "finger" if "fp" in str(ev.get("currentVerifyMode", "")).lower() else
                                       "card" if card else "other")
        t = signals.thing_for(gw, ext, name=name, kind="access", info={"via": "Hikvision ISAPI", "host": gw.host,
                                                                       "door": door})
        person = attendance.person_for(emp, card)
        label = person.name if person else (who or (f"#{emp}" if emp else f"card {card}" if card else "unknown"))
        signals.update(t, {"access": "granted" if ok else "denied"},
                       ctx={"person": label, "method": method, "pin": emp, "card": card})
        if gw.cfg("attendance", True) and (emp or card) and (ok or gw.cfg("keep_refused", True)):
            attendance.record_punch(pin=emp, card=card, at=at, thing=t, method=method, granted=ok,
                                    direction=ATT_DIR.get(ev.get("attendanceStatus") or "", "auto"), name=who,
                                    raw=f"hik {major}/{minor} {ev.get('currentVerifyMode', '')}")
        return "access"
    return "other"


# ------------------------------------------------------------------ the listener
def _auth(gw):
    return requests.auth.HTTPDigestAuth(gw.username, gw.get_password())


def base(gw):
    scheme = "https" if gw.cfg("https") else "http"
    return f"{scheme}://{gw.host}:{gw.port or (443 if gw.cfg('https') else 80)}"


class HikWorker(Worker):
    def work(self):
        if not self.gw.host:
            raise GatewayError("no address")
        url = base(self.gw) + "/ISAPI/Event/notification/alertStream"
        try:
            r = requests.get(url, auth=_auth(self.gw), stream=True, timeout=TIMEOUT, verify=False)
        except requests.RequestException as e:
            raise GatewayError(f"the device did not answer ({e.__class__.__name__})") from None
        if r.status_code == 401:
            raise GatewayError("wrong user name or password")
        if r.status_code >= 400:
            raise GatewayError(f"the device answered {r.status_code}")
        self.status("ok", "listening to the event stream")
        n = 0
        try:
            for headers, body in parts(chunks(r)):
                if self.stopped.is_set():
                    break
                signals.safe(handle_event)(self.gw, headers, body)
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
    if cmd not in ("open", "unlock", "lock", "close"):
        raise GatewayError(f"a Hikvision door takes open / close, not {cmd}")
    door = (thing.info or {}).get("door") or 1
    word = {"open": "open", "unlock": "alwaysOpen", "lock": "alwaysClose", "close": "close"}[cmd]
    try:
        r = requests.put(base(gw) + f"/ISAPI/AccessControl/RemoteControl/door/{door}", auth=_auth(gw), timeout=8,
                         data=f"<RemoteControlDoor><cmd>{word}</cmd></RemoteControlDoor>",
                         headers={"Content-Type": "application/xml"}, verify=False)
    except requests.RequestException as e:
        raise GatewayError(f"the door controller did not answer ({e.__class__.__name__})") from None
    if r.status_code >= 400:
        raise GatewayError(f"the door controller answered {r.status_code}")
    return f"{thing.name}: {cmd}"
