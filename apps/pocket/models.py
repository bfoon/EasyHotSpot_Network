"""EHS Photos and EHS Files, the phone apps (phone/ in this repository). The files themselves are files of the file server; here is
only what the photo app adds: what a picture looks like, albums, and each person's choices."""
from django.conf import settings
from django.db import models

from apps.core.models import BaseModel

U = settings.AUTH_USER_MODEL


class Look(BaseModel):
    """What the box found in one photo or video, without sending it anywhere (looks.py). The words come only when its owner switched
    them on."""
    file = models.OneToOneField("files.File", on_delete=models.CASCADE, related_name="look")
    sha = models.CharField(max_length=64, blank=True, help_text="Of the content that was looked at")
    dhash = models.CharField(max_length=16, blank=True, help_text="Pictures that look alike have hashes that differ in a few bits")
    sharp = models.FloatField(null=True, blank=True)
    light = models.FloatField(null=True, blank=True)
    color = models.CharField(max_length=10, blank=True)
    place = models.CharField(max_length=120, blank=True)
    words = models.TextField(blank=True)
    told = models.DateTimeField(null=True, blank=True, help_text="When the AI looked")
    small = models.CharField(max_length=64, blank=True, help_text="The content that is only a small copy; the original comes later")


class Mine(BaseModel):
    """One person's choices in the photo app."""
    user = models.OneToOneField(U, on_delete=models.CASCADE, related_name="pocket")
    words = models.BooleanField(default=False, help_text="The box's AI may look at the photos, for the search")
    pin = models.CharField(max_length=128, blank=True)
    tries = models.PositiveSmallIntegerField(default=0)
    wait = models.DateTimeField(null=True, blank=True)


class Aside(models.Model):
    """A photo its owner took out of sight."""
    user = models.ForeignKey(U, on_delete=models.CASCADE, related_name="+")
    file = models.ForeignKey("files.File", on_delete=models.CASCADE, related_name="aside")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "file"], name="pocket_aside_once")]


class Album(BaseModel):
    title = models.CharField(max_length=80)
    owner = models.ForeignKey(U, on_delete=models.CASCADE, related_name="albums")
    folder = models.ForeignKey("files.Folder", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", help_text="Where guests and other people's photos go")
    cover = models.ForeignKey("files.File", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    people = models.ManyToManyField(U, blank=True, related_name="albums_shared")
    link = models.ForeignKey("files.ShareLink", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-updated"]


class AlbumItem(models.Model):
    album = models.ForeignKey(Album, on_delete=models.CASCADE, related_name="items")
    file = models.ForeignKey("files.File", on_delete=models.CASCADE, related_name="in_albums")
    by = models.ForeignKey(U, null=True, on_delete=models.SET_NULL, related_name="+")
    gave = models.JSONField(default=list, blank=True, help_text="Who can see the file only because of this album")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]
        constraints = [models.UniqueConstraint(fields=["album", "file"], name="pocket_album_once")]


class Warned(BaseModel):
    """A dangerous internet name that somebody of this box ran into. All EasyProtect phones of the box stop it once an admin agreed."""
    name = models.CharField(max_length=253, unique=True)
    by = models.ForeignKey(U, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    why = models.CharField(max_length=200, blank=True)
    ok = models.BooleanField(default=False, help_text="An admin agreed")

    class Meta:
        ordering = ["-created"]
