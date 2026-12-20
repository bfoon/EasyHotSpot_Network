"""EasySign: documents signed on the box, recorded for good.

Envelopes, signers and fields change as people sign. The ledger never changes: its rows can only be added — the
database itself refuses an UPDATE or a DELETE on them (triggers, migrations/0002) — and each one is chained to the one
before by its hash, then sealed into blocks the box signs and other EasySign servers witness (sentinel.py).
"""
import secrets
import string

from django.conf import settings
from django.db import models

from apps.core.models import BaseModel, SingletonModel

REF_ALPHABET = "".join(c for c in string.ascii_uppercase + string.digits if c not in "0O1IL")


def new_ref():
    """ES-7K3Q-9XDA: short enough to read out on the phone."""
    a = "".join(secrets.choice(REF_ALPHABET) for _ in range(8))
    return f"ES-{a[:4]}-{a[4:]}"


def new_token():
    return secrets.token_urlsafe(24)


class SignSettings(SingletonModel):
    witnesses = models.PositiveSmallIntegerField(default=3, help_text="Other EasySign servers that witness each block")
    sentinel = models.BooleanField(default=True, help_text="Take part: this box's blocks are witnessed by other "
                                                           "EasySign servers, and it witnesses theirs (through TapTap)")
    days_to_sign = models.PositiveSmallIntegerField(default=30)
    save_signed_to_files = models.BooleanField(default=True, help_text="The signed PDF goes next to the original")


class Envelope(BaseModel):
    STATUS = [("draft", "Draft"), ("sent", "Out for signing"), ("completed", "Completed"), ("declined", "Declined"),
              ("voided", "Voided")]
    ORDER = [("any", "Anyone, any order"), ("sequence", "One after the other")]
    ref = models.CharField(max_length=16, unique=True, default=new_ref)
    title = models.CharField(max_length=200)
    message = models.TextField(blank=True)
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL,
                               related_name="easysign_sent")
    sender_name = models.CharField(max_length=120, blank=True)
    source = models.ForeignKey("files.File", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    source_name = models.CharField(max_length=200, blank=True)
    original_sha = models.CharField(max_length=64, blank=True)
    pages = models.JSONField(default=list, blank=True, help_text="[[width, height], …] in PDF points")
    status = models.CharField(max_length=10, choices=STATUS, default="draft", db_index=True)
    order = models.CharField(max_length=8, choices=ORDER, default="any")
    base_url = models.CharField(max_length=200, blank=True, help_text="Where signers open their links")
    sent_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    final_sha = models.CharField(max_length=64, blank=True)
    final_file = models.ForeignKey("files.File", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    block = models.PositiveIntegerField(null=True, blank=True, help_text="The ledger block holding its signatures")
    void_reason = models.CharField(max_length=300, blank=True)
    on_taptap = models.BooleanField(default=False, help_text="TapTap holds its fingerprints (to check it when this "
                                                             "box is off)")

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return f"{self.ref} {self.title}"


class Signer(BaseModel):
    STATUS = [("waiting", "Waiting for their turn"), ("sent", "Invited"), ("viewed", "Opened it"),
              ("signed", "Signed"), ("declined", "Declined")]
    COLORS = ["#2563eb", "#db2777", "#059669", "#d97706", "#7c3aed", "#0891b2", "#dc2626", "#4d7c0f"]
    envelope = models.ForeignKey(Envelope, on_delete=models.CASCADE, related_name="signers")
    name = models.CharField(max_length=120)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="easysign_to_sign")
    position = models.PositiveSmallIntegerField(default=1)
    token = models.CharField(max_length=40, unique=True, default=new_token)
    code_hash = models.CharField(max_length=128, blank=True, help_text="An access code the sender gives them")
    status = models.CharField(max_length=10, choices=STATUS, default="waiting")
    viewed_at = models.DateTimeField(null=True, blank=True)
    signed_at = models.DateTimeField(null=True, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    agent = models.CharField(max_length=300, blank=True)
    signature = models.TextField(blank=True, help_text="data:image/png;base64,… as they drew or typed it")
    initials = models.TextField(blank=True)
    how = models.CharField(max_length=10, blank=True, help_text="drawn or typed")
    decline_reason = models.CharField(max_length=300, blank=True)
    tries = models.PositiveSmallIntegerField(default=0, help_text="Wrong access codes")

    class Meta:
        ordering = ["position", "created"]

    @property
    def color(self):
        return self.COLORS[(self.position - 1) % len(self.COLORS)]

    def __str__(self):
        return self.name


class EnvelopeShare(BaseModel):
    """A document shared with a team member, the way a file is shared in Files: they see it in EasySign under
    *Shared with me* (and its signed PDF in Files). view: follow it, open the PDFs and the proof. manage: also edit the
    draft, send it, withdraw it, share it on."""
    LEVELS = [("view", "Can view"), ("manage", "Can manage")]
    envelope = models.ForeignKey(Envelope, on_delete=models.CASCADE, related_name="shares")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="easysign_shares")
    level = models.CharField(max_length=6, choices=LEVELS, default="view")
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        unique_together = [("envelope", "user")]


class Field(BaseModel):
    KIND = [("signature", "Signature"), ("initials", "Initials"), ("date", "Date signed"), ("name", "Full name"),
            ("text", "Text"), ("check", "Tick box")]
    envelope = models.ForeignKey(Envelope, on_delete=models.CASCADE, related_name="fields")
    signer = models.ForeignKey(Signer, on_delete=models.CASCADE, related_name="fields")
    kind = models.CharField(max_length=10, choices=KIND, default="signature")
    page = models.PositiveSmallIntegerField(help_text="From 1")
    x = models.FloatField(help_text="From the left, a fraction of the page's width")
    y = models.FloatField(help_text="From the top, a fraction of the page's height")
    w = models.FloatField()
    h = models.FloatField()
    label = models.CharField(max_length=60, blank=True)
    required = models.BooleanField(default=True)
    value = models.TextField(blank=True)

    class Meta:
        ordering = ["page", "y", "x"]


class Immutable(models.Model):
    """A ledger row: added once, never changed nor removed — here, and by the database itself (its triggers)."""

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise LedgerLocked(f"{type(self).__name__} rows are never changed")
        kwargs["force_insert"] = True
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise LedgerLocked(f"{type(self).__name__} rows are never removed")


class LedgerLocked(RuntimeError):
    pass


class Entry(Immutable):
    """One thing that happened, chained to the one before it: hash = sha256(seq, at, kind, ref, data, prev)."""
    seq = models.PositiveBigIntegerField(unique=True)
    at = models.DateTimeField()
    kind = models.CharField(max_length=20)
    ref = models.CharField(max_length=16, db_index=True, help_text="The envelope")
    data = models.JSONField(default=dict)
    prev = models.CharField(max_length=64)
    hash = models.CharField(max_length=64, unique=True)

    class Meta:
        ordering = ["seq"]


class Block(Immutable):
    """Entries first_seq…last_seq sealed: their Merkle root, the block before, the box's signature."""
    height = models.PositiveIntegerField(unique=True)
    at = models.DateTimeField()
    first_seq = models.PositiveBigIntegerField()
    last_seq = models.PositiveBigIntegerField()
    root = models.CharField(max_length=64)
    prev = models.CharField(max_length=64)
    hash = models.CharField(max_length=64, unique=True)
    aid = models.CharField(max_length=40, blank=True, help_text="The box that sealed it")
    pub = models.CharField(max_length=64)
    sig = models.CharField(max_length=128)

    class Meta:
        ordering = ["height"]


class Witness(Immutable):
    """Another EasySign server (or TapTap) saw this box's block and signed that it did."""
    height = models.PositiveIntegerField(db_index=True)
    block_hash = models.CharField(max_length=64)
    aid = models.CharField(max_length=40, help_text="Who witnessed it; TAPTAP for TapTap's anchor")
    name = models.CharField(max_length=120, blank=True)
    pub = models.CharField(max_length=64)
    sig = models.CharField(max_length=128)
    at = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["height", "aid"], name="easysign_witness_once")]


class PeerBlock(Immutable):
    """A block of another EasySign server this box witnessed: kept, so a rewritten history shows."""
    aid = models.CharField(max_length=40)
    name = models.CharField(max_length=120, blank=True)
    height = models.PositiveIntegerField()
    hash = models.CharField(max_length=64)
    prev = models.CharField(max_length=64)
    root = models.CharField(max_length=64)
    at = models.DateTimeField()
    pub = models.CharField(max_length=64)
    sig = models.CharField(max_length=128)
    seen = models.DateTimeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["aid", "height"], name="easysign_peer_once")]


class Alarm(Immutable):
    """Something that must never happen did: a ledger that does not add up, a server that rewrote its history."""
    KIND = [("chain", "The ledger does not add up"), ("rewrite", "This box's history was rewritten"),
            ("fork", "Another server rewrote its history"), ("key", "A server signed with another key")]
    at = models.DateTimeField()
    kind = models.CharField(max_length=20, choices=KIND)
    aid = models.CharField(max_length=40, blank=True)
    detail = models.TextField()

    class Meta:
        ordering = ["-at"]


class LedgerSync(SingletonModel):
    """Where the sentinel network stands (the only ledger table that changes)."""
    published = models.PositiveIntegerField(default=0, help_text="Blocks TapTap has")
    last_sync = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)
    peers = models.PositiveIntegerField(default=0, help_text="EasySign servers in the network, as TapTap says")
    pending = models.JSONField(default=list, blank=True, help_text="Witness signatures to send")
    alarms_sent = models.PositiveIntegerField(default=0)
    cursor = models.PositiveBigIntegerField(default=0, help_text="The last receipt TapTap gave")
