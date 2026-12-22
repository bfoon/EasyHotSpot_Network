"""The voucher guard: once a code has ended it stays ended — on the box and on every router — until an admin
decides otherwise.

  * The ratchet (Voucher.save) keeps usage from going down and an ended code from turning unused or active
    again, whoever saves it: a router sync, TapTap, an old screen.
  * Routers can't bring codes back either: the box reads each router's copies and their counters, folds any
    usage it hadn't heard about into the code, and takes ended codes off the router at once — also when a new
    router arrives with an old configuration (mikrotik/services/vguard.py).
  * Only an admin's decision brings a code back: add time, add data, extend the calendar, or give it again as
    new. Each is logged. Requests from elsewhere (TapTap's "reset counters") wait for an admin.
"""
import contextlib
import datetime
import logging
import threading

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

log = logging.getLogger("ehs.hotspot")
_who = threading.local()


@contextlib.contextmanager
def acting(name):
    """Who is changing vouchers right now (TapTap, a router sync …) — for the log."""
    before = getattr(_who, "name", None)
    _who.name = name
    try:
        yield
    finally:
        _who.name = before


def actor(default="the box"):
    return getattr(_who, "name", None) or default


def record(v, kind, text="", by=None, router="", detail=None, pending=False):
    from ..models import Voucher, VoucherEvent
    is_v = isinstance(v, Voucher)
    return VoucherEvent.objects.create(voucher=v if is_v and v.pk else None, code=v.code if is_v else str(v)[:32],
                                       kind=kind, by=(by or actor())[:60], router=router[:80], text=text[:300],
                                       detail=detail or {}, pending=pending)


def after_save(v):
    """Called by Voucher.save: log what the ratchet did, and take ended codes off the routers."""
    if getattr(v, "_guard_ended", False):
        v._guard_ended = False
        record(v, "ended", f"Ended: {v.ended_reason}.", detail={"used_seconds": v.used_seconds, "used_bytes": v.used_bytes})
        evict_soon([v.code])
    blocked = getattr(v, "_guard_blocked", None)
    if blocked:
        v._guard_blocked = None
        record(v, "blocked", "Kept ended — " + "; ".join(blocked) + " was refused.",
               detail={"refused": blocked})
        log.warning("voucher guard: %s tried to bring %s back (%s)", actor(), v.code, ", ".join(blocked))
    if getattr(v, "_guard_ok", None):
        v._guard_ok = None


def evict_soon(codes):
    """Ended codes leave every router within seconds (and their sessions are logged off)."""
    codes = [c for c in codes if c]
    if not codes:
        return
    try:                     # only routers the box can reach now; the 5-minute sweep catches the others
        from apps.mikrotik.models import MikroTik
        if not MikroTik.objects.filter(enabled=True, mode="hotspot", status="online").exists():
            return
    except Exception:
        return
    try:
        pend = set(cache.get("guard:evict") or [])
        cache.set("guard:evict", sorted(pend | set(codes))[-2000:], 600)
    except Exception:
        pass

    def go():
        try:
            from apps.mikrotik.tasks import evict_codes
            if cache.add("guard:evict:queued", 1, 10):
                evict_codes.apply_async(countdown=3)
        except Exception:
            log.debug("eviction not queued", exc_info=True)
    try:
        transaction.on_commit(go)
    except Exception:
        go()


def _close_box_sessions(v, why):
    from .auth import close_session
    for s in v.sessions.filter(status="active"):
        close_session(s, why)


def _reopen(v):
    """After more time/data: the right status again (or still ended if it isn't enough)."""
    if v.status == "disabled":
        return
    if v.is_usable_ignoring_status():
        v.status = "active" if v.first_used_at else "unused"
        v.ended_at, v.ended_reason = None, ""
    elif v.status not in v.ENDED:
        v.status = v._ended_status()


# ---------------------------------------------------------------------- an admin's decisions
def end_now(v, by, why=""):
    v._guard_ok = ("end", by)
    if v.status != "disabled":
        v.status = "expired"
    v.ended_at, v.ended_reason = timezone.now(), (f"ended by {by}" + (f": {why}" if why else ""))[:80]
    v.save()
    record(v, "ended_admin", f"Ended now by {by}" + (f": {why}" if why else "") + ".", by=by)
    _close_box_sessions(v, "ended by the admin")
    evict_soon([v.code])
    return v


def _taptap_clock(v, seconds):
    """A TapTap code whose time TapTap keeps (apps/taptap/clock.py): TapTap decides while it answers; while it does
    not, the box is in charge and moves the end itself. True when the box moved it."""
    x = dict(v.ros_extra or {})
    if v.source != "taptap" or "tt_ends" not in x:
        return False
    from apps.taptap.clock import in_charge
    if in_charge():
        raise ValueError("TapTap keeps this code's time: add time in TapTap — it reaches the box at once. "
                         "While TapTap is out of reach the box can add time here.")
    if x.get("tt_ends"):
        x["tt_ends"] = max(int(x["tt_ends"]), int(timezone.now().timestamp())) + int(seconds)
        x["tt_by"] = "box"
        v.ros_extra = x
        v.expires_at = datetime.datetime.fromtimestamp(x["tt_ends"], tz=datetime.timezone.utc)
    return True


def add_time(v, seconds, by, note=""):
    seconds = int(seconds)
    if seconds <= 0:
        raise ValueError("Add at least one minute.")
    if _taptap_clock(v, seconds):
        v._guard_ok = ("time", by)
        _reopen(v)
        v.save()
        record(v, "time_added", f"+{_human(seconds)} by {by} — on the box while TapTap is out of reach."
               + (f" {note}" if note else ""), by=by, detail={"seconds": seconds, "left": v.seconds_left()})
        return v
    now = timezone.now()
    calendar = v.plan.plan_type == "validity" and v.limit_uptime is None
    if calendar and not v.first_used_at:
        raise ValueError("Not used yet — its time starts at the first login. Add time once it is in use.")
    if v.plan.plan_type == "uptime" and not v.plan.minutes and v.limit_uptime is None:
        raise ValueError("This plan has no time limit.")
    v._guard_ok = ("time", by)
    if calendar or (v.expires_at and v.expires_at <= now):
        v.expires_at = max(v.expires_at or now, now) + datetime.timedelta(seconds=seconds)
    if not calendar:
        v.extra_seconds += seconds
    _reopen(v)
    v.save()
    record(v, "time_added", f"+{_human(seconds)} by {by}." + (f" {note}" if note else ""), by=by,
           detail={"seconds": seconds, "left": v.seconds_left()})
    return v


def add_data(v, nbytes, by, note=""):
    nbytes = int(nbytes)
    if nbytes <= 0:
        raise ValueError("Add at least 1 MB.")
    v._guard_ok = ("data", by)
    v.extra_bytes += nbytes
    _reopen(v)
    v.save()
    record(v, "data_added", f"+{nbytes // (1024 * 1024)} MB by {by}." + (f" {note}" if note else ""), by=by,
           detail={"bytes": nbytes})
    return v


def extend_calendar(v, days, by, note=""):
    days = int(days)
    if days <= 0:
        raise ValueError("Add at least one day.")
    if _taptap_clock(v, days * 86400):
        v._guard_ok = ("calendar", by)
        _reopen(v)
        v.save()
        record(v, "calendar", f"Calendar +{days} day{'s' if days != 1 else ''} by {by} — on the box while TapTap is "
                              "out of reach.", by=by)
        return v
    now = timezone.now()
    v._guard_ok = ("calendar", by)
    v.expires_at = max(v.expires_at or now, now) + datetime.timedelta(days=days)
    _reopen(v)
    v.save()
    record(v, "calendar", f"Calendar +{days} day{'s' if days != 1 else ''} by {by} (until "
                          f"{timezone.localtime(v.expires_at):%d %b %Y %H:%M}).", by=by)
    return v


def renew(v, by, note=""):
    """Give the code again as if it were new: its old usage stops counting everywhere."""
    v._guard_ok = ("renew", by)
    before = {"used_seconds": v.used_seconds, "used_bytes": v.used_bytes, "status": v.status}
    v.used_seconds = v.used_bytes = v.extra_seconds = v.extra_bytes = 0
    v.first_used_at = v.expires_at = None
    if v.ros_extra and "tt_ends" in v.ros_extra:     # TapTap's clock starts again at the next first login
        v.ros_extra = {k: x for k, x in v.ros_extra.items() if k not in ("tt_ends", "tt_at", "tt_by")}
    v.bound_macs = []
    v.ended_at, v.ended_reason = None, ""
    v.counted_from = timezone.now()
    if v.status != "disabled":
        v.status = "unused"
    with contextlib.suppress(Exception):         # old copies' counters stop counting; the copies go
        from apps.mikrotik.models import MikroTik, VoucherCounter
        for mt in MikroTik.objects.filter(mode="hotspot"):    # every router: a copy anywhere is an old one
            VoucherCounter.objects.update_or_create(voucher=v, router=mt, defaults={"stale": True})
    v.save()
    _close_box_sessions(v, "given again as new")
    evict_soon([v.code])               # old copies (with old counters) leave; fresh ones follow with the next sync
    record(v, "renewed", f"Given again as new by {by}." + (f" {note}" if note else ""), by=by, detail=before)
    return v


def enable(v, by):
    """Switch a disabled code on again — an ended one stays ended (add time, or reopen it, to bring it back)."""
    v._guard_ok = ("enable", by)
    v.status = "active" if v.first_used_at else "unused"
    if v.ended_at or not v.is_usable_ignoring_status():
        v.status = v._ended_status()
    v.save()
    return v


def reopen(v, by):
    """An ended code that still has time and data left (ended by an admin, or by a calendar that was moved):
    it works again, with what it has left."""
    if not v.is_usable_ignoring_status():
        raise ValueError("Nothing is left on it — add time or data instead.")
    v._guard_ok = ("reopen", by)
    if v.status != "disabled":
        v.status = "active" if v.first_used_at else "unused"
    was = v.ended_reason
    v.ended_at, v.ended_reason = None, ""
    v.save()
    record(v, "reopened", f"Reopened by {by}" + (f" (it had {was})" if was else "") + ".", by=by,
           detail={"left": v.seconds_left()})
    return v


# ---------------------------------------------------------------------- requests from elsewhere
def request(v, what, by, text, detail=None):
    """Something outside the box (TapTap) wants a used or ended code back: the admin decides."""
    from ..models import HotspotSettings
    mode = HotspotSettings.get().guard_taptap_reset
    if mode == "allow":
        if what == "reset":
            return renew(v, by, "(TapTap reset its counters)")
    if mode == "refuse":
        record(v, "blocked", f"{by} asked: {text} — refused (Hotspot settings).", by=by, detail=detail)
        return None
    if any(e.detail.get("what") == what for e in v.events.filter(kind="request", pending=True)):
        return None                                        # already waiting for the admin
    return record(v, "request", f"{by} asked: {text}", by=by, detail={"what": what, **(detail or {})}, pending=True)


def resolve(ev, approve, by):
    ev.pending, ev.resolved_by, ev.resolved_at = False, by, timezone.now()
    ev.save(update_fields=["pending", "resolved_by", "resolved_at", "updated"])
    if approve and ev.voucher and ev.detail.get("what") == "reset":
        renew(ev.voucher, by, f"(approved {ev.by}'s request)")
    elif approve and ev.voucher and ev.detail.get("what") == "limit":
        add_time(ev.voucher, int(ev.detail.get("seconds") or 0), by, f"(approved {ev.by}'s request)")
    return ev


# ---------------------------------------------------------------------- logins
def refusal(v):
    """What a customer sees when they try an ended code (and the attempt goes in the log, once an hour)."""
    when = timezone.localtime(v.ended_at).strftime("%d %b at %H:%M") if v.ended_at else ""
    why = v.ended_reason or ("used up" if v.status == "exhausted" else "expired")
    if cache.add(f"guard:refused:{v.pk}", 1, 3600):
        with contextlib.suppress(Exception):
            record(v, "login_refused", f"Someone tried the ended code ({why}).")
    with contextlib.suppress(Exception):          # TapTap's code: TapTap hears it and corrects the time if wrong
        from apps.taptap.clock import note_refused
        note_refused(v)
    return f"This voucher ended{' on ' + when if when else ''} ({why}). Ask the shop to add time."


def tombstone(code):
    """A deleted code that had been used: it may never be made again as a fresh one."""
    from ..models import VoucherEvent
    return VoucherEvent.objects.filter(code=code, kind="deleted", voucher__isnull=True).first()


def _human(s):
    s = int(s)
    d, r = divmod(s, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    return " ".join(x for x in (f"{d} d" if d else "", f"{h} h" if h else "", f"{m} min" if m else "") if x) or f"{s} s"


def stats(days=7):
    from django.db.models import Count

    from ..models import Voucher, VoucherEvent
    since = timezone.now() - datetime.timedelta(days=days)
    ev = dict(VoucherEvent.objects.filter(created__gte=since).values_list("kind").annotate(n=Count("id")))
    return {"ended": Voucher.objects.filter(status__in=Voucher.ENDED).count(), "events": ev,
            "returns": ev.get("blocked", 0) + ev.get("removed_copy", 0), "found": ev.get("usage_found", 0),
            "pending": VoucherEvent.objects.filter(pending=True).count(), "refused": ev.get("login_refused", 0)}


def voucher_deleted(sender, instance, **kw):
    """A code that was used (or ended) leaves a tombstone, so it can never come back as a fresh code."""
    if instance.first_used_at or instance.used_seconds or instance.used_bytes or instance.status in instance.ENDED:
        with contextlib.suppress(Exception):
            from ..models import VoucherEvent
            VoucherEvent.objects.create(code=instance.code, kind="deleted", by=actor(), text=(
                f"Deleted while {instance.get_status_display().lower()}"
                f" ({_human(instance.used_seconds)} used)."), detail={"status": instance.status,
                                                                     "used_seconds": instance.used_seconds,
                                                                     "used_bytes": instance.used_bytes,
                                                                     "ended_at": instance.ended_at.isoformat()
                                                                     if instance.ended_at else None})
        evict_soon([instance.code])
