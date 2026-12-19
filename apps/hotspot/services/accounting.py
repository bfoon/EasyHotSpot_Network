"""
Accounting tick (every ~20s):
  * pull per-client byte counters from the kernel
  * charge time (online-time plans) and data to the voucher / member
  * enforce expiry, data caps, fair-use throttling and idle logout
"""
import datetime
import logging

from django.db import transaction
from django.utils import timezone

from agent import client as agent

from ..models import HotspotSettings, Session
from .auth import _rates, close_session

log = logging.getLogger("ehs.accounting")


def tick(now=None):
    now = now or timezone.now()
    hs = HotspotSettings.get()
    try:
        counters = agent.call("hs_counters") or {}
    except agent.AgentError as exc:
        log.warning("no counters: %s", exc)
        return {"error": str(exc)}
    stats = {"sessions": 0, "ended": 0, "throttled": 0}
    # MikroTik sessions (nas set) are counted from the router's own usage reports (apps.mikrotik)
    sessions = list(Session.objects.filter(status="active", nas__isnull=True).select_related("voucher__plan",
                                                                                            "member__plan"))
    free = _cache_credits([s.ip for s in sessions])
    for s in sessions:
        stats["sessions"] += 1
        c = counters.get(s.ip)
        previous_tick = s.last_tick
        elapsed = max(0, (now - previous_tick).total_seconds())
        d_up = d_down = 0
        if c:
            up, down = int(c.get("up", 0)), int(c.get("down", 0))
            # counters restart from 0 when the element is re-added: treat a drop as a reset
            d_up = up - s.raw_up if up >= s.raw_up else up
            d_down = down - s.raw_down if down >= s.raw_down else down
            s.raw_up, s.raw_down = up, down
        delta = d_up + d_down
        charged = max(0, delta - free.pop(s.ip, 0))      # what the proxy served from its disk, when that is free
        s.bytes_up += d_up
        s.bytes_down += d_down
        s.rate_up_bps = int(d_up * 8 / elapsed) if elapsed else 0
        s.rate_down_bps = int(d_down * 8 / elapsed) if elapsed else 0
        idle = delta < 2048 * max(1, elapsed / 20)  # ~background chatter only
        if not idle:
            s.last_activity = now
        s.seconds += int(elapsed)
        s.last_tick = now
        owner = s.voucher or s.member
        reason = None
        with transaction.atomic():
            if owner is not None:
                # Concurrent devices share a counter. Reload after locking, including TapTap changes.
                owner = type(owner).objects.select_for_update().select_related("plan").get(pk=owner.pk)
                if not Session.objects.filter(pk=s.pk, status="active", last_tick=previous_tick).exists():
                    continue
                if ((s.member and not owner.active) or
                        (s.voucher and (owner.status in ("disabled", "expired", "exhausted") or owner.removed_at))):
                    close_session(s, "account inactive")
                    stats["ended"] += 1
                    continue
                plan = owner.plan
                if s.voucher and owner.online_style:
                    owner.used_seconds += int(elapsed)          # RouterOS limit-uptime: every logged-in second
                elif s.voucher and plan.plan_type == "uptime" and not idle:
                    owner.used_seconds += int(elapsed)
                elif s.member:
                    owner.used_seconds += int(elapsed)
                owner.used_bytes += charged
                fam = None
                if s.member:                            # family plans: per device, at home or away
                    from . import family
                    fam = family.count(owner, s.mac, family.place_of_session(s), charged, now)
                owner.save(update_fields=["used_seconds", "used_bytes", "updated"]
                           + (family.FIELDS if s.member and family.on(owner) else []))
                left = owner.seconds_left(now)
                if left is not None and left <= 0:
                    reason = "time finished"
                    if s.voucher:
                        owner.status = "exhausted" if (plan.plan_type == "uptime" or owner.online_style) else "expired"
                        owner.save(update_fields=["status", "updated"])
                elif owner.bytes_left() == 0:
                    reason = "data finished"
                    if s.voucher:
                        owner.status = "exhausted"
                        owner.save(update_fields=["status", "updated"])
                elif fam:
                    reason = fam
                else:
                    down, up, thr = _rates(plan, owner.used_bytes)
                    if thr and not s.throttled:
                        try:
                            agent.call("hs_set_rate", ip=s.ip, down_kbps=down, up_kbps=up)
                            s.throttled, s.down_kbps, s.up_kbps = True, down, up
                            stats["throttled"] += 1
                        except agent.AgentError:
                            pass
            elif s.trial and s.seconds >= hs.trial_minutes * 60:
                reason = "trial finished"
            # idle logout only pauses online-time plans; calendar plans keep their slot
            if not reason and hs.idle_timeout_min and (now - s.last_activity) > datetime.timedelta(minutes=hs.idle_timeout_min):
                if s.trial or (s.voucher and s.voucher.plan.plan_type == "uptime"):
                    reason = "idle"
            s.save(update_fields=["raw_up", "raw_down", "bytes_up", "bytes_down", "rate_up_bps",
                                  "rate_down_bps", "last_activity", "seconds", "last_tick", "throttled",
                                  "down_kbps", "up_kbps", "updated"])
        if reason:
            close_session(s, reason)
            stats["ended"] += 1
    return stats


def _cache_credits(ips):
    """Proxy & cache with "cached downloads are free": bytes each device got from the box's own disk."""
    if not ips:
        return {}
    try:
        from apps.core.modules import is_enabled
        if not is_enabled("proxy"):
            return {}
        from apps.proxy.models import ProxySettings
        if not ProxySettings.get().free_cache:
            return {}
        from apps.proxy.service import take_credits
        return take_credits(ips)
    except Exception as exc:                    # noqa: BLE001 — never stop the accounting over the proxy
        log.warning("proxy credits: %s", exc)
        return {}


def expire_vouchers(now=None):
    from ..models import Voucher
    now = now or timezone.now()
    n = 0
    for v in Voucher.objects.filter(status="active", expires_at__lte=now).select_related("plan")[:2000]:
        v.status = "expired"                      # one by one: the guard logs it and takes it off the routers
        v.save(update_fields=["status", "updated"])
        n += 1
    return n
