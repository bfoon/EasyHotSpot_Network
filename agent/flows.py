"""Flow meter for Traffic analytics — what the box's own customers send and receive, and to whom.

Runs inside the root agent, only while the web app asks for the numbers (the analytics module is on): each
`flows_take` call returns what was counted since the last one and resets.  Nothing else on the box changes.

Counting, from the kernel's connection tracking (conntrack) with byte accounting switched on:
* a snapshot of every live connection at each take — the bytes since the snapshot before (long downloads and
  video streams show up minute by minute, not only when they end);
* the DESTROY event of every connection that ends in between (`conntrack -E`), with its final counters — so
  short connections are counted too.

A connection is counted once per direction: out (a local device to the internet: up = what the device sent,
down = what it got back) and in (from the internet to the box or a forwarded port).  Local traffic (device to
box, device to device) is left out.  At most MAX_KEYS different (device, address, port) keys per minute; the rest
is summed per device as "*".
"""
import ipaddress
import logging
import re
import subprocess
import threading
import time

log = logging.getLogger("ehs.flows")
MAX_KEYS = 20000
IDLE = 600                 # stop listening when nobody took the numbers for this long (module switched off)
_LOCAL = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10",
                                              "169.254.0.0/16", "127.0.0.0/8", "fc00::/7", "fe80::/10", "::1/128",
                                              "224.0.0.0/4", "255.255.255.255/32")]
_PAIR = re.compile(r"(\w+)=(\S+)")
_HEAD = re.compile(r"^\s*(?:\[(?P<ev>[A-Z]+)\]\s+)?(?P<fam>ipv4|ipv6)\s+\d+\s+(?P<proto>[a-z0-9]+)\s+(?P<pnum>\d+)\s")


def is_local(ip, own=()):
    if ip in own:
        return True
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return True
    return any(a in n for n in _LOCAL if n.version == a.version)


def parse(line):
    """One conntrack line (listing or event) → dict, or None.
    ipv4 2 tcp 6 431999 ESTABLISHED src=10.5.50.20 dst=142.250.1.1 sport=51514 dport=443 packets=10 bytes=1500
    src=142.250.1.1 dst=192.168.1.20 sport=443 dport=51514 packets=12 bytes=9000 [ASSURED] mark=0 use=1 id=304857084"""
    m = _HEAD.match(line)
    if not m:
        return None
    orig, reply, cid = {}, {}, None
    for k, v in _PAIR.findall(line[m.end():]):
        if k == "id":
            cid = v
            continue
        d = orig if k not in orig else reply
        if k in d:
            continue
        d[k] = v
    if "src" not in orig or "dst" not in orig:
        return None
    try:
        return {"event": m.group("ev") or "", "proto": m.group("proto"), "pnum": int(m.group("pnum")),
                "src": orig["src"], "dst": orig["dst"], "sport": int(orig.get("sport", 0)), "dport": int(orig.get("dport", 0)),
                "ob": int(orig.get("bytes", 0)), "op": int(orig.get("packets", 0)),
                "rb": int(reply.get("bytes", 0)), "rp": int(reply.get("packets", 0)),
                "id": cid or f"{m.group('proto')}:{orig['src']}:{orig.get('sport')}:{orig['dst']}:{orig.get('dport')}"}
    except ValueError:
        return None


class FlowMeter:
    def __init__(self, runner, popen=None):
        self.runner = runner
        self.popen = popen if popen is not None else (subprocess.Popen if type(runner).__name__ == "ShellRunner" else None)
        self.lock = threading.Lock()
        self.acc = {}
        self.seen = {}                     # connection id → (orig bytes, reply bytes, orig packets, reply packets)
        self.own, self.own_at = set(), 0.0
        self.proc = None
        self.since = time.time()
        self.last_take = 0.0
        self.events = False

    # ---------------------------------------------------------------- counting
    def _count(self, c, final=False):
        prev = self.seen.pop(c["id"], None) if final else self.seen.get(c["id"])
        new = prev is None
        prev = prev or (0, 0, 0, 0)
        ob, rb, op, rp = c["ob"] - prev[0], c["rb"] - prev[1], c["op"] - prev[2], c["rp"] - prev[3]
        if ob < 0 or rb < 0:                               # counters reset (a new connection reusing the id)
            ob, rb, op, rp, new = c["ob"], c["rb"], c["op"], c["rp"], True
        if not final:
            self.seen[c["id"]] = (c["ob"], c["rb"], c["op"], c["rp"])
        sl, dl = is_local(c["src"], self.own), is_local(c["dst"], self.own)
        if sl == dl:                                       # local ↔ local, or transit: not customer traffic
            return
        if sl:                                             # out: a device here talks to the internet
            key = ("out", c["src"], c["dst"], c["proto"], c["dport"])
            up, down = ob, rb
        else:                                              # in: someone out there talks to us
            key = ("in", c["dst"], c["src"], c["proto"], c["dport"])
            up, down = rb, ob
        if not (up or down or new):
            return
        if key not in self.acc and len(self.acc) >= MAX_KEYS:
            key = (key[0], key[1], "*", key[3], 0)
        a = self.acc.setdefault(key, [0, 0, 0, 0])
        a[0] += up
        a[1] += down
        a[2] += op + rp
        a[3] += 1 if new else 0

    def feed_event(self, line):
        c = parse(line)
        if c and c["event"] == "DESTROY":
            with self.lock:
                self._count(c, final=True)

    def snapshot(self):
        rc, out, _ = self.runner.run("conntrack -L -o extended,id 2>/dev/null", timeout=60)
        live = set()
        with self.lock:
            for line in (out or "").splitlines():
                c = parse(line)
                if c:
                    live.add(c["id"])
                    self._count(c)
            for cid in [k for k in self.seen if k not in live]:       # ended; its DESTROY event counted the rest
                self.seen.pop(cid, None)

    # ---------------------------------------------------------------- listening
    def _own_addresses(self):
        rc, out, _ = self.runner.run("ip -o addr show 2>/dev/null", timeout=10)
        return {m.group(1) for m in re.finditer(r"inet6? ([0-9a-f.:]+)/", out or "")}

    def start(self):
        if self.proc is not None or self.popen is None:
            return
        self.runner.run("sysctl -q -w net.netfilter.nf_conntrack_acct=1", timeout=10)
        try:
            self.proc = self.popen(["conntrack", "-E", "-e", "DESTROY", "-o", "extended,id"], stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, text=True, bufsize=1)
        except OSError as e:
            log.warning("conntrack events unavailable (%s): counting from snapshots only", e)
            self.proc = None
            return
        self.events = True
        threading.Thread(target=self._read, args=(self.proc,), daemon=True, name="flow-events").start()
        log.info("flow meter listening to conntrack events")

    def _read(self, proc):
        try:
            for line in proc.stdout:
                self.feed_event(line)
                if time.time() - self.last_take > IDLE:
                    break
        finally:
            self.stop()

    def stop(self):
        p, self.proc, self.events = self.proc, None, False
        if p is not None:
            try:
                p.terminate()
            except OSError:
                pass

    def take(self):
        """Everything counted since the last take; starts listening on the first call."""
        self.last_take = time.time()
        if time.time() - self.own_at > 300:                # the WAN address can change (DHCP, PPPoE)
            self.own, self.own_at = self._own_addresses(), time.time()
        self.start()
        self.snapshot()
        with self.lock:
            acc, self.acc = self.acc, {}
            since, self.since = self.since, time.time()
        return {"since": since, "until": self.since, "events": self.events, "connections": len(self.seen),
                "flows": [[k[0], k[1], k[2], k[3], k[4], *v] for k, v in acc.items()]}
