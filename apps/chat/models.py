"""EHS Chat, the phone app (phone/ and static/pocket/chat.js). Conversations and messages are the file server's own (apps/files), so the
chat in the browser and in EHS Business Apps shows the same ones. Here is only what the app adds to them."""
import json

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel

U = settings.AUTH_USER_MODEL


def _open(text):
    from apps.devices.models import decrypt
    return decrypt(text) if text else ""


def _close(text):
    from apps.devices.models import encrypt
    return encrypt(text) if text else ""


class Sealed(models.Model):
    """Something kept encrypted in the database, like the text of a message."""
    data_enc = models.TextField(blank=True)

    class Meta:
        abstract = True

    @property
    def data(self):
        try:
            return json.loads(_open(self.data_enc) or "{}")
        except ValueError:
            return {}

    @data.setter
    def data(self, v):
        self.data_enc = _close(json.dumps(v, ensure_ascii=False)) if v else ""


class Me(BaseModel):
    """How a person shows themselves, and what they let others see."""
    user = models.OneToOneField(U, on_delete=models.CASCADE, related_name="chat_me")
    about = models.CharField(max_length=140, blank=True)
    doing = models.CharField(max_length=60, blank=True, help_text="Driving, in a meeting, at the market")
    sign = models.CharField(max_length=16, blank=True, help_text="One emoji beside it")
    until = models.DateTimeField(null=True, blank=True)
    photo = models.ForeignKey("files.File", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    receipts = models.BooleanField(default=True)
    shown = models.BooleanField(default=True, help_text="Others see when this person is here")
    seen = models.DateTimeField(null=True, blank=True)
    got = models.DateTimeField(null=True, blank=True, help_text="When a phone of this person last fetched messages")
    only = models.JSONField(default=list, blank=True, help_text="Moments: only these people; empty: everybody")
    never = models.JSONField(default=list, blank=True, help_text="Moments: never these people")


class Room(BaseModel):
    """What belongs to a whole conversation."""
    chat = models.OneToOneField("files.Conversation", on_delete=models.CASCADE, related_name="room")
    about = models.CharField(max_length=300, blank=True)
    sign = models.CharField(max_length=16, blank=True)
    vanish = models.PositiveIntegerField(default=0, help_text="Seconds until a new message goes; 0: it stays")
    quiet = models.BooleanField(default=False, help_text="Only admins of the group write")
    seal = models.CharField(max_length=200, blank=True, help_text="Salt and a check of the secret word. The word itself never comes here")


class Seat(models.Model):
    """One person's own choices for one conversation."""
    chat = models.ForeignKey("files.Conversation", on_delete=models.CASCADE, related_name="seats")
    user = models.ForeignKey(U, on_delete=models.CASCADE, related_name="+")
    aside = models.BooleanField(default=False, help_text="In the archive")
    still = models.DateTimeField(null=True, blank=True, help_text="Muted until then")
    wall = models.CharField(max_length=20, blank=True)
    cleared = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["chat", "user"], name="chat_seat_once")]


class More(Sealed):
    """What makes a message more than text: a voice, a drawing, a card, a place, a sticker, a sealed text, something to see once."""
    message = models.OneToOneField("files.Message", on_delete=models.CASCADE, related_name="more")
    kind = models.CharField(max_length=8, blank=True)
    silent = models.BooleanField(default=False)
    forwarded = models.BooleanField(default=False)
    once_enc = models.TextField(blank=True)
    opened = models.JSONField(default=list, blank=True, help_text="Who saw it, or heard it")
    ends = models.DateTimeField(null=True, blank=True, db_index=True)
    told = models.BooleanField(default=False, help_text="An event: its reminder went out")


class Mark(models.Model):
    """One person's tick on a card: a vote, a task done, a contribution paid."""
    message = models.ForeignKey("files.Message", on_delete=models.CASCADE, related_name="marks")
    user = models.ForeignKey(U, on_delete=models.CASCADE, related_name="+")
    key = models.CharField(max_length=40)
    val = models.CharField(max_length=20, default="1")
    by = models.ForeignKey(U, null=True, on_delete=models.SET_NULL, related_name="+")
    at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["message", "user", "key"], name="chat_mark_once")]


class Star(models.Model):
    message = models.ForeignKey("files.Message", on_delete=models.CASCADE, related_name="stars")
    user = models.ForeignKey(U, on_delete=models.CASCADE, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["message", "user"], name="chat_star_once")]


class Later(BaseModel, Sealed):
    """A message that waits for its time, or a message that comes back to remind."""
    user = models.ForeignKey(U, on_delete=models.CASCADE, related_name="+")
    chat = models.ForeignKey("files.Conversation", on_delete=models.CASCADE, related_name="+")
    message = models.ForeignKey("files.Message", null=True, blank=True, on_delete=models.CASCADE, related_name="+", help_text="Set: a reminder of this one")
    at = models.DateTimeField(db_index=True)
    done = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["at"]


class Moment(BaseModel, Sealed):
    """Something for a day: words on a colour, a picture, a film, a voice."""
    user = models.ForeignKey(U, on_delete=models.CASCADE, related_name="moments")
    kind = models.CharField(max_length=6, default="text")
    file = models.ForeignKey("files.File", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    ends = models.DateTimeField(db_index=True)
    only = models.JSONField(default=list, blank=True)
    never = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["created"]

    @property
    def alive(self):
        return self.ends > timezone.now()


class Glance(models.Model):
    moment = models.ForeignKey(Moment, on_delete=models.CASCADE, related_name="glances")
    user = models.ForeignKey(U, on_delete=models.CASCADE, related_name="+")
    sign = models.CharField(max_length=16, blank=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["moment", "user"], name="chat_glance_once")]


class Call(BaseModel):
    """A call, and the walkie-talkie of a chat. The voice itself is never kept."""
    chat = models.ForeignKey("files.Conversation", on_delete=models.CASCADE, related_name="calls")
    by = models.ForeignKey(U, null=True, on_delete=models.SET_NULL, related_name="+")
    kind = models.CharField(max_length=6, default="voice", help_text="voice, video, air")
    joined = models.JSONField(default=list, blank=True)
    declined = models.JSONField(default=list, blank=True)
    here = models.JSONField(default=list, blank=True, help_text="Who is in it now")
    began = models.DateTimeField(null=True, blank=True)
    ended = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]
