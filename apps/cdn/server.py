"""The CDN's own small web server (systemd ehs-cdn, apps/cdn/service.py).

* **Other boxes** — on the CDN port (7480), open to the internet: ``GET /cdn/p/<oid>/<n>`` gives an encrypted piece as
  it is on the disk (never decrypted here), only with a ticket TapTap signed for this box (X-CDN-Ticket), within the
  owner's speed limit, and not while the box's own customers need the line (503: the other box takes its next
  source). ``POST /cdn/r`` takes the receipt the other box signed; ``GET /cdn/ping`` lets TapTap check the port.
* **Its own customers** — on 127.0.0.1:7481, behind the box's web server (nginx ``/cdn/o/``): ``GET /cdn/o/<oid>/<name>``
  decrypted on the fly, with byte ranges (resume, video seeking). A ticket (``?t=``) says TapTap sent the customer
  here — those downloads are what the box is paid for; partner content is served only with one. A file the box does
  not have yet is fetched while the customer downloads (from the best source TapTap names) and kept."""
import json
import logging
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from django.db import close_old_connections
from django.db.models import F
from django.utils import timezone

from . import core as K
from . import crypto as C
from .models import CdnObject, CdnReceipt, CdnServed

log = logging.getLogger("ehs.cdn")
PIECE = re.compile(r"^/cdn/p/([0-9a-f]{64})/(\d{1,7})$")
OBJECT = re.compile(r"^/cdn/o/([0-9a-f]{64})(?:/[^/]*)?$")
RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
INLINE = ("video/", "audio/", "image/", "text/", "application/pdf")
BUSY = 80                                           # % of the line the customers use: no other box is served
_busy = {"at": 0.0, "v": 0}


def busy_now():
    if time.monotonic() - _busy["at"] > 30:
        try:
            _busy["v"], _busy["at"] = K.busy_percent(), time.monotonic()
        except Exception:                           # noqa: BLE001
            pass
    return _busy["v"]


class Handler(BaseHTTPRequestHandler):
    server_version = "EasyHotSpot-CDN/1"
    protocol_version = "HTTP/1.1"
    peer = True

    def log_message(self, fmt, *a):
        log.debug("cdn %s " + fmt, self.client_address[0], *a)

    def _send(self, code, body=b"", ctype="application/json", headers=()):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def handle_one_request(self):
        try:
            super().handle_one_request()
        finally:
            close_old_connections()

    def do_GET(self):
        path = urlsplit(self.path).path
        s = K.CdnSettings.get()
        if self.server.peer:
            if path == "/cdn/ping":
                return self._send(200, {"ok": True, "aid": K.my_aid(), "on": s.enabled})
            m = PIECE.match(path)
            if not m:
                return self._send(404, {"error": "no such thing"})
            return self.piece(s, m.group(1), int(m.group(2)))
        m = OBJECT.match(path)
        if not m:
            return self._send(404, {"error": "no such file"})
        return self.object(s, m.group(1))

    do_HEAD = do_GET

    def do_POST(self):
        if not self.server.peer or urlsplit(self.path).path != "/cdn/r":
            return self._send(404, {"error": "no such thing"})
        n = min(int(self.headers.get("Content-Length") or 0), 8192)
        tok = self.rfile.read(n).decode(errors="replace").strip()
        try:
            claims = json.loads(C.unb64(tok.split(".", 1)[0]))
        except (ValueError, IndexError):
            return self._send(400, {"error": "not a receipt"})
        if claims.get("k") != "rcpt" or claims.get("f") != K.my_aid():
            return self._send(400, {"error": "not a receipt for this box"})
        tid = str(claims.get("i") or "")[:24]
        if not CdnReceipt.objects.filter(tid=tid, given=True).exists():
            CdnReceipt.objects.create(token=tok[:4000], tid=tid, given=True)
        return self._send(200, {"ok": True})

    # ── box to box ──
    def piece(self, s, oid, i):
        if not (s.enabled and s.serve_peers):
            return self._send(403, {"error": "this box does not fill other boxes"})
        tok = self.headers.get("X-CDN-Ticket") or (parse_qs(urlsplit(self.path).query).get("t") or [""])[0]
        claims = C.verify(s.taptap_key, tok) if s.taptap_key else None
        if (not claims or claims.get("k") != "fill" or claims.get("o") != oid or claims.get("f") != K.my_aid()
                or int(claims.get("x") or 0) < time.time()):
            return self._send(403, {"error": "no ticket from TapTap for this"})
        if busy_now() >= BUSY:              # the owner's customers come first, whatever the fill hours say
            return self._send(503, {"error": "busy with its own customers"}, headers=[("Retry-After", "600")])
        o = CdnObject.objects.filter(oid=oid, state__in=("ready", "filling")).first()
        data = K.pool(s).get(oid, i) if o else None
        if data is None:
            return self._send(404, {"error": "not here"})
        K.SERVING["n"] += 1
        try:
            self.server.bucket.take(len(data))
            self._send(200, data, "application/octet-stream")
        finally:
            K.SERVING["n"] -= 1
        CdnObject.objects.filter(pk=o.pk).update(peer_bytes=F("peer_bytes") + len(data))

    # ── customers ──
    def object(self, s, oid):
        q = parse_qs(urlsplit(self.path).query)
        tok = (q.get("t") or [""])[0]
        claims = C.verify(s.taptap_key, tok) if (tok and s.taptap_key) else None
        if claims and (claims.get("k") != "serve" or claims.get("o") != oid or claims.get("f") != K.my_aid()
                       or int(claims.get("x") or 0) < time.time()):
            claims = None
        o = CdnObject.objects.filter(oid=oid).exclude(state="dropped").first()
        if o is None or o.state != "ready":
            if not s.enabled:
                return self._send(404, {"error": "no such file"})
            try:
                o = o if (o and o.sources) else K.sources_now(s, oid)
            except K.CdnError as e:
                return self._send(502 if "reached" in str(e) else 404, {"error": str(e)})
        if o.kind == "partner" and claims is None:
            return self._send(403, {"error": "open it from its link"})
        key = K.key(oid)
        if key is None:
            return self._send(503, {"error": "the box is waiting for TapTap"}, headers=[("Retry-After", "60")])
        size, salt = o.size, o.manifest.get("salt")
        start, end, code = 0, size - 1, 200
        m = RANGE.match(self.headers.get("Range") or "")
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start, end = int(m.group(1)), min(int(m.group(2)) if m.group(2) else size - 1, size - 1)
            else:
                start, end = max(0, size - int(m.group(2))), size - 1
            if start >= size or start > end:
                return self._send(416, b"", headers=[("Content-Range", f"bytes */{size}")])
            code = 206
        ctype = o.manifest.get("type") or "application/octet-stream"
        disp = "inline" if ctype.startswith(INLINE) else "attachment"
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Disposition", f'{disp}; filename="{o.name}"')
        self.send_header("Cache-Control", "private, max-age=86400")
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        store = K.pool(s)
        sent = 0
        try:
            for i in range(start // o.chunk, end // o.chunk + 1):
                data = store.get(oid, i)
                if data is None:
                    data = self.pull(s, o, i, key, salt, store)
                plain = C.unseal(key, salt, i, data or b"")
                if plain is None:
                    log.warning("cdn: piece %s of %s does not open — dropped", i, o.name)
                    store.drop(oid)
                    CdnObject.objects.filter(pk=o.pk).update(state="bad", have=0)
                    break
                a = max(start - i * o.chunk, 0)
                b = min(end - i * o.chunk, len(plain) - 1)
                chunk = plain[a:b + 1]
                self.wfile.write(chunk)
                sent += len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            CdnObject.objects.filter(pk=o.pk).update(hits=F("hits") + (1 if start == 0 else 0),
                                                     served_bytes=F("served_bytes") + sent, last_used=timezone.now())
            if claims and sent:
                tid = str(claims.get("i") or "")[:24]
                row, _ = CdnServed.objects.get_or_create(tid=tid, defaults={"oid": oid})
                CdnServed.objects.filter(pk=row.pk).update(bytes=F("bytes") + sent)
        if o.state != "ready" and store.count(oid) == o.pieces:
            from .fill import finish
            finish(o, store)

    def pull(self, s, o, i, key, salt, store):
        """A piece the box doesn't have, while a customer waits: from the first source that gives it right."""
        from .fill import Source, piece_from
        for d in o.sources or []:
            src = Source(d)
            try:
                data = piece_from(src, o, i, key, salt)
            except (ValueError, OSError):
                continue
            try:
                if hasattr(store, "place") and not o.disk_id and store.place(o) is None:
                    return data                # no disk has room: the customer gets it, the box doesn't keep it
                store.put(o.oid, i, data)
            except OSError:
                return data
            if o.state not in ("filling", "ready"):
                CdnObject.objects.filter(pk=o.pk).update(state="filling")
            return data
        return None


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, peer, mbps=None):
        from .fill import Bucket
        self.peer = peer
        self.bucket = Bucket(mbps or 1000)
        super().__init__(addr, Handler)


def start(host, port, peer, mbps=None):
    srv = Server((host, port), peer, mbps)
    threading.Thread(target=srv.serve_forever, daemon=True, name=f"cdn-{'peer' if peer else 'local'}").start()
    return srv
