from django.db import models

from apps.core.models import BaseModel, SingletonModel


class BackupSettings(SingletonModel):
    keep = models.PositiveIntegerField(default=14, help_text="Number of backups to keep")
    passphrase = models.CharField(max_length=200, blank=True, help_text="Encrypts backup files. Keep it safe!")
    include_history = models.BooleanField(default=True, help_text="Include sessions, sales & metrics history")
    remote_kind = models.CharField(max_length=10, default="none",
                                   choices=[("none", "Local only"), ("sftp", "SFTP server")])
    sftp_host = models.CharField(max_length=120, blank=True)
    sftp_port = models.PositiveIntegerField(default=22)
    sftp_user = models.CharField(max_length=60, blank=True)
    sftp_password = models.CharField(max_length=400, blank=True)
    sftp_path = models.CharField(max_length=200, default="easyhotspot-backups")

    class Meta:
        verbose_name = "Backup settings"


class BackupFile(BaseModel):
    KINDS = [("manual", "Manual"), ("scheduled", "Scheduled"), ("pre-restore", "Before restore"),
             ("uploaded", "Uploaded")]
    filename = models.CharField(max_length=200, unique=True)
    size = models.BigIntegerField(default=0)
    kind = models.CharField(max_length=12, choices=KINDS, default="manual")
    encrypted = models.BooleanField(default=False)
    remote_ok = models.BooleanField(default=False)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.filename
