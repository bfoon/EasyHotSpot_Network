from celery import shared_task


@shared_task(soft_time_limit=1500, time_limit=1560)
def build(pk):
    """A turn of the AI, in the AI worker. After some minutes the next job takes over, so others get their turn too."""
    from . import build as B
    from .models import Turn
    t = Turn.objects.select_related("desk__ws__repo", "desk__ws__user").filter(pk=pk, status="run").first()
    while t is not None:
        try:
            more = B.work(t) == "more"
        except Exception:
            B._end(t, "failed", "Something went wrong inside the box. Press Go on to try again.")
            raise
        if not more:
            _over(t)
            return
        from django.conf import settings
        if not settings.CELERY_TASK_ALWAYS_EAGER:
            build.delay(pk)
            return


def _over(t):
    """A turn is over: the live stream may flow again, and what was learned is worth a look."""
    from . import craft, flow
    if t.status == "wait":
        return
    flow.touch(t.desk)
    craft.after(t)


@shared_task(soft_time_limit=1200, time_limit=1230)
def flow(pk):
    """The quiet seconds are over: is the code whole, and may it go?"""
    from . import flow as W
    W.tick(pk)


@shared_task(queue="ai", soft_time_limit=1000, time_limit=1020)
def learn(desk):
    from . import craft
    from .models import Desk
    craft.learn(Desk.objects.select_related("ws__repo", "ws__user").get(pk=desk))


@shared_task(soft_time_limit=1000, time_limit=1020)
def quick(desk, j, kind, data):
    from . import mind
    from .models import Desk
    try:
        mind.quick(Desk.objects.select_related("ws__repo").get(pk=desk), j, kind, data)
    except Exception:
        mind._put(j, state="failed", text="Something went wrong inside the box.")
        raise


@shared_task
def tidy():
    """Once a day: old versions, copies of workspaces that are gone, turns nobody works on."""
    from pathlib import Path

    from django.conf import settings

    from apps.forge.models import Workspace

    from . import build as B
    from . import files as F
    from .models import Desk
    B.sweep()
    for d in Desk.objects.select_related("ws").iterator():
        F.sweep(d)
        old = list(d.turns.values_list("pk", flat=True)[200:])
        if old:
            d.turns.filter(pk__in=old).delete()
    keys = set(Workspace.objects.values_list("key", flat=True))
    top = Path(settings.DATA_DIR) / "ide"
    for p in top.iterdir() if top.is_dir() else ():
        if p.is_dir() and not p.name.startswith(".") and p.name not in keys:
            F.forget(p.name)
