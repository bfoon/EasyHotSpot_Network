"""Print vouchers: generate batches, sell (counter / reseller / mobile money), look up, top up."""
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from ..models import PrintTransaction, PrintVoucher, VoucherBatch, new_code


def _unique_code(length=10):
    for _ in range(30):
        c = new_code(length)
        if not PrintVoucher.objects.filter(code=c).exists():
            return c
    return new_code(length + 2)


def create_batch(*, name, kind, value, price, quantity, valid_days=None, user=None, note="", sold=False):
    with transaction.atomic():
        b = VoucherBatch.objects.create(name=name, kind=kind, value=value, price=price, quantity=quantity,
                                        valid_days=valid_days, created_by=user, note=note)
        now = timezone.now() if sold else None
        for _ in range(int(quantity)):
            for _attempt in range(5):
                try:
                    with transaction.atomic():
                        PrintVoucher.objects.create(code=_unique_code(), batch=b, kind=kind, value=value, balance=value,
                                                    price=price, valid_days=valid_days, sold=sold, sold_at=now)
                    break
                except IntegrityError:
                    continue
        if sold and price:
            _book_sale(b.vouchers.all(), channel="cash", user=user, note=f"Print vouchers: {b.name}")
    return b


def issue_from_pack(pack, *, phone="", payment=None, note=""):
    v = PrintVoucher.objects.create(code=_unique_code(), pack=pack, kind=pack.kind, value=pack.value, balance=pack.value,
                                    price=pack.price, sold=True, sold_at=timezone.now(), phone=phone, note=note[:120])
    PrintTransaction.objects.create(kind="voucher", amount=pack.price, voucher=v, note=f"Sold {pack.name}")
    return v


def _book_sale(vouchers, channel="cash", user=None, note=""):
    """Print voucher sales appear in the normal Sales report (Money → Sales)."""
    vouchers = list(vouchers)
    total = sum((v.price for v in vouchers), Decimal(0))
    if not total:
        return
    try:
        from apps.billing.models import Sale
        Sale.objects.create(channel="print" if channel == "cash" else channel, quantity=len(vouchers), amount=total,
                            created_by=user, note=note[:200])
    except Exception:
        pass
    for v in vouchers:
        PrintTransaction.objects.create(kind="voucher", amount=v.price, voucher=v, note=note[:200], created_by=user)


def mark_sold(batch, user=None):
    vs = list(batch.vouchers.filter(sold=False))
    PrintVoucher.objects.filter(pk__in=[v.pk for v in vs]).update(sold=True, sold_at=timezone.now())
    _book_sale(vs, user=user, note=f"Print vouchers: {batch.name}")
    return len(vs)


def lookup(code):
    code = (code or "").strip().upper().replace(" ", "").replace("-", "")
    if not code:
        return None
    return PrintVoucher.objects.filter(code=code).first()


def topup_user(user, amount, by=None, note=""):
    amount = Decimal(amount)
    with transaction.atomic():
        u = type(user).objects.select_for_update().get(pk=user.pk)
        u.balance += amount
        u.save(update_fields=["balance", "updated"])
        PrintTransaction.objects.create(kind="topup", amount=amount, user=u, department=u.department,
                                        note=note[:200], created_by=by)
    return u


def voucher_to_balance(user, voucher):
    """A staff member can load a (money) voucher onto their own print balance."""
    with transaction.atomic():
        v = PrintVoucher.objects.select_for_update().get(pk=voucher.pk)
        if v.kind != "credit" or not v.usable():
            raise ValueError("Only unused money vouchers can be loaded onto a balance")
        amount = v.balance
        v.balance = Decimal(0)
        v.last_used = v.first_used = timezone.now()
        v.save()
        u = topup_user(user, amount, note=f"Voucher {v.code}")
    return u, amount
