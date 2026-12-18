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
from .models import HealSettings, RouterHeal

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
         "error": "bi-bug", "plan": "bi-signpost-split", "done": "bi-check2-all", "alert": "bi-exclamation-triangle",
         "not_back": "bi-plug", "failed": "bi-x-octagon", "agent": "bi-arrow-clockwise",
         "doctor": "bi-heart-pulse", "doctor-fixed": "bi-magic"}
TONE = {"healed": "ok", "back": "ok", "gave_up": "bad", "stopped": "bad", "reboot": "warn", "announce": "warn",
        "need": "warn", "heal": "warn", "done": "ok", "plan": "warn", "not_back": "bad", "failed": "bad", "alert": "warn",
        "agent": "warn", "doctor": "bad", "doctor-fixed": "ok"}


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


def _router_rows(rt, now):
    """Each router as the page shows it: a tone, one line, its vitals and its controls."""
    from apps.mikrotik.services.routeros import uptime_seconds
    out = []
    for r in rt["routers"]:
        mt, rh, st = r["mt"], r["rh"], r["rh"].state
        p, need, reb = r["pending"], r["need"], r["rebooting"]
        if reb:
            tone, line = "busy", f"restarting since {_ts(reb['at']):%H:%M} (over its {reb.get('via', 'API')})"
        elif p and p.get("kind") == "sequence" and rt["plan"].get("order") == "box_first" \
                and not rt["plan"].get("box_done"):
            tone, line = "pending", "restarts right after the box"
        elif p:
            tone, line = "pending", f"restarts at {_ts(p['at']):%H:%M}"
        elif need:
            tone, line = "warn", "needs a restart " + ("now" if need["level"] == "now" else "soon")
        elif mt.status != "online":
            tone, line = "bad", "not answering"
        elif r["alerts"]:
            tone, line = "info", "needs a look (not a restart)"
        else:
            tone, line = "ok", f"well · up {_dur(r['up'])}" if r["up"] else "well"
        last = r["last"]
        rows = list(rh.schedules or []) + [{"days": [], "at": ""}] * max(1, 2 - len(rh.schedules or []))
        after_box = line == "restarts right after the box"
        out.append({**r, "tone": tone, "line": line, "key": mt.pk.hex[:8], "after_box": after_box,
                    "pending_at": _ts(p["at"]) if p else None, "pending_epoch": int(p["at"]) if p else 0,
                    "earliest_at": _ts(r["earliest"]) if r["earliest"] and r["earliest"] > now else None,
                    "last_at": _ts(last["at"]) if last else None, "last_down": _dur(last.get("down")) if last else "",
                    "radius_ago": _dur(now - mt.last_radius.timestamp()) if mt.last_radius else None,
                    "up_text": _dur(uptime_seconds(mt.uptime)) if uptime_seconds(mt.uptime) is not None else "—",
                    "cancel_at": _ts(r["cancel_until"]) if r["cancel_until"] else None,
                    "alert_rows": [x for x in (need or {}).get("reasons", [])],
                    "rows": rows, "plans": [S.describe(x) for x in rh.schedules or []]})
    return out


def _box_line(st, need, p):
    if st.get("error"):
        return "bad", "its agent doesn't answer"
    if p:
        return "pending", f"restarts at {_ts(p['at']):%H:%M}"
    if need:
        return "warn", "needs a restart " + ("now" if need.get("level") == "now" else "soon")
    return "ok", f"well · up {_dur(st.get('uptime'))}"


def _plan_steps(plan, rows, st):
    """The restart in sequence, step by step, for the page."""
    if not plan:
        return []
    names = {str(r["mt"].pk): r["mt"].name for r in rows}
    rsteps = [{"who": names.get(pk, "a router"), "icon": "bi-router",
               "state": "done" if pk in plan.get("routers_done", []) else
               "busy" if next((r for r in rows if str(r["mt"].pk) == pk and r["rebooting"]), None) else "waiting"}
              for pk in plan.get("routers", [])]
    bstep = {"who": "The box", "icon": "bi-hdd-network",
             "state": "skipped" if plan.get("box_skipped") else "done" if plan.get("box_done") else
             "busy" if st.get("pending") else "waiting"}
    return [bstep] + rsteps if plan.get("order") == "box_first" else rsteps + [bstep]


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
        from . import routers as RT
        now = (st.get("now") or 0) or timezone.now().timestamp()
        rt = RT.overview(st)
        rrows = _router_rows(rt, now)
        box_tone, box_line = _box_line(st, need, p)
        log = [dict(e, where="box") for e in (st.get("log") or [])] + \
              [dict(e, where="router") for e in (s.router_log or [])]
        log.sort(key=lambda e: e.get("at", 0), reverse=True)
        return render(request, "healing/index.html", {
            "title": "Self-healing", "s": s, "st": st, "p": p, "need": need, "units": units,
            "pending_at": _ts(p["at"]) if p else None, "pending_epoch": int(p["at"]) if p else 0,
            "earliest": _ts(st.get("earliest")), "can_auto_now": (st.get("earliest") or 0) <= (st.get("now") or 0),
            "uptime": st.get("uptime"), "last_restart": st.get("last_restart"),
            "last_restart_at": _ts((st.get("last_restart") or {}).get("at")),
            "cancel_until": _ts(st.get("cancel_until")) if (st.get("cancel_until") or 0) > (st.get("now") or 0) else None,
            "log": [dict(e, when=_ts(e["at"]), icon=ICONS.get(e.get("kind"), "bi-dot"), tone=TONE.get(e.get("kind"), ""))
                    for e in log][:50],
            "routers": rrows, "verdict": rt["verdict"], "plan": rt["plan"], "box_tone": box_tone, "box_line": box_line,
            "steps": _plan_steps(rt["plan"], rt["routers"], st), "router_modes": RouterHeal.MODES,
            "sequences": HealSettings.SEQUENCES,
            "uptime_text": _dur(st.get("uptime")),
            "waited_text": _dur((st.get("now") or 0) - (need or {}).get("since", st.get("now") or 0)),
            "modes": HealSettings.MODES, "gaps": HealSettings.GAPS, "rows": rows, "days": list(enumerate(S.DAYS)),
            "plans": [S.describe(x) for x in s.schedules or []], "vitals": _vitals(),
            "quiet_hour": S.quietest_hour(s), "customers": pol.get("customers"), "calls": pol.get("calls"),
            "quiet_now": pol.get("quiet"), "holds": st.get("holds") or [],
            **_web(),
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
                if request.POST.get("sequence") in dict(HealSettings.SEQUENCES):
                    s.sequence = request.POST["sequence"]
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
            elif a in ("router", "router_settings"):
                from apps.mikrotik.models import MikroTik

                from . import routers as RT
                mt = MikroTik.objects.filter(pk=request.POST.get("router")).first()
                if mt is None:
                    raise ValueError("that router is gone")
                if a == "router_settings":
                    rh = RT.heal_for(mt)
                    if request.POST.get("mode") in dict(RouterHeal.MODES):
                        rh.mode = request.POST["mode"]
                    gap = int(request.POST.get("gap_hours") or rh.gap_hours)
                    rh.gap_hours = gap if gap in dict(HealSettings.GAPS) else rh.gap_hours
                    rh.schedules = S.parse_schedules(request.POST, prefix=f"r{mt.pk.hex[:8]}_")
                    rh.save()
                    audit(request, "healing-router-settings", mt, mode=rh.mode, gap=rh.gap_hours,
                          plans=[S.describe(x) for x in rh.schedules])
                    messages.success(request, f"{mt.name}: saved.")
                else:
                    op = request.POST.get("op", "")
                    RT.action(mt, op, minutes=int(request.POST.get("minutes") or 5), user=request.user)
                    audit(request, f"healing-router-{op}", mt)
                    messages.info(request, {"now": f"{mt.name} is restarting — back in a minute or two.",
                                            "in": f"Restart of {mt.name} planned.", "postpone": "Postponed.",
                                            "cancel": f"Cancelled — no automatic restart of {mt.name} for 6 hours.",
                                            "resume": "Automatic restarts allowed again.",
                                            "approve": f"Approved — {mt.name} restarts after the countdown.",
                                            "approve_quiet": f"Approved — {mt.name} restarts at its next quiet moment."
                                            }.get(op, "Done."))
            elif a == "restart_who":
                from apps.mikrotik.models import MikroTik

                from . import routers as RT
                who, minutes = request.POST.get("who"), int(request.POST.get("minutes") or 0)
                pick = request.POST.get("router") or ""
                rts = list(MikroTik.objects.filter(enabled=True)) if pick == "all" else \
                    list(MikroTik.objects.filter(pk=pick)) if pick else []
                if who == "box":
                    if minutes:
                        S.action("restart_at", minutes=minutes, user=request.user)
                        messages.info(request, f"The box restarts in {minutes} minutes.")
                    else:
                        S.action("restart_now", user=request.user)
                        messages.warning(request, "Restarting the box now — back in about two minutes.")
                    audit(request, "healing-restart-box", None, minutes=minutes)
                elif not rts:
                    raise ValueError("choose a router")
                elif who == "router":
                    for mt in rts:
                        RT.action(mt, "in" if minutes else "now", minutes=minutes, user=request.user)
                        audit(request, "healing-router-restart", mt, minutes=minutes)
                    messages.info(request, ", ".join(m.name for m in rts) + (f" restart{'s' if len(rts) == 1 else ''} "
                                                                             f"in {minutes} minutes." if minutes else
                                                                             " restarting now."))
                elif who in ("box_first", "router_first"):
                    RT.sequence(who, rts, minutes=max(1, minutes), user=request.user)
                    audit(request, "healing-sequence", None, order=who, routers=[m.name for m in rts])
                    names = ", ".join(m.name for m in rts)
                    messages.info(request, (f"In sequence: the box, then {names} as soon as the box is back."
                                            if who == "box_first" else
                                            f"In sequence: {names}, then the box as soon as it is back."))
                else:
                    raise ValueError("choose what to restart")
            elif a == "cancel_plan":
                from . import routers as RT
                RT.cancel_plan(request.user)
                audit(request, "healing-sequence-cancel", None)
                messages.info(request, "The restart in sequence is cancelled (a restart already under way finishes).")
            elif a == "sequence_order":
                if request.POST.get("sequence") in dict(HealSettings.SEQUENCES):
                    s.sequence = request.POST["sequence"]
                    s.save(update_fields=["sequence", "updated"])
                    messages.success(request, "Saved.")
            elif a == "web_repair":
                st = S.web_repair(request.user)
                audit(request, "healing-web-repair", None, status=st.get("status"))
                if st.get("status") == "ok":
                    messages.success(request, "The admin pages answer — nothing to repair.")
                else:
                    messages.warning(request, "The box is repairing its pages — this card shows each step.")
            elif a == "service":
                unit = request.POST.get("unit", "")
                S.restart_service(unit)
                audit(request, "healing-service", None, unit=unit)
                messages.success(request, "Restarting it — the list shows it running within a minute.")
        except (S.HealError, ValueError) as e:
            messages.error(request, f"The box could not do that: {e}")
        return redirect("/system/healing/")


def _web():
    """The web guardian's card (agent/webguard.py): is the admin page answering, what went wrong lately, and where
    it opens from after the last Apply."""
    from apps.core.models import ApplyRecord
    st = S.web_status()
    incs = []
    for i in reversed((st.get("incidents") or [])[-8:]):
        incs.append({**i, "when": _ts(i.get("started")), "ended_at": _ts(i.get("ended")),
                     "steps": [dict(x, when=_ts(x.get("at"))) for x in (i.get("steps") or [])[-8:]]})
    rec = ApplyRecord.objects.exclude(status="failed").order_by("-created").first()
    last = st.get("last") or {}
    return {"web": st, "web_incidents": incs, "web_reach": ((rec.summary or {}).get("admin page") if rec else ""),
            "web_checked": _ts(last.get("at")), "web_last": last}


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
