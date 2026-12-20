"""DHCP watch: other DHCP servers on a MikroTik's customer network, and where every device got its address.

Each check reads the router (nothing is changed unless the owner asked for it):

* **Who answers DHCP there.** The router's DHCP alert hears every server that answers on the hotspot interface;
  phones holding addresses from none of the router's networks point at one too. Each server is named (MAC, maker,
  port, address) and sorted:
    - **ours**: the box itself (its own addresses and MACs), another MikroTik the box manages, a box of the team.
      Never reported as a stranger and never blocked — but said, with what it hands out.
    - **another server**: reported to the admins once, with the devices it gave addresses to.
* **Where each device got its address**: the router's own DHCP (its lease), the box (its relay or its own DHCP),
  another MikroTik of the box, the other server, none (169.254: nobody answered) — so a wrong address is explained.
* **Blocking.** By default the watch only tells. With *Block other DHCP servers automatically* switched on for a
  router, a server the router's DHCP alert heard — not ours, not muted — gets a bridge filter that drops its DHCP
  answers (UDP from port 67) at once, and the admins are told it was blocked. A block can be lifted on the page.
  Only the watch's own filters are ever added or removed; bridge snooping and trusted ports are never touched.
"""
import contextlib
import ipaddress
import logging
import re
import socket
from urllib.parse import urlparse

from django.utils import timezone

from . import routeros
from .routeros import TAG

log = logging.getLogger("ehs.mikrotik")
ALERT = f"{TAG}: DHCP watch"
FILTER = f"{TAG}: DHCP watch - another DHCP server"
MAC_RE = re.compile(r"([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5})")
DEVICES_KEPT = 200                  # devices listed per server (the count is always the whole number)
SOURCES = {"router": "this MikroTik's DHCP", "box": "the box", "friend": "another router of the box",
           "other": "another DHCP server", "none": "no address (nobody answered)", "static": "this network, no lease",
           "unknown": "an unknown server"}


def _yes(v):
    return str(v).lower() in ("true", "yes")


def _vendor(mac):
    try:
        from apps.devices.services.oui import vendor
        return vendor(mac) or ""
    except Exception:                                       # noqa: BLE001
        return ""


def _hotspots(c, mt):
    """[(interface, [networks])] of the router's switched-on hotspot servers. Every network the router itself serves
    there counts as its own: all the interface's addresses (a bridge often has two) and the networks of the router's
    own DHCP servers on it. Only the first address used to count, so phones the router's own DHCP had given
    172.16.x.x looked like another server's customers (TapTap K, 18 Dec 2026)."""
    servers = [s for s in routeros._rows(c, "/ip/hotspot") if not _yes(s.get("disabled"))]
    if mt.hotspot_profile:
        servers = [s for s in servers if s.get("profile") == mt.hotspot_profile] or servers
    addrs = routeros._rows(c, "/ip/address")
    out = []
    for s in servers:
        iface = s.get("interface")
        nets = []
        for a in addrs:
            if a.get("interface") == iface and a.get("address") and not _yes(a.get("disabled")):
                try:
                    nets.append(ipaddress.IPv4Interface(a["address"]).network)
                except ValueError:
                    pass
        if nets:
            out.append((iface, _with_own_dhcp(c, iface, nets)))
    return out


def _with_own_dhcp(c, iface, nets):
    """The networks the router's own DHCP servers on `iface` hand out, added to `nets`."""
    nets = list(nets)
    try:
        dsrv = [d for d in routeros._rows(c, "/ip/dhcp-server")
                if d.get("interface") == iface and not _yes(d.get("disabled"))]
        if not dsrv:
            return nets
        pools = {p.get("name"): p.get("ranges") or "" for p in routeros._rows(c, "/ip/pool")}
        dnets = []
        for n in routeros._rows(c, "/ip/dhcp-server/network"):
            try:
                dnets.append(ipaddress.IPv4Network(n.get("address") or "", strict=False))
            except ValueError:
                pass
        for d in dsrv:
            for rng in re.split(r"[,\s]+", pools.get(d.get("address-pool"), "")):
                start = rng.split("-")[0].strip()
                try:
                    a = ipaddress.IPv4Address(start)
                except ValueError:
                    continue
                if any(a in n for n in nets):
                    continue
                n = next((n for n in dnets if a in n), None) or ipaddress.IPv4Network(f"{a}/24", strict=False)
                nets.append(n)
    except Exception:                                       # noqa: BLE001 — an old RouterOS: the addresses are enough
        pass
    return nets


# ------------------------------------------------------------------ who is ours
def friends(mt=None):
    """The DHCP servers that are ours, by address and by MAC: the box itself, the box's other MikroTiks and the
    team's boxes → ({ip: label}, {MAC: label}, [(network, label)] the box hands out itself)."""
    ips, macs = _box_ids()
    nets = []
    from ..models import MikroTik
    for m in MikroTik.objects.filter(enabled=True).exclude(pk=getattr(mt, "pk", None)):
        for ip in {m.host, m.nas_ip, *((m.setup or {}).get("addresses") or [])} - {None, ""}:
            ips.setdefault(ip, f"the box's router {m.name}")
        for n in (((m.setup or {}).get("dhcp_watch") or {}).get("nets") or []):
            with contextlib.suppress(ValueError):
                nets.append((ipaddress.IPv4Network(n, strict=False), "friend", f"the box's router {m.name}"))
    with contextlib.suppress(Exception):
        from apps.team.models import Peer
        for p in Peer.objects.filter(enabled=True, kind="member"):
            for ip in {p.radius_address, urlparse(p.url).hostname if p.url else None} - {None, ""}:
                ips.setdefault(ip, f"the team's box {p.name}")
    with contextlib.suppress(Exception):                    # the box's own DHCP on its ports and lines
        from apps.network.models import Network, WanLink
        for n in Network.objects.filter(dhcp_enabled=True):
            with contextlib.suppress(ValueError):
                nets.append((ipaddress.IPv4Interface(n.cidr).network, "box", f"the box's DHCP on {n.iface}"))
        for w in WanLink.objects.filter(enabled=True, serve_dhcp=True):
            with contextlib.suppress(Exception):
                nets.append((w.network, "box", f"the box's DHCP behind {w.name}"))
    if mt is not None:
        p = (mt.setup or {}).get("box_dhcp") or {}
        if p.get("on") and p.get("cidr"):
            with contextlib.suppress(ValueError):
                nets.insert(0, (ipaddress.IPv4Network(p["cidr"], strict=False), "relay", "the box, through this router's relay"))
    return ips, macs, nets


def _box_ids():
    """The box's own addresses and MACs, by port → ({ip: label}, {MAC: label})."""
    ips, macs = {}, {}
    with contextlib.suppress(Exception):
        import psutil
        for name, addrs in psutil.net_if_addrs().items():
            if name == "lo":
                continue
            for a in addrs:
                if a.family == socket.AF_INET and a.address and not a.address.startswith("127."):
                    ips[a.address] = f"the box ({name})"
                elif a.family == psutil.AF_LINK and MAC_RE.fullmatch(a.address or "") \
                        and a.address.upper() != "00:00:00:00:00:00":
                    macs[a.address.upper()] = f"the box ({name})"
    return ips, macs


def _box_leases():
    with contextlib.suppress(Exception):
        from apps.network.services import read_leases
        return {(r["mac"] or "").upper(): r for r in read_leases()}
    return {}


def _ip(addr):
    try:
        return ipaddress.IPv4Address(str(addr or "").split("/")[0])
    except ValueError:
        return None


def _source(ip, mac, x):
    """(kind, label, server MAC or "") for where a device got `ip`. This router's own networks come before any other
    router's: every MikroTik starts with the same networks (192.168.88.0/24, 10.5.50.0/24)."""
    a = _ip(ip)
    if a is None:
        return "unknown", SOURCES["unknown"], ""
    if a.is_link_local:
        return "none", SOURCES["none"], ""
    le = x["leases"].get(mac)
    if le and le.get("address") == str(a):
        return "router", f"this MikroTik's DHCP ({le.get('server') or 'server'})", ""
    bl = x["box_leases"].get(mac)
    if bl and bl.get("ip") == str(a):
        return "box", "the box", ""
    for net, kind, label in x["nets"]:
        if kind == "relay" and a in net:
            return "box", label, ""
    if any(a in n for n in x["own"]):
        return "static", SOURCES["static"], ""
    for m, (nets, kind, label) in x["ours"].items():
        if any(a in n for n in nets):
            return kind, label, m
    for net, kind, label in x["nets"]:
        if kind != "relay" and a in net:
            return kind, label, ""
    for m, nets in x["rogue"].items():
        if any(a in n for n in nets):
            return "other", SOURCES["other"], m
    return "unknown", SOURCES["unknown"], ""


# ------------------------------------------------------------------ the check
def scan(mt, fix=True, say=None):
    """→ {"at", "rogues": [...], "known": [...], "sources": {kind: n}, "guarded": [iface…], "changes": […]}

    fix: may install the router's DHCP alert (it only listens), and — when the owner switched it on for this router —
    block servers the alert heard. Without fix nothing is changed."""
    say = say or (lambda *a: None)
    state = (mt.setup or {}).get("dhcp_watch") or {}
    auto = bool(state.get("auto_block")) and fix and mt.enabled and mt.mode == "hotspot"
    res = {"at": timezone.now().isoformat(), "rogues": [], "known": [], "guarded": [], "changes": [], "sources": {}}
    trusted = set(trusted_macs(mt))
    f_ips, f_macs, f_nets = friends(mt)
    box_leases = _box_leases()
    with routeros.api(mt, timeout=20) as c:
        hs = _hotspots(c, mt)
        try:
            res["filters"] = sorted(_filters(c))
        except Exception:
            # Read-only accounts may lack access to bridge filters.
            res["filters"] = None
        if not hs:
            _remember(mt, res)
            return res
        own = {(i.get("mac-address") or "").upper() for i in routeros._rows(c, "/interface")} - {""}
        bridges = {b.get("name"): b for b in routeros._rows(c, "/interface/bridge")}
        alerts = c.get_resource("/ip/dhcp-server/alert")
        alert_rows = list(alerts.get())
        hosts = routeros._rows(c, "/ip/hotspot/host")
        srv_if = {x.get("name"): x.get("interface") for x in routeros._rows(c, "/ip/hotspot")}
        arp = routeros._rows(c, "/ip/arp")
        bhost = routeros._rows(c, "/interface/bridge/host")
        leases = {}
        for le in routeros._rows(c, "/ip/dhcp-server/lease"):
            m = (le.get("active-mac-address") or le.get("mac-address") or "").upper()
            if m and (le.get("active-address") or le.get("address")):
                leases[m] = {"address": le.get("active-address") or le.get("address"), "server": le.get("server", ""),
                             "name": le.get("host-name") or le.get("comment") or ""}
        res["nets"] = sorted({str(n) for _, ns in hs for n in ns})
        for iface, net in hs:
            mine = [a for a in alert_rows if a.get("interface") == iface]
            if not mine and fix and mt.mode == "hotspot":
                try:
                    alerts.add(interface=iface, **{"alert-timeout": "1h", "comment": ALERT,
                                                   "on-alert": f':log warning "{ALERT}: another DHCP server"'})
                    res["changes"].append(f"listening for other DHCP servers on {iface}")
                except Exception as e:                      # noqa: BLE001
                    say("warn", f"DHCP watch on {iface}", routeros.router_message(e))
            heard = set()
            for a in mine:
                heard |= {m.upper() for m in MAC_RE.findall(str(a.get("unknown-server") or ""))}
            confirmed = heard.copy()
            # phones holding addresses outside the hotspot's network: someone else is answering them
            foreign = [h for h in hosts if h.get("server") and h.get("address") and _here(h, iface, srv_if)
                       and _outside(h["address"], net) and not _yes(h.get("authorized"))]
            # the other server's own address: an ARP entry on that interface outside the network, by a heard MAC
            for e in arp:
                if e.get("interface") != iface or not e.get("mac-address"):
                    continue
                m = e["mac-address"].upper()
                if m in heard or (foreign and _outside(e.get("address", ""), net) and _gatewayish(e.get("address"), foreign)):
                    heard.add(m)
            heard -= own | trusted
            servers = []
            for m in sorted(heard):
                if not MAC_RE.fullmatch(m):
                    continue
                port = next((b.get("on-interface") or b.get("interface") for b in bhost
                             if (b.get("mac-address") or "").upper() == m), "") or iface
                ip = next((e.get("address") for e in arp if (e.get("mac-address") or "").upper() == m), "")
                who = f_macs.get(m) or f_ips.get(ip or "")
                servers.append({"mac": m, "vendor": _vendor(m), "port": port, "ip": ip or "", "iface": iface,
                                "heard": m in confirmed, "ours": who or "",
                                "blocked": None if res["filters"] is None else m in res["filters"]})
            # the networks each server hands out: its own /24 — for a lone stranger, the phones' addresses next to it
            strangers = [s for s in servers if not s["ours"]]
            x = {"own": net, "leases": leases, "box_leases": box_leases, "nets": f_nets, "rogue": {}, "ours": {}}
            for s in servers:
                ns = [ipaddress.IPv4Network(f"{s['ip']}/24", strict=False)] if _ip(s["ip"]) else []
                if s["ours"]:
                    x["ours"][s["mac"]] = (ns, "box" if s["ours"].startswith("the box (") else "friend", s["ours"])
                else:
                    x["rogue"][s["mac"]] = ns
            if len(strangers) == 1 and not x["rogue"][strangers[0]["mac"]]:
                x["rogue"][strangers[0]["mac"]] = [ipaddress.IPv4Network(f"{h['address']}/24", strict=False)
                                                   for h in foreign if _ip(h["address"])]
            # every device on this hotspot: where its address came from
            devices, seen = [], set()
            for h in hosts:
                m = (h.get("mac-address") or "").upper()
                if _here(h, iface, srv_if) and m and m not in seen and h.get("address"):
                    seen.add(m)
                    devices.append((m, h.get("address"), _yes(h.get("authorized"))))
            for e in arp:
                m = (e.get("mac-address") or "").upper()
                if e.get("interface") == iface and m and m not in seen and e.get("address") and m not in heard \
                        and m not in own:
                    seen.add(m)
                    devices.append((m, e.get("address"), False))
            by_server = {s["mac"]: [] for s in servers}
            for m, ip, logged_in in devices:
                kind, label, server = _source(ip, m, x)
                res["sources"][kind] = res["sources"].get(kind, 0) + 1
                if server in by_server:
                    by_server[server].append({"mac": m, "ip": ip, "vendor": _vendor(m), "logged_in": logged_in,
                                              "name": (leases.get(m) or {}).get("name")
                                              or (box_leases.get(m) or {}).get("hostname") or ""})
            for s in servers:
                got = by_server.get(s["mac"]) or []
                s["phones"] = len(got)
                s["devices"] = got[:DEVICES_KEPT]
                (res["known"] if s["ours"] else res["rogues"]).append(s)
            if iface in bridges and _yes(bridges[iface].get("dhcp-snooping")):
                res["guarded"].append(iface)
            # the owner's choice: block what the router's alert heard, at once
            if auto and res["filters"] is not None:
                for s in strangers:
                    if not s["heard"] or s["blocked"] or s["mac"] in f_macs or int(s["mac"][:2], 16) & 1:
                        continue
                    if iface not in bridges:
                        s["block_note"] = f"{iface} is not a bridge: a bridge filter can't stop its answers"
                        continue
                    try:
                        _add_filter(c, s["mac"], "auto")
                        s["blocked"], s["auto"] = True, True
                        res["filters"] = sorted(set(res["filters"]) | {s["mac"]})
                        res["changes"].append(f"blocked the DHCP answers of {s['mac']} on {iface}")
                    except Exception as e:                  # noqa: BLE001
                        s["block_note"] = routeros.router_message(e)[:160]
    _remember(mt, res)
    return res


def _here(h, iface, srv_if):
    """A hotspot host of the server on `iface` (a host of an unknown server counts everywhere)."""
    where = srv_if.get(h.get("server"))
    return where is None or where == iface


def _add_filter(c, mac, why="manual"):
    c.get_resource("/interface/bridge/filter").add(
        chain="forward", **{"src-mac-address": mac + "/FF:FF:FF:FF:FF:FF", "mac-protocol": "ip", "ip-protocol": "udp",
                            "src-port": "67", "action": "drop", "comment": f"{FILTER} {why} {mac}"})


def _filters(c):
    """Only rules created by this watcher, including earlier automatic rules."""
    out = {}
    for row in routeros._rows(c, "/interface/bridge/filter"):
        mac = (row.get("src-mac-address") or "").split("/")[0].upper()
        if (row.get("comment") or "").startswith(FILTER) and MAC_RE.fullmatch(mac):
            out.setdefault(mac, []).append(row)
    return out


def set_block(mt, mac, *, block):
    """Manual MAC-specific DHCP reply filter. Never change bridge snooping or port trust."""
    mac = (mac or "").strip().upper()
    if not mt.enabled or mt.mode != "hotspot":
        raise ValueError("Only enabled managed hotspot routers can be changed.")
    if not MAC_RE.fullmatch(mac) or mac == "00:00:00:00:00:00" or int(mac[:2], 16) & 1:
        raise ValueError("Select a valid device MAC.")
    state = (mt.setup or {}).get("dhcp_watch") or {}
    with routeros.api(mt, timeout=20) as c:
        current = _filters(c).get(mac, [])
        if block:
            if mac in trusted_macs(mt) or not any(r.get("mac") == mac and r.get("heard")
                                                  for r in state.get("rogues", [])):
                raise ValueError("Check the router again. Only DHCP alerts can be blocked.")
            if mac in friends(mt)[1]:
                raise ValueError("That is the box itself — turn its DHCP off on that port instead.")
            own = {(i.get("mac-address") or "").upper() for i in routeros._rows(c, "/interface")}
            interfaces = {iface for iface, _ in _hotspots(c, mt)}
            heard = {m.upper() for a in routeros._rows(c, "/ip/dhcp-server/alert")
                     if a.get("interface") in interfaces and not _yes(a.get("disabled"))
                     for m in MAC_RE.findall(str(a.get("unknown-server") or ""))}
            if mac in own or mac not in heard:
                raise ValueError("The DHCP alert changed or belongs to this router. Check again.")
            if not current:
                _add_filter(c, mac)
        else:
            resource = c.get_resource("/interface/bridge/filter")
            for row in current:
                resource.remove(id=row.get("id") or row[".id"])
        filters = _filters(c)
        if (mac in filters) != block or (block and all(_yes(f.get("disabled")) for f in filters[mac])):
            raise ValueError("Could not verify the filter. Review the router's bridge filters.")
    mt.refresh_from_db(fields=["setup"])
    state = dict((mt.setup or {}).get("dhcp_watch") or {})
    state["filters"] = sorted(filters)
    for row in state.get("rogues", []):
        row["blocked"] = row["mac"] in filters
    mt.setup = {**(mt.setup or {}), "dhcp_watch": state}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    return [f"{mac} DHCP reply filter " + ("added" if block else "removed")]


def set_auto(mt, on):
    """The owner's choice for this router: tell only (off), or also block other servers the router heard (on)."""
    mt.refresh_from_db(fields=["setup"])
    w = dict((mt.setup or {}).get("dhcp_watch") or {})
    w["auto_block"] = bool(on)
    w["notify_only"] = not on
    mt.setup = {**(mt.setup or {}), "dhcp_watch": w}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    return [("other DHCP servers are blocked automatically" if on else "other DHCP servers are only reported")]


def auto_block(mt):
    return bool(((mt.setup or {}).get("dhcp_watch") or {}).get("auto_block"))


def _outside(addr, nets):
    """An address another DHCP server handed out: in none of the router's own networks. 169.254.x.x is not one: a
    device gives itself that when NO server answered it — counting those made every such phone look like a rogue
    server (TapTap K, 18 Dec 2026)."""
    try:
        a = ipaddress.IPv4Address(str(addr).split("/")[0])
    except ValueError:
        return False
    if isinstance(nets, (ipaddress.IPv4Network, ipaddress.IPv6Network)):
        nets = [nets]
    return not any(a in n for n in nets) and not a.is_link_local


def _same_net(a, b):
    try:
        return ipaddress.IPv4Interface(f"{a}/24").network == ipaddress.IPv4Interface(f"{b}/24").network
    except ValueError:
        return False


def _gatewayish(addr, foreign):
    """An outside address the phones' foreign addresses sit next to (their /24) — the other router itself."""
    return any(_same_net(h.get("address"), addr) for h in foreign)


def _remember(mt, res):
    from apps.core import background
    mt.refresh_from_db(fields=["setup"])
    old = ((mt.setup or {}).get("dhcp_watch") or {})
    first = dict(old.get("first_seen") or {})
    # Re-alert once for existing findings when upgrading from automatic enforcement.
    seen = set(first) if "notify_only" in old else set()
    new = []
    for r in res["rogues"]:
        if r["mac"] not in first:
            first[r["mac"]] = res["at"]
        if r["mac"] not in seen or r.get("auto"):          # new, or blocked by this check
            seen.add(r["mac"])
            new.append(r)
    for m in list(first):
        if m not in {r["mac"] for r in res["rogues"]}:
            first.pop(m)
    auto = bool(old.get("auto_block"))
    state = {"notify_only": not auto, "auto_block": auto, "filters": res.get("filters"), "at": res["at"],
             "rogues": res["rogues"], "known": res.get("known") or [], "sources": res.get("sources") or {},
             "guarded": res["guarded"], "first_seen": first, "nets": res.get("nets") or old.get("nets") or [],
             "trusted": old.get("trusted") or []}
    mt.setup = {**(mt.setup or {}), "dhcp_watch": state}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    for r in new:                                           # tell the owners once per new server
        names = ", ".join(f"{d['ip']} {d['name'] or d['vendor'] or d['mac']}".strip() for d in r.get("devices", [])[:5])
        text = (f"{r['mac']} · {r['vendor'] or 'Unknown vendor'} · {r['port']} · {r['ip'] or 'IP unknown'}. "
                f"It gave addresses to {r['phones']} device(s){': ' + names if names else ''}. "
                + ("Its DHCP answers are blocked now (you chose automatic blocking for this router). "
                   if r.get("auto") else "No automatic action taken. ")
                + "Usually a home or internet router plugged into a hotspot port: set it to access point mode or "
                "turn its DHCP off, then reconnect the phones.")
        from django.contrib.auth import get_user_model
        from django.db.models import Q
        admins = get_user_model().objects.filter(is_active=True).filter(
            Q(is_superuser=True) | Q(profile__role__in=["admin", "superadmin"]))
        for uid in admins.values_list("pk", flat=True):
            background.notify(uid, f"{mt.name} · " + ("DHCP server blocked" if r.get("auto") else "Another DHCP server"),
                              ok=False, text=text, link=f"/mikrotik/dhcp-watch/#dw-{mt.pk}", link_label="See the devices")
        log.warning("DHCP watch %s: %s", mt.name, text)


def trusted_macs(mt):
    return [m.upper() for m in (((mt.setup or {}).get("dhcp_watch") or {}).get("trusted") or [])]


def trust(mt, mac, on=True):
    """Mute or resume alerts only. Removing a filter is a separate decision."""
    mac = (mac or "").strip().upper()
    if not MAC_RE.fullmatch(mac):
        raise ValueError(f"{mac!r} is not a MAC address")
    w = dict(((mt.setup or {}).get("dhcp_watch") or {}))
    t = [m for m in trusted_macs(mt) if m != mac] + ([mac] if on else [])
    w["trusted"] = t
    if on:
        w["rogues"] = [r for r in w.get("rogues") or [] if r.get("mac", "").upper() != mac]
        (w.get("first_seen") or {}).pop(mac, None)
    mt.setup = {**(mt.setup or {}), "dhcp_watch": w}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    return [f"{mac} " + ("marked not a DHCP server (alerts muted)" if on else "watched again")]


def undo(c):
    """What the watch added (Undo of the router)."""
    for path, field in (("/ip/dhcp-server/alert", ALERT), ("/interface/bridge/filter", FILTER)):
        try:
            res = c.get_resource(path)
            for r in res.get():
                if (r.get("comment") or "").startswith(field):
                    res.remove(id=r["id"])
        except Exception:                                   # noqa: BLE001
            pass
