"""The ZKTeco "standalone" protocol over TCP port 4370 (the one ZKAccess / ZKTime and most attendance software use):
packets, checksums, the communication key, time encodings, record layouts — and a small client.

TCP frame:  50 50 82 7D | length (uint32 LE) | packet
packet:     command (u16) | checksum (u16) | session id (u16) | reply id (u16) | data
"""
import datetime
import socket
import struct

USHRT_MAX = 65535

CMD_CONNECT, CMD_EXIT, CMD_ENABLEDEVICE, CMD_DISABLEDEVICE, CMD_RESTART = 1000, 1001, 1002, 1003, 1004
CMD_POWEROFF, CMD_REFRESHDATA, CMD_TESTVOICE = 1005, 1013, 1017
CMD_ACK_OK, CMD_ACK_ERROR, CMD_ACK_DATA, CMD_ACK_RETRY, CMD_ACK_REPEAT, CMD_ACK_UNAUTH = 2000, 2001, 2002, 2003, 2004, 2005
CMD_AUTH, CMD_GET_VERSION = 1102, 1100
CMD_PREPARE_DATA, CMD_DATA, CMD_FREE_DATA, CMD_PREPARE_BUFFER, CMD_READ_BUFFER = 1500, 1501, 1502, 1503, 1504
CMD_GET_FREE_SIZES, CMD_OPTIONS_RRQ, CMD_OPTIONS_WRQ, CMD_ATTLOG_RRQ, CMD_CLEAR_ATTLOG = 50, 11, 12, 13, 15
CMD_USERTEMP_RRQ, CMD_USER_WRQ, CMD_DELETE_USER = 9, 8, 18
CMD_GET_TIME, CMD_SET_TIME, CMD_REG_EVENT, CMD_UNLOCK = 201, 202, 500, 31
EF_ATTLOG = 1
MAX_CHUNK = 0xFFC0
MAGIC = b"\x50\x50\x82\x7d"

VERIFY = {0: "pin", 1: "finger", 2: "card", 3: "pin", 4: "card", 9: "card", 15: "face", 25: "palm"}
METHOD_CODE = {"pin": 0, "finger": 1, "card": 4, "face": 15, "palm": 25}
STATES = {0: "in", 1: "out", 2: "break_out", 3: "break_in", 4: "ot_in", 5: "ot_out", 255: "auto"}
STATE_CODE = {v: k for k, v in STATES.items()}


class ZKError(RuntimeError):
    pass


def checksum(p):
    """The packet checksum (sum of 16-bit words, folded, complemented)."""
    s = 0
    n = len(p)
    i = 0
    while n > 1:
        s += p[i] | (p[i + 1] << 8)
        if s > USHRT_MAX:
            s -= USHRT_MAX
        i += 2
        n -= 2
    if n:
        s += p[-1]
    while s > USHRT_MAX:
        s -= USHRT_MAX
    s = ~s
    while s < 0:
        s += USHRT_MAX
    return s


def packet(cmd, session, reply, data=b""):
    head = struct.pack("<4H", cmd, 0, session, reply) + data
    c = checksum(head)
    body = struct.pack("<4H", cmd, c, session, reply) + data
    return MAGIC + struct.pack("<I", len(body)) + body


def parse(body):
    cmd, chk, session, reply = struct.unpack("<4H", body[:8])
    return cmd, session, reply, body[8:]


def recv_frame(sock):
    """One TCP frame → (cmd, session, reply, data)."""
    head = _exact(sock, 8)
    if head[:4] != MAGIC:
        raise ZKError("not a ZKTeco frame")
    n = struct.unpack("<I", head[4:])[0]
    if n < 8 or n > 4_000_000:
        raise ZKError("bad frame length")
    return parse(_exact(sock, n))


def _exact(sock, n):
    buf = b""
    while len(buf) < n:
        c = sock.recv(n - len(buf))
        if not c:
            raise ZKError("the machine closed the connection")
        buf += c
    return buf


def commkey(key, session_id, ticks=50):
    """The communication key ("Comm Key" on the machine) turned into the auth data for this session."""
    key, session_id = int(key or 0), int(session_id)
    k = 0
    for i in range(32):
        k = (k << 1 | 1) if key & (1 << i) else k << 1
    k = (k + session_id) & 0xFFFFFFFF
    b = struct.unpack("4B", struct.pack("<I", k))
    b = struct.pack("4B", b[0] ^ ord("Z"), b[1] ^ ord("K"), b[2] ^ ord("S"), b[3] ^ ord("O"))
    h = struct.unpack("<2H", b)
    b = struct.unpack("4B", struct.pack("<2H", h[1], h[0]))
    t = 0xFF & ticks
    return struct.pack("4B", b[0] ^ t, b[1] ^ t, t, b[3] ^ t)


def encode_time(d):
    return (((d.year % 100) * 12 * 31 + (d.month - 1) * 31 + d.day - 1) * 86400
            + (d.hour * 60 + d.minute) * 60 + d.second)


def decode_time(v):
    if isinstance(v, (bytes, bytearray)):
        v = struct.unpack("<I", v)[0]
    sec = v % 60
    v //= 60
    mi = v % 60
    v //= 60
    hr = v % 24
    v //= 24
    day = v % 31 + 1
    v //= 31
    mo = v % 12 + 1
    v //= 12
    return datetime.datetime(v + 2000, mo, day, hr, mi, sec)


def time6(d):
    return bytes([d.year - 2000, d.month, d.day, d.hour, d.minute, d.second])


def parse_time6(b):
    return datetime.datetime(b[0] + 2000, b[1], b[2], b[3], b[4], b[5])


# ------------------------------------------------------------------ record layouts
def user_record(u):
    """72-byte user: uid, privilege, password, name, card, group, user id (the PIN shown on the machine)."""
    return struct.pack("<HB8s24sIx7sx24s", int(u["uid"]), int(u.get("privilege", 0)),
                       str(u.get("password", "")).encode()[:8], str(u.get("name", "")).encode()[:24],
                       int(u.get("card") or 0), str(u.get("group", "1")).encode()[:7], str(u["pin"]).encode()[:24])


def parse_users(buf):
    if len(buf) < 4:
        return []
    total = struct.unpack("<I", buf[:4])[0]
    data = buf[4:4 + total]
    out = []
    size = 72 if total % 72 == 0 else 28
    for i in range(0, len(data) - size + 1, size):
        rec = data[i:i + size]
        if size == 72:
            uid, pri, pw, name, card, grp, pin = struct.unpack("<HB8s24sIx7sx24s", rec)
        else:
            uid, pri, pw, name, card, grp, _tz, pin = struct.unpack("<HB5s8sIxBhI", rec)
            pin = str(pin).encode()
        out.append({"uid": uid, "privilege": pri, "password": pw.split(b"\0")[0].decode(errors="replace"),
                    "name": name.split(b"\0")[0].decode(errors="replace").strip(), "card": card,
                    "pin": pin.split(b"\0")[0].decode(errors="replace").strip() or str(uid)})
    return out


def att_record(a):
    """40-byte punch: uid, user id, verify, time, state."""
    return struct.pack("<H24sB4sB8s", int(a.get("uid", 0)), str(a["pin"]).encode()[:24], int(a.get("verify", 1)),
                       struct.pack("<I", encode_time(a["at"])), int(a.get("state", 0)), b"")


def parse_attendance(buf):
    if len(buf) < 4:
        return []
    total = struct.unpack("<I", buf[:4])[0]
    data = buf[4:4 + total]
    out = []
    size = 40 if total % 40 == 0 else 16 if total % 16 == 0 else 8
    for i in range(0, len(data) - size + 1, size):
        rec = data[i:i + size]
        if size == 40:
            uid, pin, verify, t, state, _ = struct.unpack("<H24sB4sB8s", rec)
            pin = pin.split(b"\0")[0].decode(errors="replace")
        elif size == 16:
            pin, t, verify, state, _ = struct.unpack("<I4sBB6s", rec)
            pin = str(pin)
        else:
            uid, verify, t, state = struct.unpack("<HB4sB", rec)
            pin = str(uid)
        out.append({"pin": pin, "at": decode_time(t), "verify": verify, "state": state})
    return out


def event_record(a):
    """A live punch (the machine pushes it while "events" are on): user id, verify, state, time6."""
    return struct.pack("<24sBB6s4s", str(a["pin"]).encode()[:24], int(a.get("verify", 1)), int(a.get("state", 0)),
                       time6(a["at"]), b"")


def parse_events(data):
    out = []
    while len(data) >= 10:
        n = len(data)
        if n == 10:
            uid, v, s, t = struct.unpack("<HBB6s", data)
            pin, step = str(uid), 10
        elif n == 12:
            uid, v, s, t = struct.unpack("<IBB6s", data)
            pin, step = str(uid), 12
        elif n == 14:
            uid, v, s, t, _ = struct.unpack("<HBB6s4s", data)
            pin, step = str(uid), 14
        elif n == 32:
            pin, v, s, t = struct.unpack("<24sBB6s", data[:32])
            step = 32
        elif n == 37:
            pin, v, s, t, _ = struct.unpack("<24sBB6s5s", data[:37])
            step = 37
        elif n >= 52:
            pin, v, s, t, _ = struct.unpack("<24sBB6s20s", data[:52])
            step = 52
        else:
            pin, v, s, t, _ = struct.unpack("<24sBB6s4s", data[:36])
            step = 36
        if isinstance(pin, bytes):
            pin = pin.split(b"\0")[0].decode(errors="replace")
        try:
            out.append({"pin": pin, "verify": v, "state": s, "at": parse_time6(t)})
        except ValueError:
            pass
        data = data[step:]
    return out


# ------------------------------------------------------------------ a client
class Client:
    """Talks to a machine (or the lab's simulated one) on TCP 4370."""

    def __init__(self, host, port=4370, password=0, timeout=8):
        self.host, self.port, self.password, self.timeout = host, int(port or 4370), int(password or 0), timeout
        self.sock = None
        self.session = 0
        self.reply = USHRT_MAX - 1

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *a):
        self.close()

    def _send(self, cmd, data=b""):
        self.reply = (self.reply + 1) % USHRT_MAX
        self.sock.sendall(packet(cmd, self.session, self.reply, data))

    def call(self, cmd, data=b""):
        self._send(cmd, data)
        while True:
            c, s, r, d = recv_frame(self.sock)
            if c == CMD_REG_EVENT:              # a live punch arriving in the middle: keep it for later
                self._pending.append(d)
                self._ack()
                continue
            return c, d

    _pending = []

    def connect(self):
        try:
            self.sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        except OSError as e:
            raise ZKError(f"cannot reach {self.host}:{self.port} ({e})") from None
        self._pending = []
        self.reply = USHRT_MAX - 1
        self._send(CMD_CONNECT)
        c, s, r, d = recv_frame(self.sock)
        self.session = s
        if c == CMD_ACK_UNAUTH:
            c, d = self.call(CMD_AUTH, commkey(self.password, self.session))
            if c != CMD_ACK_OK:
                raise ZKError("the machine refused the communication key (Comm Key)")
        elif c != CMD_ACK_OK:
            raise ZKError(f"the machine refused the connection ({c})")
        return self

    def close(self):
        if self.sock:
            try:
                self._send(CMD_EXIT)
            except OSError:
                pass
            self.sock.close()
            self.sock = None

    def _ack(self):
        self.sock.sendall(packet(CMD_ACK_OK, self.session, USHRT_MAX - 1))

    def option(self, name):
        c, d = self.call(CMD_OPTIONS_RRQ, name.encode() + b"\0")
        if c != CMD_ACK_OK:
            return ""
        txt = d.split(b"\0")[0].decode(errors="replace")
        return txt.split("=", 1)[1] if "=" in txt else ""

    def info(self):
        c, d = self.call(CMD_GET_VERSION)
        fw = d.split(b"\0")[0].decode(errors="replace") if c == CMD_ACK_OK else ""
        out = {"serial": self.option("~SerialNumber"), "model": self.option("~DeviceName"),
               "platform": self.option("~Platform"), "firmware": fw, "mac": self.option("MAC")}
        c, d = self.call(CMD_GET_FREE_SIZES)
        if c == CMD_ACK_OK and len(d) >= 80:
            f = struct.unpack("<20i", d[:80])
            out.update({"users": f[4], "fingers": f[6], "records": f[8], "user_capacity": f[15],
                        "record_capacity": f[16]})
        return out

    def read_buffer(self, command, fct=0, ext=0):
        c, d = self.call(CMD_PREPARE_BUFFER, struct.pack("<bhii", 1, command, fct, ext))
        if c == CMD_DATA:
            return d
        if c != CMD_ACK_OK or len(d) < 5:
            raise ZKError(f"reading data failed ({c})")
        size = struct.unpack("<I", d[1:5])[0]
        buf = b""
        start = 0
        while start < size:
            n = min(MAX_CHUNK, size - start)
            self._send(CMD_READ_BUFFER, struct.pack("<ii", start, n))
            got = b""
            prepared = False
            while True:
                c2, s, r, d2 = recv_frame(self.sock)
                if c2 == CMD_DATA:
                    got += d2
                    if len(got) >= n and not prepared:
                        break
                elif c2 == CMD_PREPARE_DATA:
                    prepared = True             # data follows, then an ACK_OK closes the chunk
                elif c2 == CMD_ACK_OK:
                    if got or prepared:
                        break
                elif c2 == CMD_REG_EVENT:
                    self._pending.append(d2)
                    self._ack()
                else:
                    raise ZKError(f"reading data failed ({c2})")
            buf += got
            start += n
        self.call(CMD_FREE_DATA)
        return buf

    def users(self):
        return parse_users(self.read_buffer(CMD_USERTEMP_RRQ, 5))

    def attendance(self):
        return parse_attendance(self.read_buffer(CMD_ATTLOG_RRQ))

    def set_user(self, uid, pin, name, card=0, privilege=0, password=""):
        c, d = self.call(CMD_USER_WRQ, user_record({"uid": uid, "pin": pin, "name": name, "card": card,
                                                    "privilege": privilege, "password": password}))
        if c != CMD_ACK_OK:
            raise ZKError(f"the machine did not take {name}")
        self.call(CMD_REFRESHDATA)

    def delete_user(self, uid):
        return self.call(CMD_DELETE_USER, struct.pack("<H", int(uid)))[0] == CMD_ACK_OK

    def unlock(self, seconds=5):
        return self.call(CMD_UNLOCK, struct.pack("<I", int(seconds) * 10))[0] == CMD_ACK_OK

    def restart(self):
        self._send(CMD_RESTART)

    def get_time(self):
        c, d = self.call(CMD_GET_TIME)
        return decode_time(d[:4]) if c == CMD_ACK_OK else None

    def set_time(self, d):
        return self.call(CMD_SET_TIME, struct.pack("<I", encode_time(d)))[0] == CMD_ACK_OK

    def live(self, on=True):
        c, d = self.call(CMD_REG_EVENT, struct.pack("<I", EF_ATTLOG if on else 0))
        return c == CMD_ACK_OK

    def events(self, timeout=2.0):
        """Live punches that arrived (waits up to `timeout` seconds for the first one)."""
        out = []
        for d in self._pending:
            out += parse_events(d)
        self._pending = []
        self.sock.settimeout(timeout)
        try:
            while True:
                c, s, r, d = recv_frame(self.sock)
                if c == CMD_REG_EVENT:
                    out += parse_events(d)
                    self._ack()
                    self.sock.settimeout(0.2)
        except (socket.timeout, TimeoutError):
            pass
        finally:
            self.sock.settimeout(self.timeout)
        return out


def probe(host, port=4370, password=0, timeout=1.5):
    """Is there a ZKTeco machine here?  Its serial number, model and counts — or None."""
    try:
        with Client(host, port, password, timeout) as c:
            return dict(c.info(), host=host, port=port, locked=False)
    except ZKError as e:
        if "Comm Key" in str(e):
            return {"host": host, "port": port, "locked": True}
        return None
    except (OSError, struct.error):
        return None
