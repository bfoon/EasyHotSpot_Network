"""ehs-line: holds the phones' open connections (see line.py). nginx leads /api/v1/pocket/line/ here.

  GET  ears?t=TICKET&bg=0|1     events, one "data: {…}" line each; a dot every 40 seconds keeps the way open
  POST say?t=TICKET             {"room": id, "d": {…}} to the others of a call; {"watch": [ids]} who is here; raw sound with ?room=&n=

A ticket is given by the website to who is signed in, for an hour. A connection ends after half an hour, and the phone opens the next
one with a fresh ticket: who was locked out is out by then."""
import asyncio
import base64
import json
import logging
import time
from urllib.parse import parse_qs, urlsplit

from asgiref.sync import sync_to_async

from apps.docker.share.mux import MuxError, get, parse, read_head

from . import line

log = logging.getLogger("ehs.line")
LIVES, BEAT, QUEUE, EACH, BODY = 1800, 40, 400, 6, 65536


class Ear:
    def __init__(self, uid, hidden, bg):
        self.uid, self.hidden, self.bg = uid, hidden, bg
        self.q = asyncio.Queue(QUEUE)
        self.watch = set()
        self.end = asyncio.Event()

    def give(self, text, light=False):
        """light: sound. Late sound is worth nothing, so it does not wait behind anything."""
        if light and self.q.qsize() > 50:
            return
        try:
            self.q.put_nowait(text)
        except asyncio.QueueFull:                          # this phone does not read: it begins anew and asks what it missed
            self.end.set()


class Line(asyncio.DatagramProtocol):
    def __init__(self, seen=None):
        self.ears = {}                                     # {uid: set of Ear}
        self.rooms = {}                                    # {id: (users, since)}
        self.seen = seen or self._seen
        self.gone = {}

    # ─────────────── from the website
    def datagram_received(self, data, addr):
        d = line.unpack(data)
        if d is None:
            return
        if "room" in d:
            if d["users"] is None:
                self.rooms.pop(d["room"], None)
            else:
                self.rooms[d["room"]] = (set(d["users"]), time.time())
            for k in [k for k, v in self.rooms.items() if time.time() - v[1] > 6 * 3600]:
                del self.rooms[k]
        else:
            self.tell(d.get("to", ()), d.get("ev", {}))

    def tell(self, uids, ev, light=False, but=None):
        text = json.dumps(ev, separators=(",", ":"), ensure_ascii=False)
        for u in uids:
            for e in list(self.ears.get(u, ())):
                if e is not but and not (light and e.bg):
                    e.give(text, light)

    # ─────────────── who is here
    def here(self, uid):
        return any(not e.bg and not e.hidden for e in self.ears.get(uid, ()))

    def _changed(self, uid, was):
        now = self.here(uid)
        if now == was:
            return
        ev = json.dumps({"k": "p", "u": uid, "on": now})
        for s in self.ears.values():
            for e in s:
                if uid in e.watch:
                    e.give(ev)

    @staticmethod
    def _seen(uid):
        from django.db import close_old_connections
        from django.utils import timezone

        from .models import Me
        close_old_connections()
        Me.objects.filter(user=uid).update(seen=timezone.now())

    # ─────────────── one connection
    async def serve(self, r, w):
        try:
            head, rest = await read_head(lambda: r.read(65536))
            method, target, _v, headers = parse(head)
            u = urlsplit(target)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            what = u.path.rsplit("/", 1)[-1]
            if what == "up":
                return await self._say(w, 204, None)
            who = line.whose(q.get("t"))
            if who is None:
                return await self._say(w, 401, {"error": "An old ticket."})
            if method == "GET" and what == "ears":
                return await self._ears(r, w, who, q.get("bg") == "1")
            if method == "POST" and what == "say":
                n = int(get(headers, "Content-Length") or -1)
                if not 0 <= n <= BODY:
                    return await self._say(w, 413, {"error": "Too much at once."})
                while len(rest) < n:
                    b = await asyncio.wait_for(r.read(65536), 20)
                    if not b:
                        return
                    rest += b
                return await self._say(w, 200, self.said(who[0], q, rest[:n], get(headers, "Content-Type")))
            await self._say(w, 404, {"error": "Not here."})
        except (MuxError, ValueError, OSError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            pass
        finally:
            w.close()

    def said(self, uid, q, body, kind):
        if q.get("room"):                                  # sound, or a small picture, of a call
            users = self.rooms.get(q["room"], ((),))[0]
            if uid not in users:
                return {"ok": False}
            ev = {"k": "a", "room": q["room"], "u": uid, "n": int(q.get("n") or 0), "t": "v" if q.get("v") else "s", "d": base64.b64encode(body).decode()}
            self.tell([x for x in users if x != uid], ev, light=True)
            return {"ok": True}
        d = json.loads(body or b"{}")
        if not isinstance(d, dict):
            return {"ok": False}
        if "watch" in d:
            ids = {int(x) for x in list(d["watch"])[:500]}
            for e in self.ears.get(uid, ()):
                if not e.bg:
                    e.watch = ids
            return {"on": [x for x in ids if self.here(x)]}
        users = self.rooms.get(str(d.get("room")), ((),))[0]
        if uid not in users:
            return {"ok": False}
        to = [int(d["to"])] if d.get("to") else users
        self.tell([x for x in to if x != uid and x in users], {"k": "x", "room": d["room"], "u": uid, "d": d.get("d")})
        return {"ok": True}

    async def _ears(self, r, w, who, bg):
        e = Ear(who[0], who[1], bg)
        mine = self.ears.setdefault(e.uid, set())
        same = [x for x in mine if x.bg == bg]
        while len(same) >= EACH:                           # an old phone that never said goodbye
            same.pop(0).end.set()
        was = self.here(e.uid)
        mine.add(e)
        self._changed(e.uid, was)
        w.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-store\r\nX-Accel-Buffering: no\r\nConnection: close\r\n\r\ndata: {\"k\":\"hi\"}\n\n")
        left = asyncio.ensure_future(r.read(1))            # it says nothing more: an answer here means it hung up
        end, till = asyncio.ensure_future(e.end.wait()), time.monotonic() + LIVES
        try:
            await w.drain()
            while time.monotonic() < till:
                nxt = asyncio.ensure_future(e.q.get())
                done, _ = await asyncio.wait({nxt, left, end}, timeout=BEAT, return_when=asyncio.FIRST_COMPLETED)
                if nxt not in done:
                    nxt.cancel()
                    if done:
                        break
                    w.write(b": .\n\n")
                else:
                    w.write(b"data: " + nxt.result().encode() + b"\n\n")
                await asyncio.wait_for(w.drain(), 30)
        finally:
            left.cancel()
            end.cancel()
            was = self.here(e.uid)
            mine.discard(e)
            if not mine:
                self.ears.pop(e.uid, None)
            self._changed(e.uid, was)
            if not bg:
                try:
                    await sync_to_async(self.seen, thread_sensitive=True)(e.uid)
                except Exception:                          # noqa: BLE001 — the line goes on
                    log.exception("seen")

    @staticmethod
    async def _say(w, status, d):
        b = b"" if d is None else json.dumps(d).encode()
        w.write(f"HTTP/1.1 {status} OK\r\nContent-Type: application/json\r\nCache-Control: no-store\r\nContent-Length: {len(b)}\r\nConnection: close\r\n\r\n".encode() + b)
        await w.drain()

    async def start(self, port=line.PORT):
        loop = asyncio.get_running_loop()
        srv = await asyncio.start_server(self.serve, "127.0.0.1", port)
        port = srv.sockets[0].getsockname()[1]
        self.udp, _ = await loop.create_datagram_endpoint(lambda: self, local_addr=("127.0.0.1", port))
        return srv, port

    async def run(self, port=line.PORT):
        srv, port = await self.start(port)
        log.info("ehs-line listens on %s", port)
        async with srv:
            await srv.serve_forever()
