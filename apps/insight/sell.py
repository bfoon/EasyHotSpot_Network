"""What the box's own shop says: what sells, what sleeps, what runs out. Numbers only; who may not see them gets nothing."""
import datetime

from django.utils import timezone


def may(user):
    from apps.core.modules import is_enabled
    if not is_enabled("files"):
        return False
    from apps.shop.who import can_manage
    return can_manage(user)


def look(user):
    """→ {"rows": [{"name", "q", "was", "t", "qty", "left", "state", "buy", "unit", "price"}], "total", "was"} or None"""
    if not may(user):
        return None
    from apps.shop.figures import report
    from apps.shop.models import Product
    from apps.shop.stock import shelf
    if not Product.objects.filter(active=True).exists():
        return None
    d = timezone.localdate()
    now, was = report(d - datetime.timedelta(days=14), d - datetime.timedelta(days=1)), report(d - datetime.timedelta(days=28), d - datetime.timedelta(days=15))
    old, new, rows = {r["p"]: r for r in was["products"]}, {r["p"]: r for r in now["products"]}, []
    for s in shelf():
        p, k = s["p"], str(s["p"].pk)
        a, b = new.get(k), old.get(k)
        rows.append({"id": k, "name": p.name, "group": p.category.name if p.category else "", "q": a["q"] if a else 0, "was": b["q"] if b else 0, "t": a["t"] if a else 0, "qty": s["qty"], "left": s["left"], "state": s["state"], "buy": s["buy"], "unit": p.unit,
                     "price": float(p.price), "new": (timezone.now() - p.created).days < 21})
    rows.sort(key=lambda r: -r["t"])
    return {"rows": rows, "total": now["total"], "was": was["total"]}


def match(word, rows):
    """The products a word speaks of."""
    w = {x.rstrip("s") for x in word.lower().split() if len(x) > 2}
    return [r for r in rows if w and w & {x.strip(",.()").rstrip("s") for x in f"{r['name']} {r['group']}".lower().split()}]
