"""
Network namespaces: one per simulated device.

The trick that makes thousands of devices cheap: there is ONE Python process.  To open a socket
"inside" a device, the calling thread briefly switches into that device's namespace, creates the
socket and switches back.  A socket keeps the namespace it was created in, so the asyncio loop
can then drive sockets from thousands of namespaces at once without a process per device.

Every backend (this one, and the user-space stack in userstack.py used on Windows) offers the same
small interface to the rest of the simulator: ready(), udp(), dhcp_listener(), tcp(), configure(),
unconfigure(), close().
"""
import asyncio
import ctypes
import os
import shutil
import socket
import struct
import threading

try:
    import resource
except ImportError:          # Windows
    resource = None

CLONE_NEWNET = 0x40000000
NS_DIR = "/run/netns"
NS_PREFIX = "ehslab-"
_lock = threading.Lock()
_root_fd = None
_libc = None


def _setns(fd):
    if hasattr(os, "setns"):
        os.setns(fd, CLONE_NEWNET)
        return
    global _libc
    if _libc is None:
        _libc = ctypes.CDLL(None, use_errno=True)
    if _libc.setns(fd, CLONE_NEWNET) != 0:
        e = ctypes.get_errno()
        raise OSError(e, os.strerror(e))


def _root():
    global _root_fd
    if _root_fd is None:
        _root_fd = os.open("/proc/self/ns/net", os.O_RDONLY | os.O_CLOEXEC)
    return _root_fd


def raise_nofile():
    """Each device holds a few sockets plus a namespace handle: lift the open-files limit."""
    if resource is None:
        return 1 << 20
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    want = hard if hard != resource.RLIM_INFINITY else 1048576
    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (want, hard))
    except (ValueError, OSError):
        want = soft
    return want


ETH_P_IP = 0x0800
SO_BINDTODEVICE = getattr(socket, "SO_BINDTODEVICE", 25)


def udp68(frame):
    """IPv4 datagram (no Ethernet header) -> payload if it is UDP to port 68 (a DHCP answer), else None."""
    if len(frame) < 28 or frame[0] >> 4 != 4 or frame[9] != 17:
        return None
    ihl = (frame[0] & 15) * 4
    if struct.unpack("!H", frame[ihl + 2:ihl + 4])[0] != 68:
        return None
    return frame[ihl + 8:]


class SockUDP:
    """A UDP endpoint on a kernel socket (raw=True: a packet socket that only yields DHCP answers)."""

    def __init__(self, sock, raw=False):
        self.sock, self.raw = sock, raw

    async def sendto(self, data, addr):
        await asyncio.get_running_loop().sock_sendto(self.sock, data, addr)

    async def recv(self, timeout):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            left = deadline - loop.time()
            if left <= 0:
                return None
            try:
                data = await asyncio.wait_for(loop.sock_recv(self.sock, 65535), left)
            except asyncio.TimeoutError:
                return None
            if self.raw:
                data = udp68(data)
                if data is None:
                    continue
            return data

    def close(self):
        self.sock.close()


class NetNS:
    """Linux backend: the device is a network namespace."""

    def __init__(self, name):
        self.name = name
        self._fd = None

    @property
    def path(self):
        return os.path.join(NS_DIR, self.name)

    def fd(self):
        if self._fd is None:
            self._fd = os.open(self.path, os.O_RDONLY | os.O_CLOEXEC)
        return self._fd

    def socket(self, family=socket.AF_INET, type=socket.SOCK_STREAM, proto=0):
        root = _root()
        with _lock:
            _setns(self.fd())
            try:
                s = socket.socket(family, type, proto)
            finally:
                _setns(root)
        s.setblocking(False)
        return s

    def sysctl(self, values):
        """Write /proc/sys entries *inside* this namespace (/proc/sys/net follows the opener's namespace)."""
        root = _root()
        with _lock:
            _setns(self.fd())
            try:
                for key, val in values.items():
                    try:
                        with open("/proc/sys/" + key.replace(".", "/"), "w") as f:
                            f.write(str(val))
                    except OSError:
                        pass
            finally:
                _setns(root)

    # ------------------------------------------------ the backend interface
    async def ready(self):
        # A phone reads DHCP answers from raw frames; switch reverse-path filtering off so nothing the device
        # receives before it has an address is hidden (Ubuntu sets rp_filter=2 in every new namespace).
        self.sysctl({"net.ipv4.conf.all.rp_filter": 0, "net.ipv4.conf.default.rp_filter": 0,
                     "net.ipv4.conf.eth0.rp_filter": 0})

    async def udp(self, port=0, broadcast=True, device="eth0"):
        s = self.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if broadcast:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            if device:
                s.setsockopt(socket.SOL_SOCKET, SO_BINDTODEVICE, device.encode())
            s.bind(("0.0.0.0", port))
        except OSError:
            s.close()
            raise
        return SockUDP(s)

    async def dhcp_listener(self):
        try:
            s = self.socket(socket.AF_PACKET, socket.SOCK_DGRAM, socket.htons(ETH_P_IP))
            s.bind(("eth0", ETH_P_IP))
        except (OSError, AttributeError):
            return None
        return SockUDP(s, raw=True)

    async def tcp(self, ip_, port, timeout=10, ssl=None, server_hostname=None, limit=1 << 20):
        s = self.socket(socket.AF_INET, socket.SOCK_STREAM)
        loop = asyncio.get_running_loop()
        try:
            await asyncio.wait_for(loop.sock_connect(s, (ip_, port)), timeout)
            return await asyncio.wait_for(asyncio.open_connection(
                sock=s, limit=limit, ssl=ssl, server_hostname=server_hostname if ssl else None), timeout)
        except BaseException:
            s.close()
            raise

    async def configure(self, addr, prefix, gateway):
        await ip(batch=["addr flush dev eth0", f"addr add {addr}/{prefix} dev eth0",
                        f"route replace default via {gateway}"], ns=self.name, check=False)

    async def unconfigure(self):
        await ip(batch=["addr flush dev eth0"], ns=self.name, check=False)

    def close(self):
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None


# ------------------------------------------------------------------ ip(8)
class IPError(RuntimeError):
    pass


async def ip(*args, batch=None, ns=None, check=True):
    """Run `ip` (optionally `ip -n ns`), optionally feeding a -batch script on stdin."""
    cmd = ["ip"] + (["-n", ns] if ns else []) + (["-force", "-batch", "-"] if batch is not None else list(args))
    p = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.PIPE if batch is not None else None,
                                             stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await p.communicate(("\n".join(batch) + "\n").encode() if batch is not None else None)
    if check and p.returncode != 0:
        raise IPError((err or out).decode(errors="replace").strip()[:400])
    return out.decode(errors="replace")


def link_state(iface):
    """(operstate, carrier) of an interface."""
    def rd(n):
        try:
            with open(f"/sys/class/net/{iface}/{n}") as f:
                return f.read().strip()
        except OSError:
            return ""
    return rd("operstate") or "missing", rd("carrier") == "1"


def port_state(port):
    try:
        with open(f"/sys/class/net/{port}/brport/state") as f:
            return {"0": "disabled", "1": "listening", "2": "learning", "3": "forwarding", "4": "blocking"}.get(
                f.read().strip(), "")
    except OSError:
        return ""


def doctor(iface=None):
    """Prerequisites check — returns a list of (ok, message)."""
    res = [(hasattr(os, "geteuid") and os.geteuid() == 0, "running as root (namespaces and veth/macvlan need it)"),
           (shutil.which("ip") is not None, "iproute2 `ip` command present")]
    if iface:
        res.append((os.path.exists(f"/sys/class/net/{iface}"), f"interface {iface} exists"))
        if os.path.exists(f"/sys/class/net/{iface}"):
            is_br = os.path.exists(f"/sys/class/net/{iface}/bridge")
            wl = os.path.exists(f"/sys/class/net/{iface}/wireless") or os.path.exists(f"/sys/class/net/{iface}/phy80211")
            res.append((not wl, f"{iface} is wired (Wi-Fi cards cannot carry many MAC addresses — use Ethernet)"))
            res.append((True, f"{iface} is a {'bridge: devices plug in with veth pairs' if is_br else 'NIC: devices use macvlan (enable promiscuous mode on a VM NIC)'}"))
            if not is_br:
                oper, carrier = link_state(iface)
                res.append((carrier or oper == "down", f"{iface} link: {oper}{'' if carrier else ', no carrier'}"
                            + (" (the lab brings it up)" if oper == "down" else "")))
                try:
                    import subprocess
                    out = subprocess.run(["ip", "-o", "-4", "addr", "show", "dev", iface], capture_output=True,
                                         text=True).stdout
                    if out.strip():
                        res.append((True, f"{iface} has its own address ({out.split()[3]}): fine, but make sure it is "
                                          "on the hotspot network, not the LAN"))
                except OSError:
                    pass
    res.append((os.path.exists("/proc/self/ns/net"), "network namespaces supported"))
    soft = raise_nofile()
    res.append((soft >= 8192, f"open-files limit {soft} (each device needs ~4)"))
    return res


# ------------------------------------------------------------ attachment
class Attach:
    """How device namespaces are plugged into the hotspot side."""

    def __init__(self, iface, prefix="lb"):
        self.iface = iface
        self.prefix = prefix
        self.bridge = os.path.exists(f"/sys/class/net/{iface}/bridge")

    def host_if(self, idx):
        return f"{self.prefix}{idx:05d}"

    def create_cmds(self, ns, idx, mac):
        cmds = [f"netns add {ns}"]
        if self.bridge:
            h = self.host_if(idx)
            cmds += [f"link add {h} type veth peer name eth0 netns {ns} address {mac}",
                     f"link set {h} master {self.iface} up"]
        else:
            cmds.append(f"link add link {self.iface} name {self.host_if(idx)} address {mac} netns {ns} "
                        "type macvlan mode bridge")
        return cmds

    def inner_cmds(self, idx):
        if self.bridge:
            return ["link set lo up", "link set eth0 up"]
        return ["link set lo up", f"link set {self.host_if(idx)} name eth0", "link set eth0 up"]


async def create_namespaces(attach, devices, chunk=150):
    """devices: list of (idx, ns_name, mac).  Batched to keep fork count low."""
    for i in range(0, len(devices), chunk):
        part = devices[i:i + chunk]
        cmds = []
        for idx, ns, mac in part:
            cmds += attach.create_cmds(ns, idx, mac)
        await ip(batch=cmds, check=False)
        await asyncio.gather(*(ip(batch=attach.inner_cmds(idx), ns=ns, check=False) for idx, ns, _ in part))


async def destroy_namespaces(names, chunk=300):
    for i in range(0, len(names), chunk):
        await ip(batch=[f"netns del {n}" for n in names[i:i + chunk]], check=False)


def lab_namespaces():
    try:
        return sorted(n for n in os.listdir(NS_DIR) if n.startswith(NS_PREFIX))
    except FileNotFoundError:
        return []


async def cleanup_all(attach_prefix="lb"):
    """Remove every namespace and host-side link a previous (crashed) run may have left."""
    names = lab_namespaces()
    await destroy_namespaces(names)
    stale = [n for n in os.listdir("/sys/class/net") if n.startswith(attach_prefix) and n[len(attach_prefix):].isdigit()]
    stale += [n for n in os.listdir("/sys/class/net") if n == "ehslab-up"]
    if stale:
        await ip(batch=[f"link del {n}" for n in stale], check=False)
    return len(names)


# ----------------------------------------------------------- fake internet
INET_NS = NS_PREFIX + "inet"
INET_NET = "198.18.0.0/16"          # RFC 2544 benchmarking range: never a real site
INET_LINK_HOST, INET_LINK_NS = "198.19.255.1", "198.19.255.2"
INET_SITE = "198.18.0.1"


async def create_internet():
    """A namespace that answers for every address in 198.18.0.0/16, routed from the box like a WAN.
    Traffic to it goes through the hotspot's real forward path: captive redirect, shaping, IDS/IPS."""
    await destroy_internet()
    await ip(batch=[f"netns add {INET_NS}",
                    f"link add ehslab-up type veth peer name eth0 netns {INET_NS}",
                    f"addr add {INET_LINK_HOST}/30 dev ehslab-up",
                    "link set ehslab-up up",
                    f"route replace {INET_NET} via {INET_LINK_NS}",
                    f"rule add to {INET_NET} lookup main priority 50"], check=False)
    await ip(batch=["link set lo up", "link set eth0 up", f"addr add {INET_LINK_NS}/30 dev eth0",
                    f"route add local {INET_NET} dev lo", f"route add default via {INET_LINK_HOST}"],
             ns=INET_NS, check=False)
    return NetNS(INET_NS)


async def destroy_internet():
    await ip(batch=[f"rule del to {INET_NET} lookup main priority 50", f"route del {INET_NET}",
                    "link del ehslab-up", f"netns del {INET_NS}"], check=False)
