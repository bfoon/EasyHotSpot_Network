"""
Mobile API — /api/v1/m/…  Used by the EasyHotSpot app (through its tunnel, "Authorization: Link <token>")
and by the installable web app /m/ (signed-in session).  Read for everyone signed in; changes need a
phone paired with "Full control" (or an admin/operator session).
"""
import datetime

from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone
from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.core.models import audit, role_of


def _can_change(request, need="admin"):
    d = getattr(request, "link_device", None)
    if d is not None:
        return d.role == "admin"
    r = role_of(request.user)
    return r in ("admin", "superadmin") or (need == "operator" and r == "operator")


def _denied():
    return Response({"error": "This phone is paired as view only."}, status=403)


def _enabled():
    from apps.core.modules import enabled_keys
    return enabled_keys()


def _money(v):
    return float(v or 0)


# ------------------------------------------------------------------ overview
@api_view(["GET"])
def me(request):
    from django.conf import settings
    from apps.core.models import ApplianceSettings
    d = getattr(request, "link_device", None)
    a = ApplianceSettings.get()
    return Response({"box": a.business_name or a.hostname, "hostname": a.hostname, "version": settings.VERSION,
                     "currency": a.currency, "user": request.user.username, "role": role_of(request.user),
                     "device": {"name": d.name, "role": d.role, "ip": d.ip} if d else None,
                     "modules": sorted(_enabled()), "can_change": _can_change(request)})


@api_view(["GET"])
def overview(request):
    import psutil
    from apps.billing.models import Sale
    from apps.hotspot.models import Session, Voucher
    from apps.monitoring.models import Alert
    from apps.network.models import WanLink
    now = timezone.localtime()
    today = Sale.objects.filter(created__date=now.date())
    month = Sale.objects.filter(created__date__gte=now.date().replace(day=1))
    mods = _enabled()
    out = {
        "at": now.isoformat(timespec="seconds"),
        "system": {"cpu": psutil.cpu_percent(0.2), "mem": psutil.virtual_memory().percent,
                   "disk": psutil.disk_usage("/").percent, "uptime": int(timezone.now().timestamp() - psutil.boot_time()),
                   "load": round(psutil.getloadavg()[0], 2)},
        "wans": [{"name": w.name, "up": w.is_up, "rtt": w.last_rtt, "loss": w.last_loss, "iface": w.iface}
                 for w in WanLink.objects.filter(enabled=True)],
        "clients": Session.objects.filter(status="active").count(),
        "sales": {"today": _money(today.aggregate(t=Sum("amount"))["t"]), "today_count": today.count(),
                  "month": _money(month.aggregate(t=Sum("amount"))["t"])},
        "vouchers_unused": Voucher.objects.filter(status="unused").count(),
        "alerts": Alert.objects.filter(acknowledged=False).count(),
        "critical": Alert.objects.filter(acknowledged=False, level="critical").count(),
    }
    if "security" in mods:
        from apps.security.models import BlockedHost, Incident
        out["shield"] = {"open": Incident.objects.filter(status__in=("open", "investigating")).count(),
                         "blocked": BlockedHost.objects.filter(active=True).count()}
    if "printing" in mods:
        from apps.printing.models import PrintJob, Printer
        out["printing"] = {"waiting": PrintJob.objects.filter(state="waiting").count(),
                           "printers": Printer.objects.count(),
                           "attention": sum(1 for p in Printer.objects.all() if p.low_markers() or p.state == "stopped")}
    return Response(out)


@api_view(["GET"])
def live(request):
    from django.core.cache import cache
    from apps.hotspot.models import Session
    from apps.network.models import WanLink
    lv = cache.get("ehs:live") or {}
    top = Session.objects.filter(status="active").order_by("-rate_down_bps")[:10]
    return Response({"wans": [{"name": w.name, "up": w.is_up, "rtt": w.last_rtt, "rx": lv.get(f"if:{w.iface}:rx", 0),
                               "tx": lv.get(f"if:{w.iface}:tx", 0)} for w in WanLink.objects.filter(enabled=True)],
                     "top": [{"label": s.label, "ip": s.ip, "down": s.rate_down_bps, "up": s.rate_up_bps} for s in top]})


@api_view(["GET"])
def sales(request):
    from apps.billing.models import Sale
    days = max(1, min(int(request.GET.get("days") or 7), 90))
    start = timezone.localdate() - datetime.timedelta(days=days - 1)
    rows = {r["d"]: r for r in Sale.objects.filter(created__date__gte=start).annotate(d=TruncDate("created"))
            .values("d").annotate(t=Sum("amount"), n=Count("id"))}
    series = [{"date": str(start + datetime.timedelta(days=i)),
               "amount": _money((rows.get(start + datetime.timedelta(days=i)) or {}).get("t")),
               "count": (rows.get(start + datetime.timedelta(days=i)) or {}).get("n", 0)} for i in range(days)]
    by_plan = list(Sale.objects.filter(created__date__gte=start).values("plan__name").annotate(t=Sum("amount"), n=Count("id"))
                   .order_by("-t")[:8])
    return Response({"days": series, "plans": [{"plan": r["plan__name"] or "Other", "amount": _money(r["t"]), "count": r["n"]}
                                               for r in by_plan]})


# ------------------------------------------------------------------ hotspot clients & vouchers
@api_view(["GET"])
def clients(request):
    from apps.hotspot.models import Session
    qs = Session.objects.filter(status="active").order_by("-rate_down_bps")
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(ip__icontains=q) | Q(mac__icontains=q) | Q(voucher__code__icontains=q))
    return Response({"clients": [{"id": str(s.pk), "label": s.label, "ip": s.ip, "mac": s.mac,
                                  "since": s.started_at.isoformat() if s.started_at else None, "seconds": s.seconds,
                                  "down": s.rate_down_bps, "up": s.rate_up_bps, "bytes": (s.bytes_down or 0) + (s.bytes_up or 0)}
                                 for s in qs[:200]]})


@api_view(["POST"])
def kick(request, pk):
    if not _can_change(request, "operator"):
        return _denied()
    from apps.hotspot.models import Session
    from apps.hotspot.services.auth import close_session
    s = Session.objects.filter(pk=pk, status="active").first()
    if not s:
        return Response({"error": "not online"}, status=404)
    close_session(s, "kicked from the phone app")
    audit(request, "session.kick", s, via="app")
    return Response({"ok": True})


@api_view(["GET"])
def plans(request):
    from apps.hotspot.models import Plan
    return Response({"plans": [{"id": str(p.pk), "name": p.name, "price": _money(p.price)} for p in Plan.objects.filter(active=True)]})


@api_view(["POST"])
def make_vouchers(request):
    if not _can_change(request, "operator"):
        return _denied()
    from apps.billing.services.sales import record_cash_batch
    from apps.hotspot.models import Plan
    from apps.hotspot.services.vouchers import create_batch
    plan = Plan.objects.filter(pk=request.data.get("plan"), active=True).first()
    if not plan:
        return Response({"error": "choose a plan"}, status=400)
    qty = max(1, min(int(request.data.get("quantity") or 1), 200))
    b = create_batch(plan=plan, quantity=qty, user=request.user, name=f"Phone app · {plan.name}")
    if request.data.get("sold", True):
        record_cash_batch(b, request.user)
    audit(request, "vouchers.create", b, via="app", quantity=qty)
    return Response({"codes": list(b.vouchers.values_list("code", flat=True)), "plan": plan.name,
                     "price": _money(plan.price)})


@api_view(["GET"])
def voucher(request, code):
    from apps.hotspot.models import Voucher
    v = Voucher.objects.filter(code__iexact=code.strip()).select_related("plan").first()
    if not v:
        return Response({"error": "unknown code"}, status=404)
    return Response({"code": v.code, "plan": v.plan.name if v.plan else "", "status": v.status, "sold": v.sold,
                     "seconds_left": v.seconds_left(), "first_used": v.first_used_at, "expires": v.expires_at})


# ------------------------------------------------------------------ alerts & events
@api_view(["GET"])
def alerts(request):
    from apps.monitoring.models import Alert
    qs = Alert.objects.all()
    if request.GET.get("open"):
        qs = qs.filter(acknowledged=False)
    return Response({"alerts": [{"id": str(a.pk), "level": a.level, "source": a.source, "title": a.title,
                                 "message": a.message[:500], "at": a.created.isoformat(), "ack": a.acknowledged}
                                for a in qs[:100]]})


@api_view(["POST"])
def ack(request, pk):
    from apps.monitoring.models import Alert
    n = Alert.objects.filter(pk=pk).update(acknowledged=True) if pk != "all" else \
        Alert.objects.filter(acknowledged=False).update(acknowledged=True)
    return Response({"acknowledged": n})


@api_view(["GET"])
def events(request):
    """Everything new since `since` (ISO time) — the app polls this to raise notifications."""
    from apps.billing.models import Sale
    from apps.monitoring.models import Alert
    try:
        since = datetime.datetime.fromisoformat(request.GET.get("since", ""))
        if timezone.is_naive(since):
            since = timezone.make_aware(since)
    except ValueError:
        since = timezone.now() - datetime.timedelta(minutes=5)
    out = [{"kind": "alert", "level": a.level, "title": a.title, "body": a.message[:200], "at": a.created.isoformat()}
           for a in Alert.objects.filter(created__gt=since).order_by("created")[:30]]
    sales_ = Sale.objects.filter(created__gt=since)
    n = sales_.count()
    if n:
        out.append({"kind": "sale", "level": "info", "title": f"{n} sale(s)",
                    "body": f"{_money(sales_.aggregate(t=Sum('amount'))['t']):,.2f}", "at": timezone.now().isoformat()})
    return Response({"now": timezone.now().isoformat(), "events": out})


# ------------------------------------------------------------------ Shield
@api_view(["GET"])
def shield(request):
    if "security" not in _enabled():
        return Response({"enabled": False})
    from apps.security.models import BlockedHost, Incident
    return Response({"enabled": True,
                     "incidents": [{"id": str(i.pk), "title": i.title, "severity": i.severity, "status": i.status,
                                    "attacker": i.attacker, "last": i.last_seen.isoformat(), "events": i.event_count}
                                   for i in Incident.objects.order_by("-last_seen")[:30]],
                     "blocked": [{"ip": b.ip, "kind": b.kind, "reason": b.reason, "by": b.by,
                                  "until": b.until.isoformat() if b.until else None}
                                 for b in BlockedHost.objects.filter(active=True).order_by("-created")[:100]]})


@api_view(["POST"])
def shield_action(request, action):
    if not _can_change(request):
        return _denied()
    from apps.security.services.response import block, unblock
    ip = (request.data.get("ip") or "").strip()
    try:
        import ipaddress
        ipaddress.ip_address(ip)
    except ValueError:
        return Response({"error": "enter an IP address"}, status=400)
    if action == "block":
        block(ip, f"Blocked from the phone app by {request.user.username}", by="manual",
              minutes=int(request.data.get("minutes") or 60))
    else:
        unblock(ip)
    audit(request, f"shield.{action}", None, ip=ip, via="app")
    return Response({"ok": True})


# ------------------------------------------------------------------ printing
@api_view(["GET"])
def printing(request):
    if "printing" not in _enabled():
        return Response({"enabled": False})
    from apps.printing.models import PrintJob, Printer
    return Response({"enabled": True,
                     "printers": [{"id": str(p.pk), "name": str(p), "state": p.state, "message": p.state_message,
                                   "mode": p.mode, "queued": p.queued,
                                   "markers": [{"name": m.get("name"), "level": m.get("level"), "color": m.get("color")}
                                               for m in p.markers or []]} for p in Printer.objects.all()],
                     "waiting": [{"id": str(j.pk), "title": j.title, "user": str(j.user or j.username),
                                  "pages": j.impressions, "price": _money(j.price), "printer": str(j.printer or j.queue),
                                  "reason": j.reason, "at": j.created.isoformat()}
                                 for j in PrintJob.objects.filter(state="waiting").select_related("printer", "user")[:50]]})


@api_view(["POST"])
def print_action(request, pk, action):
    if not _can_change(request, "operator"):
        return _denied()
    from apps.printing.models import PrintJob
    from apps.printing.services import pipeline
    j = PrintJob.objects.filter(pk=pk).first()
    if not j:
        return Response({"error": "no such job"}, status=404)
    try:
        if action == "release":
            pipeline.release(j, by=f"app:{request.user.username}", override=True, actor=request)
        else:
            pipeline.cancel(j, by=f"app:{request.user.username}")
    except Exception as exc:
        return Response({"error": str(exc)}, status=400)
    return Response({"ok": True})


# ------------------------------------------------------------------ system
@api_view(["GET"])
def modules(request):
    from apps.core.modules import MODULES, enabled_keys
    on = enabled_keys(use_cache=False)
    return Response({"modules": [{"key": m["key"], "label": m["label"], "on": m["key"] in on,
                                  "service": bool(m.get("service")), "desc": m["desc"]} for m in MODULES]})


@api_view(["POST"])
def module_switch(request, key):
    if not _can_change(request):
        return _denied()
    from apps.core.models import Module
    from apps.core.modules import BY_KEY, invalidate
    if key not in BY_KEY:
        return Response({"error": "unknown module"}, status=404)
    if key == "link" and not request.data.get("enabled"):
        return Response({"error": "The phone app cannot switch itself off — use the web page."}, status=400)
    Module.objects.update_or_create(key=key, defaults={"enabled": bool(request.data.get("enabled"))})
    invalidate()
    audit(request, "modules", None, changed={key: bool(request.data.get("enabled"))}, via="app")
    return Response({"ok": True, "needs_apply": bool(BY_KEY[key].get("service"))})


@api_view(["POST"])
def system(request, action):
    if not _can_change(request):
        return _denied()
    if request.data.get("confirm") is not True:
        return Response({"error": "confirm=true required"}, status=400)
    if action == "apply":
        from apps.core.services.apply import apply_config
        try:
            rec = apply_config(user=request.user, safe=False)
        except Exception as exc:
            return Response({"error": str(exc)}, status=400)
        if getattr(rec, "status", "") == "failed":
            return Response({"error": rec.error or "apply failed"}, status=400)
        audit(request, "apply", None, via="app")
        return Response({"ok": True, "status": rec.status, "summary": getattr(rec, "summary", "")})
    if action == "reboot":
        from agent.client import call
        audit(request, "reboot", None, via="app")
        call("power", action="reboot")
        return Response({"ok": True})
    return Response({"error": "unknown action"}, status=404)
