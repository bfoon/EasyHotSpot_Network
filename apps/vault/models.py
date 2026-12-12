"""Backup & disaster recovery ("the vault").

  Destination  where a sealed, deduplicating repository lives (the box, a USB / internal disk, a NAS or Windows
               share, an SFTP server, a partner EasyHotSpot box)
  Job          what to back up (sources — all of them or a few: a partial backup), where, when, and what to keep
  Machine      a computer or server of the office the box backs up (it pushes with the small client, or the box
               pulls its share / over SSH)
  Run          one execution (backup, restore, check, clean-up, copy, restore drill) with its log
  Snap         the catalogue of snapshots (a copy of what the repositories hold, for fast pages)
  Partner      a box (or site) this box keeps a repository FOR (colocation)
"""
import hashlib
import secrets

from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel

DEST_KINDS = [("local", "Folder on the box"), ("disk", "USB / internal disk"), ("smb", "Windows share / NAS (SMB)"),
              ("nfs", "NAS (NFS)"), ("files", "File-server drive"), ("sftp", "SFTP / SSH server"),
              ("peer", "Partner EasyHotSpot box")]
RUN_KINDS = [("backup", "Backup"), ("restore", "Restore"), ("check", "Check"), ("prune", "Clean-up"),
             ("copy", "Copy to second destination"), ("drill", "Restore drill"), ("archive", "Archive")]


def default_keep():
    return {"last": 7, "daily": 14, "weekly": 8, "monthly": 12, "yearly": 2}


def default_schedule():
    return {"every": "daily", "at": "01:30", "days": [0, 1, 2, 3, 4, 5, 6], "minutes": 60, "day": 1}


class VaultSettings(SingletonModel):
    host_enabled = models.BooleanField(default=True, help_text="Accept the office's computers and partner boxes")
    host_path = models.CharField(max_length=300, blank=True, help_text="Where partner boxes' repositories are kept")
    upload_kbps = models.PositiveIntegerField(default=0, help_text="Limit for remote destinations (0 = none)")
    alert_hours = models.PositiveIntegerField(default=36, help_text="Alert when a job has had no good backup for…")
    drill_weekly = models.BooleanField(default=True)
    check_pct = models.PositiveIntegerField(default=5, help_text="Share of each repository read back every night")
    before_update = models.BooleanField(default=True, help_text="Back up the box's state before an update")
    recovery_ack = models.BooleanField(default=False)

    class Meta:
        verbose_name = "Backup & recovery settings"


class Destination(BaseModel):
    name = models.CharField(max_length=60)
    kind = models.CharField(max_length=8, choices=DEST_KINDS, default="local")
    path = models.CharField(max_length=300, blank=True)
    slug = models.CharField(max_length=40, blank=True)
    source = models.CharField(max_length=300, blank=True)
    config = models.JSONField(default=dict, blank=True)          # sftp: host, port, user, path — peer: url, id
    secret_enc = models.TextField(blank=True)
    password_enc = models.TextField(blank=True)
    repo_id = models.CharField(max_length=40, blank=True)
    offsite = models.BooleanField(default=False)
    removable = models.BooleanField(default=False)
    status = models.CharField(max_length=10, default="ok")       # ok | missing | error
    status_note = models.CharField(max_length=300, blank=True)
    used_bytes = models.BigIntegerField(default=0)
    free_bytes = models.BigIntegerField(null=True, blank=True)
    total_bytes = models.BigIntegerField(null=True, blank=True)
    last_check = models.DateTimeField(null=True, blank=True)
    checked_ok = models.DateTimeField(null=True, blank=True)
    check_note = models.CharField(max_length=300, blank=True)
    recovery_saved = models.BooleanField(default=False)
    # a second copy: the same sealed repository, copied after every backup (restorable on its own)
    mirror_of = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="mirrors")
    mirrored = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def root(self):
        import os
        return os.path.join(self.path, "ehs-vault") if self.kind in ("disk", "smb", "nfs", "files") else self.path


class Machine(BaseModel):
    METHODS = [("client", "Backup client on the computer"), ("smb", "The box reads its shared folder (Windows / NAS)"),
               ("ssh", "The box reads it over SSH (Linux / Mac / servers)")]
    name = models.CharField(max_length=60, unique=True)
    method = models.CharField(max_length=8, choices=METHODS, default="client")
    os = models.CharField(max_length=40, blank=True)
    config = models.JSONField(default=dict, blank=True)   # client: paths, excludes — smb: share, user, domain — ssh: host, port, user, paths, commands
    secret_enc = models.TextField(blank=True)
    token_hash = models.CharField(max_length=64, blank=True, db_index=True)
    slug = models.CharField(max_length=40, blank=True)
    last_seen = models.DateTimeField(null=True, blank=True)
    last_ip = models.CharField(max_length=45, blank=True)
    info = models.JSONField(default=dict, blank=True)
    run_now = models.BooleanField(default=False)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def new_token(self):
        tok = "ehsm_" + secrets.token_urlsafe(30)
        self.token_hash = hashlib.sha256(tok.encode()).hexdigest()
        return tok

    @classmethod
    def by_token(cls, tok):
        return cls.objects.filter(token_hash=hashlib.sha256((tok or "").encode()).hexdigest()).first() if tok else None


class Job(BaseModel):
    name = models.CharField(max_length=80)
    enabled = models.BooleanField(default=True)
    sources = models.JSONField(default=list)            # [{"kind": "state"}, {"kind": "folder", "path": "/srv/x", "name": "x"}…]
    excludes = models.TextField(blank=True)
    machine = models.OneToOneField(Machine, null=True, blank=True, on_delete=models.CASCADE, related_name="job")
    destination = models.ForeignKey(Destination, on_delete=models.PROTECT, related_name="jobs")
    schedule = models.JSONField(default=default_schedule)
    full_every = models.PositiveIntegerField(default=30, help_text="Re-read every file each N days (0 = never)")
    keep = models.JSONField(default=default_keep)
    next_run = models.DateTimeField(null=True, blank=True)
    last_ok = models.DateTimeField(null=True, blank=True)
    last_full = models.DateTimeField(null=True, blank=True)
    last_status = models.CharField(max_length=10, blank=True)
    last_note = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def label(self):
        return f"job-{self.pk}"


class Run(BaseModel):
    job = models.ForeignKey(Job, null=True, blank=True, on_delete=models.SET_NULL, related_name="runs")
    destination = models.ForeignKey(Destination, null=True, blank=True, on_delete=models.SET_NULL, related_name="runs")
    kind = models.CharField(max_length=8, choices=RUN_KINDS, default="backup")
    title = models.CharField(max_length=160, blank=True)
    status = models.CharField(max_length=8, default="running")       # queued | running | ok | warn | failed
    trigger = models.CharField(max_length=20, default="manual")
    started = models.DateTimeField(default=timezone.now)
    ended = models.DateTimeField(null=True, blank=True)
    snapshot = models.CharField(max_length=40, blank=True)
    stats = models.JSONField(default=dict, blank=True)
    progress = models.JSONField(default=dict, blank=True)
    log = models.TextField(blank=True)
    args = models.JSONField(default=dict, blank=True)
    user = models.CharField(max_length=60, blank=True)

    class Meta:
        ordering = ["-started"]

    def say(self, text):
        self.log = (self.log + f"{timezone.localtime():%H:%M:%S}  {text}\n")[-20000:]
        Run.objects.filter(pk=self.pk).update(log=self.log)

    def tick(self, **p):
        self.progress = {**self.progress, **p}
        Run.objects.filter(pk=self.pk).update(progress=self.progress)

    def finish(self, status, note=""):
        self.status, self.ended = status, timezone.now()
        if note:
            self.log = (self.log + f"{timezone.localtime():%H:%M:%S}  {note}\n")[-20000:]
        self.save()
        return self


class Snap(BaseModel):
    destination = models.ForeignKey(Destination, on_delete=models.CASCADE, related_name="snaps")
    sid = models.CharField(max_length=40)
    job = models.ForeignKey(Job, null=True, blank=True, on_delete=models.SET_NULL, related_name="snaps")
    job_name = models.CharField(max_length=80, blank=True)
    host = models.CharField(max_length=80, blank=True)
    time = models.DateTimeField()
    mode = models.CharField(max_length=12, default="incremental")
    stats = models.JSONField(default=dict, blank=True)
    roots = models.JSONField(default=dict, blank=True)
    hold = models.BooleanField(default=False)
    note = models.CharField(max_length=200, blank=True)
    drilled = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-time", "-sid"]
        unique_together = [("destination", "sid")]


class Partner(BaseModel):
    """A box that stores its repository here.  What arrives is sealed with a key this box never sees."""
    name = models.CharField(max_length=60)
    peer_id = models.CharField(max_length=24, unique=True)
    secret_enc = models.TextField()
    quota_gb = models.PositiveIntegerField(default=200)
    immutable_days = models.PositiveIntegerField(default=14, help_text="Nothing can be deleted or replaced before…")
    enabled = models.BooleanField(default=True)
    used_bytes = models.BigIntegerField(default=0)
    last_seen = models.DateTimeField(null=True, blank=True)
    last_ip = models.CharField(max_length=45, blank=True)

    class Meta:
        ordering = ["name"]
