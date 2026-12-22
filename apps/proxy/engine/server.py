"""The proxy engine: three doors, one brain.

  * port 3129 — web (HTTP) sent here by the firewall from the networks chosen: nothing to set on the devices.
  * port 3130 — secure sites (HTTPS) sent here by the firewall: the site's name is read from the first message
    and the connection is passed through untouched (never decrypted).
  * port 3128 — the office proxy that devices are set to (by hand, or by themselves with WPAD), with an optional
    sign-in.

Every request is checked against the rules (block / limit speed / always allow / never keep), counted per site and
per customer, and served from the box's disk when it can be.  Safety first: it only ever connects to the public
internet (never to the box itself or a private network — the hotspot stays isolated from the office), the office
door only accepts the usual web ports, and copies are only kept when the site name really belongs to the address
the device was going to (nobody can poison the cache with a fake Host header)."""
import asyncio
import base64
import contextlib
import hashlib
import ipaddress
import logging
import os
import weakref
import socket
import struct
import time
from urllib.parse import urlsplit

from ..catalog import DOWNLOADS, download_group, mirror_of
from . import http1, tls
from .cache import SLICE, cache_control, lifetime
from .http1 import BadRequest, Headers
from .limiter import Limiter
from .policy import Policy
from .state import Counts, Who

log = logging.getLogger("ehs.proxy")

SO_ORIGINAL_DST = 80
WEB_PORTS = {80, 81, 591, 8000, 8008, 8080, 8888}
TUNNEL_PORTS = {443, 8443}
STATIC_TYPES = ("image/", "text/css", "font/", "application/javascript", "text/javascript", "video/", "audio/",
                "application/octet-stream", "application/x-font", "application/font", "application/wasm")
VIA = "1.1 easyhotspot"
CHUNK = 65536


def original_dst(writer):
    """Where the device was going before the firewall sent it here (iptables/nft redirect). A connection nobody
    redirected on this box (a MikroTik sent its customer here with dst-nat) answers with the box's own address."""
    sock = writer.get_extra_info("socket")
    try:
        raw = sock.getsockopt(socket.SOL_IP, SO_ORIGINAL_DST, 16)
    except OSError:
        return tuple((writer.get_extra_info("sockname") or ("0.0.0.0", 0))[:2])
    port = struct.unpack("!H", raw[2:4])[0]
    return socket.inet_ntoa(raw[4:8]), port


def local_addresses():
    """Every IPv4 address of this box (the proxy never connects to them)."""
    out = {"127.0.0.1"}
    try:
        import fcntl
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            for _i, name in socket.if_nameindex():
                try:
                    raw = fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", name[:15].encode()))   # SIOCGIFADDR
                    out.add(socket.inet_ntoa(raw[20:24]))
                except OSError:
                    pass
    except (ImportError, OSError):
        pass
    return out


class Engine:
    def __init__(self, conf=None, *, store=None, who=None, counts=None, resolver=None, orig_dst=None,
                 allow_private=False, auth=None):
        self.conf = {}
        self.policy = Policy([])
        self.configure(conf or {})
        self.store = store
        self.who = who or Who()
        self.counts = counts or Counts()
        self.limiter = Limiter()
        self.resolver = resolver
        self.orig_dst = orig_dst or original_dst
        self.allow_private = allow_private
        self.auth = auth
        self.local = local_addresses()
        self.dns = {}
        self.auth_ok = {}
        self.auth_bad = {}
        self.locks = weakref.WeakValueDictionary()
        self.first_slices = weakref.WeakValueDictionary()
        self.active = 0
        self.per_client = {}
        self.servers = []
        self.geo = {}                              # countries customers may not go to now: {cc: {"hs_only"}}
        self.geo_hs = []                           # the hotspot networks (for "hotspot customers only")

    # ------------------------------------------------------------------ setup
    def configure(self, conf, rules=None):
        base = {"cache_on": True, "downloads_on": True, "groups": list(DOWNLOADS), "max_object": 200 << 20,
                "download_days": 90, "block_message": "This site is not available on this network.",
                "login": "none", "max_per_client": 256}
        base.update(conf or {})
        self.conf = base
        if rules is not None:
            self.policy = Policy(rules)

    async def start(self, host="0.0.0.0", explicit=3128, web=3129, tls_port=3130):
        for port, handler in ((explicit, self.on_explicit), (web, self.on_web), (tls_port, self.on_tls)):
            if port is None:
                continue
            srv = await asyncio.start_server(self._guarded(handler), host, port, limit=http1.MAX_HEAD + 1024,
                                             reuse_address=True, backlog=1024)
            self.servers.append(srv)
        return [s.sockets[0].getsockname()[1] for s in self.servers]

    async def close(self):
        for s in self.servers:
            s.close()
            if hasattr(s, "close_clients"):           # Python 3.13: wait_closed() waits for idle keep-alives too
                s.close_clients()
        for s in self.servers:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(s.wait_closed(), 5)
        self.servers = []

    def _guarded(self, handler):
        async def run(reader, writer):
            peer = writer.get_extra_info("peername") or ("?", 0)
            client = peer[0]
            n = self.per_client.get(client, 0)
            if n >= self.conf["max_per_client"]:
                writer.close()
                return
            self.per_client[client] = n + 1
            self.active += 1
            try:
                await handler(reader, writer, client)
            except (ConnectionError, asyncio.TimeoutError, asyncio.IncompleteReadError, BadRequest, OSError):
                pass
            except Exception:                                 # noqa: BLE001 — one bad connection never stops the rest
                log.exception("proxy: connection from %s failed", client)
            finally:
                self.active -= 1
                left = self.per_client.get(client, 1) - 1
                if left > 0:
                    self.per_client[client] = left
                else:
                    self.per_client.pop(client, None)
                with contextlib.suppress(Exception):
                    writer.close()
        return run

    # ------------------------------------------------------------------ safety
    def allowed(self, ip):
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            return False
        if self.allow_private:                     # tests only: their pretend sites live on 127.0.0.1
            return True
        return a.is_global and ip not in self.local

    def geo_refused(self, client, ip):
        """The country of ``ip`` when Shield › Country blocking keeps this customer from going there now, else ''.
        The cache fetches pages for customers, so the firewall never sees those connections: it asks here."""
        if not self.geo:
            return ""
        from apps.analytics import geo
        cc = geo.country(ip)
        rule = self.geo.get(cc)
        if not rule:
            return ""
        if rule.get("hs_only"):
            try:
                a = ipaddress.ip_address(client)
            except ValueError:
                return ""
            if not any(a in n for n in self.geo_hs):
                return ""
        return cc

    def _country_page(self, host, cc):
        from html import escape
        from apps.analytics import geo
        return ("<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
                "<title>Not available</title><style>body{font-family:system-ui,sans-serif;background:#f6f4ee;"
                "color:#1d2a24;display:grid;place-items:center;min-height:100vh;margin:0}.c{background:#fff;"
                "border-radius:16px;padding:2rem 2.2rem;max-width:30rem;box-shadow:0 6px 30px #0001}"
                "h1{font-size:1.25rem;margin:.2rem 0 .6rem}.s{color:#6b746f;font-size:.9rem}</style></head><body>"
                f"<div class='c'><div style='font-size:2rem'>{geo.flag(cc)}</div>"
                f"<h1>{escape(host)} is not available here</h1>"
                f"<p>Sites in {escape(geo.name(cc))} are blocked on this network.</p>"
                "<p class='s'>EasyHotSpot</p></div></body></html>")

    async def resolve(self, host, port):
        now = time.monotonic()
        hit = self.dns.get(host)
        if hit and hit[1] > now:
            return hit[0]
        try:
            ipaddress.ip_address(host)
            ips = [host]
        except ValueError:
            if self.resolver:
                ips = await self.resolver(host)
            else:
                loop = asyncio.get_running_loop()
                try:
                    infos = await asyncio.wait_for(loop.getaddrinfo(host, port, family=socket.AF_INET,
                                                                    type=socket.SOCK_STREAM), 10)
                except (OSError, asyncio.TimeoutError):
                    infos = []
                ips = list(dict.fromkeys(i[4][0] for i in infos))
        if len(self.dns) > 20000:
            self.dns.clear()
        self.dns[host] = (ips, now + 60)
        return ips

    async def host_owns(self, host, ip):
        """Does this site name really point at this address? (else a copy is never kept or served)."""
        return ip in await self.resolve(host, 80)

    # ------------------------------------------------------------------ who
    def ident(self, client):
        return self.who.lookup(client)

    async def signed_in(self, client, h, who):
        """Office proxy sign-in (Proxy-Authorization: Basic).  Returns who, or None to answer 407."""
        if self.conf["login"] == "none":
            return who
        raw = h.get("proxy-authorization")
        if not raw.lower().startswith("basic "):
            return None
        key = hashlib.sha256(f"{client}|{raw}".encode()).hexdigest()
        now = time.monotonic()
        hit = self.auth_ok.get(key)
        if hit and hit[1] > now:
            return {**who, **hit[0]}
        bad = [t for t in self.auth_bad.get(client, []) if t > now - 600]
        if len(bad) >= 20:
            return None
        try:
            user, _, pw = base64.b64decode(raw[6:].strip()).decode("utf-8").partition(":")
        except (ValueError, UnicodeDecodeError):
            user = pw = ""
        got = await self.auth(user, pw, self.conf["login"]) if (self.auth and user) else None
        if not got:
            self.auth_bad[client] = bad + [now]
            return None
        if len(self.auth_ok) > 5000:
            self.auth_ok.clear()
        self.auth_ok[key] = (got, now + 300)
        return {**who, **got}

    # ------------------------------------------------------------------ the three doors
    async def on_explicit(self, reader, writer, client):
        await self.serve_http(reader, writer, client, transparent=False)

    async def on_web(self, reader, writer, client):
        await self.serve_http(reader, writer, client, transparent=True)

    async def on_tls(self, reader, writer, client):
        dst_ip, dst_port = self.orig_dst(writer)
        who = self.ident(client)
        who["dst"] = dst_ip
        raw, name, is_tls = await tls.read_hello(reader)
        t0 = time.monotonic()
        d = self.policy.decide(who, name) if name else self.policy.decide(who, "")
        if d["action"] == "block" and name:
            if is_tls:
                writer.write(tls.ALERT_ACCESS_DENIED)
                with contextlib.suppress(Exception):
                    await writer.drain()
            self.counts.add(who, name, action="block", rule=d["rule"])
            self.counts.log(who, name, "", "tls", "block", d["rule"])
            return
        if not self.allowed(dst_ip):
            self.counts.log(who, name or dst_ip, "", "tls", "guard")
            return
        if self.geo_refused(client, dst_ip):
            if is_tls:
                writer.write(tls.ALERT_ACCESS_DENIED)
                with contextlib.suppress(Exception):
                    await writer.drain()
            self.counts.log(who, name or dst_ip, "", "tls", "country")
            return
        try:
            ur, uw = await asyncio.wait_for(asyncio.open_connection(dst_ip, dst_port), 15)
        except (OSError, asyncio.TimeoutError):
            return
        uw.write(raw)
        bucket = self.limiter.bucket(client, d["rule"]["id"], d["kbps"]) if d["action"] == "limit" else None
        up, down = await self.splice(reader, writer, ur, uw, bucket)
        self.counts.add(who, name or dst_ip, bytes_=up + down + len(raw), action=d["action"], rule=d["rule"])
        self.counts.log(who, name or dst_ip, "", "tls", d["action"], d["rule"], 0, up + down + len(raw),
                        (time.monotonic() - t0) * 1000)

    # ------------------------------------------------------------------ HTTP
    async def serve_http(self, reader, writer, client, transparent):
        who0 = self.ident(client)
        up_conn = None                     # the upstream connection kept between this device's requests
        try:
            while True:
                head = await http1.read_head(reader, timeout=75)
                if head is None:
                    return
                start, h = head
                parts = start.split(" ")
                if len(parts) != 3 or not parts[2].startswith("HTTP/1."):
                    writer.write(http1.simple(400, "Bad Request", b"Bad request\n", close=True))
                    return
                method, target, version = parts[0].upper(), parts[1], parts[2]
                if not transparent and target.split("?")[0] in ("/wpad.dat", "/proxy.pac"):
                    from ..pac import (
                        pac,  # DHCP option 252 points here: works on every network
                    )
                    gw = (writer.get_extra_info("sockname") or ("", 0))[0]
                    body = pac(gw, self.conf.get("port_explicit", 3128), self.conf.get("local_domain", "lan")).encode()
                    writer.write(http1.simple(200, "OK", body, "application/x-ns-proxy-autoconfig"))
                    await writer.drain()
                    continue
                who = dict(who0)
                if not transparent:
                    got = await self.signed_in(client, h, who)
                    if got is None:
                        await self._drain_body(reader, h)
                        writer.write(http1.simple(407, "Proxy Authentication Required", b"Sign in to use the proxy\n",
                                                  extra=[("Proxy-Authenticate", 'Basic realm="EasyHotSpot proxy"')]))
                        await writer.drain()
                        continue
                    who = got
                    if method == "CONNECT":
                        await self.tunnel(reader, writer, who, target)
                        return
                try:
                    host, port, path = self._target(method, target, h, transparent, writer)
                except BadRequest as e:
                    writer.write(http1.simple(400, "Bad Request", f"{e}\n".encode(), close=True))
                    return
                keep, up_conn = await self.one_request(reader, writer, who, method, host, port, path, version, h,
                                                       transparent, up_conn)
                await writer.drain()
                if not keep:
                    return
        finally:
            if up_conn:
                with contextlib.suppress(Exception):
                    up_conn[3].close()

    def came_direct(self, writer):
        """A transparent connection that was not redirected on this box: a MikroTik dst-natted its customer's web
        straight to the cache port (TapTap K: customers behind the router never passed the box, so its update
        cache stayed empty). The site is then the Host header's, looked up like the office proxy does."""
        dst = self.orig_dst(writer)
        me = tuple((writer.get_extra_info("sockname") or ("", 0))[:2])
        return tuple(dst[:2]) == me

    @staticmethod
    def _host_port(h):
        raw = (h.get("host") or "").strip()
        if not raw:
            raise BadRequest("no Host header")
        host, _, port = raw.rpartition(":") if raw.count(":") == 1 else (raw, "", "")
        if port and not port.isdigit():
            raise BadRequest("bad host")
        return host.strip("[]"), int(port) if port else 80

    def _target(self, method, target, h, transparent, writer):
        if target.startswith(("http://", "https://")):
            u = urlsplit(target)
            if u.scheme != "http":
                raise BadRequest("use CONNECT for https")
            host, port = (u.hostname or ""), (u.port or 80)
            path = (u.path or "/") + (f"?{u.query}" if u.query else "")
        elif transparent and target.startswith("/") and self.came_direct(writer):
            host, port = self._host_port(h)
            path = target
        elif transparent and target.startswith("/"):
            dst, port = self.orig_dst(writer)
            host = h.get("host").rsplit(":", 1)[0].strip("[]") or dst
            path = target
        else:
            raise BadRequest("this is a proxy: ask for a full http:// address")
        host = host.lower().rstrip(".")
        if not host or len(host) > 253 or not all(c.isalnum() or c in "-._" for c in host):
            raise BadRequest("bad host")
        return host, port, path

    async def _drain_body(self, reader, h):
        async for _b in http1.body_chunks(reader, http1.framing(h, request=True)):
            pass

    async def one_request(self, reader, writer, who, method, host, port, path, version, h, transparent, up_conn):
        """Answer one request.  Returns (keep the device's connection, upstream connection to keep)."""
        t0 = time.monotonic()
        d = self.policy.decide(who, host)
        req_frame = http1.framing(h, request=True)
        client_keep = "close" not in h.tokens("connection") and version != "HTTP/1.0"
        if d["action"] == "block":
            await self._drain_body(reader, h)
            body = self._block_page(host, d["rule"]).encode()
            writer.write(http1.simple(403, "Forbidden", body, "text/html; charset=utf-8", close=not client_keep))
            self.counts.add(who, host, action="block", rule=d["rule"])
            self.counts.log(who, host, path, "web", "block", d["rule"], 403)
            return client_keep, up_conn
        # where to connect
        if transparent and not self.came_direct(writer):
            dst_ip, dst_port = self.orig_dst(writer)
            ips = [dst_ip]
        else:
            if port not in WEB_PORTS:
                return await self._refuse(reader, writer, h, who, host, path, "That port is not open through the proxy"), up_conn
            ips = [ip for ip in await self.resolve(host, port) if self.allowed(ip)]
            dst_ip, dst_port = (ips[0] if ips else None), port
        if not dst_ip or not self.allowed(dst_ip):
            return await self._refuse(reader, writer, h, who, host, path,
                                      "The proxy only goes to the internet"), up_conn
        cc = self.geo_refused(who.get("ip", ""), dst_ip)
        if cc:
            await self._drain_body(reader, h)
            writer.write(http1.simple(403, "Forbidden", self._country_page(host, cc).encode(),
                                      "text/html; charset=utf-8", close=True))
            self.counts.log(who, host, path, "web", "country", None, 403)
            return False, up_conn
        bucket = self.limiter.bucket(who["ip"], d["rule"]["id"], d["kbps"]) if d["action"] == "limit" else None
        ctx = {"who": who, "host": host, "port": dst_port, "ip": dst_ip, "path": path, "method": method, "h": h,
               "d": d, "bucket": bucket, "t0": t0, "transparent": transparent, "keep": client_keep}
        cacheable_req = (method in ("GET", "HEAD") and req_frame[0] == "none" and d["cache"]
                         and self.store is not None and not h.has("authorization") and not h.has("upgrade"))
        trusted = cacheable_req and (not transparent or await self.host_owns(host, dst_ip))
        group = download_group(host) if (trusted and self.conf["downloads_on"]) else None
        if group and group in self.conf["groups"] and method == "GET":
            done = await self.serve_download(reader, writer, ctx, group)
            if done is not None:
                return done, up_conn
        if trusted and self.conf["cache_on"]:
            done = await self.serve_cached(writer, ctx)
            if done is not None:
                return done, up_conn
        return await self.forward(reader, writer, ctx, up_conn, store=trusted and self.conf["cache_on"])

    async def _refuse(self, reader, writer, h, who, host, path, why):
        await self._drain_body(reader, h)
        writer.write(http1.simple(403, "Forbidden", f"{why}.\n".encode(), close=True))
        self.counts.log(who, host, path, "web", "guard", None, 403)
        return False

    def _block_page(self, host, rule):
        from html import escape
        msg = escape(self.conf.get("block_message") or "")
        why = escape(rule["name"]) if rule else ""
        return ("<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
                "<title>Not available</title><style>body{font-family:system-ui,sans-serif;background:#f6f4ee;"
                "color:#1d2a24;display:grid;place-items:center;min-height:100vh;margin:0}.c{background:#fff;"
                "border-radius:16px;padding:2rem 2.2rem;max-width:30rem;box-shadow:0 6px 30px #0001}"
                "h1{font-size:1.25rem;margin:.2rem 0 .6rem}.s{color:#6b746f;font-size:.9rem}"
                "b{color:#0b6b4b}</style></head><body><div class='c'><div style='font-size:2rem'>&#128737;</div>"
                f"<h1>{escape(host)} is not available here</h1><p>{msg}</p>"
                + (f"<p class='s'>Rule: <b>{why}</b></p>" if why else "")
                + "<p class='s'>EasyHotSpot</p></div></body></html>")

    # ------------------------------------------------------------------ upstream
    async def _open(self, ip, port, up_conn):
        if up_conn and up_conn[0] == (ip, port) and not up_conn[2].at_eof():
            return up_conn, True
        if up_conn:
            with contextlib.suppress(Exception):
                up_conn[3].close()
        r, w = await asyncio.wait_for(asyncio.open_connection(ip, port, limit=http1.MAX_HEAD + 1024), 15)
        return ((ip, port), None, r, w), False

    def _request_head(self, method, path, h, host, port, extra=()):
        hh = h.end_to_end()
        hh.remove("host", "expect")
        upgrade = h.get("upgrade")
        out = Headers([("Host", host if port == 80 else f"{host}:{port}")] + hh.items)
        if upgrade:                                       # websockets over plain http
            out.set("Connection", "Upgrade")
            out.set("Upgrade", upgrade)
        else:
            out.set("Connection", "keep-alive")
        via = h.get("via")
        out.set("Via", f"{via}, {VIA}" if via else VIA)
        for k, v in extra:
            out.set(k, v)
        return f"{method} {path} HTTP/1.1\r\n".encode() + out.bytes() + b"\r\n"

    async def _send_body(self, reader, h, uw):
        frame = http1.framing(h, request=True)
        sent = 0
        if frame[0] == "none":
            return 0
        chunked = frame[0] == "chunked"
        async for b in http1.body_chunks(reader, frame):
            sent += len(b)
            uw.write((f"{len(b):x}\r\n".encode() + b + b"\r\n") if chunked else b)
            await uw.drain()
        if chunked:
            uw.write(b"0\r\n\r\n")
        return sent

    async def _response_head(self, ur):
        while True:
            head = await http1.read_head(ur, timeout=60)
            if head is None:
                raise BadRequest("the site closed the connection")
            start, h = head
            parts = start.split(" ", 2)
            if len(parts) < 2 or not parts[0].startswith("HTTP/1.") or not parts[1].isdigit():
                raise BadRequest("bad response from the site")
            status = int(parts[1])
            if 100 <= status < 200 and status != 101:
                continue
            return status, (parts[2] if len(parts) > 2 else ""), h, parts[0]

    async def forward(self, reader, writer, ctx, up_conn, store=False, extra=(), cached=None):
        """Pass the request to the site and the answer back (keeping a copy when allowed)."""
        who, host, method, h, d = ctx["who"], ctx["host"], ctx["method"], ctx["h"], ctx["d"]
        for attempt in (0, 1):
            conn, reused = await self._open(ctx["ip"], ctx["port"], up_conn)
            _key, _x, ur, uw = conn
            try:
                uw.write(self._request_head(method, ctx["path"], h, host, ctx["port"], extra))
                sent = await self._send_body(reader, h, uw) if attempt == 0 else 0
                await uw.drain()
                status, reason, rh, rver = await self._response_head(ur)
                break
            except (ConnectionError, BadRequest, asyncio.IncompleteReadError):
                with contextlib.suppress(Exception):
                    uw.close()
                up_conn = None
                if not reused or http1.framing(h, request=True)[0] != "none":
                    writer.write(http1.simple(502, "Bad Gateway", b"The site did not answer\n", close=True))
                    self.counts.log(who, host, ctx["path"], "web", "pass", d["rule"], 502)
                    return False, None
        if status == 304 and cached is not None:
            return await self._revalidated(writer, ctx, rh, cached), conn
        if status == 101:
            writer.write(http1.response_head(101, reason, rh))
            await writer.drain()
            a, b = await self.splice(reader, writer, ur, uw, ctx["bucket"])
            self.counts.add(who, host, bytes_=a + b, action=d["action"], rule=d["rule"])
            return False, None
        frame = http1.framing(rh, status, method)
        up_keep = "close" not in rh.tokens("connection") and rver != "HTTP/1.0" and frame[0] != "close"
        out = rh.end_to_end()
        out.set("Via", VIA)
        keep = ctx["keep"]
        if frame[0] == "length":
            out.set("Content-Length", frame[1])
        elif frame[0] in ("chunked", "close"):
            if keep:
                out.set("Transfer-Encoding", "chunked")
        if not keep:
            out.set("Connection", "close")
        # keep a copy?
        writer_c = None
        life = lifetime(rh) if (store and status == 200 and method == "GET") else None
        if life is not None and self._storable(h, rh, frame):
            key = self.store.web_key(host, ctx["port"], ctx["path"], h.get("accept-encoding"))
            stored_h = rh.end_to_end()
            stored_h.remove("set-cookie", "content-length", "age", "via")
            writer_c = self.store.writer(key, status, reason, stored_h.as_list(), life)
        writer.write(http1.response_head(status, reason, out))
        down = 0
        chunk_out = frame[0] in ("chunked", "close") and keep
        try:
            async for b in http1.body_chunks(ur, frame):
                if ctx["bucket"]:
                    await ctx["bucket"].take(len(b))
                down += len(b)
                writer.write((f"{len(b):x}\r\n".encode() + b + b"\r\n") if chunk_out else b)
                if writer_c:
                    writer_c.write(b, self.conf["max_object"])
                await writer.drain()
            if chunk_out:
                writer.write(b"0\r\n\r\n")
            if writer_c and writer_c.commit():
                self.store.trim()
        except Exception:
            if writer_c:
                writer_c.abort()
            raise
        action = "limit" if ctx["bucket"] else ("miss" if writer_c else "pass")
        self.counts.add(who, host, bytes_=down + sent, action=action, rule=d["rule"])
        self.counts.log(who, host, ctx["path"], "web", action, d["rule"], status, down + sent,
                        (time.monotonic() - ctx["t0"]) * 1000)
        if not up_keep:
            with contextlib.suppress(Exception):
                uw.close()
            conn = None
        return keep and (frame[0] != "close" or chunk_out), conn

    def _storable(self, req, rh, frame):
        if rh.has("set-cookie") or rh.has("content-range"):
            return False
        vary = {v.strip().lower() for v in rh.get("vary").split(",") if v.strip()}
        if vary - {"accept-encoding"}:
            return False
        if frame[0] == "length" and frame[1] > self.conf["max_object"]:
            return False
        if req.has("cookie"):                              # personal requests: only things that are plainly static
            cc = cache_control(rh)
            ctype = rh.get("content-type").lower()
            if "public" not in cc and not ctype.startswith(STATIC_TYPES):
                return False
        return True

    # ------------------------------------------------------------------ cached web objects
    async def serve_cached(self, writer, ctx):
        h = ctx["h"]
        key = self.store.web_key(ctx["host"], ctx["port"], ctx["path"], h.get("accept-encoding"))
        m = self.store.get_web(key)
        if not m:
            return None
        age = time.time() - m["stored"]
        reload = "no-cache" in cache_control(h) or "no-cache" in h.get("pragma").lower()
        if age < m["life"] and not reload:
            return await self._send_cached(writer, ctx, m, age)
        hdrs = Headers(m["headers"])
        cond = []
        if hdrs.get("etag"):
            cond.append(("If-None-Match", hdrs.get("etag")))
        if hdrs.get("last-modified"):
            cond.append(("If-Modified-Since", hdrs.get("last-modified")))
        if not cond:
            return None
        ctx["cache_key"] = key
        keep, _conn = await self.forward(None, writer, ctx, None, store=True, extra=cond, cached=m)
        if _conn:
            with contextlib.suppress(Exception):
                _conn[3].close()
        return keep

    async def _revalidated(self, writer, ctx, rh, m):
        life = lifetime(rh)
        m2 = self.store.refresh_web(ctx["cache_key"], rh, life if life is not None else m["life"]) or m
        m2["body"] = m["body"]
        return await self._send_cached(writer, ctx, m2, 0)

    async def _send_cached(self, writer, ctx, m, age):
        h, who, host = ctx["h"], ctx["who"], ctx["host"]
        hdrs = Headers(m["headers"])
        size = os.path.getsize(m["body"])
        etag = hdrs.get("etag")
        inm = h.get("if-none-match")
        if etag and inm and (inm.strip() == "*" or etag in [x.strip() for x in inm.split(",")]):
            out = Headers([(k, v) for k, v in hdrs.items if k.lower() in ("etag", "cache-control", "expires",
                                                                             "last-modified", "date", "vary")])
            out.set("X-Cache", "HIT from EasyHotSpot")
            writer.write(http1.response_head(304, "Not Modified", out))
            self.counts.add(who, host, action="hit", rule=ctx["d"]["rule"])
            self.counts.log(who, host, ctx["path"], "web", "hit", ctx["d"]["rule"], 304)
            return ctx["keep"]
        rng = parse_range(h.get("range"), size) if h.get("range") else None
        out = hdrs.copy()
        out.set("Age", int(max(0, age)))
        out.set("X-Cache", "HIT from EasyHotSpot")
        out.set("Accept-Ranges", "bytes")
        if not ctx["keep"]:
            out.set("Connection", "close")
        if rng == "bad":
            out = Headers([("Content-Range", f"bytes */{size}"), ("Content-Length", "0")])
            writer.write(http1.response_head(416, "Range Not Satisfiable", out))
            return ctx["keep"]
        if rng:
            a, b = rng
            out.set("Content-Range", f"bytes {a}-{b}/{size}")
            out.set("Content-Length", b - a + 1)
            writer.write(http1.response_head(206, "Partial Content", out))
            status = 206
        else:
            a, b = 0, size - 1
            out.set("Content-Length", size)
            writer.write(http1.response_head(m["status"], m.get("reason") or "OK", out))
            status = m["status"]
        n = 0
        if ctx["method"] != "HEAD" and size:
            n = await self._send_file(writer, m["body"], a, b - a + 1, ctx["bucket"])
        self.counts.add(who, host, bytes_=n, cached=n, action="hit", rule=ctx["d"]["rule"])
        self.counts.log(who, host, ctx["path"], "web", "hit", ctx["d"]["rule"], status, n,
                        (time.monotonic() - ctx["t0"]) * 1000)
        return ctx["keep"]

    async def _send_file(self, writer, path, offset, count, bucket):
        """From the disk to the device: zero-copy (sendfile) when no speed limit applies."""
        await writer.drain()
        with open(path, "rb") as f:
            if bucket is None:
                transport = writer.transport
                try:
                    await asyncio.get_running_loop().sendfile(transport, f, offset, count)
                    return count
                except (NotImplementedError, RuntimeError, AttributeError):
                    pass
            f.seek(offset)
            left = count
            while left > 0:
                b = f.read(min(CHUNK, left))
                if not b:
                    break
                if bucket:
                    await bucket.take(len(b))
                writer.write(b)
                await writer.drain()
                left -= len(b)
            return count - left

    # ------------------------------------------------------------------ the update cache (slices)
    def _dl_key(self, group, host, path):
        """One key per file of a download network, whatever node the device was sent to (catalog.MIRRORS)."""
        keep_query = DOWNLOADS[group][3]
        p = path if keep_query else path.split("?", 1)[0]
        origin, _, port = host.lower().partition(":")
        return f"{group}:{mirror_of(group, origin)}:{port}:{p}"

    @staticmethod
    def _dl_key_before(group, host, path):
        """The key before 22 Dec 2026 (only Windows' mirrors folded): files already on the disk, or brought by the
        TapTap CDN from a box not updated yet, are still found under it."""
        p = path if DOWNLOADS[group][3] else path.split("?", 1)[0]
        origin, _, port = host.lower().partition(":")
        if origin.endswith(".dl.delivery.mp.microsoft.com"):
            origin = "dl.delivery.mp.microsoft.com"
        return f"{group}:{origin}:{port}:{p}"

    async def _fetch_range(self, ctx, a, b, extra=()):
        """GET bytes a..b of the file from the site: (status, headers, body) — body read whole (≤ 1 MiB)."""
        r, w = await asyncio.wait_for(asyncio.open_connection(ctx["ip"], ctx["port"], limit=http1.MAX_HEAD + 1024), 15)
        try:
            h = Headers([(k, v) for k, v in ctx["h"].end_to_end().items
                         if k.lower() in ("user-agent", "accept", "accept-language")])
            h.items = [("Host", ctx["host"] if ctx["port"] == 80 else f"{ctx['host']}:{ctx['port']}")] + h.items
            h.set("Range", f"bytes={a}-{b}")
            h.set("Connection", "close")
            h.set("Via", VIA)
            for k, v in extra:
                h.set(k, v)
            w.write(f"GET {ctx['path']} HTTP/1.1\r\n".encode() + h.bytes() + b"\r\n")
            await w.drain()
            status, reason, rh, _v = await self._response_head(r)
            frame = http1.framing(rh, status, "GET")
            if status == 206:
                body = bytearray()
                async for chunk in http1.body_chunks(r, frame):
                    if len(body) + len(chunk) > b - a + 1:
                        raise BadRequest("oversized update range")
                    body.extend(chunk)
                body = bytes(body)
                w.close()
                return status, reason, rh, body, None
            return status, reason, rh, None, (r, w, frame)        # not sliceable: the caller streams it
        except Exception:
            w.close()
            raise

    async def serve_download(self, reader, writer, ctx, group):
        """Serve an update file slice by slice: slices on disk go straight out, missing ones are fetched once
        (one device fetches, the others wait for it) and kept.  None = not a sliceable file (forward instead)."""
        if ctx["h"].has("cookie") or ctx["h"].has("if-range"):
            return None
        hostport = f"{ctx['host']}:{ctx['port']}"
        key = self._dl_key(group, hostport, ctx["path"])
        meta = self.store.dl_meta(key, max_age=self.conf["download_days"] * 86400)
        if not meta:
            old = self._dl_key_before(group, hostport, ctx["path"])
            m = self.store.dl_meta(old, max_age=self.conf["download_days"] * 86400) if old != key else None
            if m:
                key, meta = old, m
        fetched = 0
        if not meta:
            async with self.first_slices.setdefault(key, asyncio.Lock()):
                meta = self.store.dl_meta(key, max_age=self.conf["download_days"] * 86400)
                if not meta:
                    meta, fetched = await self._first_slice(ctx, key)
                    if not meta:
                        return None
        total = meta["total"]
        h = ctx["h"]
        rng = parse_range(h.get("range"), total) if h.get("range") else None
        out = Headers(meta["headers"])
        out.set("Accept-Ranges", "bytes")
        out.set("Via", VIA)
        if not ctx["keep"]:
            out.set("Connection", "close")
        return await self._stream_update(ctx, key, meta, total, rng, out, writer, fetched)

    async def _first_slice(self, ctx, key):
        try:
            status, reason, rh, body, stream = await self._fetch_range(ctx, 0, SLICE - 1)
        except (OSError, asyncio.TimeoutError, BadRequest, asyncio.IncompleteReadError):
            return None, 0
        if stream:
            stream[1].close()
        total = _total(rh.get("content-range")) if status == 206 else None
        if not total or total < 0 or not _valid_slice(rh, body, 0, min(SLICE, total) - 1, total):
            return None, 0
        keep = Headers([(k, v) for k, v in rh.items if k.lower() in
                        ("content-type", "etag", "last-modified", "cache-control", "expires")])
        meta = self.store.dl_start(key, total, keep.as_list(), rh.get("etag"), rh.get("last-modified"),
                                   host=ctx["host"])
        self.store.put_slice(key, 0, body)
        return meta, len(body)

    async def _stream_update(self, ctx, key, meta, total, rng, out, writer, fetched):
        if rng == "bad" or total == 0:
            if total == 0:
                out.set("Content-Length", 0)
                writer.write(http1.response_head(200, "OK", out))
                return ctx["keep"]
            writer.write(http1.response_head(416, "Range Not Satisfiable",
                                             Headers([("Content-Range", f"bytes */{total}"), ("Content-Length", "0")])))
            return ctx["keep"]
        a, b = rng if rng else (0, total - 1)
        out.set("Content-Length", b - a + 1)
        if rng:
            out.set("Content-Range", f"bytes {a}-{b}/{total}")
        writer.write(http1.response_head(206 if rng else 200, "Partial Content" if rng else "OK", out))
        sent = cached = 0
        for n in range(a // SLICE, b // SLICE + 1):
            s0 = n * SLICE
            lo, hi = max(a, s0), min(b, s0 + SLICE - 1)
            path = self.store.slice_path(key, n)
            # a piece the box already has costs no internet: full local speed, whatever speed rule applies
            bucket = None if path else ctx["bucket"]
            if not path:
                lock = self.locks.setdefault((key, n), asyncio.Lock())
                async with lock:
                    path = self.store.slice_path(key, n)
                    if not path:
                        end = min(total - 1, s0 + SLICE - 1)
                        cond = [("If-Range", meta["etag"])] if meta.get("etag") else []
                        status, _r, rh, body, stream = await self._fetch_range(ctx, s0, end, cond)
                        if stream:
                            stream[1].close()
                        if status != 206 or not _valid_slice(rh, body, s0, end, total) \
                                or (meta.get("etag") and rh.get("etag") != meta["etag"]):
                            self.store.drop_dl(key)                       # the file changed on the site
                            raise BadRequest("download changed while being served")
                        self.store.put_slice(key, n, body)
                        fetched += len(body)
                        path = self.store.slice_path(key, n)
            else:
                cached += hi - lo + 1
            if ctx["method"] != "HEAD":
                sent += await self._send_file(writer, path, lo - s0, hi - lo + 1, bucket)
        self.store.trim()
        hit_part = min(cached, sent)
        action = "hit" if hit_part and not fetched else "miss"
        self.counts.add(ctx["who"], ctx["host"], bytes_=sent, cached=hit_part, action=action, rule=ctx["d"]["rule"])
        self.counts.log(ctx["who"], ctx["host"], ctx["path"], "web", action, ctx["d"]["rule"], 206 if rng else 200,
                        sent, (time.monotonic() - ctx["t0"]) * 1000)
        return ctx["keep"]

    # ------------------------------------------------------------------ tunnels
    async def tunnel(self, reader, writer, who, target):
        host, _, port = target.rpartition(":")
        host = host.strip("[]").lower()
        port = int(port) if port.isdigit() else 0
        t0 = time.monotonic()
        if port not in TUNNEL_PORTS or not host:
            writer.write(http1.simple(403, "Forbidden", b"Only secure web sites go through the proxy\n", close=True))
            self.counts.log(who, host, "", "tunnel", "guard", None, 403)
            return
        d = self.policy.decide(who, host)
        if d["action"] == "block":
            writer.write(http1.simple(403, "Forbidden", self._block_page(host, d["rule"]).encode(),
                                      "text/html; charset=utf-8", close=True))
            self.counts.add(who, host, action="block", rule=d["rule"])
            self.counts.log(who, host, "", "tunnel", "block", d["rule"], 403)
            return
        ips = [ip for ip in await self.resolve(host, port) if self.allowed(ip)]
        if not ips:
            writer.write(http1.simple(403, "Forbidden", b"The proxy only goes to the internet\n", close=True))
            self.counts.log(who, host, "", "tunnel", "guard", None, 403)
            return
        cc = self.geo_refused(who.get("ip", ""), ips[0])
        if cc:
            writer.write(http1.simple(403, "Forbidden", self._country_page(host, cc).encode(),
                                      "text/html; charset=utf-8", close=True))
            self.counts.log(who, host, "", "tunnel", "country", None, 403)
            return
        try:
            ur, uw = await asyncio.wait_for(asyncio.open_connection(ips[0], port), 15)
        except (OSError, asyncio.TimeoutError):
            writer.write(http1.simple(502, "Bad Gateway", b"The site did not answer\n", close=True))
            return
        writer.write(b"HTTP/1.1 200 Connection established\r\nVia: " + VIA.encode() + b"\r\n\r\n")
        await writer.drain()
        bucket = self.limiter.bucket(who["ip"], d["rule"]["id"], d["kbps"]) if d["action"] == "limit" else None
        a, b = await self.splice(reader, writer, ur, uw, bucket)
        self.counts.add(who, host, bytes_=a + b, action=d["action"], rule=d["rule"])
        self.counts.log(who, host, "", "tunnel", d["action"], d["rule"], 200, a + b, (time.monotonic() - t0) * 1000)

    async def splice(self, cr, cw, ur, uw, bucket=None, idle=600):
        """Both directions at once until both ends are done; returns (bytes up, bytes down)."""
        counts = [0, 0]

        async def pipe(src, dst, i):
            try:
                while True:
                    b = await asyncio.wait_for(src.read(CHUNK), idle)
                    if not b:
                        break
                    if bucket:
                        await bucket.take(len(b))
                    counts[i] += len(b)
                    dst.write(b)
                    await dst.drain()
            except (ConnectionError, asyncio.TimeoutError, OSError):
                pass
            finally:
                with contextlib.suppress(Exception):
                    if dst.can_write_eof():
                        dst.write_eof()
        try:
            await asyncio.gather(pipe(cr, uw, 0), pipe(ur, cw, 1))
        finally:
            with contextlib.suppress(Exception):
                uw.close()
        return counts[0], counts[1]

    def health(self):
        return {"active": self.active, "clients": len(self.per_client), **self.counts.total,
                "since": self.counts.started}


def parse_range(value, size):
    """One byte range: (first, last), None when absent or not understood, "bad" when outside the file."""
    v = (value or "").strip().lower()
    if not v.startswith("bytes=") or "," in v or size <= 0:
        return None
    a, _, b = v[6:].partition("-")
    try:
        if a == "":
            n = int(b)
            if n <= 0:
                return "bad"
            return max(0, size - n), size - 1
        a = int(a)
        b = int(b) if b else size - 1
    except ValueError:
        return None
    if a >= size or b < a:
        return "bad"
    return a, min(b, size - 1)


def _total(content_range):
    try:
        return int(content_range.rsplit("/", 1)[1])
    except (ValueError, IndexError, AttributeError):
        return None


def _valid_slice(headers, body, start, end, total):
    return (headers.get("content-range").lower() == f"bytes {start}-{end}/{total}"
            and len(body) == end - start + 1 and not headers.has("set-cookie")
            and not ({"private", "no-store", "no-cache"} & cache_control(headers).keys())
            and headers.get("content-encoding").lower() in ("", "identity"))
