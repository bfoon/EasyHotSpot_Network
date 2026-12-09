from celery import shared_task


@shared_task
def collect():
    """Every minute: the box's own traffic from the agent's flow meter."""
    from . import collect as c
    return c.collect_box()


@shared_task
def rollup():
    """Every hour: hourly history from the minutes, and old rows tidied away."""
    from . import collect as c
    return {"rows": c.rollup(force=True), "pruned": c.prune()}
