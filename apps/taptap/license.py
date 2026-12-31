"""
What TapTap lets this box use — modules, the TapTap relay, the terminal level — and orders for paid modules.

TapTap sends the box its license in the answer to every check-in (apps/taptap/fleet.py): for every module whether it is
included, paid (until when, with a few grace days after) or not offered, what it does unpaid (locked, or working on the
box with the TapTap relay only when paid), its price and free trial, and the terminal level (basic, Linux tools,
root shell). The box keeps the last one it got, and judges the dates itself: a box that cannot reach TapTap keeps
every paid month until it ends — and no longer.

A box that never got a license (TapTap without this feature, or never reached) works exactly as before: everything
is allowed. A module TapTap does not list is allowed too.

Orders: System › Modules → Subscribe (a month or a year, Wave or a payment by hand with its transaction id) or Try it
free. The order is sent at once; TapTap answers with its price, the Wave link (a QR code on the page) or what it waits
for, and the module turns on when the payment is confirmed.
"""
import datetime
import logging

from django.core.cache import cache
from django.utils import timezone
from django.utils.dateparse import parse_datetime

log = logging.getLogger("ehs.taptap.license")

USABLE = {"on", "paid", "trial", "grace"}
CACHE_KEY = "ehs:license"
SHELL_LEVELS = ("basic", "tools", "root")
METHODS = [("wave", "Wave"), ("qmoney", "QMoney"), ("afrimoney", "Afrimoney"), ("cash", "Cash"), ("bank", "Bank transfer")]


def raw():
    """The license as TapTap last sent it ({} when never)."""
    hit = cache.get(CACHE_KEY)
    if hit is not None:
        return hit
    try:
        from .models import FleetCheckin
        fc = FleetCheckin.objects.filter().only("license").first()
        lic = fc.license if fc and isinstance(fc.license, dict) else {}
    except Exception:                       # during migrate / before the table exists
        lic = {}
    try:
        cache.set(CACHE_KEY, lic, 15)
    except Exception:
        pass
    return lic


def invalidate():
    try:
        cache.delete(CACHE_KEY)
    except Exception:
        pass


def _dt(v):
    if not v:
        return None
    try:
        d = parse_datetime(str(v))
    except ValueError:
        return None
    if d is not None and timezone.is_naive(d):
        d = timezone.make_aware(d, datetime.timezone.utc)
    return d


def effective(e, now=None):
    """One module's entry, with its dates judged now (the license may be days old)."""
    now = now or timezone.now()
    e = dict(e or {})
    state = e.get("state") or "on"
    until, grace_until = _dt(e.get("until")), _dt(e.get("grace_until"))
    grace = datetime.timedelta(days=int(e.get("grace_days") or 0))
    if state in ("paid", "trial", "on") and until and now > until:
        state = "grace" if (e.get("access") == "paid" and now < until + grace) else "unpaid"
        if state == "grace":
            grace_until = until + grace
    elif state == "grace" and grace_until and now > grace_until:
        state = "unpaid"
    e["state"] = state
    e["grace_until"] = grace_until.isoformat() if grace_until else None
    local = state == "unpaid" and e.get("unpaid") == "local" and e.get("kind", "module") == "module"
    e["use"] = state in USABLE or local
    e["relay"] = state in USABLE
    e["local_only"] = local
    e["days_left"] = max(0, (until - now).days) if until and state in ("paid", "trial", "on") else None
    return e


def entry(key):
    """The module's entry, or None when TapTap says nothing about it (then it is allowed)."""
    lic = raw()
    e = (lic.get("modules") or {}).get(key) if lic else None
    return effective(e) if isinstance(e, dict) else None


def allowed(key):
    e = entry(key)
    return True if e is None else bool(e["use"])


def relay_allowed(key):
    """(True, '') or (False, why) — may this module reach other places through the TapTap relay?"""
    e = entry(key)
    if e is None or e["relay"]:
        return True, ""
    if e["state"] == "off":
        return False, f"{e.get('label') or key} is not available on this box: {e.get('why') or 'TapTap switched it off'}."
    return False, (f"The TapTap relay for {e.get('label') or key} needs a subscription — System › Modules › Subscribe. "
                   "Your own relay works without one.")


def default_on(key):
    """TapTap's "on by default" (True / False), or None when the box decides."""
    e = entry(key)
    return e.get("default_on") if e is not None else None


def shell_level():
    """basic, tools or root — the terminal level this box's subscription allows (no license: basic)."""
    lic = raw()
    mods = lic.get("modules") or {}
    if not lic:
        return "basic"
    for key, level in (("shell_root", "root"), ("shell_tools", "tools")):
        e = mods.get(key)
        if isinstance(e, dict) and effective(e)["state"] in USABLE:
            return level
    return "basic"


def catalog(module_list):
    """The box's modules with TapTap's word on each — for System › Modules."""
    out = []
    for m in module_list:
        e = entry(m["key"])
        out.append(dict(m, lic=e))
    return out


def extras():
    """Things TapTap sells that are not box modules (the terminal levels)."""
    from apps.core.modules import BY_KEY
    rows = []
    for key, e in sorted((raw().get("modules") or {}).items()):
        if key in BY_KEY or not isinstance(e, dict) or e.get("access") == "off":
            continue
        lic = effective(e)
        if key == "shell_tools" and shell_level() == "root" and not lic["use"]:
            lic.update(use=True, included_with="the root shell")      # the root shell includes the Linux tools
        rows.append(dict(key=key, label=e.get("label") or key, icon=e.get("icon") or "bi-box",
                         desc=e.get("pitch") or "", lic=lic))
    return rows


def summary():
    """For the Modules page header: when TapTap last spoke, and whether payments by Wave are open."""
    from .models import FleetCheckin
    fc = FleetCheckin.objects.filter().first()
    lic = raw()
    return {"has": bool(lic), "at": fc.license_at if fc else None, "wave": bool(lic.get("wave")),
            "shell": shell_level(), "linked_fleet": bool(fc and fc.enabled)}


# ---------------------------------------------------------------- orders
def order(module, period, method="wave", reference="", phone="", user=None):
    """A new order (sent with the next check-in, which starts at once). → the order."""
    from apps.core.modules import BY_KEY

    from .models import ModuleOrder
    e = entry(module)
    if e is None or e.get("access") != "paid":
        raise ValueError("This module is not sold by TapTap — nothing to pay.")
    if period == "trial":
        if not e.get("trial"):
            raise ValueError("No free trial for this module (or it was used already).")
        method = "taptap"
    elif period not in ("month", "year"):
        raise ValueError("A month or a year.")
    elif method not in dict(METHODS):
        raise ValueError("Choose how you pay.")
    elif method == "wave" and not raw().get("wave"):
        raise ValueError("TapTap does not take Wave right now — choose another way to pay.")
    elif method != "wave" and not reference.strip():
        raise ValueError("Give the transaction id of your payment, so TapTap can find it.")
    if ModuleOrder.objects.filter(module=module, status__in=("queued", "pending"), cancel=False).exists():
        raise ValueError("An order for this module is waiting already — pay it or cancel it first.")
    label = (BY_KEY.get(module) or {}).get("label") or e.get("label") or module
    o = ModuleOrder.objects.create(module=module, label=label, period=period, method=method,
                                   reference=reference.strip()[:120], phone=phone.strip()[:40],
                                   by=user.get_username() if user else "")
    _send_soon()
    return o


def add_reference(o, reference, phone=""):
    if o.status not in ("queued", "pending") or o.method == "wave":
        raise ValueError("This order does not wait for a transaction id.")
    o.reference, o.phone, o.synced = reference.strip()[:120], (phone or o.phone).strip()[:40], False
    o.save(update_fields=["reference", "phone", "synced", "updated"])
    _send_soon()


def cancel(o):
    if o.status not in ("queued", "pending"):
        raise ValueError("Only an order that waits can be cancelled.")
    if o.status == "queued" and not o.ref:
        o.status = "cancelled"
    o.cancel, o.synced = True, False
    o.save(update_fields=["status", "cancel", "synced", "updated"])
    _send_soon()


def _send_soon():
    try:
        from .tasks import fleet_checkin_now
        fleet_checkin_now.delay()
    except Exception:
        log.debug("fleet check-in now", exc_info=True)


def outbox():
    """Orders TapTap does not have as they are now — they travel with the check-in."""
    from .models import ModuleOrder
    out = []
    for o in ModuleOrder.objects.filter(synced=False).exclude(status="cancelled", ref="")[:20]:
        out.append({"id": str(o.pk), "module": o.module, "period": o.period, "method": o.method,
                    "reference": o.reference, "phone": o.phone, "by": o.by, "cancel": o.cancel})
    return out


def absorb(answer):
    """TapTap's answer: the license, the approved update, and how each order stands."""
    from .models import FleetCheckin, ModuleOrder
    now = timezone.now()
    lic, upd = answer.get("license"), answer.get("updates")
    fields = {}
    if isinstance(lic, dict) and isinstance(lic.get("modules"), dict):
        fields.update(license=lic, license_at=now)
    if isinstance(upd, dict):
        fields["updates"] = upd
    old_target = None
    if fields:
        fc = FleetCheckin.objects.filter().first()
        if fc is not None:
            old_target = ((fc.updates or {}).get("target") or {}).get("sha")
            for k, v in fields.items():
                setattr(fc, k, v)
            fc.save(update_fields=list(fields) + ["updated"])
        invalidate()
        from apps.core.modules import invalidate as modules_changed
        modules_changed()
        try:
            from apps.core.gate import license_came
            license_came()
        except Exception:                       # the answer counts, whatever a wish does
            log.exception("trials of a new box")
    paid_now = []
    for row in answer.get("orders") or []:
        if not isinstance(row, dict):
            continue
        o = ModuleOrder.objects.filter(pk__in=_uuids([row.get("id")])).first()
        if o is None:
            continue
        st = row.get("status") if row.get("status") in ("pending", "paid", "rejected", "cancelled") else o.status
        o.status, o.ref = st, str(row.get("ref") or o.ref)[:16]
        o.amount, o.currency = str(row.get("amount") or o.amount)[:20], str(row.get("currency") or o.currency)[:3]
        o.pay_url = str(row.get("pay_url") or "")[:500] if str(row.get("pay_url") or "").startswith("https://") else o.pay_url
        o.note = str(row.get("note") or "")[:300]
        o.starts, o.ends = _dt(row.get("starts")) or o.starts, _dt(row.get("ends")) or o.ends
        if not o.cancel or st == "cancelled":
            o.synced = True
        if st == "paid" and not o.told:
            o.told = True
            paid_now.append(o)
        o.save()
    for o in paid_now:
        _paid(o)
    new_target = ((fields.get("updates") or {}).get("target") or {}).get("sha") if "updates" in fields else old_target
    return {"target_changed": bool(new_target and new_target != old_target)}


def _paid(o):
    """Paid: switch the module on (the owner ordered it to use it) and tell the admins."""
    from apps.core.models import Module
    from apps.core.modules import BY_KEY, invalidate as modules_changed
    if o.module in BY_KEY:
        row = Module.objects.filter(key=o.module).first()
        if row is None or not row.enabled:
            Module.objects.update_or_create(key=o.module, defaults={"enabled": True})
            modules_changed()
            if BY_KEY[o.module].get("service"):
                try:
                    from apps.core.services.apply import recheck_dirty
                    recheck_dirty()
                except Exception:
                    log.debug("recheck", exc_info=True)
    try:
        from apps.monitoring.services import notify
        until = f" until {timezone.localtime(o.ends):%d %b %Y}" if o.ends else ""
        notify("info", "taptap", f"{o.label or o.module} is on{until}",
               f"TapTap confirmed the payment ({o.ref}). {'Press Apply to start its service.' if (BY_KEY.get(o.module) or {}).get('service') else ''}".strip(),
               dedupe_minutes=0)
    except Exception:
        log.debug("notify paid", exc_info=True)


def _uuids(values):
    import uuid
    out = []
    for v in values:
        try:
            out.append(uuid.UUID(str(v)))
        except (TypeError, ValueError):
            continue
    return out


def pay_qr(url):
    """A QR code (data: URL) for a Wave payment link — scan it with the phone that pays."""
    try:
        import base64
        import io

        import qrcode
        img = qrcode.make(url, box_size=6, border=2)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return ""
