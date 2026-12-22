"""TapTap's clock: TapTap is in charge of the time of its vouchers and members; the box when TapTap is out of reach.

Why members said "ended" while TapTap still gave them time
---------------------------------------------------------
RouterOS has only limit-uptime, so TapTap writes a member's time the router's way: the counter TapTap last saw +
time left × device slots. The box turned that back into an end date with ITS counter: a counter TapTap saw days
ago made the end days too early (the member was refused: "Your subscription has expired"), and several device
slots made it too late. A box can keep the real end, so TapTap now sends it (fields no RouterOS has, sent to
EasyHotSpot boxes only — TapTap core/ehs_clock.py):

* ``ehs-ends=<unix seconds>`` — the end of a voucher in use or of a member; 0 = no end.
* ``ehs-time=<seconds>`` — a voucher not started yet: its time from the first login; 0 = no time limit.

Who decides
-----------
* **TapTap first.** A TapTap code or member with TapTap's end ends exactly then — on the box's pages and for every
  router that asks the box (RADIUS). A later limit-uptime alone (written the RouterOS way, with TapTap's possibly
  old copy of the counter) never moves a member's end; TapTap's own fields do (and disabled=yes stops it at once).
* **TapTap corrects.** The heartbeat carries ``tme``: the ends the box keeps for the TapTap customers online now,
  and for those refused for time a moment ago ("name=unix seconds", 0 = no end, ? = not known). Where TapTap
  disagrees it sends the right end at once (``ehs_times``). The box's user table carries ``ehs-ends`` too, so a full
  sync checks every one.
* **The box when TapTap is out of reach.** A code first used on the box starts its clock there (first login +
  ehs-time, the way TapTap starts it) and every end is kept by the box with or without TapTap. Time added on the
  box to a TapTap code waits for TapTap while TapTap answers (TapTap's clock would put it back), and works on the
  box alone while TapTap does not.
"""
import datetime
import time

from django.core.cache import cache
from django.utils import timezone

ENDS, TIME = "ehs-ends", "ehs-time"
REFUSED = "taptap:clock:refused"          # ("v"|"m", pk) refused for time lately: listed in the heartbeat first
HEARTBEAT_MAX = 60
IN_CHARGE_S = 180                         # TapTap answered within this: TapTap is in charge


def _secs(value):
    try:
        n = int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def when(epoch):
    return datetime.datetime.fromtimestamp(int(epoch), tz=datetime.timezone.utc) if epoch else None


def epoch_of(dt):
    return int(dt.timestamp()) if dt else 0


def in_charge(now=None):
    """Is TapTap reachable (its last check-in answered a moment ago)? Then TapTap's clock decides."""
    try:
        from .models import TapTapLink
        link = TapTapLink.get()
    except Exception:
        return False
    if not link.enabled or link.mode == "off" or not link.last_poll_ok or not link.last_poll_at:
        return False
    return ((now or timezone.now()) - link.last_poll_at).total_seconds() <= IN_CHARGE_S


# ───────────────────────────────────────── what TapTap writes ─────────────────────────────────────────

def take_voucher(v, attrs):
    """ehs-ends / ehs-time on a code TapTap made. Returns True when TapTap's end moved later (more time)."""
    if ENDS not in attrs and TIME not in attrs:
        return False
    x = dict(v.ros_extra or {})
    before = x.get("tt_ends")
    if ENDS in attrs:
        e = _secs(attrs[ENDS])
        if e is None:
            return False
        x.update(tt_ends=e, tt_at=int(time.time()))
        x.pop("tt_by", None)                              # TapTap's own word now
        v.expires_at = when(e)
    if TIME in attrs:
        t = _secs(attrs[TIME])
        if t is not None:
            x["tt_time"] = t
            if ENDS not in attrs and not v.first_used_at:
                x.pop("tt_ends", None)                    # not started for TapTap either: it starts at the first login
    v.ros_extra = x
    after = x.get("tt_ends")
    return after is not None and (before is None or (after == 0) != (before == 0) or (after and before and after > before))


def take_member(m, attrs, limit_end=False):
    """ehs-ends / ehs-time on a member: TapTap's end, exactly. `limit_end` is what a limit-uptime alone would give
    (False: none in this write): it sets the end only of a member whose time TapTap never gave."""
    x = dict(m.ros_extra or {})
    if ENDS in attrs:
        e = _secs(attrs[ENDS])
        if e is not None:
            x.update(tt_ends=e, tt_at=int(time.time()))
            x.pop("tt_by", None)
            m.ros_extra = x
            m.expires_at = when(e)
            return True
    if TIME in attrs:
        t = _secs(attrs[TIME])
        if t is not None:
            x["tt_time"] = t
            if x.get("tt_by") != "box":               # not started for TapTap: the first login starts it
                x.pop("tt_ends", None)
                m.expires_at = None
            m.ros_extra = x
            return True
    if limit_end is not False and "tt_ends" not in x and "tt_time" not in x:
        m.expires_at = limit_end                      # a TapTap without the clock: the RouterOS sum, as before
        return True
    # TapTap's clock holds: a bare limit (the RouterOS sum, with TapTap's possibly old copy of the counter) never
    # moves it — TapTap's own fields come with every write of its, and it corrects the rest (tme)
    return False


def start_member(m, now=None):
    """A TapTap member's first login (TapTap gave its time, not started yet): the clock starts here."""
    x = dict(m.ros_extra or {})
    if "tt_ends" in x or "tt_time" not in x:
        return False
    now = now or timezone.now()
    t = x["tt_time"]
    x.update(tt_ends=int(now.timestamp()) + t if t else 0, tt_at=int(time.time()), tt_by="box")
    type(m).objects.filter(pk=m.pk).update(ros_extra=x, expires_at=when(x["tt_ends"]))
    m.ros_extra, m.expires_at = x, when(x["tt_ends"])
    return True


def voucher_left(v, now=None):
    """(True, seconds left or None for no end) when TapTap's clock holds this code, else (False, None)."""
    x = v.ros_extra or {}
    if v.source != "taptap" or "tt_ends" not in x:
        return False, None
    e = x.get("tt_ends")
    if not e:
        return True, None
    now = now or timezone.now()
    return True, max(0, int(e - now.timestamp()))


def start_voucher(v, now):
    """A TapTap code's first login on the box: its clock starts here, the way TapTap starts it."""
    x = dict(v.ros_extra or {})
    if v.source != "taptap" or "tt_ends" in x or "tt_time" not in x:
        return False
    t = x["tt_time"]
    x.update(tt_ends=int(now.timestamp()) + t if t else 0, tt_at=int(time.time()), tt_by="box")
    v.ros_extra = x
    v.expires_at = when(x["tt_ends"])
    return True


def row_fields(obj):
    """ehs-ends for the user table: codes whose time TapTap keeps, and every TapTap member (the end the box has),
    so TapTap's next read corrects any that differ."""
    from apps.hotspot.models import Member
    x = getattr(obj, "ros_extra", None) or {}
    if "tt_ends" in x:
        return {ENDS: str(int(x["tt_ends"] or 0))}
    if isinstance(obj, Member) and "tt_time" not in x and _taptap_member(obj):
        return {ENDS: str(epoch_of(obj.expires_at))}
    return {}


def member_slots(m):
    """Sessions that burn a RouterOS counter at once (the plan's devices): the member's row then reads like a
    router's to TapTap — limit = used + time left × slots."""
    return max(1, int(getattr(m.plan, "max_devices", 1) or 1))


def owns_member(m):
    return "tt_ends" in (m.ros_extra or {}) or "tt_time" in (m.ros_extra or {})


# ───────────────────────────────────────── TapTap corrects ─────────────────────────────────────────

def note_refused(obj):
    """A TapTap code or member was refused for time: TapTap hears it at the next check-in and corrects it if wrong."""
    from apps.hotspot.models import Member
    kind = "m" if isinstance(obj, Member) else "v"
    if kind == "v" and getattr(obj, "source", "") != "taptap":
        return
    if kind == "m" and not _taptap_member(obj):
        return
    items = [tuple(i) for i in (cache.get(REFUSED) or [])]
    key = (kind, str(obj.pk))
    items = [key] + [i for i in items if i != key]
    cache.set(REFUSED, items[:HEARTBEAT_MAX], 1800)


def _taptap_member(m):
    from apps.taptap.align import MEMBER_COMMENT, MEMBER_PROFILE
    return bool(owns_member(m) or MEMBER_COMMENT.match((m.note or "").strip())
                or (m.plan_id and MEMBER_PROFILE.match(m.plan.name or "")))


def _end_text(obj, member):
    x = obj.ros_extra or {}
    if "tt_ends" in x:
        return str(int(x["tt_ends"] or 0))
    if member:
        return str(epoch_of(obj.expires_at)) if obj.expires_at else "0"
    return "?"


ANNOUNCED = "taptap:clock:announced"


def announce_once():
    """The first check-in with TapTap's clock: TapTap reads the box's user table once and corrects every member and
    code there (the same signal as a voucher change on the box)."""
    if not cache.add(ANNOUNCED, 1, 30 * 86400):
        return False
    try:
        from .outbox import vouchers_changed
        return vouchers_changed("TapTap's clock")
    except Exception:
        return False


def heartbeat_fields():
    """tme: the ends the box keeps for TapTap's customers online now (and refused for time a moment ago)."""
    from apps.hotspot.models import Member, Session, Voucher
    pairs, seen = [], set()

    def add(name, text):
        if name and "," not in name and "=" not in name and name.lower() not in seen and len(pairs) < HEARTBEAT_MAX:
            seen.add(name.lower())
            pairs.append(f"{name}={text}")

    refused = [tuple(i) for i in (cache.get(REFUSED) or [])]
    vids = [pk for k, pk in refused if k == "v"]
    mids = [pk for k, pk in refused if k == "m"]
    for v in Voucher.objects.filter(pk__in=vids, source="taptap", removed_at__isnull=True).only("code", "ros_extra"):
        add(v.code, _end_text(v, False))
    for m in Member.objects.filter(pk__in=mids).select_related("plan"):
        add(m.username, _end_text(m, True))
    for s in (Session.objects.filter(status="active").select_related("voucher", "member__plan")
              .order_by("started_at")[:300]):
        if s.voucher_id and s.voucher.source == "taptap":
            add(s.voucher.code, _end_text(s.voucher, False))
        elif s.member_id and _taptap_member(s.member):
            add(s.member.username, _end_text(s.member, True))
    return {"tme": ",".join(pairs)} if pairs else {}


def describe(obj, member=False):
    """One line for the router test and pages: whose clock keeps this code's or member's time."""
    x = obj.ros_extra or {}
    if "tt_ends" not in x:
        return ""
    e = x.get("tt_ends")
    end = f"ends {timezone.localtime(when(e)):%d %b %Y %H:%M}" if e else "no end"
    who = "started on the box, TapTap confirms it" if x.get("tt_by") == "box" else "TapTap's time"
    state = "TapTap is in charge" if in_charge() else "TapTap is out of reach: the box keeps it"
    return f"{end} — {who} ({state})"
