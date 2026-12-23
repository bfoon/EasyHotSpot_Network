"""The decisions behind RADIUS: may this code log in, for how long, how fast — and the usage it reports.

Same rules as the box's own hotspot (apps/hotspot/services/auth.py): disabled codes, locked devices,
plan networks / schedules, first-use start, time or data finished, devices per code, fair-use speed.
Sessions are recorded as ordinary hotspot Sessions with `nas` set, so sales, reports, the phone app and
TapTap see MikroTik customers exactly like the box's own.
"""
import datetime
import logging
import re

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.hotspot.models import HotspotSettings, LoginAttempt, MacRule, Member, Session, Voucher
from apps.hotspot.services.auth import _rates

log = logging.getLogger("ehs.mikrotik")
MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}([:-][0-9A-Fa-f]{2}){5}$")


class Refuse(Exception):
    """Login refused; the message is shown on the MikroTik login page ($(error)). `why`, when given, is the longer
    reason for the box's RADIUS log and the router test (never shown to the customer)."""

    def __init__(self, message="", why=""):
        super().__init__(message)
        self.why = why


def norm_mac(s):
    s = (s or "").strip().lower().replace("-", ":")
    return s if MAC_RE.match(s) else ""


def _one(q):
    hits = list(q[:2])
    return hits[0] if len(hits) == 1 else None


def _find_voucher(user):
    """The code exactly as typed, else in capitals without spaces or dashes, else — when exactly one code fits —
    in any case:
    TapTap can make codes with small letters, and a phone's keyboard may type them in capitals."""
    raw = (user or "").strip()
    code = raw.upper().replace(" ", "").replace("-", "")
    q = Voucher.objects.select_related("plan")
    find = lambda: (q.filter(code=raw).first() or q.filter(code=code).first()       # noqa: E731
                    or (_one(q.filter(Q(code__iexact=code) | Q(code__iexact=raw))) if raw else None))
    v = find()
    if v is None and raw and not MAC_RE.match(raw):
        from apps.hotspot.services.auth import roam      # a partner's code, sold there a moment ago? (apps/team)
        if roam(code, raw):
            v = find()
    from apps.hotspot.services.members import became_member
    if became_member(v):                                 # the hidden code a member came in as: the member's login now
        return None
    return v


def voucher_for_mac(mac):
    """The in-use voucher a device is bound to — one indexed query on PostgreSQL, not a loop."""
    from apps.hotspot.services.auth import _json_contains_supported
    q = Voucher.objects.select_related("plan").filter(status="active").order_by("-first_used_at")
    if _json_contains_supported():
        return q.filter(bound_macs__contains=[mac]).first()
    return next((x for x in q[:2000] if mac in (x.bound_macs or [])), None)


def _active(nas_filter=None, **kw):
    return Session.objects.filter(status="active", **kw)


def authorize(router, user, mac, ip, check_password):
    """Returns a dict for the Access-Accept: who (voucher / member / mac), seconds, speed, idle, devices.
    `check_password(candidates)` → True / False / None (no password sent, e.g. MAC login)."""
    hs = HotspotSettings.get()
    mac = norm_mac(mac)
    rule = MacRule.objects.filter(mac__iexact=mac).first() if mac else None
    if rule and rule.action == "block":
        raise Refuse("This device is blocked.")

    # MAC login (login-by=mac): the user name is the MAC
    umac = norm_mac(user)
    if umac:
        from .keeper import held
        if held(umac):                            # kicked on purpose a moment ago: the code, typed, still works
            raise Refuse("Enter your voucher code.")
        if rule and rule.action == "bypass":
            return {"kind": "free", "label": "Free access", "seconds": None, "down": 0, "up": 0, "idle": None}
        if hs.mac_auto_login:
            v = voucher_for_mac(umac)
            if v and v.is_usable():
                return _voucher(v, mac or umac, router, hs, returning=True)
        raise Refuse("Enter your voucher code.")

    from apps.hotspot.services.member_sync import resolve
    kind, who = resolve(user, _find_voucher(user))     # a member wins over a code that is only its copy
    v = who if kind == "voucher" else None
    if v:
        typed = (user or "").strip()
        if not v.password or v.password == v.code:      # code-only voucher: the code is the secret
            ok = check_password([v.code, v.code.upper(), v.code.lower(), typed, ""])
        else:
            ok = check_password([v.password])
        if ok is False:
            raise Refuse("Wrong password for this code.")
        return _voucher(v, mac, router, hs)

    m = who if kind == "member" else None
    if m:
        from apps.hotspot.services.member_sync import ask_taptap
        try:
            _member_password(m, check_password)
        except Refuse:
            ask_taptap(m)                                # TapTap sends the member's right password at once
            raise
        if not m.active:
            ask_taptap(m)
            raise Refuse("This account is switched off. Ask the shop.", why=f"{m.username}: switched off on the box.")
        if not m.is_usable():
            ask_taptap(m)
            from apps.taptap.clock import note_refused   # TapTap's member: TapTap corrects the time if it is wrong
            note_refused(m)
            raise Refuse("Your subscription has expired. Please renew.")
        from apps.hotspot.services.wifilock import check as wifi_lock    # locked to their own Wi-Fi router
        refused = wifi_lock(m, mac, ip, f"router {router.name}")
        if refused:
            raise Refuse(refused)
        from apps.hotspot.services import family          # family plans: registered devices, home and away
        try:
            place = family.place_of_router(router)
            family.admit(m, place, mac, where=family.place_name(place),
                         online_macs=_active(member=m).values_list("mac", flat=True))
        except family.Refused as e:
            raise Refuse(str(e)) from None
        p = m.plan
        if _active(member=m).exclude(mac=mac or "-").count() >= p.max_devices:
            raise Refuse(f"Your account is already online on {p.max_devices} device(s).")
        from apps.taptap.clock import start_member
        start_member(m)                                  # TapTap's time starts at the first login
        down, up, _ = _rates(p, m.used_bytes)
        return {"kind": "member", "member": m, "label": m.username, "seconds": m.seconds_left(), "down": down,
                "up": up, "idle": None, "devices": p.max_devices}
    LoginAttempt.objects.create(ip=ip or "0.0.0.0", mac=mac, code=(user or "")[:40], success=False)
    raise Refuse("That code is not valid. Check it and try again.")


def _member_password(m, check_password):
    """A member's password, however the router sent it: hashed with the router's challenge (CHAP — MikroTik and
    TapTap login pages) or in clear (PAP). The box keeps members' passwords encrypted for that (Member.password_enc);
    an older member with only the hash is matched against the password the code it came in as had, or learnt from
    a clear login."""
    from apps.hotspot.services import members
    from apps.hotspot.services.member_sync import passwords
    clear = m.clear_password()
    if clear is None:
        clear = members.recover(m, lambda pw: check_password([pw]))
    if clear is not None:
        ok = check_password(passwords(m) or [clear])    # the box's, and the router copy's for a day
        if ok is None:
            raise Refuse("Enter your password.", why=f"{m.username} is a member: the router sent no password.")
        if not ok:
            raise Refuse("Wrong username or password.", why=f"{m.username}: the password does not match.")
        return
    ok = check_password(None)                     # the clear password, when the router sent it so (PAP)
    if ok is True:                                # a test that checks no password (the router test)
        return
    if ok is None:
        members.note_refused(m)
        raise Refuse("Wrong username or password.", why=(
            f"{m.username}: older member, password kept only as a hash, and the router hashed it (CHAP). "
            "TapTap re-sends it at the next check-in."))
    if not m.check_password(ok):
        raise Refuse("Wrong username or password.", why=f"{m.username}: the password does not match.")
    m.learn_password(ok)


def _site_of(v):
    """The router a voucher's batch was made for, if any (read without locking)."""
    if not v.batch_id:
        return None
    from ..models import MikroTik
    return MikroTik.objects.filter(batches__pk=v.batch_id).first()


def _voucher(v, mac, router, hs, returning=False):
    from apps.hotspot.services.guard import refusal
    if v.is_ended or v.removed_at:                    # outside the transaction, so the attempt is logged
        raise Refuse(refusal(v))
    used_up = False
    with transaction.atomic():
        # lock the voucher only — PostgreSQL can't lock through the optional batch join
        v = Voucher.objects.select_for_update().select_related("plan").get(pk=v.pk)
        p = v.plan
        if v.status == "disabled":
            raise Refuse("This voucher has been disabled. Contact the shop.")
        site = _site_of(v)
        if site and router is not None and site.pk != router.pk:
            raise Refuse(f"This code is for the {site.name} Wi-Fi.")
        if v.locked_mac and mac and v.locked_mac.lower() != mac.lower():
            raise Refuse("This code is locked to another device.")
        if not p.in_schedule():
            raise Refuse(f"This plan only works between {p.hour_start:%H:%M} and {p.hour_end:%H:%M}.")
        if v.status == "unused":
            v.start()
        if not v.is_usable():
            if v.status in ("active", "unused"):
                v.status = "expired" if (v.seconds_left() or 1) <= 0 else "exhausted"
                v.save(update_fields=["status", "updated"])
            used_up = True                                # refused after the block, so the ended status is kept
        else:
            others = _active(voucher=v)
            if mac:
                others = others.exclude(mac=mac)
            if others.count() >= p.max_devices:
                raise Refuse(f"This code is already in use on {p.max_devices} device(s). Log out there first.")
            if mac and mac not in (v.bound_macs or []):
                v.bound_macs = ((v.bound_macs or []) + [mac])[-10:]
            v.save()
    if used_up:
        raise Refuse(refusal(v))
    down, up, _ = _rates(p, v.used_bytes)
    idle = hs.idle_timeout_min * 60 if (hs.idle_timeout_min and p.plan_type == "uptime" and not v.online_style) else None
    return {"kind": "voucher", "voucher": v, "label": v.code, "seconds": v.seconds_left(), "down": down, "up": up,
            "idle": idle, "returning": returning, "devices": p.max_devices}


def owner_for(user, mac):
    """Accounting names the user; find the voucher / member behind it (MAC logins: the bound voucher)."""
    umac = norm_mac(user)
    if umac:
        from .keeper import held
        if held(umac):                            # kicked on purpose a moment ago: the code, typed, still works
            raise Refuse("Enter your voucher code.")
        rule = MacRule.objects.filter(mac__iexact=umac).first()
        if rule and rule.action == "bypass":
            return None, None
        return voucher_for_mac(umac), None
    v = _find_voucher(user)
    if v:
        return v, None
    return None, Member.objects.select_related("plan").filter(username__iexact=(user or "").strip()).first()


def account(router, status, sid, user, mac, ip, up, down, secs, cause="", attribute=True):
    """Apply one Accounting-Request.  up/down/secs are the router's totals for this session.
    Returns (session, reason) — reason set when the owner just ran out (the caller disconnects)."""
    now = timezone.now()
    mac = norm_mac(mac)
    s = Session.objects.filter(nas=router, nas_session_id=sid).select_related("voucher__plan", "member__plan").first()
    if s is None:
        if status == "stop" and not up and not down:
            return None, None
        v, m = owner_for(user, mac) if attribute else (None, None)
        if v is not None and v.status == "unused":      # the router let it in by itself: the clock starts now
            with transaction.atomic():
                v = Voucher.objects.select_for_update().select_related("plan").get(pk=v.pk)
                if v.status == "unused":
                    v.start(now)
                    if mac and mac not in (v.bound_macs or []):
                        v.bound_macs = ((v.bound_macs or []) + [mac])[-10:]
                    v.save()
        p = (v or m).plan if (v or m) else None
        rd, ru, thr = _rates(p, (v or m).used_bytes) if p else (0, 0, False)
        s = Session.objects.create(nas=router, nas_session_id=sid, voucher=v, member=m, ip=ip or "0.0.0.0", mac=mac,
                                   nas_user=(user or "")[:64],
                                   started_at=now, last_activity=now, last_tick=now, down_kbps=rd, up_kbps=ru,
                                   throttled=thr, user_agent=f"MikroTik {router.name}"[:200])
    if s.status != "active" and s.end_reason in ("router silent", "router restarted") and status != "stop":  # closed as "router silent" while the box was away: it never left
        s.status, s.ended_at, s.end_reason = "active", None, ""
    elapsed = max(0, (now - s.last_tick).total_seconds())
    d_up = max(0, up - s.raw_up) if up >= s.raw_up else up
    d_down = max(0, down - s.raw_down) if down >= s.raw_down else down
    d_secs = max(0, secs - s.seconds) if secs >= s.seconds else secs
    s.raw_up, s.raw_down = up, down
    s.bytes_up += d_up
    s.bytes_down += d_down
    s.seconds += d_secs
    if elapsed:
        s.rate_up_bps = int(d_up * 8 / elapsed)
        s.rate_down_bps = int(d_down * 8 / elapsed)
    if d_up + d_down > 2048:
        s.last_activity = now
    s.last_tick = now
    if ip:
        s.ip = ip
    reason = None
    owner = s.voucher or s.member
    with transaction.atomic():
        if owner is not None:
            owner = type(owner).objects.select_for_update().select_related("plan").get(pk=owner.pk)
            plan = owner.plan
            if s.voucher and (owner.online_style or plan.plan_type == "uptime"):
                owner.used_seconds += d_secs            # online time, as the router counts it
            elif s.member:
                owner.used_seconds += d_secs
            owner.used_bytes += d_up + d_down
            fam = None
            if s.member:                                # family plans: per device, at home or away
                from apps.hotspot.services import family
                fam = family.count(owner, mac or s.mac, family.place_of_router(router), d_up + d_down, now)
            owner.save(update_fields=["used_seconds", "used_bytes", "updated"]
                       + (family.FIELDS if s.member and family.on(owner) else []))
            left = owner.seconds_left(now)
            if status != "stop":
                if left is not None and left <= 0:
                    reason = "time finished"
                elif owner.bytes_left() == 0:
                    reason = "data finished"
                elif fam:
                    reason = fam
            if reason and s.voucher:
                owner.status = "exhausted" if (plan.plan_type == "uptime" or owner.online_style) else "expired"
                owner.save(update_fields=["status", "updated"])
            if not reason:
                rd, ru, thr = _rates(plan, owner.used_bytes)
                if thr and not s.throttled:
                    s.throttled, s.down_kbps, s.up_kbps = True, rd, ru
                    reason = "throttle"                 # caller sends a CoA with the slower speed
        if status == "stop":
            s.status, s.ended_at, s.end_reason = "ended", now, (cause or "logged out")[:40]
        s.save()
    return s, reason


def lost_sessions(router, minutes=5):
    """No usage report for a while (router rebooted, power cut): close them so devices count right."""
    cut = timezone.now() - datetime.timedelta(minutes=minutes)
    n = 0
    for s in Session.objects.filter(nas=router, status="active", last_tick__lt=cut):
        s.status, s.ended_at, s.end_reason = "ended", timezone.now(), "router silent"
        s.save(update_fields=["status", "ended_at", "end_reason", "updated"])
        n += 1
    return n
