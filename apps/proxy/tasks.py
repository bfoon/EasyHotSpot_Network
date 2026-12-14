from celery import shared_task


@shared_task
def housekeeping():
    """Old figures go; credits of devices no longer logged in go too (they cannot be used any more)."""
    from apps.hotspot.models import Session

    from .models import Credit, prune
    out = prune()
    live = set(Session.objects.filter(status="active").values_list("ip", flat=True))
    out["credits"] = Credit.objects.exclude(ip__in=live).delete()[0]
    return out
