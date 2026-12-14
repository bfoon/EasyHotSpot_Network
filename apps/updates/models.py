"""Automatic updates from the official EasyHotSpot source (engine/update_source.py)."""
import datetime

from django.conf import settings
from django.db import models

from apps.core.models import BaseModel, SingletonModel


class UpdateSettings(SingletonModel):
    MODES = [("auto", "Download, then install and restart at the maintenance time (recommended)"),
             ("download", "Download, then wait for me to install"),
             ("notify", "Only tell me when there is an update"),
             ("off", "Off")]
    RESTART = [("services", "Restart EasyHotSpot's services (about 30 s, customers stay online)"),
               ("reboot", "Reboot the whole box")]
    mode = models.CharField(max_length=10, choices=MODES, default="auto")
    # Not settings any more: updates come from engine/update_source.py only (a developer's box: EHS_UPDATE_* in
    # /etc/easyhotspot/ehs.env). The columns stay so an older version still finds them after a rollback.
    repo = models.CharField(max_length=120, default="bfoon/EasyHotSpot_Network", editable=False,
                            help_text="Not used — see engine/update_source.py")
    branch = models.CharField(max_length=80, default="master", editable=False,
                              help_text="Not used — see engine/update_source.py")
    token = models.CharField(max_length=200, blank=True, editable=False, help_text="Not used — see engine/update_source.py")
    window = models.TimeField(default=datetime.time(4, 0), verbose_name="Maintenance time",
                              help_text="Installs and restarts happen at this time (box's local time)")
    restart = models.CharField(max_length=10, choices=RESTART, default="services")
    check_hours = models.PositiveSmallIntegerField(default=6, verbose_name="Check every (hours)")
    hold_until = models.DateTimeField(null=True, blank=True, help_text="Pause automatic installs until then")
    last_check = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)

    class Meta:
        verbose_name = "Update settings"


class Release(BaseModel):
    STATUS = [("available", "Available"), ("staging", "Downloading"), ("staged", "Downloaded — ready"),
              ("installing", "Installing"), ("installed", "Installed"), ("failed", "Failed"),
              ("rolled_back", "Rolled back"), ("skipped", "Skipped"), ("superseded", "Superseded")]
    URGENCY = [("normal", "Normal"), ("immediate", "Restart needed now"), ("security", "Security fix")]
    sha = models.CharField(max_length=40, unique=True)
    repo = models.CharField(max_length=120)
    branch = models.CharField(max_length=80, blank=True)
    title = models.CharField(max_length=200)
    message = models.TextField(blank=True)
    author = models.CharField(max_length=120, blank=True)
    committed_at = models.DateTimeField(null=True, blank=True)
    urgency = models.CharField(max_length=10, choices=URGENCY, default="normal")
    kind = models.CharField(max_length=10, blank=True,
                            help_text="TapTap's word: hotfix, security, update, patch or other (empty: not approved by TapTap)")
    restart = models.CharField(max_length=10, blank=True, help_text="services | reboot (from the release)")
    notes = models.TextField(blank=True)
    commits = models.JSONField(default=list, blank=True)
    files = models.JSONField(default=list, blank=True)
    changes = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=12, choices=STATUS, default="available", db_index=True)
    scheduled_for = models.DateTimeField(null=True, blank=True)
    staged_at = models.DateTimeField(null=True, blank=True)
    installed_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return f"{self.sha[:8]} {self.title}"

    @property
    def short(self):
        return self.sha[:8]

    @property
    def urgent(self):
        return self.urgency in ("immediate", "security")

    @property
    def migrations(self):
        return [f for f in self.files if "/migrations/" in f and f.endswith(".py") and not f.endswith("__init__.py")]


class UpdateRun(BaseModel):
    release = models.ForeignKey(Release, null=True, blank=True, on_delete=models.SET_NULL, related_name="runs")
    action = models.CharField(max_length=10)
    trigger = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=12, default="running")
    from_sha = models.CharField(max_length=40, blank=True)
    to_sha = models.CharField(max_length=40, blank=True)
    started = models.DateTimeField(null=True, blank=True)
    finished = models.DateTimeField(null=True, blank=True)
    phases = models.JSONField(default=list, blank=True)
    error = models.TextField(blank=True)
    log_path = models.CharField(max_length=300, unique=True)
    log = models.TextField(blank=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-created"]
