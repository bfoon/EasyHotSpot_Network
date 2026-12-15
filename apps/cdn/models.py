"""TapTap CDN on the box: what the owner lends, what the box holds (encrypted), what it fetched and delivered."""
from django.db import models

from apps.core.models import BaseModel, SingletonModel


class CdnSettings(SingletonModel):
    PAYOUT = [("credit", "TapTap credit — pays this box's modules first"), ("wave", "Wave, to my number")]
    QUIET = [("auto", "When the internet line is quiet — the box decides"),
             ("hours", "Only in the hours I choose"), ("always", "Any time, within the speed limit")]
    enabled = models.BooleanField(default=False, verbose_name="Take part in the TapTap CDN")
    space_gb = models.PositiveIntegerField(default=50, verbose_name="Disk space to lend (GB)")
    folder = models.CharField(max_length=300, blank=True, help_text="Where the encrypted files are kept "
                                                                     "(empty: the box's data folder)")
    quiet_mode = models.CharField(max_length=6, choices=QUIET, default="auto", verbose_name="Fill when")
    quiet_from = models.PositiveSmallIntegerField(default=0, verbose_name="From (hour)")
    quiet_to = models.PositiveSmallIntegerField(default=6, verbose_name="To (hour)")
    busy_percent = models.PositiveSmallIntegerField(default=30, verbose_name="Quiet below (% of the line in use)")
    fill_mbps = models.PositiveIntegerField(default=0, verbose_name="Fill at most (Mbit/s)",
                                            help_text="0: half of the line")
    serve_peers = models.BooleanField(default=True, verbose_name="Fill other boxes too",
                                      help_text="Other boxes fetch from this one when its line is quiet")
    serve_mbps = models.PositiveIntegerField(default=0, verbose_name="Give other boxes at most (Mbit/s)",
                                             help_text="0: a quarter of the line")
    port = models.PositiveIntegerField(default=7480, verbose_name="Port for other boxes")
    open_router = models.BooleanField(default=True, verbose_name="Open the port on the internet router (UPnP / NAT-PMP)")
    payout = models.CharField(max_length=6, choices=PAYOUT, default="credit", verbose_name="Be paid in")
    wave_number = models.CharField(max_length=20, blank=True, verbose_name="Wave number (+220…)")
    wave_name = models.CharField(max_length=120, blank=True, verbose_name="Name on the Wave account")
    taptap_key = models.CharField(max_length=64, blank=True, help_text="TapTap's CDN key (signs tickets and files)")
    status = models.JSONField(default=dict, blank=True, help_text="TapTap's last answer: the month, payouts, credit")
    reach = models.JSONField(default=dict, blank=True, help_text="Whether other boxes can reach this one")
    reported = models.JSONField(default=dict, blank=True, help_text="Update-cache files already told to TapTap")


class CdnObject(BaseModel):
    STATES = [("queued", "Waiting for a quiet moment"), ("filling", "Filling"), ("ready", "Ready"),
              ("bad", "Failed a check"), ("dropped", "Dropped")]
    oid = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=200)
    kind = models.CharField(max_length=8, blank=True)
    family = models.CharField(max_length=200, blank=True)
    version = models.CharField(max_length=80, blank=True)
    size = models.BigIntegerField(default=0)
    chunk = models.PositiveIntegerField(default=1 << 20)
    manifest = models.JSONField(default=dict, blank=True, help_text="Signed by TapTap: every piece's fingerprint")
    priority = models.PositiveSmallIntegerField(default=50)
    state = models.CharField(max_length=8, choices=STATES, default="queued", db_index=True)
    have = models.PositiveIntegerField(default=0)
    sources = models.JSONField(default=list, blank=True)
    error = models.CharField(max_length=300, blank=True)
    hits = models.PositiveIntegerField(default=0)
    served_bytes = models.BigIntegerField(default=0, help_text="To this box's customers")
    peer_bytes = models.BigIntegerField(default=0, help_text="To other boxes")
    last_used = models.DateTimeField(null=True, blank=True)
    ready_at = models.DateTimeField(null=True, blank=True)
    dropped_reported = models.BooleanField(default=True)

    class Meta:
        ordering = ["-priority", "name"]

    @property
    def pieces(self):
        from .crypto import pieces
        return pieces(self.size, self.chunk)

    @property
    def percent(self):
        return 100 if self.state == "ready" else int(100 * self.have / self.pieces) if self.pieces else 0


class CdnTransfer(BaseModel):
    """A fill from one source: what TapTap learns its speeds from."""
    oid = models.CharField(max_length=64)
    name = models.CharField(max_length=200, blank=True)
    kind = models.CharField(max_length=8)
    aid = models.CharField(max_length=32, blank=True)
    host = models.CharField(max_length=200, blank=True)
    bytes = models.BigIntegerField(default=0)
    secs = models.FloatField(default=0)
    ok = models.BooleanField(default=True)
    error = models.CharField(max_length=200, blank=True)
    reported = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created"]

    @property
    def mbps(self):
        return round(self.bytes * 8 / self.secs / 1e6, 1) if self.secs else 0


class CdnServed(BaseModel):
    """A customer download TapTap sent here (its ticket): the bytes delivered, so far."""
    tid = models.CharField(max_length=24, unique=True)
    oid = models.CharField(max_length=64)
    bytes = models.BigIntegerField(default=0)
    reported_bytes = models.BigIntegerField(default=0)


class CdnReceipt(BaseModel):
    """A box-to-box fill, signed by the box that received it: TapTap pays the box that gave it."""
    token = models.TextField()
    tid = models.CharField(max_length=24, db_index=True)
    given = models.BooleanField(default=False, help_text="This box gave (else: this box received and signed)")
    reported = models.BooleanField(default=False)
