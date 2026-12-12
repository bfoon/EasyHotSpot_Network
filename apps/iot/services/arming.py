"""One arm mode for the whole box: the CCTV's (Disarmed / Home / Away / Night) when the CCTV module is on — so arming
the cameras arms the sensors too, schedules and PIN included — and the IoT module's own otherwise."""
from django.utils import timezone

MODES = ("disarmed", "home", "away", "night")


def _cctv_on():
    from apps.core.modules import is_enabled
    return is_enabled("cctv")


def mode():
    if _cctv_on():
        try:
            from apps.cctv.services.alarms import effective_mode
            return effective_mode()
        except Exception:
            pass
    from ..models import IotSettings
    return IotSettings.get().arm_mode


def set_mode(new, who="", minutes=None):
    if new not in MODES:
        raise ValueError("unknown mode")
    until = timezone.now() + timezone.timedelta(minutes=int(minutes)) if minutes else None
    if _cctv_on():
        from apps.cctv.services.alarms import set_mode as cctv_set
        cctv_set(new, who, until)
    from ..models import IotSettings
    s = IotSettings.get()
    IotSettings.objects.filter(pk=s.pk).update(arm_mode=new, arm_changed_at=timezone.now(), arm_changed_by=who[:120])
    announce(new, who)
    return new


def announce(new, who=""):
    """Automations that start on arming / disarming (also called by the minute job when the CCTV pages or a
    schedule changed the mode)."""
    from django.core.cache import cache
    if cache.get("iot:lastmode") == new:
        return
    cache.set("iot:lastmode", new, None)
    try:
        from . import rules
        rules.dispatch({"type": "arm", "mode": new, "by": who})
    except Exception:
        pass
