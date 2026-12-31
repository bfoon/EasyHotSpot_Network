"""EasyOffice: what is not a file. Documents, spreadsheets and presentations are files of the file server (store.py);
plans and forms live here, because many people work on them at once (a task moved, a response sent)."""
import secrets

from django.conf import settings
from django.db import models

from apps.core.models import BaseModel


def new_token():
    return secrets.token_urlsafe(12)


class Plan(BaseModel):
    """A board of tasks: buckets (columns), tasks, people."""
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    color = models.CharField(max_length=9, default="#0b7a4b")
    icon = models.CharField(max_length=40, default="bi-kanban")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    members = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="office_plans")
    labels = models.JSONField(default=list, blank=True, help_text='[{"id": "a", "name": "Urgent", "color": "#dc2626"}]')
    archived = models.BooleanField(default=False)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Bucket(BaseModel):
    plan = models.ForeignKey(Plan, on_delete=models.CASCADE, related_name="buckets")
    name = models.CharField(max_length=80)
    position = models.FloatField(default=0)
    done = models.BooleanField(default=False, help_text="A task moved here is finished")

    class Meta:
        ordering = ["position", "created"]


class Task(BaseModel):
    PRIORITY = [(0, "Low"), (1, "Normal"), (2, "High"), (3, "Urgent")]
    plan = models.ForeignKey(Plan, on_delete=models.CASCADE, related_name="tasks")
    bucket = models.ForeignKey(Bucket, null=True, on_delete=models.SET_NULL, related_name="tasks")
    title = models.CharField(max_length=200)
    notes = models.TextField(blank=True)
    position = models.FloatField(default=0)
    priority = models.PositiveSmallIntegerField(choices=PRIORITY, default=1)
    labels = models.JSONField(default=list, blank=True)
    assignees = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="office_tasks")
    start = models.DateField(null=True, blank=True)
    due = models.DateField(null=True, blank=True)
    checklist = models.JSONField(default=list, blank=True, help_text='[{"t": "Buy cable", "done": false}]')
    files = models.JSONField(default=list, blank=True, help_text="File server file ids")
    done_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    repeat = models.CharField(max_length=8, blank=True, choices=[("", "No"), ("daily", "Daily"), ("weekly", "Weekly"),
                                                                ("monthly", "Monthly")])

    class Meta:
        ordering = ["position", "created"]


class TaskComment(BaseModel):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="comments")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    text = models.TextField()

    class Meta:
        ordering = ["created"]


class Form(BaseModel):
    """A form or a quiz: its questions, its look, who may answer and how."""
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    editors = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="office_forms")
    questions = models.JSONField(default=list, blank=True)
    settings = models.JSONField(default=dict, blank=True)
    token = models.CharField(max_length=24, unique=True, default=new_token)
    accepting = models.BooleanField(default=True)
    responses_count = models.PositiveIntegerField(default=0)
    folder = models.ForeignKey("files.Folder", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                               help_text="Where uploaded answers go")

    class Meta:
        ordering = ["-updated"]

    def __str__(self):
        return self.title


class FormResponse(BaseModel):
    form = models.ForeignKey(Form, on_delete=models.CASCADE, related_name="responses")
    answers = models.JSONField(default=dict)
    score = models.FloatField(null=True, blank=True)
    max_score = models.FloatField(null=True, blank=True)
    seconds = models.PositiveIntegerField(default=0, help_text="Time taken to answer")
    device = models.CharField(max_length=64, blank=True, help_text="A hash, to allow one answer per device")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    number = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-created"]


class BrandKit(BaseModel):
    """A person's brand for the Studio: colours, fonts and logos, one press away in every design."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="office_brand")
    data = models.JSONField(default=dict, blank=True, help_text='{"colors": ["#0b7a4b"], "head": "Poppins", "body": "Inter", "logos": ["data:image/png…"]}')


class SheetFunction(BaseModel):
    """A function somebody built in Sheets (functions.py): =PROFIT(price, cost)."""
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    name = models.CharField(max_length=40)
    spec = models.JSONField(default=dict)
    shared = models.BooleanField(default=False)                     # everybody who uses Files on this box may use it

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["owner", "name"], name="office_one_function")]
