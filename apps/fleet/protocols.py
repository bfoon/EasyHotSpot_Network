"""What GPS trackers say, in the languages most of them speak. One door for all: the first bytes tell which one it is.

    gt06       Concox, Jimi, Coban copies, most cheap 2G/4G trackers with two wires       78 78 … 0D 0A  /  79 79 …
    teltonika  FMB, FMC, FMT … (codec 8, 8 extended, 16)                                  00 0F + IMEI
    h02        SinoTrack ST-901, ST-906, H02 (the text form)                              *HQ,…#
    gps103     Coban TK102/TK103, GPS103                                                  ##,imei:…  /  imei:…
    tk103      Xexun, TK103 (brackets)                                                    (…)
    http       phones (OsmAnd, Traccar Client) and other servers                          GET / POST

``Talk.feed(bytes)`` → [(imei, fix | None)] and the bytes to answer. A fix is a dict: at (UTC), lat, lon, speed (km/h), course,
valid, and what the tracker knows besides: ign, sat, volts, bat (%), alarm, odo (km), fuel (%), harsh. Nothing in here touches
the database, and nothing a tracker sends can make it raise anything but ``Bad``."""
import datetime
import json
import re
import struct
from urllib.parse import parse_qsl, urlsplit

UTC = datetime.timezone.utc
KNOT = 1.852
MOST = 8192                                                       # bytes of one unfinished message


class Bad(Exception):
    """Not a tracker, or a broken one: hang up."""


# ------------------------------------------------------------------ small tools
def _x25(data):
    c = 0xFFFF
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0x8408 if c & 1 else c >> 1
    return c ^ 0xFFFF


def _ibm(data):
    c = 0
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
    return c


def _time(y, mo, d, h=0, mi=0, s=0):
    try:
        return datetime.datetime(2000 + y if y < 100 else y, mo, d, h, mi, s, tzinfo=UTC)
    except ValueError:
        return None


def _deg(v, side):
    """ddmm.mmmm + N/S/E/W → degrees"""
    v = float(v)
    d = int(v / 100)
    return round((d + (v - d * 100) / 60) * (-1 if side in "SW" else 1), 6)


def _imei(s):
    s = s.strip()
    s = s[1:] if len(s) == 16 and s[0] == "0" else s              # packed in eight bytes there is a zero before it
    if not re.fullmatch(r"\d{10,16}", s):
        raise Bad("no IMEI")
    return s


class Talk:
    """One connection. ``out``: bytes to send back; ``kind``: which language; ``imei``: who it is, once it said so."""

    def __init__(self):
        self.buf, self.kind, self.imei, self.out, self.serial, self.done = b"", "", "", b"", 0, False

    def feed(self, data):
        self.buf += data
        if len(self.buf) > 65_536:
            raise Bad("too much at once")
        if not self.kind:
            self._guess()
        if not self.kind:
            return []
        try:
            return getattr(self, "_" + self.kind)()
        except Bad:
            raise
        except (ValueError, IndexError, KeyError, struct.error, UnicodeDecodeError, TypeError, OverflowError, AttributeError) as e:
            raise Bad(f"{self.kind}: {type(e).__name__}") from None

    def _guess(self):
        b = self.buf
        if len(b) < 3:
            return
        if b[:2] in (b"\x78\x78", b"\x79\x79"):
            self.kind = "gt06"
        elif b[0] == 0 and 10 <= b[1] <= 17 and b[2:3].isdigit():
            self.kind = "teltonika"
        elif b[:1] == b"*":
            self.kind = "h02"
        elif b[:2] == b"##" or b[:5].lower() == b"imei:"[:len(b[:5])]:
            self.kind = "gps103"
        elif b[:1] == b"(":
            self.kind = "tk103"
        elif b[:4] in (b"GET ", b"POST") or b[:3] in (b"GET", b"POS"):
            self.kind = "http"
        else:
            raise Bad("a language nobody here speaks")

    # -------------------------------------------------------------- gt06
    def _gt06_answer(self, proto, serial, body=b""):
        x = bytes([len(body) + 5, proto]) + body + serial
        self.out += b"\x78\x78" + x + struct.pack(">H", _x25(x)) + b"\r\n"

    def _gt06(self):
        got = []
        while len(self.buf) >= 5:
            b = self.buf
            if b[:2] == b"\x78\x78":
                n, head = b[2], 3
            elif b[:2] == b"\x79\x79":
                n, head = struct.unpack(">H", b[2:4])[0], 4
            else:
                i = min((i for i in (b.find(b"\x78\x78", 1), b.find(b"\x79\x79", 1)) if i > 0), default=-1)
                if i < 0:
                    raise Bad("gt06: lost")
                self.buf = b[i:]
                continue
            if n < 5 or n > MOST:
                raise Bad("gt06: length")
            if len(b) < head + n + 2:
                break
            msg, self.buf = b[head:head + n], b[head + n + 2:]
            if _x25(b[2:head + n - 2]) != struct.unpack(">H", msg[-2:])[0]:
                raise Bad("gt06: checksum")
            proto, body, serial = msg[0], msg[1:-4], msg[-4:-2]
            if proto == 0x01:
                self.imei = _imei(body[:8].hex())
                self._gt06_answer(1, serial)
                got.append((self.imei, None))
                continue
            if not self.imei:
                raise Bad("gt06: no login")
            if proto in (0x12, 0x22, 0x16, 0x26, 0x27, 0xA0, 0xA2, 0xA4, 0x32, 0x37) and len(body) >= 18:
                f = self._gt06_place(body)
                rest = body[18:]
                if proto == 0x22 and len(rest) >= 9:
                    f["ign"] = bool(rest[8])
                    if len(rest) >= 15:
                        f["odo_m"] = struct.unpack(">I", rest[11:15])[0]
                elif proto in (0x16, 0x26, 0x27) and rest and len(rest) >= rest[0] + 4:
                    self._gt06_state(f, rest[rest[0]:rest[0] + 1], rest[rest[0] + 1], rest[rest[0] + 3])
                got.append((self.imei, f))
                if proto not in (0x12, 0x22, 0xA0):
                    self._gt06_answer(proto, serial)
            elif proto in (0x13, 0x23) and len(body) >= 3:
                f = {}
                self._gt06_state(f, body[:1], body[1], body[3] if len(body) > 3 else 0)
                got.append((self.imei, f))
                self._gt06_answer(proto, serial)
            elif proto == 0x8A:                                    # it asks what time it is
                t = datetime.datetime.now(UTC)
                self._gt06_answer(0x8A, serial, bytes([t.year % 100, t.month, t.day, t.hour, t.minute, t.second]))
        return got

    def _gt06_place(self, b):
        flags = struct.unpack(">H", b[16:18])[0]
        lat, lon = (struct.unpack(">I", b[i:i + 4])[0] / 1_800_000 for i in (7, 11))
        return {"at": _time(*b[:6]), "sat": b[6] & 15, "lat": round(lat if flags & 0x0400 else -lat, 6), "lon": round(-lon if flags & 0x0800 else lon, 6), "speed": float(b[15]), "course": flags & 0x03FF, "valid": bool(flags & 0x1000)}

    def _gt06_state(self, f, info, volt, alarm):
        i = info[0]
        f["ign"], f["cut"] = bool(i & 2), bool(i & 0x80)
        f["bat"] = min(100, volt * 100 // 6) if volt <= 6 else None
        f["alarm"] = {1: "sos", 2: "power", 3: "shock", 4: "zone", 5: "zone", 6: "speed", 9: "tow", 0x0E: "lowbat", 0x19: "lowbat", 0x13: "power", 0x29: "accel", 0x30: "brake", 0x2A: "corner", 0x2B: "corner", 0x2C: "crash"}.get(alarm) or {1: "shock", 2: "power", 3: "lowbat", 4: "sos"}.get((i >> 3) & 7)

    # -------------------------------------------------------------- teltonika
    def _teltonika(self):
        if not self.imei:
            n = struct.unpack(">H", self.buf[:2])[0]
            if len(self.buf) < 2 + n:
                return []
            self.imei, self.buf = _imei(self.buf[2:2 + n].decode()), self.buf[2 + n:]
            return [(self.imei, None), *(self._teltonika() if self.buf else [])]      # (whoever holds the connection says yes or no: accept())
        got = []
        while len(self.buf) >= 8:
            if self.buf[:4] != b"\0\0\0\0":
                raise Bad("teltonika: lost")
            n = struct.unpack(">I", self.buf[4:8])[0]
            if not 3 <= n <= 32_768:
                raise Bad("teltonika: length")
            if len(self.buf) < 12 + n:
                break
            d, crc, self.buf = self.buf[8:8 + n], struct.unpack(">I", self.buf[8 + n:12 + n])[0], self.buf[12 + n:]
            if _ibm(d) != crc:
                self.out += b"\0\0\0\0"                           # it sends them again
                continue
            if d[0] in (0x08, 0x8E, 0x10):
                got += [(self.imei, f) for f in self._avl(d)]
                self.out += struct.pack(">I", d[1])
        return got

    def _avl(self, d):
        codec, count, p, out = d[0], d[1], 2, []
        idn = 1 if codec == 0x08 else 2
        cn = 2 if codec == 0x8E else 1

        def num(n):
            nonlocal p
            v = int.from_bytes(d[p:p + n], "big")
            if p + n > len(d):
                raise Bad("teltonika: short")
            p += n
            return v
        for _ in range(count):
            t = num(8)
            num(1)
            lon, lat = (struct.unpack(">i", num(4).to_bytes(4, "big"))[0] / 1e7 for _i in (0, 1))
            num(2)
            course, sat, speed = num(2), num(1), num(2)
            num(idn)
            if codec == 0x10:
                num(1)                                            # why it was sent
            num(cn)
            io = {}
            for size in (1, 2, 4, 8):
                for _i in range(num(cn)):
                    k = num(idn)
                    io[k] = num(size)
            if codec == 0x8E:
                for _i in range(num(2)):
                    num(2)
                    num(num(2))
            f = {"at": datetime.datetime.fromtimestamp(t / 1000, UTC), "lat": round(lat, 6), "lon": round(lon, 6), "speed": float(speed), "course": course % 360, "sat": sat, "valid": sat > 0 and (lat or lon) != 0}
            if 239 in io:
                f["ign"] = bool(io[239])
            if 66 in io:
                f["volts"] = round(io[66] / 1000, 1)
            if 113 in io:
                f["bat"] = min(100, io[113])
            if 16 in io:
                f["odo_m"] = io[16]
            if 89 in io and io[89] <= 100:
                f["fuel"] = io[89]
            f["alarm"] = "crash" if io.get(247) else "tow" if io.get(246) else "power" if io.get(252) else "sos" if io.get(236) else {1: "accel", 2: "brake", 3: "corner"}.get(io.get(253))
            out.append(f)
        if num(1) != count:
            raise Bad("teltonika: count")
        return out

    def accept(self, yes):
        """Teltonika waits for a yes or no after its name."""
        if self.kind == "teltonika":
            self.out = (b"\x01" if yes else b"\x00") + self.out

    # -------------------------------------------------------------- texts
    def _cut(self, end):
        while (i := self.buf.find(end)) >= 0:
            msg, self.buf = self.buf[:i], self.buf[i + len(end):]
            yield msg.decode("ascii", "replace").strip()
        if len(self.buf) > MOST:
            raise Bad("no end")

    def _h02(self):
        got = []
        for m in self._cut(b"#"):
            p = m.split(",")
            if len(p) < 3 or not p[0].startswith("*"):
                if m:
                    raise Bad("h02")
                continue
            self.imei = _imei(p[1])
            if p[2] in ("V1", "V4", "V19", "VP1", "V6") and len(p) >= 12:
                o = 2 if p[2] != "V4" else next(i for i, x in enumerate(p) if i > 2 and x in "AVB" and x) - 2      # (V4 repeats the command before)
                t, day, st = p[o + 1], p[o + 9], int(p[o + 10] or "FFFFFFFF", 16)
                f = {"at": _time(int(day[4:6]), int(day[2:4]), int(day[:2]), int(t[:2]), int(t[2:4]), int(t[4:6])), "valid": p[o + 2] == "A", "lat": _deg(p[o + 3], p[o + 4]), "lon": _deg(p[o + 5], p[o + 6]),
                     "speed": round(float(p[o + 7] or 0) * KNOT, 1), "course": float(p[o + 8] or 0) % 360, "ign": bool(st >> 10 & 1), "alarm": "sos" if not st >> 1 & 1 or not st >> 18 & 1 else "power" if not st >> 19 & 1 else None}
                got.append((self.imei, f))
            else:
                got.append((self.imei, {}))
            if p[2] in ("V1", "HTBT", "XT", "V19"):
                self.out += f"*{p[0][1:]},{p[1]},V4,{p[2]},{datetime.datetime.now(UTC):%Y%m%d%H%M%S}#".encode()
        return got

    def _gps103(self):
        got = []
        for m in self._cut(b";"):
            if m.startswith("##"):
                self.imei = _imei(re.search(r"imei:(\d+)", m)[1])
                self.out += b"LOAD"
                got.append((self.imei, None))
            elif re.fullmatch(r"\d{10,16}", m):
                self.imei = m
                self.out += b"ON"
                got.append((m, {}))
            elif m.lower().startswith("imei:"):
                p = m[5:].split(",")
                self.imei, word = _imei(p[0]), p[1].lower() if len(p) > 1 else ""
                kind = "sos" if "help" in word else "power" if "ac alarm" in word else "lowbat" if "low bat" in word else "shock" if "sensor" in word or "shock" in word else "speed" if "speed" in word else "tow" if word == "move" else None
                f = {"alarm": kind}
                if word in ("acc on", "acc off"):
                    f["ign"] = word == "acc on"
                if len(p) >= 12 and p[4] == "F" and p[7] and p[9]:
                    f.update(at=self._utc(p[2], p[5]), valid=p[6] == "A", lat=_deg(p[7], p[8]), lon=_deg(p[9], p[10]), speed=round(float(p[11] or 0) * KNOT, 1), course=float(p[12] or 0) % 360 if len(p) > 12 and p[12] else 0)
                    if len(p) > 14 and p[14] in ("0", "1") and "ign" not in f:
                        f["ign"] = p[14] == "1"
                    if len(p) > 16 and re.fullmatch(r"[\d.]+%", p[16]):
                        f["fuel"] = min(100.0, float(p[16][:-1]))
                if kind == "sos":
                    self.out += f"**,imei:{self.imei},E;".encode()
                got.append((self.imei, f))
            elif m:
                raise Bad("gps103")
        return got

    @staticmethod
    def _utc(local, utc):
        """Its own calendar and the satellites' clock: the day is the one that brings both together."""
        t = _time(int(local[:2]), int(local[2:4]), int(local[4:6]), int(local[6:8]), int(local[8:10])) if len(local) >= 10 else None
        if t is None:
            return None
        if len(utc) < 6:
            return t
        c = t.replace(hour=int(utc[:2]), minute=int(utc[2:4]), second=min(59, int(utc[4:6])))
        return min((c + datetime.timedelta(days=d) for d in (-1, 0, 1)), key=lambda x: abs(x - t))

    TK = re.compile(r"(\d{6})([AV])(\d{4}\.\d+)([NS])(\d{5}\.\d+)([EW])(\d{3}\.\d)(\d{6})([\d.]{6})(?:([01]{8})L?([0-9A-Fa-f]{8})?)?")

    def _tk103(self):
        got = []
        for m in self._cut(b")"):
            if not m.startswith("(") or len(m) < 17:
                if m:
                    raise Bad("tk103")
                continue
            who, cmd, rest = m[1:13], m[13:17], m[17:]
            self.imei = _imei(who)
            if cmd == "BP05":
                self.out += f"({who}AP05)".encode()
                rest = rest[15:] if re.match(r"\d{15}\d{6}[AV]", rest) else rest
            elif cmd == "BP00":
                self.out += f"({who}AP01HSO)".encode()
            elif cmd == "BO01":
                self.out += f"({who}AS01{rest[:1]})".encode()
            x, f = self.TK.search(rest), {}
            if x:
                d, t = x[1], x[8]
                f = {"at": _time(int(d[:2]), int(d[2:4]), int(d[4:6]), int(t[:2]), int(t[2:4]), int(t[4:6])), "valid": x[2] == "A", "lat": _deg(x[3], x[4]), "lon": _deg(x[5], x[6]), "speed": float(x[7]), "course": float(x[9]) % 360}
                if x[10]:
                    f["ign"] = x[10][1] == "1"
                if x[11]:
                    f["odo_m"] = int(x[11], 16)
            if cmd == "BO01":
                f["alarm"] = {"0": "power", "1": "shock", "2": "sos", "3": "shock", "4": "speed", "5": "zone"}.get(rest[:1])
            got.append((self.imei, f))
        return got

    # -------------------------------------------------------------- phones and other servers
    def _http(self):
        i = self.buf.find(b"\r\n\r\n")
        if i < 0:
            if len(self.buf) > MOST:
                raise Bad("http")
            return []
        head = self.buf[:i].decode("latin-1").split("\r\n")
        n = next((int(h.split(":", 1)[1]) for h in head[1:] if h.lower().startswith("content-length:")), 0)
        if n > 65_000:
            raise Bad("http: too long")
        if len(self.buf) < i + 4 + n:
            return []
        body, self.done = self.buf[i + 4:i + 4 + n], True
        rows = web(head[0].split(" ")[1], body)
        self.imei = rows[0][0] if rows else ""
        self.out += b"HTTP/1.1 " + (b"200 OK" if rows else b"400 Bad Request") + b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
        return rows


def web(url, body=b""):
    """A phone's or a server's request → [(id, fix)]. Also used by /onroad/in/."""
    q = dict(parse_qsl(urlsplit(url).query)[:60])
    if body[:1] in (b"{", b"["):
        j = json.loads(body)
        return [r for x in (j if isinstance(j, list) else [j])[:500] if isinstance(x, dict) for r in [_from_json(x)] if r]
    if body and "=" in body[:200].decode("latin-1"):
        q.update(dict(parse_qsl(body.decode("utf-8", "replace"))[:60]))
    who = str(q.get("id") or q.get("deviceid") or "")[:40]
    if not who:
        return []
    if "location" in q and "," in q["location"]:
        q["lat"], q["lon"] = q["location"].split(",")[:2]
    f = {}
    if "lat" in q and "lon" in q:
        f = {"at": _stamp(q.get("timestamp")), "lat": float(q["lat"]), "lon": float(q["lon"]), "speed": round(float(q.get("speed") or 0) * KNOT, 1), "course": max(0.0, float(q.get("bearing") or q.get("heading") or 0)) % 360,
             "valid": q.get("valid", "true").lower() not in ("0", "false") and float(q.get("accuracy") or 0) <= 150}
    if q.get("batt"):
        f["bat"] = round(max(0.0, min(100.0, float(q["batt"]))))
    if q.get("ignition") in ("true", "false"):
        f["ign"] = q["ignition"] == "true"
    if q.get("alarm"):
        f["alarm"] = "sos" if "sos" in q["alarm"].lower() else None
    return [(who, f)]


def _stamp(v):
    if v in (None, ""):
        return datetime.datetime.now(UTC)
    if re.fullmatch(r"\d+(\.\d+)?", str(v)):
        x = float(v)
        return datetime.datetime.fromtimestamp(x / 1000 if x > 1e11 else x, UTC)
    t = datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def _from_json(j):
    if isinstance(j.get("position"), dict):                       # another Traccar server forwards
        p, who = j["position"], str((j.get("device") or {}).get("uniqueId") or "")
        return (who[:40], traccar(p)) if who else None
    loc = j.get("location")
    if isinstance(loc, dict) and isinstance(loc.get("coords"), dict):      # Traccar Client since version 9
        c, b = loc["coords"], loc.get("battery") if isinstance(loc.get("battery"), dict) else {}
        f = {"at": _stamp(loc.get("timestamp")), "lat": float(c["latitude"]), "lon": float(c["longitude"]), "speed": round(max(0.0, float(c.get("speed") or 0)) * 3.6, 1), "course": max(0.0, float(c.get("heading") or 0)) % 360, "valid": float(c.get("accuracy") or 0) <= 150}
        if isinstance(b.get("level"), int | float) and b["level"] >= 0:
            f["bat"] = round(b["level"] * 100)
        if str(loc.get("event") or j.get("alarm") or "").lower() == "sos":
            f["alarm"] = "sos"
        who = str(j.get("device_id") or j.get("id") or "")
        return (who[:40], f) if who else None
    return None


def traccar(p):
    """One position as a Traccar server writes it."""
    a = p.get("attributes") if isinstance(p.get("attributes"), dict) else {}
    f = {"at": _stamp(p.get("fixTime") or p.get("deviceTime")), "lat": float(p["latitude"]), "lon": float(p["longitude"]), "speed": round(float(p.get("speed") or 0) * KNOT, 1), "course": float(p.get("course") or 0) % 360, "valid": p.get("valid") is not False}
    if isinstance(a.get("ignition"), bool):
        f["ign"] = a["ignition"]
    for k, to, by in (("batteryLevel", "bat", 1), ("power", "volts", 1), ("fuelLevel", "fuel", 1), ("totalDistance", "odo_m", 1), ("sat", "sat", 1)):
        if isinstance(a.get(k), int | float) and not isinstance(a[k], bool):
            f[to] = a[k] * by
    f["alarm"] = {"sos": "sos", "powerCut": "power", "lowBattery": "lowbat", "tow": "tow", "vibration": "shock", "hardBraking": "brake", "hardAcceleration": "accel", "hardCornering": "corner", "accident": "crash"}.get(str(a.get("alarm") or "").split(",")[0])
    return f


# ------------------------------------------------------------------ telling a tracker something
def order(kind, imei, text, serial=1):
    """The bytes of a command, or None: this language has none here. text: what the tracker's own manual says."""
    if kind == "gt06":
        t = text.encode("ascii")
        x = bytes([1 + 1 + 4 + len(t) + 2 + 4, 0x80, 4 + len(t)]) + struct.pack(">I", serial) + t + b"\x00\x02" + struct.pack(">H", serial & 0xFFFF)
        return b"\x78\x78" + x + struct.pack(">H", _x25(x)) + b"\r\n"
    if kind == "teltonika":
        t = text.encode("ascii")
        d = b"\x0c\x01\x05" + struct.pack(">I", len(t)) + t + b"\x01"
        return b"\0\0\0\0" + struct.pack(">I", len(d)) + d + struct.pack(">I", _ibm(d))
    return None
