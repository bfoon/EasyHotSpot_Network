from celery import shared_task


@shared_task
def tick():
    """Every minute: the owner's choices and the app's facts to the agent; what it did, to the owner."""
    from .services import tick as _tick
    return _tick()
