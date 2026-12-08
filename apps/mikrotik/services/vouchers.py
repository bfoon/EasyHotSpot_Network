"""Where a MikroTik's vouchers live and who says yes at login — chosen per router.

  box          The box decides every login (RADIUS).  Codes live only on the box.
               + backup: a disabled copy of each code waits on the router; a Netwatch on the router turns
                 the copies on when the box stops answering and off again when it is back.
  router       The router decides (codes copied to /ip hotspot user, checked locally, so logins are instant
               and never wait on the LAN); usage still reports to the box over RADIUS accounting, so sales,
               time and data are recorded live and the box can still log people out.
  router_only  The router decides and RADIUS isn't used at all — for routers the box only reaches now and
               then.  The box reads who is online over the API every minute and records it the same way.

The box always keeps the master copy: it makes the codes, prints them, and sends each router only the
differences (new codes, used-up or disabled ones taken away, limits kept to what is really left).
Copies are marked with the comment "EHS:<id>", so codes you made on the router yourself are never touched.
"""
import logging
import re
import uuid

from django.db.models import Q
from django.utils import timezone

from apps.hotspot.models import Session, Voucher

from .routeros import TAG, RouterError, api

log = logging.getLogger("ehs.mikrotik")
MARK = "EHS:"
NETWATCH = f"{TAG} voucher backup"
MODES = [
    ("box", "The box decides", "Every login asks the box. Codes are kept only on the box."),
    ("router", "The router decides, the box records",
     "Codes are copied to the router and checked there — instant logins, and they keep working if the box "
     "is busy or the LAN hiccups. Usage still reaches the box every minute."),
    ("router_only", "The router on its own",
     "Codes copied to the router, no RADIUS at all. The box reads usage over the API every minute. For a "
     "router the box only reaches now and then."),
]
DEFAULTS = {"validate": "box", "backup": False, "plans": [], "scope": "all", "password": "code", "max": 2000}


def options(mt):
    return {**DEFAULTS, **(mt.vouchers or {})}


def copies_wanted(mt):
    o = options(mt)
    return o["validate"] in ("router", "router_only") or (o["validate"] == "box" and o["backup"])


# ------------------------------------------------------------------ RouterOS time / counters
_T = re.compile(r"(\d+)([wdhms])")


def secs(v):
    """RouterOS durations: 1w2d3h4m5s · 1d02:03:04 · 00:05:00 · 3600 → seconds."""
    v = (v or "").strip()
    if not v:
        return 0
    if v.isdigit():
        return int(v)
    total, rest = 0, v
    m = re.search(r"(\d+):(\d+):(\d+)$", v)
    if m:
        total += int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
        rest = v[:m.start()]
    unit = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}
    for n, u in _T.findall(rest):
        total += int(n) * unit[u]
    return total


def _n(v):
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


# ------------------------------------------------------------------ what should be on the router
def rate(plan):
    up, down = int(plan.up_kbps or 0), int(plan.down_kbps or 0)
    if not (up or down):
        return ""
    r = f"{up}k/{down}k"
    bu, bd = int(plan.burst_up_kbps or 0), int(plan.burst_down_kbps or 0)
    if bu or bd:
        r += f" {bu or up}k/{bd or down}k {up * 3 // 4}k/{down * 3 // 4}k 16s/16s"
    return r


OUR_PROFILE = re.compile(r"^ehs-[a-z0-9-]{1,20}-[0-9a-f]{4}$")


def profile_name(plan):
    slug = re.sub(r"[^A-Za-z0-9]+", "-", plan.name).strip("-").lower()[:20] or "plan"
    return f"ehs-{slug}-{plan.pk.hex[:4]}"


def candidates(mt):
    """Codes that belong on this router, in-use ones first, then the newest unused, up to the limit."""
    o = options(mt)
    q = Voucher.objects.select_related("plan", "batch").filter(status__in=("unused", "active"))
    if o["plans"]:
        q = q.filter(plan_id__in=o["plans"])
    if o["scope"] == "own":
        q = q.filter(batch__router=mt)
    else:                                  # never copy codes made for another router
        q = q.filter(Q(batch__isnull=True) | Q(batch__router__isnull=True) | Q(batch__router=mt))
    cap = max(1, min(int(o["max"] or 2000), 20000))
    out = [v for v in q.filter(status="active").order_by("-first_used_at")[:cap] if v.is_usable()]
    if len(out) < cap:
        out += [v for v in q.filter(status="unused").order_by("-created")[:cap - len(out)] if v.is_usable()]
    return out


def remaining(v):
    """(seconds, bytes) the code has left — None means no limit.  A calendar plan that hasn't started
    yet is copied with its length as online time: the box ends it on the calendar once it knows."""
    s = v.seconds_left()
    if s is None and v.plan.plan_type == "validity" and v.plan.minutes and v.limit_uptime is None:
        s = v.plan.minutes * 60
    return s, v.bytes_left()


def desired(mt, v, row=None):
    """The /ip hotspot user properties for a code.  Limits are set on top of what the router has already
    counted for this user, so the router and the box agree on what is left."""
    o = options(mt)
    s_left, b_left = remaining(v)
    used_s = secs((row or {}).get("uptime"))
    used_b = _n((row or {}).get("bytes-in")) + _n((row or {}).get("bytes-out"))
    pw = v.password if (v.password and v.password != v.code) else (v.code if o["password"] == "code" else "")
    return {
        "name": v.code, "password": pw, "profile": profile_name(v.plan),
        "limit-uptime": f"{used_s + s_left}s" if s_left is not None else "0s",
        "limit-bytes-total": str(used_b + b_left) if b_left is not None else "0",
        "mac-address": v.locked_mac.upper() if v.locked_mac else "00:00:00:00:00:00",
        "disabled": "yes" if o["validate"] == "box" else "no",
        "comment": f"{MARK}{v.pk.hex} {v.plan.name}"[:120],
    }


def _differs(want, row):
    for k, val in want.items():
        have = row.get(k, "")
        if k == "limit-uptime":
            if abs(secs(have) - secs(val)) > 90:
                return True
        elif k == "limit-bytes-total":
            if abs(_n(have) - _n(val)) > 1024 * 1024:
                return True
        elif k == "disabled":
            if (have in ("true", "yes")) != (val == "yes"):
                return True
        elif k == "mac-address":
            if (have or "00:00:00:00:00:00").upper() != val:
                return True
        elif k == "password":
            if "password" in row and have != val:          # RouterOS 7 hides passwords from the API
                return True
        elif str(have) != str(val):
            return True
    return False


# ------------------------------------------------------------------ sending
def sync(mt):
    """Make the router's copies match the box.  Returns a summary dict (also kept on the router record)."""
    o = options(mt)
    want = candidates(mt) if copies_wanted(mt) else []
    res = {"added": 0, "updated": 0, "removed": 0, "kicked": 0, "conflicts": [], "copies": 0,
           "at": timezone.now().isoformat(), "mode": o["validate"]}
    with api(mt, timeout=60) as c:
        users = c.get_resource("/ip/hotspot/user")
        rows = users.get()
        ours = {}
        by_name = {}
        for r in rows:
            by_name[r.get("name")] = r
            com = r.get("comment") or ""
            if com.startswith(MARK):
                ours[com[len(MARK):len(MARK) + 32]] = r
        # profiles for the plans in use
        profs = c.get_resource("/ip/hotspot/user/profile")
        have_p = {p.get("name"): p for p in profs.get()}
        need = {}
        for v in want:
            need[profile_name(v.plan)] = v.plan
        for name, plan in need.items():
            # user profiles take no comment on RouterOS: ours are known by their name (ehs-<plan>-<id>)
            args = {"name": name, "rate-limit": rate(plan), "shared-users": str(max(1, plan.max_devices))}
            if name in have_p:
                p = have_p[name]
                if p.get("rate-limit", "") != args["rate-limit"] or p.get("shared-users") != args["shared-users"]:
                    profs.set(id=p["id"], **{k: v for k, v in args.items() if k != "name"})
            else:
                profs.add(**args)
        # users
        keep = set()
        for v in want:
            key = v.pk.hex
            keep.add(key)
            row = ours.get(key)
            if row is None:
                other = by_name.get(v.code)
                if other is not None:                       # the router already has this name, not from us
                    res["conflicts"].append(v.code)
                    continue
                users.add(**desired(mt, v))
                res["added"] += 1
            else:
                w = desired(mt, v, row)
                if _differs(w, row):
                    users.set(id=row["id"], **{k: val for k, val in w.items() if k != "name"})
                    res["updated"] += 1
        gone = [r for k, r in ours.items() if k not in keep]
        if gone:
            active = c.get_resource("/ip/hotspot/active")
            names = {r.get("name") for r in gone}
            for a in active.get():
                if a.get("user") in names:                  # used up / disabled / expired on the box: out now
                    active.remove(id=a["id"])
                    res["kicked"] += 1
            for r in gone:
                users.remove(id=r["id"])
                res["removed"] += 1
        left = {r.get("profile") for r in users.get()}
        for name, p in have_p.items():
            if OUR_PROFILE.match(name or "") and name not in need and name not in left:
                profs.remove(id=p["id"])
        res["copies"] = len(keep) - len(res["conflicts"])
        _netwatch(c, mt, o)
    res["conflicts"] = res["conflicts"][:50]
    mt.setup = {**(mt.setup or {}), "vouchers_sync": res}
    mt.save(update_fields=["setup", "updated"])
    return res


def _netwatch(c, mt, o):
    """Box mode with backup: the router switches its copies on when the box stops answering."""
    nw = c.get_resource("/tool/netwatch")
    mine = [r for r in nw.get() if (r.get("comment") or "") == NETWATCH]
    if not (o["validate"] == "box" and o["backup"]):
        for r in mine:
            nw.remove(id=r["id"])
        return
    on = ':foreach u in=[/ip hotspot user find where comment~"^EHS:"] do={/ip hotspot user enable $u}'
    off = ':foreach u in=[/ip hotspot user find where comment~"^EHS:"] do={/ip hotspot user disable $u}'
    args = {"host": mt.box_address or "", "interval": "30s", "down-script": on, "up-script": off, "comment": NETWATCH}
    if not args["host"]:
        raise RouterError("Connect the router first, so it knows the box's address.")
    if mine:
        nw.set(id=mine[0]["id"], **{k: v for k, v in args.items() if k != "comment"})
        for r in mine[1:]:
            nw.remove(id=r["id"])
    else:
        nw.add(**args)


def remove_all(mt):
    """Take every copy, the plan profiles and the backup Netwatch off the router."""
    mt.vouchers = {**options(mt), "validate": "box", "backup": False}
    return sync(mt)


# ------------------------------------------------------------------ reading usage (router on its own)
def read_active(mt):
    """Logins the router approved by itself (copied codes, users made on the router, logins while the box
    was unreachable) — RouterOS sends RADIUS accounting only for logins RADIUS approved, so these are read
    over the API every minute and recorded like accounting (sessions, usage, sales)."""
    from . import brain
    found, ended, kicked = 0, 0, 0
    with api(mt, timeout=15) as c:
        active = c.get_resource("/ip/hotspot/active")
        rows = active.get()
        seen = set()
        for r in rows:
            user, mac, ip = r.get("user") or "", brain.norm_mac(r.get("mac-address")), r.get("address") or ""
            if not user or r.get("radius") == "true":     # RADIUS-approved: accounting records it
                continue
            if Session.objects.filter(nas=mt, status="active", mac=mac).exclude(nas_session_id__startswith="api:").exists():
                continue                                     # RADIUS accounting already records this one
            base = f"api:{r.get('id')}:{user}:{mac}"[:60]
            s = Session.objects.filter(nas=mt, status="active", nas_session_id__startswith=base).first()
            sid = s.nas_session_id if s else f"{base}:{uuid.uuid4().hex[:6]}"
            seen.add(sid)
            ours = brain._find_voucher(user) is not None      # an EasyHotSpot code (members always use RADIUS)
            sess, reason = brain.account(mt, "interim", sid, user, mac, ip, _n(r.get("bytes-in")),
                                         _n(r.get("bytes-out")), secs(r.get("uptime")), attribute=ours)
            found += 1
            if reason in ("time finished", "data finished"):
                active.remove(id=r["id"])
                kicked += 1
        for s in Session.objects.filter(nas=mt, status="active", nas_session_id__startswith="api:"):
            if s.nas_session_id not in seen:
                brain.account(mt, "stop", s.nas_session_id, "", s.mac, "", s.raw_up, s.raw_down, s.seconds,
                              "logged out")
                ended += 1
    return {"online": found, "ended": ended, "kicked": kicked}


# ------------------------------------------------------------------ a picture of the router's copies
def status(mt):
    o = options(mt)
    last = (mt.setup or {}).get("vouchers_sync") or {}
    return {"o": o, "last": last, "wanted": copies_wanted(mt)}
