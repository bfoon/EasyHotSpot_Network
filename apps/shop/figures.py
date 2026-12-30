"""What the shop made, and what its owner should know. Sums in the database; words from rules, not from an AI."""
import datetime
from decimal import Decimal

from django.db.models import Count as N
from django.db.models import Sum
from django.db.models.functions import ExtractHour, ExtractIsoWeekDay, TruncDate
from django.utils import timezone

from apps.business.rules import dec, r2

from .models import METHODS, Product, Sale, SaleLine, Shift, TabPayment
from .stock import ZERO, num, shelf

D0 = Decimal("0.00")


def _range(a, b):
    tz = timezone.get_current_timezone()
    return (datetime.datetime.combine(a, datetime.time.min, tz), datetime.datetime.combine(b + datetime.timedelta(days=1), datetime.time.min, tz))


def _in(q, a, b, field="at"):
    x, y = _range(a, b)
    return q.filter(**{f"{field}__gte": x, f"{field}__lt": y})


def money_in(a, b):
    """For Business: what came in, without Wi-Fi vouchers (they are in the box's Wi-Fi sales) and without what is still owed."""
    s = _in(Sale.objects.all(), a, b).aggregate(t=Sum("total"), o=Sum("later"))
    w = _in(SaleLine.objects.filter(kind="wifi"), a, b, "sale__at").aggregate(t=Sum("total"))["t"] or D0
    t = _in(TabPayment.objects.all(), a, b, "created").aggregate(t=Sum("amount"))["t"] or D0
    return (s["t"] or D0) - (s["o"] or D0) - w + t


def report(a, b):
    q, ln = _in(Sale.objects.all(), a, b), _in(SaleLine.objects.all(), a, b, "sale__at")
    s = q.aggregate(total=Sum("total"), profit=Sum("profit"), vat=Sum("vat"), later=Sum("later"), cut=Sum("discount"))
    n = q.filter(of=None).count()
    pays = {}
    for row in q.values_list("pays", flat=True):
        for p in row:
            pays[p["m"]] = pays.get(p["m"], D0) + dec(p["amount"])
    days = {r["d"]: r for r in q.annotate(d=TruncDate("at")).order_by().values("d").annotate(t=Sum("total"), p=Sum("profit"))}
    hours = {(r["w"], r["h"]): r for r in q.filter(of=None).annotate(w=ExtractIsoWeekDay("at"), h=ExtractHour("at")).order_by().values("w", "h").annotate(t=Sum("total"), n=N("pk"))}
    prods = ln.order_by().values("product", "name").annotate(q=Sum("qty"), t=Sum("total"), c=Sum("cost")).order_by("-t")
    cats = ln.order_by().values("product__category__name", "product__category__color").annotate(t=Sum("total")).order_by("-t")
    who = q.order_by().values("user__username").annotate(t=Sum("total"), n=N("pk")).order_by("-t")
    out, d = [], a
    while d <= b and len(out) < 400:
        r = days.get(d) or {}
        out.append({"d": d.isoformat(), "t": num(r.get("t")), "p": num(r.get("p"))})
        d += datetime.timedelta(days=1)
    names = dict(METHODS)
    return {"total": num(s["total"]), "profit": num(s["profit"]), "vat": num(s["vat"]), "later": num(s["later"]), "cut": num(s["cut"]), "n": n,
            "each": num(r2((s["total"] or D0) / n)) if n else 0, "back": num(-(q.exclude(of=None).aggregate(t=Sum("total"))["t"] or D0)),
            "pays": [{"m": k, "name": names.get(k, k), "t": num(v)} for k, v in sorted(pays.items(), key=lambda kv: -kv[1])], "days": out,
            "hours": [{"w": k[0], "h": k[1], "t": num(v["t"]), "n": v["n"]} for k, v in hours.items()],
            "products": [{"p": str(r["product"] or ""), "name": r["name"], "q": num(r["q"]), "t": num(r["t"]), "profit": num((r["t"] or D0) - (r["c"] or D0))} for r in prods[:200]],
            "cats": [{"name": r["product__category__name"] or "No group", "color": r["product__category__color"] or "#94a3b8", "t": num(r["t"])} for r in cats],
            "who": [{"name": r["user__username"] or "?", "t": num(r["t"]), "n": r["n"]} for r in who]}


def advice(rows, today=None):
    """What Easy says about the shop, the most urgent first: [{tone, text, act}]"""
    today = today or timezone.localdate()
    out, say = [], lambda tone, text, act="": out.append({"tone": tone, "text": text, "act": act})
    names = lambda xs, k=3: ", ".join(r["p"].name for r in xs[:k]) + (f" and {len(xs) - k} more" if len(xs) > k else "")      # noqa: E731
    gone = [r for r in rows if r["state"] == "out" and r["pace"]]
    soon = sorted([r for r in rows if r["state"] != "out" and r["due"] and r["left"] is not None], key=lambda r: r["left"])
    old = [r for r in rows if r["p"].expires and r["qty"] > 0 and (r["p"].expires - today).days <= 14]
    if gone:
        say("bad", f"Sold out, and people ask for {'it' if len(gone) == 1 else 'them'}: {names(gone)}.", "buy")
    late = [r for r in old if r["p"].expires < today]
    if late:
        say("bad", f"{names(late)}: past the date. Take {'it' if len(late) == 1 else 'them'} off the shelf.", "old")
    if soon:
        r = soon[0]
        say("warn", f"{r['p'].name} lasts {'less than a day' if r['left'] < 1 else 'about ' + str(round(r['left'])) + (' day' if round(r['left']) == 1 else ' days')} more."
            + (f" {len(soon) - 1} more to order." if len(soon) > 1 else ""), "buy")
    near = [r for r in old if r["p"].expires >= today]
    if near:
        say("warn", f"{names(near)}: the date comes in {min((r['p'].expires - today).days for r in near)} days. Sell {'it' if len(near) == 1 else 'them'} first, or cheaper.", "old")
    loss = [r for r in rows if r["p"].cost > 0 and r["p"].price < r["p"].cost]
    if loss:
        say("warn", f"{names(loss)}: sold for less than {'it costs' if len(loss) == 1 else 'they cost'}.", "loss")
    minus = [r for r in rows if r["qty"] < 0]
    if minus:
        say("warn", f"{names(minus)}: below zero. A delivery was not typed in, or it needs a count.", "minus")
    month = timezone.now() - datetime.timedelta(days=60)
    dead = [r for r in rows if r["qty"] > 0 and not r["pace"] and r["p"].created < month]
    if dead:
        idle = sum((dec(str(r["qty"])) * r["p"].cost for r in dead), ZERO)
        say("info", f"{len(dead)} {'product has' if len(dead) == 1 else 'products have'} not sold for a month. {r2(idle):,.0f} of your money sleeps there.", "dead")
    return out


def today_page(user=None):
    d = timezone.localdate()
    now, week = report(d, d), report(d - datetime.timedelta(days=7), d - datetime.timedelta(days=7))
    rows = shelf()
    x, y = _range(d - datetime.timedelta(days=7), d - datetime.timedelta(days=7))
    # last week until this hour: a morning is not compared with a whole day
    until = Sale.objects.filter(at__gte=x, at__lte=timezone.now() - datetime.timedelta(days=7)).aggregate(t=Sum("total"))["t"] or D0
    value = sum((dec(str(max(0, r["qty"]))) * r["p"].cost for r in rows), ZERO)
    return {"now": now, "week": {"total": week["total"], "until": num(until)}, "advice": advice(rows, d), "value": num(r2(value)), "worth": num(r2(sum((dec(str(max(0, r["qty"]))) * r["p"].price for r in rows), ZERO))),
            "products": Product.objects.filter(active=True).count(), "low": sum(1 for r in rows if r["due"]), "out": sum(1 for r in rows if r["state"] == "out"),
            "shifts": [{"user": s.user.get_username(), "place": s.place.name, "since": s.created.isoformat(), "n": s.sales.count(), "total": num(s.sales.aggregate(t=Sum("total"))["t"])}
                       for s in Shift.objects.filter(closed=None).select_related("user", "place")],
            "flags": [{"id": str(s.pk), "number": s.number, "flags": s.flags, "at": s.at.isoformat(), "user": s.user.get_username() if s.user else "?"}
                      for s in Sale.objects.exclude(flags=[]).filter(at__gte=timezone.now() - datetime.timedelta(days=7)).select_related("user")[:12]]}
