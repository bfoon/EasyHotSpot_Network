"""
The lab's fake internet.  Answers HTTP for every 198.18.x.y "website", OS connectivity checks,
downloads of any size, and accepts the connections malware drills make (SMTP, SMB, Telnet,
mining pool …) so they look real on the wire.  Counts what it served per client, which is how the
lab checks EasyHotSpot's byte accounting.

Run standalone on a machine on the WAN side with `ehs-sim sink`, or let the built-in lab run it
inside its own namespace.
"""
import asyncio
import collections
import socket

ZERO = b"\0" * 65536
PROBE_BODIES = {
    "/hotspot-detect.html": (200, b"<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>", "text/html"),
    "/library/test/success.html": (200, b"<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>", "text/html"),
    "/connecttest.txt": (200, b"Microsoft Connect Test", "text/plain"),
    "/ncsi.txt": (200, b"Microsoft NCSI", "text/plain"),
}
PAGE = (b"<!doctype html><html><head><title>Lab news</title></head><body>"
        + b"<p>EasyHotSpot lab page. " * 40 + b"</body></html>")
TCP_PORTS = {25: b"220 mail.lab ESMTP\r\n", 23: b"login: ", 2323: b"login: ", 445: b"", 3333: b"", 3389: b"",
             5900: b"RFB 003.008\n", 6667: b":irc.lab NOTICE * :hello\r\n"}


class Stats:
    def __init__(self):
        self.by_ip = collections.Counter()
        self.requests = 0
        self.conns = collections.Counter()

    def snapshot(self):
        return {"requests": self.requests, "bytes": sum(self.by_ip.values()), "clients": len(self.by_ip),
                "tcp": dict(self.conns)}


def _qs(path):
    q = {}
    if "?" in path:
        for kv in path.split("?", 1)[1].split("&"):
            k, _, v = kv.partition("=")
            q[k] = v
    return q


async def _http(reader, writer, stats):
    peer = (writer.get_extra_info("peername") or ("?",))[0]
    try:
        while True:
            line = await asyncio.wait_for(reader.readline(), 30)
            if not line:
                return
            method, path = (line.decode(errors="replace").split(" ") + ["", ""])[:2]
            length = 0
            while True:
                h = await asyncio.wait_for(reader.readline(), 30)
                if h in (b"\r\n", b"\n", b""):
                    break
                k, _, v = h.decode(errors="replace").partition(":")
                if k.strip().lower() == "content-length":
                    length = int(v.strip() or 0)
            while length > 0:
                chunk = await reader.read(min(length, 65536))
                if not chunk:
                    break
                length -= len(chunk)
            stats.requests += 1
            base = path.split("?", 1)[0]
            q = _qs(path)
            ctype, status, body, n = "application/octet-stream", 200, b"", 0
            if base == "/generate_204" or base == "/gen_204":
                status = 204
            elif base in PROBE_BODIES:
                status, body, ctype = PROBE_BODIES[base]
            elif base == "/bytes":
                n = max(0, min(int(q.get("n", "1000") or 1000), 2_000_000_000))
            elif base == "/page":
                kb = max(1, min(int(q.get("kb", "100") or 100), 20_000))
                body, ctype = PAGE, "text/html"
                n = kb * 1024 - len(PAGE)
            elif base.startswith("/c2/"):
                body, ctype = b'{"task":"sleep","interval":30}', "application/json"
            elif base.endswith((".sh", ".elf", ".arm7", ".mips", ".x86")):
                body, ctype = b"#!/bin/sh\necho 'EasyHotSpot lab drill - not malware'\n", "text/plain"
            elif base == "/upload":
                body, ctype = b'{"ok":true}', "application/json"
            else:
                body, ctype = PAGE, "text/html"
            total = len(body) + max(0, n)
            head = (f"HTTP/1.1 {status} {'No Content' if status == 204 else 'OK'}\r\n"
                    f"Content-Type: {ctype}\r\nContent-Length: {0 if status == 204 else total}\r\n"
                    "Cache-Control: no-store\r\nServer: ehs-lab-sink\r\n\r\n").encode()
            writer.write(head)
            if status != 204:
                writer.write(body)
                left = max(0, n)
                while left > 0:
                    k = min(left, len(ZERO))
                    writer.write(ZERO[:k])
                    left -= k
                    await writer.drain()
                stats.by_ip[peer] += total
            await writer.drain()
    except (asyncio.TimeoutError, ConnectionError, OSError, ValueError):
        pass
    finally:
        writer.close()


async def _tcp(reader, writer, stats, port):
    stats.conns[port] += 1
    try:
        if TCP_PORTS.get(port):
            writer.write(TCP_PORTS[port])
            await writer.drain()
        await asyncio.wait_for(reader.read(1024), 5)
    except (asyncio.TimeoutError, ConnectionError, OSError):
        pass
    finally:
        writer.close()


def _listen(ns, port):
    s = ns.socket(socket.AF_INET, socket.SOCK_STREAM) if ns else socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.setsockopt(socket.SOL_IP, 19, 1)   # IP_FREEBIND
    except OSError:
        pass
    s.bind(("0.0.0.0", port))
    s.listen(4096)
    s.setblocking(False)
    return s


async def start(ns=None, http_ports=(80, 8080), tcp_ports=tuple(TCP_PORTS), stats=None):
    """Start the sink.  Returns (servers, stats).  Ports already in use are skipped."""
    stats = stats or Stats()
    servers = []
    for p in http_ports:
        try:
            servers.append(await asyncio.start_server(lambda r, w: _http(r, w, stats), sock=_listen(ns, p),
                                                      limit=1 << 16))
        except OSError:
            pass
    for p in tcp_ports:
        try:
            servers.append(await asyncio.start_server(lambda r, w, p=p: _tcp(r, w, stats, p), sock=_listen(ns, p)))
        except OSError:
            pass
    return servers, stats


async def serve_forever(port=80):
    servers, stats = await start(None, http_ports=(port,))
    print(f"EasyHotSpot lab sink listening: HTTP :{port}, TCP {', '.join(map(str, TCP_PORTS))}")
    while True:
        await asyncio.sleep(10)
        s = stats.snapshot()
        print(f"requests {s['requests']}  bytes {s['bytes'] / 1e6:.1f} MB  clients {s['clients']}", flush=True)

