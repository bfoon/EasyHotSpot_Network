"""The same jobs through the open-source tplinkrouterc6u library (github.com/AlexandrErohin/TP-Link-Archer-C6U):
200+ TP-Link and Mercusys models — Archer, TL-WR, MR/VR/EX, Deco, RE, CPE.

It is GPLv3, so the box does not ship it: the owner installs it on a box (Devices › TP-Link fleet › Settings, or
`ehs tplink library install`) and switches it on. Until then the box's own code (luci.py) is used.
"""
from __future__ import annotations

from .luci import LoginRefused, Locked, TPLinkError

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


class LibClient:
    def __init__(self, base, username="admin", password="", timeout=10):
        from tplinkrouterc6u import TplinkRouterProvider
        try:
            self.r = TplinkRouterProvider.get_client(base, password, username=username, verify_ssl=False,
                                                     timeout=timeout)
        except TypeError:                              # an older library
            self.r = TplinkRouterProvider.get_client(base, password)
        self.open = False

    def login(self):
        try:
            self.r.authorize()
            self.open = True
        except Exception as e:                         # noqa: BLE001 — the library's own exceptions
            text = str(e).lower()
            if "password" in text or "login" in text or "auth" in text:
                raise LoginRefused(f"The library could not log in: {e}"[:200])
            if "attempt" in text or "lock" in text:
                raise Locked(str(e)[:200])
            raise TPLinkError(f"The library: {e}"[:200])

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
