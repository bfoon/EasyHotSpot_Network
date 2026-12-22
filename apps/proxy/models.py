"""Proxy & cache: settings, rules, and what was seen (per site, per customer, the last requests)."""
import datetime

from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel

from .catalog import CATEGORIES, DOWNLOADS, WHO


class ProxySettings(SingletonModel):
    LOGIN = [("none", "No sign-in (office network only)"), ("staff", "Staff sign in with their box account"),
             ("people", "Staff or hotspot members sign in")]

    # where the proxy works (network ids)
    web_networks = models.JSONField(default=list, blank=True,
                                    help_text="Web (port 80) goes through the proxy without any setting on the devices")
    tls_networks = models.JSONField(default=list, blank=True,
                                    help_text="Secure sites (port 443) are seen by name — never opened or decrypted")
    office_networks = models.JSONField(default=list, blank=True,
                                       help_text="Devices may set the box as their proxy (port 3128, or automatic)")
    steer_quic = models.BooleanField(default=True, verbose_name="Send QUIC (UDP 443) back to TCP",
                                     help_text="Browsers and apps then use TCP, so rules and speed limits by site "
                                               "apply to them too")
    login = models.CharField(max_length=8, choices=LOGIN, default="none", verbose_name="Office proxy sign-in")
    wpad = models.BooleanField(default=True, verbose_name="Devices find the office proxy by themselves (WPAD)")
    # cache
    cache_on = models.BooleanField(default=True, verbose_name="Keep copies of web pages and files")
    downloads_on = models.BooleanField(default=True, verbose_name="Update cache (Windows, Apple, Android, games…)")
    download_groups = models.JSONField(default=list, blank=True, help_text="Empty = all of them")
    cache_gb = models.PositiveIntegerField(default=20, verbose_name="Disk space for the cache (GB)")
    max_object_mb = models.PositiveIntegerField(default=200, verbose_name="Largest web file kept (MB)")
    download_days = models.PositiveIntegerField(default=90, verbose_name="Keep update files for (days)")
    metered = models.BooleanField(default=False, verbose_name="Tell phones the hotspot Wi-Fi is metered",
                                  help_text="Android phones and Windows laptops then wait with automatic app updates, "
                                            "system updates and backups — people can still update by hand")
    free_cache = models.BooleanField(default=False, verbose_name="Cached downloads are free for customers",
                                     help_text="What the box serves from its own disk is not taken from their data")
    cost_per_gb = models.DecimalField(max_digits=10, decimal_places=2, default=0,
                                      verbose_name="What 1 GB of internet costs you",
                                      help_text="For the savings figure (0 = do not show money)")
    currency = models.CharField(max_length=8, default="GMD")
    # privacy
    log_sites = models.BooleanField(default=True, verbose_name="Count traffic per site")
    log_people = models.BooleanField(default=True, verbose_name="Know which customer used which site")
    keep_days = models.PositiveIntegerField(default=14, verbose_name="Keep the figures for (days)")
    block_message = models.CharField(max_length=200, blank=True,
                                     default="This site is not available on this network.")
    updated_at = models.DateTimeField(default=timezone.now)

    PORT_EXPLICIT, PORT_WEB, PORT_TLS = 3128, 3129, 3130

    def __str__(self):
        return "Proxy settings"

    def groups(self):
        return [g for g in (self.download_groups or DOWNLOADS) if g in DOWNLOADS]


class Rule(BaseModel):
    ACTIONS = [("block", "Block"), ("limit", "Limit the speed"), ("allow", "Always allow at full speed"),
               ("nocache", "Never keep copies")]
    WHO = WHO
    name = models.CharField(max_length=80)
    enabled = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=100, help_text="Lower first: the first rule that matches decides")
    action = models.CharField(max_length=8, choices=ACTIONS, default="block")
    categories = models.JSONField(default=list, blank=True)
    sites = models.TextField(blank=True, help_text="One domain per line: example.com also covers www.example.com")
    who = models.CharField(max_length=10, choices=WHO, default="everyone")
    plans = models.JSONField(default=list, blank=True)
    networks = models.JSONField(default=list, blank=True)
    days = models.JSONField(default=list, blank=True, help_text="0 = Monday … 6 = Sunday; empty = every day")
    start = models.TimeField(null=True, blank=True)
    end = models.TimeField(null=True, blank=True)
    limit_kbps = models.PositiveIntegerField(default=0, verbose_name="Speed per device (kbit/s)")
    note = models.CharField(max_length=200, blank=True)
    hits = models.BigIntegerField(default=0)
    last_hit = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return self.name

    def site_list(self):
        out = []
        for line in (self.sites or "").replace(",", "\n").splitlines():
            d = line.strip().lower().removeprefix("http://").removeprefix("https://").split("/")[0].lstrip("*.")
            if d:
                out.append(d)
        return out

    def as_engine(self):
        return {"id": str(self.pk), "name": self.name, "action": self.action,
                "categories": [c for c in (self.categories or []) if c in CATEGORIES], "sites": self.site_list(),
                "who": self.who, "plans": [str(p) for p in self.plans or []],
                "networks": [str(n) for n in self.networks or []],
                "days": [int(d) for d in self.days or []],
                "start": self.start.strftime("%H:%M") if self.start else "",
                "end": self.end.strftime("%H:%M") if self.end else "",
                "kbps": int(self.limit_kbps or 0)}

    def what(self):
        """In words: "Video streaming, netflix.com"."""
        bits = [CATEGORIES[c][0] for c in self.categories or [] if c in CATEGORIES] + self.site_list()
        return ", ".join(bits) or "every site"

    def when(self):
        names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        d = sorted(int(x) for x in self.days or [])
        days = "" if not d or len(d) == 7 else ", ".join(names[i] for i in d)
        hours = f"{self.start:%H:%M}–{self.end:%H:%M}" if self.start and self.end else ""
        return " ".join(x for x in (days, hours) if x) or "all the time"


class SiteDay(models.Model):
    day = models.DateField(db_index=True)
    site = models.CharField(max_length=120)
    category = models.CharField(max_length=12, blank=True)
    requests = models.BigIntegerField(default=0)
    bytes = models.BigIntegerField(default=0)
    cached = models.BigIntegerField(default=0, help_text="Bytes served from the box's own disk")
    blocked = models.BigIntegerField(default=0)
    limited = models.BigIntegerField(default=0)

    class Meta:
        unique_together = [("day", "site")]


class PersonSiteDay(models.Model):
    day = models.DateField(db_index=True)
    person = models.CharField(max_length=80, db_index=True)
    site = models.CharField(max_length=120)
    bytes = models.BigIntegerField(default=0)
    requests = models.BigIntegerField(default=0)

    class Meta:
        unique_together = [("day", "person", "site")]


class Recent(models.Model):
    """The last requests (a short live log, trimmed by the service)."""
    at = models.DateTimeField(default=timezone.now, db_index=True)
    client = models.CharField(max_length=40)
    person = models.CharField(max_length=80, blank=True)
    site = models.CharField(max_length=160)
    path = models.CharField(max_length=200, blank=True)
    kind = models.CharField(max_length=8)        # web / tls / tunnel
    action = models.CharField(max_length=8)      # pass / hit / miss / block / limit / guard
    rule = models.CharField(max_length=80, blank=True)
    status = models.PositiveIntegerField(default=0)
    bytes = models.BigIntegerField(default=0)
    ms = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-at"]


class Credit(models.Model):
    """Bytes a hotspot device got from the cache and should not pay for (taken by the accounting tick)."""
    ip = models.GenericIPAddressField(protocol="IPv4", primary_key=True)
    bytes = models.BigIntegerField(default=0)


def prune(now=None):
    """Forget figures older than the settings say (and stale credits)."""
    now = now or timezone.now()
    keep = max(1, ProxySettings.get().keep_days)
    cut = (now - datetime.timedelta(days=keep)).date()
    a = SiteDay.objects.filter(day__lt=cut).delete()[0]
    b = PersonSiteDay.objects.filter(day__lt=cut).delete()[0]
    c = Recent.objects.filter(at__lt=now - datetime.timedelta(days=2)).delete()[0]
    return {"sites": a, "people": b, "recent": c}
