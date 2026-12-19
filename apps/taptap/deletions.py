"""Deleted on the box → deleted in TapTap, the way TapTap deletes.

TapTap → box was already there: a plan deleted in TapTap is deleted (or binned with its vouchers) on the box
(boxdata.follow_plans); a voucher or member TapTap deletes is removed from the box through TapTap Link, like from
any router. This is the other way. Whatever the owner deletes on the box — a plan (to the bin or for good), a
voucher, a member — is noted here and carried by the next TapTap check-ins until TapTap answers:

  voucher / member   TapTap moves an unused one to its bin (its sale leaves the books there, as TapTap does);
                     a used one is never deleted in TapTap — it is switched off, and the answer says so
  plan               TapTap moves the plan to its bin with its unused vouchers; while it still has codes in use it
                     is switched off instead (TapTap's rule), and deleted when the box deletes it for good

What TapTap itself deleted is never sent back (outbox.by_taptap, the guard's actor). Nothing is lost if the box is
offline: the list waits. TapTap › Connect to TapTap shows each one with TapTap's answer.
"""
import contextlib
import contextvars
import logging

from django.utils import timezone

log = logging.getLogger("ehs.taptap")
_quiet = contextvars.ContextVar("ehs_deletions_quiet", default=False)
BATCH = 500                                             # per check-in


@contextlib.contextmanager
def quiet():
    token = _quiet.set(True)
    try:
        yield
    finally:
        _quiet.reset(token)


def _from_taptap():
    from apps.hotspot.services.guard import actor

    from .outbox import by_taptap
    return by_taptap() or actor("") == "TapTap" or _quiet.get()


def _who():
    from apps.hotspot.services.guard import actor
    return actor("the box")[:150]


def note(kind, key, name, used=False, purge=False):
    if _from_taptap():
        return None
    from .models import TapTapDeletion
    key, name = str(key or name)[:64], str(name)[:120]
    row = TapTapDeletion.objects.filter(kind=kind, key=key, status="waiting").first()
    if row:
        if not (purge and not row.purge):
            return row
        row.delete()                                    # deleted for good now: sent again AFTER its vouchers
    return TapTapDeletion.objects.create(kind=kind, key=key, name=name, used=used, purge=purge, by=_who())


def note_plan(plan, purge=False):
    """From plan_bin: a plan the owner deleted (to the bin, or for good)."""
    return note("plan", (plan.ros_extra or {}).get("taptap_id") or plan.name, plan.name, purge=purge)


def _voucher_gone(sender, instance, **kw):
    used = bool(instance.first_used_at or instance.used_seconds or instance.used_bytes)
    note("voucher", instance.code, instance.code, used=used)


def _member_gone(sender, instance, **kw):
    note("member", instance.username, instance.username, used=bool(instance.used_seconds or instance.used_bytes))


def connect_signals():
    from django.db.models.signals import post_delete

    from apps.hotspot.models import Member, Voucher
    post_delete.connect(_voucher_gone, sender=Voucher, dispatch_uid="ehs-taptap-del-voucher", weak=False)
    post_delete.connect(_member_gone, sender=Member, dispatch_uid="ehs-taptap-del-member", weak=False)


def report():
    """For the check-in: the oldest waiting ones first (vouchers before the plan they belonged to)."""
    from .models import TapTapDeletion
    rows = TapTapDeletion.objects.filter(status="waiting").order_by("created")[:BATCH]
    return [{"id": str(r.pk), "kind": r.kind, "key": r.key, "name": r.name, "used": r.used, "purge": r.purge,
             "by": r.by} for r in rows]


def absorb(answers):
    """TapTap's answer: {id: {"status": "done|kept|absent", "text": ...}}. A plan TapTap only switched off stays
    waiting when the box deletes it for good later (a purge notes it again)."""
    from .models import TapTapDeletion
    if not isinstance(answers, dict):
        return 0
    n = 0
    now = timezone.now()
    for pk, a in list(answers.items())[:2000]:
        if not isinstance(a, dict) or a.get("status") not in ("done", "kept", "absent"):
            continue
        n += TapTapDeletion.objects.filter(pk=pk, status="waiting").update(
            status=a["status"], answer=str(a.get("text") or "")[:300], answered_at=now)
    if n:
        log.info("TapTap answered %s deletion(s) made on the box", n)
    return n


def recent(limit=30):
    from .models import TapTapDeletion
    return list(TapTapDeletion.objects.all()[:limit])
