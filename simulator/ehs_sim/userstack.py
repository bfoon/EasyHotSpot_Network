"""
User-space network stack over pcap — how the lab runs on Windows (and anywhere network namespaces
are not available).

Windows cannot give a program hundreds of network cards.  Instead, every simulated device is a small
virtual NIC inside this process with its own MAC address, ARP table, IP address, UDP ports and TCP
connections.  Frames go out and come in through ONE real Ethernet adapter using Npcap (Windows) or
libpcap (Linux/macOS), in promiscuous mode.  To the hotspot each virtual NIC is just another phone.

TCP is a compact client implementation (handshake, in-order delivery with out-of-order buffering,
retransmission, FIN/RST) exposed as an asyncio Transport, so the simulator's HTTP client — and TLS via
start_tls — run on it unchanged.

Requirements on Windows: Npcap (https://npcap.com) installed, an Ethernet adapter on the hotspot side.
"""
import array
import asyncio
import collections
import ctypes
import os
import random
import socket
import struct
import sys
import threading
import time

BCAST = b"\xff" * 6
LAB_OUI_B = bytes.fromhex("021ab0")
ETH_IP, ETH_ARP, ETH_VLAN = 0x0800, 0x0806, 0x8100
FIN, SYN, RST, PSH, ACK = 0x01, 0x02, 0x04, 0x08, 0x10
MSS = 1460
WINDOW = 65535


class PcapError(OSError):
    pass


# ======================================================================= pcap via ctypes
class _Hdr(ctypes.Structure):
    _fields_ = [("ts_sec", ctypes.c_long), ("ts_usec", ctypes.c_long), ("caplen", ctypes.c_uint32),
                ("len", ctypes.c_uint32)]


class _SockAddr(ctypes.Structure):
    _fields_ = [("sa_family", ctypes.c_ushort), ("sa_data", ctypes.c_ubyte * 14)]


class _PcapAddr(ctypes.Structure):
    pass


_PcapAddr._fields_ = [("next", ctypes.POINTER(_PcapAddr)), ("addr", ctypes.POINTER(_SockAddr)),
                      ("netmask", ctypes.POINTER(_SockAddr)), ("broadaddr", ctypes.POINTER(_SockAddr)),
                      ("dstaddr", ctypes.POINTER(_SockAddr))]


class _PcapIf(ctypes.Structure):
    pass


_PcapIf._fields_ = [("next", ctypes.POINTER(_PcapIf)), ("name", ctypes.c_char_p), ("description", ctypes.c_char_p),
                    ("addresses", ctypes.POINTER(_PcapAddr)), ("flags", ctypes.c_uint)]


class _Bpf(ctypes.Structure):
    _fields_ = [("bf_len", ctypes.c_uint), ("bf_insns", ctypes.c_void_p)]


_LIB = None


def lib():
    """Load wpcap.dll (Npcap) or libpcap.  Raises PcapError with a helpful message."""
    global _LIB
    if _LIB is not None:
        return _LIB
    cands = []
    if sys.platform == "win32":
        npcap = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "Npcap")
        if os.path.isdir(npcap):
            os.add_dll_directory(npcap)
        cands = [os.path.join(npcap, "wpcap.dll"), "wpcap.dll"]
    else:
        cands = ["libpcap.so.1", "libpcap.so", "libpcap.so.0.8", "libpcap.dylib", "/usr/lib/libpcap.dylib"]
    err = None
    for c in cands:
        try:
            L = ctypes.CDLL(c)
            break
        except OSError as e:
            err = e
    else:
        if sys.platform == "win32":
            raise PcapError("Npcap is not installed. Download it from https://npcap.com and install it "
                            "(keep “WinPcap API-compatible mode” ticked), then try again.")
        raise PcapError(f"libpcap not found ({err}). Install it, e.g. `sudo apt install libpcap0.8`.")
    vp, ci, cs = ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p
    L.pcap_create.restype, L.pcap_create.argtypes = vp, [cs, cs]
    for f in ("pcap_set_snaplen", "pcap_set_promisc", "pcap_set_timeout", "pcap_set_buffer_size"):
        getattr(L, f).restype, getattr(L, f).argtypes = ci, [vp, ci]
    if hasattr(L, "pcap_set_immediate_mode"):
        L.pcap_set_immediate_mode.restype, L.pcap_set_immediate_mode.argtypes = ci, [vp, ci]
    L.pcap_activate.restype, L.pcap_activate.argtypes = ci, [vp]
    L.pcap_geterr.restype, L.pcap_geterr.argtypes = cs, [vp]
    L.pcap_close.restype, L.pcap_close.argtypes = None, [vp]
    L.pcap_next_ex.restype = ci
    L.pcap_next_ex.argtypes = [vp, ctypes.POINTER(ctypes.POINTER(_Hdr)), ctypes.POINTER(ctypes.POINTER(ctypes.c_ubyte))]
    L.pcap_sendpacket.restype, L.pcap_sendpacket.argtypes = ci, [vp, ctypes.c_char_p, ci]
    L.pcap_findalldevs.restype = ci
    L.pcap_findalldevs.argtypes = [ctypes.POINTER(ctypes.POINTER(_PcapIf)), cs]
    L.pcap_freealldevs.restype, L.pcap_freealldevs.argtypes = None, [ctypes.POINTER(_PcapIf)]
    L.pcap_compile.restype = ci
    L.pcap_compile.argtypes = [vp, ctypes.POINTER(_Bpf), cs, ci, ctypes.c_uint32]
    L.pcap_setfilter.restype, L.pcap_setfilter.argtypes = ci, [vp, ctypes.POINTER(_Bpf)]
    L.pcap_freecode.restype, L.pcap_freecode.argtypes = None, [ctypes.POINTER(_Bpf)]
    _LIB = L
    return L


def list_interfaces():
    """[{index, name, description, ips, loopback}] of every capture device."""
    L = lib()
    err = ctypes.create_string_buffer(512)
    head = ctypes.POINTER(_PcapIf)()
    if L.pcap_findalldevs(ctypes.byref(head), err) != 0:
        raise PcapError(err.value.decode(errors="replace"))
    out, p, i = [], head, 1
    try:
        while p:
            d = p.contents
            ips, a = [], d.addresses
            while a:
                sa = a.contents.addr
                if sa and sa.contents.sa_family == 2:
                    ips.append(socket.inet_ntoa(bytes(sa.contents.sa_data[2:6])))
                a = a.contents.next
            name = d.name.decode(errors="replace")
            desc = (d.description or b"").decode(errors="replace")
            out.append({"index": i, "name": name, "description": desc, "ips": ips,
                        "loopback": bool(d.flags & 1) or "loopback" in (name + desc).lower()})
            i += 1
            p = d.next
    finally:
        L.pcap_freealldevs(head)
    return out


def find_interface(spec):
    """Accepts a list number, the device name, an IPv4 address of the adapter, or part of its description."""
    devs = list_interfaces()
    if spec is None or spec == "":
        raise PcapError("choose the adapter on the hotspot side: --iface <number> (see `ehs-sim interfaces`)")
    s = str(spec).strip()
    if s.isdigit():
        for d in devs:
            if d["index"] == int(s):
                return d
    for d in devs:
        if d["name"] == s or s in d["ips"]:
            return d
    hits = [d for d in devs if s.lower() in (d["description"] + " " + d["name"]).lower()]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise PcapError(f"no network adapter matches “{s}” (see `ehs-sim interfaces`)")
    raise PcapError(f"“{s}” matches {len(hits)} adapters — use its number from `ehs-sim interfaces`")


class Pcap:
    def __init__(self, name, promisc=True, filt=None):
        L = lib()
        err = ctypes.create_string_buffer(512)
        h = L.pcap_create(name.encode(), err)
        if not h:
            raise PcapError(err.value.decode(errors="replace"))
        L.pcap_set_snaplen(h, 65535)
        L.pcap_set_promisc(h, 1 if promisc else 0)
        L.pcap_set_timeout(h, 20)
        L.pcap_set_buffer_size(h, 32 << 20)
        if hasattr(L, "pcap_set_immediate_mode"):
            L.pcap_set_immediate_mode(h, 1)
        rc = L.pcap_activate(h)
        if rc < 0:
            msg = (L.pcap_geterr(h) or b"").decode(errors="replace")
            L.pcap_close(h)
            hint = " — run as administrator (or reinstall Npcap without “restrict to administrators”)" \
                if sys.platform == "win32" else " — run as root"
            raise PcapError(f"cannot open the adapter: {msg or rc}{hint}")
        if filt:
            prog = _Bpf()
            if L.pcap_compile(h, ctypes.byref(prog), filt.encode(), 1, 0xFFFFFFFF) == 0:
                L.pcap_setfilter(h, ctypes.byref(prog))
                L.pcap_freecode(ctypes.byref(prog))
        self.h, self.L = h, L

    def send(self, frame):
        if len(frame) < 60:
            frame = frame + b"\0" * (60 - len(frame))
        if self.L.pcap_sendpacket(self.h, frame, len(frame)) != 0:
            raise PcapError((self.L.pcap_geterr(self.h) or b"send failed").decode(errors="replace"))

    def close(self):
        if self.h:
            self.L.pcap_close(self.h)
            self.h = None


# ======================================================================= helpers
def csum(data):
    """Internet checksum, returned as the two bytes to store (works on any byte order)."""
    if len(data) & 1:
        data = data + b"\0"
    s = sum(array.array("H", data))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return struct.pack("H", ~s & 0xFFFF)


def mac_b(mac):
    return bytes(int(x, 16) for x in mac.split(":"))


def seq_lt(a, b):
    return ((a - b) & 0xFFFFFFFF) > 0x7FFFFFFF


def seq_le(a, b):
    return a == b or seq_lt(a, b)


# ======================================================================= the stack
class Stack:
    """One real adapter, many virtual NICs."""

    def __init__(self, iface):
        dev = find_interface(iface)
        self.dev = dev
        self.iface = dev["name"]
        # Only frames for lab MACs (02:1a:b0:…) or broadcast/multicast, and never our own transmissions.
        filt = ("(ether[0] & 1 = 1 or (ether[0:2] = 0x021a and ether[2] = 0xb0)) "
                "and not (ether[6:2] = 0x021a and ether[8] = 0xb0)")
        self.rx = Pcap(self.iface, filt=filt)
        self.tx = Pcap(self.iface, promisc=False)
        self.nics = {}            # mac bytes -> VNic
        self.by_ip = {}           # ip str -> VNic
        self._q = collections.deque()
        self._sched = False
        self._run = False
        self.loop = None
        self.thread = None
        self.stats = collections.Counter()

    def start(self):
        self.loop = asyncio.get_running_loop()
        self._run = True
        self.thread = threading.Thread(target=self._reader, name="ehs-pcap-rx", daemon=True)
        self.thread.start()

    def close(self):
        self._run = False
        for n in list(self.nics.values()):
            n.close()
        if self.thread:
            self.thread.join(timeout=2)
        self.rx.close()
        self.tx.close()

    def vnic(self, mac):
        n = VNic(self, mac)
        self.nics[n.mac] = n
        return n

    def send(self, frame):
        try:
            self.tx.send(frame)
            self.stats["tx"] += 1
        except PcapError:
            self.stats["tx_err"] += 1

    # --------------------------------------------------------- receive path
    def _reader(self):
        L = self.rx.L
        hdr = ctypes.POINTER(_Hdr)()
        data = ctypes.POINTER(ctypes.c_ubyte)()
        while self._run and self.rx.h:
            r = L.pcap_next_ex(self.rx.h, ctypes.byref(hdr), ctypes.byref(data))
            if r == 1:
                self._q.append(ctypes.string_at(data, hdr.contents.caplen))
                if not self._sched:
                    self._sched = True
                    try:
                        self.loop.call_soon_threadsafe(self._drain)
                    except RuntimeError:
                        return
            elif r < 0:
                if self._run:
                    time.sleep(0.05)
                if r == -2:
                    return

    def _drain(self):
        self._sched = False
        q = self._q
        while q:
            f = q.popleft()
            try:
                self._dispatch(f)
            except Exception:              # a malformed frame must never stop the lab
                self.stats["rx_bad"] += 1

    def _dispatch(self, f):
        if len(f) < 14:
            return
        dst, src = f[0:6], f[6:12]
        et = (f[12] << 8) | f[13]
        off = 14
        if et == ETH_VLAN:
            et = (f[16] << 8) | f[17]
            off = 18
        self.stats["rx"] += 1
        if dst[0] & 1:                                    # broadcast / multicast
            if et == ETH_ARP and len(f) >= off + 28:
                tip = socket.inet_ntoa(f[off + 24:off + 28])
                n = self.by_ip.get(tip)
                if n:
                    n.rx(f, off, et, src)
            elif et == ETH_IP and len(f) >= off + 20 and f[off + 9] == 17:
                ihl = (f[off] & 15) * 4
                u = off + ihl
                if (f[u + 2] << 8 | f[u + 3]) == 68 and len(f) >= u + 8 + 34:     # DHCP answer
                    n = self.nics.get(f[u + 8 + 28:u + 8 + 34])
                    if n:
                        n.rx(f, off, et, src)
                    else:                                 # fake client MACs of the starvation drill
                        for m in [m for m in self.nics.values() if m.dhcp_promisc]:
                            m.rx(f, off, et, src)
            return
        n = self.nics.get(dst)
        if n:
            n.rx(f, off, et, src)


class VUDP:
    def __init__(self, nic, port):
        self.nic, self.port = nic, port
        self.q = asyncio.Queue(maxsize=2048)

    async def sendto(self, data, addr):
        ip, port = addr
        self.nic.send_ip(ip, 17, struct.pack("!HHHH", self.port, port, 8 + len(data), 0) + data)

    def feed(self, data):
        try:
            self.q.put_nowait(data)
        except asyncio.QueueFull:
            pass

    async def recv(self, timeout):
        try:
            return await asyncio.wait_for(self.q.get(), timeout)
        except asyncio.TimeoutError:
            return None

    def close(self):
        eps = self.nic.udp_ports.get(self.port)
        if eps and self in eps:
            eps.remove(self)
            if not eps:
                del self.nic.udp_ports[self.port]
        if self.port == 68:
            self.nic.dhcp_promisc = self.nic.ip is not None and 68 in self.nic.udp_ports


class VNic:
    """A simulated device's network card — the same interface as the Linux namespace backend."""

    def __init__(self, stack, mac):
        self.stack, self.mac_s, self.mac = stack, mac.lower(), mac_b(mac)
        self.name = "vnic-" + mac.replace(":", "")
        self.path = None
        self.ip = None
        self.ip_b = b"\0\0\0\0"
        self.net = self.mask = self.bcast = None
        self.gw = None
        self.arp = {}                      # ip -> mac bytes
        self.arp_wait = {}                 # ip -> [packets]
        self.arp_ev = {}                   # ip -> Event set when its ARP reply arrives
        self.udp_ports = {}                # port -> [VUDP]
        self.conns = {}                    # (lport, rip, rport) -> TCPConn
        self.next_port = random.randint(32768, 60000)
        self.dhcp_promisc = False

    # ------------------------------------------------------- interface
    async def ready(self):
        pass

    async def udp(self, port=0, broadcast=True, device=None):
        if not port:
            port = self._port()
        ep = VUDP(self, port)
        self.udp_ports.setdefault(port, []).append(ep)
        if port == 68 and self.ip is not None:
            self.dhcp_promisc = True       # the starvation drill listens for other clients' answers
        return ep

    async def dhcp_listener(self):
        return None

    async def tcp(self, ip, port, timeout=10, ssl=None, server_hostname=None, limit=1 << 20):
        loop = asyncio.get_running_loop()
        lport = self._port()
        conn = TCPConn(self, ip, port, lport)
        self.conns[(lport, ip, port)] = conn
        try:
            await conn.connect(timeout)
        except BaseException:
            conn._teardown(None, notify=False)
            raise
        reader = asyncio.StreamReader(limit=limit)
        proto = asyncio.StreamReaderProtocol(reader)
        conn.set_protocol(proto)
        proto.connection_made(conn)
        writer = asyncio.StreamWriter(conn, proto, reader, loop)
        if ssl is not None:
            try:
                await asyncio.wait_for(writer.start_tls(ssl, server_hostname=server_hostname), timeout)
            except BaseException:
                conn.abort()
                raise
        return reader, writer

    async def configure(self, addr, prefix, gateway):
        if self.ip and self.stack.by_ip.get(self.ip) is self:
            del self.stack.by_ip[self.ip]
        self.ip, self.ip_b = addr, socket.inet_aton(addr)
        m = (0xFFFFFFFF << (32 - prefix)) & 0xFFFFFFFF
        a = struct.unpack("!I", self.ip_b)[0]
        self.mask, self.net, self.bcast = m, a & m, socket.inet_ntoa(struct.pack("!I", (a & m) | (~m & 0xFFFFFFFF)))
        self.gw = gateway
        self.stack.by_ip[addr] = self
        self._arp_send(1, BCAST, addr, b"\0" * 6, addr)          # gratuitous ARP, like a phone

    async def unconfigure(self):
        for c in list(self.conns.values()):
            c._teardown(ConnectionAbortedError("address removed"))
        if self.ip and self.stack.by_ip.get(self.ip) is self:
            del self.stack.by_ip[self.ip]
        self.ip, self.ip_b, self.gw = None, b"\0\0\0\0", None

    def close(self):
        for c in list(self.conns.values()):
            c._teardown(None)
        if self.ip and self.stack.by_ip.get(self.ip) is self:
            del self.stack.by_ip[self.ip]
        self.stack.nics.pop(self.mac, None)

    # ------------------------------------------------------- internals
    def _port(self):
        for _ in range(30000):
            self.next_port = 32768 if self.next_port >= 60999 else self.next_port + 1
            p = self.next_port
            if p not in self.udp_ports and not any(k[0] == p for k in self.conns):
                return p
        raise OSError("no free port")

    def _local(self, ip):
        return self.mask is not None and (struct.unpack("!I", socket.inet_aton(ip))[0] & self.mask) == self.net

    def send_ip(self, dst, proto, payload, ttl=64):
        dst_b = socket.inet_aton(dst)
        hdr = bytearray(struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(payload), random.getrandbits(16), 0x4000,
                                    ttl, proto, 0, self.ip_b, dst_b))
        hdr[10:12] = csum(bytes(hdr))
        if proto == 6:
            seg = bytearray(payload)
            seg[16:18] = b"\0\0"
            seg[16:18] = csum(self.ip_b + dst_b + struct.pack("!BBH", 0, 6, len(payload)) + bytes(seg))
            payload = bytes(seg)
        pkt = bytes(hdr) + payload
        if dst == "255.255.255.255" or dst == self.bcast:
            self.stack.send(BCAST + self.mac + b"\x08\x00" + pkt)
            return
        if self.ip is None:
            return
        hop = dst if self._local(dst) else self.gw
        if hop is None:
            return
        m = self.arp.get(hop)
        if m:
            self.stack.send(m + self.mac + b"\x08\x00" + pkt)
            return
        q = self.arp_wait.get(hop)
        if q is None:
            self.arp_wait[hop] = [pkt]
            asyncio.get_running_loop().create_task(self._resolve(hop))
        elif len(q) < 64:
            q.append(pkt)

    async def _resolve(self, hop):
        ev = self.arp_ev.setdefault(hop, asyncio.Event())
        for _ in range(3):
            self._arp_send(1, BCAST, self.ip, b"\0" * 6, hop)
            try:
                await asyncio.wait_for(ev.wait(), 1.0)
            except asyncio.TimeoutError:
                continue
            break
        self.arp_ev.pop(hop, None)
        pkts = self.arp_wait.pop(hop, [])
        m = self.arp.get(hop)
        if m:
            for pkt in pkts:
                self.stack.send(m + self.mac + b"\x08\x00" + pkt)

    def _arp_send(self, op, dst_mac, sip, tmac, tip):
        if sip is None:
            return
        body = struct.pack("!HHBBH6s4s6s4s", 1, 0x0800, 6, 4, op, self.mac, socket.inet_aton(sip), tmac,
                           socket.inet_aton(tip))
        self.stack.send(dst_mac + self.mac + b"\x08\x06" + body)

    def rx(self, f, off, et, src_mac):
        if et == ETH_ARP:
            if len(f) < off + 28:
                return
            op = struct.unpack("!H", f[off + 6:off + 8])[0]
            sha, spa, tpa = f[off + 8:off + 14], socket.inet_ntoa(f[off + 14:off + 18]), socket.inet_ntoa(f[off + 24:off + 28])
            if spa != "0.0.0.0" and (op == 2 or tpa == self.ip):
                self.arp[spa] = sha
                ev = self.arp_ev.get(spa)
                if ev:
                    ev.set()
            if op == 1 and self.ip and tpa == self.ip:
                self._arp_send(2, sha, self.ip, sha, spa)
            return
        if et != ETH_IP or len(f) < off + 20:
            return
        ip = f[off:]
        ihl = (ip[0] & 15) * 4
        total = (ip[2] << 8) | ip[3]
        ip = ip[:total]
        if ip[6] & 0x3F or ip[7]:                         # fragments: not supported (DF is set on ours)
            return
        proto = ip[9]
        sip, dip = socket.inet_ntoa(ip[12:16]), ip[16:20]
        body = ip[ihl:]
        mine = dip == self.ip_b or dip == b"\xff\xff\xff\xff" or (self.bcast and dip == socket.inet_aton(self.bcast))
        if proto == 17 and len(body) >= 8:
            sport, dport = struct.unpack("!HH", body[:4])
            if not mine and dport != 68:
                return
            if sport == 67 and dport == 68:
                self.arp.setdefault(sip, src_mac)
            for ep in list(self.udp_ports.get(dport, [])):
                ep.feed(body[8:])
            return
        if not mine:
            return
        if proto == 6 and len(body) >= 20:
            sport, dport, seq, ack, offf, flags, win = struct.unpack("!HHIIBBH", body[:16])
            hl = (offf >> 4) * 4
            c = self.conns.get((dport, sip, sport))
            if c:
                c.rx(seq, ack, flags, win, body[hl:], body[20:hl])
            elif not flags & RST:                         # closed port: answer like a real device
                if flags & ACK:
                    seg = struct.pack("!HHIIBBHHH", dport, sport, ack, 0, 5 << 4, RST, 0, 0, 0)
                else:
                    seg = struct.pack("!HHIIBBHHH", dport, sport, 0, (seq + len(body) - hl + (1 if flags & SYN else 0))
                                      & 0xFFFFFFFF, 5 << 4, RST | ACK, 0, 0, 0)
                self.send_ip(sip, 6, seg)
        elif proto == 1 and len(body) >= 8 and body[0] == 8:   # ping: answer
            rep = bytearray(b"\x00\x00\x00\x00" + body[4:])
            rep[2:4] = csum(bytes(rep))
            self.send_ip(sip, 1, bytes(rep))


class TCPConn(asyncio.Transport):
    """A client TCP connection, as an asyncio transport."""
    _start_tls_compatible = True

    def __init__(self, nic, rip, rport, lport):
        super().__init__()
        self.nic, self.rip, self.rport, self.lport = nic, rip, rport, lport
        self.loop = asyncio.get_running_loop()
        self.state = "CLOSED"
        self.iss = random.getrandbits(32)
        self.snd_una = self.snd_nxt = self.iss
        self.rcv_nxt = 0
        self.snd_wnd = WINDOW
        self.mss = 536
        self.sendq = bytearray()
        self.inflight = collections.deque()             # [seq, data, fin]
        self.ooo = {}
        self.protocol = None
        self.connected = self.loop.create_future()
        self.closing = self.fin_sent = self.fin_rcvd = False
        self.reading = True
        self.held = []
        self.unacked = 0
        self.ack_timer = self.rto_timer = self.linger = None
        self.rto = 1.0
        self.tries = 0
        self.lost = False

    # ------------------------------------------------- segments
    def _seg(self, flags, seq, data=b"", opts=b""):
        hl = 20 + len(opts)
        seg = struct.pack("!HHIIBBHHH", self.lport, self.rport, seq & 0xFFFFFFFF,
                          self.rcv_nxt if flags & ACK else 0, (hl // 4) << 4, flags, WINDOW, 0, 0) + opts + data
        self.nic.send_ip(self.rip, 6, seg)

    async def connect(self, timeout):
        self.state = "SYN_SENT"
        self.snd_nxt = (self.iss + 1) & 0xFFFFFFFF
        end = self.loop.time() + timeout
        delay = 1.0
        while True:
            self._seg(SYN, self.iss, opts=b"\x02\x04\x05\xb4")
            left = end - self.loop.time()
            if left <= 0:
                raise asyncio.TimeoutError()
            try:
                await asyncio.wait_for(asyncio.shield(self.connected), min(delay, left))
                return
            except asyncio.TimeoutError:
                if self.loop.time() >= end:
                    raise
                delay *= 2

    def rx(self, seq, ack, flags, win, data, opts):
        if flags & RST:
            if self.state == "SYN_SENT":
                if flags & ACK and ack == self.snd_nxt and not self.connected.done():
                    self.connected.set_exception(ConnectionRefusedError(f"{self.rip}:{self.rport} refused"))
                return
            self._teardown(ConnectionResetError("connection reset by peer"))
            return
        if self.state == "SYN_SENT":
            if flags & SYN and flags & ACK and ack == self.snd_nxt:
                self.rcv_nxt = (seq + 1) & 0xFFFFFFFF
                self.snd_una = ack
                self.snd_wnd = win
                i = 0
                while i < len(opts):
                    k = opts[i]
                    if k == 0:
                        break
                    if k == 1:
                        i += 1
                        continue
                    ln = opts[i + 1] if i + 1 < len(opts) else 0
                    if k == 2 and ln == 4:
                        self.mss = min(MSS, struct.unpack("!H", opts[i + 2:i + 4])[0])
                    i += max(2, ln)
                self.state = "ESTABLISHED"
                self._seg(ACK, self.snd_nxt)
                if not self.connected.done():
                    self.connected.set_result(None)
            return
        if self.state == "CLOSED":
            return
        if flags & ACK:
            if seq_lt(self.snd_una, ack) and seq_le(ack, self.snd_nxt):
                self.snd_una = ack
                while self.inflight:
                    s0, d0, fin0 = self.inflight[0]
                    end = (s0 + len(d0) + (1 if fin0 else 0)) & 0xFFFFFFFF
                    if seq_le(end, ack):
                        self.inflight.popleft()
                    else:
                        break
                self.rto, self.tries = 1.0, 0
                if self.rto_timer:
                    self.rto_timer.cancel()
                    self.rto_timer = None
                if self.inflight:
                    self._arm_rto()
            self.snd_wnd = win
            self._pump()
        n = len(data)
        if n:
            if seq == self.rcv_nxt:
                self._deliver(data)
                self.rcv_nxt = (self.rcv_nxt + n) & 0xFFFFFFFF
                while self.rcv_nxt in self.ooo:
                    d = self.ooo.pop(self.rcv_nxt)
                    self._deliver(d)
                    self.rcv_nxt = (self.rcv_nxt + len(d)) & 0xFFFFFFFF
                self.unacked += n
                if self.unacked >= 2 * self.mss:            # every second full segment (or a coalesced one)
                    self._ack_now()
                elif not self.ack_timer:
                    self.ack_timer = self.loop.call_later(0.02, self._ack_now)
            elif seq_lt(self.rcv_nxt, seq):
                if len(self.ooo) < 512:
                    self.ooo[seq] = bytes(data)
                self._ack_now()
            else:
                self._ack_now()
        if flags & FIN and ((seq + n) & 0xFFFFFFFF) == self.rcv_nxt and not self.fin_rcvd:
            self.fin_rcvd = True
            self.rcv_nxt = (self.rcv_nxt + 1) & 0xFFFFFFFF
            self._ack_now()
            keep = False
            if self.protocol and not self.lost:
                try:
                    keep = self.protocol.eof_received()
                except Exception:
                    keep = False
            if not keep:
                self.close()
        self._maybe_done()

    def _deliver(self, data):
        if not self.protocol or self.lost:
            return
        if self.reading and not self.held:
            self._feed(bytes(data))
        else:
            self.held.append(bytes(data))

    def _feed(self, data):
        p = self.protocol
        if isinstance(p, asyncio.BufferedProtocol):         # TLS (sslproto) reads into its own buffers
            mv = memoryview(data)
            while mv:
                buf = p.get_buffer(len(mv))
                n = min(len(buf), len(mv))
                if n == 0:
                    break
                buf[:n] = mv[:n]
                p.buffer_updated(n)
                mv = mv[n:]
        else:
            p.data_received(data)

    def _ack_now(self):
        if self.ack_timer:
            self.ack_timer.cancel()
            self.ack_timer = None
        self.unacked = 0
        if self.state != "CLOSED":
            self._seg(ACK, self.snd_nxt)

    def _pump(self):
        if self.state != "ESTABLISHED":
            return
        while self.sendq:
            wnd = (self.snd_una + self.snd_wnd - self.snd_nxt) & 0xFFFFFFFF
            if wnd == 0 or wnd > 0x7FFFFFFF:
                break
            k = min(self.mss, len(self.sendq), wnd)
            d = bytes(self.sendq[:k])
            del self.sendq[:k]
            self._seg(ACK | PSH, self.snd_nxt, d)
            self.inflight.append([self.snd_nxt, d, False])
            self.snd_nxt = (self.snd_nxt + k) & 0xFFFFFFFF
        if self.closing and not self.sendq and not self.fin_sent:
            self._seg(FIN | ACK, self.snd_nxt)
            self.inflight.append([self.snd_nxt, b"", True])
            self.snd_nxt = (self.snd_nxt + 1) & 0xFFFFFFFF
            self.fin_sent = True
        if self.inflight and not self.rto_timer:
            self._arm_rto()

    def _arm_rto(self):
        self.rto_timer = self.loop.call_later(self.rto, self._on_rto)

    def _on_rto(self):
        self.rto_timer = None
        if not self.inflight or self.state == "CLOSED":
            return
        self.tries += 1
        if self.tries > 6:
            self._teardown(TimeoutError("connection timed out"))
            return
        s0, d0, fin0 = self.inflight[0]
        self._seg((FIN | ACK) if fin0 else (ACK | PSH), s0, d0)
        self.rto = min(self.rto * 2, 8.0)
        self._arm_rto()

    def _maybe_done(self):
        if self.fin_sent and self.fin_rcvd and not self.inflight:
            self._teardown(None)

    def _teardown(self, exc, notify=True):
        if self.state == "CLOSED" and self.lost:
            return
        self.state = "CLOSED"
        for t in (self.ack_timer, self.rto_timer, self.linger):
            if t:
                t.cancel()
        self.ack_timer = self.rto_timer = self.linger = None
        self.nic.conns.pop((self.lport, self.rip, self.rport), None)
        if not self.connected.done():
            self.connected.set_exception(exc or ConnectionAbortedError("closed"))
            self.connected.exception()           # mark retrieved: nobody may be waiting any more
        if notify and self.protocol and not self.lost:
            self.lost = True
            try:
                self.protocol.connection_lost(exc)
            except Exception:
                pass
        self.lost = True

    # ------------------------------------------------- asyncio.Transport
    def write(self, data):
        if self.closing or self.state == "CLOSED":
            return
        self.sendq += data
        self._pump()

    def writelines(self, lines):
        for d in lines:
            self.write(d)

    def write_eof(self):
        self.closing = True
        self._pump()

    def can_write_eof(self):
        return True

    def close(self):
        if self.state == "CLOSED":
            return
        self.closing = True
        if self.state != "ESTABLISHED":
            self._teardown(None)
            return
        self._pump()
        if not self.linger:
            self.linger = self.loop.call_later(20, lambda: self._teardown(None))
        self._maybe_done()

    def is_closing(self):
        return self.closing or self.state == "CLOSED"

    def abort(self):
        if self.state == "ESTABLISHED":
            self._seg(RST | ACK, self.snd_nxt)
        self._teardown(None)

    def get_extra_info(self, name, default=None):
        return {"peername": (self.rip, self.rport), "sockname": (self.nic.ip, self.lport)}.get(name, default)

    def pause_reading(self):
        self.reading = False

    def resume_reading(self):
        self.reading = True
        held, self.held = self.held, []
        for d in held:
            if self.protocol and not self.lost:
                self._feed(d)

    def is_reading(self):
        return self.reading

    def set_protocol(self, protocol):
        self.protocol = protocol

    def get_protocol(self):
        return self.protocol

    def get_write_buffer_size(self):
        return len(self.sendq) + sum(len(x[1]) for x in self.inflight)

    def get_write_buffer_limits(self):
        return (0, 0)

    def set_write_buffer_limits(self, high=None, low=None):
        pass
