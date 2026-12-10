"""Print near you — the owner's pages (/printing/market/): host a provider's printer, see orders, settle money."""
import base64
import io
import json

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.views import View

from agent.client import AgentError
from apps.core.crud import SingletonCrud
from apps.core.models import audit, role_of

from .models import PrintMarketSettings, PrintOrder, PrintPayout, PrintProvider, PrintShop
from .services import market, printers
from .services.market import MarketError
from .services.pipeline import agent


def _admin(request):
    return role_of(request.user) in ("admin", "superadmin")


def _qr_data(url):
    try:
        import qrcode
        buf = io.BytesIO()
        qrcode.make(url, box_size=5, border=2).save(buf, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return ""


def _host(request):
    return request.get_host()


def _shop_json(s):
    return {"id": str(s.pk), "lat": s.lat, "lng": s.lng, "label": s.name}


class MarketHome(View):
    def get(self, request):
        ms = market.ms()
        shops = list(PrintShop.objects.select_related("provider", "printer"))
        day = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
        done = PrintOrder.objects.filter(state="done", done_at__gte=day)
        live = [market.refresh(o) for o in PrintOrder.objects.filter(state__in=PrintOrder.OPEN).select_related("shop")[:40]]
        providers = []
        bal = {b["provider"].pk: b for b in market.balances()}
        for p in PrintProvider.objects.prefetch_related("shops"):
            url = f"http://{_host(request)}/print/desk/{p.desk_token}/"
            providers.append({"p": p, "url": url, "qr": _qr_data(url), "bal": bal.get(p.pk)})
        return render(request, "printing/market/home.html", {
            "ms": ms, "shops": shops, "providers": providers, "live": [o for o in live if o.is_open],
            "recent": PrintOrder.objects.exclude(state__in=PrintOrder.OPEN).select_related("shop")[:15],
            "today": {"n": done.count(), "pages": sum(o.pages for o in done), "total": sum(o.price for o in done),
                      "fees": sum(o.fee for o in done)},
            "refunds": PrintOrder.objects.filter(money="refund_due")[:20],
            "pins": json.dumps([_shop_json(s) for s in shops if s.placed]),
            "site": json.dumps([ms.site_lat, ms.site_lng] if ms.site_lat is not None else None),
            "wave": market.wave_gateway(), "can": _admin(request), "currency": settings.CURRENCY,
            "portal_url": f"http://{_host(request)}/print/find/",
        })

    def post(self, request):
        if not _admin(request):
            return HttpResponseForbidden()
        a, ms = request.POST.get("action"), market.ms()
        try:
            if a == "toggle":
                ms.enabled = not ms.enabled
                ms.save()
                audit(request, "print-market." + ("on" if ms.enabled else "off"))
                messages.success(request, "Print near you is ON — customers see it on the portal. Press Apply once so "
                                          "the map works before login." if ms.enabled else "Print near you is off.")
            elif a == "site":
                p = market.valid_place(request.POST.get("lat"), request.POST.get("lng"))
                if not p:
                    raise MarketError("That is not a place on the map.")
                ms.site_lat, ms.site_lng = p
                ms.save()
                messages.success(request, "Saved where your hotspot is. Customers without GPS see distances from here.")
            elif a == "paid":
                pr = get_object_or_404(PrintProvider, pk=request.POST.get("provider"))
                n = market.mark_paid(list(pr.payouts.filter(status__in=("owed", "failed", "stuck"))), request.user.username)
                audit(request, "print-market.paid", pr, payouts=n)
                messages.success(request, f"Marked {n} print(s) as paid to {pr.name}.")
            elif a == "send":
                pr = get_object_or_404(PrintProvider, pk=request.POST.get("provider"))
                for p in pr.payouts.filter(status__in=("owed", "failed", "stuck")):
                    if p.status == "stuck":
                        PrintPayout.objects.filter(pk=p.pk).update(status="owed", attempts=0)
                        p.refresh_from_db()
                    market.send_payout(p)
                messages.info(request, f"Asked Wave to pay {pr.name}. The list below shows the result.")
            elif a == "fees":
                pr = get_object_or_404(PrintProvider, pk=request.POST.get("provider"))
                n = pr.orders.filter(state="done", pay="cash", fee__gt=0, fee_settled=False).update(fee_settled=True)
                audit(request, "print-market.fees", pr, orders=n)
                messages.success(request, f"{pr.name}: hosting fees of {n} cash print(s) marked as received.")
            elif a == "refunded":
                o = get_object_or_404(PrintOrder, pk=request.POST.get("order"), money="refund_due")
                o.money = "refunded"
                o.save(update_fields=["money", "updated"])
                audit(request, "print-market.refunded", None, order=o.ref)
                messages.success(request, f"{o.ref} marked as given back.")
            elif a == "pin":
                pr = get_object_or_404(PrintProvider, pk=request.POST.get("provider"))
                pr.desk_pin = ""
                pr.save()
                messages.success(request, f"{pr.name}'s new desk PIN is {pr.desk_pin}. Every open desk must enter it.")
            elif a == "provider":
                pr = get_object_or_404(PrintProvider, pk=request.POST.get("provider"))
                for k in ("name", "contact", "phone", "wave_number"):
                    setattr(pr, k, request.POST.get(k, getattr(pr, k)).strip()[:80])
                fee = request.POST.get("fee_pct", "").strip()
                pr.fee_pct = market.money(fee) if fee else None
                pr.active = bool(request.POST.get("active"))
                pr.save()
                messages.success(request, f"Saved {pr.name}.")
        except (MarketError, ValidationError, ArithmeticError) as exc:
            messages.error(request, str(exc))
        return redirect("/printing/market/")


class HostWizard(View):
    """Host a provider's printer: find it on the network → fixed address, no internet → place on the map → prices."""

    def get(self, request):
        if request.GET.get("scan"):
            return JsonResponse({"devices": market.candidates()})
        ms = market.ms()
        return render(request, "printing/market/host.html", {
            "ms": ms, "providers": PrintProvider.objects.filter(active=True), "currency": settings.CURRENCY,
            "site": json.dumps([ms.site_lat, ms.site_lng] if ms.site_lat is not None else None)})

    def post(self, request):
        if not _admin(request):
            return JsonResponse({"error": "Only an admin can host a printer."}, status=403)
        d = json.loads(request.body or b"{}") if "json" in (request.content_type or "") else request.POST
        if d.get("action") == "probe":
            try:
                res = agent("print_probe", host=str(d.get("ip") or ""), timeout=40)
            except (AgentError, ValueError) as exc:
                res = {"ok": False, "error": str(exc)}
            return JsonResponse(res)
        try:
            shop, notes = host_from(d, by=request.user.username)
        except (MarketError, ValidationError, ValueError, ArithmeticError) as exc:
            return JsonResponse({"error": "; ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)}, status=400)
        audit(request, "print-market.host", shop, provider=shop.provider.name, ip=shop.ip, mac=shop.mac)
        return JsonResponse({"ok": True, "shop": str(shop.pk), "notes": notes, "pin": shop.provider.desk_pin,
                             "desk": f"http://{_host(request)}/print/desk/{shop.provider.desk_token}/"})


def host_from(d, by=""):
    """Shared by the web wizard and the phone app: the provider (new or existing) and the printer, in one go."""
    pid = d.get("provider")
    if pid:
        provider = PrintProvider.objects.filter(pk=pid).first()
        if provider is None:
            raise MarketError("Choose the provider.")
    else:
        name = str(d.get("provider_name") or "").strip()[:80]
        if not name:
            raise MarketError("Who owns the printer? Enter the provider's business name.")
        provider, _ = PrintProvider.objects.get_or_create(name=name, defaults={
            "contact": str(d.get("contact") or "")[:80], "phone": str(d.get("phone") or "")[:30],
            "wave_number": str(d.get("wave_number") or d.get("phone") or "")[:30]})
    return market.host_printer(
        provider=provider, name=str(d.get("name") or provider.name), mac=str(d.get("mac") or ""),
        ip=str(d.get("ip") or ""), colour=(None if d.get("colour") in (None, "", "auto") else d.get("colour") in (True, "1", "true", "on", 1)),
        link=d.get("link") if d.get("link") in ("cable", "wifi") else "cable", landmark=str(d.get("landmark") or ""),
        hours=str(d.get("hours") or ""), lat=d.get("lat"), lng=d.get("lng"), accuracy=d.get("accuracy"),
        price_bw=market.money(d.get("price_bw") or 5), price_colour=market.money(d.get("price_colour") or 15),
        discount_from=int(d.get("discount_from") or 0), discount_pct=int(d.get("discount_pct") or 0), by=by)


class ShopView(View):
    def get(self, request, pk):
        s = get_object_or_404(PrintShop.objects.select_related("provider", "printer"), pk=pk)
        ms = market.ms()
        return render(request, "printing/market/shop.html", {
            "s": s, "ms": ms, "currency": settings.CURRENCY, "can": _admin(request),
            "orders": s.orders.all()[:25], "pin": json.dumps(_shop_json(s) if s.placed else None),
            "site": json.dumps([ms.site_lat, ms.site_lng] if ms.site_lat is not None else None)})

    def post(self, request, pk):
        if not _admin(request):
            return HttpResponseForbidden()
        s = get_object_or_404(PrintShop, pk=pk)
        a, P = request.POST.get("action"), request.POST
        try:
            if a == "save":
                s.name = P.get("name", s.name).strip()[:80] or s.name
                s.landmark, s.hours = P.get("landmark", "")[:120], P.get("hours", "")[:80]
                s.link = P.get("link") if P.get("link") in ("cable", "wifi") else s.link
                s.colour, s.active, s.open = bool(P.get("colour")), bool(P.get("active")), bool(P.get("open"))
                s.price_bw, s.price_colour = market.money(P.get("price_bw")), market.money(P.get("price_colour"))
                s.discount_from = max(0, int(P.get("discount_from") or 0))
                s.discount_pct = max(0, min(90, int(P.get("discount_pct") or 0)))
                p = market.valid_place(P.get("lat"), P.get("lng"))
                if p and (p[0] != s.lat or p[1] != s.lng):
                    s.lat, s.lng = p
                    s.accuracy = float(P.get("accuracy")) if P.get("accuracy") else None
                    s.located_by, s.located_at = request.user.username, timezone.now()
                s.save()
                if s.printer_id:
                    type(s.printer).objects.filter(pk=s.printer_id).update(display_name=s.name, is_colour=s.colour,
                                                                           location=s.landmark)
                messages.success(request, "Saved.")
            elif a == "test" and s.printer_id:
                err = printers.provision(s.printer)
                if err:
                    raise MarketError(f"The printer does not answer: {err}")
                agent("print_testpage", queue=s.printer.name, timeout=60)
                messages.success(request, "A test page was sent to the printer.")
            elif a == "remove":
                name = s.name
                market.unhost(s)
                audit(request, "print-market.unhost", None, shop=name)
                messages.warning(request, f"{name} is no longer hosted. Press Apply to free its address.")
                return redirect("/printing/market/")
        except (MarketError, AgentError, ValueError, ArithmeticError) as exc:
            messages.error(request, str(exc))
        return redirect(f"/printing/market/shop/{s.pk}/")


class MarketSettingsCrud(SingletonCrud):
    model = PrintMarketSettings
    slug = "market-settings"
    title = "Print near you — settings"
    icon = "bi-geo-alt"
    fields = ["enabled", "title", "hold_hours", "fee_pct", "max_file_mb", "max_pages", "street_map", "gps_helper",
              "payout_key", "site_lat", "site_lng"]
    sections = [("For customers", ["enabled", "title", "hold_hours", "max_file_mb", "max_pages", "street_map", "gps_helper"]),
                ("Money", ["fee_pct", "payout_key"]),
                ("Where your hotspot is", ["site_lat", "site_lng"])]
    help = ("Customers pay by Wave into your Wave account (Money › Payment gateways). The provider's share leaves it "
            "only when the print is collected. The street-map switch changes the walled garden at the next Apply.")


urlpatterns = [
    path("market/", MarketHome.as_view(), name="print-market"),
    path("market/host/", HostWizard.as_view()),
    path("market/shop/<uuid:pk>/", ShopView.as_view()),
    *MarketSettingsCrud.urls(),
]
