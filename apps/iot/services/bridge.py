"""Other parts of the box feed the automations: CCTV events (person, vehicle, line crossed…) and box alerts
(internet line down, a device offline, a security alert)."""
import logging

log = logging.getLogger("ehs.iot")


def _on():
    try:
        from apps.core.modules import is_enabled
        return is_enabled("iot")
    except Exception:
        return False


def cctv_event(event_id):
    """Called by the CCTV for every event it makes (in the recorder's own worker threads)."""
    if not _on():
        return
    try:
        from apps.cctv.models import Event

        from . import rules
        e = Event.objects.select_related("camera", "zone").filter(pk=event_id).first()
        if not e or (e.attrs or {}).get("iot"):
            return                                       # the box's own incident pictures never start automations
        cam = e.camera
        rules.dispatch({"type": "cctv", "camera": str(cam.pk), "kind": e.kind, "armed": e.armed,
                        "zone": e.zone.name if e.zone_id and e.zone else "",
                        "ctx": {"camera": str(cam.pk), "camera_name": cam.name, "area": cam.location or "",
                                "what": e.label or e.get_kind_display(), "kind": e.kind, "event": str(e.pk),
                                "value": e.label or e.get_kind_display(),
                                "trigger": f"{cam.name}: {e.label or e.get_kind_display()}"}})
    except Exception:
        log.exception("CCTV event %s → automations", event_id)


def box_alert(level, source, title, message=""):
    """Called for every box alert (Monitoring › Alerts), except the IoT module's own."""
    if source.startswith("iot") or not _on():
        return
    try:
        from . import rules
        rules.dispatch({"type": "box", "level": level, "source": source, "title": title,
                        "ctx": {"trigger": title, "alert": title, "message": message}})
    except Exception:
        log.exception("box alert → automations")
