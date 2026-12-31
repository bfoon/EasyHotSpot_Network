import datetime

from celery import shared_task
from django.utils import timezone


@shared_task(soft_time_limit=1500, time_limit=1560)
def think(pk):
    """A question about a file, on the AI worker. Somebody waits for it."""
    from billiard.exceptions import SoftTimeLimitExceeded

    from .mind import run
    from .models import Turn
    try:
        run(pk)
    except SoftTimeLimitExceeded:
        t = Turn.objects.filter(pk=pk, status="run").first()
        if t:
            t.status = "fail"
            t.keep(error="That took too long. Ask about a smaller part of the file.")


@shared_task(soft_time_limit=400, time_limit=430)
def formula(job):
    """A formula from words, for the Formula builder."""
    from .words import work
    work(job)


@shared_task(queue="ai", soft_time_limit=200, time_limit=230)
def warm(model):
    """The box's model is loaded and has read the instructions before the first formula is asked for."""
    from apps.ai import local
    from apps.ai.models import AiSettings

    from .words import PLACE
    try:
        local.stream(AiSettings.get().local_quick_model or model, [{"role": "user", "content": "The table:"}], system=PLACE, options={"num_predict": 1})
    except local.LocalError:
        pass


@shared_task
def tidy():
    """Talks nobody touched for 90 days go; a question whose worker died does not hang for ever."""
    from .models import Talk, Turn
    now = timezone.now()
    for t in Turn.objects.filter(status="run", created__lt=now - datetime.timedelta(hours=1)):
        t.status = "fail"
        t.keep(error="The box was restarted meanwhile. Ask once more.")
    return Talk.objects.filter(updated__lt=now - datetime.timedelta(days=90)).delete()[0]
