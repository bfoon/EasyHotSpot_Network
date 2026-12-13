"""How boxes talk to each other: /api/v1/team/<what>, both ways, signed and encrypted with the key two boxes agreed
when they were paired. Plain HTTP on a LAN is fine: nobody in between can read or change what travels.

    headers  X-EHS-Node  the sender's node id
             X-EHS-Time  unix time (requests older than 5 minutes are refused)
             X-EHS-Sign  HMAC-SHA256(key, path + time + sha256(body))
    body     Fernet(key) of the JSON — the answer comes back the same way

Pairing: a box makes an invite (its address and a one-time code, good for 15 minutes); the other box sends the
code back with who it is, and receives the new shared key encrypted with the code. The code never travels."""
import base64
import hashlib
import hmac
import json
import secrets
import time

import requests
import urllib3
from cryptography.fernet import Fernet, InvalidToken

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)       # boxes use certificates they made themselves
PREFIX = "/api/v1/team/"
SKEW = 300
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class WireError(Exception):
    pass


def fernet(key):
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"ehs-team:" + key.encode()).digest()))


def sign(key, path, ts, body):
    msg = f"{path}\n{ts}\n{hashlib.sha256(body).hexdigest()}".encode()
    return hmac.new(key.encode(), msg, "sha256").hexdigest()


def base(url):
    url = (url or "").strip().rstrip("/")
    if url and "://" not in url:
        url = "https://" + url
    return url


def call(peer, what, payload=None, timeout=(3, 20), key=None, me=None):
    """POST to a peer → its decoded answer. Raises WireError with a sentence a person can act on."""
    from .models import TeamSettings
    key = key or peer.key
    me = me or TeamSettings.get().node_id
    if not peer.url:
        raise WireError("It has no address here: it reaches this box, this box does not reach it.")
    path = PREFIX + what
    body = fernet(key).encrypt(json.dumps(payload or {}, default=str).encode())
    ts = str(int(time.time()))
    headers = {"X-EHS-Node": me, "X-EHS-Time": ts, "X-EHS-Sign": sign(key, path, ts, body),
               "Content-Type": "application/octet-stream"}
    try:
        r = _post(base(peer.url) + path, body, headers, timeout)
    except requests.exceptions.SSLError:
        r = _post(base(peer.url).replace("https://", "http://", 1) + path, body, headers, timeout)
    except requests.RequestException as e:
        raise WireError(_why(e)) from e
    if r.status_code == 403:
        raise WireError("It refused this box: it no longer knows it (unpaired there?), or the clocks differ by more "
                        "than 5 minutes.")
    if r.status_code == 404:
        raise WireError("Nothing answers there for boxes: is it an EasyHotSpot box with the team module on?")
    if r.status_code >= 400:
        raise WireError(f"It answered with an error (HTTP {r.status_code}).")
    try:
        return json.loads(fernet(key).decrypt(r.content))
    except (InvalidToken, ValueError) as e:
        raise WireError("Its answer could not be read with the key of this pair (paired again on the other side?).") from e


def _post(url, body, headers, timeout):
    return requests.post(url, data=body, headers=headers, timeout=timeout, verify=False, allow_redirects=False)


def _why(e):
    s = str(e)
    if "timed out" in s.lower() or "timeout" in s.lower():
        return "It does not answer (switched off, unplugged, or a firewall in between)."
    if "refused" in s.lower():
        return "Its address answers but refuses the connection (web service stopped?)."
    if "Name or service" in s or "resolve" in s.lower():
        return "That name cannot be found."
    if "No route" in s or "unreachable" in s.lower():
        return "There is no way to its address from here."
    return f"Cannot reach it: {s[:160]}"


def receive(request):
    """(peer, payload) for a signed request, or raises WireError (→ 403)."""
    from .models import Peer
    node, ts, sig = (request.headers.get(h, "") for h in ("X-EHS-Node", "X-EHS-Time", "X-EHS-Sign"))
    peer = Peer.objects.filter(node_id=node, enabled=True).first() if node else None
    if not peer or not peer.key:
        raise WireError("unknown box")
    try:
        if abs(time.time() - int(ts)) > SKEW:
            raise WireError("clock")
    except ValueError as e:
        raise WireError("time") from e
    body = request.body
    if not hmac.compare_digest(sign(peer.key, request.path, ts, body), sig):
        raise WireError("signature")
    try:
        return peer, json.loads(fernet(peer.key).decrypt(body))
    except (InvalidToken, ValueError) as e:
        raise WireError("body") from e


def answer(peer, data):
    return fernet(peer.key).encrypt(json.dumps(data, default=str).encode())


# ------------------------------------------------------------------ pairing
def invite_code():
    raw = "".join(secrets.choice(ALPHABET) for _ in range(12))
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"


def norm_code(code):
    c = "".join(ch for ch in (code or "").upper() if ch in ALPHABET)
    return f"{c[:4]}-{c[4:8]}-{c[8:12]}" if len(c) == 12 else ""


def parse_invite(text):
    """"ehs-team://192.168.88.2#ABCD-EFGH-JKLM" (or an address and a code typed apart) → (url, code)."""
    text = (text or "").strip()
    url, _, code = text.rpartition("#") if "#" in text else ("", "", text)
    url = url.replace("ehs-team://", "")
    return base(url) if url else "", norm_code(code)
