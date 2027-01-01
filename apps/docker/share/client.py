"""ehs-share: the box's end of the apps' public address.

It keeps one encrypted line open to TapTap's relay and serves what arrives there: the app itself on 127.0.0.1, or — for
paths under /_ehs/ — the app's API on this website (/gw/<app>/…). Before each request, and every two seconds for those
still running, it asks the database what is public *now*: closing an app, its time running out, or the big switch ends
its connections at once.

One of them can be the whole website of the box ("whole", apps/outside/): people sign in there, so it keeps its cookies,
must come over https, and gives nothing but its door to a browser without a key."""
import asyncio
import hashlib
import ipaddress
import json
import logging
import re
import time
from urllib.parse import quote, unquote

from asgiref.sync import sync_to_async

from . import beside
from .mux import Mux, build, get, parse, pipe, read_head, without

log = logging.getLogger("ehs.share")
API = "/_ehs"
WHOLE = "box"                              # the box's own address (apps/outside/relay.py: NAME)
WEB = ("127.0.0.1", 8000)
DOOR = re.compile(r"^/outside/door/([a-z]+/)?$|^/static/[A-Za-z0-9._/-]+$")      # all that a browser without a key gets
PAGE = re.compile(r"^/ide/site/([A-Za-z0-9_~-]{10,300})/[^\\]*$")   # a project's pages in the editor: shut away, so without cookies
SOCKETS = re.compile(r"^/(talk/ws|cctv/rtc/.*|vm/ws/[a-z0-9-]+)$")


def public_now():
    """{app: {"mode", "port", "status"}} of the apps that may be reached at this moment."""
    from django.db import close_old_connections

    from apps.buddy import relay as paper
    from apps.fleet import relay as road
    from apps.fvouchers import relay as fv
    from apps.outside import relay as whole

    from ..models import DockerSettings, WebApp
    close_old_connections()
    # file vouchers and newspaper links: parts of this website, each under one path (the web apps' big switch is not theirs)
    out = {part.NAME: {"mode": "site", "port": 0, "status": "box", "box": part.ROOT} for part in (fv, paper, road) if part.on()}
    if whole.on():
        out[whole.NAME] = {"mode": "site", "port": whole.PORT, "status": "box", "whole": True, "keys": whole.keys(), "url": whole.address()}
    if DockerSettings.get().access_stopped:
        return out
    return {**{a.name: {"mode": a.shared, "port": a.host_port, "status": a.status}
               for a in WebApp.objects.exclude(share="off") if a.shared != "off"}, **out}


def _touch(name):
    from ..services.access import touch
    touch(name)


def _token():
    from apps.outside.door import token
    return token()


def key_of(headers, keys):
    """(digest, id) of the door key this browser sent, when it opens at this moment."""
    for part in get(headers, "Cookie").split(";"):
        k, _, v = part.strip().partition("=")
        if k == "__Host-ehs_door" and v:
            h = hashlib.sha256(v.encode()).hexdigest()
            row = keys.get(h)
            if row and row[1] > time.time():
                return h, row[0]
    return "", ""


def page_of(path, keys):
    """(digest, id) of the door key a project's page was opened with: its signed address names it. Only while that key opens."""
    from django.core import signing
    m, plain = PAGE.match(path), unquote(path)                      # the web server behind reads %2e%2e as .. too
    if not m or ".." in plain or "//" in plain or "\\" in plain:
        return "", ""
    try:
        said = signing.loads(m[1].replace("~", ":"), salt="ide.site", max_age=24 * 3600)
    except signing.BadSignature:
        return "", ""
    kid = said[1] if isinstance(said, list) and len(said) == 2 else ""
    return next(((h, row[0]) for h, row in keys.items() if kid and row[0] == kid and row[1] > time.time()), ("", ""))


def _answer(status, text, retry=False):
    body = json.dumps({"error": text}).encode()
    return (f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nCache-Control: no-store\r\n"
            + ("Retry-After: 3\r\n" if retry else "") + "Connection: close\r\n\r\n").encode() + body


class Client:
    def __init__(self, look=public_now, web=WEB):
        self.look, self.web = look, web
        self.public, self.live = {}, {}                    # live: {stream: app}
        self.held = {}                                     # {stream: digest of its door key}
        self.touched = {}
        self.looked = 0.0

    async def refresh(self):
        self.looked = time.monotonic()
        self.public = await sync_to_async(self.look, thread_sensitive=True)()
        for s, app in list(self.live.items()):
            key = self.held.get(s)
            if app not in self.public or (key and key not in self.public[app].get("keys", {})):
                await s.close()

    async def watch(self):
        while True:
            await asyncio.sleep(2)
            try:
                await self.refresh()
            except Exception:                              # noqa: BLE001 — not sure what is public: nothing is
                log.exception("what is public")
                self.public = {}

    async def serve(self, s):
        """One request of one visitor."""
        app = str(s.info.get("app") or "")
        p = self.public.get(app)
        if p is None:
            return await self._say(s, "404 Not Found", "Nothing is public here.")
        head, rest = await read_head(s.read)
        method, target, version, headers = parse(head)
        path = target.split("?", 1)[0]
        ip = str(s.info.get("ip") or "")[:45]
        api = path == API or path.startswith(API + "/")
        first, key, framed, page = b"", "", False, False
        box = (self.public.get(WHOLE) or {}).get("url") or ""
        if p.get("whole"):
            if "__Host-ehs_door=" in get(headers, "Cookie") and not key_of(headers, p["keys"])[0]:
                # a key made this second is not in the list yet: look again, twice a second at most whoever asks
                await asyncio.sleep(max(0.0, 0.5 - (time.monotonic() - self.looked)))
                if time.monotonic() - self.looked >= 0.5:
                    await self.refresh()
                p = self.public.get(app) or {**p, "keys": {}}
            why, target, headers, first, key = self._door(p, method, target, path, headers, ip)
            if why:
                await s.write(why)
                await s.end()
                return await asyncio.sleep(0.2)
            addr = ("127.0.0.1", p["port"])
        elif p.get("box"):                                   # both of its addresses lead to the same path of this website
            rest_of = target[len(API):] if api else target
            if not rest_of.startswith("/"):
                rest_of = "/" + rest_of
            if ".." in path or "//" in path or "%" in path or "\\" in path:   # never out of that path
                return await self._say(s, "404 Not Found", "Nothing is here.")
            addr, target = self.web, p["box"] + rest_of
            headers = without(headers, "X-Real-IP", "Cookie", "X-EHS-Wake", "X-EHS-Public", "X-Forwarded-For") + [("X-Real-IP", ip), ("X-EHS-Public", "door" if api else "site")]
        elif api:
            target = f"/gw/{app}" + (target[len(API):] if target[len(API):].startswith("/") else "/" + target[len(API):])
            headers = without(headers, "X-Real-IP", "Cookie", "X-EHS-Wake") + [("X-Real-IP", ip), ("X-EHS-Public", "1")]
            addr = self.web
        elif p["mode"] == "site" and path == beside.SCRIPT and method == "GET":
            return await self._script(s)
        elif p["mode"] != "site":
            return await self._say(s, "404 Not Found", "Only this app's API is public.")
        elif p["status"] in ("sleeping", "starting", "stopped", "failed", "new"):
            addr, target, headers = self.web, f"/docker/wake/{app}/", without(headers, "Cookie", "X-Real-IP") + [("X-EHS-Wake", "1"), ("X-Real-IP", ip)]
        else:
            addr = ("127.0.0.1", p["port"])
            headers = without(headers, "X-Real-IP") + [("X-Real-IP", ip)]
        if p["mode"] == "site" and not (api or p.get("box") or p.get("whole")):
            headers, page, framed = beside.asked(headers, box)
        if time.monotonic() - self.touched.get(app, -99) > 60 and not api and not p.get("box") and not p.get("whole"):
            self.touched[app] = time.monotonic()
            await sync_to_async(_touch, thread_sensitive=True)(app)
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(*addr), 10)
        except (OSError, asyncio.TimeoutError):
            return await self._say(s, "502 Bad Gateway", "The app does not answer at the moment.", retry=True)
        self.live[s] = app
        if key:
            self.held[s] = key
        try:
            writer.write(first + build(method, target, version, headers) + rest)
            await writer.drain()
            await pipe(s, beside.Answer(reader, box, page) if framed and method != "HEAD" else reader, writer, "out")
        finally:
            self.live.pop(s, None)
            self.held.pop(s, None)

    @staticmethod
    def _door(p, method, target, path, headers, ip):
        """The whole website: who may pass. → (an answer instead, target, headers, what goes before them, key)"""
        no = lambda status, text: (_answer(status, text), "", [], b"", "")             # noqa: E731
        if get(headers, "X-Forwarded-Proto") != "https":
            return no("403 Forbidden", "Only over https.")
        try:
            who = ipaddress.ip_address(ip)
        except ValueError:                                 # who asks must be known: it is what wrong tries are counted by
            return no("400 Bad Request", "No address.")
        host, origin = get(headers, "Host").lower(), get(headers, "Origin").lower()
        up = "upgrade" in get(headers, "Connection").lower() and get(headers, "Upgrade").lower() == "websocket"
        if origin and origin != f"https://{host}" and (up or method not in ("GET", "HEAD", "OPTIONS")):
            return no("403 Forbidden", "This came from another website.")
        digest, key = key_of(headers, p["keys"])
        if not key and not up and method in ("GET", "HEAD"):
            digest, key = page_of(path, p["keys"])
        if not key:
            if up or not DOOR.match(path) or ".." in path or "//" in path:
                if method == "GET" and "text/html" in get(headers, "Accept") and not up:
                    at = f"/outside/door/?next={quote(target[:300], safe='')}"
                    return (f"HTTP/1.1 302 Found\r\nLocation: {at}\r\nContent-Length: 0\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n".encode(), "", [], b"", "")
                return no("401 Unauthorized", "This browser has no key of this box.")
        up = up and bool(key) and bool(SOCKETS.match(path))
        cookies = "; ".join(c.strip() for c in get(headers, "Cookie").split(";") if not c.strip().startswith("__Host-ehs_door="))
        headers = without(headers, "X-Real-IP", "Cookie", "X-EHS-Wake", "X-EHS-Public", "X-EHS-Outside", "X-Forwarded-For", "X-Forwarded-Proto",
                          "X-Forwarded-Host", "Connection", *([] if up else ["Upgrade"])) + [
            ("Connection", "Upgrade" if up else "close"), ("X-EHS-Outside", f"{_token()}:{key}"), *([("Cookie", cookies)] if cookies else [])]
        six = who.version == 6
        first = f"PROXY TCP{6 if six else 4} {who.compressed} {'::1' if six else '127.0.0.1'} 40000 {p['port']}\r\n".encode()
        return b"", target, headers, first, digest

    async def _script(self, s):
        """What EasyCode puts into a page it shows (share/beside.py). The same file for everybody; outside a frame it does nothing."""
        body = beside.script()
        await s.write((f"HTTP/1.1 200 OK\r\nContent-Type: application/javascript; charset=utf-8\r\nContent-Length: {len(body)}\r\n"
                       "Cache-Control: no-cache\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n\r\n").encode() + body)
        await s.end()
        await asyncio.sleep(0.2)

    async def _say(self, s, status, text, retry=False):
        await s.write(_answer(status, text, retry))
        await s.end()
        await asyncio.sleep(0.2)

    async def line(self, opened):
        """One line, from its ticket until it ends."""
        reader, writer = await asyncio.wait_for(asyncio.open_connection(opened["host"], int(opened["port"])), 15)
        writer.write(f"EHS1 {opened['ticket']}\n".encode())
        await writer.drain()
        await Mux(reader, writer, bytes.fromhex(opened["key"]), b"box", on_open=self.serve, max_streams=300).run()

    async def forever(self, open_line, note):
        """open_line(): asks TapTap for a ticket (blocking); note(ok, text): for the page."""
        await self.refresh()
        w = asyncio.ensure_future(self.watch())
        wait = 2
        try:
            while True:
                if not self.public:                        # nothing public: no line at all
                    await asyncio.sleep(3)
                    continue
                t0 = time.monotonic()
                try:
                    opened = await sync_to_async(open_line, thread_sensitive=True)()
                    await sync_to_async(note, thread_sensitive=True)(True, "")
                    await self.line(opened)
                    text = "The line to TapTap was cut; it comes back by itself."
                except Exception as e:                     # noqa: BLE001 — said on the page, tried again
                    text = str(e)[:300] or e.__class__.__name__
                await sync_to_async(note, thread_sensitive=True)(False, text)
                wait = 2 if time.monotonic() - t0 > 60 else min(60, wait * 2)
                await asyncio.sleep(wait)
        finally:
            w.cancel()

