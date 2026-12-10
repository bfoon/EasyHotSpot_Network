"""
EasyHotSpot Print — print server with secure release, public print vouchers, costing, billing and
department chargeback.

Vocabulary
  Printer      a CUPS queue on the box (a real printer, or a follow-me *pool* of printers)
  Computer     a PC / Mac / Linux box / phone that installed the printers with our installer
  PrintUser    the person behind a job (the user name the computer sends), with PIN, quota and balance
  Department   office → department → unit tree, with chargeback, budget and page quota
  PrintJob     one job, counted from the spool (pages, real colour pages, ink coverage), costed and billed
  PrintVoucher pre-paid code for public printing (money credit or pages)
"""
import datetime
import secrets
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel

MODES = [("direct", "Direct — prints straight away (quota & billing still apply)"),
         ("pin", "Secure release — enter a PIN at the printer or on the phone"),
         ("voucher", "Pay to print — enter a print voucher (public printing)")]


def new_pin(length=5):
    return "".join(secrets.choice("0123456789") for _ in range(int(length)))


def new_code(length=10):
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(int(length)))


def month_start(d=None):
    d = timezone.localdate() if d is None else d
    return d.replace(day=1)


class PrintSettings(SingletonModel):
    zones = models.CharField(max_length=60, default="lan,mgmt",
                             help_text="Networks allowed to print: any of lan, mgmt, hotspot (comma separated)")
    allow_from = models.TextField(blank=True, help_text="Extra networks allowed to print, one per line (e.g. a VPN)")
    default_mode = models.CharField(max_length=8, choices=MODES, default="direct")
    hold_hours = models.PositiveSmallIntegerField(default=24, verbose_name="Forget unreleased jobs after (hours)",
                                                  help_text="Jobs never released are deleted — and counted as paper saved")
    pin_length = models.PositiveSmallIntegerField(default=5)
    pin_in_job_name = models.BooleanField(default=True, verbose_name="Show the release PIN in the document name",
                                          help_text="Users see it in their computer's print queue window")
    smart_colour = models.BooleanField(default=True, verbose_name="Smart colour billing",
                                       help_text="Charge the colour price only for pages that really contain colour")
    auto_users = models.BooleanField(default=True, verbose_name="Create print users automatically",
                                     help_text="The first job from a new user name creates the user (with a PIN)")
    require_approval = models.BooleanField(default=False, verbose_name="New computers need approval",
                                           help_text="Jobs from a computer you have not approved wait for you")
    enroll_key = models.CharField(max_length=40, default="", blank=True, verbose_name="Installer key",
                                  help_text="Lets IT installers choose billing and register without approval")
    paper_cost = models.DecimalField(max_digits=8, decimal_places=3, default=Decimal("0.5"), verbose_name="Paper cost per sheet")
    colour_units = models.PositiveSmallIntegerField(default=3, verbose_name="Page-voucher units per colour page")
    public_upload = models.BooleanField(default=True, verbose_name="Web & phone printing",
                                        help_text="Anyone allowed to print can upload PDF / photos from a browser")
    upload_printer = models.ForeignKey("Printer", null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name="+", verbose_name="Default printer for uploads")
    max_upload_mb = models.PositiveSmallIntegerField(default=25)
    low_toner_pct = models.PositiveSmallIntegerField(default=15, verbose_name="Warn at toner level (%)")
    statements_email = models.BooleanField(default=True, verbose_name="E-mail monthly statements to managers")
    co2_per_sheet_g = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("4.6"),
                                          verbose_name="CO₂ per sheet (g)", help_text="Paper production + toner")

    class Meta:
        verbose_name = "Print settings"

    def save(self, *a, **kw):
        if not self.enroll_key:
            self.enroll_key = secrets.token_urlsafe(18)
        super().save(*a, **kw)

    def zone_list(self):
        return [z.strip() for z in self.zones.split(",") if z.strip()]

    def __str__(self):
        return "Print settings"


class Office(BaseModel):
    name = models.CharField(max_length=80, unique=True)
    address = models.CharField(max_length=200, blank=True, verbose_name="Address / building")
    notes = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Department(BaseModel):
    office = models.ForeignKey(Office, null=True, blank=True, on_delete=models.SET_NULL, related_name="departments")
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="units",
                               verbose_name="Part of (for a unit)")
    name = models.CharField(max_length=80)
    code = models.CharField(max_length=30, blank=True, verbose_name="Cost centre code")
    billing = models.BooleanField(default=True, verbose_name="Charge this department (chargeback)")
    monthly_budget = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True,
                                         help_text="Jobs wait for approval once the month's spend reaches this")
    monthly_pages = models.PositiveIntegerField(null=True, blank=True, verbose_name="Monthly page quota")
    manager_email = models.EmailField(blank=True, help_text="Receives the monthly statement")
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["office__name", "parent__name", "name"]
        unique_together = [("office", "parent", "name")]

    def __str__(self):
        return self.path

    @property
    def path(self):
        parts, d, seen = [], self, set()
        while d is not None and d.pk not in seen:
            seen.add(d.pk)
            parts.append(d.name)
            d = d.parent
        office = self.office or (self.parent.office if self.parent_id and self.parent else None)
        return " › ".join(([office.name] if office else []) + list(reversed(parts)))

    def root(self):
        d = self
        while d.parent_id:
            d = d.parent
        return d

    def family_ids(self):
        """This department and every unit below it."""
        ids, todo = {self.pk}, [self.pk]
        while todo:
            kids = list(Department.objects.filter(parent_id__in=todo).values_list("pk", flat=True))
            todo = [k for k in kids if k not in ids]
            ids.update(todo)
        return ids


class Printer(BaseModel):
    KINDS = [("printer", "Printer"), ("pool", "Follow-me pool (print once, collect at any member printer)")]
    name = models.SlugField(max_length=60, unique=True, verbose_name="Queue name",
                            help_text="Letters, digits and - only. This is what computers and phones see.")
    display_name = models.CharField(max_length=80, blank=True)
    kind = models.CharField(max_length=8, choices=KINDS, default="printer")
    members = models.ManyToManyField("self", symmetrical=False, blank=True, related_name="pools")
    device_uri = models.CharField(max_length=400, blank=True, help_text="ipp://…, socket://…:9100, usb://…")
    driver = models.CharField(max_length=300, default="everywhere",
                              help_text="everywhere = driverless (IPP Everywhere / AirPrint), or a driver from the list")
    location = models.CharField(max_length=120, blank=True)
    office = models.ForeignKey(Office, null=True, blank=True, on_delete=models.SET_NULL, related_name="printers")
    department = models.ForeignKey(Department, null=True, blank=True, on_delete=models.SET_NULL, related_name="printers",
                                   verbose_name="Owned by department")
    mode = models.CharField(max_length=8, choices=MODES, default="direct", verbose_name="Release mode")
    shared = models.BooleanField(default=True, verbose_name="Announce to computers & phones (AirPrint / Mopria)")
    enabled = models.BooleanField(default=True)
    is_colour = models.BooleanField(default=True, verbose_name="Colour printer")
    duplex = models.BooleanField(default=True, verbose_name="Can print double-sided")
    price_mono = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("2"), verbose_name="Price per B/W page")
    price_colour = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("10"), verbose_name="Price per colour page")
    duplex_discount = models.PositiveSmallIntegerField(default=10, verbose_name="Double-sided discount (%)")
    cost_mono = models.DecimalField(max_digits=8, decimal_places=3, default=Decimal("0.6"), verbose_name="Toner cost per B/W page")
    cost_colour = models.DecimalField(max_digits=8, decimal_places=3, default=Decimal("3"), verbose_name="Toner cost per colour page")
    force_mono = models.BooleanField(default=False, verbose_name="Always print in black & white")
    force_duplex = models.BooleanField(default=False, verbose_name="Always print double-sided")
    duplex_over = models.PositiveSmallIntegerField(null=True, blank=True, verbose_name="Double-sided from (pages)",
                                                   help_text="Jobs with at least this many pages print double-sided")
    max_job_pages = models.PositiveIntegerField(null=True, blank=True, verbose_name="Largest job (pages)")
    release_token = models.CharField(max_length=24, unique=True, default="", blank=True, editable=False)
    # live state (from CUPS)
    state = models.CharField(max_length=20, blank=True)
    state_message = models.CharField(max_length=200, blank=True)
    markers = models.JSONField(default=list, blank=True)
    queued = models.PositiveIntegerField(default=0)
    model_name = models.CharField(max_length=120, blank=True)
    last_seen = models.DateTimeField(null=True, blank=True)
    installed = models.BooleanField(default=False, editable=False, help_text="Queue exists on the print server")
    last_error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["name"]

    def save(self, *a, **kw):
        if not self.release_token:
            self.release_token = secrets.token_urlsafe(9)
        if not self.display_name:
            self.display_name = self.name
        super().save(*a, **kw)

    def __str__(self):
        return self.display_name or self.name

    @property
    def mode_short(self):
        return {"direct": "Direct", "pin": "PIN release", "voucher": "Pay with voucher"}.get(self.mode, self.mode)

    @property
    def is_pool(self):
        return self.kind == "pool"

    def low_markers(self, pct=15):
        return [m for m in self.markers or [] if isinstance(m.get("level"), int) and 0 <= m["level"] <= pct]

    def release_points(self):
        """Printers a job on this queue can be collected at."""
        return list(self.members.filter(enabled=True)) if self.is_pool else [self]


class PrintUser(BaseModel):
    BILLING = [("inherit", "Follow the computer / department"), ("department", "Department pays (chargeback)"),
               ("prepaid", "Pays from own balance"), ("free", "Free (tracked only)")]
    username = models.CharField(max_length=80, unique=True, help_text="As the computer sends it (login name)")
    full_name = models.CharField(max_length=120, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    department = models.ForeignKey(Department, null=True, blank=True, on_delete=models.SET_NULL, related_name="users")
    pin = models.CharField(max_length=8, blank=True, verbose_name="Release PIN", help_text="Leave empty to generate")
    card_id = models.CharField(max_length=60, blank=True, verbose_name="Badge / card number")
    billing = models.CharField(max_length=10, choices=BILLING, default="inherit")
    balance = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    monthly_pages = models.PositiveIntegerField(null=True, blank=True, verbose_name="Monthly page quota")
    allow_colour = models.BooleanField(default=True)
    active = models.BooleanField(default=True)
    last_print = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["username"]

    def save(self, *a, **kw):
        if not self.pin:
            n = PrintSettings.get().pin_length if PrintSettings.objects.exists() else 5
            for _ in range(20):
                p = new_pin(n)
                if not PrintUser.objects.filter(pin=p).exists():
                    self.pin = p
                    break
        super().save(*a, **kw)

    def __str__(self):
        return self.full_name or self.username


class Computer(BaseModel):
    OS = [("windows", "Windows"), ("macos", "macOS"), ("linux", "Linux"), ("android", "Android"), ("ios", "iPhone / iPad"),
          ("other", "Other")]
    hostname = models.CharField(max_length=120)
    ip = models.GenericIPAddressField(null=True, blank=True, db_index=True)
    mac = models.CharField(max_length=17, blank=True)
    os = models.CharField(max_length=10, choices=OS, default="windows")
    os_version = models.CharField(max_length=120, blank=True)
    office = models.ForeignKey(Office, null=True, blank=True, on_delete=models.SET_NULL, related_name="computers")
    department = models.ForeignKey(Department, null=True, blank=True, on_delete=models.SET_NULL, related_name="computers",
                                   verbose_name="Department / unit")
    billing = models.BooleanField(default=False, verbose_name="Bill prints from this computer")
    owner = models.ForeignKey(PrintUser, null=True, blank=True, on_delete=models.SET_NULL, related_name="computers")
    approved = models.BooleanField(default=True)
    printers = models.JSONField(default=list, blank=True, help_text="Queues installed by the installer")
    token = models.CharField(max_length=40, default="", blank=True, editable=False)
    last_seen = models.DateTimeField(null=True, blank=True)
    notes = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["hostname"]

    def save(self, *a, **kw):
        if not self.token:
            self.token = secrets.token_urlsafe(24)
        super().save(*a, **kw)

    def __str__(self):
        return self.hostname


class VoucherBatch(BaseModel):
    KINDS = [("credit", "Money credit"), ("pages", "Pages")]
    name = models.CharField(max_length=80)
    kind = models.CharField(max_length=7, choices=KINDS, default="credit")
    value = models.DecimalField(max_digits=10, decimal_places=2, help_text="Credit amount, or number of pages")
    price = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"), help_text="Selling price of one voucher")
    quantity = models.PositiveIntegerField(default=10)
    valid_days = models.PositiveIntegerField(null=True, blank=True, help_text="Expires this many days after first use")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="print_voucher_batches")
    note = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["-created"]
        verbose_name = "print voucher batch"
        verbose_name_plural = "print voucher batches"

    def __str__(self):
        return self.name


class PrintPack(BaseModel):
    """What the public can buy online (mobile money) or at the counter: becomes a voucher when paid."""
    name = models.CharField(max_length=60)
    kind = models.CharField(max_length=7, choices=VoucherBatch.KINDS, default="pages")
    value = models.DecimalField(max_digits=10, decimal_places=2)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    active = models.BooleanField(default=True)
    sort = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort", "price"]

    def __str__(self):
        unit = "pages" if self.kind == "pages" else settings.CURRENCY
        return f"{self.name} ({self.value:g} {unit})"


class PrintVoucher(BaseModel):
    code = models.CharField(max_length=20, unique=True)
    batch = models.ForeignKey(VoucherBatch, null=True, blank=True, on_delete=models.SET_NULL, related_name="vouchers")
    pack = models.ForeignKey(PrintPack, null=True, blank=True, on_delete=models.SET_NULL)
    kind = models.CharField(max_length=7, choices=VoucherBatch.KINDS, default="credit")
    value = models.DecimalField(max_digits=10, decimal_places=2)
    balance = models.DecimalField(max_digits=10, decimal_places=2)
    price = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    sold = models.BooleanField(default=False)
    sold_at = models.DateTimeField(null=True, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    valid_days = models.PositiveIntegerField(null=True, blank=True)
    first_used = models.DateTimeField(null=True, blank=True)
    last_used = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    active = models.BooleanField(default=True)
    note = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.code

    @property
    def unit(self):
        return "pages" if self.kind == "pages" else settings.CURRENCY

    def usable(self):
        if not self.active or self.balance <= 0:
            return False
        return not (self.expires_at and self.expires_at < timezone.now())


class PrintJob(BaseModel):
    STATES = [("new", "New"), ("waiting", "Waiting for release"), ("released", "Released"),
              ("printed", "Printed"), ("canceled", "Cancelled"), ("expired", "Expired (never collected)"),
              ("denied", "Denied"), ("error", "Error")]
    SOURCES = [("driver", "Computer"), ("web", "Web / phone upload"), ("phone", "Phone (AirPrint / Mopria)")]
    PAYERS = [("none", "Not billed"), ("department", "Department"), ("user", "User balance"), ("voucher", "Voucher")]
    cups_id = models.PositiveIntegerField(db_index=True)
    cups_created = models.PositiveIntegerField(default=0)
    printer = models.ForeignKey(Printer, null=True, blank=True, on_delete=models.SET_NULL, related_name="jobs")
    printed_on = models.ForeignKey(Printer, null=True, blank=True, on_delete=models.SET_NULL, related_name="collected_jobs")
    queue = models.CharField(max_length=60, blank=True)
    title = models.CharField(max_length=200, blank=True)
    username = models.CharField(max_length=80, blank=True, db_index=True)
    host = models.CharField(max_length=120, blank=True)
    user = models.ForeignKey(PrintUser, null=True, blank=True, on_delete=models.SET_NULL, related_name="jobs")
    computer = models.ForeignKey(Computer, null=True, blank=True, on_delete=models.SET_NULL, related_name="jobs")
    department = models.ForeignKey(Department, null=True, blank=True, on_delete=models.SET_NULL, related_name="jobs")
    office = models.ForeignKey(Office, null=True, blank=True, on_delete=models.SET_NULL, related_name="jobs")
    source = models.CharField(max_length=8, choices=SOURCES, default="driver")
    client_ip = models.GenericIPAddressField(null=True, blank=True, help_text="Web uploads: who uploaded")
    state = models.CharField(max_length=10, choices=STATES, default="new", db_index=True)
    reason = models.CharField(max_length=200, blank=True)
    pin = models.CharField(max_length=8, blank=True, db_index=True)
    # counting (per copy) and totals
    kind = models.CharField(max_length=12, blank=True, help_text="pdf / pwg / urf / ps / pcl …")
    pages = models.PositiveIntegerField(default=0)
    colour_pages = models.PositiveIntegerField(default=0)
    copies = models.PositiveIntegerField(default=1)
    duplex = models.BooleanField(default=False)
    colour_requested = models.BooleanField(default=False)
    impressions = models.PositiveIntegerField(default=0, help_text="Pages × copies")
    colour_impressions = models.PositiveIntegerField(default=0)
    sheets = models.PositiveIntegerField(default=0)
    coverage = models.FloatField(null=True, blank=True, help_text="Average ink coverage per page (%)")
    bytes = models.PositiveIntegerField(default=0)
    forced = models.JSONField(default=dict, blank=True, help_text="Policies applied (duplex, grayscale)")
    # money
    cost = models.DecimalField(max_digits=10, decimal_places=3, default=Decimal("0"), help_text="Paper + toner")
    price = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    billable = models.BooleanField(default=False)
    payer = models.CharField(max_length=10, choices=PAYERS, default="none")
    charged = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    voucher = models.ForeignKey(PrintVoucher, null=True, blank=True, on_delete=models.SET_NULL, related_name="jobs")
    voucher_units = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    released_at = models.DateTimeField(null=True, blank=True)
    released_by = models.CharField(max_length=60, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    printed_impressions = models.PositiveIntegerField(null=True, blank=True, help_text="As reported by the printer")

    class Meta:
        ordering = ["-created"]
        unique_together = [("cups_id", "cups_created")]
        indexes = [models.Index(fields=["created", "state"]), models.Index(fields=["department", "created"]),
                   models.Index(fields=["user", "created"]), models.Index(fields=["computer", "created"])]

    def __str__(self):
        return f"#{self.cups_id} {self.title[:40]}"

    @property
    def mono_impressions(self):
        return max(0, self.impressions - self.colour_impressions)

    @property
    def needs_voucher(self):
        return self.payer == "voucher"


class PrintTransaction(BaseModel):
    KINDS = [("charge", "Print charge"), ("refund", "Refund"), ("topup", "Top-up"), ("voucher", "Voucher sold"),
             ("adjust", "Adjustment")]
    kind = models.CharField(max_length=8, choices=KINDS)
    amount = models.DecimalField(max_digits=12, decimal_places=2, help_text="Negative = money spent")
    user = models.ForeignKey(PrintUser, null=True, blank=True, on_delete=models.SET_NULL, related_name="transactions")
    department = models.ForeignKey(Department, null=True, blank=True, on_delete=models.SET_NULL, related_name="transactions")
    voucher = models.ForeignKey(PrintVoucher, null=True, blank=True, on_delete=models.SET_NULL, related_name="transactions")
    job = models.ForeignKey(PrintJob, null=True, blank=True, on_delete=models.SET_NULL, related_name="transactions")
    note = models.CharField(max_length=200, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="print_transactions")

    class Meta:
        ordering = ["-created"]


class Statement(BaseModel):
    """Monthly chargeback snapshot per department (kept even if prices change later)."""
    department = models.ForeignKey(Department, on_delete=models.CASCADE, related_name="statements")
    month = models.DateField(help_text="First day of the month")
    jobs = models.PositiveIntegerField(default=0)
    impressions = models.PositiveIntegerField(default=0)
    colour_impressions = models.PositiveIntegerField(default=0)
    sheets = models.PositiveIntegerField(default=0)
    cost = models.DecimalField(max_digits=12, decimal_places=3, default=Decimal("0"))
    charged = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    detail = models.JSONField(default=dict, blank=True)
    emailed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-month", "department__name"]
        unique_together = [("department", "month")]


def default_expiry(voucher):
    if voucher.valid_days and voucher.first_used:
        return voucher.first_used + datetime.timedelta(days=voucher.valid_days)
    return voucher.expires_at


# ===================================================================== Print near you (hosted printers)
# A shop keeper (the "provider") puts their printer on OUR network; customers find it on the portal, pay by Wave
# or cash, and collect their pages there.  The printer gets a fixed address and no internet.  The customer's file
# never rests on the box: it stays in their browser until the provider enters the pickup code, then goes straight
# to the printer.  Only the order (pages, price, who was paid) is kept.
def new_secret():
    return secrets.token_urlsafe(18)


def new_pickup_code():
    return "".join(secrets.choice("23456789") for _ in range(6))


class PrintMarketSettings(SingletonModel):
    enabled = models.BooleanField(default=False, verbose_name="Print near you is on",
                                  help_text="Customers see “Print” on the portal and can order at a hosted printer")
    title = models.CharField(max_length=60, default="Print near you")
    site_lat = models.FloatField(null=True, blank=True, verbose_name="Where your hotspot is (latitude)")
    site_lng = models.FloatField(null=True, blank=True, verbose_name="Longitude")
    places = models.JSONField(default=dict, blank=True, help_text="Where each hotspot network is: {network id: [lat, lng]}")
    hold_hours = models.PositiveSmallIntegerField(default=12, verbose_name="An order waits for collection (hours)",
                                                  help_text="After that it is cancelled and a Wave payment is given back")
    fee_pct = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0"),
                                  verbose_name="Your hosting fee (% of each print)",
                                  help_text="Kept by you from every order; each provider can have their own")
    max_file_mb = models.PositiveSmallIntegerField(default=40, verbose_name="Largest file (MB)")
    max_pages = models.PositiveIntegerField(default=300, verbose_name="Largest order (pages)")
    street_map = models.BooleanField(default=True, verbose_name="Street map for customers who are not logged in yet",
                                     help_text="Lets map pictures (OpenStreetMap) through before login. Without it, "
                                               "customers still see a simple map with distances.")
    gps_helper = models.URLField(blank=True, verbose_name="GPS helper page (https)",
                                 help_text="Phones only share GPS with secure pages. Empty = TapTap's helper when the "
                                           "box is linked to TapTap.")
    payout_key = models.CharField(max_length=300, blank=True, verbose_name="Wave payout API key",
                                  help_text="With it, providers are paid on Wave the moment a print is collected. "
                                            "Without it you see what you owe each provider and pay them yourself.")

    class Meta:
        verbose_name = "Print near you settings"

    def place_of(self, network_id):
        p = (self.places or {}).get(str(network_id))
        if p and len(p) == 2:
            return float(p[0]), float(p[1])
        if self.site_lat is not None and self.site_lng is not None:
            return self.site_lat, self.site_lng
        return None

    def __str__(self):
        return "Print near you"


class PrintProvider(BaseModel):
    name = models.CharField(max_length=80, verbose_name="Business name", unique=True)
    contact = models.CharField(max_length=80, blank=True, verbose_name="Contact person")
    phone = models.CharField(max_length=30, blank=True)
    wave_number = models.CharField(max_length=30, blank=True, verbose_name="Wave number (to be paid)")
    fee_pct = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True,
                                  verbose_name="Hosting fee (%)", help_text="Empty = the fee in the settings")
    desk_token = models.CharField(max_length=40, unique=True, default=new_secret, editable=False)
    desk_pin = models.CharField(max_length=8, default="", blank=True, verbose_name="Desk PIN",
                                help_text="The provider types it to open their desk. Empty = one is made.")
    active = models.BooleanField(default=True)
    notes = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["name"]

    def save(self, *a, **kw):
        if not self.desk_pin:
            self.desk_pin = new_pin(4)
        super().save(*a, **kw)

    def fee(self):
        return self.fee_pct if self.fee_pct is not None else PrintMarketSettings.get().fee_pct

    def __str__(self):
        return self.name


class PrintShop(BaseModel):
    """One hosted printer at one place: where it is, how it is connected, what a page costs."""
    LINKS = [("cable", "Network cable"), ("wifi", "Wi-Fi")]
    provider = models.ForeignKey(PrintProvider, on_delete=models.CASCADE, related_name="shops")
    printer = models.OneToOneField(Printer, null=True, blank=True, on_delete=models.SET_NULL, related_name="shop")
    name = models.CharField(max_length=80, verbose_name="Name customers see", help_text="e.g. Awa's Print Shop")
    landmark = models.CharField(max_length=120, blank=True, help_text="How to find it: “next to the pharmacy, blue door”")
    hours = models.CharField(max_length=80, blank=True, verbose_name="Opening hours", help_text="e.g. Mon–Sat 8:00–20:00")
    lat = models.FloatField(null=True, blank=True)
    lng = models.FloatField(null=True, blank=True)
    accuracy = models.FloatField(null=True, blank=True, help_text="GPS accuracy in metres when it was placed")
    located_by = models.CharField(max_length=60, blank=True)
    located_at = models.DateTimeField(null=True, blank=True)
    link = models.CharField(max_length=6, choices=LINKS, default="cable", verbose_name="Connected by")
    mac = models.CharField(max_length=17, blank=True, verbose_name="Printer MAC address")
    ip = models.CharField(max_length=15, blank=True, verbose_name="Fixed IP address")
    colour = models.BooleanField(default=False, verbose_name="Prints in colour")
    price_bw = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("5"), verbose_name="Price per black & white page")
    price_colour = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("15"), verbose_name="Price per colour page")
    discount_from = models.PositiveIntegerField(default=0, verbose_name="Discount from (pages)",
                                                help_text="0 = no discount. An order with at least this many pages gets it.")
    discount_pct = models.PositiveSmallIntegerField(default=0, verbose_name="Discount (%)")
    open = models.BooleanField(default=True, verbose_name="Open now", help_text="The provider switches it at their desk")
    active = models.BooleanField(default=True, verbose_name="Shown to customers")
    seen = models.DateTimeField(null=True, blank=True, help_text="When the desk was last open on a screen")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def placed(self):
        return self.lat is not None and self.lng is not None

    @property
    def ready(self):
        """Can a customer order here right now?"""
        return bool(self.active and self.open and self.provider.active and self.printer_id
                    and self.printer.enabled and self.printer.installed)


class PrintOrder(BaseModel):
    STATES = [("unpaid", "Waiting for the Wave payment"), ("ready", "Waiting for the customer"),
              ("called", "Code entered — waiting for the customer's phone"), ("printing", "Printing"),
              ("done", "Collected"), ("cancelled", "Cancelled"), ("expired", "Never collected"),
              ("failed", "Could not print")]
    PAY = [("cash", "Cash on collection"), ("wave", "Wave")]
    MONEY = [("none", "—"), ("pending", "Customer is paying"), ("held", "Paid, held until collection"),
             ("cash", "Cash taken by the provider"), ("owed", "Owed to the provider"),
             ("paid_out", "Paid to the provider"), ("refund_due", "To give back"), ("refunded", "Given back")]
    OPEN = ("unpaid", "ready", "called", "printing")
    ref = models.CharField(max_length=12, unique=True)
    code = models.CharField(max_length=8, db_index=True, verbose_name="Pickup code")
    token = models.CharField(max_length=40, default=new_secret, editable=False)
    shop = models.ForeignKey(PrintShop, null=True, on_delete=models.SET_NULL, related_name="orders")
    provider = models.ForeignKey(PrintProvider, null=True, on_delete=models.SET_NULL, related_name="orders")
    shop_name = models.CharField(max_length=80, blank=True)
    files = models.JSONField(default=list, help_text="[{name, kind, total, ranges, pages, sent}] — names and counts, never content")
    pages = models.PositiveIntegerField(default=0, help_text="Printed sides, copies included")
    colour = models.BooleanField(default=False)
    copies = models.PositiveSmallIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0"))
    discount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    price = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"))
    fee = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0"), help_text="Hosting fee kept by the network")
    pay = models.CharField(max_length=5, choices=PAY, default="cash")
    money = models.CharField(max_length=10, choices=MONEY, default="none")
    payment = models.ForeignKey("billing.Payment", null=True, blank=True, on_delete=models.SET_NULL, related_name="print_orders")
    state = models.CharField(max_length=10, choices=STATES, default="ready", db_index=True)
    note = models.CharField(max_length=200, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    client_ip = models.GenericIPAddressField(null=True, blank=True)
    distance_m = models.PositiveIntegerField(null=True, blank=True)
    cups_jobs = models.JSONField(default=list, blank=True)
    fee_settled = models.BooleanField(default=False, help_text="Cash prints: the provider has paid the hosting fee")
    expires_at = models.DateTimeField(null=True, blank=True)
    called_at = models.DateTimeField(null=True, blank=True)
    done_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]
        indexes = [models.Index(fields=["provider", "state"]), models.Index(fields=["client_ip", "created"])]

    @property
    def is_open(self):
        return self.state in self.OPEN

    @property
    def provider_gets(self):
        return self.price - self.fee

    def __str__(self):
        return f"{self.ref} · {self.pages} page(s) · {self.price:g}"


class PrintPayout(BaseModel):
    """What a provider is owed for collected Wave prints, and how it reached them."""
    STATUS = [("owed", "Owed"), ("processing", "Wave is sending it"), ("paid", "Paid"), ("failed", "Wave refused"),
              ("stuck", "Needs you")]
    provider = models.ForeignKey(PrintProvider, on_delete=models.CASCADE, related_name="payouts")
    order = models.OneToOneField(PrintOrder, null=True, blank=True, on_delete=models.SET_NULL, related_name="payout")
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=10, choices=STATUS, default="owed", db_index=True)
    mobile = models.CharField(max_length=30, blank=True)
    reference = models.CharField(max_length=40, unique=True)
    idempotency_key = models.CharField(max_length=80, blank=True)
    wave_id = models.CharField(max_length=80, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=255, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    paid_by = models.CharField(max_length=60, blank=True, help_text="wave, or the admin who paid by hand")

    class Meta:
        ordering = ["-created"]
