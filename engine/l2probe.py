"""Two small questions asked on the wire (raw Ethernet, so nothing else on the box gets in the way):

arp_probe(iface, ip)     is this address in use?  An ARP "who has" sent from 0.0.0.0 (duplicate-address style:
                         nobody's ARP cache learns anything from it) — any answer means taken.
dhcp_probe(iface)        which DHCP servers answer here?  A DHCPDISCOVER (never followed by a request, so nothing
                         is leased) — every server that offers an address is listed with what it hands out.

Both need root (the agent) and an AF_PACKET socket; build/parse helpers are pure and tested on their own.
"""
import os
import select
import socket
import struct
import time

ETH_P_ARP, ETH_P_IP = 0x0806, 0x0800
BCAST = b"\xff" * 6


def _mac_of(iface):
    with open(f"/sys/class/net/{iface}/address") as f:
        return bytes.fromhex(f.read().strip().replace(":", ""))


def _fmt(mac):
    return ":".join(f"{b:02x}" for b in mac)


def _sock(iface, proto):
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(proto))
    s.bind((iface, proto))
    return s


# ---------------------------------------------------------------- ARP
def arp_request(src_mac, target_ip):
    eth = BCAST + src_mac + struct.pack("!H", ETH_P_ARP)
    arp = struct.pack("!HHBBH6s4s6s4s", 1, ETH_P_IP, 6, 4, 1, src_mac, b"\0\0\0\0", b"\0" * 6,
                      socket.inet_aton(target_ip))
    return eth + arp


def arp_reply_from(frame, target_ip):
    """The MAC that answered for target_ip, or None."""
    if len(frame) < 42 or frame[12:14] != b"\x08\x06":
        return None
    op = struct.unpack("!H", frame[20:22])[0]
    sha, spa = frame[22:28], frame[28:32]
    if spa == socket.inet_aton(target_ip) and op in (1, 2):
        return _fmt(sha)
    return None


def arp_probe(iface, ip, tries=2, wait=1.0):
    """→ the MAC using `ip` on `iface`, or "" when nobody answered (free)."""
    me = _mac_of(iface)
    s = _sock(iface, ETH_P_ARP)
    try:
        for _ in range(tries):
            s.send(arp_request(me, ip))
            end = time.monotonic() + wait
            while time.monotonic() < end:
                r, _, _ = select.select([s], [], [], max(0.0, end - time.monotonic()))
                if not r:
                    break
                mac = arp_reply_from(s.recv(2048), ip)
                if mac and mac != _fmt(me):
                    return mac
    finally:
        s.close()
    return ""


def arp_scan(iface, ips, wait=1.2):
    """Ask for many addresses at once → {ip: mac} for those that answered (the rest look free)."""
    me = _mac_of(iface)
    want = {socket.inet_aton(ip): ip for ip in ips}
    s = _sock(iface, ETH_P_ARP)
    seen = {}
    try:
        for _ in range(2):
            for ip in want.values():
                if ip not in seen:
                    s.send(arp_request(me, ip))
            end = time.monotonic() + wait / 2
            while time.monotonic() < end:
                r, _, _ = select.select([s], [], [], max(0.0, end - time.monotonic()))
                if not r:
                    break
                f = s.recv(2048)
                if len(f) >= 42 and f[12:14] == b"\x08\x06" and f[28:32] in want and f[22:28] != me:
                    seen[want[f[28:32]]] = _fmt(f[22:28])
    finally:
        s.close()
    return seen


# ---------------------------------------------------------------- DHCP
def _csum(data):
    if len(data) % 2:
        data += b"\0"
    s = sum(struct.unpack(f"!{len(data) // 2}H", data))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return ~s & 0xFFFF


def discover(src_mac, xid):
    """An Ethernet frame carrying a DHCPDISCOVER (broadcast reply asked for)."""
    opts = bytes([53, 1, 1,                         # DISCOVER
                  55, 6, 1, 3, 6, 15, 51, 54,       # ask: mask, router, DNS, domain, lease, server id
                  255])
    bootp = struct.pack("!BBBBIHH4s4s4s4s16s64s128s", 1, 1, 6, 0, xid, 0, 0x8000, b"\0" * 4, b"\0" * 4,
                        b"\0" * 4, b"\0" * 4, src_mac + b"\0" * 10, b"\0" * 64, b"\0" * 128)
    payload = bootp + b"\x63\x82\x53\x63" + opts
    payload += b"\0" * max(0, 300 - len(payload))
    udp_len = 8 + len(payload)
    src, dst = b"\0\0\0\0", b"\xff\xff\xff\xff"
    pseudo = src + dst + struct.pack("!BBH", 0, 17, udp_len)
    udp = struct.pack("!HHHH", 68, 67, udp_len, 0) + payload
    udp = udp[:6] + struct.pack("!H", _csum(pseudo + udp) or 0xFFFF) + udp[8:]
    ip = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + udp_len, xid & 0xFFFF, 0, 64, 17, 0, src, dst)
    ip = ip[:10] + struct.pack("!H", _csum(ip)) + ip[12:]
    return BCAST + src_mac + struct.pack("!H", ETH_P_IP) + ip + udp


def parse_offer(frame, xid):
    """An OFFER for our xid → {server, mac, offered, netmask, router, dns, lease}, else None."""
    if len(frame) < 14 + 20 + 8 + 240 or frame[12:14] != b"\x08\x00":
        return None
    ihl = (frame[14] & 0x0F) * 4
    if frame[14 + 9] != 17:
        return None
    u = 14 + ihl
    sport, dport = struct.unpack("!HH", frame[u:u + 4])
    if sport != 67 or dport != 68:
        return None
    b = frame[u + 8:]
    if b[0] != 2 or struct.unpack("!I", b[4:8])[0] != xid or b[236:240] != b"\x63\x82\x53\x63":
        return None
    opts, i = {}, 240
    while i < len(b) and b[i] != 255:
        if b[i] == 0:
            i += 1
            continue
        t, ln = b[i], b[i + 1]
        opts[t] = b[i + 2:i + 2 + ln]
        i += 2 + ln
    if opts.get(53) != b"\x02":
        return None
    ips = lambda v: [socket.inet_ntoa(v[k:k + 4]) for k in range(0, len(v) - 3, 4)]   # noqa: E731
    sender = socket.inet_ntoa(frame[14 + 12:14 + 16])
    return {"server": (ips(opts[54]) or [sender])[0] if 54 in opts else sender, "from": sender,
            "mac": _fmt(frame[6:12]), "offered": socket.inet_ntoa(b[16:20]),
            "netmask": (ips(opts.get(1, b"")) or [""])[0], "router": (ips(opts.get(3, b"")) or [""])[0],
            "dns": ips(opts.get(6, b"")), "lease": struct.unpack("!I", opts[51])[0] if len(opts.get(51, b"")) == 4 else 0}


def dhcp_probe(iface, wait=4.5):
    """Every DHCP server that answers on `iface` (one per server address)."""
    me = _mac_of(iface)
    xid = struct.unpack("!I", os.urandom(4))[0]
    s = _sock(iface, ETH_P_IP)
    found = {}
    try:
        s.send(discover(me, xid))
        start = time.monotonic()
        end, again = start + wait, start + min(1.0, wait / 3)
        while True:
            now = time.monotonic()
            if again and now >= again:
                s.send(discover(me, xid))          # once more: a server may miss the first one (link just up)
                again = None
            if now >= end:
                break
            r, _, _ = select.select([s], [], [], max(0.0, min(end, again or end) - now))
            if r:
                o = parse_offer(s.recv(4096), xid)
                if o:
                    found.setdefault(o["server"], o)
    finally:
        s.close()
    return list(found.values())
