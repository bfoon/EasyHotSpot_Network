"""Login names → where they go, decided by the box.

A phone on a MikroTik's Wi-Fi types login.wifi (or opens TapTap's page that forwards there): the router answers
the name with the box's address (portal_doctor.login_names), the request arrives here, and the box sends the phone
on — to the captive page it serves itself, or to the web page the name is for (TapTap's online sign-in, the shop …)
with the router's login address, so the sign-in still happens through the router (RADIUS → the box).

Names TapTap sends reach the box through TapTap Link as RouterOS entries (/ip dns static … comment="TapTap login
address", with ehs-go=<TapTap forward> on a name that leads to a web page) and as the hotspot profile's dns-name
(TapTap's "Friendly login page address"); sync() records them as LoginRoute rows. Names added on the box stay.
"""
import ipaddress
import logging
from urllib.parse import urlencode

from django.core.cache import cache
from django.db.models import F
from django.http import HttpResponseRedirect
from django.utils import timezone

log = logging.getLogger("ehs.mikrotik")

TAPTAP_COMMENT = "TapTap login address"
NAMES_KEY = "mikrotik:login-route-names"
ENTRY_PATHS = ("/", "/login", "/login/", "/index.html", "/generate_204", "/hotspot-detect.html")


def clean(name):
    n = (name or "").strip().lower().rstrip(".")
    return n if n and "." in n and len(n) <= 60 and all(p for p in n.split(".")) else ""


def sync():
    """TapTap's names → LoginRoute (source taptap). Returns the active names."""
    from ..models import LoginRoute
    from .portal_doctor import taptap_friendly_names
    sent, have_list = {}, False
    try:
        from apps.taptap.models import RosObject
        for o in RosObject.objects.filter(path="/ip/dns/static"):
            d = o.data or {}
            if (d.get("comment") or "") != TAPTAP_COMMENT:
                continue
            have_list = True
            n = clean(d.get("name"))
            if n and str(d.get("disabled", "false")) not in ("true", "yes"):
                url = str(d.get("ehs-go") or "")
                sent[n] = url if url.startswith(("https://", "http://")) else ""
    except Exception:                                       # noqa: BLE001 — TapTap app absent
        pass
    for n in taptap_friendly_names():
        sent.setdefault(n, "")
    for n, url in sent.items():
        r = LoginRoute.objects.filter(name=n).first()
        if not r:
            LoginRoute.objects.create(name=n, go="url" if url else "portal", url=url, source="taptap")
        elif r.source == "taptap" and (r.url != url or not r.active):
            r.url, r.go, r.active = url, "url" if url else "portal", True
            r.save(update_fields=["url", "go", "active", "updated"])
    if have_list:                                           # TapTap's list decides its own names
        LoginRoute.objects.filter(source="taptap", active=True).exclude(name__in=list(sent)).update(active=False)
    cache.delete(NAMES_KEY)
    return names()


def names():
    got = cache.get(NAMES_KEY)
    if got is None:
        from ..models import LoginRoute
        got = sorted(LoginRoute.objects.filter(active=True).values_list("name", flat=True))
        cache.set(NAMES_KEY, got, 60)
    return got


def client_ip(request):
    ip = request.META.get("REMOTE_ADDR") or ""
    if ip in ("127.0.0.1", "::1") and request.META.get("HTTP_X_REAL_IP"):
        ip = request.META["HTTP_X_REAL_IP"]
    return ip


def router_for(ip):
    """The MikroTik a request came through: its customers reach the box from the router's own address (NAT)."""
    from ..models import MikroTik
    if not ip:
        return None
    for mt in MikroTik.objects.filter(enabled=True):
        if ip == mt.host or ip in ((mt.setup or {}).get("addresses") or []):
            return mt
    return None


def hotspot_login(mt):
    """http://<the router's hotspot address>/login — where a phone on that router signs in."""
    view = (mt.setup or {}).get("hotspot_view") or {}
    for p in view.get("profiles") or []:
        ip = (p.get("hotspot-address") or "").split("/")[0]
        if ip:
            return f"http://{ip}/login"
    for a in view.get("addresses") or []:
        ip = (a.get("address") or "").split("/")[0]
        try:
            ipaddress.IPv4Address(ip)
            return f"http://{ip}/login"
        except ValueError:
            continue
    hs = (mt.setup or {}).get("hotspot_login") or {}
    return hs.get("url") if isinstance(hs, dict) and hs.get("url") else ""


def answer(request):
    """A response when the request is for one of the login names (None: not ours, carry on)."""
    host = (request.META.get("HTTP_HOST") or "").split(":")[0].strip().lower().rstrip(".")
    if not host or host not in names() or request.path not in ENTRY_PATHS:
        return None
    if request.method != "GET" or (request.path.startswith("/login") and request.GET.get("username")):
        return None                                         # a login itself (QR codes, forms) is the box's /login
    from ..models import LoginRoute
    route = LoginRoute.objects.filter(name=host, active=True).first()
    if not route:
        return None
    LoginRoute.objects.filter(pk=route.pk).update(opens=F("opens") + 1, last_open=timezone.now())
    mt = router_for(client_ip(request))
    lo = hotspot_login(mt) if mt else ""
    g = request.GET
    if route.go == "url" and route.url:
        params = {k: g[k] for k in ("mac", "ip") if g.get(k)}
        if lo:
            params["link-login-only"] = lo
            params["link-orig"] = f"http://{host}/"
        sep = "&" if "?" in route.url else "?"
        return _go(route.url + (sep + urlencode(params) if params else ""))
    if mt and lo:                                           # the box's captive page for that router's customers
        params = {"link-login-only": lo, "link-orig": g.get("dst") or g.get("link-orig") or ""}
        params.update({k: g[k] for k in ("mac", "ip", "username", "error") if g.get(k)})
        return _go(f"/portal/r/{mt.pk}/?" + urlencode({k: v for k, v in params.items() if v}))
    return _go("/portal/" + (("?" + request.META["QUERY_STRING"]) if request.META.get("QUERY_STRING") else ""))


def _go(url):
    resp = HttpResponseRedirect(url)
    resp["Cache-Control"] = "no-store"
    return resp


class LoginRouteMiddleware:
    """Requests for http://login.wifi/ (and every other login name) are answered first, whatever page they ask."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            resp = answer(request)
        except Exception as e:                              # noqa: BLE001 — never stops the box's other pages
            log.warning("login route %s: %s", request.META.get("HTTP_HOST"), e)
            resp = None
        return resp or self.get_response(request)
