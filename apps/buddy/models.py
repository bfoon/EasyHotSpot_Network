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
    outside = models.BooleanField(default=False, help_text="Newspaper links open from anywhere, through TapTap")
    outside_url = models.CharField(max_length=200, blank=True, editable=False)
    outside_api = models.CharField(max_length=200, blank=True, editable=False)
    outside_note = models.CharField(max_length=300, blank=True, editable=False)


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
    paper = models.JSONField(default=dict, blank=True)          # its design, and what stands beside the news: notices.clean


class Paper(BaseModel):
    """One edition of somebody's newspaper."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="papers")
    title = models.CharField(max_length=80, default="The Easy Times")
    topics = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=8, default="printing", choices=[("printing", "Printing"), ("ready", "Ready"), ("failed", "Failed")])
    lead = models.TextField(blank=True)
    pages = models.JSONField(default=list, blank=True)          # [{"topic", "stories": [{title, source, link, when, say, pic}]}]
    box = models.JSONField(default=list, blank=True)            # the box's own news: [{title, say}]
    notices = models.JSONField(default=list, blank=True)        # the side column: [{"kind", "title", "items": […], "note"}]
    side = models.CharField(max_length=8, blank=True)           # "busy" while only the side column is fetched again
    country = models.CharField(max_length=2, blank=True)        # set when it is divided: home first, then the world
    token = models.CharField(max_length=64, blank=True, db_index=True)      # its public link: /news/<token>/ (public.py)
    link_until = models.DateTimeField(null=True, blank=True)
    mail = models.BooleanField(default=False)                   # goes out by email when it is ready
    mailed = models.DateTimeField(null=True, blank=True)
    mail_note = models.CharField(max_length=300, blank=True)
    note = models.CharField(max_length=300, blank=True)
    seen = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created"]
