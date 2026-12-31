"""The fleet: vehicles with their trackers, where they were, trips, zones, what happened, fuel, care and costs."""
import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel, SingletonModel



class FleetSettings(SingletonModel):
    port = models.PositiveIntegerField(default=5023)
    wan = models.BooleanField(default=False)                                   # trackers may come in from the internet
    managers = models.JSONField(default=list, blank=True)                      # who may see and change it, beside administrators
    speed = models.PositiveSmallIntegerField(default=90)
    work_from = models.TimeField(default="06:00")
    work_to = models.TimeField(default="21:00")
    work_days = models.JSONField(default=list, blank=True)                     # 1 … 7; empty: every day
    fuel_price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    keep_days = models.PositiveSmallIntegerField(default=180)
    names = models.BooleanField(default=True)                                  # ask OpenStreetMap for the name of a place where a trip ends
    traccar_url = models.CharField(max_length=200, blank=True)
    traccar_enc = models.TextField(blank=True, editable=False)
    traccar_note = models.CharField(max_length=200, blank=True, editable=False)
    outside = models.BooleanField(default=False)                               # phones and customers' links through TapTap
    outside_url = models.CharField(max_length=200, blank=True, editable=False)
    outside_api = models.CharField(max_length=200, blank=True, editable=False)
    outside_note = models.CharField(max_length=300, blank=True, editable=False)

    def set_token(self, t):
        from apps.devices.models import encrypt
        self.traccar_enc = encrypt(t.strip()) if t else ""

    def token(self):
        from apps.devices.models import decrypt
        return decrypt(self.traccar_enc) if self.traccar_enc else ""


class Driver(BaseModel):
    name = models.CharField(max_length=80)
    phone = models.CharField(max_length=30, blank=True)
    license = models.CharField(max_length=40, blank=True)
    license_until = models.DateField(null=True, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]


def code():
    return "ehs-" + secrets.token_urlsafe(12).replace("_", "a").replace("-", "b")


class Vehicle(BaseModel):
    KINDS = [("car", "Car"), ("van", "Van"), ("bus", "Bus"), ("truck", "Truck"), ("moto", "Motorbike"), ("tractor", "Tractor"), ("boat", "Boat"), ("machine", "Machine")]
    name = models.CharField(max_length=60)
    plate = models.CharField(max_length=20, blank=True)
    kind = models.CharField(max_length=8, choices=KINDS, default="car")
    color = models.CharField(max_length=7, default="#2f7fd1")
    tracker = models.CharField(max_length=40, unique=True, null=True, blank=True)      # its IMEI, or the secret code of a phone
    shift = models.SmallIntegerField(default=0)                                # hours its clock is wrong
    driver = models.ForeignKey(Driver, null=True, blank=True, on_delete=models.SET_NULL, related_name="vehicles")
    active = models.BooleanField(default=True)
    private = models.BooleanField(default=False)                               # outside working hours its way is not kept
    speed = models.PositiveSmallIntegerField(default=0)                        # its own limit; 0: that of the fleet
    tank = models.PositiveSmallIntegerField(default=0)                         # litres
    stop_cmd = models.CharField(max_length=60, blank=True)                     # what its tracker understands; empty: no such button
    go_cmd = models.CharField(max_length=60, blank=True)
    insurance = models.DateField(null=True, blank=True)
    inspection = models.DateField(null=True, blank=True)
    tax = models.DateField(null=True, blank=True)
    km0 = models.FloatField(default=0)                                         # on its clock when it came here
    km = models.FloatField(default=0)                                          # driven since then
    # now
    proto = models.CharField(max_length=10, blank=True)
    seen = models.DateTimeField(null=True, blank=True)                         # it said anything
    at = models.DateTimeField(null=True, blank=True)                           # the time of its last place
    lat = models.FloatField(null=True, blank=True)
    lon = models.FloatField(null=True, blank=True)
    kmh = models.FloatField(default=0)
    course = models.FloatField(default=0)
    ign = models.BooleanField(null=True, blank=True)
    bat = models.PositiveSmallIntegerField(null=True, blank=True)
    volts = models.FloatField(null=True, blank=True)
    fuel = models.FloatField(null=True, blank=True)
    moved = models.DateTimeField(null=True, blank=True)                        # when it last drove
    state = models.JSONField(default=dict, blank=True)                         # what the rules remember: zones it is in, a speeding that goes on …
    dirty = models.DateTimeField(null=True, blank=True)                        # trips are to be made from here on

    class Meta:
        ordering = ["name"]

    @property
    def odo(self):
        return self.km0 + self.km


class Point(models.Model):
    id = models.BigAutoField(primary_key=True)
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name="points")
    at = models.DateTimeField()
    lat = models.FloatField()
    lon = models.FloatField()
    kmh = models.FloatField(default=0)
    course = models.SmallIntegerField(default=0)
    ign = models.BooleanField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["vehicle", "at"], name="fleet_point_once")]


class Trip(models.Model):
    id = models.BigAutoField(primary_key=True)
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name="trips")
    driver = models.ForeignKey(Driver, null=True, blank=True, on_delete=models.SET_NULL, related_name="trips")
    start = models.DateTimeField(db_index=True)
    end = models.DateTimeField()
    open = models.BooleanField(default=False)
    km = models.FloatField(default=0)
    top = models.FloatField(default=0)
    idle = models.PositiveIntegerField(default=0)                              # seconds standing with a running engine
    line = models.JSONField(default=list, blank=True)                          # [[lat, lon, seconds since start, km/h], …]
    a = models.CharField(max_length=120, blank=True)
    b = models.CharField(max_length=120, blank=True)
    score = models.PositiveSmallIntegerField(default=100)
    private = models.BooleanField(default=False)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-start"]


class Zone(BaseModel):
    KINDS = [("depot", "Our place"), ("client", "Customer"), ("fuel", "Filling station"), ("no", "Not allowed")]
    name = models.CharField(max_length=60)
    kind = models.CharField(max_length=8, choices=KINDS, default="client")
    lat = models.FloatField()
    lon = models.FloatField()
    r = models.PositiveIntegerField(default=150)                               # metres
    shape = models.JSONField(default=list, blank=True)                         # or a drawn line
    tell_in = models.BooleanField(default=False)
    tell_out = models.BooleanField(default=False)

    class Meta:
        ordering = ["name"]


class Event(models.Model):
    id = models.BigAutoField(primary_key=True)
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name="events")
    driver = models.ForeignKey(Driver, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    kind = models.CharField(max_length=10, db_index=True)
    level = models.PositiveSmallIntegerField(default=0)                        # 0 to know, 1 look at it, 2 at once
    at = models.DateTimeField(db_index=True)
    lat = models.FloatField(null=True)
    lon = models.FloatField(null=True)
    text = models.CharField(max_length=200)
    done = models.BooleanField(default=False)

    class Meta:
        ordering = ["-at", "-id"]


class Cost(BaseModel):
    """Money for a vehicle: fuel with its litres, repairs, papers."""
    KINDS = [("fuel", "Fuel"), ("service", "Service"), ("repair", "Repair"), ("tyres", "Tyres"), ("papers", "Papers and insurance"), ("fine", "Fine"), ("other", "Something else")]
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name="costs")
    kind = models.CharField(max_length=8, choices=KINDS, default="fuel")
    day = models.DateField()
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    liters = models.FloatField(null=True, blank=True)
    full = models.BooleanField(default=False)
    odo = models.FloatField(null=True, blank=True)
    note = models.CharField(max_length=200, blank=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-day", "-created"]


class Care(BaseModel):
    """Work that comes back: oil every 5,000 km, brakes every year."""
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name="care")
    name = models.CharField(max_length=60)
    every_km = models.PositiveIntegerField(default=0)
    every_days = models.PositiveIntegerField(default=0)
    last_km = models.FloatField(default=0)
    last_day = models.DateField(default=timezone.localdate)

    class Meta:
        ordering = ["name"]


class Share(BaseModel):
    """A link for a customer: where is my delivery? Only this vehicle, only until then."""
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name="shares")
    token = models.CharField(max_length=40, unique=True)
    until = models.DateTimeField()
    title = models.CharField(max_length=80, blank=True)
    lat = models.FloatField(null=True, blank=True)                             # where it goes
    lon = models.FloatField(null=True, blank=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")


class Order(BaseModel):
    """Something for a tracker, sent while it is connected."""
    vehicle = models.ForeignKey(Vehicle, on_delete=models.CASCADE, related_name="orders")
    what = models.CharField(max_length=6)                                      # stop go
    status = models.CharField(max_length=8, default="wait")                    # wait sent no
    note = models.CharField(max_length=160, blank=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
