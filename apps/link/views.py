"""Phone app & secure tunnel — admin pages (/link/) and the installable web app (/m/)."""
import base64
import io

from django.contrib import messages
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.views import View

from agent.client import AgentError
from apps.core.models import audit, role_of

from . import api
from .models import RELAY_MODES, LinkDevice, LinkSettings
from .services import relayclient, tunnel


def _app_info():
    from .services import apk
    return apk.info() if apk.path() else {}


def _admin(request):
    return role_of(request.user) in ("admin", "superadmin")


def qr_data_uri(text, box=6):
    import qrcode
    img = qrcode.make(text, box_size=box, border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


class LinkView(View):
    def get(self, request):
        s = LinkSettings.get()
        try:
            st = tunnel.refresh_status()
        except Exception as exc:                  # never break the page because the agent is busy
            st = {"error": str(exc)}
        try:
            tunnel.identity()
        except AgentError:
            pass
        s.refresh_from_db()
        devices = list(LinkDevice.objects.select_related("user").exclude(platform="ehs-partner"))
        for d in devices:
            d.diag = tunnel.relay_diagnosis(d, s)
        return render(request, "link/index.html", {
            "s": s, "st": st, "devices": devices,
            "relay_modes": RELAY_MODES, "has_secret": bool(s.relay_secret), "box_id": relayclient.box_id(),
            "reach": s.reach or {}, "roles": LinkDevice.ROLES, "app": _app_info()})

    def post(self, request):
        if not _admin(request):
            return HttpResponseForbidden()
        s = LinkSettings.get()
        act = request.POST.get("action")
        try:
            if act == "pair":
                d = tunnel.pair(request.POST.get("name") or "Phone", request.user, request.POST.get("role", "admin"))
                audit(request, "link.pair", d, role=d.role)
                return redirect(f"/link/pair/{d.pk}/")
            if act == "check":
                r = tunnel.check_reach()
                messages.info(request, {"direct": "Phones can reach this box directly.",
                                        "relay-needed": ("This box is behind a NAT phones cannot pass: they come through the relay — see "
                                                         "each phone's line." if s.relay_mode != "off" else
                                                         "This box is behind a NAT phones cannot pass — use a relay."),
                                        "offline": "This box could not reach the internet."}.get(r["summary"], "Checked."))
            elif act == "settings":
                s.port = max(1024, min(int(request.POST.get("port") or 51821), 65535))
                s.public_host = (request.POST.get("public_host") or "").strip()[:200]
                s.allow_lan = request.POST.get("allow_lan") == "on"
                s.upnp = request.POST.get("upnp") == "on"
                mode = request.POST.get("relay_mode")
                s.relay_mode = mode if mode in dict(RELAY_MODES) else s.relay_mode
                s.relay_url = (request.POST.get("relay_url") or "").strip()[:200]
                s.relay_tenant = (request.POST.get("relay_tenant") or "default").strip()[:40] or "default"
                if request.POST.get("relay_secret"):
                    s.relay_secret = request.POST["relay_secret"].strip()
                sub = (request.POST.get("subnet") or "").strip()
                if sub and sub != s.subnet:
                    import ipaddress
                    net = ipaddress.IPv4Network(sub, strict=False)
                    if LinkDevice.objects.filter(revoked=False).exists():
                        messages.warning(request, "The tunnel network cannot change while phones are paired.")
                    elif net.prefixlen > 28 or not net.is_private:
                        messages.error(request, "Use a private network of at least 16 addresses (/28).")
                    else:
                        s.subnet = str(net)
                s.save()
                audit(request, "link.settings", None, relay=s.relay_mode, allow_lan=s.allow_lan)
                if s.relay_mode != "off":
                    for d in LinkDevice.objects.filter(revoked=False):
                        try:
                            had = (d.relay or {}).get("phone_port")
                            d.relay = tunnel.relay_for(d)
                            d.save(update_fields=["relay", "updated"])
                            if d.relay.get("scan_again") and not had:
                                messages.info(request, f"{d.name} scanned its code before the relay was on: pair it "
                                                       "again to reach the box from anywhere.")
                        except relayclient.RelayError as exc:
                            messages.warning(request, f"Relay: {exc}")
                            break
                tunnel.sync()
                from apps.core.services.apply import recheck_dirty
                recheck_dirty()
                messages.success(request, "Saved. Press Apply if the port or LAN access changed.")
            elif act == "revoke":
                d = get_object_or_404(LinkDevice, pk=request.POST.get("device"))
                tunnel.revoke(d)
                audit(request, "link.revoke", d)
                messages.success(request, f"{d} can no longer connect.")
            elif act == "sync":
                tunnel.sync()
                messages.success(request, "Tunnel refreshed.")
            elif act == "app_fetch":
                from apps.updates.services import UpdateError
                from .services import apk
                try:
                    i = apk.fetch(force=True)
                    messages.success(request, f"Android app {i['version']} is on the box — phones download it at /m/get/.")
                except UpdateError as exc:
                    messages.error(request, str(exc))
            elif act == "app_upload":
                from .services import apk
                i = apk.upload(request.FILES.get("apk") or _missing())
                audit(request, "link.app_upload", None, version=i["version"])
                messages.success(request, f"Android app {i['version']} uploaded.")
        except (AgentError, relayclient.RelayError, ValueError) as exc:
            messages.error(request, str(exc))
        return redirect("/link/")


def _missing():
    raise ValueError("Choose the .apk file")


class PairView(View):
    def get(self, request, pk):
        if not _admin(request):
            return HttpResponseForbidden()
        d = get_object_or_404(LinkDevice, pk=pk, revoked=False)
        sec = tunnel.secret(d)
        if not sec:
            messages.info(request, "This pairing code has expired. Pair the phone again.")
            return redirect("/link/")
        if request.GET.get("download") == "conf":
            resp = HttpResponse(tunnel.wireguard_conf(d, sec), content_type="text/plain")
            resp["Content-Disposition"] = f'attachment; filename="easyhotspot-{d.ip.split(".")[-1]}.conf"'
            return resp
        app = tunnel.app_payload(d, sec)
        wg_relay = tunnel.wireguard_conf(d, sec)
        wg_lan = tunnel.wireguard_conf(d, sec, prefer={"lan": 0, "public": 1, "relay": 2})
        return render(request, "link/pair.html", {
            "d": d, "app_qr": qr_data_uri(app, 5), "app_text": app, "wg_qr": qr_data_uri(wg_relay, 5),
            "wg_lan_qr": qr_data_uri(wg_lan, 5), "eps": tunnel.endpoints(d), "until": d.pairing_until,
            "box_ip": LinkSettings.get().box_ip})

    def post(self, request, pk):
        if not _admin(request):
            return HttpResponseForbidden()
        d = get_object_or_404(LinkDevice, pk=pk)
        tunnel.finish_pairing(d)
        messages.success(request, f"{d} is paired. Its secret has been wiped from the box.")
        return redirect("/link/")


class RelayDownload(View):
    """ehs-relay.zip — everything needed to run your own relay on a VPS."""

    def get(self, request):
        import os
        import zipfile
        from django.conf import settings
        if not _admin(request):
            return HttpResponseForbidden()
        root = os.path.join(settings.BASE_DIR, "relay")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for fn in sorted(os.listdir(root)):
                p = os.path.join(root, fn)
                if os.path.isfile(p):
                    info = zipfile.ZipInfo(f"ehs-relay/{fn}")
                    info.external_attr = (0o755 if fn.endswith((".py", ".sh")) else 0o644) << 16
                    with open(p, "rb") as f:
                        z.writestr(info, f.read())
        resp = HttpResponse(buf.getvalue(), content_type="application/zip")
        resp["Content-Disposition"] = 'attachment; filename="ehs-relay.zip"'
        return resp


# ------------------------------------------------------------------ the Android app, from the box
class GetApp(View):
    """Public: the page the login screen links to — download button, QR, install steps."""

    def get(self, request):
        from .services import apk
        i = apk.info() if apk.path() else {}
        url = request.build_absolute_uri("/m/get/")
        return render(request, "link/get_app.html", {"app": i, "qr": qr_data_uri(url, 6), "url": url,
                                                     "ua": request.META.get("HTTP_USER_AGENT", "").lower()})


class AppDownload(View):
    def get(self, request):
        from django.http import FileResponse, Http404
        from .services import apk
        p = apk.path()
        if not p:
            raise Http404("The app is not on this box yet")
        resp = FileResponse(open(p, "rb"), content_type="application/vnd.android.package-archive", as_attachment=True,
                            filename=p.name)
        resp["X-Content-Type-Options"] = "nosniff"
        return resp


# ------------------------------------------------------------------ installable web app
class MobileApp(View):
    def get(self, request):
        return render(request, "link/app.html", {})


def manifest(request):
    import json
    from apps.core.models import ApplianceSettings
    a = ApplianceSettings.get()
    data = {"name": f"EasyHotSpot — {a.business_name or a.hostname}", "short_name": "EasyHotSpot", "start_url": "/m/",
            "scope": "/m/", "display": "standalone", "background_color": "#0f1a14", "theme_color": "#0b7a4b",
            "icons": [{"src": "/m/icon-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/m/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}]}
    return HttpResponse(json.dumps(data), content_type="application/manifest+json")


def icon(request, size):
    from PIL import Image, ImageDraw
    size = 512 if size >= 512 else 192
    img = Image.new("RGB", (size, size), "#0b7a4b")
    d = ImageDraw.Draw(img)
    c, r = size / 2, size * 0.34
    for i, k in enumerate((1.0, 0.68, 0.36)):                 # Wi-Fi arcs
        rr = r * k
        d.arc([c - rr, c - rr + size * 0.08, c + rr, c + rr + size * 0.08], 200, 340, fill="#ffffff",
              width=max(4, size // 22))
    d.ellipse([c - size * 0.05, c + size * 0.16, c + size * 0.05, c + size * 0.26], fill="#f2a900")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    resp = HttpResponse(buf.getvalue(), content_type="image/png")
    resp["Cache-Control"] = "max-age=86400"
    return resp


SW = """// EasyHotSpot web app — offline shell; data is always live
const C = 'ehs-m-v1';
self.addEventListener('install', e => e.waitUntil(caches.open(C).then(c => c.addAll(['/m/', '/m/manifest.webmanifest', '/m/icon-192.png']))));
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.pathname.startsWith('/api/')) return;
  e.respondWith(fetch(e.request).then(r => { const cp = r.clone(); caches.open(C).then(c => c.put(e.request, cp)); return r; })
    .catch(() => caches.match(e.request)));
});
"""


def service_worker(request):
    resp = HttpResponse(SW, content_type="application/javascript")
    resp["Service-Worker-Allowed"] = "/m/"
    resp["Cache-Control"] = "no-cache"
    return resp


urlpatterns = [
    path("", LinkView.as_view(), name="link"),
    path("pair/<uuid:pk>/", PairView.as_view()),
    path("relay.zip", RelayDownload.as_view()),
]

mobile_urls = [
    path("", MobileApp.as_view(), name="mobile"),
    path("get/", GetApp.as_view()),
    path("app.apk", AppDownload.as_view()),
    path("manifest.webmanifest", manifest),
    path("sw.js", service_worker),
    path("icon-<int:size>.png", icon),
]

api_urls = [
    path("me", api.me), path("overview", api.overview), path("live", api.live), path("sales", api.sales),
    path("clients", api.clients), path("clients/<uuid:pk>/kick", api.kick),
    path("plans", api.plans), path("vouchers", api.make_vouchers), path("vouchers/<str:code>", api.voucher),
    path("alerts", api.alerts), path("alerts/<str:pk>/ack", api.ack), path("events", api.events),
    path("shield", api.shield), path("shield/<str:action>", api.shield_action),
    path("printing", api.printing), path("printing/jobs/<uuid:pk>/<str:action>", api.print_action),
    path("print-market", api.print_market), path("print-market/<str:action>", api.print_market_action),
    path("print-market/shops/<uuid:pk>/<str:action>", api.print_market_action),
    path("modules", api.modules), path("modules/<str:key>", api.module_switch),
    path("system/<str:action>", api.system),
    # app 1.3
    path("clients/<uuid:pk>", api.client_detail), path("clients/<uuid:pk>/<str:action>", api.client_action),
    path("vouchers/<str:code>/<str:action>", api.voucher_action),
    path("plans/all", api.plans_all), path("plans/<uuid:pk>", api.plan_update),
    path("devices", api.device_rules), path("portal", api.portal), path("diag", api.diag),
    path("mikrotik", api.mikrotik), path("mikrotik/<uuid:pk>/<str:action>", api.mikrotik_action),
]
