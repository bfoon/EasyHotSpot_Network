"""Easy's workbench: which program used the box and when, boards people keep, and analyses."""
from django.conf import settings
from django.db import models

from apps.core.models import BaseModel


class LoadMoment(models.Model):
    """Every 30 seconds: how busy the box was and with what. Kept 48 hours; the busy ones 90 days (load.py)."""
    ts = models.DateTimeField(db_index=True)
    cpu = models.FloatField(default=0)
    mem = models.FloatField(default=0)
    busy = models.BooleanField(default=False, db_index=True)
    top = models.JSONField(default=list)                         # [[key, % of the processor, MB of memory], …]


class LoadHour(models.Model):
    """The same, one hour in one row. Kept 400 days."""
    hour = models.DateTimeField(unique=True)
    cpu = models.FloatField(default=0)
    top = models.JSONField(default=list)


class Board(BaseModel):
    """A question and the views it opened, kept under a name."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="boards")
    title = models.CharField(max_length=80)
    shared = models.BooleanField(default=False, help_text="Other administrators see it too")
    minutes = models.PositiveIntegerField(default=1440)
    panels = models.JSONField(default=list)                      # [{"view", "of", …}] as words.clean() lets through

    class Meta:
        ordering = ["title"]


class Analysis(BaseModel):
    """One deep look at the box, a router, a device or a line (deep.py)."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    kind = models.CharField(max_length=10)
    ref = models.CharField(max_length=40, blank=True)
    title = models.CharField(max_length=120)
    state = models.CharField(max_length=6, default="run", choices=[("run", "Running"), ("done", "Done"), ("failed", "Failed")])
    score = models.PositiveSmallIntegerField(null=True)
    steps = models.JSONField(default=list)                       # [[what was looked at, "ok" | "warn" | "bad" | "skip"], …]
    data = models.JSONField(default=dict)

    class Meta:
        ordering = ["-created"]
