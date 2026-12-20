"""Change the plan of a whole batch, or of single vouchers — the batch page, a voucher's page, `ehs batch plan`,
`ehs voucher plan`, and TapTap (it moves a code the box made to another profile).

Who moves, and how:

* **Not used yet** (unused, or switched off before its first login): becomes the new plan fully — its time, data,
  speed and devices; and its price when it is not sold yet (unless you keep the prices).
* **In use** — your choice:
    - ``stay``  (the default): left on their plan, exactly as sold;
    - ``keep``: moved, with the time they have left now (speed, devices and data cap become the new plan's);
    - ``fresh``: moved, the new plan counted from their first login (what they used stays counted).
  A code the new plan would leave with no time or data is left on its plan: nobody is cut off by a plan change.
  Online now: the new speed at once (on the box, and over RADIUS on a MikroTik), else at the next login.
* **Ended** (used up, expired) and codes TapTap removed: never — they stay as they were sold and used.
* **TapTap's own codes** (made on TapTap): TapTap decides their plan. Change it there; TapTap tells the box.

Each change is one PlanSwap that keeps what every voucher was before: ``undo`` puts back those nothing else changed
since. Routers that keep copies get the new profile at once; TapTap sees the change at the box's next heartbeat
(the voucher's plan and price, and the batch's plan — apps/taptap/ros/menus.py ``ehs-batch-plan``).
"""
import datetime
import logging

from django.db import transaction
from django.utils import timezone

log = logging.getLogger("ehs.hotspot")
MB = 1024 * 1024
IN_USE = ("stay", "keep", "fresh")
UNDO_DAYS = 30


class SwapError(ValueError):
    pass


# ------------------------------------------------------------------ words
def human(secs):
    if secs is None:
        return "no time limit"
    secs = max(0, int(secs))
    if secs <= 0:
        return "no time left"
    d, h, m = secs // 86400, secs % 86400 // 3600, secs % 3600 // 60
    if d:
        return f"{d}d {h}h" if h else f"{d}d"
    if h:
        return f"{h}h {m:02d}m"
    return f"{max(1, m)}m"


def plan_card(p):
    """What a person compares between two plans."""
    if p is None:
        return None
    return {"id": str(p.pk), "name": p.name, "price": f"{p.price:.2f}", "time": p.duration_label(),
            "speed": p.speed_label(), "data": p.data_label(), "devices": p.max_devices, "color": p.color,
            "type": p.get_plan_type_display()}


# ------------------------------------------------------------------ who is what
def kind(v):
    """unused · in_use · ended · taptap · removed"""
    if v.removed_at:
        return "removed"
    if v.source == "taptap":
        return "taptap"
    if v.is_ended:
        return "ended"
    if v.first_used_at or v.used_seconds or v.used_bytes or v.status == "active":
        return "in_use"
    return "unused"


def _snap(v):
    return {"plan": str(v.plan_id), "plan_name": v.plan.name, "price": f"{v.price:.2f}", "sold": v.sold,
            "limit_uptime": v.limit_uptime, "limit_bytes": v.limit_bytes, "extra_seconds": v.extra_seconds,
            "expires_at": v.expires_at.isoformat() if v.expires_at else None, "code": v.code}


def _end_from_first_use(v, p):
    """The calendar end a code gets at its first login on plan p (Voucher.start)."""
    first = v.first_used_at
    if not first:
        return v.expires_at
    hard = first + datetime.timedelta(days=p.validity_days) if p.validity_days else None
    if v.limit_uptime is not None:
        return hard
    if p.plan_type == "validity" and p.minutes:
        soft = first + datetime.timedelta(minutes=p.minutes)
        return min(soft, hard) if hard else soft
    return hard


def _online_left(v):
    """Online time left from the counter alone (limit-uptime, or an online-time plan) — None: no online limit."""
    if v.limit_uptime is not None:
        return v.limit_uptime + v.extra_seconds - v.used_seconds
    if v.plan.plan_type == "uptime" and v.plan.minutes:
        return v.plan.minutes * 60 + v.extra_seconds - v.used_seconds
    return None


def _set_online(v, left):
    """Make the online counter allow exactly ``left`` more seconds (on v's plan as it is now)."""
    if v.limit_uptime is None and v.plan.plan_type == "uptime" and v.plan.minutes:
        extra = left + v.used_seconds - v.plan.minutes * 60
        if extra >= 0:
            v.extra_seconds = extra
            return
    base = left + v.used_seconds - v.extra_seconds
    if base >= 0:
        v.limit_uptime = base
    else:
        v.limit_uptime, v.extra_seconds = left + v.used_seconds, 0


FIELDS = ("plan", "limit_uptime", "limit_bytes", "expires_at", "extra_seconds", "price")


def change(v, dst, in_use="stay", reprice=True, now=None, price=None):
    """Move one voucher onto dst, in memory (the caller saves). → (moved, why not). v is untouched when it doesn't
    move. ``price``: the price for a code not sold yet (TapTap gives it), else dst's when reprice."""
    from copy import copy
    now = now or timezone.now()
    k = kind(v)
    if v.plan_id == dst.pk:
        return False, "same"
    if k in ("ended", "removed", "taptap"):
        return False, k
    if k == "in_use" and in_use == "stay":
        return False, "in_use_stays"
    w = copy(v)                                            # Django copies the field cache too: v keeps its plan
    if k == "unused":
        w.plan = dst
        w.limit_uptime, w.limit_bytes = None, None         # the new plan fully
    elif in_use == "keep":
        left, cal = v.seconds_left(now), v.expires_at
        w.plan = dst                                       # the calendar end stays as it is
        if left is not None:
            new = w.seconds_left(now)
            if new is None or abs(new - left) > 60:
                cal_left = (cal - now).total_seconds() if cal else None
                online = _online_left(w)
                if cal_left is not None and cal_left <= left + 60:
                    if online is not None and online < left:   # the calendar decides: the counter mustn't end it first
                        _set_online(w, left)
                else:
                    _set_online(w, left)                       # the counter decided: exactly what it had left
        if w.limit_bytes is not None:
            w.limit_bytes = dst.data_mb * MB if dst.data_mb else None
    else:                                                  # fresh: the new plan from the first login
        w.plan = dst
        if w.limit_uptime is not None:
            w.limit_uptime = dst.minutes * 60 if (dst.plan_type == "uptime" and dst.minutes) else None
        if w.limit_bytes is not None:
            w.limit_bytes = dst.data_mb * MB if dst.data_mb else None
        w.expires_at = _end_from_first_use(w, dst)
    if k == "in_use" and not w.is_usable_ignoring_status(now):
        return False, "would_end"
    if not v.sold and (price is not None or reprice):
        w.price = price if price is not None else dst.price
    for f in FIELDS:
        setattr(v, f, getattr(w, f))
    return True, ""


SKIP_WORDS = {"same": "already on that plan", "ended": "ended (used up or expired)", "removed": "removed by TapTap",
              "taptap": "made on TapTap — TapTap decides their plan", "in_use_stays": "in use — left on their plan",
              "would_end": "in use, and the new plan would leave them nothing — left on their plan"}


# ------------------------------------------------------------------ preview
def preview(vouchers, dst, in_use="stay", reprice=True, now=None):
    """What would happen, without changing anything."""
    from copy import copy
    now = now or timezone.now()
    out = {"to": plan_card(dst), "moved": 0, "unused": 0, "in_use": 0, "repriced": 0, "online": 0,
           "skipped": {}, "samples": [], "value_before": 0.0, "value_after": 0.0, "from": None}
    plans = {}
    for v in vouchers:
        plans[v.plan_id] = v.plan
        w = copy(v)
        before_left, before_price = v.seconds_left(now), v.price
        ok, why = change(w, dst, in_use, reprice, now)
        if not v.sold and kind(v) in ("unused", "in_use"):
            out["value_before"] += float(before_price)
            out["value_after"] += float(w.price if ok else before_price)
        if not ok:
            out["skipped"][why] = out["skipped"].get(why, 0) + 1
            continue
        out["moved"] += 1
        k = kind(v)
        out[k] += 1
        if w.price != before_price:
            out["repriced"] += 1
        if k == "in_use":
            if v.sessions.filter(status="active").exists():
                out["online"] += 1
            if len(out["samples"]) < 8:
                out["samples"].append({"code": v.code, "now": human(before_left), "after": human(w.seconds_left(now))})
    if len(plans) == 1:
        out["from"] = plan_card(next(iter(plans.values())))
    out["skipped_words"] = [{"why": k, "n": n, "text": SKIP_WORDS.get(k, k)} for k, n in out["skipped"].items()]
    out["value_before"], out["value_after"] = round(out["value_before"], 2), round(out["value_after"], 2)
    return out


# ------------------------------------------------------------------ doing it
def _speed_now(v, dst):
    """Customers of v online now get dst's speed (box: at once; MikroTik: RADIUS CoA)."""
    from .auth import _rates
    from ..models import Session
    down, up, thr = _rates(dst, v.used_bytes)
    for s in v.sessions.filter(status="active").select_related("nas"):
        try:
            if s.nas_id:
                import threading

                from apps.mikrotik.services.radius import coa
                threading.Thread(target=coa, args=(s,), kwargs={"down_kbps": down, "up_kbps": up,
                                                                "seconds": v.seconds_left()}, daemon=True).start()
            else:
                from agent import client as agent
                agent.call("hs_set_rate", ip=s.ip, down_kbps=down, up_kbps=up)
            Session.objects.filter(pk=s.pk).update(down_kbps=down, up_kbps=up, throttled=thr)
        except Exception:
            log.info("plan change: speed of %s not changed live (next login)", s.ip, exc_info=True)


def _routers_now():
    """Routers keeping copies get the new profiles now, not at the next 2-minute check."""
    try:
        from apps.mikrotik.tasks import sync_vouchers
        transaction.on_commit(lambda: sync_vouchers.delay())
    except Exception:
        log.debug("router copies follow at the next check", exc_info=True)


def apply(vouchers, dst, by="admin", in_use="stay", reprice=True, batch=None, where="page", now=None, prices=None):
    """Change the plan; returns the PlanSwap (or raises SwapError when nothing would move).
    ``prices``: {voucher pk: price} TapTap gave for codes not sold yet."""
    from ..models import PlanSwap
    from . import guard
    if in_use not in IN_USE:
        raise SwapError("Choose what happens to the vouchers in use.")
    if dst is None or dst.deleted_at:
        raise SwapError("Choose a plan that is not in the bin.")
    now = now or timezone.now()
    vouchers = list(vouchers)
    plans = {v.plan_id: v.plan for v in vouchers}
    counts = {"moved": 0, "unused": 0, "in_use": 0, "repriced": 0, "skipped": {}}
    before, moved = {}, []
    with transaction.atomic(), guard.acting(by):
        for v in vouchers:
            snap, old_plan, k = _snap(v), v.plan, kind(v)
            ok, why = change(v, dst, in_use, reprice, now, price=(prices or {}).get(v.pk))
            if not ok:
                counts["skipped"][why] = counts["skipped"].get(why, 0) + 1
                continue
            if where != "taptap":
                v.ros_extra = {**(v.ros_extra or {}), "plan_moved": now.isoformat(timespec="seconds")}
            v._guard_ok = ("plan", by)
            v.save()
            before[str(v.pk)] = snap
            counts["moved"] += 1
            counts[k] += 1
            if f"{v.price:.2f}" != snap["price"]:
                counts["repriced"] += 1
            left = v.seconds_left(now)
            guard.record(v, "plan", f"Plan {old_plan.name} → {dst.name} by {by}"
                         + (f" · price {snap['price']} → {v.price:.2f}" if f"{v.price:.2f}" != snap["price"] else "")
                         + (f" · in use: {human(left)} left" if k == "in_use" else "") + ".", by=by,
                         detail={"from": snap["plan_name"], "to": dst.name, "in_use": in_use if k == "in_use" else ""})
            moved.append(v)
        if not moved:
            words = ", ".join(f"{n} {SKIP_WORDS.get(w, w)}" for w, n in counts["skipped"].items()) or "no vouchers"
            raise SwapError(f"Nothing to move: {words}.")
        batch_before = {}
        if batch is not None:
            batch_before = {"plan": str(batch.plan_id), "plan_name": batch.plan.name, "price_each": f"{batch.price_each:.2f}"}
            batch.plan = dst
            if reprice:
                batch.price_each = dst.price
            batch.save(update_fields=["plan", "price_each", "updated"])
        else:
            settle_batches({v.batch_id for v in moved if v.batch_id})
        sw = PlanSwap.objects.create(
            batch=batch if batch is not None else (moved[0].batch if len(moved) == 1 else None),
            voucher=moved[0] if batch is None and len(moved) == 1 else None,
            from_plan=next(iter(plans.values())) if len(plans) == 1 else None,
            from_name=" + ".join(sorted({p.name for p in plans.values()}))[:60], to_plan=dst, to_name=dst.name,
            where=where, in_use=in_use, reprice=reprice, counts=counts, before=before, batch_before=batch_before, by=by[:150])
    for v in moved:
        if kind(v) == "in_use":
            _speed_now(v, dst)
    _routers_now()
    return sw


def settle_batches(batch_ids):
    """A batch whose live codes are all on one other plan now (TapTap or single changes moved them) is that plan's."""
    from ..models import Voucher, VoucherBatch
    for b in VoucherBatch.objects.filter(pk__in=[i for i in batch_ids if i]).select_related("plan"):
        live = Voucher.objects.filter(batch=b, removed_at__isnull=True).exclude(status__in=Voucher.ENDED)
        plans = set(live.values_list("plan_id", flat=True))
        if len(plans) == 1 and b.plan_id not in plans:
            b.plan_id = plans.pop()
            b.save(update_fields=["plan", "updated"])


# ------------------------------------------------------------------ undo
def can_undo(sw, now=None):
    """→ (ok, why)"""
    from ..models import PlanSwap
    now = now or timezone.now()
    if sw.undone_at:
        return False, "already undone"
    if now - sw.created > datetime.timedelta(days=UNDO_DAYS):
        return False, f"older than {UNDO_DAYS} days"
    later = PlanSwap.objects.filter(created__gt=sw.created, undone_at__isnull=True)
    if sw.batch_id and later.filter(batch_id=sw.batch_id).exists():
        return False, "this batch changed plan again since — undo that first"
    if sw.voucher_id and later.filter(voucher_id=sw.voucher_id).exists():
        return False, "this voucher changed plan again since — undo that first"
    return True, ""


def undo(sw, by="admin", now=None):
    """Put back what each voucher was, for those still on the plan the change gave them. → how many came back."""
    from ..models import Plan, Voucher
    from . import guard
    ok, why = can_undo(sw, now)
    if not ok:
        raise SwapError(f"Can't undo: {why}.")
    back = 0
    with transaction.atomic(), guard.acting(by):
        ids = list(sw.before)
        plans = {str(p.pk): p for p in Plan.all_objects.filter(pk__in={b["plan"] for b in sw.before.values()})}
        for v in Voucher.objects.select_related("plan").filter(pk__in=ids):
            b = sw.before[str(v.pk)]
            old = plans.get(b["plan"])
            if old is None or v.plan_id != sw.to_plan_id or v.is_ended or v.removed_at:
                continue
            v.plan = old
            v.limit_uptime, v.limit_bytes, v.extra_seconds = b["limit_uptime"], b["limit_bytes"], b["extra_seconds"]
            if b["expires_at"]:
                v.expires_at = datetime.datetime.fromisoformat(b["expires_at"])
            else:                                          # it started since: its end on the old plan
                v.expires_at = _end_from_first_use(v, old) if v.first_used_at else None
            if not v.sold:                                 # sold since: it keeps the price it was sold at
                from decimal import Decimal
                v.price = Decimal(b["price"])
            v.ros_extra = {**(v.ros_extra or {}), "plan_moved": timezone.now().isoformat(timespec="seconds")}
            v._guard_ok = ("plan", by)
            v.save()
            guard.record(v, "plan", f"Plan back to {old.name} (undone by {by}).", by=by,
                         detail={"from": sw.to_name, "to": old.name, "undo": str(sw.pk)})
            if v.sessions.filter(status="active").exists():
                _speed_now(v, old)
            back += 1
        if sw.batch_id and sw.batch_before and sw.batch.plan_id == sw.to_plan_id:
            old = Plan.all_objects.filter(pk=sw.batch_before.get("plan")).first()
            if old is not None:
                from decimal import Decimal
                sw.batch.plan, sw.batch.price_each = old, Decimal(sw.batch_before.get("price_each") or sw.batch.price_each)
                sw.batch.save(update_fields=["plan", "price_each", "updated"])
        sw.undone_at, sw.undone_by = timezone.now(), by[:150]
        sw.counts = {**(sw.counts or {}), "undone": back}
        sw.save(update_fields=["undone_at", "undone_by", "counts", "updated"])
    _routers_now()
    return back


# ------------------------------------------------------------------ from TapTap
def follow_taptap(v, old_plan, attrs):
    """TapTap moved a code the box made to another profile (apps/taptap/ros/menus.py): the box's rules follow —
    a code not sold yet takes the price TapTap gives (ehs-price) or the new plan's; in use, TapTap says how
    (ehs-plan-mode keep | fresh; default keep: the time left stays). Not saved here."""
    from decimal import Decimal, InvalidOperation
    dst = v.plan
    if old_plan is None or dst is None or old_plan.pk == dst.pk or v.source == "taptap":
        return False
    price = None
    try:
        if attrs.get("ehs-price") not in (None, ""):
            price = Decimal(str(attrs["ehs-price"]))
    except (InvalidOperation, ValueError):
        price = None
    mode = attrs.get("ehs-plan-mode") if attrs.get("ehs-plan-mode") in ("keep", "fresh") else "keep"
    v.plan = old_plan                                      # change() moves it itself, with the box's rules
    ok, _ = change(v, dst, in_use=mode, reprice=True, price=price)
    if not ok:
        v.plan = dst                                       # TapTap asked for this profile: it gets it anyway
    return ok
