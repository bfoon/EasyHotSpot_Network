"""RADIUS packets (RFC 2865 / 2866 / 5176) — just what a MikroTik hotspot sends and needs.

No dependencies.  Covers: Access-Request (PAP, CHAP, MAC login), Accounting-Request, Disconnect- and
CoA-Request, MikroTik's vendor attributes (vendor 14988) and Message-Authenticator (RFC 3579), which
RouterOS 7.15+ can require ("BlastRADIUS" hardening) — every reply here carries one.
"""
import hashlib
import hmac
import os
import struct

ACCESS_REQUEST, ACCESS_ACCEPT, ACCESS_REJECT = 1, 2, 3
STATUS_SERVER = 12                                   # RFC 5997 — "are you there?"
ACCOUNTING_REQUEST, ACCOUNTING_RESPONSE = 4, 5
DISCONNECT_REQUEST, DISCONNECT_ACK, DISCONNECT_NAK = 40, 41, 42
COA_REQUEST, COA_ACK, COA_NAK = 43, 44, 45

# standard attributes we read or write
USER_NAME, USER_PASSWORD, CHAP_PASSWORD, NAS_IP = 1, 2, 3, 4
FRAMED_IP, REPLY_MESSAGE, VENDOR, SESSION_TIMEOUT, IDLE_TIMEOUT = 8, 18, 26, 27, 28
CALLED_ID, CALLING_ID, NAS_IDENTIFIER = 30, 31, 32
ACCT_STATUS, ACCT_IN_OCTETS, ACCT_OUT_OCTETS, ACCT_SESSION_ID, ACCT_SESSION_TIME = 40, 42, 43, 44, 46
ACCT_TERMINATE, ACCT_IN_GIGA, ACCT_OUT_GIGA, EVENT_TS = 49, 52, 53, 55
CHAP_CHALLENGE, ACCT_INTERIM, MESSAGE_AUTH = 60, 85, 80
PORT_LIMIT = 62                                      # how many sessions one user name may have at once on the router
ERROR_CAUSE = 101

MIKROTIK = 14988
MT_RECV_LIMIT, MT_XMIT_LIMIT, MT_GROUP, MT_RATE_LIMIT, MT_ADDRESS_LIST = 1, 2, 3, 8, 19

START, STOP, INTERIM, ACCT_ON, ACCT_OFF = 1, 2, 3, 7, 8
TERMINATE = {1: "user logged out", 2: "lost carrier", 3: "lost service", 4: "idle", 5: "time finished",
             6: "admin reset", 7: "admin reboot", 8: "port error", 9: "nas error", 10: "nas request",
             11: "nas reboot", 15: "service unavailable"}

INT_ATTRS = {SESSION_TIMEOUT, IDLE_TIMEOUT, ACCT_STATUS, ACCT_IN_OCTETS, ACCT_OUT_OCTETS, ACCT_SESSION_TIME,
             ACCT_TERMINATE, ACCT_IN_GIGA, ACCT_OUT_GIGA, EVENT_TS, ACCT_INTERIM, ERROR_CAUSE, PORT_LIMIT}
IP_ATTRS = {NAS_IP, FRAMED_IP}


class BadPacket(ValueError):
    pass


class Packet:
    """code, id, authenticator, attrs: list of (type, bytes); vsa: list of (vendor, type, bytes)."""

    def __init__(self, code, ident=0, authenticator=b"\0" * 16, attrs=None, vsa=None):
        self.code, self.id, self.authenticator = code, ident, authenticator
        self.attrs = list(attrs or [])
        self.vsa = list(vsa or [])
        self.raw = b""

    # ---------- reading
    def get(self, t, default=None):
        for k, v in self.attrs:
            if k == t:
                return v
        return default

    def str(self, t, default=""):
        v = self.get(t)
        return v.decode("utf-8", "replace") if v is not None else default

    def int(self, t, default=0):
        v = self.get(t)
        return struct.unpack("!I", v)[0] if v is not None and len(v) == 4 else default

    def ip(self, t, default=""):
        v = self.get(t)
        return ".".join(str(b) for b in v) if v is not None and len(v) == 4 else default

    # ---------- writing
    def add(self, t, value):
        if isinstance(value, int) and t in INT_ATTRS:
            value = struct.pack("!I", max(0, min(int(value), 0xFFFFFFFF)))
        elif isinstance(value, str):
            value = value.encode()
        self.attrs.append((t, value))
        return self

    def add_vsa(self, vendor, t, value):
        if isinstance(value, int):
            value = struct.pack("!I", max(0, min(int(value), 0xFFFFFFFF)))
        elif isinstance(value, str):
            value = value.encode()
        self.vsa.append((vendor, t, value))
        return self

    def _body(self):
        out = b""
        for t, v in self.attrs:
            if t == MESSAGE_AUTH:
                continue
            for i in range(0, max(1, len(v)), 253):
                chunk = v[i:i + 253]
                out += struct.pack("!BB", t, len(chunk) + 2) + chunk
        for vendor, t, v in self.vsa:
            inner = struct.pack("!BB", t, len(v) + 2) + v
            out += struct.pack("!BBI", VENDOR, len(inner) + 6, vendor) + inner
        return out


def decode(data):
    if len(data) < 20:
        raise BadPacket("too short")
    code, ident, length = struct.unpack("!BBH", data[:4])
    if length < 20 or length > len(data) or length > 4096:
        raise BadPacket("bad length")
    p = Packet(code, ident, data[4:20])
    p.raw = data[:length]
    i = 20
    while i < length:
        if i + 2 > length:
            raise BadPacket("truncated attribute")
        t, ln = data[i], data[i + 1]
        if ln < 2 or i + ln > length:
            raise BadPacket("bad attribute length")
        v = data[i + 2:i + ln]
        if t == VENDOR and len(v) >= 6:
            vendor = struct.unpack("!I", v[:4])[0]
            j = 4
            while j + 2 <= len(v):
                vt, vl = v[j], v[j + 1]
                if vl < 2 or j + vl > len(v):
                    break
                p.vsa.append((vendor, vt, v[j + 2:j + vl]))
                j += vl
        else:
            p.attrs.append((t, v))
        i += ln
    return p


def _finish(p, secret, request_auth=None, sign=True):
    """Encode p.  Replies are authenticated with the request's authenticator; new requests
    (Accounting / Disconnect / CoA) with MD5 over 16 zero bytes.

    Message-Authenticator goes FIRST (the BlastRADIUS advice RouterOS 7.15+ follows) and is left off
    Accounting-Response: implementations disagree on how to compute it there (FreeRADIUS signs it over zero
    bytes, others over the request's authenticator), it isn't required, and the Response Authenticator
    already protects the reply — a wrong guess makes the router throw the reply away and resend forever."""
    if p.code == ACCOUNTING_RESPONSE:
        sign = False
    body = p._body()
    if sign:
        body = struct.pack("!BB", MESSAGE_AUTH, 18) + b"\0" * 16 + body
    length = 20 + len(body)
    if p.code in (ACCESS_ACCEPT, ACCESS_REJECT, ACCOUNTING_RESPONSE, DISCONNECT_ACK, DISCONNECT_NAK, COA_ACK, COA_NAK):
        auth_for_mac = request_auth
    elif p.code in (ACCESS_REQUEST, STATUS_SERVER):
        auth_for_mac = p.authenticator
    else:
        auth_for_mac = b"\0" * 16
    hdr = struct.pack("!BBH", p.code, p.id, length)
    if sign:
        mac = hmac.new(secret, hdr + auth_for_mac + body, hashlib.md5).digest()
        body = body[:2] + mac + body[18:]
    if p.code in (ACCESS_REQUEST, STATUS_SERVER):
        auth = p.authenticator
    else:
        auth = hashlib.md5(hdr + auth_for_mac + body + secret).digest()
    p.authenticator = auth                 # the reply to a request we send is checked against this
    return hdr + auth + body


def reply(request, code, secret, attrs=(), vsa=()):
    p = Packet(code, request.id, attrs=attrs, vsa=vsa)
    return _finish(p, secret, request.authenticator)


def request(code, secret, attrs=(), vsa=(), ident=None):
    p = Packet(code, os.urandom(1)[0] if ident is None else ident, attrs=attrs, vsa=vsa)
    if code in (ACCESS_REQUEST, STATUS_SERVER):
        p.authenticator = os.urandom(16)
    return _finish(p, secret, sign=True), p


def verify_request(p, secret):
    """Accounting / Disconnect / CoA requests carry MD5(header + 16 zeros + attrs + secret)."""
    raw = p.raw
    if p.code == ACCESS_REQUEST:
        return True                       # random authenticator; integrity comes from Message-Authenticator
    calc = hashlib.md5(raw[:4] + b"\0" * 16 + raw[20:] + secret).digest()
    return hmac.compare_digest(calc, raw[4:20])


def verify_response(data, secret, request_auth):
    calc = hashlib.md5(data[:4] + request_auth + data[20:] + secret).digest()
    return hmac.compare_digest(calc, data[4:20])


def verify_message_authenticator(p, secret, request_auth=None):
    """True when absent (caller decides whether it is required) or correct."""
    raw = bytearray(p.raw)
    i = 20
    while i < len(raw):
        t, ln = raw[i], raw[i + 1]
        if t == MESSAGE_AUTH and ln == 18:
            got = bytes(raw[i + 2:i + 18])
            raw[i + 2:i + 18] = b"\0" * 16
            if p.code in (ACCESS_REQUEST, STATUS_SERVER):
                auth = bytes(raw[4:20])
            elif p.code in (ACCOUNTING_REQUEST, DISCONNECT_REQUEST, COA_REQUEST):
                auth = b"\0" * 16
            else:
                auth = request_auth or b"\0" * 16
            calc = hmac.new(secret, bytes(raw[:4]) + auth + bytes(raw[20:]), hashlib.md5).digest()
            return hmac.compare_digest(calc, got)
        i += max(ln, 2)
    return None


def pap_password(p, secret):
    """User-Password is the password XOR MD5(secret + authenticator) chained per 16 bytes."""
    enc = p.get(USER_PASSWORD)
    if enc is None:
        return None
    if len(enc) % 16:
        raise BadPacket("bad User-Password length")
    out, last = b"", p.authenticator
    for i in range(0, len(enc), 16):
        block = enc[i:i + 16]
        key = hashlib.md5(secret + last).digest()
        out += bytes(a ^ b for a, b in zip(block, key))
        last = block
    return out.rstrip(b"\0").decode("utf-8", "replace")


def encode_pap(password, secret, authenticator):
    pw = password.encode()
    pw += b"\0" * (-len(pw) % 16 or (16 if not pw else 0))
    out, last = b"", authenticator
    for i in range(0, len(pw), 16):
        key = hashlib.md5(secret + last).digest()
        block = bytes(a ^ b for a, b in zip(pw[i:i + 16], key))
        out += block
        last = block
    return out


def chap_ok(p, candidates):
    """CHAP-Password = ident(1) + MD5(ident + password + challenge)."""
    cp = p.get(CHAP_PASSWORD)
    if cp is None or len(cp) != 17:
        return None
    challenge = p.get(CHAP_CHALLENGE) or p.authenticator
    for pw in candidates:
        if pw is None:
            continue
        if hmac.compare_digest(hashlib.md5(cp[:1] + pw.encode() + challenge).digest(), cp[1:]):
            return pw
    return False


def octets(p, low, giga):
    return p.int(low) + (p.int(giga) << 32)


def mikrotik_rate(down_kbps, up_kbps):
    """Mikrotik-Rate-Limit is rx/tx seen from the router: rx = what the client uploads."""
    if not (down_kbps or up_kbps):
        return None
    return f"{int(up_kbps or 0)}k/{int(down_kbps or 0)}k"
