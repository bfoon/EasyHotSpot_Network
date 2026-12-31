import uuid

from django.conf import settings
from django.db import models


class BaseModel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class SingletonModel(BaseModel):
    class Meta:
        abstract = True

    @classmethod
    def get(cls):
        obj = cls.objects.first()
        if obj is None:
            obj = cls.objects.create()
        return obj


class ApplianceSettings(SingletonModel):
    hostname = models.CharField(max_length=63, default="easyhotspot")
    business_name = models.CharField(max_length=120, default="My Hotspot")
    business_phone = models.CharField(max_length=40, blank=True)
    business_email = models.EmailField(blank=True)
    currency = models.CharField(max_length=8, default="GMD")
    logo = models.ImageField(upload_to="branding/", blank=True, null=True)
    safe_apply_seconds = models.PositiveIntegerField(
        default=120, help_text="Auto-rollback unless confirmed within this many seconds (0 = off)")
    config_dirty = models.BooleanField(default=False)
    applied_fingerprint = models.CharField(max_length=64, blank=True, editable=False,
                                           help_text="Fingerprint of the configuration last applied")
    setup_complete = models.BooleanField(default=False)
    gate = models.JSONField(default=dict, blank=True, editable=False)      # the first page of a new box (gate.py)
    report_email = models.EmailField(blank=True, help_text="Daily sales & health report recipient")
    telegram_bot_token = models.CharField(max_length=120, blank=True)
    telegram_chat_id = models.CharField(max_length=40, blank=True)

    class Meta:
        verbose_name = "Appliance settings"

    def __str__(self):
        return self.hostname


class ConsoleGuard(SingletonModel):
    """The box's own screen and keyboard (tty1): locked behind a PIN, locks itself, reports who unlocks it.
    Logic in apps/core/services/console_guard.py, screen in apps/core/console.py."""
    pin_hash = models.CharField(max_length=128, blank=True, help_text="Console PIN (hashed)")
    recovery_hash = models.CharField(max_length=128, blank=True, help_text="Recovery key (hashed); also the boot-menu password")
    idle_minutes = models.PositiveSmallIntegerField(default=3, help_text="Lock the console after this many idle minutes")
    alert_unlock = models.BooleanField(default=True, help_text="Send an alert every time the console is unlocked")
    failures = models.PositiveIntegerField(default=0, editable=False)
    locked_until = models.DateTimeField(null=True, blank=True, editable=False)
    last_unlock_at = models.DateTimeField(null=True, blank=True, editable=False)
    last_unlock_by = models.CharField(max_length=120, blank=True, editable=False)
    last_failure_at = models.DateTimeField(null=True, blank=True, editable=False)
    lock_requested_at = models.DateTimeField(null=True, blank=True, editable=False,
                                             help_text="An admin asked the console to lock (web, CLI)")
    hardware_locked = models.BooleanField(default=False, editable=False,
                                          help_text="Boot menu password, no recovery boot, Ctrl+Alt+Del and SysRq off, "
                                                    "no other login screens, USB alerts")
    hardware_locked_at = models.DateTimeField(null=True, blank=True, editable=False)
    pin_set_at = models.DateTimeField(null=True, blank=True, editable=False)
    recovery_set_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "Console guard"

    def __str__(self):
        return "Console guard"


class Module(BaseModel):
    """On/off switch per feature.  The registry (labels, URLs, jobs, defaults) is apps.core.modules."""
    from .modules import KEYS  # noqa: E402  (choices come from the registry)
    key = models.CharField(max_length=30, unique=True, choices=KEYS)
    enabled = models.BooleanField(default=True)

    def __str__(self):
        return self.get_key_display()

    @classmethod
    def enabled_keys(cls):
        from .modules import enabled_keys
        return enabled_keys()


class UserProfile(BaseModel):
    ROLES = [
        ("superadmin", "Super admin"),
        ("admin", "Administrator"),
        ("operator", "Operator (vouchers & sessions)"),
        ("reseller", "Reseller / agent"),
        ("viewer", "Read-only"),
        ("files", "File server & chat only"),
        ("cctv", "CCTV & alarms only (guards)"),
        ("dev", "Developer (code & pipelines only)"),
    ]
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=20, choices=ROLES, default="admin")
    phone = models.CharField(max_length=40, blank=True)

    def __str__(self):
        return f"{self.user} ({self.role})"


def role_of(user):
    if not user.is_authenticated:
        return None
    if user.is_superuser:
        return "superadmin"
    prof = getattr(user, "profile", None)
    return prof.role if prof else "viewer"


class AuditLog(BaseModel):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=40)
    object_type = models.CharField(max_length=60, blank=True)
    object_repr = models.CharField(max_length=200, blank=True)
    detail = models.JSONField(default=dict, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return f"{self.action} {self.object_repr}"


class AdminSeen(models.Model):
    """Where an admin signed in from lately: an Apply never shuts the admin page off from there (the firewall's
    admin lifeline, engine/nft.py)."""
    ip = models.GenericIPAddressField(unique=True)
    last_at = models.DateTimeField()

    KEEP_DAYS = 30

    @classmethod
    def note(cls, ip):
        import ipaddress
        from django.utils import timezone
        try:
            ip = str(ipaddress.ip_address(str(ip).strip()))
            cls.objects.update_or_create(ip=ip, defaults={"last_at": timezone.now()})
            cls.objects.filter(last_at__lt=timezone.now() - timezone.timedelta(days=cls.KEEP_DAYS)).delete()
        except Exception:                               # noqa: BLE001 — a bad address is no reason to fail a sign-in
            pass

    @classmethod
    def recent(cls):
        from django.utils import timezone
        return list(cls.objects.filter(last_at__gte=timezone.now() - timezone.timedelta(days=cls.KEEP_DAYS))
                    .order_by("-last_at").values_list("ip", flat=True)[:32])


class ApplyRecord(BaseModel):
    STATUS = [("applied", "Applied — awaiting confirm"), ("confirmed", "Confirmed"),
              ("rolled_back", "Rolled back"), ("failed", "Failed")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    status = models.CharField(max_length=20, choices=STATUS, default="applied")
    safe_seconds = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True)
    summary = models.JSONField(default=dict, blank=True)
    ruleset = models.TextField(blank=True)

    class Meta:
        ordering = ["-created"]


def audit(request_or_user, action, obj=None, **detail):
    user = getattr(request_or_user, "user", request_or_user)
    ip = getattr(request_or_user, "client_ip", None)
    AuditLog.objects.create(
        user=user if getattr(user, "is_authenticated", False) else None,
        action=action,
        object_type=obj.__class__.__name__ if obj is not None else "",
        object_repr=str(obj)[:200] if obj is not None else "",
        detail=detail,
        ip=ip,
    )


class ResourceSettings(SingletonModel):
    """System › Resources: who goes first when the box is busy (apps/core/resources.py)."""
    MODES = [("smart", "Smart — the box looks every minute and decides"), ("customers", "Customers first, always"),
             ("ai", "The AI first (after the hotspot)"), ("apps", "My web apps first (after the hotspot)"),
             ("off", "Leave everything as it is")]
    mode = models.CharField(max_length=10, choices=MODES, default="smart")
    guard = models.BooleanField(default=True, help_text="One web app can never take more than about half of the memory")
    relieve = models.BooleanField(default=True, help_text="Short of memory: an AI model nobody uses is put away first")

    def __str__(self):
        return "Resources"


class MailSettings(SingletonModel):
    """How the box sends email (System › Email): an SMTP account — Gmail, Outlook, the shop's own mail server.
    Empty: the box falls back to the EHS_EMAIL_* settings of /etc/easyhotspot (services/mail.py)."""
    SECURITY = [("starttls", "STARTTLS (port 587)"), ("ssl", "SSL/TLS (port 465)"), ("none", "None (port 25)")]
    enabled = models.BooleanField(default=False)
    host = models.CharField(max_length=200, blank=True)
    port = models.PositiveIntegerField(default=587)
    security = models.CharField(max_length=10, choices=SECURITY, default="starttls")
    username = models.CharField(max_length=200, blank=True)
    password_enc = models.TextField(blank=True, help_text="Encrypted with the box's secret key")
    from_name = models.CharField(max_length=120, blank=True)
    from_email = models.EmailField(blank=True)
    reply_to = models.EmailField(blank=True)
    last_test_at = models.DateTimeField(null=True, blank=True, editable=False)
    last_test_ok = models.BooleanField(default=False, editable=False)
    last_error = models.CharField(max_length=300, blank=True, editable=False)
    sent = models.PositiveIntegerField(default=0, editable=False, help_text="Emails sent through this account")
