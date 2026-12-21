"""/sos/: the community emergency app and its API — no login, for every phone on the box's networks.

A phone keeps a token (it gets one at its first hello) and sends it as ``Authorization: Sos <token>`` (or ``?t=`` for
the voice notes an <audio> element plays). It only works from the box's own networks: a page that reached the
internet through a port forward is refused.
"""
import json
import os

from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import path
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt

from .models import Alert, SosDevice, VoiceNote
from .services import core, voice
from .services.core import SosError
from .views import screen


def _json(request):
    try:
        return json.loads(request.body or b"{}") if (request.content_type or "").startswith("application/json") \
            else request.POST
    except ValueError:
        return {}


def _err(msg, status=400):
    return JsonResponse({"error": msg}, status=status)


def _token(request):
    h = request.META.get("HTTP_AUTHORIZATION", "")
    return h[4:].strip() if h.startswith("Sos ") else (request.GET.get("t") or "").strip()


def device_from(request):
    d = SosDevice.by_token(_token(request))
    if d is not None:
        core.touch(d, request)
    return d


def phone(fn):
    @csrf_exempt
    @never_cache
    def view(request, *a, **kw):
        d = device_from(request)
        if d is None:
            return _err("Open the emergency app again.", 401)
        try:
            return fn(request, d, *a, **kw)
        except SosError as e:
            return _err(str(e), 403)
    return view


@csrf_exempt
@never_cache
def hello(request):
    """The app opens (and again every minute): this phone, the place, the numbers to call, the feed."""
    if request.method != "POST":
        return _err("POST", 405)
    d = _json(request)
    try:
        dev, token = core.hello(request, token=_token(request) or d.get("token") or "",
                                name=d.get("name") if "name" in d else None,
                                phone=d.get("phone") if "phone" in d else None, secure=bool(d.get("secure")))
    except SosError as e:
        return _err(str(e), 403)
    out = {"info": core.info(dev), "feed": core.feed(dev, token or _token(request) or d.get("token") or "")}
    if token:
        out["token"] = token
    return JsonResponse(out)


@phone
def feed(request, dev):
    return JsonResponse(core.feed(dev, _token(request)))


@never_cache
def pulse(request):
    """Normally nginx answers this from the pulse file; this is for when it doesn't (development, a fresh box)."""
    r = JsonResponse(core.pulse())
    r["Access-Control-Allow-Origin"] = "*"                # a MikroTik login page behind the box asks too
    return r


@never_cache
def portal_info(request):
    """For designed login pages (TapTap Portal Studio's Emergency SOS block): the place, the numbers to call, the app
    and the alert that is on — what the login page shows anyway, nothing about the phones. Any page may ask, so a
    MikroTik login page behind the box shows it too."""
    from .services.portal import for_portal
    r = JsonResponse(for_portal(getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR")) or {"on": False})
    r["Access-Control-Allow-Origin"] = "*"
    return r


def apk(request):
    """The EHS SOS app for Android, from the box itself: seconds on the Wi-Fi, no internet, no voucher."""
    from .services import app as sos_app
    if not sos_app.present():
        raise Http404("The SOS app is not on this box yet — use the web app at /sos/.")
    r = FileResponse(open(sos_app.apk_path(), "rb"), as_attachment=True, filename="ehs-sos.apk",
                     content_type="application/vnd.android.package-archive")
    r["Cache-Control"] = "no-cache"
    return r


@phone
def panic(request, dev):
    if request.method != "POST":
        return _err("POST", 405)
    d = _json(request)
    a, new = core.panic(dev, kind=d.get("kind") or "help", text=d.get("text") or "", place=d.get("place") or "",
                        lat=d.get("lat"), lon=d.get("lon"), accuracy=d.get("accuracy"), drill=bool(d.get("drill")))
    return JsonResponse({"alert": core.alert_json(a, dev), "new": new}, status=201 if new else 200)


@phone
def alert_action(request, dev, pk):
    """The sender adds details or cancels; anyone answers (coming, safe, need help, seen)."""
    if request.method != "POST":
        return _err("POST", 405)
    a = Alert.objects.filter(pk=pk).first()
    if a is None:
        raise Http404()
    d = _json(request)
    what = d.get("action") or ""
    if what == "update":
        core.update(dev, a, kind=d.get("kind"), text=d.get("text"), place=d.get("place"), lat=d.get("lat"),
                    lon=d.get("lon"), accuracy=d.get("accuracy"))
    elif what == "cancel":
        core.cancel(dev, a)
    elif what in ("coming", "safe", "need", "seen", "note"):
        core.reply(dev, a, what, d.get("text") or "")
    else:
        return _err("action: update, cancel, coming, safe, need, seen or note")
    a.refresh_from_db()
    return JsonResponse({"alert": core.alert_json(a, dev)})


@phone
def voice_send(request, dev):
    if request.method != "POST":
        return _err("POST", 405)
    f = request.FILES.get("audio")
    if f is None:
        return _err("No recording.")
    v = voice.store(f, device=dev, alert=request.POST.get("alert") or None, seconds=request.POST.get("seconds") or 0)
    return JsonResponse({"voice": core.voice_json(v, _token(request))}, status=201)


@never_cache
def voice_get(request, pk):
    """A voice note — to phones with the app (token) and the staff; never after its 24 hours."""
    dev = device_from(request)
    user = getattr(request, "user", None)
    if dev is None and not (user is not None and user.is_authenticated):
        raise Http404()
    v = VoiceNote.objects.filter(pk=pk).first()
    if v is None or v.expired:
        raise Http404("This voice note is gone (they are deleted after 24 hours).")
    try:
        fh = open(voice.path_of(v), "rb")
    except OSError:
        raise Http404() from None
    if dev is not None:
        VoiceNote.objects.filter(pk=v.pk).update(plays=v.plays + 1)
    r = FileResponse(fh, content_type=v.mime)
    r["Cache-Control"] = "private, no-store"
    return r


@never_cache
def app(request):
    from .services import app as sos_app
    s = core.settings()
    ua = request.META.get("HTTP_USER_AGENT", "")
    return render(request, "panic/app.html", {"s": s, "area": s.area_name(), "secure": request.is_secure(),
                                              "host": request.get_host(), "apk": sos_app.info(),
                                              "android": "Android" in ua and not ua.startswith("EHS-SOS/")})


def manifest(request):
    s = core.settings()
    body = {"name": s.title, "short_name": "SOS", "start_url": "/sos/", "scope": "/sos/", "display": "standalone",
            "background_color": "#1b0d0d", "theme_color": "#c81e1e", "orientation": "portrait",
            "icons": [{"src": "/static/panic/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"}]}
    return HttpResponse(json.dumps(body), content_type="application/manifest+json")


def service_worker(request):
    """Keeps the app on the phone (works on the secure address): it opens even when the box is far away."""
    from django.conf import settings
    p = os.path.join(str(settings.BASE_DIR), "static", "panic", "sw.js")
    try:
        with open(p) as fh:
            body = fh.read()
    except OSError:
        raise Http404() from None
    r = HttpResponse(body, content_type="application/javascript")
    r["Service-Worker-Allowed"] = "/sos/"
    r["Cache-Control"] = "no-cache"
    return r


urlpatterns = [
    path("", app), path("manifest.webmanifest", manifest), path("sw.js", service_worker), path("pulse", pulse),
    path("app.apk", apk), path("api/portal", portal_info),
    path("api/hello", hello), path("api/feed", feed), path("api/panic", panic),
    path("api/alerts/<uuid:pk>", alert_action), path("api/voice", voice_send), path("api/voice/<uuid:pk>", voice_get),
    path("screen/<str:key>/", screen),                    # the TV's secret link (no login on the TV)
]
