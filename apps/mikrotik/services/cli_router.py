"""`ehs router …` — a MikroTik's live lists in the terminal, as tables the terminal can ask questions of.

    router list                              the routers: status, who is on, processor, version
    router NAME active                       who is logged in now (and who let them in: the box or the router)
    router NAME hosts | users | leases | queues | log
    router NAME kick WHO                     log a customer out (their ip, mac or user name)
    router NAME disable USER | enable USER   a user on the router

With the terminal's questions (apps/core/ehs_query.py):

    router Shop active where checked = router | kick
    router Shop hosts where state = waiting count
    router Shop log find "login failed" last 20
"""
from __future__ import annotations

from django.utils import timezone

WHATS = ("active", "hosts", "users", "leases", "queues", "log", "kick", "disable", "enable", "info")


def _size(n):
    from apps.hotspot.views import human_bytes
    try:
        return human_bytes(int(n or 0))
    except (TypeError, ValueError):
        return "-"


def _uptime(text):
    from apps.hotspot.views import human_secs
    from .routeros import uptime_seconds
    secs = uptime_seconds(text)
    if secs is None:
        return text or "-"
    return human_secs(secs) if secs >= 60 else f"{secs}s"


def _yes(v):
    return str(v).lower() in ("true", "yes")


def find(name):
    from apps.core.management.commands.ehs import router_q
    from apps.mikrotik.models import MikroTik
    mt = (MikroTik.objects.filter(name__iexact=name).first() or MikroTik.objects.filter(router_q(name, names=False)).first()
          or MikroTik.objects.filter(name__icontains=name).first())
    if mt is None:
        names = ", ".join(MikroTik.objects.values_list("name", flat=True)[:12]) or "none yet"
        raise ValueError(f"No MikroTik called {name!r}. The routers: {names}.")
    return mt


def routers():
    from apps.mikrotik.models import MikroTik
    rows = []
    for mt in MikroTik.objects.order_by("name"):
        seen = timezone.localtime(mt.last_seen).strftime("%Y-%m-%d %H:%M") if mt.last_seen else "never"
        rows.append([mt.name, mt.host, mt.mode, mt.status if mt.enabled else "off", mt.hotspot_users, f"{mt.cpu}%",
                     mt.version or "-", mt.board or "-", seen])
    return ["router", "address", "mode", "status", "users", "cpu", "version", "board", "seen"], rows


def read(mt, what):
    """(headers, rows) of one of the router's lists, read now."""
    from .routeros import api, read_menus
    path = {"active": "/ip/hotspot/active", "hosts": "/ip/hotspot/host", "users": "/ip/hotspot/user",
            "leases": "/ip/dhcp-server/lease", "queues": "/queue/simple", "log": "/log"}[what]
    with api(mt, timeout=15) as c:
        rows = read_menus(c, (path,)).get(path, [])
    if what == "active":
        return (["user", "ip", "mac", "uptime", "down", "up", "checked", "login", "idle"],
                [[r.get("user", ""), r.get("address", ""), (r.get("mac-address") or "").lower(), _uptime(r.get("uptime")),
                  _size(r.get("bytes-out")), _size(r.get("bytes-in")), "box" if _yes(r.get("radius")) else "router",
                  r.get("login-by", ""), _uptime(r.get("idle-time"))] for r in rows])
    if what == "hosts":
        def state(r):
            return "bypassed" if _yes(r.get("bypassed")) else ("online" if _yes(r.get("authorized")) else "waiting")
        return (["mac", "ip", "to ip", "state", "idle", "found by", "comment"],
                [[(r.get("mac-address") or "").lower(), r.get("address", ""), r.get("to-address", ""), state(r),
                  _uptime(r.get("idle-time")), (r.get("found-by") or "")[:40], r.get("comment", "")] for r in rows])
    if what == "users":
        return (["name", "profile", "state", "used", "limit", "down", "up", "comment"],
                [[r.get("name", ""), r.get("profile", ""), "off" if _yes(r.get("disabled")) else "on",
                  _uptime(r.get("uptime")), _uptime(r.get("limit-uptime")) if r.get("limit-uptime") else "-",
                  _size(r.get("bytes-out")), _size(r.get("bytes-in")), r.get("comment", "")] for r in rows
                 if r.get("name") != "default-trial"])
    if what == "leases":
        return (["ip", "mac", "host", "state", "expires", "dynamic", "comment"],
                [[r.get("address", ""), (r.get("mac-address") or "").lower(), r.get("host-name", ""),
                  r.get("status", ""), _uptime(r.get("expires-after")), "yes" if _yes(r.get("dynamic")) else "no",
                  r.get("comment", "")] for r in rows])
    if what == "queues":
        return (["name", "target", "max limit", "rate", "dynamic", "state"],
                [[r.get("name", ""), r.get("target", ""), r.get("max-limit", ""), r.get("rate", ""),
                  "yes" if _yes(r.get("dynamic")) else "no", "off" if _yes(r.get("disabled")) else "on"] for r in rows])
    rows = rows[-300:]
    return (["time", "topics", "message"], [[r.get("time", ""), r.get("topics", ""), r.get("message", "")] for r in rows])


def kick(mt, who):
    """Log a customer out by their ip, mac or user name (a deliberate kick: cookies go, see routeros.kick)."""
    import ipaddress
    import re

    from .routeros import active_users
    from .routeros import kick as _kick
    who = (who or "").strip()
    if not who:
        raise ValueError("router NAME kick WHO (an ip, a mac or a user name)")
    try:
        ipaddress.ip_address(who)
        return _kick(mt, ip=who)
    except ValueError:
        pass
    if re.fullmatch(r"(?i)[0-9a-f]{2}([:-][0-9a-f]{2}){5}", who):
        return _kick(mt, mac=who.replace("-", ":"))
    hit = [u for u in active_users(mt) if (u.get("user") or "").lower() == who.lower()]
    done = False
    for u in hit:
        done = _kick(mt, ip=u.get("ip", ""), mac=u.get("mac", "")) or done
    return done


def set_user(mt, name, on):
    from .routeros import api
    with api(mt) as c:
        res = c.get_resource("/ip/hotspot/user")
        found = [u for u in res.get(name=name) if u.get("name") == name]
        if not found:
            raise ValueError(f"No user {name!r} on {mt.name}.")
        res.set(id=found[0]["id"], disabled="no" if on else "yes")
        if not on:                                  # switched off: their session ends too
            act = c.get_resource("/ip/hotspot/active")
            for r in act.get():
                if r.get("user") == name:
                    act.remove(id=r["id"])
    return True


def command(args, table, out):
    """ehs router … (args: the words after `router`)."""
    if not args or args[0].lower() in ("list", "ls"):
        h, rows = routers()
        table(rows, h)
        return
    mt = find(args[0])
    what = (args[1] if len(args) > 1 else "active").lower()
    if what not in WHATS:
        raise ValueError(f"router {mt.name} {' | '.join(WHATS)}")
    if what == "info":
        from .routeros import probe
        info = probe(mt)
        table([[k, v] for k, v in info.items()], ["what", "value"])
        return
    if what == "kick":
        who = " ".join(args[2:])
        ok = kick(mt, who)
        out(f"{who}: logged out of {mt.name}" if ok else f"{who}: not online on {mt.name}")
        return
    if what in ("disable", "enable"):
        name = " ".join(args[2:])
        if not name:
            raise ValueError(f"router {mt.name} {what} USER")
        set_user(mt, name, what == "enable")
        out(f"{name} on {mt.name}: {'on' if what == 'enable' else 'off'}")
        return
    h, rows = read(mt, what)
    table(rows, h)
