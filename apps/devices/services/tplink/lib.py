"""The same jobs through the open-source tplinkrouterc6u library (github.com/AlexandrErohin/TP-Link-Archer-C6U):
200+ TP-Link and Mercusys models — Archer, TL-WR, MR/VR/EX, Deco, RE, CPE.

Only its careful way in is used: the router's kind is read from what it hands out to anyone (no password), then one
login — never its get_client(), which tries several logins in turn and can lock a router (guard.py).

It is GPLv3, so the box does not ship it: the owner installs it on a box (Devices › TP-Link fleet › Settings, or
`ehs tplink library install`) and switches it on. Until then the box's own code (luci.py) is used.
"""
from __future__ import annotations

from .luci import Locked, LoginRefused, NotThisKind, TPLinkError

PACKAGE = "tplinkrouterc6u"


def available():
    try:
        import importlib
        importlib.invalidate_caches()
        importlib.import_module(PACKAGE)
        return True
    except Exception:                                  # noqa: BLE001 — not installed, or broken
        return False


def version():
    try:
        from importlib.metadata import version as v
        return v(PACKAGE)
    except Exception:                                  # noqa: BLE001
        return ""


def _attr(o, *names, default=None):
    for n in names:
        v = getattr(o, n, None)
        if v is not None:
            return v
    return default


# The library's logins it can pick without a password (TplinkRouterProvider.discover), and the ones a person may pick
# on the router's page. Its get_client() is never used: it tries several logins in turn (each a wrong password on the
# router's count) — the reason a router locks itself after a few readings.
SAFE = ("TplinkRouter", "TplinkRouterV1_11", "TplinkRouterSG", "TplinkRouterAX72")


def kinds():
    """The logins the library knows, by name: the four Archer ones first."""
    try:
        from tplinkrouterc6u import TplinkRouterProvider
        names = list(TplinkRouterProvider.get_clients())
    except Exception:                                  # noqa: BLE001 — not installed, or an older one
        names = []
    return list(SAFE) + sorted(n for n in names if n not in SAFE)


def detect(base, timeout=6):
    """(kind, why) — which of the library's logins this router uses, from what it hands out to anyone (no password).
    kind is "" when the library can't tell for sure; the box then asks a person instead of trying passwords."""
    try:
        from tplinkrouterc6u import TplinkRouterProvider
    except Exception as e:                             # noqa: BLE001
        return "", f"the library does not load ({e})"
    if not hasattr(TplinkRouterProvider, "discover"):
        return "", f"this library ({version() or 'old'}) can't tell without a password — update it (Settings)"
    try:
        res = TplinkRouterProvider.discover(base, verify_ssl=False, timeout=timeout)
    except Exception as e:                             # noqa: BLE001
        return "", f"it did not answer the library ({str(e)[:80]})"
    return (getattr(res, "client_name", None) or ""), str(getattr(res, "evidence", "") or "")


def own_guess(base, timeout=6, model=""):
    """(kind, why) from the login keys the router hands out to anyone, read by the box's own client (no password).

    The library leaves an Archer open when its signing key is 512-bit (it shares that with the SG and AX72 logins),
    which is what classic Archers such as the AC1200 (C6, A6) hand out. Their password key tells them apart: 1024-bit
    is the classic login (the box's own), 2048-bit the newer firmware's."""
    from .luci import Client
    if "AX72" in (model or "").upper():
        return "TplinkRouterAX72", f"its page says {model}"
    try:
        c = Client(base, "admin", "", timeout=timeout)
        c.handshake()
    except TPLinkError:
        return "", ""
    except Exception:                                  # noqa: BLE001
        return "", ""
    n = len(str(c.pwd_key[0] or ""))
    if n >= 512:
        return "TplinkRouterV1_11", "a 2048-bit password key (newer Archer firmware)"
    if n == 256:
        return "TplinkRouter", "a 1024-bit password key (the classic Archer login)"
    return "", ""


def _counters(text):
    """The router's answer inside the library's message: errorcode and its tries counters."""
    import re
    code = re.search(r"errorcode['\"]?\s*[:=]\s*['\"]([^'\"]*)", text) or re.search(r"Login failed:\s*([^(;]+)", text)
    nums = {k: int(v) for k, v in re.findall(r"(failureCount|attemptsAllowed|remainTime)['\"]?\s*[:=]\s*['\"]?(-?\d+)", text)}
    return (code.group(1).strip() if code else ""), nums


def translate(e, logging_in=True):
    """The library's exception → the box's own (luci.py), with the router's counters when it gave them."""
    from .luci import refusal
    if isinstance(e, TPLinkError):
        return e
    text = str(e)
    low = text.lower()
    try:
        import requests
        offline = isinstance(e, (requests.ConnectionError, requests.Timeout))
    except Exception:                                  # noqa: BLE001
        offline = False
    if offline or "timed out" in low or "connection" in low and "refused" in low or "max retries" in low:
        return TPLinkError(f"It does not answer the library: {text[:120]}")
    code, n = _counters(text)
    if code or n:
        out = refusal(code or "login", n.get("attemptsAllowed"), n.get("failureCount"), n.get("remainTime"))
    elif logging_in:
        out = LoginRefused(f"The library could not log in: {text}"[:240])
    else:
        return TPLinkError(f"The library: {text}"[:240])
    out.tried = logging_in
    if isinstance(out, (LoginRefused, Locked)) and str(out).startswith(("Wrong password", "The router locked")):
        out.args = (f"{out} (the library: {code or 'no reason given'})",)
    return out


class LibClient:
    """One of the library's routers, picked without a password (detect) or by a person (kind), logged in once."""

    def __init__(self, base, username="admin", password="", timeout=10, kind="", model=""):
        self.base, self.username, self.password, self.timeout = base, username or "admin", password or "", timeout
        self.kind, self.model = kind or "", model or ""
        self.guessed = False
        self.r = None
        self.open = False

    def _make(self):
        import tplinkrouterc6u as m
        kind, why = (self.kind, "picked on its page") if self.kind else detect(self.base, timeout=min(self.timeout, 6))
        if not kind:                                   # the library left it open: read its keys ourselves
            k2, why2 = own_guess(self.base, timeout=min(self.timeout, 6), model=self.model)
            if k2:
                kind, why, self.guessed = k2, why2, True
        cls = getattr(m, kind, None) if kind else None
        if cls is None:
            raise NotThisKind(("The library can't tell which login this router uses without trying passwords"
                               + (f" ({why})" if why else "") + ", and each wrong guess counts towards locking it. "
                               "Pick it on the router's page (Login kind): TplinkRouter for most Archers, "
                               "TplinkRouterV1_11 for newer firmware — or switch the library off to use the box's own."
                               ) if not kind else f"The library has no {kind!r} — pick another login kind on its page.")
        self.kind = kind
        try:
            self.r = cls(self.base, self.password, self.username, None, False, self.timeout)
        except TypeError:                              # an older library
            self.r = cls(self.base, self.password, self.username)
        if hasattr(self.r, "_retry_login_on_403"):
            self.r._retry_login_on_403 = False         # a second login after a 403 would be a second wrong try

    def login(self):
        if self.open:
            return
        if self.r is None:
            self._make()
        try:
            self.r.authorize()
        except Exception as e:                         # noqa: BLE001 — the library's own exceptions
            out = translate(e)
            if self.guessed and isinstance(out, LoginRefused):
                out.args = (f"{out} If the password is right, this router may want another login: pick its Login "
                            f"kind on its page (the box went by its keys: {self.kind}).",)
            raise out
        self.open = True

    def logout(self):
        if self.open:
            try:
                self.r.logout()
            except Exception:                          # noqa: BLE001
                pass
            self.open = False

    def inventory(self):
        fw = self.r.get_firmware()
        st = self.r.get_status()
        devices = _attr(st, "devices", default=[]) or []
        clients = [{"mac": str(_attr(d, "macaddr", "mac", default="")).lower().replace("-", ":"),
                    "ip": str(_attr(d, "ipaddr", "ip", default="") or ""),
                    "name": str(_attr(d, "hostname", "name", default="") or ""),
                    "via": str(getattr(_attr(d, "type", default=""), "name", _attr(d, "type", default="")) or "").lower()}
                   for d in devices]

        def on(*names):
            v = _attr(st, *names)
            return None if v is None else bool(v)
        wifi = {k: on(*n) for k, n in (("2g", ("wifi_2g_enable",)), ("5g", ("wifi_5g_enable",)),
                                        ("6g", ("wifi_6g_enable",)), ("guest2g", ("guest_2g_enable",)),
                                        ("guest5g", ("guest_5g_enable",))) if on(*n) is not None}
        cpu, mem = _attr(st, "cpu_usage"), _attr(st, "mem_usage")
        return {"model": str(_attr(fw, "model", default="") or ""),
                "hardware": str(_attr(fw, "hardware_version", default="") or ""),
                "firmware": str(_attr(fw, "firmware_version", default="") or ""),
                "info": {"wan_ip": str(_attr(st, "wan_ipv4_addr", default="") or ""),
                         "lan_ip": str(_attr(st, "lan_ipv4_addr", default="") or ""),
                         "wan_mac": str(_attr(st, "wan_macaddr", default="") or "").lower().replace("-", ":"),
                         "lan_mac": str(_attr(st, "lan_macaddr", default="") or "").lower().replace("-", ":"),
                         "gateway": str(_attr(st, "wan_ipv4_gateway", default="") or ""),
                         "uptime": _attr(st, "wan_ipv4_uptime", default="") or "",
                         "cpu": round(cpu * 100) if isinstance(cpu, float) and cpu <= 1 else cpu,
                         "mem": round(mem * 100) if isinstance(mem, float) and mem <= 1 else mem,
                         "wifi": wifi, "ssid": {}, "mode": "",
                         "clients": _attr(st, "clients_total", default=len(clients))},
                "clients": clients}

    def set_wifi(self, band, on):
        from tplinkrouterc6u import Connection
        name = {"2g": "HOST_2G", "5g": "HOST_5G", "6g": "HOST_6G", "guest2g": "GUEST_2G", "guest": "GUEST_2G",
                "guest5g": "GUEST_5G"}.get(band)
        if not name or not hasattr(Connection, name):
            raise TPLinkError(f"Wi-Fi {band}? 2g, 5g, 6g, guest2g or guest5g.")
        self.r.set_wifi(getattr(Connection, name), bool(on))

    def reboot(self):
        self.r.reboot()
