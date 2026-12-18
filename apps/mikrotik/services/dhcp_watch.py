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
    """[(interface, network)] of the router's switched-on hotspot servers."""
    servers = [s for s in routeros._rows(c, "/ip/hotspot") if not _yes(s.get("disabled"))]
    if mt.hotspot_profile:
        servers = [s for s in servers if s.get("profile") == mt.hotspot_profile] or servers
    addrs = routeros._rows(c, "/ip/address")
    out = []
    for s in servers:
        iface = s.get("interface")
        for a in addrs:
            if a.get("interface") == iface and a.get("address") and not _yes(a.get("disabled")):
                try:
                    out.append((iface, ipaddress.IPv4Interface(a["address"]).network))
                except ValueError:
                    pass
                break
    return out


def scan(mt, fix=True, say=None):
    """→ {"at", "rogues": [{mac, vendor, port, ip, phones, iface}], "guarded": [iface…], "changes": […]}"""
    say = say or (lambda *a: None)
    res = {"at": timezone.now().isoformat(), "rogues": [], "guarded": [], "changes": []}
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
            heard -= own
            for m in sorted(heard):
                port = next((b.get("on-interface") or b.get("interface") for b in bhost
                             if (b.get("mac-address") or "").upper() == m), "") or iface
                ip = next((e.get("address") for e in arp if (e.get("mac-address") or "").upper() == m), "")
                phones = [h.get("address") for h in foreign
                          if ip and _same_net(h.get("address"), ip)] or ([h.get("address") for h in foreign] if len(heard) == 1 else [])
                res["rogues"].append({"mac": m, "vendor": _vendor(m), "port": port, "ip": ip or "",
                                      "phones": len(phones), "iface": iface})
            if fix:
                res["changes"] += _unblock_link_local(c, arp, heard)
            if fix and iface in bridges:
                res["changes"] += _guard(c, iface, bridges[iface], [r for r in res["rogues"] if r["iface"] == iface], say)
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


def _unblock_link_local(c, arp, heard):
    """Blocks an older DHCP watch put on devices whose only "evidence" was a 169.254 address — taken off again."""
    done = []
    ll = {(e.get("mac-address") or "").upper() for e in arp
          if str(e.get("address", "")).startswith("169.254.")} - heard
    if not ll:
        return done
    flt = c.get_resource("/interface/bridge/filter")
    for f in flt.get():
        mac = (f.get("src-mac-address") or "").split("/")[0].upper()
        if (f.get("comment") or "").startswith(FILTER) and mac in ll:
            try:
                flt.remove(id=f["id"])
                done.append(f"{mac} is a device without an address, not a DHCP server: unblocked")
            except Exception:                               # noqa: BLE001
                pass
    return done


def _outside(addr, net):
    """An address another DHCP server handed out. 169.254.x.x is not one: a device gives itself that when NO server
    answered it — counting those made every such phone look like a rogue server (TapTap K, 18 Dec 2026)."""
    try:
        a = ipaddress.IPv4Address(str(addr).split("/")[0])
    except ValueError:
        return False
    return a not in net and not a.is_link_local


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
    state = {"at": res["at"], "rogues": res["rogues"], "guarded": res["guarded"], "first_seen": first}
    mt.setup = {**(mt.setup or {}), "dhcp_watch": state}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    for r in new:                                           # tell the owners once per new server
        text = (f"{r['mac']}{' (' + r['vendor'] + ')' if r['vendor'] else ''} on {r['port']}"
                f"{', address ' + r['ip'] if r['ip'] else ''}"
                f"{', ' + str(r['phones']) + ' phone(s) got its addresses' if r['phones'] else ''}. "
                "Its DHCP answers are blocked; unplug it or switch its DHCP off.")
        for uid in background._admins():
            background.notify(uid, f"{mt.name}: another DHCP server on the customers' network", ok=False,
                              text=text, link="/mikrotik/dhcp-watch/", link_label="DHCP watch")
        log.warning("DHCP watch %s: %s", mt.name, text)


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
