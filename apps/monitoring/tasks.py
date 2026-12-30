from celery import shared_task


@shared_task
def collect_system():
    from .services import collect_system as c
    out = c()
    from apps.explore import load
    try:
        load.tick()                            # which program used the processor
    except Exception:                          # noqa: BLE001 - the measurements never wait for it
        load.log.exception("who uses the processor")
    return out


@shared_task
def collect_wan_state():
    from .services import collect_wan_state as c
    return c()


@shared_task
def rollup_and_prune():
    from .services import rollup_and_prune as r
    out = r()
    from apps.explore.load import rollup
    rollup()
    return out


@shared_task
def watch_health():
    """Sleeps, freezes and sudden stops the agent's health watch saw become alerts (once each)."""
    from apps.core.health import alert_new
    return alert_new()
