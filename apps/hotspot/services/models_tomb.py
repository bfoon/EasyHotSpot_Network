"""Codes that may not be handed out again: live ones, and used ones that were deleted (the guard's tombstones)."""


def taken(codes):
    from ..models import Voucher, VoucherEvent
    codes = set(codes)
    if not codes:
        return set()
    return (set(Voucher.objects.filter(code__in=codes).values_list("code", flat=True)) |
            set(VoucherEvent.objects.filter(code__in=codes, kind="deleted").values_list("code", flat=True)))
