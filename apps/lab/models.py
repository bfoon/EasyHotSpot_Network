"""EasyHotSpot Lab: crowd & attack simulations run against this hotspot, and their reports."""
from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel

LAB_OUI = "02:1a:b0"          # MAC prefix of every simulated device (locally administered)
LAB_USERNAME = "ehs-lab"      # the API user the lab engine signs in as


class LabSettings(SingletonModel):
    enabled = models.BooleanField(default=False, help_text="Allow simulations against this hotspot")
    quiet_drills = models.BooleanField(default=True, verbose_name="Keep drills out of the security team's inbox",
                                       help_text="While a lab run is active, alerts caused by lab devices are "
                                                 "labelled 'Lab drill' and not e-mailed / sent")
    auto_cleanup = models.BooleanField(default=True, help_text="Remove lab vouchers, sessions, payments and alerts "
                                                               "automatically when a built-in run finishes")
    max_devices = models.PositiveIntegerField(default=2000, help_text="Largest crowd the built-in lab may start")

    class Meta:
        verbose_name = "Lab settings"


class LabRun(BaseModel):
    STATUS = [("running", "Running"), ("done", "Finished"), ("stopped", "Stopped"), ("failed", "Failed")]
    MODES = [("builtin", "Built-in (on this box)"), ("external", "External machine")]
    scenario = models.CharField(max_length=80)
    key = models.CharField(max_length=40, blank=True)
    mode = models.CharField(max_length=10, choices=MODES, default="builtin")
    devices = models.PositiveIntegerField(default=0)
    mix = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=10, choices=STATUS, default="running", db_index=True)
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    grade = models.CharField(max_length=2, blank=True)
    score = models.PositiveSmallIntegerField(null=True, blank=True)
    summary = models.JSONField(default=dict, blank=True)
    report = models.TextField(blank=True)
    engine_version = models.CharField(max_length=20, blank=True)
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    cleaned_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"{self.scenario} ({self.started_at:%d %b %H:%M})"

    @property
    def duration(self):
        end = self.finished_at or timezone.now()
        return int((end - self.started_at).total_seconds())

    def kpi(self, key, field="p50"):
        v = ((self.summary or {}).get("kpis") or {}).get(key) or {}
        return v.get(field) if isinstance(v, dict) else v
