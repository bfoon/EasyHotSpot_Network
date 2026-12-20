from celery import shared_task


@shared_task
def watch_dhcp():
    """Another DHCP server on a network where the box hands out addresses?  (alerts once every 6 hours)"""
    from .address import watch_rogues
    return watch_rogues()


@shared_task
def scheduled_speedtest():
    """Network › Doctor & tools › History: test every line by itself every N hours (off by default — data costs)."""
    import datetime

    from django.utils import timezone

    from . import jobs, nettools
    from .models import NetTest, NetworkSettings
    ns = NetworkSettings.get()
    if not ns.speedtest_every:
        return "off"
    last = NetTest.objects.filter(kind="speed", source="task").first()
    if last and timezone.now() - last.created < datetime.timedelta(hours=ns.speedtest_every, minutes=-5):
        return "not yet"
    if any(jobs.running(k) for k in jobs.EXCLUSIVE):
        return "busy"
    try:
        r = nettools.speed(up=False, seconds=8, source="task")
    except nettools.ToolError as e:
        return str(e)
    return f"{r['total_down']} Mbps"
