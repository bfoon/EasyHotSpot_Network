"""Easy's agents: a job somebody gave (Order), the helpers who do it (Helper), and what they say to each other (Note)."""
from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel


class AgentSettings(SingletonModel):
    day_tokens = models.PositiveIntegerField(default=200_000)    # all agents together, a day
    day = models.DateField(null=True, blank=True)
    used = models.PositiveIntegerField(default=0)
    looks = models.PositiveIntegerField(default=0)               # today, without AI
    wakes = models.PositiveIntegerField(default=0)               # today, with AI

    def today(self):
        return (self.used, self.looks, self.wakes) if self.day == timezone.localdate() else (0, 0, 0)

    @classmethod
    def count(cls, used=0, looks=0, wakes=0):
        me, d = cls.get(), timezone.localdate()
        cls.objects.filter(pk=me.pk).exclude(day=d).update(day=d, used=0, looks=0, wakes=0)
        cls.objects.filter(pk=me.pk).update(used=models.F("used") + used, looks=models.F("looks") + looks, wakes=models.F("wakes") + wakes)


class Order(BaseModel):
    STATUS = [("plan", "Being planned"), ("ready", "Ready to start"), ("run", "At work"), ("done", "Done"), ("failed", "Failed"), ("stopped", "Stopped")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="orders")
    wish = models.TextField()
    title = models.CharField(max_length=100, blank=True)
    say = models.CharField(max_length=500, blank=True)           # the plan in a sentence
    status = models.CharField(max_length=8, choices=STATUS, default="plan", db_index=True)
    act = models.BooleanField(default=False)                     # may do things (inside the AI action policy), not only look
    mail = models.BooleanField(default=False)                    # tell it by e-mail to the person, too
    who = models.CharField(max_length=40, blank=True)            # a model of the AI team that goes first
    limit = models.PositiveIntegerField(default=300_000)         # tokens for the whole job, or a day of watching
    dealt = models.BooleanField(default=False)                   # the work was shared out (apps/ai/huddle.py)
    tokens = models.PositiveIntegerField(default=0)
    branches = models.JSONField(default=dict, blank=True)        # {project: the branch its builders share}
    links = models.JSONField(default=list, blank=True)           # what came out: [[label, address]]
    hosts = models.JSONField(default=list, blank=True)           # web addresses the person named: agents read no others
    result = models.TextField(blank=True)
    level = models.CharField(max_length=10, default="ok")        # ok attention critical
    error = models.CharField(max_length=300, blank=True)
    ended = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]


class Helper(BaseModel):
    JOBS = [("work", "Finds out and writes"), ("watch", "Keeps watch"), ("build", "Builds software")]
    STATUS = [("wait", "Waits for the others"), ("queue", "Is next"), ("run", "Works"), ("watch", "Watches"), ("nap", "Comes back later"), ("ask", "Has a question"),
              ("build", "Builds"), ("done", "Done"), ("failed", "Failed"), ("stopped", "Stopped"), ("pause", "Paused")]
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="helpers")
    n = models.PositiveSmallIntegerField(default=1)
    name = models.CharField(max_length=40)
    who = models.CharField(max_length=40, blank=True)            # the member of the AI team that thinks for it
    size = models.CharField(max_length=6, blank=True)            # quick normal big
    limit = models.PositiveIntegerField(default=0)               # tokens it may use; 0: the limit of the job
    boss = models.PositiveSmallIntegerField(default=0)           # the helper that called it: a small agent
    job = models.CharField(max_length=6, choices=JOBS, default="work")
    task = models.TextField()
    after = models.JSONField(default=list, blank=True)           # numbers of the helpers it waits for
    kits = models.JSONField(default=list, blank=True)            # what it may look at (hands.KITS)
    project = models.CharField(max_length=60, blank=True)
    eyes = models.JSONField(default=dict, blank=True)            # what it watches (eyes.py)
    think = models.BooleanField(default=True)                    # wake the AI when something happens; else only tell
    look = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=8, choices=STATUS, default="wait", db_index=True)
    state = models.JSONField(default=dict, blank=True)           # what the eyes remember; what woke it
    memory = models.CharField(max_length=1500, blank=True)
    msgs = models.JSONField(default=list, blank=True)
    steps = models.JSONField(default=list, blank=True)
    doing = models.CharField(max_length=160, blank=True)
    question = models.CharField(max_length=500, blank=True)
    result = models.TextField(blank=True)
    turn = models.CharField(max_length=40, blank=True)           # its turn in EasyCode
    rounds = models.PositiveSmallIntegerField(default=0)
    looks = models.PositiveIntegerField(default=0)
    wakes = models.PositiveIntegerField(default=0)
    tokens = models.PositiveIntegerField(default=0)
    next_at = models.DateTimeField(null=True, blank=True, db_index=True)
    served = models.DateTimeField(null=True, blank=True)         # its last step (the others come first, then)

    class Meta:
        ordering = ["n"]
        unique_together = [("order", "n")]


class Note(models.Model):
    """The crew's board: what one finds, the others read."""
    id = models.BigAutoField(primary_key=True)
    created = models.DateTimeField(auto_now_add=True)
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="notes")
    n = models.PositiveSmallIntegerField(default=0)              # 0: the person or Easy
    to = models.PositiveSmallIntegerField(default=0)             # said to this one, for all to read
    name = models.CharField(max_length=40)
    kind = models.CharField(max_length=8, default="say")         # say woke found done ask you calm
    level = models.CharField(max_length=10, default="ok")
    text = models.TextField()

    class Meta:
        ordering = ["id"]
