"""Deleting plans, with a bin for the ones that still have vouchers.

  delete     a plan nothing uses (no vouchers, batches, members or payments) goes at once
  bin        a plan with vouchers goes to the bin WITH its vouchers: it disappears from every list, can't be sold,
             printed or bought online, and nobody can make new codes on it. A code a customer already holds keeps
             working until it ends (they paid for it). TapTap still sees the profile, as a router would while
             its users exist.
  restore    the plan and its vouchers are back exactly as they were (sold online / active as before)
  purge      "Delete permanently": the plan, its vouchers and its batches are gone for good. Sales and payments
             stay — with the plan's name written on them — so the money is never lost from the books.

A plan members subscribe to is never binned or purged: move the members to another plan first.
"""
import logging

from django.db import transaction
from django.utils import timezone

from ..models import Member, Plan, Voucher, VoucherBatch

log = logging.getLogger("ehs.hotspot")
CHUNK = 500


class PlanInUse(Exception):
    pass


def usage(plan):
    """What depends on the plan — what the page shows before anything goes."""
    from apps.billing.models import Payment, Sale
    v = Voucher.objects.filter(plan=plan)
    return {
        "vouchers": v.count(),
        "in_use": v.filter(status="active").count(),
        "unused": v.filter(status="unused").count(),
        "batches": VoucherBatch.objects.filter(plan=plan).count(),
        "members": Member.objects.filter(plan=plan).count(),
        "sales": Sale.objects.filter(plan=plan).count(),
        "payments": Payment.objects.filter(plan=plan).count(),
        "pending_payments": Payment.objects.filter(plan=plan, status="pending").count(),
    }


def _who(user):
    if user is None:
        return "the box"
    return (getattr(user, "get_username", lambda: "")() or str(user))[:150]


def _check_members(plan, u):
    if u["members"]:
        names = ", ".join(Member.objects.filter(plan=plan).values_list("username", flat=True)[:5])
        raise PlanInUse(f"{u['members']} member(s) are on “{plan.name}” ({names}{' …' if u['members'] > 5 else ''}). "
                        "Move them to another plan first (Hotspot › Members).")
    if u["pending_payments"]:
        raise PlanInUse(f"{u['pending_payments']} mobile-money payment(s) for “{plan.name}” are still waiting. "
                        "Try again once they are paid or expired.")


def delete(plan, user=None):
    """Delete a plan: at once when nothing uses it, else into the bin. → "deleted" | "binned"."""
    u = usage(plan)
    _check_members(plan, u)
    if not (u["vouchers"] or u["batches"] or u["sales"] or u["payments"]):
        with transaction.atomic():
            _keep_names(plan)
            _tell_taptap(plan, user, purge=True)
            plan.delete()
        return "deleted"
    to_bin(plan, user, u)
    _tell_taptap(plan, user)
    return "binned"


def _tell_taptap(plan, user, purge=False):
    """Deleted here → deleted in TapTap too (apps/taptap/deletions.py); not when TapTap asked for it."""
    if str(user or "") == "TapTap":
        return
    try:
        from apps.taptap import deletions
        deletions.note_plan(plan, purge=purge)
    except Exception:                                   # noqa: BLE001 — never stop a delete over the outbox
        log.exception("could not note the plan deletion for TapTap")


def to_bin(plan, user=None, u=None):
    u = u or usage(plan)
    _check_members(plan, u)
    if plan.deleted_at:
        return plan
    plan.bin_info = {"active": plan.active, "sell_online": plan.sell_online, "usage": u,
                     "at": timezone.now().isoformat()}
    plan.deleted_at, plan.deleted_by = timezone.now(), _who(user)
    plan.active, plan.sell_online = False, False
    plan.save(update_fields=["bin_info", "deleted_at", "deleted_by", "active", "sell_online", "updated"])
    log.info("plan %s to the bin by %s (%s vouchers)", plan.name, plan.deleted_by, u["vouchers"])
    return plan


def restore(plan):
    info = plan.bin_info or {}
    name = plan.name
    if Plan.objects.filter(name=name).exclude(pk=plan.pk).exists():     # another plan took its name meanwhile
        name = f"{name[:50]} (restored)"
    plan.name = name
    plan.active = info.get("active", True)
    plan.sell_online = info.get("sell_online", False)
    plan.deleted_at, plan.deleted_by, plan.bin_info = None, "", {}
    plan.save(update_fields=["name", "active", "sell_online", "deleted_at", "deleted_by", "bin_info", "updated"])
    return plan


def _keep_names(plan):
    """Sales and payments keep the plan's name before the plan goes (their link to it becomes empty)."""
    from apps.billing.models import Payment, Sale
    Sale.objects.filter(plan=plan, plan_name="").update(plan_name=plan.name[:60])
    Payment.objects.filter(plan=plan, plan_name="").update(plan_name=plan.name[:60])


def purge(plan, user=None):
    """Delete permanently: the plan, its vouchers and batches. The books keep every sale and payment.
    → {"vouchers": n, "batches": n, "sales_kept": n, "payments_kept": n}"""
    if not plan.deleted_at:
        raise PlanInUse("Only a plan in the bin can be deleted permanently.")
    u = usage(plan)
    _check_members(plan, u)
    from apps.billing.models import Payment, Sale
    out = {"vouchers": 0, "batches": 0, "sales_kept": Sale.objects.filter(plan=plan).count(),
           "payments_kept": Payment.objects.filter(plan=plan).count()}
    with transaction.atomic():
        _keep_names(plan)
        while True:                                     # in chunks: thousands of codes don't hold one huge delete
            ids = list(Voucher.objects.filter(plan=plan).values_list("pk", flat=True)[:CHUNK])
            if not ids:
                break
            out["vouchers"] += Voucher.objects.filter(pk__in=ids).delete()[1].get("hotspot.Voucher", 0)
        batches = VoucherBatch.objects.filter(plan=plan)
        out["batches"] = batches.count()
        for b in batches:
            out["vouchers"] += b.delete()[1].get("hotspot.Voucher", 0)      # a batch's stray codes go with it
        name = plan.name
        _tell_taptap(plan, user, purge=True)
        Plan.all_objects.filter(pk=plan.pk).delete()
    log.warning("plan %s deleted permanently by %s: %s", name, _who(user), out)
    return out


def binned():
    return Plan.all_objects.filter(deleted_at__isnull=False).order_by("-deleted_at")
