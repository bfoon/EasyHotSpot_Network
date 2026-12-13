"""A ZKTeco attendance machine: fingerprint / face / card / PIN punches, staff, and both ways a box can reach it —

  * push ("Cloud server" / ADMS): the machine calls the box at /iclock/ — works on the office network and over
    the internet;
  * network (TCP 4370, the standalone protocol): the box calls the machine — staff, records, live punches,
    opening the door, the communication key.
"""
import datetime
import random
import socket
import struct
import threading
import time
import urllib.parse

from . import zkproto as Z
from .base import Device, sample_people
from .httplite import call

MODELS = {
    "K40": {"label": "ZKTeco K40 — fingerprint, card", "methods": ["finger", "card", "pin"], "platform": "ZEM560",
            "fw": "Ver 6.60 Apr 28 2018", "prefix": "A6GF", "push": "2.2.14"},
    "MB460": {"label": "ZKTeco MB460 — face, fingerprint, card", "methods": ["face", "finger", "card", "pin"],
              "platform": "ZMM220_TFT", "fw": "Ver 8.0.4.2-20200711", "prefix": "CQZ7", "push": "2.4.1"},
    "SpeedFace-V5L": {"label": "ZKTeco SpeedFace-V5L — face, palm, card", "methods": ["face", "palm", "card", "pin"],
                      "platform": "ZMM510_TFT", "fw": "ZAM180-NF-1.0.2", "prefix": "CMX2", "push": "3.1.2"},
    "uFace800": {"label": "ZKTeco uFace 800 — face, fingerprint, card", "methods": ["face", "finger", "card", "pin"],
                 "platform": "ZMM200_TFT", "fw": "Ver 6.60 Sep 10 2019", "prefix": "BRM9", "push": "2.2.14"},
    "iClock680": {"label": "ZKTeco iClock 680 — fingerprint, card", "methods": ["finger", "card", "pin"],
                  "platform": "ZMM220", "fw": "Ver 8.0.1.3", "prefix": "OIN7", "push": "2.4.0"},
    "ProFaceX": {"label": "ZKTeco ProFace X — face, card (access)", "methods": ["face", "card", "pin"],
                 "platform": "ZAM180", "fw": "ZAM180-NF50VB-Ver1.3.1", "prefix": "CN8C", "push": "3.1.1"},
}
for _k, _m in MODELS.items():
    _m["defaults"] = {}


class ZKMachine(Device):
    kind = "zk"
    group = "Attendance machines"
    label = "Attendance machine"
    models = MODELS
    defaults = {"mode": "both", "lan_port": 4370, "comm_key": 0, "push_port": None, "box": "", "traffic": 0,
                "door_seconds": 5}

    def __init__(self, lab, cfg):
        super().__init__(lab, cfg)
        c = self.cfg
        if not c.get("sn"):
            c["sn"] = self.spec.get("prefix", "LAB0") + "".join(random.choice("0123456789ABCDEFGHJKLMNPRSTVWXYZ")
                                                                for _ in range(9))
        c.setdefault("users", sample_people(8))
        c.setdefault("records", [])
        self.users = c["users"]
        self.records = [dict(r, at=datetime.datetime.fromisoformat(r["at"])) for r in c["records"]]
        self.offset = datetime.timedelta()
        self.lock = threading.Lock()
        self.push_queue = []            # lines not yet sent to the box
        self.oper_queue = []
        self.wake = threading.Event()
        self.stamp = None
        self.server = None
        self.live = []                  # connections that asked for live punches
        self.push_state = "off"
        self.lan_state = "off"

    # -------------------------------------------------------------- basics
    @property
    def sn(self):
        return self.cfg["sn"]

    def now(self):
        return (datetime.datetime.now() + self.offset).replace(microsecond=0)

    def to_cfg(self):
        c = dict(self.cfg, kind=self.kind)
        c["records"] = [dict(r, at=r["at"].isoformat()) for r in self.records[-2000:]]
        return c

    def user(self, pin):
        return next((u for u in self.users if str(u["pin"]) == str(pin)), None)

    def start(self):
        super().start()
        mode = self.cfg["mode"]
        if mode in ("push", "both"):
            self.thread(self._push_loop)
        if mode in ("lan", "both"):
            self._serve_lan()
        if int(self.cfg.get("traffic") or 0):
            self.thread(self._traffic)

    def stop(self):
        super().stop()
        self.wake.set()
        if self.server:
            try:
                self.server.close()
            except OSError:
                pass
            self.server = None
        for c in list(self.live):
            try:
                c.sock.close()
            except OSError:
                pass
        self.live = []
        self.push_state = self.lan_state = "off"

    # -------------------------------------------------------------- what a person does at the machine
    def punch(self, pin=None, method=None, state="auto", at=None):
        """Someone puts a finger / face / card.  Unknown people are refused (nothing is recorded, like the
        real machines)."""
        methods = self.spec.get("methods", ["finger"])
        method = method if method in methods else random.choice(methods)
        u = self.user(pin) if pin is not None else random.choice(self.users)
        if u is None:
            self.log(f"{method}: not recognised (user {pin}) — “Please try again”", "event")
            return None
        rec = {"uid": u["uid"], "pin": str(u["pin"]), "at": at or self.now(),
               "verify": Z.METHOD_CODE.get(method, 1),
               "state": Z.STATE_CODE.get(state, 0) if state not in ("auto", None) else self._auto_state(u)}
        with self.lock:
            self.records.append(rec)
            self.push_queue.append(rec)
        self.log(f"{u['name']} ({u['pin']}): {method}, {Z.STATES.get(rec['state'], rec['state'])} — “Thank you”",
                 "event")
        self.wake.set()
        self._send_live(rec)
        self.changed()
        return rec

    def _auto_state(self, u):
        today = [r for r in self.records if r["pin"] == str(u["pin"]) and r["at"].date() == self.now().date()]
        return 1 if len(today) % 2 else 0

    def add_user(self, name, pin=None, card=0):
        with self.lock:
            uid = max([u["uid"] for u in self.users] + [0]) + 1
            pin = str(pin or uid)
            u = self.user(pin)
            if u:
                u.update(name=name, card=int(card or u.get("card") or 0))
            else:
                u = {"uid": uid, "pin": pin, "name": name, "card": int(card or 0), "privilege": 0}
                self.users.append(u)
            self.oper_queue.append(f"USER PIN={u['pin']}\tName={u['name']}\tPri={u['privilege']}\tPasswd=\t"
                                   f"Card={u['card']}\tGrp=1\tTZ=0000000000000000\tVerify=0")
        self.wake.set()
        self.changed()
        return u

    def actions(self):
        a = [(f"punch:{m}", f"Punch ({m})") for m in self.spec.get("methods", [])]
        return a + [("punch:unknown", "Unknown finger / face"), ("rush", "Morning rush (everyone)"),
                    ("adduser", "New staff on the machine"), ("_reconnect", "Reboot")]

    def act(self, key, **kw):
        if key.startswith("punch:"):
            m = key.split(":", 1)[1]
            if m == "unknown":
                return self.punch(pin=str(9000 + random.randint(1, 99)))
            return self.punch(pin=kw.get("pin"), method=m, state=kw.get("state", "auto"))
        if key == "rush":
            for u in self.users:
                self.punch(pin=u["pin"])
            return None
        if key == "adduser":
            from .base import FIRST, LAST
            return self.add_user(kw.get("name") or f"{random.choice(FIRST)} {random.choice(LAST)}", kw.get("pin"))
        if key == "_reconnect":
            self.log("rebooting…")
            self.stop()
            time.sleep(1)
            self.start()
            return None
        return super().act(key, **kw)

    def random_event(self):
        self.punch()

    def _traffic(self):
        while not self.stopped.wait(max(5, int(self.cfg.get("traffic") or 60))):
            self.punch()

    def describe(self):
        lab = self.lab.settings
        me = self.lab.my_ip()
        out = [f"Serial number: {self.sn}   Model: {self.spec.get('label', self.cfg['model'])}"]
        if self.cfg["mode"] in ("push", "both"):
            out.append(f"Push: calls http://{self.push_target()}/iclock/ — on the box: Sense › Attendance › "
                       f"Add a machine › “It calls the box” (or type the serial {self.sn}). [{self.push_state}]")
        if self.cfg["mode"] in ("lan", "both"):
            out.append(f"Network: the box reaches it at {me}:{self.cfg['lan_port']}"
                       f"{' with Comm Key ' + str(self.cfg['comm_key']) if int(self.cfg['comm_key'] or 0) else ''}"
                       f" — on the box: Sense › Attendance › Add a machine › “Find it on the network”. [{self.lan_state}]")
        return out

    # -------------------------------------------------------------- push (ADMS)
    def push_target(self):
        s = self.lab.settings
        host = self.cfg.get("box") or s.get("box") or "127.0.0.1"
        port = self.cfg.get("push_port") or s.get("zk_port") or 8081
        return f"{host}:{port}"

    def _url(self, path, **q):
        q = {"SN": self.sn, **q}
        return f"http://{self.push_target()}/iclock/{path}?" + urllib.parse.urlencode(q)

    def _push_loop(self):
        delay, err_delay, first = 10, 30, True
        while not self.stopped.is_set():
            try:
                st, txt = call(self._url("cdata", options="all", pushver=self.spec.get("push", "2.4.1"),
                                         language="69"), timeout=8)
                if st != 200:
                    raise RuntimeError(f"the box answered {st}: {txt[:80]}")
                opts = dict(l.split("=", 1) for l in txt.splitlines() if "=" in l)
                delay = max(1, int(opts.get("Delay", 10) or 10))
                err_delay = max(5, int(opts.get("ErrorDelay", 30) or 30))
                stamp = opts.get("ATTLOGStamp", "None")
                if stamp in ("None", "0", ""):
                    with self.lock:          # the box wants everything we hold
                        self.push_queue = [r for r in self.records]
                    self.oper_queue[:0] = [f"USER PIN={u['pin']}\tName={u['name']}\tPri={u.get('privilege', 0)}\t"
                                           f"Passwd=\tCard={u.get('card', 0)}\tGrp=1" for u in self.users]
                self.push_state = "connected"
                self.log(f"push: hello box {self.push_target()} — {len(self.push_queue)} record(s) to send")
                self.changed()
                while not self.stopped.is_set():
                    self._send_queues()
                    q = {"INFO": f"{self.spec.get('fw', '')},{len(self.users)},{len(self.users)},{len(self.records)},"
                                 f"{self.lab.my_ip()},10,7,15,{len(self.users)}"} if first else {}
                    first = False
                    st, txt = call(self._url("getrequest", **q), timeout=8)
                    if st != 200:
                        raise RuntimeError(f"the box answered {st}: {txt[:80]}")
                    self._run_commands(txt)
                    self.wake.wait(delay)
                    self.wake.clear()
            except Exception as e:                      # network down, box restarting, refused…
                self.push_state = f"error: {e}"
                hint = self._push_hint(e)
                if hint and hint != getattr(self, "_last_hint", None):
                    self.log(f"push: cannot reach the box at {self.push_target()} ({e}). {hint}", "warn")
                else:
                    self.log(f"push: {self.push_target()} — {e} — again in {err_delay} s", "warn")
                self._last_hint = hint
                self.changed()
                self.wake.wait(err_delay)
                self.wake.clear()

    def _quiet_connect(self, ip):
        now = time.time()
        last = getattr(self, "_connect_logged", 0)
        if now - last < 600:
            return True
        self._connect_logged = now
        return False

    def _push_hint(self, e):
        """Say why the box can't be reached, in words someone can act on."""
        host, port = self.push_target().rsplit(":", 1)
        msg = str(e).lower()
        seen = getattr(self, "box_seen", None)
        if seen and seen != host:
            return (f"The box is reading me from {seen}, so that is its address on this network — "
                    f"set “Box address” to {seen} (or open the box file from Sense › Device Lab).")
        if "refused" in msg:
            return (f"{host} refused port {port}. If that is the box, turn on attendance machines in "
                    f"Sense › Settings and Apply; if not, fix “Box address” (or open the box file).")
        if "timed out" in msg or "no route" in msg or "unreachable" in msg:
            if seen:
                return (f"The box already reads me over the network ({seen}), but its firewall drops port {port} "
                        f"from this side — this PC is probably on the box's internet (WAN) side. Either set this "
                        f"machine’s Mode to “lan” (push isn’t needed), or on the box turn on "
                        f"Attendance › Add a machine › “In another office” and Apply.")
            return (f"Nothing answers at {host}. Check “Box address” (load the box file from Sense › Device Lab), "
                    f"and that this PC is on the box's office network.")
        return ""

    def _send_queues(self):
        with self.lock:
            recs, opers = list(self.push_queue), list(self.oper_queue)
        if opers:
            st, txt = call(self._url("cdata", table="OPERLOG", Stamp=int(time.time())), "\n".join(opers) + "\n")
            if st == 200:
                with self.lock:
                    del self.oper_queue[:len(opers)]
        if recs:
            body = "\n".join(f"{r['pin']}\t{r['at']:%Y-%m-%d %H:%M:%S}\t{r['state']}\t{r['verify']}\t0\t0\t0\t0\t0\t0"
                             for r in recs) + "\n"
            stamp = int(time.time())
            st, txt = call(self._url("cdata", table="ATTLOG", Stamp=stamp), body)
            if st == 200 and txt.startswith("OK"):
                with self.lock:
                    del self.push_queue[:len(recs)]
                self.stamp = stamp
                self.log(f"push: {len(recs)} punch(es) sent — box: {txt.strip()}")
            else:
                raise RuntimeError(f"the box did not take the punches ({st} {txt[:60]})")

    def _run_commands(self, txt):
        results = []
        for line in txt.splitlines():
            if not line.startswith("C:"):
                continue
            _, cid, cmd = line.split(":", 2)
            rc = self.command(cmd)
            results.append(f"ID={cid}&Return={rc}&CMD={cmd.split(' ')[0]}")
        if results:
            call(self._url("devicecmd"), "\n".join(results) + "\n")

    def command(self, cmd):
        """A command from the box (push).  Returns the machine's return code (0 = done)."""
        if cmd.startswith("DATA UPDATE USERINFO") or cmd.startswith("DATA USER"):
            kv = dict(p.split("=", 1) for p in cmd.split(" ", 3)[-1].split("\t") if "=" in p)
            pin = kv.get("PIN", "").strip()
            if not pin:
                return -1
            u = self.user(pin)
            with self.lock:
                if u:
                    u.update(name=kv.get("Name", u["name"]), card=int(kv.get("Card") or 0))
                else:
                    self.users.append({"uid": max([x["uid"] for x in self.users] + [0]) + 1, "pin": pin,
                                       "name": kv.get("Name", f"User {pin}"), "card": int(kv.get("Card") or 0),
                                       "privilege": int(kv.get("Pri") or 0)})
            self.log(f"box: staff {pin} {kv.get('Name', '')} saved on the machine")
            self.changed()
            return 0
        if cmd.startswith("DATA DELETE USERINFO"):
            pin = cmd.split("PIN=", 1)[-1].strip()
            with self.lock:
                self.users[:] = [u for u in self.users if str(u["pin"]) != pin]
            self.log(f"box: staff {pin} removed")
            self.changed()
            return 0
        if cmd.startswith("CONTROL DEVICE"):
            self.log(f"box: DOOR UNLOCKED for {self.cfg['door_seconds']} s 🔓", "event")
            return 0
        if cmd == "REBOOT":
            self.log("box: reboot")
            self.wake.set()
            return 0
        if cmd in ("INFO", "CHECK"):
            if cmd == "CHECK":
                with self.lock:
                    self.push_queue = list(self.records)
            return 0
        if cmd.startswith("CLEAR LOG"):
            with self.lock:
                self.records.clear()
            return 0
        self.log(f"box: unknown command {cmd!r}", "warn")
        return -1002

    # -------------------------------------------------------------- TCP 4370
    def _serve_lan(self):
        host = self.lab.settings.get("bind") or "0.0.0.0"
        port = self.cfg.get("lan_port")
        port = 4370 if port in (None, "") else int(port)
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((host, port))
            s.listen(8)
        except OSError as e:
            self.lan_state = f"error: port {port}: {e}"
            self.log(f"network: cannot listen on {port} ({e})", "error")
            return
        self.server = s
        self.cfg["lan_port"] = s.getsockname()[1]
        self.lan_state = "listening"
        self.log(f"network: listening on TCP {host}:{self.cfg['lan_port']}")
        self.thread(self._accept, s)

    def _accept(self, s):
        while not self.stopped.is_set():
            try:
                c, addr = s.accept()
            except OSError:
                break
            threading.Thread(target=self._session, args=(c, addr), daemon=True).start()

    def _send_live(self, rec):
        pkt_data = Z.event_record(rec)
        for c in list(self.live):
            try:
                with c.lock:
                    c.sock.sendall(Z.packet(Z.CMD_REG_EVENT, c.session, 0, pkt_data))
            except OSError:
                if c in self.live:
                    self.live.remove(c)

    def _session(self, sock, addr):
        session = random.randint(1000, 60000)
        c = _Conn(sock, session)
        authed = not int(self.cfg.get("comm_key") or 0)
        pending = b""
        self.lan_state = f"connected from {addr[0]}"
        self.changed()

        def reply(cmd, rid, data=b""):
            with c.lock:
                sock.sendall(Z.packet(cmd, session, rid, data))
        try:
            while not self.stopped.is_set():
                cmd, ses, rid, data = Z.recv_frame(sock)
                if cmd == Z.CMD_CONNECT:
                    reply(Z.CMD_ACK_OK if authed else Z.CMD_ACK_UNAUTH, rid)
                    if addr[0] != getattr(self, "box_seen", None) or not self._quiet_connect(addr[0]):
                        self.log(f"network: {addr[0]} connected")
                    self.box_seen = addr[0]
                    continue
                if cmd == Z.CMD_AUTH:
                    ok = data == Z.commkey(self.cfg.get("comm_key") or 0, session)
                    authed = authed or ok
                    reply(Z.CMD_ACK_OK if ok else Z.CMD_ACK_UNAUTH, rid)
                    if not ok:
                        self.log(f"network: {addr[0]} gave a wrong Comm Key", "warn")
                    continue
                if cmd == Z.CMD_ACK_OK:
                    continue                                   # the box confirming a live punch
                if not authed:
                    reply(Z.CMD_ACK_UNAUTH, rid)
                    continue
                if cmd == Z.CMD_EXIT:
                    reply(Z.CMD_ACK_OK, rid)
                    break
                if cmd == Z.CMD_GET_VERSION:
                    reply(Z.CMD_ACK_OK, rid, self.spec.get("fw", "Ver 6.60").encode() + b"\0")
                elif cmd == Z.CMD_OPTIONS_RRQ:
                    key = data.split(b"\0")[0].decode()
                    val = {"~SerialNumber": self.sn, "~DeviceName": self.cfg["model"], "MAC": "00:17:61:12:" +
                           self.sn[-4:-2] + ":" + self.sn[-2:], "~Platform": self.spec.get("platform", ""),
                           "~ZKFPVersion": "10", "IPAddress": self.lab.my_ip()}.get(key)
                    reply(Z.CMD_ACK_OK if val is not None else Z.CMD_ACK_ERROR, rid,
                          f"{key}={val}\0".encode() if val is not None else b"")
                elif cmd == Z.CMD_GET_FREE_SIZES:
                    f = [0] * 20
                    f[4], f[6], f[8], f[15], f[16] = len(self.users), len(self.users), len(self.records), 3000, 100000
                    reply(Z.CMD_ACK_OK, rid, struct.pack("<20i", *f))
                elif cmd == Z.CMD_GET_TIME:
                    reply(Z.CMD_ACK_OK, rid, struct.pack("<I", Z.encode_time(self.now())))
                elif cmd == Z.CMD_SET_TIME:
                    t = Z.decode_time(data[:4])
                    self.offset = t - datetime.datetime.now().replace(microsecond=0)
                    self.log(f"network: clock set to {t}")
                    reply(Z.CMD_ACK_OK, rid)
                elif cmd == Z.CMD_PREPARE_BUFFER:
                    _, what, fct, ext = struct.unpack("<bhii", data[:11])
                    with self.lock:
                        if what == Z.CMD_USERTEMP_RRQ:
                            recs = b"".join(Z.user_record(u) for u in self.users)
                        elif what == Z.CMD_ATTLOG_RRQ:
                            recs = b"".join(Z.att_record(r) for r in self.records)
                        else:
                            recs = b""
                    buf = struct.pack("<I", len(recs)) + recs
                    if len(buf) <= 1024:
                        reply(Z.CMD_DATA, rid, buf)
                    else:
                        pending = buf
                        reply(Z.CMD_ACK_OK, rid, b"\x00" + struct.pack("<I", len(buf)) + b"\x00" * 4)
                elif cmd == Z.CMD_READ_BUFFER:
                    start, size = struct.unpack("<ii", data[:8])
                    chunk = pending[start:start + size]
                    reply(Z.CMD_PREPARE_DATA, rid, struct.pack("<I", len(chunk)))
                    reply(Z.CMD_DATA, rid, chunk)
                    reply(Z.CMD_ACK_OK, rid)
                elif cmd == Z.CMD_FREE_DATA:
                    pending = b""
                    reply(Z.CMD_ACK_OK, rid)
                elif cmd == Z.CMD_USER_WRQ:
                    rec = data[:72].ljust(72, b"\0")
                    u = Z.parse_users(struct.pack("<I", 72) + rec)[0]
                    with self.lock:
                        old = self.user(u["pin"]) or next((x for x in self.users if x["uid"] == u["uid"]), None)
                        if old:
                            old.update(u)
                        else:
                            self.users.append(u)
                    self.log(f"network: box saved staff {u['pin']} {u['name']}")
                    self.changed()
                    reply(Z.CMD_ACK_OK, rid)
                elif cmd == Z.CMD_DELETE_USER:
                    uid = struct.unpack("<H", data[:2])[0]
                    with self.lock:
                        self.users[:] = [u for u in self.users if u["uid"] != uid]
                    self.changed()
                    reply(Z.CMD_ACK_OK, rid)
                elif cmd == Z.CMD_UNLOCK:
                    secs = struct.unpack("<I", data[:4])[0] // 10 if len(data) >= 4 else 5
                    self.log(f"network: DOOR UNLOCKED for {secs} s 🔓", "event")
                    reply(Z.CMD_ACK_OK, rid)
                elif cmd == Z.CMD_REG_EVENT:
                    flags = struct.unpack("<I", data[:4])[0] if len(data) >= 4 else 0
                    if flags and c not in self.live:
                        self.live.append(c)
                    elif not flags and c in self.live:
                        self.live.remove(c)
                    reply(Z.CMD_ACK_OK, rid)
                elif cmd == Z.CMD_CLEAR_ATTLOG:
                    with self.lock:
                        self.records.clear()
                    reply(Z.CMD_ACK_OK, rid)
                elif cmd == Z.CMD_RESTART:
                    reply(Z.CMD_ACK_OK, rid)
                    self.log("network: restart asked — dropping the connection")
                    break
                else:
                    reply(Z.CMD_ACK_OK, rid)
        except (OSError, Z.ZKError, struct.error):
            pass
        finally:
            if c in self.live:
                self.live.remove(c)
            try:
                sock.close()
            except OSError:
                pass
            self.lan_state = "listening" if self.server else "off"
            self.changed()


class _Conn:
    def __init__(self, sock, session):
        self.sock, self.session, self.lock = sock, session, threading.Lock()
