from celery import shared_task


@shared_task
def sync():
    """Every 30 s: the call server's configuration (expired vouchers lose calling, new plans gain it), the call
    log, and messages waiting for a partner site."""
    from . import core, messaging
    return {"apply": core.apply(), "calls": core.import_calls(), "relayed": messaging.retry_waiting()}


@shared_task
def partners():
    from . import core
    from . import partners as p
    out = p.refresh()
    core.apply()
    return out


@shared_task
def housekeeping():
    from . import messaging
    return {"messages": messaging.prune()}
