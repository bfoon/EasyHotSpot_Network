"""/files/shop/… — the till for cashiers; the shelves, orders, counts, receipts and money for managers."""
import csv
import datetime
import io
import json
import re

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.business.models import BusinessSettings, Customer
from apps.business.rules import currency, dec, r2
from apps.core.models import ApplianceSettings, audit

from . import figures, stock, till
from .models import METHODS, Category, Count, Level, Order, Place, Product, Sale, Shift, ShopSettings, Supplier
from .stock import ShopError, num
from .who import _ids, can_manage, can_sell

TABS = [("", "Today", "bi-sun"), ("products", "Shelves", "bi-grid-3x3-gap"), ("orders", "Orders", "bi-truck"), ("count", "Count", "bi-clipboard-check"),
        ("sales", "Receipts", "bi-receipt"), ("tabs", "Who owes", "bi-person-lines-fill"), ("money", "Money", "bi-graph-up"), ("settings", "Settings", "bi-gear")]


def shop_name():
    return ShopSettings.get().name or BusinessSettings.get().name or ApplianceSettings.get().business_name


def _base(request):
    from apps.files.api import _public_base
    return _public_base(request)


def _cfg(request):
    s, b = ShopSettings.get(), BusinessSettings.get()
    return {"name": shop_name(), "cur": currency(), "footer": s.footer, "paper": s.paper, "methods": [{"m": k, "name": n} for k, n in METHODS if not s.methods or k in s.methods],
            "payTo": s.pay_to, "oversell": s.oversell, "maxCut": s.cashier_discount, "manager": can_manage(request.user), "me": request.user.get_username(),
            "vat": float(b.vat_rate) if b.vat_on else 0, "base": _base(request), "phone": b.phone, "address": b.address, "tin": b.tin}


# ---------------------------------------------------------------- pages
def _page(tpl, need=can_manage, **kw):
    @login_required
    def view(request, tab=""):
        if not need(request.user):
            if need is can_manage and can_sell(request.user):
                return redirect("/files/shop/till/")
            return render(request, "shop/no_access.html", status=403)
        if tab and tab not in {t[0] for t in TABS}:
            raise Http404
        return render(request, tpl, {"tab": tab, "tabs": [(k, n, i, f"/files/shop/{k}/" if k else "/files/shop/") for k, n, i in TABS], "boot": {"cfg": _cfg(request), "tab": tab}, "title": "Shop", **kw})
    return view


@login_required
def photo(request, pk):
    if not can_sell(request.user):
        raise Http404
    p = Product.objects.filter(pk=pk).only("photo").first()
    if p is None or not p.photo:
        raise Http404
    r = HttpResponse(bytes(p.photo), content_type="image/webp")
    r["Cache-Control"], r["X-Content-Type-Options"] = "private, max-age=31536000, immutable", "nosniff"
    return r


@login_required
def qr(request):
    """The code of a receipt's link, for the customer's phone."""
    import qrcode
    s = get_object_or_404(Sale, token=request.GET.get("t", "")[:24]) if can_sell(request.user) else None
    if s is None:
        raise Http404
    out = io.BytesIO()
    qrcode.make(f"{_base(request)}/f/shop/{s.token}/", box_size=5, border=1).save(out, format="PNG")
    return HttpResponse(out.getvalue(), content_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


# ---------------------------------------------------------------- JSON
def product_json(p, at=None, manager=False):
    d = {"id": str(p.pk), "name": p.name, "code": p.code, "kind": p.kind, "cat": str(p.category_id or ""), "unit": p.unit, "price": num(p.price), "icon": p.icon,
         "photo": f"/files/shop/photo/{p.pk}/?{p.photo_at}" if p.photo_at else "", "star": p.star, "vat": p.vat, "active": p.active, "at": at or {}}
    if manager:
        d.update(cost=float(p.cost), supplier=str(p.supplier_id or ""), plan=str(p.plan_id or ""), pack=num(p.pack), reorder=num(p.reorder), expires=p.expires.isoformat() if p.expires else "")
    return d


def sale_json(s, lines=True, manager=False):
    d = {"id": str(s.pk), "number": s.number, "at": s.at.isoformat(), "total": num(s.total), "discount": num(s.discount), "vat": num(s.vat), "vatRate": num(s.vat_rate), "pays": s.pays, "given": num(s.given),
         "user": s.user.get_username() if s.user else "", "customer": s.customer.name if s.customer else "", "place": s.place.name, "note": s.note, "flags": s.flags if manager else [],
         "url": f"/f/shop/{s.token}/", "of": s.of.number if s.of else "", "returns": [r.number for r in s.returns.all()]}
    if manager:
        d["profit"] = num(s.profit)
    if lines:
        d["lines"] = [{"id": x.pk, "name": x.name, "unit": x.unit, "qty": num(x.qty), "price": num(x.price), "disc": num(x.discount), "total": num(x.total), "kind": x.kind,
                       "codes": [c for c in x.codes if not c.startswith("line:")]} for x in s.lines.all()]
    return d


def shift_json(sh):
    return None if sh is None else {"id": str(sh.pk), "place": str(sh.place_id), "placeName": sh.place.name, "float": num(sh.float), "since": sh.created.isoformat()}


def order_json(o):
    return {"id": str(o.pk), "number": o.number, "supplier": str(o.supplier_id or ""), "supplierName": o.supplier.name if o.supplier else "", "phone": o.supplier.phone if o.supplier else "",
            "place": str(o.place_id), "status": o.status, "statusName": o.get_status_display(), "total": num(o.total), "at": o.created.isoformat(), "received": o.received.isoformat() if o.received else "",
            "lines": [{**x, "qty": num(dec(x["qty"])), "cost": float(x["cost"])} for x in o.lines], "note": o.note, "text": stock.order_text(o)}


def _products(q, manager=False):
    at = {}
    for r in Level.objects.values("product", "place", "qty"):
        at.setdefault(r["product"], {})[str(r["place"])] = num(r["qty"])
    return [product_json(p, at.get(p.pk), manager) for p in q.defer("photo")]


def _lists():
    return {"cats": [{"id": str(c.pk), "name": c.name, "color": c.color} for c in Category.objects.all()],
            "places": [{"id": str(p.pk), "name": p.name, "sells": p.sells} for p in Place.objects.all()] or [{"id": str(stock.main_place().pk), "name": "Shop", "sells": True}]}


# ---- for who sells
def g_till(request, d):
    from .models import SaleLine
    from django.db.models import Count as N
    since = timezone.now() - datetime.timedelta(days=30)
    hot = [str(x["product"]) for x in SaleLine.objects.filter(sale__at__gte=since, qty__gt=0, product__isnull=False).values("product").annotate(n=N("pk")).order_by("-n")[:24]]
    owes = till.owes()
    return {**_lists(), "products": _products(Product.objects.filter(active=True)), "hot": hot, "shift": shift_json(till.shift_of(request.user)), "cfg": _cfg(request),
            "customers": [{"id": str(c.pk), "name": c.name, "phone": c.phone, "owes": num(owes.get(c.pk))} for c in Customer.objects.all()[:2000]]}


def p_sell(request, d):
    s = till.sell(request.user, d)
    return {"sale": sale_json(s), "stock": {str(p): num(q) for p, q in Level.objects.filter(place=s.place, product__in=s.lines.values("product")).values_list("product", "qty")}}


def p_shift(request, d):
    what, u = d.get("do"), request.user
    if what == "open":
        sh = till.open_shift(u, d.get("cash"), d.get("place"))
        audit(request, "shop.drawer_open", None, cash=str(sh.float))
        return {"shift": shift_json(sh)}
    sh = till.shift_of(u)
    if sh is None:
        raise ShopError("Your drawer is not open.")
    if what == "cash":
        till.cash_move(sh, d.get("amount"), d.get("why"))
        audit(request, "shop.drawer_cash", None, amount=str(d.get("amount")), why=str(d.get("why"))[:80])
        return {"ok": True}
    if what == "close":
        # the count first, what the box expected after it: so people count, and do not copy
        sh = till.close_shift(sh, d.get("counted"), d.get("note"))
        audit(request, "shop.drawer_close", None, counted=str(sh.counted), expected=str(sh.expected))
        x = till.drawer(sh)
        names = dict(METHODS)
        return {"closed": {"id": str(sh.pk), "expected": num(sh.expected), "counted": num(sh.counted), "diff": num(sh.counted - sh.expected), "float": num(sh.float), "tabs": num(x["tabs"]), "moved": num(x["moved"]),
                           "by": [{"m": k, "name": names.get(k, k), "t": num(v)} for k, v in x["by"].items()], "n": sh.sales.filter(of=None).count(), "since": sh.created.isoformat()}}
    raise ShopError("What?")


def p_customer(request, d):
    name = str(d.get("name") or "").strip()[:160]
    if not name:
        raise ShopError("What is their name?")
    c = Customer.objects.create(name=name, phone=str(d.get("phone") or "").strip()[:40])
    return {"customer": {"id": str(c.pk), "name": c.name, "phone": c.phone, "owes": 0}}


def p_tab(request, d):
    c = get_object_or_404(Customer, pk=d.get("customer"))
    t = till.pay_tab(request.user, c, d.get("amount"), d.get("m") or "cash")
    audit(request, "shop.tab_paid", None, customer=c.name, amount=str(t.amount))
    return {"owes": num(till.owes(c).get(c.pk))}


def g_mine(request, d):
    """The last receipts of this drawer, to print one again."""
    sh = till.shift_of(request.user)
    q = Sale.objects.filter(shift=sh) if sh else Sale.objects.none()
    return {"sales": [sale_json(s) for s in q.select_related("user", "customer", "place", "of").prefetch_related("lines", "returns")[:30]]}


# ---- for who manages
def g_today(request, d):
    return figures.today_page(request.user)


def g_shelf(request, d):
    from apps.core.modules import is_enabled
    from apps.hotspot.models import Plan
    rows = {str(r["p"].pk): {k: r[k] for k in ("qty", "pace", "left", "coming", "due", "buy", "state")} for r in stock.shelf()}
    q = Product.objects.all() if d.get("all") else Product.objects.filter(active=True)
    return {**_lists(), "products": [{**p, **rows.get(p["id"], {"qty": 0, "state": "none", "due": False})} for p in _products(q, True)],
            "suppliers": [{"id": str(s.pk), "name": s.name, "phone": s.phone, "days": s.days} for s in Supplier.objects.all()],
            "plans": [{"id": str(p.pk), "name": p.name, "price": num(p.price)} for p in Plan.objects.filter(active=True)] if is_enabled("hotspot") else []}


def _photo(p, data):
    """A picture from the page (a data address) → a small square WebP."""
    import base64
    from PIL import Image, ImageOps
    if data == "":
        p.photo, p.photo_at = None, 0
        return
    if not str(data).startswith("data:image/") or len(data) > 3_000_000:
        raise ShopError("That picture is too large.")
    try:
        im = Image.open(io.BytesIO(base64.b64decode(data.split(",", 1)[1])))
        if im.width * im.height > 40_000_000:
            raise ValueError
        im = ImageOps.fit(ImageOps.exif_transpose(im).convert("RGB"), (320, 320))
    except Exception:                      # noqa: BLE001
        raise ShopError("That picture could not be read.") from None
    out = io.BytesIO()
    im.save(out, "WEBP", quality=80)
    p.photo, p.photo_at = out.getvalue(), int(timezone.now().timestamp())


def _named(model, v, **kw):
    """An id, or a new name typed into the box."""
    v = str(v or "").strip()
    if not v:
        return None
    if re.fullmatch(r"[0-9a-f-]{36}", v):
        return model.objects.filter(pk=v).first()
    return model.objects.filter(name__iexact=v).first() or model.objects.create(name=v[:60], **kw)


COLORS = ["#0f766e", "#e8590c", "#2f80ed", "#c026d3", "#ca8a04", "#dc2626", "#7c3aed", "#0891b2", "#65a30d", "#be185d"]


def _cat(v):
    return _named(Category, v, color=COLORS[Category.objects.count() % len(COLORS)])


def p_product(request, d):
    p = Product.objects.filter(pk=d["id"]).first() if d.get("id") else Product()
    if p is None:
        raise ShopError("That product is gone.")
    new = p._state.adding
    name, code = str(d.get("name") or "").strip()[:120], re.sub(r"\s", "", str(d.get("code") or ""))[:40]
    if not name:
        raise ShopError("What is it called?")
    if code:
        other = Product.objects.filter(code=code).exclude(pk=p.pk).first()
        if other:
            raise ShopError(f"{other.name} has this barcode already.")
    kind = d.get("kind") if d.get("kind") in dict(Product.KINDS) else "goods"
    if not new and kind != p.kind and p.levels.exclude(qty=0).exists():
        raise ShopError("It has stock: bring that to zero before you make it something else.")
    old = p.price
    p.name, p.code, p.kind = name, code, kind
    p.category, p.supplier = _cat(d.get("cat")), _named(Supplier, d.get("supplier"))
    p.plan_id = d.get("plan") or None if kind == "wifi" else None
    if kind == "wifi" and p.plan_id is None:
        raise ShopError("Which Wi-Fi plan?")
    p.unit = str(d.get("unit") or "piece").strip()[:12]
    p.price, p.pack, p.reorder = r2(d.get("price")), max(dec("0.001"), stock.q3(d.get("pack") or 1)), max(stock.ZERO, stock.q3(d.get("reorder")))
    if p.price < 0:
        raise ShopError("A price below zero?")
    if new or "cost" in d:
        p.cost = max(stock.ZERO, dec(d.get("cost"), stock.ZERO))
    try:
        p.expires = datetime.date.fromisoformat(d["expires"]) if d.get("expires") else None
    except ValueError:
        raise ShopError("That date is not a date.") from None
    p.vat, p.star, p.active, p.icon = d.get("vat") is not False, bool(d.get("star")), d.get("active") is not False, str(d.get("icon") or "")[:8]
    if "photo" in d:
        _photo(p, d["photo"])
    with transaction.atomic():
        p.save()
        if new and kind == "goods" and stock.q3(d.get("stock")) > 0:
            stock.move(p, stock.place(d.get("place")), "start", d["stock"], ref="first stock", by=request.user)
    audit(request, "shop.product", p, new=new, **({"price": f"{old} → {p.price}"} if not new and old != p.price else {}))
    return {"product": product_json(p, manager=True)}


def p_code(request, d):
    return {"code": stock.new_code()}


def g_story(request, d):
    p = get_object_or_404(Product, pk=d.get("id"))
    return {"moves": [{"at": m.at.isoformat(), "kind": m.get_kind_display(), "k": m.kind, "qty": num(m.qty), "after": num(m.after), "ref": m.ref, "place": m.place.name, "by": m.by.get_username() if m.by else ""}
                      for m in p.moves.select_related("place", "by")[:80]]}


def p_stock(request, d):
    p, u = get_object_or_404(Product, pk=d.get("p")), request.user
    if d.get("do") == "move":
        stock.transfer(p, stock.place(d.get("place")), stock.place(d.get("to")), d.get("qty"), u)
    else:
        stock.adjust(p, stock.place(d.get("place")), d.get("do"), d.get("qty"), str(d.get("why") or "")[:80], u)
    audit(request, "shop.stock", p, what=d.get("do"), qty=str(d.get("qty")), why=str(d.get("why") or "")[:80])
    return {"at": {str(x.place_id): num(x.qty) for x in p.levels.all()}}


def g_orders(request, d):
    return {"orders": [order_json(o) for o in Order.objects.select_related("supplier")[:80]]}


def p_order(request, d):
    if d.get("do") in ("receive", "cancel"):
        o = get_object_or_404(Order, pk=d.get("id"))
        if d["do"] == "receive":
            o = stock.receive(o, d, request.user)
        elif not Order.objects.filter(pk=o.pk, status="ordered").update(status="cancelled"):
            raise ShopError("It was received or cancelled already.")
        o.refresh_from_db()
        audit(request, f"shop.order_{d['do']}", None, number=o.number, total=str(o.total))
        return {"order": order_json(o)}
    o = stock.save_order(d, request.user)
    if d.get("do") == "in":                               # a delivery nobody ordered here first: straight onto the shelf
        try:
            o = stock.receive(o, d, request.user)
        except ShopError:
            o.delete()
            raise
    audit(request, "shop.order", None, number=o.number, total=str(o.total), status=o.status)
    return {"order": order_json(o)}


def _count_json(c, full=False):
    return {"id": str(c.pk), "place": c.place.name, "cat": str(c.category_id or ""), "catName": c.category.name if c.category else "", "at": c.created.isoformat(), "done": c.done.isoformat() if c.done else "",
            "n": len(c.seen), "result": c.result if c.done else {}, "seen": {k: {"qty": num(dec(v["qty"])), "by": v["by"]} for k, v in c.seen.items()} if full else {}}


def g_counts(request, d):
    c = Count.objects.filter(done=None).select_related("place", "category").first()
    return {"open": _count_json(c, True) if c else None, "old": [_count_json(x) for x in Count.objects.exclude(done=None).select_related("place", "category")[:20]]}


def p_count(request, d):
    u, what = request.user, d.get("do")
    if what == "start":
        if Count.objects.filter(done=None).exists():
            raise ShopError("A count is open already.")
        c = Count.objects.create(place=stock.place(d.get("place")), category=Category.objects.filter(pk=d.get("cat") or None).first(), user=u)
    else:
        c = get_object_or_404(Count, pk=d.get("id"))
        if what == "put":
            c = stock.count_put(c, get_object_or_404(Product, pk=d.get("p"), kind="goods"), d.get("qty"), u, bool(d.get("add")))
        elif what == "finish":
            c = stock.count_finish(c, u)
            audit(request, "shop.count", None, value=str(c.result.get("value")), wrong=len(c.result.get("rows", [])))
        elif what == "drop" and not c.done:
            c.delete()
            return {"open": None}
    return {"open": _count_json(c, True)}


def _dates(d, days=0):
    today = timezone.localdate()
    try:
        a, b = datetime.date.fromisoformat(d.get("from") or ""), datetime.date.fromisoformat(d.get("to") or "")
    except ValueError:
        return today - datetime.timedelta(days=days), today
    return min(a, b), min(max(a, b), min(a, b) + datetime.timedelta(days=366))


def g_sales(request, d):
    q = Sale.objects.select_related("user", "customer", "place", "of").prefetch_related("lines", "returns")
    t = str(d.get("q") or "").strip()
    if t:
        from django.db.models import Q
        q = q.filter(Q(number__icontains=t) | Q(customer__name__icontains=t) | Q(lines__name__icontains=t) | Q(user__username__iexact=t)).distinct()
    else:
        q = figures._in(q, *_dates(d))
    if d.get("flags"):
        q = q.exclude(flags=[])
    return {"sales": [sale_json(s, manager=True) for s in q[:200]],
            "shifts": [{"id": str(s.pk), "user": s.user.get_username(), "place": s.place.name, "since": s.created.isoformat(), "closed": s.closed.isoformat(), "expected": num(s.expected), "counted": num(s.counted),
                        "diff": num(s.counted - s.expected), "note": s.note} for s in Shift.objects.exclude(closed=None).select_related("user", "place")[:30]]}


def p_back(request, d):
    s = get_object_or_404(Sale, pk=d.get("id"))
    r = till.give_back(request.user, s, d)
    audit(request, "shop.return", None, of=s.number, number=r.number, total=str(r.total))
    return {"sale": sale_json(r, manager=True)}


def g_tabs(request, d):
    owes = till.owes()
    rows = []
    for c in Customer.objects.filter(pk__in=list(owes)):
        last = c.shop_payments.first()
        first = c.shop_sales.filter(later__gt=0).order_by("at").first()
        rows.append({"id": str(c.pk), "name": c.name, "phone": c.phone, "owes": num(owes[c.pk]), "since": first.at.isoformat() if first else "", "last": last.created.isoformat() if last else ""})
    return {"tabs": sorted(rows, key=lambda r: -r["owes"]), "total": num(sum(owes.values(), stock.ZERO))}


def g_money(request, d):
    a, b = _dates(d, 29)
    n = (b - a).days + 1
    before = figures.report(a - datetime.timedelta(days=n), a - datetime.timedelta(days=1))
    return {"from": a.isoformat(), "to": b.isoformat(), **figures.report(a, b), "before": {k: before[k] for k in ("total", "profit", "n")}}


def g_settings(request, d):
    from apps.files.access import is_admin, people
    s = ShopSettings.get()
    return {**_lists(), "s": {"name": s.name, "footer": s.footer, "paper": s.paper, "methods": s.methods or [m for m, _ in METHODS], "pay_to": s.pay_to, "oversell": s.oversell,
                              "cashier_discount": s.cashier_discount, "cover_days": s.cover_days, "evening": s.evening}, "allMethods": METHODS, "admin": is_admin(request.user),
            "people": [{"id": u.pk, "name": u.get_username(), "manager": u.pk in _ids(s.managers), "cashier": u.pk in _ids(s.cashiers)} for u in people(request.user) if not is_admin(u)],
            "suppliers": [{"id": str(x.pk), "name": x.name, "phone": x.phone, "days": x.days} for x in Supplier.objects.all()]}


def p_settings(request, d):
    from apps.files.access import is_admin
    s = ShopSettings.get()
    for k, n in (("name", 80), ("footer", 160), ("pay_to", 120)):
        if k in d:
            setattr(s, k, str(d[k] or "").strip()[:n])
    if "paper" in d:
        s.paper = 58 if str(d["paper"]) == "58" else 80
    if "methods" in d:
        s.methods = [m for m, _ in METHODS if m in d["methods"]] or ["cash"]
    for k in ("oversell", "evening"):
        if k in d:
            setattr(s, k, bool(d[k]))
    for k, lo, hi in (("cashier_discount", 0, 100), ("cover_days", 1, 90)):
        if k in d:
            setattr(s, k, max(lo, min(hi, int(dec(d[k])))))
    if "people" in d:
        if not is_admin(request.user):
            raise ShopError("Only an administrator chooses who works here.")
        s.managers = [int(x["id"]) for x in d["people"] if x.get("manager")][:100]
        s.cashiers = [int(x["id"]) for x in d["people"] if x.get("cashier")][:200]
    fields = [f.name for f in s._meta.fields if f.name not in ("id", "next_sale", "next_order", "next_code", "created")]
    s.save(update_fields=fields)                          # never the counters: somebody sells at this moment
    audit(request, "shop.settings", None)
    return g_settings(request, {})


def p_list(request, d):
    """Places, groups and suppliers: add, rename, take away."""
    model = {"place": Place, "cat": Category, "supplier": Supplier}.get(d.get("what"))
    if model is None:
        raise ShopError("What?")
    x = model.objects.filter(pk=d["id"]).first() if d.get("id") else model()
    if x is None:
        raise ShopError("That is gone already.")
    if d.get("drop"):
        if model is Place and (Place.objects.count() < 2 or x.levels.exclude(qty=0).exists() or Sale.objects.filter(place=x).exists() or Shift.objects.filter(place=x).exists() or Order.objects.filter(place=x).exists()):
            raise ShopError("This place has goods or receipts. It stays.")
        x.delete()
        return _lists()
    x.name = str(d.get("name") or "").strip()[:60]
    if not x.name:
        raise ShopError("What is it called?")
    if model is not Supplier and model.objects.filter(name__iexact=x.name).exclude(pk=x.pk).exists():
        raise ShopError(f"{x.name} is there already.")
    if model is Place:
        x.sells = d.get("sells") is not False
    if model is Category and re.fullmatch(r"#[0-9a-f]{6}", str(d.get("color") or "")):
        x.color = d["color"]
    if model is Supplier:
        x.phone, x.days = str(d.get("phone") or "")[:40], max(0, min(120, int(dec(d.get("days") or 3))))
    x.save()
    return {**_lists(), "id": str(x.pk)}


COLS = {"name": ("name", "product", "item", "description", "article"), "code": ("barcode", "code", "ean", "upc", "sku"), "price": ("price", "selling price", "sale price", "sell"),
        "cost": ("cost", "cost price", "buying price", "purchase price", "buy"), "stock": ("stock", "quantity", "qty", "on hand", "in stock"), "cat": ("category", "group", "department", "type"),
        "supplier": ("supplier", "vendor"), "reorder": ("reorder", "reorder at", "minimum", "min", "min stock", "low"), "unit": ("unit", "uom"), "pack": ("pack", "carton", "pack size"), "expires": ("expires", "expiry", "expiry date", "best before")}


def _table(f):
    if f.size > 8 * 1024 * 1024:
        raise ShopError("That file is too large (8 MB at most).")
    data = f.read()
    if f.name.lower().endswith((".xlsx", ".xlsm")):
        import openpyxl
        try:
            ws = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
            return [list(r) for r in ws.iter_rows(max_row=5001, max_col=40, values_only=True)]
        except Exception:                  # noqa: BLE001
            raise ShopError("That Excel file could not be read.") from None
    text = data.decode("utf-8-sig", "replace")
    try:
        kind = csv.Sniffer().sniff(text[:4000], ",;\t")
    except csv.Error:
        kind = csv.excel
    return [r for r in csv.reader(io.StringIO(text), kind)][:5001]


@login_required
@require_POST
def bring(request):
    """An Excel or CSV list: new products come in, known ones (same barcode, or same name) get the new price and cost."""
    if not can_manage(request.user):
        return JsonResponse({"error": "For managers of the shop."}, status=403)
    try:
        f = request.FILES.get("file")
        if f is None:
            raise ShopError("Choose a file.")
        rows = [r for r in _table(f) if any(v not in (None, "") for v in r)]
        head = [re.sub(r"[^a-z ]", "", str(v or "").lower().replace("_", " ")).strip() for v in (rows[0] if rows else [])]
        at = {k: next((i for i, h in enumerate(head) if h in names), None) for k, names in COLS.items()}
        if at["name"] is None or at["price"] is None:
            raise ShopError("The first row needs names for the columns, at least Name and Price.")
        new, known, skipped, where = 0, 0, [], stock.main_place()
        with transaction.atomic():
            for i, r in enumerate(rows[1:], 2):
                v = lambda k, r=r: r[at[k]] if at[k] is not None and at[k] < len(r) and r[at[k]] is not None else ""      # noqa: E731
                name, code = str(v("name")).strip()[:120], v("code")
                code = re.sub(r"\s", "", str(int(code)) if isinstance(code, float) and code == int(code) else str(code))[:40]
                if not name or dec(v("price"), None) is None:
                    skipped.append(i)
                    continue
                p = (Product.objects.filter(code=code).first() if code else None) or Product.objects.filter(name__iexact=name).first()
                fresh = p is None
                p = p or Product(name=name)
                p.code = code or p.code
                p.price = max(till.D0, r2(v("price")))
                if v("cost") != "":
                    p.cost = max(stock.ZERO, dec(v("cost"), stock.ZERO))
                if v("cat") != "":
                    p.category = _cat(str(v("cat")).strip()[:60] or None)
                if v("supplier") != "":
                    p.supplier = _named(Supplier, v("supplier"))
                if v("reorder") != "":
                    p.reorder = max(stock.ZERO, stock.q3(v("reorder")))
                if v("unit") != "":
                    p.unit = str(v("unit")).strip()[:12]
                if v("pack") != "" and stock.q3(v("pack")) > 0:
                    p.pack = stock.q3(v("pack"))
                e = v("expires")
                if e != "":
                    try:
                        p.expires = e.date() if isinstance(e, datetime.datetime) else e if isinstance(e, datetime.date) else datetime.date.fromisoformat(str(e)[:10])
                    except ValueError:
                        pass
                p.save()
                if fresh and stock.q3(v("stock")) > 0:
                    stock.move(p, where, "start", v("stock"), ref="from the list", by=request.user)
                new, known = new + fresh, known + (not fresh)
        audit(request, "shop.import", None, new=new, known=known)
        return JsonResponse({"new": new, "known": known, "skipped": skipped[:20], "skippedN": len(skipped)})
    except ShopError as e:
        return JsonResponse({"error": str(e)}, status=400)


@login_required
def export(request, what):
    if not can_manage(request.user):
        raise Http404
    from apps.business.services import _xlsx
    a, b = _dates(request.GET, 29)
    if what == "products":
        rows = [["Name", "Barcode", "Category", "Supplier", "Unit", "Price", "Cost", "Stock", "Reorder", "Pack", "Expires"]]
        for r in stock.shelf():
            p = r["p"]
            rows.append([p.name, p.code, p.category.name if p.category else "", p.supplier.name if p.supplier else "", p.unit, float(p.price), float(p.cost), num(r["qty"]), num(p.reorder), num(p.pack), p.expires])
        data = _xlsx("Products", rows, (6, 7))
    elif what == "sales":
        rows = [["Number", "Date", "Time", "Cashier", "Customer", "Product", "Quantity", "Price", "Discount", "Paid", "Cost", "Paid by"]]
        for s in figures._in(Sale.objects.all(), a, b).select_related("user", "customer").prefetch_related("lines").order_by("at"):
            t = timezone.localtime(s.at)
            for x in s.lines.all():
                rows.append([s.number, t.date(), t.strftime("%H:%M"), s.user.get_username() if s.user else "", s.customer.name if s.customer else "", x.name, num(x.qty), float(x.price), float(x.discount), float(x.total),
                             float(x.cost), ", ".join(p["m"] for p in s.pays)])
        data = _xlsx("Sales", rows, (8, 9, 10, 11))
    elif what == "example":
        data = _xlsx("Products", [["Name", "Barcode", "Category", "Price", "Cost", "Stock", "Reorder", "Unit", "Supplier"], ["Rice 50 kg", "", "Food", 1750, 1580, 12, 4, "bag", "Banjul Trading"], ["Milk tin", "6001234567892", "Food", 45, 36, 96, 24, "tin", "Banjul Trading"]], (4, 5))
    else:
        raise Http404
    for_name = {"products": "Shop products", "sales": f"Shop sales {a} to {b}", "example": "Shop list example"}[what]
    r = HttpResponse(data, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    r["Content-Disposition"] = f'attachment; filename="{for_name}.xlsx"'
    return r


SELL = {("GET", "till"): g_till, ("GET", "mine"): g_mine, ("POST", "sell"): p_sell, ("POST", "shift"): p_shift, ("POST", "customer"): p_customer, ("POST", "tab"): p_tab}
MANAGE = {("GET", "today"): g_today, ("GET", "shelf"): g_shelf, ("GET", "story"): g_story, ("GET", "orders"): g_orders, ("GET", "counts"): g_counts, ("GET", "sales"): g_sales, ("GET", "tabs"): g_tabs,
          ("GET", "money"): g_money, ("GET", "settings"): g_settings, ("POST", "product"): p_product, ("POST", "code"): p_code, ("POST", "stock"): p_stock, ("POST", "order"): p_order,
          ("POST", "count"): p_count, ("POST", "back"): p_back, ("POST", "settings"): p_settings, ("POST", "list"): p_list}


def api(request, what):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Sign in again.", "signin": True}, status=401)
    key = (request.method, what)
    f = SELL.get(key) or MANAGE.get(key)
    if f is None:
        return JsonResponse({"error": "What?"}, status=404)
    if not (can_sell(request.user) if key in SELL else can_manage(request.user)):
        return JsonResponse({"error": "You do not work in the shop. Ask an administrator." if key in SELL else "For managers of the shop."}, status=403)
    try:
        d = json.loads(request.body or b"{}") if request.method == "POST" else request.GET.dict()
        if not isinstance(d, dict):
            raise ValueError
    except ValueError:
        return JsonResponse({"error": "Not understood."}, status=400)
    from django.core.exceptions import ValidationError
    try:
        return JsonResponse(f(request, d), headers={"Cache-Control": "no-store"})
    except ShopError as e:
        return JsonResponse({"error": str(e)}, status=400)
    except Http404:
        return JsonResponse({"error": "That is gone."}, status=404)
    except (ValidationError, TypeError, KeyError, AttributeError):
        # an id that is none, a list where a word should be: the page's fault, not the person's
        import logging
        logging.getLogger("ehs.shop").warning("shop %s", what, exc_info=True)
        return JsonResponse({"error": "Not understood."}, status=400)


urlpatterns = [
    path("", _page("shop/app.html")),
    path("till/", _page("shop/till.html", can_sell)),
    path("screen/", _page("shop/screen.html", can_sell)),
    path("photo/<uuid:pk>/", photo),
    path("api/<slug:what>/", api),
    path("qr.png", qr),
    path("bring/", bring),
    path("out/<slug:what>.xlsx", export),
    path("<slug:tab>/", _page("shop/app.html")),
]
