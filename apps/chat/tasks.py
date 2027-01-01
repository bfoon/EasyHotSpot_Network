from celery import shared_task


@shared_task
def minute():
    """Messages whose time has come, reminders, what vanishes, calls nobody took."""
    from apps.core.modules import is_enabled

    from . import talk
    if is_enabled("files"):
        talk.minute()


@shared_task
def line():
    """The phones' open line should run while the file server is on."""
    from django.conf import settings

    from agent import client as agent
    from apps.core.modules import is_enabled

    from .line import up
    if settings.DEBUG or not is_enabled("files") or up():
        return
    for a in ("enable", "restart"):
        agent.call("service", name="ehs-line", action=a, timeout=60)


@shared_task
def think(*a):
    from . import mind
    mind.work(*a)
