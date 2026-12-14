"""EHS Talk: calls and messages on the box.

Everyone gets a short number on the box: staff 1000–1999, desk phones 2000–2999, customers 3000–9999; the
support line is 100. Partner boxes are reached with their two-digit site code in front (21 3456), real phone
numbers through the outside line (a SIP trunk) for the plans allowed to."""
import hashlib
import random
import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel

ACCESS = [("off", "No calls or messages"), ("support", "Only the support line"),
          ("onnet", "On the Wi-Fi and partner sites"), ("world", "Also real phone numbers")]
RANK = {"off": 0, "support": 1, "onnet": 2, "world": 3}
RANGES = {"staff": (1000, 1999), "phone": (2000, 2999), "member": (3000, 9999), "voucher": (3000, 9999),
          "guest": (3000, 9999)}


class TalkSettings(SingletonModel):
    site_code = models.CharField(max_length=2, default="", blank=True,
                                 help_text="Two digits partner sites dial in front of a number here (e.g. 21 → 21 3456)")
    networks = models.JSONField(default=list, blank=True, help_text="Networks where people can call (empty = all)")
    guests = models.CharField(max_length=8, choices=ACCESS, default="support",
                              verbose_name="People without a voucher (on the Wi-Fi)")
    staff_access = models.CharField(max_length=8, choices=ACCESS, default="world", verbose_name="Staff and desk phones")
    support_name = models.CharField(max_length=40, default="Support")
    support_ring = models.PositiveIntegerField(default=25, verbose_name="Ring support for (seconds)")
    welcome = models.CharField(max_length=300, blank=True,
                               default="Welcome! Calls and messages on our Wi-Fi are part of your plan.")
    discoverable = models.BooleanField(default=False, verbose_name="New customers appear in the directory",
                                       help_text="Off: people find each other only by number")
    max_file_mb = models.PositiveIntegerField(default=16, verbose_name="Largest picture, voice note or file (MB)")
    keep_days = models.PositiveIntegerField(default=90, verbose_name="Keep messages for (days)")
    rtp_start = models.PositiveIntegerField(default=10000)
    rtp_end = models.PositiveIntegerField(default=10999)
    updated_at = models.DateTimeField(default=timezone.now)

    SUPPORT = "100"
    ECHO = "600"

    def __str__(self):
        return "Talk settings"

    @classmethod
    def get(cls):
        obj = super().get()
        if not obj.site_code:
            obj.site_code = str(random.randint(10, 98))
            obj.save(update_fields=["site_code"])
        return obj


class Trunk(SingletonModel):
    """The outside line: a SIP trunk from a phone company (Africell, QCell, Gamtel, a VoIP provider)."""
    enabled = models.BooleanField(default=False)
    name = models.CharField(max_length=40, default="Outside line")
    host = models.CharField(max_length=120, blank=True, help_text="The provider's SIP server, e.g. sip.provider.gm")
    port = models.PositiveIntegerField(default=5060)
    username = models.CharField(max_length=80, blank=True)
    password = models.CharField(max_length=120, blank=True)
    register = models.BooleanField(default=True, help_text="The provider expects this box to register")
    caller_id = models.CharField(max_length=20, blank=True, help_text="Your number, shown to the people you call")
    country = models.CharField(max_length=4, default="220", help_text="Country code added to 7-digit numbers")
    inbound = models.CharField(max_length=8, default="100", help_text="Calls from outside ring this number (100 = support)")
    price_per_min = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    currency = models.CharField(max_length=8, default="GMD")

    def __str__(self):
        return self.name

    def ready(self):
        return self.enabled and bool(self.host)


class TalkUser(BaseModel):
    KINDS = [("staff", "Staff"), ("phone", "Desk phone"), ("member", "Member"), ("voucher", "Voucher customer"),
             ("guest", "Guest")]
    number = models.CharField(max_length=6, unique=True)
    name = models.CharField(max_length=60)
    kind = models.CharField(max_length=8, choices=KINDS)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE,
                             related_name="talk")
    member = models.ForeignKey("hotspot.Member", null=True, blank=True, on_delete=models.CASCADE, related_name="talk")
    voucher = models.ForeignKey("hotspot.Voucher", null=True, blank=True, on_delete=models.CASCADE,
                                related_name="talk")
    mac = models.CharField(max_length=17, blank=True, db_index=True)
    sip_secret = models.CharField(max_length=40, default="")
    token_hash = models.CharField(max_length=64, blank=True, db_index=True)
    enabled = models.BooleanField(default=True)
    discoverable = models.BooleanField(default=False)
    support = models.BooleanField(default=False, help_text="Rings when someone calls the support line")
    network = models.ForeignKey("network.Network", null=True, blank=True, on_delete=models.SET_NULL,
                                help_text="Desk phones: the network it is plugged into")
    note = models.CharField(max_length=120, blank=True)
    last_seen = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["number"]

    def __str__(self):
        return f"{self.number} {self.name}"

    def save(self, *a, **kw):
        if not self.sip_secret:
            self.sip_secret = secrets.token_urlsafe(18)
        if not self.number:
            self.number = free_number(self.kind)
        super().save(*a, **kw)

    def new_token(self):
        t = secrets.token_urlsafe(32)
        self.token_hash = hash_token(t)
        self.save(update_fields=["token_hash", "updated"])
        return t

    def access(self, st=None):
        """What this number may do right now: off / support / onnet / world."""
        st = st or TalkSettings.get()
        if not self.enabled:
            return "off"
        if self.kind in ("staff", "phone"):
            return st.staff_access
        if self.kind == "guest":
            return st.guests
        owner = self.member or self.voucher
        if owner is None:
            return st.guests
        if self.voucher is not None and self.voucher.status not in ("unused", "active"):
            return st.guests                    # spent or expired: like anyone without a voucher
        if self.member is not None and (not self.member.active or (
                self.member.expires_at and self.member.expires_at < timezone.now())):
            return st.guests
        return max(owner.plan.talk or "onnet", st.guests, key=lambda a: RANK.get(a, 0))

    def webrtc(self):
        return self.kind != "phone"


def hash_token(t):
    return hashlib.sha256(t.encode()).hexdigest()


def free_number(kind):
    lo, hi = RANGES.get(kind, (3000, 9999))
    used = set(TalkUser.objects.values_list("number", flat=True))
    for _ in range(200):                                   # customers get a random-looking number, staff in order
        n = str(random.randint(lo, hi)) if kind not in ("staff", "phone") else None
        if n and n not in used:
            return n
        if n is None:
            break
    for i in range(lo, hi + 1):
        if str(i) not in used:
            return str(i)
    raise ValueError("no free numbers left")


class PartnerRoute(BaseModel):
    """How to reach a partner (or team) box's numbers: its site code and its address for calls."""
    peer = models.OneToOneField("team.Peer", on_delete=models.CASCADE, related_name="talk_route")
    site_code = models.CharField(max_length=2)
    address = models.GenericIPAddressField(protocol="IPv4", help_text="Where its call server is")
    my_address = models.GenericIPAddressField(protocol="IPv4", null=True, blank=True,
                                              help_text="This box's address as the partner sees it")
    name = models.CharField(max_length=60, blank=True)
    ok = models.BooleanField(default=True)
    checked_at = models.DateTimeField(default=timezone.now)
    numbers = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["site_code"]


class Message(BaseModel):
    KINDS = [("text", "Text"), ("voice", "Voice note"), ("image", "Picture"), ("file", "File"), ("call", "Call"),
             ("system", "Notice")]
    sender = models.CharField(max_length=8, db_index=True, help_text="Number; partner numbers have their site code")
    sender_name = models.CharField(max_length=60, blank=True)
    to = models.CharField(max_length=8, db_index=True)
    kind = models.CharField(max_length=8, choices=KINDS, default="text")
    text = models.TextField(blank=True)
    file = models.CharField(max_length=200, blank=True)
    mime = models.CharField(max_length=80, blank=True)
    size = models.PositiveIntegerField(default=0)
    seconds = models.PositiveIntegerField(default=0)
    read_at = models.DateTimeField(null=True, blank=True)
    remote = models.CharField(max_length=2, blank=True, help_text="Site code when it came from or went to a partner")
    relayed = models.BooleanField(default=False)
    tries = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["created"]
        indexes = [models.Index(fields=["to", "created"]), models.Index(fields=["sender", "created"])]


class Call(BaseModel):
    KINDS = [("local", "On the Wi-Fi"), ("partner", "Partner site"), ("outside", "Phone number"),
             ("support", "Support line"), ("inbound", "From outside")]
    uid = models.CharField(max_length=64, unique=True)
    started = models.DateTimeField(db_index=True)
    caller = models.CharField(max_length=32)
    caller_name = models.CharField(max_length=60, blank=True)
    callee = models.CharField(max_length=32)
    kind = models.CharField(max_length=8, choices=KINDS, default="local")
    seconds = models.PositiveIntegerField(default=0, help_text="Talking time")
    ringing = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=12, default="answered")    # answered / no answer / busy / failed
    cost = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    class Meta:
        ordering = ["-started"]
