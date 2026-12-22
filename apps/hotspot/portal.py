"""
The captive portal customers see.  Mobile-first, no external assets (the
client has no internet yet), works on a 2G-speed phone browser.
"""
import hashlib
import hmac
import json
import re
from urllib.parse import quote, urlparse

from django.conf import settings
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.views import View
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator

from apps.core.models import ApplianceSettings

from . import designs, mtpages
from .models import HotspotSettings, LoginAttempt, Member, Plan, PortalTheme, Voucher
from .services.auth import (LoginError, auto_login, check_rate_limit, login_member, login_trial, login_voucher,
                            logout_ip, mac_for_ip, network_for_ip, session_for_ip)
from .views import human_bytes, human_secs

CLASSIC_COOKIE = "ehs_classic"


# ----------------------------------------------------------------- designs (TapTap Portal Studio, uploads …)
def page_design(request):
    """The design this visitor sees, or None for EasyHotSpot's own pages.
    ?classic=1 (the safety net's link) shows EasyHotSpot's page for half an hour; ?classic=0 ends it."""
    if request.GET.get("classic") == "1" or (request.COOKIES.get(CLASSIC_COOKIE) == "1"
                                              and request.GET.get("classic") != "0"):
        return None
    try:
        return designs.shown_design()
    except Exception:            # a broken design must never take the login page down
        return None


def _classic_cookie(request, resp):
    if request.GET.get("classic") == "1":
        resp.set_cookie(CLASSIC_COOKIE, "1", max_age=1800, path="/", samesite="Lax")
    elif request.GET.get("classic") == "0":
        resp.delete_cookie(CLASSIC_COOKIE, path="/")
    return resp


def portal_base(request):
    return f"http://{request.get_host()}/portal"


def design_page(request, design, name, *, error="", username="", dst="", session=None, base=None, status=200,
                rescue=None):
    """One page of a MikroTik-format design, filled in by the box. None when the design has no such page."""
    raw = designs.file_bytes(design, name)
    if raw is None:
        return None
    ip = request.client_ip
    hs = HotspotSettings.get()
    mac = ""
    if session is None and ip:
        try:
            mac = mac_for_ip(ip)
        except Exception:
            mac = ""
    v = mtpages.variables(request=request, hs=hs, base=base or portal_base(request), ip=ip, mac=mac, error=error,
                          username=username, dst=dst, session=session, identity=ApplianceSettings.get().hostname)
    try:
        html = mtpages.render(raw.decode("utf-8", "replace"), v)
    except Exception:
        return None
    if (name == "login.html") if rescue is None else rescue:
        html = mtpages.with_rescue(html, "/portal/?classic=1")
    html = _with_sos(html, ip)
    resp = HttpResponse(html, content_type="text/html; charset=utf-8", status=status)
    resp["Cache-Control"] = "no-store"
    return resp


def _pw_ok(given, candidates):
    """The password a MikroTik page sent: as typed (PAP), or MD5 of it (pages that always hash, with no CHAP id)."""
    given = given or ""
    for c in candidates:
        if given == c or given.lower() == hashlib.md5(c.encode()).hexdigest():
            return True
    return False


def mikrotik_login(username, password, ip, mac="", user_agent=""):
    """A login the way a MikroTik takes it (username + password): voucher code, TapTap member, member, trial."""
    u = (username or "").strip()
    if not u:
        raise LoginError("Enter your voucher code.")
    if re.fullmatch(r"T-[0-9A-Fa-f]{2}([:-][0-9A-Fa-f]{2}){5}", u) and not password:
        return login_trial(ip, mac, user_agent)                     # RouterOS trial user: T-<MAC>, no password
    code = u.upper().replace(" ", "").replace("-", "")
    q = Voucher.objects.select_related("plan")
    v = q.filter(code=code).first() or q.filter(code=u).first()
    from .services.member_sync import resolve
    from .services.members import became_member
    if became_member(v):                                            # the code a member came in as: the member's now
        v = None
    kind, who = resolve(u, v)                                       # a member wins over a code that is its copy
    v = who if kind == "voucher" else None
    if v:
        if v.password and v.password != v.code:                     # a TapTap member: its own password
            check_rate_limit(ip, mac)
            if not _pw_ok(password, [v.password]):
                LoginAttempt.objects.create(ip=ip, mac=mac, code=v.code[:40], success=False)
                raise LoginError("Wrong password for this code.")
            return login_voucher(v.code, ip, mac, user_agent, _password_checked=True)
        # a code-only voucher: pages send nothing, the code itself, or what the customer typed
        if password and not _pw_ok(password, [v.code, v.code.lower(), v.code.upper(), u]):
            check_rate_limit(ip, mac)
            LoginAttempt.objects.create(ip=ip, mac=mac, code=v.code[:40], success=False)
            raise LoginError("Wrong password for this code.")
        return login_voucher(v.code, ip, mac, user_agent)
    if Member.objects.filter(username__iexact=u).exists():
        if not HotspotSettings.get().allow_member_login:
            raise LoginError("Member logins are switched off on this hotspot. Ask the shop.")
        return login_member(u, password, ip, mac, user_agent)
    return login_voucher(u, ip, mac, user_agent)                     # "That code is not valid" (and counted)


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
        try:
            t = PortalTheme.objects.filter(pk=preview).first()
        except Exception:                 # ?preview=1: no theme of that id — the active one is shown
            t = None
        if t:
            return {"theme": t, "hs": hs, "biz": ApplianceSettings.get(), "ip": ip, "preview": True,
                    "plans": Plan.objects.filter(active=True)}
    net = network_for_ip(ip) if ip else None
    plans = Plan.objects.filter(active=True)
    if net:
        plans = plans.filter(models_q_networks(net))
    return {"theme": theme_for(ip), "hs": hs, "biz": ApplianceSettings.get(), "ip": ip, "plans": plans.distinct(),
            "notices": _notices(ip), "print_near": _print_near(), "sos": _sos(ip)}


def _sos(ip):
    """The community emergency on the login page: an SOS button, and the alert while one is on."""
    try:
        from apps.panic.services.portal import for_portal
        return for_portal(ip)
    except Exception:                    # the login page must never fail because of it
        return None


def _with_sos(page, ip):
    try:
        from apps.panic.services.portal import with_sos
        return with_sos(page, _sos(ip))
    except Exception:
        return page


def _print_near():
    """“Print near you” on the portal: its title when the owner switched it on and a printer is hosted."""
    try:
        from apps.printing.models import PrintShop
        from apps.printing.services import market
        if market.enabled() and PrintShop.objects.filter(active=True).exists():
            return market.ms().title
    except Exception:
        pass
    return ""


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


@method_decorator(xframe_options_sameorigin, name="dispatch")      # the library page shows it in a phone frame
class PortalLogin(View):
    def get(self, request):
        ip = request.client_ip
        if request.GET.get("code") and not request.GET.get("preview"):
            to = _router_login(ip, request.GET["code"])
            if to:                                         # a customer of a MikroTik scanned a printed QR code
                return redirect(to)
        s = session_for_ip(ip)
        if s and not request.GET.get("preview"):
            return redirect("/portal/status/")
        mac = mac_for_ip(ip) if not request.GET.get("preview") else ""
        if auto_login(ip, mac, request.META.get("HTTP_USER_AGENT", "")):
            return redirect("/portal/status/?welcome=back")
        design = page_design(request) if not request.GET.get("preview") else None
        if design:
            resp = design_page(request, design, "login.html", dst=request.GET.get("dst", ""),
                               username=request.GET.get("code", ""), error=request.GET.get("error", "")[:200])
            if resp is not None:
                return _classic_cookie(request, resp)
        ctx = base_ctx(request)
        ctx["code"] = request.GET.get("code", "")
        ctx["dst"] = request.GET.get("dst", "")
        ctx["preview"] = ctx.get("preview") or bool(request.GET.get("preview"))
        return _classic_cookie(request, render(request, "portal/login.html", ctx))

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
        dst = mtpages.safe_url(request.GET.get("dst", "")) if request.GET.get("dst", "").startswith("http") else ""
        if request.GET.get("format") != "json":
            design = page_design(request)
            if design and design.has("status.html"):
                resp = design_page(request, design, "status.html", session=s, dst=dst)
                if resp is not None:
                    return resp
        ctx = base_ctx(request)
        ctx.update(s=s, owner=owner, left=human_secs(left), left_secs=left or 0,
                   used=human_bytes(s.bytes_up + s.bytes_down),
                   data_left=human_bytes(owner.bytes_left()) if owner and owner.bytes_left() is not None else None,
                   welcome=request.GET.get("welcome"), dst=dst)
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


@method_decorator(csrf_exempt, name="dispatch")
class MikroTikLogin(View):
    """$(link-login-only): where MikroTik-format pages send username + password (also GET, as voucher QR codes do:
    http://<hotspot>/login?username=CODE&password=CODE)."""

    def get(self, request):
        if "username" in request.GET:
            return self._login(request, request.GET)
        dst = request.GET.get("dst", "")
        if request.path == "/login" and not network_for_ip(request.client_ip):
            return redirect("/login/")                       # the admin typed /login on the box: its sign-in page
        return redirect("/portal/" + (f"?dst={quote(dst, safe='')}" if dst.startswith("http") else ""))

    def post(self, request):
        return self._login(request, request.POST)

    def _login(self, request, data):
        ip = request.client_ip
        mac = mac_for_ip(ip) if ip else ""
        username, dst = data.get("username", ""), data.get("dst", "")
        try:
            mikrotik_login(username, data.get("password", ""), ip, mac, request.META.get("HTTP_USER_AGENT", ""))
        except LoginError as e:
            design = page_design(request)
            if design:
                resp = design_page(request, design, "login.html", error=str(e), username=username, dst=dst)
                if resp is not None:
                    return resp
            ctx = base_ctx(request)
            ctx.update(error=str(e), code=username, dst=dst)
            return render(request, "portal/login.html", ctx, status=400)
        design = page_design(request)
        if design and design.has("alogin.html"):
            resp = design_page(request, design, "alogin.html", session=session_for_ip(ip), dst=dst, rescue=False)
            if resp is not None:
                return resp
        theme = theme_for(ip)
        if theme.success_url:
            return redirect(theme.success_url)
        dst = mtpages.safe_url(dst) if dst.startswith("http") else ""
        return redirect("/portal/status/?welcome=1" + (f"&dst={quote(dst, safe='')}" if dst else ""))


def _same_site(request):
    """A logout link on the hotspot's own pages — not one hidden in some other website."""
    site = request.headers.get("Sec-Fetch-Site")
    if site:
        return site in ("same-origin", "same-site", "none")
    ref = request.headers.get("Referer", "")
    return not ref or urlparse(ref).netloc == request.get_host()


@method_decorator(csrf_exempt, name="dispatch")
class MikroTikLogout(View):
    """$(link-logout): MikroTik-format pages log out with a plain link or form."""

    def get(self, request):
        if not _same_site(request):
            return redirect("/portal/status/")
        s = logout_ip(request.client_ip)
        design = page_design(request)
        if design and design.has("logout.html"):
            resp = design_page(request, design, "logout.html", session=s, rescue=False)
            if resp is not None:
                return resp
        return redirect("/portal/?bye=1")

    post = get


class DesignFile(View):
    """Pictures, styles and scripts of the design customers see (/portal/css/style.css, /portal/md5.js …);
    other .html pages of the folder are filled in like a MikroTik does."""

    def get(self, request, name):
        design = page_design(request)
        clean = designs.clean_name(name)
        if not design or not clean or not design.has(clean):
            if "." not in name.rsplit("/", 1)[-1] and not name.endswith("/"):
                from django.urls import Resolver404, resolve
                try:
                    if resolve(f"/portal/{name}/").func.view_class is not DesignFile:
                        return redirect(f"/portal/{name}/")      # what APPEND_SLASH did before this catch-all
                except Resolver404:
                    pass
            raise Http404
        name = clean
        if name.lower().endswith((".html", ".htm")):
            special = {"login.html": "/portal/", "status.html": "/portal/status/", "alogin.html": "/portal/status/"}
            if name in special:
                return redirect(special[name])
            resp = design_page(request, design, name, session=session_for_ip(request.client_ip), rescue=False)
            if resp is None:
                raise Http404
            return resp
        resp = HttpResponse(designs.file_bytes(design, name), content_type=designs.content_type(name))
        resp["Cache-Control"] = "max-age=300"
        return resp


def preview_token(design):
    return hmac.new(settings.SECRET_KEY.encode(), f"design-preview:{design.pk}".encode(), hashlib.sha256).hexdigest()[:24]


SAMPLE = {"login": {}, "error": {"error": "That code is not valid. Check it and try again."}, "status": {}, "alogin": {}}


def _no_focus(page):
    """In a preview a page must not grab the focus: the library page around it would jump to it."""
    shim = "<script>try{HTMLElement.prototype.focus=function(){};}catch(e){}</script>"
    m = re.search(r"<head[^>]*>", page, re.I) or re.search(r"<body[^>]*>", page, re.I)
    return page[:m.end()] + shim + page[m.end():] if m else shim + page


@method_decorator(xframe_options_sameorigin, name="dispatch")
class DesignPreview(View):
    """A design as customers would see it, with example values — for the library page. It runs sandboxed (its own
    scripts can reach nothing of the box's admin pages), and only with the right token."""

    def get(self, request, pk, token, name="login.html"):
        from .models import PortalDesign
        d = PortalDesign.objects.filter(pk=pk).first()
        if not d or not hmac.compare_digest(token, preview_token(d)):
            raise Http404
        name = designs.clean_name(name) or "login.html"
        state = request.GET.get("as", "")
        if name in ("status.html", "alogin.html", "logout.html") or state in ("status", "alogin"):
            name = {"status": "status.html", "alogin": "alogin.html"}.get(state, name)
        if not d.has(name):
            raise Http404
        base = f"/portal/preview/{d.pk}/{token}"
        if name.lower().endswith((".html", ".htm")):
            hs = HotspotSettings.get()
            v = mtpages.variables(request=request, hs=hs, base=base, ip="10.5.50.23", mac="3c:5a:b4:2e:91:07",
                                  error=SAMPLE.get(state, {}).get("error", ""), username="", dst="http://example.com/",
                                  identity=ApplianceSettings.get().hostname)
            if name != "login.html":
                v.update({"logged-in": "yes", "username": "K7Q2M9XP", "uptime": "12m4s", "uptime-secs": "724",
                          "session-time-left": "47m56s", "session-time-left-secs": "2876", "bytes-in": "1048576",
                          "bytes-out": "25165824", "bytes-in-nice": "1.0 MiB", "bytes-out-nice": "24.0 MiB"})
            body = _no_focus(mtpages.render(designs.file_bytes(d, name).decode("utf-8", "replace"), v))
            resp = HttpResponse(body, content_type="text/html; charset=utf-8")
        else:
            resp = HttpResponse(designs.file_bytes(d, name), content_type=designs.content_type(name))
        resp["Content-Security-Policy"] = "sandbox allow-scripts allow-forms allow-popups allow-modals"
        resp["Cache-Control"] = "no-store"
        resp["X-Robots-Tag"] = "noindex"
        return resp


class CaptiveAPI(View):
    """RFC 8908 Captive Portal API — Android 11+/iOS 14+ show this natively."""

    def get(self, request):
        hs = HotspotSettings.get()
        s = session_for_ip(request.client_ip)
        body = {"captive": s is None, "user-portal-url": f"http://{hs.portal_host}/portal/"}
        if s is None and _sos(request.client_ip):          # phones show it as the network's info: the emergency app
            body["venue-info-url"] = f"http://{hs.portal_host}/sos/"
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


def _router_login(ip, code):
    """A printed QR code (http://<portal host>/portal/?code=…) scanned on a MikroTik's Wi-Fi reaches the box from
    that router (its address, after the router's NAT): the login belongs on the router — send the phone to the
    router's own login with the code (the router asks the box over RADIUS)."""
    from urllib.parse import quote
    try:
        from apps.mikrotik.models import MikroTik
    except Exception:                                      # noqa: BLE001
        return ""
    code = (code or "").strip()[:32]
    if not code or not ip:
        return ""
    import ipaddress

    def url(mt):
        hl = (mt.setup or {}).get("hotspot_login") or {}
        host = hl.get("dns") or hl.get("address")
        return f"http://{host}/login?username={quote(code)}&password=&dst=" if host else ""
    routers = [mt for mt in MikroTik.objects.filter(enabled=True, mode="hotspot") if (mt.setup or {}).get("radius")]
    for mt in routers:                                     # through the router's NAT: the router's own address
        if ip in {mt.host} | set((mt.setup or {}).get("addresses") or []):
            return url(mt)
    try:                                                   # no NAT: a phone on none of the box's own networks
        addr = ipaddress.IPv4Address(ip)
        from apps.network.models import Network
        for n in Network.objects.all():
            if addr in ipaddress.IPv4Interface(n.cidr).network:
                return ""                                  # the box's own customer
        mine = [mt for mt in routers for net in ((mt.setup or {}).get("networks") or [])
                if _in(addr, net)]
        if mine or len(routers) == 1:
            return url((mine or routers)[0])
    except (ValueError, Exception):                        # noqa: BLE001
        return ""
    return ""


def _in(addr, net):
    import ipaddress
    try:
        return addr in ipaddress.IPv4Network(str(net), strict=False)
    except ValueError:
        return False


class Terms(View):
    def get(self, request):
        return render(request, "portal/terms.html", base_ctx(request))


def _router_ping(request, pk):
    from apps.mikrotik.live_portal import ping
    return ping(request, pk)


def _router_portal(request, pk, page=""):
    from apps.mikrotik.live_portal import RouterPortal
    return RouterPortal.as_view()(request, pk=pk, page=page)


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
    # MikroTik-format designs (TapTap Portal Studio …): $(link-login-only), $(link-logout), $(link-status)
    path("login", MikroTikLogin.as_view()),
    path("logout", MikroTikLogout.as_view()),
    path("status", PortalStatus.as_view()),
    # the box's portal, live, for the customers of one of its MikroTiks (apps/mikrotik/live_portal.py)
    path("r/<uuid:pk>/ping.gif", _router_ping),
    path("r/<uuid:pk>/", _router_portal),
    path("r/<uuid:pk>/<path:page>", _router_portal),
    path("preview/<uuid:pk>/<str:token>/", DesignPreview.as_view()),
    path("preview/<uuid:pk>/<str:token>/<path:name>", DesignPreview.as_view()),
    path("<path:name>", DesignFile.as_view()),
]
