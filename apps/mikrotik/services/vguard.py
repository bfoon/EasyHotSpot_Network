"""The voucher guard on the routers.

sweep(mt)      every 5 minutes, and at once the first time the box reaches a router (a new router, or one that
               was reset or restored from an old configuration):
               1. reads every /ip hotspot user and picks out the box's codes — by the "EHS:" comment, or by the
                  code itself (a configuration typed or copied by hand loses comments);
               2. keeps a ledger of what the router's own counters say (VoucherCounter): what a router counted
                  beyond what the box recorded for it is added to the code — a login shorter than a minute, use
                  while the box couldn't reach the router, the note a router leaves after a box outage;
               3. takes off every ended, disabled or deleted code, and logs its devices off — whatever put it there;
               4. in "the box decides" mode also takes off valid copies while the box answers (a user that exists
                  on the router is checked there, with fresh counters, and the box is never asked); in the router
                  modes it adopts unmarked copies with the limits that are really left.
evict(codes)   when a code ends (or is given again as new), it leaves every router within seconds.
gone(...)      the last look at a copy that is about to be removed.
"""
import contextlib
import logging
import re
import uuid

from django.db.models import Sum
from django.utils import timezone

from apps.hotspot.models import Session, Voucher, VoucherEvent
from apps.hotspot.services import guard

from ..models import VoucherCounter
from .routeros import api
from .vouchers import MARK, _already_gone, _n, copies_wanted, desired, options, secs

log = logging.getLogger("ehs.mikrotik")
NOTE = "ehs-usage"                    # the router's note of what backup copies used while the box was away
EVENTS_PER_SWEEP = 300
TOL_S, TOL_B = 120, 2 * 1024 * 1024   # accounting lags a little: smaller differences are not "missed"


MAC_NAME = re.compile(r"^(T-)?[0-9A-Fa-f]{2}([:-][0-9A-Fa-f]{2}){5}$")


def _small(name):
    """A user name a customer would type, with small letters in it (MAC logins don't count)."""
    name = name or ""
    return len(name) >= 4 and not MAC_NAME.match(name) and any(ch.islower() for ch in name)


def _key(row):
    com = row.get("comment") or ""
    if com.startswith(MARK):
        h = com[len(MARK):len(MARK) + 32]
        if re.fullmatch(r"[0-9a-f]{32}", h):
            return uuid.UUID(h)
    return None


def other_manager(c):
    """The name of another system that keeps the router's hotspot users ("TapTap Link"), or ""."""
    try:
        for r in c.get_resource("/system/scheduler").get():
            n = (r.get("name") or "").lower()
            if "taptap" in n and str(r.get("disabled", "false")).lower() not in ("true", "yes"):
                return "TapTap Link"
    except Exception:                                   # noqa: BLE001
        pass
    return ""


def _counts(row):
    return secs(row.get("uptime")), _n(row.get("bytes-in")) + _n(row.get("bytes-out"))


def acct(v, mt):
    """(seconds, bytes) the box itself recorded for this code on this router."""
    q = Session.objects.filter(voucher=v, nas=mt)
    if v.counted_from:
        q = q.filter(started_at__gte=v.counted_from)
    a = q.aggregate(s=Sum("seconds"), u=Sum("bytes_up"), d=Sum("bytes_down"))
    return int(a["s"] or 0), int(a["u"] or 0) + int(a["d"] or 0)


def _counter(v, mt, row=None, now=None, known=None):
    """The ledger row; a new one starts from what the router shows now (the box's records then as the base).
    Returns (counter, catch_up_seconds, catch_up_bytes) — catch-up only on a first look."""
    c = known.get(v.pk) if known is not None else VoucherCounter.objects.filter(voucher=v, router=mt).first()
    if c is not None:
        return c, 0, 0
    a_s, a_b = acct(v, mt)
    u, b = _counts(row) if row else (0, 0)
    c = VoucherCounter.objects.create(voucher=v, router=mt, uptime=u, nbytes=b, acct_base_uptime=a_s,
                                      acct_base_bytes=a_b, seen_at=now or timezone.now())
    if not row or (u == 0 and b == 0):
        return c, 0, 0
    # first look at a copy that has been used: the box may never have heard of that use (no accounting, the
    # router was elsewhere). What the router counted beyond all the box knows is certainly missed; for a copy
    # the box set up, the router's own remaining limit tells the same story.
    if _key(row):
        # a copy the box set up carries the limit the box gave it (counted + left at that sync): if the router
        # has less left than the box thinks, the difference was used there (an admin's added time or a reset
        # raised the limit too, so they don't look like use)
        lim_s, lim_b = secs(row.get("limit-uptime")), _n(row.get("limit-bytes-total"))
        left_s, left_b = v.seconds_left(), v.bytes_left()
        up_s = min(u, left_s - (lim_s - u)) if (lim_s and left_s is not None) else 0
        up_b = min(b, left_b - (lim_b - b)) if (lim_b and left_b is not None) else 0
    else:                                          # a copy from elsewhere: at least what it counted beyond all
        up_s, up_b = u - v.used_seconds, b - v.used_bytes
    return c, max(0, up_s), max(0, up_b)


def look(v, mt, row=None, online=False, gone_now=False, noted=None, now=None, known=None):
    """Read one copy into the ledger.  Returns (add_seconds, add_bytes) the code should be charged now."""
    now = now or timezone.now()
    c, add_s, add_b = _counter(v, mt, row if noted is None else None, now, known)
    if c.stale:
        return 0, 0
    changed = bool(add_s or add_b or gone_now or noted is not None)
    if add_s or add_b:            # a first look's catch-up: counted by that router, and now on the code
        c.counted_uptime += add_s
        c.counted_bytes += add_b
        c.raised_uptime += add_s
        c.raised_bytes += add_b
    if row is not None or noted is not None:
        u, b = noted if noted is not None else _counts(row)
        inc_s = u - c.uptime if u + 60 >= c.uptime else u           # smaller: a fresh copy, counting from zero
        inc_b = b - c.nbytes if b + 65536 >= c.nbytes else b
        c.counted_uptime += max(0, inc_s)
        c.counted_bytes += max(0, inc_b)
        new = (0, 0) if (gone_now or noted is not None) else (u, b)
        changed = changed or inc_s > 0 or inc_b > 0 or new != (c.uptime, c.nbytes)
        c.uptime, c.nbytes = new
        c.seen_at = now
    if online:                    # the box's records catch up when the user logs off: compare then
        if changed:
            c.waiting = True
            c.save()
        return add_s, add_b
    if not (changed or c.waiting):              # nothing new on the router: nothing to compare (keeps sweeps cheap)
        return 0, 0
    c.waiting = False
    a_s, a_b = acct(v, mt)
    miss_s = c.counted_uptime - max(0, a_s - c.acct_base_uptime) - c.raised_uptime
    miss_b = c.counted_bytes - max(0, a_b - c.acct_base_bytes) - c.raised_bytes
    miss_s = miss_s if miss_s > TOL_S else 0
    miss_b = miss_b if miss_b > TOL_B else 0
    c.raised_uptime += miss_s
    c.raised_bytes += miss_b
    c.save()
    return add_s + miss_s, add_b + miss_b


def charge(v, mt, add_s, add_b, used_there=0, how="", now=None):
    """Put what a router counted on the code (usage only grows); start it if it was used there."""
    now = now or timezone.now()
    v = Voucher.objects.select_related("plan").get(pk=v.pk)
    counts_time = v.online_style or v.plan.plan_type == "uptime"
    bits = []
    if counts_time and add_s > 0:
        v.used_seconds += add_s
        bits.append(guard._human(add_s))
    if add_b > 0:
        v.used_bytes += add_b
        bits.append(f"{add_b / 1048576:.0f} MB")
    started = False
    if v.status == "unused" and not v.first_used_at and (used_there or add_s or add_b):
        v.start(now - timezone.timedelta(seconds=max(used_there, add_s)))
        started = True
    if not (bits or started):
        return None
    if v.status in ("unused", "active") and not v.is_usable_ignoring_status(now):
        v.status = v._ended_status()
    with guard.acting(f"router {mt.name}"):
        v.save()
    text = (f"{mt.name} counted {' and '.join(bits) if bits else 'a login'} the box hadn't recorded"
            + (f" ({how})" if how else "") + (" — it was used there, so its time started" if started else "") + ".")
    guard.record(v, "usage_found", text, by="voucher guard", router=mt.name,
                 detail={"used_seconds": v.used_seconds, "used_bytes": v.used_bytes, "added_seconds": add_s,
                         "added_bytes": add_b, "status": v.status})
    return text


def gone(mt, row, v=None):
    """The last look at a copy that is about to be removed (its counters go with it)."""
    with contextlib.suppress(Exception):
        v = v or (Voucher.objects.filter(pk=_key(row)).first() if _key(row) else None) \
            or Voucher.objects.filter(code=row.get("name") or "").first()
        if v is None:
            return
        add_s, add_b = look(v, mt, row, gone_now=True)
        u, _ = _counts(row)
        if add_s or add_b or (v.status == "unused" and u):
            charge(v, mt, add_s, add_b, used_there=u, how="its last count before it was removed")


def _reset_stale(c, v, mt):
    a_s, a_b = acct(v, mt)
    VoucherCounter.objects.filter(pk=c.pk).update(
        stale=False, waiting=False, uptime=0, nbytes=0, counted_uptime=0, counted_bytes=0, raised_uptime=0, raised_bytes=0,
        acct_base_uptime=a_s, acct_base_bytes=a_b, seen_at=timezone.now())


def _note(c):
    """Read and clear the note a router writes as the box comes back (backup mode): what backup copies used."""
    out = []
    try:
        scripts = c.get_resource("/system/script")
        rows = [r for r in scripts.get(name=NOTE) if r.get("name") == NOTE]
    except Exception:
        return out
    for r in rows:
        for line in (r.get("source") or "").splitlines():
            parts = line.strip().split(";")
            if len(parts) < 4 or not parts[0].startswith(MARK):
                continue
            h = parts[0][len(MARK):len(MARK) + 32]
            if re.fullmatch(r"[0-9a-f]{32}", h):
                out.append((uuid.UUID(h), secs(parts[1]), _n(parts[2]) + _n(parts[3])))
        if r.get("source"):
            scripts.set(id=r["id"], source="")
    return out


def _box_answers(c, mt):
    """In box mode with backup: does the router see the box (Netwatch up)?  Unknown counts as yes."""
    from .vouchers import NETWATCH
    with contextlib.suppress(Exception):
        for r in c.get_resource("/tool/netwatch").get():
            if (r.get("comment") or "") == NETWATCH:
                return r.get("status") != "down"
    return True


def sweep(mt, now=None):
    now = now or timezone.now()
    first = not (mt.setup or {}).get("voucher_guard")
    rep = {"at": now.isoformat(), "first": first, "users": 0, "ours": 0, "found": 0, "removed": 0, "kicked": 0,
           "adopted": 0, "ended_removed": 0, "copies_removed": 0, "noted": 0}
    events = 0
    o = options(mt)
    with api(mt, timeout=60) as c:
        users = c.get_resource("/ip/hotspot/user")
        rows = users.get()
        rep["users"] = len(rows)
        # codes with small letters on the router (TapTap's code format allows them): the login page then lets the
        # keyboard type as it likes, since the router checks its users' names exactly (services/portal.capitals_only)
        rep["small_letters"] = sum(1 for r in rows if _small(r.get("name")))
        active = c.get_resource("/ip/hotspot/active")
        online = {a.get("user") for a in active.get() if a.get("user")}
        # a router whose users another system keeps (TapTap Link's scheduler re-adds them every few minutes): its
        # unmarked users are that system's, even when one has the name of a code the box knows (a member the box
        # once took over). Taking them off logged everyone out every 5 minutes as TapTap put them back
        # (TapTap K, 18 Dec 2026) — only the box's own marked copies are looked after there.
        foreign = other_manager(c)
        rep["other_manager"] = foreign
        names = set() if foreign else {r.get("name") for r in rows if r.get("name") and len(r.get("name")) >= 4}
        marked = {k for r in rows if (k := _key(r))}
        vs = {v.pk: v for v in Voucher.objects.select_related("plan").filter(pk__in=list(marked))}
        by_code = {v.code: v for v in Voucher.objects.select_related("plan").filter(code__in=names)}
        tombs = set(VoucherEvent.objects.filter(code__in=names, kind="deleted").values_list("code", flat=True)) - set(by_code)
        known = {x.voucher_id: x for x in VoucherCounter.objects.filter(router=mt)}
        stale = {k: x for k, x in known.items() if x.stale}
        box_open = set(Session.objects.filter(nas=mt, status="active", voucher__isnull=False)
                       .values_list("voucher_id", flat=True))
        mine = []                                      # (row, voucher or None for a deleted code)
        for r in rows:
            v = vs.get(_key(r)) or by_code.get(r.get("name"))
            if v is None:
                if r.get("name") in tombs:
                    mine.append((r, None))
                continue
            mine.append((r, v))
            if v.pk in stale:
                continue
            is_on = r.get("name") in online or v.pk in box_open
            add_s, add_b = look(v, mt, r, online=is_on, now=now, known=known)
            u, _ = _counts(r)
            if add_s or add_b or (v.status == "unused" and not v.first_used_at and u > 0):
                if charge(v, mt, add_s, add_b, used_there=u, how="first look" if first else "", now=now):
                    rep["found"] += 1
        for pk, u, b in _note(c):
            v = vs.get(pk) or Voucher.objects.filter(pk=pk).first()
            if v and pk not in stale:
                add_s, add_b = look(v, mt, noted=(u, b), now=now)
                if charge(v, mt, add_s, add_b, used_there=u, how="used while the box was away", now=now):
                    rep["found"] += 1
                rep["noted"] += 1
        rep["ours"] = len(mine)
        fresh = {v.pk: v for v in Voucher.objects.select_related("plan").filter(pk__in=[v.pk for _, v in mine if v])}
        keep = copies_wanted(mt) or (o["validate"] == "box" and o["backup"] and not _box_answers(c, mt))
        out = []                                       # (row, voucher, kind, why)
        for r, v in mine:
            v = fresh.get(v.pk) if v else None
            if v is None:
                out.append((r, None, "ended", "a deleted code that had been used"))
            elif v.pk in stale:
                out.append((r, v, "old", "the old copy of a code given again as new"))
            elif v.is_ended or v.removed_at or v.status == "disabled" or not v.is_usable(now):
                text = ((f"ended {timezone.localtime(v.ended_at):%d %b %H:%M}"
                         + (f" ({v.ended_reason})" if v.ended_reason else "")) if v.ended_at
                        else ("removed by TapTap" if v.removed_at else v.get_status_display().lower()))
                out.append((r, v, "ended", text))
            elif not keep:
                out.append((r, v, "copy", "a valid copy, but a copy here skips the box (it decides every login "
                                          "in this mode)"))
            elif _key(r) is None and copies_wanted(mt):   # ours by its code, not marked: adopt it with what is left
                users.set(id=r["id"], **{k: val for k, val in desired(mt, v, r).items() if k != "name"})
                rep["adopted"] += 1
        if out:
            kick = {r.get("name") for r, _, kind, _ in out if kind != "copy"}   # a valid copy's user stays on
            for a in active.get():
                if a.get("user") in kick and _already_gone(active.remove, id=a["id"]):
                    rep["kicked"] += 1
            for r, v, kind, text in out:
                if v is not None and kind != "old":
                    gone(mt, r, v)
                _already_gone(users.remove, id=r["id"])
                rep["removed"] += 1
                rep["ended_removed" if kind == "ended" else "copies_removed"] += 1
                if events < EVENTS_PER_SWEEP and (kind == "ended" or (kind == "copy" and first)):
                    guard.record(v or r.get("name"), "removed_copy",
                                 f"Found on {mt.name}{' (first look)' if first else ''} and taken off: {text}.",
                                 by="voucher guard", router=mt.name,
                                 detail={"uptime": r.get("uptime"), "marked": _key(r) is not None})
                    events += 1
        for vid, x in stale.items():
            v = Voucher.objects.filter(pk=vid).first()
            if v:
                _reset_stale(x, v, mt)
    setup = dict(mt.setup or {})
    before = setup.get("voucher_guard") or {}
    rep["first_look"] = before.get("first_look") or (
        {k: rep[k] for k in ("at", "users", "ours", "ended_removed", "copies_removed", "adopted", "found")}
        if first else None)
    setup["voucher_guard"] = rep
    mt.setup = setup
    type(mt).objects.filter(pk=mt.pk).update(setup=setup)
    if first and (rep["ended_removed"] or rep["found"]):
        log.warning("voucher guard: %s arrived with %d ended code(s) — removed; usage found for %d",
                    mt.name, rep["ended_removed"], rep["found"])
    return rep


def evict(codes):
    """Take these codes off every router now, and log their devices off — unless the code is valid again and
    that router keeps copies (the next sync sets its new limits)."""
    from ..models import MikroTik
    codes = {c for c in codes if c}
    out = {}
    if not codes:
        return out
    vs = {v.code: v for v in Voucher.objects.select_related("plan").filter(code__in=codes)}
    for mt in MikroTik.objects.filter(enabled=True, mode="hotspot", status="online"):
        try:
            stale = {x.voucher_id: x for x in VoucherCounter.objects.filter(router=mt, stale=True,
                                                                            voucher__code__in=codes)}
            with api(mt, timeout=20) as c:
                users = c.get_resource("/ip/hotspot/user")
                rows = []
                for r in users.get():
                    v = vs.get(r.get("name"))
                    if r.get("name") not in codes:
                        continue
                    if v and v.pk not in stale and v.is_usable() and copies_wanted(mt):
                        continue
                    rows.append((r, v))
                if not rows:
                    for vid, x in stale.items():
                        _reset_stale(x, x.voucher, mt)
                    continue
                active = c.get_resource("/ip/hotspot/active")
                names = {r.get("name") for r, _ in rows}
                kicked = 0
                for a in active.get():
                    if a.get("user") in names and _already_gone(active.remove, id=a["id"]):
                        kicked += 1
                for r, v in rows:
                    if v and v.pk not in stale:
                        gone(mt, r, v)
                    _already_gone(users.remove, id=r["id"])
                for vid, x in stale.items():
                    _reset_stale(x, x.voucher, mt)
                out[mt.name] = {"removed": len(rows), "kicked": kicked}
        except Exception as e:
            out[mt.name] = str(e)[:200]
    return out


def _when(iso):
    from django.utils.dateparse import parse_datetime
    with contextlib.suppress(Exception):
        return parse_datetime(iso) if iso else None
    return None


def summary():
    """For the guard page: what each router showed at its first look and its last sweep."""
    from ..models import MikroTik
    out = []
    for mt in MikroTik.objects.filter(mode="hotspot").order_by("name"):
        g = (mt.setup or {}).get("voucher_guard") or {}
        first = g.get("first_look") or None
        out.append({"router": mt, "last": g, "first": first, "ledger": mt.voucher_counters.count(),
                    "at": _when(g.get("at")), "first_at": _when((first or {}).get("at")),
                    "error": ((mt.setup or {}).get("voucher_guard_error") or {}).get("error")})
    return out
