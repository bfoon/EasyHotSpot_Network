from django.conf import settings
from django.http import HttpResponseForbidden
from django.shortcuts import redirect

from .models import role_of

OPEN_PREFIXES = ("/portal/", "/static/", "/media/", "/login/", "/logout/", "/api/", "/billing/webhook/",
                 "/django-admin/", "/healthz")
ROLE_PREFIXES = {
    "operator": ("/", "/hotspot/", "/billing/sales", "/billing/resellers", "/monitoring/live", "/account/"),
    "reseller": ("/billing/my/", "/account/"),
}


class RealIPMiddleware:
    """nginx sets X-Real-IP; only trust it from loopback."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        ip = request.META.get("REMOTE_ADDR")
        if ip in ("127.0.0.1", "::1") and request.META.get("HTTP_X_REAL_IP"):
            ip = request.META["HTTP_X_REAL_IP"]
        request.client_ip = ip
        return self.get_response(request)


class RoleAccessMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        if path.startswith(OPEN_PREFIXES):
            return self.get_response(request)
        if not request.user.is_authenticated:
            return redirect(f"{settings.LOGIN_URL}?next={path}")
        role = role_of(request.user)
        request.role = role
        if role == "viewer" and request.method == "POST" and not path.startswith("/account/"):
            return HttpResponseForbidden("Read-only account")
        if role in ROLE_PREFIXES:
            allowed = ROLE_PREFIXES[role]
            if role == "reseller" and path == "/":
                return redirect("/billing/my/")
            if not any(path == p or (p != "/" and path.startswith(p)) for p in allowed):
                return HttpResponseForbidden("Your role does not have access to this page")
        return self.get_response(request)
