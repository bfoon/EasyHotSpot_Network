from celery import shared_task


@shared_task
def look():
    """Every minute: the photos that came in."""
    from . import looks
    return looks.some()


@shared_task
def words():
    from . import looks
    return looks.tell()
