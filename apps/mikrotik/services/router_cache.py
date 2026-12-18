"""Updates through the box's cache for a MikroTik's customers.

The box's Cache & saving keeps one copy of Windows, Apple, Android, game and app downloads and hands it to every
device after — but only for traffic that passes the box. Customers of a MikroTik with its own internet lines (TapTap
K: two Starlinks) never pass it, so the cache stayed empty. Switched on here, the router sends its logged-in
customers' plain web (port 80 — where update files travel) to the box's cache port:

  /ip firewall address-list  ehs-no-cache    private networks and the box: never sent to the cache
  /ip firewall nat           dstnat, tcp 80, hotspot=auth, not to ehs-no-cache → dst-nat to the box:3129
  /tool netwatch             watches the box's cache port every 10 s: if it stops answering, the router switches
                             the rule off by itself (customers go straight out as before); back on when it answers

Secure sites (443) never come: nothing is decrypted, nothing breaks. Customers who haven't logged in stay with the
hotspot's login page (hotspot=auth). Everything carries the comment TAG, so What the box put here explains it and
Remove takes it away.
"""
import ipaddress
import logging

from . import routeros
from .routeros import RouterError

log = logging.getLogger("ehs.mikrotik")
NAT = "EasyHotSpot: web through the box's cache"
WATCH = "EasyHotSpot: cache watch"
LIST = "ehs-no-cache"
LIST_TAG = "EasyHotSpot: cache — never sent to the cache"
PRIVATE = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "169.254.0.0/16")


def _port():
    from apps.proxy.models import ProxySettings
    return int(ProxySettings.PORT_WEB)


def can(mt):
    """'' when the cache may be switched on for this router, else why not."""
    from apps.core.modules import is_enabled
    if not is_enabled("proxy"):
        return "Switch the Cache & saving module on first (System › Modules)."
    from apps.proxy.models import ProxySettings
    st = ProxySettings.get()
    if not (st.cache_on or st.downloads_on):
        return "Cache & saving keeps nothing right now: switch on the update cache there first."
    if mt.mode != "hotspot":
        return f"{mt.name} is on Watch only: the box changes nothing on it."
    if not (mt.box_address or mt.host):
        return "The box doesn't know its address towards this router yet."
    return ""


def _nets(c):
    """The router's own customer networks: the addresses on its hotspot interfaces (and its DHCP networks)."""
    servers = [s for s in routeros._rows(c, "/ip/hotspot") if str(s.get("disabled", "false")) not in ("true", "yes")]
    ifaces = {s.get("interface") for s in servers}
    nets = []
    for a in routeros._rows(c, "/ip/address"):
        if a.get("interface") in ifaces and a.get("address"):
            try:
                nets.append(str(ipaddress.IPv4Interface(a["address"]).network))
            except ValueError:
                pass
    return sorted(set(nets)), bool(servers)


def enable(mt):
    """Put the three things on the router; the box's firewall then lets those customers in. → [what was done]"""
    why = can(mt)
    if why:
        raise RouterError(why)
    box = mt.box_address or routeros.box_address(mt)
    port = _port()
    done = []
    with routeros.api(mt, timeout=20) as c:
        nets, hotspot = _nets(c)
        if not hotspot:
            raise RouterError(f"{mt.name} has no hotspot server: only logged-in hotspot customers are sent to the cache.")
        al = c.get_resource("/ip/firewall/address-list")
        have = {r.get("address") for r in al.get() if r.get("list") == LIST}
        for a in (*PRIVATE, box):
            if a not in have:
                al.add(list=LIST, address=a, comment=LIST_TAG)
        nat = c.get_resource("/ip/firewall/nat")
        mine = [r for r in nat.get() if (r.get("comment") or "") == NAT]
        args = {"chain": "dstnat", "protocol": "tcp", "dst-port": "80", "hotspot": "auth",
                "dst-address-list": f"!{LIST}", "action": "dst-nat", "to-addresses": box, "to-ports": str(port),
                "comment": NAT}
        if mine:
            nat.set(id=mine[0]["id"], **{k: v for k, v in args.items() if k != "comment"}, disabled="no")
            for extra in mine[1:]:
                nat.remove(id=extra["id"])
        else:
            nat.add(**args)
        done.append(f"logged-in customers' web (port 80) → the box's cache {box}:{port}")
        _watch(c, box, port)
        done.append("the router switches it off by itself if the box's cache stops answering")
    mt.setup = {**(mt.setup or {}), "cache": {"on": True, "nets": nets, "box": box, "port": port}}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    from .locate import sync_firewall
    res = sync_firewall(force=True)
    if res.startswith("apply needed"):
        done.append("press Apply on the box once, so its firewall lets these customers in")
    _version(mt, "Updates through the box's cache: on")
    return done


def _watch(c, box, port):
    """netwatch: the rule follows the box's cache port (RouterOS 7: a TCP check of the port; 6: a ping)."""
    nw = c.get_resource("/tool/netwatch")
    for r in nw.get():
        if (r.get("comment") or "") == WATCH:
            nw.remove(id=r["id"])
    find = f'[find comment="{NAT}"]'
    up, down = f"/ip firewall nat enable {find}", f"/ip firewall nat disable {find}"
    try:
        nw.add(host=box, type="tcp-conn", port=str(port), interval="10s", timeout="2s",
               **{"up-script": up, "down-script": down, "comment": WATCH})
    except Exception as e:                              # noqa: BLE001 — RouterOS 6: no type/port
        log.info("netwatch tcp-conn refused (%s): a ping instead", routeros.router_message(e))
        nw.add(host=box, interval="10s", timeout="2s", **{"up-script": up, "down-script": down, "comment": WATCH})


def disable(mt):
    """Take it all away (also on a watch-only router: it only removes what the box put there)."""
    done = []
    with routeros.api(mt, timeout=20) as c:
        for path, match in (("/ip/firewall/nat", lambda r: r.get("comment") == NAT),
                            ("/tool/netwatch", lambda r: r.get("comment") == WATCH),
                            ("/ip/firewall/address-list", lambda r: r.get("list") == LIST and r.get("comment") == LIST_TAG)):
            try:
                res = c.get_resource(path)
                for r in res.get():
                    if match(r):
                        res.remove(id=r["id"])
                        done.append(path)
            except Exception as e:                      # noqa: BLE001
                log.info("cache off on %s %s: %s", mt.name, path, e)
    mt.setup = {**(mt.setup or {}), "cache": {"on": False}}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    from .locate import sync_firewall
    sync_firewall(force=True)
    _version(mt, "Updates through the box's cache: off")
    return sorted(set(done))


def status(mt):
    """What the router says: the rule there and on, the watch, packets sent so far. Never raises."""
    st = (mt.setup or {}).get("cache") or {}
    out = {"on": bool(st.get("on")), "nets": st.get("nets") or [], "rule": None, "watch": None, "packets": 0,
           "error": ""}
    if not out["on"]:
        return out
    try:
        with routeros.api(mt, timeout=10) as c:
            r = next((x for x in c.get_resource("/ip/firewall/nat").get() if x.get("comment") == NAT), None)
            if r:
                out["rule"] = "off" if str(r.get("disabled", "false")) in ("true", "yes") else "on"
                out["packets"] = int(r.get("packets") or 0) if str(r.get("packets") or "").isdigit() else 0
            w = next((x for x in c.get_resource("/tool/netwatch").get() if x.get("comment") == WATCH), None)
            out["watch"] = (w or {}).get("status") or ("set" if w else None)
    except Exception as e:                              # noqa: BLE001
        out["error"] = routeros.router_message(e)
    return out


def _version(mt, why):
    try:
        from .versions import capture_soon
        capture_soon(mt, why, "the box")
    except Exception:                                   # noqa: BLE001
        pass
