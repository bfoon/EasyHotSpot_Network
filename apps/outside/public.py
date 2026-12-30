"""/outside/door/ — what a browser without a key sees when it comes from the internet: Easy at a closed door, three ways
to get a key, and nothing about the box, not even its name."""
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import path
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST

from . import door
from .models import OutsideSettings

KNOCK = "__Host-ehs_knock"


def _safe(request, to):
    to = str(to or "/")[:300]
    return to if to.startswith("/") and not to.startswith("/outside/") and url_has_allowed_host_and_scheme(to, {request.get_host()}, require_https=True) else "/"


@ensure_csrf_cookie
def page(request):
    to = _safe(request, request.GET.get("next"))
    if request.outside_key:
        return redirect(to)
    r = render(request, "outside/door.html", {"next": to, "knocking": OutsideSettings.get().knocking})
    r["Cache-Control"] = "no-store"
    r["X-Frame-Options"] = "DENY"
    return r


def _give(secret):
    r = JsonResponse({"in": True})
    r.set_cookie(door.COOKIE, secret, max_age=OutsideSettings.get().key_days * 86400, secure=True, httponly=True, samesite="Lax", path="/")
    r.delete_cookie(KNOCK, path="/", samesite="Lax")
    r.cookies[KNOCK]["secure"] = True
    return r


@require_POST
def do(request, what):
    ip, agent, P = getattr(request, "client_ip", "") or "", request.headers.get("user-agent", ""), request.POST
    try:
        if what in ("link", "spare"):
            return _give(door.use(what, P.get("secret"), ip, agent, (P.get("name") or "").strip())[1])
        if what == "knock":
            t, secret = door.knock(ip, agent, (P.get("name") or "").strip())
            r = JsonResponse({"number": t.number, "seconds": door.KNOCK_MINUTES * 60})
            r.set_cookie(KNOCK, secret, max_age=door.KNOCK_MINUTES * 60 + 20, secure=True, httponly=True, samesite="Strict", path="/")
            return r
        if what == "wait":
            state, key = door.look(request.COOKIES.get(KNOCK), agent)
            return _give(key) if key else JsonResponse({"state": state})
    except door.DoorError as e:
        return JsonResponse({"error": str(e)}, status=400)
    return JsonResponse({"error": "What?"}, status=404)


urlpatterns = [path("", page), path("<slug:what>/", do)]
