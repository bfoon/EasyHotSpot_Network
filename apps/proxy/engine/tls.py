"""Read the site name (SNI) from the first message of a secure connection — and nothing else.

The connection is never decrypted: the proxy reads the name the phone itself sends in the clear, decides, then
passes every byte through untouched (the certificate stays the site's own, banking apps keep working)."""
import asyncio
import struct

ALERT_ACCESS_DENIED = b"\x15\x03\x03\x00\x02\x02\x31"     # fatal alert 49: the browser says "access denied"
MAX_HELLO = 65536


async def read_hello(reader, timeout=10):
    """(bytes read, site name, is TLS).  Never fails on something that is not TLS — WhatsApp, for one, speaks its
    own protocol on port 443: the bytes read so far come back and the connection is simply passed through."""
    raw = b""
    hs = b""
    need = None
    while need is None or len(hs) < need:
        try:
            head = await asyncio.wait_for(reader.readexactly(5), timeout)
        except asyncio.IncompleteReadError as e:
            return raw + e.partial, "", False
        raw += head
        ctype, length = head[0], struct.unpack("!H", head[3:5])[0]
        if ctype != 22 or head[1] != 3 or length == 0 or length > 18432:
            return raw, "", False
        try:
            body = await asyncio.wait_for(reader.readexactly(length), timeout)
        except asyncio.IncompleteReadError as e:
            return raw + e.partial, "", False
        raw += body
        hs += body
        if need is None and len(hs) >= 4:
            if hs[0] != 1:
                return raw, "", False
            need = 4 + int.from_bytes(hs[1:4], "big")
            if need > MAX_HELLO:
                return raw, "", False
        if len(raw) > MAX_HELLO + 1024:
            return raw, "", False
    return raw, sni(hs[:need]), True


def sni(hs):
    """The server_name in a ClientHello handshake message (type byte included), or ""."""
    try:
        p = 4 + 2 + 32                                   # type+length, version, random
        p += 1 + hs[p]                                   # session id
        p += 2 + struct.unpack("!H", hs[p:p + 2])[0]     # cipher suites
        p += 1 + hs[p]                                   # compression methods
        if p + 2 > len(hs):
            return ""
        end = p + 2 + struct.unpack("!H", hs[p:p + 2])[0]
        p += 2
        while p + 4 <= end:
            etype, elen = struct.unpack("!HH", hs[p:p + 4])
            p += 4
            if etype == 0:                               # server_name
                q = p + 2
                stop = p + elen
                while q + 3 <= stop:
                    ntype, nlen = hs[q], struct.unpack("!H", hs[q + 1:q + 3])[0]
                    q += 3
                    if ntype == 0:
                        name = hs[q:q + nlen].decode("ascii", "ignore").lower().rstrip(".")
                        return name if _plausible(name) else ""
                    q += nlen
                return ""
            p += elen
    except (IndexError, struct.error):
        pass
    return ""


def _plausible(name):
    return 0 < len(name) <= 253 and all(c.isalnum() or c in "-._" for c in name)


def client_hello(name, extra=b""):
    """A minimal, valid ClientHello naming a site (for tests and the self-test)."""
    host = name.encode()
    sn = struct.pack("!BH", 0, len(host)) + host
    ext = struct.pack("!HH", 0, len(sn) + 2) + struct.pack("!H", len(sn)) + sn + extra
    body = b"\x03\x03" + b"\x11" * 32 + b"\x00" + b"\x00\x02\x13\x01" + b"\x01\x00" + struct.pack("!H", len(ext)) + ext
    hs = b"\x01" + len(body).to_bytes(3, "big") + body
    return b"\x16\x03\x01" + struct.pack("!H", len(hs)) + hs
