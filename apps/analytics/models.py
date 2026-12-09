from django.db import models

from apps.core.models import SingletonModel


class AnalyticsSettings(SingletonModel):
    box_flows = models.BooleanField(default=True, verbose_name="Measure this box's own traffic",
                                    help_text="Customers and devices going through this box (from its connection tracking)")
    routers = models.BooleanField(default=True, verbose_name="Include MikroTik routers",
                                  help_text="Routers that send Traffic Flow to this box (MikroTik › Traffic)")
    privacy = models.BooleanField(default=False, verbose_name="Hide who is who",
                                  help_text="Show devices as Device 1, 2… and hide their addresses on the analytics pages")
    home_lat = models.FloatField(null=True, blank=True, verbose_name="Latitude of this site",
                                 help_text="Where lines on the maps start and end. Blank = from the box's time zone")
    home_lon = models.FloatField(null=True, blank=True, verbose_name="Longitude of this site")
    keep_days = models.PositiveSmallIntegerField(default=90, verbose_name="Keep hourly history (days)")

    class Meta:
        verbose_name = "Analytics settings"


class TrafficStat(models.Model):
    """Traffic summed per minute (recent) or per hour (history) — one row per thing counted.

    source  "box" (this box's own traffic) or "mt:<router id>" (a MikroTik's Traffic Flow)
    kind    total · device · remote · service · country · proto · dev_svc · svc_cc (who uses what, where it goes)
            in_total · in_country · in_addr · in_port (connections from the internet to the box: knocks, attacks)
    down/up are from the device's point of view; routers' flows only know the sum (bytes)."""
    source = models.CharField(max_length=40)
    period = models.CharField(max_length=1, choices=[("m", "Minute"), ("h", "Hour")])
    at = models.DateTimeField()
    kind = models.CharField(max_length=10)
    key = models.CharField(max_length=96)
    bytes = models.BigIntegerField(default=0)
    down = models.BigIntegerField(default=0)
    up = models.BigIntegerField(default=0)
    packets = models.BigIntegerField(default=0)
    flows = models.PositiveIntegerField(default=0)

    class Meta:
        indexes = [models.Index(fields=["period", "kind", "at"]), models.Index(fields=["source", "period", "kind", "at"])]

    def __str__(self):
        return f"{self.source} {self.period} {self.at:%Y-%m-%d %H:%M} {self.kind} {self.key} {self.bytes}"
