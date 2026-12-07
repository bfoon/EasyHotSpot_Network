import logging

from celery import shared_task
from django.utils import timezone

log = logging.getLogger("ehs.mikrotik")


@shared_task
def poll():
    """Once a minute: one short API login per router for its health; close sessions whose router went silent."""
    from apps.monitoring.models import MetricSample

    from .models import MikroTik
    from .services import brain, routeros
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
    return out
