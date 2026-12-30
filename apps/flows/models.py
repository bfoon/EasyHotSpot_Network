"""Workflows: how a request travels through the house.

A Flow is a drawing (graph.py): blocks and lines. When it is switched on, the drawing is kept as a FlowVersion, and every
request (Case) finishes on the version it began with. A Step is one thing somebody has to do for a case; a CaseEvent is
what happened, never changed afterwards."""
import secrets

from django.conf import settings
from django.db import models

from apps.core.models import BaseModel

U = settings.AUTH_USER_MODEL


def new_token():
    return secrets.token_urlsafe(18)


class Seat(BaseModel):
    """A role in the house ("Finance manager"), and who sits there. Workflows name the seat, not the person."""
    name = models.CharField(max_length=80, unique=True)
    users = models.ManyToManyField(U, blank=True, related_name="flow_seats")
    by = models.ForeignKey(U, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Colleague(BaseModel):
    """Whom a person reports to, and who stands in while they are away."""
    user = models.OneToOneField(U, on_delete=models.CASCADE, related_name="flow_me")
    boss = models.ForeignKey(U, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    deputy = models.ForeignKey(U, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    away_until = models.DateField(null=True, blank=True)


class Flow(BaseModel):
    STATUS = [("draft", "Being drawn"), ("live", "On"), ("paused", "Paused")]
    title = models.CharField(max_length=120)
    about = models.CharField(max_length=300, blank=True)
    icon = models.CharField(max_length=40, default="bi-signpost-split")
    color = models.CharField(max_length=7, default="#0f766e")
    owner = models.ForeignKey(U, null=True, on_delete=models.SET_NULL, related_name="flows")
    editors = models.ManyToManyField(U, blank=True, related_name="flows_edited")
    status = models.CharField(max_length=6, choices=STATUS, default="draft", db_index=True)
    graph = models.JSONField(default=dict, blank=True, help_text="The drawing as it is now")
    rev = models.PositiveIntegerField(default=0, help_text="Counts every save, so two people do not overwrite each other")
    form = models.ForeignKey("office.Form", null=True, blank=True, on_delete=models.SET_NULL, related_name="flows")
    policy = models.ForeignKey("files.File", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    policy_name = models.CharField(max_length=200, blank=True)
    rules = models.JSONField(default=list, blank=True, help_text="[{id, text, quote, page, found, nodes}] read from the policy")
    talk = models.JSONField(default=list, blank=True, help_text="[{who: you|easy, text}] while it was made")
    ai = models.JSONField(default=dict, blank=True, help_text="{state: busy|ok|failed, say, error, at}")
    weekdays = models.BooleanField(default=True, help_text="Time limits do not run on Saturday and Sunday")
    count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["title"]

    def __str__(self):
        return self.title


class FlowVersion(BaseModel):
    flow = models.ForeignKey(Flow, on_delete=models.CASCADE, related_name="versions")
    no = models.PositiveIntegerField()
    graph = models.JSONField()
    fields = models.JSONField(default=list, help_text="The questions of the form at that time")
    rules = models.JSONField(default=list, blank=True)
    by = models.ForeignKey(U, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-no"]
        constraints = [models.UniqueConstraint(fields=["flow", "no"], name="flows_version_once")]


class Case(BaseModel):
    STATUS = [("running", "On its way"), ("approved", "Approved"), ("rejected", "Rejected"), ("done", "Finished"), ("canceled", "Withdrawn"), ("stuck", "Needs help")]
    flow = models.ForeignKey(Flow, on_delete=models.PROTECT, related_name="cases")
    version = models.ForeignKey(FlowVersion, on_delete=models.PROTECT, related_name="cases")
    number = models.PositiveIntegerField()
    title = models.CharField(max_length=200)
    starter = models.ForeignKey(U, null=True, blank=True, on_delete=models.SET_NULL, related_name="flow_cases")
    starter_name = models.CharField(max_length=120, blank=True)
    starter_email = models.CharField(max_length=254, blank=True)
    token = models.CharField(max_length=40, unique=True, default=new_token)
    base = models.CharField(max_length=200, blank=True, help_text="Where people open this box")
    data = models.JSONField(default=dict)
    docs = models.JSONField(default=list, blank=True, help_text="[{id, name, by, at, what}] files of the file server")
    flags = models.JSONField(default=list, blank=True, help_text="[{text, level, quote, page}] warnings")
    trail = models.JSONField(default=list, blank=True, help_text="[[block, way out]] it passed")
    joins = models.JSONField(default=dict, blank=True, help_text="{block: [blocks that arrived]}")
    response = models.ForeignKey("office.FormResponse", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    status = models.CharField(max_length=8, choices=STATUS, default="running", db_index=True)
    result = models.CharField(max_length=400, blank=True)
    auto = models.BooleanField(default=False, help_text="Ended without a person deciding")
    ended = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]
        constraints = [models.UniqueConstraint(fields=["flow", "number"], name="flows_case_number")]

    def __str__(self):
        return self.title


class Step(BaseModel):
    STATE = [("open", "Waiting"), ("done", "Done"), ("skipped", "Not needed any more")]
    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="steps")
    node = models.CharField(max_length=20)
    kind = models.CharField(max_length=10)
    title = models.CharField(max_length=160)
    state = models.CharField(max_length=8, choices=STATE, default="open", db_index=True)
    people = models.ManyToManyField(U, blank=True, related_name="flow_steps")
    votes = models.JSONField(default=dict, blank=True, help_text="{user id: {d: yes|no, note, at}}")
    port = models.CharField(max_length=12, blank=True, help_text="The way it left")
    note = models.TextField(blank=True)
    by = models.ForeignKey(U, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    due = models.DateTimeField(null=True, blank=True, db_index=True)
    told = models.DateTimeField(null=True, blank=True, help_text="The last reminder")
    late = models.BooleanField(default=False)
    tries = models.PositiveSmallIntegerField(default=0)
    envelope = models.ForeignKey("easysign.Envelope", null=True, blank=True, on_delete=models.SET_NULL, related_name="flow_steps")
    ended = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created"]


class CaseEvent(models.Model):
    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="events")
    at = models.DateTimeField(auto_now_add=True)
    kind = models.CharField(max_length=12)
    node = models.CharField(max_length=20, blank=True)
    who = models.CharField(max_length=120, blank=True)
    text = models.CharField(max_length=600)

    class Meta:
        ordering = ["pk"]
