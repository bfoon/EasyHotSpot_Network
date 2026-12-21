"""Community emergency in the background: delivery beyond the app, voice notes into Talk, the 24-hour cleaning."""
from celery import shared_task


@shared_task
def deliver(alert_id):
    from .models import Alert
    from .services import reach
    a = Alert.objects.filter(pk=alert_id).first()
    return reach.deliver(a) if a is not None else None


@shared_task
def voice_to_talk(voice_id):
    from .models import VoiceNote
    from .services import reach
    v = VoiceNote.objects.filter(pk=voice_id).first()
    return reach.deliver_voice(v) if v is not None else 0


@shared_task
def relay_end(alert_id):
    from .models import Alert
    from .services import reach
    a = Alert.objects.filter(pk=alert_id).first()
    return reach.to_partners(a) if a is not None and a.source == "app" else 0


@shared_task
def purge():
    """Every 10 minutes, even with the module off: voice notes and exact spots older than 24 hours are deleted."""
    from .services import voice
    return voice.purge()


@shared_task
def tidy():
    """Alerts nobody closed end by themselves; the pulse file is rewritten (after a restart)."""
    from .services import core
    n = core.auto_end()
    core.pulse(bump=False)
    return n
