"""The AI assistant can see the sensors, doors and incidents, today's attendance — and, within the AI action policy,
open a door or switch a device (always waits for a person's approval) and acknowledge incidents."""
from apps.ai.tools import ACT, tool


def _on():
    from apps.core.modules import is_enabled
    return is_enabled("iot")


@tool("iot_devices", "Sense: every sensor and device (doors, motion, smoke, water, switches, locks, attendance "
      "terminals) with its state, area, whether it is in alarm, online, and the arm mode.")
def t_devices(ctx):
    if not _on():
        return {"error": "the IoT module is off"}
    from .catalog import say
    from .models import Thing
    from .services.arming import mode
    return {"mode": mode(), "devices": [
        {"name": t.name, "kind": t.get_kind_display(), "area": t.area, "alarm": t.alarm_active, "online": t.online(),
         "state": {p: say(p, v) for p, v in (t.state or {}).items()}} for t in Thing.objects.filter(enabled=True)[:300]]}


@tool("iot_incidents", "Sense: the latest incidents (doors opened while armed, smoke, panic, automations) with "
      "whether someone has seen them.", {"limit": {"type": "integer", "description": "default 15"}})
def t_incidents(ctx, limit=15):
    if not _on():
        return {"error": "the IoT module is off"}
    from django.utils import timezone

    from .models import Incident
    return {"incidents": [{"when": timezone.localtime(i.created).strftime("%Y-%m-%d %H:%M:%S"), "title": i.title,
                           "level": i.level, "area": i.area, "seen_by": i.acknowledged_by or None,
                           "cameras": [c.name for c in i.cameras.all()]}
                          for i in Incident.objects.all()[:max(1, min(int(limit or 15), 50))]]}


@tool("attendance_today", "Attendance: who is in, who is late (minutes), who is absent today, with first-in and "
      "last-out times.")
def t_attendance(ctx):
    if not _on():
        return {"error": "the IoT module is off"}
    from django.utils import timezone

    from .services.attendance import day_sheet, summary
    rows = day_sheet()
    t = lambda d: timezone.localtime(d).strftime("%H:%M") if d else None  # noqa: E731
    return {"summary": summary(rows), "people": [
        {"name": r["person"].name, "department": r["person"].department, "status": r["status"], "late_min": r["late"],
         "first_in": t(r["first_in"]), "last_out": t(r["last_out"]), "hours": r["hours"]} for r in rows[:200]]}


@tool("iot_command", "Sense: open a door or gate, switch a light / plug / siren on or off, lock or unlock.",
      {"device": {"type": "string", "description": "device name"},
       "command": {"type": "string", "enum": ["on", "off", "open", "lock", "unlock"]},
       "reason": {"type": "string"}}, kind=ACT, risk=lambda a: "high", required=("device", "command", "reason"),
      summary=lambda a: f"{a.get('device')} → {a.get('command')}: {a.get('reason', '')}"[:300])
def t_command(ctx, device, command, reason=""):
    from .gateways import command as send
    from .models import Thing
    t = Thing.objects.filter(name__iexact=device, enabled=True).first() or \
        Thing.objects.filter(name__icontains=device, enabled=True).first()
    if not t:
        return {"error": f"no device called {device}"}
    return {"ok": True, "result": send(t, command)}
