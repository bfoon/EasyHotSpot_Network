"""/f/shop/<token>/ — a receipt for the customer who has its link or its code: what was bought, nothing about anybody else."""
from django.http import Http404
from django.shortcuts import render
from django.urls import path
from django.views.decorators.clickjacking import xframe_options_deny

from apps.business.models import BusinessSettings
from apps.business.rules import currency

from .models import METHODS, Sale, ShopSettings


@xframe_options_deny
def receipt(request, token):
    from .views import shop_name
    s = Sale.objects.filter(token=token).select_related("customer", "of").prefetch_related("lines", "returns").first()
    if s is None:
        raise Http404
    names, b = dict(METHODS), BusinessSettings.get()
    r = render(request, "shop/receipt.html", {"s": s, "lines": [(x, [c for c in x.codes if not c.startswith("line:")]) for x in s.lines.all()], "shop": shop_name(), "b": b, "cur": currency(),
                                              "pays": [(names.get(p["m"], p["m"]), p["amount"]) for p in s.pays], "footer": ShopSettings.get().footer})
    r["X-Robots-Tag"], r["Referrer-Policy"], r["Cache-Control"] = "noindex, nofollow", "no-referrer", "private, no-store"
    return r


urlpatterns = [path("<str:token>/", receipt)]
