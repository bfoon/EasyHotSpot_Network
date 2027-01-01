from django.conf import settings
from django.http import HttpResponseForbidden
from django.shortcuts import redirect

from .models import role_of

OPEN_PREFIXES = ("/gw/", "/outside/door/", "/ide/site/", "/team/enter/", "/docker/wake/", "/vm/ws-auth/", "/desktop/enter/", "/mikrotik/page/", "/mikrotik/hello/", "/keep/", "/portal/", "/files/knock/player/", "/welcome/", "/static/", "/media/", "/login/", "/logout/", "/api/", "/billing/webhook/",
                 "/django-admin/", "/healthz", "/maps/tiles/", "/f/", "/fv/", "/news/", "/onroad/", "/speed/", "/social/", "/print/", "/m/get/", "/pocket/photos.apk", "/pocket/files.apk", "/pocket/chat.apk", "/pocket/meet.apk", "/pocket/photos/manifest", "/pocket/files/manifest", "/pocket/chat/manifest", "/pocket/meet/manifest", "/pocket/protect.", "/pocket/protect/manifest", "/m/app.apk", "/m/icon-",
                 "/m/manifest.webmanifest", "/cctv/stream-auth/", "/git/", "/iclock/", "/iot/hook/", "/wpad.dat", "/proxy.pac", "/talk/api/", "/talk/app/", "/talk/app.apk", "/sos/")
ROLE_PREFIXES = {
    "operator": ("/", "/hotspot/", "/billing/sales", "/billing/resellers", "/monitoring/live", "/account/", "/m/",
                 "/help/", "/files/", "/pocket/", "/insight/", "/fleet/", "/maps/", "/ai/ask/", "/ai/docs/", "/ai/jobs/", "/panic/"),
    # people who only use the file server and chat — and the box's AI on their own documents
    "files": ("/files/", "/pocket/", "/insight/", "/fleet/", "/maps/", "/account/", "/help/", "/ai/ask/", "/ai/docs/", "/ai/jobs/"),
    "cctv": ("/cctv/", "/account/", "/help/", "/m/", "/iot/incidents/", "/iot/desk/"),
    "dev": ("/forge/", "/ide/", "/codesec/", "/docker/", "/account/", "/help/"),   # + their web apps and the build tools             # developers: repositories and pipelines — not the box      # guards: cameras, playback, alarms — nothing else
    "reseller": ("/billing/my/", "/account/", "/help/"),
}
# every signed-in person, whatever their role: their own feed (finished jobs, and new chat messages for the chime)
EVERY_ROLE = ("/bg/feed/",)
# Easy, the furry friend: his own settings say for whom he is awake, and each answer looks at the role
EVERY_ROLE_UNDER = ("/buddy/",)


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


class ModuleGateMiddleware:
    """Pages, public URLs and APIs of a switched-off module answer "module is off"."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from .modules import BY_KEY, enabled_keys, module_for_path
        key = module_for_path(request.path)
        if key and key not in enabled_keys():
            m = BY_KEY[key]
            if request.path.startswith(("/api/", "/print/api/")) or request.headers.get("accept", "").startswith("application/json"):
                from django.http import JsonResponse
                return JsonResponse({"error": "module_off", "module": key, "detail": f"{m['label']} is turned off"}, status=404)
            from django.shortcuts import render
            user = getattr(request, "user", None)
            can = bool(user and user.is_authenticated and role_of(user) in ("admin", "superadmin"))
            public = not (user and user.is_authenticated)
            tpl = "core/module_off_public.html" if public else "core/module_off.html"
            from .modules import locked
            lock = locked(key)
            if lock is not None and not public:
                tpl = "core/module_locked.html"          # TapTap sells it: subscribe (data is all kept)
            return render(request, tpl, {"m": m, "can_enable": can, "lock": lock}, status=404 if lock is None else 402)
        if key == "files":                               # its rooms have switches of their own (apps/files/parts.py)
            from apps.files import parts
            no = parts.gate(request)
            if no is not None:
                return no
        return self.get_response(request)


class RoleAccessMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path
        if path.startswith(OPEN_PREFIXES) or path in ("/login", "/pocket/"):     # /login: hotspot QR logins (MikroTik style)
            return self.get_response(request)
        if not request.user.is_authenticated:
            return redirect(f"{settings.LOGIN_URL}?next={path}")
        role = role_of(request.user)
        request.role = role
        if role == "viewer" and request.method == "POST" and not path.startswith(("/account/",) + EVERY_ROLE_UNDER):
            return HttpResponseForbidden("Read-only account")
        if role in ROLE_PREFIXES and path not in EVERY_ROLE and not path.startswith(EVERY_ROLE_UNDER):
            allowed = ROLE_PREFIXES[role]
            if role == "reseller" and path == "/":
                return redirect("/billing/my/")
            if role == "files" and path == "/":
                return redirect("/files/")
            if role == "cctv" and path == "/":
                return redirect("/cctv/")
            if role == "dev" and path == "/":
                return redirect("/forge/")
            if not any(path == p or (p != "/" and path.startswith(p)) for p in allowed):
                return HttpResponseForbidden("Your role does not have access to this page")
        return self.get_response(request)
