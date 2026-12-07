from django.db import models

from apps.core.models import BaseModel


class MetricSample(models.Model):
    """Raw samples (kept ~48h). Keys: cpu, mem, disk, temp, load, sessions, if:<dev>:rx, wan:<name>:rtt …"""
    key = models.CharField(max_length=60)
    ts = models.DateTimeField(db_index=True)
    value = models.FloatField()

    class Meta:
        indexes = [models.Index(fields=["key", "ts"])]


class MetricHourly(models.Model):
    key = models.CharField(max_length=60)
    hour = models.DateTimeField()
    avg = models.FloatField()
    max = models.FloatField()

    class Meta:
        unique_together = [("key", "hour")]


class Alert(BaseModel):
    LEVELS = [("info", "Info"), ("warning", "Warning"), ("critical", "Critical")]
    level = models.CharField(max_length=8, choices=LEVELS, default="warning")
    source = models.CharField(max_length=40)
    title = models.CharField(max_length=160)
    message = models.TextField(blank=True)
    acknowledged = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.title


class AlertChannel(BaseModel):
    KINDS = [("email", "Email"), ("telegram", "Telegram"), ("webhook", "Webhook (JSON POST)"),
             ("sms", "SMS gateway URL")]
    kind = models.CharField(max_length=10, choices=KINDS)
    target = models.CharField(max_length=300, help_text="Email address, Telegram chat id, or URL")
    token = models.CharField(max_length=200, blank=True, help_text="Telegram bot token / API key")
    min_level = models.CharField(max_length=8, choices=Alert.LEVELS, default="warning")
    SCOPES = [("all", "Everything"), ("system", "System & network only"), ("security", "Security team only")]
    scope = models.CharField(max_length=8, choices=SCOPES, default="all",
                             help_text="Security incidents and AI security reports go to 'Everything' and 'Security team'")
    enabled = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.get_kind_display()} → {self.target}"


class WanEvent(BaseModel):
    wan = models.CharField(max_length=20)
    state = models.CharField(max_length=6)
    loss = models.FloatField(null=True)
    rtt = models.FloatField(null=True)
    at = models.DateTimeField()

    class Meta:
        ordering = ["-at"]
