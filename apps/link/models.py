"""
EasyHotSpot Link — the phone app's private, end-to-end encrypted tunnel to this box (WireGuard).

Each paired phone is a WireGuard peer with its own key and tunnel address.  The phone reaches the box by
the best path that works: the office LAN, the box's public address (direct or opened on the ISP router with
UPnP / NAT-PMP), or a relay (your own, or TapTap) that only forwards encrypted packets.
"""
import hashlib
import ipaddress
import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel

RELAY_MODES = [("off", "No relay (LAN and public address only)"),
               ("own", "My own relay (ehs-relay on a VPS)"),
               ("taptap", "TapTap Network relay")]


def _default_subnet():
    """A per-box /24 inside 10.250.0.0/16, derived from the hardware id, so a phone that manages several
    boxes never sees two with the same tunnel network."""
    try:
        from apps.taptap.models import TapTapLink
        seed = TapTapLink.get().appliance_id or ""
    except Exception:
        seed = ""
    seed = seed or secrets.token_hex(8)
    n = int(hashlib.sha256(seed.encode()).hexdigest(), 16) % 250 + 1
    return f"10.250.{n}.0/24"


class LinkSettings(SingletonModel):
    subnet = models.CharField(max_length=18, blank=True, help_text="Tunnel network, e.g. 10.250.17.0/24")
    port = models.PositiveIntegerField(default=51821, help_text="UDP port of the tunnel")
    public_host = models.CharField(max_length=200, blank=True, verbose_name="Public name or address",
                                   help_text="Optional: a DNS name (e.g. dynamic DNS) phones use to reach this box")
    allow_lan = models.BooleanField(default=False, verbose_name="Phones may reach the office network",
                                    help_text="Cameras, printers and PCs on the LAN become reachable through the tunnel")
    upnp = models.BooleanField(default=True, verbose_name="Open the port on the ISP router (UPnP / NAT-PMP)")
    relay_mode = models.CharField(max_length=8, choices=RELAY_MODES, default="off")
    relay_url = models.CharField(max_length=200, blank=True, verbose_name="Relay control address",
                                 help_text="Your relay: http://relay.example.com:51831")
    relay_secret_enc = models.TextField(blank=True)
    relay_tenant = models.CharField(max_length=40, default="default")
    box_public_key = models.CharField(max_length=60, blank=True, editable=False)
    reach = models.JSONField(default=dict, blank=True, editable=False, help_text="Last reachability check")
    checked_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "Phone app & tunnel settings"

    def save(self, *a, **kw):
        if not self.subnet:
            self.subnet = _default_subnet()
        super().save(*a, **kw)

    @property
    def relay_secret(self):
        from apps.devices.models import decrypt
        return decrypt(self.relay_secret_enc)

    @relay_secret.setter
    def relay_secret(self, v):
        from apps.devices.models import encrypt
        self.relay_secret_enc = encrypt(v) if v else ""

    @property
    def network(self):
        return ipaddress.IPv4Network(self.subnet, strict=False)

    @property
    def box_ip(self):
        return str(self.network.network_address + 1)

    def __str__(self):
        return "Phone app & tunnel"


class LinkDevice(BaseModel):
    ROLES = [("admin", "Full control"), ("viewer", "View only")]
    name = models.CharField(max_length=80)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="link_devices",
                             help_text="The app acts as this person")
    role = models.CharField(max_length=8, choices=ROLES, default="admin")
    public_key = models.CharField(max_length=60, unique=True)
    ip = models.GenericIPAddressField(unique=True)
    token_hash = models.CharField(max_length=64, db_index=True)
    token_hint = models.CharField(max_length=12, blank=True)
    secret_enc = models.TextField(blank=True, help_text="Private key + API token until the phone has scanned the QR")
    pairing_until = models.DateTimeField(null=True, blank=True)
    relay = models.JSONField(default=dict, blank=True, help_text="Relay port pair for this phone")
    platform = models.CharField(max_length=40, blank=True)
    app_version = models.CharField(max_length=20, blank=True)
    endpoint = models.CharField(max_length=60, blank=True, help_text="Where the phone is coming from")
    last_handshake = models.DateTimeField(null=True, blank=True)
    last_api = models.DateTimeField(null=True, blank=True)
    rx = models.BigIntegerField(default=0)
    tx = models.BigIntegerField(default=0)
    revoked = models.BooleanField(default=False)

    class Meta:
        ordering = ["revoked", "name"]

    def __str__(self):
        return self.name

    @staticmethod
    def hash(token):
        return hashlib.sha256(token.encode()).hexdigest()

    @property
    def online(self):
        return bool(self.last_handshake and (timezone.now() - self.last_handshake).total_seconds() < 180)

    @property
    def path(self):
        ep = self.endpoint or ""
        r = self.relay or {}
        if r.get("host") and ep.startswith(r.get("ip", "\0") + ":"):
            return "relay"
        if not ep:
            return ""
        try:
            ip = ipaddress.ip_address(ep.rsplit(":", 1)[0].strip("[]"))
            return "lan" if ip.is_private else "direct"
        except ValueError:
            return ""
