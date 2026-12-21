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


@shared_task
def app_fetch(force=False):
    """The owner pressed “Get the newest app”: download it from GitHub, the page shows how it went."""
    from .services import app
    app.set_fetch_state(state="running")
    try:
        cur, changed = app.fetch(force=bool(force))
    except app.AppError as e:
        app.set_fetch_state(state="failed", message=str(e))
        return {"ok": False, "error": str(e)}
    msg = (f"Phones now get version {cur.get('version') or cur['sha256'][:12]} ({cur['mb']} MB)." if changed
           else "The box already has the newest app.")
    app.set_fetch_state(state="done", message=msg, changed=changed)
    return {"ok": True, "changed": changed}


@shared_task
def app_refresh():
    """Once a day: a newer SOS app on GitHub replaces the one phones download (module on, setting on)."""
    from apps.core.modules import is_enabled

    from .models import SosSettings
    from .services import app
    if not is_enabled("panic") or not SosSettings.get().app_auto:
        return "off"
    try:
        _, changed = app.fetch()
    except app.AppError as e:
        return f"not now: {e}"
    return "updated" if changed else "up to date"
