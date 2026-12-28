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
