"""Find cameras on the networks: ONVIF WS-Discovery (every ONVIF camera answers a multicast probe), the box's
neighbour table and the Devices inventory, then a quick look at the usual camera ports."""
import concurrent.futures
import re
import socket
import struct
import time
import uuid
import xml.etree.ElementTree as ET
from urllib.parse import unquote

from . import brands

MCAST = ("239.255.255.250", 3702)
PROBE = ('<?xml version="1.0" encoding="UTF-8"?><e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" '
         'xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
         'xmlns:dn="http://www.onvif.org/ver10/network/wsdl"><e:Header><w:MessageID>uuid:{id}</w:MessageID>'
         '<w:To e:mustUnderstand="true">urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>'
         '<w:Action e:mustUnderstand="true">http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action></e:Header>'
         '<e:Body><d:Probe>{types}</d:Probe></e:Body></e:Envelope>')
CAMERA_PORTS = {554: "RTSP", 8554: "RTSP", 80: "Web", 8000: "Hikvision SDK", 37777: "Dahua", 34567: "XMEye DVR",
                9000: "Reolink", 88: "Foscam", 2020: "Tapo ONVIF", 7441: "UniFi RTSPS"}


def _local_addresses():
    out = []
    try:
        import psutil
        for name, addrs in psutil.net_if_addrs().items():
            if name == "lo" or name.startswith(("docker", "veth", "ehslab", "lb")):
                continue
            for a in addrs:
                if a.family == socket.AF_INET and not a.address.startswith("127."):
                    out.append(a.address)
    except Exception:
        pass
    return out or ["0.0.0.0"]


def parse_match(data, sender):
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return None
    vals = {}
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag in ("XAddrs", "Scopes", "Address", "Types") and el.text:
            vals.setdefault(tag, el.text.strip())
    if "XAddrs" not in vals:
        return None
    scopes = vals.get("Scopes", "").split()
    sc = {}
    for s in scopes:
        m = re.match(r"onvif://www\.onvif\.org/(\w+)/(.+)$", s)
        if m:
            sc.setdefault(m.group(1).lower(), unquote(m.group(2)).replace("_", " "))
    xaddr = next((x for x in vals["XAddrs"].split() if "://" in x and not x.startswith("http://[")), vals["XAddrs"].split()[0])
    m = re.match(r"https?://([^/:]+)(?::(\d+))?", xaddr)
    host = m.group(1) if m else sender
    port = int(m.group(2)) if m and m.group(2) else 80
    name = sc.get("name", "")
    hw = sc.get("hardware", "")
    return {"ip": host if not host.startswith("169.254") else sender, "onvif_port": port, "xaddr": xaddr,
            "name": name, "hardware": hw, "location": sc.get("location", ""), "urn": vals.get("Address", ""),
            "brand": brands.guess_from_text(f"{name} {hw} {sc.get('mfr', '')} {vals.get('Scopes', '')}") or "onvif",
            "onvif": True, "via": "onvif"}


def ws_discovery(wait=3.0):
    found = {}
    socks = []
    for addr in _local_addresses():
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            if addr != "0.0.0.0":
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(addr))
                s.bind((addr, 0))
            s.setblocking(False)
            for types in ("<d:Types>dn:NetworkVideoTransmitter</d:Types>", ""):
                s.sendto(PROBE.format(id=uuid.uuid4(), types=types).encode(), MCAST)
            socks.append(s)
        except OSError:
            continue
    end = time.monotonic() + wait
    while socks and time.monotonic() < end:
        import select
        r, _, _ = select.select(socks, [], [], max(0.05, end - time.monotonic()))
        for s in r:
            try:
                data, (ip, _port) = s.recvfrom(65535)
            except OSError:
                continue
            m = parse_match(data, ip)
            if m and m["ip"] not in found:
                found[m["ip"]] = m
    for s in socks:
        s.close()
    return list(found.values())


def _port_open(ip, port, timeout=0.5):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def scan_hosts(hosts, ports=tuple(CAMERA_PORTS)):
    """Which camera ports answer on each address (in parallel, half a second each)."""
    out = {}
    jobs = [(h, p) for h in hosts for p in ports]
    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
        for (h, p), ok in zip(jobs, ex.map(lambda hp: _port_open(*hp), jobs)):
            if ok:
                out.setdefault(h, []).append(p)
    return out


def neighbours():
    try:
        from agent.client import call
        return call("neighbors", timeout=10) or []
    except Exception:
        return []


def discover(wait=3.0, scan=True):
    """Everything that looks like a camera, best first; cameras already added are marked."""
    from apps.devices.services.oui import vendor

    from .models import Camera
    found = {c["ip"]: c for c in ws_discovery(wait)}
    known = {c.host: c for c in Camera.objects.exclude(host="")}
    macs = {n["ip"]: (n.get("mac") or "").upper() for n in neighbours()}
    try:
        from apps.devices.models import Device
        for d in Device.objects.filter(kind="camera").exclude(ip=None):
            macs.setdefault(d.ip, (d.mac or "").upper())
            found.setdefault(d.ip, {"ip": d.ip, "name": d.name, "brand": brands.guess_from_text(f"{d.vendor} {d.model}")
                                    or brands.guess_from_mac(d.mac) or "onvif", "via": "devices", "onvif": False})
    except Exception:
        pass
    if scan:
        candidates = [ip for ip in macs if ip not in found]
        for ip, ports in scan_hosts(candidates[:254], (554, 8554, 37777, 34567, 8000, 88, 2020)).items():
            if any(p in ports for p in (554, 8554, 37777, 34567, 2020)):
                found[ip] = {"ip": ip, "name": "", "brand": brands.guess_from_mac(macs.get(ip)) or "generic_rtsp",
                             "via": "scan", "onvif": False, "ports": ports}
    for ip, c in found.items():
        mac = macs.get(ip, "")
        c["mac"] = mac
        c["vendor"] = vendor(mac) if mac else ""
        if c.get("brand") in ("onvif", "generic_rtsp", "", None):
            c["brand"] = brands.guess_from_mac(mac) or brands.guess_from_text(c.get("vendor", "")) or c.get("brand") or "onvif"
        cam = known.get(ip)
        c["added"] = bool(cam)
        c["camera"] = str(cam.pk) if cam else None
    return sorted(found.values(), key=lambda c: (c["added"], not c.get("onvif"), tuple(int(x) for x in c["ip"].split(".")
                                                                                       if x.isdigit())))


def ip_sort_key(ip):
    try:
        return struct.unpack("!I", socket.inet_aton(ip))[0]
    except OSError:
        return 0
