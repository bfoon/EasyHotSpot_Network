"""The box's own login to TP-Link routers' web API — Archer C/AX/BE (and other) firmware with /cgi-bin/luci.

How the page logs in (and so the box):
1. /login?form=keys gives an RSA key for the password, /login?form=auth a second key and a sequence number.
2. The box makes an AES-128-CBC key and IV (16 digits each). Every request body is AES-encrypted (base64) and
   signed: "k=KEY&i=IV&h=md5(user+password)&s=SEQ+len(data)" (k and i only when logging in), RSA-encrypted in
   pieces the key can hold, as hex.
3. The login answers a token (stok); the next requests go to /cgi-bin/luci/;stok=TOKEN/admin/… and their answers
   come back AES-encrypted the same way.

The routers allow one admin at a time: logging in here signs out a Tether/browser session on the same router
(confirm=true), and the box logs out again straight away.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets

import requests
from cryptography.hazmat.primitives import padding as sym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

requests.packages.urllib3.disable_warnings()     # the routers' own certificates


class TPLinkError(Exception):
    """Something the router said or didn't say, in words for the page."""
    left = failures = remain = None          # what the router said about its login tries, when it said it
    tried = False                            # a login reached the router and it said no (a try spent)


class LoginRefused(TPLinkError):
    """It did not let the box in (a login try was spent)."""


class WrongPassword(LoginRefused):
    """Wrong user name or password."""


class Busy(TPLinkError):
    """Someone else is signed in to it (no try spent)."""


class Locked(TPLinkError):
    """Too many wrong passwords: the router waits before it takes another."""


class Guarded(TPLinkError):
    """The box itself holds back: this login would cost the router one of its last tries (fleet.guard)."""


class NotThisKind(TPLinkError):
    """This router doesn't speak the luci web API (an older page, MR/VR/EX…)."""


# ─────────────────────────────── the cryptography the page uses

def rsa_hex(message: bytes, n_hex: str, e_hex: str) -> str:
    """RSA PKCS#1 v1.5 of message with the router's key (modulus and exponent in hex) → hex, the key's length."""
    n, e = int(n_hex, 16), int(e_hex, 16)
    k = (n.bit_length() + 7) // 8
    if len(message) > k - 11:
        raise ValueError("too long for the key")
    pad = bytearray()
    while len(pad) < k - 3 - len(message):
        b = secrets.token_bytes(1)
        if b != b"\x00":
            pad += b
    block = b"\x00\x02" + bytes(pad) + b"\x00" + message
    return pow(int.from_bytes(block, "big"), e, n).to_bytes(k, "big").hex()


def rsa_chunks(text: str, n_hex: str, e_hex: str) -> str:
    """A text longer than one piece, encrypted piece by piece."""
    k = (int(n_hex, 16).bit_length() + 7) // 8
    step = min(53, k - 11)                   # 53 a piece whatever the key, as the routers' page and the library
    raw = text.encode()
    return "".join(rsa_hex(raw[i:i + step], n_hex, e_hex) for i in range(0, len(raw), step))


class AES:
    def __init__(self, key=None, iv=None):
        self.key = key or "".join(secrets.choice("0123456789") for _ in range(16))
        self.iv = iv or "".join(secrets.choice("0123456789") for _ in range(16))

    def _cipher(self):
        return Cipher(algorithms.AES(self.key.encode()), modes.CBC(self.iv.encode()))

    def encrypt(self, text: str) -> str:
        p = sym_padding.PKCS7(128).padder()
        data = p.update(text.encode()) + p.finalize()
        e = self._cipher().encryptor()
        return base64.b64encode(e.update(data) + e.finalize()).decode()

    def decrypt(self, b64: str) -> str:
        d = self._cipher().decryptor()
        data = d.update(base64.b64decode(b64)) + d.finalize()
        u = sym_padding.PKCS7(128).unpadder()
        return (u.update(data) + u.finalize()).decode("utf-8", "replace")


# ─────────────────────────────── a router

BANDS = {"2g": "wireless_2g", "5g": "wireless_5g", "6g": "wireless_6g", "guest2g": "guest_2g", "guest5g": "guest_5g",
         "guest": "guest_2g"}


class Client:
    def __init__(self, base, username="admin", password="", timeout=8, session=None):
        self.base = base.rstrip("/")
        self.username, self.password = username or "admin", password or ""
        self.timeout = timeout
        self.s = session or requests.Session()
        self.s.verify = False
        # the same as the routers' own page (and the library): some firmware checks the Referer
        self.s.headers.update({"Referer": self.base + "/webpages/index.html", "Origin": self.base,
                               "X-Requested-With": "XMLHttpRequest",
                               "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"})
        self.aes = AES()
        self.pwd_key = self.sign_key = None
        self.seq = 0
        self.stok = ""

    # ── the plain parts ──
    def _plain(self, form):
        url = f"{self.base}/cgi-bin/luci/;stok=/login?form={form}"
        try:
            r = self.s.post(url, params={"operation": "read"}, timeout=self.timeout)
        except requests.RequestException as e:
            raise TPLinkError(f"It does not answer: {_why(e)}")
        try:
            j = r.json()
        except ValueError:
            raise NotThisKind("Its page is not the Archer web API (no luci login).")
        if not isinstance(j, dict) or not j.get("data"):
            raise NotThisKind("Its page did not hand out a login key.")
        return j["data"]

    def handshake(self):
        keys = self._plain("keys")
        pw = keys.get("password") if isinstance(keys, dict) else None
        if not pw or len(pw) < 2:
            raise NotThisKind("No password key in its answer.")
        self.pwd_key = (pw[0], pw[1])
        auth = self._plain("auth")
        key = auth.get("key") if isinstance(auth, dict) else None
        if not key or len(key) < 2:
            raise NotThisKind("No signing key in its answer.")
        self.sign_key = (key[0], key[1])
        self.seq = int(auth.get("seq") or 0)

    # ── an encrypted request ──
    def _body(self, data, login):
        enc = self.aes.encrypt(data)
        h = hashlib.md5((self.username + self.password).encode()).hexdigest()
        seq = self.seq + len(enc)
        text = (f"k={self.aes.key}&i={self.aes.iv}&h={h}&s={seq}" if login else f"h={h}&s={seq}")
        return {"sign": rsa_chunks(text, *self.sign_key), "data": enc}

    def _send(self, url, data, login=False):
        try:
            r = self.s.post(url, data=self._body(data, login), timeout=self.timeout)
        except requests.RequestException as e:
            raise TPLinkError(f"It does not answer: {_why(e)}")
        if r.status_code in (401, 403):
            raise LoginRefused("It turned the box away (signed out).")
        try:
            outer = r.json()
        except ValueError:
            raise TPLinkError(f"It answered something that is not the web API ({r.status_code}).")
        raw = outer.get("data") if isinstance(outer, dict) else None
        if isinstance(raw, str):
            try:
                j = json.loads(self.aes.decrypt(raw))
            except (ValueError, UnicodeDecodeError):
                raise TPLinkError("Its answer could not be read (the keys did not match).")
        else:
            j = outer
        if not j.get("success", False):
            raise _refusal(j)
        return j.get("data")

    def login(self):
        """One try: no second login after a refusal or a 403 (each counts towards the router's lock)."""
        if self.stok:
            return True
        if self.sign_key is None:
            self.handshake()
        pw = rsa_hex(self.password.encode(), *self.pwd_key)
        try:
            data = self._send(f"{self.base}/cgi-bin/luci/;stok=/login?form=login",
                              f"operation=login&password={pw}&confirm=true", login=True)
        except TPLinkError as e:
            e.tried = not isinstance(e, Busy) and not str(e).startswith("It does not answer")
            raise
        self.stok = (data or {}).get("stok", "") if isinstance(data, dict) else ""
        if not self.stok:
            raise TPLinkError("It took the password but gave no session.")
        return True

    def request(self, path, data="operation=read"):
        if not self.stok:                    # never a login on the side: each one is checked first (guard.py)
            raise TPLinkError("Not logged in.")
        return self._send(f"{self.base}/cgi-bin/luci/;stok={self.stok}/{path}", data)

    def logout(self):
        if self.stok:
            try:
                self.request("admin/system?form=logout", "operation=write")
            except TPLinkError:
                pass
            self.stok = ""

    # ── what the box asks ──
    def firmware(self):
        d = self.request("admin/firmware?form=upgrade&operation=read", "operation=read") or {}
        return {"model": d.get("model", ""), "hardware": d.get("hardware_version", ""),
                "firmware": d.get("firmware_version", "")}

    def status(self):
        return self.request("admin/status?form=all&operation=read", "operation=read") or {}

    def leases(self):
        rows = self.request("admin/dhcps?form=client&operation=load", "operation=load") or []
        return rows if isinstance(rows, list) else []

    def set_wifi(self, band, on):
        value = BANDS.get(band)
        if not value:
            raise TPLinkError(f"Wi-Fi {band}? 2g, 5g, 6g, guest2g or guest5g.")
        # one band on or off: admin/wireless?form=<band> with a plain "enable" (as the routers' page sends it)
        self.request(f"admin/wireless?form={value}", f"operation=write&enable={'on' if on else 'off'}")

    def reboot(self):
        self.request("admin/system?form=reboot", "operation=write")


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def refusal(code, left=None, failures=None, remain=None):
    """What the router's "no" means, with its tries counters on the exception."""
    code = str(code or "").lower()
    if "exceed" in code or "max" in code or "locked" in code or left == 0:
        e = Locked(f"The router locked its login after {failures or 'too many'} wrong passwords.")
    elif "login" in code or "password" in code or code in ("-5002", "-40401") or failures:
        e = WrongPassword("Wrong password" + (f" ({left} tries left before it locks)" if left is not None else "") + ".")
    elif "conflict" in code or "busy" in code:
        e = Busy("Someone else is signed in to it right now (its page or Tether): try again when they are done.")
    elif "timeout" in code or "session" in code:
        e = LoginRefused("Its session ended.")
    else:
        e = TPLinkError(f"It said no ({code or 'no reason given'}).")
    e.left, e.failures, e.remain = left, failures, remain
    return e


def _refusal(j):
    data = j.get("data") if isinstance(j, dict) and isinstance(j.get("data"), dict) else {}
    code = (j.get("errorcode") if isinstance(j, dict) else "") or data.get("errorcode") or ""
    return refusal(code, _int(data.get("attemptsAllowed")), _int(data.get("failureCount")), _int(data.get("remainTime")))


def _why(e):
    s = str(e)
    if "timed out" in s.lower():
        return "timed out"
    if "refused" in s.lower():
        return "connection refused"
    return s.split(":")[-1].strip()[:80] or e.__class__.__name__


def summarise(fw, st, leases=None):
    """The router's answers → the box's inventory (what the pages and the terminal show)."""
    def on(k):
        v = st.get(k)
        return None if v is None else str(v).lower() in ("on", "true", "1", "enable")
    groups = {"wired": st.get("access_devices_wired") or [], "wifi": st.get("access_devices_wireless_host") or [],
              "guest": st.get("access_devices_wireless_guest") or []}
    clients = []
    for kind, rows in groups.items():
        for x in rows if isinstance(rows, list) else []:
            clients.append({"mac": (x.get("macaddr") or "").lower().replace("-", ":"), "ip": x.get("ipaddr", ""),
                            "name": x.get("hostname") or x.get("name") or "", "via": kind})
    if not clients and leases:
        for x in leases:
            clients.append({"mac": (x.get("macaddr") or "").lower().replace("-", ":"), "ip": x.get("ipaddr", ""),
                            "name": x.get("name") or x.get("hostname") or "", "via": "dhcp"})
    info = {
        "wan_ip": st.get("wan_ipv4_ipaddr", ""), "lan_ip": st.get("lan_ipv4_ipaddr", ""),
        "wan_mac": (st.get("wan_macaddr") or "").lower().replace("-", ":"),
        "lan_mac": (st.get("lan_macaddr") or "").lower().replace("-", ":"),
        "gateway": st.get("wan_ipv4_gateway", ""), "uptime": st.get("wan_ipv4_uptime") or st.get("uptime") or "",
        "cpu": _pct(st.get("cpu_usage")), "mem": _pct(st.get("mem_usage")),
        "wifi": {k: on(v) for k, v in (("2g", "wireless_2g_enable"), ("5g", "wireless_5g_enable"),
                                        ("6g", "wireless_6g_enable"), ("guest2g", "guest_2g_enable"),
                                        ("guest5g", "guest_5g_enable")) if on(v) is not None},
        "ssid": {k: st.get(v) for k, v in (("2g", "wireless_2g_ssid"), ("5g", "wireless_5g_ssid")) if st.get(v)},
        "mode": st.get("sys_mode") or st.get("mode") or "",
        "clients": len(clients),
    }
    return {**fw, "info": info, "clients": clients}


def _pct(v):
    try:
        f = float(v)
        return round(f * 100) if f <= 1 else round(f)
    except (TypeError, ValueError):
        return None
