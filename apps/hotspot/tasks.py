from celery import shared_task


@shared_task
def accounting_tick():
    from .services.accounting import tick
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
