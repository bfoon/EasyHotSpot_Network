"""Speed queues a MikroTik left behind: logins the box lets in that the router then cannot start.

When a customer logs in, the router makes a hidden speed queue named after the login (``<hotspot-AHH6M>``) and
removes it when the session ends. RouterOS sometimes leaves it there. Every later login of that name then fails on
the router — "internal error: login failed: failed to add queue: already have such name" — after the box said yes,
and such a queue cannot be removed by hand: a restart of the router clears it. TapTap K, 23 Dec 2026: the box let
some fifty customers in every 15 seconds (the session keeper retrying them) and the router started none of them.

What the box does about it:

* **It sees it.** After the box lets a login in, the router reports the session's start within seconds. The same
  login asking again from the same device with no start in between means the router did not open it
  (``expect`` / ``started`` / ``missed``). A miss also has the router's queues read (once a minute at most, in the
  background): a ``<hotspot-NAME>`` queue whose address has no session is a stuck one (``read``).
* **It gets the customer on anyway.** A login that missed, or whose name has a stuck queue, is let in without a
  speed limit: no speed limit, no queue for the router to add, so the login works. The rest of the plan (time,
  devices) stays. The RADIUS log says so on that line.
* **It says what will clear it.** Router Doctor shows the stuck queues and the fix: restart the router at a quiet
  hour (radius.py and router_doctor.check_queues).
"""
import logging
import re
import threading
import time

from django.core.cache import cache

log = logging.getLogger("ehs.mikrotik")

EXPECT_KEY = "mt:start:{}:{}:{}"          # router, mac, user → the time the box said yes
MISS_KEY = "mt:miss:{}:{}:{}"             # router, mac, user → the router did not start the last yes
STUCK_KEY = "mt:stuckq:{}"                # router → {"at", "names", "queues", "sessions"}
READ_KEY = "mt:stuckq:read:{}"
NOTE_KEY = "mt:stuckq:missed:{}"          # router → recent misses for Router Doctor
RETRANSMIT_S = 3                          # the router's own RADIUS retry (timeout=3s) is not a miss
START_WINDOW_S = 300                      # a yes older than this says nothing any more
MISS_TTL = 30 * 60
STUCK_TTL = 60 * 60
READ_GAP = 60
QUEUE_NAME = re.compile(r"^<hotspot-(.+)>$")


def _k(user):
    return (user or "").strip().lower()[:80]


def _m(mac):
    return (mac or "").strip().upper()[:17]


# ───────────────────────────── the router said nothing after a yes
def expect(router, user, mac):
    """The box let this login in: the router should report its start in a moment."""
    if mac and user:
        cache.set(EXPECT_KEY.format(router.pk, _m(mac), _k(user)), time.time(), START_WINDOW_S)


def started(router, user, mac):
    """The router reported the session (start or a usage report): it opened it."""
    if mac and user:
        cache.delete_many([EXPECT_KEY.format(router.pk, _m(mac), _k(user)), MISS_KEY.format(router.pk, _m(mac), _k(user))])


def missed(router, user, mac):
    """→ True when this login asks again although the box let it in a moment ago and the router never started it."""
    if not (mac and user):
        return False
    key = MISS_KEY.format(router.pk, _m(mac), _k(user))
    if cache.get(key):
        return True
    at = cache.get(EXPECT_KEY.format(router.pk, _m(mac), _k(user)))
    if at is None or time.time() - at < RETRANSMIT_S:
        return False
    cache.set(key, 1, MISS_TTL)
    _note_miss(router, user, mac)
    return True


def _note_miss(router, user, mac):
    seen = cache.get(NOTE_KEY.format(router.pk)) or {}
    seen[_k(user)] = {"mac": _m(mac), "at": int(time.time()), "user": (user or "")[:80]}
    if len(seen) > 200:
        seen = dict(sorted(seen.items(), key=lambda kv: kv[1]["at"])[-200:])
    cache.set(NOTE_KEY.format(router.pk), seen, STUCK_TTL)
    read_soon(router)


def recent_misses(router):
    """{user: {"mac", "at", "user"}} — logins the router did not start in the last hour."""
    return cache.get(NOTE_KEY.format(router.pk)) or {}


# ───────────────────────────── the router's queues
def stuck_names(router):
    return set((cache.get(STUCK_KEY.format(router.pk)) or {}).get("names") or [])


def is_stuck(router, user):
    """A speed queue of this login's name is stuck on the router (its first session's, or a later one's: NAME-2)."""
    u = _k(user)
    if not u:
        return False
    for n in stuck_names(router):
        if n == u or re.fullmatch(re.escape(u) + r"-\d+", n):
            return True
    return False


def from_rows(queues, active):
    """Stuck hotspot queues: dynamic, named <hotspot-NAME>, aimed at an address no session has."""
    live = {(a.get("address") or "").strip() for a in active}
    out = []
    for q in queues:
        if str(q.get("dynamic", "")).lower() not in ("true", "yes"):
            continue
        m = QUEUE_NAME.match((q.get("name") or "").strip())
        if not m:
            continue
        target = (q.get("target") or "").split(",")[0].split("/")[0].strip()
        if target and target not in live:
            out.append({"name": m.group(1).lower(), "target": target, "queue": q.get("name")})
    return out


def read(router, conn=None):
    """Read the router's hotspot queues and sessions → {"at", "names", "queues", "sessions", "stuck": [...]}."""
    from . import routeros
    fields = {"/queue/simple": "name,target,dynamic", "/ip/hotspot/active": "user,address"}

    def go(c):
        m = routeros.read_menus(c, ("/queue/simple", "/ip/hotspot/active"), fields=fields)
        stuck = from_rows(m.get("/queue/simple") or [], m.get("/ip/hotspot/active") or [])
        d = {"at": int(time.time()), "names": sorted({s["name"] for s in stuck}), "stuck": stuck[:200],
             "queues": sum(1 for q in m.get("/queue/simple") or [] if QUEUE_NAME.match(q.get("name") or "")),
             "sessions": len(m.get("/ip/hotspot/active") or [])}
        cache.set(STUCK_KEY.format(router.pk), d, STUCK_TTL)
        return d

    if conn is not None:
        return go(conn)
    with routeros.api(router, timeout=15) as c:
        return go(c)


def last(router):
    return cache.get(STUCK_KEY.format(router.pk))


def read_soon(router):
    """Read the router's queues in the background (once a minute at most): the next try of a stuck name gets in."""
    if not cache.add(READ_KEY.format(router.pk), 1, READ_GAP):
        return

    def run():
        from django.db import close_old_connections
        try:
            read(router)
        except Exception as e:                      # noqa: BLE001 — a router out of reach: the misses still count
            log.info("stuck queues: could not read %s: %s", router.name, e)
        finally:
            close_old_connections()
    threading.Thread(target=run, daemon=True).start()


def forget(router):
    """The router restarted (or was restarted to clear them): its stuck queues and misses are history."""
    cache.delete_many([STUCK_KEY.format(router.pk), NOTE_KEY.format(router.pk)])


def without_speed_limit(router, user, mac):
    """→ the reason this login is let in without a speed limit, or "" (it gets its plan's speed)."""
    if is_stuck(router, user):
        return "its speed queue is stuck on the router"
    if missed(router, user, mac):
        return "the router did not start its last session"
    return ""
