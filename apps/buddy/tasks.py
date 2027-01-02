import datetime

from celery import shared_task
from django.contrib.auth import get_user_model
from django.utils import timezone


@shared_task(soft_time_limit=280, time_limit=300)
def think(user_id, job, text, page):
    """One question for the model (in the AI worker: accounting never waits for it)."""
    from . import mind
    u = get_user_model().objects.filter(pk=user_id, is_active=True).first()
    if u is None:
        return
    try:
        mind.think(u, job, text, page)
    except Exception:
        mind.put(job, state="done", text="Something tripped me up. Try again.", mood="sad")
        raise


@shared_task(soft_time_limit=420, time_limit=440)
def press(paper_id):
    from . import news
    from .models import Paper
    p = Paper.objects.filter(pk=paper_id, status="printing").select_related("user").first()
    if p is None:
        return None
    try:
        return news.write(p).status
    except Exception:
        p.status, p.note = "failed", "The printing press jammed. Try again."
        p.save()
        raise


@shared_task
def morning():
    """Every five minutes: whose newspaper is due? At most one a day for each person."""
    from . import news, notices
    from .models import BuddyPerson, BuddySettings, Paper
    b = BuddySettings.get()
    Paper.objects.filter(status="printing", created__lt=timezone.now() - datetime.timedelta(minutes=20)).update(status="failed", note="It was never finished (the box restarted?).")
    Paper.objects.filter(side="busy", updated__lt=timezone.now() - datetime.timedelta(minutes=8)).update(side="")
    if not b.enabled or not b.news:
        return 0
    now, n = timezone.localtime(), 0
    for p in BuddyPerson.objects.filter(paper_time__isnull=False, paper_time__lte=now.time(), user__is_active=True).exclude(paper_day=now.date()).select_related("user")[:20]:
        if BuddyPerson.objects.filter(pk=p.pk).exclude(paper_day=now.date()).update(paper_day=now.date()) and (p.topics or (p.paper or {}).get("split") or any(x["kind"] != "box" for x in (p.paper or {}).get("side", [])) or notices.from_meetings(p.user, notices.clean(p.paper))):
            press.delay(str(news.order(p.user, p.topics, mail=bool(((p.paper or {}).get("mail") or {}).get("on"))).pk))
            n += 1
    return n


@shared_task(soft_time_limit=240, time_limit=260)
def press_side(paper_id):
    from . import news
    from .models import Paper
    p = Paper.objects.filter(pk=paper_id, side="busy").select_related("user").first()
    return news.side(p) and True if p else None
