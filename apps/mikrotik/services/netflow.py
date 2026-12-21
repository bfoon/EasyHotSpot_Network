"""Traffic Flow (NetFlow v5 / v9 / IPFIX) from the MikroTiks: who uses the internet, for what, and who
is attacking whom — without putting any extra load on the router beyond what Traffic Flow already costs.

The router sends one small UDP summary per connection to the box (port 2055).  The box:
* adds them up per minute into FlowStat (total, top devices, top internet addresses, top services) —
  48 hours kept, enough for "what happened last night";
* looks for attacks in the same numbers (port scans, password guessing, SYN floods, amplification DDoS,
  infected customers sending spam or scanning the internet) and raises Shield events, so blocks follow
  automatically and reach every router through protect.sync_lists.
"""
import collections
import datetime
import ipaddress
import logging
import socket
import socketserver
import struct
import threading
import time

from django.db import close_old_connections as _close_old, connection
from django.utils import timezone

def close_old_connections():
    """Fresh database connection for a long-running server thread — never inside an open transaction."""
    if not connection.in_atomic_block:
        _close_old()


log = logging.getLogger("ehs.mikrotik")
PORT = 2055
TOP = 20
KEEP_HOURS = 48

# ------------------------------------------------------------------ decoding
F_BYTES, F_PKTS, F_PROTO, F_FLAGS, F_SPORT, F_SRC, F_DPORT, F_DST = 1, 2, 4, 6, 7, 8, 11, 12
F_BYTES64, F_PKTS64 = 85, 86          # IPFIX octetTotalCount / packetTotalCount (not used by RouterOS, accepted)
F_NAT_SRC, F_NAT_DST = 225, 226


def _ip(b):
    return socket.inet_ntoa(b) if len(b) == 4 else ""


def _int(b):
    return int.from_bytes(b, "big")


def _v5(data):
    count = struct.unpack("!H", data[2:4])[0]
    out = []
    for i in range(count):
        r = data[24 + i * 48: 72 + i * 48]
        if len(r) < 48:
            break
        src, dst = _ip(r[0:4]), _ip(r[4:8])
        pkts, octs = struct.unpack("!II", r[16:24])
        sp, dp = struct.unpack("!HH", r[32:36])
        out.append({"src": src, "dst": dst, "sport": sp, "dport": dp, "proto": r[38], "flags": r[37],
                    "bytes": octs, "pkts": pkts})
    return out


class Templates:
    def __init__(self):
        self.t = {}

    def learn(self, key, body, ipfix):
        p = 0
        while p + 4 <= len(body):
            tid, n = struct.unpack("!HH", body[p:p + 4])
            p += 4
            fields = []
            for _ in range(n):
                if p + 4 > len(body):
                    return
                ft, fl = struct.unpack("!HH", body[p:p + 4])
                p += 4
                if ipfix and ft & 0x8000:      # enterprise field: skip its number
                    ft &= 0x7FFF
                    ft |= 0x10000
                    p += 4
                fields.append((ft, fl))
            self.t[key + (tid,)] = fields
            if tid < 256 or not fields:
                return


def _records(body, fields):
    size = sum(fl for _, fl in fields)
    out = []
    if not size or 65535 in (fl for _, fl in fields):
        return out
    p = 0
    while p + size <= len(body):
        rec = {}
        for ft, fl in fields:
            rec[ft] = body[p:p + fl]
            p += fl
        def g(k):
            return rec.get(k)
        src, dst = g(F_SRC), g(F_DST)
        if not src or not dst:
            continue
        f = {"src": _ip(src), "dst": _ip(dst), "sport": _int(g(F_SPORT) or b""), "dport": _int(g(F_DPORT) or b""),
             "proto": _int(g(F_PROTO) or b""), "flags": _int(g(F_FLAGS) or b""),
             "bytes": _int(g(F_BYTES) or g(F_BYTES64) or b""), "pkts": _int(g(F_PKTS) or g(F_PKTS64) or b"")}
        if g(F_NAT_SRC):
            f["nat_src"] = _ip(g(F_NAT_SRC))
        if g(F_NAT_DST):
            f["nat_dst"] = _ip(g(F_NAT_DST))
        out.append(f)
    return out


def decode(data, exporter, templates):
    """One packet → list of flow dicts.  Templates are remembered per exporter."""
    if len(data) < 4:
        return []
    ver = struct.unpack("!H", data[:2])[0]
    if ver == 5:
        return _v5(data)
    if ver == 9:
        src_id = struct.unpack("!I", data[16:20])[0]
        p, tset, ipfix = 20, 0, False
    elif ver == 10:
        src_id = struct.unpack("!I", data[12:16])[0]
        p, tset, ipfix = 16, 2, True
    else:
        return []
    key = (exporter, src_id)
    out = []
    while p + 4 <= len(data):
        sid, ln = struct.unpack("!HH", data[p:p + 4])
        if ln < 4:
            break
        body = data[p + 4:p + ln]
        if sid == tset:
            templates.learn(key, body, ipfix)
        elif sid >= 256 and key + (sid,) in templates.t:
            out += _records(body, templates.t[key + (sid,)])
        p += ln
    return out


# ------------------------------------------------------------------ meaning
SERVICES = {80: "Web", 443: "Web (secure)", 53: "DNS", 853: "DNS (secure)", 123: "Time", 22: "SSH", 25: "Mail (SMTP)",
            587: "Mail", 465: "Mail", 993: "Mail (IMAP)", 995: "Mail (POP)", 110: "Mail (POP)", 143: "Mail (IMAP)",
            3478: "Calls (STUN)", 5222: "WhatsApp / chat", 5228: "Google Play / push", 5223: "Apple push",
            1935: "Live video (RTMP)", 3389: "Remote desktop", 8291: "Winbox", 21: "FTP", 51820: "WireGuard",
            1194: "OpenVPN", 500: "VPN (IPsec)", 4500: "VPN (IPsec)", 3074: "Gaming (Xbox)", 27015: "Gaming (Steam)",
            19302: "Google Meet", 8801: "Zoom", 8443: "Web (alt)", 8080: "Web (alt)"}
PROTO = {6: "TCP", 17: "UDP", 1: "ICMP", 47: "GRE", 50: "ESP"}
_PRIVATE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")]


def service(proto, port):
    if proto == 1:
        return "Ping (ICMP)"
    name = SERVICES.get(port)
    return name or f"{PROTO.get(proto, proto)} {port}"


class Site:
    """What the box knows about one router: its customers' networks."""

    def __init__(self, mt):
        self.pk, self.name = mt.pk, mt.name
        nets = (mt.setup or {}).get("lan_nets") or []
        self.nets = [ipaddress.ip_network(n, strict=False) for n in nets] or _PRIVATE

    def local(self, ip):
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            return False
        return any(a in n for n in self.nets)


# ------------------------------------------------------------------ one minute of numbers
def _probe(f):
    """A flow from outside that could be a scanner's probe — not a server's reply to a customer. Google, Apple, Quad9…
    answer hundreds of customers on hundreds of their ports each minute; counting those replies as "address/port pairs
    tried" blocked them as port scanners, and with them TapTap's own server (TapTap K, 18 Dec 2026).
    TCP: only connections that were never answered (SYN without ACK). UDP: only from a high port to a service port
    (a reply comes from a service port to a high one)."""
    if f["proto"] == 6:
        flags = f.get("flags")
        return flags is not None and flags & 0x12 == 0x02
    if f["proto"] == 17:
        return f.get("sport", 0) >= 1024 and f.get("dport", 0) < 1024
    return False


COMBO_MAX = 60000                                                # customer × address × service per minute


class Minute:
    def __init__(self):
        self.total = [0, 0, 0]                                   # bytes, packets, flows
        self.client = collections.Counter()
        self.client_p = collections.Counter()
        self.remote = collections.Counter()
        self.app = collections.Counter()
        self.combo = collections.Counter()                       # (customer, internet address, service) → bytes
        # detection material
        self.targets = collections.defaultdict(set)              # outside src → {(dst, port)}
        self.logins = collections.Counter()                      # (outside src, dst) → new login attempts
        self.syn = collections.Counter()                         # dst → SYN-only flows
        self.syn_src = collections.defaultdict(collections.Counter)
        self.amp = collections.Counter()                         # dst → bytes from amplifier ports
        self.amp_src = collections.defaultdict(collections.Counter)
        self.out_hosts = collections.defaultdict(set)            # customer → {remote host} on one port
        self.smtp = collections.defaultdict(set)

    def add(self, site, f):
        src, dst = f["src"], f.get("nat_dst") if f.get("nat_dst") and site.local(f["nat_dst"]) else f["dst"]
        b, pk = f["bytes"], f["pkts"]
        ls, ld = site.local(src), site.local(dst)
        if ls != ld:                                             # customer ↔ internet: count it once
            self.total[0] += b
            self.total[1] += pk
            self.total[2] += 1
            cl, rm = (src, dst) if ls else (dst, src)
            port = f["dport"] if ls else f["sport"]
            self.client[cl] += b
            self.client_p[cl] += pk
            self.remote[rm] += b
            svc = service(f["proto"], port)
            self.app[svc] += b
            k = (cl, rm, svc)
            if k not in self.combo and len(self.combo) >= COMBO_MAX:   # a flood of addresses: keep the device
                k = (cl, "*", svc)
            self.combo[k] += b
        if not ls:                                               # something from outside
            if _probe(f):
                self.targets[src].add((dst, f["dport"]))
            if f["proto"] == 6 and f["dport"] in (21, 22, 23, 3389, 8291, 8728) and f["pkts"] <= 30:
                self.logins[(src, dst)] += 1
            if f["proto"] == 6 and f["flags"] & 0x12 == 0x02 and f["pkts"] <= 3:
                self.syn[dst] += 1
                self.syn_src[dst][src] += 1
            if f["proto"] == 17 and f["sport"] in (19, 53, 123, 161, 389, 1900, 11211):
                self.amp[dst] += b
                self.amp_src[dst][src] += b
        elif not ld and f["proto"] in (6, 17):                   # a customer going out
            self.out_hosts[(src, f["dport"])].add(dst)
            if f["dport"] == 25:
                self.smtp[src].add(dst)

    def detections(self):
        out = []
        for src, t in self.targets.items():
            ports = {p for _, p in t}
            if len(t) >= 60 and (len(ports) >= 30 or len({d for d, _ in t}) >= 30):
                out.append({"src_ip": src, "severity": 2, "category": "Port scan",
                            "signature": f"Port scan: {src} tried {len(t)} address/port pairs in one minute"})
        for (src, dst), n in self.logins.items():
            if n >= 20:
                out.append({"src_ip": src, "dst_ip": dst, "severity": 2, "category": "Password guessing",
                            "signature": f"Password guessing: {n} login attempts in one minute on {dst}"})
        for dst, n in self.syn.items():
            if n >= 3000:
                srcs = self.syn_src[dst]
                kind = "Distributed SYN flood (DDoS)" if len(srcs) >= 50 else "SYN flood"
                for s, _ in srcs.most_common(5):
                    out.append({"src_ip": s, "dst_ip": dst, "severity": 1, "category": "DDoS",
                                "signature": f"{kind} against {dst}: {n} half-open connections/min from {len(srcs)} sources"})
        for dst, b in self.amp.items():
            if b >= 50 * 1024 * 1024:
                srcs = self.amp_src[dst]
                for s, _ in srcs.most_common(5):
                    out.append({"src_ip": s, "dst_ip": dst, "severity": 1, "category": "DDoS",
                                "signature": f"Amplification DDoS against {dst}: {b // 1048576} MB/min of DNS/NTP/SSDP replies "
                                             f"from {len(srcs)} sources"})
        for (src, port), hosts in self.out_hosts.items():
            if len(hosts) >= 300 and port not in (53, 80, 443, 123):
                out.append({"src_ip": src, "severity": 2, "category": "Infected device",
                            "signature": f"Customer device {src} contacted {len(hosts)} internet hosts on port {port} "
                                         "in one minute (worm-like scanning)"})
        for src, hosts in self.smtp.items():
            if len(hosts) >= 30:
                out.append({"src_ip": src, "severity": 2, "category": "Infected device",
                            "signature": f"Customer device {src} sent mail to {len(hosts)} servers in one minute (spam bot)"})
        return out


class Collector:
    def __init__(self):
        self.lock = threading.Lock()
        self.minutes = {}                                        # router pk → Minute
        self.templates = Templates()
        self.sites = {}                                          # exporter ip → Site
        self.sites_at = 0
        self.seen = set()

    def site_for(self, ip):
        if time.time() - self.sites_at > 60:
            from ..models import MikroTik
            close_old_connections()
            s = {}
            for mt in MikroTik.objects.filter(enabled=True, flows_on=True):
                if (mt.setup or {}).get("flow_mode") == "counters":
                    continue
                site = Site(mt)
                for a in {mt.host, mt.nas_ip, *((mt.setup or {}).get("flow_from") or [])}:
                    if a:
                        s[a] = site
            self.sites, self.sites_at = s, time.time()
        return self.sites.get(ip)

    def feed(self, data, exporter):
        site = self.site_for(exporter)
        if not site:
            return 0
        flows = decode(data, exporter, self.templates)
        with self.lock:
            m = self.minutes.setdefault(site.pk, Minute())
            for f in flows:
                m.add(site, f)
            self.seen.add(site.pk)
        return len(flows)

    def flush(self, now=None):
        """Write the minute's numbers, raise what looks like an attack.  Called once a minute."""
        from apps.security.services.ingest import record

        from ..models import FlowStat, MikroTik
        now = (now or timezone.now()).replace(second=0, microsecond=0)
        with self.lock:
            minutes, self.minutes = self.minutes, {}
            seen, self.seen = self.seen, set()
        close_old_connections()
        rows = []
        for pk, m in minutes.items():
            def put(kind, key, b, p=0, n=0):
                rows.append(FlowStat(router_id=pk, minute=now, kind=kind, key=str(key)[:64], bytes=b, packets=p, flows=n))
            put("total", "all", *m.total)
            for k, b in m.client.most_common(TOP):
                put("client", k, b, m.client_p[k])
            for k, b in m.remote.most_common(TOP):
                put("remote", k, b)
            for k, b in m.app.most_common(TOP):
                put("app", k, b)
            try:                                         # Traffic analytics, when that module is on
                from apps.analytics.collect import enabled, from_router_minute
                if enabled():
                    from_router_minute(pk, m, now)
            except Exception:
                log.exception("analytics: router minute not stored")
            name = MikroTik.objects.filter(pk=pk).values_list("name", flat=True).first() or "router"
            for d in m.detections():
                record({"source": "mikrotik", "action": "alert",
                        **d, "signature": f"{d['signature']} — seen by {name}"[:255]})
        if rows:
            FlowStat.objects.bulk_create(rows)
        if seen:
            MikroTik.objects.filter(pk__in=seen).update(last_flow=timezone.now())
        return len(rows)


def cleanup():
    from ..models import FlowStat
    return FlowStat.objects.filter(minute__lt=timezone.now() - datetime.timedelta(hours=KEEP_HOURS)).delete()[0]


COLLECTOR = Collector()


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            COLLECTOR.feed(self.request[0], self.client_address[0])
        except Exception:
            log.exception("bad flow packet from %s", self.client_address[0])


class _Server(socketserver.UDPServer):
    allow_reuse_address = True


def serve(bind="0.0.0.0", port=PORT):
    srv = _Server((bind, port), _Handler)       # one thread: packets are tiny, decoding is cheap
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def ticker():
        while True:
            time.sleep(60 - time.time() % 60)
            try:
                COLLECTOR.flush()
            except Exception:
                log.exception("flow flush failed")
    threading.Thread(target=ticker, daemon=True).start()
    log.info("Traffic Flow collector on %s:%s", bind, port)
    return srv


# ------------------------------------------------------------------ switching it on at the router
def _lan(c, wan):
    lan, addrs = [], []
    for a in c.get_resource("/ip/address").get():
        if not a.get("address"):
            continue
        addrs.append(a["address"].split("/")[0])
        if a.get("disabled") == "true" or (wan and a.get("interface") == wan):
            continue
        try:
            lan.append(str(ipaddress.ip_interface(a["address"]).network))
        except ValueError:
            pass
    return sorted(set(n for n in lan if not n.startswith("127."))), addrs


def _ours(row, mt, box=None):
    """A traffic-flow target this box made: tagged with its comment, or — on RouterOS versions whose targets take no
    comment — sending to this box (its address now, or the one it had when it made it) on the box's port."""
    from .routeros import TAG
    if (row.get("comment") or "").startswith(TAG):
        return True
    known = (mt.setup or {}).get("flow_target") or {}
    dsts = {d for d in (box, mt.box_address, known.get("dst")) if d}
    return str(row.get("port") or "") == str(known.get("port") or PORT) and \
        (row.get("dst-address") or "").split(":")[0] in dsts


def enable(mt):
    """Traffic Flow (IPFIX/NetFlow) to the box when the router can; otherwise counters mode.
    Nothing on the router is changed until the box knows the router has what it needs."""
    from .protect import wan_of
    from .routeros import TAG, api, box_address
    mode = "flow"
    with api(mt, timeout=15) as c:
        try:
            wan = wan_of(c, mt)
        except Exception:
            wan = mt.wan_interface
        lan, src_addrs = _lan(c, wan)
        tf, prev = None, {}
        try:
            tf = c.get_resource("/ip/traffic-flow")
            prev = (tf.get() or [{}])[0]
            tg = c.get_resource("/ip/traffic-flow/target")
            targets = tg.get()
        except Exception as e:
            if "no such command" not in str(e).lower():
                raise
            mode = "counters"
            # An earlier box version switched Traffic Flow on before finding no targets menu: undo exactly that.
            if prev.get("enabled") == "true" and prev.get("interfaces") == "all" and \
                    prev.get("active-flow-timeout") == "1m" and prev.get("inactive-flow-timeout") == "15s":
                try:
                    tf.call("set", {"enabled": "no"})
                except Exception:
                    pass
        if mode == "flow":
            box = mt.box_address or box_address(mt)
            for row in targets:
                if _ours(row, mt, box):
                    tg.remove(id=row["id"])
            ver = "ipfix" if str(mt.version or "").startswith("7") else "9"
            row = {"dst-address": box, "port": str(PORT), "version": ver}
            try:
                tg.add(**row, comment=f"{TAG}: traffic flow")
            except Exception as e:
                # many RouterOS versions have no comment on traffic-flow targets ("unknown parameter comment"):
                # the box then knows its target by address and port (kept in setup["flow_target"])
                if "unknown parameter" not in str(e).lower():
                    raise
                tg.add(**row)
            tf.call("set", {"enabled": "yes", "interfaces": "all", "active-flow-timeout": "1m",
                            "inactive-flow-timeout": "15s"})
    setup = dict(mt.setup or {})
    if mode == "flow":
        setup["flow_target"] = {"dst": box, "port": PORT}
        setup.setdefault("flow_prev", {"enabled": prev.get("enabled", "false"), "interfaces": prev.get("interfaces", "all")})
    setup.update({"flow_mode": mode, "lan_nets": lan, "flow_from": src_addrs})
    mt.setup, mt.flows_on = setup, True
    mt.wan_interface = mt.wan_interface or (wan or "")
    mt.save()
    return mode


def disable(mt):
    from .routeros import TAG, api
    setup = dict(mt.setup or {})
    if setup.get("flow_mode", "flow") == "flow":
        prev = setup.get("flow_prev") or {"enabled": "false", "interfaces": "all"}
        with api(mt, timeout=15) as c:
            tg = c.get_resource("/ip/traffic-flow/target")
            for row in tg.get():
                if _ours(row, mt):
                    tg.remove(id=row["id"])
            tf = c.get_resource("/ip/traffic-flow")
            en = "yes" if prev.get("enabled") in ("true", "yes") else "no"
            tf.call("set", {"enabled": en, "interfaces": prev.get("interfaces") or "all"})
    setup.pop("flow_prev", None)
    setup.pop("flow_mode", None)
    setup.pop("flow_target", None)
    mt.setup, mt.flows_on = setup, False
    mt.save()


# ------------------------------------------------------------------ counters mode (no Traffic Flow on the router)
def _n(v):
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _is_ip(v):
    try:
        ipaddress.ip_address(v)
        return True
    except ValueError:
        return False


def _queue_key(q):
    """A simple queue's device: its IP (10.5.50.20/32) or, for queues on an interface such as
    <pppoe-client2> (PPPoE, hotspot dynamic queues), that interface's name."""
    t = (q.get("target") or "").split(",")[0].strip()
    ip = t.split("/")[0]
    if _is_ip(ip):
        try:                                     # a queue for a whole network (192.168.88.0/24) is not a device
            if ipaddress.ip_network(t, strict=False).num_addresses > 1:
                return None
        except ValueError:
            pass
        return ip
    name = t.strip("<>") or (q.get("name") or "").strip("<>")
    return name[:64] or None


def poll_counters(mt, now=None):
    """One light read a minute: the internet interface's byte counters and the per-device counters the
    router keeps anyway (hotspot users, simple queues).  Gives totals and top devices — no services,
    internet addresses or attack detection, which need Traffic Flow."""
    from django.core.cache import cache

    from ..models import FlowStat
    from .routeros import api
    now = (now or timezone.now()).replace(second=0, microsecond=0)
    cur = {"wan": 0, "dev": {}}
    with api(mt, timeout=10) as c:
        for i in c.get_resource("/interface").get():
            if i.get("name") == mt.wan_interface:
                cur["wan"] = _n(i.get("rx-byte")) + _n(i.get("tx-byte"))
        if mt.mode == "hotspot":
            try:
                for u in c.get_resource("/ip/hotspot/active").get():
                    if u.get("address"):
                        cur["dev"][u["address"]] = _n(u.get("bytes-in")) + _n(u.get("bytes-out"))
            except Exception:
                pass
        try:
            for q in c.get_resource("/queue/simple").get():
                key = _queue_key(q)
                if key and key not in cur["dev"]:
                    up, _, down = (q.get("bytes") or "0/0").partition("/")
                    cur["dev"][key] = _n(up) + _n(down)
        except Exception:
            pass
    key = f"mikrotik:counters:{mt.pk}"
    prev = cache.get(key)
    cache.set(key, cur, 3600)
    if not prev:
        return 0
    rows = []
    d = cur["wan"] - prev["wan"]
    if cur["wan"] and d >= 0:
        rows.append(FlowStat(router=mt, minute=now, kind="total", key="all", bytes=d))
    deltas = {ip: b - prev["dev"].get(ip, 0) for ip, b in cur["dev"].items()}
    for ip, b in sorted(deltas.items(), key=lambda x: -x[1])[:TOP]:
        if b > 0:
            rows.append(FlowStat(router=mt, minute=now, kind="client", key=ip, bytes=b))
    if not cur["wan"] and deltas:                     # no internet interface known: total from the devices
        rows.append(FlowStat(router=mt, minute=now, kind="total", key="all", bytes=sum(b for b in deltas.values() if b > 0)))
    FlowStat.objects.bulk_create(rows)
    type(mt).objects.filter(pk=mt.pk).update(last_flow=timezone.now())
    return len(rows)


# ------------------------------------------------------------------ reading it back for the pages
def report(mt, hours=6):
    from django.db.models import Sum

    from apps.hotspot.models import Session
    from apps.security.models import SecurityEvent

    from ..models import FlowStat
    since = timezone.now() - datetime.timedelta(hours=hours)
    q = FlowStat.objects.filter(router=mt, minute__gte=since)
    step = 1 if hours <= 2 else 5 if hours <= 12 else 15
    buckets = collections.OrderedDict()
    for minute, b in q.filter(kind="total").order_by("minute").values_list("minute", "bytes"):
        t = minute.replace(minute=minute.minute - minute.minute % step)
        buckets[t] = buckets.get(t, 0) + b
    timeline = [[int(t.timestamp()), round(b * 8 / (step * 60))] for t, b in buckets.items()]     # [time, bits/s]

    def top(kind, n=15):
        return list(q.filter(kind=kind).values("key").annotate(b=Sum("bytes")).order_by("-b")[:n])
    clients = top("client")
    who = {}
    ips = [c["key"] for c in clients if _is_ip(c["key"])]          # counters mode can name interfaces
    for s in (Session.objects.filter(nas=mt, ip__in=ips, started_at__gte=since - datetime.timedelta(hours=24))
              .select_related("voucher", "member").order_by("started_at")):
        who[s.ip] = s.label
    for c in clients:
        c["who"] = who.get(c["key"], "")
    total = q.filter(kind="total").aggregate(b=Sum("bytes"), f=Sum("flows"))
    events = SecurityEvent.objects.filter(source="mikrotik", created__gte=since,
                                          signature__contains=mt.name).order_by("-created")[:40]
    return {"hours": hours, "timeline": timeline, "clients": clients, "remotes": top("remote"), "apps": top("app", 12),
            "total_bytes": total["b"] or 0, "total_flows": total["f"] or 0, "events": events,
            "peak": max((x[1] for x in timeline), default=0)}
