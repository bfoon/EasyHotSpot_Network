"""
EasyHotSpot Files — a private file server on the box: drives, folders, versions, sharing, chat and phone backup.

How the pieces fit:
  * A **Drive** is where bytes live: a folder on the box's own disk, an extra disk, or a network share (SMB/NFS).
    Add one and the space is there; new files go to the folder's drive, or spill to the emptiest one when it fills.
  * Files never live under their own names on disk. Every stored body is a **Blob**, named by a random id, kept
    once per drive however many files use it (the same photo sent to ten chats is stored once), and encrypted
    with AES-256-GCM when the drive is encrypted. Folder and file names only exist in the database, so a name can
    never reach outside the file server's own directory.
  * **Folders** form trees. Each person has a private "My files"; team folders are shared with people at a level
    (view / edit / manage); any folder or single file can be shared with someone, or by a link.
  * **Chat** conversations keep their attachments as real files (original quality, any size) in a hidden folder
    only the members can open. Sending a file that is already on the server costs no upload and no space.
  * **Backup sets** mirror a phone folder or album into a server folder; the phone sends a list, the box answers
    with what it is missing, only those are uploaded.
"""
import hashlib
import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel

LEVELS = [("view", "Can view"), ("edit", "Can edit"), ("manage", "Can manage")]
RANK = {None: 0, "": 0, "view": 1, "edit": 2, "manage": 3}

KINDS = [("image", "Photos"), ("video", "Videos"), ("audio", "Audio"), ("doc", "Documents"),
         ("sheet", "Spreadsheets"), ("slides", "Presentations"), ("design", "Designs"), ("pdf", "PDF"), ("archive", "Archives"),
         ("code", "Text & code"), ("other", "Other")]


class FilesSettings(SingletonModel):
    max_file_gb = models.PositiveIntegerField(default=20, verbose_name="Largest file (GB)")
    default_quota_gb = models.PositiveIntegerField(default=50, verbose_name="Space per person (GB)",
                                                   help_text="0 = no limit")
    trash_days = models.PositiveIntegerField(default=30, verbose_name="Keep deleted files (days)")
    versions_kept = models.PositiveIntegerField(default=10, verbose_name="Old versions kept per file")
    links_enabled = models.BooleanField(default=True, verbose_name="Allow share links")
    public_url = models.CharField(max_length=200, blank=True, verbose_name="Address people outside use",
                                  help_text="e.g. https://files.example.gm — put in share links and emails. Empty: the "
                                            "address you are using yourself")
    link_max_days = models.PositiveIntegerField(default=30, verbose_name="Longest a share link lives (days)",
                                                help_text="0 = links may never expire")
    spill_over = models.BooleanField(default=True, verbose_name="When a drive is 92% full, put new files on the "
                                                               "drive with the most free space")
    chat_enabled = models.BooleanField(default=True, verbose_name="Chat between people")
    admins_see_all = models.BooleanField(default=False, verbose_name="Administrators may open everyone's files",
                                         help_text="Off: personal files stay private, even to administrators")

    parts = models.JSONField(default=dict, blank=True, editable=False, help_text='{"planner": "off" | "admins"}: see parts.py')

    class Meta:
        verbose_name = "File server settings"

    def __str__(self):
        return "File server settings"


class Drive(BaseModel):
    KIND = [("local", "Folder on the box"), ("disk", "Extra disk"), ("smb", "Windows / NAS share (SMB)"),
            ("nfs", "NFS share")]
    STATUS = [("ok", "Working"), ("missing", "Not reachable"), ("readonly", "Read only"), ("retired", "Retired")]
    name = models.CharField(max_length=60)
    kind = models.CharField(max_length=6, choices=KIND, default="local")
    path = models.CharField(max_length=300, help_text="Where it is mounted on the box")
    source = models.CharField(max_length=300, blank=True, help_text="Disk device, or //server/share, or host:/export")
    slug = models.SlugField(max_length=30, blank=True)
    encrypted = models.BooleanField(default=True, help_text="New files are stored encrypted (AES-256-GCM)")
    is_default = models.BooleanField(default=False)
    read_only = models.BooleanField(default=False, help_text="Keep the files, store nothing new here")
    reserve_gb = models.PositiveIntegerField(default=2, help_text="Always leave this much free")
    color = models.CharField(max_length=9, default="#0b7a4b")
    status = models.CharField(max_length=10, choices=STATUS, default="ok")
    status_note = models.CharField(max_length=200, blank=True)
    checked_at = models.DateTimeField(null=True, blank=True)
    health = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-is_default", "name"]

    def __str__(self):
        return self.name

    @property
    def root(self):
        from pathlib import Path
        return Path(self.path) / "ehs-files"


class Member(BaseModel):
    """Someone who may use the file server (administrators always may)."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="files_member")
    enabled = models.BooleanField(default=True)
    quota_gb = models.PositiveIntegerField(null=True, blank=True, help_text="Empty = the default")
    can_chat = models.BooleanField(default=True)
    can_share_links = models.BooleanField(default=True)
    can_backup = models.BooleanField(default=True)
    drive = models.ForeignKey(Drive, null=True, blank=True, on_delete=models.SET_NULL,
                              help_text="Where this person's files go (empty = the default drive)")
    title = models.CharField(max_length=80, blank=True, help_text="Shown in chat, e.g. Finance")
    avatar_color = models.CharField(max_length=9, blank=True)

    def __str__(self):
        return str(self.user)


class Folder(BaseModel):
    SPACE = [("personal", "My files"), ("team", "Team folder"), ("chat", "Chat attachments")]
    name = models.CharField(max_length=200)
    parent = models.ForeignKey("self", null=True, blank=True, on_delete=models.CASCADE, related_name="children")
    space = models.CharField(max_length=10, choices=SPACE, default="personal", help_text="The top folder's space; sub-folders copy it")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="files_folders")
    drive = models.ForeignKey(Drive, null=True, blank=True, on_delete=models.SET_NULL,
                              help_text="Empty = the same as the folder above")
    color = models.CharField(max_length=9, blank=True)
    icon = models.CharField(max_length=30, blank=True)
    description = models.CharField(max_length=300, blank=True)
    trashed_at = models.DateTimeField(null=True, blank=True)
    trashed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")

    class Meta:
        ordering = ["name"]
        indexes = [models.Index(fields=["parent", "trashed_at"])]

    def __str__(self):
        return self.name


class Blob(BaseModel):
    """One stored body, on one drive. Shared by every file version with the same content on that drive."""
    drive = models.ForeignKey(Drive, on_delete=models.PROTECT, related_name="blobs")
    sha256 = models.CharField(max_length=64)
    size = models.BigIntegerField()
    stored_size = models.BigIntegerField(default=0)
    encrypted = models.BooleanField(default=False)
    key_enc = models.TextField(blank=True)
    refs = models.PositiveIntegerField(default=0)
    mime = models.CharField(max_length=120, blank=True)
    preview = models.CharField(max_length=10, blank=True, help_text="'', 'yes', 'none' (cannot make one)")
    meta = models.JSONField(default=dict, blank=True)

    class Meta:
        indexes = [models.Index(fields=["drive", "sha256"])]

    @property
    def rel(self):
        h = self.id.hex
        return f"blobs/{h[:2]}/{h[2:4]}/{h}"


class File(BaseModel):
    folder = models.ForeignKey(Folder, on_delete=models.CASCADE, related_name="files")
    name = models.CharField(max_length=200)
    kind = models.CharField(max_length=8, choices=KINDS, default="other")
    mime = models.CharField(max_length=120, blank=True)
    size = models.BigIntegerField(default=0)
    blob = models.ForeignKey(Blob, null=True, on_delete=models.PROTECT, related_name="files")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="files_owned",
                              help_text="Who uploaded it — the space counts against them")
    description = models.CharField(max_length=500, blank=True)
    taken_at = models.DateTimeField(null=True, blank=True, help_text="When a photo or video was taken")
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    duration = models.FloatField(null=True, blank=True)
    meta = models.JSONField(default=dict, blank=True)
    starred_by = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="files_starred")
    downloads = models.PositiveIntegerField(default=0)
    opened_at = models.DateTimeField(null=True, blank=True)
    trashed_at = models.DateTimeField(null=True, blank=True)
    trashed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    version_no = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["name"]
        indexes = [models.Index(fields=["folder", "trashed_at"]), models.Index(fields=["owner", "trashed_at"]),
                   models.Index(fields=["kind", "trashed_at"])]

    def __str__(self):
        return self.name


class FileVersion(BaseModel):
    file = models.ForeignKey(File, on_delete=models.CASCADE, related_name="versions")
    no = models.PositiveIntegerField()
    blob = models.ForeignKey(Blob, on_delete=models.PROTECT, related_name="versions")
    size = models.BigIntegerField()
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    note = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["-no"]


class FolderAccess(BaseModel):
    folder = models.ForeignKey(Folder, on_delete=models.CASCADE, related_name="access")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="files_access")
    level = models.CharField(max_length=6, choices=LEVELS, default="view")
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        unique_together = [("folder", "user")]


class FileAccess(BaseModel):
    file = models.ForeignKey(File, on_delete=models.CASCADE, related_name="access")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="files_file_access")
    level = models.CharField(max_length=6, choices=LEVELS[:2], default="view")
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        unique_together = [("file", "user")]


class ShareLink(BaseModel):
    file = models.ForeignKey(File, null=True, blank=True, on_delete=models.CASCADE, related_name="links")
    folder = models.ForeignKey(Folder, null=True, blank=True, on_delete=models.CASCADE, related_name="links")
    token_hash = models.CharField(max_length=64, unique=True)
    token_enc = models.TextField()
    password = models.CharField(max_length=128, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    max_downloads = models.PositiveIntegerField(null=True, blank=True)
    downloads = models.PositiveIntegerField(default=0)
    views = models.PositiveIntegerField(default=0)
    allow_upload = models.BooleanField(default=False, help_text="Visitors may drop files into the folder")
    allow_download = models.BooleanField(default=True)
    allow_edit = models.BooleanField(default=False, help_text="Visitors may change the file (every save is a version)")
    max_views = models.PositiveIntegerField(null=True, blank=True, help_text="Opened at most so many times")
    max_devices = models.PositiveIntegerField(null=True, blank=True, help_text="1 = only the first device that opens it")
    networks = models.CharField(max_length=300, blank=True, help_text="Only from these addresses or networks")
    watermark = models.BooleanField(default=False, help_text="The visitor's address and the time across what they see")
    notify = models.BooleanField(default=False, help_text="Email the sender when a new device opens it")
    label = models.CharField(max_length=80, blank=True, help_text="Only the sender sees it")
    note = models.CharField(max_length=300, blank=True, help_text="Shown to the visitor")
    recipient = models.CharField(max_length=254, blank=True, help_text="Emailed to this address only")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    revoked = models.BooleanField(default=False)
    last_used = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]

    @staticmethod
    def hash(token):
        return hashlib.sha256(token.encode()).hexdigest()

    @classmethod
    def new_token(cls):
        return secrets.token_urlsafe(18)

    @property
    def token(self):
        from apps.devices.models import decrypt
        return decrypt(self.token_enc)

    @property
    def alive(self):
        if self.revoked:
            return False
        if self.expires_at and self.expires_at < timezone.now():
            return False
        if self.max_downloads and self.downloads >= self.max_downloads:
            return False
        target = self.file or self.folder
        return bool(target and not target.trashed_at)


class LinkVisitor(BaseModel):
    """A device that opened a share link. It is known by a random cookie, so clearing the browser's data makes it a new
    one; what it says about itself (browser, screen, time zone) is only what every website sees."""
    link = models.ForeignKey(ShareLink, on_delete=models.CASCADE, related_name="visitors")
    key_hash = models.CharField(max_length=64)
    name = models.CharField(max_length=60, blank=True, help_text="Given by the visitor, or by the sender")
    ip = models.GenericIPAddressField(null=True, blank=True)
    first_ip = models.GenericIPAddressField(null=True, blank=True)
    hostname = models.CharField(max_length=80, blank=True, help_text="Computer name, when it is on the box's network")
    mac = models.CharField(max_length=17, blank=True)
    user_agent = models.CharField(max_length=400, blank=True)
    browser = models.CharField(max_length=40, blank=True)
    os = models.CharField(max_length=40, blank=True)
    kind = models.CharField(max_length=10, blank=True)           # computer, phone, tablet, bot
    info = models.JSONField(default=dict, blank=True)            # model, screen, time zone, language
    bound = models.BooleanField(default=False, help_text="Holds one of the link's device places")
    blocked = models.BooleanField(default=False)
    opens = models.PositiveIntegerField(default=0)
    downloads = models.PositiveIntegerField(default=0)
    last_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-last_at"]
        unique_together = [("link", "key_hash")]


class LinkVisit(models.Model):
    """What happened on a share link, one line each. Kept a year."""
    id = models.BigAutoField(primary_key=True)
    link = models.ForeignKey(ShareLink, on_delete=models.CASCADE, related_name="visits")
    visitor = models.ForeignKey(LinkVisitor, null=True, blank=True, on_delete=models.CASCADE, related_name="visits")
    at = models.DateTimeField(default=timezone.now, db_index=True)
    action = models.CharField(max_length=12)                     # open, view, download, upload, edit, refused
    detail = models.CharField(max_length=200, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        ordering = ["-at"]


class FileJob(BaseModel):
    """A file tool at work in the background (zip, unzip, pictures…): the page asks how far it is."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    kind = models.CharField(max_length=16)
    title = models.CharField(max_length=200, blank=True)
    params = models.JSONField(default=dict, blank=True)          # a password is kept encrypted, and removed at the end
    state = models.CharField(max_length=8, default="waiting")    # waiting, running, done, failed, stopped
    progress = models.PositiveSmallIntegerField(default=0)
    message = models.CharField(max_length=300, blank=True)
    result = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created"]


class Upload(BaseModel):
    """A file on its way in. Chunks are appended in order; a dropped connection resumes from `received`."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.CASCADE, related_name="+")
    folder = models.ForeignKey(Folder, on_delete=models.CASCADE, related_name="+")
    drive = models.ForeignKey(Drive, on_delete=models.CASCADE, related_name="+")
    name = models.CharField(max_length=200)
    size = models.BigIntegerField()
    received = models.BigIntegerField(default=0)
    mime = models.CharField(max_length=120, blank=True)
    sha256 = models.CharField(max_length=64, blank=True, help_text="Optional: what the sender says it is")
    mtime = models.DateTimeField(null=True, blank=True)
    replace = models.ForeignKey(File, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                help_text="Becomes a new version of this file")
    via = models.CharField(max_length=10, default="web")
    backup = models.ForeignKey("BackupSet", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    backup_key = models.CharField(max_length=500, blank=True)
    link = models.ForeignKey(ShareLink, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    state = models.CharField(max_length=10, default="open")     # open, processing, done, failed
    error = models.CharField(max_length=300, blank=True)
    result = models.ForeignKey(File, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    @property
    def tmp_path(self):
        return self.drive.root / "tmp" / f"{self.id.hex}.part"


class Conversation(BaseModel):
    KIND = [("direct", "Two people"), ("group", "Group")]
    kind = models.CharField(max_length=6, choices=KIND, default="direct")
    title = models.CharField(max_length=80, blank=True)
    color = models.CharField(max_length=9, blank=True)
    folder = models.OneToOneField(Folder, null=True, on_delete=models.SET_NULL, related_name="conversation")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    last_at = models.DateTimeField(default=timezone.now, db_index=True)
    pair_key = models.CharField(max_length=80, blank=True, db_index=True, help_text="direct chats: the two user ids")

    class Meta:
        ordering = ["-last_at"]


class ChatMember(BaseModel):
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="members")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="files_chats")
    is_admin = models.BooleanField(default=False)
    last_read = models.DateTimeField(default=timezone.now)
    muted = models.BooleanField(default=False)
    pinned = models.BooleanField(default=False)
    left_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("conversation", "user")]


class Message(BaseModel):
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="messages")
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    kind = models.CharField(max_length=8, default="text")       # text, system
    text_enc = models.TextField(blank=True, help_text="Encrypted at rest")
    files = models.ManyToManyField(File, blank=True, related_name="messages")
    reply_to = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    reactions = models.JSONField(default=dict, blank=True)
    edited_at = models.DateTimeField(null=True, blank=True)
    deleted = models.BooleanField(default=False)
    pinned = models.BooleanField(default=False)
    client_id = models.CharField(max_length=40, blank=True, default="",
                                 help_text="Made by the sending phone or page: a resend with the same id is the same message")

    class Meta:
        ordering = ["created"]
        indexes = [models.Index(fields=["conversation", "created"])]
        constraints = [models.UniqueConstraint(fields=["conversation", "sender", "client_id"],
                                               condition=~models.Q(client_id=""), name="files_message_once")]

    @property
    def text(self):
        from apps.devices.models import decrypt
        return decrypt(self.text_enc)

    @text.setter
    def text(self, v):
        from apps.devices.models import encrypt
        self.text_enc = encrypt(v) if v else ""


class BackupSet(BaseModel):
    SOURCE = [("photos", "Photos & videos"), ("folder", "A folder on the phone")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="files_backups")
    device = models.ForeignKey("link.LinkDevice", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    device_name = models.CharField(max_length=80, blank=True)
    name = models.CharField(max_length=80)
    source = models.CharField(max_length=8, choices=SOURCE, default="folder")
    source_ref = models.CharField(max_length=500, blank=True, help_text="Album id or folder path on the phone")
    folder = models.ForeignKey(Folder, on_delete=models.CASCADE, related_name="backup_sets")
    auto = models.BooleanField(default=True)
    wifi_only = models.BooleanField(default=True)
    charging_only = models.BooleanField(default=False)
    paused = models.BooleanField(default=False)
    last_run = models.DateTimeField(null=True, blank=True)
    last_ok = models.DateTimeField(null=True, blank=True)
    last_status = models.CharField(max_length=200, blank=True)
    files = models.PositiveIntegerField(default=0)
    bytes = models.BigIntegerField(default=0)

    class Meta:
        ordering = ["name"]


class BackupEntry(BaseModel):
    backup = models.ForeignKey(BackupSet, on_delete=models.CASCADE, related_name="entries")
    key = models.CharField(max_length=500)
    key_hash = models.CharField(max_length=40, db_index=True)
    size = models.BigIntegerField()
    mtime = models.BigIntegerField(default=0)
    file = models.ForeignKey(File, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        unique_together = [("backup", "key_hash")]

    @staticmethod
    def hash(key):
        return hashlib.sha1(key.encode()).hexdigest()


class FileEvent(models.Model):
    """What happened, for the activity feed and the charts. Kept a year."""
    id = models.BigAutoField(primary_key=True)
    at = models.DateTimeField(default=timezone.now, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    action = models.CharField(max_length=16)
    name = models.CharField(max_length=200, blank=True)
    file = models.ForeignKey(File, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    folder = models.ForeignKey(Folder, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    bytes = models.BigIntegerField(default=0)
    via = models.CharField(max_length=10, blank=True)

    class Meta:
        ordering = ["-at"]


class DriveSnapshot(models.Model):
    """One row per drive per day: how full it was. Feeds the growth chart and the "full in N days" forecast."""
    id = models.BigAutoField(primary_key=True)
    drive = models.ForeignKey(Drive, on_delete=models.CASCADE, related_name="snapshots")
    day = models.DateField()
    used = models.BigIntegerField()          # bytes of the file server on this drive
    disk_used = models.BigIntegerField()     # everything on the disk
    disk_total = models.BigIntegerField()
    files = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = [("drive", "day")]
        ordering = ["day"]


class Used(models.Model):
    """What somebody opened last, for "Recently used" (suite.py): a file, a plan, a form or a meeting."""
    id = models.BigAutoField(primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="files_used")
    kind = models.CharField(max_length=8)
    ref = models.CharField(max_length=36)
    at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "kind", "ref"], name="files_used_once")]
