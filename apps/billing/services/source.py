"""Where sales figures come from. One rule, so nobody ever sees two different totals:

* the box is connected to TapTap → TapTap's figures, and only those;
* it is not → the box's own.

TapTap is asked in the background (POST /api/appliance/v1/sales, core/box_sales.py there) and its answer is kept, so a
page never waits for the internet. While TapTap can not be reached, its last figures stay on the page with their time.
The box's own numbers are never slipped in under TapTap's name."""
import datetime
import logging
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.cache import cache
from django.db.models import Count, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone
from django.utils.dateparse import parse_datetime

log = logging.getLogger("ehs.sales")
FRESH, KEEP = 60, 8 * 86400            # ask again after a minute; keep an answer for a week without internet


def connected():
    try:
        from apps.taptap.models import TapTapLink
        t = TapTapLink.get()
        return bool(t.enabled and t.token_enc)
    except Exception:                  # noqa: BLE001
        return False


def _key(first, last, full):
    from apps.taptap.models import TapTapLink
    return f"sales:taptap:{TapTapLink.get().pk.hex[:8]}:{first}:{last}:{int(full)}"


def _money(v):
    try:
        return Decimal(str(v or 0))
    except InvalidOperation:
        return Decimal(0)


def ask(first, last, full=False):
    """Ask TapTap now and keep the answer. Never raises: the reason is kept beside the last good answer."""
    from apps.link.services import relayclient
    key = _key(first, last, full)
    now = timezone.now().timestamp()
    try:
        d = relayclient._taptap("", "sales", root="sales", extra={"from": str(first), "to": str(last), **({"rows": 5000} if full else {})})
        if not isinstance(d.get("daily"), list):
            raise relayclient.RelayError("TapTap's answer was not understood.")
        cache.set(key, {"at": now, "data": d}, KEEP)
        cache.set(key + ":tried", {"at": now, "why": ""}, KEEP)
        cache.set("sales:taptap:why", "", KEEP)
        return True
    except relayclient.RelayError as e:
        why = "This TapTap server does not send sales to boxes yet. Update TapTap." if e.code in (404, 405) else str(e).replace("relay refused: ", "").replace("relay unreachable:", "TapTap cannot be reached:")
    except Exception as e:             # noqa: BLE001 — the page must open whatever happens
        log.warning("sales from TapTap", exc_info=True)
        why = f"TapTap cannot be reached ({e.__class__.__name__})."
    cache.set(key + ":tried", {"at": now, "why": why[:300]}, KEEP)
    cache.set("sales:taptap:why", why[:300], KEEP)
    return False


def _refresh(first, last, full):
    """In the background, and only one at a time for the same days."""
    if not cache.add(_key(first, last, full) + ":busy", 1, 30):
        return
    from ..tasks import sales_from_taptap
    try:
        sales_from_taptap.delay(str(first), str(last), full)
    except Exception:                  # noqa: BLE001 — no queue at the moment
        log.warning("sales queue", exc_info=True)


def _taptap(first, last, full, wait):
    key, now = _key(first, last, full), timezone.now().timestamp()
    kept, tried = cache.get(key), cache.get(key + ":tried") or {}
    if now - (tried.get("at") or 0) > FRESH:
        if wait:
            ask(first, last, full)
        else:
            _refresh(first, last, full)
        kept, tried = cache.get(key), cache.get(key + ":tried") or {}
    out = {"source": "taptap", "why": tried.get("why") or "", "state": "ok" if kept else "error" if tried.get("why") else "waiting"}
    d = (kept or {}).get("data") or {}
    days = {str(r[0]): (float(_money(r[1])), int(r[2] or 0)) for r in d.get("daily") or [] if isinstance(r, list) and len(r) > 2}
    n = (last - first).days + 1
    rows = lambda k: [{"name": str(r.get("name") or "")[:120], "n": int(r.get("n") or 0), "amount": _money(r.get("amount"))} for r in d.get(k) or [] if isinstance(r, dict)]      # noqa: E731
    recent = [{"id": f"t{r.get('id')}", "at": parse_datetime(str(r.get("at") or "")), "plan": str(r.get("plan") or ""), "amount": _money(r.get("amount")), "how": str(r.get("method") or ""),
               "seller": str(r.get("seller") or ""), "code": str(r.get("code") or ""), "qty": 1} for r in d.get("recent") or [] if isinstance(r, dict)]
    return {**out, "at": datetime.datetime.fromtimestamp(kept["at"], datetime.timezone.utc) if kept else None, "where": str(d.get("router") or ""), "currency": settings.CURRENCY if str(d.get("currency") or "D") in ("D", "GMD") else str(d["currency"])[:8],
            "total": _money(d.get("total")) if kept else None, "count": int(d.get("count") or 0) if kept else None,
            "daily": [((first + datetime.timedelta(days=i)), *days.get(str(first + datetime.timedelta(days=i)), (0.0, 0))) for i in range(n)],
            "plans": rows("plans"), "methods": rows("methods"), "sellers": rows("sellers"), "recent": recent}


def _box(first, last, full):
    from ..models import Sale, plan_label
    qs = Sale.objects.filter(created__date__gte=first, created__date__lte=last)
    agg = qs.aggregate(t=Sum("amount"), n=Count("id"))
    days = {r["d"]: (float(r["t"] or 0), r["n"]) for r in qs.annotate(d=TruncDate("created")).order_by().values("d").annotate(t=Sum("amount"), n=Count("id"))}
    names = dict(Sale.CHANNELS)
    return {"source": "box", "state": "ok", "why": "", "at": timezone.now(), "where": "", "currency": settings.CURRENCY, "total": agg["t"] or Decimal(0), "count": agg["n"],
            "daily": [((first + datetime.timedelta(days=i)), *days.get(first + datetime.timedelta(days=i), (0.0, 0))) for i in range((last - first).days + 1)],
            "plans": [{"name": r["label"] or "Other", "n": r["n"], "amount": r["t"] or Decimal(0)} for r in qs.order_by().values(label=plan_label()).annotate(t=Sum("amount"), n=Sum("quantity")).order_by("-t")],
            "methods": [{"name": names.get(r["channel"], r["channel"]), "n": r["n"], "amount": r["t"] or Decimal(0)} for r in qs.order_by().values("channel").annotate(t=Sum("amount"), n=Count("id")).order_by("-t")],
            "sellers": [{"name": r["reseller__name"], "n": r["n"], "amount": r["t"] or Decimal(0)} for r in qs.exclude(reseller=None).order_by().values("reseller__name").annotate(t=Sum("amount"), n=Sum("quantity")).order_by("-t")],
            "recent": [{"id": str(s.pk), "at": s.created, "plan": s.plan.name if s.plan else s.plan_name, "amount": s.amount, "how": s.get_channel_display(), "seller": str(s.reseller or s.created_by or ""), "code": "", "qty": s.quantity, "note": s.note}
                       for s in (qs.select_related("plan", "reseller", "created_by") if full else qs.select_related("plan", "reseller", "created_by")[:100])]}


def report(first, last=None, full=False, wait=False):
    """Sales of these days. full: every sale, for a file. wait: ask TapTap now (reports), not in the background (pages)."""
    last = last or first
    return _taptap(first, last, full, wait) if connected() else _box(first, last, full)
