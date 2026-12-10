import logging

from django.db import transaction
from django.utils import timezone

from ..models import Payment, Sale
from .gateways import adapter_for

log = logging.getLogger("ehs.sales")


def reseller_buy_batch(reseller, plan, quantity, user=None):
    from apps.hotspot.services.vouchers import create_batch
    cost = reseller.cost_for(plan.price, quantity)
    with transaction.atomic():
        reseller.charge(-cost, "purchase", reference=f"{quantity}x{plan.name}", user=user)
        batch = create_batch(plan=plan, quantity=quantity, user=user, reseller=reseller,
                             name=f"{reseller.name} · {plan.name}", mark_sold=True)
        Sale.objects.create(channel="reseller", plan=plan, batch=batch, quantity=quantity, amount=cost,
                            reseller=reseller, created_by=user)
    return batch


def record_cash_batch(batch, user=None):
    Sale.objects.create(channel="cash", plan=batch.plan, batch=batch, quantity=batch.quantity,
                        amount=batch.price_each * batch.quantity, created_by=user)
    batch.vouchers.update(sold=True, sold_at=timezone.now())


def start_payment(gateway, plan, *, phone="", ip=None, mac="", return_url=""):
    p = Payment.objects.create(gateway=gateway, plan=plan, amount=plan.price, phone=phone,
                               reference=Payment.new_reference(), client_ip=ip, client_mac=mac)
    res = adapter_for(gateway).initiate(p, return_url)
    p.checkout_url = res.get("checkout_url") or ""
    p.provider_ref = res.get("provider_ref") or ""
    p.raw = {"initiate": res}
    p.save()
    return p, res


def start_print_payment(gateway, pack, *, phone="", ip=None, return_url=""):
    p = Payment.objects.create(gateway=gateway, print_pack=pack, amount=pack.price, phone=phone,
                               reference=Payment.new_reference(), client_ip=ip)
    res = adapter_for(gateway).initiate(p, return_url)
    p.checkout_url = res.get("checkout_url") or ""
    p.provider_ref = res.get("provider_ref") or ""
    p.raw = {"initiate": res}
    p.save()
    return p, res


def _complete_print(payment):
    from apps.printing.services.vouchers import issue_from_pack
    with transaction.atomic():
        p = Payment.objects.select_for_update().get(pk=payment.pk)
        if p.status == "paid" and p.print_voucher_id:
            return p
        v = issue_from_pack(p.print_pack, phone=p.phone, payment=p, note=f"Online {p.reference}")
        p.status, p.paid_at, p.print_voucher = "paid", timezone.now(), v
        p.save()
        Sale.objects.create(channel="print", amount=p.amount, payment=p, note=f"Print voucher {p.print_pack.name}")
    return p


def complete_payment(payment):
    """Idempotent: mark paid, issue the voucher, book the sale, log the client in."""
    from apps.hotspot.services.auth import LoginError, login_voucher
    from apps.hotspot.services.vouchers import single_voucher
    if payment.print_pack_id:
        return _complete_print(payment)
    if (payment.raw or {}).get("print_order"):        # Print near you: held until the print is collected
        from apps.printing.services.market import payment_paid
        return payment_paid(payment)
    with transaction.atomic():
        p = Payment.objects.select_for_update().get(pk=payment.pk)
        if p.status == "paid" and p.voucher_id:
            return p
        v = single_voucher(p.plan, phone=p.phone, note=f"Online {p.reference}")
        p.status, p.paid_at, p.voucher = "paid", timezone.now(), v
        p.save()
        Sale.objects.create(channel="online", plan=p.plan, voucher=v, amount=p.amount, payment=p)
    if p.client_ip:
        try:
            login_voucher(v.code, p.client_ip, p.client_mac)
        except LoginError as exc:
            log.info("auto-login after payment failed: %s", exc)
    return p


def refresh_payment(p):
    if p.status != "pending":
        return p
    try:
        st = adapter_for(p.gateway).check(p)
    except Exception as exc:  # network down etc.
        log.warning("payment check %s: %s", p.reference, exc)
        return p
    if st == "paid":
        return complete_payment(p)
    if st == "failed" or (timezone.now() - p.created).total_seconds() > 3600:
        p.status = "failed" if st == "failed" else "expired"
        p.save(update_fields=["status", "updated"])
    return p
