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
import threading
import time

from django.utils import timezone

log = logging.getLogger("ehs.mikrotik")
TAG = "EasyHotSpot"
LOGIN_PAGE_V = 3          # 3: a code goes with itself as the password, then (router refused it itself) empty;
                          # 2 sent it empty, so the router refused codes TapTap keeps there (password = code)


class RouterError(Exception):
    pass


def router_message(e):
    """What the router actually said, without routeros_api's wrapping:
    ('Error "unknown parameter psd" executing command b'/ip/firewall/filter/add …') → unknown parameter psd"""
    import re
    s = str(e)
    m = re.search(r'Error "([^"]{1,200})"', s)
    return (m.group(1) if m else s)[:200]


TRANSPORTS = ("auto", "api", "ssh")
ROUTE_TTL = 600            # a router that answered only over SSH: SSH first for 10 minutes, then the API is tried again
REPAIR_EVERY = 1800        # the API's repair over SSH: at most every 30 minutes per router


def transport_of(mt):
    """What the owner chose for this router: auto (API, SSH when the API does not answer), api, or ssh."""
    t = ((getattr(mt, "setup", None) or {}).get("transport") or {}).get("mode", "auto")
    return t if t in TRANSPORTS else "auto"


def _note_route(mt, **info):
    """Remember how the box reached the router (shown on its page; the same object the caller saves later)."""
    if not hasattr(mt, "_meta"):
        return
    setup = dict(mt.setup or {})
    tr = dict(setup.get("transport") or {})
    tr.update(info, at=timezone.now().isoformat())
    setup["transport"] = tr
    mt.setup = setup
    with contextlib.suppress(Exception):
        type(mt).objects.filter(pk=mt.pk).update(setup=setup)


REFUSED_QUIET = 600        # a refused login is not tried again for 10 minutes (with the same password)


def _refused_key(mt):
    import hashlib
    pw = hashlib.sha256(f"{mt.username}:{mt.password}".encode()).hexdigest()[:10]
    return f"mt:refused:{getattr(mt, 'pk', '')}:{pw}"


def forget_refusal(mt):
    from django.core.cache import cache
    cache.delete(_refused_key(mt))


def _api_conn(mt, timeout):
    """(pool, conn) over the RouterOS API, or RouterError saying why not.

    A login the router refused is not tried again for a while with the same user and password: every page, poll
    and job used to try it again — dozens of failed logins a minute in the router's log, and on a router that
    watches for password guessing (EasyHotSpot Shield, the usual scripts) the box ended up blocked. A new password
    (Fix the box's login, or typed on the router's page) is tried at once."""
    from django.core.cache import cache
    when = cache.get(_refused_key(mt))
    if when:
        raise RouterError(f"The router refused the user name or password (at {when}; not tried again for 10 minutes "
                          "with the same password).")
    try:
        import routeros_api
    except ImportError:
        raise RouterError("RouterOS-api is not installed (pip install RouterOS-api)")
    pool = routeros_api.RouterOsApiPool(mt.host, username=mt.username, password=mt.password,
                                        port=mt.api_port or (8729 if mt.use_ssl else 8728), plaintext_login=True,
                                        use_ssl=mt.use_ssl, ssl_verify=False, ssl_verify_hostname=False)
    pool.socket_timeout = timeout
    try:
        return pool, pool.get_api()
    except Exception as e:
        msg = str(e)
        if "invalid user name or password" in msg.lower() or "cannot log in" in msg.lower():
            cache.set(_refused_key(mt), timezone.localtime().strftime("%H:%M"), REFUSED_QUIET)
            raise RouterError("The router refused the user name or password.")
        if isinstance(e, (socket.timeout, TimeoutError)) or "timed out" in msg:
            raise RouterError(f"No answer from {mt.host}:{mt.api_port} — is the API service on (IP → Services → api)?")
        if "refused" in msg.lower():
            raise RouterError(f"{mt.host} refused port {mt.api_port}: switch on IP → Services → api"
                              + (" -ssl" if mt.use_ssl else ""))
        raise RouterError(f"Cannot reach {mt.host}: {msg[:120]}")


def _ssh_conn(mt, timeout):
    from .rossh import SSHConn, SSHError
    try:
        return SSHConn(mt.host, getattr(mt, "ssh_port", None) or 22, mt.username, mt.password,
                       timeout=max(6, timeout))
    except SSHError as e:
        raise RouterError(f"SSH: {e}") from None


# ───────────────────────────────────────────── one login per job
# A minute's poll, a page, a Connect: each used to open its own login for every step (a dozen logins over SSH is
# a dozen handshakes). Inside `with session(mt):` every api(mt) shares the first one; it closes when the job ends.
_held = threading.local()


def _hkey(mt):
    return f"{getattr(mt, 'pk', '')}:{mt.host}"


@contextlib.contextmanager
def session(mt, timeout=30):
    """Every api(mt) inside shares one login (opened when first needed, closed at the end)."""
    held = getattr(_held, "conns", None)
    if held is None:
        held = _held.conns = {}
    k = _hkey(mt)
    if k in held:                                       # already inside one: nothing to do
        yield
        return
    held[k] = {"timeout": timeout}
    try:
        yield
    finally:
        h = held.pop(k, None) or {}
        cm = h.get("cm")
        if cm is not None:
            with contextlib.suppress(Exception):
                cm.__exit__(None, None, None)


@contextlib.contextmanager
def api(mt, timeout=8):
    """One talk with the router — the session's shared login when there is one (session()), else its own."""
    held = getattr(_held, "conns", None)
    h = held.get(_hkey(mt)) if held else None
    if h is None:
        with _open(mt, timeout) as c:
            yield c
        return
    if h.get("conn") is None:
        cm = _open(mt, max(timeout, h.get("timeout", 30)))
        h["conn"] = cm.__enter__()
        h["cm"] = cm
    try:
        yield h["conn"]
    except Exception as e:                              # a dead SSH login is not shared any further
        if getattr(h.get("conn"), "transport", "") == "ssh" and isinstance(e, (OSError, EOFError)):
            cm = h.pop("cm", None)
            h.pop("conn", None)
            if cm is not None:
                with contextlib.suppress(Exception):
                    cm.__exit__(None, None, None)
        raise


@contextlib.contextmanager
def _open(mt, timeout=8):
    """One talk with the router — over its API (8728/8729) or over SSH, whichever works.

    auto (default): the API; when it does not answer (switched off, limited to another address, blocked by the
    router's firewall, another port) the box logs in over SSH with the same user, finds out why and puts the API
    right (at most every 30 minutes) — and if the API still will not answer, it does the job over SSH itself
    (services/rossh.py speaks the API's language over SSH), and keeps using SSH first for 10 minutes.
    api / ssh: only that way (the router's page, Connection)."""
    from django.core.cache import cache
    mode = transport_of(mt)
    key = f"mt:route:{getattr(mt, 'pk', '')}:{mt.host}"
    first = "ssh" if mode == "ssh" or (mode == "auto" and cache.get(key) == "ssh") else "api"
    conn = pool = None
    api_err = ssh_err = None
    if first == "api":
        try:
            pool, conn = _api_conn(mt, timeout)
        except RouterError as e:
            api_err = e
            if mode == "api":
                raise
    refused = api_err is not None and "refused the user name or password" in str(api_err)
    ssh_quiet = cache.get(f"mt:ssh-off:{getattr(mt, 'pk', '')}:{mt.host}")
    if conn is None and mode == "auto" and (refused or ssh_quiet):
        # a wrong password over the API is wrong over SSH too — and every failed SSH login counts as password
        # guessing on routers that watch for it (EasyHotSpot Shield, the usual brute-force scripts): the box
        # would lock itself out. SSH waits until the login is put right (or its quiet time ends).
        hint = (" Put the login right from the router's page → Fix the box's login (with the router's admin "
                "password)." if refused else f" (SSH not tried again before {ssh_quiet}.)")
        raise RouterError(f"{api_err}{hint}") from None
    if conn is None:
        try:
            conn = _ssh_conn(mt, timeout)
        except RouterError as e:
            ssh_err = e
            # SSH failed: not again for a while — a refused login for 15 minutes, no answer for 2
            quiet = 900 if "password" in str(e).lower() else 120
            cache.set(f"mt:ssh-off:{getattr(mt, 'pk', '')}:{mt.host}",
                      timezone.localtime(timezone.now() + timezone.timedelta(seconds=quiet)).strftime("%H:%M"), quiet)
            if mode == "ssh":
                raise RouterError(f"{mt.host}: {e} (this router is set to SSH only)") from None
            if api_err is None:                         # SSH was first (remembered) and failed: the API after all
                try:
                    pool, conn = _api_conn(mt, timeout)
                    cache.delete(key)
                except RouterError as e2:
                    api_err = e2
            if conn is None:
                raise RouterError(_both_failed(mt, api_err, ssh_err)) from None
        if conn is not None and getattr(conn, "transport", "") == "ssh" and mode == "auto" and api_err is not None:
            conn = _fix_api_then(mt, conn, api_err, timeout, key) or conn
    via = "ssh" if isinstance(conn, _SSH_TYPES()) else "api"
    if ((getattr(mt, "setup", None) or {}).get("transport") or {}).get("via", "api") != via and api_err is None:
        _note_route(mt, via=via, why="")                # e.g. the API answers again after a while on SSH
    if via == "api":                                    # a connection the library closes by itself is opened again
        conn, pool = _Resilient(mt, timeout, mode, pool, conn), None
    try:
        yield conn
    finally:
        if pool is not None:
            with contextlib.suppress(Exception):
                pool.disconnect()
        if getattr(conn, "transport", "") == "ssh" or isinstance(conn, _Resilient):
            conn.close()


# ───────────────────────────────────────────── a connection that opens itself again
def _closed(e):
    """The socket is gone: the RouterOS-api library closes it by itself on any connection error or reply it cannot
    read, and the next command then fails with "[Errno 9] Bad file descriptor"."""
    import errno
    if isinstance(e, OSError) and e.errno in (errno.EBADF, errno.ENOTCONN, errno.EPIPE, errno.ECONNRESET):
        return True
    name = type(e).__name__
    return name in ("RouterOsApiConnectionError", "RouterOsApiConnectionClosedError", "FatalRouterOsApiError",
                    "RouterOsApiFatalCommunicationError") or "Bad file descriptor" in str(e)


def _not_sent(e):
    """Closed before this command was sent (so sending it again cannot do anything twice)."""
    import errno
    return (isinstance(e, OSError) and e.errno in (errno.EBADF, errno.ENOTCONN)) or "Bad file descriptor" in str(e)


class _Resilient:
    """The API connection every job uses (routeros.api): when the library has closed the socket — after one reply it
    could not read, even one the caller chose to ignore (the router's fingerprint reads several menus quietly) — the
    next command opens a new connection and is sent again: reads always, changes only when they never left the box.
    If the API will not open again (auto mode), the rest of the job goes over SSH."""
    transport = "api"

    def __init__(self, mt, timeout, mode, pool, conn):
        self.mt, self.timeout, self.mode = mt, timeout, mode
        self.pool, self.conn = pool, conn
        self.reopened = 0

    def reopen(self):
        self.reopened += 1
        if self.reopened > 5:
            raise RouterError(f"{self.mt.host} keeps closing the connection — try again in a minute.")
        with contextlib.suppress(Exception):
            if self.pool is not None:
                self.pool.disconnect()
            elif hasattr(self.conn, "close"):
                self.conn.close()
        try:
            self.pool, self.conn = _api_conn(self.mt, self.timeout)
        except RouterError:
            if self.mode != "auto":
                raise
            self.pool, self.conn = None, _ssh_conn(self.mt, self.timeout)
        log.info("%s: connection reopened (%s)", getattr(self.mt, "name", self.mt.host),
                 "SSH" if self.pool is None else "API")

    def get_resource(self, path, *a, **k):
        return _ResProxy(self, "get_resource", path, a, k)

    def get_binary_resource(self, path):
        return _ResProxy(self, "get_binary_resource", path, (), {})

    def close(self):
        with contextlib.suppress(Exception):
            if self.pool is not None:
                self.pool.disconnect()
            elif hasattr(self.conn, "close"):
                self.conn.close()

    disconnect = close


class _ResProxy:
    READS = {"get", "detail", "print"}

    def __init__(self, owner, kind, path, a, k):
        self.owner, self.kind, self.path, self.a, self.k = owner, kind, path, a, k

    def _res(self):
        return getattr(self.owner.conn, self.kind)(self.path, *self.a, **self.k)

    def __getattr__(self, name):
        def call(*args, **kw):
            try:
                return getattr(self._res(), name)(*args, **kw)
            except Exception as e:                      # noqa: BLE001
                read = name in self.READS or (name == "call" and args and args[0] in ("print", "monitor-traffic",
                                                                                         "monitor", "read"))
                if not _closed(e) or not (read or _not_sent(e)):
                    raise
                log.info("%s %s: %s — reopening", self.path, name, e)
                self.owner.reopen()
                return getattr(self._res(), name)(*args, **kw)
        return call


def _both_failed(mt, api_err, ssh_err):
    """One short sentence (it is kept on the router's card, 300 characters at most): what failed, what to do."""
    port = getattr(mt, "api_port", None) or 8728
    ssh_port = getattr(mt, "ssh_port", None) or 22
    silent = "timed out" in str(ssh_err) and ("No answer" in str(api_err) or "timed out" in str(api_err))
    if not silent:
        return f"{api_err} — SSH: {str(ssh_err).replace('SSH: ', '')}"[:300]
    box = getattr(mt, "box_address", None) or ""
    with contextlib.suppress(Exception):
        box = box or box_address(mt)
    box = box or "<this box>"
    # a router that answers ping but neither port drops the box; one that does not answer ping is off or elsewhere
    up = _pings(mt.host)
    if up:
        return (f"{mt.host} answers ping but drops this box ({box}) on API :{port} and SSH :{ssh_port} — its firewall "
                f"(MikroTik's default drops all from the internet side) or a drop list. Settings → Fix the box's login "
                f"shows the line to paste on the router.")[:300]
    return (f"{mt.host} does not answer at all (API :{port}, SSH :{ssh_port}, ping): is it on, and is that its "
            f"address? Router page → Find it, or MikroTik → Scan.")[:300]


def _pings(host):
    import subprocess
    try:
        return subprocess.run(["ping", "-c", "2", "-W", "1", host], capture_output=True, timeout=5).returncode == 0
    except Exception:                                    # noqa: BLE001
        return False


def _SSH_TYPES():
    from .rossh import SSHConn
    return (SSHConn,)


def _fix_api_then(mt, ssh, api_err, timeout, key):
    """SSH works, the API did not: repair the API from SSH (once in a while) and use it if it answers now.
    → an API connection, or None to carry on over SSH."""
    from django.core.cache import cache
    from .rossh import repair_api
    did = []
    if hasattr(mt, "_meta") and cache.add(f"mt:repair:{mt.pk}", 1, REPAIR_EVERY):
        try:
            box = getattr(mt, "box_address", None) or box_address(mt)
            fixed, did = repair_api(mt, box, timeout=max(8, timeout))
            if fixed:
                log.info("%s: API repaired over SSH: %s", mt.name, "; ".join(did))
                with contextlib.suppress(Exception):
                    type(mt).objects.filter(pk=mt.pk).update(api_port=mt.api_port)
                try:
                    pool, conn = _api_conn(mt, min(timeout, 6))
                except RouterError:
                    pass
                else:
                    ssh.close()
                    cache.delete(key)
                    _note_route(mt, via="api", why="", repaired=did)
                    return _PooledConn(pool, conn)
        except Exception as e:                          # noqa: BLE001 — repairing is a bonus, SSH still works
            log.info("%s: could not repair the API over SSH: %s", getattr(mt, "name", mt.host), e)
    cache.set(key, "ssh", ROUTE_TTL)
    _note_route(mt, via="ssh", why=str(api_err)[:200], repaired=did)
    return None


class _PooledConn:
    """An API connection opened after a repair: closes its pool when the job ends."""
    transport = "ssh"                                   # so api() closes it (close() below ends the pool)

    def __init__(self, pool, conn):
        self._pool, self._conn = pool, conn

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def close(self):
        with contextlib.suppress(Exception):
            self._pool.disconnect()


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


def active_users(mt, max_age=0):
    """Who is logged in on the router. max_age > 0: the box's copy of the minute may do (the router page)."""
    rows = snapshot(mt, ("/ip/hotspot/active",), max_age=max_age)["menus"]["/ip/hotspot/active"]
    return [{"id": r.get("id"), "user": r.get("user", ""), "ip": r.get("address", ""),
             "mac": (r.get("mac-address") or "").lower(), "uptime": r.get("uptime", ""),
             "server": r.get("server", ""), "radius": r.get("radius") == "true",
             "down": int(r.get("bytes-out") or 0), "up": int(r.get("bytes-in") or 0)}
            for r in rows]


def kick(mt, ip="", mac="", hold=True):
    """Log a customer out. hold: a deliberate kick — the device's login cookies go and its automatic login waits
    10 minutes (services/keeper.py), or the session keeper would log it straight back in."""
    with api(mt) as c:
        res = c.get_resource("/ip/hotspot/active")
        n, macs = 0, {mac.lower()} if mac else set()
        for r in res.get():
            if (ip and r.get("address") == ip) or (mac and (r.get("mac-address") or "").lower() == mac.lower()):
                res.remove(id=r["id"])
                macs.add((r.get("mac-address") or "").lower())
                n += 1
        if hold:
            from . import keeper
            keeper.forget(c, mt, macs)
        return n > 0


def box_address(mt):
    """The address this box uses towards the router (what the router must send RADIUS to)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((mt.host, 1812))
        return s.getsockname()[0]


def connect(mt, step=None):
    """Make the router's hotspot ask this box.  Safe to run again (updates in place).  The box's address is
    looked up fresh every time — a box that got a new address by DHCP must not leave the router asking
    the old one. step(name): told as each part starts (the page shows it — services/jobs.py)."""
    from . import locate
    step = step or (lambda name: None)
    step("Reach the router")
    box = box_address(mt)
    with api(mt, timeout=15) as c:
        locate.remember(mt, c, save=False)        # what it is (serial, MACs) and how it got this address
        step("This box as the hotspot's RADIUS server")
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
        step("Let the box log people out and change speeds (port 3799)")
        inc = c.get_resource("/radius/incoming")
        before = (inc.get() or [{}])[0]
        setup.setdefault("incoming_before", before.get("accept", "false"))
        inc.set(accept="yes", port="3799")
        # 3. the hotspot profiles use RADIUS, report usage every minute, and allow CHAP + PAP logins
        step("Hotspot profiles: use RADIUS, usage every minute")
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
        step("Customers reach the box before login (walled garden)")
        _walled_garden(c, servers)
        setup["walled_garden"] = True
        setup["hotspot_login"] = _hotspot_login(c, mt)
        # 4b. the box's name for customers, and the router keeps finding the box when the box's address changes
        step("Keep finding the box when its address changes")
        try:
            setup["follow"] = install_follow(c, mt, box, servers)
        except Exception as e:                            # noqa: BLE001 — never fails a Connect
            log.info("follow script on %s: %s", mt.name, e)
            setup["follow"] = {}
        # 5. a router that gets its address by DHCP tells the box when it gets a new one
        step("Tell the box when the router's address changes")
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


FOLLOW = "ehs-follow-box"


def portal_name():
    """The name customers' phones use for the box (Hotspot settings: portal host), e.g. login.hotspot."""
    try:
        from apps.hotspot.models import HotspotSettings
        return (HotspotSettings.get().portal_host or "").strip().lower()
    except Exception:                                     # noqa: BLE001
        return ""


def follow_script(mac, name, single):
    """A short script the router runs every minute: where is the box now (by its MAC, in the router's ARP table)?
    Then the router's name for it (DNS), the way in before login (walled garden) and — when this box is the only
    RADIUS server — RADIUS itself follow it. A box that got a new address from DHCP keeps working for the router's
    customers even before the box can log in to the router again (printed QR codes, the portal, logins)."""
    radius = (':foreach r in=[/radius find where comment~"^EasyHotSpot" and address!=$ip] do={/radius set $r address=$ip}; '
              if single else "")
    dns = (f':if ([:len [/ip dns static find where name="{name}"]] = 0) do={{/ip dns static add name="{name}" '
           f'address=$ip ttl=1m comment="EasyHotSpot box"}} else={{/ip dns static set [find where name="{name}"] '
           f'address=$ip}}; ' if name else "")
    # only an address that answers: an old ARP entry (the box's previous address) must never win
    return (f':local ip ""; :foreach a in=[/ip arp find where mac-address="{mac}" and dynamic=yes] do={{'
            ':local x [/ip arp get $a address]; :if ([:len [:tostr $ip]] = 0 && [:len [:tostr $x]] > 0) do={'
            ':do {:if ([/ping $x count=1 interval=200ms] > 0) do={:set ip $x}} on-error={}}}; '
            ':if ([:len [:tostr $ip]] > 0) do={' + radius + dns +
            ':if ([:len [/ip hotspot walled-garden ip find where comment~"^EasyHotSpot" and dst-address=$ip]] = 0) do={'
            '/ip hotspot walled-garden ip add action=accept dst-address=$ip comment="EasyHotSpot box"}}')


def install_follow(c, mt, box, servers):
    """DNS name for the box on the router (the QR codes and the portal use it) and the follow script. → what was set."""
    name = portal_name()
    if name and "." in name and not name.replace(".", "").isdigit():
        dns = c.get_resource("/ip/dns/static")
        mine = [r for r in dns.get(name=name) if r.get("name") == name]
        if mine:
            dns.set(id=mine[0]["id"], address=box)
        else:
            dns.add(name=name, address=box, ttl="1m", comment=f"{TAG} box")
    else:
        name = ""
    from .adopt import box_mac_for
    mac = box_mac_for(mt.host)
    if not mac:                                           # through a route: the router can't see the box's MAC
        return {"name": name, "mac": ""}
    scripts = c.get_resource("/system/script")
    src = follow_script(mac, name, len(servers) == 1)
    have = [x for x in scripts.get(name=FOLLOW) if x.get("name") == FOLLOW]
    if have:
        scripts.set(id=have[0]["id"], source=src, policy="read,write,test")
    else:
        scripts.add(name=FOLLOW, source=src, policy="read,write,test", comment=f"{TAG} — do not edit")
    sch = c.get_resource("/system/scheduler")
    if not [x for x in sch.get(name=FOLLOW) if x.get("name") == FOLLOW]:
        sch.add(name=FOLLOW, interval="1m", **{"on-event": f"/system script run {FOLLOW}"}, policy="read,write,test",
                comment=f"{TAG} — finds the box when its address changes")
    return {"name": name, "mac": mac}


def remove_follow(c, mt):
    for path in ("/system/scheduler", "/system/script"):
        with contextlib.suppress(Exception):
            res = c.get_resource(path)
            for r in res.get(name=FOLLOW):
                if r.get("name") == FOLLOW:
                    res.remove(id=r["id"])
    with contextlib.suppress(Exception):
        dns = c.get_resource("/ip/dns/static")
        for r in dns.get():
            if (r.get("comment") or "").startswith(TAG):
                dns.remove(id=r["id"])


def _hotspot_login(c, mt):
    """Where the router's customers log in: its hotspot's DNS name or address (a printed QR code sends them there)."""
    out = {}
    with contextlib.suppress(Exception):
        for p in c.get_resource("/ip/hotspot/profile").get():
            if mt.hotspot_profile and p.get("name") != mt.hotspot_profile:
                continue
            out = {"dns": p.get("dns-name") or "", "address": (p.get("hotspot-address") or "").split("/")[0]}
            if out["dns"] or out["address"]:
                break
    return out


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
                "accounting-port": "1813", "timeout": "3s", "disabled": "no",      # switched off by hand: on again
                "comment": f"{TAG} — do not edit, managed by the box{label}"}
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
    if ((mt.setup or {}).get("gateway") or {}).get("on"):
        from . import gateway                           # its scripts back on, and its own addresses again
        gateway.off(mt)
        mt.refresh_from_db()
    if ((mt.setup or {}).get("box_dhcp") or {}).get("on"):
        from . import box_dhcp                          # the router hands out its own addresses again first
        box_dhcp.disable(mt)
        mt.refresh_from_db()
    setup = dict(mt.setup or {})
    with api(mt, timeout=15) as c:
        from . import dhcp_watch
        dhcp_watch.undo(c)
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
        remove_follow(c, mt)
        with contextlib.suppress(Exception):          # the pop-up settings (services/portal_doctor.popup)
            flt = c.get_resource("/ip/firewall/filter")
            for r in flt.get():
                if (r.get("comment") or "").startswith(f"{TAG}: login page opens"):
                    flt.remove(id=r["id"])
            for path, row in setup.get("popup_removed") or []:      # from an earlier version that removed entries
                with contextlib.suppress(Exception):
                    c.get_resource(path).add(**{k: v for k, v in row.items() if k not in ("id", ".id", "dynamic")})
            wgr = c.get_resource("/ip/hotspot/walled-garden")
            for r in wgr.get():
                if (r.get("comment") or "").startswith(f"{TAG}: phone connection test"):
                    wgr.remove(id=r["id"])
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



# ───────────────────────────────────────────── many writes, one trip
def batch(c, commands, chunk=80):
    """Run many RouterOS command lines in a few round trips: over SSH as one command line per chunk, over the API as
    a short-lived script per chunk (one call instead of one per line). → number of lines sent."""
    cmds = [x.strip() for x in commands if x and x.strip()]
    for i in range(0, len(cmds), chunk):
        part = cmds[i:i + chunk]
        if getattr(c, "transport", "") == "ssh":
            from .rossh import FAIL, router_error
            text = c.run("; ".join(part), timeout=120)
            if FAIL.search(text):
                raise RouterError(router_message(router_error(text, part[0])))
        else:
            scripts = c.get_resource("/system/script")
            name = f"ehs-batch-{int(time.time() * 1000) % 10**9}-{i}"
            scripts.add(name=name, source="\n".join(part), comment=f"{TAG} (removed after it runs)")
            try:
                sid = scripts.get(name=name)[0]["id"]
                scripts.call("run", {"number": sid})
            finally:
                with contextlib.suppress(Exception):
                    for r in scripts.get(name=name):
                        scripts.remove(id=r["id"])
    return len(cmds)


# ───────────────────────────────────────────── the router's state, read in one trip
SNAP_PAGE = ("/system/identity", "/system/resource", "/ip/hotspot/active", "/ip/neighbor", "/interface",
             "/ip/address")
SNAP_TTL = 600


def _snap_key(mt):
    return f"mt:snap:{getattr(mt, 'pk', '')}"


@contextlib.contextmanager
def patient(c, secs=180):
    """A long read (thousands of hotspot users): the login waits up to `secs` for the router instead of the usual
    few seconds — over the API (its socket, and a reopened one) as over SSH."""
    holder = c if isinstance(c, _Resilient) else None
    pool = getattr(c, "pool", None)
    old_t = getattr(c, "timeout", None)
    old_s = getattr(pool, "socket_timeout", None)
    with contextlib.suppress(Exception):
        if old_t is not None:
            c.timeout = max(old_t, secs)
        if pool is not None and hasattr(pool, "set_timeout"):
            pool.set_timeout(secs)
    try:
        yield c
    finally:
        with contextlib.suppress(Exception):
            if old_t is not None:
                c.timeout = old_t
            pool = getattr(holder or c, "pool", None)
            if pool is not None and hasattr(pool, "set_timeout") and old_s:
                pool.set_timeout(old_s)


def read_menus(c, paths, fields=None):
    """{path: rows} for many menus: over SSH in ONE command (rossh.rows_many), over the API one read each on the
    same login. fields: {path: "name,profile,…"} — over the API only those come back (a big table is a fraction
    of the size). A menu the router does not have comes back as []."""
    if hasattr(c, "rows_many"):
        return c.rows_many(paths)
    out = {}
    for p in paths:
        try:
            if fields and fields.get(p):
                rows = c.get_resource(p).call("print", {".proplist": fields[p]})
                out[p] = [{("id" if k == ".id" else k): v for k, v in (r or {}).items()} for r in rows or []]
                continue
            out[p] = list(c.get_resource(p).get())
        except Exception as e:                          # noqa: BLE001 — e.g. no hotspot package
            if "no such command" in str(e).lower():
                out[p] = []
            else:
                raise
    return out


def snapshot(mt, paths=SNAP_PAGE, max_age=60, conn=None):
    """The router's menus, from the box's copy when it is younger than max_age seconds, else read now (in one trip)
    and kept. → {"at": epoch, "menus": {path: rows}}. The minute's poll refreshes the page menus, so pages open
    without waiting for the router."""
    from django.core.cache import cache
    snap = cache.get(_snap_key(mt)) or {"menus": {}, "times": {}}
    now = time.time()
    stale = [p for p in paths if now - (snap.get("times") or {}).get(p, 0) > max_age]
    if stale:
        if conn is not None:
            got = read_menus(conn, stale)
        else:
            with api(mt, timeout=20) as c:
                got = read_menus(c, stale)
        snap.setdefault("menus", {}).update(got)
        snap.setdefault("times", {}).update({p: now for p in got})
        cache.set(_snap_key(mt), snap, SNAP_TTL)
    ages = [(snap.get("times") or {}).get(p, now) for p in paths]
    return {"at": min(ages) if ages else now, "menus": {p: snap["menus"].get(p, []) for p in paths}}


def forget_snapshot(mt):
    from django.core.cache import cache
    cache.delete(_snap_key(mt))
