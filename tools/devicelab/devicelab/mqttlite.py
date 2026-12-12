"""A small MQTT 3.1.1 client and broker (QoS 0 / 1 in, QoS 0 out, retained messages, wildcards, user / password).
Enough to stand in for Zigbee2MQTT, Tasmota, Shelly and ESPHome devices — and to give the lab its own broker when
there is no box (or mosquitto) to talk to."""
import socket
import struct
import threading
import time

from . import bus


def _enc_len(n):
    out = bytearray()
    while True:
        b = n % 128
        n //= 128
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _str(s):
    b = s.encode() if isinstance(s, str) else s
    return struct.pack("!H", len(b)) + b


def _read_exact(sock, n):
    buf = b""
    while len(buf) < n:
        c = sock.recv(n - len(buf))
        if not c:
            raise ConnectionError("closed")
        buf += c
    return buf


def read_packet(sock):
    h = _read_exact(sock, 1)[0]
    mult, n = 1, 0
    while True:
        b = _read_exact(sock, 1)[0]
        n += (b & 0x7F) * mult
        if not b & 0x80:
            break
        mult *= 128
    return h, _read_exact(sock, n) if n else b""


def publish_packet(topic, payload, retain=False, qos=0, pid=1):
    body = _str(topic) + (struct.pack("!H", pid) if qos else b"") + payload
    return bytes([0x30 | (qos << 1) | (1 if retain else 0)]) + _enc_len(len(body)) + body


def topic_matches(pattern, topic):
    p, t = pattern.split("/"), topic.split("/")
    if topic.startswith("$") and p[0] in ("#", "+"):
        return False
    for i, part in enumerate(p):
        if part == "#":
            return True
        if i >= len(t):
            return False
        if part != "+" and part != t[i]:
            return False
    return len(p) == len(t)


class Client:
    """Connects, keeps the connection up (reconnecting), publishes, and calls `on_message(topic, payload)`."""

    def __init__(self, host, port=1883, username="", password="", client_id=None, name="mqtt", will=None):
        self.host, self.port, self.username, self.password = host, int(port or 1883), username or "", password or ""
        self.client_id = client_id or f"ehs-lab-{int(time.time() * 1000) % 10**8}"
        self.name, self.will = name, will
        self.on_message = None
        self.on_connect = None
        self.subs = []
        self.sock = None
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.connected = threading.Event()
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True, name=f"mqtt-{self.name}")
        self.thread.start()
        return self

    def stop(self):
        self.stopped.set()
        try:
            if self.sock:
                if self.will:          # a clean goodbye: say we are offline ourselves
                    self.publish(self.will[0], self.will[1], retain=True)
                self.sock.sendall(b"\xe0\x00")
                self.sock.close()
        except OSError:
            pass

    def _connect(self):
        s = socket.create_connection((self.host, self.port), timeout=10)
        flags = 0x02
        payload = _str(self.client_id)
        if self.will:
            flags |= 0x04 | 0x20
            payload += _str(self.will[0]) + _str(self.will[1])
        if self.username:
            flags |= 0x80
            payload += _str(self.username)
            if self.password:
                flags |= 0x40
                payload += _str(self.password)
        var = _str("MQTT") + bytes([4, flags]) + struct.pack("!H", 60)
        body = var + payload
        s.sendall(b"\x10" + _enc_len(len(body)) + body)
        h, d = read_packet(s)
        if h >> 4 != 2 or len(d) < 2 or d[1] != 0:
            s.close()
            rc = d[1] if len(d) > 1 else "?"
            raise ConnectionError({4: "wrong user name or password", 5: "not authorised"}.get(rc, f"refused ({rc})"))
        s.settimeout(None)
        return s

    def _run(self):
        delay = 2
        while not self.stopped.is_set():
            try:
                self.sock = self._connect()
                delay = 2
                bus.log(self.name, f"connected to MQTT {self.host}:{self.port}")
                self.connected.set()
                for t in self.subs:
                    self._sub(t)
                if self.on_connect:
                    try:
                        self.on_connect()
                    except Exception as e:
                        bus.log(self.name, f"on connect: {e}", "error")
                last = time.time()
                self.sock.settimeout(5)
                while not self.stopped.is_set():
                    try:
                        h, d = read_packet(self.sock)
                    except socket.timeout:
                        if time.time() - last > 25:
                            with self.lock:
                                self.sock.sendall(b"\xc0\x00")
                            last = time.time()
                        continue
                    if h >> 4 == 3:
                        tl = struct.unpack("!H", d[:2])[0]
                        topic = d[2:2 + tl].decode(errors="replace")
                        qos = (h >> 1) & 3
                        payload = d[2 + tl + (2 if qos else 0):]
                        if qos:
                            with self.lock:
                                self.sock.sendall(b"\x40\x02" + d[2 + tl:4 + tl])
                        if self.on_message:
                            try:
                                self.on_message(topic, payload)
                            except Exception as e:
                                bus.log(self.name, f"message on {topic}: {e}", "error")
            except (OSError, ConnectionError) as e:
                self.connected.clear()
                if self.stopped.is_set():
                    break
                bus.log(self.name, f"MQTT {self.host}:{self.port}: {e} — trying again in {delay} s", "warn")
                self.stopped.wait(delay)
                delay = min(delay * 2, 30)

    def _sub(self, topic):
        body = struct.pack("!H", 1) + _str(topic) + b"\x00"
        with self.lock:
            self.sock.sendall(b"\x82" + _enc_len(len(body)) + body)

    def subscribe(self, topic):
        if topic not in self.subs:
            self.subs.append(topic)
        if self.connected.is_set():
            try:
                self._sub(topic)
            except OSError:
                pass

    def publish(self, topic, payload, retain=False):
        if isinstance(payload, str):
            payload = payload.encode()
        if not self.connected.is_set() or not self.sock:
            return False
        try:
            with self.lock:
                self.sock.sendall(publish_packet(topic, payload, retain))
            return True
        except OSError:
            return False


class Broker:
    """A broker for the lab (and for a box-less test bench)."""

    def __init__(self, host="0.0.0.0", port=1883, username="", password="", name="broker"):
        self.host, self.port, self.username, self.password, self.name = host, int(port), username, password, name
        self.retained = {}
        self.clients = {}           # sock → {"id", "subs": [], "lock"}
        self.lock = threading.Lock()
        self.srv = None
        self.stopped = threading.Event()
        self.messages = 0

    def start(self):
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind((self.host, self.port))
        self.srv.listen(64)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True, name="broker").start()
        bus.log(self.name, f"MQTT broker listening on {self.host}:{self.port}")
        return self

    def stop(self):
        self.stopped.set()
        try:
            self.srv.close()
        except OSError:
            pass
        with self.lock:
            for s in list(self.clients):
                try:
                    s.close()
                except OSError:
                    pass
            self.clients.clear()

    def _accept(self):
        while not self.stopped.is_set():
            try:
                s, addr = self.srv.accept()
            except OSError:
                break
            threading.Thread(target=self._serve, args=(s, addr), daemon=True).start()

    def _send(self, s, data):
        c = self.clients.get(s)
        if not c:
            return
        try:
            with c["lock"]:
                s.sendall(data)
        except OSError:
            pass

    def deliver(self, topic, payload, retain=False):
        self.messages += 1
        if retain:
            if payload:
                self.retained[topic] = payload
            else:
                self.retained.pop(topic, None)
        with self.lock:
            targets = [s for s, c in self.clients.items() if any(topic_matches(p, topic) for p in c["subs"])]
        pkt = publish_packet(topic, payload, False)
        for s in targets:
            self._send(s, pkt)

    def _serve(self, s, addr):
        will = None
        try:
            h, d = read_packet(s)
            if h >> 4 != 1:
                return
            pl = struct.unpack("!H", d[:2])[0]
            i = 2 + pl
            flags = d[i + 1]
            i += 4
            def take(i):
                n = struct.unpack("!H", d[i:i + 2])[0]
                return d[i + 2:i + 2 + n], i + 2 + n
            cid, i = take(i)
            if flags & 0x04:
                wt, i = take(i)
                wm, i = take(i)
                will = (wt.decode(), wm, bool(flags & 0x20))
            user = pw = b""
            if flags & 0x80:
                user, i = take(i)
            if flags & 0x40:
                pw, i = take(i)
            if self.username and (user.decode() != self.username or pw.decode() != self.password):
                s.sendall(b"\x20\x02\x00\x04")
                return
            s.sendall(b"\x20\x02\x00\x00")
            with self.lock:
                self.clients[s] = {"id": cid.decode(errors="replace"), "subs": [], "lock": threading.Lock(), "addr": addr}
            while not self.stopped.is_set():
                h, d = read_packet(s)
                t = h >> 4
                if t == 3:
                    qos = (h >> 1) & 3
                    tl = struct.unpack("!H", d[:2])[0]
                    topic = d[2:2 + tl].decode(errors="replace")
                    payload = d[2 + tl + (2 if qos else 0):]
                    if qos == 1:
                        self._send(s, b"\x40\x02" + d[2 + tl:4 + tl])
                    self.deliver(topic, payload, bool(h & 1))
                elif t == 8:
                    pid = d[:2]
                    i, topics = 2, []
                    while i < len(d):
                        n = struct.unpack("!H", d[i:i + 2])[0]
                        topics.append(d[i + 2:i + 2 + n].decode())
                        i += 3 + n
                    with self.lock:
                        self.clients[s]["subs"] += topics
                    self._send(s, b"\x90" + _enc_len(2 + len(topics)) + pid + b"\x00" * len(topics))
                    for tp in topics:
                        for rt, rp in list(self.retained.items()):
                            if topic_matches(tp, rt):
                                self._send(s, publish_packet(rt, rp, True))
                elif t == 10:
                    self._send(s, b"\xb0\x02" + d[:2])
                elif t == 12:
                    self._send(s, b"\xd0\x00")
                elif t == 14:
                    will = None
                    break
        except (OSError, ConnectionError, IndexError, struct.error):
            pass
        finally:
            with self.lock:
                self.clients.pop(s, None)
            try:
                s.close()
            except OSError:
                pass
            if will and not self.stopped.is_set():
                self.deliver(will[0], will[1], will[2])
