from django.db import IntegrityError, transaction
from django.utils import timezone

from ..models import HotspotSettings, Voucher, VoucherBatch


def create_batch(*, plan, quantity, name="", user=None, reseller=None, price_each=None, note="", length=None,
                 mark_sold=False, router=None):
    if quantity < 1 or quantity > 20000:
        raise ValueError("Quantity must be between 1 and 20 000")
    hs = HotspotSettings.get()
    price_each = plan.price if price_each is None else price_each
    with transaction.atomic():
        batch = VoucherBatch.objects.create(
            name=name or f"{plan.name} {timezone.localtime():%d %b %H:%M}", plan=plan, quantity=quantity,
            price_each=price_each, reseller=reseller, created_by=user, note=note, router=router)
        codes = set()
        existing = set()
        attempts = 0
        while len(codes) < quantity:
            attempts += 1
            if attempts > quantity * 20:
                raise ValueError("Code space exhausted — increase code length")
            c = hs.new_code(length)
            if c in codes:
                continue
            codes.add(c)
        from .models_tomb import taken
        existing = taken(codes)                       # live codes, and used codes that were deleted (tombstones)
        codes -= existing
        while len(codes) < quantity:
            c = hs.new_code(length)
            if c not in existing and not taken({c}):
                codes.add(c)
        now = timezone.now()
        Voucher.objects.bulk_create([
            Voucher(code=c, plan=plan, batch=batch, price=price_each, reseller=reseller,
                    sold=mark_sold, sold_at=now if mark_sold else None) for c in codes
        ])
    from apps.taptap.outbox import vouchers_changed
    vouchers_changed("batch made on the box")     # bulk_create sends no signals: tell TapTap here
    return batch


def single_voucher(plan, *, reseller=None, phone="", note="", sold=True):
    hs = HotspotSettings.get()
    from .models_tomb import taken
    for _ in range(20):
        code = hs.new_code()
        if taken({code}):
            continue
        try:
            return Voucher.objects.create(code=code, plan=plan, price=plan.price, reseller=reseller,
                                          customer_phone=phone, note=note, sold=sold,
                                          sold_at=timezone.now() if sold else None)
        except IntegrityError:
            continue
    raise ValueError("Could not generate a unique code")
