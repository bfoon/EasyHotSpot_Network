"""
EasyHotSpot Shield — intrusion detection / prevention, security events, incidents,
active response (blocking / quarantine), posture findings and user notices.
"""
from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel

SEVERITIES = [(1, "Critical"), (2, "High"), (3, "Medium"), (4, "Low"), (5, "Info")]
SEV_NAME = dict(SEVERITIES)
SEV_SLUG = {1: "critical", 2: "high", 3: "medium", 4: "low", 5: "info"}


class SecuritySettings(SingletonModel):
    MODES = [("off", "Off"), ("ids", "IDS — detect and alert (passive, af-packet)"),
             ("ips", "IPS — inline, drops attacks (NFQUEUE, fail-open)")]
    POLICIES = [("monitor", "Monitor — never drop, only alert"),
                ("balanced", "Balanced — drop malware, exploits, C2, coin-mining"),
                ("strict", "Strict — also drop scans, web attacks and admin attempts")]
    PERF = [("low", "Small box (≤2 GB RAM)"), ("medium", "Medium (4 GB)"), ("high", "Large (8 GB+)")]

    mode = models.CharField(max_length=4, choices=MODES, default="off")
    policy = models.CharField(max_length=10, choices=POLICIES, default="balanced")
    performance = models.CharField(max_length=6, choices=PERF, default="low")
    inspect_wan = models.BooleanField(default=True, help_text="Also watch the WAN ports (attacks on the box itself)")
    log_protocols = models.BooleanField(default=False,
                                        help_text="Log DNS / TLS / HTTP metadata for analysis (more disk, richer AI answers)")
    block_bittorrent = models.BooleanField(default=False, help_text="Treat BitTorrent from hotspot clients as a violation")
    # active response (works in IDS mode too: attackers are blocked in the firewall)
    auto_block = models.BooleanField(default=True, help_text="Automatically block attackers that reach the score")
    block_score = models.PositiveIntegerField(default=100, help_text="Threat points within 10 minutes before a block")
    block_minutes = models.PositiveIntegerField(default=60, help_text="First block; repeat offenders get twice as long, up to 24 h")
    quarantine_clients = models.BooleanField(default=True,
                                             help_text="Hotspot clients that attack are paused and told why on the login page")
    whitelist = models.TextField(blank=True, help_text="IPs / networks never blocked, one per line")
    # alerting
    alert_min_severity = models.PositiveSmallIntegerField(choices=SEVERITIES, default=2,
                                                          help_text="Incidents at this level or worse alert the security team")
    retention_days = models.PositiveIntegerField(default=30)
    rules_updated_at = models.DateTimeField(null=True, blank=True)
    rules_count = models.PositiveIntegerField(default=0)
    last_posture_at = models.DateTimeField(null=True, blank=True)
    posture_score = models.PositiveSmallIntegerField(default=0)

    class Meta:
        verbose_name = "Security settings"

    def __str__(self):
        return "Security settings"

    @property
    def enabled(self):
        return self.mode != "off"

    def whitelist_list(self):
        return [x.strip() for x in self.whitelist.replace(",", "\n").splitlines() if x.strip()]


class SecurityEvent(BaseModel):
    SOURCES = [("ids", "IDS/IPS"), ("ssh", "SSH"), ("admin", "Admin login"), ("portal", "Hotspot portal"),
               ("api", "RouterOS API"), ("sentinel", "Sentinel analytics"), ("response", "Active response"),
               ("ai", "AI agent"), ("system", "System"), ("mikrotik", "MikroTik"), ("honeypot", "Honeypot"),
               ("malware", "Malware protection")]
    ts = models.DateTimeField(default=timezone.now, db_index=True)
    last_seen = models.DateTimeField(default=timezone.now)
    count = models.PositiveIntegerField(default=1)
    source = models.CharField(max_length=10, choices=SOURCES, default="ids")
    severity = models.PositiveSmallIntegerField(choices=SEVERITIES, default=3, db_index=True)
    category = models.CharField(max_length=80, blank=True)
    signature = models.CharField(max_length=255)
    sid = models.PositiveIntegerField(null=True, blank=True)
    action = models.CharField(max_length=10, default="alert", help_text="alert / blocked / dropped / allowed")
    src_ip = models.GenericIPAddressField(null=True, blank=True, db_index=True)
    src_port = models.PositiveIntegerField(null=True, blank=True)
    dst_ip = models.GenericIPAddressField(null=True, blank=True)
    dst_port = models.PositiveIntegerField(null=True, blank=True)
    proto = models.CharField(max_length=10, blank=True)
    app_proto = models.CharField(max_length=20, blank=True)
    mac = models.CharField(max_length=17, blank=True)
    hostname = models.CharField(max_length=255, blank=True, help_text="HTTP host / TLS SNI / DNS name when known")
    direction = models.CharField(max_length=10, blank=True, help_text="inbound / outbound / internal")
    who = models.CharField(max_length=120, blank=True, help_text="Hotspot voucher / member / user name when known")
    incident = models.ForeignKey("Incident", null=True, blank=True, on_delete=models.SET_NULL, related_name="events")
    drill = models.BooleanField(default=False, db_index=True, help_text="Caused by an EasyHotSpot Lab simulation")
    raw = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-ts"]
        indexes = [models.Index(fields=["source", "ts"]), models.Index(fields=["sid", "src_ip"])]

    def __str__(self):
        return self.signature

    @property
    def sev_slug(self):
        return SEV_SLUG.get(self.severity, "info")


class Incident(BaseModel):
    STATUS = [("open", "Open"), ("investigating", "Investigating"), ("contained", "Contained"),
              ("resolved", "Resolved"), ("false_positive", "False positive")]
    title = models.CharField(max_length=200)
    severity = models.PositiveSmallIntegerField(choices=SEVERITIES, default=3)
    status = models.CharField(max_length=16, choices=STATUS, default="open", db_index=True)
    key = models.CharField(max_length=120, db_index=True, help_text="Correlation key (attacker + kind)")
    attacker = models.GenericIPAddressField(null=True, blank=True)
    first_seen = models.DateTimeField(default=timezone.now)
    last_seen = models.DateTimeField(default=timezone.now)
    event_count = models.PositiveIntegerField(default=0)
    score = models.PositiveIntegerField(default=0)
    summary = models.TextField(blank=True)
    ai_analysis = models.TextField(blank=True)
    actions_taken = models.JSONField(default=list, blank=True)
    notes = models.TextField(blank=True)
    notified = models.BooleanField(default=False)
    drill = models.BooleanField(default=False, db_index=True, help_text="Lab simulation — never sent to the security team")

    class Meta:
        ordering = ["-last_seen"]

    def __str__(self):
        return self.title

    @property
    def sev_slug(self):
        return SEV_SLUG.get(self.severity, "info")

    def log_action(self, text, by="system"):
        self.actions_taken = (self.actions_taken or []) + [{"at": timezone.now().isoformat(), "by": by, "text": text}]


class BlockedHost(BaseModel):
    KINDS = [("ip", "IP blocked in the firewall"), ("quarantine", "Hotspot client quarantined")]
    BY = [("auto", "Active response"), ("manual", "Admin"), ("ai", "AI agent"), ("taptap", "TapTap")]
    kind = models.CharField(max_length=10, choices=KINDS, default="ip")
    ip = models.GenericIPAddressField(db_index=True)
    mac = models.CharField(max_length=17, blank=True)
    reason = models.CharField(max_length=255)
    by = models.CharField(max_length=8, choices=BY, default="auto")
    until = models.DateTimeField(null=True, blank=True, help_text="Empty = until removed")
    active = models.BooleanField(default=True, db_index=True)
    strikes = models.PositiveIntegerField(default=1)
    incident = models.ForeignKey(Incident, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return f"{self.ip} ({self.get_kind_display()})"

    @property
    def seconds_left(self):
        if not self.until:
            return None
        return max(0, int((self.until - timezone.now()).total_seconds()))


class Suppression(BaseModel):
    """Quiet a noisy or false-positive signature (optionally for one address)."""
    sid = models.PositiveIntegerField(null=True, blank=True)
    signature = models.CharField(max_length=255, blank=True, help_text="Or match by signature text")
    ip = models.GenericIPAddressField(null=True, blank=True, help_text="Only for this source address")
    reason = models.CharField(max_length=200, blank=True)
    until = models.DateTimeField(null=True, blank=True)
    hits = models.PositiveIntegerField(default=0)

    def __str__(self):
        return f"sid {self.sid or '-'} {self.signature[:40]} {self.ip or ''}".strip()

    def matches(self, ev):
        if self.until and self.until < timezone.now():
            return False
        if self.sid and ev.get("sid") != self.sid:
            return False
        if self.signature and self.signature.lower() not in (ev.get("signature") or "").lower():
            return False
        if self.ip and ev.get("src_ip") != self.ip:
            return False
        return bool(self.sid or self.signature or self.ip)


class Finding(BaseModel):
    """One result of the security posture check."""
    key = models.CharField(max_length=60, unique=True)
    severity = models.PositiveSmallIntegerField(choices=SEVERITIES, default=3)
    title = models.CharField(max_length=200)
    detail = models.TextField(blank=True)
    fix_label = models.CharField(max_length=80, blank=True)
    fix_url = models.CharField(max_length=200, blank=True)
    auto_fix = models.BooleanField(default=False)
    status = models.CharField(max_length=10, default="open", choices=[("open", "Open"), ("fixed", "Fixed"),
                                                                     ("accepted", "Accepted risk")])
    checked_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["status", "severity", "key"]

    def __str__(self):
        return self.title

    @property
    def sev_slug(self):
        return SEV_SLUG.get(self.severity, "info")


class UserNotice(BaseModel):
    """A message for hotspot users, shown on the login / status page."""
    AUD = [("all", "Everyone"), ("mac", "One device (MAC)"), ("ip", "One device (IP)"), ("voucher", "One voucher")]
    audience = models.CharField(max_length=8, choices=AUD, default="all")
    target = models.CharField(max_length=60, blank=True)
    level = models.CharField(max_length=8, default="info", choices=[("info", "Info"), ("warning", "Warning"),
                                                                  ("danger", "Danger")])
    title = models.CharField(max_length=120)
    message = models.TextField()
    until = models.DateTimeField(null=True, blank=True)
    created_by = models.CharField(max_length=40, default="admin")

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.title

    @classmethod
    def for_client(cls, ip="", mac="", voucher=""):
        now = timezone.now()
        q = models.Q(audience="all")
        if mac:
            q |= models.Q(audience="mac", target__iexact=mac)
        if ip:
            q |= models.Q(audience="ip", target=ip)
        if voucher:
            q |= models.Q(audience="voucher", target__iexact=voucher)
        return cls.objects.filter(q).filter(models.Q(until__isnull=True) | models.Q(until__gt=now))


# ---------------------------------------------------------------------- honeypot
class HoneypotSettings(SingletonModel):
    """Decoy services that record what attackers try — nothing they send is ever run or downloaded."""
    enabled = models.BooleanField(default=False)
    on_wan = models.BooleanField(default=True, help_text="Decoys on the internet side")
    on_lan = models.BooleanField(default=False, help_text="Also decoys on the box's own address for customers' devices "
                                                          "(catches infected phones and laptops that scan)")
    services = models.JSONField(default=list, blank=True, help_text="Decoys that are on (empty = the recommended set)")
    let_study = models.BooleanField(default=True, help_text="Let visitors finish before they can be blocked, so the "
                                                            "honeypot learns what they want")
    keep_days = models.PositiveIntegerField(default=60)

    class Meta:
        verbose_name = "Honeypot settings"

    def __str__(self):
        return "Honeypot settings"


class HoneypotSession(BaseModel):
    """One visit to a decoy: what came in, what the attacker tried, what we make of it."""
    started = models.DateTimeField(default=timezone.now, db_index=True)
    ended = models.DateTimeField(null=True, blank=True)
    service = models.CharField(max_length=12, db_index=True)
    port = models.PositiveIntegerField(default=0, help_text="The port the attacker knocked on")
    side = models.CharField(max_length=4, default="wan")
    src_ip = models.GenericIPAddressField(db_index=True)
    src_port = models.PositiveIntegerField(default=0)
    country = models.CharField(max_length=4, blank=True)
    client = models.CharField(max_length=200, blank=True, help_text="Client software, when it says (SSH version, user agent)")
    logins = models.JSONField(default=list, blank=True, help_text="[[user, password, accepted]]")
    commands = models.JSONField(default=list, blank=True)
    requests = models.JSONField(default=list, blank=True)
    transcript = models.TextField(blank=True)
    first_bytes = models.TextField(blank=True, help_text="Hex of the first bytes (binary protocols)")
    bytes_in = models.PositiveIntegerField(default=0)
    intents = models.JSONField(default=list, blank=True)
    iocs = models.JSONField(default=dict, blank=True)
    verdict = models.CharField(max_length=300, blank=True)
    severity = models.PositiveSmallIntegerField(choices=SEVERITIES, default=4)

    class Meta:
        ordering = ["-started"]
        indexes = [models.Index(fields=["src_ip", "started"])]

    def __str__(self):
        return f"{self.service} {self.src_ip}"

    @property
    def sev_slug(self):
        return SEV_SLUG.get(self.severity, "info")

    @property
    def seconds(self):
        return int((self.ended - self.started).total_seconds()) if self.ended else 0


# ---------------------------------------------------------------------- advisor and reports
class Advice(BaseModel):
    """A note or a warning for the owner: what is going on, the steps to take, and buttons that take them."""
    KINDS = [("warning", "Warning"), ("note", "Note")]
    STATUS = [("open", "Open"), ("done", "Done"), ("dismissed", "Dismissed")]
    kind = models.CharField(max_length=8, choices=KINDS, default="note")
    severity = models.PositiveSmallIntegerField(choices=SEVERITIES, default=4)
    key = models.CharField(max_length=160, blank=True, db_index=True, help_text="What the advisor rule saw (dedupe)")
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True)
    steps = models.JSONField(default=list, blank=True)
    actions = models.JSONField(default=list, blank=True, help_text="[{action, args, label, risk, done}]")
    evidence = models.JSONField(default=dict, blank=True)
    source = models.CharField(max_length=10, default="advisor")      # advisor · ai · admin · honeypot
    status = models.CharField(max_length=10, choices=STATUS, default="open", db_index=True)
    link = models.CharField(max_length=200, blank=True)
    created_by = models.CharField(max_length=60, default="advisor")
    closed_by = models.CharField(max_length=60, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    seen_at = models.DateTimeField(default=timezone.now, help_text="Last time the advisor still saw it")

    class Meta:
        ordering = ["status", "severity", "-created"]

    def __str__(self):
        return self.title

    @property
    def sev_slug(self):
        return SEV_SLUG.get(self.severity, "info")


class ThreatReport(BaseModel):
    title = models.CharField(max_length=200)
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    body = models.TextField(help_text="Markdown: ## headings, lists, tables")
    source = models.CharField(max_length=10, default="built-in")      # built-in · ai
    status = models.CharField(max_length=10, default="draft", choices=[("draft", "Draft"), ("final", "Final")])
    created_by = models.CharField(max_length=60, default="admin")
    ai_conversation = models.CharField(max_length=40, blank=True, help_text="The AI conversation that wrote it")
    stats = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.title


# ------------------------------------------------------------------ malware protection (services/antimalware.py,
# ransomware.py, integrity.py): viruses, ransomware, trojans and worms
class MalwareSettings(SingletonModel):
    scan_uploads = models.BooleanField(default=True, verbose_name="Scan every file that comes into the file server",
                                       help_text="With the virus engine; without it, by its type (programs, macros…)")
    block_risky = models.BooleanField(default=False, verbose_name="Refuse programs and macro documents in shared folders",
                                      help_text="Off: they are allowed and marked as risky")
    weekly_rescan = models.BooleanField(default=True, verbose_name="Scan every stored file again each week (new signatures)")
    system_scan = models.BooleanField(default=True, verbose_name="Scan the box's own temporary and home folders each night")
    ransomware = models.BooleanField(default=True, verbose_name="Ransomware shield on the file server")
    ransom_threshold = models.PositiveSmallIntegerField(default=5, verbose_name="Files that look encrypted before it acts")
    ransom_window_min = models.PositiveSmallIntegerField(default=10, verbose_name="…within (minutes)")
    auto_freeze = models.BooleanField(default=True, verbose_name="Freeze the account at once",
                                      help_text="Its writes stop until an admin looks; reading keeps working")
    safe_days = models.PositiveSmallIntegerField(default=14, verbose_name="Old versions can't be pushed out for (days)")
    integrity = models.BooleanField(default=True, verbose_name="Watch the box itself for trojans and tampering")
    last_rescan_at = models.DateTimeField(null=True, blank=True, editable=False)
    last_rescan = models.JSONField(default=dict, blank=True, editable=False)
    last_system_scan_at = models.DateTimeField(null=True, blank=True, editable=False)
    last_hunt_at = models.DateTimeField(null=True, blank=True, editable=False)
    last_hunt = models.JSONField(default=dict, blank=True, editable=False)
    canaries = models.JSONField(default=dict, blank=True, editable=False, help_text="path → sha256 of each decoy file")

    class Meta:
        verbose_name = "malware protection settings"


class Quarantine(BaseModel):
    """A file held back: it does not reach anyone until an admin releases it (a false alarm) or deletes it."""
    WHERE = [("upload", "Uploaded to the file server"), ("rescan", "Found by the weekly scan"),
             ("system", "Found on the box itself"), ("link", "Uploaded through a shared link")]
    STATES = [("held", "Held"), ("released", "Released"), ("deleted", "Deleted")]
    name = models.CharField(max_length=255)
    path = models.CharField(max_length=500, blank=True, help_text="Where it was (a folder of the file server, or a path)")
    sha256 = models.CharField(max_length=64, blank=True, db_index=True)
    size = models.BigIntegerField(default=0)
    verdict = models.CharField(max_length=10, default="infected", help_text="infected or risky")
    signature = models.CharField(max_length=200)
    engine = models.CharField(max_length=20, default="clamav")
    where = models.CharField(max_length=8, choices=WHERE, default="upload")
    status = models.CharField(max_length=8, choices=STATES, default="held", db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                             help_text="Who brought it in")
    file = models.ForeignKey("files.File", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                             help_text="The file of the file server, when it was already stored")
    folder = models.ForeignKey("files.Folder", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    stored = models.CharField(max_length=500, blank=True, help_text="The held copy, unreadable to everyone but root")
    decided_by = models.CharField(max_length=150, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["status", "-created"]

    def __str__(self):
        return f"{self.name}: {self.signature}"


class RansomwareAlarm(BaseModel):
    """Someone's files started to look encrypted: what was seen, whether their account was frozen, what was rolled back."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    who = models.CharField(max_length=150, blank=True)
    via = models.CharField(max_length=20, blank=True, help_text="web, app, backup, link…")
    first_at = models.DateTimeField(default=timezone.now)
    last_at = models.DateTimeField(default=timezone.now)
    hits = models.PositiveIntegerField(default=0)
    reasons = models.JSONField(default=list, blank=True, help_text="[{at, file, name, why}] — the last 50")
    frozen = models.BooleanField(default=False, db_index=True)
    frozen_at = models.DateTimeField(null=True, blank=True)
    released_at = models.DateTimeField(null=True, blank=True)
    released_by = models.CharField(max_length=150, blank=True)
    rolled_back = models.PositiveIntegerField(default=0)
    rolled_back_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-last_at"]

    def __str__(self):
        return f"{self.who}: {self.hits} file(s)"


class IntegrityItem(BaseModel):
    """One watched thing of the box: a system file, a startup entry, a login key… and what it should be."""
    STATES = [("ok", "As expected"), ("changed", "Changed"), ("new", "New"), ("gone", "Gone")]
    kind = models.CharField(max_length=12, default="file", help_text="file, unit, cron, key, user, suid, port, canary")
    path = models.CharField(max_length=500)
    sha = models.CharField(max_length=64, blank=True)
    seen_sha = models.CharField(max_length=64, blank=True)
    info = models.JSONField(default=dict, blank=True)
    state = models.CharField(max_length=8, choices=STATES, default="ok", db_index=True)
    severity = models.PositiveSmallIntegerField(choices=SEVERITIES, default=3)
    noticed_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.CharField(max_length=150, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("kind", "path")]
        ordering = ["state", "severity", "path"]

    def __str__(self):
        return self.path

    @property
    def sev_slug(self):
        return SEV_SLUG.get(self.severity, "info")

    @property
    def why(self):
        w = (self.info or {}).get("why") or ""
        return ", ".join(w) if isinstance(w, list) else str(w)


class CountryBlock(BaseModel):
    """One country the box keeps out (Shield › Country blocking; apps/security/services/geoblock.py, engine/geoblock.py):
    its knocks on the box, its customers going there, or both — always, at some hours, for a while, or only counted."""
    WHO = [("all", "Every customer"), ("hotspot", "Hotspot customers only")]
    MODES = [("block", "Block"), ("watch", "Watch: count what it would stop, block nothing")]
    cc = models.CharField(max_length=2, unique=True)
    knocks = models.BooleanField(default=True, help_text="Nobody from there reaches the box or its port forwards")
    going = models.BooleanField(default=False, help_text="Customers' connections to it are refused")
    who = models.CharField(max_length=8, choices=WHO, default="all")
    mode = models.CharField(max_length=6, choices=MODES, default="block")
    days = models.JSONField(default=list, blank=True, help_text="0 = Monday … 6 = Sunday; empty = every day")
    start = models.CharField(max_length=5, blank=True, help_text="HH:MM — with end: only between these hours")
    end = models.CharField(max_length=5, blank=True)
    until = models.DateTimeField(null=True, blank=True, help_text="Empty = until lifted")
    note = models.CharField(max_length=200, blank=True)
    by = models.CharField(max_length=80, blank=True)
    stopped_in = models.BigIntegerField(default=0)
    stopped_out = models.BigIntegerField(default=0)

    class Meta:
        ordering = ["cc"]

    def __str__(self):
        return self.cc

    @property
    def watch(self):
        return self.mode == "watch"

    @property
    def timed(self):
        return bool(self.start and self.end) or bool(self.days and len(self.days) < 7)


class GeoSettings(SingletonModel):
    """Country blocking as a whole: paused or on, what is never blocked, and "only these countries may knock"."""
    paused = models.BooleanField(default=False)
    allow = models.TextField(blank=True, help_text="Addresses or networks never blocked, one per line (# for a note)")
    only_on = models.BooleanField(default=False)
    only = models.JSONField(default=list, blank=True, help_text="Country codes whose knocks are let in")
    only_mode = models.CharField(max_length=6, choices=CountryBlock.MODES, default="watch")
    stopped_only = models.BigIntegerField(default=0)
    counted_since = models.DateTimeField(null=True, blank=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    error = models.CharField(max_length=300, blank=True)

    def allow_list(self):
        out = []
        for line in (self.allow or "").splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                out.append(line)
        return out
