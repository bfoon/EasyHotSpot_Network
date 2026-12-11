"""The AI assistant can look at the cameras: their state, what they saw (searched in plain words), and — within the
AI action policy — arm or disarm (disarming is high risk: it always waits for a person to approve)."""
from apps.ai.tools import ACT, tool


def _on():
    from apps.core.modules import is_enabled
    return is_enabled("cctv")


@tool("cctv_cameras", "CCTV: every camera with its state (online, recording, armed), the arm mode and open alarms.")
def t_cameras(ctx):
    if not _on():
        return {"error": "the CCTV module is off"}
    from .models import Camera, Event
    from .services.alarms import effective_mode
    return {"mode": effective_mode(),
            "open_alarms": Event.objects.filter(alarm=True, acknowledged_at=None, false_alarm=False).count(),
            "cameras": [{"name": c.name, "group": c.location, "status": c.status, "note": c.status_note,
                         "recording": bool((c.stats or {}).get("recording")), "record_mode": c.record_mode,
                         "armed": c.armed()} for c in Camera.objects.all()]}


@tool("cctv_search", "CCTV: search what the cameras saw, in plain words, e.g. 'person in a red shirt at the gate "
      "last night', 'white car yesterday after 6pm', 'alarms today', 'loitering this week'.",
      {"query": {"type": "string"}, "limit": {"type": "integer", "description": "default 15"}}, required=("query",))
def t_search(ctx, query, limit=15):
    if not _on():
        return {"error": "the CCTV module is off"}
    from django.utils import timezone

    from .services import search
    f = search.parse(query)
    rows, total = search.run(f, limit=max(1, min(int(limit or 15), 50)))
    return {"understood": [f"{k}: {v}" for k, v in f["chips"]], "total": total,
            "events": [{"when": timezone.localtime(e.start).strftime("%Y-%m-%d %H:%M:%S"), "camera": e.camera.name,
                        "what": e.label or e.get_kind_display(), "alarm": e.alarm, "seen": bool(e.acknowledged_at),
                        "ai_description": e.caption[:300], "match": round(s, 2)} for s, e in rows]}


@tool("cctv_arm", "CCTV: set the arm mode (disarmed, home, away, night), optionally for N minutes.",
      {"mode": {"type": "string", "enum": ["disarmed", "home", "away", "night"]},
       "minutes": {"type": "integer"}, "reason": {"type": "string"}},
      kind=ACT, risk=lambda a: "high" if a.get("mode") == "disarmed" else "low", required=("mode", "reason"),
      summary=lambda a: f"CCTV → {a.get('mode')}{' for ' + str(a.get('minutes')) + ' min' if a.get('minutes') else ''}: "
                        f"{a.get('reason', '')}"[:300])
def t_arm(ctx, mode, reason="", minutes=None):
    import datetime

    from django.utils import timezone

    from .services.alarms import set_mode
    until = timezone.now() + datetime.timedelta(minutes=int(minutes)) if minutes else None
    set_mode(mode, f"AI: {reason}"[:120], until)
    return {"ok": True, "mode": mode, "until": until.isoformat() if until else None}
