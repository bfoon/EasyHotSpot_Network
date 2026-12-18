"""MikroTik controller: EasyHotSpot as the brain of MikroTik hotspots on its LAN.

The MikroTik keeps doing the work it is good at (wireless, switching, the hotspot itself); the box decides
who may log in, for how long and how fast (RADIUS), records every session (accounting), and reads the
router's health with one light API call a minute.  TapTap talks to the box only — one link for both.
"""
import secrets

from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel


def _secret():
    return secrets.token_urlsafe(18)


class MikroTik(BaseModel):
    MODES = [("hotspot", "Hotspot brain — logins, time, speed and sales come from EasyHotSpot"),
             ("monitor", "Watch only — health and users, no changes on the router")]
    name = models.CharField(max_length=60)
    host = models.GenericIPAddressField(protocol="IPv4", help_text="The router's address on this LAN")
    api_port = models.PositiveIntegerField(default=8728)
    use_ssl = models.BooleanField(default=False, help_text="API over TLS (port 8729, needs a certificate on the router)")
    username = models.CharField(max_length=60, default="easyhotspot")
    password = models.CharField(max_length=128, blank=True)
    mode = models.CharField(max_length=8, choices=MODES, default="hotspot")
    enabled = models.BooleanField(default=True)
    radius_secret = models.CharField(max_length=64, default=_secret)
    nas_ip = models.GenericIPAddressField(protocol="IPv4", null=True, blank=True,
                                          help_text="Only if RADIUS comes from another address than the one above")
    hotspot_profile = models.CharField(max_length=60, blank=True,
                                       help_text="Hotspot server profile to connect (empty = every profile)")
    box_address = models.GenericIPAddressField(protocol="IPv4", null=True, blank=True,
                                               help_text="This box's address as the router sees it (found automatically)")
    login_page = models.BooleanField(default=False, help_text="Customers see EasyHotSpot's login page")
    # Where this router's customer pages come from (services/portal.py): the router's own hotspot folder, left as
    # it is; the box's portal, live (the router only hands its customers over to the box); or a copy of the box's
    # portal uploaded into the router's hotspot folder (by hand, or automatically whenever it changes).
    PORTAL_SOURCES = [("router", "The router's own page"), ("box", "The box's portal, live"),
                      ("copy", "A copy of the box's portal on the router")]
    PORTAL_PICKS = [("box", "Whatever customers see on the box"), ("ehs", "EasyHotSpot's page"), ("design", "A design")]
    portal_source = models.CharField(max_length=6, choices=PORTAL_SOURCES, default="router")
    portal_pick = models.CharField(max_length=6, choices=PORTAL_PICKS, default="box")
    portal_design = models.ForeignKey("hotspot.PortalDesign", null=True, blank=True, on_delete=models.SET_NULL,
                                      related_name="+")
    portal_auto = models.BooleanField(default=True, help_text="Upload the latest portal automatically whenever it changes on "
                                                              "the box (TapTap updated it, another design was picked, prices)")
    portal_guard = models.BooleanField(default=True, help_text="Check the router's hotspot folder and put the box's portal "
                                                               "back if something else replaced it")
    portal_state = models.JSONField(default=dict, blank=True, help_text="What the box last copied, and when")
    # what the router said last
    status = models.CharField(max_length=10, default="new")       # new · online · offline · error
    error = models.CharField(max_length=300, blank=True)
    identity = models.CharField(max_length=80, blank=True)
    version = models.CharField(max_length=40, blank=True)
    board = models.CharField(max_length=60, blank=True)
    uptime = models.CharField(max_length=40, blank=True)
    cpu = models.PositiveSmallIntegerField(default=0)
    mem = models.PositiveSmallIntegerField(default=0)
    temperature = models.FloatField(null=True, blank=True)
    hotspot_users = models.PositiveIntegerField(default=0)
    last_seen = models.DateTimeField(null=True, blank=True)
    last_radius = models.DateTimeField(null=True, blank=True)
    setup = models.JSONField(default=dict, blank=True, help_text="What EasyHotSpot changed on the router (for undo)")
    # protection & visibility
    wan_interface = models.CharField(max_length=60, blank=True,
                                     help_text="The router's internet side (found from the default route when empty)")
    shield = models.JSONField(default=dict, blank=True, help_text="Shield options for this router")
    shield_on = models.BooleanField(default=False)
    shield_stats = models.JSONField(default=dict, blank=True, help_text="Rule counters read from the router")
    vouchers = models.JSONField(default=dict, blank=True,
                                help_text="Where this router's vouchers live and who checks them (see services/vouchers.py)")
    flows_on = models.BooleanField(default=False, help_text="Router sends Traffic Flow (NetFlow) to this box")
    last_flow = models.DateTimeField(null=True, blank=True)
    security = models.JSONField(default=dict, blank=True, help_text="Last security check: score, findings")
    balance = models.JSONField(default=dict, blank=True, help_text="Load balancing set up from the box")
    balance_state = models.JSONField(default=dict, blank=True, help_text="Load balancing: last test, gateways seen")
    # configuration versions: every change to the router's configuration becomes a commit on the box's git service
    ssh_port = models.PositiveIntegerField(default=22, help_text="SSH on the router (reads /export, puts versions back)")
    versions_on = models.BooleanField(default=True, help_text="Keep every version of the router's configuration")
    versions_backup = models.BooleanField(default=True, help_text="Also keep the router's own .backup file with each "
                                                                  "version (exact restore on the same router)")
    versions = models.JSONField(default=dict, blank=True, help_text="Versions: repository, last version, change watch")

    class Meta:
        ordering = ["name"]

    def save(self, *args, **kwargs):
        # what a router said can be long (a whole traceback line): the card keeps the first 300 characters
        self.error = (self.error or "")[:self._meta.get_field("error").max_length]
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name

    @property
    def radius_from(self):
        return self.nas_ip or self.host

    @property
    def connected(self):
        return bool(self.setup.get("radius"))

    @property
    def online(self):
        return self.status == "online" and self.last_seen and (timezone.now() - self.last_seen).total_seconds() < 300

    def taptap_held(self):
        """TapTap's changes waiting for the owner on this router (apps/taptap/handoff.py)."""
        try:
            return self.taptap_handoffs.filter(status="held").count()
        except Exception:                                   # noqa: BLE001
            return 0


class RadiusEvent(models.Model):
    """The last few hundred RADIUS conversations, for the router page ("why was this code refused?")."""
    KINDS = [("auth", "Login"), ("acct", "Usage"), ("coa", "Change"), ("dm", "Disconnect"), ("drop", "Ignored")]
    created = models.DateTimeField(default=timezone.now, db_index=True)
    router = models.ForeignKey(MikroTik, null=True, blank=True, on_delete=models.CASCADE, related_name="events")
    kind = models.CharField(max_length=4, choices=KINDS)
    user = models.CharField(max_length=64, blank=True)
    mac = models.CharField(max_length=17, blank=True)
    ip = models.CharField(max_length=15, blank=True)
    ok = models.BooleanField(default=True)
    detail = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-created"]


class FlowStat(models.Model):
    """Traffic Flow (NetFlow) from a router, summed per minute — top entries only, kept 2 days."""
    KINDS = [("total", "Total"), ("client", "Local device"), ("remote", "Internet address"), ("app", "Service / port"),
             ("iface", "Interface")]
    router = models.ForeignKey(MikroTik, on_delete=models.CASCADE, related_name="flows")
    minute = models.DateTimeField(db_index=True)
    kind = models.CharField(max_length=6, choices=KINDS)
    key = models.CharField(max_length=64)
    bytes = models.BigIntegerField(default=0)
    packets = models.BigIntegerField(default=0)
    flows = models.PositiveIntegerField(default=0)

    class Meta:
        indexes = [models.Index(fields=["router", "kind", "minute"])]



class RouterChange(BaseModel):
    """A fix the box made on a router (security check, load balancing), with what undoes it."""
    router = models.ForeignKey(MikroTik, on_delete=models.CASCADE, related_name="changes")
    key = models.CharField(max_length=120)
    title = models.CharField(max_length=200)
    by = models.CharField(max_length=60, default="admin")
    ops = models.JSONField(default=list, blank=True)
    cli = models.JSONField(default=list, blank=True)
    undo_ops = models.JSONField(default=list, blank=True)
    undone_at = models.DateTimeField(null=True, blank=True)
    undone_by = models.CharField(max_length=60, blank=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.title


class VoucherCounter(BaseModel):
    """What a router's own counters say about a code (its /ip hotspot user uptime and bytes).

    The box hears about logins through accounting and by reading the router's active list every minute; this
    ledger catches what it can still miss — a login shorter than a minute, use while the box couldn't reach the
    router, a copy a restored configuration brought along.  counted_* only grows (a copy that starts from zero
    again — re-created, a new router — adds to it, it never takes away); what the router counted beyond the
    box's own accounting for that router is added to the code once (raised_*)."""
    voucher = models.ForeignKey("hotspot.Voucher", on_delete=models.CASCADE, related_name="router_counters")
    router = models.ForeignKey(MikroTik, on_delete=models.CASCADE, related_name="voucher_counters")
    uptime = models.PositiveIntegerField(default=0, help_text="The copy's counter when last read")
    nbytes = models.BigIntegerField(default=0)
    counted_uptime = models.PositiveIntegerField(default=0, help_text="All the router counted since the box watches")
    counted_bytes = models.BigIntegerField(default=0)
    acct_base_uptime = models.PositiveIntegerField(default=0, help_text="The box's own records then")
    acct_base_bytes = models.BigIntegerField(default=0)
    raised_uptime = models.PositiveIntegerField(default=0, help_text="Added to the code by the guard")
    raised_bytes = models.BigIntegerField(default=0)
    seen_at = models.DateTimeField(null=True, blank=True)
    waiting = models.BooleanField(default=False, help_text="Counted while online: compared with the box's records "
                                                           "once the user has logged off")
    stale = models.BooleanField(default=False, help_text="The code was given again as new: the old copy on this "
                                                         "router goes, its counters don't count")

    class Meta:
        unique_together = [("voucher", "router")]


class ConfigJob(BaseModel):
    """Putting a version of a configuration on a router: a rollback, or a push from another router.

    `apply` changes only what differs (no reboot) and leaves a 5-minute safety switch on the router that puts the
    old configuration back by itself if the box cannot reach the router afterwards; `exact` loads the router's own
    .backup file of that version (same router, reboots); `load` resets the router and loads the export (reboots)."""
    MODES = [("apply", "Change only what differs (no reboot)"), ("exact", "Put back exactly (router's own backup, reboots)"),
             ("load", "Reset and load this version (reboots)"), ("script", "Settings from the Configure tab")]
    STATES = [("queued", "Waiting"), ("running", "Working"), ("watching", "Safety switch on"), ("done", "Done"),
              ("reverted", "Put back by the safety switch"), ("failed", "Failed")]
    router = models.ForeignKey(MikroTik, on_delete=models.CASCADE, related_name="config_jobs")
    source = models.ForeignKey(MikroTik, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                               help_text="Whose version (empty = the router's own)")
    repo = models.CharField(max_length=60)
    sha = models.CharField(max_length=40)
    mode = models.CharField(max_length=6, choices=MODES, default="apply")
    title = models.CharField(max_length=200, blank=True, help_text="What a Configure-tab job does, in words")
    sections = models.JSONField(default=list, blank=True, help_text="Only these sections (empty = all that differ)")
    mapping = models.JSONField(default=dict, blank=True, help_text="Interface names: source → this router")
    state = models.CharField(max_length=9, choices=STATES, default="queued")
    by = models.CharField(max_length=60, default="admin")
    log = models.TextField(blank=True)
    script = models.TextField(blank=True, help_text="What was sent to the router")
    finished = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return f"{self.get_mode_display()} {self.sha[:8]} → {self.router}"

    def say(self, text, save=True):
        stamp = timezone.localtime().strftime("%H:%M:%S")
        self.log = (self.log + f"{stamp}  {text}\n")[-20000:]
        if save:
            self.save(update_fields=["log", "updated"])


class LoginRoute(BaseModel):
    """A short name customers type on the Wi-Fi (login.wifi, buy.wifi …) and where the box sends them.

    Every MikroTik the box serves answers these names with the box's address (/ip dns static, kept by
    portal_doctor.login_names); the box then looks at the name the phone asked for (services/login_routes.py):
      portal  the captive page — the box's live portal for that router's customers (the box's own for its own)
      url     a web page: TapTap's online sign-in or shop (TapTap's /p/a/<key>/ forward), or any https:// page.
              The router's login address goes along, so TapTap's page signs the phone in through the router.
    Names TapTap sends (its Login addresses and the Friendly login page address) are recorded here by themselves;
    names added on the box are the box's own and TapTap never removes them."""
    GO = [("portal", "The captive page (served by the box)"), ("url", "A web page (TapTap online sign-in, shop …)")]
    SOURCES = [("taptap", "From TapTap"), ("box", "Added on the box")]
    name = models.CharField(max_length=60, unique=True)
    go = models.CharField(max_length=6, choices=GO, default="portal")
    url = models.URLField(max_length=400, blank=True)
    source = models.CharField(max_length=6, choices=SOURCES, default="box")
    active = models.BooleanField(default=True)
    opens = models.PositiveIntegerField(default=0)
    last_open = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} → {self.url if self.go == 'url' and self.url else 'captive page'}"
