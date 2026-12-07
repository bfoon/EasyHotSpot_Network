from celery import shared_task


@shared_task
def tick():
    from .services import tick as _tick
    return _tick()
