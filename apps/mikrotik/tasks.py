import logging

from celery import shared_task
from django.utils import timezone

log = logging.getLogger("ehs.mikrotik")


@shared_task
def poll():
    """Once a minute: one short API login per router for its health; close sessions whose router went silent."""
    from apps.monitoring.models import MetricSample

    from .models import MikroTik
    from .services import brain, netflow, protect, routeros, vouchers
    now = timezone.now()
    out = {}
    for mt in MikroTik.objects.filter(enabled=True):
        try:
            info = routeros.probe(mt)
            for k in ("cpu", "mem", "hotspot_users"):
                MetricSample.objects.create(key=f"mt:{mt.pk.hex[:8]}:{k}", ts=now, value=float(info[k] or 0))
            out[mt.name] = "online"
        except Exception as e:
            mt.status = "offline" if "reach" in str(e) or "answer" in str(e) else "error"
            mt.error = str(e)[:300]
            mt.save(update_fields=["status", "error", "updated"])
            out[mt.name] = mt.error
        if mt.mode == "hotspot":
            brain.lost_sessions(mt, minutes=5)
        if mt.mode == "hotspot" and mt.connected and out[mt.name] == "online" and now.minute % 5 == 2:
            try:                                             # the box got a new address (DHCP): follow it
                fresh = routeros.box_address(mt)
                if fresh != mt.box_address:
                    log.warning("box address towards %s changed %s → %s: updating the router", mt.name,
                                mt.box_address, fresh)
                    routeros.connect(mt)
                    from apps.core.models import ApplianceSettings
                    ApplianceSettings.objects.update(config_dirty=True)
            except Exception as e:
                log.warning("box address check on %s: %s", mt.name, e)
        vo = vouchers.options(mt)
        if mt.mode == "hotspot" and out[mt.name] == "online":
            try:
                vouchers.read_active(mt)                     # logins the router approved itself (no accounting)
                if vouchers.needs_sync(mt) and now.minute % 5 == 0:
                    vouchers.sync(mt)                        # limits kept to what's left; used-up codes taken away
            except Exception as e:
                log.warning("vouchers on %s: %s", mt.name, e)
        if mt.flows_on and (mt.setup or {}).get("flow_mode") == "counters" and out[mt.name] == "online":
            try:
                netflow.poll_counters(mt, now)
            except Exception as e:
                log.warning("counters on %s: %s", mt.name, e)
        if mt.shield_on and out[mt.name] == "online":
            try:
                protect.harvest(mt)                          # attackers the router caught → Shield
                if now.minute % 5 == 0:
                    protect.sync_lists(mt)                   # safety net; blocks are pushed as they happen
            except Exception as e:
                log.warning("shield on %s: %s", mt.name, e)
        if (mt.balance or {}).get("wans") and out[mt.name] == "online" and now.minute % 5 == 1:
            try:                                             # a DHCP line got a new gateway: our routes follow
                from .services import balance
                moved = balance.follow(mt)
                if moved:
                    out.setdefault("balance", {})[mt.name] = moved
            except Exception as e:
                log.warning("load balancing on %s: %s", mt.name, e)
        if out[mt.name] == "online" and now.hour == 4 and now.minute == 17:
            try:                                             # the nightly security check (findings feed the advisor)
                from .services import audit as rcheck
                rcheck.check(mt)
            except Exception as e:
                log.warning("security check on %s: %s", mt.name, e)
    try:                       # the portal routers take from the box: send it again where it changed (prices, TapTap …)
        from .services import portal
        pushed = portal.push_due(reason="the box's portal changed")
        if pushed:
            out["portal"] = pushed
        for mt in MikroTik.objects.filter(enabled=True, mode="hotspot", portal_source__in=("box", "copy"), portal_guard=True):
            if out.get(mt.name) != "online" or not portal.guard_due(mt, now):
                continue
            try:                                             # the portal guard: is it still the box's portal?
                g = portal.guard(mt)
                if g in ("restored", "replaced"):
                    out.setdefault("guard", {})[mt.name] = g
            except Exception as e:
                mt.portal_state = {**(mt.portal_state or {}), "error": portal._clean_error(e),
                                   "tried": timezone.now().isoformat()}
                mt.save(update_fields=["portal_state", "updated"])
                log.warning("portal guard on %s: %s", mt.name, e)
    except Exception as e:
        log.warning("customer portals on routers: %s", e)
    return out


@shared_task
def push_blocks():
    """The box's blocklist → every protected router (only the differences travel)."""
    from django.core.cache import cache

    from .models import MikroTik
    from .services import protect
    cache.delete("mikrotik:push-blocks")
    want = protect.wanted()
    done = {}
    for mt in MikroTik.objects.filter(enabled=True, shield_on=True):
        try:
            done[mt.name] = protect.sync_lists(mt, want)
        except Exception as e:
            done[mt.name] = str(e)
    return done


@shared_task
def refresh_threats():
    from .models import MikroTik
    from .services import protect
    if not MikroTik.objects.filter(shield_on=True, shield__threats=True).exists():
        return "not used"
    n = protect.refresh_threats()
    push_blocks()
    return n


@shared_task
def flows_cleanup():
    from .services import netflow
    return netflow.cleanup()



@shared_task
def sync_vouchers(pk=None):
    """Send the routers that keep copies only what changed."""
    from django.core.cache import cache

    from .models import MikroTik
    from .services import vouchers
    cache.delete("mikrotik:voucher-sync")
    q = MikroTik.objects.filter(enabled=True, mode="hotspot")
    if pk:
        q = q.filter(pk=pk)
    out = {}
    for mt in q:
        if not vouchers.needs_sync(mt):
            continue
        try:
            r = vouchers.sync(mt)
            out[mt.name] = {k: r[k] for k in ("added", "updated", "removed", "copies")}
        except Exception as e:
            out[mt.name] = str(e)
            mt.setup = {**(mt.setup or {}), "vouchers_sync": {**(mt.setup or {}).get("vouchers_sync", {}),
                                                               "error": str(e)[:300], "at": timezone.now().isoformat()}}
            mt.save(update_fields=["setup", "updated"])
    return out


@shared_task
def push_portals(reason=""):
    """The box's customer page changed (TapTap sent a new one, another design was picked): copy it to the routers."""
    from django.core.cache import cache

    from .services import portal
    cache.delete("mikrotik:portal:push")
    return portal.push_due(reason=reason or "the box's page changed")
