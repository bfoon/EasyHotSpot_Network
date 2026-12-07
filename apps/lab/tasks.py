import logging

from celery import shared_task

log = logging.getLogger("ehs.lab")


@shared_task
def cleanup_later():
    from .services import cleanup, drill_window
    from .models import LabRun
    if LabRun.objects.filter(status="running").exists():
        return {"skipped": "a lab run is still active"}
    res = cleanup()
    log.info("lab clean-up: %s", res)
    return res
