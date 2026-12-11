"""
EasyHotSpot CCTV — an IP video recorder (NVR) on the box.

How the pieces fit:
  * A **Camera** is any IP camera, NVR/DVR channel, USB webcam or stream: ONVIF (any brand), RTSP, HTTP/MJPEG, RTMP,
    HLS, or a source go2rtc understands (Tapo, Dahua DVRIP, Hikvision ISAPI, …).  Its password is stored encrypted.
  * **ehs-nvr** (manage.py ehs_nvr) runs the cameras: one go2rtc restream per camera (live view in the browser and
    the phone, one connection to the camera), one ffmpeg recorder writing short MP4 segments, and one detector
    reading the small stream: motion inside zones, line crossing, loitering, tamper, loud sounds, and — when the
    smart-detection pack is there — people, vehicles and animals with their colours.
  * A **Recording** is one segment on a **Storage** pool (the box's disk, a USB or internal disk, a NAS / Windows
    share or NFS).  Every segment is hashed and chained to the one before it (HMAC with the box's key), so an
    edited, removed or inserted file shows up when the recordings are verified — evidence that holds up.
  * An **Event** is what happened (motion, a person in a red shirt at the gate, a line crossed…), with a snapshot,
    a crop of the object and searchable attributes.  When the camera is **armed** an event becomes an **alarm**:
    alert channels, the phone app, a siren or light on the camera.
  * **Floor plans** show where each camera is and what it sees; **Cases** collect evidence exhibits with a
    tamper-evident chain of custody, a PDF report and a verifiable package.
"""
import hashlib
import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel

ARM_MODES = [("disarmed", "Disarmed"), ("home", "Home (perimeter)"), ("away", "Away (everything)"),
             ("night", "Night")]
RECORD_MODES = [("continuous", "Always (24/7)"), ("motion", "When there is motion"),
                ("events", "Only events that matter (people, vehicles, lines, zones)"),
                ("schedule", "By schedule (always in the hours you choose, motion otherwise)"), ("off", "Live only")]
EVENT_KINDS = [("motion", "Motion"), ("person", "Person"), ("vehicle", "Vehicle"), ("animal", "Animal"),
               ("line", "Line crossed"), ("loiter", "Loitering"), ("zone", "Entered a zone"),
               ("tamper", "Camera covered / moved"), ("sound", "Loud sound"), ("offline", "Camera offline"),
               ("online", "Camera back online"), ("bookmark", "Bookmark"), ("manual", "Manual alarm")]
ALARMABLE = ["motion", "person", "vehicle", "animal", "line", "loiter", "zone", "tamper", "sound", "offline"]
DEFAULT_ALARM_ON = ["person", "vehicle", "line", "loiter", "zone", "tamper", "offline"]


def short_id():
    return secrets.token_hex(3)


class CctvSettings(SingletonModel):
    ENGINES = [("auto", "Automatic — go2rtc when installed, direct otherwise"), ("go2rtc", "go2rtc restream"),
               ("direct", "Direct to the cameras")]
    DETECTORS = [("auto", "Best available (AI model › people finder › motion)"), ("dnn", "AI model"),
                 ("hog", "People finder (built in)"), ("motion", "Motion only")]
    CAPTIONS = [("off", "Off"), ("alarms", "Alarms only"), ("objects", "Every person / vehicle event")]
    arm_mode = models.CharField(max_length=10, choices=ARM_MODES, default="disarmed")
    arm_until = models.DateTimeField(null=True, blank=True, help_text="A manual mode lasts until then; the "
                                                                       "schedule takes over afterwards")
    arm_changed_at = models.DateTimeField(null=True, blank=True)
    arm_changed_by = models.CharField(max_length=120, blank=True)
    arm_pin_hash = models.CharField(max_length=128, blank=True, help_text="PIN asked to disarm (empty = none)")
    pre_seconds = models.PositiveSmallIntegerField(default=5, verbose_name="Keep before an event (s)")
    post_seconds = models.PositiveSmallIntegerField(default=10, verbose_name="Keep after an event (s)")
    segment_seconds = models.PositiveSmallIntegerField(default=60, verbose_name="Recording file length (s)")
    detect_fps = models.PositiveSmallIntegerField(default=4, verbose_name="Frames analysed per second")
    detect_width = models.PositiveSmallIntegerField(default=480, verbose_name="Analysis width (pixels)")
    engine = models.CharField(max_length=8, choices=ENGINES, default="auto")
    webrtc = models.BooleanField(default=True, verbose_name="Lowest-delay live view (WebRTC, UDP 8555)")
    detector = models.CharField(max_length=8, choices=DETECTORS, default="auto")
    min_confidence = models.FloatField(default=0.45, verbose_name="Smallest confidence for people / vehicles")
    latitude = models.FloatField(null=True, blank=True, help_text="For night vision at sunset / sunrise")
    longitude = models.FloatField(null=True, blank=True)
    alert_channels = models.ManyToManyField("monitoring.AlertChannel", blank=True, related_name="+",
                                            help_text="Where alarms go (none chosen = every working channel)")
    alert_snapshot = models.BooleanField(default=True, verbose_name="Send the picture with each alarm")
    alarm_cooldown = models.PositiveIntegerField(default=60, verbose_name="Same camera, same kind: one alarm per (s)")
    browser_sound = models.BooleanField(default=True, verbose_name="Sound and pop-up in open CCTV pages")
    ai_captions = models.CharField(max_length=8, choices=CAPTIONS, default="off",
                                   verbose_name="Describe events with the AI assistant")
    ai_daily_limit = models.PositiveIntegerField(default=200, verbose_name="AI descriptions per day")
    ai_used_today = models.PositiveIntegerField(default=0, editable=False)
    ai_day = models.DateField(null=True, blank=True, editable=False)
    privacy_burn = models.BooleanField(default=False, verbose_name="Burn privacy masks into the recordings",
                                       help_text="Re-encodes the video of cameras with privacy areas (uses CPU)")
    keep_events_days = models.PositiveIntegerField(default=90, verbose_name="Keep events and their pictures (days)")
    org_name = models.CharField(max_length=120, blank=True, verbose_name="Organisation (evidence reports)")
    evidence_note = models.TextField(blank=True, verbose_name="Text at the end of every evidence report")
    integrity_key_salt = models.CharField(max_length=32, default=short_id, editable=False)

    class Meta:
        verbose_name = "CCTV settings"

    def __str__(self):
        return "CCTV settings"

    def chain_key(self):
        return hashlib.sha256(f"ehs-cctv-chain:{settings.SECRET_KEY}:{self.integrity_key_salt}".encode()).digest()


class Storage(BaseModel):
    KIND = [("local", "Folder on the box"), ("disk", "USB / internal disk"), ("smb", "NAS / Windows share (SMB)"),
            ("nfs", "NFS share"), ("files", "A File-server drive")]
    STATUS = [("ok", "Working"), ("missing", "Not reachable"), ("full", "Full"), ("retired", "Retired")]
    name = models.CharField(max_length=60)
    kind = models.CharField(max_length=6, choices=KIND, default="local")
    path = models.CharField(max_length=300, help_text="Where it is mounted on the box")
    source = models.CharField(max_length=300, blank=True)
    slug = models.SlugField(max_length=30, blank=True)
    is_default = models.BooleanField(default=False)
    reserve_gb = models.PositiveIntegerField(default=5, verbose_name="Always leave free (GB)")
    max_pct = models.PositiveSmallIntegerField(default=95, verbose_name="Overwrite the oldest above (% full)")
    status = models.CharField(max_length=8, choices=STATUS, default="ok")
    status_note = models.CharField(max_length=200, blank=True)
    checked_at = models.DateTimeField(null=True, blank=True)
    health = models.JSONField(default=dict, blank=True)
    color = models.CharField(max_length=9, default="#0c4da2")

    class Meta:
        ordering = ["-is_default", "name"]

    def __str__(self):
        return self.name

    @property
    def root(self):
        from pathlib import Path
        return Path(self.path) / "ehs-cctv"


class Camera(BaseModel):
    SOURCE = [("onvif", "ONVIF (any brand)"), ("brand", "Brand preset"), ("rtsp", "RTSP address"),
              ("http", "HTTP / MJPEG / HLS / RTMP"), ("go2rtc", "Special source (go2rtc)"), ("usb", "USB camera"),
              ("nvr", "NVR / DVR channel")]
    STATUS = [("online", "Online"), ("offline", "Offline"), ("starting", "Starting"), ("disabled", "Disabled"),
              ("unknown", "Unknown")]
    NIGHT = [("auto", "Automatic (camera decides)"), ("day", "Off — colour"), ("night", "On — infrared"),
             ("schedule", "Sunset to sunrise"), ("hours", "Between set hours")]
    slug = models.CharField(max_length=12, unique=True, default=short_id, editable=False)
    name = models.CharField(max_length=80)
    location = models.CharField(max_length=80, blank=True, help_text="Group on the live wall, e.g. Outside")
    enabled = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    # how to reach it
    source = models.CharField(max_length=8, choices=SOURCE, default="onvif")
    brand = models.CharField(max_length=24, blank=True, default="onvif")
    host = models.CharField(max_length=120, blank=True)
    http_port = models.PositiveIntegerField(default=80)
    rtsp_port = models.PositiveIntegerField(default=554)
    onvif_port = models.PositiveIntegerField(default=80)
    channel = models.PositiveSmallIntegerField(default=1)
    username = models.CharField(max_length=80, blank=True)
    password_enc = models.TextField(blank=True, editable=False)
    main_url = models.CharField(max_length=500, blank=True, help_text="Main (recording) stream")
    sub_url = models.CharField(max_length=500, blank=True, help_text="Small stream for analysis and the grid")
    snapshot_url = models.CharField(max_length=500, blank=True)
    onvif = models.JSONField(default=dict, blank=True, help_text="Profiles and service addresses found by ONVIF")
    caps = models.JSONField(default=dict, blank=True, help_text="ptz, ir, audio_in, audio_out, relay, light, siren")
    info = models.JSONField(default=dict, blank=True, help_text="Maker, model, firmware, serial, MAC, codecs")
    device = models.ForeignKey("devices.Device", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # recording
    record_mode = models.CharField(max_length=10, choices=RECORD_MODES, default="motion")
    record_hours = models.JSONField(default=list, blank=True, help_text="7 × 24 booleans: always record then")
    record_audio = models.BooleanField(default=True, help_text="When the camera sends sound")
    storage = models.ForeignKey(Storage, null=True, blank=True, on_delete=models.SET_NULL, related_name="cameras")
    keep_days = models.PositiveIntegerField(default=30, verbose_name="Keep recordings (days)",
                                            help_text="0 = until the storage is full")
    keep_event_days = models.PositiveIntegerField(default=60, verbose_name="Keep event recordings (days)")
    rotate = models.PositiveSmallIntegerField(default=0, choices=[(0, "0°"), (90, "90°"), (180, "180°"), (270, "270°")])
    # analysis
    detect = models.BooleanField(default=True, verbose_name="Analyse the picture")
    sensitivity = models.PositiveSmallIntegerField(default=6, help_text="1 (only big changes) … 10 (everything)")
    min_area = models.FloatField(default=0.004, help_text="Smallest moving area (share of the picture)")
    look_for = models.JSONField(default=list, blank=True, help_text="Kinds to look for: person, vehicle, animal")
    detect_sound = models.BooleanField(default=False)
    sound_db = models.FloatField(default=-20.0, verbose_name="Loud sound above (dBFS)")
    # night vision
    night_mode = models.CharField(max_length=8, choices=NIGHT, default="auto")
    night_from = models.TimeField(null=True, blank=True)
    night_to = models.TimeField(null=True, blank=True)
    night_state = models.CharField(max_length=8, blank=True, help_text="What the box last set")
    ir_light = models.CharField(max_length=4, default="auto", choices=[("auto", "Auto"), ("on", "On"), ("off", "Off")])
    # alarms
    arm_modes = models.JSONField(default=list, blank=True, help_text="Arm modes in which this camera raises alarms")
    armed_override = models.BooleanField(null=True, blank=True, help_text="Armed / disarmed by hand (None = follow)")
    alarm_on = models.JSONField(default=list, blank=True)
    siren_on_alarm = models.BooleanField(default=False)
    light_on_alarm = models.BooleanField(default=False)
    # state (written by ehs-nvr)
    status = models.CharField(max_length=8, choices=STATUS, default="unknown")
    status_note = models.CharField(max_length=200, blank=True)
    last_seen = models.DateTimeField(null=True, blank=True)
    stats = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return self.name

    # -------------------------------------------------------------- secrets
    def set_password(self, pw):
        from apps.devices.models import encrypt
        self.password_enc = encrypt(pw) if pw else ""

    def get_password(self):
        from apps.devices.models import decrypt
        return decrypt(self.password_enc)

    @property
    def stream(self):
        """go2rtc stream names."""
        return f"c{self.slug}"

    @property
    def stream_sub(self):
        return f"c{self.slug}s" if self.sub_url else self.stream

    def has(self, cap):
        return bool((self.caps or {}).get(cap))

    def armed(self, mode=None):
        if not self.enabled:
            return False
        if self.armed_override is not None:
            return self.armed_override
        mode = mode or CctvSettings.get().arm_mode
        modes = self.arm_modes if self.arm_modes else ["away", "night"]
        return mode != "disarmed" and mode in modes

    def alarm_kinds(self):
        return self.alarm_on if self.alarm_on else DEFAULT_ALARM_ON


class Zone(BaseModel):
    KIND = [("motion", "Watch this area"), ("ignore", "Ignore movement here"),
            ("privacy", "Privacy — hidden, never analysed"), ("line", "Line (tripwire)"), ("loiter", "No loitering")]
    camera = models.ForeignKey(Camera, on_delete=models.CASCADE, related_name="zones")
    name = models.CharField(max_length=60)
    kind = models.CharField(max_length=8, choices=KIND, default="motion")
    points = models.JSONField(default=list, help_text="[[x, y], …] from 0 to 1 (a line has two points)")
    only = models.JSONField(default=list, blank=True, help_text="Only these kinds (empty = anything that moves)")
    direction = models.CharField(max_length=4, default="any", choices=[("any", "Both ways"), ("ab", "A → B"),
                                                                        ("ba", "B → A")])
    loiter_seconds = models.PositiveIntegerField(default=20)
    sensitivity = models.PositiveSmallIntegerField(null=True, blank=True)
    alarm = models.BooleanField(default=True)
    color = models.CharField(max_length=9, default="#c98900")
    enabled = models.BooleanField(default=True)

    class Meta:
        ordering = ["kind", "name"]

    def __str__(self):
        return f"{self.camera} · {self.name}"


class Recording(models.Model):
    """One segment.  `chain` = HMAC(key, prev + camera + start + end + size + sha256): any change, gap or insertion
    breaks the chain.  Rows of segments removed by retention stay (deleted_at set) so the chain keeps its links."""
    id = models.BigAutoField(primary_key=True)
    camera = models.ForeignKey(Camera, on_delete=models.CASCADE, related_name="recordings")
    storage = models.ForeignKey(Storage, null=True, on_delete=models.SET_NULL, related_name="recordings")
    start = models.DateTimeField()
    end = models.DateTimeField()
    size = models.BigIntegerField(default=0)
    path = models.CharField(max_length=200, help_text="Inside the storage's ehs-cctv folder")
    codec = models.CharField(max_length=12, blank=True)
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    has_audio = models.BooleanField(default=False)
    motion = models.FloatField(default=0, help_text="Most movement seen in it (0–1)")
    events = models.PositiveIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True)
    prev = models.CharField(max_length=64, blank=True)
    chain = models.CharField(max_length=64, blank=True)
    protected = models.BooleanField(default=False, help_text="Kept for a case (legal hold)")
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_why = models.CharField(max_length=20, blank=True)

    class Meta:
        ordering = ["start"]
        indexes = [models.Index(fields=["camera", "start"]), models.Index(fields=["deleted_at", "start"]),
                   models.Index(fields=["storage", "deleted_at", "start"])]

    @property
    def duration(self):
        return (self.end - self.start).total_seconds()

    def file(self):
        return (self.storage.root / self.path) if self.storage else None


class Event(BaseModel):
    camera = models.ForeignKey(Camera, on_delete=models.CASCADE, related_name="events")
    kind = models.CharField(max_length=10, choices=EVENT_KINDS)
    start = models.DateTimeField(default=timezone.now)
    end = models.DateTimeField(null=True, blank=True)
    zone = models.ForeignKey(Zone, null=True, blank=True, on_delete=models.SET_NULL, related_name="events")
    score = models.FloatField(default=0, help_text="Confidence or amount of movement (0–1)")
    label = models.CharField(max_length=200, blank=True, help_text="What it was, in words")
    attrs = models.JSONField(default=dict, blank=True, help_text="objects, colours, direction, size, track")
    storage = models.ForeignKey(Storage, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    snapshot = models.CharField(max_length=200, blank=True)
    crop = models.CharField(max_length=200, blank=True)
    armed = models.BooleanField(default=False)
    alarm = models.BooleanField(default=False)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.CharField(max_length=120, blank=True)
    false_alarm = models.BooleanField(default=False)
    starred = models.BooleanField(default=False)
    note = models.TextField(blank=True)
    caption = models.TextField(blank=True, help_text="Described by the AI assistant")
    search_text = models.TextField(blank=True, help_text="Words the search looks through")

    class Meta:
        ordering = ["-start"]
        indexes = [models.Index(fields=["camera", "start"]), models.Index(fields=["kind", "start"]),
                   models.Index(fields=["alarm", "acknowledged_at"])]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.camera}"

    def index_text(self):
        a = self.attrs or {}
        words = [self.kind, self.get_kind_display(), self.label, self.camera.name, self.camera.location,
                 self.zone.name if self.zone_id and self.zone else "", self.caption, self.note]
        for o in [a] + list(a.get("objects") or []):
            words.append(o.get("cls", ""))
            for part in ("upper", "lower", "color"):
                cols = {c for c, _ in o.get(f"{part}_all") or []} | ({o[part]} if o.get(part) else set())
                words += [f"{part}:{c}" for c in sorted(cols)]
        words += [a.get("direction", "")]
        self.search_text = " ".join(w for w in words if w).lower()[:4000]
        return self.search_text


class ArmSchedule(BaseModel):
    name = models.CharField(max_length=60)
    mode = models.CharField(max_length=10, choices=ARM_MODES, default="away")
    days = models.JSONField(default=list, help_text="0 = Monday … 6 = Sunday")
    start = models.TimeField()
    end = models.TimeField(help_text="May be after midnight (e.g. 22:00 → 06:00)")
    enabled = models.BooleanField(default=True)

    class Meta:
        ordering = ["start"]

    def __str__(self):
        return self.name


class FloorPlan(BaseModel):
    name = models.CharField(max_length=80)
    building = models.CharField(max_length=80, blank=True)
    level = models.IntegerField(default=0, help_text="Floor number, for the order")
    image = models.CharField(max_length=200, blank=True, help_text="File in the box's data folder")
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    meters = models.FloatField(null=True, blank=True, help_text="Width of the plan in metres (for ranges)")
    shapes = models.JSONField(default=list, blank=True, help_text="Room names and areas drawn on the plan")

    class Meta:
        ordering = ["building", "level", "name"]

    def __str__(self):
        return self.name


class PlanCamera(BaseModel):
    plan = models.ForeignKey(FloorPlan, on_delete=models.CASCADE, related_name="cameras")
    camera = models.ForeignKey(Camera, on_delete=models.CASCADE, related_name="placements")
    x = models.FloatField(default=0.5)
    y = models.FloatField(default=0.5)
    angle = models.FloatField(default=0, help_text="Where it looks, degrees (0 = right, 90 = down)")
    fov = models.FloatField(default=90)
    range = models.FloatField(default=0.18, help_text="How far it sees, share of the plan's width")

    class Meta:
        unique_together = [("plan", "camera")]


class Case(BaseModel):
    STATUS = [("open", "Open"), ("hold", "On legal hold"), ("closed", "Closed")]
    number = models.CharField(max_length=30, unique=True)
    title = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=6, choices=STATUS, default="open")
    incident_at = models.DateTimeField(null=True, blank=True)
    location = models.CharField(max_length=160, blank=True)
    reference = models.CharField(max_length=80, blank=True, help_text="Police / insurance reference")
    requested_by = models.CharField(max_length=120, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    custody_head = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return f"{self.number} · {self.title}"

    @classmethod
    def next_number(cls):
        year = timezone.localdate().year
        n = cls.objects.filter(number__startswith=f"CCTV-{year}-").count() + 1
        while cls.objects.filter(number=f"CCTV-{year}-{n:04d}").exists():
            n += 1
        return f"CCTV-{year}-{n:04d}"


class Exhibit(BaseModel):
    KIND = [("clip", "Video clip"), ("snapshot", "Still picture"), ("original", "Original recordings")]
    STATUS = [("queued", "Waiting"), ("rendering", "Making it"), ("ready", "Ready"), ("failed", "Failed")]
    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="exhibits")
    no = models.PositiveIntegerField(default=1)
    kind = models.CharField(max_length=8, choices=KIND, default="clip")
    title = models.CharField(max_length=160)
    camera = models.ForeignKey(Camera, null=True, on_delete=models.SET_NULL, related_name="+")
    camera_name = models.CharField(max_length=80, blank=True)
    start = models.DateTimeField()
    end = models.DateTimeField()
    edits = models.JSONField(default=dict, blank=True, help_text="Enhance, zoom, redactions, notes, overlays")
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=STATUS, default="queued")
    progress = models.PositiveSmallIntegerField(default=0)
    error = models.TextField(blank=True)
    file = models.CharField(max_length=300, blank=True)
    size = models.BigIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True)
    sources = models.JSONField(default=list, blank=True, help_text="The original segments with their hashes")
    integrity = models.JSONField(default=dict, blank=True, help_text="Chain check of the originals")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["case", "no"]


class Custody(models.Model):
    """Chain of custody: who did what with a case, hash-chained so a removed or changed line shows."""
    id = models.BigAutoField(primary_key=True)
    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="custody")
    exhibit = models.ForeignKey(Exhibit, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    at = models.DateTimeField(default=timezone.now)
    who = models.CharField(max_length=120)
    action = models.CharField(max_length=40)
    detail = models.CharField(max_length=500, blank=True)
    ip = models.CharField(max_length=45, blank=True)
    prev = models.CharField(max_length=64, blank=True)
    hash = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["at", "id"]
