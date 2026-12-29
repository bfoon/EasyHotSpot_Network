"""File vouchers: vouchers for anything but the Wi-Fi — fuel, discounts, promotions, shows, meals, gifts, loyalty.

A *campaign* says what its vouchers do (its rule), a *partner* is a place that accepts them, a *till* is one phone of
that partner with the partner app, and every accepted scan is a *redemption*. Money: ``owed`` on a redemption is what
the box's owner owes the partner for it (minus: the partner collected money for the owner)."""
import secrets
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel

ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"            # no 0/O, 1/I: people type these from paper


class FileVoucherSettings(SingletonModel):
    public = models.BooleanField(default=False, help_text="Partners outside the office reach the box through TapTap's relay")
    public_url = models.CharField(max_length=200, blank=True)          # pages and web app, where TapTap has a domain for it
    public_api = models.CharField(max_length=200, blank=True)          # always https on TapTap's own address
    public_note = models.CharField(max_length=300, blank=True)
    home_url = models.CharField(max_length=200, blank=True, help_text="Address of this box on the office network, for the partner app")
    signer = models.TextField(blank=True, help_text="Key the partner app is signed with (encrypted)")

    class Meta:
        verbose_name = "File vouchers settings"


class Partner(BaseModel):
    name = models.CharField(max_length=80)
    trade = models.CharField(max_length=60, blank=True, help_text="Fuel station, shop, cinema…")
    contact = models.CharField(max_length=80, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    email = models.EmailField(blank=True)
    place = models.CharField(max_length=160, blank=True)
    color = models.CharField(max_length=7, default="#0b7a4b")
    logo = models.TextField(blank=True, help_text="Small PNG as data, shown in their app")
    active = models.BooleanField(default=True)
    can_undo = models.BooleanField(default=True, verbose_name="May take back a scan",
                                   help_text="Within ten minutes, for a mistake at the till")
    max_tills = models.PositiveSmallIntegerField(default=5, verbose_name="Phones at most")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class SetupCode(BaseModel):
    """Connects a partner's phone. Short-lived, and only for so many phones."""
    partner = models.ForeignKey(Partner, on_delete=models.CASCADE, related_name="codes")
    code = models.CharField(max_length=40, unique=True)
    left = models.PositiveSmallIntegerField(default=1)
    expires = models.DateTimeField()
    by = models.CharField(max_length=150, blank=True)

    @property
    def usable(self):
        return self.left > 0 and self.expires > timezone.now() and self.partner.active


class Till(BaseModel):
    partner = models.ForeignKey(Partner, on_delete=models.CASCADE, related_name="tills")
    name = models.CharField(max_length=60)
    token = models.CharField(max_length=64, unique=True, help_text="SHA-256 of the phone's key")
    device = models.CharField(max_length=160, blank=True)
    app = models.CharField(max_length=20, blank=True)
    ip = models.CharField(max_length=45, blank=True)
    via = models.CharField(max_length=8, blank=True)
    seen = models.DateTimeField(null=True, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Campaign(BaseModel):
    KINDS = [("fuel", "Fuel"), ("discount", "Discount"), ("promo", "Promo offer"), ("show", "Show or event"),
             ("gift", "Gift card"), ("meal", "Meal"), ("transport", "Transport"), ("service", "Service"),
             ("loyalty", "Loyalty stamps"), ("other", "Something else")]
    RULES = [("money", "Money on it, spent in one or more visits"), ("units", "Litres, meals or pieces, taken in one or more visits"),
             ("discount", "Money off a bill"), ("entry", "Entry or an item, a number of times"), ("stamps", "A stamp each visit, then a reward")]
    ICONS = {"fuel": "bi-fuel-pump", "discount": "bi-percent", "promo": "bi-megaphone", "show": "bi-ticket-perforated", "gift": "bi-gift",
             "meal": "bi-cup-hot", "transport": "bi-bus-front", "service": "bi-tools", "loyalty": "bi-stars", "other": "bi-tag"}
    name = models.CharField(max_length=80)
    kind = models.CharField(max_length=10, choices=KINDS, default="promo")
    rule = models.CharField(max_length=8, choices=RULES, default="entry")
    headline = models.CharField(max_length=80, blank=True, help_text="What the card says it gives, e.g. “2 for 1 pizza”")
    terms = models.CharField(max_length=400, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=1,
                                 help_text="Money on it, units, money off, number of entries, or stamps needed")
    percent = models.BooleanField(default=False, help_text="Discount: the amount is a percentage")
    cap = models.DecimalField(max_digits=12, decimal_places=2, default=0, help_text="Discount: at most this much off (0: no limit)")
    min_bill = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    uses = models.PositiveIntegerField(default=1, help_text="Discount: how many times each voucher works")
    unit = models.CharField(max_length=20, blank=True, help_text="litre, meal, ride…")
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, default=0, help_text="What you pay the partner per unit")
    whole = models.BooleanField(default=False, help_text="Taken all at once: no part of it stays for later")
    price = models.DecimalField(max_digits=12, decimal_places=2, default=0, help_text="What the customer pays for the voucher (0: free)")
    we_pay = models.BooleanField(default=True, help_text="You pay the partner back for what the voucher gave")
    starts = models.DateTimeField(null=True, blank=True)
    ends = models.DateTimeField(null=True, blank=True)
    days = models.PositiveIntegerField(default=0, help_text="Works so many days from its first use (0: until the end)")
    venue = models.CharField(max_length=120, blank=True)
    event_at = models.DateTimeField(null=True, blank=True)
    reward = models.CharField(max_length=120, blank=True, help_text="Loyalty: what a full card gives")
    partners = models.ManyToManyField(Partner, blank=True, related_name="campaigns", help_text="None chosen: every partner")
    look = models.CharField(max_length=20, default="wave")
    palette = models.CharField(max_length=30, default="Gambia river")
    active = models.BooleanField(default=True)
    by = models.CharField(max_length=150, blank=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.name

    @property
    def icon(self):
        return self.ICONS.get(self.kind, "bi-tag")

    @property
    def start_left(self):
        """What a fresh voucher holds. Loyalty counts up from nothing; a discount counts its uses."""
        return Decimal(0) if self.rule == "stamps" else Decimal(self.uses) if self.rule == "discount" else self.amount

    def say(self, n):
        """An amount in this campaign's measure, in words."""
        n = Decimal(n or 0)
        cur = settings.CURRENCY
        num = f"{n:,.2f}".rstrip("0").rstrip(".") if n % 1 else f"{int(n):,}"
        if self.rule == "money":
            return f"{cur} {num}"
        if self.rule == "units":
            u = self.unit or "unit"
            return f"{num} {u}{'' if n == 1 or u.endswith('s') else 's'}"
        if self.rule == "stamps":
            return f"{num} stamp{'' if n == 1 else 's'}"
        return f"{num} use{'' if n == 1 else 's'}" if self.rule == "discount" else f"{num} entr{'y' if n == 1 else 'ies'}" \
            if self.kind == "show" else f"{num} time{'' if n == 1 else 's'}"

    @property
    def gives(self):
        if self.headline:
            return self.headline
        if self.rule == "discount":
            return f"{self.amount.normalize():f}% off" if self.percent else f"{settings.CURRENCY} {self.amount:,.0f} off"
        if self.rule == "stamps":
            return self.reward or "A reward"
        if self.rule == "entry":
            return "Admit one" if self.kind == "show" and self.amount == 1 else self.name
        return self.say(self.amount)


class VoucherBatch(BaseModel):
    campaign = models.ForeignKey(Campaign, on_delete=models.CASCADE, related_name="batches")
    name = models.CharField(max_length=100, blank=True)
    quantity = models.PositiveIntegerField(default=0)
    source = models.CharField(max_length=160, blank=True, help_text="The spreadsheet they came from")
    by = models.CharField(max_length=150, blank=True)

    class Meta:
        ordering = ["-created"]


class FileVoucher(BaseModel):
    STATUS = [("ready", "Not used"), ("part", "Partly used"), ("used", "Used"), ("void", "Cancelled")]
    campaign = models.ForeignKey(Campaign, on_delete=models.CASCADE, related_name="vouchers")
    batch = models.ForeignKey(VoucherBatch, null=True, blank=True, on_delete=models.SET_NULL, related_name="vouchers")
    code = models.CharField(max_length=32, unique=True)
    number = models.PositiveIntegerField(default=0)
    holder = models.CharField(max_length=100, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    email = models.CharField(max_length=254, blank=True)
    label = models.CharField(max_length=60, blank=True, help_text="Seat, table, vehicle…")
    start = models.DecimalField(max_digits=12, decimal_places=2, default=1)
    left = models.DecimalField(max_digits=12, decimal_places=2, default=1)
    status = models.CharField(max_length=6, choices=STATUS, default="ready", db_index=True)
    price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    paid = models.BooleanField(default=True, help_text="No: the partner collects the price at the first scan")
    first_at = models.DateTimeField(null=True, blank=True)
    last_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["campaign", "number"]
        indexes = [models.Index(fields=["campaign", "status"], name="fv_campaign_status")]

    def __str__(self):
        return self.nice

    @property
    def nice(self):
        c = self.code
        return "-".join(c[i:i + 4] for i in range(0, 12, 4)) if len(c) == 12 and "-" not in c else c

    @property
    def ends(self):
        c, end = self.campaign, self.campaign.ends
        if c.days and self.first_at:
            own = self.first_at + timezone.timedelta(days=c.days)
            end = min(end, own) if end else own
        return end

    @property
    def expired(self):
        return self.status in ("ready", "part") and bool(self.ends and self.ends <= timezone.now())

    @property
    def state(self):
        return "expired" if self.expired else self.status

    @property
    def state_label(self):
        return "Expired" if self.expired else self.get_status_display()

    @property
    def left_text(self):
        c = self.campaign
        return f"{int(self.left)} of {int(c.amount)} stamps" if c.rule == "stamps" else c.say(self.left)


class Settlement(BaseModel):
    partner = models.ForeignKey(Partner, on_delete=models.CASCADE, related_name="settlements")
    amount = models.DecimalField(max_digits=12, decimal_places=2, help_text="Paid to the partner (minus: received from them)")
    method = models.CharField(max_length=20, blank=True)
    note = models.CharField(max_length=160, blank=True)
    by = models.CharField(max_length=150, blank=True)

    class Meta:
        ordering = ["-created"]


class Redemption(BaseModel):
    VIA = [("relay", "Through TapTap"), ("network", "On the network"), ("box", "On the box")]
    voucher = models.ForeignKey(FileVoucher, on_delete=models.CASCADE, related_name="redemptions")
    partner = models.ForeignKey(Partner, null=True, blank=True, on_delete=models.SET_NULL, related_name="redemptions")
    till = models.ForeignKey(Till, null=True, blank=True, on_delete=models.SET_NULL, related_name="redemptions")
    by = models.CharField(max_length=150, blank=True)
    ref = models.CharField(max_length=64, unique=True, help_text="The scan's own number: the same scan sent twice counts once")
    taken = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    left = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    was_status = models.CharField(max_length=6, default="ready")
    was_first = models.DateTimeField(null=True, blank=True)
    was_paid = models.BooleanField(default=True)
    was_left = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    bill = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    off = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    collected = models.DecimalField(max_digits=12, decimal_places=2, default=0, help_text="The voucher's price, taken at the till")
    method = models.CharField(max_length=20, blank=True)
    owed = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    reward = models.BooleanField(default=False)
    via = models.CharField(max_length=8, choices=VIA, default="network")
    ip = models.CharField(max_length=45, blank=True)
    undone_at = models.DateTimeField(null=True, blank=True)
    undone_by = models.CharField(max_length=150, blank=True)

    class Meta:
        ordering = ["-created"]
        indexes = [models.Index(fields=["partner", "created"], name="fv_partner_created")]

    @property
    def taken_text(self):
        return self.voucher.campaign.say(self.taken)


def new_code():
    """Eleven random letters and a check letter: a typo is told apart from a voucher that does not exist."""
    body = "".join(secrets.choice(ALPHABET) for _ in range(11))
    return body + check_letter(body)


def check_letter(body):
    return ALPHABET[sum((i + 2) * ALPHABET.index(c) for i, c in enumerate(body)) % 31]
