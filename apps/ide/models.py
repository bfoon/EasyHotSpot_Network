"""EasyCode, the IDE in the box: how it is set, each person's desk per project, the AI's work, and every version of every file."""
from django.db import models

from apps.core.models import BaseModel, SingletonModel

ENGINES = [("outside", "The AI service from AI settings"), ("box", "The box's own AI only"), ("none", "No AI")]


class IdeSettings(SingletonModel):
    engine = models.CharField(max_length=8, choices=ENGINES, default="outside")
    model = models.CharField(max_length=100, blank=True)         # another model of the same service, for building
    typing = models.CharField(max_length=8, choices=ENGINES, default="box")
    typing_model = models.CharField(max_length=100, blank=True)  # a small, quick one for suggestions while typing
    steps = models.PositiveSmallIntegerField(default=30)


class Desk(BaseModel):
    """A person's place in a project; the files are in the workspace (container) or, without one, on the box."""
    ws = models.OneToOneField("forge.Workspace", on_delete=models.CASCADE, related_name="desk")
    light = models.BooleanField(default=False)                  # without a container, although there could be one
    branch = models.CharField(max_length=100, blank=True)       # light: the branch, and the commit its files came from
    base = models.CharField(max_length=40, blank=True)
    ui = models.JSONField(default=dict, blank=True)             # open files, sizes, the last mode
    free = models.BooleanField(default=False)                   # the AI may run commands without asking
    seen = models.DateTimeField(auto_now=True)
    learn = models.BooleanField(default=True)                   # Easy writes down what is worth knowing (craft.py)
    learned = models.DateTimeField(null=True, blank=True)
    points = models.PositiveSmallIntegerField(default=0)        # work done since then


class Stream(BaseModel):
    """The live stream of a desk: whole code is committed and sent by itself after some quiet seconds (flow.py)."""
    desk = models.OneToOneField(Desk, on_delete=models.CASCADE, related_name="stream")
    on = models.BooleanField(default=False)
    wait = models.PositiveSmallIntegerField(default=8)          # quiet seconds
    due = models.DateTimeField(null=True, blank=True)
    state = models.CharField(max_length=8, default="idle")      # idle wait check test send sent held
    why = models.CharField(max_length=400, blank=True)
    kind = models.CharField(max_length=8, blank=True)           # what holds it: broken secret test clash branch easy sleep many look off
    marks = models.JSONField(default=list, blank=True)          # [{"path", "line", "msg"}]
    left = models.JSONField(default=list, blank=True)           # what stays here: [{"path", "why"}]
    force = models.BooleanField(default=False)                  # "send it all the same", once
    words = models.BooleanField(default=False)                  # the AI writes the messages
    gate = models.CharField(max_length=300, blank=True)         # a command that must pass first
    rows = models.JSONField(default=list, blank=True)           # what went out, newest first
    count = models.PositiveIntegerField(default=0)


class Skill(BaseModel):
    """Something Easy learned in a project. It counts only after a person said yes (craft.py)."""
    STATUS = [("new", "Proposed"), ("on", "In use"), ("off", "Resting"), ("no", "Declined")]
    repo = models.ForeignKey("forge.Repo", on_delete=models.CASCADE, related_name="ide_skills")
    slug = models.SlugField(max_length=40)
    title = models.CharField(max_length=80)
    when = models.CharField(max_length=240)
    text = models.TextField()
    was = models.TextField(blank=True)                          # the text before the last update
    status = models.CharField(max_length=4, choices=STATUS, default="new")
    betters = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="ideas")   # new words for this one
    why = models.CharField(max_length=300, blank=True)          # where it comes from
    source = models.CharField(max_length=6, default="ai")       # ai | facts | you
    uses = models.PositiveIntegerField(default=0)
    used = models.DateTimeField(null=True, blank=True)
    by = models.CharField(max_length=80, blank=True)            # who decided

    class Meta:
        ordering = ["title"]
        indexes = [models.Index(fields=["repo", "status"])]


class Turn(BaseModel):
    """One thing asked of the AI, and all it did for it."""
    STATUS = [("run", "Working"), ("wait", "Waiting for you"), ("done", "Done"), ("failed", "Failed"), ("stopped", "Stopped")]
    desk = models.ForeignKey(Desk, on_delete=models.CASCADE, related_name="turns")
    mode = models.CharField(max_length=6, default="build")       # build | ask
    prompt = models.TextField()
    context = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=8, choices=STATUS, default="run")
    msgs = models.JSONField(default=list, blank=True)            # the talk with the model
    steps = models.JSONField(default=list, blank=True)           # what people see: [{"k", …}]
    todo = models.JSONField(default=list, blank=True)            # what waits for a yes
    tokens = models.PositiveIntegerField(default=0)
    rounds = models.PositiveSmallIntegerField(default=0)
    undone = models.BooleanField(default=False)
    error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-created"]


class Snap(models.Model):
    """A file as it was at one moment. The text itself is stored once, by its hash (files.py)."""
    id = models.BigAutoField(primary_key=True)
    created = models.DateTimeField(auto_now_add=True)
    desk = models.ForeignKey(Desk, on_delete=models.CASCADE, related_name="snaps")
    path = models.CharField(max_length=500)
    sha = models.CharField(max_length=40, blank=True)            # "" : the file was not there
    size = models.PositiveIntegerField(default=0)
    by = models.CharField(max_length=8, default="you")           # you | ai | outside | before
    turn = models.ForeignKey(Turn, null=True, blank=True, on_delete=models.SET_NULL, related_name="snaps")

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["desk", "path", "-id"])]
