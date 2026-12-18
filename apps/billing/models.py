import secrets

from django.conf import settings
from django.db import models, transaction
from django.db.models import F

from apps.core.models import BaseModel


class Reseller(BaseModel):
    name = models.CharField(max_length=100)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    location = models.CharField(max_length=120, blank=True)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="Login for the reseller portal")
    discount_pct = models.DecimalField(max_digits=5, decimal_places=2, default=10,
                                       verbose_name="Discount %", help_text="Reseller buys vouchers at price minus this %")
    balance = models.DecimalField(max_digits=12, decimal_places=2, default=0, editable=False)
    credit_limit = models.DecimalField(max_digits=12, decimal_places=2, default=0,
                                       help_text="How far the wallet may go negative")
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def cost_for(self, price, qty=1):
        from decimal import Decimal
        return (Decimal(price) * qty * (Decimal(100) - self.discount_pct) / Decimal(100)).quantize(Decimal("0.01"))

    def charge(self, amount, kind, reference="", user=None, note=""):
        """Atomic wallet movement. Positive = top-up, negative = purchase."""
        with transaction.atomic():
            me = Reseller.objects.select_for_update().get(pk=self.pk)
            if amount < 0 and me.balance + amount < -me.credit_limit:
                raise ValueError(f"Insufficient balance ({me.balance} {settings.CURRENCY}, credit {me.credit_limit})")
            Reseller.objects.filter(pk=self.pk).update(balance=F("balance") + amount)
            WalletTransaction.objects.create(reseller=self, amount=amount, kind=kind, reference=reference,
                                             created_by=user, note=note)
        self.refresh_from_db(fields=["balance"])
        return self.balance


class WalletTransaction(BaseModel):
    KINDS = [("topup", "Top-up"), ("purchase", "Voucher purchase"), ("refund", "Refund"), ("adjust", "Adjustment")]
    reseller = models.ForeignKey(Reseller, on_delete=models.CASCADE, related_name="transactions")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    kind = models.CharField(max_length=10, choices=KINDS)
    reference = models.CharField(max_length=80, blank=True)
    note = models.CharField(max_length=200, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-created"]


def plan_label():
    """The plan a sale or payment was for — its name now, or the name kept when the plan was deleted."""
    from django.db.models import Value
    from django.db.models.functions import Coalesce, NullIf
    return Coalesce("plan__name", NullIf("plan_name", Value("")))


class Sale(BaseModel):
    CHANNELS = [("cash", "Cash / shop"), ("reseller", "Reseller"), ("online", "Mobile money (portal)"),
                ("member", "Member renewal"), ("admin", "Admin"),
                ("print", "Print vouchers")]
    channel = models.CharField(max_length=10, choices=CHANNELS, default="cash")
    plan = models.ForeignKey("hotspot.Plan", null=True, on_delete=models.SET_NULL)
    plan_name = models.CharField(max_length=60, blank=True, help_text="The plan's name, kept when the plan is deleted")
    voucher = models.ForeignKey("hotspot.Voucher", null=True, blank=True, on_delete=models.SET_NULL)
    batch = models.ForeignKey("hotspot.VoucherBatch", null=True, blank=True, on_delete=models.SET_NULL)
    quantity = models.PositiveIntegerField(default=1)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    reseller = models.ForeignKey(Reseller, null=True, blank=True, on_delete=models.SET_NULL)
    payment = models.ForeignKey("billing.Payment", null=True, blank=True, on_delete=models.SET_NULL)
    network = models.ForeignKey("network.Network", null=True, blank=True, on_delete=models.SET_NULL)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-created"]


class PaymentGateway(BaseModel):
    KINDS = [("sandbox", "Sandbox (testing — auto-approves)"), ("wave", "Wave"), ("modempay", "ModemPay"),
             ("webhook", "Generic webhook / custom provider")]
    kind = models.CharField(max_length=12, choices=KINDS, default="sandbox")
    name = models.CharField(max_length=60, default="Mobile money")
    enabled = models.BooleanField(default=True)
    api_key = models.CharField(max_length=300, blank=True, verbose_name="API key")
    api_secret = models.CharField(max_length=300, blank=True, verbose_name="API secret")
    webhook_secret = models.CharField(max_length=300, blank=True)
    merchant_id = models.CharField(max_length=120, blank=True)
    api_base = models.URLField(blank=True, help_text="Override the provider API base URL")
    public_base_url = models.URLField(blank=True, help_text="Public URL of this box for callbacks (if reachable)")

    def __str__(self):
        return f"{self.name} ({self.get_kind_display()})"


class Payment(BaseModel):
    STATUS = [("pending", "Pending"), ("paid", "Paid"), ("failed", "Failed"), ("expired", "Expired")]
    gateway = models.ForeignKey(PaymentGateway, on_delete=models.PROTECT)
    plan = models.ForeignKey("hotspot.Plan", null=True, blank=True, on_delete=models.SET_NULL)
    plan_name = models.CharField(max_length=60, blank=True, help_text="The plan's name, kept when the plan is deleted")
    print_pack = models.ForeignKey("printing.PrintPack", null=True, blank=True, on_delete=models.PROTECT)
    print_voucher = models.ForeignKey("printing.PrintVoucher", null=True, blank=True, on_delete=models.SET_NULL,
                                      related_name="+")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    phone = models.CharField(max_length=30, blank=True)
    reference = models.CharField(max_length=40, unique=True)
    provider_ref = models.CharField(max_length=120, blank=True)
    checkout_url = models.URLField(max_length=600, blank=True)
    status = models.CharField(max_length=8, choices=STATUS, default="pending", db_index=True)
    client_ip = models.GenericIPAddressField(null=True, blank=True)
    client_mac = models.CharField(max_length=17, blank=True)
    voucher = models.OneToOneField("hotspot.Voucher", null=True, blank=True, on_delete=models.SET_NULL)
    paid_at = models.DateTimeField(null=True, blank=True)
    raw = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created"]

    @staticmethod
    def new_reference():
        return "EHS" + secrets.token_hex(6).upper()

    def __str__(self):
        return self.reference
