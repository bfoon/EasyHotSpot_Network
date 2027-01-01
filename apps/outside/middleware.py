"""What came in from outside (ehs-share says so with its token): https, secure cookies, and the owner's rules."""
import hmac
import re

from django.http import HttpResponseForbidden, HttpResponseNotFound, JsonResponse
from django.shortcuts import render

from . import door

DOOR = "/outside/"
# closed from outside unless the owner opens them: here one stolen password is the whole box
ROOMS = re.compile(r"^/(django-admin/|system/(terminal|console|power)/|forge/r/[^/]+/terminal/|mikrotik/[^/]+/terminal/|vm/(ws-auth/|m/[^/]+/console/)|api/v1/m/system/)")


class ArriveMiddleware:
    """First of all: sessions, forms and redirects must know that this is https and who really asks."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        said = request.META.pop(door.HEADER, "")
        t, _, key = said.partition(":")
        request.outside = bool(said) and hmac.compare_digest(t.encode(), door.token().encode())
        request.outside_key = key if request.outside else ""
        if not request.outside:
            return self.get_response(request)
        request.META["wsgi.url_scheme"] = "https"
        request.META["HTTP_X_FORWARDED_PROTO"] = "https"
        r = self.get_response(request)
        for c in r.cookies.values():
            c["secure"] = True
        r.headers["X-Robots-Tag"] = "noindex, nofollow"
        r.headers.setdefault("Referrer-Policy", "same-origin")
        return r


class RulesMiddleware:
    """After the sign-in is known: who may come, and what stays closed."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        if not getattr(request, "outside", False):
            # the door is only for who stands outside
            return HttpResponseNotFound() if path.startswith(DOOR) else self.get_response(request)
        if path.startswith(DOOR):
            return self.get_response(request)
        from apps.core.models import role_of

        from .models import OutsideSettings
        s, u = OutsideSettings.get(), request.user
        ip = getattr(request, "client_ip", "") or ""
        if u.is_authenticated:
            if s.who == "admins" and role_of(u) not in ("admin", "superadmin"):
                from django.contrib.auth import logout
                name = u.get_username()
                logout(request)
                door.note("refused", f"{name} signed in, and is not an admin", ip, good=False)
                return self._no(request, "Only admins may come in from outside.", "On the box's own network your account works as always.")
            door.seen(request.outside_key, ip, u.get_username())
            if s.rooms_closed and ROOMS.match(path):
                return self._no(request, "This room is closed from outside.", "Terminals, screens of virtual machines, the console and the power switch open on the box's own network only. "
                                "An admin can change that at the box, on System, Open from anywhere.")
        elif request.outside_key:
            door.seen(request.outside_key, ip)
        if s.look_only and request.method not in ("GET", "HEAD", "OPTIONS") and not path.startswith(("/login/", "/logout/", "/api/v1/desktop/login", "/api/v1/desktop/away", "/system/outside/")):
            return self._no(request, "From outside you can look, not change.", "The owner set it so on System, Open from anywhere.")
        return self.get_response(request)

    @staticmethod
    def _no(request, head, text):
        if "text/html" not in request.headers.get("accept", "") or request.headers.get("x-requested-with"):
            return JsonResponse({"error": f"{head} {text}"}, status=403)
        try:
            return render(request, "outside/no.html", {"head": head, "text": text}, status=403)
        except Exception:                  # noqa: BLE001
            return HttpResponseForbidden(head)
