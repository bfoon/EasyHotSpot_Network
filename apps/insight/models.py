"""Every morning: what the world outside means for somebody's business. Their setup, their land, prices, and the editions."""
from django.conf import settings
from django.db import models

from apps.core.models import BaseModel, SingletonModel


class InsightSettings(SingletonModel):
    youtube_enc = models.TextField(blank=True, editable=False)                 # a free key of the owner's own, encrypted
    mastodon = models.CharField(max_length=120, default="mastodon.social")

    def set_youtube(self, key):
        from apps.devices.models import encrypt
        self.youtube_enc = encrypt(key.strip()) if key else ""

    def youtube(self):
        from apps.devices.models import decrypt
        return decrypt(self.youtube_enc) if self.youtube_enc else ""


class Profile(BaseModel):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="insight")
    on = models.BooleanField(default=False)
    time = models.TimeField(default="06:30")
    day = models.DateField(null=True, blank=True)                              # the last morning that was made
    about = models.CharField(max_length=600, blank=True)                       # the business, in their own words
    words = models.JSONField(default=list, blank=True)                         # what they sell or care for
    country = models.CharField(max_length=2, default="GM")
    place = models.CharField(max_length=80, blank=True)
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    farm = models.BooleanField(default=False)
    shop = models.BooleanField(default=True)                                   # look at the box's own shop, where they may
    rain_from = models.PositiveSmallIntegerField(default=6)
    rain_to = models.PositiveSmallIntegerField(default=10)
    mail = models.BooleanField(default=False)
    nets = models.JSONField(default=dict, blank=True)                          # {"trends": True, …}; missing means yes


class Plot(BaseModel):
    WATER = [("rain", "Rain only"), ("well", "Well, pump or canal"), ("swamp", "Lowland that floods")]
    SOIL = [("sand", "Sandy"), ("loam", "In between"), ("clay", "Heavy clay")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="plots")
    name = models.CharField(max_length=60)
    shape = models.JSONField(default=list, blank=True)                         # [[lat, lon], …]
    lat = models.FloatField()
    lon = models.FloatField()
    ha = models.FloatField(default=0)
    water = models.CharField(max_length=6, choices=WATER, default="rain")
    soil = models.CharField(max_length=6, choices=SOIL, default="loam")

    class Meta:
        ordering = ["created"]


class Planting(BaseModel):
    plot = models.ForeignKey(Plot, on_delete=models.CASCADE, related_name="plantings")
    crop = models.CharField(max_length=20)
    sown = models.DateField()
    ended = models.DateField(null=True, blank=True)
    kg = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ["-sown"]


class Price(BaseModel):
    """What somebody got or saw at the market: better than any list from far away."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    crop = models.CharField(max_length=20)
    kg = models.DecimalField(max_digits=12, decimal_places=2)
    day = models.DateField()
    place = models.CharField(max_length=80, blank=True)

    class Meta:
        ordering = ["-day", "-created"]


class Market(models.Model):
    """The market prices of a country, as the World Food Programme collects them, made small."""
    country = models.CharField(max_length=2, primary_key=True)
    at = models.DateTimeField()
    data = models.JSONField(default=dict)                                      # {crop: {"cur", "m": {"2026-05": price of a kilo}}}
    note = models.CharField(max_length=200, blank=True)


class Pulse(models.Model):
    """How much a word was talked about on a day: tomorrow's edition compares."""
    word = models.CharField(max_length=60)
    net = models.CharField(max_length=12)
    day = models.DateField()
    n = models.FloatField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["word", "net", "day"], name="insight_pulse_once")]


class Issue(BaseModel):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="insights")
    status = models.CharField(max_length=8, default="making", choices=[("making", "Is being made"), ("ready", "Ready"), ("failed", "Failed")])
    data = models.JSONField(default=dict, blank=True)
    note = models.CharField(max_length=300, blank=True)
    mail_note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-created"]
