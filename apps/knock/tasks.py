import datetime

from celery import shared_task
from django.db.models import Q
from django.utils import timezone

from . import sync
from .models import KnockAccount, KnockLink

LIVE = datetime.timedelta(minutes=10)         # a file somebody looks at
CALM = datetime.timedelta(minutes=15)


def _links():
    return KnockLink.objects.select_related("account__user", "file__blob__drive", "file__folder").filter(file__trashed_at=None)


@shared_task(soft_time_limit=280, time_limit=300)
def push(pk, force=False, tries=0):
    x = _links().filter(pk=pk).first()
    if x is None or x.locked:
        return
    if not sync.lock(pk):
        if tries < 60 and not push.app.conf.task_always_eager:
            push.apply_async((pk, force, tries + 1), countdown=5)      # the one before it is still on its way
        return
    try:
        sync.push(x, force)
    finally:
        sync.unlock(pk)


@shared_task(soft_time_limit=280, time_limit=300)
def look(pk):
    """One file, now: somebody has it open."""
    x = _links().filter(pk=pk).first()
    if x is None or not sync.lock(pk):
        return
    try:
        sync.check(x.account, [x])
    finally:
        sync.unlock(pk)


@shared_task(soft_time_limit=840, time_limit=900)
def tick():
    """Every minute: files that are open; the others every quarter of an hour."""
    from django.core.cache import cache

    from .models import KnockSettings
    if not KnockSettings.get().enabled or not cache.add("knock:tick", 1, 890):
        return
    try:
        now = timezone.now()
        due = _links().filter(Q(opened__gt=now - LIVE) | Q(checked=None) | Q(checked__lt=now - CALM)).exclude(kind="source")
        for a in KnockAccount.objects.filter(broken=False, links__in=due).distinct():
            mine = [x for x in due.filter(account=a) if sync.lock(x.pk)]
            try:
                sync.check(a, mine)
            finally:
                for x in mine:
                    sync.unlock(x.pk)
        # a worker that died while sending leaves nothing hanging
        KnockLink.objects.filter(state="busy", updated__lt=now - datetime.timedelta(minutes=8)).update(state="changed", note="It was interrupted. Send it once more.")
    finally:
        cache.delete("knock:tick")


@shared_task(soft_time_limit=280, time_limit=300)
def libraries(sha):
    """The chart and map code Hanns takes from the internet, kept here so they also work without it."""
    import requests

    from .models import KnockPlayer
    p = KnockPlayer.objects.filter(sha=sha).first()
    if p is None:
        return
    for name, url in p.libs.items():
        if name in p.code or not url.startswith(sync.LIB_HOSTS):
            continue
        same = next((x.code[name] for x in KnockPlayer.objects.exclude(pk=p.pk) if x.code.get(name) and x.libs.get(name) == url), None)
        try:
            r = None if same else requests.get(url, timeout=(8, 60), allow_redirects=False)
            if same or r.status_code == 200 and len(r.content) < 12_000_000:
                p.code[name] = same or r.content.decode("utf-8", "replace")
        except requests.RequestException:
            continue                                             # the page asks the internet itself then
    p.save(update_fields=["code", "updated"])
