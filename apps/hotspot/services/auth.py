"""
Hotspot authentication — the only code path that opens the gate for a client.

Rules that are enforced here:
* a code is bound to at most plan.max_devices MACs at once;
* time/data left is computed from the DB and handed to the kernel as a set
  timeout, so even if this app dies, access ends exactly when it should;
* a paid customer whose time is not finished is never disconnected by us
  (only expiry, quota, admin action or the customer's own logout end a session).
"""
import datetime
import ipaddress
import logging

from django.db import transaction
from django.utils import timezone

from agent import client as agent

from ..models import HotspotSettings, LoginAttempt, Member, Session, TrialUsage, Voucher

log = logging.getLogger("ehs.hotspot")


class LoginError(Exception):
    pass


def network_for_ip(ip):
    from apps.network.models import Network
    addr = ipaddress.IPv4Address(ip)
    for n in Network.objects.filter(zone="hotspot"):
        if addr in ipaddress.IPv4Interface(n.cidr).network:
            return n
    return None


_mac_cache = {}


def mac_for_ip(ip):
    """MAC of a hotspot client.  Asks the kernel for this one neighbour (a full table dump per portal page
    was the slowest step of a login when thousands of phones are around)."""
    if not ip:
        return ""
    try:
        row = agent.call("neighbor", ip=ip, timeout=5) or {}
        if row.get("mac"):
            _mac_cache[ip] = row["mac"].lower()
            return _mac_cache[ip]
    except agent.AgentError as exc:
        if "unknown command" in str(exc).lower():      # agent not upgraded yet
            try:
                for r in agent.call("neighbors", timeout=5) or []:
                    if r.get("ip") == ip and r.get("mac"):
                        _mac_cache[ip] = r["mac"].lower()
                        return _mac_cache[ip]
            except agent.AgentError:
                pass
    return _mac_cache.get(ip, "")


def check_rate_limit(ip, mac=""):
    try:   # EasyHotSpot Shield: a quarantined (infected) device may not log in until it is released
        from apps.security.services.response import quarantine_message
        q = quarantine_message(ip, mac)
        if q:
            raise LoginError(q)
    except LoginError:
        raise
    except Exception:
        pass
    hs = HotspotSettings.get()
    since = timezone.now() - datetime.timedelta(minutes=10)
    fails = LoginAttempt.objects.filter(ip=ip, success=False, created__gte=since).count()
    if fails >= hs.max_failed_attempts:
        try:
            from django.core.cache import cache
            if cache.add(f"security:portal-bf:{ip}", 1, 600):
                from apps.security.services.ingest import record
                record({"source": "portal", "severity": 3, "category": "Voucher guessing",
                        "signature": f"Voucher code guessing: {fails} wrong codes in 10 minutes", "src_ip": ip,
                        "mac": mac, "app_proto": "http"})
        except Exception:
            pass
        raise LoginError("Too many wrong codes. Please wait 10 minutes and try again.")


def _rates(plan, used_bytes):
    if plan.fup_mb and used_bytes >= plan.fup_mb * 1024 * 1024:
        return plan.fup_down_kbps, plan.fup_up_kbps, True
    return plan.down_kbps, plan.up_kbps, False


def _kernel_timeout(seconds_left):
    # Zero means unlimited to nftables. Never round a finite entitlement to zero.
    return max(1, int(seconds_left)) if seconds_left is not None else 0


def open_session(*, ip, mac, network, voucher=None, member=None, trial=False, user_agent="",
                 down_kbps=0, up_kbps=0, seconds_left=None, throttled=False, burst=(0, 0)):
    try:   # a static /queue simple for this IP (TapTap speed limits) wins over the plan speed
        from apps.taptap.ros.menus import queue_limit_for
        lim = queue_limit_for(ip)
        if lim is not None:
            down_kbps, up_kbps = lim
    except Exception:
        pass
    with transaction.atomic():
        if voucher is not None:
            # Serialize session creation with TapTap changes and concurrent device logins.
            voucher = Voucher.objects.select_for_update().select_related("plan").get(pk=voucher.pk)
            if not voucher.is_usable() or (voucher.locked_mac and voucher.locked_mac.lower() != (mac or "").lower()):
                raise LoginError("This voucher is no longer available for this device.")
            others = Session.objects.filter(voucher=voucher, status="active").exclude(ip=ip)
            if others.count() >= voucher.plan.max_devices:
                raise LoginError("Device limit reached. Log out on another device first.")
            seconds_left = voucher.seconds_left()
        # one live session per IP
        for old in Session.objects.select_for_update().filter(status="active", ip=ip):
            close_session(old, "replaced", kernel=False)
        s = Session.objects.create(voucher=voucher, member=member, trial=trial, network=network, ip=ip, mac=mac,
                                   user_agent=user_agent[:200], down_kbps=down_kbps, up_kbps=up_kbps,
                                   throttled=throttled)
    agent.call("hs_login", ip=ip, iface=network.iface if network else "br-hs", mac_addr=mac or None,
               session_timeout=_kernel_timeout(seconds_left), down_kbps=down_kbps, up_kbps=up_kbps,
               burst_down_kbps=burst[0], burst_up_kbps=burst[1], session_id=str(s.pk))
    return s


def close_session(session, reason, kernel=True):
    if session.status != "active":
        return
    session.status = "ended"
    session.ended_at = timezone.now()
    session.end_reason = reason
    session.save(update_fields=["status", "ended_at", "end_reason", "updated"])
    if session.nas_id:                     # a customer on a MikroTik this box controls: log out there
        if kernel:
            import threading
            if (session.nas_session_id or "").startswith("api:"):     # the router approved it: log out over the API
                from apps.mikrotik.services.routeros import kick

                def go():
                    try:
                        kick(session.nas, session.ip, session.mac)
                    except Exception as exc:
                        log.warning("logout on %s: %s", session.nas, exc)
                threading.Thread(target=go, daemon=True).start()
            else:
                from apps.mikrotik.services.radius import disconnect
                threading.Thread(target=disconnect, args=(session, reason), daemon=True).start()
        return
    if kernel:
        try:
            agent.call("hs_logout", ip=session.ip)
        except agent.AgentError as exc:
            log.warning("logout %s: %s", session.ip, exc)


def roam(*codes):
    """Ask the partner sites about a code this box doesn't know (apps/team/roam.py)."""
    try:
        from apps.team.roam import ask
        return ask(*codes)
    except Exception:
        return False


def login_voucher(code, ip, mac="", user_agent="", _password_checked=False):
    check_rate_limit(ip, mac)
    raw = (code or "").strip()
    code = raw.upper().replace(" ", "").replace("-", "")
    if not Voucher.objects.filter(code__in={code, raw}).exists():
        roam(code, raw)                # a partner's code, sold there a moment ago? (apps/team)
    if not Voucher.objects.filter(code=code).exists() and Voucher.objects.filter(code=raw).exists():
        code = raw   # TapTap / MikroTik user names are case-sensitive and may contain dashes
    network = network_for_ip(ip)
    if network is None:
        raise LoginError("This device is not on a hotspot network.")
    with transaction.atomic():
        v = Voucher.objects.select_for_update().select_related("plan").filter(code=code).first()
    if not v:
        LoginAttempt.objects.create(ip=ip, mac=mac, code=code[:40], success=False)
        raise LoginError("That code is not valid. Check it and try again.")
    if v.is_ended or v.removed_at:                    # outside the transaction, so the attempt is logged
        from .guard import refusal
        raise LoginError(refusal(v))
    used_up = False
    with transaction.atomic():
        # lock the voucher only — PostgreSQL can't lock through the optional batch join
        v = Voucher.objects.select_for_update().select_related("plan").get(pk=v.pk)
        p = v.plan
        if v.batch_id:
            from apps.mikrotik.services.brain import _site_of
            site = _site_of(v)
            if site:
                raise LoginError(f"This code is for the {site.name} Wi-Fi.")
        if v.password and v.password != v.code and not _password_checked:
            raise LoginError("This is an account — log in with its username and password.")
        if v.status == "disabled":
            raise LoginError("This voucher has been disabled. Contact the shop.")
        if v.locked_mac and v.locked_mac.lower() != (mac or "").lower():
            raise LoginError("This code is locked to another device.")
        if p.networks.exists() and not p.networks.filter(pk=network.pk).exists():
            raise LoginError("This voucher cannot be used on this network.")
        if not p.in_schedule():
            raise LoginError(f"This plan only works between {p.hour_start:%H:%M} and {p.hour_end:%H:%M}.")
        if v.status == "unused":
            v.start()
        if not v.is_usable():
            if v.status in ("active", "unused"):
                v.status = "expired" if v.seconds_left() == 0 else "exhausted"
                v.save(update_fields=["status", "updated"])
            used_up = True
    if used_up:                                       # after the block: the ended status is kept
        from .guard import refusal
        raise LoginError(refusal(v))
    with transaction.atomic():
        v = Voucher.objects.select_for_update().select_related("plan").get(pk=v.pk)
        if v.status == "unused":
            v.start()
        if not v.is_usable():
            from .guard import refusal
            raise LoginError(refusal(v))
        active = Session.objects.filter(voucher=v, status="active").exclude(ip=ip)
        if mac:
            same_device = active.filter(mac=mac)
            for s in same_device:  # same phone, new IP (roamed / DHCP renew)
                close_session(s, "roamed")
            active = active.exclude(mac=mac)
        if active.count() >= p.max_devices:
            raise LoginError(f"This code is already in use on {p.max_devices} device(s). Log out there first.")
        if mac and mac not in v.bound_macs:
            v.bound_macs = (v.bound_macs + [mac])[-10:]
        v.save()
        LoginAttempt.objects.create(ip=ip, mac=mac, code=code[:40], success=True)
    down, up, thr = _rates(p, v.used_bytes)
    return open_session(ip=ip, mac=mac, network=network, voucher=v, user_agent=user_agent, down_kbps=down,
                        up_kbps=up, seconds_left=v.seconds_left(), throttled=thr,
                        burst=(p.burst_down_kbps, p.burst_up_kbps))


def login_member(username, password, ip, mac="", user_agent=""):
    check_rate_limit(ip, mac)
    network = network_for_ip(ip)
    if network is None:
        raise LoginError("This device is not on a hotspot network.")
    m = Member.objects.select_related("plan").filter(username__iexact=(username or "").strip()).first()
    if not m:
        # TapTap members are RouterOS hotspot users with their own password
        v = Voucher.objects.filter(code=(username or "").strip().upper()).exclude(password="").first() or \
            Voucher.objects.filter(code=(username or "").strip()).exclude(password="").first()
        if v and v.password == (password or ""):
            return login_voucher(v.code, ip, mac, user_agent, _password_checked=True)
    from .members import check_login               # as typed or MD5'd by the page; learns older members' passwords
    if not m or not check_login(m, password or ""):
        LoginAttempt.objects.create(ip=ip, mac=mac, code=f"member:{username}"[:40], success=False)
        raise LoginError("Wrong username or password.")
    if not m.is_usable():
        from apps.taptap.clock import note_refused       # TapTap's member: TapTap corrects the time if it is wrong
        note_refused(m)
        raise LoginError("Your subscription has expired. Please renew.")
    from .wifilock import check as wifi_lock          # locked to their own Wi-Fi router: refused anywhere else
    refused = wifi_lock(m, mac, ip, "portal")
    if refused:
        raise LoginError(refused)
    from . import family                               # family plans: registered devices, home and away
    try:
        family.admit(m, family.place_of_network(network), mac, where=family.place_name(family.place_of_network(network)),
                     online_macs=Session.objects.filter(member=m, status="active").values_list("mac", flat=True))
    except family.Refused as e:
        raise LoginError(str(e)) from None
    p = m.plan
    active = Session.objects.filter(member=m, status="active").exclude(ip=ip).exclude(mac=mac or "-")
    if active.count() >= p.max_devices:
        raise LoginError(f"Your account is already online on {p.max_devices} device(s).")
    LoginAttempt.objects.create(ip=ip, mac=mac, code=f"member:{username}"[:40], success=True)
    from apps.taptap.clock import start_member
    start_member(m)                                    # TapTap's time starts at the first login
    down, up, thr = _rates(p, m.used_bytes)
    return open_session(ip=ip, mac=mac, network=network, member=m, user_agent=user_agent, down_kbps=down,
                        up_kbps=up, seconds_left=m.seconds_left(), throttled=thr,
                        burst=(p.burst_down_kbps, p.burst_up_kbps))


def login_trial(ip, mac, user_agent=""):
    hs = HotspotSettings.get()
    if not hs.trial_enabled:
        raise LoginError("Free trial is not available.")
    if not mac:
        raise LoginError("Could not identify your device for the free trial.")
    network = network_for_ip(ip)
    if network is None:
        raise LoginError("This device is not on a hotspot network.")
    with transaction.atomic():
        tu, _ = TrialUsage.objects.select_for_update().get_or_create(mac=mac, day=timezone.localdate())
        if tu.count >= hs.trial_per_day:
            raise LoginError("You have used today's free trial. Buy a voucher to continue.")
        tu.count += 1
        tu.save()
    return open_session(ip=ip, mac=mac, network=network, trial=True, user_agent=user_agent,
                        down_kbps=hs.trial_down_kbps, up_kbps=hs.trial_up_kbps, seconds_left=hs.trial_minutes * 60)


def auto_login(ip, mac, user_agent=""):
    """Returning device with time left on a voucher it used before -> straight back online."""
    hs = HotspotSettings.get()
    if not hs.mac_auto_login or not mac:
        return None
    v = (Voucher.objects.filter(status="active", bound_macs__contains=[mac]).order_by("-first_used_at").first()
         if _json_contains_supported() else
         next((x for x in Voucher.objects.filter(status="active").order_by("-first_used_at")[:2000]
               if mac in x.bound_macs), None))
    if not v or not v.is_usable():
        return None
    try:
        return login_voucher(v.code, ip, mac, user_agent)
    except LoginError:
        return None


def _json_contains_supported():
    from django.db import connection
    return connection.vendor == "postgresql"


def session_for_ip(ip):
    return Session.objects.filter(status="active", ip=ip).select_related("voucher__plan", "member__plan").first()


def logout_ip(ip, reason="user logout"):
    s = session_for_ip(ip)
    if s:
        close_session(s, reason)
    return s


def sync_kernel():
    """Push every active session to the kernel (after apply / reboot / drift)."""
    clients = []
    for s in Session.objects.filter(status="active", nas__isnull=True).select_related("network", "voucher__plan", "member"):
        owner = s.voucher or s.member
        if owner and not owner.is_usable():
            close_session(s, "account inactive", kernel=False)
            continue
        left = owner.seconds_left() if owner else None
        if s.trial:
            left = HotspotSettings.get().trial_minutes * 60 - s.seconds
            if left <= 0:
                close_session(s, "trial finished", kernel=False)
                continue
        clients.append({"ip": s.ip, "iface": s.network.iface if s.network else "br-hs", "mac": s.mac or None,
                        "timeout": _kernel_timeout(left), "down_kbps": s.down_kbps, "up_kbps": s.up_kbps,
                        "session": str(s.pk)})
    try:
        return agent.call("hs_sync", clients=clients, timeout=120)
    except agent.AgentError as exc:
        log.warning("kernel sync failed: %s", exc)
        return None
