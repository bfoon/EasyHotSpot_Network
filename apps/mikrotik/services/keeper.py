"""Session keeper: customers whose session dropped are logged back in by themselves — no login page, no tap.

Why customers "get kicked and the page reconnects them" (TapTap K, 18 Dec 2026): a session ends — the phone slept past
the timeout, the hotspot restarted, RADIUS was touched, a line flapped — and the router still remembers the device's
login (its MAC cookie). But the router only uses that memory when the phone opens a web page, and phones don't: they
sit on "connected, no internet" until someone opens the captive page, which then logs them straight in.

Switched on, the box puts three layers on the router, each one enough by itself:

  1. MAC cookies everywhere   every user profile hands one out (add-mac-cookie) and keeps it at least 3 days; every
                              hotspot server profile accepts it (login-by mac-cookie, cookie).
  2. Instant MAC login        routers that ask the box (RADIUS) also get login-by "mac": the moment a device appears,
                              the router asks the box by its MAC, and the box lets it in if its voucher still has time
                              or data (Hotspot settings › Auto-login returning devices). Unknown devices see the login
                              page as before.
  3. The keeper script        every 15 s it looks for devices that are on the Wi-Fi, not logged in, and hold a login
                              cookie — and logs them in with that login. If the box's RADIUS was away, it tries again
                              (3 times quickly, then every 2 minutes) until the cookie runs out. An ended voucher is
                              simply refused: nobody gets free time.

A deliberate kick from the box also removes the device's cookies and holds its MAC login for 10 minutes, so kicked
means kicked. Everything carries TAG: What the box put here explains it; switching it off puts every setting back.
"""
import logging

from django.core.cache import cache

from . import routeros
from .routeros import RouterError

log = logging.getLogger("ehs.mikrotik")
TAG = "EasyHotSpot: session keeper"
NAME = "ehs-session-keeper"
EVERY = "15s"
POLICY = "read,write,test,sensitive"
COOKIE_DAYS = 3
MIN_COOKIE = 86400                                      # a cookie shorter than a day is stretched to COOKIE_DAYS
HOLD = 600                                              # a kicked device: no automatic login for 10 minutes
HOLD_KEY = "ehs:keeper:held:{}"


def script(radius):
    """The RouterOS script. radius: the router asks the box, so a device's MAC alone can log it in again."""
    return f""":local radius {"true" if radius else "false"}
:global ehsKeep
:if ([:typeof $ehsKeep] != "array") do={{ :set ehsKeep [:toarray ""] }}
:local fresh [:toarray ""]
:foreach k,v in=$ehsKeep do={{
  :local act [:len [/ip hotspot active find where mac-address=$k]]
  :local ck [:len [/ip hotspot cookie find where mac-address=$k]]
  :if ($act = 0 && $ck > 0) do={{ :set ($fresh->$k) $v }}
}}
:set ehsKeep $fresh
:foreach h in=[/ip hotspot host find where authorized=no bypassed=no] do={{
  :local mac [/ip hotspot host get $h mac-address]
  :local ip [/ip hotspot host get $h address]
  :local c [/ip hotspot cookie find where mac-address=$mac]
  :if ([:len $c] > 0 && [:len $ip] > 0) do={{
    :local n ($ehsKeep->$mac)
    :if ([:typeof $n] != "num") do={{ :set n 0 }}
    :set n ($n + 1)
    :set ($ehsKeep->$mac) $n
    :if ($n <= 3 || ($n % 8) = 0) do={{
      :local u [/ip hotspot cookie get [:pick $c 0] user]
      :local pw $u
      :local uid [/ip hotspot user find where name=$u]
      :if ([:len $uid] > 0) do={{ :set pw [/ip hotspot user get [:pick $uid 0] password] }}
      :if ($radius && ($n % 2) = 0) do={{ :set u $mac; :set pw "" }}
      :do {{ /ip hotspot active login user=$u password=$pw mac-address=$mac ip=$ip }} on-error={{}}
    }}
  }}
}}
"""


def can(mt):
    """'' when the keeper may go on this router, else why not."""
    if mt.mode != "hotspot":
        return f"{mt.name} is on Watch only: the box changes nothing on it. (The commands are in the manual.)"
    return ""


def _uses_radius(profiles):
    return any(str(p.get("use-radius", "")).lower() in ("true", "yes") for p in profiles)


def _logins(p, radius):
    have = [x for x in (p.get("login-by") or "cookie,http-chap").split(",") if x]
    want = ["cookie", "mac-cookie"] + (["mac"] if radius and str(p.get("use-radius", "")).lower() in ("true", "yes")
                                       else [])
    return ",".join(have + [x for x in want if x not in have])


def enable(mt, quiet=False):
    """Put the three layers on (again: updates in place). → [what was done]"""
    why = can(mt)
    if why:
        raise RouterError(why)
    from .vouchers import secs
    st = dict((mt.setup or {}).get("keeper") or {})
    was = dict(st.get("was") or {})
    done = []
    with routeros.api(mt, timeout=20) as c:
        servers = routeros._rows(c, "/ip/hotspot")
        if not servers:
            raise RouterError(f"{mt.name} has no hotspot server: nothing to keep.")
        hp = c.get_resource("/ip/hotspot/profile")
        profiles = list(hp.get())
        radius = _uses_radius(profiles)
        for p in profiles:
            want = _logins(p, radius)
            if want != (p.get("login-by") or ""):
                was.setdefault(f"hp:{p.get('name')}", {"login-by": p.get("login-by") or "cookie,http-chap"})
                hp.set(id=p["id"], **{"login-by": want})
                done.append(f"hotspot profile {p.get('name')}: logins by {want}")
        up = c.get_resource("/ip/hotspot/user/profile")
        for p in up.get():
            args = {}
            if str(p.get("add-mac-cookie", "")).lower() not in ("true", "yes"):
                args["add-mac-cookie"] = "yes"
            if secs(p.get("mac-cookie-timeout") or "") < MIN_COOKIE:
                args["mac-cookie-timeout"] = f"{COOKIE_DAYS}d"
            if args:
                was.setdefault(f"up:{p.get('name')}", {"add-mac-cookie": p.get("add-mac-cookie") or "no",
                                                       "mac-cookie-timeout": p.get("mac-cookie-timeout") or "3d"})
                up.set(id=p["id"], **args)
                done.append(f"user profile {p.get('name')}: remembers devices {COOKIE_DAYS} days")
        src = script(radius)
        sc = c.get_resource("/system/script")
        mine = [r for r in sc.get() if r.get("name") == NAME]
        if mine:
            if mine[0].get("source") != src:
                sc.set(id=mine[0]["id"], source=src, policy=POLICY, comment=TAG)
                done.append("the keeper script: updated")
            for extra in mine[1:]:
                sc.remove(id=extra["id"])
        else:
            sc.add(name=NAME, source=src, policy=POLICY, comment=TAG)
            done.append("the keeper script: logs dropped customers back in")
        sch = c.get_resource("/system/scheduler")
        mine = [r for r in sch.get() if r.get("name") == NAME]
        args = {"interval": EVERY, "on-event": f"/system script run {NAME}", "policy": POLICY, "comment": TAG}
        if mine:
            r = mine[0]
            if r.get("interval") not in (EVERY, "00:00:15") or str(r.get("disabled", "")).lower() in ("true", "yes"):
                sch.set(id=r["id"], **{**args, "disabled": "no"})
                done.append(f"runs every {EVERY} again")
            for extra in mine[1:]:
                sch.remove(id=extra["id"])
        else:
            sch.add(name=NAME, **args)
            done.append(f"runs every {EVERY}")
    mt.setup = {**(mt.setup or {}), "keeper": {"on": True, "radius": radius, "was": was}}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    if done and not quiet:
        _version(mt, "Session keeper: on")
    return done


def disable(mt):
    """Take the script away and put every setting back as it was. Also on a watch-only router."""
    st = dict((mt.setup or {}).get("keeper") or {})
    was = st.get("was") or {}
    done = []
    with routeros.api(mt, timeout=20) as c:
        for path in ("/system/scheduler", "/system/script"):
            try:
                res = c.get_resource(path)
                for r in res.get():
                    if r.get("name") == NAME or (r.get("comment") or "") == TAG:
                        res.remove(id=r["id"])
                        done.append(path)
            except Exception as e:                      # noqa: BLE001
                log.info("keeper off on %s %s: %s", mt.name, path, e)
        for path, kind in (("/ip/hotspot/profile", "hp"), ("/ip/hotspot/user/profile", "up")):
            try:
                res = c.get_resource(path)
                for p in res.get():
                    old = was.get(f"{kind}:{p.get('name')}")
                    if old:
                        res.set(id=p["id"], **old)
                        done.append(f"{path} {p.get('name')}")
            except Exception as e:                      # noqa: BLE001
                log.info("keeper off on %s %s: %s", mt.name, path, e)
    mt.setup = {**(mt.setup or {}), "keeper": {"on": False, "off_by_hand": True}}
    type(mt).objects.filter(pk=mt.pk).update(setup=mt.setup)
    _version(mt, "Session keeper: off")
    return done


def ensure(mt):
    """Every 10 minutes: on for a hotspot router unless someone switched it off by hand; put back if removed.
    Cheap: one read of the scheduler when all is in place. Never raises."""
    st = (mt.setup or {}).get("keeper") or {}
    if mt.mode != "hotspot" or st.get("off_by_hand"):
        return ""
    try:
        if st.get("on"):
            with routeros.api(mt, timeout=10) as c:
                ok = any(r.get("name") == NAME and str(r.get("disabled", "")).lower() not in ("true", "yes")
                         for r in c.get_resource("/system/scheduler").get())
            if ok:
                return ""
        done = enable(mt, quiet=bool(st.get("on")))
        if done:
            log.info("session keeper on %s: %s", mt.name, "; ".join(done))
        return "; ".join(done)
    except Exception as e:                              # noqa: BLE001
        log.info("session keeper on %s: %s", mt.name, routeros.router_message(e))
        return ""


def forget(c, mt, macs):
    """A deliberate kick: the device's cookies go and its automatic login waits HOLD seconds. c: an open connection."""
    macs = {m.lower() for m in macs if m}
    for m in macs:
        cache.set(HOLD_KEY.format(m), 1, HOLD)
    if not macs:
        return 0
    n = 0
    try:
        res = c.get_resource("/ip/hotspot/cookie")
        for r in res.get():
            if (r.get("mac-address") or "").lower() in macs:
                res.remove(id=r["id"])
                n += 1
    except Exception as e:                              # noqa: BLE001 — an old router without the menu
        log.info("cookies on %s: %s", mt.name, routeros.router_message(e))
    return n


def held(mac):
    return bool(mac) and bool(cache.get(HOLD_KEY.format(mac.lower())))


def status(mt):
    """What the router says right now. Never raises."""
    st = (mt.setup or {}).get("keeper") or {}
    out = {"on": bool(st.get("on")), "radius": bool(st.get("radius")), "off_by_hand": bool(st.get("off_by_hand")),
           "script": False, "runs": None, "cookies": 0, "waiting": 0, "online": 0, "error": ""}
    try:
        with routeros.api(mt, timeout=10) as c:
            r = next((x for x in c.get_resource("/system/scheduler").get() if x.get("name") == NAME), None)
            out["script"] = any(x.get("name") == NAME for x in c.get_resource("/system/script").get())
            if r:
                out["runs"] = "off" if str(r.get("disabled", "")).lower() in ("true", "yes") else (r.get("run-count") or "0")
            cookies = list(c.get_resource("/ip/hotspot/cookie").get())
            out["cookies"] = len(cookies)
            with_cookie = {(x.get("mac-address") or "").lower() for x in cookies}
            hosts = list(c.get_resource("/ip/hotspot/host").get())
            out["waiting"] = sum(1 for h in hosts if str(h.get("authorized", "")).lower() not in ("true", "yes")
                                 and str(h.get("bypassed", "")).lower() not in ("true", "yes")
                                 and (h.get("mac-address") or "").lower() in with_cookie)
            out["online"] = len(list(c.get_resource("/ip/hotspot/active").get()))
    except Exception as e:                              # noqa: BLE001
        out["error"] = routeros.router_message(e)
    return out


def _version(mt, why):
    try:
        from .versions import capture_soon
        capture_soon(mt, why, "the box")
    except Exception:                                   # noqa: BLE001
        pass
