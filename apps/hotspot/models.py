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
    GUARD_RESETS = [("ask", "Ask me on the box first"), ("refuse", "Refuse"), ("allow", "Allow")]
    guard_taptap_reset = models.CharField(
        max_length=8, choices=GUARD_RESETS, default="ask",
        help_text="When TapTap resets a used or ended code's counters (which would make it new again)")

    class Meta:
        verbose_name = "Hotspot settings"

    def new_code(self, length=None):
        length = length or self.code_length
        alphabet = {"digits": UNAMBIGUOUS_DIGITS, "letters": UNAMBIGUOUS_LETTERS,
                    "mixed": UNAMBIGUOUS_DIGITS + UNAMBIGUOUS_LETTERS}[self.code_charset]
        return self.code_prefix + "".join(secrets.choice(alphabet) for _ in range(length))


class PlanManager(models.Manager):
    """Plans in use. A plan in the bin (deleted_at) is left out everywhere; Plan.all_objects sees it too."""

    def get_queryset(self):
        return super().get_queryset().filter(deleted_at__isnull=True)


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
    # family plans (services/family.py): members' shared logins stop leaking sales
    talk = models.CharField(max_length=8, default="onnet", verbose_name="Calls & messages (EHS Talk)",
                            choices=[("off", "No calls or messages"), ("support", "Only the support line"),
                                     ("onnet", "On the Wi-Fi and partner sites"), ("world", "Also real phone numbers")],
                            help_text="Needs the Calls & messaging module")
    family = models.BooleanField(default=False, verbose_name="Family plan (registered devices, home and away)",
                                 help_text="Members on this plan get one seat per device (max devices); a device that is not "
                                           "registered cannot use the login. At home it works as usual; away it uses the "
                                           "away data below.")
    away_mb = models.PositiveIntegerField(default=0, verbose_name="Away data (MB)",
                                          help_text="Data the family may use on your Wi-Fi away from home. 0 = no limit away.")
    away_every_days = models.PositiveSmallIntegerField(default=30, verbose_name="Away data refills every (days)")
    home_share = models.PositiveSmallIntegerField(default=50, verbose_name="Devices that keep working once away data is used (%)",
                                                  help_text="They keep working at home only; the others see the voucher page. "
                                                            "The devices that use the most data at home stay.")
    seat_swap_days = models.PositiveSmallIntegerField(default=7, verbose_name="A registered device can be replaced every (days)",
                                                      help_text="0 = never by itself (only an admin frees a seat).")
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
    # the bin (services/plan_bin.py): a deleted plan that still has vouchers waits here with them
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True, editable=False)
    deleted_by = models.CharField(max_length=150, blank=True, editable=False)
    bin_info = models.JSONField(default=dict, blank=True, editable=False,
                                help_text="What the plan was like when it went to the bin (to restore it)")

    objects = PlanManager()
    all_objects = models.Manager()

    class Meta:
        ordering = ["position", "price"]
        base_manager_name = "all_objects"           # a voucher's plan is found even while the plan is in the bin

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
    # the voucher guard: an ended code stays ended — only an admin brings it back (see services/guard.py)
    ended_at = models.DateTimeField(null=True, blank=True, db_index=True)
    ended_reason = models.CharField(max_length=80, blank=True)
    extra_seconds = models.PositiveIntegerField(default=0, help_text="Time added by an admin, on top of the plan")
    extra_bytes = models.BigIntegerField(default=0, help_text="Data added by an admin, on top of the plan")
    counted_from = models.DateTimeField(null=True, blank=True,
                                        help_text="Usage before this (an admin gave the code again as new) no longer counts")
    removed_at = models.DateTimeField(null=True, blank=True, help_text="Removed by TapTap — kept so it can't return as new")

    ENDED = ("exhausted", "expired")

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.code

    # ---- the guard's ratchet ---------------------------------------------
    def save(self, *args, **kw):
        """Usage only grows and an ended code stays ended, whoever saves it (a sync, TapTap, an old screen) —
        unless the guard itself allows it (services/guard.py sets _guard_ok for an admin's decision)."""
        uf = kw.get("update_fields")
        usage_tick = uf is not None and set(uf) <= {"used_seconds", "used_bytes", "updated"}
        if self.pk and not self._state.adding and not usage_tick:
            old = type(self).objects.filter(pk=self.pk).values(
                "status", "used_seconds", "used_bytes", "ended_at", "ended_reason", "first_used_at", "expires_at").first()
            ok = getattr(self, "_guard_ok", None)
            if old and not ok:
                blocked = []
                if self.used_seconds < old["used_seconds"] or self.used_bytes < old["used_bytes"]:
                    self.used_seconds = max(self.used_seconds, old["used_seconds"])
                    self.used_bytes = max(self.used_bytes, old["used_bytes"])
                    blocked.append("usage put back to zero")
                if old["first_used_at"] and not self.first_used_at:
                    self.first_used_at, self.expires_at = old["first_used_at"], old["expires_at"]
                    blocked.append("start time cleared")
                was_ended = old["status"] in self.ENDED or (old["status"] == "disabled" and old["ended_at"])
                if was_ended and self.status in ("unused", "active"):
                    self.status = old["status"] if old["status"] in self.ENDED else self._ended_status()
                    self.ended_at, self.ended_reason = old["ended_at"], old["ended_reason"]
                    blocked.append(f"brought back to {'unused' if not self.first_used_at else 'in use'}")
                if blocked and uf is not None:
                    kw["update_fields"] = list(set(uf) | {"status", "used_seconds", "used_bytes", "first_used_at",
                                                         "expires_at", "ended_at", "ended_reason"})
                if blocked:
                    self._guard_blocked = blocked
            if old and self.status in self.ENDED and old["status"] not in self.ENDED and not self.ended_at:
                self.ended_at = timezone.now()
                self.ended_reason = self.ended_reason or self._why_ended()
                self._guard_ended = True
                if uf is not None:
                    kw["update_fields"] = list(set(kw["update_fields"]) | {"ended_at", "ended_reason"})
        elif self._state.adding and self.status in self.ENDED and not self.ended_at:
            self.ended_at = timezone.now()
        super().save(*args, **kw)
        from .services import guard                # events and router clean-up, after the row is safe
        guard.after_save(self)

    def _ended_status(self):
        return "exhausted" if (self.plan.plan_type == "uptime" or self.online_style or
                               (self.bytes_left() is not None and self.bytes_left() <= 0)) else "expired"

    def _why_ended(self):
        if self.bytes_left() is not None and self.bytes_left() <= 0:
            return "data used up"
        if self.expires_at and self.expires_at <= timezone.now() and self.status == "expired":
            return "time ran out on the calendar"
        return "time used up"

    @property
    def is_ended(self):
        return self.status in self.ENDED or bool(self.ended_at and self.status == "disabled")

    @property
    def online_style(self):
        """True when time is charged like RouterOS (every logged-in second), not only active time."""
        return self.limit_uptime is not None

    # ---- entitlement maths -------------------------------------------
    def seconds_left(self, now=None):
        now = now or timezone.now()
        from apps.taptap.clock import voucher_left
        kept, left = voucher_left(self, now)           # TapTap's clock (apps/taptap/clock.py): its end, exactly
        if kept:
            return left
        p = self.plan
        candidates = []
        if self.expires_at:
            candidates.append((self.expires_at - now).total_seconds())
        if self.limit_uptime is not None:
            candidates.append(self.limit_uptime + self.extra_seconds - self.used_seconds)
        elif p.plan_type == "uptime" and p.minutes:          # 0 minutes = no time limit (TapTap profiles)
            candidates.append(p.minutes * 60 + self.extra_seconds - self.used_seconds)
        return max(0, int(min(candidates))) if candidates else None

    def bytes_left(self):
        if self.limit_bytes:
            return max(0, self.limit_bytes + self.extra_bytes - self.used_bytes)
        if not self.plan.data_mb:
            return None
        return max(0, self.plan.data_mb * 1024 * 1024 + self.extra_bytes - self.used_bytes)

    def is_usable(self, now=None):
        if self.status in ("disabled", "expired", "exhausted") or self.removed_at:
            return False
        return self.is_usable_ignoring_status(now)

    def is_usable_ignoring_status(self, now=None):
        """Time and data left, whatever the status says (the guard decides about the status)."""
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
            from apps.taptap.clock import start_voucher
            start_voucher(self, now)                    # a TapTap code: first login + TapTap's time, as TapTap does
            self.status = "active"
            if not self.sold:
                self.sold, self.sold_at = True, now


class VoucherEvent(BaseModel):
    """The voucher guard's log: a code ended, came back somewhere and was stopped, got more time …"""
    KINDS = [("ended", "Ended"), ("ended_admin", "Ended by an admin"), ("time_added", "Time added"),
             ("data_added", "Data added"), ("calendar", "Calendar extended"), ("renewed", "Given again as new"),
             ("blocked", "Kept ended"), ("login_refused", "Login refused"), ("removed_copy", "Copy removed from a router"),
             ("usage_found", "Usage found on a router"), ("request", "Asked to bring back"), ("deleted", "Deleted"),
             ("reopened", "Reopened"), ("removed", "Removed (kept)"), ("plan", "Plan changed")]
    voucher = models.ForeignKey(Voucher, null=True, blank=True, on_delete=models.SET_NULL, related_name="events")
    code = models.CharField(max_length=32, db_index=True)
    kind = models.CharField(max_length=16, choices=KINDS, db_index=True)
    by = models.CharField(max_length=60, default="box")
    router = models.CharField(max_length=80, blank=True)
    text = models.CharField(max_length=300, blank=True)
    detail = models.JSONField(default=dict, blank=True)
    pending = models.BooleanField(default=False, db_index=True, help_text="A request waiting for an admin")
    resolved_by = models.CharField(max_length=60, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return f"{self.code} {self.kind}"


class Member(BaseModel):
    username = models.CharField(max_length=60, unique=True)
    password = models.CharField(max_length=128)
    # The same password, encrypted with this box's key (apps/devices encrypt): a router's login page sends the password
    # hashed with a one-time challenge (CHAP — every MikroTik page, TapTap's too), and only the clear password can
    # answer that. Kept with every set_password(); learnt from a plain login or from TapTap for older members.
    password_enc = models.TextField(blank=True, default="", editable=False)
    # RouterOS / TapTap extras (apps/taptap/clock.py: tt_ends — TapTap's end for this member, unix seconds, 0 = none)
    ros_extra = models.JSONField(default=dict, blank=True, editable=False)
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
    # Wi-Fi router lock (services/wifilock.py): the login works only through the member's own router
    lock_mode = models.CharField(max_length=8, blank=True, default="", verbose_name="Wi-Fi router lock",
                                 choices=[("", "Off — the member can log in anywhere"), ("mac", "Router MAC address (recommended)"),
                                          ("mac_ip", "Router MAC and IP address"), ("ip", "Router IP, network or range")],
                                 help_text="Shared logins stop working anywhere else. A home router plugged into your network "
                                           "reaches the box with its own MAC and IP address.")
    lock_routers = models.TextField(blank=True, verbose_name="Their router(s)",
                                    help_text="One per line: MAC, IP (or 10.5.60.0/24, or 10.5.50.10-10.5.50.20) or both, "
                                              "then an optional # name — e.g. 1C:3B:F3:12:AB:7E  # Home")
    lock_learn = models.BooleanField(default=False, verbose_name="Learn the router of the next login",
                                     help_text="With no router listed: the place of the member's next login becomes theirs.")
    lock_refused = models.PositiveIntegerField(default=0, help_text="Logins from other places refused")
    lock_last_refused = models.CharField(max_length=120, blank=True)
    # family plans (services/family.py)
    home = models.CharField(max_length=60, blank=True, help_text="Where the member is registered: net:<id> (a network of "
                            "this box), mt:<id> (a MikroTik router), box (any network of this box); blank = their first login")
    seats = models.JSONField(default=list, blank=True, help_text="Registered devices: mac, name, added, last, home/away bytes, pin")
    away_bytes = models.BigIntegerField(default=0)
    away_since = models.DateTimeField(null=True, blank=True)
    seat_changed_at = models.DateTimeField(null=True, blank=True)
    family_log = models.JSONField(default=list, blank=True, help_text="The last refusals and seat changes")

    class Meta:
        ordering = ["username"]

    def clean(self):
        from .services.wifilock import clean_member
        clean_member(self)

    def set_password(self, raw):
        from apps.devices.models import encrypt
        self.password = make_password(raw)
        self.password_enc = encrypt(raw or "")

    def check_password(self, raw):
        return check_password(raw, self.password)

    def clear_password(self):
        """The member's password as typed, or None when this box only has its hash (an older member)."""
        if not self.password_enc:
            return None
        from apps.devices.models import decrypt
        return decrypt(self.password_enc) or None

    @property
    def chap_ready(self):
        """Can every router log this member in (CHAP and PAP), not only the box's own pages?"""
        return bool(self.password_enc)

    def learn_password(self, raw, save=True):
        """A login with the clear password just matched the hash: keep it, so hashed (CHAP) logins work from now on."""
        if not raw or self.password_enc or not isinstance(raw, str):
            return False
        from apps.devices.models import encrypt
        self.password_enc = encrypt(raw)
        if save and self.pk:
            type(self).objects.filter(pk=self.pk, password_enc="").update(password_enc=self.password_enc)
        return True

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
    ACTIONS = [("bypass", "Bypass portal (free access)"), ("block", "Block completely"),
               ("local", "On the network, no internet (a hosted printer, a display…)")]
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


class PlanSwap(BaseModel):
    """One change of plan: a whole batch, or single vouchers (services/plan_swap.py). Keeps what each voucher was
    before, so the change can be undone for the vouchers nothing else changed since."""
    WHERE = [("page", "On the box"), ("terminal", "In the terminal"), ("taptap", "From TapTap")]
    IN_USE = [("stay", "Left on their plan"), ("keep", "Moved, time left kept"), ("fresh", "Moved, new plan from first login")]
    batch = models.ForeignKey(VoucherBatch, null=True, blank=True, on_delete=models.SET_NULL, related_name="plan_swaps")
    voucher = models.ForeignKey(Voucher, null=True, blank=True, on_delete=models.SET_NULL, related_name="plan_swaps",
                                help_text="Set when one voucher changed plan (its own page)")
    from_plan = models.ForeignKey(Plan, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    to_plan = models.ForeignKey(Plan, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    from_name = models.CharField(max_length=60, blank=True)
    to_name = models.CharField(max_length=60)
    where = models.CharField(max_length=10, choices=WHERE, default="page")
    in_use = models.CharField(max_length=6, choices=IN_USE, default="stay")
    reprice = models.BooleanField(default=True, help_text="Codes not sold yet took the new plan's price")
    counts = models.JSONField(default=dict, blank=True)
    before = models.JSONField(default=dict, blank=True, help_text="voucher id → what it was (plan, price, limits, end)")
    batch_before = models.JSONField(default=dict, blank=True)
    by = models.CharField(max_length=150, blank=True)
    undone_at = models.DateTimeField(null=True, blank=True)
    undone_by = models.CharField(max_length=150, blank=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return f"{self.from_name or '…'} → {self.to_name}"

    @property
    def moved(self):
        return int((self.counts or {}).get("moved") or 0)


class IpBinding(BaseModel):
    """An IP binding the box looks after — made here, or one found on a router (or made by TapTap) that was given an
    end. On a MikroTik it is a real /ip/hotspot/ip-binding; on this box's own hotspot a MAC rule. It can start later,
    end at a date or after a while, and follow daily hours. services/bindings.py does the work, every minute."""
    KINDS = [("bypassed", "Free access (no login)"), ("blocked", "Blocked"), ("regular", "Regular (fixed address)")]
    STATES = [("scheduled", "Starts later"), ("on", "On"), ("off", "Outside its hours"), ("paused", "Paused"),
              ("ended", "Ended"), ("gone", "Removed on the router"), ("failed", "Could not be put on")]
    AT_END = [("remove", "Remove it"), ("disable", "Switch it off (keep it to turn on again)")]
    SOURCES = [("ehs", "Made here"), ("taptap", "Made on TapTap"), ("router", "Made on the router")]
    router = models.ForeignKey("mikrotik.MikroTik", null=True, blank=True, on_delete=models.CASCADE,
                               related_name="bindings", help_text="Empty: this box's own hotspot")
    code = models.CharField(max_length=8, unique=True, help_text="In the router's comment: EHS #CODE")
    name = models.CharField(max_length=80, blank=True, help_text="Whose device, e.g. “Awa's phone”")
    mac = models.CharField(max_length=17, blank=True, verbose_name="MAC address")
    # 45: a router's binding can hold an address range (10.5.50.10-10.5.50.20) or a network, not only one address
    address = models.CharField(max_length=45, blank=True, verbose_name="IP address")
    to_address = models.CharField(max_length=45, blank=True)
    server = models.CharField(max_length=40, default="all")
    kind = models.CharField(max_length=9, choices=KINDS, default="bypassed")
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True, db_index=True)
    days = models.JSONField(default=list, blank=True, help_text="Daily hours on these weekdays (0 = Monday); empty: every day")
    time_from = models.TimeField(null=True, blank=True)
    time_to = models.TimeField(null=True, blank=True)
    at_end = models.CharField(max_length=7, choices=AT_END, default="remove")
    remind_minutes = models.PositiveIntegerField(default=60, help_text="A reminder this long before it ends (0: none)")
    reminded = models.BooleanField(default=False)
    state = models.CharField(max_length=9, choices=STATES, default="scheduled", db_index=True)
    source = models.CharField(max_length=6, choices=SOURCES, default="ehs")
    # 64: on this box's own hotspot it is the MAC rule's id (a UUID, 36 characters). At 20 an end for any rule on the
    # box failed on PostgreSQL with "value too long for type character varying(20)" (SQLite does not check lengths).
    ros_id = models.CharField(max_length=64, blank=True, help_text="The binding's .id on the router (the MAC rule's id here)")
    router_timer = models.BooleanField(default=False, help_text="The router has a scheduler that ends it by itself")
    error = models.CharField(max_length=300, blank=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    ended_reason = models.CharField(max_length=120, blank=True)
    note = models.CharField(max_length=200, blank=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created"]
        indexes = [models.Index(fields=["state", "ends_at"])]

    def __str__(self):
        return self.name or self.mac or self.address or self.code

    @property
    def where(self):
        return self.router.name if self.router_id else "This box"

    @property
    def live(self):
        return self.state not in ("ended", "gone")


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
