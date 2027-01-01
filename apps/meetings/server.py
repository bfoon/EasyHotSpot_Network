"""ehs-scribe: one small service with the ears of the box in it. The website hands it sound over 127.0.0.1, signed, and goes on at once; it
understands piece after piece and writes the lines into the meeting. Sound stays in memory until it is understood, and nowhere else.

  GET  /up                  {"boot", "busy", "behind"}
  POST /hear                X-Ehs: signed note {m, dev, n, at, loud, mine, u, lang, voices, fmt}; body: the sound"""
import hashlib
import hmac
import http.client
import json
import logging
import secrets
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from django.conf import settings
from django.core.cache import cache

from . import ears

log = logging.getLogger("ehs.scribe")
PORT, MOST, REST = 7494, 200 << 20, 600                               # bytes that may wait; seconds without work until the model leaves the memory
PIECE = 2 << 20


def _key():
    return hashlib.sha256(b"meetings.ears:" + settings.SECRET_KEY.encode()).digest()


def sign(note, body):
    n = json.dumps({**note, "_": int(time.time())}, separators=(",", ":"))
    return hmac.new(_key(), n.encode() + b"\n" + hashlib.sha256(body).digest(), hashlib.sha256).hexdigest() + n


def check(head, body):
    if len(head) < 66 or not hmac.compare_digest(hmac.new(_key(), head[64:].encode() + b"\n" + hashlib.sha256(body).digest(), hashlib.sha256).hexdigest(), head[:64]):
        return None
    d = json.loads(head[64:])
    return d if abs(time.time() - d.get("_", 0)) < 60 else None


def _call(method, path, body=None, head=None, wait=3.0):
    c = http.client.HTTPConnection("127.0.0.1", getattr(settings, "SCRIBE_PORT", PORT), timeout=wait)
    try:
        c.request(method, path, body, head or {})
        r = c.getresponse()
        return r.status, json.loads(r.read() or b"{}")
    except (OSError, ValueError, http.client.HTTPException):
        return 0, {}
    finally:
        c.close()


def up():
    return _call("GET", "/up")[1]


def hand(note, body):
    """From the website → (did it take it, what it says)"""
    s, d = _call("POST", "/hear", body, {"X-Ehs": sign(note, body), "Content-Type": "application/octet-stream"}, 10.0)
    return s == 202, d


def waiting(mid):
    return (up().get("behind") or {}).get(str(mid), 0)


class Scribe:
    def __init__(self):
        self.boot, self.q, self.size, self.go = secrets.token_hex(4), deque(), 0, threading.Condition()
        self.engine, self.what, self.voices, self.now, self.used = None, None, {}, None, time.monotonic()

    # ─────────────── from the website
    def put(self, d, body):
        with self.go:
            if self.size + len(body) > MOST:
                return False
            if not any(x[0]["m"] == d["m"] and x[0]["dev"] == d["dev"] and x[0]["n"] == d["n"] for x in self.q):        # sent twice
                self.q.append((d, body))
                self.size += len(body)
                self.go.notify()
            return True

    def state(self):
        with self.go:
            n = {}
            for d, _b in [*self.q, *([(self.now, b"")] if self.now else [])]:
                n[d["m"]] = n.get(d["m"], 0) + 1
            return {"boot": self.boot, "busy": self.now is not None, "behind": n}

    # ─────────────── one after the other
    def load(self):
        s = ears.EarSettings.get()
        what = (s.mode, s.model, s.url, s.name, s.key_enc)
        if self.engine is None or what != self.what:
            self.engine = None
            self.engine = ears.Box(s.model) if s.mode == "box" and ears.has(s.model) else ears.Outside(s) if s.mode == "outside" else None
            self.what = what
        if self.engine is None:
            raise ears.EarError("The ears are switched off.")
        return self.engine

    def understand(self, d, body):
        import numpy as np

        from . import room
        x = ears.unpack(body) if d.get("fmt") == "small" else np.frombuffer(body[:len(body) // 2 * 2], "<i2")
        x = x.astype("float32") / 32768
        if len(x) < ears.RATE // 4:
            return
        top = float(np.abs(x).max())
        if 0 < top < .25:                                              # far from the microphone: closer, but noise stays noise
            x = x * min(.5 / top, 6)
        v = None
        if d.get("voices") and not d.get("mine"):
            v = self.voices.setdefault(d["m"], [ears.Voices(), 0])
            v[1], v = time.monotonic(), v[0]
        for i, (at, dur, who, text) in enumerate(self.load().hear(x, d.get("lang") or "", v)[:15]):
            room.heard(d["m"], text, dev=d["dev"], n=d["n"] * 16 + i, at=d["at"] + at, dur=dur, loud=d.get("loud", 0), voice=who, uid=d.get("u"), mine_=bool(d.get("mine")))

    def one(self):
        """→ was there anything to do?"""
        with self.go:
            if not self.q:
                self.go.wait(20)
            if not self.q:
                self.tidy()
                return False
            d, body = self.q.popleft()
            self.size -= len(body)
            self.now = d
        try:
            for turn in range(4):
                try:
                    self.understand(d, body)
                    cache.delete("meet:ears:bad")
                    break
                except ears.EarError as e:
                    cache.set("meet:ears:bad", str(e), 300)
                    if not getattr(e, "again", False) or turn == 3:
                        log.warning("ears: %s", e)
                        break
                    time.sleep(2 << turn)
                except Exception:                                      # noqa: BLE001 — one piece never stops the rest
                    log.exception("a piece could not be understood")
                    cache.set("meet:ears:bad", "The box could not understand a piece.", 120)
                    break
            cache.set(f"meet:ear:{d['m']}:{d['dev']}", d["n"], 86400)
        finally:
            self.now, self.used = None, time.monotonic()
        return True

    def tidy(self):
        t = time.monotonic()
        if self.engine is not None and t - self.used > REST:
            self.engine = None
            import gc
            gc.collect()
        for k in [k for k, v in self.voices.items() if t - v[1] > 3 * 3600]:
            del self.voices[k]

    def work(self):
        from django.db import close_old_connections
        while True:
            try:
                close_old_connections()
                self.one()
            except Exception:                                          # noqa: BLE001 — the database is away for a moment
                log.exception("scribe")
                time.sleep(2)

    def serve(self, port=PORT):
        me = self

        class Door(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def say(self, status, d):
                b = json.dumps(d).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):                                          # noqa: N802
                self.say(200, me.state()) if self.path == "/up" else self.say(404, {})

            def do_POST(self):                                         # noqa: N802
                n = int(self.headers.get("Content-Length") or 0)
                if self.path != "/hear" or not 0 < n <= PIECE:
                    return self.say(413, {"error": "Too much at once."})
                body = self.rfile.read(n)
                try:
                    d = check(self.headers.get("X-Ehs") or "", body)
                except ValueError:
                    d = None
                if d is None:
                    return self.say(403, {"error": "No."})
                self.say(202, me.state()) if me.put(d, body) else self.say(503, {"error": "Too much is waiting."})
        return ThreadingHTTPServer(("127.0.0.1", port), Door)

    def run(self, port=PORT):
        srv = self.serve(port)
        threading.Thread(target=self.work, daemon=True, name="ears").start()
        log.info("ehs-scribe listens on %s", port)
        srv.serve_forever()
