"""Load balancing on a MikroTik, set up from the box.

detect(mt)            the router's internet lines (DHCP, PPPoE, static) and customer side, with gateways
plan(cfg, info)       the RouterOS entries for a setup: [(path, args)] — every one commented "EHS Balance: …"
apply(mt, cfg)        tests the internet first, puts the plan on, tests each line, and takes it all off again
                      by itself if the router lost the internet
remove(mt)            takes off exactly what apply added and puts DHCP/PPPoE route distances back
status(mt)            each line: up/down, gateway, speed now, share of traffic since apply
follow(mt)            a DHCP line got a new gateway → our routes follow (every few minutes, from Celery)
test_line(mt, iface)  pretends one line is down for a few seconds and checks the others carry the internet

Methods:
  pcc       every customer connection goes out one line, chosen by a hash of the addresses (weights: 2:1 sends
            twice as many connections out the first line); a line that dies hands its share to the others
  failover  everything out the first line; the next one only when it is down. Lines are watched by pinging a
            public address *through* them (recursive routes), so a dead ISP is noticed, not only a dead cable
  ecmp      equal-cost routes: the router spreads connections over all lines itself
"""
import contextlib
import ipaddress
import logging
import re
import time

from django.utils import timezone

from .routeros import RouterError, api, router_message

log = logging.getLogger("ehs.mikrotik")
TAG = "EHS Balance"
CHECKS = ["1.0.0.1", "8.8.4.4", "9.9.9.9", "208.67.220.220", "149.112.112.112", "1.1.1.1"]
METHODS = {"pcc": "Share across the lines", "failover": "Backup line only", "ecmp": "Equal routes"}
DIST_BASE = 30           # DHCP/PPPoE default routes move behind ours (a last resort if ours ever vanish)
PATHS = ("/routing/table", "/ip/firewall/mangle", "/ip/route", "/ip/firewall/nat", "/ip/firewall/address-list",
         "/interface/list/member", "/interface/list")


def _b(v):
    return str(v).lower() in ("true", "yes", "1")


def _major(version):
    m = re.match(r"\s*(\d+)", str(version or ""))
    return int(m.group(1)) if m else 7


def _safe(name):
    return re.sub(r"[^A-Za-z0-9_-]", "-", name)[:24]


def mark(iface):
    return f"ehs-{_safe(iface)}"


# ---------------------------------------------------------------------- what the router has
def detect(mt):
    with api(mt, timeout=15) as c:
        def rows(p):
            try:
                return list(c.get_resource(p).get())
            except Exception:
                return []
        res = (rows("/system/resource") or [{}])[0]
        dhcp, ppp, routes = rows("/ip/dhcp-client"), rows("/interface/pppoe-client"), rows("/ip/route")
        addrs, ifaces = rows("/ip/address"), rows("/interface")
        members = rows("/interface/list/member")
    wans, seen = [], set()

    def add(iface, kind, gw, running=True, address="", extra=None):
        if not iface or iface in seen:
            return
        seen.add(iface)
        wans.append({"iface": iface, "kind": kind, "gw": gw, "running": running, "address": address, **(extra or {})})

    addr_of = {}
    for a in addrs:
        addr_of.setdefault(a.get("interface"), a.get("address", ""))
    for d in dhcp:
        if _b(d.get("disabled")):
            continue
        add(d.get("interface"), "dhcp", d.get("gateway", ""), d.get("status") == "bound", d.get("address", ""),
            {"id": d.get("id"), "distance": d.get("default-route-distance", "1"), "adds_route": d.get("add-default-route", "yes")})
    for p in ppp:
        if _b(p.get("disabled")):
            continue
        add(p.get("name"), "pppoe", p.get("name"), _b(p.get("running")), addr_of.get(p.get("name"), ""),
            {"id": p.get("id"), "distance": p.get("default-route-distance", "1"), "adds_route": p.get("add-default-route", "no")})
    for r in routes:
        if r.get("dst-address") != "0.0.0.0/0" or (r.get("comment") or "").startswith(TAG) or _b(r.get("dynamic")):
            continue
        gw = (r.get("gateway") or "").split(",")[0]
        via = r.get("immediate-gw") or r.get("gateway-status") or ""
        m = re.search(r"%([\w.\-]+)", via) or re.search(r"via\s+([\w.\-]+)", via)
        iface = m.group(1) if m else _iface_for(gw, addrs)
        add(iface, "static", gw, _b(r.get("active", "true")), addr_of.get(iface, ""))
    for mbr in members:                                      # the default config's WAN list
        if mbr.get("list") == "WAN":
            add(mbr.get("interface"), "list", "", True, addr_of.get(mbr.get("interface"), ""))
    wan_names = {w["iface"] for w in wans}
    lans = [{"iface": a.get("interface"), "address": a.get("address")} for a in addrs
            if a.get("interface") not in wan_names and not _b(a.get("disabled"))]
    nets = []
    for a in addrs:
        with contextlib.suppress(ValueError):
            nets.append(str(ipaddress.ip_interface(a.get("address", "")).network))
    return {"version": res.get("version") or mt.version, "major": _major(res.get("version") or mt.version),
            "wans": wans, "lans": lans, "nets": sorted(set(nets)),
            "interfaces": [i.get("name") for i in ifaces if i.get("name")]}


def _iface_for(gw, addrs):
    try:
        ip = ipaddress.ip_address(gw)
    except ValueError:
        return gw if gw else ""
    for a in addrs:
        with contextlib.suppress(ValueError):
            if ip in ipaddress.ip_interface(a.get("address", "")).network:
                return a.get("interface")
    return ""


def config_from(form, info):
    """The form's choices → a clean config.  form: method, wan (list of ifaces), weight_<iface>, check_<iface>, gw_<iface>"""
    method = form.get("method") if form.get("method") in METHODS else "pcc"
    order = form.getlist("wan") if hasattr(form, "getlist") else form.get("wan", [])
    known = {w["iface"]: w for w in info["wans"]}
    wans, used = [], set()
    for i, iface in enumerate(order):
        if iface not in known or iface in used:
            continue
        used.add(iface)
        w = known[iface]
        chk = (form.get(f"check_{iface}") or "").strip() or CHECKS[i % len(CHECKS)]
        try:
            ipaddress.ip_address(chk)
        except ValueError:
            raise RouterError(f"{iface}: the address to watch must be an IP address, e.g. {CHECKS[i % len(CHECKS)]}")
        gw = (form.get(f"gw_{iface}") or "").strip() or w["gw"]
        try:
            weight = max(1, min(int(form.get(f"weight_{iface}") or 1), 5))
        except ValueError:
            weight = 1
        wans.append({"iface": iface, "kind": w["kind"], "gw": gw, "weight": weight, "check": chk})
    if len(wans) < 2:
        raise RouterError("Pick at least two internet lines.")
    if len({w["check"] for w in wans}) < len(wans):
        raise RouterError("Each line needs its own address to watch.")
    for w in wans:
        if not w["gw"]:
            raise RouterError(f"{w['iface']}: no gateway known — enter the ISP's gateway address.")
    sticky = form.get("sticky") if form.get("sticky") in ("both-addresses", "src-address") else "both-addresses"
    return {"method": method, "wans": wans, "sticky": sticky}


# ---------------------------------------------------------------------- the plan
def plan(cfg, info):
    v7 = info.get("major", 7) >= 7
    out = []
    wans = cfg["wans"]

    def c(text):
        return f"{TAG}: {text}"

    def add(path, text, **args):
        out.append((path, {**args, "comment": c(text)}))

    add("/interface/list", "internet lines", name="ehs-wan")
    for w in wans:
        add("/interface/list/member", f"{w['iface']} is an internet line", list="ehs-wan", interface=w["iface"])
    for n in info.get("nets", []):
        add("/ip/firewall/address-list", "directly connected", list="ehs-direct", address=n)
    for w in wans:
        add("/ip/firewall/nat", f"hide customers behind {w['iface']}", chain="srcnat", **{"out-interface": w["iface"]},
            action="masquerade")

    if cfg["method"] == "pcc":
        if v7:
            for w in wans:
                add("/routing/table", f"routes out {w['iface']}", name=mark(w["iface"]), fib="yes")
        add("/ip/firewall/mangle", "leave local traffic alone", chain="prerouting",
            **{"dst-address-list": "ehs-direct"}, action="accept")
        for w in wans:                     # what came in on a line answers out the same line
            add("/ip/firewall/mangle", f"replies leave by {w['iface']}", chain="prerouting",
                **{"in-interface": w["iface"], "connection-mark": "no-mark", "new-connection-mark": mark(w["iface"]),
                   "passthrough": "yes"}, action="mark-connection")
        slots = []
        for w in wans:
            slots += [w] * w["weight"]
        for i, w in enumerate(slots):
            add("/ip/firewall/mangle", f"share {i + 1}/{len(slots)} → {w['iface']}", chain="prerouting",
                **{"in-interface-list": "!ehs-wan", "connection-mark": "no-mark", "dst-address-type": "!local",
                   "per-connection-classifier": f"{cfg.get('sticky', 'both-addresses')}:{len(slots)}/{i}",
                   "new-connection-mark": mark(w["iface"]), "passthrough": "yes"}, action="mark-connection")
        for w in wans:
            add("/ip/firewall/mangle", f"customers' {w['iface']} connections use its routes", chain="prerouting",
                **{"in-interface-list": "!ehs-wan", "connection-mark": mark(w["iface"]),
                   "new-routing-mark": mark(w["iface"]), "passthrough": "no"}, action="mark-routing")
            add("/ip/firewall/mangle", f"the router's own {w['iface']} connections", chain="output",
                **{"connection-mark": mark(w["iface"]), "new-routing-mark": mark(w["iface"]), "passthrough": "no"},
                action="mark-routing")
        for w in wans:
            table = {"routing-table": mark(w["iface"])} if v7 else {"routing-mark": mark(w["iface"])}
            add("/ip/route", f"out {w['iface']}", **{"dst-address": "0.0.0.0/0", "gateway": w["gw"],
                                                     "check-gateway": "ping", **table})
    # main table: watched defaults in order (failover, and the fallback for pcc)
    for i, w in enumerate(wans):
        add("/ip/route", f"watch {w['iface']} through {w['check']}", **{"dst-address": f"{w['check']}/32",
                                                                       "gateway": w["gw"], "scope": "10"})
    if cfg["method"] == "ecmp" and not v7:
        add("/ip/route", "equal routes over all lines", **{"dst-address": "0.0.0.0/0",
                                                            "gateway": ",".join(w["check"] for w in wans),
                                                            "check-gateway": "ping", "target-scope": "11"})
    else:
        for i, w in enumerate(wans):
            dist = 1 if cfg["method"] == "ecmp" else i + 1
            add("/ip/route", f"internet via {w['iface']}" + (" (main line)" if dist == 1 and cfg["method"] != "ecmp" else ""),
                **{"dst-address": "0.0.0.0/0", "gateway": w["check"], "target-scope": "11", "check-gateway": "ping",
                   "distance": str(dist)})
    return out


def cli(plan_rows, info=None, cfg=None):
    lines = []
    for path, args in plan_rows:
        a = " ".join(f'{k}={chr(34) + v + chr(34) if " " in str(v) else v}' for k, v in args.items())
        lines.append(f"/{path.strip('/').replace('/', ' ')} add {a}")
    for w in (cfg or {}).get("wans", []):
        k = next((x for x in (info or {}).get("wans", []) if x["iface"] == w["iface"]), {})
        if k.get("kind") in ("dhcp", "pppoe") and _b(k.get("adds_route", "yes")):
            menu = "/ip dhcp-client" if k["kind"] == "dhcp" else "/interface pppoe-client"
            lines.append(f"{menu} set [find {'interface' if k['kind'] == 'dhcp' else 'name'}={w['iface']}] "
                         f"default-route-distance={DIST_BASE}")
    return lines


# ---------------------------------------------------------------------- doing it
def _ping(conn, address, table=None, count=3):
    args = {"address": address, "count": str(count)}
    if table:
        args["routing-table"] = table
    try:
        rows = list(conn.get_resource("/").call("ping", args) or [])
    except Exception as e:
        return {"ok": False, "error": router_message(e)}
    got = [r for r in rows if r.get("time")]
    ms = []
    for r in got:
        m = re.match(r"(?:(\d+)ms)?(?:(\d+)us)?", r.get("time", ""))
        if m:
            ms.append(int(m.group(1) or 0) + int(m.group(2) or 0) / 1000)
    return {"ok": bool(got), "ms": round(sum(ms) / len(ms), 1) if ms else None, "sent": len(rows), "received": len(got)}


def _remove_tagged(conn):
    n = 0
    for path in PATHS:
        with contextlib.suppress(Exception):
            res = conn.get_resource(path)
            for row in res.get():
                if (row.get("comment") or "").startswith(TAG):
                    res.remove(id=row["id"])
                    n += 1
    return n


def _distances(conn, cfg, info, restore=None):
    """Move DHCP/PPPoE default routes behind ours; with restore={…} put them back.  Returns the old values."""
    old = {}
    for w in cfg.get("wans", []):
        k = next((x for x in info.get("wans", []) if x["iface"] == w["iface"]), {})
        if k.get("kind") not in ("dhcp", "pppoe") or not k.get("id"):
            continue
        path = "/ip/dhcp-client" if k["kind"] == "dhcp" else "/interface/pppoe-client"
        with contextlib.suppress(Exception):
            res = conn.get_resource(path)
            if restore is not None:
                if w["iface"] in restore:
                    res.set(id=k["id"], **{"default-route-distance": restore[w["iface"]]})
            elif _b(k.get("adds_route", "yes")):
                old[w["iface"]] = str(k.get("distance") or "1")
                res.set(id=k["id"], **{"default-route-distance": str(DIST_BASE)})
    return old


def apply(mt, cfg, by="admin", settle=3.0):
    """Returns a report {ok, lines:[{iface, ok, ms}], rolled_back, before}."""
    from ..models import RouterChange
    info = detect(mt)
    rows = plan(cfg, info)
    with api(mt, timeout=60) as conn:
        before = _ping(conn, CHECKS[-1])
        _remove_tagged(conn)                                       # a new setup replaces ours, never doubles it
        prev = (mt.balance or {}).get("distances") or {}
        if prev:
            _distances(conn, cfg, info, restore=prev)
        try:
            for path, args in rows:
                conn.get_resource(path).add(**args)
            old = _distances(conn, cfg, info)
        except Exception as e:
            _remove_tagged(conn)
            if prev:
                _distances(conn, cfg, info, restore=prev)
            raise RouterError(f"The router refused part of the setup, so nothing was left on it: {router_message(e)}")
        time.sleep(settle)
        lines = []
        v7 = info["major"] >= 7
        for w in cfg["wans"]:
            r = _ping(conn, w["check"], mark(w["iface"]) if cfg["method"] == "pcc" else None)
            lines.append({"iface": w["iface"], **r})
        after = _ping(conn, CHECKS[-1])
        rolled = bool(before.get("ok")) and not after.get("ok") and not any(x["ok"] for x in lines)
        if rolled:
            _remove_tagged(conn)
            _distances(conn, cfg, info, restore={**old, **(prev or {})})
    if rolled:
        raise RouterError("The router could not reach the internet with this setup, so the box took it off again "
                          "— the router is as it was. Check the gateways and that each line works on its own.")
    mt.balance = {**cfg, "applied_at": timezone.now().isoformat(), "by": by, "distances": {**old, **(prev or {})},
                  "major": info["major"], "v7": v7}
    mt.balance_state = {"gws": {w["iface"]: w["gw"] for w in cfg["wans"]}, "test": lines,
                        "tested_at": timezone.now().isoformat()}
    type(mt).objects.filter(pk=mt.pk).update(balance=mt.balance, balance_state=mt.balance_state)
    RouterChange.objects.create(router=mt, key="balance", title=f"Load balancing: {METHODS[cfg['method']]} over "
                                + ", ".join(w["iface"] for w in cfg["wans"]), by=by, cli=cli(rows, info, cfg),
                                undo_ops=[{"op": "balance_off"}])
    return {"ok": all(x["ok"] for x in lines), "lines": lines, "rolled_back": False, "before": before, "rules": len(rows)}


def remove(mt, by="admin"):
    cfg = mt.balance or {}
    with api(mt, timeout=30) as conn:
        n = _remove_tagged(conn)
        if cfg.get("distances"):
            info = detect(mt)
            _distances(conn, cfg, info, restore=cfg["distances"])
    type(mt).objects.filter(pk=mt.pk).update(balance={}, balance_state={})
    mt.balance, mt.balance_state = {}, {}
    return n


def status(mt):
    """Live: each line's state, speed now and share of the customers' traffic since the setup went on."""
    cfg = mt.balance or {}
    wans = [w["iface"] for w in cfg.get("wans", [])]
    out = {"on": bool(cfg), "method": cfg.get("method"), "lines": []}
    if not wans:
        return out
    with api(mt, timeout=20) as conn:
        routes = list(conn.get_resource("/ip/route").get())
        mangle = list(conn.get_resource("/ip/firewall/mangle").get())
        health = {w["iface"]: _ping(conn, w["check"], count=1) for w in cfg["wans"]}   # through that line only
        rates = {}
        with contextlib.suppress(Exception):
            for m in conn.get_resource("/interface").call("monitor-traffic", {"interface": ",".join(wans), "once": ""}):
                rates[m.get("name")] = (int(m.get("rx-bits-per-second") or 0), int(m.get("tx-bits-per-second") or 0))
    share = {}
    for r in mangle:
        cm = r.get("comment") or ""
        if cm.startswith(TAG) and r.get("action") == "mark-routing":
            iface = next((w for w in wans if r.get("new-routing-mark") == mark(w)), None)
            if iface:
                share[iface] = share.get(iface, 0) + int(r.get("bytes") or 0)
    total = sum(share.values()) or 0
    for w in cfg["wans"]:
        mine = [r for r in routes if (r.get("comment") or "") == f"{TAG}: internet via {w['iface']}"
                or (r.get("comment") or "") == f"{TAG}: internet via {w['iface']} (main line)"]
        route_up = any(_b(r.get("active")) for r in mine) if mine else None
        h = health.get(w["iface"]) or {}
        rx, tx = rates.get(w["iface"], (0, 0))
        out["lines"].append({"iface": w["iface"], "up": bool(h.get("ok")), "ms": h.get("ms"), "route_up": route_up,
                             "gw": w["gw"], "check": w["check"], "weight": w.get("weight", 1),
                             "rx": rx, "tx": tx, "bytes": share.get(w["iface"], 0),
                             "share": round(share.get(w["iface"], 0) * 100 / total, 1) if total else None})
    return out


def follow(mt):
    """DHCP lines can get a new gateway from the ISP: keep our routes pointing at it.  Returns lines changed."""
    cfg = mt.balance or {}
    dhcp_lines = [w for w in cfg.get("wans", []) if w.get("kind") == "dhcp"]
    if not dhcp_lines:
        return []
    changed = []
    with api(mt, timeout=15) as conn:
        clients = {d.get("interface"): d for d in conn.get_resource("/ip/dhcp-client").get()}
        routes = conn.get_resource("/ip/route")
        rows = list(routes.get())
        for w in dhcp_lines:
            gw = (clients.get(w["iface"]) or {}).get("gateway") or ""
            if not gw or gw == w["gw"]:
                continue
            for r in rows:
                cm = r.get("comment") or ""
                if cm.startswith(TAG) and (cm.endswith(f"out {w['iface']}") or f"watch {w['iface']} " in cm):
                    routes.set(id=r["id"], gateway=gw)
            changed.append((w["iface"], w["gw"], gw))
            w["gw"] = gw
    if changed:
        mt.balance = cfg
        st = mt.balance_state or {}
        st["gws"] = {w["iface"]: w["gw"] for w in cfg["wans"]}
        st["followed"] = [{"iface": i, "from": a, "to": b, "at": timezone.now().isoformat()} for i, a, b in changed]
        mt.balance_state = st
        type(mt).objects.filter(pk=mt.pk).update(balance=cfg, balance_state=st)
    return changed


def test_line(mt, iface, seconds=4.0):
    """Take one line's routes out for a few seconds; can the router still reach the internet?"""
    cfg = mt.balance or {}
    if iface not in [w["iface"] for w in cfg.get("wans", [])]:
        raise RouterError("That line is not part of the load balancing.")
    with api(mt, timeout=40) as conn:
        routes = conn.get_resource("/ip/route")
        mine = [r for r in routes.get() if (r.get("comment") or "").startswith(TAG)
                and (f"via {iface}" in r.get("comment", "") or r.get("comment", "").endswith(f"out {iface}"))]
        try:
            for r in mine:
                routes.set(id=r["id"], disabled="yes")
            time.sleep(seconds)
            res = _ping(conn, CHECKS[-1], count=3)
        finally:
            for r in mine:
                with contextlib.suppress(Exception):
                    routes.set(id=r["id"], disabled="no")
    return {"iface": iface, **res}
