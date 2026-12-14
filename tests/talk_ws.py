"""A SIP phone over a WebSocket, as the EHS Talk apps talk to the box's call server (sip_ua → wss://box/talk/ws):
sign in (REGISTER with digest auth), call (INVITE with a WebRTC offer), answer, hang up.  Standard library only, so
the tests run wherever Asterisk is installed."""
import base64
import hashlib
import os
import queue
import random
import re
import socket
import string
import struct
import threading


def rid(n=10):
    return "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(n))


def offer(setup="actpass"):
    """What a WebRTC phone offers: Opus first, DTLS-SRTP, ICE, rtcp-mux (the endpoint has webrtc=yes)."""
    fp = ":".join(f"{random.randrange(256):02X}" for _ in range(32))
    return "\r\n".join([
        "v=0", f"o=- {random.randrange(10 ** 9)} 2 IN IP4 127.0.0.1", "s=-", "t=0 0", "a=group:BUNDLE 0",
        "a=msid-semantic: WMS", "m=audio 9 UDP/TLS/RTP/SAVPF 111 0 8 101", "c=IN IP4 0.0.0.0", "a=rtcp:9 IN IP4 0.0.0.0",
        f"a=ice-ufrag:{rid(4)}", f"a=ice-pwd:{rid(24)}", "a=ice-options:trickle", f"a=fingerprint:sha-256 {fp}",
        f"a=setup:{setup}", "a=mid:0", "a=sendrecv", "a=rtcp-mux", "a=rtpmap:111 opus/48000/2",
        "a=fmtp:111 minptime=10;useinbandfec=1", "a=rtpmap:0 PCMU/8000", "a=rtpmap:8 PCMA/8000",
        "a=rtpmap:101 telephone-event/8000",
        f"a=candidate:1 1 udp 2122260223 127.0.0.1 {random.randrange(40000, 50000)} typ host generation 0", ""])


def parse(msg):
    head, _, body = msg.partition("\r\n\r\n")
    lines = head.split("\r\n")
    h = {}
    for line in lines[1:]:
        k, _, v = line.partition(":")
        h.setdefault(k.strip().lower(), []).append(v.strip())
    return lines[0], h, body


def digest(user, pw, method, uri, chal):
    realm = re.search(r'realm="([^"]+)"', chal).group(1)
    nonce = re.search(r'nonce="([^"]+)"', chal).group(1)
    opaque = re.search(r'opaque="([^"]+)"', chal)
    qop = "auth" if "qop" in chal else None
    ha1 = hashlib.md5(f"{user}:{realm}:{pw}".encode()).hexdigest()
    ha2 = hashlib.md5(f"{method}:{uri}".encode()).hexdigest()
    cn, nc = rid(8), "00000001"
    resp = hashlib.md5((f"{ha1}:{nonce}:{nc}:{cn}:{qop}:{ha2}" if qop else f"{ha1}:{nonce}:{ha2}").encode()).hexdigest()
    a = f'Digest username="{user}", realm="{realm}", nonce="{nonce}", uri="{uri}", response="{resp}", algorithm=MD5'
    if qop:
        a += f', qop={qop}, nc={nc}, cnonce="{cn}"'
    if opaque:
        a += f', opaque="{opaque.group(1)}"'
    return a


class WebSocket:
    """RFC 6455, client side, text frames: enough for SIP."""

    def __init__(self, host, port, path="/ws", timeout=5):
        self.s = socket.create_connection((host, port), timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: sip\r\n\r\n"
                        ).encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.s.recv(4096)
            if not chunk:
                raise ConnectionError("closed during the handshake")
            buf += chunk
        head, _, self.buf = buf.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ConnectionError(head.split(b"\r\n")[0].decode(errors="replace"))
        self.s.settimeout(None)
        self.lock = threading.Lock()

    def send(self, text, opcode=0x1):
        data = text.encode() if isinstance(text, str) else text
        n = len(data)
        head = bytes([0x80 | opcode])
        head += bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536 else \
            bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        with self.lock:
            self.s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.s.recv(65536)
            if not chunk:
                raise ConnectionError("closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv(self):
        """The next text message (answers pings, None when the other side closed)."""
        while True:
            b1, b2 = self._read(2)
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            data = self._read(n)
            op = b1 & 0x0F
            if op == 0x8:
                return None
            if op == 0x9:
                self.send(data, 0xA)
                continue
            if op == 0x1:
                return data.decode(errors="replace")

    def close(self):
        try:
            self.send(b"", 0x8)
            self.s.close()
        except OSError:
            pass


class Phone:
    """One number signed in from an app."""

    def __init__(self, port, user, pw, host="192.168.88.1", ws_host="127.0.0.1"):
        self.port, self.user, self.pw, self.host, self.ws_host = port, user, pw, host, ws_host
        self.inst = rid(8) + ".invalid"
        self.q = queue.Queue()

    def open(self):
        self.ws = WebSocket(self.ws_host, self.port)
        threading.Thread(target=self._reader, daemon=True).start()
        return self

    def _reader(self):
        try:
            while True:
                m = self.ws.recv()
                if m is None:
                    break
                self.q.put(m)
        except (OSError, ConnectionError):
            pass

    def recv(self, want=None, timeout=8):
        """The next response (100 Trying skipped), or the next request `want`; answers stray OPTIONS / BYE."""
        while True:
            m = self.q.get(timeout=timeout)
            first, h, body = parse(m)
            if first.startswith("SIP/2.0 100"):
                continue
            if first.startswith(("OPTIONS", "NOTIFY", "BYE")) and not (want and first.startswith(want)):
                self.reply(m, 200, "OK")
                continue
            if want and not first.startswith(want):
                continue
            return m, first, h, body

    def req(self, method, ruri, to, cseq, callid, ftag, extra=(), body="", ttag=None):
        lines = [f"{method} {ruri} SIP/2.0", f"Via: SIP/2.0/WS {self.inst};branch=z9hG4bK{rid()}", "Max-Forwards: 70",
                 f"To: <{to}>" + (f";tag={ttag}" if ttag else ""), f"From: <sip:{self.user}@{self.host}>;tag={ftag}",
                 f"Call-ID: {callid}", f"CSeq: {cseq} {method}", f"Contact: <sip:{self.user}@{self.inst};transport=ws>",
                 "User-Agent: EHS Talk app (test)", *extra]
        if body:
            lines.append("Content-Type: application/sdp")
        lines.append(f"Content-Length: {len(body.encode())}")
        return "\r\n".join(lines) + "\r\n\r\n" + body

    def reply(self, m, code, text, body="", tag=None):
        first, h, _ = parse(m)
        to = h["to"][0] + (f";tag={tag}" if tag and ";tag=" not in h["to"][0] else "")
        lines = [f"SIP/2.0 {code} {text}"] + [f"Via: {v}" for v in h.get("via", [])] + [
            f"From: {h['from'][0]}", f"To: {to}", f"Call-ID: {h['call-id'][0]}", f"CSeq: {h['cseq'][0]}",
            f"Contact: <sip:{self.user}@{self.inst};transport=ws>"]
        if body:
            lines.append("Content-Type: application/sdp")
        lines.append(f"Content-Length: {len(body.encode())}")
        self.ws.send("\r\n".join(lines) + "\r\n\r\n" + body)

    def register(self):
        """The final answer to the sign-in, e.g. "SIP/2.0 200 OK"."""
        cid, tag, uri, aor = rid(16), rid(), f"sip:{self.host}", f"sip:{self.user}@{self.host}"
        self.ws.send(self.req("REGISTER", uri, aor, 1, cid, tag, ["Expires: 600"]))
        m, first, h, _ = self.recv()
        if first.startswith("SIP/2.0 401"):
            auth = digest(self.user, self.pw, "REGISTER", uri, h["www-authenticate"][0])
            self.ws.send(self.req("REGISTER", uri, aor, 2, cid, tag, ["Expires: 600", f"Authorization: {auth}"]))
            m, first, h, _ = self.recv()
        return first

    def call(self, number, timeout=45):
        """INVITE `number`; the final answer ("SIP/2.0 200 OK", "SIP/2.0 480 …")."""
        cid, tag = rid(16), rid()
        ruri = f"sip:{number}@{self.host}"
        sdp = offer()
        self.ws.send(self.req("INVITE", ruri, ruri, 1, cid, tag, body=sdp))
        m, first, h, body = self.recv()
        if first.startswith(("SIP/2.0 401", "SIP/2.0 407")):
            self.ws.send(self.req("ACK", ruri, ruri, 1, cid, tag).replace(f"To: <{ruri}>", f"To: {h['to'][0]}"))
            hdr = "www-authenticate" if first.startswith("SIP/2.0 401") else "proxy-authenticate"
            name = "Authorization" if hdr == "www-authenticate" else "Proxy-Authorization"
            self.ws.send(self.req("INVITE", ruri, ruri, 2, cid, tag,
                                  [f"{name}: {digest(self.user, self.pw, 'INVITE', ruri, h[hdr][0])}"], body=sdp))
            m, first, h, body = self.recv()
        while first.startswith("SIP/2.0 18"):
            m, first, h, body = self.recv(timeout=timeout)
        totag = (re.search(r"tag=([^;>\s]+)", h.get("to", [""])[0]) or [None, ""])[1]
        self.dialog = (ruri, cid, tag, totag)
        if first.startswith("SIP/2.0 2"):
            self.ws.send(self.req("ACK", ruri, ruri, 2, cid, tag, ttag=totag))
        else:
            self.ws.send(self.req("ACK", ruri, ruri, 2 if "Authorization" in m else 1, cid, tag, ttag=totag))
        return first

    def answer_next(self, ring=0.2, timeout=10):
        """Wait for a call, ring, answer.  Returns the INVITE's first line."""
        import time
        m, first, h, body = self.recv("INVITE", timeout=timeout)
        tag = rid()
        self.reply(m, 180, "Ringing", tag=tag)
        time.sleep(ring)
        self.reply(m, 200, "OK", body=offer("active"), tag=tag)
        return first

    def hangup(self):
        ruri, cid, tag, totag = self.dialog
        self.ws.send(self.req("BYE", ruri, ruri, 3, cid, tag, ttag=totag))
        while True:
            m, first, h, _ = self.recv(timeout=5)
            if h.get("cseq", [""])[0].endswith("BYE"):
                return first

    def close(self):
        self.ws.close()
