"""Code security: what the box found in the projects on it, each look at them, and how it should look."""
from django.db import models

from apps.core.models import BaseModel, SingletonModel

LEVEL = [("critical", "Critical"), ("high", "High"), ("medium", "Medium"), ("low", "Low"), ("info", "Info")]


class CodeSettings(SingletonModel):
    on_push = models.BooleanField(default=True, help_text="Look at a project after every push to its main branch")
    weekly = models.BooleanField(default=True, help_text="Once a week, look again: new holes in libraries become known without a push")
    online = models.BooleanField(default=True, help_text="Ask OSV.dev for known holes in the libraries (names and versions only)")
    tell = models.CharField(max_length=8, default="high", choices=[("critical", "Only critical ones"), ("high", "High and critical"), ("medium", "Medium and worse"), ("off", "Nothing")])


class CodeScan(BaseModel):
    STATUS = [("waiting", "Waiting"), ("running", "Running"), ("done", "Done"), ("failed", "Failed")]
    repo = models.ForeignKey("forge.Repo", on_delete=models.CASCADE, related_name="code_scans")
    kind = models.CharField(max_length=6, default="code", choices=[("code", "Code"), ("live", "Running app")])
    sha = models.CharField(max_length=40, blank=True)
    branch = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=8, default="waiting", choices=STATUS)
    trigger = models.CharField(max_length=20, default="hand")
    by = models.CharField(max_length=150, blank=True)
    score = models.PositiveSmallIntegerField(null=True, blank=True)
    grade = models.CharField(max_length=1, blank=True)
    counts = models.JSONField(default=dict, blank=True)         # {"critical": 1, …} open after this look
    new = models.PositiveIntegerField(default=0)
    fixed = models.PositiveIntegerField(default=0)
    data = models.JSONField(default=dict, blank=True)           # what the program does, its files, its libraries; the tests of a live look
    error = models.CharField(max_length=300, blank=True)
    finished = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]
        indexes = [models.Index(fields=["repo", "kind", "-created"])]


class Finding(BaseModel):
    STATUS = [("open", "Open"), ("fixed", "Repaired"), ("ignored", "Accepted")]
    repo = models.ForeignKey("forge.Repo", on_delete=models.CASCADE, related_name="code_findings")
    fp = models.CharField(max_length=40)                        # the same weakness keeps it when lines move
    source = models.CharField(max_length=8)                     # code | library | secret | live
    rule = models.CharField(max_length=20)
    level = models.CharField(max_length=8, choices=LEVEL)
    sure = models.CharField(max_length=6, default="likely")     # sure | likely | maybe
    area = models.CharField(max_length=3)                       # OWASP Top 10
    cwe = models.PositiveIntegerField(default=0)
    title = models.CharField(max_length=200)
    path = models.CharField(max_length=500, blank=True)
    line = models.PositiveIntegerField(default=0)
    fn = models.CharField(max_length=160, blank=True)
    code = models.TextField(blank=True)
    why = models.TextField(blank=True)
    how = models.TextField(blank=True)
    flow = models.JSONField(default=list, blank=True)
    links = models.JSONField(default=list, blank=True)
    since = models.JSONField(default=dict, blank=True)          # the commit that brought it: sha, who, when, text
    status = models.CharField(max_length=8, default="open", choices=STATUS)
    reason = models.CharField(max_length=300, blank=True)
    decided_by = models.CharField(max_length=150, blank=True)
    closed = models.DateTimeField(null=True, blank=True)
    seen = models.DateTimeField(null=True, blank=True)
    ai = models.TextField(blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["repo", "fp"], name="codeintel_finding_fp")]
        indexes = [models.Index(fields=["repo", "status"])]
