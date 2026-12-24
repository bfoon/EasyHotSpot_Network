"""Reaching a TP-Link the box can't open straight: a forward on the MikroTik in front of it.

    /ip firewall address-list  ehs-tplink-mgmt: the box (always) and an admin who opened a page (for an hour)
    /ip firewall nat dstnat    MIKROTIK:PORT → TP-LINK:80 (and PORT+1000 → :443), only from that list
    /ip firewall nat srcnat    masquerade to the TP-Link: it answers its own LAN's MikroTik address, which every
                               TP-Link takes, whatever its gateway

Each rule's comment starts "EHS TP-Link <mac>", so the box finds them again (and Router footprint lists them). When a
TP-Link gets another address, the next scan moves its forward; "Stop reaching it" removes them.
"""
from __future__ import annotations

import hashlib

LIST = "ehs-tplink-mgmt"
BASE, SPAN, TLS = 47000, 900, 1000


def comment(tp):
    return f"EHS TP-Link {tp.mac} ({tp.label[:30]})"


def port_for(tp):
    from ...models import TPLinkRouter
    if tp.relay_port:
        return tp.relay_port
    used = set(TPLinkRouter.objects.filter(router=tp.router).exclude(pk=tp.pk).exclude(relay_port=None)
               .values_list("relay_port", flat=True))
    p = BASE + int(hashlib.sha1(tp.mac.encode()).hexdigest(), 16) % SPAN
    while p in used:
        p = BASE + (p - BASE + 1) % SPAN
    return p


def _ours(rows, tp):
    tag = f"EHS TP-Link {tp.mac}"
    return [r for r in rows if (r.get("comment") or "").startswith(tag)]


def ensure(tp):
    """The forward for this TP-Link on its MikroTik, made or moved to its address now. Returns the port."""
    from apps.mikrotik.services.routeros import api, box_address
    if not tp.router_id or not tp.ip:
        raise ValueError("It was not found behind a MikroTik, so there is nothing to forward through.")
    mt = tp.router
    port = port_for(tp)
    box_ip = box_address(mt)
    with api(mt, timeout=12) as c:
        lists = c.get_resource("/ip/firewall/address-list")
        have = [r for r in lists.get(list=LIST) if r.get("list") == LIST and r.get("address") == box_ip]
        if not have:
            lists.add(list=LIST, address=box_ip, comment="EHS TP-Link management: the box")
        nat = c.get_resource("/ip/firewall/nat")
        mine = _ours(list(nat.get()), tp)
        same = (len(mine) == 3 and all(r.get("to-addresses") == tp.ip for r in mine if r.get("chain") == "dstnat")
                and all(r.get("dst-address") == tp.ip for r in mine if r.get("chain") == "srcnat")
                and {r.get("dst-port") for r in mine if r.get("chain") == "dstnat"} == {str(port), str(port + TLS)})
        if not same:
            for r in mine:
                nat.remove(id=r["id"])
            note = comment(tp)
            nat.add(chain="dstnat", protocol="tcp", **{"dst-address": mt.host, "dst-port": str(port),
                    "src-address-list": LIST, "to-addresses": tp.ip, "to-ports": "80"}, action="dst-nat", comment=note)
            nat.add(chain="dstnat", protocol="tcp", **{"dst-address": mt.host, "dst-port": str(port + TLS),
                    "src-address-list": LIST, "to-addresses": tp.ip, "to-ports": "443"}, action="dst-nat", comment=note)
            nat.add(chain="srcnat", protocol="tcp", **{"dst-address": tp.ip, "dst-port": "80,443",
                    "src-address-list": LIST}, action="masquerade", comment=note)
    tp.relay_port = port
    return port


def remove(tp):
    from apps.mikrotik.services.routeros import api
    if not tp.router_id:
        return 0
    with api(tp.router, timeout=12) as c:
        nat = c.get_resource("/ip/firewall/nat")
        mine = _ours(list(nat.get()), tp)
        for r in mine:
            nat.remove(id=r["id"])
    tp.relay_port = None
    if tp.reach == "relay":
        tp.reach = ""
    return len(mine)


def let_in(tp, ip, minutes=60):
    """An admin's computer may use the forwards for a while (opening a TP-Link's page from the browser)."""
    from apps.mikrotik.services.routeros import api
    with api(tp.router, timeout=12) as c:
        lists = c.get_resource("/ip/firewall/address-list")
        for r in lists.get(list=LIST):
            if r.get("list") == LIST and r.get("address") == ip and "admin" in (r.get("comment") or ""):
                lists.remove(id=r["id"])
        lists.add(list=LIST, address=ip, timeout=f"{int(minutes)}m", comment="EHS TP-Link management: an admin")
