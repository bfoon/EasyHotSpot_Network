"""Just enough HTTP/1.1 for a proxy: heads, framing (length / chunked / until close), hop-by-hop headers."""
import asyncio

MAX_HEAD = 65536
MAX_HEADERS = 120
HOP = {"connection", "keep-alive", "proxy-connection", "proxy-authenticate", "proxy-authorization", "te",
       "trailer", "transfer-encoding", "upgrade"}


class BadRequest(Exception):
    pass


class Headers:
    def __init__(self, items=None):
        self.items = list(items or [])

    def get(self, name, default=""):
        n = name.lower()
        for k, v in self.items:
            if k.lower() == n:
                return v
        return default

    def all(self, name):
        n = name.lower()
        return [v for k, v in self.items if k.lower() == n]

    def has(self, name):
        n = name.lower()
        return any(k.lower() == n for k, _ in self.items)

    def remove(self, *names):
        ns = {n.lower() for n in names}
        self.items = [(k, v) for k, v in self.items if k.lower() not in ns]

    def set(self, name, value):
        self.remove(name)
        self.items.append((name, str(value)))

    def copy(self):
        return Headers(self.items)

    def end_to_end(self):
        """Without hop-by-hop headers (and those the Connection header names)."""
        named = {x.strip().lower() for v in self.all("connection") for x in v.split(",")}
        return Headers([(k, v) for k, v in self.items if k.lower() not in HOP and k.lower() not in named])

    def tokens(self, name):
        return {x.strip().lower() for v in self.all(name) for x in v.split(",") if x.strip()}

    def bytes(self):
        return b"".join(f"{k}: {v}\r\n".encode("latin-1", "replace") for k, v in self.items)

    def as_list(self):
        return [[k, v] for k, v in self.items]


async def read_head(reader, timeout=60):
    """(start line, Headers) or None at a clean end of the connection."""
    try:
        raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout)
    except asyncio.IncompleteReadError as e:
        if not e.partial.strip():
            return None
        raise BadRequest("connection closed in the middle of a head") from None
    except asyncio.LimitOverrunError:
        raise BadRequest("head too large") from None
    if len(raw) > MAX_HEAD:
        raise BadRequest("head too large")
    lines = raw.decode("latin-1").split("\r\n")
    while lines and not lines[0]:                      # tolerate stray CRLFs between messages
        lines.pop(0)
    if not lines:
        return None
    start, items = lines[0], []
    for line in lines[1:]:
        if not line:
            continue
        if line[0] in " \t" and items:                 # obsolete folding
            items[-1] = (items[-1][0], items[-1][1] + " " + line.strip())
            continue
        k, sep, v = line.partition(":")
        if not sep or not k or k != k.strip() or " " in k:
            raise BadRequest(f"bad header line: {line[:60]!r}")
        items.append((k, v.strip()))
        if len(items) > MAX_HEADERS:
            raise BadRequest("too many headers")
    return start, Headers(items)


def framing(headers, status=None, method=None, request=False):
    """How the body is delimited: ("none",), ("length", n), ("chunked",) or ("close",)."""
    if request:
        if "chunked" in headers.tokens("transfer-encoding"):
            return ("chunked",)
        cl = headers.get("content-length")
        if cl:
            return ("length", _length(cl))
        return ("none",)
    if method == "HEAD" or status in (204, 304) or (status is not None and 100 <= status < 200):
        return ("none",)
    if "chunked" in headers.tokens("transfer-encoding"):
        return ("chunked",)
    cl = headers.get("content-length")
    if cl:
        return ("length", _length(cl))
    return ("close",)


def _length(v):
    vals = {x.strip() for x in v.split(",")}
    if len(vals) != 1 or not next(iter(vals)).isdigit():
        raise BadRequest("bad Content-Length")
    return int(next(iter(vals)))


async def body_chunks(reader, frame, size=65536, timeout=120):
    """The body as decoded pieces (chunked encoding removed), for a body we pass on or keep."""
    kind = frame[0]
    if kind == "none":
        return
    if kind == "length":
        left = frame[1]
        while left > 0:
            b = await asyncio.wait_for(reader.read(min(size, left)), timeout)
            if not b:
                raise BadRequest("body ended early")
            left -= len(b)
            yield b
        return
    if kind == "close":
        while True:
            b = await asyncio.wait_for(reader.read(size), timeout)
            if not b:
                return
            yield b
    # chunked
    while True:
        line = await asyncio.wait_for(reader.readuntil(b"\r\n"), timeout)
        n = line.split(b";", 1)[0].strip()
        try:
            n = int(n, 16)
        except ValueError:
            raise BadRequest("bad chunk size") from None
        if n == 0:
            while True:                                   # trailers, up to the empty line
                t = await asyncio.wait_for(reader.readuntil(b"\r\n"), timeout)
                if t == b"\r\n":
                    return
        left = n
        while left > 0:
            b = await asyncio.wait_for(reader.read(min(size, left)), timeout)
            if not b:
                raise BadRequest("chunk ended early")
            left -= len(b)
            yield b
        await asyncio.wait_for(reader.readexactly(2), timeout)


def response_head(status, reason, headers):
    return f"HTTP/1.1 {status} {reason}\r\n".encode() + headers.bytes() + b"\r\n"


def simple(status, reason, body=b"", ctype="text/plain; charset=utf-8", extra=(), close=False):
    h = Headers([("Content-Type", ctype), ("Content-Length", str(len(body))), ("Cache-Control", "no-store")]
                + list(extra))
    if close:
        h.set("Connection", "close")
    return response_head(status, reason, h) + body
