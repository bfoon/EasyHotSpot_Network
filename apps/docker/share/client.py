"""ehs-share: the box's end of the apps' public address.

It keeps one encrypted line open to TapTap's relay and serves what arrives there: the app itself on 127.0.0.1, or — for
paths under /_ehs/ — the app's API on this website (/gw/<app>/…). Before each request, and every two seconds for those
still running, it asks the database what is public *now*: closing an app, its time running out, or the big switch ends
its connections at once."""
import asyncio
import json
import logging
import time

from asgiref.sync import sync_to_async

from .mux import Mux, build, parse, pipe, read_head, without

log = logging.getLogger("ehs.share")
API = "/_ehs"
WEB = ("127.0.0.1", 8000)


def public_now():
    """{app: {"mode", "port", "status"}} of the apps that may be reached at this moment."""
    from django.db import close_old_connections

    from apps.buddy import relay as paper
    from apps.fvouchers import relay as fv

    from ..models import DockerSettings, WebApp
    close_old_connections()
    # file vouchers and newspaper links: parts of this website, each under one path (the web apps' big switch is not theirs)
    out = {part.NAME: {"mode": "site", "port": 0, "status": "box", "box": part.ROOT} for part in (fv, paper) if part.on()}
    if DockerSettings.get().access_stopped:
        return out
    return {**{a.name: {"mode": a.shared, "port": a.host_port, "status": a.status}
               for a in WebApp.objects.exclude(share="off") if a.shared != "off"}, **out}


def _touch(name):
    from ..services.access import touch
    touch(name)


def _answer(status, text, retry=False):
    body = json.dumps({"error": text}).encode()
    return (f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nCache-Control: no-store\r\n"
            + ("Retry-After: 3\r\n" if retry else "") + "Connection: close\r\n\r\n").encode() + body


class Client:
    def __init__(self, look=public_now, web=WEB):
        self.look, self.web = look, web
        self.public, self.live = {}, {}                    # live: {stream: app}
        self.touched = {}

    async def refresh(self):
        self.public = await sync_to_async(self.look, thread_sensitive=True)()
        for s, app in list(self.live.items()):
            if app not in self.public:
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
        if p.get("box"):                                   # both of its addresses lead to the same path of this website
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
        elif p["mode"] != "site":
            return await self._say(s, "404 Not Found", "Only this app's API is public.")
        elif p["status"] in ("sleeping", "starting", "stopped", "failed", "new"):
            addr, target, headers = self.web, f"/docker/wake/{app}/", without(headers, "Cookie", "X-Real-IP") + [("X-EHS-Wake", "1"), ("X-Real-IP", ip)]
        else:
            addr = ("127.0.0.1", p["port"])
            headers = without(headers, "X-Real-IP") + [("X-Real-IP", ip)]
        if time.monotonic() - self.touched.get(app, -99) > 60 and not api and not p.get("box"):
            self.touched[app] = time.monotonic()
            await sync_to_async(_touch, thread_sensitive=True)(app)
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(*addr), 10)
        except (OSError, asyncio.TimeoutError):
            return await self._say(s, "502 Bad Gateway", "The app does not answer at the moment.", retry=True)
        self.live[s] = app
        try:
            writer.write(build(method, target, version, headers) + rest)
            await writer.drain()
            await pipe(s, reader, writer, "out")
        finally:
            self.live.pop(s, None)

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

