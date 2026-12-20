"""Network doctor & tools — the root side. Everything here only measures: nothing changes how the box routes.

    net_facts     the ports (speed, duplex, errors, drops), CPU (and softirq per core), memory, connection table,
                  queues (CAKE/HTB and their drops), default routes of every table, whether the IPS is inline
    speedtest     download or upload through one line (curl bound to its port, parallel streams), the latency
                  idle and while loaded (bufferbloat)
    line_round    one ping to each line's gateway and to the public targets, through that line — the line watch
    wan_share     the connection table by line: how many connections and which devices go out each line
    dns_bench     how fast each DNS server answers each name
    mtu_probe     the biggest packet that passes a line unbroken
    port_check    can a TCP port be reached, through one line
    capture       a packet capture (tcpdump) for Wireshark, a few seconds, kept a day

The parsers are plain functions (tests feed them real command output)."""
import concurrent.futures as cf
import glob
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time

from engine.util import ip4, ifname

LOCK_FREE = {"net_facts", "speedtest", "line_round", "wan_share", "dns_bench", "mtu_probe", "port_check", "capture"}
OWN = {}
CAPTURE_DIR = "/var/lib/easyhotspot/captures"
DOWN_URL = "https://speed.cloudflare.com/__down?bytes={n}"
UP_URL = "https://speed.cloudflare.com/__up"
FALLBACK_DOWN = "https://proof.ovh.net/files/100Mb.dat"
HOST_RE = re.compile(r"^[A-Za-z0-9.\-:]{1,253}$")
FILTER_RE = re.compile(r"^[A-Za-z0-9 .:/()!&|<>=\-]{0,200}$")
RTT_RE = re.compile(r"= ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+)")
LOSS_RE = re.compile(r"(\d+(?:\.\d+)?)% packet loss")
TIME_RE = re.compile(r"time[=<]([\d.]+)\s*ms")


def _dry(self):
    from agent.core import RecordingRunner
    return isinstance(self.runner, RecordingRunner)


def _host(v):
    v = str(v or "").strip()
    if not HOST_RE.match(v):
        raise ValueError("bad target")
    return v


def _clamp(v, lo, hi, default):
    try:
        return max(lo, min(hi, type(default)(v)))
    except (TypeError, ValueError):
        return default


# ------------------------------------------------------------------ parsers
def parse_ping(out):
    """ping's summary → {"sent", "got", "loss", "min", "avg", "max", "mdev"} (ms; None when nothing came back)."""
    out = out or ""
    loss = LOSS_RE.search(out)
    m = RTT_RE.search(out)
    sent = re.search(r"(\d+) packets transmitted, (\d+) (?:packets )?received", out)
    r = {"loss": float(loss.group(1)) if loss else 100.0, "sent": int(sent.group(1)) if sent else 0,
         "got": int(sent.group(2)) if sent else 0, "min": None, "avg": None, "max": None, "mdev": None}
    if m:
        r.update(min=float(m.group(1)), avg=float(m.group(2)), max=float(m.group(3)), mdev=float(m.group(4)))
    return r


def parse_curl(out):
    """-w '%{size_download} %{size_upload} %{time_starttransfer} %{time_total} %{http_code}' → dict."""
    p = (out or "").strip().split()
    try:
        return {"down": int(float(p[0])), "up": int(float(p[1])), "start": float(p[2]), "total": float(p[3]),
                "code": p[4]}
    except (IndexError, ValueError):
        return {"down": 0, "up": 0, "start": 0.0, "total": 0.0, "code": "000"}


def parse_conntrack(text, limit=300000):
    """`conntrack -L` lines → {"total", "marks": {mark: {"conns", "sources": n, "top": [[ip, conns], …]}}}."""
    marks, total = {}, 0
    for i, line in enumerate((text or "").splitlines()):
        if i >= limit:
            break
        src = re.search(r"\bsrc=(\S+)", line)
        if not src:
            continue
        total += 1
        mk = re.search(r"\bmark=(\d+)", line)
        mark = int(mk.group(1)) & 0xff if mk else 0
        d = marks.setdefault(mark, {"conns": 0, "src": {}})
        d["conns"] += 1
        d["src"][src.group(1)] = d["src"].get(src.group(1), 0) + 1
    out = {}
    for mark, d in marks.items():
        top = sorted(d["src"].items(), key=lambda x: -x[1])[:15]
        out[str(mark)] = {"conns": d["conns"], "sources": len(d["src"]), "top": [[ip, n] for ip, n in top]}
    return {"total": total, "marks": out}


def parse_cpu(a, b):
    """Two reads of /proc/stat → {"busy", "softirq", "cores": [{"cpu", "busy", "softirq"}]} in %."""
    def rows(text):
        d = {}
        for line in (text or "").splitlines():
            p = line.split()
            if p and p[0].startswith("cpu"):
                d[p[0]] = [int(x) for x in p[1:9]] + [0] * (8 - len(p[1:9]))
        return d
    ra, rb = rows(a), rows(b)
    out = {"busy": None, "softirq": None, "cores": []}
    for name in rb:
        if name not in ra:
            continue
        diff = [y - x for x, y in zip(ra[name], rb[name])]
        tot = sum(diff) or 1
        idle = diff[3] + diff[4]
        row = {"cpu": name, "busy": round(100 * (tot - idle) / tot, 1), "softirq": round(100 * diff[6] / tot, 1)}
        if name == "cpu":
            out["busy"], out["softirq"] = row["busy"], row["softirq"]
        else:
            out["cores"].append(row)
    return out


def parse_qdisc(text):
    """`tc -s qdisc show` → {dev: {"kind", "bandwidth", "dropped", "overlimits", "backlog"}} (the root qdisc)."""
    out, cur = {}, None
    for line in (text or "").splitlines():
        m = re.match(r"qdisc (\S+) (\S+) (?:dev (\S+) )?root", line)
        if m:
            dev = m.group(3) or ""
            bw = re.search(r"bandwidth (\S+)", line)
            cur = out.setdefault(dev, {"kind": m.group(1), "bandwidth": bw.group(1) if bw else "", "dropped": 0,
                                       "overlimits": 0, "backlog": ""})
            continue
        if line.startswith("qdisc"):
            cur = None
            continue
        if cur is not None:
            s = re.search(r"Sent \d+ bytes \d+ pkt \(dropped (\d+), overlimits (\d+)", line)
            if s:
                cur["dropped"], cur["overlimits"] = int(s.group(1)), int(s.group(2))
            b = re.search(r"backlog (\S+)", line)
            if b:
                cur["backlog"] = b.group(1)
    return out


def parse_dig(out):
    """dig's stats → (ms or None, status)."""
    t = re.search(r"Query time: (\d+) msec", out or "")
    s = re.search(r"status: ([A-Z]+)", out or "")
    return (int(t.group(1)) if t else None), (s.group(1) if s else "")


# ------------------------------------------------------------------ helpers
def _read(path, default=""):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def _run(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def _ping_cmd(target, iface=None, count=5, interval=0.2, deadline=None, size=None, df=False, wait=1):
    cmd = ["ping", "-n", "-c", str(count), "-i", str(interval), "-W", str(wait)]
    if deadline:
        cmd += ["-w", str(deadline)]
    if iface:
        cmd += ["-I", ifname(iface)]
    if size is not None:
        cmd += ["-s", str(int(size))]
    if df:
        cmd += ["-M", "do"]
    return cmd + [_host(target)]


# ------------------------------------------------------------------ commands
def cmd_net_facts(self):
    if _dry(self):
        return {"dry": True, "ifaces": {}, "cpu": {}, "routes": []}
    ifaces = {}
    for path in sorted(glob.glob("/sys/class/net/*")):
        name = os.path.basename(path)
        if name == "lo" or name.startswith(("ifb_", "veth")):
            continue
        st = {k: int(_read(f"{path}/statistics/{k}", "0") or 0) for k in
              ("rx_bytes", "tx_bytes", "rx_errors", "tx_errors", "rx_dropped", "tx_dropped", "rx_crc_errors",
               "collisions")}
        speed = _read(f"{path}/speed", "")
        ifaces[name] = {"state": _read(f"{path}/operstate"), "mtu": int(_read(f"{path}/mtu", "0") or 0),
                        "speed": int(speed) if speed.lstrip("-").isdigit() else None,
                        "duplex": _read(f"{path}/duplex"), "carrier": _read(f"{path}/carrier") == "1",
                        "wireless": os.path.exists(f"{path}/wireless"), "virtual": not os.path.exists(f"{path}/device"),
                        **st}
    a = _read("/proc/stat")
    time.sleep(1.0)
    b = _read("/proc/stat")
    cpu = parse_cpu(a, b)
    cpu["load"] = [float(x) for x in _read("/proc/loadavg", "0 0 0").split()[:3]]
    cpu["count"] = os.cpu_count() or 1
    mem = {}
    for line in _read("/proc/meminfo").splitlines():
        k, _, v = line.partition(":")
        if k in ("MemTotal", "MemAvailable"):
            mem[k] = int(v.split()[0]) * 1024
    rc, routes_js, _ = _run(["ip", "-j", "-4", "route", "show", "table", "all", "default"], timeout=10)
    try:
        routes = [{"gateway": r.get("gateway", ""), "dev": r.get("dev", ""), "table": str(r.get("table", "main")),
                   "metric": r.get("metric", 0)} for r in json.loads(routes_js or "[]")]
    except ValueError:
        routes = []
    rc, addr_js, _ = _run(["ip", "-j", "-4", "addr", "show"], timeout=10)
    addrs = {}
    try:
        for i in json.loads(addr_js or "[]"):
            addrs[i.get("ifname", "")] = [a.get("local") for a in i.get("addr_info", []) if a.get("local")]
    except ValueError:
        pass
    rc, qd, _ = _run(["tc", "-s", "qdisc", "show"], timeout=10)
    rc, rules, _ = _run(["nft", "list", "ruleset"], timeout=15)
    count = int(_read("/proc/sys/net/netfilter/nf_conntrack_count", "0") or 0)
    mx = int(_read("/proc/sys/net/netfilter/nf_conntrack_max", "0") or 0)
    return {"ifaces": ifaces, "cpu": cpu, "mem": mem, "routes": routes, "addrs": addrs, "qdisc": parse_qdisc(qd),
            "conntrack": {"count": count, "max": mx}, "ips_inline": bool(re.search(r"\bqueue\b", rules or "")),
            "bbr": _read("/proc/sys/net/ipv4/tcp_congestion_control"), "at": time.time()}


def cmd_speedtest(self, iface=None, direction="down", seconds=8, max_mb=40, streams=4, url="", ping_target="1.1.1.1"):
    """Measure one line: `streams` downloads (or uploads) at once for `seconds`, bound to its port, with a ping
    running alongside — the latency while the line is full shows bufferbloat."""
    if direction not in ("down", "up"):
        raise ValueError("down or up")
    seconds = _clamp(seconds, 3, 30, 8)
    streams = _clamp(streams, 1, 8, 4)
    max_mb = _clamp(max_mb, 1, 1000, 40)
    if url and not re.match(r"^https?://[A-Za-z0-9.\-:/?=&_%~+]{1,400}$", url):
        raise ValueError("bad test address")
    target = _host(ping_target)
    dev = ["--interface", ifname(iface)] if iface else []
    if _dry(self):
        return {"dry": True, "iface": iface, "direction": direction, "mbps": 0.0}
    idle = parse_ping(_run(_ping_cmd(target, iface, count=5), timeout=15)[1])
    per = int(max_mb * 1_000_000 / streams)
    w = "%{size_download} %{size_upload} %{time_starttransfer} %{time_total} %{http_code}"
    blob = None
    if direction == "up":
        fd, blob = tempfile.mkstemp(prefix="ehs-up-")
        with os.fdopen(fd, "wb") as f:
            chunk = os.urandom(1 << 20)
            for _ in range(max(1, per >> 20)):
                f.write(chunk)
    tries = [url] if url and direction == "down" else ([DOWN_URL.format(n=per), FALLBACK_DOWN] if direction == "down"
                                                         else [UP_URL])
    result, server = None, ""
    try:
        for link in tries:
            pinger = subprocess.Popen(_ping_cmd(target, iface, count=int(seconds / 0.25), interval=0.25,
                                                deadline=seconds + 1), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      text=True)
            cmd = ["curl", "-s", "-o", "/dev/null", "-m", str(seconds), "--connect-timeout", "5", *dev, "-w", w]
            if direction == "up":
                cmd += ["--data-binary", f"@{blob}", "-H", "Content-Type: application/octet-stream"]
            t0 = time.monotonic()
            procs = [subprocess.Popen(cmd + [link], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                     for _ in range(streams)]
            parts = []
            for p in procs:
                try:
                    out, _ = p.communicate(timeout=seconds + 15)
                except subprocess.TimeoutExpired:
                    p.kill()
                    out = ""
                parts.append(parse_curl(out))
            wall = time.monotonic() - t0
            try:
                loaded = parse_ping(pinger.communicate(timeout=5)[0])
            except subprocess.TimeoutExpired:
                pinger.kill()
                loaded = parse_ping("")
            moved = sum(p["up" if direction == "up" else "down"] for p in parts)
            if moved > 0:
                busy = max([p["total"] - p["start"] for p in parts if p["total"] > p["start"]] or [wall])
                result = {"bytes": moved, "seconds": round(busy, 2), "mbps": round(moved * 8 / max(busy, 0.2) / 1e6, 2),
                          "codes": [p["code"] for p in parts], "loaded": loaded}
                server = link.split("/")[2]
                break
    finally:
        if blob:
            os.unlink(blob)
    out = {"iface": iface, "direction": direction, "streams": streams, "server": server, "idle_ms": idle["avg"],
           "idle_loss": idle["loss"], "jitter_ms": idle["mdev"]}
    if not result:
        out.update(mbps=0.0, bytes=0, error="No test server answered through this line.")
        return out
    ld = result.pop("loaded")
    out.update(result, loaded_ms=ld["avg"], loaded_max_ms=ld["max"], loaded_loss=ld["loss"])
    return out


def cmd_line_round(self, lines, targets=("1.1.1.1", "8.8.8.8")):
    """One ping each, through each line, all at once → {iface: {"gw": ms|None, target: ms|None}}."""
    targets = [_host(t) for t in list(targets)[:4]]
    jobs = []
    for ln in (lines or [])[:8]:
        iface = ifname(ln["iface"]) if ln.get("iface") else None
        if ln.get("gw"):
            jobs.append((ln.get("iface") or "", "gw", ip4(ln["gw"]), iface))
        for t in targets:
            jobs.append((ln.get("iface") or "", t, t, iface))
    if _dry(self):
        return {}

    def one(job):
        key, label, target, iface = job
        rc, out, _ = _run(_ping_cmd(target, iface, count=1, wait=1), timeout=4)
        m = TIME_RE.search(out or "")
        return key, label, (float(m.group(1)) if rc == 0 and m else None)

    res = {}
    with cf.ThreadPoolExecutor(max_workers=min(16, len(jobs) or 1)) as ex:
        for key, label, ms in ex.map(one, jobs):
            res.setdefault(key, {})[label] = ms
    return res


def cmd_wan_share(self):
    if _dry(self):
        return {"total": 0, "marks": {}}
    rc, out, err = _run(["conntrack", "-L", "-o", "extended"], timeout=40)
    if rc != 0 and not out:
        rc, out, err = _run(["conntrack", "-L"], timeout=40)
    return parse_conntrack(out)


def cmd_dns_bench(self, servers, names):
    servers = [ip4(s) for s in list(servers)[:8]]
    names = [_host(n) for n in list(names)[:10]]
    if _dry(self):
        return {"rows": []}

    def one(pair):
        s, n = pair
        rc, out, _ = _run(["dig", "+tries=1", "+time=2", "+noall", "+stats", "+comments", f"@{s}", n, "A"], timeout=6)
        ms, status = parse_dig(out)
        return {"server": s, "name": n, "ms": ms, "status": status or ("TIMEOUT" if ms is None else "")}

    pairs = [(s, n) for s in servers for n in names]
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        rows = list(ex.map(one, pairs))
    return {"rows": rows}


def cmd_mtu_probe(self, target="1.1.1.1", iface=None):
    """The biggest packet that reaches `target` without being split: 1500 on Ethernet, 1492 on PPPoE…"""
    target = _host(target)
    if _dry(self):
        return {"mtu": None}

    def ok(size):
        rc, _, _ = _run(_ping_cmd(target, iface, count=1, size=size, df=True, wait=1), timeout=4)
        return rc == 0

    if not ok(56):
        return {"mtu": None, "error": f"{target} does not answer pings through this line"}
    if ok(1472):
        return {"mtu": 1500, "tested": 1472}
    lo, hi = 548, 1472
    if not ok(lo):
        return {"mtu": None, "error": "even small whole packets are refused — the line breaks every big packet"}
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if ok(mid):
            lo = mid
        else:
            hi = mid
    return {"mtu": lo + 28, "tested": lo}


def cmd_port_check(self, host, port, iface=None, timeout=4):
    host = _host(host)
    port = _clamp(port, 1, 65535, 80)
    if _dry(self):
        return {"open": None}
    try:
        ip = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
    except OSError as e:
        return {"open": False, "error": f"the name does not resolve ({e})"}
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(_clamp(timeout, 1, 10, 4))
    try:
        if iface:
            s.setsockopt(socket.SOL_SOCKET, 25, ifname(iface).encode() + b"\0")    # SO_BINDTODEVICE
        t0 = time.monotonic()
        rc = s.connect_ex((ip, port))
        ms = round((time.monotonic() - t0) * 1000, 1)
    except OSError as e:
        return {"open": False, "ip": ip, "error": str(e)}
    finally:
        s.close()
    reason = {0: "", 111: "refused (nothing listens there)", 110: "no answer (blocked on the way?)",
              11: "no answer (blocked on the way?)", 113: "no route"}.get(rc, os.strerror(rc) if rc else "")
    return {"open": rc == 0, "ip": ip, "ms": ms if rc == 0 else None, "error": reason}


def cmd_capture(self, iface, flt="", seconds=10, max_mb=20):
    """tcpdump for a few seconds into CAPTURE_DIR (readable by the web app, removed after a day)."""
    iface = ifname(iface) if iface != "any" else "any"
    if not FILTER_RE.match(flt or ""):
        raise ValueError("the filter may hold letters, digits, spaces and . : / ( ) ! & | < > = -")
    seconds = _clamp(seconds, 2, 120, 10)
    max_mb = _clamp(max_mb, 1, 200, 20)
    if _dry(self):
        return {"dry": True}
    if not shutil.which("tcpdump"):
        return {"error": "tcpdump is not installed (sudo apt install tcpdump)"}
    os.makedirs(CAPTURE_DIR, exist_ok=True)
    for old in glob.glob(f"{CAPTURE_DIR}/cap-*.pcap"):
        if time.time() - os.path.getmtime(old) > 86400:
            os.unlink(old)
    name = time.strftime("cap-%Y%m%d-%H%M%S-") + os.urandom(3).hex() + ".pcap"
    path = os.path.join(CAPTURE_DIR, name)
    packets = int(max_mb * 1_000_000 / 400)
    cmd = ["timeout", str(seconds), "tcpdump", "-i", iface, "-n", "-s", "0", "-U", "-c", str(packets), "-w", path]
    if flt.strip():
        cmd += flt.split()
    rc, out, err = _run(cmd, timeout=seconds + 15)
    if not os.path.exists(path):
        return {"error": (err or "tcpdump did not start").strip().splitlines()[-1][:300]}
    try:
        import pwd
        p = pwd.getpwnam("ehs")
        os.chown(CAPTURE_DIR, p.pw_uid, p.pw_gid)
        os.chown(path, p.pw_uid, p.pw_gid)
    except (KeyError, OSError):
        os.chmod(path, 0o644)
    m = re.search(r"(\d+) packets? captured", err or "")
    return {"name": name, "bytes": os.path.getsize(path), "packets": int(m.group(1)) if m else None}


COMMANDS = {k: v for k, v in dict(globals()).items() if k.startswith("cmd_")}


def attach(agent_cls):
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, fn)
