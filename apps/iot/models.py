"""
EasyHotSpot Sense — IoT gateways, sensors, access control, time attendance and automations on the box.

How the pieces fit:
  * A **Gateway** is one way the box hears things: an MQTT broker (Zigbee2MQTT, Tasmota, Shelly, ESPHome / Home
    Assistant discovery), a Hikvision or Dahua door controller / face terminal, ZKTeco attendance machines (push),
    Shelly over HTTP, a Tuya / Smart Life account, Modbus TCP or a webhook.  **ehs-iot** (manage.py ehs_iot) keeps
    one connection per gateway; push gateways (ZKTeco, webhooks) come in through the web server.
  * A **Thing** is one sensor, switch, lock, door, button or terminal, with its live state in canonical properties
    (catalog.py).  It belongs to an area, sits on a CCTV floor plan, and is watched by cameras — linked by hand or
    found from the floor plan (the cameras whose view covers it).
  * Like an alarm panel, every thing has a **zone** (entry, perimeter, inside, 24 hours, information): when it
    trips in an armed mode (the same Disarmed / Home / Away / Night as the CCTV) the box opens an **Incident** —
    the cameras that watch it come up live on every open screen and in the phone app, pictures are taken and sent.
  * **Automations** are flows drawn with drag and drop: WHEN something happens (a sensor, a camera event, a punch,
    a phone arriving, a time, a box alert) IF conditions hold THEN actions (show cameras, alert, siren, open a door,
    switch a light, arm, move a PTZ camera, wait, call a web address, ask the AI to look).
  * **Attendance**: people, shifts and punches from fingerprint / face / card terminals or a phone joining the
    office Wi-Fi — each punch with a picture from the camera that watches the terminal (no buddy punching).
"""
import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel

from .catalog import GATEWAY_CHOICES, KIND_CHOICES, KINDS, PUNCH_DIRS, PUNCH_METHODS, ZONE_MODES, ZONES

ARM_MODES = [("disarmed", "Disarmed"), ("home", "Home"), ("away", "Away"), ("night", "Night")]
LEVELS = [("info", "Information"), ("warning", "Warning"), ("critical", "Critical")]


def token():
    return secrets.token_urlsafe(18)


class IotSettings(SingletonModel):
    # the box's own MQTT broker (mosquitto)
    broker = models.BooleanField(default=True, verbose_name="Run the box's own MQTT broker (port 1883)")
    broker_user = models.CharField(max_length=40, default="ehs")
    broker_password_enc = models.TextField(blank=True, editable=False)
    broker_anonymous = models.BooleanField(default=False, verbose_name="Allow devices without a password",
                                           help_text="Only for old devices that cannot log in")
    zk_port = models.BooleanField(default=True, verbose_name="Attendance machines on port 8081 (ZKTeco default)")
    zk_online = models.BooleanField(default=False, verbose_name="Accept attendance machines over the internet",
                                    help_text="Opens port 8081 on the internet lines (machines in other offices)")
    zk_online_from = models.TextField(blank=True, verbose_name="Only from these public addresses",
                                      help_text="One per line (address or network); empty = any")
    zk_public_host = models.CharField(max_length=200, blank=True, verbose_name="The box's public address",
                                      help_text="Static IP or a dynamic-DNS name that reaches this box")
    zk_pair_until = models.DateTimeField(null=True, blank=True, editable=False)
    zk_pair_name = models.CharField(max_length=80, blank=True, editable=False)
    zk_pair_area = models.CharField(max_length=80, blank=True, editable=False)
    # arming when the CCTV module is off (otherwise the CCTV arm mode is used)
    arm_mode = models.CharField(max_length=10, choices=ARM_MODES, default="disarmed")
    arm_changed_at = models.DateTimeField(null=True, blank=True)
    arm_changed_by = models.CharField(max_length=120, blank=True)
    # incidents
    alert_channels = models.ManyToManyField("monitoring.AlertChannel", blank=True, related_name="+",
                                            help_text="Where incidents go (none chosen = every working channel)")
    send_pictures = models.BooleanField(default=True, verbose_name="Send camera pictures with incidents")
    popup = models.BooleanField(default=True, verbose_name="Bring the cameras up on every open screen")
    popup_sound = models.BooleanField(default=True, verbose_name="With a sound")
    takeover = models.BooleanField(default=False, verbose_name="Critical incidents fill the whole screen")
    cctv_events = models.BooleanField(default=True, verbose_name="Mark incidents on the CCTV timeline",
                                      help_text="An alarm on each camera: red on the timeline, in Events & search")
    incident_cooldown = models.PositiveIntegerField(default=60, verbose_name="Same thing: one incident per (s)")
    offline_minutes = models.PositiveIntegerField(default=120, verbose_name="A battery sensor is offline after (min)",
                                                  help_text="Silent for longer than this")
    # attendance
    presence = models.BooleanField(default=True, verbose_name="Clock people in when their phone joins the Wi-Fi")
    presence_away_minutes = models.PositiveIntegerField(default=20, verbose_name="Gone after (minutes unseen)")
    punch_photo = models.BooleanField(default=True, verbose_name="Take a picture with every punch",
                                      help_text="From the camera that watches the terminal")
    min_punch_gap = models.PositiveIntegerField(default=60, verbose_name="Ignore repeated punches within (s)")
    daily_report = models.BooleanField(default=False, verbose_name="Send the attendance of the day")
    daily_report_at = models.TimeField(default="10:00")
    # housekeeping
    keep_readings_days = models.PositiveIntegerField(default=30, verbose_name="Keep sensor history (days)")
    keep_punches_days = models.PositiveIntegerField(default=730, verbose_name="Keep punches (days)")
    latitude = models.FloatField(null=True, blank=True, help_text="For sunrise / sunset in automations")
    longitude = models.FloatField(null=True, blank=True)

    class Meta:
        verbose_name = "IoT settings"

    def __str__(self):
        return "IoT settings"

    def broker_password(self):
        from apps.devices.models import decrypt, encrypt
        if not self.broker_password_enc:
            self.broker_password_enc = encrypt(secrets.token_urlsafe(16))
            if self.pk:
                IotSettings.objects.filter(pk=self.pk).update(broker_password_enc=self.broker_password_enc)
        return decrypt(self.broker_password_enc)


class Gateway(BaseModel):
    STATUS = [("ok", "Connected"), ("error", "Error"), ("starting", "Starting"), ("off", "Turned off"),
              ("waiting", "Waiting for the device")]
    name = models.CharField(max_length=80)
    kind = models.CharField(max_length=12, choices=GATEWAY_CHOICES)
    enabled = models.BooleanField(default=True)
    host = models.CharField(max_length=200, blank=True, help_text="Address (empty for the box's own broker)")
    port = models.PositiveIntegerField(null=True, blank=True)
    username = models.CharField(max_length=120, blank=True)
    password_enc = models.TextField(blank=True, editable=False)
    config = models.JSONField(default=dict, blank=True, help_text="Kind-specific settings")
    token = models.CharField(max_length=40, default=token, unique=True, editable=False,
                             help_text="For webhooks: part of the address")
    status = models.CharField(max_length=8, choices=STATUS, default="starting")
    status_note = models.CharField(max_length=300, blank=True)
    last_seen = models.DateTimeField(null=True, blank=True)
    heard = models.JSONField(default=dict, blank=True, help_text="Topics / sources heard lately (for adoption)")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def set_password(self, pw):
        from apps.devices.models import encrypt
        self.password_enc = encrypt(pw) if pw else ""

    def get_password(self):
        from apps.devices.models import decrypt
        return decrypt(self.password_enc) if self.password_enc else ""

    def cfg(self, key, default=None):
        return (self.config or {}).get(key, default)


class Thing(BaseModel):
    """One sensor, switch, lock, door, button, meter or terminal."""
    gateway = models.ForeignKey(Gateway, null=True, blank=True, on_delete=models.SET_NULL, related_name="things")
    ext_id = models.CharField(max_length=160, blank=True, help_text="Its id on the gateway (topic, serial, DP id…)")
    name = models.CharField(max_length=80)
    kind = models.CharField(max_length=12, choices=KIND_CHOICES, default="sensor")
    area = models.CharField(max_length=80, blank=True, help_text="Room or place, e.g. Main gate, Server room")
    enabled = models.BooleanField(default=True)
    reviewed = models.BooleanField(default=True, help_text="False: found by itself, waiting to be named")
    zone = models.CharField(max_length=10, choices=ZONES, default="info")
    arm_modes = models.JSONField(default=list, blank=True, help_text="Modes in which it alarms (empty = by its zone)")
    bypass_until = models.DateTimeField(null=True, blank=True, help_text="Ignored as an alarm until then")
    chime = models.BooleanField(default=False, help_text="A soft sound on open screens when it opens, even disarmed")
    cameras = models.ManyToManyField("cctv.Camera", blank=True, related_name="iot_things",
                                     help_text="Cameras that watch it (empty = found from the floor plan / area)")
    ptz_preset = models.CharField(max_length=40, blank=True, help_text="Turn PTZ cameras to this preset on an alarm")
    plan = models.ForeignKey("cctv.FloorPlan", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    plan_x = models.FloatField(null=True, blank=True)
    plan_y = models.FloatField(null=True, blank=True)
    config = models.JSONField(default=dict, blank=True, help_text="How to read / command it on its gateway")
    state = models.JSONField(default=dict, blank=True)
    since = models.JSONField(default=dict, blank=True, help_text="When each property last changed")
    info = models.JSONField(default=dict, blank=True, help_text="Maker, model, firmware, address")
    last_seen = models.DateTimeField(null=True, blank=True)
    alarm_active = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ["area", "name"]
        unique_together = [("gateway", "ext_id")]

    def __str__(self):
        return self.name

    @property
    def icon(self):
        return KINDS.get(self.kind, KINDS["sensor"])["icon"]

    def modes(self):
        return self.arm_modes or ZONE_MODES.get(self.zone, [])

    def armed(self, mode):
        if not self.enabled or self.zone == "info":
            return False
        if self.bypass_until and self.bypass_until > timezone.now():
            return False
        return mode in self.modes()

    def online(self):
        if self.state.get("online") is False:
            return False
        if not self.last_seen:
            return None
        mins = IotSettings.get().offline_minutes
        return (timezone.now() - self.last_seen).total_seconds() < max(5, mins) * 60


class Reading(models.Model):
    """History of what a thing reported (changes, and numbers at most once a minute)."""
    id = models.BigAutoField(primary_key=True)
    thing = models.ForeignKey(Thing, on_delete=models.CASCADE, related_name="readings")
    at = models.DateTimeField(default=timezone.now, db_index=True)
    prop = models.CharField(max_length=30)
    value = models.JSONField(null=True)

    class Meta:
        ordering = ["-at"]
        indexes = [models.Index(fields=["thing", "prop", "at"])]


class Incident(BaseModel):
    """Something a person must see: the cameras come up, pictures are taken and sent."""
    title = models.CharField(max_length=200)
    detail = models.TextField(blank=True)
    level = models.CharField(max_length=8, choices=LEVELS, default="critical")
    source = models.CharField(max_length=20, default="thing", help_text="thing | rule | cctv | attendance | manual")
    thing = models.ForeignKey(Thing, null=True, blank=True, on_delete=models.SET_NULL, related_name="incidents")
    rule = models.ForeignKey("Rule", null=True, blank=True, on_delete=models.SET_NULL, related_name="incidents")
    area = models.CharField(max_length=80, blank=True)
    cameras = models.ManyToManyField("cctv.Camera", blank=True, related_name="iot_incidents")
    cctv_events = models.JSONField(default=list, blank=True, help_text="CCTV events made for it (with pictures)")
    takeover = models.BooleanField(default=False)
    popup = models.BooleanField(default=True)
    sound = models.BooleanField(default=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.CharField(max_length=120, blank=True)
    note = models.TextField(blank=True)
    delivered = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-created"]
        indexes = [models.Index(fields=["acknowledged_at", "created"])]

    def __str__(self):
        return self.title


class Rule(BaseModel):
    """An automation: a flow of nodes (when → if → then) drawn in the editor."""
    name = models.CharField(max_length=120)
    description = models.CharField(max_length=300, blank=True)
    enabled = models.BooleanField(default=True)
    graph = models.JSONField(default=dict, blank=True, help_text="{nodes: [...], edges: [...]}")
    cooldown = models.PositiveIntegerField(default=30, help_text="Not again within (s) for the same thing")
    recipe = models.CharField(max_length=40, blank=True)
    runs = models.PositiveIntegerField(default=0, editable=False)
    last_run = models.DateTimeField(null=True, blank=True, editable=False)
    last_error = models.CharField(max_length=300, blank=True, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class RuleRun(models.Model):
    id = models.BigAutoField(primary_key=True)
    rule = models.ForeignKey(Rule, on_delete=models.CASCADE, related_name="history")
    at = models.DateTimeField(default=timezone.now, db_index=True)
    trigger = models.CharField(max_length=200, blank=True)
    trace = models.JSONField(default=list, blank=True)
    ok = models.BooleanField(default=True)
    test = models.BooleanField(default=False)

    class Meta:
        ordering = ["-at"]


class PendingStep(models.Model):
    """A flow that waits: a "wait" node, or a trigger that must hold for N seconds ("door open for 2 minutes")."""
    id = models.BigAutoField(primary_key=True)
    rule = models.ForeignKey(Rule, on_delete=models.CASCADE, related_name="pending")
    run = models.ForeignKey(RuleRun, null=True, on_delete=models.SET_NULL, related_name="+")
    due = models.DateTimeField(db_index=True)
    node = models.CharField(max_length=40, help_text="The node to go on from")
    confirm = models.BooleanField(default=False, help_text="Check the trigger still holds before going on")
    ctx = models.JSONField(default=dict)
    key = models.CharField(max_length=120, blank=True, db_index=True)

    class Meta:
        ordering = ["due"]


# ------------------------------------------------------------------ attendance
class Shift(BaseModel):
    name = models.CharField(max_length=60)
    start = models.TimeField(default="08:00")
    end = models.TimeField(default="17:00")
    grace_minutes = models.PositiveSmallIntegerField(default=10, verbose_name="Late after (minutes)")
    days = models.JSONField(default=list, blank=True, help_text="0 = Monday … 6 = Sunday (empty = Mon–Fri)")
    break_minutes = models.PositiveSmallIntegerField(default=60)
    is_default = models.BooleanField(default=False)

    class Meta:
        ordering = ["-is_default", "start", "name"]

    def __str__(self):
        return self.name

    def workdays(self):
        return self.days or [0, 1, 2, 3, 4]


class Person(BaseModel):
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=30, blank=True, verbose_name="Staff number")
    department = models.CharField(max_length=80, blank=True)
    pin = models.CharField(max_length=24, blank=True, db_index=True, verbose_name="User ID on the terminals")
    card = models.CharField(max_length=30, blank=True, verbose_name="Card number")
    phones = models.TextField(blank=True, help_text="MAC addresses of their phones, one per line (Wi-Fi presence)")
    shift = models.ForeignKey(Shift, null=True, blank=True, on_delete=models.SET_NULL, related_name="people")
    email = models.EmailField(blank=True)
    active = models.BooleanField(default=True)
    vip = models.BooleanField(default=False, help_text="Tell me when they arrive / leave")
    present = models.BooleanField(default=False, editable=False)
    present_since = models.DateTimeField(null=True, blank=True, editable=False)
    last_seen = models.DateTimeField(null=True, blank=True, editable=False)
    synced = models.JSONField(default=dict, blank=True, editable=False, help_text="Terminals it was sent to")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def macs(self):
        out = []
        for line in (self.phones or "").replace(",", "\n").splitlines():
            m = line.strip().lower().replace("-", ":")
            if len(m) == 17:
                out.append(m)
        return out


class Punch(BaseModel):
    person = models.ForeignKey(Person, null=True, blank=True, on_delete=models.SET_NULL, related_name="punches")
    pin = models.CharField(max_length=24, blank=True, help_text="As the terminal sent it")
    thing = models.ForeignKey(Thing, null=True, blank=True, on_delete=models.SET_NULL, related_name="punches")
    at = models.DateTimeField(db_index=True)
    direction = models.CharField(max_length=10, choices=PUNCH_DIRS, default="auto")
    method = models.CharField(max_length=8, choices=PUNCH_METHODS, default="other")
    granted = models.BooleanField(default=True)
    camera = models.ForeignKey("cctv.Camera", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    cctv_event = models.CharField(max_length=40, blank=True, help_text="CCTV event with the picture")
    note = models.CharField(max_length=200, blank=True)
    raw = models.CharField(max_length=300, blank=True)
    by = models.CharField(max_length=120, blank=True, help_text="Who entered or corrected it")

    class Meta:
        ordering = ["-at"]
        indexes = [models.Index(fields=["person", "at"])]

    def __str__(self):
        return f"{self.person or self.pin} {self.at:%Y-%m-%d %H:%M}"


class TerminalCommand(models.Model):
    """Commands waiting for an attendance machine (it asks for them every few seconds)."""
    id = models.BigAutoField(primary_key=True)
    thing = models.ForeignKey(Thing, on_delete=models.CASCADE, related_name="commands")
    command = models.TextField()
    created = models.DateTimeField(default=timezone.now)
    sent_at = models.DateTimeField(null=True, blank=True)
    done_at = models.DateTimeField(null=True, blank=True)
    result = models.CharField(max_length=60, blank=True)

    class Meta:
        ordering = ["id"]
