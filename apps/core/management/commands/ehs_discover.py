"""EHS Connect discovery (UDP 5680) — the desktop app finds boxes the way WinBox finds MikroTiks.

    the app → broadcast  {"ehs": "who"}            the box → the app   {"ehs": "here", …identity}
    the box → broadcast  {"ehs": "here", …}         every 30 s on each of its networks (but hotspot ones)

Answers carry only who the box is (apps/core/desktop.identity: name, id, version, addresses, TLS fingerprint) —
never anything secret. The box's firewall lets 5680 in from private addresses on its own (non-hotspot) networks
only, so customers on the Wi-Fi never see it.
"""
import ipaddress
import json
import socket
import time

from django.core.management.base import BaseCommand

PORT = 5680
EVERY = 30


def _nets():
    """[(iface, address, broadcast, mac)] of the box's IPv4 networks, hotspot networks left out."""
    import psutil
    hs = set()
    try:
        from apps.network.models import Network
        hs = set(Network.objects.filter(zone="hotspot").values_list("iface", flat=True))
    except Exception:                                       # noqa: BLE001
        pass
    out = []
    for name, addrs in psutil.net_if_addrs().items():
        if name == "lo" or name in hs or name.startswith(("ehs-p", "wg", "tun", "docker", "veth")):
            continue
        mac = next((a.address for a in addrs if a.family == psutil.AF_LINK), "")
        for a in addrs:
            if a.family != socket.AF_INET or not a.netmask:
                continue
            try:
                n = ipaddress.IPv4Interface(f"{a.address}/{a.netmask}")
            except ValueError:
                continue
            if n.ip.is_loopback or n.ip.is_link_local:
                continue
            out.append((name, str(n.ip), str(n.network.broadcast_address), mac, str(n.network)))
    return out


def _message(nets):
    from apps.core.desktop import identity
    me = identity()
    me.update({"ehs": "here", "addrs": [{"iface": i, "ip": ip, "net": net, "mac": mac} for i, ip, _b, mac, net in nets]})
    return me


class Command(BaseCommand):
    help = "Answer EHS Connect (the desktop app) on UDP 5680 and announce the box every 30 seconds."

    def handle(self, *a, **o):
        from django.db import close_old_connections
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.bind(("0.0.0.0", PORT))
        s.settimeout(1.0)
        last, nets, msg = 0.0, [], {}
        while True:
            now = time.time()
            if now - last >= EVERY:
                close_old_connections()
                try:
                    nets = _nets()
                    msg = _message(nets)
                    raw = json.dumps(msg).encode()
                    for _i, _ip, bcast, _m, _n in nets:
                        try:
                            s.sendto(raw, (bcast, PORT))
                        except OSError:
                            pass
                except Exception as e:                      # noqa: BLE001 — never stops answering
                    self.stderr.write(f"announce: {e}")
                last = now
            try:
                data, peer = s.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                time.sleep(1)
                continue
            try:
                q = json.loads(data[:2048])
            except ValueError:
                continue
            if not isinstance(q, dict) or q.get("ehs") != "who":
                continue
            try:
                src = ipaddress.ip_address(peer[0])
            except ValueError:
                continue
            if not (src.is_private or src.is_loopback):     # never answers the internet
                continue
            try:
                s.sendto(json.dumps(msg or _message(_nets())).encode(), peer)
            except OSError:
                pass
