"""A public app beside its code: EasyCode, opened from outside, shows the app's public address in a frame.

Most apps forbid to be shown inside another page (Django does by itself). For a page that the box's own address asked for,
ehs-share says it more exactly: this box, and the app itself, may; nobody else. It also puts the small script into the
page that tells EasyCode where you are and what you point at (static/ide/inspect.js), as nginx does on the box's own
network (agent/workspace.py). Every other visitor gets the app exactly as it is.

Who asks is read from what the browser itself says (Sec-Fetch-Dest and Referer, which a page can't forge), and kept in a
cookie of the app's address, because the next page comes from a link inside the app."""
import re

from .mux import get, read_head, without

MARK = "__Host-ehs_beside"
SCRIPT = "/_ehs_ide.js"
HEAD = re.compile(rb"<head(?:\s[^>]*)?>", re.I)
LOOK = 131072                              # so far into the page for its <head>; then it goes on as it is
BIG = 1 << 24                              # one piece of a page


def asked(headers, box):
    """→ (the headers for the app, is this a page for the frame, does the frame ask at all)"""
    mine = [c.strip() for c in get(headers, "Cookie").split(";") if c.strip()]
    marked = f"{MARK}=1" in mine
    if marked:
        rest = "; ".join(c for c in mine if not c.startswith(MARK + "="))
        headers = without(headers, "Cookie") + ([("Cookie", rest)] if rest else [])
    if not box or get(headers, "Upgrade"):
        return headers, False, False
    from_box = (get(headers, "Referer") + "/").startswith(box + "/")
    page = get(headers, "Sec-Fetch-Dest") in ("iframe", "frame") and (from_box or marked)
    if page:                               # a page with the script in it: whole, and not packed
        headers = without(headers, "Accept-Encoding", "If-None-Match", "If-Modified-Since", *(["Referer"] if from_box else []))
    return headers, page, page or marked


def script():
    from django.conf import settings
    return (settings.BASE_DIR / "static" / "ide" / "inspect.js").read_bytes()


def policy(headers, box):
    """The app's own policy without its word about frames, and ours → (headers, the nonce its scripts need)"""
    out, nonce = [], ""
    for n, v in headers:
        if n.lower() == "content-security-policy":
            v = "; ".join(d.strip() for d in v.split(";") if d.strip() and not d.strip().lower().startswith("frame-ancestors"))
            m = re.search(r"'nonce-([A-Za-z0-9+/=_-]+)'", v)
            nonce = nonce or (m[1] if m else "")
            if not v:
                continue
        out.append((n, v))
    return without(out, "X-Frame-Options") + [("Content-Security-Policy", f"frame-ancestors 'self' {box}")], nonce


class Answer:
    """The app's answer on its way to the frame, read like a connection (share/mux.py: pipe)."""

    def __init__(self, reader, box, page):
        self.reader, self.box, self.page = reader, box, page
        self.parts = self._go()

    async def read(self, n=-1):
        async for b in self.parts:
            if b:
                return b
        return b""

    async def _more(self):
        return await self.reader.read(65536)

    async def _go(self):
        rest, status = b"", 0
        while status < 200 and status != 101:              # "100 Continue" and such are not the answer
            head, rest = await read_head(self._more, rest, 900)
            first, *lines = head.decode("latin-1").split("\r\n")
            status = int(first.split(" ")[1])
        headers = [(n, v.strip()) for n, _, v in (ln.partition(":") for ln in lines) if n]
        # what is shown beside the code is what is there now: the browser asks again for every file
        headers = without(headers, "Cache-Control", "Expires") + [("Cache-Control", "no-cache")]
        if not self.page:
            yield self._head(first, headers) + rest
            async for b in self._raw(b""):
                yield b
            return
        headers, nonce = policy(headers, self.box)
        headers.append(("Set-Cookie", f"{MARK}=1; Path=/; Max-Age=43200; Secure; HttpOnly; SameSite=Lax"))
        html = get(headers, "Content-Type").lower().startswith("text/html") and get(headers, "Content-Encoding").lower() in ("", "identity")
        if not html or status in (101, 204, 304):
            yield self._head(first, headers) + rest
            async for b in self._raw(b""):
                yield b
            return
        chunked = "chunked" in get(headers, "Transfer-Encoding").lower()
        body = self._chunks(rest) if chunked else self._raw(rest)
        buf, m = b"", None
        async for b in body:
            buf += b
            m = HEAD.search(buf)
            if m or len(buf) > LOOK:
                break
        if m:
            tag = f'<script src="{SCRIPT}"{f" nonce={chr(34)}{nonce}{chr(34)}" if nonce else ""}></script>'.encode()
            buf = buf[:m.end()] + tag + buf[m.end():]
            size = get(headers, "Content-Length")
            if size.isdigit():
                headers = without(headers, "Content-Length") + [("Content-Length", str(int(size) + len(tag)))]
            headers = without(headers, "ETag", "Last-Modified")
        pack = (lambda b: b"%x\r\n%s\r\n" % (len(b), b) if b else b"") if chunked else (lambda b: b)
        yield self._head(first, headers) + pack(buf)
        async for b in body:
            yield pack(b)
        if chunked:
            yield b"0\r\n\r\n"

    @staticmethod
    def _head(first, headers):
        return (first + "\r\n" + "".join(f"{n}: {v}\r\n" for n, v in headers) + "\r\n").encode("latin-1")

    async def _raw(self, buf):
        while True:
            if buf:
                yield buf
            buf = await self._more()
            if not buf:
                return

    async def _chunks(self, buf):
        while True:
            while b"\r\n" not in buf:
                more = await self._more()
                if not more or len(buf) > 65536:
                    raise ConnectionError("the page broke off")
                buf += more
            line, _, buf = buf.partition(b"\r\n")
            size = int(line.split(b";")[0], 16)
            if size == 0:
                return
            if not 0 < size <= BIG:
                raise ConnectionError("odd piece")
            while len(buf) < size + 2:
                more = await self._more()
                if not more:
                    raise ConnectionError("the page broke off")
                buf += more
            yield buf[:size]
            buf = buf[size + 2:]
