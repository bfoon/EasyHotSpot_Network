"""What happens when a voucher is scanned. Two steps, as at any till: ``look`` says what this voucher is and what to ask
for, ``take`` books it. ``take`` locks the voucher's row, so two phones scanning the same code at the same moment can
never both have it, and carries the scan's own number, so an answer lost on a bad line can simply be asked for again."""
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import ALPHABET, FileVoucher, Redemption, check_letter

METHODS = [("cash", "Cash"), ("wave", "Wave"), ("qmoney", "QMoney"), ("afrimoney", "Afrimoney"), ("card", "Card"), ("other", "Other")]
CENT = Decimal("0.01")
UNDO_MINUTES = 10


class RedeemError(ValueError):
    def __init__(self, text, code="no", voucher=None):
        super().__init__(text)
        self.code, self.voucher = code, voucher


def code_of(text):
    """The code in whatever was scanned or typed: a code, a link that ends in one, or EHSV:CODE."""
    t = str(text or "").strip()[:500]
    m = re.search(r"/v/([A-Za-z0-9-]{3,32})/?(?:[?#].*)?$", t) or re.match(r"(?i)^EHSV:([A-Za-z0-9-]{3,32})$", t)
    t = m.group(1) if m else t
    t = re.sub(r"\s+", "", t).upper()
    plain = t.replace("-", "")
    if len(plain) == 12 and re.fullmatch(r"[0-9A-Z]{4}-?[0-9A-Z]{4}-?[0-9A-Z]{4}", t):
        return plain
    return t if re.fullmatch(r"[A-Z0-9-]{3,32}", t) else ""


def number(v, what="amount"):
    try:
        d = Decimal(str("" if v is None else v).replace(",", "").strip() or "0")
    except (InvalidOperation, ValueError):
        raise RedeemError(f"That {what} is not a number.", "number") from None
    if not d.is_finite() or d < 0 or d > Decimal("99999999"):
        raise RedeemError(f"That {what} is not possible.", "number")
    return d.quantize(CENT, ROUND_HALF_UP)


def find(text, lock=False):
    code = code_of(text)
    if not code:
        raise RedeemError("This is not one of our vouchers.", "unknown")
    qs = FileVoucher.objects.select_for_update(of=("self",)) if lock else FileVoucher.objects
    v = qs.select_related("campaign").filter(code=code).first()
    if v is None:
        if len(code) == 12 and all(c in ALPHABET for c in code) and check_letter(code[:11]) != code[11]:
            raise RedeemError("One letter of this code is wrong. Read it again.", "typo")
        raise RedeemError("This voucher does not exist.", "unknown")
    return v


def _allowed(v, partner):
    """Why this voucher can not be used here and now; nothing when it can."""
    c, now = v.campaign, timezone.now()
    when = lambda d: timezone.localtime(d).strftime("%d %b %Y, %H:%M")      # noqa: E731
    if v.status == "void":
        raise RedeemError("This voucher was cancelled.", "void", v)
    if v.status == "used":
        last = v.redemptions.filter(undone_at=None).select_related("partner").first()
        # another place's name is told only to the box, not to a partner
        where = f" at {last.partner}" if last and last.partner and partner in (None, last.partner) else ""
        raise RedeemError(f"Already used{where}{' on ' + when(last.created) if last else ''}.", "used", v)
    if not c.active:
        raise RedeemError("These vouchers are stopped at the moment.", "stopped", v)
    if partner is not None and c.partners.exists() and not c.partners.filter(pk=partner.pk).exists():
        raise RedeemError("This voucher is for another place.", "elsewhere", v)
    if c.starts and c.starts > now:
        raise RedeemError(f"This voucher starts on {when(c.starts)}.", "early", v)
    if v.expired:
        raise RedeemError(f"This voucher ended on {when(v.ends)}.", "expired", v)


def describe(v):
    c = v.campaign
    return {"code": v.nice, "campaign": c.name, "kind": c.kind, "icon": c.icon, "rule": c.rule, "gives": c.gives, "terms": c.terms,
            "holder": "" if v.holder == "Everyone" else v.holder, "label": v.label, "state": v.state, "state_label": v.state_label, "left": str(v.left), "left_text": v.left_text,
            "start": str(v.start), "unit": c.unit, "whole": c.whole, "percent": c.percent, "amount": str(c.amount), "cap": str(c.cap),
            "min_bill": str(c.min_bill), "reward": c.reward, "due": "0" if v.paid else str(v.price),
            "ends": v.ends.isoformat() if v.ends else None, "event_at": c.event_at.isoformat() if c.event_at else None, "venue": c.venue,
            "currency": settings.CURRENCY}


def look(text, partner=None):
    v = find(text)
    _allowed(v, partner)
    d = describe(v)
    # what the till has to type: an amount of money, a number of units, the bill, or nothing
    d["ask"] = {"money": "" if v.campaign.whole else "money", "units": "" if v.campaign.whole else "units", "discount": "bill"}.get(v.campaign.rule, "")
    if v.campaign.rule == "stamps":
        d["next"] = "reward" if v.left + 1 >= v.campaign.amount else "stamp"
    return d


def _work_out(v, amount, bill):
    """→ taken, left afterwards, bill, money off, value given, reward?"""
    c = v.campaign
    if c.rule == "stamps":
        done = v.left + 1 >= c.amount
        return Decimal(1), v.left + 1, Decimal(0), Decimal(0), Decimal(0), done
    if c.rule == "discount":
        b = number(bill, "bill")
        if b <= 0:
            raise RedeemError("Type the customer's bill first.", "bill", v)
        if b < c.min_bill:
            raise RedeemError(f"The bill must be at least {settings.CURRENCY} {c.min_bill:,.2f}.", "min_bill", v)
        off = (b * c.amount / 100).quantize(CENT, ROUND_HALF_UP) if c.percent else c.amount
        if c.cap and c.percent:
            off = min(off, c.cap)
        off = min(off, b)
        return Decimal(1), v.left - 1, b, off, off, False
    if c.rule == "entry":
        n = number(amount or 1, "number")
        if n < 1 or n % 1:
            raise RedeemError("Choose a whole number.", "number", v)
    else:
        n = v.left if c.whole else number(amount)
        if n <= 0:
            raise RedeemError("Type how much is taken.", "amount", v)
    if n > v.left:
        raise RedeemError(f"Only {v.left_text} left on this voucher.", "too_much", v)
    value = n if c.rule == "money" else n * c.unit_price if c.rule == "units" else n * c.unit_price
    return n, v.left - n, Decimal(0), Decimal(0), value.quantize(CENT, ROUND_HALF_UP), False


def take(text, *, ref, partner=None, till=None, by="", amount=None, bill=None, method="", via="network", ip=""):
    """→ (Redemption, new?)."""
    ref = str(ref or "")[:64]
    if len(ref) < 8:
        raise RedeemError("The scan has no number.", "ref")
    old = _again(ref, partner)
    if old:
        return old, False
    if method and method not in dict(METHODS):
        method = "other"
    try:
        with transaction.atomic():
            v = find(text, lock=True)
            old = _again(ref, partner)                        # the same scan arrived twice at once: the first one won
            if old:
                return old, False
            _allowed(v, partner)
            c = v.campaign
            taken, left, b, off, value, done = _work_out(v, amount, bill)
            collected = Decimal(0) if v.paid else v.price
            if collected and not method:
                raise RedeemError(f"Collect {settings.CURRENCY} {collected:,.2f} first and choose how it was paid.", "pay", v)
            r = Redemption.objects.create(
                voucher=v, partner=partner, till=till, by=by[:150], ref=ref, taken=taken, left=left, was_status=v.status, was_first=v.first_at,
                was_paid=v.paid, was_left=v.left, bill=b, off=off, collected=collected, method=method if collected or b else "",
                # what the voucher gave is paid back to the partner; what they collected for us goes the other way
                owed=(value if c.we_pay and partner else Decimal(0)) - (collected if partner else Decimal(0)), reward=done, via=via, ip=ip[:45])
            v.left, v.last_at, v.first_at, v.paid = left, r.created, v.first_at or r.created, True
            v.status = ("used" if done else "part") if c.rule == "stamps" else "used" if left <= 0 else "part"
            v.save(update_fields=["left", "last_at", "first_at", "paid", "status", "updated"])
    except IntegrityError:
        old = _again(ref, partner)
        if not old:
            raise
        return old, False
    return r, True


def _again(ref, partner):
    old = Redemption.objects.select_related("voucher__campaign", "partner", "till").filter(ref=ref).first()
    if old and old.partner_id != (partner.pk if partner else None):
        raise RedeemError("This scan's number was used by someone else. Scan again.", "ref")
    return old


def undo(r, by, partner=None):
    """A mistake at the till. Only the voucher's last scan: earlier ones are part of what followed."""
    with transaction.atomic():
        v = FileVoucher.objects.select_for_update(of=("self",)).select_related("campaign").get(pk=r.voucher_id)
        r.refresh_from_db()
        if r.undone_at:
            return r
        if partner is not None:
            if r.partner_id != partner.pk or not partner.can_undo:
                raise RedeemError("Only the box can take this back.", "undo")
            if timezone.now() - r.created > timezone.timedelta(minutes=UNDO_MINUTES):
                raise RedeemError(f"More than {UNDO_MINUTES} minutes ago: ask the voucher's owner to take it back.", "late")
        if v.redemptions.filter(undone_at=None, created__gt=r.created).exists():
            raise RedeemError("The voucher was scanned again after this. Take the newer scan back first.", "newer")
        v.left, v.first_at, v.paid = r.was_left, r.was_first, r.was_paid
        if v.status != "void":
            v.status = r.was_status
        v.save(update_fields=["left", "first_at", "paid", "status", "updated"])
        r.undone_at, r.undone_by = timezone.now(), by[:150]
        r.save(update_fields=["undone_at", "undone_by", "updated"])
    return r


def receipt(r):
    v, c = r.voucher, r.voucher.campaign
    said = {"money": f"{settings.CURRENCY} {r.taken:,.2f} taken", "discount": f"{settings.CURRENCY} {r.off:,.2f} off",
            "stamps": f"Card full: {c.reward or 'reward'}!" if r.reward else f"Stamp {int(r.left)} of {int(c.amount)}"}.get(c.rule, f"{c.say(r.taken)} taken")
    if c.rule == "entry" and c.kind == "show":
        said = "Welcome in" if r.taken == 1 else f"{int(r.taken)} people in"
    return {"id": str(r.pk), "ref": r.ref, "said": said, "campaign": c.name, "kind": c.kind, "icon": c.icon, "code": v.nice, "holder": "" if v.holder == "Everyone" else v.holder, "label": v.label,
            "taken": str(r.taken), "left_text": "" if c.rule in ("stamps",) else c.say(r.left), "done": r.left <= 0 or r.reward, "reward": r.reward, "bill": str(r.bill), "off": str(r.off),
            "to_pay": str(r.bill - r.off), "collected": str(r.collected), "method": dict(METHODS).get(r.method, ""), "at": r.created.isoformat(),
            "till": r.till.name if r.till else r.by, "undone": bool(r.undone_at), "currency": settings.CURRENCY}
