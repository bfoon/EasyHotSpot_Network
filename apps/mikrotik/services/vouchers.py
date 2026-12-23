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
DEFAULTS = {"validate": "box", "backup": False, "plans": [], "scope": "all", "password": "auto", "max": 2000}
BACKUP_SCRIPT = "ehs-backup-"
BACKUP_CHUNK = 60                                   # codes per router script (keeps each script small)


def options(mt):
    o = {**DEFAULTS, **(mt.vouchers or {})}
    if o["password"] == "code":                     # the first version's default: now automatic
        o["password"] = "auto"
    return o


def copies_wanted(mt):
    """Codes live on the router as users (the router decides)."""
    return options(mt)["validate"] in ("router", "router_only")


def backup_wanted(mt):
    o = options(mt)
    return o["validate"] == "box" and o["backup"]


def needs_sync(mt):
    """Copies or backup scripts wanted — or some left on the router from before that must go."""
    last = (mt.setup or {}).get("vouchers_sync") or {}
    return copies_wanted(mt) or backup_wanted(mt) or bool(last.get("copies") or last.get("scripts"))


def password_style(mt):
    """What the customer's login page sends with a voucher code: nothing (MikroTik's own page, EasyHotSpot's page 2)
    or the code itself (EasyHotSpot's pages 1 and 3 — 3 tries an empty password next when the router refuses)."""
    o = options(mt)
    if o["password"] in ("blank", "same"):
        return o["password"]
    from .portal import password_style as page_style
    style = page_style(mt)               # the page the box put on the router: TapTap's pages send the code twice
    if style in ("blank", "same"):
        return style
    setup = mt.setup or {}
    if mt.login_page and setup.get("login_page_v", 1) != 2:     # EasyHotSpot's page 1 and 3 send the code first
        return "same"
    return "blank"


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
    q = Voucher.objects.select_related("plan", "batch").filter(status__in=("unused", "active"),
                                                                removed_at__isnull=True)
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
    pw = v.password if (v.password and v.password != v.code) else (v.code if password_style(mt) == "same" else "")
    return {
        "name": v.code, "password": pw, "profile": profile_name(v.plan),
        "limit-uptime": f"{used_s + s_left}s" if s_left is not None else "0s",
        "limit-bytes-total": str(used_b + b_left) if b_left is not None else "0",
        "mac-address": v.locked_mac.upper() if v.locked_mac else "00:00:00:00:00:00",
        "disabled": "no",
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
class SyncBusy(RouterError):
    """Another save to this router is running (the 2-minute check skips its turn; a person waits for it)."""


def sync(mt, wait=90):
    """One save at a time per router (TapTap K, 19 Dec 2026: "Save & send" pressed while the 2-minute check was
    writing the backup scripts — one removed what the other was about to remove, then both added ehs-backup-016).
    The second waits for the first, then makes the router match again with what is there by then."""
    import time

    from django.core.cache import cache
    key = f"ehs:mt:vsync:{mt.pk}"
    end = time.monotonic() + wait
    while not cache.add(key, 1, 300):
        if time.monotonic() > end:
            raise SyncBusy(f"{mt.name}: another save to this router is still running — try again in a minute.")
        time.sleep(1)
    try:
        return _sync(mt)
    finally:
        cache.delete(key)


def _sync(mt):
    """Make the router match the box.  Returns a summary dict (also kept on the router record).

    router / router_only: codes as /ip hotspot user, checked by the router.
    box + backup: nothing in /ip hotspot user while the box answers (a user that exists on the router is
    checked there and RADIUS is never asked — even a disabled one).  The codes wait in small router
    scripts; Netwatch runs them when the box stops answering and removes the copies when it is back."""
    o = options(mt)
    want = candidates(mt) if copies_wanted(mt) else []
    spare = candidates(mt) if backup_wanted(mt) else []
    style = password_style(mt)
    setup = dict(mt.setup or {})
    repassword = setup.get("vouchers_pw") not in (None, style)    # RouterOS 7 hides passwords: push them all
    res = {"added": 0, "updated": 0, "removed": 0, "kicked": 0, "conflicts": [], "copies": 0, "backup": len(spare),
           "at": timezone.now().isoformat(), "mode": o["validate"], "password": style}
    from .routeros import patient
    with api(mt, timeout=60) as c, patient(c, 180):        # a router with thousands of users: wait for the list
        users = c.get_resource("/ip/hotspot/user")
        rows = users.get()
        ours = {}
        by_name = {}
        for r in rows:
            by_name[r.get("name")] = r
            com = r.get("comment") or ""
            if com.startswith(MARK):
                ours[com[len(MARK):len(MARK) + 32]] = r
        # profiles for the plans in use (copies and backup scripts both name them)
        profs = c.get_resource("/ip/hotspot/user/profile")
        have_p = {p.get("name"): p for p in profs.get()}
        need = {profile_name(v.plan): v.plan for v in want + spare}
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
                if repassword or _differs(w, row):
                    if _already_gone(users.set, id=row["id"], **{k: val for k, val in w.items() if k != "name"}):
                        res["updated"] += 1
                    else:                                   # gone meanwhile: the next sync adds it again
                        keep.discard(key)
        gone = [r for k, r in ours.items() if k not in keep]
        if gone:
            active = c.get_resource("/ip/hotspot/active")
            still = {v.code for v in Voucher.objects.filter(
                pk__in=[uuid.UUID(k) for k in ours if k not in keep and len(k) == 32]).select_related("plan")
                if v.is_usable()}
            spent = {r.get("name") for r in gone} - still    # used up / disabled / expired: out now
            for a in active.get():                          # (a mode change never throws anyone off)
                if a.get("user") in spent and _already_gone(active.remove, id=a["id"]):
                    res["kicked"] += 1
            from . import vguard
            for r in gone:
                vguard.gone(mt, r)                          # its last count is kept before it goes
                if _already_gone(users.remove, id=r["id"]):
                    res["removed"] += 1
        left = {r.get("profile") for r in users.get()}
        for name, p in have_p.items():
            if OUR_PROFILE.match(name or "") and name not in need and name not in left:
                profs.remove(id=p["id"])
        res["copies"] = len(keep) - len(res["conflicts"])
        res["scripts"] = _backup_scripts(c, mt, spare, setup)
        _netwatch(c, mt, o)
    res["conflicts"] = res["conflicts"][:50]
    setup.update({"vouchers_sync": res, "vouchers_pw": style})
    mt.setup = setup
    mt.save(update_fields=["setup", "updated"])
    return res


def _already_gone(call, **kw):
    """Remove something on the router; one that is not there any more (a script on the router removed it — Mikhmon's
    expiry does —, someone in WinBox, a run before this one) is what we wanted: not an error. → True if removed."""
    try:
        call(**kw)
        return True
    except Exception as e:                              # noqa: BLE001
        if "no such item" in str(e).lower():
            return False
        raise


def _q(v):
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$") + '"'


def backup_lines(mt, vs):
    out = []
    for v in vs:
        d = desired(mt, v)
        args = " ".join(f"{k}={_q(d[k])}" for k in ("name", "password", "profile", "limit-uptime",
                                                     "limit-bytes-total", "mac-address"))
        out.append(f':do {{ /ip hotspot user add {args} comment={_q(MARK + v.pk.hex)} }} on-error={{}}')
    return out


def _backup_scripts(c, mt, spare, setup):
    """Write the backup codes as router scripts — only when they changed."""
    import hashlib
    lines = backup_lines(mt, spare)
    chunks = [lines[i:i + BACKUP_CHUNK] for i in range(0, len(lines), BACKUP_CHUNK)]
    digest = hashlib.sha1("\n".join(lines).encode()).hexdigest() if lines else ""
    scripts = c.get_resource("/system/script")
    if getattr(c, "transport", "") == "ssh":            # only ours, looked up on the router (Mikhmon's thousands stay)
        mine = c.rows(f'/system script print as-value where name~"^{BACKUP_SCRIPT}"')
    else:
        mine = scripts.get()
    mine = [r for r in mine if (r.get("name") or "").startswith(BACKUP_SCRIPT)]
    if digest and digest == setup.get("vouchers_backup") and len(mine) == len(chunks):
        return len(chunks)
    for r in mine:
        _already_gone(scripts.remove, id=r["id"])       # gone already (another run, WinBox): what we wanted
    for i, ch in enumerate(chunks, 1):
        args = {"name": f"{BACKUP_SCRIPT}{i:03d}", "source": "\n".join(ch), "policy": "read,write,test"}
        _put_script(c, scripts, args)
    setup["vouchers_backup"] = digest
    return len(chunks)


def _put_script(c, scripts, args):
    """Add a script, or — when one of that name is there after all (a run alongside, a remove the router ignored) —
    overwrite it: same name, our source. Never "item with such name already exists"."""
    for extra in ({"dont-require-permissions": "yes"}, {}):  # older RouterOS: no such setting
        try:
            scripts.add(**args, **extra)
            return
        except Exception as e:                          # noqa: BLE001
            msg = str(e).lower()
            if "already exists" in msg:
                break
            if extra and ("unknown parameter" in msg or "dont-require" in msg):
                continue
            if not extra:
                raise
    rows = [r for r in scripts.get() if r.get("name") == args["name"]]
    if not rows:                                        # removed again in between: add it once more
        scripts.add(**args)
        return
    scripts.set(id=rows[0]["id"], **{k: v for k, v in args.items() if k != "name"})
    for r in rows[1:]:
        _already_gone(scripts.remove, id=r["id"])


def _netwatch(c, mt, o):
    """Box mode with backup: when the box stops answering the router loads its backup codes; when the box
    is back they are taken away again, so the box decides every login."""
    nw = c.get_resource("/tool/netwatch")
    mine = [r for r in nw.get() if (r.get("comment") or "") == NETWATCH]
    if not (o["validate"] == "box" and o["backup"]):
        for r in mine:
            nw.remove(id=r["id"])
        return
    on = (f':foreach s in=[/system script find where name~"^{BACKUP_SCRIPT}"] do={{/system script run $s}}; '
          ':log warning "EasyHotSpot box not answering: backup voucher codes switched on"')
    # before the copies go, the router notes what they were used for (the box reads and clears the note)
    off = (':local n ""; :foreach u in=[/ip hotspot user find where comment~"^EHS:"] do={'
           ':local t [/ip hotspot user get $u uptime]; :if ($t > 0s) do={'
           ':set n ($n . [:pick [/ip hotspot user get $u comment] 0 36] . ";" . $t . ";" . '
           '[/ip hotspot user get $u bytes-in] . ";" . [/ip hotspot user get $u bytes-out] . "\n")}}; '
           ':if ([:len $n] > 0) do={:if ([:len [/system script find where name="ehs-usage"]] = 0) do={'
           '/system script add name="ehs-usage" source=""}; :local o [/system script get [find where '
           'name="ehs-usage"] source]; :if ([:len $o] < 30000) do={/system script set [find where '
           'name="ehs-usage"] source=($o . $n)}}; '
           '/ip hotspot user remove [find where comment~"^EHS:"]; '
           ':log info "EasyHotSpot box is back: backup voucher codes removed"')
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
    """Take every copy, the backup scripts, the plan profiles and the backup Netwatch off the router."""
    mt.vouchers = {**options(mt), "validate": "box", "backup": False}
    return sync(mt)


# ------------------------------------------------------------------ reading usage (router on its own)
def read_active(mt):
    """Logins the router approved by itself (copied codes, users made on the router, logins while the box
    was unreachable) — RouterOS sends RADIUS accounting only for logins RADIUS approved, so these are read
    over the API every minute and recorded like accounting (sessions, usage, sales)."""
    from . import brain
    found, ended, kicked, strays = 0, 0, 0, []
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
            else:
                strays.append(r)
        moved = move_to_box(mt, c, active, strays)
        for s in Session.objects.filter(nas=mt, status="active", nas_session_id__startswith="api:"):
            if s.nas_session_id not in seen:
                brain.account(mt, "stop", s.nas_session_id, "", s.mac, "", s.raw_up, s.raw_down, s.seconds,
                              "logged out")
                ended += 1
    return {"online": found, "ended": ended, "kicked": kicked, "moved": moved}


MOVE_MAX = 20                       # sessions moved to the box in one minute (the rest the next minute)
MOVE_HOLD = 600                     # one device is moved at most once in this time
MOVED_KEY = "ehs:moved-to-box:{}:{}"


def _copy(u):
    """A switched-off copy of a code the box answers for: TapTap's standby copies ("… (twin)") or the box's own
    backup copies ("EHS:…")."""
    comment = (u.get("comment") or "").strip()
    off = str(u.get("disabled") or "").lower() in ("true", "yes")
    return off and (comment.endswith("(twin)") or comment.startswith(MARK))


def move_to_box(mt, c, active, rows):
    """Sessions the router let in by itself on a copy that is switched off now → logged in again, through the box.

    TapTap K, 23 Dec 2026: three customers showed "router" under "Checked by", for hours. TapTap K holds the box's
    codes as switched-off copies; they go on while the box doesn't answer (TapTap's switch, TapTap K's own watch
    script, the box's backup Netwatch) and off again a minute after it does. A phone that logged in during those
    minutes kept its router-made session — switching a user off doesn't end its session — so the box only read it
    every minute instead of answering for it: no speed from the box, no shared-device check, no kick.

    The session is ended and the phone logged in again at once, the same way the session keeper does it; its copy is
    off, so this time the router asks the box. Only codes the box knows and would let in, only where the router asks
    the box (RADIUS) and the keeper is on, at most once in 10 minutes per device."""
    if not rows:
        return 0
    keeper = (mt.setup or {}).get("keeper") or {}
    if mt.mode != "hotspot" or not keeper.get("on") or not keeper.get("radius"):
        return 0
    from django.core.cache import cache

    from . import brain
    from .radius import _event
    users = c.get_resource("/ip/hotspot/user")
    moved = 0
    for r in rows:
        if moved >= MOVE_MAX:
            break
        name, mac, ip = r.get("user") or "", brain.norm_mac(r.get("mac-address")), r.get("address") or ""
        if not name or not r.get("id") or not mac or not ip or cache.get(MOVED_KEY.format(mt.pk, mac)):
            continue
        try:
            mine = [u for u in users.get(name=name) if u.get("name") == name]
        except Exception as e:
            log.info("move to the box on %s: %s", mt.name, e)
            return moved
        if not mine or not _copy(mine[0]):
            continue
        try:
            v, m = brain.owner_for(name, mac)
        except Exception:
            continue
        owner = v or m
        if owner is None or not owner.is_usable():
            continue
        cache.set(MOVED_KEY.format(mt.pk, mac), 1, MOVE_HOLD)
        try:
            active.remove(id=r["id"])
        except Exception as e:
            log.info("move %s to the box on %s: %s", name, mt.name, e)
            continue
        pw = mine[0].get("password")
        if pw is None:
            pw = name
        detail = "moved to the box: the router had let it in on its switched-off copy"
        try:
            active.call("login", {"user": name, "password": pw, "mac-address": mac.upper(), "ip": ip})
        except Exception as e:
            detail += f" — logging it in again: {e}"[:80]
            log.info("move %s to the box on %s: login again: %s", name, mt.name, e)
        moved += 1
        _event(mt, "dm", name, mac, ip, True, detail[:200])
    if moved:
        log.info("%s: %d session(s) on switched-off copies moved to the box", mt.name, moved)
    return moved


# ------------------------------------------------------------------ a picture of the router's copies
def status(mt):
    o = options(mt)
    last = (mt.setup or {}).get("vouchers_sync") or {}
    return {"o": o, "last": last, "wanted": copies_wanted(mt)}
