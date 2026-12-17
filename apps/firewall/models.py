import ipaddress
import re

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models

from apps.core.models import BaseModel, SingletonModel

ZONES = [("", "Any"), ("wan", "WAN"), ("lan", "LAN"), ("hotspot", "Hotspot"), ("guest", "Guest"), ("mgmt", "Management")]


DOMAIN_RE = re.compile(r"^(\*\.)?([a-z0-9]([a-z0-9\-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def validate_addr(value):
    if not value:
        return
    try:
        if "-" in value:
            a, b = value.split("-", 1)
            ipaddress.IPv4Address(a)
            ipaddress.IPv4Address(b)
        else:
            ipaddress.IPv4Network(value, strict=False)
    except ValueError:
        raise ValidationError("Use an IP, network (10.0.0.0/24) or range (10.0.0.5-10.0.0.9)")


def validate_ports(value):
    if not value:
        return
    for p in value.replace(" ", "").split(","):
        bits = p.split("-")
        try:
            nums = [int(b) for b in bits]
        except ValueError:
            raise ValidationError("Ports like 80,443 or 8000-8100")
        if len(nums) > 2 or not all(0 < n <= 65535 for n in nums):
            raise ValidationError("Ports must be 1–65535")


class AddressList(BaseModel):
    name = models.CharField(max_length=30, unique=True, validators=[RegexValidator(r"^[a-z0-9_]+$", "lowercase, digits, _")])
    description = models.CharField(max_length=120, blank=True)
    entries = models.TextField(blank=True, help_text="One IP / network / range per line")
    source_url = models.URLField(blank=True, help_text="Optional: auto-update from a URL (e.g. country IP blocks)")
    preset = models.CharField(max_length=20, blank=True, editable=False, help_text="Created by a rule pack")
    last_updated = models.DateTimeField(null=True, blank=True, editable=False)

    def entry_list(self):
        out = []
        for line in self.entries.splitlines():
            line = line.split("#")[0].strip()
            if line:
                out.append(line)
        return out

    def clean(self):
        bad = []
        for e in self.entry_list():
            try:
                validate_addr(e)
            except ValidationError:
                if not DOMAIN_RE.match(e.lower().rstrip(".")):
                    bad.append(e)
        if bad:
            raise ValidationError(f"{', '.join(bad[:3])}: use an IP, network (10.0.0.0/24), range "
                                  "(10.0.0.5-10.0.0.9) or a site name (example.com)")

    def __str__(self):
        return self.name


class FirewallRule(BaseModel):
    CHAINS = [("forward", "Through the box (clients ↔ internet)"), ("input", "To the box itself")]
    ACTIONS = [("accept", "Allow"), ("drop", "Drop silently"), ("reject", "Reject")]
    PROTOS = [("any", "Any"), ("tcp", "TCP"), ("udp", "UDP"), ("icmp", "ICMP")]
    position = models.PositiveIntegerField(default=100, help_text="Lower runs first")
    enabled = models.BooleanField(default=True)
    chain = models.CharField(max_length=10, choices=CHAINS, default="forward")
    action = models.CharField(max_length=10, choices=ACTIONS, default="drop")
    src_zone = models.CharField(max_length=10, choices=ZONES, blank=True, verbose_name="From zone")
    dst_zone = models.CharField(max_length=10, choices=ZONES, blank=True, verbose_name="To zone")
    src = models.CharField(max_length=40, blank=True, validators=[validate_addr], verbose_name="Source address")
    src_list = models.ForeignKey(AddressList, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                 verbose_name="Source address list")
    dst = models.CharField(max_length=40, blank=True, validators=[validate_addr], verbose_name="Destination address")
    dst_list = models.ForeignKey(AddressList, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                 verbose_name="Destination address list")
    proto = models.CharField(max_length=5, choices=PROTOS, default="any", verbose_name="Protocol")
    dport = models.CharField(max_length=60, blank=True, validators=[validate_ports], verbose_name="Destination ports")
    sport = models.CharField(max_length=60, blank=True, validators=[validate_ports], verbose_name="Source ports")
    days = models.CharField(max_length=20, blank=True, help_text="Schedule days 0=Mon … 6=Sun, e.g. 0,1,2,3,4")
    time_start = models.CharField(max_length=5, blank=True, help_text="HH:MM")
    time_end = models.CharField(max_length=5, blank=True, help_text="HH:MM")
    conn_limit = models.PositiveIntegerField(null=True, blank=True, verbose_name="Match when connections over")
    rate_limit = models.PositiveIntegerField(null=True, blank=True, verbose_name="Match when packets/sec over")
    log = models.BooleanField(default=False)
    comment = models.CharField(max_length=120, blank=True)
    preset = models.CharField(max_length=40, blank=True, db_index=True, editable=False,
                              help_text="Rule pack that created this rule (Firewall › Rule packs)")

    class Meta:
        ordering = ["position", "created"]

    def clean(self):
        if (self.dport or self.sport) and self.proto not in ("tcp", "udp"):
            raise ValidationError({"proto": "Ports need TCP or UDP"})
        if bool(self.time_start) != bool(self.time_end):
            raise ValidationError("Set both start and end time")
        if self.days:
            try:
                d = [int(x) for x in self.days.split(",")]
                assert all(0 <= x <= 6 for x in d)
            except (ValueError, AssertionError):
                raise ValidationError({"days": "Use numbers 0–6 separated by commas"})

    def as_cfg(self):
        sch = None
        if self.days or self.time_start:
            sch = {"days": [int(x) for x in self.days.split(",")] if self.days else [],
                   "start": self.time_start, "end": self.time_end}
        return {"chain": self.chain, "action": self.action, "src_zone": self.src_zone, "dst_zone": self.dst_zone,
                "src": self.src, "dst": self.dst, "src_list": self.src_list.name if self.src_list else None,
                "dst_list": self.dst_list.name if self.dst_list else None, "proto": self.proto,
                "dport": self.dport, "sport": self.sport, "schedule": sch, "conn_limit": self.conn_limit,
                "rate_limit": self.rate_limit, "log": self.log, "comment": self.comment}

    def __str__(self):
        return self.comment or f"{self.get_action_display()} {self.src_zone or '*'}→{self.dst_zone or '*'} {self.proto}"


class PortForward(BaseModel):
    PROTOS = [("tcp", "TCP"), ("udp", "UDP"), ("both", "TCP + UDP")]
    enabled = models.BooleanField(default=True)
    wan = models.ForeignKey("network.WanLink", null=True, blank=True, on_delete=models.CASCADE,
                            help_text="Blank = all WANs")
    proto = models.CharField(max_length=4, choices=PROTOS, default="tcp")
    ext_port = models.CharField(max_length=20, validators=[validate_ports], verbose_name="External port(s)")
    to_ip = models.CharField(max_length=15, verbose_name="Internal IP")
    to_port = models.PositiveIntegerField(null=True, blank=True, verbose_name="Internal port")
    src = models.CharField(max_length=40, blank=True, validators=[validate_addr], verbose_name="Only from")
    comment = models.CharField(max_length=120, blank=True)

    def __str__(self):
        return f"{self.ext_port}/{self.proto} → {self.to_ip}:{self.to_port or self.ext_port}"


class FirewallSettings(SingletonModel):
    bruteforce = models.BooleanField(default=True, verbose_name="SSH brute-force protection")
    conn_limit_per_client = models.PositiveIntegerField(default=500, help_text="0 = unlimited. Stops one torrent client choking everyone")
    isolate_hotspot = models.BooleanField(default=True, verbose_name="Isolate hotspot from private LAN")
    wan_access = models.BooleanField(default=False, verbose_name="Allow web UI / SSH from WAN")
    mgmt_allow_from = models.TextField(blank=True, help_text="Extra IPs/networks allowed to manage the box, one per line")
    ssh_port = models.PositiveIntegerField(default=22)

    class Meta:
        verbose_name = "Firewall settings"
