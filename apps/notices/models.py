"""Notifications: who hears about what, and how. The accounts WhatsApp and text messages go out with (System › WhatsApp,
System › Text messages), the people, one line per service of the box, and what was sent."""
from django.db import models

from apps.core.models import BaseModel, SingletonModel

CHANNELS = [("email", "Email"), ("whatsapp", "WhatsApp"), ("sms", "Text message")]
LEVELS = [("info", "Everything"), ("warning", "Warnings and worse"), ("critical", "Only when it is urgent"), ("off", "Nothing")]


class _Account(SingletonModel):
    enabled = models.BooleanField(default=False)
    country = models.CharField(max_length=5, default="220", help_text="Country code put before numbers written without one")
    secret_enc = models.TextField(blank=True, help_text="Encrypted with the box's secret key")
    last_test_at = models.DateTimeField(null=True, blank=True, editable=False)
    last_test_ok = models.BooleanField(default=False, editable=False)
    last_error = models.CharField(max_length=300, blank=True, editable=False)
    sent = models.PositiveIntegerField(default=0, editable=False)

    class Meta:
        abstract = True

    @property
    def secret(self):
        from apps.core.services import mail
        return mail.unlock(self.secret_enc)

    @secret.setter
    def secret(self, value):
        from apps.core.services import mail
        self.secret_enc = mail.lock(value)


class WhatsAppSettings(_Account):
    PROVIDERS = [("callmebot", "CallMeBot"), ("meta", "WhatsApp Business (Meta)"), ("twilio", "Twilio")]
    provider = models.CharField(max_length=12, choices=PROVIDERS, default="callmebot")
    account = models.CharField(max_length=80, blank=True, help_text="Meta: phone number ID. Twilio: account SID")
    business = models.CharField(max_length=80, blank=True, help_text="Meta: WhatsApp Business account ID (to make the template)")
    sender = models.CharField(max_length=40, blank=True, help_text="Twilio: the WhatsApp number it sends from")
    template = models.CharField(max_length=100, blank=True, help_text="Meta: name of an approved template with one variable. Twilio: ContentSid")
    language = models.CharField(max_length=12, default="en")

    class Meta:
        verbose_name = "WhatsApp settings"


class SmsSettings(_Account):
    PROVIDERS = [("phone", "An Android phone with a SIM"), ("africastalking", "Africa's Talking"), ("twilio", "Twilio"), ("http", "Another SMS service")]
    provider = models.CharField(max_length=16, choices=PROVIDERS, default="phone")
    account = models.CharField(max_length=120, blank=True, help_text="User name, or Twilio's account SID")
    sender = models.CharField(max_length=40, blank=True, help_text="The number or name it comes from")
    url = models.CharField(max_length=400, blank=True, help_text="Phone: its address. Another service: the address with {to} and {text}")
    body = models.TextField(blank=True, help_text="Another service: what is posted; empty: a plain GET")
    per_hour = models.PositiveIntegerField(default=20, help_text="At most so many texts an hour to one person (0: no limit)")

    class Meta:
        verbose_name = "SMS settings"


class Person(BaseModel):
    """Somebody who hears from the box. Not an account: a technician, the owner's second phone…"""
    name = models.CharField(max_length=60)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, blank=True, help_text="For text messages")
    whatsapp = models.CharField(max_length=30, blank=True, help_text="Empty: the phone number")
    whatsapp_key = models.CharField(max_length=200, blank=True, help_text="CallMeBot: this person's own key (kept encrypted)")
    quiet_from = models.TimeField(null=True, blank=True)
    quiet_to = models.TimeField(null=True, blank=True)
    enabled = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class ServiceRule(BaseModel):
    """One line of the table: what of this service is told, how, and to whom. "*" is the line for everything else."""
    source = models.CharField(max_length=40, unique=True)
    level = models.CharField(max_length=8, choices=LEVELS, default="warning")
    channels = models.JSONField(default=list, blank=True)
    people = models.ManyToManyField(Person, blank=True, related_name="rules", help_text="Nobody chosen: everybody")
    words = models.CharField(max_length=200, blank=True, help_text="Only when one of these words is in it (comma between them)")

    class Meta:
        ordering = ["source"]

    def __str__(self):
        return self.source


class Delivery(BaseModel):
    STATUS = [("waiting", "Waiting"), ("sent", "Sent"), ("failed", "Not sent"), ("skipped", "Left out")]
    alert = models.ForeignKey("monitoring.Alert", null=True, blank=True, on_delete=models.CASCADE, related_name="deliveries")
    person = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="deliveries")
    channel = models.CharField(max_length=10, choices=CHANNELS)
    to = models.CharField(max_length=254, blank=True)
    status = models.CharField(max_length=8, choices=STATUS, default="waiting")
    tries = models.PositiveSmallIntegerField(default=0)
    next_try = models.DateTimeField(null=True, blank=True, db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-created"]
        constraints = [models.UniqueConstraint(fields=["alert", "person", "channel"], name="notices_once_each")]
