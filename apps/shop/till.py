"""The till: a drawer in somebody's hands, sales, returns, and what people still owe.

The till page keeps selling when the network is away and sends what it sold later. So a sale carries its own id (sent twice,
sold once), and what cannot be checked any more, a price that changed or stock that is not there, is not refused: the
customer has left with the goods. It is written on the sale for the owner to look at."""
import datetime
import uuid
from decimal import Decimal

from django.contrib.auth import authenticate
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.business.models import BusinessSettings, Customer
from apps.business.rules import dec, r2

from .models import METHODS, Level, Product, Sale, SaleLine, Shift, ShopSettings, TabPayment
from .stock import ZERO, ShopError, main_place, move, num, number, place, q3
from .who import can_manage

D0 = Decimal("0.00")
LATE = datetime.timedelta(days=7)


# ---------------------------------------------------------------- the drawer
def shift_of(user):
    return Shift.objects.filter(user=user, closed=None).select_related("place").first()


def open_shift(user, cash, where=None):
    if shift_of(user):
        raise ShopError("Your drawer is open already.")
    amount = r2(cash)
    if amount < 0:
        raise ShopError("How much is in the drawer?")
    w = place(where) if where else main_place()
    if not w.sells:
        raise ShopError(f"{w.name} has no till.")
    return Shift.objects.create(user=user, place=w, float=amount)


def drawer(sh):
    """What the drawer should hold, and how it came there."""
    by = {}
    for pays in sh.sales.values_list("pays", flat=True):
        for p in pays:
            by[p["m"]] = by.get(p["m"], D0) + dec(p["amount"])
    tabs = sh.tabs.filter(method="cash").aggregate(s=Sum("amount"))["s"] or D0
    moved = sum((dec(x["amount"]) for x in sh.cash), D0)
    return {"by": by, "tabs": tabs, "moved": moved, "expected": r2(sh.float + by.get("cash", D0) + tabs + moved)}


def cash_move(sh, amount, why):
    amount, why = r2(amount), str(why or "").strip()[:80]
    if not amount or not why:
        raise ShopError("How much, and what for?")
    with transaction.atomic():
        sh = Shift.objects.select_for_update().get(pk=sh.pk)
        if amount < 0 and drawer(sh)["expected"] + amount < 0:
            raise ShopError("There is not so much in the drawer.")
        sh.cash = [*sh.cash, {"amount": str(amount), "why": why, "at": timezone.now().isoformat()}]
        sh.save(update_fields=["cash", "updated"])
    return sh


def close_shift(sh, counted, note=""):
    with transaction.atomic():
        sh = Shift.objects.select_for_update().get(pk=sh.pk)
        if sh.closed:
            raise ShopError("It is closed already.")
        sh.expected, sh.counted, sh.closed, sh.note = drawer(sh)["expected"], r2(counted), timezone.now(), str(note or "")[:200]
        sh.save()
    return sh


# ---------------------------------------------------------------- selling
def _manager(d):
    """A manager types their name and password at somebody's till, for one thing only."""
    a = d.get("approve") or {}
    name = str(a.get("user") or "")[:150]
    if not name:
        return None
    k = f"shop:approve:{name.lower()}"
    if (cache.get(k) or 0) >= 5:
        raise ShopError("Too many wrong passwords. Wait ten minutes.")
    u = authenticate(username=name, password=str(a.get("password") or ""))
    if u is None or not can_manage(u):
        cache.set(k, (cache.get(k) or 0) + 1, 600)
        raise ShopError("That is not a manager's name and password.")
    cache.delete(k)
    return u


def _when(d, now):
    """A sale made while the network was away keeps its own time."""
    if not d.get("offline"):
        return now
    try:
        t = datetime.datetime.fromisoformat(str(d.get("at")).replace("Z", "+00:00"))
    except ValueError:
        return now
    return t if t.tzinfo and now - LATE < t <= now else now


def sell(user, d):
    uid = str(d.get("uid") or "")[:40]
    if len(uid) < 8:
        raise ShopError("This sale has no number of its own.")
    old = Sale.objects.filter(uid=uid).first()
    if old:
        return old
    try:
        with transaction.atomic():
            return _sell(user, d, uid)
    except IntegrityError:                                 # the same sale, sent twice at once
        old = Sale.objects.filter(uid=uid).first()
        if old is None:
            raise
        return old


def _sell(user, d, uid):
    s, now, off, flags = ShopSettings.get(), timezone.now(), bool(d.get("offline")), []
    sh = shift_of(user)
    if off and d.get("shift") and (sh is None or str(sh.pk) != d["shift"]):
        sh = Shift.objects.filter(pk=d["shift"], user=user).select_related("place").first() or sh
        if sh and sh.closed:
            flags.append("sold offline, and sent after the drawer was closed")
    if sh is None:
        raise ShopError("Open your drawer first.")
    rows, gross, manager = [], D0, can_manage(user)
    if not isinstance(d.get("lines"), list) or not 0 < len(d["lines"]) <= 300:
        raise ShopError("Nothing is in the basket.")
    if not manager and d.get("approve"):
        manager = bool(_manager(d))
    for x in d["lines"]:
        p = Product.objects.filter(pk=x.get("p")).defer("photo").first()
        if p is None or (not p.active and not off):
            raise ShopError("One of these products is not sold any more. Take it out of the basket.")
        qty = q3(x.get("qty"))
        if qty <= 0 or (p.kind == "wifi" and qty != int(qty)):
            raise ShopError(f"{p.name}: how many?")
        price = r2(x["price"]) if x.get("price") not in (None, "") else p.price
        if price != p.price:
            if price < 0:
                raise ShopError(f"{p.name}: a price below zero?")
            if off:
                flags.append(f"{p.name} sold for {price}, its price is {p.price}")
            elif not manager:
                raise ShopError(f"The price of {p.name} is {p.price} now. Take it out and scan it again, or ask a manager.")
        line = r2(price * qty)
        rows.append({"p": p, "qty": qty, "price": price, "gross": line, "cut": min(line, max(D0, r2(x.get("disc"))))})
        gross += line
    cut = sum((r["cut"] for r in rows), D0)
    more = min(gross - cut, max(D0, r2(d.get("disc"))))
    if (cut + more) > r2(gross * s.cashier_discount / 100) and not manager:
        if not off:
            raise ShopError(f"More than {s.cashier_discount} % off needs a manager.")
        flags.append(f"{cut + more} off without a manager")
    # the discount on the whole basket, spread over its lines; the last butut goes on the largest line
    left = more
    for r in rows:
        part = r2(more * (r["gross"] - r["cut"]) / (gross - cut)) if gross > cut else D0
        r["total"], left = r["gross"] - r["cut"] - part, left - part
    max(rows, key=lambda r: r["total"])["total"] -= left
    total = sum((r["total"] for r in rows), D0)
    pays, cust = _pays(d, total, s, off), Customer.objects.filter(pk=d.get("customer") or None).first()
    if any(p["m"] == "later" for p in pays) and cust is None:
        raise ShopError("Who pays later? Choose the customer.")
    b = BusinessSettings.get()
    rate = b.vat_rate if b.vat_on else D0
    vat = sum((r2(r["total"] * rate / (100 + rate)) for r in rows if r["p"].vat), D0) if rate else D0
    sale = Sale.objects.create(uid=uid, number=number("next_sale", "S-"), shift=sh, place=sh.place, user=user, customer=cust, at=_when(d, now), discount=cut + more, vat=vat,
                               vat_rate=rate, total=total, pays=pays, later=sum((dec(x["amount"]) for x in pays if x["m"] == "later"), D0), given=max(D0, r2(d.get("given"))), note=str(d.get("note") or "")[:200])
    profit = D0
    for r in rows:
        p, codes = r["p"], []
        if p.kind == "goods":
            lv = Level.objects.select_for_update().filter(product=p, place=sh.place).first()
            have = lv.qty if lv else ZERO
            if have < r["qty"]:
                if not s.oversell and not off:
                    raise ShopError(f"{p.name}: only {num(max(ZERO, have))} left in {sh.place.name}.")
                flags.append(f"{p.name}: {num(r['qty'])} sold, the box counted {num(have)}")
            move(p, sh.place, "sale", -r["qty"], ref=sale.number, by=user)
        elif p.kind == "wifi":
            codes = _wifi(p, int(r["qty"]), r["total"], user, sale)
        cost = r2(p.cost * r["qty"]) if p.kind == "goods" else D0
        SaleLine.objects.create(sale=sale, product=p, kind=p.kind, name=p.name, unit=p.unit, qty=r["qty"], price=r["price"], discount=r["gross"] - r["total"], total=r["total"],
                                cost=cost, codes=codes)
        profit += r["total"] - cost
    sale.profit, sale.flags = profit - vat, flags[:20]
    sale.save(update_fields=["profit", "flags"])
    return sale


def _pays(d, total, s, off):
    known, out = {k for k, _ in METHODS}, []
    for x in (d.get("pays") or [])[:8]:
        a = r2(x.get("amount"))
        if x.get("m") not in known or (s.methods and x["m"] not in s.methods and not off):
            raise ShopError("This way to pay is not used here.")
        if a <= 0:
            continue
        out.append({"m": x["m"], "amount": str(a), "ref": str(x.get("ref") or "")[:60]})
    if sum((dec(x["amount"]) for x in out), D0) != total:
        raise ShopError(f"The payments do not add up to {total}.")
    return out


def _wifi(p, n, total, user, sale):
    """Codes for the hotspot. They count as Wi-Fi sales, and the shop's own figures leave them out."""
    from apps.billing.services.sales import record_cash_batch
    from apps.core.modules import is_enabled
    from apps.hotspot.services.vouchers import create_batch
    if p.plan is None or not is_enabled("hotspot"):
        raise ShopError(f"{p.name}: its Wi-Fi plan is gone.")
    if n > 50:
        raise ShopError("At most 50 Wi-Fi codes on one receipt.")
    b = create_batch(plan=p.plan, quantity=n, user=user, name=f"Shop {sale.number}", price_each=r2(total / n))
    record_cash_batch(b, user)
    return list(b.vouchers.values_list("code", flat=True))


# ---------------------------------------------------------------- it comes back
def taken_back(sale):
    out = {}
    for ln in SaleLine.objects.filter(sale__of=sale):
        out[str(ln.product_id)] = out.get(str(ln.product_id), ZERO) - ln.qty
    return out


def give_back(user, sale, d):
    """{lines: [{line, qty, shelf}], m}: only managers, never more than was sold, at the price that was paid."""
    if sale.of_id:
        raise ShopError("This is a return already.")
    m = d.get("m") if d.get("m") in {k for k, _ in METHODS} else "cash"
    if m == "later" and sale.customer is None:
        raise ShopError("There is no customer to take it off from.")
    with transaction.atomic():
        sale = Sale.objects.select_for_update().get(pk=sale.pk)
        sh = shift_of(user)
        if sh is None and m == "cash":
            raise ShopError("Open your drawer first: the money comes out of it.")
        before, rows, total = {}, [], D0
        for r in sale.returns.prefetch_related("lines"):
            for ln in r.lines.all():
                for c in ln.codes:                        # a return line remembers which line it takes back
                    before[c] = before.get(c, ZERO) - ln.qty
        for x in d.get("lines") or []:
            ln = sale.lines.filter(pk=x.get("line")).select_related("product").first()
            qty = q3(x.get("qty"))
            if ln is None or qty <= 0:
                continue
            if ln.kind == "wifi":
                raise ShopError("Wi-Fi codes are taken back on the Vouchers page.")
            gone = before.get(f"line:{ln.pk}", ZERO)
            if qty > ln.qty - gone:
                raise ShopError(f"{ln.name}: only {num(ln.qty - gone)} can come back.")
            done = r2(ln.total * gone / ln.qty)            # the last piece takes what rounding left
            money = r2(ln.total * (gone + qty) / ln.qty) - done
            rows.append((ln, qty, money, bool(x.get("shelf"))))
            total += money
        if not rows:
            raise ShopError("What comes back?")
        if m == "cash" and drawer(sh)["expected"] < total:
            raise ShopError("There is not so much in the drawer.")
        vat = sum((r2(mo * sale.vat_rate / (100 + sale.vat_rate)) for ln, _q, mo, _s in rows if ln.product and ln.product.vat), D0) if sale.vat_rate else D0
        back = Sale.objects.create(uid=str(uuid.uuid4()), number=number("next_sale", "R-"), of=sale, shift=sh, place=sale.place, user=user, customer=sale.customer, at=timezone.now(),
                                   vat=-vat, vat_rate=sale.vat_rate, total=-total, later=-total if m == "later" else D0, pays=[{"m": m, "amount": str(-total), "ref": sale.number}], note=str(d.get("note") or "")[:200])
        profit = D0
        for ln, qty, money, shelf in rows:
            cost = r2(ln.cost * qty / ln.qty) if shelf else D0   # broken goods stay a cost
            SaleLine.objects.create(sale=back, product=ln.product, kind=ln.kind, name=ln.name, unit=ln.unit, qty=-qty, price=ln.price, total=-money, cost=-cost, codes=[f"line:{ln.pk}"])
            if shelf and ln.product and ln.kind == "goods":
                move(ln.product, sale.place, "return", qty, ref=back.number, by=user)
            profit -= money - cost
        Sale.objects.filter(pk=back.pk).update(profit=profit + vat)
        back.refresh_from_db()
    return back


# ---------------------------------------------------------------- pay later
def owes(customer=None):
    """{customer: what they still owe the shop}"""
    out = {}
    q = Sale.objects.filter(customer__isnull=False)
    t = TabPayment.objects.all()
    if customer:
        q, t = q.filter(customer=customer), t.filter(customer=customer)
    for r in q.order_by().values("customer").annotate(s=Sum("later")):
        out[r["customer"]] = r["s"] or D0
    for r in t.order_by().values("customer").annotate(s=Sum("amount")):
        out[r["customer"]] = out.get(r["customer"], D0) - r["s"]
    return {k: v for k, v in out.items() if v}


def pay_tab(user, customer, amount, method="cash"):
    amount = r2(amount)
    if method not in dict(METHODS[:-1]):
        raise ShopError("How was it paid?")
    with transaction.atomic():
        Customer.objects.select_for_update().get(pk=customer.pk)
        debt = owes(customer).get(customer.pk, D0)
        if amount <= 0 or amount > debt:
            raise ShopError(f"{customer.name} owes {debt}.")
        sh = shift_of(user)
        if sh is None and method == "cash":
            raise ShopError("Open your drawer first: the money goes into it.")
        return TabPayment.objects.create(customer=customer, shift=sh, amount=amount, method=method, user=user)
