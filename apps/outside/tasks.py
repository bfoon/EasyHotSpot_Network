from celery import shared_task


@shared_task
def tick():
    """Every two minutes: closes the door when its time is over."""
    from . import door
    return door.tick()
