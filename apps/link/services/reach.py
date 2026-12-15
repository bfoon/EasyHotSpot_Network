"""
How can a phone reach this box?  Finds out and fixes what it can:

  * LAN         the box's office / management addresses (phone on the same network)
  * public      the WAN address when it is a real public address, or the router's public address after
                opening the port with NAT-PMP / UPnP-IGD (most home and office routers)
  * STUN        what the internet sees, and whether the NAT is "symmetric" (then only a relay works)
  * relay       when none of the above works (carrier NAT, 4G routers)

Stdlib only (sockets), no root needed.
"""
import ipaddress
import logging
import os
import re
import socket
import struct
import time
import urllib.request
from xml.etree import ElementTree

log = logging.getLogger("ehs.link")
STUN_SERVERS = [("stun.l.google.com", 19302), ("stun.cloudflare.com", 3478), ("stun1.l.google.com", 19302)]


def classify(ip):
    """public | cgnat | private | none"""
    try:
        a = ipaddress.IPv4Address(ip)
    except (ValueError, TypeError):
        return "none"
    if a in ipaddress.IPv4Network("100.64.0.0/10"):
        return "cgnat"
    if a.is_private or a.is_loopback or a.is_link_local:
        return "private"
    return "public"


# ------------------------------------------------------------------ local facts
def iface_ipv4(name):
    try:
        import psutil
        for a in psutil.net_if_addrs().get(name, []):
            if a.family == socket.AF_INET:
                return a.address
    except Exception:
        pass
    return None


def wan_ifaces():
    try:
        from apps.network.models import WanLink
        return [(w.name, w.iface) for w in WanLink.objects.filter(enabled=True).order_by("priority")]
    except Exception:
        return []


def lan_addresses():
    """Addresses of the box on office / management networks (where a phone on Wi-Fi may be)."""
    out = []
    try:
        from apps.network.models import Network
        for n in Network.objects.filter(zone__in=("lan", "mgmt")):
            ip = iface_ipv4(n.iface) or str(ipaddress.IPv4Interface(n.cidr).ip)
            out.append({"network": n.name, "ip": ip})
    except Exception:
        pass
    return out


def default_gateway(iface=None):
    try:
        with open("/proc/net/route") as f:
            for line in f.readlines()[1:]:
                p = line.split()
                if p[1] == "00000000" and (iface is None or p[0] == iface):
                    return socket.inet_ntoa(struct.pack("<L", int(p[2], 16)))
    except (OSError, IndexError, ValueError):
        pass
    return None


# ------------------------------------------------------------------ STUN (RFC 5389)
def stun(server, sock=None, timeout=2.0):
    own = sock is None
    s = sock or socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    tid = os.urandom(12)
    try:
        s.sendto(struct.pack(">HHI", 0x0001, 0, 0x2112A442) + tid, server)
        while True:
            data, _ = s.recvfrom(2048)
            if data[8:20] == tid:
                break
        pos = 20
        while pos + 4 <= len(data):
            t, ln = struct.unpack(">HH", data[pos:pos + 4])
            v = data[pos + 4:pos + 4 + ln]
            if t in (0x0020, 0x0001) and len(v) >= 8:
                port = struct.unpack(">H", v[2:4])[0]
                ip = v[4:8]
                if t == 0x0020:                           # XOR-MAPPED-ADDRESS
                    port ^= 0x2112
                    ip = bytes(a ^ b for a, b in zip(ip, struct.pack(">I", 0x2112A442)))
                return socket.inet_ntoa(ip), port
            pos += 4 + ln + (-ln % 4)
    except (OSError, socket.timeout, struct.error):
        return None
    finally:
        if own:
            s.close()
    return None


def nat_probe(local_ip=None):
    """Public address + NAT behaviour, seen from two STUN servers through ONE socket."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        if local_ip:
            try:
                s.bind((local_ip, 0))
            except OSError:
                pass
        seen = []
        for host, port in STUN_SERVERS:
            try:
                addr = (socket.gethostbyname(host), port)
            except OSError:
                continue
            r = stun(addr, s)
            if r:
                seen.append(r)
            if len(seen) == 2:
                break
    finally:
        s.close()
    if not seen:
        return {"ok": False}
    ips = {x[0] for x in seen}
    ports = {x[1] for x in seen}
    return {"ok": True, "public_ip": seen[0][0], "symmetric": len(seen) == 2 and (len(ports) > 1 or len(ips) > 1),
            "samples": [f"{a}:{b}" for a, b in seen]}


# ------------------------------------------------------------------ NAT-PMP (RFC 6886)
def natpmp_map(gateway, port, lifetime=7200, timeout=1.5, proto="UDP"):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(struct.pack(">BB", 0, 0), (gateway, 5351))
        data, _ = s.recvfrom(16)
        if len(data) < 12 or struct.unpack(">H", data[2:4])[0] != 0:
            return None
        public_ip = socket.inet_ntoa(data[8:12])
        op = 2 if proto.upper() == "TCP" else 1                                            # 1 = UDP, 2 = TCP
        s.sendto(struct.pack(">BBHHHI", 0, op, 0, port, port, lifetime), (gateway, 5351))
        data, _ = s.recvfrom(16)
        if len(data) < 16 or struct.unpack(">H", data[2:4])[0] != 0:
            return None
        ext = struct.unpack(">H", data[10:12])[0]
        return {"method": "NAT-PMP", "public_ip": public_ip, "port": ext}
    except (OSError, socket.timeout, struct.error):
        return None
    finally:
        s.close()


# ------------------------------------------------------------------ UPnP IGD
def _ssdp(local_ip, timeout=2.0):
    msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\n"
           "ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n\r\n").encode()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.settimeout(timeout)
    found = []
    try:
        if local_ip:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local_ip))
            s.bind((local_ip, 0))
        s.sendto(msg, ("239.255.255.250", 1900))
        end = time.time() + timeout
        while time.time() < end:
            data, _ = s.recvfrom(4096)
            m = re.search(rb"(?im)^location:\s*(\S+)", data)
            if m:
                found.append(m.group(1).decode())
    except (OSError, socket.timeout):
        pass
    finally:
        s.close()
    return found


def _soap(url, service, action, args, timeout=4):
    body = (f'<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            f's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><u:{action} xmlns:u="{service}">'
            + "".join(f"<{k}>{v}</{k}>" for k, v in args) + f"</u:{action}></s:Body></s:Envelope>")
    req = urllib.request.Request(url, data=body.encode(), headers={
        "Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{service}#{action}"'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode(errors="replace")


def upnp_map(local_ip, port, lifetime=7200, proto="UDP", what="EasyHotSpot phone app"):
    for loc in _ssdp(local_ip)[:3]:
        try:
            with urllib.request.urlopen(loc, timeout=3) as r:
                xml = r.read()
            root = ElementTree.fromstring(xml)
            ns = {"d": "urn:schemas-upnp-org:device-1-0"}
            base = loc.split("/", 3)
            base = f"{base[0]}//{base[2]}"
            for svc in root.iter("{urn:schemas-upnp-org:device-1-0}service"):
                stype = svc.findtext("d:serviceType", default="", namespaces=ns)
                if "WANIPConnection" not in stype and "WANPPPConnection" not in stype:
                    continue
                ctrl = svc.findtext("d:controlURL", default="", namespaces=ns)
                url = ctrl if ctrl.startswith("http") else base + ("" if ctrl.startswith("/") else "/") + ctrl
                _soap(url, stype, "AddPortMapping", [
                    ("NewRemoteHost", ""), ("NewExternalPort", port), ("NewProtocol", proto.upper()),
                    ("NewInternalPort", port), ("NewInternalClient", local_ip), ("NewEnabled", 1),
                    ("NewPortMappingDescription", what), ("NewLeaseDuration", lifetime)])
                out = _soap(url, stype, "GetExternalIPAddress", [])
                m = re.search(r"<NewExternalIPAddress>([^<]+)<", out)
                return {"method": "UPnP", "public_ip": m.group(1) if m else "", "port": port}
        except Exception as exc:              # routers answer in many creative ways
            log.info("UPnP via %s: %s", loc, exc)
    return None


# ------------------------------------------------------------------ the whole picture
def check(port, try_portmap=True, public_host=""):
    """Returns {"paths": [...], "wan": [...], "nat": {...}, "portmap": {...}, "summary": "..."}"""
    res = {"at": int(time.time()), "wan": [], "lan": lan_addresses(), "paths": []}
    wans = wan_ifaces()
    first_ip = None
    for name, iface in wans:
        ip = iface_ipv4(iface)
        res["wan"].append({"name": name, "iface": iface, "ip": ip, "kind": classify(ip)})
        first_ip = first_ip or ip
    nat = nat_probe(first_ip)
    res["nat"] = nat
    public_ip = nat.get("public_ip") if nat.get("ok") else None
    pm = None
    direct_public = any(w["kind"] == "public" for w in res["wan"])
    if try_portmap and first_ip and not direct_public:
        gw = default_gateway(wans[0][1]) if wans else default_gateway()
        pm = (natpmp_map(gw, port) if gw else None) or upnp_map(first_ip, port)
    res["portmap"] = pm or {}
    for lan in res["lan"]:
        res["paths"].append({"kind": "lan", "endpoint": f"{lan['ip']}:{port}", "note": f"on {lan['network']}"})
    if public_host:
        res["paths"].append({"kind": "public", "endpoint": f"{public_host}:{port}", "note": "your public name"})
    elif direct_public:
        w = next(w for w in res["wan"] if w["kind"] == "public")
        res["paths"].append({"kind": "public", "endpoint": f"{w['ip']}:{port}", "note": f"{w['name']} has a public address"})
    elif pm and classify(pm.get("public_ip")) == "public" and (not public_ip or pm["public_ip"] == public_ip):
        res["paths"].append({"kind": "public", "endpoint": f"{pm['public_ip']}:{pm['port']}",
                             "note": f"port opened on the ISP router ({pm['method']})"})
    if public_ip and classify(public_ip) == "public" and not any(p["kind"] == "public" for p in res["paths"]):
        res["blocked_reason"] = ("The ISP router did not open the port" if not pm else
                                 "Carrier NAT: the router's address is not the internet address")
    res["summary"] = ("direct" if any(p["kind"] == "public" for p in res["paths"]) else
                      "relay-needed" if nat.get("ok") else "offline")
    return res
