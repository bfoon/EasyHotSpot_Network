from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel


class ManualState(SingletonModel):
    """The manual as this box last saw it: one hash per tip, to tell what an update changed."""
    fingerprint = models.CharField(max_length=64, blank=True)
    sections = models.JSONField(default=dict, blank=True, help_text="tip id → {h: hash, t: title, c: chapter}")


class ManualChange(BaseModel):
    """Tips an update added, changed or removed — shown as New / Updated and in What's new."""
    at = models.DateTimeField(default=timezone.now, db_index=True)
    version = models.CharField(max_length=20, blank=True)
    sha = models.CharField(max_length=40, blank=True, help_text="The commit the box ran when it noticed")
    added = models.JSONField(default=list, blank=True)
    changed = models.JSONField(default=list, blank=True)
    removed = models.JSONField(default=list, blank=True, help_text="Titles of tips that are gone")

    class Meta:
        ordering = ["-at"]

    def __str__(self):
        return f"{self.at:%Y-%m-%d} +{len(self.added)} ~{len(self.changed)} -{len(self.removed)}"
