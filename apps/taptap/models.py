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
