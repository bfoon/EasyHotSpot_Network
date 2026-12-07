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
