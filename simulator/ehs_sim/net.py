"""DNS and HTTP/1.1 clients that run on sockets inside a device namespace (asyncio, stdlib only)."""
import asyncio
import random
import re
import socket
import struct
import time
from urllib.parse import urlencode, urljoin, urlsplit


# ---------------------------------------------------------------------- DNS
class DNSResult:
    def __init__(self, rcode, ips, ms):
        self.rcode, self.ips, self.ms = rcode, ips, ms

    @property
    def ok(self):
        return self.rcode == 0 and bool(self.ips)


def _qname(name):
    return b"".join(bytes([len(p)]) + p.encode() for p in name.strip(".").split(".")) + b"\0"


def _skip_name(buf, i):
    while True:
        ln = buf[i]
        if ln == 0:
            return i + 1
        if ln & 0xC0 == 0xC0:
            return i + 2
        i += ln + 1


async def resolve(ns, server, name, qtype=1, timeout=2.0):
    """One A (or other qtype) query over UDP.  rcode -1 = timeout."""
    loop = asyncio.get_running_loop()
    s = ns.socket(socket.AF_INET, socket.SOCK_DGRAM)
    t0 = time.monotonic()
    try:
        qid = random.getrandbits(16)
        q = struct.pack("!HHHHHH", qid, 0x0100, 1, 0, 0, 0) + _qname(name) + struct.pack("!HH", qtype, 1)
        await loop.sock_connect(s, (server, 53))
        await loop.sock_sendall(s, q)
        while True:
            left = timeout - (time.monotonic() - t0)
            if left <= 0:
                return DNSResult(-1, [], timeout * 1000)
            try:
                data = await asyncio.wait_for(loop.sock_recv(s, 4096), left)
            except asyncio.TimeoutError:
                return DNSResult(-1, [], timeout * 1000)
            except OSError:
                return DNSResult(-2, [], (time.monotonic() - t0) * 1000)
            if len(data) < 12 or struct.unpack("!H", data[:2])[0] != qid:
                continue
            flags, qd, an = struct.unpack("!HHH", data[2:8])
            i = 12
            for _ in range(qd):
                i = _skip_name(data, i) + 4
            ips = []
            for _ in range(an):
                i = _skip_name(data, i)
                t, _c, _ttl, ln = struct.unpack("!HHIH", data[i:i + 10])
                i += 10
                if t == 1 and ln == 4:
                    ips.append(socket.inet_ntoa(data[i:i + 4]))
                i += ln
            return DNSResult(flags & 0xF, ips, (time.monotonic() - t0) * 1000)
    finally:
        s.close()


# --------------------------------------------------------------------- HTTP
class HTTPError(Exception):
    def __init__(self, stage, msg):
        super().__init__(f"{stage}: {msg}")
        self.stage = stage


class Response:
    def __init__(self, status, headers, body, url, connect_ms, ttfb_ms, total_ms, nbytes):
        self.status, self.headers, self.body, self.url = status, headers, body, url
        self.connect_ms, self.ttfb_ms, self.total_ms, self.bytes = connect_ms, ttfb_ms, total_ms, nbytes

    @property
    def text(self):
        return self.body.decode("utf-8", "replace") if self.body else ""

    def header(self, name):
        return self.headers.get(name.lower(), "")

    @property
    def location(self):
        loc = self.header("location")
        return urljoin(self.url, loc) if loc else ""


class Browser:
    """One device's web client: cookie jar, user agent, resolver = the DHCP-given DNS server."""

    def __init__(self, ns, user_agent, dns=None, hosts=None, local_ip=None):
        self.ns, self.ua, self.dns = ns, user_agent, dns
        self.hosts = dict(hosts or {})
        self.cookies = {}
        self.local_ip = local_ip
        self.bytes_down = 0

    async def addr(self, host):
        if re.match(r"^\d+\.\d+\.\d+\.\d+$", host):
            return host
        if host in self.hosts:
            return self.hosts[host]
        if not self.dns:
            raise HTTPError("dns", f"no DNS server for {host}")
        r = await resolve(self.ns, self.dns, host)
        if not r.ok:
            raise HTTPError("dns", f"{host} did not resolve (rcode {r.rcode})")
        self.hosts[host] = r.ips[0]
        return r.ips[0]

    async def request(self, method, url, data=None, headers=None, timeout=20.0, keep_body=True,
                      max_body=4 << 20, on_chunk=None):
        u = urlsplit(url)
        tls = u.scheme == "https"
        host, port = u.hostname, u.port or (443 if tls else 80)
        path = (u.path or "/") + (f"?{u.query}" if u.query else "")
        t0 = time.monotonic()
        ipaddr = await self.addr(host)
        loop = asyncio.get_running_loop()
        s = self.ns.socket(socket.AF_INET, socket.SOCK_STREAM)
        writer = None
        try:
            try:
                await asyncio.wait_for(loop.sock_connect(s, (ipaddr, port)), min(timeout, 10))
            except asyncio.TimeoutError:
                raise HTTPError("connect", f"timeout to {ipaddr}:{port}")
            except OSError as e:
                raise HTTPError("connect", f"{ipaddr}:{port} {e.strerror or e}")
            t_conn = time.monotonic()
            if tls:
                import ssl
                try:
                    reader, writer = await asyncio.wait_for(asyncio.open_connection(
                        sock=s, limit=1 << 20, ssl=ssl.create_default_context(), server_hostname=host), 10)
                except (ssl.SSLError, asyncio.TimeoutError) as e:
                    raise HTTPError("tls", str(e)[:80] or "handshake timeout")
            else:
                reader, writer = await asyncio.open_connection(sock=s, limit=1 << 20)
            body = b""
            hdrs = {"Host": host if port in (80, 443) else f"{host}:{port}", "User-Agent": self.ua, "Accept": "*/*",
                    "Accept-Encoding": "identity", "Connection": "close"}
            if self.cookies:
                hdrs["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
            if data is not None:
                body = data if isinstance(data, bytes) else urlencode(data).encode()
                hdrs["Content-Type"] = "application/x-www-form-urlencoded" if not isinstance(data, bytes) \
                    else "application/octet-stream"
                hdrs["Content-Length"] = str(len(body))
            hdrs.update(headers or {})
            req = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items()) + "\r\n"
            writer.write(req.encode() + body)
            await writer.drain()
            try:
                status_line = await asyncio.wait_for(reader.readline(), timeout)
            except asyncio.TimeoutError:
                raise HTTPError("response", "no answer in time")
            t_first = time.monotonic()
            if not status_line:
                raise HTTPError("response", "connection closed with no answer")
            parts = status_line.decode(errors="replace").split(" ", 2)
            try:
                status = int(parts[1])
            except (IndexError, ValueError):
                raise HTTPError("response", f"bad status line {status_line[:60]!r}")
            headers_in = {}
            while True:
                line = await asyncio.wait_for(reader.readline(), timeout)
                if line in (b"\r\n", b"\n", b""):
                    break
                k, _, v = line.decode(errors="replace").partition(":")
                k = k.strip().lower()
                if k == "set-cookie":
                    ck, _, cv = v.strip().split(";", 1)[0].partition("=")
                    self.cookies[ck.strip()] = cv.strip()
                headers_in[k] = v.strip()
            chunks, nbytes = [], 0

            async def take(n=None):
                nonlocal nbytes
                data_ = await asyncio.wait_for(reader.read(65536) if n is None else reader.readexactly(n), timeout)
                nbytes += len(data_)
                if on_chunk:
                    on_chunk(len(data_))
                if keep_body and sum(map(len, chunks)) < max_body:
                    chunks.append(data_)
                return data_

            if method != "HEAD" and status not in (204, 304):
                if headers_in.get("transfer-encoding", "").lower() == "chunked":
                    while True:
                        size = int((await asyncio.wait_for(reader.readline(), timeout)).split(b";")[0] or b"0", 16)
                        if size == 0:
                            await reader.readline()
                            break
                        left = size
                        while left:
                            got = await take(min(left, 65536))
                            left -= len(got)
                        await reader.readline()
                elif "content-length" in headers_in:
                    left = int(headers_in["content-length"])
                    while left > 0:
                        got = await take(min(left, 65536))
                        left -= len(got)
                else:
                    while True:
                        got = await take()
                        if not got:
                            break
            self.bytes_down += nbytes
            t_end = time.monotonic()
            return Response(status, headers_in, b"".join(chunks), url, (t_conn - t0) * 1000,
                            (t_first - t0) * 1000, (t_end - t0) * 1000, nbytes)
        except asyncio.IncompleteReadError:
            raise HTTPError("body", "connection cut mid-transfer")
        except asyncio.TimeoutError:
            raise HTTPError("body", "transfer stalled")
        except (ConnectionError, OSError) as e:
            raise HTTPError("io", str(e) or e.__class__.__name__)
        finally:
            if writer is not None:
                writer.close()
            else:
                s.close()

    async def get(self, url, **kw):
        return await self.request("GET", url, **kw)

    async def post(self, url, data, **kw):
        return await self.request("POST", url, data=data, **kw)


async def tcp_probe(ns, ip, port, timeout=1.5, payload=None):
    """Connect (and optionally send a line).  Returns 'open' | 'closed' | 'filtered'."""
    loop = asyncio.get_running_loop()
    s = ns.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        await asyncio.wait_for(loop.sock_connect(s, (ip, port)), timeout)
        if payload:
            try:
                await loop.sock_sendall(s, payload)
                await asyncio.wait_for(loop.sock_recv(s, 256), 0.5)
            except (asyncio.TimeoutError, OSError):
                pass
        return "open"
    except asyncio.TimeoutError:
        return "filtered"
    except ConnectionRefusedError:
        return "closed"
    except OSError:
        return "filtered"
    finally:
        s.close()


async def udp_send(ns, ip, port, payload):
    loop = asyncio.get_running_loop()
    s = ns.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        await loop.sock_sendto(s, payload, (ip, port))
    except OSError:
        pass
    finally:
        s.close()


CSRF_RE = re.compile(r'name="csrfmiddlewaretoken"\s+value="([^"]+)"')
ERR_RE = re.compile(r'<div class="err"[^>]*>(.*?)</div>', re.S)
PLAN_RE = re.compile(r'href="/portal/buy/([0-9a-f-]{36})/"')
GW_RE = re.compile(r'name="gateway" value="([^"]+)"')


def csrf_of(html):
    m = CSRF_RE.search(html)
    return m.group(1) if m else ""


def error_of(html):
    m = ERR_RE.search(html)
    return re.sub(r"<[^>]+>", " ", m.group(1)).strip()[:160] if m else ""
