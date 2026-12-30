"""The administrators' board: every request and every signature on the box, in numbers."""
import datetime
from statistics import median

from django.db.models import Count, F, Q
from django.utils import timezone

from apps.files import access, parts

from .models import Case, Flow, Step

HOUR = 3600


def _hours(a, b):
    return max(0, (b - a).total_seconds() / HOUR)


def _med(v):
    return round(median(v), 1) if v else None


def board(days, viewer):
    days = int(days) if str(days or "").isdigit() and int(days) in (7, 28, 90) else 28
    now = timezone.now()
    today = timezone.localdate()
    since = timezone.make_aware(datetime.datetime.combine(today - datetime.timedelta(days=days - 1), datetime.time()))
    return {"days": days, "at": now.isoformat(), "flows": _flows(since, days, today, now), "sign": _sign(since, days, today, now) if parts.on("sign") else None}


def _series(days, today, *lists):
    out = []
    for i in range(days):
        d = today - datetime.timedelta(days=days - 1 - i)
        out.append({"d": d.isoformat(), **{k: v.get(d, 0) for k, v in lists}})
    return out


def _by_day(times):
    out = {}
    for t in times:
        d = timezone.localtime(t).date()
        out[d] = out.get(d, 0) + 1
    return out


def _flows(since, days, today, now):
    from .views import case_row
    came = list(Case.objects.filter(created__gte=since).values_list("created", flat=True))
    ended = list(Case.objects.filter(ended__gte=since).values("created", "ended", "status", "auto", "flow"))
    good = [c for c in ended if c["status"] != "canceled"]
    open_steps = Step.objects.filter(state="open", case__status__in=("running", "stuck"), kind__in=("approve", "task", "sign", "fix"))
    done = list(Step.objects.filter(state="done", ended__gte=since, kind__in=("approve", "task", "sign")).values("created", "ended", "due", "title", "kind", "case__flow", "case__flow__title"))
    timed = [s for s in done if s["due"]]
    where = {}
    for s in done:
        where.setdefault((s["case__flow"], s["title"]), {"flow": s["case__flow__title"], "title": s["title"], "id": str(s["case__flow"]), "h": []})["h"].append(_hours(s["created"], s["ended"]))
    slow = sorted(({**{k: v[k] for k in ("flow", "title", "id")}, "n": len(v["h"]), "hours": _med(v["h"])} for v in where.values()), key=lambda x: -x["hours"])[:7]
    people = {}
    for s in open_steps.prefetch_related("people"):
        for u in s.people.all():
            p = people.setdefault(u.pk, {"name": access.display_name(u), "open": 0, "late": 0, "oldest": s.created})
            p["open"] += 1
            p["late"] += bool(s.due and s.due < now)
            p["oldest"] = min(p["oldest"], s.created)
    busy = sorted(people.values(), key=lambda p: (-p["late"], -p["open"]))[:8]
    for p in busy:
        p["oldest"] = round(_hours(p["oldest"], now))
    late = open_steps.filter(due__lt=now).select_related("case", "case__flow").prefetch_related("people").order_by("due")
    rows = []
    n = {r["flow"]: r for r in Case.objects.filter(created__gte=since).values("flow").annotate(n=Count("pk"), warn=Count("pk", filter=~Q(flags=[])))}
    run = dict(Case.objects.filter(status__in=("running", "stuck")).values_list("flow").annotate(n=Count("pk")))
    for f in Flow.objects.select_related("owner"):
        e = [c for c in good if c["flow"] == f.pk]
        if f.status == "draft" and not n.get(f.pk) and not run.get(f.pk):
            continue
        rows.append({"id": str(f.pk), "title": f.title, "icon": f.icon, "color": f.color, "status": f.status, "word": f.get_status_display(), "owner": access.display_name(f.owner) if f.owner_id else "", "came": n.get(f.pk, {}).get("n", 0), "warn": n.get(f.pk, {}).get("warn", 0), "running": run.get(f.pk, 0),
                     "approved": sum(c["status"] == "approved" for c in e), "rejected": sum(c["status"] == "rejected" for c in e), "auto": sum(c["auto"] for c in e), "ended": len(e), "hours": _med([_hours(c["created"], c["ended"]) for c in e])})
    rows.sort(key=lambda r: (-r["running"], -r["came"], r["title"]))
    stuck = Case.objects.filter(status="stuck").select_related("flow").prefetch_related("steps", "steps__people")[:12]
    return {"running": sum(run.values()), "came": len(came), "ended": len(good), "approved": sum(c["status"] == "approved" for c in good), "rejected": sum(c["status"] == "rejected" for c in good), "finished": sum(c["status"] == "done" for c in good),
            "auto": sum(c["auto"] for c in good), "hours": _med([_hours(c["created"], c["ended"]) for c in good]), "ontime": round(100 * sum(s["ended"] <= s["due"] for s in timed) / len(timed)) if timed else None, "lateN": late.count(),
            "series": _series(days, today, ("came", _by_day(came)), ("ended", _by_day(c["ended"] for c in good))), "slow": slow, "busy": busy, "rows": rows,
            "late": [{"step": str(s.pk), "case": str(s.case_id), "title": s.case.title, "what": s.title, "flow": s.case.flow.title, "with": [access.display_name(u) for u in s.people.all()], "hours": round(_hours(s.due, now)), "sign": s.kind == "sign"} for s in late[:15]],
            "stuck": [case_row(c) for c in stuck]}


def _sign(since, days, today, now):
    from apps.easysign import ledger
    from apps.easysign.models import Envelope, Signer
    sent = list(Envelope.objects.filter(sent_at__gte=since).values_list("sent_at", flat=True))
    done = list(Envelope.objects.filter(completed_at__gte=since).values_list("sent_at", "completed_at"))
    state = dict(Envelope.objects.filter(sent_at__gte=since).values_list("status").annotate(n=Count("pk")))
    out = Envelope.objects.filter(status="sent").select_related("sender").prefetch_related("signers", "flow_steps").order_by("sent_at")
    each = [_hours(a, b) for a, b in Signer.objects.filter(signed_at__gte=since, envelope__sent_at__isnull=False).exclude(envelope__order="sequence", position__gt=1).values_list("envelope__sent_at", "signed_at")]
    st = ledger.stats()
    senders = Envelope.objects.filter(sent_at__gte=since).values(name=F("sender_name")).annotate(n=Count("pk"), ok=Count("pk", filter=Q(status="completed"))).order_by("-n")[:6]
    soon = now + datetime.timedelta(days=3)
    rows = []
    for e in out[:15]:
        left = [s for s in e.signers.all() if s.status in ("sent", "viewed")]
        step = next(iter(e.flow_steps.all()), None)
        rows.append({"id": str(e.pk), "ref": e.ref, "title": e.title, "from": e.sender_name, "days": round(_hours(e.sent_at, now) / 24, 1) if e.sent_at else 0, "with": [{"name": s.name, "seen": bool(s.viewed_at)} for s in left], "signed": sum(s.status == "signed" for s in e.signers.all()), "of": len(e.signers.all()),
                     "ends": e.expires_at.isoformat() if e.expires_at else "", "soon": bool(e.expires_at and e.expires_at < soon), "case": str(step.case_id) if step else ""})
    return {"out": out.count(), "sent": len(sent), "done": len(done), "declined": state.get("declined", 0), "voided": state.get("voided", 0), "soon": out.filter(expires_at__lt=soon).count(), "hours": _med([_hours(a, b) for a, b in done if a]), "each": _med(each), "flow": Envelope.objects.filter(sent_at__gte=since, flow_steps__isnull=False).distinct().count(),
            "series": _series(days, today, ("came", _by_day(sent)), ("ended", _by_day(b for _a, b in done))), "rows": rows, "senders": list(senders),
            "ledger": {"entries": st["entries"], "blocks": st["blocks"], "witnesses": st["witnesses"], "alarms": st["alarms"], "witnessed": st["witnessed_blocks"]}}
