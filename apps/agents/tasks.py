from celery import shared_task
from django.core.cache import cache


@shared_task
def tick():
    """Who watches looks, who slept long enough wakes up. No AI here."""
    from . import crew
    if cache.add("agents:tick", 1, 120):
        try:
            return crew.tick()
        finally:
            cache.delete("agents:tick")


@shared_task(soft_time_limit=2000, time_limit=2060)
def work():
    """The agents think, one after the other, in the one place of the AI worker that is for work nobody waits for."""
    from apps.ai.tasks import _Background

    from . import crew
    cache.delete("agents:kick")
    with _Background(2100) as free:
        end = crew.work() if free else "later"                   # (the next tick asks again)
    if end == "more":
        crew.kick()
    return end


@shared_task(soft_time_limit=900, time_limit=930)
def plan(pk, change=""):
    """Somebody waits for this one: it is not a background job."""
    from . import plan as P
    P.make(pk, change)


@shared_task
def tidy():
    from . import crew
    crew.tidy()
