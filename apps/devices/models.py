import base64
import hashlib

from django.conf import settings
from django.db import models

from apps.core.models import BaseModel


def _fernet():
    from cryptography.fernet import Fernet
    key = base64.urlsafe_b64encode(hashlib.sha256(settings.SECRET_KEY.encode()).digest())
    return Fernet(key)


def encrypt(text):
    return _fernet().encrypt(text.encode()).decode() if text else ""


def decrypt(token):
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except Exception:
        return ""


class Site(BaseModel):
    name = models.CharField(max_length=80)
    address = models.CharField(max_length=200, blank=True)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    contact = models.CharField(max_length=80, blank=True)

    def __str__(self):
        return self.name


class Device(BaseModel):
    KINDS = [("gateway", "This EasyHotSpot box"), ("router", "Router"), ("ap", "Wi-Fi access point"),
             ("switch", "Switch"), ("ptp", "Point-to-point link"), ("cpe", "Customer CPE"), ("server", "Server"),
             ("camera", "Camera / NVR"), ("olt", "OLT / ONU"), ("ups", "UPS / power"), ("printer", "Printer"),
             ("client", "Client device"), ("other", "Other")]
    STATUS = [("up", "Up"), ("down", "Down"), ("warn", "Degraded"), ("unknown", "Unknown")]
    BACKUP = [("none", "No config backup"), ("mikrotik", "MikroTik RouterOS (/export)"),
              ("openwrt", "OpenWrt (uci export)"), ("ubiquiti", "Ubiquiti airOS / UniFi"),
              ("cisco", "Cisco IOS (show run)"), ("linux", "Linux (/etc tarball)")]
    name = models.CharField(max_length=80)
    kind = models.CharField(max_length=10, choices=KINDS, default="ap")
    ip = models.GenericIPAddressField(protocol="IPv4", null=True, blank=True, verbose_name="IP address")
    mac = models.CharField(max_length=17, blank=True, db_index=True, verbose_name="MAC address")
    vendor = models.CharField(max_length=60, blank=True)
    model = models.CharField(max_length=80, blank=True)
    firmware = models.CharField(max_length=80, blank=True)
    site = models.ForeignKey(Site, null=True, blank=True, on_delete=models.SET_NULL)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="children",
                               verbose_name="Uplink device", help_text="What this device connects to (builds the topology)")
    uplink_kind = models.CharField(max_length=10, default="ethernet", choices=[
        ("ethernet", "Ethernet"), ("wireless", "Wireless"), ("fiber", "Fibre"), ("vpn", "VPN")])
    uplink_port = models.CharField(max_length=40, blank=True)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    monitor = models.BooleanField(default=True, verbose_name="Monitor (ping)")
    alert = models.BooleanField(default=True, verbose_name="Alert when down")
    snmp_community = models.CharField(max_length=60, blank=True)
    backup_kind = models.CharField(max_length=10, choices=BACKUP, default="none", verbose_name="Config backup")
    ssh_port = models.PositiveIntegerField(default=22)
    ssh_user = models.CharField(max_length=60, blank=True)
    ssh_password = models.CharField(max_length=400, blank=True, help_text="Stored encrypted")
    web_url = models.URLField(blank=True, help_text="Management page link")
    notes = models.TextField(blank=True)
    discovered = models.BooleanField(default=False, editable=False)
    status = models.CharField(max_length=8, choices=STATUS, default="unknown", editable=False)
    last_seen = models.DateTimeField(null=True, blank=True, editable=False)
    latency_ms = models.FloatField(null=True, blank=True, editable=False)
    loss_pct = models.FloatField(null=True, blank=True, editable=False)
    down_since = models.DateTimeField(null=True, blank=True, editable=False)
    fail_count = models.PositiveIntegerField(default=0, editable=False)
    pos_x = models.FloatField(null=True, blank=True, editable=False)
    pos_y = models.FloatField(null=True, blank=True, editable=False)
    clients_now = models.PositiveIntegerField(default=0, editable=False)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if self.ssh_password and not self.ssh_password.startswith("gAAAA"):
            self.ssh_password = encrypt(self.ssh_password)
        if self.mac:
            self.mac = self.mac.lower().replace("-", ":")
        super().save(*args, **kwargs)

    def get_ssh_password(self):
        return decrypt(self.ssh_password)


class Link(BaseModel):
    """Extra topology links beyond the uplink tree (rings, meshes, backup paths)."""
    a = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="links_a")
    b = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="links_b")
    kind = models.CharField(max_length=10, default="ethernet", choices=Device._meta.get_field("uplink_kind").choices)
    label = models.CharField(max_length=60, blank=True)

    def __str__(self):
        return f"{self.a} ↔ {self.b}"


class DevicePing(models.Model):
    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="pings")
    ts = models.DateTimeField(db_index=True)
    rtt = models.FloatField(null=True)
    loss = models.FloatField(default=0)

    class Meta:
        indexes = [models.Index(fields=["device", "ts"])]


class DeviceEvent(BaseModel):
    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="events")
    kind = models.CharField(max_length=12)
    message = models.CharField(max_length=300)

    class Meta:
        ordering = ["-created"]


class ConfigBackup(BaseModel):
    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="config_backups")
    content = models.TextField()
    sha256 = models.CharField(max_length=64)
    changed = models.BooleanField(default=True)
    error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-created"]
