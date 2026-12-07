"""A small asynchronous DHCPv4 client (RFC 2131) that works on a socket inside a device namespace."""
import asyncio
import ipaddress
import os
import random
import socket
import struct
import time

MAGIC = b"\x63\x82\x53\x63"
DISCOVER, OFFER, REQUEST, DECLINE, ACK, NAK, RELEASE = 1, 2, 3, 4, 5, 6, 7


class DHCPError(Exception):
    pass


def mac_bytes(mac):
    return bytes(int(x, 16) for x in mac.split(":"))


def _opt(code, data):
    return bytes([code, len(data)]) + data


def build(msg_type, xid, mac, *, ciaddr="0.0.0.0", requested=None, server=None, hostname=None,
          vendor=None, secs=0, broadcast=True):
    hdr = struct.pack("!BBBBIHH4s4s4s4s16s64s128s", 1, 1, 6, 0, xid, secs, 0x8000 if broadcast else 0,
                      socket.inet_aton(ciaddr), b"\0" * 4, b"\0" * 4, b"\0" * 4,
                      mac_bytes(mac) + b"\0" * 10, b"", b"")
    opts = _opt(53, bytes([msg_type])) + _opt(61, b"\x01" + mac_bytes(mac))
    if requested:
        opts += _opt(50, socket.inet_aton(requested))
    if server:
        opts += _opt(54, socket.inet_aton(server))
    if hostname:
        opts += _opt(12, hostname.encode()[:60])
    if vendor:
        opts += _opt(60, vendor.encode()[:60])
    if msg_type in (DISCOVER, REQUEST):
        opts += _opt(55, bytes([1, 3, 6, 15, 28, 51, 54, 58, 59, 114]))   # 114 = captive portal (RFC 8910)
    return hdr + MAGIC + opts + b"\xff"


def parse(pkt):
    if len(pkt) < 240 or pkt[236:240] != MAGIC:
        return None
    xid = struct.unpack("!I", pkt[4:8])[0]
    out = {"xid": xid, "yiaddr": socket.inet_ntoa(pkt[16:20]), "chaddr": ":".join(f"{b:02x}" for b in pkt[28:34])}
    i, opts = 240, {}
    while i < len(pkt):
        c = pkt[i]
        if c == 255:
            break
        if c == 0:
            i += 1
            continue
        ln = pkt[i + 1]
        opts[c] = pkt[i + 2:i + 2 + ln]
        i += 2 + ln
    out["type"] = opts.get(53, b"\0")[0]
    ip4 = lambda b: socket.inet_ntoa(b[:4]) if b and len(b) >= 4 else None
    out["mask"] = ip4(opts.get(1))
    out["router"] = ip4(opts.get(3))
    dns = opts.get(6) or b""
    out["dns"] = [socket.inet_ntoa(dns[j:j + 4]) for j in range(0, len(dns) - 3, 4)]
    out["server"] = ip4(opts.get(54))
    out["lease"] = struct.unpack("!I", opts[51][:4])[0] if 51 in opts and len(opts[51]) >= 4 else None
    out["captive_url"] = opts.get(114, b"").decode(errors="replace").strip('"') or None
    out["domain"] = opts.get(15, b"").decode(errors="replace") or None
    return out


class Lease:
    def __init__(self, ack, offered_at):
        self.ip = ack["yiaddr"]
        self.mask = ack["mask"] or "255.255.255.0"
        self.router = ack["router"]
        self.dns = ack["dns"] or ([ack["router"]] if ack["router"] else [])
        self.server = ack["server"]
        self.lease = ack["lease"] or 3600
        self.captive_url = ack["captive_url"]
        self.obtained = offered_at

    @property
    def prefix(self):
        return ipaddress.IPv4Network(f"0.0.0.0/{self.mask}").prefixlen

    def as_dict(self):
        return {"ip": self.ip, "prefix": self.prefix, "router": self.router, "dns": self.dns,
                "server": self.server, "lease": self.lease, "captive_url": self.captive_url}


from .netns import udp68 as _udp68   # noqa: E402  (kept importable as dhcp._udp68)


class Seen:
    """What reached the device while it waited — for a precise failure reason."""
    def __init__(self):
        self.mine = self.others = 0


async def _exchange(ep, pkt, xid, want, timeout, dest=("255.255.255.255", 67), rx=None, seen=None):
    await ep.sendto(pkt, dest)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    src = rx or ep
    while True:
        left = deadline - loop.time()
        if left <= 0:
            return None
        data = await src.recv(left)
        if data is None:
            return None
        r = parse(data)
        if not r:
            continue
        if seen is not None:
            if r["xid"] == xid:
                seen.mine += 1
            elif r["type"] in (OFFER, ACK, NAK):
                seen.others += 1
        if r["xid"] == xid and r["type"] in want:
            return r


async def acquire(ns, mac, hostname=None, vendor=None, tries=4, timeout=3.0, requested=None):
    """DISCOVER -> OFFER -> REQUEST -> ACK.  Returns (Lease, attempts) or raises DHCPError."""
    sock = await ns.udp(68)
    rx = await ns.dhcp_listener()            # Linux: raw frames; user-space stack: None (port 68 sees all)
    seen = Seen()
    t0 = time.monotonic()
    naks = silent = 0
    try:
        for attempt in range(1, tries + 1):
            xid = random.getrandbits(32)
            secs = int(time.monotonic() - t0)
            offer = await _exchange(sock, build(DISCOVER, xid, mac, hostname=hostname, vendor=vendor,
                                                requested=requested, secs=secs), xid, (OFFER,), timeout * attempt,
                                    rx=rx, seen=seen)
            if not offer:
                silent += 1
                continue
            ack = await _exchange(sock, build(REQUEST, xid, mac, requested=offer["yiaddr"], server=offer["server"],
                                              hostname=hostname, vendor=vendor, secs=secs), xid, (ACK, NAK), timeout,
                                  rx=rx, seen=seen)
            if not ack:
                silent += 1
                continue
            if ack["type"] == NAK:
                naks += 1
                requested = None
                await asyncio.sleep(random.uniform(0.2, 1.0))      # like real clients: back off, then DISCOVER
                continue
            return Lease(ack, t0), attempt
        if naks and not silent:
            raise DHCPError(f"refused (NAK) {naks} times")
        if seen.others:
            raise DHCPError("the DHCP server answers other devices but not this one (address pool full?)")
        raise DHCPError("no DHCP answer reached the device (not on the hotspot side, cable/NIC down, or the "
                        "hypervisor drops frames from extra MAC addresses)")
    finally:
        sock.close()
        if rx is not None:
            rx.close()


async def release(ns, mac, lease):
    try:
        sock = await ns.udp(68)
    except OSError:
        return
    try:
        pkt = build(RELEASE, random.getrandbits(32), mac, ciaddr=lease.ip, server=lease.server, broadcast=False)
        await sock.sendto(pkt, (lease.server, 67))
    except OSError:
        pass
    finally:
        sock.close()


async def starve(ns, count=500, rate=50, server_timeout=0.5, oui="02:1a:b0"):
    """DHCP starvation drill: DISCOVER+REQUEST with random client MACs until the pool is empty.
    Returns (leases, seconds) where leases = [(mac, ip, server)].  A hotspot should cap this."""
    sock = await ns.udp(68)
    rx = await ns.dhcp_listener()
    taken, t0 = [], time.monotonic()
    try:
        for _ in range(count):
            mac = random_mac(oui)
            xid = random.getrandbits(32)
            offer = await _exchange(sock, build(DISCOVER, xid, mac), xid, (OFFER,), server_timeout, rx=rx)
            if offer:
                ack = await _exchange(sock, build(REQUEST, xid, mac, requested=offer["yiaddr"],
                                                  server=offer["server"]), xid, (ACK, NAK), server_timeout, rx=rx)
                if ack and ack["type"] == ACK:
                    taken.append((mac, ack["yiaddr"], ack["server"] or offer["server"]))
            await asyncio.sleep(1 / max(1, rate))
    finally:
        sock.close()
        if rx is not None:
            rx.close()
    return taken, time.monotonic() - t0


def random_mac(oui, idx=None):
    tail = idx if idx is not None else int.from_bytes(os.urandom(3), "big")
    return f"{oui}:{(tail >> 16) & 255:02x}:{(tail >> 8) & 255:02x}:{tail & 255:02x}"


async def release_many(ns, leases):
    """Give back leases taken by the starvation drill so real customers are not left without addresses."""
    sock = await ns.udp(68)
    try:
        for mac, ip, server in leases:
            if server:
                try:
                    await sock.sendto(build(RELEASE, random.getrandbits(32), mac, ciaddr=ip, server=server,
                                                       broadcast=False), (server, 67))
                except OSError:
                    pass
                await asyncio.sleep(0.005)
    finally:
        sock.close()
