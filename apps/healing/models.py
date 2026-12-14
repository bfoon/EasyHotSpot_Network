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
    SEQUENCES = [("box_first", "The box first, then the router"), ("router_first", "The router first, then the box")]
    sequence = models.CharField(max_length=12, choices=SEQUENCES, default="box_first",
                                help_text="When both need a restart and neither is more urgent")
    plan = models.JSONField(default=dict, blank=True, help_text="A restart of the box and routers in sequence, as it goes")
    router_log = models.JSONField(default=list, blank=True, help_text="What self-healing did with the routers")

    class Meta:
        verbose_name = "Self-healing settings"


class RouterHeal(models.Model):
    """Self-healing for one MikroTik router (apps/healing/routers.py): the owner's choices, and what it is doing."""
    MODES = [("auto", "Restart it by itself when it needs it"), ("ask", "Ask me before restarting it"),
             ("off", "Watch it only — never restart it")]
    router = models.OneToOneField("mikrotik.MikroTik", on_delete=models.CASCADE, related_name="heal")
    mode = models.CharField(max_length=5, choices=MODES, default="auto")
    gap_hours = models.PositiveSmallIntegerField(default=5, verbose_name="At most one automatic restart every",
                                                 help_text="Hours after the router's last start (power cuts count)")
    schedules = models.JSONField(default=list, blank=True, help_text='Planned restarts: [{"days": [0-6], "at": "HH:MM"}]')
    state = models.JSONField(default=dict, blank=True, help_text="need, pending, rebooting, last restart, permission …")
    updated = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Self-healing for a router"

    def __str__(self):
        return f"healing · {self.router}"
