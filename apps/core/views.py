import datetime
import json

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from agent import client as agent

from .crud import Col, Crud, SingletonCrud
from .models import ApplianceSettings, ApplyRecord, AuditLog, Module, UserProfile, audit, role_of
from .services import apply as apply_svc


def healthz(request):
    return JsonResponse({"ok": True, "agent": agent.available(), "version": settings.VERSION})


class DashboardView(View):
    """Overview. Sales come from one place only (apps/billing/services/source.py): TapTap when connected, else this box."""

    def get(self, request):
        from apps.billing.services import source
        from apps.devices.models import Device
        from apps.hotspot.models import Session, Voucher
        from apps.monitoring.models import Alert
        from apps.network.models import WanLink
        from django.core.cache import cache

        from .modules import enabled_keys
        today, now = timezone.localdate(), timezone.localtime()
        two_weeks = source.report(today - datetime.timedelta(days=27), today)
        one_day = source.report(today)
        amounts = [a for _d, a, _n in two_weeks["daily"]]
        week, before = sum(amounts[-7:]), sum(amounts[-14:-7])
        live = cache.get("ehs:live") or {}
        wans = list(WanLink.objects.filter(enabled=True))
        for w in wans:
            w.rx, w.tx = live.get(f"if:{w.iface}:rx") or 0, live.get(f"if:{w.iface}:tx") or 0
        devs = Device.objects.exclude(kind__in=["gateway", "client"])
        online = Session.objects.filter(status="active").count()
        unused = Voucher.objects.filter(status="unused").count()
        used_week = Voucher.objects.filter(first_used_at__date__gt=today - datetime.timedelta(days=7)).count()
        mods = enabled_keys()
        up, total = devs.filter(status="up").count(), devs.count()
        lines_up = sum(1 for w in wans if w.is_up)
        ctx = {
            "s": one_day, "week": week, "week_change": round((week - before) / before * 100) if before else None, "part_of_day": "morning" if now.hour < 12 else "afternoon" if now.hour < 18 else "evening",
            "best_day": max(two_weeks["daily"][-14:], key=lambda r: r[1], default=None), "yesterday": two_weeks["daily"][-2][1],
            "sessions": online, "vouchers_unused": unused, "vouchers_used_today": Voucher.objects.filter(first_used_at__date=today).count(),
            "stock_days": round(unused / (used_week / 7)) if used_week else None,
            "wans": wans, "lines_up": lines_up, "rx": sum(w.rx for w in wans), "tx": sum(w.tx for w in wans),
            "dev_up": up, "dev_down": devs.filter(status="down").count(), "dev_total": total,
            "alerts": Alert.objects.filter(acknowledged=False)[:6], "alert_count": Alert.objects.filter(acknowledged=False).count(),
            "live": live, "recent_sessions": Session.objects.filter(status="active").select_related("voucher__plan", "member")[:8],
            "gauges": [("CPU", live.get("cpu"), "%", 100, 75, 90), ("Memory", live.get("mem"), "%", 100, 80, 92), ("Disk", live.get("disk"), "%", 100, 80, 90), ("Heat", live.get("temp"), "°", 100, 75, 85)],
            "fv": _file_vouchers(today) if "files" in mods else None,
            "dash_json": json.dumps({
                "sales": [[d.strftime("%d %b"), a, n] for d, a, n in two_weeks["daily"][-14:]], "online": online, "crowd": _crowd(now),
                "wans": [{"n": w.name, "up": w.is_up, "rx": w.rx, "tx": w.tx} for w in wans], "devices": [up, total], "currency": one_day["currency"]}).replace("<", "\\u003c"),
            "addr_tip": _addr_tip(),
            "health_tip": _health_tip(),
        }
        if request.user.check_password("easyhotspot"):
            messages.warning(request, "You are using the factory password. Change it now under your name → Password.")
        if not ApplianceSettings.get().setup_complete and role_of(request.user) == "superadmin":
            messages.info(request, "Welcome! Run the setup wizard to configure WAN, hotspot and branding in 2 minutes.")
        return render(request, "core/dashboard.html", ctx)


def _crowd(now):
    """People online over the last 24 hours, one number per half hour."""
    from django.core.cache import cache
    out = cache.get("dash:crowd")
    if out is None:
        from apps.monitoring.models import MetricSample
        start, slots = now - datetime.timedelta(hours=24), {}
        for ts, v in MetricSample.objects.filter(key="sessions", ts__gte=start).values_list("ts", "value"):
            i = min(47, int((ts - start).total_seconds() // 1800))
            slots[i] = max(slots.get(i, 0), v or 0)
        out = [[int((start + datetime.timedelta(minutes=30 * i + 15)).timestamp()), slots.get(i)] for i in range(48)] if slots else []
        cache.set("dash:crowd", out, 120)
    return out


def _file_vouchers(today):
    try:
        from apps.fvouchers.models import FileVoucher, Redemption
        if not FileVoucher.objects.exists():
            return None
        return {"scans": Redemption.objects.filter(undone_at=None, created__date=today).count(), "ready": FileVoucher.objects.filter(status="ready").count(),
                "last": Redemption.objects.filter(undone_at=None).select_related("voucher__campaign", "partner").first()}
    except Exception:                         # the dashboard never fails because of a small card
        return None


def _addr_tip():
    """"Give the box a fixed address" — while one of its private internet-side addresses comes from DHCP."""
    from django.core.cache import cache
    tip = cache.get("dash:addr-tip")
    if tip is None:
        tip = {}
        try:
            from apps.network.address import recommendation
            st = recommendation()
            if st:
                tip = {"ip": st["ip"], "iface": st["wan"].iface, "name": st["wan"].name, "routers": st["routers"]}
        except Exception:
            pass
        cache.set("dash:addr-tip", tip, 300)
    return tip


def _health_tip():
    """The box slept, froze or stopped suddenly in the last day → a line on the dashboard."""
    from django.core.cache import cache
    tip = cache.get("dash:health-tip")
    if tip is None:
        try:
            from .health import summary_line
            tip = summary_line() or {}
        except Exception:                     # the dashboard never fails because of this line
            tip = {}
        cache.set("dash:health-tip", tip, 120)
    return tip


# ------------------------------------------------------------------ System › Box health (sleep, freezes, stops)
class HealthView(View):
    def get(self, request):
        from . import health
        r = health.report()
        hist = r.get("history") or []
        series = {k: [[round(x["t"]), x.get(k)] for x in hist] for k in
                  ("memory_some", "io_some", "cpu_some", "mem_avail_pct", "temp")}
        return render(request, "core/health.html", {
            "r": r, "events": list(reversed(r.get("events", [])))[:60], "series_json": json.dumps(series),
            "now_json": json.dumps(r.get("now") or {}),
            "can_fix": role_of(request.user) in ("superadmin", "admin"),
            "off": [c for c in r.get("checks", []) if c.get("ok") is False and c.get("key") not in r.get("off", [])],
        })

    def post(self, request):
        _term_admin(request)
        from . import health
        action, key = request.POST.get("action"), request.POST.get("key") or None
        if action == "restart_agent":             # it doesn't answer, so it can't do this itself (sudo, one rule)
            ok, msg = health.restart_agent(by=request.user.username)
            audit(request, "agent-restart", None, ok=ok)
            (messages.success if ok else messages.error)(request, msg)
            return redirect("/system/health/")
        try:
            if action == "fix":
                res = health.fix([key] if key else None)
                on = res.get("on") or []
                audit(request, "health-protect", None, on=on)
                if res.get("skipped"):
                    messages.info(request, res["skipped"])
                elif on:
                    reboot = [k for k in on if k in ("cstate", "aspm")]
                    messages.success(request, f"Switched on: {health.named(on)}."
                                     + (" It takes effect at the next restart." if reboot else ""))
                else:
                    messages.info(request, "Everything was already on.")
            elif action == "undo" and key:
                health.undo(key)
                audit(request, "health-unprotect", None, key=key)
                messages.warning(request, f"Switched off: {health.named([key])}.")
        except agent.AgentError as e:
            messages.error(request, f"The box could not do that: {e}")
        from django.core.cache import cache
        cache.delete("dash:health-tip")
        return redirect("/system/health/")


class HealthLiveView(View):
    def get(self, request):
        from . import health
        try:
            r = agent.call("health", timeout=10, history=False)
        except agent.AgentError as e:
            return JsonResponse({"error": str(e)}, status=503)
        return JsonResponse({"now": r.get("now"), "uptime": r.get("uptime"), "holder": r.get("holder"),
                             "events": len(r.get("events", [])), "app": health.app_checks(
                                 (r.get("machine") or {}).get("ram_mb"))})


class ApplyView(View):
    def post(self, request):
        safe = request.POST.get("safe", "1") == "1"
        rec = apply_svc.apply_config(request, safe=safe)
        return JsonResponse({"status": rec.status, "error": rec.error, "safe_seconds": rec.safe_seconds,
                             "summary": rec.summary})


class ConfirmView(View):
    def post(self, request):
        try:
            res = apply_svc.confirm(request)
        except agent.AgentError as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=502)
        audit(request, "confirm")
        return JsonResponse({"ok": True, **(res or {})})


class RollbackView(View):
    def post(self, request):
        try:
            res = apply_svc.rollback(request)
        except agent.AgentError as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=502)
        audit(request, "rollback")
        return JsonResponse({"ok": True, **(res or {})})


class AppliesView(View):
    def get(self, request):
        return render(request, "core/applies.html", {"records": ApplyRecord.objects.select_related("user")[:100]})


class ApplyDetailView(View):
    def get(self, request, pk):
        return render(request, "core/apply_detail.html", {"rec": get_object_or_404(ApplyRecord, pk=pk)})


class SettingsCrud(SingletonCrud):
    model = ApplianceSettings
    slug = "settings"
    title = "Appliance settings"
    icon = "bi-gear"
    fields = ["hostname", "business_name", "business_phone", "business_email", "currency", "logo",
              "safe_apply_seconds", "report_email", "telegram_bot_token", "telegram_chat_id"]
    sections = [("Identity", ["hostname", "business_name", "business_phone", "business_email", "currency", "logo"]),
                ("Safety", ["safe_apply_seconds"]),
                ("Reports", ["report_email", "telegram_bot_token", "telegram_chat_id"])]

    @classmethod
    def base_url(cls):
        return "/system/settings/"


class ModulesView(View):
    def get(self, request):
        from apps.taptap import license as L
        from apps.taptap.models import ModuleOrder

        from .modules import MODULES, enabled_keys, wanted_keys
        on, wanted = enabled_keys(use_cache=False), wanted_keys()
        mods = [{**m, "enabled": m["key"] in wanted, "running": m["key"] in on} for m in L.catalog(MODULES)]
        orders = list(ModuleOrder.objects.exclude(status="cancelled", ref="")[:12])
        for o in orders:
            o.qr = L.pay_qr(o.pay_url) if o.status == "pending" and o.pay_url else ""
        sell = [m for m in mods if m["lic"] and m["lic"].get("access") == "paid"] + \
               [dict(x, enabled=True, running=x["lic"]["use"]) for x in L.extras()]
        return render(request, "core/modules.html", {
            "mods": mods, "extras": L.extras(), "orders": orders, "lic": L.summary(), "methods": L.METHODS,
            "sell": {m["key"]: m for m in sell}, "subscribe": request.GET.get("subscribe", ""),
            "can_buy": role_of(request.user) in ("superadmin", "admin")})

    def post(self, request):
        from .modules import BY_KEY, MODULES, invalidate
        if role_of(request.user) not in ("superadmin", "admin"):
            return HttpResponseForbidden()
        if request.POST.get("action") in ("order", "trial", "reference", "cancel", "ask"):
            return self._shop(request)
        from .modules import cannot
        single = request.POST.get("single")          # "Turn on" button from a module-off page
        if single:
            if single not in BY_KEY:
                return HttpResponseForbidden()
            want = request.POST.get("enabled", "1") == "1"
            stop = cannot(single) if want else ""
            if stop:
                messages.error(request, f"{BY_KEY[single]['label']} cannot run on this box. {stop}")
                return redirect("/system/modules/")
            Module.objects.update_or_create(key=single, defaults={"enabled": want})
            changed = {single: want}
        else:
            changed = {}
            for m in MODULES:
                want = request.POST.get(m["key"]) == "on"
                row = Module.objects.filter(key=m["key"]).first()
                before = row.enabled if row else m["default"]
                if want and not before and cannot(m["key"]):
                    messages.error(request, f"{m['label']} cannot run on this box. {cannot(m['key'])}")
                    want = False
                if before != want:
                    changed[m["key"]] = want
                Module.objects.update_or_create(key=m["key"], defaults={"enabled": want})
        invalidate()
        audit(request, "modules", None, changed=changed)
        if any(BY_KEY[k].get("service") for k in changed):
            from .services.apply import recheck_dirty
            recheck_dirty()
            messages.info(request, "A module that runs a service changed — press Apply to start or stop it.")
        names = ", ".join(f"{BY_KEY[k]['label']} {'on' if v else 'off'}" for k, v in changed.items())
        messages.success(request, f"Modules updated: {names}." if names else "No changes.")
        from .modules import locked
        waiting = [BY_KEY[k]["label"] for k, v in changed.items() if v and locked(k)]
        if waiting:
            messages.warning(request, f"{', '.join(waiting)}: switched on, and starts once its subscription is paid.")
        nxt = request.POST.get("next", "")
        return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else "/system/modules/")


def _shop_post(view, request):
    from apps.taptap import license as L
    from apps.taptap.models import ModuleOrder
    act, p = request.POST.get("action"), request.POST
    back = "/system/modules/#orders"
    try:
        if act in ("order", "trial"):
            o = L.order(p.get("module", ""), "trial" if act == "trial" else p.get("period", "month"),
                        p.get("method", "wave"), p.get("reference", ""), p.get("phone", ""), request.user)
            audit(request, "module.order", None, module=o.module, period=o.period, method=o.method)
            messages.success(request, "Free trial asked — it starts within a minute." if o.period == "trial" else
                             ("Order sent to TapTap — the Wave payment link appears here in a moment." if o.method == "wave"
                              else "Order sent — TapTap checks your payment and turns it on (you are told here)."))
        elif act in ("reference", "cancel"):
            o = ModuleOrder.objects.filter(pk=p.get("id")).first()
            if o is None:
                raise ValueError("That order is gone.")
            if act == "reference":
                L.add_reference(o, p.get("reference", ""), p.get("phone", ""))
                messages.success(request, "Transaction id sent to TapTap.")
            else:
                L.cancel(o)
                audit(request, "module.order.cancel", None, module=o.module, ref=o.ref)
                messages.info(request, "Cancelled.")
        elif act == "ask":
            from apps.taptap.fleet import checkin
            r = checkin(force=True, timeout=12)
            messages.success(request, "TapTap answered — up to date.") if r else \
                messages.warning(request, "TapTap did not answer — the box keeps trying every minute.")
            back = "/system/modules/"
    except ValueError as e:
        messages.error(request, str(e))
        back = "/system/modules/"
    return redirect(back)


ModulesView._shop = _shop_post


class ErrorsView(View):
    def get(self, request):
        if role_of(request.user) not in ("superadmin", "admin"):
            return HttpResponseForbidden()
        from .errors import grouped
        errors, code = grouped()
        return render(request, "core/errors.html", {"errors": errors[:100], "code": code,
                                                    "older": sum(1 for e in errors if e["older"])})

    def post(self, request):
        if role_of(request.user) not in ("superadmin", "admin"):
            return HttpResponseForbidden()
        from .errors import clear
        act = request.POST.get("action")
        if act == "older":
            n = clear(older=True)
        elif act == "all":
            n = clear(everything=True)
        else:
            n = clear(refs=request.POST.getlist("ref"))
        audit(request, "errors.clear", None, what=act or "one", removed=n)
        messages.success(request, f"{n} error{'s' if n != 1 else ''} cleared from the log.")
        return redirect("/system/errors/")


class AuditView(View):
    def get(self, request):
        logs = list(AuditLog.objects.select_related("user")[:300])
        for x in logs:                   # not detail.items in the template: a detail may itself be called "items"
            x.pairs = list(x.detail.items()) if isinstance(x.detail, dict) else [("detail", x.detail)] if x.detail else []
        return render(request, "core/audit.html", {"logs": logs})


class UsersView(View):
    def get(self, request):
        User = get_user_model()
        users = User.objects.select_related("profile").order_by("username")
        return render(request, "core/users.html", {"users": users, "roles": UserProfile.ROLES})

    def post(self, request):
        if role_of(request.user) not in ("superadmin", "admin"):
            return HttpResponseForbidden()
        User = get_user_model()
        action = request.POST.get("action")
        if action == "create":
            username = request.POST.get("username", "").strip()
            pw = request.POST.get("password", "")
            role = request.POST.get("role", "viewer")
            if role == "superadmin" and role_of(request.user) != "superadmin":
                role = "admin"
            if not username or len(pw) < 8 or User.objects.filter(username=username).exists():
                messages.error(request, "Username must be unique and password at least 8 characters.")
                return redirect("/system/users/")
            u = User.objects.create_user(username=username, password=pw, email=request.POST.get("email", ""),
                                         is_staff=role in ("superadmin", "admin"), is_superuser=role == "superadmin")
            UserProfile.objects.update_or_create(user=u, defaults={"role": role, "phone": request.POST.get("phone", "")})
            audit(request, "user-create", u, role=role)
            messages.success(request, f"User {username} created.")
        elif action in ("role", "password", "toggle"):
            u = get_object_or_404(User, pk=request.POST.get("user"))
            if u == request.user and action != "password":
                messages.error(request, "You cannot change your own role or disable yourself.")
                return redirect("/system/users/")
            if action == "role":
                role = request.POST.get("role")
                UserProfile.objects.update_or_create(user=u, defaults={"role": role})
                u.is_superuser, u.is_staff = role == "superadmin", role in ("superadmin", "admin")
                u.save()
            elif action == "password":
                pw = request.POST.get("password", "")
                if len(pw) < 8:
                    messages.error(request, "Password must be at least 8 characters.")
                    return redirect("/system/users/")
                u.set_password(pw)
                u.save()
            else:
                u.is_active = not u.is_active
                u.save()
            audit(request, f"user-{action}", u)
            messages.success(request, "User updated.")
        return redirect("/system/users/")


class ConsoleGuardView(View):
    """System › Box console: the PIN of the box's own screen, its recovery key, auto-lock, hardware lockdown."""

    def _ctx(self, request, **extra):
        from apps.security.models import SecurityEvent
        from .models import ConsoleGuard
        from .services import console_guard as cg
        events = SecurityEvent.objects.filter(category__startswith="Console").order_by("-ts")[:25]
        try:
            from agent import client as agent
            facts = agent.call("console_facts", timeout=10)
        except Exception:
            facts = {}
        return {"g": ConsoleGuard.get(), "st": cg.status(), "events": events, "facts": facts,
                "admin": role_of(request.user) in ("superadmin", "admin"), **extra}

    def get(self, request):
        return render(request, "core/console_guard.html", self._ctx(request))

    def post(self, request):
        from .services import console_guard as cg
        if role_of(request.user) not in ("superadmin", "admin"):
            return HttpResponseForbidden("Only an admin can change the box console")
        a, who, extra = request.POST.get("action"), request.user.username, {}
        try:
            if a == "pin":
                if cg.guard().pin_hash and not check_password_for(request):
                    raise cg.GuardError("Type your own password to change the console PIN.")
                pin = request.POST.get("pin", "").strip()
                if pin != request.POST.get("pin2", "").strip():
                    raise cg.GuardError("The two PINs differ.")
                cg.set_pin(pin, by=who)
                audit(request, "console.pin")
                messages.success(request, "Console PIN saved. The box's screen now unlocks with it.")
                if not cg.guard().recovery_hash:
                    extra["key"] = cg.new_recovery_key(by=who)
                    audit(request, "console.recovery-key")
            elif a == "recovery":
                if not check_password_for(request):
                    raise cg.GuardError("Type your own password to make a new recovery key.")
                extra["key"] = cg.new_recovery_key(by=who)
                audit(request, "console.recovery-key")
            elif a == "settings":
                g = cg.guard()
                g.idle_minutes = max(1, min(30, int(request.POST.get("idle_minutes") or 3)))
                g.alert_unlock = request.POST.get("alert_unlock") == "on"
                g.save(update_fields=["idle_minutes", "alert_unlock", "updated"])
                audit(request, "console.settings", idle=g.idle_minutes, alert=g.alert_unlock)
                messages.success(request, "Saved. The console uses it from its next unlock.")
            elif a == "lock":
                cg.request_lock(by=who)
                audit(request, "console.lock")
                messages.success(request, "The box's console locks within a few seconds.")
            elif a == "lockdown_on":
                res = cg.lockdown(True, key=request.POST.get("key", ""), by=who)
                audit(request, "console.lockdown", on=True)
                messages.success(request, "Hardware locked down: " + "; ".join(res.get("notes", [])) + ".")
            elif a == "lockdown_off":
                if not check_password_for(request):
                    raise cg.GuardError("Type your own password to turn the hardware lockdown off.")
                res = cg.lockdown(False, by=who)
                audit(request, "console.lockdown", on=False)
                messages.success(request, "; ".join(res.get("notes", [])) + ".")
        except (cg.GuardError, ValueError) as e:
            messages.error(request, str(e))
        except Exception as e:      # the agent (root) said no: show why, change nothing else
            messages.error(request, f"The box could not do it: {e}")
        if extra.get("key"):        # shown once, never stored in clear
            return render(request, "core/console_guard.html", self._ctx(request, **extra))
        return redirect("/system/console/")


def check_password_for(request):
    return request.user.check_password(request.POST.get("password", ""))


class LiveShellView(View):
    """The top-bar status (unapplied changes, update ready, dry-run) on its own, so every open page can keep
    it current with a tiny request instead of re-rendering itself (see static/js/ehs-live.js)."""

    def get(self, request):
        return render(request, "_shell_status.html")


class LivePulseView(View):
    """The live pulse (apps/core/pulse.py): ?t=iot,cctv → the version of each topic. A few bytes, no data:
    open pages poll it every few seconds and refetch only what changed."""

    def get(self, request):
        from django.http import JsonResponse

        from . import pulse
        topics = [t.strip() for t in request.GET.get("t", "").split(",") if t.strip()]
        r = JsonResponse({"v": pulse.versions(topics)})
        r["Cache-Control"] = "no-store"
        return r


class AccountView(View):
    def get(self, request):
        from rest_framework.authtoken.models import Token
        token = Token.objects.filter(user=request.user).first()
        return render(request, "core/account.html", {"token": token})

    def post(self, request):
        from rest_framework.authtoken.models import Token
        if request.POST.get("action") == "token":
            Token.objects.filter(user=request.user).delete()
            Token.objects.create(user=request.user)
            messages.success(request, "New API token generated.")
            return redirect("/account/")
        old, new = request.POST.get("old", ""), request.POST.get("new", "")
        if not request.user.check_password(old) or len(new) < 8:
            messages.error(request, "Current password wrong or new password shorter than 8 characters.")
        else:
            request.user.set_password(new)
            request.user.save()
            update_session_auth_hash(request, request.user)
            audit(request, "password-change")
            messages.success(request, "Password changed.")
        return redirect("/account/")


class PowerView(View):
    def post(self, request):
        if role_of(request.user) not in ("superadmin", "admin"):
            return HttpResponseForbidden()
        action = request.POST.get("action")
        audit(request, f"power-{action}")
        agent.call("power", action=action)
        messages.warning(request, f"The box will {action} in a few seconds.")
        return redirect("/")


class SetupWizardView(View):
    """Two-minute first-run: pick WAN/LAN ports, hotspot network, business name, first plans."""

    def get(self, request):
        from apps.network.address import lease
        from apps.network.services import default_route_iface, detect_interfaces
        ifaces = detect_interfaces()
        up = default_route_iface() or next((i["name"] for i in ifaces if i["ipv4"]), "")
        now = lease(up) if up else {}
        return render(request, "core/wizard.html", {"ifaces": ifaces, "s": ApplianceSettings.get(), "uplink": up,
                                                    "now": now})

    def post(self, request):
        from apps.network.services import quick_setup
        fixed = None
        if request.POST.get("addressing") == "fixed":
            fixed = {"address": request.POST.get("fixed_address", ""), "gateway": request.POST.get("fixed_gateway", ""),
                     "dns": request.POST.get("fixed_dns", ""), "iface": request.POST.get("fixed_iface", "")}
        wans = request.POST.getlist("wan")
        try:
            quick_setup(
                business=request.POST.get("business", "My Hotspot"),
                wan_ifaces=wans,
                hotspot_ifaces=request.POST.getlist("hotspot"),
                lan_ifaces=request.POST.getlist("lan"),
                hotspot_cidr=request.POST.get("hotspot_cidr", "10.20.0.1/22"),
                lan_cidr=request.POST.get("lan_cidr", "10.10.0.1/24"),
                starter_plans=request.POST.get("starter_plans") == "on",
                wan_fixed=fixed, serve_dhcp=request.POST.get("serve_dhcp") == "on",
                serve_dns=request.POST.get("serve_dns") == "on",
            )
        except ValueError as e:
            messages.error(request, str(e))
            return redirect("/setup/")
        audit(request, "setup-wizard")
        if fixed:
            # the browser may be on the address that is about to change: apply now, and follow the box
            from apps.network import address as A
            from apps.network.models import WanLink
            w = WanLink.objects.get(iface=fixed["iface"] if fixed.get("iface") in wans else wans[0])
            live = (A.lease(w.iface).get("address") or "").split("/")[0]
            plan = {"wan": str(w.pk), "name": w.name, "iface": w.iface, "old": live, "new": w.ip,
                    "by": request.user.get_username()}
            res = A.begin_change(plan, request.get_host())
            return render(request, "core/wizard_moving.html", {"res": res, "plan": plan})
        messages.success(request, "Setup saved. Press “Apply” at the top to activate it — safe mode will roll back "
                                  "automatically if you lose access.")
        return redirect("/")


# ------------------------------------------------------------------ System › Terminal (`ehs` in the browser)
def _term_admin(request):
    if role_of(request.user) not in ("superadmin", "admin"):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied


class TerminalView(View):
    RECIPES = [        # (label, command, run it at once — else it waits for you to finish typing)
        ("The box", [("Overview", "status", 1), ("Its address", "ip show", 1), ("Is it online?", "net check", 1),
                     ("Apply (safe mode)", "apply", 1), ("Live sessions", "top", 1), ("Recent errors", "errors", 1),
                     ("Box health", "health", 1)]),
        ("Address & DHCP/DNS", [("Fixed address…", "ip fixed ", 0), ("Free addresses", "ip free", 1),
                                ("Who hands out addresses?", "serve scan", 1), ("DHCP/DNS status", "serve status", 1)]),
        ("Hotspot", [("Vouchers", "voucher list", 1), ("Make vouchers…", "voucher gen ", 0), ("Plans", "plan list", 1),
                     ("Who is online", "session list", 1), ("Today's report", "report", 1)]),
        ("Routers & network", [("MikroTik terminal", "ros", 1), ("RADIUS logins, 60 s", "update radius 60", 1),
                               ("Internet lines", "wan list", 1), ("Networks", "net list", 1), ("Ping…", "diag ping ", 0)]),
        ("Ask a question", [("Heavy users", "session list where data > 2GB sort data desc", 1),
                            ("Online longest", "session list top 10 by time", 1),
                            ("Data used now", "session list | sum data", 1),
                            ("Unused per plan", "voucher list where status = unused count by plan", 1),
                            ("Routers", "router list", 1), ("A router, live…", "router ", 0),
                            ("Rules", "rules", 1), ("How to ask", "help filters", 1)]),
        ("TP-Link fleet", [("The fleet", "tplink list", 1), ("Scan for TP-Links", "tplink scan", 1),
                           ("Firmware spread", "tplink firmware", 1), ("Busiest", "tplink list sort clients desc top 10", 1),
                           ("Not answering", "tplink list where state ~ answering", 1), ("One router…", "tplink show ", 0)]),
        ("Clean-up", [("What could be cleared", "cleanup", 1), ("Look at the routers too", "cleanup look", 1),
                      ("Codes that are over", "cleanup show ended-codes", 1), ("What was cleared", "cleanup history", 1)]),
        ("Safety", [("Security status", "security status", 1), ("Backups", "backup list", 1),
                    ("Update status", "update status", 1), ("Ask the manual…", "help ", 0)]),
    ]

    LINUX = ("Linux, as root", [("Ping…", "ping ", 0), ("Sockets in use", "ss -tulpn", 1),
                                ("Addresses", "linux ip -br addr", 1), ("Routes", "linux ip route", 1),
                                ("Errors in the log", "journalctl -p err -n 100", 1),
                                ("Kernel messages", "dmesg -T --level=err,warn", 1), ("Disks", "df -h", 1),
                                ("Memory", "free -h", 1), ("Watch packets…", "tcpdump -i ", 0),
                                ("Firewall as it runs", "nft list ruleset", 1), ("All Linux tools", "linux", 1)])

    def get(self, request):
        _term_admin(request)
        from . import rootshell as RS
        from . import webterm
        live = [x["sid"] for x in webterm.sessions(request.user) if x["alive"] and not x.get("title")]   # not routers
        lvl = RS.level()
        recipes = list(self.RECIPES)
        if RS.allows("tools"):
            items = list(self.LINUX[1]) + ([("Root shell", "root", 1)] if RS.allows("root") else [])
            recipes.insert(1, (self.LINUX[0], items))
        return render(request, "core/terminal.html", {"recipes": recipes, "live_sids": json.dumps(live),
                                                      "reference": webterm.reference(), "level": lvl,
                                                      "level_name": RS.NAMES[lvl],
                                                      "recordings": RS.sessions()[:12]})


class TerminalRecordingView(View):
    """One recorded root shell session (System › Terminal → Root shell sessions)."""

    def get(self, request, name):
        _term_admin(request)
        from agent import client as agent_client

        from . import rootshell as RS
        try:
            rec = RS.session(name)
        except (agent_client.AgentError, ValueError) as e:
            messages.error(request, f"That recording is not there: {e}")
            return redirect("/system/terminal/")
        return render(request, "core/terminal_recording.html", {"rec": rec})


class TerminalApi(View):
    def post(self, request, sid=None, op="start"):
        _term_admin(request)
        from . import webterm
        try:
            if op == "start":
                new = webterm.start(request.user, request.POST.get("cols", 100), request.POST.get("rows", 30))
                audit(request, "terminal-open", None, session=new)
                return JsonResponse({"sid": new})
            d = webterm.own(sid, request.user)
            if op == "in":
                if request.content_type == "application/json":
                    webterm.write(d, str(json.loads(request.body or b"{}").get("data", "")))
                else:
                    webterm.write(d, request.POST.get("data", ""))
            elif op == "size":
                webterm.resize(d, request.POST.get("cols", 100), request.POST.get("rows", 30))
            elif op == "stop":
                webterm.stop(d)
            return JsonResponse({"ok": True})
        except ValueError as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=429)
        except LookupError as e:
            return JsonResponse({"ok": False, "error": str(e)}, status=404)

    def get(self, request, sid=None, op="out"):
        _term_admin(request)
        from django.http import HttpResponse
        from . import webterm
        try:
            d = webterm.own(sid, request.user)
        except LookupError:
            return JsonResponse({"ok": False, "error": "no such session", "done": True}, status=404)
        if op == "transcript":
            r = HttpResponse(webterm.transcript(d), content_type="text/plain; charset=utf-8")
            r["Content-Disposition"] = f'attachment; filename="ehs-terminal-{sid}.txt"'
            return r
        data, off, done = webterm.read(d, int(request.GET.get("o", 0) or 0), wait=float(request.GET.get("w", 1.0)))
        return JsonResponse({"data": webterm.encode(data), "o": off, "done": done})


class EmailSettingsView(View):
    """System › Email: the account the box sends email with (payslips, invoices, EasySign, reports, alarms)."""

    def _guard(self, request):
        return role_of(request.user) in ("superadmin", "admin")

    def get(self, request):
        if not self._guard(request):
            return HttpResponseForbidden()
        from .models import MailSettings
        from .services import mail
        m = MailSettings.get()
        return render(request, "core/email.html", {
            "m": m, "presets": mail.PRESETS, "has_password": bool(m.password_enc), "ready": mail.ready(),
            "env_host": settings.EMAIL_HOST, "sender": mail.sender(m) if m.enabled else "",
            "me": request.user.email or ""})

    def post(self, request):
        if not self._guard(request):
            return HttpResponseForbidden()
        from .models import MailSettings
        from .services import mail
        m = MailSettings.get()
        d = request.POST
        act = d.get("action", "save")
        if act in ("save", "test"):
            m.host = d.get("host", "").strip()[:200]
            try:
                m.port = max(1, min(65535, int(d.get("port") or 587)))
            except ValueError:
                m.port = 587
            m.security = d.get("security") if d.get("security") in dict(MailSettings.SECURITY) else "starttls"
            m.username = d.get("username", "").strip()[:200]
            if d.get("password"):
                m.password_enc = mail.lock(d["password"])
            elif d.get("forget_password"):
                m.password_enc = ""
            m.from_name = d.get("from_name", "").strip()[:120]
            m.from_email = d.get("from_email", "").strip()[:254]
            m.reply_to = d.get("reply_to", "").strip()[:254]
            m.enabled = bool(d.get("enabled")) and bool(m.host)
            for f, label in (("from_email", "From address"), ("reply_to", "Reply-to address")):
                v = getattr(m, f)
                if v and ("@" not in v or " " in v):
                    messages.error(request, f"{label}: that does not look like an email address.")
                    return redirect("/system/email/")
            m.save()
            audit(request, "system.email", what=act, host=m.host, enabled=m.enabled)
        if act == "test":
            to = d.get("test_to", "").strip() or request.user.email
            if not to or "@" not in to:
                messages.error(request, "Type the address to send the test to.")
                return redirect("/system/email/")
            ok, err = mail.test(m, to)
            if ok:
                messages.success(request, f"Test email sent to {to}. Check the inbox (and the spam folder).")
            else:
                messages.error(request, f"The test failed: {err}")
        elif act == "off":
            m.enabled = False
            m.save(update_fields=["enabled", "updated"])
            messages.success(request, "The box stopped using this account.")
        else:
            messages.success(request, "Saved." + ("" if m.enabled else " Switch it on to send with this account."))
        return redirect("/system/email/")
