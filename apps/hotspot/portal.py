"""
The captive portal customers see.  Mobile-first, no external assets (the
client has no internet yet), works on a 2G-speed phone browser.
"""
import json

from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator

from apps.core.models import ApplianceSettings

from .models import HotspotSettings, Plan, PortalTheme
from .services.auth import (LoginError, auto_login, login_member, login_trial, login_voucher, logout_ip,
                            mac_for_ip, network_for_ip, session_for_ip)
from .views import human_bytes, human_secs


def theme_for(ip):
    net = network_for_ip(ip) if ip else None
    t = None
    if net:
        t = PortalTheme.objects.filter(active=True, network=net).first()
    return t or PortalTheme.objects.filter(active=True, network=None).first() or PortalTheme(name="Default")


def base_ctx(request):
    ip = request.client_ip
    hs = HotspotSettings.get()
    preview = request.GET.get("preview")
    if preview and request.user.is_authenticated:
        t = PortalTheme.objects.filter(pk=preview).first()
        if t:
            return {"theme": t, "hs": hs, "biz": ApplianceSettings.get(), "ip": ip, "preview": True,
                    "plans": Plan.objects.filter(active=True)}
    net = network_for_ip(ip) if ip else None
    plans = Plan.objects.filter(active=True)
    if net:
        plans = plans.filter(models_q_networks(net))
    return {"theme": theme_for(ip), "hs": hs, "biz": ApplianceSettings.get(), "ip": ip, "plans": plans.distinct(),
            "notices": _notices(ip)}


def _notices(ip):
    """Messages from the operator / security system (EasyHotSpot Shield) for this device."""
    try:
        from apps.security.models import UserNotice
        from .services.auth import mac_for_ip
        mac = mac_for_ip(ip) if ip else ""
        from .models import Session
        s = Session.objects.filter(ip=ip, status="active").select_related("voucher").first() if ip else None
        code = s.voucher.code if s and s.voucher_id else ""
        return list(UserNotice.for_client(ip=ip or "", mac=mac, voucher=code)[:3])
    except Exception:
        return []


def models_q_networks(net):
    from django.db.models import Q
    return Q(networks=None) | Q(networks=net)


class PortalLogin(View):
    def get(self, request):
        ip = request.client_ip
        s = session_for_ip(ip)
        if s and not request.GET.get("preview"):
            return redirect("/portal/status/")
        mac = mac_for_ip(ip) if not request.GET.get("preview") else ""
        if auto_login(ip, mac, request.META.get("HTTP_USER_AGENT", "")):
            return redirect("/portal/status/?welcome=back")
        ctx = base_ctx(request)
        ctx["code"] = request.GET.get("code", "")
        ctx["dst"] = request.GET.get("dst", "")
        return render(request, "portal/login.html", ctx)

    def post(self, request):
        ip = request.client_ip
        mac = mac_for_ip(ip)
        ua = request.META.get("HTTP_USER_AGENT", "")
        mode = request.POST.get("mode", "voucher")
        try:
            if mode == "member":
                login_member(request.POST.get("username"), request.POST.get("password"), ip, mac, ua)
            elif mode == "trial":
                login_trial(ip, mac, ua)
            else:
                login_voucher(request.POST.get("code", ""), ip, mac, ua)
        except LoginError as e:
            ctx = base_ctx(request)
            ctx.update(error=str(e), code=request.POST.get("code", ""), mode=mode)
            return render(request, "portal/login.html", ctx, status=400)
        theme = theme_for(ip)
        dst = request.POST.get("dst", "")
        if theme.success_url:
            return redirect(theme.success_url)
        return redirect("/portal/status/?welcome=1" + (f"&dst={dst}" if dst.startswith("http") else ""))


class PortalStatus(View):
    def get(self, request):
        s = session_for_ip(request.client_ip)
        if not s:
            return redirect("/portal/")
        owner = s.voucher or s.member
        left = owner.seconds_left() if owner else None
        if s.trial:
            left = max(0, HotspotSettings.get().trial_minutes * 60 - s.seconds)
        ctx = base_ctx(request)
        ctx.update(s=s, owner=owner, left=human_secs(left), left_secs=left or 0,
                   used=human_bytes(s.bytes_up + s.bytes_down),
                   data_left=human_bytes(owner.bytes_left()) if owner and owner.bytes_left() is not None else None,
                   welcome=request.GET.get("welcome"), dst=request.GET.get("dst", ""))
        if request.GET.get("format") == "json":
            return JsonResponse({"left": ctx["left"], "left_secs": left, "used": ctx["used"],
                                 "rate_down": s.rate_down_bps, "rate_up": s.rate_up_bps})
        return render(request, "portal/status.html", ctx)


class PortalLogout(View):
    def post(self, request):
        logout_ip(request.client_ip)
        return redirect("/portal/?bye=1")


class PortalBuy(View):
    def get(self, request, pk):
        from apps.billing.models import PaymentGateway
        ctx = base_ctx(request)
        ctx["plan"] = get_object_or_404(Plan, pk=pk, active=True, sell_online=True)
        ctx["gateways"] = PaymentGateway.objects.filter(enabled=True)
        return render(request, "portal/buy.html", ctx)

    def post(self, request, pk):
        from apps.billing.models import PaymentGateway
        from apps.billing.services.sales import start_payment
        plan = get_object_or_404(Plan, pk=pk, active=True, sell_online=True)
        gw = get_object_or_404(PaymentGateway, pk=request.POST.get("gateway"), enabled=True)
        hs = HotspotSettings.get()
        try:
            p, res = start_payment(gw, plan, phone=request.POST.get("phone", ""), ip=request.client_ip,
                                   mac=mac_for_ip(request.client_ip), return_url=f"http://{hs.portal_host}/portal/pay/")
        except Exception as e:
            ctx = base_ctx(request)
            ctx.update(plan=plan, gateways=PaymentGateway.objects.filter(enabled=True),
                       error=f"Could not start payment: {e}")
            return render(request, "portal/buy.html", ctx, status=502)
        if p.checkout_url:
            request.session["ehs_pay"] = p.reference
            return redirect(p.checkout_url)
        return redirect(f"/portal/pay/{p.reference}/")


class PortalPayWait(View):
    def get(self, request, ref=None):
        from apps.billing.models import Payment
        from apps.billing.services.sales import refresh_payment
        ref = ref or request.session.get("ehs_pay")
        p = get_object_or_404(Payment, reference=ref)
        p = refresh_payment(p)
        if request.GET.get("format") == "json":
            return JsonResponse({"status": p.status, "code": p.voucher.code if p.voucher else None})
        ctx = base_ctx(request)
        ctx["p"] = p
        ctx["instructions"] = (p.raw.get("initiate") or {}).get("instructions")
        return render(request, "portal/pay_wait.html", ctx)


class CaptiveAPI(View):
    """RFC 8908 Captive Portal API — Android 11+/iOS 14+ show this natively."""

    def get(self, request):
        hs = HotspotSettings.get()
        s = session_for_ip(request.client_ip)
        body = {"captive": s is None, "user-portal-url": f"http://{hs.portal_host}/portal/"}
        if s:
            owner = s.voucher or s.member
            left = owner.seconds_left() if owner else None
            if left is not None:
                body["seconds-remaining"] = left
            if owner and owner.bytes_left() is not None:
                body["bytes-remaining"] = owner.bytes_left()
            body["can-extend-session"] = True
            body["venue-info-url"] = f"http://{hs.portal_host}/portal/status/"
        return HttpResponse(json.dumps(body), content_type="application/captive+json")


class QRView(View):
    """QR for printed slips/receipts (generated on the box — no internet needed)."""

    def get(self, request, code):
        import io
        import qrcode
        hs = HotspotSettings.get()
        buf = io.BytesIO()
        qrcode.make(f"http://{hs.portal_host}/portal/?code={code[:32]}", box_size=6, border=1).save(buf, format="PNG")
        return HttpResponse(buf.getvalue(), content_type="image/png")


class Terms(View):
    def get(self, request):
        return render(request, "portal/terms.html", base_ctx(request))


urlpatterns = [
    path("", PortalLogin.as_view(), name="portal"),
    path("status/", PortalStatus.as_view()),
    path("logout/", PortalLogout.as_view()),
    path("buy/<uuid:pk>/", PortalBuy.as_view()),
    path("pay/", PortalPayWait.as_view()),
    path("pay/<str:ref>/", PortalPayWait.as_view()),
    path("api/captive", CaptiveAPI.as_view()),
    path("terms/", Terms.as_view()),
    path("qr/<str:code>.png", QRView.as_view()),
]
