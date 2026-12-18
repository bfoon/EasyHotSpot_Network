"""DHCP watch: another DHCP server on a MikroTik's customer network, found, named and stopped — on every router.

A customer's or a technician's router plugged into a hotspot port (or an ISP cable in the wrong port) answers phones
with its own addresses (192.168.0.x …): they go round the hotspot, the login page never opens and nobody pays.
With 50+ routers nobody can walk round them all, so the box asks each router, every 10 minutes:

  who        /ip dhcp-server alert on the hotspot's interface lists every other server it hears (by MAC); the
             router's ARP shows the address it uses; phones on the hotspot holding addresses outside its network
             (/ip hotspot host) are the evidence that it is handing them out right now
  where      /interface bridge host: the port the MAC is on (ether2, wifi1, …) — the cable to follow
  what       the MAC's maker (TP-Link, Tenda, Huawei …) from the box's vendor list
  stop it    the hotspot bridge's DHCP snooping on with every port untrusted (only the router — and the box,
             through the router's relay — may answer phones), plus a bridge filter dropping that MAC's DHCP answers
  tell       the owner's notifications, once per new server; the page /mikrotik/dhcp-watch/ lists every router

Nothing is unplugged or switched off: the port and the device stay as they are, only their DHCP answers are dropped.
Everything added carries the comment TAG ("EasyHotSpot …") so Undo takes it away.
"""
import ipaddress
import logging
import re

from django.utils import timezone

from . import routeros
from .routeros import TAG

log = logging.getLogger("ehs.mikrotik")
ALERT = f"{TAG}: DHCP watch"
FILTER = f"{TAG}: DHCP watch - another DHCP server"
MAC_RE = re.compile(r"([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5})")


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


def scan(mt, fix=True, say=None):
    """→ {"at", "rogues": [{mac, vendor, port, ip, phones, iface}], "guarded": [iface…], "changes": […]}"""
    say = say or (lambda *a: None)
    res = {"at": timezone.now().isoformat(), "rogues": [], "guarded": [], "changes": []}
    trusted = set(trusted_macs(mt))
    with routeros.api(mt, timeout=20) as c:
        hs = _hotspots(c, mt)
        if not hs:
            return res
        own = {(i.get("mac-address") or "").upper() for i in routeros._rows(c, "/interface")} - {""}
        bridges = {b.get("name"): b for b in routeros._rows(c, "/interface/bridge")}
        alerts = c.get_resource("/ip/dhcp-server/alert")
        alert_rows = list(alerts.get())
        hosts = routeros._rows(c, "/ip/hotspot/host")
        arp = routeros._rows(c, "/ip/arp")
        bhost = routeros._rows(c, "/interface/bridge/host")
        res["nets"] = sorted({str(n) for _, ns in hs for n in ns})
        for iface, net in hs:
            mine = [a for a in alert_rows if a.get("interface") == iface]
            if not mine and fix:
                try:
                    alerts.add(interface=iface, **{"alert-timeout": "1h", "comment": ALERT,
                                                   "on-alert": f':log warning "{ALERT}: another DHCP server on {iface}"'})
                    res["changes"].append(f"listening for other DHCP servers on {iface}")
                except Exception as e:                      # noqa: BLE001
                    say("warn", f"DHCP watch on {iface}", routeros.router_message(e))
            heard = set()
            for a in mine:
                heard |= {m.upper() for m in MAC_RE.findall(str(a.get("unknown-server") or ""))}
            # phones holding addresses outside the hotspot's network: someone else is answering them
            foreign = [h for h in hosts if h.get("server") and h.get("address")
                       and _outside(h["address"], net) and not _yes(h.get("authorized"))]
            # the other server's own address: an ARP entry on that interface outside the network, by a heard MAC
            for e in arp:
                if e.get("interface") != iface or not e.get("mac-address"):
                    continue
                m = e["mac-address"].upper()
                if m in heard or (foreign and _outside(e.get("address", ""), net) and _gatewayish(e.get("address"), foreign)):
                    heard.add(m)
            heard -= own | trusted
            for m in sorted(heard):
                port = next((b.get("on-interface") or b.get("interface") for b in bhost
                             if (b.get("mac-address") or "").upper() == m), "") or iface
                ip = next((e.get("address") for e in arp if (e.get("mac-address") or "").upper() == m), "")
                phones = [h.get("address") for h in foreign
                          if ip and _same_net(h.get("address"), ip)] or ([h.get("address") for h in foreign] if len(heard) == 1 else [])
                # Blocked only on proof: phones got its addresses, or it sits outside the router's own networks. A
                # laptop with the router's own address that the router once heard answer DHCP (Windows hotspot,
                # a virtual machine) is reported, not cut off (TapTap K, 18 Dec 2026: an Intel PC at 172.16.1.148).
                proof = bool(phones) or not ip or _outside(ip, net)
                res["rogues"].append({"mac": m, "vendor": _vendor(m), "port": port, "ip": ip or "",
                                      "phones": len(phones), "iface": iface, "blocked": bool(fix and proof)})
            if fix:
                free = trusted | {r["mac"] for r in res["rogues"] if r["iface"] == iface and not r["blocked"]}
                res["changes"] += _unblock_false(c, arp, heard - free, net, free)
            if fix and iface in bridges:
                res["changes"] += _guard(c, iface, bridges[iface],
                                         [r for r in res["rogues"] if r["iface"] == iface and r["blocked"]], say)
                res["guarded"].append(iface)
            elif iface in bridges and _yes(bridges[iface].get("dhcp-snooping")):
                res["guarded"].append(iface)
    _remember(mt, res)
    return res


def _guard(c, iface, bridge, rogues, say):
    """Snooping on the hotspot bridge, every port untrusted, and each other server's DHCP answers dropped."""
    done = []
    br = c.get_resource("/interface/bridge")
    if not _yes(bridge.get("dhcp-snooping")):
        try:
            br.set(id=bridge["id"], **{"dhcp-snooping": "yes"})
            done.append(f"DHCP snooping on {iface}: only the router answers phones")
        except Exception as e:                              # noqa: BLE001
            say("warn", f"DHCP snooping on {iface}", routeros.router_message(e))
    ports = c.get_resource("/interface/bridge/port")
    for p in ports.get():
        if p.get("bridge") == iface and _yes(p.get("trusted")):
            try:
                ports.set(id=p["id"], trusted="no")
                done.append(f"{p.get('interface')} no longer trusted for DHCP")
            except Exception as e:                          # noqa: BLE001
                say("warn", f"port {p.get('interface')}", routeros.router_message(e))
    flt = c.get_resource("/interface/bridge/filter")
    have = {(f.get("src-mac-address") or "").split("/")[0].upper() for f in flt.get()
            if (f.get("comment") or "").startswith(FILTER)}
    for r in rogues:
        if r["mac"] in have:
            continue
        try:
            flt.add(chain="forward", **{"src-mac-address": f"{r['mac']}/FF:FF:FF:FF:FF:FF", "mac-protocol": "ip",
                                        "ip-protocol": "udp", "src-port": "67", "action": "drop",
                                        "comment": f"{FILTER} {r['vendor'] or ''} on {r['port']}".strip()})
            done.append(f"DHCP answers from {r['mac']} dropped")
        except Exception as e:                              # noqa: BLE001
            say("warn", f"block {r['mac']}", routeros.router_message(e))
    return done


def _unblock_false(c, arp, heard, nets, free=()):
    """Blocks an older DHCP watch put on devices that are not DHCP servers — a 169.254 address (nobody answered
    it), an address the router's own DHCP gave, or a MAC the owner marked "not a DHCP server" — taken off again."""
    done = []
    ok = ({(e.get("mac-address") or "").upper() for e in arp
           if e.get("address") and not _outside(e["address"], nets)} - heard - {""}) | set(free)
    if not ok:
        return done
    flt = c.get_resource("/interface/bridge/filter")
    for f in flt.get():
        mac = (f.get("src-mac-address") or "").split("/")[0].upper()
        if (f.get("comment") or "").startswith(FILTER) and mac in ok:
            try:
                flt.remove(id=f["id"])
                done.append(f"{mac} is not blocked as a DHCP server any more: unblocked")
            except Exception:                               # noqa: BLE001
                pass
    return done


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
    old = ((mt.setup or {}).get("dhcp_watch") or {})
    first = dict(old.get("first_seen") or {})
    new = []
    for r in res["rogues"]:
        if r["mac"] not in first:
            first[r["mac"]] = res["at"]
            new.append(r)
    for m in list(first):
        if m not in {r["mac"] for r in res["rogues"]}:
            first.pop(m)
    state = {"at": res["at"], "rogues": res["rogues"], "guarded": res["guarded"], "first_seen": first,
             "nets": res.get("nets") or old.get("nets") or [], "trusted": old.get("trusted") or []}
    mt.setup = {**(mt.setup or {}), "dhcp_watch": state}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    for r in new:                                           # tell the owners once per new server
        text = (f"{r['mac']}{' (' + r['vendor'] + ')' if r['vendor'] else ''} on {r['port']}"
                f"{', address ' + r['ip'] if r['ip'] else ''}"
                f"{', ' + str(r['phones']) + ' phone(s) got its addresses' if r['phones'] else ''}. "
                + ("Its DHCP answers are blocked; unplug it or switch its DHCP off." if r.get("blocked") else
                   "The router heard it answer DHCP, but no phone has its addresses, so it is NOT blocked. If it is "
                   "an ordinary computer, mark it “Not a DHCP server” on the DHCP watch page."))
        for uid in background._admins():
            background.notify(uid, f"{mt.name}: another DHCP server on the customers' network", ok=False,
                              text=text, link="/mikrotik/dhcp-watch/", link_label="DHCP watch")
        log.warning("DHCP watch %s: %s", mt.name, text)


def trusted_macs(mt):
    return [m.upper() for m in (((mt.setup or {}).get("dhcp_watch") or {}).get("trusted") or [])]


def trust(mt, mac, on=True):
    """The owner says `mac` is not a DHCP server (or takes that back). Its block comes off the router at once — also
    on a watch-only router, since that only removes what the box put there. → [what changed]"""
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
    done = [f"{mac} marked {'not a DHCP server' if on else 'watched again'}"]
    if on:
        with routeros.api(mt, timeout=20) as c:
            flt = c.get_resource("/interface/bridge/filter")
            for f in flt.get():
                if (f.get("comment") or "").startswith(FILTER) and \
                        (f.get("src-mac-address") or "").split("/")[0].upper() == mac:
                    flt.remove(id=f["id"])
                    done.append(f"{mac}: its block on {mt.name} taken away")
    return done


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
