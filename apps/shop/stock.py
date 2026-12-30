"""The shelves: every change goes through move(). Orders, counts, moving between places, and what to buy next."""
import datetime
import math
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.business.rules import dec, r2

from .models import Count, Level, Move, Order, Place, Product, SaleLine, ShopSettings, Supplier

ZERO = Decimal("0")


class ShopError(ValueError):
    """Said to the person at the till as it is."""


def q3(v):
    return dec(v, ZERO).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def num(v):
    """A number for JSON: 2 and not 2.000."""
    f = float(v or 0)
    return int(f) if f == int(f) else f


def main_place():
    return Place.objects.filter(sells=True).first() or Place.objects.create(name="Shop")


def place(pk):
    if not pk:
        return main_place()
    p = Place.objects.filter(pk=pk).first()
    if p is None:
        raise ShopError("That place is gone.")
    return p


def number(field, prefix):
    with transaction.atomic():
        s = ShopSettings.objects.select_for_update().get(pk=ShopSettings.get().pk)
        n = getattr(s, field)
        ShopSettings.objects.filter(pk=s.pk).update(**{field: n + 1})
    return f"{prefix}{n:05d}"


def new_code():
    """An EAN-13 of the shop's own (20…): for what has no barcode, printed on a label."""
    while True:
        body = f"20{int(number('next_code', '')):010d}"
        c = body + str(-sum(int(x) * (3 if i % 2 else 1) for i, x in enumerate(body)) % 10)
        if not Product.objects.filter(code=c).exists():
            return c


def move(product, where, kind, qty, *, ref="", by=None, cost=None):
    """One change of the stock, inside the caller's transaction. → what is there after it"""
    qty = q3(qty)
    lv, _ = Level.objects.select_for_update().get_or_create(product=product, place=where)
    lv.qty = lv.qty + qty
    lv.save(update_fields=["qty"])
    Move.objects.create(product=product, place=where, kind=kind, qty=qty, after=lv.qty, ref=str(ref)[:80], by=by, cost=product.cost if cost is None else cost)
    return lv.qty


def on_hand(product):
    return product.levels.aggregate(s=Sum("qty"))["s"] or ZERO


# ---------------------------------------------------------------- by hand
def adjust(product, where, kind, qty, why="", by=None):
    if product.kind != "goods":
        raise ShopError("This has no stock.")
    if kind not in ("loss", "use", "start"):
        raise ShopError("What happened to it?")
    qty = q3(qty)
    if qty <= 0:
        raise ShopError("How many?")
    with transaction.atomic():
        return move(product, where, kind, qty if kind == "start" else -qty, ref=why, by=by)


def transfer(product, a, b, qty, by=None):
    qty = q3(qty)
    if qty <= 0 or a == b:
        raise ShopError("How many, and to which other place?")
    with transaction.atomic():
        lv = Level.objects.select_for_update().filter(product=product, place=a).first()
        if lv is None or lv.qty < qty:
            raise ShopError(f"{a.name} has only {num(lv.qty if lv else 0)}.")
        move(product, a, "move", -qty, ref=f"to {b.name}", by=by)
        move(product, b, "move", qty, ref=f"from {a.name}", by=by)


# ---------------------------------------------------------------- orders and deliveries
def _lines(rows):
    out = []
    for r in (rows or [])[:400]:
        p = Product.objects.filter(pk=r.get("p"), kind="goods").first()
        qty, cost = q3(r.get("qty")), dec(r.get("cost"), ZERO)
        if p is None or qty <= 0:
            continue
        if cost < 0:
            raise ShopError(f"{p.name}: a cost below zero?")
        exp = str(r.get("expires") or "")[:10]
        try:
            exp = datetime.date.fromisoformat(exp).isoformat() if exp else ""
        except ValueError:
            exp = ""
        out.append({"p": str(p.pk), "name": p.name, "unit": p.unit, "qty": str(qty), "cost": str(cost.quantize(Decimal("0.0001"))), "expires": exp})
    if not out:
        raise ShopError("Put at least one product on it.")
    return out


def save_order(d, by=None):
    o = Order.objects.filter(pk=d["id"]).first() if d.get("id") else None
    if o and o.status != "ordered":
        raise ShopError("It was received or cancelled already.")
    o = o or Order(number=number("next_order", "PO-"), user=by)
    o.supplier = Supplier.objects.filter(pk=d.get("supplier") or None).first()
    o.place, o.lines, o.note = place(d.get("place")), _lines(d.get("lines")), str(d.get("note") or "")[:200]
    o.total = r2(sum(dec(x["qty"]) * dec(x["cost"]) for x in o.lines))
    o.save()
    return o


def receive(o, d=None, by=None):
    """The goods came. What really came may differ from what was ordered: then the lines are written over first."""
    with transaction.atomic():
        o = Order.objects.select_for_update().get(pk=o.pk)
        if o.status != "ordered":
            raise ShopError("It was received or cancelled already.")
        if d and d.get("lines") is not None:
            o.lines = _lines(d["lines"])
            o.total = r2(sum(dec(x["qty"]) * dec(x["cost"]) for x in o.lines))
        for x in o.lines:
            p = Product.objects.select_for_update().filter(pk=x["p"]).first()
            if p is None:
                continue
            qty, cost, have = dec(x["qty"]), dec(x["cost"]), max(ZERO, on_hand(p))
            if cost > 0:                                 # free goods do not make the others cheaper to replace
                p.cost = ((have * p.cost + qty * cost) / (have + qty)).quantize(Decimal("0.0001")) if p.cost > 0 else cost
            if x.get("expires"):
                e = datetime.date.fromisoformat(x["expires"])
                p.expires = min(p.expires, e) if p.expires and have > 0 else e
            p.save(update_fields=["cost", "expires", "updated"])
            move(p, o.place, "in", qty, ref=o.number, by=by, cost=cost)
        o.status, o.received = "received", timezone.now()
        o.save()
        if d and d.get("expense") and o.total > 0:
            from apps.business import services as biz
            biz.add_expense({"amount": o.total, "category": "Stock for the shop", "payee": o.supplier.name if o.supplier else "", "reference": o.number,
                             "method": d.get("method") or "cash", "description": f"{len(o.lines)} products"}, None, by)
    return o


# ---------------------------------------------------------------- counting
def count_put(c, product, qty, by=None, add=False):
    """What somebody sees. add: another pile of the same thing."""
    with transaction.atomic():
        c = Count.objects.select_for_update().get(pk=c.pk)
        if c.done:
            raise ShopError("This count is finished.")
        old = c.seen.get(str(product.pk))
        qty = q3(qty) + (dec(old["qty"]) if add and old else ZERO)
        if qty < 0:
            raise ShopError("Below zero?")
        lv = Level.objects.filter(product=product, place=c.place).first()
        # what the box thought at this moment: sales between the count and the end do not spoil it
        c.seen[str(product.pk)] = {"qty": str(qty), "was": str(lv.qty if lv else ZERO), "by": by.get_username() if by else "", "at": timezone.now().isoformat()}
        c.save(update_fields=["seen", "updated"])
    return c


def count_finish(c, by=None):
    with transaction.atomic():
        c = Count.objects.select_for_update().get(pk=c.pk)
        if c.done:
            raise ShopError("This count is finished.")
        rows, right = [], 0
        for p in Product.objects.filter(pk__in=list(c.seen)):
            s = c.seen[str(p.pk)]
            diff = dec(s["qty"]) - dec(s["was"])
            if diff:
                move(p, c.place, "count", diff, ref="stock count", by=by)
                rows.append({"name": p.name, "was": num(dec(s["was"])), "qty": num(dec(s["qty"])), "diff": num(diff), "value": num(r2(diff * p.cost))})
            else:
                right += 1
        rows.sort(key=lambda r: r["value"])
        c.done = timezone.now()
        c.result = {"rows": rows, "right": right, "value": num(sum((dec(str(r["value"])) for r in rows), ZERO))}
        c.save()
    return c


# ---------------------------------------------------------------- what to buy
def pace(days=28):
    """{product: sold a day}, over the days it could have been sold (a new product is not slow, it is new)."""
    now = timezone.now()
    since = now - datetime.timedelta(days=days)
    rows = SaleLine.objects.filter(sale__at__gte=since, product__isnull=False, kind="goods").values("product").annotate(q=Sum("qty"))
    born = dict(Product.objects.filter(pk__in=[r["product"] for r in rows]).values_list("pk", "created"))
    return {r["product"]: float(max(ZERO, r["q"] or ZERO)) / max(3.0, min(days, (now - born[r["product"]]).total_seconds() / 86400)) for r in rows}


def shelf():
    """Every product with stock: how much, for how many days, and how much to order."""
    s, speed = ShopSettings.get(), pace()
    have, coming = {}, {}
    for r in Level.objects.values("product", "place", "qty"):
        have.setdefault(r["product"], {})[str(r["place"])] = r["qty"]
    for o in Order.objects.filter(status="ordered"):
        for x in o.lines:
            coming[x["p"]] = coming.get(x["p"], ZERO) + dec(x["qty"])
    out = []
    for p in Product.objects.filter(active=True, kind="goods").select_related("category", "supplier").defer("photo"):
        at = have.get(p.pk, {})
        n, v, way = float(sum(at.values(), ZERO)), speed.get(p.pk, 0.0), float(coming.get(str(p.pk), ZERO))
        lead = p.supplier.days if p.supplier else 3
        left = max(0.0, n) / v if v else None
        # an order is due when it would run out before the delivery (and a day), or the person's own mark is reached
        due = n + way <= max(float(p.reorder), v * (lead + 1)) if (v or p.reorder) else n <= 0 and way <= 0
        want = max(float(p.reorder) * 2 if not v else 0, v * (lead + s.cover_days)) - max(0.0, n) - way if due else 0
        pack = float(p.pack) or 1
        out.append({"p": p, "qty": n, "at": {k: num(x) for k, x in at.items()}, "pace": round(v, 2), "left": None if left is None else round(left, 1), "coming": num(way),
                    "due": bool(due), "buy": num(max(pack, math.ceil(want / pack - 1e-9) * pack)) if due else 0,
                    "state": "out" if n <= 0 else "low" if due or (p.reorder and n <= float(p.reorder)) else "ok"})
    return out


def order_text(o):
    """The order in words, for WhatsApp."""
    from apps.core.models import ApplianceSettings
    name = ShopSettings.get().name or ApplianceSettings.get().business_name
    return "\n".join([f"Order {o.number} from {name}", "", *[f"{num(dec(x['qty']))} {x['unit']}  {x['name']}" for x in o.lines], *(["", o.note] if o.note else [])])


__all__ = ["ShopError", "move", "adjust", "transfer", "save_order", "receive", "count_put", "count_finish", "shelf", "pace", "order_text", "num", "q3", "place", "main_place",
           "new_code", "number", "on_hand", "Move"]
