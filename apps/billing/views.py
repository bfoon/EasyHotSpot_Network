import csv
import datetime
import json
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.db.models import Count, Sum
from django.db.models.functions import TruncDate
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from apps.core.crud import Col, Crud
from apps.core.models import ApplianceSettings, audit

from .models import Payment, PaymentGateway, Reseller, Sale, plan_label
from .services.gateways import adapter_for
from .services.sales import complete_payment, reseller_buy_batch


def _range(request):
    today = timezone.localdate()
    try:
        start = datetime.date.fromisoformat(request.GET.get("start", ""))
    except ValueError:
        start = today - datetime.timedelta(days=29)
    try:
        end = datetime.date.fromisoformat(request.GET.get("end", ""))
    except ValueError:
        end = today
    return start, end


class SalesView(View):
    def get(self, request):
        start, end = _range(request)
        qs = Sale.objects.filter(created__date__gte=start, created__date__lte=end).select_related("plan", "reseller", "created_by")
        if request.GET.get("format") == "csv":
            resp = HttpResponse(content_type="text/csv")
            resp["Content-Disposition"] = f'attachment; filename="sales-{start}-{end}.csv"'
            w = csv.writer(resp)
            w.writerow(["date", "channel", "plan", "qty", "amount", "reseller", "by", "note"])
            for s in qs:
                w.writerow([timezone.localtime(s.created).strftime("%Y-%m-%d %H:%M"), s.channel,
                            s.plan.name if s.plan else s.plan_name, s.quantity, s.amount, s.reseller or "", s.created_by or "", s.note])
            return resp
        days = {r["d"]: float(r["t"]) for r in qs.annotate(d=TruncDate("created")).values("d").annotate(t=Sum("amount"))}
        n = (end - start).days + 1
        daily = [[(start + datetime.timedelta(days=i)).strftime("%d %b"), days.get(start + datetime.timedelta(days=i), 0)]
                 for i in range(n)]
        ctx = {
            "start": start, "end": end, "total": qs.aggregate(t=Sum("amount"))["t"] or 0, "count": qs.count(),
            "by_channel": qs.values("channel").annotate(t=Sum("amount"), n=Count("id")).order_by("-t"),
            "by_plan": qs.values(plan_label=plan_label()).annotate(t=Sum("amount"), n=Sum("quantity")).order_by("-t"),
            "by_reseller": qs.exclude(reseller=None).values("reseller__name").annotate(t=Sum("amount"), n=Sum("quantity")).order_by("-t"),
            "daily_json": json.dumps(daily), "recent": qs[:100],
        }
        return render(request, "billing/sales.html", ctx)


class ResellerCrud(Crud):
    model = Reseller
    slug = "resellers"
    title = "Resellers & agents"
    icon = "bi-shop"
    list_template = "billing/resellers.html"
    live = 30          # wallets move as agents buy
    fields = ["name", "phone", "email", "location", "user", "discount_pct", "credit_limit", "active"]
    columns = ["name", "phone", "location", Col("discount_pct", "Discount %"), Col("balance", "Wallet", money=True), "active"]


class ResellerDetail(View):
    def get(self, request, pk):
        from apps.hotspot.models import Plan, VoucherBatch
        r = get_object_or_404(Reseller, pk=pk)
        return render(request, "billing/reseller_detail.html", {
            "r": r, "txns": r.transactions.select_related("created_by")[:50],
            "batches": VoucherBatch.objects.filter(reseller=r).select_related("plan")[:30],
            "plans": Plan.objects.filter(active=True),
            "sold": Sale.objects.filter(reseller=r).aggregate(t=Sum("amount"), n=Sum("quantity"))})

    def post(self, request, pk):
        from apps.hotspot.models import Plan
        r = get_object_or_404(Reseller, pk=pk)
        action = request.POST.get("action")
        try:
            if action == "topup":
                amt = Decimal(request.POST.get("amount") or "0")
                if amt == 0:
                    raise ValueError("Enter an amount")
                r.charge(amt, "topup" if amt > 0 else "adjust", reference=request.POST.get("reference", ""),
                         user=request.user, note=request.POST.get("note", ""))
                messages.success(request, f"Wallet is now {r.balance}.")
            elif action == "buy":
                plan = get_object_or_404(Plan, pk=request.POST.get("plan"))
                b = reseller_buy_batch(r, plan, int(request.POST.get("quantity") or 0), request.user)
                messages.success(request, f"{b.quantity} vouchers issued to {r.name}.")
                return redirect(f"/hotspot/batches/{b.pk}/")
        except (ValueError, InvalidOperation) as e:
            messages.error(request, str(e))
        audit(request, f"reseller-{action}", r)
        return redirect(f"/billing/resellers/{r.pk}/view/")


class PaymentsView(View):
    def get(self, request):
        return render(request, "billing/payments.html",
                      {"payments": Payment.objects.select_related("plan", "gateway", "voucher")[:200]})

    def post(self, request):
        p = get_object_or_404(Payment, pk=request.POST.get("payment"))
        if request.POST.get("action") == "mark_paid" and p.status != "paid":
            complete_payment(p)
            audit(request, "payment-mark-paid", p)
            messages.success(request, f"Payment {p.reference} marked paid, voucher issued.")
        return redirect("/billing/payments/")


class GatewayCrud(Crud):
    model = PaymentGateway
    slug = "gateways"
    title = "Payment gateways"
    icon = "bi-credit-card-2-front"
    fields = ["kind", "name", "enabled", "api_key", "api_secret", "webhook_secret", "merchant_id", "api_base",
              "public_base_url"]
    columns = ["name", "kind", "enabled"]
    help = ("Customers pay on the portal with mobile money and are online in seconds. "
            "Payment status is polled automatically, so callbacks are optional (useful when the box is behind NAT).")


@method_decorator(csrf_exempt, name="dispatch")
class WebhookView(View):
    def post(self, request, pk):
        gw = get_object_or_404(PaymentGateway, pk=pk, enabled=True)
        res = adapter_for(gw).verify_webhook(request)
        if not res:
            return JsonResponse({"ok": False}, status=400)
        ref, status = res
        p = Payment.objects.filter(reference=ref, gateway=gw).first()
        if p and status == "paid":
            complete_payment(p)
        return JsonResponse({"ok": True})


# ------------------------------------------------------------ reseller portal
def _me(request):
    return Reseller.objects.filter(user=request.user, active=True).first()


class MyDashboard(View):
    def get(self, request):
        from apps.hotspot.models import Plan, Voucher, VoucherBatch
        r = _me(request)
        if not r:
            return HttpResponseForbidden("No reseller account is linked to this login.")
        plans = [(p, r.cost_for(p.price)) for p in Plan.objects.filter(active=True)]
        return render(request, "billing/my.html", {
            "r": r, "plans": plans, "batches": VoucherBatch.objects.filter(reseller=r).select_related("plan")[:30],
            "txns": r.transactions.all()[:20],
            "used": Voucher.objects.filter(reseller=r).exclude(status="unused").count(),
            "unused": Voucher.objects.filter(reseller=r, status="unused").count()})

    def post(self, request):
        from apps.hotspot.models import Plan
        r = _me(request)
        if not r:
            return HttpResponseForbidden()
        plan = get_object_or_404(Plan, pk=request.POST.get("plan"), active=True)
        try:
            b = reseller_buy_batch(r, plan, int(request.POST.get("quantity") or 0), request.user)
            messages.success(request, f"{b.quantity} vouchers ready to print.")
            return redirect(f"/billing/my/batches/{b.pk}/")
        except ValueError as e:
            messages.error(request, str(e))
        return redirect("/billing/my/")


class MyBatch(View):
    def get(self, request, pk):
        from apps.hotspot.models import HotspotSettings, VoucherBatch
        from apps.hotspot.services.printing import render_pdf
        r = _me(request)
        b = get_object_or_404(VoucherBatch, pk=pk, reseller=r)
        vouchers = b.vouchers.select_related("plan").order_by("code")
        if request.GET.get("format") == "pdf":
            return HttpResponse(render_pdf(list(vouchers), ApplianceSettings.get().business_name),
                                content_type="application/pdf")
        return render(request, "billing/my_batch.html", {"b": b, "vouchers": vouchers, "hs": HotspotSettings.get(),
                                                         "s": ApplianceSettings.get()})


urlpatterns = [
    path("sales/", SalesView.as_view()),
    path("payments/", PaymentsView.as_view()),
    path("resellers/<uuid:pk>/view/", ResellerDetail.as_view()),
    path("webhook/<uuid:pk>/", WebhookView.as_view()),
    path("my/", MyDashboard.as_view()),
    path("my/batches/<uuid:pk>/", MyBatch.as_view()),
    *ResellerCrud.urls(), *GatewayCrud.urls(),
]
