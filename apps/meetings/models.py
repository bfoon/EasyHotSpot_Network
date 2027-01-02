"""Meeting Notes: a meeting writes its own minutes while people talk. What is said becomes text and the sound is thrown away at once;
there is no table, folder or field for it. Words and minutes are encrypted in the database, like messages in the chat."""
import secrets

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.chat.models import Sealed, _close, _open
from apps.core.models import BaseModel, SingletonModel

U = settings.AUTH_USER_MODEL


def new_code():
    """Short enough to say across a table. No letters that look alike."""
    return "".join(secrets.choice("ACDEFHJKLMNPQRTUVWXY34679") for _ in range(6))


class Words(models.Model):
    text_enc = models.TextField(blank=True)

    class Meta:
        abstract = True

    @property
    def text(self):
        return _open(self.text_enc)

    @text.setter
    def text(self, v):
        self.text_enc = _close(v)


class Meeting(BaseModel, Sealed):
    """data: agenda, place, about, and the minutes: summary, topics, decisions, questions, next (room.py)."""
    STATES = [("plan", "Planned"), ("live", "Going on"), ("pause", "Paused"), ("done", "Over")]
    KEEP = [("stay", "Keep what was said"), ("check", "Until the minutes are confirmed"), ("no", "Delete it when the minutes are ready")]
    owner = models.ForeignKey(U, on_delete=models.CASCADE, related_name="+")
    title = models.CharField(max_length=160)
    kind = models.CharField(max_length=12, default="team")
    state = models.CharField(max_length=6, choices=STATES, default="plan", db_index=True)
    starts = models.DateTimeField(null=True, blank=True)
    length = models.PositiveIntegerField(default=60, help_text="Minutes")
    began = models.DateTimeField(null=True, blank=True)
    ended = models.DateTimeField(null=True, blank=True)
    lang = models.CharField(max_length=8, blank=True, help_text="Spoken; empty: the box finds out")
    write = models.CharField(max_length=30, blank=True, help_text="Language of the minutes; empty: as spoken")
    style = models.CharField(max_length=8, default="full")
    keep = models.CharField(max_length=6, choices=KEEP, default="stay")
    hush = models.BooleanField(default=False, help_text="Off the record: nothing is written")
    code = models.CharField(max_length=8, unique=True, default=new_code)
    rev = models.PositiveIntegerField(default=1, help_text="Counts every change, so that screens ask only for what is new")
    mrev = models.PositiveIntegerField(default=1, help_text="The last change that was more than a new line")
    nos = models.PositiveIntegerField(default=0, help_text="Number of the last line")
    upto = models.PositiveIntegerField(default=0, help_text="Lines that are in the minutes already")
    before = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="after")
    file = models.ForeignKey("files.File", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    plan = models.ForeignKey("office.Plan", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.title


class Person(BaseModel, Words):
    """Somebody at the meeting; with or without an account on this box. text: what they want changed before they confirm."""
    ROLES = [("chair", "Chair"), ("notes", "Takes the notes"), ("member", "Member"), ("guest", "Only reads")]
    THERE = [("", "Not said"), ("yes", "Here"), ("late", "Came late"), ("away", "Excused"), ("no", "Absent")]
    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE, related_name="people")
    user = models.ForeignKey(U, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    name = models.CharField(max_length=80)
    role = models.CharField(max_length=6, choices=ROLES, default="member")
    there = models.CharField(max_length=4, choices=THERE, blank=True)
    confirmed = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created"]
        constraints = [models.UniqueConstraint(fields=["meeting", "user"], condition=Q(user__isnull=False), name="meet_person_once")]


class Line(Words):
    """One thing that was said, typed or marked."""
    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE, related_name="lines")
    no = models.PositiveIntegerField()
    rev = models.PositiveIntegerField()
    at = models.FloatField(default=0, help_text="Seconds since the meeting began")
    dur = models.FloatField(default=0)
    kind = models.CharField(max_length=5, default="heard", help_text="heard, typed, mark")
    mark = models.CharField(max_length=8, blank=True, help_text="decision, action, question, star")
    voice = models.PositiveSmallIntegerField(default=0, help_text="1, 2, 3…: voices the box tells apart in this meeting; 0: not known")
    person = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    by = models.ForeignKey(U, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    dev = models.CharField(max_length=24, blank=True)
    n = models.PositiveIntegerField(default=0, help_text="The number the phone or computer gave it: sent twice is one")
    loud = models.PositiveIntegerField(default=0)
    fixed = models.BooleanField(default=False, help_text="Somebody corrected it")
    gone = models.BooleanField(default=False)

    class Meta:
        ordering = ["no"]
        constraints = [models.UniqueConstraint(fields=["meeting", "no"], name="meet_line_no"),
                       models.UniqueConstraint(fields=["meeting", "dev", "n"], condition=~Q(dev=""), name="meet_line_once")]
        indexes = [models.Index(fields=["meeting", "rev"], name="meet_line_rev")]


class Promise(BaseModel, Words):
    """Who does what, until when. It stays open from meeting to meeting until it is done."""
    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE, related_name="promises")
    who = models.CharField(max_length=80, blank=True)
    user = models.ForeignKey(U, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    due = models.DateField(null=True, blank=True)
    done = models.DateTimeField(null=True, blank=True)
    src = models.JSONField(default=list, blank=True)
    hand = models.BooleanField(default=False, help_text="A person wrote or changed it: the AI leaves it alone")
    task = models.ForeignKey("office.Task", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["created"]


class Loan(BaseModel):
    """An agent of the AI team that works in a meeting, or did (crew.py). No words of the meeting."""
    meeting = models.ForeignKey(Meeting, null=True, blank=True, on_delete=models.CASCADE, related_name="loans")
    what = models.CharField(max_length=6, help_text="live, close, draft, ask, learn, paper")
    member = models.CharField(max_length=40, blank=True, db_index=True, help_text="ai.Member; empty: the box's own model")
    name = models.CharField(max_length=40)
    fur = models.CharField(max_length=8, default="mint")
    tokens = models.PositiveIntegerField(default=0)
    ended = models.DateTimeField(null=True, blank=True, db_index=True)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["created"]


class Lesson(BaseModel, Words):
    """What the box learned from a meeting (learn.py). It goes with its meeting, and only people who were there ever meet it."""
    meeting = models.ForeignKey(Meeting, on_delete=models.CASCADE, related_name="lessons")
    kind = models.CharField(max_length=8)
    src = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-created"]


class EarSettings(SingletonModel):
    """How the box turns speech into text."""
    MODES = [("off", "Not at all"), ("box", "The box itself"), ("outside", "A service on the internet")]
    mode = models.CharField(max_length=8, choices=MODES, default="off")
    model = models.CharField(max_length=20, blank=True)
    url = models.CharField(max_length=200, blank=True)
    name = models.CharField(max_length=100, blank=True, help_text="Model of the outside service")
    key_enc = models.TextField(blank=True, editable=False)
    voices = models.BooleanField(default=True, help_text="Tell voices apart")
    outside_ai = models.BooleanField(default=False, help_text="An AI outside of the box may read the words of meetings, also when it may not read documents")
    learn = models.BooleanField(default=True, help_text="Keep what will be useful in the next meetings")

    def set_key(self, v):
        self.key_enc = _close(v.strip()) if v else ""

    def get_key(self):
        return _open(self.key_enc)
