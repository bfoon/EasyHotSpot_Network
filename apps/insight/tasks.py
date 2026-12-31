from celery import shared_task
from django.utils import timezone


@shared_task(soft_time_limit=900, time_limit=930, queue="ai")
def write(pk, post=False):
    from . import make
    from .models import Issue
    x = Issue.objects.filter(pk=pk, status="making").select_related("user").first()
    if x is None:
        return None
    try:
        make.write(x)
    except Exception:
        Issue.objects.filter(pk=pk).update(status="failed", note="Something went wrong inside the box. Try again.")
        raise
    if x.status == "ready" and post:
        from apps.core.background import notify
        notify(x.user_id, "Your morning insight is here", True, (x.data.get("lead") or "")[:200], "/insight/", "Read it")
        if x.user.insight.mail:
            make.mail(x)
    return x.status


@shared_task
def morning():
    """Every five minutes: whose morning is due? Once a day for each person who switched it on."""
    import datetime

    from . import make, talk
    from .models import Issue, Profile
    now, n = timezone.localtime(), 0
    Issue.objects.filter(status="making", created__lt=timezone.now() - datetime.timedelta(minutes=30)).update(status="failed", note="It was never finished (the box restarted?).")
    for p in Profile.objects.filter(on=True, time__lte=now.time(), user__is_active=True).exclude(day=now.date()).select_related("user")[:20]:
        if Profile.objects.filter(pk=p.pk).exclude(day=now.date()).update(day=now.date()):
            x, mine = make.order(p.user)
            if mine:
                write.delay(str(x.pk), True)
                n += 1
    if now.hour == 3 and now.minute < 5:
        talk.tidy()
    return n
