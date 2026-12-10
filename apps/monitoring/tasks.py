from celery import shared_task


@shared_task
def collect_system():
    from .services import collect_system as c
    return c()


@shared_task
def collect_wan_state():
    from .services import collect_wan_state as c
    return c()


@shared_task
def rollup_and_prune():
    from .services import rollup_and_prune as r
    return r()


@shared_task
def watch_health():
    """Sleeps, freezes and sudden stops the agent's health watch saw become alerts (once each)."""
    from apps.core.health import alert_new
    return alert_new()
