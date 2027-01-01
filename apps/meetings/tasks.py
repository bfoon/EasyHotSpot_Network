from celery import shared_task


@shared_task
def write(mid):
    """New lines go into the minutes, while people talk."""
    from . import write as pen
    pen.work(mid)


@shared_task
def close(mid):
    """The meeting is over: the last lines, then everything once more in order."""
    from . import write as pen
    pen.close(mid)


@shared_task
def draft(tid, p):
    """Somebody pressed Summarize, Correct the English, Suggest notes…"""
    from . import draft as d
    d.work(tid, p)


@shared_task
def think(*a):
    from . import write as pen
    pen.answer(*a)


@shared_task(soft_time_limit=7000, time_limit=7200)
def get_ears(model):
    from . import ears
    ears.install(model)


@shared_task
def minute():
    """Meetings nobody finished, and reminders for what comes."""
    from apps.core.modules import is_enabled
    if is_enabled("files"):
        from . import write as pen
        pen.minute()


@shared_task
def listen():
    """The ears run while speech becomes text on this box."""
    from . import ears
    ears.watch()
