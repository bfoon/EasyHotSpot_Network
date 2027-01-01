"""EHS Connect, the desktop app (desktop/ in this repository): finding boxes and signing in.

    UDP 5680          "who is there?" → the box answers with who it is (management/ehs_discover.py); it also says
                      it is there every 30 s, so the app lists boxes the moment it opens — like WinBox's neighbours
    GET  /api/v1/desktop/hello            the same, over HTTP: boxes behind a router (no broadcast reaches them)
    POST /api/v1/desktop/login            {username, password} → a one-time ticket (60 s), for any active user
    GET  /desktop/enter/<ticket>/?next=/  the app's window signs in with it and opens the box's own pages

Nothing secret travels in "hello": the box's name, id, version, addresses, and the fingerprint of its TLS certificate
— the app connects over HTTPS and accepts the box's own (self-signed) certificate only when it matches what the
box announced, then pins it (first use), so a later impostor is refused. Wrong passwords count like the login page's
(apps/security: the same alerts and lock-outs) and 10 failures from one address within 10 minutes wait 10 minutes.
"""
import hashlib
import json
import secrets
import socket

from django.conf import settings
from django.contrib.auth import authenticate, login
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.signals import user_logged_in
from django.contrib.auth.views import LoginView
from django.core.cache import cache
from django.dispatch import receiver
from django.http import HttpResponseRedirect, JsonResponse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

TICKET_TTL = 60
STAYS = 400 * 24 * 3600                 # as long as browsers keep a cookie at most
FAIL_MAX, FAIL_WINDOW = 10, 600
CERT = "/etc/easyhotspot/tls/cert.pem"
PORT = 5680


def cert_fingerprint(path=CERT):
    """sha256 of the box's TLS certificate (DER), as 64 hex characters — "" without one."""
    try:
        import base64
        pem = open(path).read()
        body = "".join(ln for ln in pem.splitlines() if ln and not ln.startswith("-----"))
        return hashlib.sha256(base64.b64decode(body)).hexdigest()
    except (OSError, ValueError):
        return ""


def identity():
    """What the box says about itself to anyone on its own networks (UDP 5680 and /api/v1/desktop/hello)."""
    from apps.core import gate
    from apps.core.models import ApplianceSettings
    name, host, aid = "", socket.gethostname(), ""
    try:
        s = ApplianceSettings.get()
        name, host = s.business_name or "", s.hostname or host
    except Exception:                                       # noqa: BLE001
        pass
    try:
        from apps.taptap.models import TapTapLink
        aid = TapTapLink.get().appliance_id or ""
    except Exception:                                       # noqa: BLE001
        pass
    up = 0
    try:
        up = int(float(open("/proc/uptime").read().split()[0]))
    except (OSError, ValueError):
        pass
    fp = cert_fingerprint()
    return {"app": "easyhotspot", "v": 1, "name": name or host, "hostname": host,
            "aid": aid, "version": getattr(settings, "VERSION", ""), "uptime": up,
            "new": gate.is_open(), "https": bool(fp), "fp": fp, "http": 80, "https_port": 443}


@require_GET
def hello(request):
    resp = JsonResponse(identity())
    resp["Cache-Control"] = "no-store"
    return resp


def _ip(request):
    return getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR", "")


@require_POST
def away(request):
    """An app asks at the box how it comes in from far away: the TapTap address and a key of its own. Only somebody who is signed in
    gets one, and only while an admin keeps the door open (System, Open from anywhere)."""
    import re

    from apps.core.models import role_of
    from apps.outside import door
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Sign in first."}, status=401)
    if getattr(request, "outside", False) and not request.outside_key:
        return JsonResponse({"error": "This computer has no key."}, status=403)
    if request.POST.get("drop"):                    # signed out: the key of that computer ends with it
        from apps.outside.models import OutsideKey
        OutsideKey.objects.filter(hash=door.digest(request.POST["drop"]), how="app", made_by=request.user).delete()
        return JsonResponse({"ok": True})
    if any(a in request.META.get("HTTP_USER_AGENT", "") for a in ("EHS-Photos/", "EHS-Files/", "EasyProtect/")) and not getattr(request, "outside", False):
        request.session.set_expiry(STAYS)            # a phone that signed in far away, and is at the box now
    try:
        key, until = door.app_key(request.user, request.META.get("HTTP_USER_AGENT", ""), re.sub(r"[^\w .-]", "", request.POST.get("name", ""))[:24], request.POST.get("have", ""))
    except door.DoorError as e:
        return JsonResponse({"url": "", "why": str(e), "admin": role_of(request.user) in ("admin", "superadmin")})
    return JsonResponse({"url": door.address(), "cookie": door.COOKIE, "key": key, "until": until.isoformat()})


def kept(name, dirs):
    """The scripts and styles an app keeps for the time without the box: [[address, mark that changes with the file]]"""
    from pathlib import Path

    from django.contrib.staticfiles import finders
    out = cache.get(f"desktop:kept:{name}")
    if out is None:
        out = []
        for d in dirs:
            top = finders.find(d)
            for p in sorted(Path(top).rglob("*")) if top else ():
                if p.is_file() and p.suffix in (".js", ".css", ".svg", ".woff2", ".woff", ".ttf", ".png", ".webp", ".jpg", ".json") and p.stat().st_size < 8_000_000:
                    out.append([f"/static/{d}/{p.relative_to(top).as_posix()}", f"{p.stat().st_size:x}-{int(p.stat().st_mtime):x}"])
        cache.set(f"desktop:kept:{name}", out, 300)
    return out


@csrf_exempt
@require_POST
def desktop_login(request):
    ip = _ip(request)
    key = f"desktop:fail:{ip}"
    if (cache.get(key) or 0) >= FAIL_MAX:
        return JsonResponse({"ok": False, "error": "Too many wrong passwords from this computer. Wait 10 minutes."},
                            status=429)
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        data = request.POST
    username, password = str(data.get("username") or "").strip(), str(data.get("password") or "")
    username = by_email(username)
    user = authenticate(request, username=username, password=password) if username and password else None
    if user is None or not user.is_active:
        n = (cache.get(key) or 0) + 1
        cache.set(key, n, FAIL_WINDOW)
        return JsonResponse({"ok": False, "error": "Wrong user name or password."}, status=401)
    cache.delete(key)
    ticket = secrets.token_urlsafe(32)
    cache.set(f"desktop:ticket:{ticket}", {"uid": user.pk, "ip": ip}, TICKET_TTL)
    from apps.core.models import audit, role_of
    try:
        request.user = user
        audit(request, "desktop.login", None, via="EHS Connect", ip=ip)
    except Exception:                                       # noqa: BLE001
        pass
    return JsonResponse({"ok": True, "ticket": ticket, "enter": f"/desktop/enter/{ticket}/",
                         "user": {"username": user.get_username(), "name": user.get_full_name() or user.get_username(),
                                  "role": role_of(user)},
                         "box": identity()})


@receiver(user_logged_in)
def stay(sender, request, user, **kw):
    """Signed in inside the app: it stays, also after a restart of the computer, until this person signs out. (A new password
    or a closed account still ends it at once.)"""
    # (EHS Connect, EHS Business Apps, EasyCode, and on phones EHS Photos and EHS Files)
    if request is not None and any(a in request.META.get("HTTP_USER_AGENT", "") for a in ("EHS-Connect/", "EHS-Business/", "EHS-Code/", "EHS-Photos/", "EHS-Files/", "EasyProtect/")) and not getattr(request, "outside", False):
        request.session.set_expiry(STAYS)
        request.session["ehs_desktop"] = True


def by_email(name):
    """Somebody may type their email address in place of their user name, when exactly one active account has it."""
    if "@" not in name:
        return name
    from django.contrib.auth import get_user_model
    U = get_user_model()
    if U.objects.filter(username=name).exists():
        return name
    got = list(U.objects.filter(email__iexact=name, is_active=True).values_list("username", flat=True)[:2])
    return got[0] if len(got) == 1 else name


class NameOrEmail(AuthenticationForm):
    def clean_username(self):
        return by_email(self.cleaned_data.get("username") or "")


class Login(LoginView):
    """The same sign-in for everybody; the office app gets a page that talks about its apps."""
    authentication_form = NameOrEmail

    def get_template_names(self):
        from apps.files.suite import inside
        return ["registration/login_apps.html" if inside(self.request) else "registration/login.html"]


def enter(request, ticket):
    """The app's window: the ticket becomes this window's own signed-in session (once, within 60 s)."""
    data = cache.get(f"desktop:ticket:{ticket}")
    cache.delete(f"desktop:ticket:{ticket}")
    nxt = request.GET.get("next") or "/"
    if not url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=False):
        nxt = "/"
    if not data:
        return HttpResponseRedirect("/login/?next=" + nxt)
    from django.contrib.auth import get_user_model
    user = get_user_model().objects.filter(pk=data["uid"], is_active=True).first()
    if user is None:
        return HttpResponseRedirect("/login/")
    login(request, user, backend=settings.AUTHENTICATION_BACKENDS[0] if getattr(settings, "AUTHENTICATION_BACKENDS", None)
          else "django.contrib.auth.backends.ModelBackend")
    request.session["ehs_desktop"] = True
    return HttpResponseRedirect(nxt)
