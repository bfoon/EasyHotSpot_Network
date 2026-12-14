"""Talking to the MikroTik over its API (8728, or 8729 with TLS) — one short login per job, so the router
does no polling, runs no scripts and keeps no connection open for us.

probe()      health: identity, version, board, uptime, CPU, memory, temperature, hotspot users
connect()    point the router's hotspot at this box: RADIUS client, incoming CoA/Disconnect, profiles
             use RADIUS with 1-minute usage reports, the box reachable before login.  Remembers what it
             changed (MikroTik.setup) so undo() puts everything back exactly.
login_page() copies EasyHotSpot's login page onto the router (/tool fetch from this box)
kick() / reboot()
"""
import contextlib
import logging
import socket

from django.utils import timezone

log = logging.getLogger("ehs.mikrotik")
TAG = "EasyHotSpot"
LOGIN_PAGE_V = 2          # 2: voucher codes are sent with an empty password (works for RADIUS and router copies)


class RouterError(Exception):
    pass


def router_message(e):
    """What the router actually said, without routeros_api's wrapping:
    ('Error "unknown parameter psd" executing command b'/ip/firewall/filter/add …') → unknown parameter psd"""
    import re
    s = str(e)
    m = re.search(r'Error "([^"]{1,200})"', s)
    return (m.group(1) if m else s)[:200]


@contextlib.contextmanager
def api(mt, timeout=8):
    try:
        import routeros_api
    except ImportError:
        raise RouterError("RouterOS-api is not installed (pip install RouterOS-api)")
    pool = routeros_api.RouterOsApiPool(mt.host, username=mt.username, password=mt.password,
                                        port=mt.api_port or (8729 if mt.use_ssl else 8728), plaintext_login=True,
                                        use_ssl=mt.use_ssl, ssl_verify=False, ssl_verify_hostname=False)
    pool.socket_timeout = timeout
    try:
        conn = pool.get_api()
    except Exception as e:
        msg = str(e)
        if "invalid user name or password" in msg.lower() or "cannot log in" in msg.lower():
            raise RouterError("The router refused the user name or password.")
        if isinstance(e, (socket.timeout, TimeoutError)) or "timed out" in msg:
            raise RouterError(f"No answer from {mt.host}:{mt.api_port} — is the API service on (IP → Services → api)?")
        if "refused" in msg.lower():
            raise RouterError(f"{mt.host} refused port {mt.api_port}: switch on IP → Services → api"
                              + (" -ssl" if mt.use_ssl else ""))
        raise RouterError(f"Cannot reach {mt.host}: {msg[:120]}")
    try:
        yield conn
    finally:
        with contextlib.suppress(Exception):
            pool.disconnect()


def _rows(conn, path, **query):
    return list(conn.get_resource(path).get(**query))


def _pct(free, total):
    try:
        free, total = int(free), int(total)
        return round(100 * (total - free) / total) if total else 0
    except (TypeError, ValueError):
        return 0


def addresses(conn):
    out = []
    with contextlib.suppress(Exception):
        for a in conn.get_resource("/ip/address").get():
            ip = (a.get("address") or "").split("/")[0]
            if ip and a.get("disabled") != "true":
                out.append(ip)
    return sorted(set(out))


def probe(mt, save=True):
    with api(mt) as c:
        res = (_rows(c, "/system/resource") or [{}])[0]
        ident = (_rows(c, "/system/identity") or [{}])[0].get("name", "")
        temp = None
        with contextlib.suppress(Exception):
            for h in _rows(c, "/system/health"):
                if h.get("name") in ("temperature", "cpu-temperature"):
                    temp = float(h.get("value"))
                    break
                if "temperature" in h:
                    temp = float(h["temperature"])
                    break
        users = 0
        with contextlib.suppress(Exception):
            users = len(_rows(c, "/ip/hotspot/active"))
        addrs = addresses(c)
        if save:                  # still the same router? (two routers can swap addresses by DHCP)
            from . import locate
            locate.check(mt, c)
    info = {"identity": ident, "version": res.get("version", ""), "board": res.get("board-name", ""),
            "uptime": res.get("uptime", ""), "cpu": int(res.get("cpu-load") or 0),
            "mem": _pct(res.get("free-memory"), res.get("total-memory")), "temperature": temp, "hotspot_users": users}
    if save:
        for k, v in info.items():
            setattr(mt, k, v)
        fw = addrs and addrs != (mt.setup or {}).get("addresses")
        if fw:                                                          # RADIUS may come from any of these
            mt.setup = {**(mt.setup or {}), "addresses": addrs}
        if (mt.setup or {}).get("lost"):
            mt.setup = {k: v for k, v in mt.setup.items() if k != "lost"}
        mt.status, mt.error, mt.last_seen = "online", "", timezone.now()
        mt.save()
        if fw and mt.enabled:                       # the firewall lets them in now (live, no Apply)
            from .locate import sync_firewall
            sync_firewall()
    return info


def active_users(mt):
    with api(mt) as c:
        return [{"id": r.get("id"), "user": r.get("user", ""), "ip": r.get("address", ""),
                 "mac": (r.get("mac-address") or "").lower(), "uptime": r.get("uptime", ""),
                 "server": r.get("server", ""), "radius": r.get("radius") == "true",
                 "down": int(r.get("bytes-out") or 0), "up": int(r.get("bytes-in") or 0)}
                for r in _rows(c, "/ip/hotspot/active")]


def kick(mt, ip="", mac=""):
    with api(mt) as c:
        res = c.get_resource("/ip/hotspot/active")
        n = 0
        for r in res.get():
            if (ip and r.get("address") == ip) or (mac and (r.get("mac-address") or "").lower() == mac.lower()):
                res.remove(id=r["id"])
                n += 1
        return n > 0


def box_address(mt):
    """The address this box uses towards the router (what the router must send RADIUS to)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((mt.host, 1812))
        return s.getsockname()[0]


def connect(mt):
    """Make the router's hotspot ask this box.  Safe to run again (updates in place).  The box's address is
    looked up fresh every time — a box that got a new address by DHCP must not leave the router asking
    the old one."""
    from . import locate
    box = box_address(mt)
    with api(mt, timeout=15) as c:
        locate.remember(mt, c, save=False)        # what it is (serial, MACs) and how it got this address
        setup = dict(mt.setup or {})
        addrs = addresses(c)
        setup["addresses"] = addrs
        info = setup.get("host_info") or {}
        # 1. this box as RADIUS server for the hotspot — sent from the address the box knows the router by,
        #    so a router with several addresses (PPPoE, VLANs, WAN) is never mistaken for a stranger.  Not when
        #    that address comes from DHCP: a new lease would leave the router sending from an address it no
        #    longer has (and no login would get through) — the box recognises it by its secret instead.
        #    A box in a RADIUS team gives the router every member, in order: it asks the next by itself when one
        #    does not answer (apps/team).
        servers = _team_servers(mt, box)
        src = mt.host if (mt.host in addrs and not info.get("dynamic")) else None
        _radius_entries(c, mt, servers, src)
        setup["radius"] = box
        setup["radius_servers"] = servers
        # 2. let the box log people out / change speed (Disconnect / CoA on 3799)
        inc = c.get_resource("/radius/incoming")
        before = (inc.get() or [{}])[0]
        setup.setdefault("incoming_before", before.get("accept", "false"))
        inc.set(accept="yes", port="3799")
        # 3. the hotspot profiles use RADIUS, report usage every minute, and allow CHAP + PAP logins
        prof = c.get_resource("/ip/hotspot/profile")
        changed = setup.get("profiles", {})
        n = 0
        for p in prof.get():
            if mt.hotspot_profile and p.get("name") != mt.hotspot_profile:
                continue
            name = p.get("name")
            if name not in changed:
                changed[name] = {"use-radius": p.get("use-radius", "false"), "radius-accounting": p.get("radius-accounting", "true"),
                                 "radius-interim-update": p.get("radius-interim-update", "received"),
                                 "login-by": p.get("login-by", "cookie,http-chap")}
            login_by = set(filter(None, (p.get("login-by") or "cookie,http-chap").split(",")))
            login_by |= {"http-chap", "http-pap"}
            prof.set(id=p["id"], **{"use-radius": "yes", "radius-accounting": "yes", "radius-interim-update": "1m",
                                    "login-by": ",".join(sorted(login_by))})
            n += 1
        if not n:
            raise RouterError("No hotspot server profile found on the router"
                              + (f" named {mt.hotspot_profile}" if mt.hotspot_profile else "")
                              + " — set up the hotspot on the MikroTik first (IP → Hotspot → Hotspot Setup).")
        setup["profiles"] = changed
        # 4. customers can reach the box before they log in (its login page, payments) — every team member
        _walled_garden(c, servers)
        setup["walled_garden"] = True
        # 5. a router that gets its address by DHCP tells the box when it gets a new one
        mt.setup = setup
        try:
            setup["hello"] = locate.install_hello(mt, c, box)
        except Exception as e:
            log.info("hello script on %s: %s", mt.name, e)
            setup["hello"] = False
    mt.box_address = box
    mt.setup = setup
    mt.save()
    from . import versions
    versions.capture_soon(mt, "Connected to EasyHotSpot (RADIUS, hotspot profile, walled garden)")
    return n


def _team_servers(mt, box):
    try:
        from apps.team.engine import addresses_for
        return addresses_for(mt, box)
    except Exception:
        return [box]


def _radius_entries(c, mt, servers, src=None):
    """The router's RADIUS servers for the hotspot = `servers`, in this order. Entries are changed in place (the
    router keeps asking while this runs); extra ones go, missing ones are added at the end."""
    rad = c.get_resource("/radius")
    mine = [r for r in rad.get() if (r.get("comment") or "").startswith(TAG)]
    n = len(servers)
    for i, addr in enumerate(servers):
        label = "" if n == 1 else (" — first" if i == 0 else f" — then #{i + 1}")
        args = {"service": "hotspot", "address": addr, "secret": mt.radius_secret, "authentication-port": "1812",
                "accounting-port": "1813", "timeout": "3s", "comment": f"{TAG} — do not edit, managed by the box{label}"}
        if src:
            args["src-address"] = src
        elif i < len(mine) and mine[i].get("src-address") not in (None, "", "0.0.0.0"):
            args["src-address"] = "0.0.0.0"
        if i < len(mine):
            rad.set(id=mine[i]["id"], **args)
        else:
            rad.add(**args)
    for extra in mine[n:]:
        rad.remove(id=extra["id"])


def _walled_garden(c, servers):
    wg = c.get_resource("/ip/hotspot/walled-garden/ip")
    have = {w.get("dst-address") for w in wg.get() if (w.get("comment") or "").startswith(TAG)}
    for addr in servers:
        if addr not in have:
            wg.add(**{"action": "accept", "dst-address": addr, "comment": f"{TAG} box"})


def set_radius_servers(mt, servers):
    """Re-point a connected router at these RADIUS servers, in order (a team member took over, came back, or
    the load was re-shared). Nothing else on the router changes."""
    with api(mt, timeout=10) as c:
        addrs = (mt.setup or {}).get("addresses") or []
        info = (mt.setup or {}).get("host_info") or {}
        src = mt.host if (mt.host in addrs and not info.get("dynamic")) else None
        _radius_entries(c, mt, servers, src)
        _walled_garden(c, servers)
    setup = dict(mt.setup or {})
    setup["radius_servers"] = list(servers)
    type(mt).objects.filter(pk=mt.pk).update(setup=setup)
    mt.setup = setup
    return servers


def undo(mt):
    """Put the router back as it was before connect()."""
    setup = dict(mt.setup or {})
    with api(mt, timeout=15) as c:
        rad = c.get_resource("/radius")
        for r in rad.get():
            if (r.get("comment") or "").startswith(TAG):
                rad.remove(id=r["id"])
        if "incoming_before" in setup:
            c.get_resource("/radius/incoming").set(accept=setup["incoming_before"] or "no")
        prof = c.get_resource("/ip/hotspot/profile")
        portal_pap = setup.get("portal_login_by") or {}         # login-by the live portal changed (services/portal.py)
        for p in prof.get():
            old = dict((setup.get("profiles") or {}).get(p.get("name")) or {})
            if p.get("name") in portal_pap and "login-by" not in old:
                old["login-by"] = portal_pap[p.get("name")]
            if old:
                prof.set(id=p["id"], **old)
        for path in ("/ip/hotspot/walled-garden/ip", "/ip/hotspot/walled-garden"):
            wg = c.get_resource(path)
            for w in wg.get():
                if (w.get("comment") or "").startswith(TAG):
                    wg.remove(id=w["id"])
        from . import locate
        locate.remove_hello(c)
        if setup.get("login_page") or mt.portal_source != "router":
            hs = c.get_resource("/ip/hotspot")
            for srv in hs.get():
                with contextlib.suppress(Exception):
                    hs.call("reset-html", {"numbers": srv.get("name")})
    mt.setup = {}
    mt.login_page = False
    mt.portal_source, mt.portal_state = "router", {}
    mt.save()
    from . import versions
    versions.capture_soon(mt, "Disconnected from EasyHotSpot (the box's settings taken off)")


def login_page(mt, url):
    """Copy EasyHotSpot's login page into every hotspot html folder on the router (the router fetches it
    from this box over the LAN)."""
    with api(mt, timeout=30) as c:
        dirs = set()
        for p in c.get_resource("/ip/hotspot/profile").get():
            if mt.hotspot_profile and p.get("name") != mt.hotspot_profile:
                continue
            dirs.add(p.get("html-directory") or "hotspot")
        fetch = c.get_resource("/tool")
        for d in sorted(dirs):
            fetch.call("fetch", {"url": url, "dst-path": f"{d.rstrip('/')}/login.html", "mode": "http"})
    mt.setup = {**(mt.setup or {}), "login_page": sorted(dirs), "login_page_url": url, "login_page_v": LOGIN_PAGE_V}
    mt.login_page = True
    mt.save()
    return sorted(dirs)


def reboot(mt):
    with api(mt) as c:
        with contextlib.suppress(Exception):          # the router drops the connection while rebooting
            c.get_resource("/system").call("reboot")


def reboot_ssh(mt):
    """The same over SSH — when the router still routes but its API hangs. As a script: no "yes?" to answer."""
    from .versions import VersionError, link
    try:
        ssh = link(mt)
    except VersionError as e:
        raise RouterError(str(e))
    except Exception as e:
        raise RouterError(f"SSH to {mt.host}:{mt.ssh_port or 22} failed: {str(e)[:120]}")
    try:
        with contextlib.suppress(Exception):          # the router drops the connection while rebooting
            ssh.run(':execute script="/system reboot"', timeout=15)
    finally:
        with contextlib.suppress(Exception):
            ssh.close()


def can_reboot(mt):
    """May the box's user restart this router? True / False (its group lacks the "reboot" right) / None (unknown)."""
    with api(mt) as c:
        users = _rows(c, "/user", name=mt.username)
        if not users:
            return None
        groups = _rows(c, "/user/group", name=users[0].get("group", ""))
        if not groups:
            return None
        policy = [p.strip() for p in (groups[0].get("policy") or "").split(",")]
        return "reboot" in policy and "!reboot" not in policy


UPTIME_RE = __import__("re").compile(r"(\d+)([wdhms])")


def uptime_seconds(text):
    """RouterOS uptime ("2w3d04:05:06" or "3d4h5m6s") → seconds, or None."""
    text = str(text or "").strip()
    if not text:
        return None
    mult = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}
    total = 0
    clock = __import__("re").search(r"(\d{1,2}):(\d{2}):(\d{2})$", text)
    if clock:                                         # RouterOS 6: "2w3d04:05:06"
        total += int(clock.group(1)) * 3600 + int(clock.group(2)) * 60 + int(clock.group(3))
        text = text[:clock.start()]
    parts = UPTIME_RE.findall(text)
    if not parts and not clock:
        return None
    return total + sum(int(n) * mult[u] for n, u in parts)
