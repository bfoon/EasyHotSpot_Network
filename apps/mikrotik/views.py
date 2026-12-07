"""MikroTik controller pages (/mikrotik/) and the login page routers copy from the box (/mikrotik/page/…)."""
import hashlib
import hmac
import secrets

from django.conf import settings
from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.views import View

from apps.core.models import ApplianceSettings, audit, role_of
from apps.hotspot.models import Plan, Session

from .models import MikroTik, RadiusEvent
from .services import routeros


def _admin(request):
    return role_of(request.user) in ("admin", "superadmin")


def page_token(mt):
    return hmac.new(settings.SECRET_KEY.encode(), f"mt-login:{mt.pk}".encode(), hashlib.sha256).hexdigest()[:20]


def login_url(request, mt):
    host = mt.box_address or request.get_host().split(":")[0]
    return f"http://{host}/mikrotik/page/{mt.pk}/{page_token(mt)}/login.html"


def commands(mt, box, password):
    """What to paste in the MikroTik terminal so the box may manage it (and nothing more)."""
    return "\n".join([
        "# EasyHotSpot: a user only this box can use, over the API only",
        "/user group add name=easyhotspot policy=read,write,api,test,ftp,reboot,sensitive comment=\"EasyHotSpot box\"",
        f"/user add name={mt.username} group=easyhotspot address={box}/32 password=\"{password}\"",
        f"/ip service set api disabled=no address={box}/32" + (" " if not mt.use_ssl else ""),
    ] + ([f"/ip service set api-ssl disabled=no address={box}/32"] if mt.use_ssl else []))


def _fields(mt, data):
    mt.name = (data.get("name") or mt.name or "MikroTik").strip()[:60]
    mt.host = (data.get("host") or mt.host or "").strip()
    mt.api_port = int(data.get("api_port") or (8729 if data.get("use_ssl") else 8728))
    mt.use_ssl = bool(data.get("use_ssl"))
    mt.username = (data.get("username") or "easyhotspot").strip()[:60]
    if data.get("password"):
        mt.password = data["password"]
    mt.mode = data.get("mode") if data.get("mode") in ("hotspot", "monitor") else mt.mode
    mt.hotspot_profile = (data.get("hotspot_profile") or "").strip()[:60]
    mt.nas_ip = (data.get("nas_ip") or "").strip() or None


class Index(View):
    def get(self, request):
        routers = list(MikroTik.objects.all())
        for r in routers:
            r.box_sessions = Session.objects.filter(nas=r, status="active").count()
        guess = request.get_host().split(":")[0]
        return render(request, "mikrotik/index.html", {
            "routers": routers, "modes": MikroTik.MODES, "suggest_pw": secrets.token_urlsafe(12),
            "box_guess": guess, "dirty": ApplianceSettings.get().config_dirty,
            "today_logins": RadiusEvent.objects.filter(kind="auth", ok=True).count(),
        })

    def post(self, request):
        if not _admin(request):
            messages.error(request, "Only an admin can add routers.")
            return redirect("/mikrotik/")
        mt = MikroTik()
        _fields(mt, request.POST)
        if not mt.host:
            messages.error(request, "Enter the router's address.")
            return redirect("/mikrotik/")
        mt.save()
        audit(request, "mikrotik.add", mt, host=mt.host)
        ApplianceSettings.objects.update(config_dirty=True)       # the firewall must let its RADIUS in
        try:
            routeros.probe(mt)
            messages.success(request, f"{mt.name} answered: {mt.identity} · RouterOS {mt.version}. Next: Connect the hotspot.")
        except routeros.RouterError as e:
            mt.status, mt.error = "error", str(e)
            mt.save()
            messages.warning(request, f"Saved, but the router did not answer yet: {e}")
        return redirect(f"/mikrotik/{mt.pk}/")


class Detail(View):
    def get(self, request, pk):
        mt = get_object_or_404(MikroTik, pk=pk)
        users, users_error = [], ""
        try:
            users = routeros.active_users(mt)
        except Exception as e:
            users_error = str(e)
        by_ip = {s.ip: s for s in Session.objects.filter(nas=mt, status="active").select_related("voucher__plan", "member__plan")}
        for u in users:
            s = by_ip.get(u["ip"])
            u["session"] = s
            u["left"] = (s.voucher or s.member).seconds_left() if s and (s.voucher or s.member) else None
        box = mt.box_address or request.get_host().split(":")[0]
        return render(request, "mikrotik/detail.html", {
            "mt": mt, "users": users, "users_error": users_error, "modes": MikroTik.MODES,
            "events": RadiusEvent.objects.filter(router=mt)[:60],
            "cmds": commands(mt, box, mt.password or "CHOOSE-A-PASSWORD"), "box": box,
            "page_url": login_url(request, mt), "dirty": ApplianceSettings.get().config_dirty,
            "box_only": Session.objects.filter(nas=mt, status="active").exclude(ip__in=[u["ip"] for u in users]).count()
            if users else 0,
            "today": {
                "logins": RadiusEvent.objects.filter(router=mt, kind="auth", ok=True).count(),
                "refused": RadiusEvent.objects.filter(router=mt, kind="auth", ok=False).count(),
            },
        })

    def post(self, request, pk):
        mt = get_object_or_404(MikroTik, pk=pk)
        if not _admin(request):
            messages.error(request, "Only an admin can change routers.")
            return redirect(f"/mikrotik/{pk}/")
        act = request.POST.get("action")
        try:
            if act == "test":
                i = routeros.probe(mt)
                messages.success(request, f"{i['identity']} · RouterOS {i['version']} · {i['board']} · CPU {i['cpu']}% · "
                                          f"{i['hotspot_users']} hotspot user(s)")
            elif act == "connect":
                n = routeros.connect(mt)
                ApplianceSettings.objects.update(config_dirty=True)
                audit(request, "mikrotik.connect", mt, profiles=n)
                messages.success(request, f"Connected: {n} hotspot profile(s) now ask this box. Press Apply once so the "
                                          "firewall lets the router's RADIUS in — then log in with a voucher to try it.")
            elif act == "login_page":
                dirs = routeros.login_page(mt, login_url(request, mt))
                audit(request, "mikrotik.login-page", mt, dirs=dirs)
                messages.success(request, f"Login page copied to the router ({', '.join(dirs)}).")
            elif act == "undo":
                routeros.undo(mt)
                audit(request, "mikrotik.undo", mt)
                messages.success(request, "The router is back as it was: its hotspot no longer asks this box.")
            elif act == "reboot":
                routeros.reboot(mt)
                audit(request, "mikrotik.reboot", mt)
                messages.success(request, f"{mt.name} is restarting — back in about a minute.")
            elif act == "kick":
                ok = routeros.kick(mt, ip=request.POST.get("ip", ""), mac=request.POST.get("mac", ""))
                s = Session.objects.filter(nas=mt, status="active", ip=request.POST.get("ip", "")).first()
                if s:
                    from apps.hotspot.services.auth import close_session
                    close_session(s, "admin", kernel=False)
                audit(request, "mikrotik.kick", mt, ip=request.POST.get("ip"))
                messages.success(request, "Logged out." if ok else "Not found on the router (already gone).")
            elif act == "save":
                old_from = mt.radius_from
                _fields(mt, request.POST)
                mt.enabled = bool(request.POST.get("enabled"))
                mt.save()
                if mt.radius_from != old_from:
                    ApplianceSettings.objects.update(config_dirty=True)
                audit(request, "mikrotik.edit", mt)
                messages.success(request, "Saved.")
            elif act == "new_secret":
                mt.radius_secret = secrets.token_urlsafe(18)
                mt.save()
                if mt.connected:
                    routeros.connect(mt)
                audit(request, "mikrotik.new-secret", mt)
                messages.success(request, "New RADIUS secret set on both sides.")
            elif act == "delete":
                if mt.connected:
                    try:
                        routeros.undo(mt)
                    except routeros.RouterError:
                        pass
                audit(request, "mikrotik.delete", mt)
                mt.delete()
                ApplianceSettings.objects.update(config_dirty=True)
                messages.success(request, "Removed.")
                return redirect("/mikrotik/")
        except routeros.RouterError as e:
            messages.error(request, str(e))
        except Exception as e:
            messages.error(request, f"The router answered with an error: {e}")
        return redirect(f"/mikrotik/{pk}/")


class Log(View):
    def get(self, request):
        q = RadiusEvent.objects.select_related("router")
        if request.GET.get("bad"):
            q = q.filter(ok=False)
        if request.GET.get("user"):
            q = q.filter(user__icontains=request.GET["user"].strip())
        return render(request, "mikrotik/log.html", {"events": q[:300], "bad": request.GET.get("bad"),
                                                     "user": request.GET.get("user", "")})


class LoginPage(View):
    """The router copies this with /tool fetch; MikroTik fills in the $(…) variables when it serves it."""
    def get(self, request, pk, token):
        mt = MikroTik.objects.filter(pk=pk).first()
        if not mt or not hmac.compare_digest(token, page_token(mt)):
            raise Http404
        a = ApplianceSettings.get()
        html = render(request, "mikrotik/login.html", {
            "biz": a, "plans": Plan.objects.filter(active=True).order_by("price")[:8], "currency": a.currency,
        }).content
        if request.GET.get("preview"):                   # what customers see once the router fills it in
            import re
            t = html.decode()
            t = re.sub(r"\$\(if [^)]*\).*?\$\(endif\)", lambda m: _preview_branch(m.group(0)), t, flags=re.S)
            t = re.sub(r"\$\([a-z-]+\)", "", t)
            html = t.replace('action=""', 'action="#" onsubmit="return false"').encode()
        return HttpResponse(html, content_type="text/html; charset=utf-8")


def _preview_branch(block):
    """$(if chap-id)A$(else)B$(endif) → B ; $(if error)…$(endif) / $(if trial…)…$(endif) → nothing."""
    if "$(else)" in block:
        return block.split("$(else)", 1)[1].rsplit("$(endif)", 1)[0]
    return ""


urlpatterns = [
    path("", Index.as_view()),
    path("log/", Log.as_view()),
    path("<uuid:pk>/", Detail.as_view()),
    path("page/<uuid:pk>/<str:token>/login.html", LoginPage.as_view()),
]
