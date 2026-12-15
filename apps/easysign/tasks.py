from celery import shared_task


@shared_task(ignore_result=True)
def tick():
    """Each minute: seal what happened into a block, finish a document whose last signature came in (should making
    its PDF have failed), and talk to the other EasySign servers through TapTap when due."""
    import logging

    from . import ledger, sentinel, service
    from .models import Envelope
    log = logging.getLogger(__name__)
    ledger.seal()
    for env in Envelope.objects.filter(status="sent"):
        if not env.signers.exclude(status="signed").exists():
            try:
                service.complete(env)
            except Exception as e:                       # noqa: BLE001 — tried again next minute
                log.warning("EasySign: finishing %s failed: %s", env.ref, e)
    if sentinel.due():
        try:
            return sentinel.sync()
        except Exception as e:                           # noqa: BLE001
            log.warning("EasySign: sentinel sync failed: %s", e)
    return None


@shared_task(ignore_result=True)
def check():
    """Hourly: recompute the whole ledger; anything that does not add up becomes an alarm (and goes to TapTap)."""
    from . import ledger
    return ledger.verify()
