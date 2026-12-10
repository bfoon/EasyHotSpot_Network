from celery import shared_task


@shared_task
def watch_dhcp():
    """Another DHCP server on a network where the box hands out addresses?  (alerts once every 6 hours)"""
    from .address import watch_rogues
    return watch_rogues()
