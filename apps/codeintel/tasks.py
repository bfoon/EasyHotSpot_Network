import datetime

from celery import shared_task
from django.utils import timezone


def _repo(pk):
    from apps.forge.models import Repo
    return Repo.objects.filter(pk=pk, is_config=False).first()


@shared_task(soft_time_limit=1500, time_limit=1560)
def look(repo_id, trigger="hand", by=""):
    """Read a project's code and compare with the last time."""
    from .services import scan
    r = _repo(repo_id)
    if r is None or scan.progress(r).get("state") == "running":
        return None
    sc = scan.run(r, trigger=trigger, by=by)
    return sc.status if sc else None


@shared_task(soft_time_limit=420, time_limit=450)
def knock(repo_id, app_id, by=""):
    """The careful break-in on one of the project's own running apps."""
    from apps.docker.models import WebApp
    from .services import probe, scan
    r = _repo(repo_id)
    app = WebApp.objects.filter(pk=app_id, repo=r).first() if r else None
    if app is None or scan.progress(r).get("state") == "running":
        return None
    return probe.run(r, app, by).status


@shared_task
def after_push(repo_id):
    """After a push to the main branch: only when the main branch really moved."""
    from apps.core.modules import is_enabled
    from apps.forge.services import git as G
    from .models import CodeScan, CodeSettings
    r = _repo(repo_id)
    if r is None or not is_enabled("codeintel") or not CodeSettings.get().on_push:
        return None
    sha = G.resolve(r, r.default_branch)
    last = CodeScan.objects.filter(repo=r, kind="code").first()
    if not sha or last and last.sha == sha:
        return None
    return look(repo_id, "push")


@shared_task
def round():                                                   # noqa: A001
    """Every 10 minutes: one project that was never looked at, or not for a week (new holes become known without a push)."""
    from apps.core.modules import is_enabled
    from apps.forge.models import Repo
    from .models import CodeScan, CodeSettings
    s = CodeSettings.get()
    if not is_enabled("forge") or not (s.on_push or s.weekly):
        return None
    CodeScan.objects.filter(status__in=("running", "waiting"), created__lt=timezone.now() - datetime.timedelta(hours=1)).update(status="failed", error="It never finished (the box restarted?)", finished=timezone.now())
    week = timezone.now() - datetime.timedelta(days=7)
    for r in Repo.objects.filter(is_config=False).exclude(last_push=None, mirror_url="").order_by("created"):
        last = CodeScan.objects.filter(repo=r, kind="code").only("created", "status").first()
        if last is None and s.on_push or last is not None and s.weekly and last.created < week:
            look.delay(str(r.pk), "week" if last else "first")
            return r.name
    return None
