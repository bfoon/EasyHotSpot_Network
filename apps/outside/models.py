"""The box's own pages from anywhere, through TapTap: closed until an admin opens it, and then only for browsers that
hold a key of this box."""
import hashlib

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel


def digest(secret):
    return hashlib.sha256(str(secret).encode()).hexdigest()


class OutsideSettings(SingletonModel):
    WHO = [("admins", "Admins only"), ("everyone", "Everybody with an account here")]
    open = models.BooleanField(default=False)
    until = models.DateTimeField(null=True, blank=True)
    who = models.CharField(max_length=10, choices=WHO, default="admins")
    look_only = models.BooleanField(default=False)
    rooms_closed = models.BooleanField(default=True)
    knocking = models.BooleanField(default=True)
    key_days = models.PositiveIntegerField(default=30)
    url = models.CharField(max_length=200, blank=True)
    note = models.CharField(max_length=400, blank=True)
    opened_at = models.DateTimeField(null=True, blank=True)
    opened_by = models.CharField(max_length=80, blank=True)
    last_visit = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return "Open from anywhere"


class OutsideKey(BaseModel):
    """One browser that may come to the sign-in page from outside. The browser holds the secret; here is its digest."""
    name = models.CharField(max_length=60)
    hash = models.CharField(max_length=64, unique=True)
    how = models.CharField(max_length=10, default="link")          # link, knock, spare
    made_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    until = models.DateTimeField()
    browser = models.CharField(max_length=80, blank=True)
    last_at = models.DateTimeField(null=True, blank=True)
    last_ip = models.CharField(max_length=45, blank=True)
    last_user = models.CharField(max_length=80, blank=True)

    class Meta:
        ordering = ["-created"]

    @property
    def fresh(self):
        return bool(self.last_at and (timezone.now() - self.last_at).total_seconds() < 180)


class OutsideTicket(BaseModel):
    """What can become a key, once: a link shown on the box, a knock waiting for a yes, a spare key on paper."""
    kind = models.CharField(max_length=8)                           # link, knock, spare
    hash = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=60, blank=True)
    number = models.PositiveSmallIntegerField(default=0)            # a knock: shown to who knocks, picked by who opens
    state = models.CharField(max_length=8, default="waiting")       # waiting, yes, no, used
    ip = models.CharField(max_length=45, blank=True)
    browser = models.CharField(max_length=80, blank=True)
    made_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    until = models.DateTimeField()

    class Meta:
        ordering = ["-created"]


class OutsideVisit(models.Model):
    at = models.DateTimeField(auto_now_add=True, db_index=True)
    what = models.CharField(max_length=12)
    text = models.CharField(max_length=160, blank=True)
    ip = models.CharField(max_length=45, blank=True)
    good = models.BooleanField(default=True)

    class Meta:
        ordering = ["-at", "-pk"]
