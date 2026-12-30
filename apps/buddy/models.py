"""Easy: the box's furry friend. How he is set up for the box, how each person likes him, and their newspapers."""
from django.conf import settings
from django.db import models

from apps.core.models import BaseModel, SingletonModel

ENGINES = [("box", "The box's own AI only"), ("outside", "The AI service from AI settings"), ("none", "No AI")]
ROLES = ("superadmin", "admin", "operator", "viewer", "files", "cctv", "dev", "reseller")


def staff():
    return ["superadmin", "admin", "operator", "viewer"]


class BuddySettings(SingletonModel):
    enabled = models.BooleanField(default=False)
    name = models.CharField(max_length=20, default="Easy")
    roles = models.JSONField(default=staff, blank=True)
    engine = models.CharField(max_length=8, choices=ENGINES, default="box")
    model = models.CharField(max_length=100, blank=True, help_text="Another model of the same AI service, for example a small, fast one")
    news = models.BooleanField(default=True)
    country = models.CharField(max_length=2, default="GM")
    language = models.CharField(max_length=5, default="en")
    feeds = models.TextField(blank=True, help_text="RSS or Atom addresses, one on each line")
    pictures = models.BooleanField(default=True)


class BuddyPerson(BaseModel):
    """How one person likes him."""
    VOICES = [("off", "Quiet"), ("chirp", "Soft chirps"), ("voice", "A real voice")]
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="buddy")
    hidden = models.BooleanField(default=False)
    movable = models.BooleanField(default=True)
    size = models.CharField(max_length=1, default="m", choices=[("s", "Small"), ("m", "Medium"), ("l", "Large")])
    fur = models.CharField(max_length=10, default="mint")
    shape = models.CharField(max_length=10, default="fluffy")
    wear = models.CharField(max_length=10, default="none")
    voice = models.CharField(max_length=6, choices=VOICES, default="off")
    inform = models.BooleanField(default=True)
    spikes = models.BooleanField(default=True, help_text="Says which program makes the processor busy")
    topics = models.JSONField(default=list, blank=True)
    paper_time = models.TimeField(null=True, blank=True)
    paper_day = models.DateField(null=True, blank=True)


class Paper(BaseModel):
    """One edition of somebody's newspaper."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="papers")
    title = models.CharField(max_length=80, default="The Easy Times")
    topics = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=8, default="printing", choices=[("printing", "Printing"), ("ready", "Ready"), ("failed", "Failed")])
    lead = models.TextField(blank=True)
    pages = models.JSONField(default=list, blank=True)          # [{"topic", "stories": [{title, source, link, when, say, pic}]}]
    box = models.JSONField(default=list, blank=True)            # the box's own news: [{title, say}]
    note = models.CharField(max_length=300, blank=True)
    seen = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created"]
