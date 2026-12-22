"""The MikroTik that gives the box's customers the internet, as TapTap should see it.

When customers connect through a MikroTik the box manages (hotspot or gateway mode: the router lets them on, the box
answers their logins), their traffic never touches the box's own uplink: it leaves through the MikroTik's internet
lines — its ether1 and ether3, shared by the load balancing set up on the box. TapTap only knew the box's side
(one line, "out of use", nobody placed on it). So once a minute, on the login the minute's poll already holds, the
box reads that router for TapTap:

* its internet lines, exactly as RouterOS has them: ports, DHCP / PPPoE clients, addresses, default and tagged
  routes, the line-sharing mangle rules, source NAT, the interface lists, hotspot servers, routing tables — only the
  fields TapTap's line pages read (never a password or a secret);
* each line's speed now (monitor-traffic once), and its byte counters;
* where every customer is: the line their connections leave through (the connection mark the box's load balancing
  gives each connection, else the address the reply comes back to), and the port of the router they are plugged
  into or associated with (bridge host table, else the hotspot host's port or server);
* the load balancing set up on the box (method, weights, the address each line watches).

The result waits in the box's cache; TapTap Link's heartbeat carries it (``ups``) once a minute — the tables only
when they changed, or every five minutes — and TapTap shows the lines of that router on the box's internet pages,
with every customer on the line and port they really use (TapTap core/ehs_upstream.py). Only the router that
carries most of the box's customers online is sent.
"""
import contextlib
import hashlib
import json
import logging
import time

from django.core.cache import cache

log = logging.getLogger("ehs.mikrotik")

KEY = "mt:upstream:{}"                   # the latest read of one router
TTL = 600
SENT = "taptap:upstream:sent"            # (doc at, tables version, when tables went last) of the last heartbeat
TABLES_EVERY = 300
CONN_MAX = 60000                         # connections read at most (a busy router: tens of thousands)
FIELDS = {
    "/interface": "name,type,running,disabled,mac-address,comment,default-name,rx-byte,tx-byte,mtu",
    "/ip/dhcp-client": "interface,status,address,gateway,disabled,add-default-route,default-route-distance,"
                       "use-peer-dns,comment,dhcp-server,expires-after,dynamic",
    "/interface/pppoe-client": "name,interface,running,disabled,user,comment,add-default-route,"
                               "default-route-distance,use-peer-dns",
    "/ip/address": "address,interface,actual-interface,network,disabled,dynamic,invalid,comment",
    "/ip/route": "dst-address,gateway,immediate-gw,gateway-status,distance,active,disabled,dynamic,routing-table,"
                 "routing-mark,comment,check-gateway,scope,target-scope,vrf-interface,static,dhcp,connect",
    "/ip/firewall/mangle": "chain,action,new-routing-mark,new-connection-mark,connection-mark,routing-mark,"
                           "per-connection-classifier,in-interface,in-interface-list,out-interface,"
                           "out-interface-list,src-address,dst-address,src-address-list,dst-address-list,"
                           "dst-address-type,passthrough,disabled,dynamic,comment,bytes,packets",
    "/ip/firewall/nat": "chain,action,out-interface,out-interface-list,src-address,src-address-list,to-addresses,"
                        "disabled,dynamic,comment,bytes",
    "/interface/list": "name,comment,dynamic",
    "/interface/list/member": "list,interface,disabled,dynamic",
    "/ip/hotspot": "name,interface,disabled,address-pool,profile",
    "/routing/table": "name,fib,disabled,dynamic,comment",
    "/routing/rule": "src-address,dst-address,routing-mark,interface,action,table,disabled,comment",
}
ROWS_MAX = {"/ip/route": 300, "/ip/firewall/mangle": 300, "/interface": 200, "/ip/address": 200}


def _txt(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    return "" if v is None else str(v)


def _clean(path, rows):
    keep = set(FIELDS[path].split(",")) | {"id"}
    out = []
    for r in rows or []:
        row = {k: _txt(v) for k, v in (r or {}).items() if k in keep and v not in (None, "")}
        if path == "/ip/route":                # what a line page needs: defaults, tagged, the watch routes
            dst = row.get("dst-address", "")
            if not (dst == "0.0.0.0/0" or row.get("comment") or dst.endswith("/32") or row.get("routing-table", "main")
                    not in ("main", "")):
                continue
        if path == "/ip/firewall/mangle" and row.get("action") not in ("mark-routing", "mark-connection", "accept"):
            continue
        if path == "/ip/firewall/nat" and row.get("chain") != "srcnat":
            continue
        out.append(row)
    return out[:ROWS_MAX.get(path, 100)]


def carrier(now_sessions=None):
    """The MikroTik that carries most of the box's customers online now (they reach the internet through it)."""
    from apps.hotspot.models import Session

    from ..models import MikroTik
    counts = {}
    for nas_id in (Session.objects.filter(status="active", nas__isnull=False).values_list("nas_id", flat=True)[:5000]
                   if now_sessions is None else now_sessions):
        counts[nas_id] = counts.get(nas_id, 0) + 1
    if not counts:
        return None, 0
    total = Session.objects.filter(status="active").count()
    pk, n = max(counts.items(), key=lambda x: x[1])
    if n * 2 < total:                            # most customers are on the box's own hotspot: its own lines
        return None, n
    return MikroTik.objects.filter(pk=pk, enabled=True).first(), n


def wanted():
    """Read the upstream router only for a box TapTap manages (nobody else looks at it)."""
    try:
        from apps.taptap.models import TapTapLink
        link = TapTapLink.get()
        return bool(link.enabled and link.mode != "off")
    except Exception:
        return False


def _wan_names(tables, mt):
    names = [d.get("interface") for d in tables.get("/ip/dhcp-client", []) if d.get("disabled") != "true"]
    names += [p.get("name") for p in tables.get("/interface/pppoe-client", []) if p.get("disabled") != "true"]
    names += [w.get("iface") for w in (mt.balance or {}).get("wans", [])]
    for r in tables.get("/ip/route", []):
        if r.get("dst-address") == "0.0.0.0/0":
            gw = r.get("immediate-gw") or r.get("gateway-status") or ""
            if "%" in gw:
                names.append(gw.split("%")[-1].split()[0])
    return [n for n in dict.fromkeys(names) if n]


def _line_of(tables, mt, wan_names):
    """→ (connection mark → line, internet address → line)."""
    from .balance import mark
    marks = {mark(n): n for n in wan_names}
    for r in tables.get("/ip/firewall/mangle", []):        # a hand-made or TapTap sharing setup: its own marks
        cm, rm = r.get("new-connection-mark"), r.get("new-routing-mark")
        for n in wan_names:
            if cm and n in cm and cm not in marks:
                marks[cm] = n
            if rm and n in rm and rm not in marks:
                marks[rm] = n
    addrs = {}
    for a in tables.get("/ip/address", []):
        iface = a.get("actual-interface") or a.get("interface")
        if iface in wan_names:
            addrs[a.get("address", "").split("/")[0]] = iface
    for d in tables.get("/ip/dhcp-client", []):
        if d.get("interface") in wan_names and d.get("address"):
            addrs[d["address"].split("/")[0]] = d["interface"]
    return marks, addrs


def _people(conns, marks, addrs):
    """{customer ip: {line: connections}} from the router's connection table."""
    out = {}
    for c in conns[:CONN_MAX]:
        src = str(c.get("src-address") or "").rsplit(":", 1)[0]
        if not src:
            continue
        line = marks.get(str(c.get("connection-mark") or ""))
        if not line:
            line = addrs.get(str(c.get("reply-dst-address") or "").rsplit(":", 1)[0])
        if not line:
            continue
        per = out.setdefault(src, {})
        per[line] = per.get(line, 0) + 1
    return out


def _ports(hosts, hs_hosts, servers):
    """{mac: port} — the bridge port a customer's device is on, else its hotspot host's port or server's port."""
    out = {}
    srv = {s.get("name"): s.get("interface") for s in servers}
    for h in hs_hosts:
        mac = str(h.get("mac-address") or "").upper()
        if mac:
            out[mac] = h.get("bridge-port") or srv.get(h.get("server")) or ""
    for h in hosts:
        mac = str(h.get("mac-address") or "").upper()
        port = h.get("on-interface") or h.get("interface")
        if mac and port and _txt(h.get("local")) != "true":
            out[mac] = port
    return out


def _connections(c):
    """The connection table, three fields of each (over SSH too: printing every field of thousands of connections
    would take the poll's whole minute)."""
    want = "src-address,reply-dst-address,connection-mark"
    try:
        if hasattr(c, "rows_many"):
            return c.rows(f"/ip firewall connection print as-value proplist={want}")[:CONN_MAX]
        return list(c.get_resource("/ip/firewall/connection").call("print", {".proplist": want}) or [])[:CONN_MAX]
    except Exception as e:                         # noqa: BLE001 — no placement this minute, lines still go
        log.info("connections: %s", e)
        return []


def _rates(c, names):
    rates = {}
    if not names:
        return rates
    with contextlib.suppress(Exception):
        for m in c.get_resource("/interface").call("monitor-traffic", {"interface": ",".join(names), "once": ""}):
            rates[m.get("name")] = [int(m.get("rx-bits-per-second") or 0), int(m.get("tx-bits-per-second") or 0)]
    return rates


def read(mt, conn=None):
    """One read of the router for TapTap (on the poll's login when there is one). → the doc, kept in the cache."""
    from apps.hotspot.models import Session

    from . import routeros
    with (contextlib.nullcontext(conn) if conn is not None else routeros.api(mt, timeout=20)) as c:
        got = routeros.read_menus(c, list(FIELDS), fields=FIELDS)
        tables = {p: _clean(p, got.get(p)) for p in FIELDS}
        extra = {}
        with contextlib.suppress(Exception):
            extra = routeros.read_menus(c, ["/interface/bridge/host", "/ip/hotspot/host"], fields={
                "/interface/bridge/host": "mac-address,on-interface,local",
                "/ip/hotspot/host": "mac-address,address,bridge-port,server"})
        extra["/ip/firewall/connection"] = _connections(c)
        wan_names = _wan_names(tables, mt)
        rates = _rates(c, wan_names)
    marks, addrs = _line_of(tables, mt, wan_names)
    by_ip = _people(extra.get("/ip/firewall/connection") or [], marks, addrs)
    ports = _ports(extra.get("/interface/bridge/host") or [], extra.get("/ip/hotspot/host") or [],
                   tables.get("/ip/hotspot", []))
    people = {}
    box_line = ""
    box_ip = str(mt.box_address or "")
    if box_ip and by_ip.get(box_ip):                  # the box's own customers leave through the box's address
        box_line = max(by_ip[box_ip].items(), key=lambda x: x[1])[0]
    for s in Session.objects.filter(status="active").only("ip", "mac", "nas_id")[:3000]:
        counts = by_ip.get(s.ip) or {}
        if s.nas_id == mt.pk:
            line = max(counts.items(), key=lambda x: x[1])[0] if counts else ""
            people[s.ip] = [line, ports.get((s.mac or "").upper(), ""), sum(counts.values()), "router"]
        elif box_line:
            people[s.ip] = [box_line, "", 0, "box"]
    bal = mt.balance or {}
    v = hashlib.sha1(json.dumps(tables, sort_keys=True).encode()).hexdigest()[:12]
    doc = {"id": str(mt.pk), "name": mt.name, "identity": mt.identity, "version": mt.version, "board": mt.board,
           "at": int(time.time()), "v": v, "tables": tables, "rates": rates, "people": people, "lines": wan_names,
           "balance": {"method": bal.get("method", ""), "sticky": bal.get("sticky", ""),
                       "lines": [{"iface": w.get("iface"), "weight": w.get("weight", 1), "check": w.get("check", ""),
                                  "gw": w.get("gw", "")} for w in bal.get("wans", [])]},
           "customers": sum(1 for p in people.values() if p[3] == "router")}
    cache.set(KEY.format(mt.pk), doc, TTL)
    return doc


def poll_part(mt):
    """From the minute's poll (apps/mikrotik/tasks._poll_one), on its login: read the router if it is the box's
    customers' way to the internet and TapTap is there to look."""
    if not wanted():
        return None
    up, _n = carrier()
    if up is None or up.pk != mt.pk:
        return None
    try:
        return read(mt)
    except Exception as e:                         # noqa: BLE001 — TapTap keeps its last copy
        log.info("upstream read of %s: %s", mt.name, e)
        return None


def heartbeat_fields():
    """``ups`` for TapTap Link's heartbeat: the carrier's read, once per read; its tables when they changed or every
    five minutes (TapTap keeps the last ones)."""
    up, _n = carrier()
    if up is None:
        return {}
    doc = cache.get(KEY.format(up.pk))
    if not doc or time.time() - doc.get("at", 0) > 240:
        return {}
    at, v, tables_at = cache.get(SENT) or (0, "", 0)
    if at == doc["at"]:
        return {}
    send = dict(doc)
    if v == doc["v"] and time.time() - tables_at < TABLES_EVERY:
        send.pop("tables")
    else:
        tables_at = time.time()
    cache.set(SENT, (doc["at"], doc["v"], tables_at), 3600)
    return {"ups": json.dumps(send, separators=(",", ":"))}


def summary(mt):
    """For the box's own page: what TapTap is shown of this router."""
    doc = cache.get(KEY.format(mt.pk))
    if not doc:
        return None
    lines = {}
    for line, _port, _n, _how in doc.get("people", {}).values():
        if line:
            lines[line] = lines.get(line, 0) + 1
    return {"at": doc["at"], "lines": doc.get("lines", []), "placed": lines, "customers": doc.get("customers", 0)}

