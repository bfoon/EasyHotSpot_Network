"""Control API + live dashboard for the lab engine (asyncio, stdlib only)."""
import asyncio
import hmac
import json
import os
from urllib.parse import parse_qs, urlsplit

from . import scenario
from .personas import kinds

HERE = os.path.dirname(__file__)


class Server:
    def __init__(self, engine, token=None):
        self.engine = engine
        self.token = token

    async def start(self, host, port):
        return await asyncio.start_server(self._client, host, port, limit=1 << 20)

    def _authorised(self, headers, query):
        if not self.token:
            return True
        got = headers.get("x-lab-token") or (query.get("token") or [""])[0]
        return hmac.compare_digest(got.encode(), self.token.encode())

    async def _client(self, reader, writer):
        try:
            line = await asyncio.wait_for(reader.readline(), 15)
            if not line:
                return
            method, target, _ = (line.decode(errors="replace").split(" ") + ["", "", ""])[:3]
            headers = {}
            while True:
                h = await asyncio.wait_for(reader.readline(), 15)
                if h in (b"\r\n", b"\n", b""):
                    break
                k, _, v = h.decode(errors="replace").partition(":")
                headers[k.strip().lower()] = v.strip()
            body = b""
            n = int(headers.get("content-length") or 0)
            if 0 < n < 5_000_000:
                body = await reader.readexactly(n)
            u = urlsplit(target)
            q = parse_qs(u.query)
            status, ctype, out = await self._route(method, u.path, q, headers, body)
        except Exception as e:     # never let one bad request kill the server
            status, ctype, out = 500, "application/json", json.dumps({"error": str(e)}).encode()
        try:
            writer.write(f"HTTP/1.1 {status} OK\r\nContent-Type: {ctype}\r\nContent-Length: {len(out)}\r\n"
                         "Cache-Control: no-store\r\nConnection: close\r\n\r\n".encode() + out)
            await writer.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            writer.close()

    @staticmethod
    def _json(obj, status=200):
        return status, "application/json", json.dumps(obj, default=str).encode()

    async def _route(self, method, path, q, headers, body):
        e = self.engine
        path = path.rstrip("/") or "/"
        if path in ("/", "/index.html"):
            with open(os.path.join(HERE, "dashboard.html"), "rb") as f:
                return 200, "text/html; charset=utf-8", f.read()
        if not self._authorised(headers, q):
            return self._json({"error": "lab token required"}, 401)
        if method == "GET":
            if path == "/api/state":
                return self._json(e.state())
            if path == "/api/grid":
                return self._json(e.grid())
            if path.startswith("/api/device/"):
                d = e.device_detail(int(path.rsplit("/", 1)[1]))
                return self._json(d or {"error": "no such device"}, 200 if d else 404)
            if path == "/api/scenarios":
                return self._json({"scenarios": scenario.catalogue(), "personas": kinds()})
            if path == "/api/report":
                if e.last_report and os.path.exists(e.last_report):
                    with open(e.last_report, "rb") as f:
                        return 200, "text/html; charset=utf-8", f.read()
                return self._json({"error": "no report yet"}, 404)
            if path == "/api/health":
                return self._json({"ok": True, "status": e.status})
        if method == "POST":
            try:
                data = json.loads(body or b"{}")
            except ValueError:
                return self._json({"error": "bad JSON"}, 400)
            if path == "/api/start":
                conn = data.get("connect") or {}
                for k in ("api", "token", "iface", "internet", "mode"):
                    if conn.get(k):
                        setattr(e, {"api": "api_base"}.get(k, k), conn[k].rstrip("/") if k == "api" else conn[k])
                if data.get("scenario"):
                    sc = scenario.load(data["scenario"])
                    for k in ("devices", "duration", "ramp", "session", "arrival", "plan", "mix"):
                        if data.get(k):
                            sc[k] = data[k]
                    sc = scenario.normalise({kk: vv for kk, vv in sc.items() if not kk.endswith("_s")})
                else:
                    sc = scenario.normalise(data.get("custom") or {})
                try:
                    e.start(sc)
                except RuntimeError as err:
                    return self._json({"error": str(err)}, 409)
                return self._json({"ok": True, "status": e.status})
            if path == "/api/stop":
                e.stop()
                return self._json({"ok": True})
            if path == "/api/inject":
                try:
                    n = await e.inject(data.get("persona", ""), data.get("n", 1))
                except RuntimeError as err:
                    return self._json({"error": str(err)}, 409)
                return self._json({"ok": True, "added": n})
        return self._json({"error": "not found"}, 404)
