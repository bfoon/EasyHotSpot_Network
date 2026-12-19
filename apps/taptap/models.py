from django.db import models, transaction
from django.db.models import Max

from apps.core.models import BaseModel, SingletonModel
from apps.devices.models import decrypt, encrypt


class TapTapLink(SingletonModel):
    """Connection of this box to a TapTap Network account (taptapnetwork.com)."""
    MODES = [("off", "Not connected"), ("link", "TapTap Link (heartbeat + live sessions)"),
             ("tunnel", "TapTap Link + Tunnel (full management)")]
    enabled = models.BooleanField(default=False)
    base_url = models.URLField(default="https://taptapnetwork.com")
    token_enc = models.TextField(blank=True)
    router_name = models.CharField(max_length=120, blank=True, help_text="Name of this router in TapTap")
    mode = models.CharField(max_length=10, choices=MODES, default="off")
    poll_seconds = models.PositiveIntegerField(default=20)
    verify_tls = models.BooleanField(default=True)
    last_poll_at = models.DateTimeField(null=True, blank=True)
    last_poll_ok = models.BooleanField(default=False)
    last_error = models.TextField(blank=True)
    polls = models.PositiveIntegerField(default=0)
    commands_seen = models.PositiveIntegerField(default=0)
    # TapTap Tunnel (WireGuard)
    wg_private_enc = models.TextField(blank=True)
    wg_public = models.CharField(max_length=60, blank=True)
    tunnel_address = models.CharField(max_length=43, blank=True, help_text="e.g. 10.77.0.23/16")
    server_ip = models.CharField(max_length=45, blank=True)
    server_key = models.CharField(max_length=60, blank=True)
    server_host = models.CharField(max_length=200, blank=True)
    server_port = models.PositiveIntegerField(default=51820)
    mtu = models.PositiveIntegerField(default=1380)
    registered_at = models.DateTimeField(null=True, blank=True)
    last_api_login_at = models.DateTimeField(null=True, blank=True)
    last_api_peer = models.CharField(max_length=60, blank=True)
    direct_api_from = models.TextField(blank=True, help_text="Public IPs allowed to reach the API on 8728 directly "
                                                              "(TapTap 'Direct API' mode), one per line")
    # "Connect with your TapTap account" (email + password + emailed code)
    appliance_id = models.CharField(max_length=32, blank=True, help_text="This box's hardware identity")
    connected_with = models.CharField(max_length=10, blank=True, help_text="account / script")
    account_email = models.CharField(max_length=254, blank=True)
    account_business = models.CharField(max_length=180, blank=True)
    connected_at = models.DateTimeField(null=True, blank=True)
    pending = models.JSONField(default=dict, blank=True, help_text="Sign-in waiting for its code / release request")

    class Meta:
        verbose_name = "TapTap Network link"

    @property
    def token(self):
        return decrypt(self.token_enc)

    @token.setter
    def token(self, value):
        self.token_enc = encrypt(value) if value else ""

    @property
    def wg_private(self):
        return decrypt(self.wg_private_enc)

    @wg_private.setter
    def wg_private(self, value):
        self.wg_private_enc = encrypt(value) if value else ""


class RosApiUser(BaseModel):
    """Logins accepted by the RouterOS-compatible API (what TapTap uses to manage the box)."""
    GROUPS = [("full", "full"), ("write", "write"), ("read", "read")]
    name = models.CharField(max_length=64, unique=True)
    password_enc = models.TextField(blank=True)
    group = models.CharField(max_length=40, default="full")
    address = models.CharField(max_length=300, blank=True, help_text="Allowed source IPs/networks, comma separated (blank = any)")
    disabled = models.BooleanField(default=False)
    comment = models.CharField(max_length=200, blank=True)
    last_login_at = models.DateTimeField(null=True, blank=True)
    last_login_from = models.CharField(max_length=60, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "API user"

    def __str__(self):
        return self.name

    @property
    def password(self):
        return decrypt(self.password_enc)

    def set_password(self, raw):
        self.password_enc = encrypt(raw or "")

    def can_write(self):
        return self.group not in ("read",)

    def allowed(self, ip):
        import ipaddress
        if not self.address.strip():
            return True
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            return False
        for part in self.address.split(","):
            part = part.strip()
            if not part:
                continue
            try:
                if a in ipaddress.ip_network(part, strict=False):
                    return True
            except ValueError:
                continue
        return False


class RosIdMap(models.Model):
    """Stable RouterOS-style ".id" (*1A) for every object exposed through the API."""
    kind = models.CharField(max_length=40)
    key = models.CharField(max_length=80)
    num = models.PositiveIntegerField()

    class Meta:
        unique_together = [("kind", "key"), ("kind", "num")]

    @classmethod
    def rid(cls, kind, key):
        key = str(key)
        row = cls.objects.filter(kind=kind, key=key).only("num").first()
        if row:
            return f"*{row.num:X}"
        for _ in range(5):
            try:
                with transaction.atomic():
                    nxt = (cls.objects.filter(kind=kind).aggregate(m=Max("num"))["m"] or 0) + 1
                    cls.objects.create(kind=kind, key=key, num=nxt)
                    return f"*{nxt:X}"
            except Exception:
                continue
        raise RuntimeError("could not allocate id")

    @classmethod
    def bulk_rids(cls, kind, keys):
        keys = [str(k) for k in keys]
        have = dict(cls.objects.filter(kind=kind, key__in=keys).values_list("key", "num"))
        missing = [k for k in keys if k not in have]
        if missing:
            with transaction.atomic():
                nxt = (cls.objects.filter(kind=kind).aggregate(m=Max("num"))["m"] or 0) + 1
                objs = []
                for k in missing:
                    objs.append(cls(kind=kind, key=k, num=nxt))
                    have[k] = nxt
                    nxt += 1
                cls.objects.bulk_create(objs, ignore_conflicts=True)
        return {k: f"*{have[k]:X}" for k in keys}

    @classmethod
    def key_for(cls, kind, rid):
        try:
            num = int(str(rid).lstrip("*"), 16)
        except ValueError:
            return None
        row = cls.objects.filter(kind=kind, num=num).first()
        return row.key if row else None


class RosObject(BaseModel):
    """Generic store for RouterOS menus EasyHotSpot does not map (scheduler, scripts, …),
    so TapTap's add/print round-trips work instead of failing."""
    path = models.CharField(max_length=120, db_index=True)
    data = models.JSONField(default=dict)

    class Meta:
        ordering = ["created"]


# ───────────────────────── TapTap fleet: every box on TapTap's map, and "Ask TapTap support" (fleet.py) ─────────────────────────
class FleetCheckin(SingletonModel):
    """This box on TapTap's map of EasyHotSpot boxes: that it is working, its version, whether it is up to date.

    The box signs every check-in with its own key (made here, once), so nobody else can speak for it on TapTap.
    Help requests travel the same way — they are sent even when the regular check-in is switched off."""
    enabled = models.BooleanField(default=True, verbose_name="Check in with TapTap",
                                  help_text="Every 10 minutes: that the box works, its version and update state")
    key_enc = models.TextField(blank=True)
    pub = models.CharField(max_length=64, blank=True)
    last_at = models.DateTimeField(null=True, blank=True)
    last_ok = models.BooleanField(default=False)
    last_error = models.CharField(max_length=300, blank=True)
    next_at = models.DateTimeField(null=True, blank=True)
    fails = models.PositiveIntegerField(default=0)
    checkins = models.PositiveIntegerField(default=0)
    clock_offset = models.IntegerField(default=0, help_text="Seconds TapTap's clock is ahead of the box's")
    seen_as = models.JSONField(default=dict, blank=True, help_text="How TapTap sees the box: name, place, status")
    check_asked_at = models.DateTimeField(null=True, blank=True, help_text="TapTap support asked for an update check")
    license = models.JSONField(default=dict, blank=True,
                               help_text="What TapTap lets this box use: modules, until when, the relay, the terminal level")
    license_at = models.DateTimeField(null=True, blank=True, help_text="When TapTap last sent it")
    updates = models.JSONField(default=dict, blank=True,
                               help_text="TapTap's approved update for this box: target, kind, notes, recalled versions")

    class Meta:
        verbose_name = "TapTap fleet check-in"

    @property
    def key(self):
        return decrypt(self.key_enc)

    @key.setter
    def key(self, value):
        self.key_enc = encrypt(value) if value else ""


class SupportRequest(BaseModel):
    """Someone on the box asked TapTap support for help (Help › Ask TapTap support)."""
    CATEGORIES = [("internet", "Internet / WAN links"), ("vouchers", "Vouchers & customers"),
                  ("payments", "Payments & sales"), ("updates", "Updates"), ("hardware", "The box itself"),
                  ("taptap", "TapTap connection"), ("other", "Something else")]
    STATUS = [("queued", "Waiting to send"), ("sent", "Sent — waiting for TapTap"), ("answered", "TapTap answered"),
              ("solved", "Solved")]
    category = models.CharField(max_length=12, choices=CATEGORIES, default="other")
    urgent = models.BooleanField(default=False, help_text="Customers are offline right now")
    message = models.TextField(max_length=4000)
    contact_name = models.CharField(max_length=120, blank=True)
    contact_phone = models.CharField(max_length=40, blank=True)
    contact_email = models.EmailField(blank=True)
    page = models.CharField(max_length=300, blank=True, help_text="The page it was asked from")
    health = models.JSONField(default=dict, blank=True, help_text="The box's health report sent with it")
    by = models.ForeignKey("auth.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    by_name = models.CharField(max_length=150, blank=True)
    status = models.CharField(max_length=10, choices=STATUS, default="queued", db_index=True)
    ref = models.CharField(max_length=16, blank=True, help_text="TapTap's reference")
    synced = models.BooleanField(default=False, help_text="TapTap has this request as it is now (status included)")
    unread = models.BooleanField(default=False, help_text="An answer from TapTap nobody opened yet")
    sent_at = models.DateTimeField(null=True, blank=True)
    answered_at = models.DateTimeField(null=True, blank=True)
    solved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return f"{self.ref or 'help'} · {self.message[:40]}"


class SupportMessage(BaseModel):
    """One message of a help conversation: from someone on the box, or from TapTap support."""
    request = models.ForeignKey(SupportRequest, on_delete=models.CASCADE, related_name="messages")
    from_support = models.BooleanField(default=False)
    author = models.CharField(max_length=120, blank=True)
    body = models.TextField(max_length=4000)
    remote_id = models.PositiveBigIntegerField(null=True, blank=True, help_text="TapTap's id (messages from support)")
    sent = models.BooleanField(default=False, help_text="TapTap has it (messages from the box)")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["at"]
        constraints = [models.UniqueConstraint(fields=["request", "remote_id"], name="support_message_once")]


class ModuleOrder(BaseModel):
    """An order for a paid module (System › Modules): a month, a year or a free trial. It travels to TapTap with the
    next check-in (at once, then every minute while it waits). TapTap sets the price, opens the Wave payment, or waits for
    its staff to find a QMoney / Afrimoney / cash / bank payment by the transaction id given here."""
    PERIODS = [("month", "1 month"), ("year", "1 year"), ("trial", "Free trial"), ("gift", "Given by TapTap")]
    METHODS = [("wave", "Wave"), ("qmoney", "QMoney"), ("afrimoney", "Afrimoney"), ("cash", "Cash"),
               ("bank", "Bank transfer"), ("other", "Other"), ("taptap", "TapTap")]
    STATUS = [("queued", "Waiting to send"), ("pending", "Waiting for the payment"), ("paid", "Paid"),
              ("rejected", "Not accepted"), ("cancelled", "Cancelled")]
    module = models.CharField(max_length=32)
    label = models.CharField(max_length=120, blank=True)
    period = models.CharField(max_length=6, choices=PERIODS, default="month")
    method = models.CharField(max_length=10, choices=METHODS, default="wave")
    reference = models.CharField(max_length=120, blank=True, help_text="The transaction id of a payment by hand")
    phone = models.CharField(max_length=40, blank=True)
    by = models.CharField(max_length=150, blank=True)
    status = models.CharField(max_length=10, choices=STATUS, default="queued")
    synced = models.BooleanField(default=False, help_text="TapTap has it as it is now")
    cancel = models.BooleanField(default=False)
    ref = models.CharField(max_length=16, blank=True, help_text="TapTap's reference")
    amount = models.CharField(max_length=20, blank=True)
    currency = models.CharField(max_length=3, blank=True)
    pay_url = models.URLField(max_length=500, blank=True)
    note = models.CharField(max_length=300, blank=True)
    starts = models.DateTimeField(null=True, blank=True)
    ends = models.DateTimeField(null=True, blank=True)
    told = models.BooleanField(default=False, help_text="The admins were told it is paid")

    class Meta:
        ordering = ["-created"]


class TapTapHandoff(BaseModel):
    """A change TapTap asked for on a MikroTik the box is the brain of (apps/taptap/handoff.py): the box applies it
    through its own connection to the router, keeps a version before and after, or waits for its owner."""
    STATUS = [("new", "Received"), ("held", "Waiting for your approval"), ("running", "Being applied"),
              ("done", "Applied"), ("failed", "Could not be applied"), ("refused", "Refused")]
    ref = models.BigIntegerField(unique=True, help_text="TapTap's command number")
    router = models.ForeignKey("mikrotik.MikroTik", null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="taptap_handoffs")
    brain = models.CharField(max_length=40, blank=True)
    kind = models.CharField(max_length=40)
    label = models.CharField(max_length=200, blank=True)
    body = models.TextField()
    by = models.CharField(max_length=80, blank=True, help_text="Who asked in TapTap")
    status = models.CharField(max_length=8, choices=STATUS, default="new", db_index=True)
    why = models.CharField(max_length=300, blank=True, help_text="Why it waits or was refused")
    result = models.TextField(blank=True)
    version_before = models.CharField(max_length=40, blank=True)
    version_after = models.CharField(max_length=40, blank=True)
    decided_by = models.CharField(max_length=150, blank=True)
    done_at = models.DateTimeField(null=True, blank=True)
    reported = models.CharField(max_length=8, blank=True, help_text="The status TapTap last acknowledged")

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return f"TapTap #{self.ref}: {self.label or self.kind}"


class TapTapDeletion(BaseModel):
    """Something deleted on the box that TapTap must delete too (apps/taptap/deletions.py): a plan, a voucher, a
    member. Sent with the next check-ins until TapTap answers; TapTap's answer is kept (deleted, or kept and why —
    TapTap never deletes a used code: it switches it off)."""
    KINDS = [("plan", "Plan"), ("voucher", "Voucher"), ("member", "Member")]
    STATUS = [("waiting", "Waiting for TapTap"), ("done", "Deleted in TapTap"), ("kept", "Kept in TapTap"),
              ("absent", "Not in TapTap")]
    kind = models.CharField(max_length=8, choices=KINDS)
    key = models.CharField(max_length=64, help_text="TapTap's id for a plan it knows, else the name or code")
    name = models.CharField(max_length=120)
    used = models.BooleanField(default=False)
    purge = models.BooleanField(default=False, help_text="A plan deleted for good (not only to the bin)")
    by = models.CharField(max_length=150, blank=True)
    status = models.CharField(max_length=8, choices=STATUS, default="waiting", db_index=True)
    answer = models.CharField(max_length=300, blank=True)
    answered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return f"{self.kind} {self.name}: {self.status}"
