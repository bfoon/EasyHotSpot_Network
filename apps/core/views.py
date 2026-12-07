import datetime
import json

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.db.models import Count, Sum
from django.db.models.functions import TruncDate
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
    def get(self, request):
        from apps.billing.models import Sale
        from apps.devices.models import Device
        from apps.hotspot.models import Session, Voucher
        from apps.monitoring.models import Alert
        from apps.network.models import WanLink
        from django.core.cache import cache
        today = timezone.localdate()
        sales_today = Sale.objects.filter(created__date=today)
        since = today - datetime.timedelta(days=13)
        daily = {r["d"]: float(r["t"] or 0) for r in Sale.objects.filter(created__date__gte=since)
                 .annotate(d=TruncDate("created")).values("d").annotate(t=Sum("amount"))}
        revenue = [[(since + datetime.timedelta(days=i)).strftime("%d %b"), daily.get(since + datetime.timedelta(days=i), 0)]
                   for i in range(14)]
        devs = Device.objects.exclude(kind__in=["gateway", "client"])
        ctx = {
            "sales_today": sales_today.aggregate(t=Sum("amount"))["t"] or 0,
            "sales_count": sales_today.count(),
            "sessions": Session.objects.filter(status="active").count(),
            "vouchers_unused": Voucher.objects.filter(status="unused").count(),
            "vouchers_used_today": Voucher.objects.filter(first_used_at__date=today).count(),
            "wans": WanLink.objects.filter(enabled=True),
            "dev_up": devs.filter(status="up").count(), "dev_down": devs.filter(status="down").count(),
            "dev_total": devs.count(),
            "alerts": Alert.objects.filter(acknowledged=False)[:6],
            "top_plans": sales_today.values("plan__name").annotate(n=Count("id"), t=Sum("amount")).order_by("-t")[:5],
            "revenue_json": json.dumps(revenue),
            "live": cache.get("ehs:live") or {},
            "recent_sessions": Session.objects.filter(status="active").select_related("voucher__plan", "member")[:8],
        }
        if request.user.check_password("easyhotspot"):
            messages.warning(request, "You are using the factory password. Change it now under your name → Password.")
        if not ApplianceSettings.get().setup_complete and role_of(request.user) == "superadmin":
            messages.info(request, "Welcome! Run the setup wizard to configure WAN, hotspot and branding in 2 minutes.")
        return render(request, "core/dashboard.html", ctx)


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
        from .modules import MODULES, enabled_keys
        on = enabled_keys(use_cache=False)
        mods = [{**m, "enabled": m["key"] in on} for m in MODULES]
        return render(request, "core/modules.html", {"mods": mods})

    def post(self, request):
        from .modules import BY_KEY, MODULES, invalidate
        if role_of(request.user) not in ("superadmin", "admin"):
            return HttpResponseForbidden()
        single = request.POST.get("single")          # "Turn on" button from a module-off page
        if single:
            if single not in BY_KEY:
                return HttpResponseForbidden()
            want = request.POST.get("enabled", "1") == "1"
            Module.objects.update_or_create(key=single, defaults={"enabled": want})
            changed = {single: want}
        else:
            changed = {}
            for m in MODULES:
                want = request.POST.get(m["key"]) == "on"
                row = Module.objects.filter(key=m["key"]).first()
                before = row.enabled if row else m["default"]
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
        nxt = request.POST.get("next", "")
        return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else "/system/modules/")


class ErrorsView(View):
    def get(self, request):
        if role_of(request.user) not in ("superadmin", "admin"):
            return HttpResponseForbidden()
        from .errors import recent
        return render(request, "core/errors.html", {"errors": recent(100)})


class AuditView(View):
    def get(self, request):
        return render(request, "core/audit.html", {"logs": AuditLog.objects.select_related("user")[:300]})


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
        from apps.network.services import detect_interfaces
        ifaces = detect_interfaces()
        return render(request, "core/wizard.html", {"ifaces": ifaces, "s": ApplianceSettings.get()})

    def post(self, request):
        from apps.network.services import quick_setup
        try:
            quick_setup(
                business=request.POST.get("business", "My Hotspot"),
                wan_ifaces=request.POST.getlist("wan"),
                hotspot_ifaces=request.POST.getlist("hotspot"),
                lan_ifaces=request.POST.getlist("lan"),
                hotspot_cidr=request.POST.get("hotspot_cidr", "10.20.0.1/22"),
                lan_cidr=request.POST.get("lan_cidr", "10.10.0.1/24"),
                starter_plans=request.POST.get("starter_plans") == "on",
            )
        except ValueError as e:
            messages.error(request, str(e))
            return redirect("/setup/")
        audit(request, "setup-wizard")
        messages.success(request, "Setup saved. Press “Apply” at the top to activate it — safe mode will roll back "
                                  "automatically if you lose access.")
        return redirect("/")
