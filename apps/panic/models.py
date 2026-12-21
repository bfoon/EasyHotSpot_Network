"""Community emergency (SOS): a panic button and voice notes for everyone on the box's Wi-Fi.

Anyone on the box's networks — hotspot customers without a voucher too — opens the emergency app (/sos/) and is
listening: a panic, an official alert or a voice note reaches every phone with the app within seconds, the EHS Talk
app, the captive portal, the staff's board and the admins' alerts. No internet is needed: everything goes through the
box. Voice notes are deleted from the box 24 hours after they were sent.
"""
import datetime
import hashlib
import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel

VOICE_HOURS = 24
KINDS = [("help", "Help needed"), ("medical", "Medical emergency"), ("fire", "Fire"), ("danger", "Danger / violence"),
         ("flood", "Flood or storm"), ("lost", "Lost person"), ("other", "Other emergency"),
         ("official", "Official alert"), ("checkin", "Are you safe?"), ("clear", "All clear")]
KIND_ICON = {"help": "🆘", "medical": "🚑", "fire": "🔥", "danger": "⚠️", "flood": "🌊", "lost": "🧒", "other": "❗",
             "official": "📢", "checkin": "🙋", "clear": "✅"}
LEVELS = [("emergency", "Emergency"), ("warning", "Warning"), ("info", "Information"), ("drill", "Drill (practice)")]
STATUSES = [("active", "Active"), ("handled", "Help is there"), ("ended", "Ended"), ("false", "False alarm")]
SOURCES = [("app", "Emergency app"), ("staff", "Staff"), ("partner", "Partner site"), ("terminal", "Terminal")]
GAMBIA = [{"name": "Police", "number": "117"}, {"name": "Ambulance", "number": "116"},
          {"name": "Fire & rescue", "number": "118"}]


def default_contacts():
    """The Gambia's national numbers on a box that counts in dalasi; elsewhere the owner fills them in."""
    try:
        from apps.core.models import ApplianceSettings
        if ApplianceSettings.get().currency.upper() == "GMD":
            return [dict(c) for c in GAMBIA]
    except Exception:                                      # noqa: BLE001 - first migration: no settings yet
        pass
    return []


class SosSettings(SingletonModel):
    title = models.CharField(max_length=60, default="Community emergency")
    area = models.CharField(max_length=80, blank=True, help_text="The place the alerts are about (blank: the business name)")
    who = models.CharField(max_length=8, default="anyone", choices=[
        ("anyone", "Anyone on the Wi-Fi (also without a voucher)"), ("signed", "People with a voucher or a login")],
        verbose_name="Who may press the panic button")
    scope = models.CharField(max_length=8, default="box", choices=[
        ("box", "Every phone on this box"), ("network", "Phones on the same Wi-Fi network")],
        verbose_name="Who a panic alerts")
    exact_to = models.CharField(max_length=10, default="responders", choices=[
        ("everyone", "Everyone"), ("responders", "Responders and staff only")],
        verbose_name="Who sees the exact spot (GPS)")
    hold_seconds = models.PositiveSmallIntegerField(default=2, verbose_name="Hold the button for (seconds)")
    limit = models.PositiveSmallIntegerField(default=3, verbose_name="Panics per phone in 10 minutes")
    auto_end_min = models.PositiveIntegerField(default=120, verbose_name="An alert nobody closes ends after (minutes)")
    voice_seconds = models.PositiveSmallIntegerField(default=60, verbose_name="Longest voice note (seconds)")
    keep_days = models.PositiveSmallIntegerField(default=30, verbose_name="Keep the alert history for (days)",
                                                 help_text="Voice notes and exact spots are always gone after 24 hours")
    talk = models.BooleanField(default=True, verbose_name="Also send to the EHS Talk app",
                               help_text="Alerts and voice notes arrive in the Support chat of everyone's Talk app")
    portal = models.BooleanField(default=True, verbose_name="Show the SOS button and alerts on the Wi-Fi login page")
    notify_admins = models.BooleanField(default=True, verbose_name="Alert the admins (e-mail, Telegram…)")
    partners = models.BooleanField(default=False, verbose_name="Send panics to partner sites (Boxes together)")
    accept_partners = models.BooleanField(default=True, verbose_name="Show the alerts of partner sites here")
    app_auto = models.BooleanField(default=True, verbose_name="Keep the phone app up to date",
                                   help_text="Once a day the box looks for a newer EHS SOS app on GitHub and "
                                             "downloads it only when it changed")
    contacts = models.JSONField(default=default_contacts, blank=True)
    places = models.JSONField(default=list, blank=True, help_text="Landmarks people pick: Main gate, Mosque, School…")
    instructions = models.TextField(blank=True, default="", help_text="Shown in the app: meeting point, first aid kit…")
    screen_key = models.CharField(max_length=32, default="", blank=True, editable=False)

    def area_name(self):
        if self.area:
            return self.area
        from apps.core.models import ApplianceSettings
        return ApplianceSettings.get().business_name


def _hash(token):
    return hashlib.sha256(f"sos:{token}".encode()).hexdigest()


class SosDevice(BaseModel):
    """A phone (or a browser) with the emergency app: known by a token it keeps, its MAC and its Wi-Fi network."""
    token_hash = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=60, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    mac = models.CharField(max_length=17, blank=True, db_index=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    network = models.ForeignKey("network.Network", null=True, blank=True, on_delete=models.SET_NULL)
    network_name = models.CharField(max_length=40, blank=True)
    user_agent = models.CharField(max_length=200, blank=True)
    signed = models.BooleanField(default=False, help_text="Has a voucher or a login on the Wi-Fi")
    responder = models.BooleanField(default=False, help_text="A warden, nurse or guard: gets the exact spot and is "
                                                             "counted when coming to help")
    blocked = models.BooleanField(default=False, help_text="May listen, may not raise alerts (misuse)")
    secure = models.BooleanField(default=False, help_text="Uses the secure address (voice, location, notifications)")
    last_seen = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-last_seen"]

    @classmethod
    def new(cls, **kw):
        token = secrets.token_urlsafe(24)
        return cls.objects.create(token_hash=_hash(token), **kw), token

    @classmethod
    def by_token(cls, token):
        return cls.objects.filter(token_hash=_hash(token)).first() if token else None

    @property
    def online(self):
        return self.last_seen >= timezone.now() - datetime.timedelta(minutes=3)

    @property
    def uses_app(self):
        """The EHS SOS app for Android (mobile_sos/): it says so in its User-Agent."""
        return self.user_agent.startswith("EHS-SOS/")

    def label(self):
        if self.name:
            return self.name
        return f"Phone …{self.mac[-5:].upper()}" if self.mac else "A phone"

    def __str__(self):
        return self.label()


class Alert(BaseModel):
    kind = models.CharField(max_length=10, choices=KINDS, default="help")
    level = models.CharField(max_length=10, choices=LEVELS, default="emergency")
    status = models.CharField(max_length=8, choices=STATUSES, default="active", db_index=True)
    source = models.CharField(max_length=8, choices=SOURCES, default="app")
    title = models.CharField(max_length=120)
    text = models.TextField(blank=True)
    place = models.CharField(max_length=120, blank=True, help_text="Where, in words: a landmark")
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    accuracy = models.PositiveIntegerField(null=True, blank=True)
    device = models.ForeignKey(SosDevice, null=True, blank=True, on_delete=models.SET_NULL, related_name="alerts")
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    sender = models.CharField(max_length=80, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    network = models.ForeignKey("network.Network", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    network_name = models.CharField(max_length=40, blank=True)
    only_network = models.BooleanField(default=False, help_text="Only phones on that network")
    partner = models.CharField(max_length=60, blank=True, help_text="The partner site it came from")
    remote_id = models.CharField(max_length=40, blank=True, db_index=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.CharField(max_length=80, blank=True)
    reached = models.PositiveIntegerField(default=0, help_text="Phones and apps it was sent to")
    talk_ids = models.JSONField(default=list, blank=True)
    spot_cleared = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created"]

    @property
    def icon(self):
        return KIND_ICON.get(self.kind, "❗")

    @property
    def active(self):
        return self.status == "active"

    def where(self):
        bits = [b for b in (self.place, self.network_name and f"{self.network_name} Wi-Fi", self.partner) if b]
        return " · ".join(bits)

    def __str__(self):
        return self.title


class AlertReply(BaseModel):
    """What a phone (or the staff) answered: coming to help, safe, needs help, seen, a short note."""
    alert = models.ForeignKey(Alert, on_delete=models.CASCADE, related_name="replies")
    device = models.ForeignKey(SosDevice, null=True, blank=True, on_delete=models.CASCADE, related_name="replies")
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    kind = models.CharField(max_length=8, choices=[("coming", "Coming to help"), ("safe", "I'm safe"),
                                                    ("need", "I need help"), ("seen", "Seen"), ("note", "Note")])
    name = models.CharField(max_length=80, blank=True)
    text = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["created"]


class VoiceNote(BaseModel):
    """A voice note to everyone (or about one alert). The box deletes it — and every copy — after 24 hours."""
    alert = models.ForeignKey(Alert, null=True, blank=True, on_delete=models.SET_NULL, related_name="voice")
    device = models.ForeignKey(SosDevice, null=True, blank=True, on_delete=models.SET_NULL, related_name="voice")
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    sender = models.CharField(max_length=80, blank=True)
    network = models.ForeignKey("network.Network", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    network_name = models.CharField(max_length=40, blank=True)
    only_network = models.BooleanField(default=False)
    file = models.CharField(max_length=200)
    mime = models.CharField(max_length=40)
    seconds = models.PositiveSmallIntegerField(default=0)
    size = models.PositiveIntegerField(default=0)
    plays = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField(db_index=True)
    talk_ids = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-created"]

    def save(self, *a, **kw):
        if not self.expires_at:
            self.expires_at = timezone.now() + datetime.timedelta(hours=VOICE_HOURS)
        super().save(*a, **kw)

    @property
    def expired(self):
        return self.expires_at <= timezone.now()
