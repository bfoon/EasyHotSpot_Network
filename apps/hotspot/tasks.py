from celery import shared_task


@shared_task
def accounting_tick():
    import time

    from django.core.cache import cache

    from .services.accounting import tick
    cache.set("ehs:tick:fast", time.time(), 3600)     # Box health: "hotspot jobs run on time"
    return tick()


@shared_task
def reconcile_kernel():
    from .services.auth import sync_kernel
    from apps.core.services.apply import expire_unconfirmed
    expire_unconfirmed()
    return sync_kernel()


@shared_task
def expire_vouchers():
    from .services.accounting import expire_vouchers as ev
    return ev()


@shared_task
def bindings_tick():
    """Hotspot › IP bindings: starts, daily hours, reminders and ends — every minute."""
    from .services.bindings import tick
    return tick()
