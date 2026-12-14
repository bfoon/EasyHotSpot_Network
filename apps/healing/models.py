"""Self-healing: the owner's choices. The work itself is done by the root agent (agent/heal.py)."""
from django.db import models

from apps.core.models import SingletonModel


class HealSettings(SingletonModel):
    MODES = [("auto", "Fix it by itself"),
             ("ask", "Ask me before restarting the box"),
             ("services", "Only restart services — never the box"),
             ("off", "Off — do nothing by itself")]
    GAPS = [(3, "3 hours"), (5, "5 hours"), (8, "8 hours"), (12, "12 hours"), (24, "a day")]
    mode = models.CharField(max_length=10, choices=MODES, default="auto")
    gap_hours = models.PositiveSmallIntegerField(default=5, verbose_name="At most one automatic restart every",
                                                 help_text="Hours after the box's last start")
    countdown_minutes = models.PositiveSmallIntegerField(default=5, help_text="Warning before an automatic restart")
    quiet_customers = models.PositiveSmallIntegerField(
        default=3, help_text="A restart that can wait waits until at most this many customers are online")
    max_wait_hours = models.PositiveSmallIntegerField(default=6, help_text="…but never longer than this")
    schedules = models.JSONField(default=list, blank=True, help_text='Planned restarts: [{"days": [0-6], "at": "HH:MM"}]')
    tell_taptap = models.BooleanField(default=True, verbose_name="Tell TapTap support when the box can't fix it itself")
    quiet_profile = models.JSONField(default=dict, blank=True, help_text="Customers online by hour, learned")
    last_taptap_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Self-healing settings"
