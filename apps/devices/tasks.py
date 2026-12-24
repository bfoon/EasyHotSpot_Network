from celery import shared_task


@shared_task
def ping_all_devices():
    from .services.discovery import ping_all
    return ping_all()


@shared_task
def passive_discovery():
    from .services.discovery import passive_discovery as p
    return p()


@shared_task
def backup_device_configs():
    from .models import Device
    from .services.configbackup import backup_device
    n = 0
    for d in Device.objects.exclude(backup_kind="none"):
        if backup_device(d):
            n += 1
    return n


@shared_task
def tplink_tick():
    """Every 5 minutes: is each TP-Link still there, an hourly scan, and a refresh of the oldest inventories."""
    from .services.tplink.fleet import tick
    return tick()
