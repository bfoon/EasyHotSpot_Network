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
                     "top": [{"id": str(s.pk), "label": s.label, "ip": s.ip, "down": s.rate_down_bps, "up": s.rate_up_bps}
                             for s in top]})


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
    from apps.billing.models import plan_label
    by_plan = list(Sale.objects.filter(created__date__gte=start).values(plan_label=plan_label())
                   .annotate(t=Sum("amount"), n=Count("id")).order_by("-t")[:8])
    return Response({"days": series, "plans": [{"plan": r["plan_label"] or "Other", "amount": _money(r["t"]), "count": r["n"]}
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
    from apps.core.models import ApplianceSettings
    from apps.hotspot.models import HotspotSettings
    hs, a = HotspotSettings.get(), ApplianceSettings.get()
    return Response({"codes": list(b.vouchers.values_list("code", flat=True)), "plan": plan.name,
                     "price": _money(plan.price), "portal_host": hs.portal_host, "qr": hs.allow_qr_login,
                     "box": a.business_name or a.hostname, "currency": a.currency})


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


# ------------------------------------------------------------------ app 1.3: manage the hotspot from the phone
def _ok_mac(mac):
    import re
    return bool(re.match(r"^[0-9a-fA-F]{2}([:-][0-9a-fA-F]{2}){5}$", mac or ""))


def _human_left(sec):
    if sec is None:
        return "no time limit"
    d, r = divmod(int(sec), 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    return (f"{d}d " if d else "") + (f"{h}h " if h or d else "") + f"{m}m"


def _add_time(v, seconds, by="app"):
    """Give a voucher more time, the way its plan counts time (through the voucher guard: used time is never
    rubbed out, the time is added on top).  Returns an error text or ''."""
    from apps.hotspot.services import guard
    try:
        guard.add_time(v, seconds, by)
    except ValueError as e:
        return str(e)
    return ""


@api_view(["GET"])
def client_detail(request, pk):
    from apps.devices.services.oui import vendor
    from apps.hotspot.models import MacRule, Session
    s = Session.objects.filter(pk=pk).select_related("voucher__plan", "member__plan", "network").first()
    if not s:
        return Response({"error": "not found"}, status=404)
    owner = s.voucher or s.member
    left = owner.seconds_left() if owner else None
    rule = MacRule.objects.filter(mac__iexact=s.mac).first() if s.mac else None
    return Response({
        "id": str(s.pk), "label": s.label, "ip": s.ip, "mac": s.mac, "vendor": vendor(s.mac) if s.mac else "",
        "hostname": s.hostname, "network": s.network.name if s.network else "", "status": s.status,
        "since": s.started_at.isoformat() if s.started_at else None, "seconds": s.seconds,
        "down": s.rate_down_bps, "up": s.rate_up_bps, "bytes_down": s.bytes_down, "bytes_up": s.bytes_up,
        "speed": {"down_kbps": s.down_kbps, "up_kbps": s.up_kbps, "throttled": s.throttled},
        "plan": owner.plan.name if owner else ("Free trial" if s.trial else ""),
        "voucher": s.voucher.code if s.voucher else "", "member": s.member.username if s.member else "",
        "left": left, "left_text": _human_left(left),
        "data_left": owner.bytes_left() if owner else None,
        "rule": rule.action if rule else "",
    })


@api_view(["POST"])
def client_action(request, pk, action):
    """block · vip · addtime {minutes} · speed {down_kbps, up_kbps}"""
    if not _can_change(request, "operator"):
        return _denied()
    from agent import client as agent
    from apps.hotspot.models import MacRule, Session
    from apps.hotspot.services.auth import close_session
    s = Session.objects.filter(pk=pk).select_related("voucher__plan").first()
    if not s:
        return Response({"error": "not found"}, status=404)
    if action == "block":
        if not s.mac:
            return Response({"error": "This device has no MAC address on record."}, status=400)
        MacRule.objects.update_or_create(mac=s.mac.lower(), defaults={
            "action": "block", "comment": f"Blocked from the phone app by {request.user.username} ({s.ip})"})
        try:
            agent.call("mac_block", mac_addr=s.mac, block=True)
        except agent.AgentError:
            pass
        close_session(s, "blocked from the phone app")
        audit(request, "mac-block", s, via="app")
        return Response({"ok": True, "message": "Blocked and disconnected."})
    if action == "vip":
        if not s.mac:
            return Response({"error": "This device has no MAC address on record."}, status=400)
        MacRule.objects.update_or_create(mac=s.mac.lower(), defaults={
            "action": "bypass", "comment": f"Free access from the phone app by {request.user.username}"})
        audit(request, "mac-bypass", s, via="app")
        return Response({"ok": True, "needs_apply": True,
                         "message": "Free access saved. It starts after Apply (More → Apply settings)."})
    if action == "addtime":
        if not s.voucher:
            return Response({"error": "Only voucher sessions can get more time."}, status=400)
        minutes = max(1, min(int(request.data.get("minutes") or 30), 60 * 24 * 31))
        err = _add_time(s.voucher, minutes * 60, f"{request.user.get_username()} (app)")
        if err:
            return Response({"error": err}, status=400)
        audit(request, "voucher.addtime", s.voucher, minutes=minutes, via="app")
        s.voucher.refresh_from_db()
        if s.nas_id:                                  # the router counts down its own Session-Timeout
            import threading
            from apps.mikrotik.services.radius import coa
            threading.Thread(target=coa, args=(s,), kwargs={"seconds": s.voucher.seconds_left()}, daemon=True).start()
        return Response({"ok": True, "message": f"+{_human_left(minutes * 60)} — now {_human_left(s.voucher.seconds_left())} left."})
    if action == "speed":
        down = max(0, min(int(request.data.get("down_kbps") or 0), 1_000_000))
        up = max(0, min(int(request.data.get("up_kbps") or 0), 1_000_000))
        if s.nas_id:                                  # customer on a MikroTik: change it there
            from apps.mikrotik.services.radius import coa
            if not coa(s, down_kbps=down, up_kbps=up):
                return Response({"error": f"{s.nas} did not accept the change (RADIUS CoA on port 3799)."}, status=400)
        else:
            try:
                agent.call("hs_set_rate", ip=s.ip, down_kbps=down, up_kbps=up)
            except agent.AgentError as exc:
                return Response({"error": f"The box could not change the speed: {exc}"}, status=400)
        Session.objects.filter(pk=s.pk).update(down_kbps=down, up_kbps=up)
        audit(request, "session.speed", s, down_kbps=down, up_kbps=up, via="app")
        txt = "no limit" if not (down or up) else f"{down / 1024:g} / {up / 1024:g} Mbit/s"
        return Response({"ok": True, "message": f"Speed set: {txt}."})
    return Response({"error": "unknown action"}, status=404)


@api_view(["GET", "POST"])
def device_rules(request):
    """Blocked and free-access (VIP) devices.  POST {mac, action: block|bypass|remove, comment}"""
    from apps.devices.services.oui import vendor
    from apps.hotspot.models import MacRule
    if request.method == "POST":
        if not _can_change(request, "operator"):
            return _denied()
        from agent import client as agent
        mac = (request.data.get("mac") or "").strip().lower().replace("-", ":")
        act = request.data.get("action")
        if not _ok_mac(mac):
            return Response({"error": "Enter a MAC address like aa:bb:cc:dd:ee:ff"}, status=400)
        old = MacRule.objects.filter(mac__iexact=mac).first()
        if act == "remove":
            if old:
                if old.action == "block":
                    try:
                        agent.call("mac_block", mac_addr=mac, block=False)
                    except agent.AgentError:
                        pass
                old.delete()
            audit(request, "mac-rule.remove", None, mac=mac, via="app")
            return Response({"ok": True, "needs_apply": bool(old and old.action == "bypass")})
        if act not in ("block", "bypass"):
            return Response({"error": "action must be block, bypass or remove"}, status=400)
        MacRule.objects.update_or_create(mac=mac, defaults={"action": act, "comment": (request.data.get("comment") or "")[:120]})
        if act == "block":
            try:
                agent.call("mac_block", mac_addr=mac, block=True)
            except agent.AgentError:
                pass
        elif old and old.action == "block":
            try:
                agent.call("mac_block", mac_addr=mac, block=False)
            except agent.AgentError:
                pass
        audit(request, f"mac-rule.{act}", None, mac=mac, via="app")
        return Response({"ok": True, "needs_apply": act == "bypass"})
    return Response({"rules": [{"mac": r.mac, "action": r.action, "comment": r.comment, "vendor": vendor(r.mac),
                                "at": r.created.isoformat()} for r in MacRule.objects.order_by("-created")[:300]]})


@api_view(["POST"])
def voucher_action(request, code, action):
    """disable · enable · addtime {minutes}"""
    if not _can_change(request, "operator"):
        return _denied()
    from apps.hotspot.models import Session, Voucher
    from apps.hotspot.services.auth import close_session
    v = Voucher.objects.filter(code__iexact=code.strip()).select_related("plan").first()
    if not v:
        return Response({"error": "unknown code"}, status=404)
    if action == "disable":
        Voucher.objects.filter(pk=v.pk).update(status="disabled")
        from apps.taptap.outbox import vouchers_changed
        vouchers_changed("disabled from the phone app")
        for s in Session.objects.filter(voucher=v, status="active"):
            close_session(s, "voucher disabled from the phone app")
        audit(request, "voucher.disable", v, via="app")
        return Response({"ok": True, "message": f"{v.code} disabled and logged out."})
    if action == "enable":
        if v.status != "disabled":
            return Response({"ok": True, "message": "It is not disabled."})
        from apps.hotspot.services import guard
        guard.enable(v, f"{request.user.get_username()} (app)")
        from apps.taptap.outbox import vouchers_changed
        vouchers_changed("enabled from the phone app")
        audit(request, "voucher.enable", v, via="app")
        if v.is_ended:
            return Response({"ok": True, "message": f"{v.code} is on, but it had ended — add time to bring it back."})
        return Response({"ok": True, "message": f"{v.code} works again."})
    if action == "addtime":
        minutes = max(1, min(int(request.data.get("minutes") or 30), 60 * 24 * 31))
        err = _add_time(v, minutes * 60, f"{request.user.get_username()} (app)")
        if err:
            return Response({"error": err}, status=400)
        audit(request, "voucher.addtime", v, minutes=minutes, via="app")
        v.refresh_from_db()
        return Response({"ok": True, "message": f"+{_human_left(minutes * 60)} — now {_human_left(v.seconds_left())} left."})
    return Response({"error": "unknown action"}, status=404)


@api_view(["GET"])
def plans_all(request):
    from apps.hotspot.models import Plan
    return Response({"plans": [{"id": str(p.pk), "name": p.name, "price": _money(p.price), "active": p.active,
                                "type": p.plan_type, "minutes": p.minutes, "validity_days": p.validity_days,
                                "data_mb": p.data_mb, "sold": p.vouchers.filter(sold=True).count()}
                               for p in Plan.objects.order_by("price")]})


@api_view(["POST"])
def plan_update(request, pk):
    """{price} and/or {active} — admins only (prices are money)."""
    if not _can_change(request):
        return _denied()
    from decimal import Decimal, InvalidOperation
    from apps.hotspot.models import Plan
    p = Plan.objects.filter(pk=pk).first()
    if not p:
        return Response({"error": "not found"}, status=404)
    changed = {}
    if "price" in request.data:
        try:
            price = Decimal(str(request.data["price"])).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            return Response({"error": "Enter a price"}, status=400)
        if price < 0:
            return Response({"error": "The price can't be negative"}, status=400)
        p.price, changed["price"] = price, str(price)
    if "active" in request.data:
        p.active = changed["active"] = bool(request.data["active"])
    p.save()
    audit(request, "plan.update", p, via="app", **changed)
    return Response({"ok": True})


@api_view(["GET", "POST"])
def portal(request):
    """The login page's announcement banner and the free trial."""
    from apps.hotspot.models import HotspotSettings, PortalTheme
    hs = HotspotSettings.get()
    theme = PortalTheme.objects.filter(active=True, network__isnull=True).first() or PortalTheme.objects.filter(active=True).first()
    if request.method == "POST":
        if not _can_change(request, "operator"):
            return _denied()
        d = request.data
        if "announcement" in d and theme:
            theme.announcement = str(d["announcement"] or "")[:200]
            theme.save(update_fields=["announcement", "updated"])
        for k in ("trial_enabled", "mac_auto_login"):
            if k in d:
                setattr(hs, k, bool(d[k]))
        if "trial_minutes" in d:
            hs.trial_minutes = max(1, min(int(d["trial_minutes"] or 10), 240))
        hs.save()
        audit(request, "portal.update", None, via="app", **{k: d[k] for k in d})
        return Response({"ok": True})
    return Response({"announcement": theme.announcement if theme else "", "has_theme": bool(theme),
                     "title": theme.title if theme else "", "trial_enabled": hs.trial_enabled,
                     "trial_minutes": hs.trial_minutes, "mac_auto_login": hs.mac_auto_login,
                     "portal_host": hs.portal_host})


@api_view(["POST"])
def diag(request):
    """Network tools from the box itself: ping · traceroute · dns."""
    if not _can_change(request, "operator"):
        return _denied()
    from agent import client as agent
    kind = request.data.get("kind")
    target = (request.data.get("target") or "").strip()
    if kind not in ("ping", "traceroute", "dns"):
        return Response({"error": "kind must be ping, traceroute or dns"}, status=400)
    try:
        r = agent.call("diag", kind=kind, target=target, count=4, timeout=70)
    except agent.AgentError as exc:
        return Response({"error": str(exc)}, status=400)
    except Exception as exc:
        return Response({"error": f"{exc}"}, status=400)
    return Response({"rc": r.get("rc"), "output": (r.get("output") or "")[-6000:]})


# ------------------------------------------------------------------ MikroTik controller (app 1.4)
@api_view(["GET"])
def mikrotik(request):
    from apps.core.modules import is_enabled
    if not is_enabled("mikrotik"):
        return Response({"enabled": False, "routers": []})
    import datetime

    from django.db.models import Sum
    from django.utils import timezone

    from apps.hotspot.models import Session
    from apps.mikrotik.models import MikroTik
    from apps.mikrotik.services import protect
    from apps.mikrotik.services.vouchers import options as vopts
    from apps.security.models import SecurityEvent
    day = timezone.now() - datetime.timedelta(hours=24)
    out = []
    for m in MikroTik.objects.all():
        shield = protect.summary(m)
        out.append({"id": str(m.pk), "name": m.name, "host": m.host, "mode": m.mode, "online": bool(m.online),
                    "status": m.status, "error": m.error, "identity": m.identity, "board": m.board, "version": m.version,
                    "uptime": m.uptime, "cpu": m.cpu, "mem": m.mem, "temperature": m.temperature,
                    "users": m.hotspot_users, "recorded": Session.objects.filter(nas=m, status="active").count(),
                    "connected": m.connected, "login_page": m.login_page,
                    "last_seen": m.last_seen.isoformat() if m.last_seen else None,
                    "last_radius": m.last_radius.isoformat() if m.last_radius else None,
                    "shield_on": m.shield_on, "flows_on": m.flows_on,
                    "vouchers": {"validate": vopts(m)["validate"], "backup": vopts(m)["backup"],
                                 "copies": ((m.setup or {}).get("vouchers_sync") or {}).get("copies", 0)},
                    "dropped": sum(x["packets"] for x in shield if "drop" in x["rule"] or "→" in x["rule"]),
                    "attacks_24h": SecurityEvent.objects.filter(source="mikrotik", created__gte=day,
                                                                signature__contains=m.name).count(),
                    "traffic_24h": m.flows.filter(kind="total", minute__gte=day).aggregate(b=Sum("bytes"))["b"] or 0})
    return Response({"enabled": True, "routers": out})


@api_view(["POST"])
def mikrotik_action(request, pk, action):
    """test · reboot · shield_on · shield_off · sync · sync_vouchers"""
    from apps.mikrotik.models import MikroTik
    from apps.mikrotik.services import protect, routeros
    m = MikroTik.objects.filter(pk=pk).first()
    if not m:
        return Response({"error": "not found"}, status=404)
    if action in ("reboot", "shield_on", "shield_off", "sync", "sync_vouchers") and not _can_change(request):
        return _denied()
    try:
        if action == "test":
            i = routeros.probe(m)
            return Response({"ok": True, "message": f"{i['identity']} answered · CPU {i['cpu']}% · {i['hotspot_users']} online"})
        if action == "reboot":
            routeros.reboot(m)
            audit(request, "mikrotik.reboot", m, via="app")
            return Response({"ok": True, "message": f"{m.name} is restarting — back in about a minute."})
        if action == "shield_on":
            n, skipped = protect.apply(m)
            audit(request, "mikrotik.shield", m, rules=n, via="app")
            extra = f" This RouterOS can't do: {'; '.join(skipped)}." if skipped else ""
            return Response({"ok": True, "message": f"{m.name} is protected: {n} rules on top of its firewall.{extra}"})
        if action == "shield_off":
            n = protect.remove(m)
            audit(request, "mikrotik.shield-off", m, via="app")
            return Response({"ok": True, "message": f"Protection removed from {m.name} ({n} rules)."})
        if action == "sync_vouchers":
            from apps.mikrotik.services import vouchers as vc
            r = vc.sync(m)
            return Response({"ok": True, "message": f"{m.name}: {r['copies']} codes on the router "
                                                    f"(+{r['added']}, {r['removed']} taken away)."})
        if action == "sync":
            a, r = protect.sync_lists(m)
            new = protect.harvest(m)
            return Response({"ok": True, "message": f"Blocklist: {a} added, {r} removed · {new} new attacker(s) caught."})
    except routeros.RouterError as e:
        return Response({"error": str(e)}, status=400)
    except Exception as e:      # the router refused a command or dropped the connection: say what it said, no 500
        import logging
        logging.getLogger("ehs.mikrotik").warning("app %s on %s: %s", action, m.name, e)
        return Response({"error": f"{m.name} answered with an error: {routeros.router_message(e)}"}, status=502)
    return Response({"error": "unknown action"}, status=404)


# ------------------------------------------------------------------ Print near you: host a provider's printer on site
def _shop_app(s):
    return {"id": str(s.pk), "name": s.name, "provider": s.provider.name, "ip": s.ip, "mac": s.mac, "link": s.link,
            "colour": s.colour, "open": s.open, "active": s.active, "lat": s.lat, "lng": s.lng, "accuracy": s.accuracy,
            "landmark": s.landmark, "price_bw": _money(s.price_bw), "price_colour": _money(s.price_colour),
            "discount_from": s.discount_from, "discount_pct": s.discount_pct,
            "printer": (s.printer.state or "unknown") if s.printer_id else "none",
            "error": s.printer.last_error if s.printer_id else ""}


@api_view(["GET"])
def print_market(request):
    """Hosted printers, their providers (with desk PIN for admins) and today's orders."""
    if "printing" not in _enabled():
        return Response({"enabled": False})
    from apps.printing.models import PrintOrder, PrintProvider, PrintShop
    from apps.printing.services import market
    ms = market.ms()
    admin = _can_change(request)
    day = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    done = list(PrintOrder.objects.filter(state="done", done_at__gte=day))
    return Response({
        "enabled": True, "on": ms.enabled, "title": ms.title,
        "site": [ms.site_lat, ms.site_lng] if ms.site_lat is not None else None,
        "shops": [_shop_app(s) for s in PrintShop.objects.select_related("provider", "printer")],
        "providers": [{"id": str(p.pk), "name": p.name, "phone": p.phone, "pin": p.desk_pin if admin else "",
                       "desk": f"/print/desk/{p.desk_token}/" if admin else ""} for p in PrintProvider.objects.filter(active=True)],
        "open_orders": PrintOrder.objects.filter(state__in=PrintOrder.OPEN).count(),
        "today": {"prints": len(done), "pages": sum(o.pages for o in done), "total": _money(sum(o.price for o in done))}})


@api_view(["GET", "POST"])
def print_market_action(request, action, pk=None):
    """GET scan — devices that could be the printer.  POST probe {ip} · host {…, lat, lng, accuracy} ·
    place {lat, lng, accuracy} (a shop: <pk>, or the hotspot itself) · switch {on}."""
    if "printing" not in _enabled():
        return Response({"error": "The print server module is off."}, status=400)
    from apps.printing.market_views import host_from
    from apps.printing.models import PrintShop
    from apps.printing.services import market
    from apps.printing.services.pipeline import agent as print_agent
    if action == "scan" and request.method == "GET":
        return Response({"devices": [d for d in market.candidates() if not d["hosted"]][:30]})
    if request.method != "POST":
        return Response({"error": "POST"}, status=405)
    if not _can_change(request):
        return _denied()
    d = request.data
    who = f"app:{request.user.username}"
    try:
        if action == "probe":
            try:
                return Response(print_agent("print_probe", host=str(d.get("ip") or ""), timeout=40))
            except Exception as exc:
                return Response({"ok": False, "error": str(exc)})
        if action == "host":
            shop, notes = host_from(d, by=who)
            audit(request, "print-market.host", shop, provider=shop.provider.name, ip=shop.ip, via="app")
            return Response({"ok": True, "shop": _shop_app(shop), "notes": notes, "pin": shop.provider.desk_pin,
                             "desk": f"/print/desk/{shop.provider.desk_token}/", "needs_apply": True})
        if action == "place":
            p = market.valid_place(d.get("lat"), d.get("lng"))
            if not p:
                return Response({"error": "No GPS position came with it."}, status=400)
            if pk:
                s = PrintShop.objects.filter(pk=pk).first()
                if not s:
                    return Response({"error": "no such printer"}, status=404)
                s.lat, s.lng = p
                s.accuracy = float(d["accuracy"]) if d.get("accuracy") not in (None, "") else None
                s.located_by, s.located_at = who[:60], timezone.now()
                s.save()
                return Response({"ok": True, "shop": _shop_app(s)})
            ms = market.ms()
            ms.site_lat, ms.site_lng = p
            ms.save()
            return Response({"ok": True})
        if action == "switch":
            ms = market.ms()
            ms.enabled = bool(d.get("on"))
            ms.save()
            audit(request, "print-market." + ("on" if ms.enabled else "off"), None, via="app")
            return Response({"ok": True, "on": ms.enabled, "needs_apply": ms.enabled})
    except (market.MarketError, ValueError, ArithmeticError) as exc:
        return Response({"error": str(exc)}, status=400)
    return Response({"error": "unknown action"}, status=404)
