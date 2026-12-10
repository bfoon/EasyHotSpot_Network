"""
EasyHotSpot Shield — intrusion detection / prevention, security events, incidents,
active response (blocking / quarantine), posture findings and user notices.
"""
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
               ("ai", "AI agent"), ("system", "System"), ("mikrotik", "MikroTik"), ("honeypot", "Honeypot")]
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
