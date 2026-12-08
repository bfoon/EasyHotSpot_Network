"""
What the box changes by itself, TapTap hears about within seconds.

A MikroTik's vouchers reach TapTap through TapTap's full sync (every 30 minutes by default). An EasyHotSpot box
also makes and sells vouchers on its own: batches made on the web page or with `ehs`, the shop counter, resellers,
mobile-money sales, the phone app. So every heartbeat carries ``uv``: the time (ms) of the box's last voucher
change that did NOT come from TapTap. When it moves, TapTap (core/ehs_sync.py in bfoon/taptap) starts a sync at
once and files the box's batches as TapTap batches, with their price. Right after such a change the box also checks
in early (a few seconds) instead of waiting for its next heartbeat.

Changes TapTap made itself (Link scripts, its API login through the tunnel) are run inside ``from_taptap()`` and
never bump the version: otherwise every voucher TapTap sends would make TapTap sync again.
"""
import contextlib
import contextvars
import logging
import time

from django.core.cache import cache

log = logging.getLogger("ehs.taptap")
VERSION_KEY = "taptap:uv"
NUDGE_KEY = "taptap:uv:nudge"
_by_taptap = contextvars.ContextVar("ehs_change_by_taptap", default=False)


@contextlib.contextmanager
def from_taptap():
    """Everything inside is TapTap's own doing (a Link script, a command over its API login)."""
    token = _by_taptap.set(True)
    try:
        yield
    finally:
        _by_taptap.reset(token)


def by_taptap():
    return _by_taptap.get()


def version():
    """The value sent as ``uv`` in the heartbeat (0 until the box changes a voucher itself)."""
    try:
        return int(cache.get(VERSION_KEY) or 0)
    except (TypeError, ValueError):
        return 0


def vouchers_changed(reason=""):
    """Call after the box itself created, removed or switched vouchers. Safe to call often and from anywhere."""
    if by_taptap():
        return False
    try:
        cache.set(VERSION_KEY, max(int(time.time() * 1000), version() + 1), None)
    except Exception:              # the cache is a convenience here: never fail a sale over it
        log.debug("could not note a voucher change", exc_info=True)
        return False
    try:
        from django.db import transaction
        transaction.on_commit(_nudge)
    except Exception:
        _nudge()
    return True


def _nudge():
    """Check in with TapTap in a few seconds (once, however many vouchers changed together)."""
    from django.conf import settings
    if getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False):
        return                     # no worker (development / tests): the regular heartbeat carries it
    try:
        from .models import TapTapLink
        link = TapTapLink.get()
        if not (link.enabled and link.token) or not cache.add(NUDGE_KEY, 1, timeout=5):
            return
        from .tasks import taptap_heartbeat
        taptap_heartbeat.apply_async(countdown=3)
    except Exception:
        log.debug("could not schedule an early TapTap check-in", exc_info=True)


def connect_signals():
    """Vouchers made or deleted one by one (shop counter, payments, phone app, admin pages)."""
    from django.db.models.signals import post_delete, post_save, pre_save

    from apps.hotspot.models import Voucher

    watched = {"status", "code", "plan", "plan_id", "price", "limit_uptime", "limit_bytes"}

    def before(sender, instance, raw=False, update_fields=None, **kw):
        instance._ehs_inventory_before = None
        if raw or not instance.pk or by_taptap():
            return
        if update_fields is not None and not watched & set(update_fields):
            return                 # accounting writes the usage counters every 20 s: nothing TapTap lists
        old = Voucher.objects.filter(pk=instance.pk).values("status", "code", "plan_id", "price", "limit_uptime",
                                                             "limit_bytes").first()
        instance._ehs_inventory_before = old

    def after(sender, instance, created=False, raw=False, update_fields=None, **kw):
        if raw or by_taptap():
            return
        if created:
            vouchers_changed("voucher created")
            return
        old = getattr(instance, "_ehs_inventory_before", None)
        instance._ehs_inventory_before = None
        if not old:
            return
        # what TapTap shows of a voucher: on/off, its code, plan, price and limits (not the live usage counters)
        was_off, is_off = old["status"] == "disabled", instance.status == "disabled"
        if (was_off != is_off or old["code"] != instance.code or old["plan_id"] != instance.plan_id
                or old["price"] != instance.price or old["limit_uptime"] != instance.limit_uptime
                or old["limit_bytes"] != instance.limit_bytes):
            vouchers_changed("voucher changed")

    def gone(sender, instance, **kw):
        if not by_taptap():
            vouchers_changed("voucher deleted")

    # weak=False: these are local functions, a weak reference would let them be collected (and never run)
    pre_save.connect(before, sender=Voucher, dispatch_uid="ehs-taptap-uv-pre", weak=False)
    post_save.connect(after, sender=Voucher, dispatch_uid="ehs-taptap-uv-post", weak=False)
    post_delete.connect(gone, sender=Voucher, dispatch_uid="ehs-taptap-uv-del", weak=False)
