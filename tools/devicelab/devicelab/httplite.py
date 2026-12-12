"""Small HTTP pieces: a threaded server that hands requests to a device, digest / basic authentication like the real
devices ask for, and a client for calling the box."""
import base64
import hashlib
import http.server
import json
import re
import secrets
import socketserver
import urllib.error
import urllib.request

from . import bus


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(device, host, port):
    """Start an HTTP server whose requests go to `device.http(req)`.  Returns the server (port filled in)."""
    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *a):
            pass

        def _go(self):
            n = int(self.headers.get("Content-Length") or 0)
            self.body = self.rfile.read(n) if n else b""
            try:
                device.http(self)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:
                bus.log(device.name, f"HTTP {self.command} {self.path}: {e}", "error")
                try:
                    send(self, 500, str(e))
                except OSError:
                    pass

        do_GET = do_POST = do_PUT = do_DELETE = _go

    srv = Server((host, int(port)), H)
    import threading
    threading.Thread(target=srv.serve_forever, daemon=True, name=f"http-{device.name}").start()
    return srv


def send(h, status, body, ctype="text/plain", headers=None):
    if isinstance(body, (dict, list)):
        body, ctype = json.dumps(body), "application/json"
    if isinstance(body, str):
        body = body.encode()
    h.send_response(status)
    h.send_header("Content-Type", ctype)
    h.send_header("Content-Length", str(len(body)))
    for k, v in (headers or {}).items():
        h.send_header(k, v)
    h.end_headers()
    h.wfile.write(body)


class Auth:
    """Digest (and basic) authentication the way cameras and door controllers do it."""

    def __init__(self, user, password, realm="DS-Lab", digest=True):
        self.user, self.password, self.realm, self.digest = user, password, realm, digest
        self.nonce = secrets.token_hex(16)

    def check(self, h):
        if not self.user:
            return True
        a = h.headers.get("Authorization") or ""
        if a.startswith("Basic ") and not self.digest:
            try:
                u, p = base64.b64decode(a[6:]).decode().split(":", 1)
                return u == self.user and p == self.password
            except Exception:
                return False
        if a.startswith("Digest "):
            f = {m[0]: m[1] or m[2] for m in re.findall(r'(\w+)=(?:"([^"]*)"|([^,\s]*))', a[7:])}
            if f.get("username") != self.user or f.get("nonce") != self.nonce:
                return False
            md5 = lambda s: hashlib.md5(s.encode()).hexdigest()  # noqa: E731
            ha1 = md5(f"{self.user}:{self.realm}:{self.password}")
            ha2 = md5(f"{h.command}:{f.get('uri', '')}")
            if f.get("qop"):
                want = md5(f"{ha1}:{f['nonce']}:{f.get('nc', '')}:{f.get('cnonce', '')}:{f['qop']}:{ha2}")
            else:
                want = md5(f"{ha1}:{f['nonce']}:{ha2}")
            return want == f.get("response")
        return False

    def challenge(self, h):
        hdr = (f'Digest realm="{self.realm}", qop="auth", nonce="{self.nonce}", algorithm=MD5' if self.digest
               else f'Basic realm="{self.realm}"')
        send(h, 401, "Unauthorized", headers={"WWW-Authenticate": hdr})

    def ok(self, h):
        if self.check(h):
            return True
        self.challenge(h)
        return False


def call(url, data=None, method=None, timeout=10, ctype="text/plain"):
    """(status, text) of a request to the box; never raises for HTTP errors."""
    if isinstance(data, (dict, list)):
        data, ctype = json.dumps(data).encode(), "application/json"
    elif isinstance(data, str):
        data = data.encode()
    req = urllib.request.Request(url, data=data, method=method or ("POST" if data is not None else "GET"),
                                 headers={"Content-Type": ctype, "User-Agent": "iClock Proxy/1.09"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
