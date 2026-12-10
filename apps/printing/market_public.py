"""
Print near you — the pages with no admin login.

  /print/find/                    the customer: choose a file (it stays on the phone), pages, colour, a shop, pay
  /print/find/shops               shops for this order, nearest first, with price and distance
  /print/find/order               make the order → pickup code
  /print/find/o/<ref>/            its state (the page asks every few seconds); …/file/<n>/ hands a file over once
                                  the provider entered the code; …/cancel
  /print/desk/<token>/            the provider's desk: orders on their way, type the code, print

Captive-portal browsers lose cookies, so nothing here leans on them: an order is opened with its own secret, the
desk with a signed key it gets for the PIN.
"""
import json

from django.conf import settings
from django.core import signing
from django.core.cache import cache
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import path
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from .models import PrintOrder, PrintProvider, PrintShop
from .services import market
from .services.market import MarketError

DESK_SALT = "ehs.print.desk"
DESK_DAYS = 30


def _ip(request):
    return getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR")


def _body(request):
    if request.content_type and "json" in request.content_type:
        try:
            return json.loads(request.body or b"{}")
        except ValueError:
            return {}
    return request.POST


def _err(msg, status=400):
    return JsonResponse({"error": str(msg)}, status=status)


def _where(d, request):
    """(place, how): the phone's GPS when it shared it, else where this hotspot network is."""
    p = market.valid_place(d.get("lat"), d.get("lng"))
    if p:
        return p, "gps"
    p = market.place_of_ip(_ip(request))
    return (p, "site") if p else (None, "")


def _biz():
    from apps.core.models import ApplianceSettings
    return ApplianceSettings.get()


# ===================================================================== the customer
class Find(View):
    def get(self, request):
        s = market.ms()
        if not market.enabled():
            return render(request, "printing/market/off.html", {"biz": _biz()}, status=404)
        site = market.place_of_ip(_ip(request))
        boot = {"currency": settings.CURRENCY, "title": s.title, "wave": market.wave_gateway() is not None,
                "site": list(site) if site else None, "gps_helper": market.gps_helper(),
                "max_mb": s.max_file_mb, "max_pages": s.max_pages, "street_map": s.street_map,
                "back": request.GET.get("back", "")[:300]}
        return render(request, "printing/market/find.html", {"biz": _biz(), "boot": boot, "ms": s})


class Shops(View):
    def get(self, request):
        if not market.enabled():
            return _err("Printing is switched off here.", 404)
        try:
            pages = max(1, min(int(request.GET.get("pages") or 1), 5000))
        except ValueError:
            pages = 1
        where, how = _where(request.GET, request)
        return JsonResponse({"shops": market.shops(colour=request.GET.get("colour") == "1", pages=pages, where=where),
                             "where": list(where) if where else None, "how": how,
                             "any_colour": PrintShop.objects.filter(active=True, colour=True).exists()})


@method_decorator(csrf_exempt, name="dispatch")
class NewOrder(View):
    def post(self, request):
        d = _body(request)
        shop = PrintShop.objects.filter(pk=d.get("shop")).select_related("provider", "printer").first() \
            if _is_uuid(d.get("shop")) else None
        if shop is None:
            return _err("Pick a print shop.")
        where, _ = _where(d, request)
        back = request.build_absolute_uri("/print/find/") + "?o={ref}&t={token}"
        try:
            o = market.create(shop, d.get("files"), colour=bool(d.get("colour")), copies=d.get("copies") or 1,
                              pay=d.get("pay") or "cash", ip=_ip(request), where=where, phone=d.get("phone") or "",
                              return_url=back)
        except MarketError as exc:
            return _err(exc)
        return JsonResponse({"order": market.order_public(o), "token": o.token})


def _is_uuid(v):
    import uuid
    try:
        uuid.UUID(str(v))
        return True
    except (ValueError, TypeError):
        return False


def _order(request, ref):
    o = PrintOrder.objects.filter(ref=ref).select_related("shop", "provider", "payment").first()
    tok = request.headers.get("X-Order-Token") or request.GET.get("t") or request.POST.get("t") or ""
    if o is None or not tok or not signing.constant_time_compare(tok, o.token):
        return None
    return o


class OrderState(View):
    def get(self, request, ref):
        o = _order(request, ref)
        if o is None:
            return _err("No such order.", 404)
        return JsonResponse({"order": market.order_public(market.refresh(o))})


@method_decorator(csrf_exempt, name="dispatch")
class OrderFile(View):
    def post(self, request, ref, index):
        o = _order(request, ref)
        if o is None:
            return _err("No such order.", 404)
        f = request.FILES.get("file")
        if not f:
            return _err("No file arrived.")
        try:
            o = market.receive(o, index, f)
        except MarketError as exc:
            return _err(exc)
        return JsonResponse({"order": market.order_public(o)})


@method_decorator(csrf_exempt, name="dispatch")
class OrderCancel(View):
    def post(self, request, ref):
        o = _order(request, ref)
        if o is None:
            return _err("No such order.", 404)
        try:
            o = market.cancel(o, by="customer")
        except MarketError as exc:
            return _err(exc)
        return JsonResponse({"order": market.order_public(o)})


# ===================================================================== the provider's desk
def _provider(token):
    return get_object_or_404(PrintProvider, desk_token=token, active=True)


def _desk_ok(request, provider):
    key = request.headers.get("X-Desk-Key") or ""
    try:
        return signing.loads(key, salt=DESK_SALT, max_age=DESK_DAYS * 86400) == [str(provider.pk), provider.desk_pin]
    except signing.BadSignature:
        return False


class Desk(View):
    def get(self, request, token):
        p = _provider(token)
        return render(request, "printing/market/desk.html", {
            "biz": _biz(), "provider": p, "boot": {"currency": settings.CURRENCY, "token": token, "name": p.name}})


@method_decorator(csrf_exempt, name="dispatch")
class DeskApi(View):
    def post(self, request, token, op):
        p = _provider(token)
        d = _body(request)
        fails = f"ehs:desk:fail:{p.pk}:{_ip(request)}"
        if op == "pin":
            if (cache.get(fails) or 0) >= 8:
                return _err("Too many wrong tries. Wait 10 minutes.", 429)
            if str(d.get("pin") or "") != p.desk_pin:
                cache.add(fails, 0, 600)
                cache.incr(fails)
                return _err("Wrong PIN.", 403)
            return JsonResponse({"key": signing.dumps([str(p.pk), p.desk_pin], salt=DESK_SALT)})
        if not _desk_ok(request, p):
            return _err("Enter your desk PIN.", 401)
        try:
            if op == "live":
                return JsonResponse(market.desk(p))
            if op == "code":
                if (cache.get(fails) or 0) >= 12:
                    return _err("Too many wrong codes. Wait 10 minutes.", 429)
                o = market.find_by_code(p, d.get("code"))
                if o is None or not o.is_open:
                    cache.add(fails, 0, 600)
                    cache.incr(fails)
                    return _err("No waiting order has this code. Check the 6 digits with the customer.", 404)
                return JsonResponse({"order": market.order_public(o, True)})
            if op == "shop":
                s = get_object_or_404(PrintShop, pk=d.get("shop"), provider=p)
                if "open" in d:
                    s.open = bool(d["open"])
                for k in ("price_bw", "price_colour"):
                    if d.get(k) not in (None, ""):
                        v = market.money(d[k])
                        if not 0 <= v <= 100000:
                            raise MarketError("That price does not look right.")
                        setattr(s, k, v)
                if d.get("discount_from") not in (None, ""):
                    s.discount_from = max(0, min(int(d["discount_from"]), 100000))
                if d.get("discount_pct") not in (None, ""):
                    s.discount_pct = max(0, min(int(d["discount_pct"]), 90))
                s.save()
                return JsonResponse(market.desk(p))
            o = PrintOrder.objects.filter(provider=p, ref=d.get("ref")).first()
            if o is None:
                return _err("No such order.", 404)
            if op == "go":
                o = market.call(o, by=p.name)
            elif op == "back":
                market.uncall(o)
                o.refresh_from_db()
            elif op == "cancel":
                o = market.cancel(o, by="shop")
            elif op == "retry":
                o = market.retry(o)
            else:
                return _err("unknown", 404)
            return JsonResponse({"order": market.order_public(o, True)})
        except (MarketError, ValueError, ArithmeticError) as exc:
            return _err(exc)


urlpatterns = [
    path("find/", Find.as_view(), name="print-find"),
    path("find/shops", Shops.as_view()),
    path("find/order", NewOrder.as_view()),
    path("find/o/<str:ref>/", OrderState.as_view()),
    path("find/o/<str:ref>/file/<int:index>/", OrderFile.as_view()),
    path("find/o/<str:ref>/cancel", OrderCancel.as_view()),
    path("desk/<str:token>/", Desk.as_view(), name="print-desk"),
    path("desk/<str:token>/<str:op>", DeskApi.as_view()),
]
