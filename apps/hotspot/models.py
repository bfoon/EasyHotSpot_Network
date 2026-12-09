import datetime
import secrets

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel

UNAMBIGUOUS_DIGITS = "23456789"
UNAMBIGUOUS_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ"


class HotspotSettings(SingletonModel):
    CHARSETS = [("digits", "Digits only (easy on phones)"), ("letters", "Letters only"), ("mixed", "Letters + digits")]
    portal_host = models.CharField(max_length=100, default="login.hotspot", help_text="Hostname clients see")
    redirect_port = models.PositiveIntegerField(default=8880)
    idle_timeout_min = models.PositiveIntegerField(default=10, verbose_name="Idle logout (minutes)",
                                                   help_text="Time-based plans stop counting when the device is idle. 0 = never")
    code_length = models.PositiveIntegerField(default=8)
    code_charset = models.CharField(max_length=10, choices=CHARSETS, default="digits")
    code_prefix = models.CharField(max_length=6, blank=True)
    mac_auto_login = models.BooleanField(default=True, verbose_name="Auto-login returning devices",
                                         help_text="A device with valid time left is logged in again without retyping the code")
    trial_enabled = models.BooleanField(default=False, verbose_name="Free trial")
    trial_minutes = models.PositiveIntegerField(default=10)
    trial_per_day = models.PositiveIntegerField(default=1, verbose_name="Trials per device per day")
    trial_down_kbps = models.PositiveIntegerField(default=1024)
    trial_up_kbps = models.PositiveIntegerField(default=512)
    allow_member_login = models.BooleanField(default=True, verbose_name="Member username/password login")
    allow_online_purchase = models.BooleanField(default=True, verbose_name="Buy with mobile money on the portal")
    allow_qr_login = models.BooleanField(default=True, verbose_name="QR code login on printed vouchers")
    max_failed_attempts = models.PositiveIntegerField(default=8, help_text="Wrong codes before a device is paused for 10 minutes")
    bind_mac = models.BooleanField(default=True, verbose_name="Bind sessions to the device MAC",
                                   help_text="A logged-in IP only works from the device that logged in: another device "
                                             "copying the IP address gets nothing (stops session hijacking)")
    # What customers see, and which card the box prints (apps/hotspot/designs.py). EasyHotSpot's own page and its
    # PDF slips are always there: "ehs" goes back to them in one click, whatever TapTap sends later.
    PORTAL_MODES = [("auto", "Follow TapTap: the newest page TapTap sends (EasyHotSpot's page until one arrives)"),
                    ("ehs", "EasyHotSpot's own page"), ("design", "The design I picked")]
    portal_mode = models.CharField(max_length=8, choices=PORTAL_MODES, default="auto")
    portal_design = models.ForeignKey("PortalDesign", null=True, blank=True, on_delete=models.SET_NULL,
                                      related_name="+", help_text="Used when portal_mode is 'design'")
    taptap_folder = models.ForeignKey("PortalDesign", null=True, blank=True, on_delete=models.SET_NULL,
                                      related_name="+", editable=False,
                                      help_text="What TapTap last put in the box's hotspot folder (empty after a reset)")
    VOUCHER_MODES = [("auto", "Follow TapTap: its default voucher design (EasyHotSpot's slips until one arrives)"),
                     ("ehs", "EasyHotSpot's own slips (PDF)"), ("design", "The design I picked")]
    voucher_mode = models.CharField(max_length=8, choices=VOUCHER_MODES, default="auto")
    voucher_design = models.ForeignKey("VoucherDesign", null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name="+")

    class Meta:
        verbose_name = "Hotspot settings"

    def new_code(self, length=None):
        length = length or self.code_length
        alphabet = {"digits": UNAMBIGUOUS_DIGITS, "letters": UNAMBIGUOUS_LETTERS,
                    "mixed": UNAMBIGUOUS_DIGITS + UNAMBIGUOUS_LETTERS}[self.code_charset]
        return self.code_prefix + "".join(secrets.choice(alphabet) for _ in range(length))


class Plan(BaseModel):
    TYPES = [
        ("uptime", "Online time (counts only while connected)"),
        ("validity", "Calendar time (starts at first login)"),
        ("data", "Data bundle (valid for the validity period)"),
    ]
    name = models.CharField(max_length=60)
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    plan_type = models.CharField(max_length=10, choices=TYPES, default="validity")
    minutes = models.PositiveIntegerField(default=60, help_text="Online minutes (uptime) or minutes from first login (calendar)")
    validity_days = models.PositiveIntegerField(default=30, help_text="Hard expiry after first login, any plan type")
    data_mb = models.PositiveIntegerField(default=0, verbose_name="Data cap (MB)", help_text="0 = unlimited")
    down_kbps = models.PositiveIntegerField(default=2048, verbose_name="Download (kbps)")
    up_kbps = models.PositiveIntegerField(default=1024, verbose_name="Upload (kbps)")
    burst_down_kbps = models.PositiveIntegerField(default=0, verbose_name="Burst download (kbps)",
                                                  help_text="Borrow idle bandwidth up to this speed. 0 = off")
    burst_up_kbps = models.PositiveIntegerField(default=0, verbose_name="Burst upload (kbps)")
    fup_mb = models.PositiveIntegerField(default=0, verbose_name="Fair-use threshold (MB)",
                                         help_text="After this much data, slow down instead of cutting off. 0 = off")
    fup_down_kbps = models.PositiveIntegerField(default=512, verbose_name="Fair-use download (kbps)")
    fup_up_kbps = models.PositiveIntegerField(default=256, verbose_name="Fair-use upload (kbps)")
    max_devices = models.PositiveIntegerField(default=1, help_text="Devices that can share one code at the same time")
    hour_start = models.TimeField(null=True, blank=True, help_text="Only usable from (e.g. 22:00 for a night plan)")
    hour_end = models.TimeField(null=True, blank=True, help_text="…until (e.g. 06:00)")
    networks = models.ManyToManyField("network.Network", blank=True, help_text="Blank = every hotspot network")
    sell_online = models.BooleanField(default=True, verbose_name="Show on portal for mobile-money purchase")
    color = models.CharField(max_length=7, default="#0b7a4b")
    position = models.PositiveIntegerField(default=10)
    active = models.BooleanField(default=True)
    source = models.CharField(max_length=10, default="local", editable=False,
                              choices=[("local", "EasyHotSpot"), ("taptap", "TapTap Network")])
    ros_extra = models.JSONField(default=dict, blank=True, editable=False,
                                 help_text="RouterOS profile properties kept for TapTap round-trips")

    class Meta:
        ordering = ["position", "price"]

    def __str__(self):
        return f"{self.name} — {self.price:g} {settings.CURRENCY}"

    def duration_label(self):
        if self.plan_type == "data":
            return f"{self.data_label()} / {self.validity_days} days"
        m = self.minutes
        if not m:   # TapTap creates its profiles without time: each voucher it makes carries its own limit
            return "time set on each voucher" if self.source == "taptap" else "no time limit"
        if m % 1440 == 0:
            return f"{m // 1440} day{'s' if m // 1440 != 1 else ''}"
        if m % 60 == 0:
            return f"{m // 60} hour{'s' if m // 60 != 1 else ''}"
        return f"{m} min"

    def data_label(self):
        if not self.data_mb:
            return "Unlimited data"
        return f"{self.data_mb / 1024:g} GB" if self.data_mb >= 1024 else f"{self.data_mb} MB"

    def speed_label(self):
        return f"{self.down_kbps / 1024:g}/{self.up_kbps / 1024:g} Mbps"

    def in_schedule(self, now=None):
        if not (self.hour_start and self.hour_end):
            return True
        t = timezone.localtime(now or timezone.now()).time()
        if self.hour_start <= self.hour_end:
            return self.hour_start <= t < self.hour_end
        return t >= self.hour_start or t < self.hour_end


class VoucherBatch(BaseModel):
    name = models.CharField(max_length=80)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT)
    quantity = models.PositiveIntegerField()
    price_each = models.DecimalField(max_digits=10, decimal_places=2)
    reseller = models.ForeignKey("billing.Reseller", null=True, blank=True, on_delete=models.SET_NULL)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    note = models.CharField(max_length=200, blank=True)
    printed_at = models.DateTimeField(null=True, blank=True)
    router = models.ForeignKey("mikrotik.MikroTik", null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="batches", help_text="Codes made for one MikroTik work only there")

    class Meta:
        ordering = ["-created"]
        verbose_name_plural = "voucher batches"

    def __str__(self):
        return f"{self.name} ({self.quantity} × {self.plan.name})"


class Voucher(BaseModel):
    STATUS = [("unused", "Unused"), ("active", "In use"), ("exhausted", "Used up"), ("expired", "Expired"),
              ("disabled", "Disabled")]
    code = models.CharField(max_length=32, unique=True, db_index=True)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="vouchers")
    batch = models.ForeignKey(VoucherBatch, null=True, blank=True, on_delete=models.CASCADE, related_name="vouchers")
    status = models.CharField(max_length=10, choices=STATUS, default="unused", db_index=True)
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    reseller = models.ForeignKey("billing.Reseller", null=True, blank=True, on_delete=models.SET_NULL)
    sold = models.BooleanField(default=False)
    sold_at = models.DateTimeField(null=True, blank=True)
    first_used_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    used_seconds = models.PositiveIntegerField(default=0)
    used_bytes = models.BigIntegerField(default=0)
    bound_macs = models.JSONField(default=list, blank=True)
    customer_phone = models.CharField(max_length=30, blank=True)
    note = models.CharField(max_length=200, blank=True)
    # RouterOS-compatible extras (TapTap Network manages vouchers like MikroTik hotspot users)
    password = models.CharField(max_length=64, blank=True, help_text="Blank = the code itself")
    limit_uptime = models.PositiveIntegerField(null=True, blank=True,
                                               help_text="Seconds of online time (RouterOS limit-uptime); overrides the plan")
    limit_bytes = models.BigIntegerField(null=True, blank=True, help_text="Bytes in+out (RouterOS limit-bytes-total)")
    locked_mac = models.CharField(max_length=17, blank=True, help_text="Only this device may log in")
    source = models.CharField(max_length=10, default="local", choices=[("local", "EasyHotSpot"), ("taptap", "TapTap Network")])
    ros_extra = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.code

    @property
    def online_style(self):
        """True when time is charged like RouterOS (every logged-in second), not only active time."""
        return self.limit_uptime is not None

    # ---- entitlement maths -------------------------------------------
    def seconds_left(self, now=None):
        now = now or timezone.now()
        p = self.plan
        candidates = []
        if self.expires_at:
            candidates.append((self.expires_at - now).total_seconds())
        if self.limit_uptime is not None:
            candidates.append(self.limit_uptime - self.used_seconds)
        elif p.plan_type == "uptime" and p.minutes:          # 0 minutes = no time limit (TapTap profiles)
            candidates.append(p.minutes * 60 - self.used_seconds)
        return max(0, int(min(candidates))) if candidates else None

    def bytes_left(self):
        if self.limit_bytes:
            return max(0, self.limit_bytes - self.used_bytes)
        if not self.plan.data_mb:
            return None
        return max(0, self.plan.data_mb * 1024 * 1024 - self.used_bytes)

    def is_usable(self, now=None):
        if self.status in ("disabled", "expired", "exhausted"):
            return False
        sl = self.seconds_left(now)
        if sl is not None and sl <= 0:
            return False
        bl = self.bytes_left()
        return bl is None or bl > 0

    def start(self, now=None):
        now = now or timezone.now()
        if not self.first_used_at:
            self.first_used_at = now
            p = self.plan
            hard = now + datetime.timedelta(days=p.validity_days) if p.validity_days else None
            if self.limit_uptime is not None:
                self.expires_at = hard
            elif p.plan_type == "validity" and p.minutes:
                soft = now + datetime.timedelta(minutes=p.minutes)
                self.expires_at = min(soft, hard) if hard else soft
            else:
                self.expires_at = hard
            self.status = "active"
            if not self.sold:
                self.sold, self.sold_at = True, now


class Member(BaseModel):
    username = models.CharField(max_length=60, unique=True)
    password = models.CharField(max_length=128)
    full_name = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT)
    expires_at = models.DateTimeField(null=True, blank=True, help_text="Blank = no expiry")
    used_seconds = models.PositiveIntegerField(default=0)
    used_bytes = models.BigIntegerField(default=0)
    period_start = models.DateTimeField(default=timezone.now, help_text="Usage counters reset each renewal")
    active = models.BooleanField(default=True)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["username"]

    def set_password(self, raw):
        self.password = make_password(raw)

    def check_password(self, raw):
        return check_password(raw, self.password)

    def seconds_left(self, now=None):
        if not self.expires_at:
            return None
        return max(0, int((self.expires_at - (now or timezone.now())).total_seconds()))

    def bytes_left(self):
        if not self.plan.data_mb:
            return None
        return max(0, self.plan.data_mb * 1024 * 1024 - self.used_bytes)

    def is_usable(self, now=None):
        if not self.active:
            return False
        sl = self.seconds_left(now)
        if sl is not None and sl <= 0:
            return False
        bl = self.bytes_left()
        return bl is None or bl > 0

    def __str__(self):
        return self.username


class Session(BaseModel):
    STATUS = [("active", "Active"), ("ended", "Ended")]
    voucher = models.ForeignKey(Voucher, null=True, blank=True, on_delete=models.SET_NULL, related_name="sessions")
    member = models.ForeignKey(Member, null=True, blank=True, on_delete=models.SET_NULL, related_name="sessions")
    trial = models.BooleanField(default=False)
    network = models.ForeignKey("network.Network", null=True, on_delete=models.SET_NULL)
    ip = models.GenericIPAddressField(protocol="IPv4")
    mac = models.CharField(max_length=17, blank=True, db_index=True)
    hostname = models.CharField(max_length=80, blank=True)
    user_agent = models.CharField(max_length=200, blank=True)
    started_at = models.DateTimeField(default=timezone.now)
    last_activity = models.DateTimeField(default=timezone.now)
    last_tick = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=8, choices=STATUS, default="active", db_index=True)
    end_reason = models.CharField(max_length=40, blank=True)
    bytes_up = models.BigIntegerField(default=0)
    bytes_down = models.BigIntegerField(default=0)
    raw_up = models.BigIntegerField(default=0)
    raw_down = models.BigIntegerField(default=0)
    seconds = models.PositiveIntegerField(default=0)
    down_kbps = models.PositiveIntegerField(default=0)
    up_kbps = models.PositiveIntegerField(default=0)
    throttled = models.BooleanField(default=False)
    rate_down_bps = models.BigIntegerField(default=0)
    rate_up_bps = models.BigIntegerField(default=0)
    # sessions on a MikroTik the box controls (RADIUS): the router enforces, the box records
    nas = models.ForeignKey("mikrotik.MikroTik", null=True, blank=True, on_delete=models.SET_NULL, related_name="sessions")
    nas_user = models.CharField(max_length=64, blank=True, help_text="User name on the MikroTik (users made on the router)")
    nas_session_id = models.CharField(max_length=64, blank=True, db_index=True)

    class Meta:
        ordering = ["-started_at"]
        indexes = [models.Index(fields=["status", "ip"])]

    @property
    def owner(self):
        return self.voucher or self.member

    @property
    def label(self):
        if self.trial:
            return "Free trial"
        if self.owner:
            return str(self.owner)
        return self.nas_user or "—"

    def __str__(self):
        return f"{self.label} @ {self.ip}"


class TrialUsage(BaseModel):
    mac = models.CharField(max_length=17, db_index=True)
    day = models.DateField(default=datetime.date.today)
    count = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = [("mac", "day")]


class LoginAttempt(BaseModel):
    ip = models.GenericIPAddressField(db_index=True)
    mac = models.CharField(max_length=17, blank=True)
    code = models.CharField(max_length=40, blank=True)
    success = models.BooleanField(default=False)


class WalledGarden(BaseModel):
    entry = models.CharField(max_length=253, help_text="Domain (wave.com, *.modempay.com) or IP/network")
    comment = models.CharField(max_length=120, blank=True)
    enabled = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Walled-garden entry"
        verbose_name_plural = "Walled garden"

    def is_network(self):
        return self.entry.replace(".", "").replace("/", "").isdigit()

    def __str__(self):
        return self.entry


class MacRule(BaseModel):
    ACTIONS = [("bypass", "Bypass portal (free access)"), ("block", "Block completely")]
    mac = models.CharField(max_length=17, unique=True, verbose_name="MAC address")
    action = models.CharField(max_length=10, choices=ACTIONS, default="bypass")
    comment = models.CharField(max_length=120, blank=True)

    class Meta:
        verbose_name = "MAC rule"

    def clean(self):
        from engine.util import ConfigError, mac
        from django.core.exceptions import ValidationError
        try:
            self.mac = mac(self.mac)
        except ConfigError as e:
            raise ValidationError({"mac": str(e)})

    def __str__(self):
        return f"{self.mac} ({self.action})"


class PortalTheme(BaseModel):
    LAYOUTS = [("card", "Centered card"), ("split", "Split with hero image"), ("minimal", "Minimal")]
    name = models.CharField(max_length=60)
    active = models.BooleanField(default=False)
    network = models.ForeignKey("network.Network", null=True, blank=True, on_delete=models.CASCADE,
                                help_text="Use only on this network (blank = default theme)")
    layout = models.CharField(max_length=10, choices=LAYOUTS, default="card")
    title = models.CharField(max_length=80, default="Welcome to our Wi-Fi")
    subtitle = models.CharField(max_length=200, default="Enter your voucher code to get online")
    primary_color = models.CharField(max_length=7, default="#0b7a4b")
    accent_color = models.CharField(max_length=7, default="#f2a900")
    background_color = models.CharField(max_length=7, default="#f4f1ea")
    logo = models.ImageField(upload_to="portal/", blank=True, null=True)
    hero_image = models.ImageField(upload_to="portal/", blank=True, null=True)
    show_plans = models.BooleanField(default=True, help_text="Show price list on the login page")
    announcement = models.CharField(max_length=200, blank=True, help_text="Banner text, e.g. promo of the week")
    support_phone = models.CharField(max_length=30, blank=True)
    support_whatsapp = models.CharField(max_length=30, blank=True)
    terms = models.TextField(blank=True, help_text="Terms of use (shown behind a link)")
    success_url = models.URLField(blank=True, help_text="Where to send users after login (blank = status page)")
    custom_css = models.TextField(blank=True)

    def __str__(self):
        return self.name


class PortalDesign(BaseModel):
    """Customer pages in a MikroTik hotspot folder's format (login.html, alogin.html, status.html …).

    What TapTap's Portal Studio puts in the box's hotspot folder (one row per version it sent), a hotspot folder
    uploaded as a .zip, or the pages copied from one of the box's MikroTiks. The box fills in their $(…)
    variables itself (apps/hotspot/mtpages.py) and copies them unchanged to the MikroTiks it runs.
    """
    SOURCES = [("taptap", "TapTap Portal Studio"), ("upload", "Uploaded"), ("router", "Copied from a MikroTik")]
    name = models.CharField(max_length=120)
    source = models.CharField(max_length=10, choices=SOURCES, default="taptap")
    files = models.JSONField(default=dict, blank=True, help_text='name → text ("b64:…" for a picture or other binary file)')
    fingerprint = models.CharField(max_length=40, db_index=True, blank=True)
    info = models.JSONField(default=dict, blank=True,
                            help_text="Where it came from, TapTap's page names, hosts it needs before login")
    received_at = models.DateTimeField(default=timezone.now, db_index=True)
    seen = models.PositiveIntegerField(default=1, help_text="Times this exact version was sent")
    keep = models.BooleanField(default=False, help_text="Starred: never tidied away")

    class Meta:
        ordering = ["-received_at"]

    def __str__(self):
        return self.name

    @property
    def names(self):
        """File names — without reading the files when they were left out of the query (the library page)."""
        if "files" in self.get_deferred_fields():
            return list((self.info or {}).get("names") or [])
        return sorted(self.files)

    @property
    def pages(self):
        return [n for n in self.names if n.lower().endswith((".html", ".htm"))]

    def has(self, name):
        return name in self.files

    def save(self, *args, **kwargs):
        if "files" not in self.get_deferred_fields():
            self.info = {**(self.info or {}), "names": sorted(self.files or {}),
                         "bytes": sum(len(v) for v in (self.files or {}).values())}
            if kwargs.get("update_fields") is not None and "files" in kwargs["update_fields"]:
                kwargs["update_fields"] = list(set(kwargs["update_fields"]) | {"info"})
        super().save(*args, **kwargs)


class VoucherDesign(BaseModel):
    """A voucher card made in TapTap's Voucher Studio, sent to the box so the box prints its own codes the same way."""
    name = models.CharField(max_length=120)
    remote_id = models.PositiveIntegerField(db_index=True, help_text="The design's number on TapTap")
    config = models.JSONField(default=dict, blank=True)
    taptap_default = models.BooleanField(default=False)
    remote_updated = models.CharField(max_length=40, blank=True)
    received_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-taptap_default", "name"]

    def __str__(self):
        return self.name

    @property
    def size_mm(self):
        s = (self.config or {}).get("size") or {}
        return f"{s.get('w', '?')} × {s.get('h', '?')} mm"


class VoucherKit(SingletonModel):
    """What TapTap's voucher designs need to print on the box: TapTap's card renderer and the business details."""
    version = models.CharField(max_length=64, blank=True)
    renderer = models.TextField(blank=True)
    business = models.JSONField(default=dict, blank=True)
    papers = models.JSONField(default=dict, blank=True)
    origin = models.CharField(max_length=200, blank=True)
    received_at = models.DateTimeField(null=True, blank=True)
