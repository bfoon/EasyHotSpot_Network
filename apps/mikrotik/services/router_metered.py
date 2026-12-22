"""Tell a MikroTik's customers' phones that its Wi-Fi is metered.

Most of what phones download by themselves can't be kept by any cache: Google Play and the App Store send apps
encrypted (HTTPS, much of it over QUIC), and a cache can only keep plain web. What does save those GBs is the phone
not downloading them on the hotspot at all. Android treats a Wi-Fi whose DHCP answer carries ANDROID_METERED in
option 43 like mobile data: Play Store auto-updates ("over Wi-Fi only"), system updates and photo backups wait for
an unmetered network. Windows does the same (MS-DHCPE 2.2.2.6). People can still update an app by hand.

  /ip dhcp-server option   ehs-metered: code 43, value 'ANDROID_METERED', force=yes (phones don't ask for 43;
                           RouterOS 6 has no force: phones that ask still get it)
  /ip dhcp-server network  ehs-metered added to the dhcp-option list of the hotspot's networks (all of them when the
                           router has no hotspot); the owner's own options stay

Phones see it when they renew their address (half the lease time) or join again. iPhones have no such signal:
their updates are kept by the box's update cache where they come over plain web (router_cache.py).
"""
import ipaddress
import logging

from . import routeros
from .router_cache import _nets
from .routeros import RouterError

log = logging.getLogger("ehs.mikrotik")
OPTION = "ehs-metered"
VALUE = "'ANDROID_METERED'"


def can(mt):
    """'' when the hint may be switched on for this router, else why not."""
    if mt.mode != "hotspot":
        return f"{mt.name} is on Watch only: the box changes nothing on it."
    return ""


def _options(r):
    return [x for x in str(r.get("dhcp-option") or "").split(",") if x]


def _targets(c):
    """The router's DHCP networks for its hotspot customers (all of them when it has no hotspot)."""
    nets, hotspot = _nets(c)
    rows = routeros._rows(c, "/ip/dhcp-server/network")
    if not hotspot:
        return rows
    hs = [ipaddress.ip_network(n) for n in nets]
    out = []
    for r in rows:
        try:
            n = ipaddress.ip_network(str(r.get("address") or ""), strict=False)
        except ValueError:
            continue
        if any(n.overlaps(h) for h in hs):
            out.append(r)
    return out


def _refused(e):
    m = str(e).lower()
    return "force" in m or "unknown parameter" in m


def enable(mt):
    """Put the option on the router and on its customers' DHCP networks. → [what was done]"""
    why = can(mt)
    if why:
        raise RouterError(why)
    done = []
    with routeros.api(mt, timeout=20) as c:
        rows = _targets(c)
        if not rows:
            raise RouterError(f"{mt.name} hands out no addresses itself (no DHCP server network for its customers)"
                              " — if the box gives them their addresses, the box's own switch covers them.")
        opt = c.get_resource("/ip/dhcp-server/option")
        mine = [r for r in opt.get() if r.get("name") == OPTION]
        args = {"code": "43", "value": VALUE}
        forced = True
        try:
            if mine:
                opt.set(id=mine[0]["id"], **args, force="yes")
            else:
                opt.add(name=OPTION, **args, force="yes")
        except Exception as e:                          # noqa: BLE001 — RouterOS 6: options have no force
            if not _refused(e):
                raise
            forced = False
            if mine:
                opt.set(id=mine[0]["id"], **args)
            else:
                opt.add(name=OPTION, **args)
        net = c.get_resource("/ip/dhcp-server/network")
        nets = []
        for r in rows:
            have = _options(r)
            if OPTION not in have:
                net.set(id=r["id"], **{"dhcp-option": ",".join(have + [OPTION])})
            nets.append(str(r.get("address") or ""))
        done.append(f"phones on {', '.join(nets)} are told the Wi-Fi is metered when they renew their address")
        if not forced:
            done.append("this RouterOS can't force the option: phones that don't ask for it won't see it "
                        "(RouterOS 7 can)")
    mt.setup = {**(mt.setup or {}), "metered": {"on": True, "nets": nets, "forced": forced}}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    _version(mt, "Metered Wi-Fi hint: on")
    return done


def disable(mt):
    """Take the option off every network and away (also on a watch-only router: only what the box put there)."""
    done = []
    with routeros.api(mt, timeout=20) as c:
        net = c.get_resource("/ip/dhcp-server/network")
        for r in net.get():
            have = _options(r)
            if OPTION in have:
                net.set(id=r["id"], **{"dhcp-option": ",".join(x for x in have if x != OPTION)})
                done.append(str(r.get("address") or ""))
        opt = c.get_resource("/ip/dhcp-server/option")
        for r in opt.get():
            if r.get("name") == OPTION:
                opt.remove(id=r["id"])
    mt.setup = {**(mt.setup or {}), "metered": {"on": False}}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    _version(mt, "Metered Wi-Fi hint: off")
    return done


def status(mt):
    """What the router says: the option there, on how many networks. Never raises."""
    st = (mt.setup or {}).get("metered") or {}
    out = {"on": bool(st.get("on")), "nets": st.get("nets") or [], "forced": st.get("forced", True),
           "option": None, "carried": 0, "error": ""}
    if not out["on"]:
        return out
    try:
        with routeros.api(mt, timeout=10) as c:
            o = next((x for x in c.get_resource("/ip/dhcp-server/option").get() if x.get("name") == OPTION), None)
            out["option"] = bool(o)
            out["carried"] = sum(1 for r in c.get_resource("/ip/dhcp-server/network").get() if OPTION in _options(r))
    except Exception as e:                              # noqa: BLE001
        out["error"] = routeros.router_message(e)
    return out


def _version(mt, why):
    try:
        from .versions import capture_soon
        capture_soon(mt, why, "the box")
    except Exception:                                   # noqa: BLE001
        pass
