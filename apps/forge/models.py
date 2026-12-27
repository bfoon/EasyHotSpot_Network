"""Code & pipelines: a private Git server, review (merge requests), pipelines (CI/CD) with environments, and the
history of the box's own configuration."""
import hashlib
import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel


class ForgeSettings(SingletonModel):
    runner_enabled = models.BooleanField(default=True)
    job_timeout = models.PositiveIntegerField(default=1800, help_text="Seconds a step may run")
    memory_mb = models.PositiveIntegerField(default=1024)
    cpu_percent = models.PositiveIntegerField(default=150)
    allow_network = models.BooleanField(default=True, help_text="Steps may use the network (to fetch packages)")
    config_history = models.BooleanField(default=True, help_text="Commit the box's configuration at every Apply")
    keep_pipelines = models.PositiveIntegerField(default=200)
    ssh_enabled = models.BooleanField(default=False, help_text="Git over SSH: git clone git@box:name.git with a key")
    ssh_user = models.CharField(max_length=32, default="git", editable=False, help_text="The box's Git SSH user")
    ssh_public_port = models.PositiveIntegerField(null=True, blank=True,
                                                  help_text="When the router forwards another port to the box's SSH")

    class Meta:
        verbose_name = "Code & pipelines settings"


class Repo(BaseModel):
    name = models.SlugField(max_length=60, unique=True)
    description = models.CharField(max_length=200, blank=True)
    default_branch = models.CharField(max_length=100, default="main")
    public = models.BooleanField(default=False, help_text="Anyone on the network may clone it (never push)")
    protected = models.JSONField(default=list, blank=True)        # branch patterns: changes only through merge requests
    require_green = models.BooleanField(default=True, help_text="Merge only when the pipeline passed")
    approvals = models.PositiveIntegerField(default=0)
    mirror_url = models.CharField(max_length=300, blank=True)
    mirror_mode = models.CharField(max_length=6, default="none", choices=[
        ("none", "No"), ("pull", "Pull from it"), ("push", "Push to it"),
        ("link", "Linked: pull its changes, push mine (safe both ways)")])
    mirror_secret_enc = models.TextField(blank=True)
    mirror_note = models.CharField(max_length=300, blank=True)
    mirrored = models.DateTimeField(null=True, blank=True)
    link_push_auto = models.BooleanField(default=False, help_text="Linked: push my changes there by itself")
    # a password on its way to the linked project: what the box does with it (services/leaks.py, "nothing new goes out")
    on_secret = models.CharField(max_length=6, default="ask", choices=[
        ("fix", "Fix it, then push"), ("ask", "Ask me first"), ("hold", "Hold it back, I fix it myself"), ("push", "Push it anyway")])
    held = models.JSONField(default=dict, blank=True)           # {branch: [what holds it back]}, never a value
    link_state = models.JSONField(default=dict, blank=True)     # linked: {branch: same|ahead|behind|diverged|new|theirs}
    is_config = models.BooleanField(default=False)
    # what services/leaks.py found last: never a value, only what, where and a fingerprint
    leaks = models.JSONField(default=dict, blank=True)
    leaks_ok = models.JSONField(default=list, blank=True)       # fingerprints a person said are no secrets
    last_push = models.DateTimeField(null=True, blank=True)
    next_pipeline = models.PositiveIntegerField(default=1)
    next_mr = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class AccessToken(BaseModel):
    """For scripts and other servers: clone (and push when `write`) without a person's password."""
    repo = models.ForeignKey(Repo, null=True, blank=True, on_delete=models.CASCADE, related_name="tokens")
    name = models.CharField(max_length=60)
    token_hash = models.CharField(max_length=64, db_index=True)
    write = models.BooleanField(default=False)
    last_used = models.DateTimeField(null=True, blank=True)

    @staticmethod
    def make():
        tok = "ehsg_" + secrets.token_urlsafe(30)
        return tok, hashlib.sha256(tok.encode()).hexdigest()

    @classmethod
    def find(cls, tok):
        return cls.objects.filter(token_hash=hashlib.sha256((tok or "").encode()).hexdigest()).first() if tok else None


class SshKey(BaseModel):
    """A key that may use Git over SSH: a person's (their role decides read/push), or a repository's deploy key."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE,
                             related_name="git_keys")
    repo = models.ForeignKey(Repo, null=True, blank=True, on_delete=models.CASCADE, related_name="deploy_keys",
                             help_text="A deploy key: this repository only")
    write = models.BooleanField(default=False, help_text="Deploy key: may push")
    name = models.CharField(max_length=60)
    kind = models.CharField(max_length=40)
    key = models.TextField()
    comment = models.CharField(max_length=80, blank=True)
    fingerprint = models.CharField(max_length=60, unique=True)
    keyid = models.CharField(max_length=16, unique=True)
    bits = models.PositiveIntegerField(default=0)
    last_used = models.DateTimeField(null=True, blank=True)
    last_from = models.CharField(max_length=60, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} ({self.fingerprint})"


class Secret(BaseModel):
    repo = models.ForeignKey(Repo, null=True, blank=True, on_delete=models.CASCADE, related_name="secrets")
    name = models.CharField(max_length=60)
    value_enc = models.TextField()
    protected_only = models.BooleanField(default=False, help_text="Only for pipelines on protected branches")
    # the project's own .env, kept on the box (services/leaks.py): its web apps and pipelines get it
    in_env = models.BooleanField(default=False)
    path = models.CharField(max_length=300, blank=True, help_text="A file taken out of Git: put back when it is built")
    was_public = models.BooleanField(default=False, help_text="It was in Git: make a new one where it comes from")
    note = models.CharField(max_length=100, blank=True)          # what it is

    class Meta:
        unique_together = [("repo", "name")]
        ordering = ["name"]


class Pipeline(BaseModel):
    repo = models.ForeignKey(Repo, on_delete=models.CASCADE, related_name="pipelines")
    number = models.PositiveIntegerField()
    ref = models.CharField(max_length=200)
    sha = models.CharField(max_length=40)
    message = models.CharField(max_length=200, blank=True)
    author = models.CharField(max_length=100, blank=True)
    trigger = models.CharField(max_length=12, default="push")
    status = models.CharField(max_length=10, default="pending")   # pending running success failed canceled
    started = models.DateTimeField(null=True, blank=True)
    finished = models.DateTimeField(null=True, blank=True)
    error = models.CharField(max_length=400, blank=True)
    variables = models.JSONField(default=dict, blank=True)
    stages = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-created"]
        unique_together = [("repo", "number")]


class PJob(BaseModel):
    pipeline = models.ForeignKey(Pipeline, on_delete=models.CASCADE, related_name="jobs")
    name = models.CharField(max_length=80)
    stage = models.CharField(max_length=40)
    order = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=10, default="pending")   # pending running success failed skipped manual canceled
    spec = models.JSONField(default=dict)
    exit_code = models.IntegerField(null=True, blank=True)
    started = models.DateTimeField(null=True, blank=True)
    finished = models.DateTimeField(null=True, blank=True)
    artifacts = models.JSONField(default=list, blank=True)
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["order", "created"]


class Deployment(BaseModel):
    repo = models.ForeignKey(Repo, on_delete=models.CASCADE, related_name="deployments")
    environment = models.CharField(max_length=60)
    url = models.CharField(max_length=200, blank=True)
    sha = models.CharField(max_length=40)
    ref = models.CharField(max_length=200)
    pipeline = models.ForeignKey(Pipeline, null=True, on_delete=models.SET_NULL)
    status = models.CharField(max_length=10, default="success")
    by = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ["-created"]


class MergeRequest(BaseModel):
    repo = models.ForeignKey(Repo, on_delete=models.CASCADE, related_name="mrs")
    number = models.PositiveIntegerField()
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    source = models.CharField(max_length=200)
    target = models.CharField(max_length=200)
    author = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=8, default="open")       # open merged closed
    approved_by = models.JSONField(default=list, blank=True)
    merged_sha = models.CharField(max_length=40, blank=True)
    merged_by = models.CharField(max_length=100, blank=True)
    closed = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]
        unique_together = [("repo", "number")]


class Comment(BaseModel):
    mr = models.ForeignKey(MergeRequest, on_delete=models.CASCADE, related_name="comments")
    author = models.CharField(max_length=100)
    body = models.TextField()
    path = models.CharField(max_length=300, blank=True)
    line = models.IntegerField(null=True, blank=True)
    resolved = models.BooleanField(default=False)

    class Meta:
        ordering = ["created"]


class Schedule(BaseModel):
    repo = models.ForeignKey(Repo, on_delete=models.CASCADE, related_name="schedules")
    ref = models.CharField(max_length=200)
    schedule = models.JSONField(default=dict)                     # same shape as backup jobs: every / at / days
    variables = models.JSONField(default=dict, blank=True)
    enabled = models.BooleanField(default=True)
    next_run = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=100, blank=True)


def now():
    return timezone.now()


class Workspace(BaseModel):
    """A person's terminal for a project (services/terminal.py): a container with its own copy of the code."""
    key = models.CharField(max_length=12, unique=True)              # ehs-ws-<key> on the box
    repo = models.ForeignKey(Repo, on_delete=models.CASCADE, related_name="workspaces")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="workspaces")
    tool = models.CharField(max_length=30, blank=True)              # the language a new tab opens in
    services = models.JSONField(default=list, blank=True)           # databases beside it: postgres, redis, …
    doors = models.JSONField(default=dict, blank=True)              # {"8200": 8000}: the box's port → the program's port
    token = models.ForeignKey(AccessToken, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    running = models.BooleanField(default=False)
    last_used = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-last_used"]
        constraints = [models.UniqueConstraint(fields=["repo", "user"], name="forge_one_workspace_each")]

    def __str__(self):
        return f"{self.repo} · {self.user}"
