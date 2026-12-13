"""When the box blocks or unblocks an address, every protected MikroTik follows within seconds."""
from django.core.cache import cache
from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.security.models import BlockedHost


@receiver(post_save, sender=BlockedHost)
def blocks_changed(sender, instance, **kw):
    if instance.kind != "ip":
        return
    from .models import MikroTik
    if not MikroTik.objects.filter(enabled=True, shield_on=True).exists():
        return
    if cache.add("mikrotik:push-blocks", 1, 30):           # many blocks at once → one push
        from .tasks import push_blocks
        try:
            push_blocks.apply_async(countdown=5)
        except Exception:
            cache.delete("mikrotik:push-blocks")


# ------------------------------------------------------------------ voucher copies on the routers
from django.db import transaction  # noqa: E402
from django.db.models.signals import post_delete  # noqa: E402

from apps.hotspot.models import Voucher, VoucherBatch  # noqa: E402

_USAGE_ONLY = {"used_seconds", "used_bytes", "updated"}


def _schedule_voucher_sync():
    from .models import MikroTik
    from .services.vouchers import needs_sync
    if not any(needs_sync(m) for m in MikroTik.objects.filter(enabled=True, mode="hotspot").exclude(vouchers={})):
        return
    if cache.add("mikrotik:voucher-sync", 1, 20):           # a batch of 500 codes → one sync
        from .tasks import sync_vouchers

        def go():
            try:
                sync_vouchers.apply_async(countdown=8)
            except Exception:
                cache.delete("mikrotik:voucher-sync")
        transaction.on_commit(go)


@receiver(post_save, sender=Voucher)
def voucher_saved(sender, instance, created, update_fields=None, **kw):
    if not created and update_fields is not None and set(update_fields) <= _USAGE_ONLY:
        return                                               # usage ticks: the 5-minute check keeps limits right
    _schedule_voucher_sync()


@receiver(post_delete, sender=Voucher)
def voucher_deleted(sender, instance, **kw):
    _schedule_voucher_sync()


@receiver(post_save, sender=VoucherBatch)
def batch_saved(sender, instance, created, **kw):
    if created:
        _schedule_voucher_sync()


# ------------------------------------------------------------------ configuration versions
from .models import RouterChange  # noqa: E402


@receiver(post_save, sender=RouterChange)
def router_changed(sender, instance, created, update_fields=None, **kw):
    """The box changed a router (a security fix, load balancing…) or undid it: a version within seconds."""
    from .services import versions
    if created:
        versions.capture_soon(instance.router, f"{instance.title} (by the box, asked by {instance.by})", instance.by)
    elif instance.undone_at and (not update_fields or "undone_at" in update_fields):
        versions.capture_soon(instance.router, f"Undid: {instance.title}", instance.undone_by or "admin")
