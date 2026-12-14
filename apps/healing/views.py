"""System › Self-healing: what the box put right by itself, when it would restart, and the owner's choices."""
import datetime

from django.contrib import messages
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.utils import timezone
from django.views import View

from apps.core.models import audit, role_of

from . import services as S
from .models import HealSettings

ADMINS = ("admin", "superadmin")
VITALS = [  # key, label, unit, "restart line", higher is worse
    ("mem_avail_pct", "Memory free", "%", 7, False),
    ("memory_full60", "Swapping (time stalled)", "%", 10, True),
    ("io_full60", "Waiting for the disk", "%", 50, True),
    ("cpu_some60", "Processor busy (waiting)", "%", 90, True),
]


def _dur(sec):
    sec = int(sec or 0)
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    return f"{d} d {h} h" if d else f"{h} h {m} min" if h else f"{m} min"


ICONS = {"heal": "bi-arrow-repeat", "healed": "bi-check2-circle", "gave_up": "bi-x-octagon", "need": "bi-activity",
         "announce": "bi-alarm", "reboot": "bi-arrow-clockwise", "back": "bi-power", "cancelled": "bi-slash-circle",
         "postponed": "bi-hourglass-split", "skipped": "bi-skip-forward", "stopped": "bi-sign-stop",
         "waiting": "bi-pause-circle", "approved": "bi-hand-thumbs-up", "resumed": "bi-play-circle",
         "error": "bi-bug"}
TONE = {"healed": "ok", "back": "ok", "gave_up": "bad", "stopped": "bad", "reboot": "warn", "announce": "warn",
        "need": "warn", "heal": "warn"}


def _ts(v):
    return timezone.localtime(datetime.datetime.fromtimestamp(v, tz=datetime.timezone.utc)) if v else None


def _vitals():
    try:
        from apps.core import health
        now = (health.report(history=False) or {}).get("now") or {}
    except Exception:
        now = {}
    out = []
    for key, label, unit, line, worse_high in VITALS:
        v = now.get(key)
        if v is None:
            continue
        bad = v > line if worse_high else v < line
        out.append({"key": key, "label": label, "value": round(v, 1), "unit": unit, "line": line, "bad": bad,
                    "bar": round(max(2, min(100, v))), "mark": line})
    if now.get("temp") is not None:
        out.append({"key": "temp", "label": "Temperature", "value": now["temp"], "unit": "°C", "line": 85,
                    "bad": now["temp"] > 85, "bar": round(min(100, now["temp"])), "mark": 85})
    return out


class HealingView(View):
    def dispatch(self, request, *a, **kw):
        if role_of(request.user) not in ADMINS:
            return HttpResponseForbidden("Self-healing is for administrators")
        return super().dispatch(request, *a, **kw)

    def get(self, request):
        s = HealSettings.get()
        st = S.status(fresh=True)
        pol, p, need = st.get("policy") or {}, st.get("pending"), st.get("need")
        units = sorted((st.get("units") or {}).items(), key=lambda kv: (not kv[1].get("critical"), kv[1].get("name", kv[0])))
        rows = list(s.schedules or []) + [{"days": [], "at": ""}] * max(1, 3 - len(s.schedules or []))
        return render(request, "healing/index.html", {
            "title": "Self-healing", "s": s, "st": st, "p": p, "need": need, "units": units,
            "pending_at": _ts(p["at"]) if p else None, "pending_epoch": int(p["at"]) if p else 0,
            "earliest": _ts(st.get("earliest")), "can_auto_now": (st.get("earliest") or 0) <= (st.get("now") or 0),
            "uptime": st.get("uptime"), "last_restart": st.get("last_restart"),
            "last_restart_at": _ts((st.get("last_restart") or {}).get("at")),
            "cancel_until": _ts(st.get("cancel_until")) if (st.get("cancel_until") or 0) > (st.get("now") or 0) else None,
            "log": [dict(e, when=_ts(e["at"]), icon=ICONS.get(e.get("kind"), "bi-dot"), tone=TONE.get(e.get("kind"), ""))
                    for e in reversed(st.get("log") or [])][:40],
            "uptime_text": _dur(st.get("uptime")),
            "waited_text": _dur((st.get("now") or 0) - (need or {}).get("since", st.get("now") or 0)),
            "modes": HealSettings.MODES, "gaps": HealSettings.GAPS, "rows": rows, "days": list(enumerate(S.DAYS)),
            "plans": [S.describe(x) for x in s.schedules or []], "vitals": _vitals(),
            "quiet_hour": S.quietest_hour(s), "customers": pol.get("customers"), "calls": pol.get("calls"),
            "quiet_now": pol.get("quiet"), "holds": st.get("holds") or [],
        })

    def post(self, request):
        a = request.POST.get("action")
        s = HealSettings.get()
        try:
            if a == "settings":
                if request.POST.get("mode") in dict(HealSettings.MODES):
                    s.mode = request.POST["mode"]
                gap = int(request.POST.get("gap_hours") or s.gap_hours)
                s.gap_hours = gap if gap in dict(HealSettings.GAPS) else s.gap_hours
                s.countdown_minutes = max(1, min(30, int(request.POST.get("countdown_minutes") or 5)))
                s.quiet_customers = max(0, min(500, int(request.POST.get("quiet_customers") or 0)))
                s.max_wait_hours = max(0, min(24, int(request.POST.get("max_wait_hours") or 6)))
                s.tell_taptap = request.POST.get("tell_taptap") == "on"
                s.save()
                audit(request, "healing-settings", None, mode=s.mode, gap=s.gap_hours)
                S.push(s)
                messages.success(request, "Saved. The box follows your choices at once.")
            elif a == "schedules":
                s.schedules = S.parse_schedules(request.POST)
                s.save()
                audit(request, "healing-schedules", None, plans=[S.describe(x) for x in s.schedules])
                S.push(s)
                messages.success(request, "Planned restarts saved: " + (", ".join(S.describe(x) for x in s.schedules)
                                                                         or "none"))
            elif a == "restart_now":
                audit(request, "healing-restart-now", None)
                S.action("restart_now", user=request.user)
                messages.warning(request, "Restarting the box now — it is back in about two minutes. Paid customers "
                                          "are let back in by themselves.")
            elif a == "restart_in":
                S.action("restart_at", minutes=int(request.POST.get("minutes") or 5), user=request.user)
                messages.info(request, "Restart planned.")
            elif a in ("postpone", "cancel", "resume", "approve", "approve_quiet"):
                S.action(a, minutes=int(request.POST.get("minutes") or 60), user=request.user)
                audit(request, f"healing-{a}", None)
                messages.info(request, {"postpone": "Postponed.", "cancel": "Cancelled — no automatic restart for 6 hours.",
                                        "resume": "Automatic restarts are allowed again.",
                                        "approve": "Approved — the box restarts after the countdown.",
                                        "approve_quiet": "Approved — the box restarts at the next quiet moment."}[a])
            elif a == "service":
                unit = request.POST.get("unit", "")
                S.restart_service(unit)
                audit(request, "healing-service", None, unit=unit)
                messages.success(request, "Restarting it — the list shows it running within a minute.")
        except (S.HealError, ValueError) as e:
            messages.error(request, f"The box could not do that: {e}")
        return redirect("/system/healing/")


class StatusView(View):
    """For the countdown on the page and the top bar."""

    def get(self, request):
        if role_of(request.user) not in ADMINS:
            return HttpResponseForbidden()
        st = S.status()
        p = st.get("pending")
        return JsonResponse({"pending": {"at": p["at"], "why": p.get("why", ""), "kind": p.get("kind")} if p else None,
                             "need": st.get("need"), "now": st.get("now")})


urlpatterns = [path("", HealingView.as_view()), path("status/", StatusView.as_view())]
