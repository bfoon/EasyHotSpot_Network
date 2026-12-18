"""What the box tells TapTap about its business, and what TapTap tells it back about prices.

Sent with every fleet check-in (apps/taptap/fleet.py) while the check-in is on (System › TapTap Network; switched off
it is private and nothing goes):

  data     the hotspot in numbers — sessions now, vouchers by state, sales today / 7 / 30 days, plans, members,
           the routers it manages — totals only, never a customer, a code or a phone number
  brains   the MikroTiks the box is the brain for (hotspot mode): name, identity, serial, MACs, address, RouterOS —
           so TapTap knows which of its routers have their settings handled through this box

TapTap answers with ``plans``: its plans of this business with their price (core/ehs_fleet.py there). A plan here
with no price gets TapTap's at once; a plan whose price differs keeps its own and shows TapTap's beside it, with a
button to take it (Plans page) — a price you set is never changed behind your back.
"""
import datetime
import logging
from decimal import Decimal, InvalidOperation

from django.db.models import Count, Sum
from django.utils import timezone

log = logging.getLogger("ehs.taptap")


def _money(v):
    return str((v or Decimal(0)).quantize(Decimal("0.01")))


def hotspot_report():
    from apps.billing.models import Sale
    from apps.hotspot.models import Member, Plan, Session, Voucher
    now = timezone.now()
    today = timezone.localdate()
    out = {"at": int(now.timestamp())}
    out["sessions"] = Session.objects.filter(status="active").count()
    out["vouchers"] = {k: n for k, n in Voucher.objects.values_list("status").annotate(n=Count("id"))}
    out["plans"] = Plan.objects.count()
    out["plans_no_price"] = Plan.objects.filter(price=0).count()
    out["plans_in_bin"] = Plan.all_objects.filter(deleted_at__isnull=False).count()
    out["members"] = Member.objects.filter(active=True).count()
    sales = {}
    for key, days in (("today", 0), ("d7", 6), ("d30", 29)):
        qs = Sale.objects.filter(created__date__gte=today - datetime.timedelta(days=days))
        agg = qs.aggregate(t=Sum("amount"), n=Count("id"))
        sales[key] = {"amount": _money(agg["t"]), "count": agg["n"] or 0}
    out["sales"] = sales
    try:
        from django.conf import settings
        out["currency"] = getattr(settings, "CURRENCY", "")[:8]
    except Exception:                                   # noqa: BLE001
        pass
    try:
        from apps.mikrotik.models import MikroTik
        mts = MikroTik.objects.filter(enabled=True)
        out["routers"] = {"total": mts.count(), "online": mts.filter(status="online").count(),
                          "brain": mts.filter(mode="hotspot").count()}
    except Exception:                                   # noqa: BLE001 — no MikroTik module
        pass
    return out


def brains_report():
    """The routers the box is the brain for — what TapTap needs to recognise them among its own."""
    try:
        from apps.mikrotik.models import MikroTik
    except Exception:                                   # noqa: BLE001
        return []
    out = []
    for mt in MikroTik.objects.filter(enabled=True, mode="hotspot").order_by("name")[:50]:
        fp = (mt.setup or {}).get("fp") or {}
        out.append({"id": mt.pk.hex, "name": mt.name[:60], "identity": (mt.identity or "")[:80],
                    "serial": str(fp.get("serial") or "")[:40], "macs": [str(m)[:17] for m in (fp.get("macs") or [])][:12],
                    "host": mt.host, "version": (mt.version or "")[:40], "board": (mt.board or "")[:60],
                    "online": mt.status == "online"})
    return out


def _dec(v):
    try:
        d = Decimal(str(v))
        return d if d >= 0 else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def absorb_prices(plans):
    """TapTap's plans → the box's prices. → {"filled": [...], "differ": [...]}"""
    from apps.hotspot.models import Plan
    from .align import fill_missing_prices
    out = {"filled": [], "differ": []}
    try:
        fill_missing_prices()                           # what the router profiles themselves carry, first
    except Exception:                                   # noqa: BLE001
        log.warning("prices from profiles", exc_info=True)
    if not isinstance(plans, list):
        return out
    theirs = {}
    for p in plans[:500]:
        if not isinstance(p, dict) or p.get("free"):
            continue
        price = _dec(p.get("price"))
        if not price:
            continue
        for name in {str(p.get("profile") or "").strip(), str(p.get("name") or "").strip()} - {""}:
            theirs.setdefault(name.lower(), (price, str(p.get("name") or name)[:80]))
    now = timezone.now().isoformat()
    for plan in Plan.objects.all():
        hit = theirs.get(plan.name.lower()) or theirs.get(str((plan.ros_extra or {}).get("label") or "").lower())
        if not hit:
            continue
        price, their_name = hit
        extra = dict(plan.ros_extra or {})
        if not plan.price:
            plan.price = price
            extra.update(price_from="your TapTap account", taptap_price=str(price), taptap_price_at=now)
            extra.pop("taptap_price_differs", None)
            plan.ros_extra = extra
            plan.save(update_fields=["price", "ros_extra", "updated"])
            out["filled"].append((plan.name, str(price)))
        elif plan.price != price:
            if extra.get("taptap_price") != str(price) or not extra.get("taptap_price_differs"):
                extra.update(taptap_price=str(price), taptap_price_at=now, taptap_price_differs=True,
                             taptap_name=their_name)
                plan.ros_extra = extra
                plan.save(update_fields=["ros_extra", "updated"])
            out["differ"].append((plan.name, str(plan.price), str(price)))
        elif extra.get("taptap_price_differs"):
            extra.pop("taptap_price_differs", None)
            plan.ros_extra = extra
            plan.save(update_fields=["ros_extra", "updated"])
    if out["filled"]:
        log.info("prices from TapTap: %s", out["filled"])
    return out


def take_taptap_price(plan):
    """The Plans page's "Use TapTap's price" button."""
    extra = dict(plan.ros_extra or {})
    price = _dec(extra.get("taptap_price"))
    if not price:
        raise ValueError("TapTap has no price for this plan.")
    plan.price = price
    extra["price_from"] = "your TapTap account"
    extra.pop("taptap_price_differs", None)
    plan.ros_extra = extra
    plan.save(update_fields=["price", "ros_extra", "updated"])
    return price
