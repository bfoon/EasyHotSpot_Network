"""DHCP watch reports possible conflicts. Only an explicit admin action changes a DHCP filter."""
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
    # Legacy fix=True permits installing the alert listener only, never enforcement.
    """→ {"at", "rogues": [{mac, vendor, port, ip, phones, iface}], "guarded": [iface…], "changes": […]}"""
    say = say or (lambda *a: None)
    res = {"at": timezone.now().isoformat(), "rogues": [], "guarded": [], "changes": []}
    trusted = set(trusted_macs(mt))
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
        arp = routeros._rows(c, "/ip/arp")
        bhost = routeros._rows(c, "/interface/bridge/host")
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
                if not MAC_RE.fullmatch(m):
                    continue
                res["rogues"].append({"mac": m, "vendor": _vendor(m), "port": port, "ip": ip or "",
                                      "phones": len(phones), "iface": iface, "heard": m in confirmed,
                                      "blocked": None if res["filters"] is None else m in res["filters"]})
            if iface in bridges and _yes(bridges[iface].get("dhcp-snooping")):
                res["guarded"].append(iface)
    _remember(mt, res)
    return res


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
        resource = c.get_resource("/interface/bridge/filter")
        current = _filters(c).get(mac, [])
        if block:
            if mac in trusted_macs(mt) or not any(r.get("mac") == mac and r.get("heard")
                                                  for r in state.get("rogues", [])):
                raise ValueError("Check the router again. Only DHCP alerts can be blocked.")
            own = {(i.get("mac-address") or "").upper() for i in routeros._rows(c, "/interface")}
            interfaces = {iface for iface, _ in _hotspots(c, mt)}
            heard = {m.upper() for a in routeros._rows(c, "/ip/dhcp-server/alert")
                     if a.get("interface") in interfaces and not _yes(a.get("disabled"))
                     for m in MAC_RE.findall(str(a.get("unknown-server") or ""))}
            if mac in own or mac not in heard:
                raise ValueError("The DHCP alert changed or belongs to this router. Check again.")
            if not current:
                resource.add(chain="forward", **{"src-mac-address": mac + "/FF:FF:FF:FF:FF:FF",
                             "mac-protocol": "ip", "ip-protocol": "udp", "src-port": "67",
                             "action": "drop", "comment": FILTER + " manual " + mac})
        else:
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
    # Re-alert once for existing findings when upgrading from automatic enforcement.
    seen = set(first) if old.get("notify_only") else set()
    new = []
    for r in res["rogues"]:
        if r["mac"] not in first:
            first[r["mac"]] = res["at"]
        if r["mac"] not in seen:
            seen.add(r["mac"])
            new.append(r)
    for m in list(first):
        if m not in {r["mac"] for r in res["rogues"]}:
            first.pop(m)
    state = {"notify_only": True, "filters": res.get("filters"), "at": res["at"], "rogues": res["rogues"], "guarded": res["guarded"], "first_seen": first,
             "nets": res.get("nets") or old.get("nets") or [], "trusted": old.get("trusted") or []}
    mt.setup = {**(mt.setup or {}), "dhcp_watch": state}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    for r in new:                                           # tell the owners once per new server
        text = (f"{r['mac']} · {r['vendor'] or 'Unknown vendor'} · {r['port']} · {r['ip'] or 'IP unknown'}. "
                f"Possible affected phones: {r['phones']}. No automatic action taken. "
                "Verify the primary DHCP server and any relays. Check the cable and access point settings. "
                "If this is an extra router, use AP mode or disable its DHCP service. "
                "Only block DHCP replies after confirming the source.")
        from django.contrib.auth import get_user_model
        from django.db.models import Q
        admins = get_user_model().objects.filter(is_active=True).filter(
            Q(is_superuser=True) | Q(profile__role__in=["admin", "superadmin"]))
        for uid in admins.values_list("pk", flat=True):
            background.notify(uid, f"{mt.name} · Possible DHCP conflict", ok=False,
                              text=text, link=f"/mikrotik/dhcp-watch/#dw-{mt.pk}", link_label="Review DHCP alert")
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
    return [f"{mac} alerts " + ("muted" if on else "resumed")]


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
