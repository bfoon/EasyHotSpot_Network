"""The honeypot daemon (ehs-honeypot): decoy services that record what attackers try.

The firewall sends connections for the decoy ports (from the internet, and optionally from customers' networks)
to these listeners on high ports; SO_ORIGINAL_DST tells which port the attacker knocked on. Every decoy is
low-interaction: it pretends, records and never runs, writes or downloads anything an attacker sends.

Limits keep it cheap and safe: 200 visits at a time, 4 per address, 60 s of silence or 5 minutes in all, 64 KB
read per visit; the daemon runs as the unprivileged ehs user.
"""
import asyncio
import contextlib
import ipaddress
import logging
import os
import queue
import re
import socket
import struct
import threading
import time
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from .shell import FakeShell

log = logging.getLogger("ehs.honeypot")

DECOYS = {
    "telnet": {"label": "Telnet", "what": "routers, cameras and IoT boxes — Mirai's favourite", "ports": [23, 2323], "listen": 47023},
    "ssh": {"label": "SSH", "what": "Linux servers and routers: password guessing, bots and miners", "ports": [22, 2222], "listen": 47022},
    "http": {"label": "Web admin page", "what": "router and camera panels: exploits, leaked-file hunters", "ports": [80, 8080, 8081], "listen": 47080},
    "winbox": {"label": "MikroTik Winbox", "what": "MikroTik takeover tools", "ports": [8291], "listen": 47291},
    "api": {"label": "MikroTik API", "what": "MikroTik password guessing over the API", "ports": [8728], "listen": 47728},
    "rdp": {"label": "Windows Remote Desktop", "what": "ransomware gangs looking for Windows", "ports": [3389], "listen": 47389},
    "smb": {"label": "Windows file sharing", "what": "worms (WannaCry-style)", "ports": [445], "listen": 47445},
    "redis": {"label": "Redis database", "what": "crypto-miner and backdoor droppers", "ports": [6379], "listen": 47379},
    "mysql": {"label": "MySQL database", "what": "data thieves and password guessers", "ports": [3306], "listen": 47306},
}
RECOMMENDED = ["telnet", "ssh", "http", "winbox", "api", "rdp", "smb", "redis"]
MAX_VISITS, PER_IP, IDLE, TOTAL, MAX_IN = 200, 4, 60, 300, 64 * 1024
SO_ORIGINAL_DST = 80
IAC = re.compile(rb"\xff[\xfb-\xfe].|\xff\xfa.*?\xff\xf0|\xff[\xf0-\xfa]", re.S)
FACTORY = {("root", "xc3511"), ("root", "vizxv"), ("admin", "admin"), ("root", "admin"), ("root", "root"),
           ("admin", "1234"), ("root", "12345"), ("root", "default"), ("support", "support"), ("admin", ""),
           ("root", ""), ("user", "user"), ("admin", "password"), ("root", "1234")}


def services(st):
    """The decoys switched on in HoneypotSettings (empty list = the recommended set)."""
    return [s for s in (st.services or RECOMMENDED) if s in DECOYS]


def original_dst(sock, default):
    """The port the attacker connected to before the firewall redirected it here."""
    try:
        raw = sock.getsockopt(socket.SOL_IP, SO_ORIGINAL_DST, 16)
        port, = struct.unpack_from("!H", raw, 2)
        return port or default
    except (OSError, struct.error):
        return default


class Visit:
    def __init__(self, service, peer, port):
        self.service, self.port = service, port
        self.src_ip, self.src_port = peer[0], peer[1]
        try:
            self.side = "lan" if ipaddress.ip_address(self.src_ip).is_private else "wan"
        except ValueError:
            self.side = "wan"
        self.started = timezone.now()
        self.logins, self.commands, self.requests, self.downloads, self.files, self.urls = [], [], [], [], [], []
        self.client, self.first, self.transcript, self.bytes_in = "", b"", [], 0

    def note(self, text):
        if sum(len(x) for x in self.transcript) < 16000:
            self.transcript.append(text)

    def got(self, data):
        self.bytes_in += len(data)
        if len(self.first) < 512:
            self.first += data[:512 - len(self.first)]

    def as_dict(self):
        return {"service": self.service, "port": self.port, "side": self.side, "src_ip": self.src_ip,
                "src_port": self.src_port, "started": self.started, "ended": timezone.now(), "client": self.client[:200],
                "logins": self.logins[:50], "commands": self.commands[:300], "requests": self.requests[:30],
                "downloads": self.downloads[:30], "files": self.files[:30], "urls": self.urls[:30],
                "transcript": "".join(self.transcript)[:16000], "first_bytes": self.first.hex(), "bytes_in": self.bytes_in}


# ---------------------------------------------------------------------- the decoys (asyncio)
class Honeypot:
    def __init__(self, sink, host="0.0.0.0"):
        self.sink, self.host = sink, host
        self.servers, self.active, self.per_ip = {}, 0, {}

    async def _read(self, reader, n=4096, timeout=IDLE):
        data = await asyncio.wait_for(reader.read(n), timeout)
        return data

    async def handle(self, service, reader, writer):
        sock = writer.get_extra_info("socket")
        peer = writer.get_extra_info("peername") or ("0.0.0.0", 0)
        port = original_dst(sock, DECOYS[service]["ports"][0]) if sock else DECOYS[service]["ports"][0]
        ip = peer[0]
        if self.active >= MAX_VISITS or self.per_ip.get(ip, 0) >= PER_IP:
            writer.close()
            return
        self.active += 1
        self.per_ip[ip] = self.per_ip.get(ip, 0) + 1
        v = Visit(service, peer, port)
        try:
            await asyncio.wait_for(getattr(self, f"_{service}")(v, reader, writer), TOTAL)
        except (asyncio.TimeoutError, ConnectionError, asyncio.IncompleteReadError, OSError):
            pass
        except Exception:
            log.exception("honeypot %s", service)
        finally:
            self.active -= 1
            self.per_ip[ip] -= 1
            if not self.per_ip[ip]:
                del self.per_ip[ip]
            with contextlib.suppress(Exception):
                writer.close()
            self.sink(v.as_dict())

    # telnet ---------------------------------------------------------------
    async def _line(self, v, reader, limit=512):
        buf = b""
        while v.bytes_in < MAX_IN:
            ch = await self._read(reader, 256)
            if not ch:
                raise ConnectionError
            v.got(ch)
            buf += IAC.sub(b"", ch)
            if b"\n" in buf or b"\r" in buf or len(buf) > limit:
                break
        line = re.split(rb"\r\n|\r\x00|\n|\r", buf, 1)[0]
        return line.decode("latin-1", "replace").strip()

    async def _telnet(self, v, reader, writer):
        writer.write(b"\xff\xfb\x01\xff\xfb\x03\xff\xfd\x18\xff\xfd\x1f")    # will echo, will SGA, do TTYPE, do NAWS
        tries = 0
        while tries < 6:
            writer.write(b"\r\nlogin: ")
            await writer.drain()
            user = await self._line(v, reader)
            writer.write(b"Password: ")
            await writer.drain()
            pw = await self._line(v, reader)
            tries += 1
            ok = tries >= 2 or (user, pw) in FACTORY
            v.logins.append([user[:64], pw[:64], ok])
            v.note(f"login: {user} / {pw} → {'in' if ok else 'refused'}\n")
            if ok:
                break
            writer.write(b"\r\nLogin incorrect")
        else:
            return
        sh = FakeShell(user if re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", user or "") else "root")
        writer.write(b"\r\n\r\nBusyBox v1.24.1 (2021-03-02 12:14:09 CST) built-in shell (ash)\r\n\r\n" + sh.prompt.encode())
        await writer.drain()
        while not sh.closed and v.bytes_in < MAX_IN and len(sh.commands) < 300:
            line = await self._line(v, reader, 2048)
            out = sh.run(line)
            v.note(f"$ {line}\n{out}")
            writer.write(out.encode("latin-1", "replace") + (b"" if sh.closed else sh.prompt.encode()))
            await writer.drain()
        self._take_shell(v, sh)

    @staticmethod
    def _take_shell(v, sh):
        v.commands, v.urls, v.files, v.downloads = sh.commands, sh.urls, sh.files, [list(d) for d in sh.downloads]

    # web -------------------------------------------------------------------
    PAGE = ("<!doctype html><html><head><title>Router</title><style>body{font:14px sans-serif;background:#eef1f4}"
            "form{width:300px;margin:12vh auto;background:#fff;padding:24px;border-radius:6px;box-shadow:0 1px 4px #0002}"
            "input{width:100%;padding:8px;margin:6px 0 12px;box-sizing:border-box}button{width:100%;padding:9px}"
            "</style></head><body><form method=post action=/login><h3>Router login</h3>{msg}<label>User</label>"
            "<input name=username><label>Password</label><input name=password type=password>"
            "<button>Log in</button></form></body></html>")

    async def _http(self, v, reader, writer):
        for _ in range(10):
            head = b""
            while b"\r\n\r\n" not in head and len(head) < 8192:
                chunk = await self._read(reader, 2048, 30)
                if not chunk:
                    return
                v.got(chunk)
                head += chunk
            top, _, rest = head.partition(b"\r\n\r\n")
            lines = top.decode("latin-1", "replace").split("\r\n")
            parts = lines[0].split(" ")
            method, path = (parts[0][:10], parts[1][:500]) if len(parts) > 1 else ("?", lines[0][:200])
            hdr = {}
            for ln in lines[1:]:
                k, _, val = ln.partition(":")
                hdr[k.strip().lower()] = val.strip()[:300]
            body = rest
            try:
                want = min(int(hdr.get("content-length", "0")), 8192)
            except ValueError:
                want = 0
            while len(body) < want:
                chunk = await self._read(reader, 4096, 15)
                if not chunk:
                    break
                v.got(chunk)
                body += chunk
            text = body.decode("latin-1", "replace")[:4000]
            v.client = v.client or hdr.get("user-agent", "")
            v.requests.append({"method": method, "path": path, "host": hdr.get("host", ""), "ua": hdr.get("user-agent", ""),
                               "body": text})
            v.note(f"{method} {path}\n{text[:400]}\n")
            msg = ""
            if method == "POST" and text:
                from urllib.parse import parse_qs
                f = {k.lower(): (val[0] if val else "") for k, val in parse_qs(text).items()}
                user = next((f[k] for k in ("username", "user", "login", "name", "usr") if k in f), "")
                pw = next((f[k] for k in ("password", "pass", "pwd", "passwd") if k in f), "")
                if user or pw:
                    v.logins.append([user[:64], pw[:64], False])
                    msg = "<p style=color:#b00>Invalid user name or password</p>"
            if method == "CONNECT":
                resp = b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n"
            elif re.search(r"\.(php|asp|cgi|env|xml|json|txt)\b|/cgi-bin/", path) and "login" not in path:
                resp = b"HTTP/1.1 404 Not Found\r\nServer: httpd\r\nContent-Length: 9\r\n\r\nNot Found"
            else:
                page = self.PAGE.replace("{msg}", msg).encode()
                resp = (f"HTTP/1.1 200 OK\r\nServer: httpd\r\nContent-Type: text/html\r\nContent-Length: {len(page)}\r\n"
                        "Set-Cookie: sid=4f2b9a1c; path=/\r\n\r\n").encode() + page
            writer.write(resp)
            await writer.drain()
            if hdr.get("connection", "").lower() == "close" or v.bytes_in > MAX_IN:
                return

    # MikroTik ---------------------------------------------------------------
    async def _winbox(self, v, reader, writer):
        while v.bytes_in < 4096:
            data = await self._read(reader, 2048, 15)
            if not data:
                return
            v.got(data)
        v.note(f"{v.bytes_in} bytes of Winbox protocol\n")

    async def _api(self, v, reader, writer):
        async def word():
            b = (await reader.readexactly(1))[0]
            if b < 0x80:
                n = b
            elif b < 0xC0:
                n = ((b & 0x3F) << 8) | (await reader.readexactly(1))[0]
            elif b < 0xE0:
                n = ((b & 0x1F) << 16) | int.from_bytes(await reader.readexactly(2), "big")
            elif b < 0xF0:
                n = ((b & 0x0F) << 24) | int.from_bytes(await reader.readexactly(3), "big")
            else:
                n = int.from_bytes(await reader.readexactly(4), "big")
            if n > 8192:
                raise ConnectionError("word too long")
            data = await reader.readexactly(n) if n else b""
            v.got(bytes([b]) + data)
            return data.decode("latin-1", "replace")

        def enc(w):
            b = w.encode()
            return bytes([len(b)]) + b if len(b) < 0x80 else (len(b) | 0x8000).to_bytes(2, "big") + b

        for _ in range(20):
            sentence = []
            while len(sentence) < 30:
                w = await asyncio.wait_for(word(), IDLE)
                if not w:
                    break
                sentence.append(w)
            if not sentence:
                continue
            v.commands.append(" ".join(sentence)[:500])
            if sentence[0] == "/login":
                f = dict(x[1:].split("=", 1) for x in sentence[1:] if x.startswith("=") and "=" in x[1:])
                if "name" in f:
                    v.logins.append([f.get("name", "")[:64], f.get("password", "")[:64], False])
                writer.write(enc("!trap") + enc("=message=invalid user name or password (6)") + b"\x00"
                             + enc("!done") + b"\x00")
            else:
                writer.write(enc("!trap") + enc("=message=not logged in") + b"\x00" + enc("!done") + b"\x00")
            await writer.drain()

    # Windows ---------------------------------------------------------------
    async def _rdp(self, v, reader, writer):
        data = await self._read(reader, 2048, 20)
        v.got(data or b"")
        m = re.search(rb"Cookie: mstshash=([^\r\n]{1,64})", data or b"")
        if m:
            v.logins.append([m.group(1).decode("latin-1"), "", False])
            v.client = "RDP client"
        v.note(f"RDP hello ({len(data or b'')} bytes)\n")

    async def _smb(self, v, reader, writer):
        data = await self._read(reader, 4096, 20)
        v.got(data or b"")
        if data and b"\xffSMB" in data:
            v.client = "SMBv1 (EternalBlue-era scanners)"
        elif data and b"\xfeSMB" in data:
            v.client = "SMB2/3"
        dial = re.findall(rb"\x02([ -~]{4,40})\x00", data or b"")
        v.note("SMB negotiate: " + ", ".join(d.decode() for d in dial[:6]) + "\n")

    # databases -------------------------------------------------------------
    async def _redis(self, v, reader, writer):
        buf = b""
        for _ in range(60):
            chunk = await self._read(reader, 4096)
            if not chunk:
                return
            v.got(chunk)
            buf += chunk
            while buf:
                cmd, buf = _resp(buf)
                if cmd is None:
                    break
                line = " ".join(cmd)[:1000]
                v.commands.append(line)
                v.note(f"> {line}\n")
                c = (cmd[0] if cmd else "").upper()
                if c == "PING":
                    writer.write(b"+PONG\r\n")
                elif c == "INFO":
                    info = b"# Server\r\nredis_version:5.0.7\r\nos:Linux 4.15.0 x86_64\r\nrole:master\r\n"
                    writer.write(b"$%d\r\n%s\r\n" % (len(info), info))
                elif c in ("KEYS", "CONFIG") and len(cmd) > 1 and cmd[1].upper() == "GET":
                    writer.write(b"*0\r\n")
                elif c == "KEYS":
                    writer.write(b"*0\r\n")
                elif c in ("QUIT",):
                    writer.write(b"+OK\r\n")
                    return
                else:
                    writer.write(b"+OK\r\n")
                urls = re.findall(r"(?:https?|ftp|tftp)://[^\s'\";|&<>`]+", line)
                v.urls += [u for u in urls if u not in v.urls]
            await writer.drain()

    async def _mysql(self, v, reader, writer):
        salt = bytes(b or 1 for b in os.urandom(20))
        payload = (b"\x0a5.7.33-0ubuntu0.18.04.1\x00" + struct.pack("<I", 4242) + salt[:8] + b"\x00" + b"\xff\xf7\x21\x02\x00"
                   + b"\xff\x81\x15" + b"\x00" * 10 + salt[8:20] + b"\x00mysql_native_password\x00")
        writer.write(struct.pack("<I", len(payload))[:3] + b"\x00" + payload)
        await writer.drain()
        data = await self._read(reader, 4096, 20)
        v.got(data or b"")
        if data and len(data) > 36:
            user = data[36:].split(b"\x00", 1)[0].decode("latin-1", "replace")[:64]
            v.logins.append([user, "(hashed)", False])
        err = b"\xff\x15\x04#28000Access denied for user"
        writer.write(struct.pack("<I", len(err))[:3] + b"\x02" + err)
        await writer.drain()

    # ---------------------------------------------------------------------- running
    async def start(self, names):
        for name in names:
            if name in self.servers or name == "ssh":
                continue
            cb = (lambda n: (lambda r, w: self.handle(n, r, w)))(name)
            try:
                self.servers[name] = await asyncio.start_server(cb, self.host, DECOYS[name]["listen"], reuse_address=True)
                log.info("decoy %s listening on %s", name, DECOYS[name]["listen"])
            except OSError as e:
                log.warning("decoy %s: %s", name, e)
        for name in [n for n in self.servers if n not in names]:
            self.servers.pop(name).close()


def _resp(buf):
    """One Redis command from the buffer (RESP array or inline) → (args, rest), or (None, buf) if incomplete."""
    if buf.startswith(b"*"):
        try:
            head, rest = buf.split(b"\r\n", 1)
            n = int(head[1:])
            args = []
            for _ in range(min(n, 64)):
                ln, rest = rest.split(b"\r\n", 1)
                size = int(ln[1:])
                if len(rest) < size + 2:
                    return None, buf
                args.append(rest[:size].decode("latin-1", "replace"))
                rest = rest[size + 2:]
            return args, rest
        except ValueError:
            return None, buf
    if b"\n" in buf:
        line, rest = buf.split(b"\n", 1)
        return line.decode("latin-1", "replace").strip().split(), rest
    return None, buf


# ---------------------------------------------------------------------- SSH (paramiko, in threads)
class SSHDecoy:
    def __init__(self, sink, host="0.0.0.0"):
        self.sink, self.host, self.sock, self.active = sink, host, None, 0
        self.lock = threading.Lock()

    def key(self):
        import paramiko
        d = Path(settings.DATA_DIR) / "honeypot"
        d.mkdir(parents=True, exist_ok=True)
        p = d / "ssh_host_rsa_key"
        if not p.exists():
            paramiko.RSAKey.generate(2048).write_private_key_file(str(p))
        return paramiko.RSAKey(filename=str(p))

    def start(self):
        if self.sock:
            return
        self.hostkey = self.key()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((self.host, DECOYS["ssh"]["listen"]))
        s.listen(50)
        self.sock = s
        threading.Thread(target=self._accept, daemon=True, name="hp-ssh").start()

    def stop(self):
        s, self.sock = self.sock, None
        if s:
            with contextlib.suppress(OSError):
                s.close()

    def _accept(self):
        while self.sock:
            try:
                conn, peer = self.sock.accept()
            except OSError:
                return
            with self.lock:
                if self.active >= 30:
                    conn.close()
                    continue
                self.active += 1
            threading.Thread(target=self._one, args=(conn, peer), daemon=True).start()

    def _one(self, conn, peer):
        import paramiko
        port = original_dst(conn, 22)
        v = Visit("ssh", peer, port)
        t = None
        try:
            conn.settimeout(IDLE)
            t = paramiko.Transport(conn)
            t.local_version = "SSH-2.0-OpenSSH_7.4p1 Debian-10+deb9u7"
            t.add_server_key(self.hostkey)
            srv = _Server(v)
            t.start_server(server=srv)
            v.client = (t.remote_version or "")[:200]
            ch = t.accept(30)
            if ch is None:
                return
            srv.ready.wait(10)
            sh = FakeShell(srv.user or "root")
            if srv.exec_cmd is not None:
                out = sh.run(srv.exec_cmd)
                v.note(f"exec: {srv.exec_cmd}\n{out}")
                ch.sendall(out.encode("latin-1", "replace"))
                ch.send_exit_status(0)
            else:
                ch.sendall(b"\r\nBusyBox v1.24.1 (2021-03-02 12:14:09 CST) built-in shell (ash)\r\n\r\n" + sh.prompt.encode())
                buf, started = b"", time.time()
                while not sh.closed and time.time() - started < TOTAL and v.bytes_in < MAX_IN and len(sh.commands) < 300:
                    data = ch.recv(1024)
                    if not data:
                        break
                    v.got(data)
                    for b in data:
                        if b in (13, 10):
                            line = buf.decode("latin-1", "replace")
                            buf = b""
                            out = sh.run(line)
                            v.note(f"$ {line}\n{out}")
                            ch.sendall(b"\r\n" + out.encode("latin-1", "replace") + (b"" if sh.closed else sh.prompt.encode()))
                        elif b in (8, 127):
                            buf = buf[:-1]
                        elif b == 3:
                            buf = b""
                            ch.sendall(b"^C\r\n" + sh.prompt.encode())
                        elif 32 <= b < 127 and len(buf) < 4096:
                            buf += bytes([b])
                            ch.sendall(bytes([b]))
            Honeypot._take_shell(v, sh)
            ch.close()
        except Exception as e:                 # scanners hang up mid-handshake all the time
            log.debug("ssh decoy: %s", e)
        finally:
            with contextlib.suppress(Exception):
                if t:
                    t.close()
            with contextlib.suppress(Exception):
                conn.close()
            with self.lock:
                self.active -= 1
            self.sink(v.as_dict())


def _server_class():
    import paramiko

    class Server(paramiko.ServerInterface):
        def __init__(self, v):
            self.v, self.user, self.exec_cmd = v, "", None
            self.ready = threading.Event()

        def get_allowed_auths(self, username):
            return "password"

        def check_auth_password(self, username, password):
            ok = len(self.v.logins) >= 1 or (username, password) in FACTORY
            self.v.logins.append([username[:64], password[:64], ok])
            self.v.note(f"login: {username} / {password} → {'in' if ok else 'refused'}\n")
            if ok:
                self.user = username if re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", username or "") else "root"
                return paramiko.AUTH_SUCCESSFUL
            return paramiko.AUTH_FAILED

        def check_auth_publickey(self, username, key):
            self.v.note(f"public key offered for {username}: {key.get_name()} {key.get_fingerprint().hex()}\n")
            return paramiko.AUTH_FAILED

        def check_channel_request(self, kind, chanid):
            return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

        def check_channel_pty_request(self, *a):
            return True

        def check_channel_shell_request(self, channel):
            self.ready.set()
            return True

        def check_channel_exec_request(self, channel, command):
            self.exec_cmd = command.decode("latin-1", "replace")[:2000]
            self.ready.set()
            return True

        def check_channel_direct_tcpip_request(self, chanid, origin, destination):
            self.v.note(f"tried to tunnel to {destination[0]}:{destination[1]}\n")
            self.v.requests.append({"method": "TUNNEL", "path": f"{destination[0]}:{destination[1]}", "body": ""})
            return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    return Server


def _Server(v):
    if not hasattr(_Server, "cls"):
        _Server.cls = _server_class()
    return _Server.cls(v)


# ---------------------------------------------------------------------- the daemon
def run(stop=None):
    """Runs until `stop` (an Event) is set: decoys follow the settings, visits are stored by a writer thread."""
    from django.db import close_old_connections

    from ..models import HoneypotSettings
    from . import store
    logging.getLogger("paramiko").setLevel(logging.CRITICAL)
    q = queue.Queue(maxsize=5000)

    def sink(d):
        with contextlib.suppress(queue.Full):
            q.put_nowait(d)

    def writer():
        while True:
            d = q.get()
            if d is None:
                return
            try:
                close_old_connections()
                store.save(d)
            except Exception:
                log.exception("honeypot: visit not stored")

    threading.Thread(target=writer, daemon=True, name="hp-writer").start()
    hp, ssh = Honeypot(sink), SSHDecoy(sink)
    stop = stop or threading.Event()

    def wanted():
        close_old_connections()
        st = HoneypotSettings.get()
        return services(st) if st.enabled else []

    async def main():
        while not stop.is_set():
            try:
                names = await asyncio.to_thread(wanted)          # the ORM is not for the event loop's thread
            except Exception:
                log.exception("honeypot: settings not readable")
                names = list(hp.servers)
            await hp.start(names)
            if "ssh" in names:
                with contextlib.suppress(OSError):
                    ssh.start()
            else:
                ssh.stop()
            for _ in range(30):
                if stop.is_set():
                    break
                await asyncio.sleep(1)
        await hp.start([])
        ssh.stop()

    asyncio.run(main())
    q.put(None)
