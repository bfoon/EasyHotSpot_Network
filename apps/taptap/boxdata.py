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

Each plan also carries its TapTap id, whether it is switched on, and whether it was deleted there (follow_plans):
a box plan of the same name is linked to it, and from then on TapTap is followed like on a MikroTik —
  switched off in TapTap   → off on the box (not sold, not on the portal; codes already sold keep working)
  switched on again        → on again
  deleted in TapTap        → deleted on the box: at once when nothing uses it, else into the bin with its vouchers
                             (until you delete it for good there; the books keep every sale)
  restored in TapTap       → out of the bin again
Only a change made in TapTap is followed: a plan you switch off on the box stays off until TapTap's state changes.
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
        if not isinstance(p, dict) or p.get("free") or p.get("deleted"):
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


TAPTAP = "TapTap"


def follow_plans(plans, complete=False, business=""):
    """TapTap's plan states → the box's linked plans. complete: the list holds every plan TapTap has for this business
    (alive and in its bin), so a linked plan missing from it was deleted there for good — only for plans linked under
    the same TapTap business (a box moved to another account deletes nothing).
    → {"linked": [...], "off": [...], "on": [...], "deleted": [...], "binned": [...], "restored": [...], "held": [...]}"""
    from apps.hotspot.models import Plan
    from apps.hotspot.services import plan_bin
    out = {k: [] for k in ("linked", "off", "on", "deleted", "binned", "restored", "held")}
    if not isinstance(plans, list):
        return out
    theirs, ids = {}, set()
    for p in plans[:1000]:
        if not isinstance(p, dict) or not str(p.get("id") or "").strip():
            continue
        tid = str(p["id"]).strip()
        ids.add(tid)
        theirs[tid] = p
    if not theirs:                                      # nothing from TapTap (private, another account): never a reason to delete
        return out
    # link: an alive box plan with the name (or profile name) of an alive TapTap plan, not linked yet
    by_name = {}
    for tid, p in theirs.items():
        if p.get("deleted"):
            continue
        for name in {str(p.get("profile") or "").strip(), str(p.get("name") or "").strip()} - {""}:
            by_name.setdefault(name.lower(), tid)
    def other_account(plan):                          # linked under another TapTap business: free to link again
        x = plan.ros_extra or {}
        return bool(business) and x.get("taptap_business") not in (None, business) and str(x.get("taptap_id")) not in ids

    linked = {}
    for plan in Plan.all_objects.all():
        tid = str((plan.ros_extra or {}).get("taptap_id") or "")
        if tid and not other_account(plan):
            linked.setdefault(tid, []).append(plan)
    taken = set(linked)
    for plan in Plan.objects.all():
        if (plan.ros_extra or {}).get("taptap_id") and not other_account(plan):
            continue
        tid = by_name.get(plan.name.lower()) or by_name.get(str((plan.ros_extra or {}).get("label") or "").lower())
        if not tid or tid in taken:
            continue
        extra = dict(plan.ros_extra or {})
        extra.update(taptap_id=tid, taptap_business=business)
        plan.ros_extra = extra
        plan.save(update_fields=["ros_extra", "updated"])
        linked.setdefault(tid, []).append(plan)
        taken.add(tid)
        out["linked"].append(plan.name)
    for tid, plans_here in linked.items():
        p = theirs.get(tid)
        for plan in plans_here:
            gone = p is None and complete and bool(business) and \
                (plan.ros_extra or {}).get("taptap_business") == business
            if p is None and not gone:
                continue
            try:
                _follow_one(plan, p, gone, out, plan_bin)
            except Exception:                           # noqa: BLE001 — one plan never stops the others
                log.exception("following TapTap's plan %s", plan.name)
    if any(out[k] for k in ("off", "on", "deleted", "binned", "restored")):
        log.info("plans followed from TapTap: %s", {k: v for k, v in out.items() if v})
    return out


def _follow_one(plan, p, gone, out, plan_bin):
    extra = dict(plan.ros_extra or {})
    deleted = gone or bool(p.get("deleted"))
    if deleted:
        if plan.deleted_at:
            return
        try:
            u = plan_bin.usage(plan)
            plan_bin._check_members(plan, u)
        except plan_bin.PlanInUse as e:
            if extra.get("taptap_held") != str(e):
                extra["taptap_held"] = str(e)
                plan.ros_extra = extra
                plan.save(update_fields=["ros_extra", "updated"])
                out["held"].append(plan.name)
            return
        name = plan.name
        if plan_bin.delete(plan, user=TAPTAP) == "deleted":
            out["deleted"].append(name)
        else:
            plan.refresh_from_db()
            plan.bin_info = {**(plan.bin_info or {}), "by_taptap": True}
            plan.save(update_fields=["bin_info", "updated"])
            out["binned"].append(name)
        return
    if plan.deleted_at:
        if (plan.bin_info or {}).get("by_taptap"):       # TapTap restored it: out of the bin here too
            plan_bin.restore(plan)
            plan.refresh_from_db()
            out["restored"].append(plan.name)
        return
    extra.pop("taptap_held", None)
    active = bool(p.get("active", True))
    fields = []
    if extra.get("taptap_active") is None or bool(extra["taptap_active"]) != active:
        first = extra.get("taptap_active") is None
        extra["taptap_active"] = active
        if (not first or not active) and plan.active != active:   # a change made in TapTap (or off there already)
            plan.active = active
            fields.append("active")
            out["on" if active else "off"].append(plan.name)
    if extra != (plan.ros_extra or {}):
        plan.ros_extra = extra
        fields.append("ros_extra")
    if fields:
        plan.save(update_fields=fields + ["updated"])
