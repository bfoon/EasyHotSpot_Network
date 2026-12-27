"""Boxes that work together.

A *team* is this box and the boxes it was paired with on the same network (or over a VPN). Every member keeps a
full copy of plans, vouchers, members, MikroTik routers, sales and RADIUS sessions, so any of them can answer a
login. The team runs in one of two ways:

* main + backup ("failover"): one member is the main; routers ask it first and the others only when it does not
  answer. If it goes quiet, the next member (by priority) takes over within seconds: routers are pointed at it,
  and, when the team shows one face to TapTap, it takes over the TapTap link and tunnel too.
* load balancing ("balance"): every member answers; each router asks a different member first, so the logins
  are shared. A member that goes quiet is skipped and its routers are moved to the others.

A *partner* is a box at another site (a branch, a partner business). It keeps doing all its own work; the two
boxes keep copies of each other's vouchers and plans (each side chooses what it shares and what it keeps), so a
code bought at one site works at the other, and a box that lost data (offline, restored from an old backup)
gets back what is missing from the copies its partners hold.

Usage of a code is counted per site (a counter for each box), so a code used at two sites at the same time,
or by two team members while they could not see each other, adds up exactly: nothing is lost or counted twice.
"""
import secrets
import uuid

from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel
from apps.devices.models import decrypt, encrypt


def _node():
    return uuid.uuid4().hex


class TeamSettings(SingletonModel):
    MODES = [("solo", "On its own"), ("failover", "Main + backup"), ("balance", "Load balancing")]
    FACES = [("main", "One face: TapTap sees only the box acting as main"),
             ("each", "Each box on its own in TapTap (TapTap shows how they work together)")]
    node_id = models.CharField(max_length=32, default=_node, editable=False, help_text="This box")
    site_id = models.CharField(max_length=32, default=_node, editable=False,
                               help_text="This site, for partners: a team shares one (the boxes of a team are one site)")
    name = models.CharField(max_length=60, blank=True, help_text="How other boxes call this one (blank = its host name)")
    mode = models.CharField(max_length=10, choices=MODES, default="solo")
    priority = models.PositiveSmallIntegerField(default=10, help_text="Lower goes first: the main has the lowest number")
    preempt = models.BooleanField(default=True, verbose_name="The main takes over again when it is back",
                                  help_text="Only once it has caught up with what happened while it was away")
    taptap_face = models.CharField(max_length=6, choices=FACES, default="main")
    radius_address = models.GenericIPAddressField(protocol="IPv4", null=True, blank=True,
                                                  help_text="This box's address the routers send RADIUS to (blank = found by itself)")
    my_url = models.CharField(max_length=200, blank=True, help_text="How other boxes reach this one, e.g. https://192.168.88.2")
    # the relay for partners at other sites (its own: the phone app's relay settings are the phone app's)
    RELAYS = [("taptap", "TapTap Network relay (this box's TapTap connection)"), ("own", "Your own relay (ehs-relay)"),
              ("off", "No relay: partners reach each other directly")]
    relay_mode = models.CharField(max_length=8, choices=RELAYS, default="taptap")
    relay_url = models.CharField(max_length=200, blank=True, help_text="Your relay's control address, e.g. http://relay.example.com:51831")
    relay_secret_enc = models.TextField(blank=True)
    relay_tenant = models.CharField(max_length=40, blank=True, default="default")
    # state
    acting = models.BooleanField(default=False, help_text="This box is the team's main right now")
    acting_since = models.DateTimeField(null=True, blank=True)
    ready = models.BooleanField(default=True, help_text="Caught up with the team (a box that was away is not, at first)")
    stepped_down_until = models.DateTimeField(null=True, blank=True, help_text="A failover drill: not main until then")
    last_tick = models.DateTimeField(null=True, blank=True, help_text="The team service's last round")
    order = models.JSONField(default=dict, blank=True, help_text="Router → the RADIUS servers it was given, in order")
    allow_control = models.BooleanField(default=False, verbose_name="The boxes of the team may manage this one",
                                        help_text="Open its pages, restart its services and web apps, restart it")
    wide = models.JSONField(default=dict, blank=True, help_text="The whole team's: vip (its address), radius (who answers first), rev")

    class Meta:
        verbose_name = "team settings"

    @property
    def label(self):
        if self.name:
            return self.name
        try:
            from apps.core.models import ApplianceSettings
            return ApplianceSettings.get().hostname or "this box"
        except Exception:
            return "this box"

    @property
    def on(self):
        return self.mode != "solo"

    @property
    def relay_secret(self):
        return decrypt(self.relay_secret_enc)

    @relay_secret.setter
    def relay_secret(self, value):
        self.relay_secret_enc = encrypt(value) if value else ""


class Peer(BaseModel):
    KINDS = [("member", "Team member"), ("partner", "Partner / branch")]
    STATES = [("new", "Not seen yet"), ("online", "Online"), ("late", "Late"), ("offline", "Offline")]
    name = models.CharField(max_length=60)
    kind = models.CharField(max_length=8, choices=KINDS, default="member")
    url = models.CharField(max_length=200, help_text="How to reach it, e.g. https://192.168.88.3 (blank: it reaches us)",
                           blank=True)
    node_id = models.CharField(max_length=32, unique=True)
    site_id = models.CharField(max_length=32, blank=True, help_text="Its site (a partner's vouchers are marked with it)")
    key_enc = models.TextField(blank=True)
    enabled = models.BooleanField(default=True)
    # partners: what each side keeps
    share_mine = models.BooleanField(default=True, verbose_name="They keep a copy of my vouchers and plans",
                                     help_text="So my codes work at their site, and I can get back what I lose")
    keep_theirs = models.BooleanField(default=True, verbose_name="I keep a copy of their vouchers and plans",
                                      help_text="So their codes work here, even when they are offline")
    # what it tells us about itself
    priority = models.PositiveSmallIntegerField(default=10)
    mode = models.CharField(max_length=10, blank=True)
    acting = models.BooleanField(default=False)
    ready = models.BooleanField(default=True)
    radius_address = models.GenericIPAddressField(protocol="IPv4", null=True, blank=True)
    info = models.JSONField(default=dict, blank=True, help_text="Its version, sessions, routers, TapTap state…")
    # how we reach it
    VIA = [("direct", "Directly (LAN, VPN or a public address)"), ("relay", "Through the TapTap relay")]
    via = models.CharField(max_length=8, choices=VIA, default="direct")
    tunnel = models.JSONField(default=dict, blank=True, help_text="Relay tunnel: our side (hub: the phone-tunnel "
                                                                  "device; joiner: our interface) and the addresses")
    # health
    status = models.CharField(max_length=8, choices=STATES, default="new")
    last_seen = models.DateTimeField(null=True, blank=True)
    last_try = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)
    rtt_ms = models.PositiveIntegerField(null=True, blank=True)
    offline_since = models.DateTimeField(null=True, blank=True)
    # replication
    cursors = models.JSONField(default=dict, blank=True, help_text="How far we have taken its changes, per kind")
    pushed = models.JSONField(default=dict, blank=True, help_text="How far it has taken ours, per kind")
    stats = models.JSONField(default=dict, blank=True)
    synced_at = models.DateTimeField(null=True, blank=True)
    recovered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["kind", "priority", "name"]

    def __str__(self):
        return self.name

    @property
    def key(self):
        return decrypt(self.key_enc)

    @key.setter
    def key(self, value):
        self.key_enc = encrypt(value) if value else ""

    @property
    def alive(self):
        return self.enabled and self.status in ("online", "late")

    def seen_ago(self):
        return (timezone.now() - self.last_seen).total_seconds() if self.last_seen else None

    @property
    def heard(self):
        """'just now', '40 s ago', '5 min ago' — for the page."""
        s = self.seen_ago()
        if s is None:
            return "not heard yet"
        if s < 10:
            return "heard just now"
        if s < 90:
            return f"heard {int(s)} s ago"
        if s < 5400:
            return f"heard {int(s // 60)} min ago"
        return f"heard {int(s // 3600)} h ago"


class Tunnel(BaseModel):
    """A WireGuard link between this box and one partner box, through the relay: its own interface (ehs-p…) on each
    side, one address each way, its own keys — nothing to do with the phone app's tunnel."""
    ROLES = [("hub", "This box invited"), ("joiner", "This box joined")]
    STATES = [("invite", "Waiting for the other box"), ("up", "In use"), ("closed", "Closed")]
    peer = models.ForeignKey(Peer, null=True, blank=True, on_delete=models.SET_NULL, related_name="tunnels")
    role = models.CharField(max_length=6, choices=ROLES)
    state = models.CharField(max_length=6, choices=STATES, default="invite")
    iface = models.CharField(max_length=15, unique=True)
    mine = models.GenericIPAddressField(protocol="IPv4")
    theirs = models.GenericIPAddressField(protocol="IPv4")
    key_enc = models.TextField(blank=True, help_text="This side's private key (to bring the link back up)")
    their_key = models.CharField(max_length=60)
    relay = models.JSONField(default=dict, blank=True, help_text="host, ports, the relay's name for the pair")
    endpoint = models.CharField(max_length=80, help_text="Where this side sends: the relay host:port")
    status = models.JSONField(default=dict, blank=True, help_text="Last handshake, traffic")

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.iface

    @property
    def key(self):
        return decrypt(self.key_enc)

    @key.setter
    def key(self, value):
        self.key_enc = encrypt(value) if value else ""


class Counter(models.Model):
    """Usage of one voucher or member, per box: {node_id: [seconds, bytes]} for every *other* box. This box's own
    part is what its counters say minus the others, so the hotspot and RADIUS code never need to know about it."""
    kind = models.CharField(max_length=8)                     # voucher · member
    obj = models.UUIDField()
    epoch = models.CharField(max_length=40, blank=True, help_text="Counting since (a renewal starts again)")
    slots = models.JSONField(default=dict)

    class Meta:
        unique_together = [("kind", "obj")]


class Gone(models.Model):
    """Something deleted here (or by a team member / partner), so the deletion travels like any other change."""
    kind = models.CharField(max_length=10)
    obj = models.UUIDField()
    key = models.CharField(max_length=80, blank=True, help_text="A voucher's code, a member's user name…")
    home = models.CharField(max_length=32, blank=True, help_text="The partner site it belonged to (blank: this site)")
    at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        indexes = [models.Index(fields=["at", "id"])]


class TeamEvent(BaseModel):
    KINDS = [("takeover", "Took over as main"), ("handback", "Handed back"), ("joined", "Joined"), ("left", "Left"),
             ("offline", "Went quiet"), ("online", "Came back"), ("recovered", "Got back what was missing"),
             ("drill", "Failover drill"), ("routers", "Routers re-pointed"), ("taptap", "TapTap link"),
             ("conflict", "Conflict"), ("sync", "Synced"), ("roam", "Code from a partner"), ("control", "Managed from another box"),
             ("app", "Web app")]
    kind = models.CharField(max_length=10, choices=KINDS)
    text = models.CharField(max_length=300)
    peer = models.ForeignKey(Peer, null=True, blank=True, on_delete=models.SET_NULL, related_name="events")
    detail = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created"]


def new_key():
    return secrets.token_urlsafe(32)


class AppCopy(BaseModel):
    """A web app that more than one box of the team has. Its id is the web app's own, everywhere. One box is its home:
    there it lives, its database is written there. The others keep a copy that follows it ("standby"), or one that also
    answers visitors ("shared"). `epoch` counts the moves: of two boxes that both say "it lives here", the higher is right."""
    ROLES = [("standby", "Ready to take over"), ("shared", "Works along, and ready to take over")]
    name = models.CharField(max_length=31)
    title = models.CharField(max_length=80, blank=True)
    icon = models.CharField(max_length=40, default="bi-box-seam")
    home = models.CharField(max_length=32, db_index=True)
    epoch = models.PositiveIntegerField(default=1)
    nodes = models.JSONField(default=dict, help_text="{node: standby | shared}, never the home itself")
    auto = models.BooleanField(default=True, help_text="Another box takes over by itself when the home is gone")
    secret_enc = models.TextField(blank=True, help_text="The database's copy role signs in with this")
    snap_enc = models.TextField(blank=True, help_text="Everything another box needs to run it, sealed")
    rev = models.CharField(max_length=20, blank=True, help_text="The home's version of that")
    have = models.CharField(max_length=40, blank=True, help_text="What is in place on this box")
    host_port = models.PositiveIntegerField(null=True, blank=True)
    ports = models.JSONField(default=dict, blank=True, help_text="{node: local port that leads to the app there}")
    state = models.JSONField(default=dict, blank=True)
    wish = models.JSONField(default=dict, blank=True, help_text="Asked by a person: {move: node} · {take: epoch}")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.title or self.name

    @property
    def secret(self):
        return decrypt(self.secret_enc)

    @secret.setter
    def secret(self, value):
        self.secret_enc = encrypt(value) if value else ""

    @property
    def snap(self):
        import json
        try:
            return json.loads(decrypt(self.snap_enc) or "{}")
        except ValueError:
            return {}

    @snap.setter
    def snap(self, value):
        import json
        self.snap_enc = encrypt(json.dumps(value)) if value else ""
