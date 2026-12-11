"""CCTV pages.  Each page is a shell; the work happens in static/cctv/*.js over /api/v1/cctv/."""
import re

from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import render
from django.urls import path
from django.views.decorators.csrf import csrf_exempt

from apps.core.models import role_of

from .api import ACT_ROLES, ADMIN_ROLES, VIEW_ROLES, check_stream_token

PAGES = {
    "live": ("cctv/live.html", "Live view", False),
    "playback": ("cctv/playback.html", "Playback", False),
    "events": ("cctv/events.html", "Events & search", False),
    "plans": ("cctv/plans.html", "Floor plans", False),
    "studio": ("cctv/studio.html", "Evidence studio", False),
    "cameras": ("cctv/cameras.html", "Cameras", True),
    "alarms": ("cctv/alarms.html", "Arming & alerts", False),
    "storage": ("cctv/storage.html", "Recording storage", True),
    "settings": ("cctv/settings.html", "CCTV settings", True),
}


def _page(key):
    tpl, title, admin = PAGES[key]

    def view(request, *a, **kw):
        role = role_of(request.user)
        if role not in VIEW_ROLES:
            return render(request, "cctv/no_access.html", {"title": title}, status=403)
        if admin and role not in ADMIN_ROLES:
            return HttpResponseForbidden("Only an administrator can open this page.")
        return render(request, tpl, {"title": title, "page": key, "is_admin": role in ADMIN_ROLES,
                                     "can_act": role in ACT_ROLES, "arg": kw.get("arg", "")})
    return view


@csrf_exempt
def stream_auth(request):
    """nginx auth_request for /cctv/rtc/… (the streaming engine): a signed-in person who may watch cameras, or a
    signed stream token (?t=…, for the phone app and video players that cannot send cookies)."""
    uri = request.META.get("HTTP_X_ORIGINAL_URI", "")
    if re.match(r"^/cctv/rtc/api/hls/(playlist\.m3u8|segment\.ts|init\.mp4|segment\.m4s)\?id=[A-Za-z0-9]{8,}"
                r"(&[a-z]{1,8}=[A-Za-z0-9.]{1,32})*$", uri):
        # the parts of an HLS stream: their random id was handed out only for a signed-in / signed request
        return HttpResponse(status=204)
    m = re.search(r"[?&]t=([A-Za-z0-9_\-:.]+)", uri)
    ok = False
    u = request.user if request.user.is_authenticated else None
    if u is not None and role_of(u) in VIEW_ROLES:
        ok = True
    elif m:
        from django.contrib.auth import get_user_model
        uid = check_stream_token(m.group(1))
        usr = get_user_model().objects.filter(pk=uid, is_active=True).first() if uid else None
        ok = bool(usr and role_of(usr) in VIEW_ROLES)
    if ok and not re.match(r"^/cctv/rtc/api/(ws|frame\.jpeg|stream\.(m3u8|mp4|mjpeg)|hls/|webrtc)", uri):
        ok = False                       # only the viewing addresses: never the engine's settings
    return HttpResponse(status=204 if ok else 401)


urlpatterns = [
    path("", _page("live")),
    path("stream-auth/", stream_auth),
    path("playback/", _page("playback")),
    path("events/", _page("events")),
    path("plans/", _page("plans")),
    path("studio/", _page("studio")),
    path("studio/<str:arg>/", _page("studio")),
    path("cameras/", _page("cameras")),
    path("cameras/<str:arg>/", _page("cameras")),
    path("alarms/", _page("alarms")),
    path("storage/", _page("storage")),
    path("settings/", _page("settings")),
]
