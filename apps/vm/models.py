"""Virtual machines: the machines, their networks and open ports, the moments and copies to go back to, the systems and
discs they start from, and what happened to them. The work itself is the root agent's (agent/vm.py)."""
import ipaddress

from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models

from apps.core.models import BaseModel, SingletonModel

VM_NAME = RegexValidator(r"^[a-z][a-z0-9-]{1,30}$", "2–31 small letters, digits or dashes, starting with a letter")
KEYS = {"windows": "bi-windows", "debian": "bi-hdd-rack", "ubuntu": "bi-ubuntu", "rocky": "bi-hdd-stack", "alma": "bi-hdd-stack",
        "docker": "bi-boxes", "other": "bi-pc-display"}


class VmSettings(SingletonModel):
    installed = models.BooleanField(default=False)
    version = models.CharField(max_length=20, blank=True)
    root = models.CharField(max_length=130, blank=True)
    backups = models.CharField(max_length=130, blank=True)
    backup_hour = models.PositiveIntegerField(default=2, validators=[MaxValueValidator(23)])
    drills = models.BooleanField(default=True)                   # every night one new copy is started to prove it
    bin_days = models.PositiveIntegerField(default=7, validators=[MinValueValidator(1), MaxValueValidator(90)])

    def __str__(self):
        return "Virtual machine settings"


class VmNetwork(BaseModel):
    KINDS = [("private", "Internet only"), ("office", "Open to the office"), ("isolated", "Closed off")]
    title = models.CharField(max_length=60)
    bridge = models.CharField(max_length=15, unique=True)         # vmn1, vmn2 …
    cidr = models.CharField(max_length=18)                        # the box's address on it: 10.77.0.1/24
    kind = models.CharField(max_length=10, choices=KINDS, default="private")
    to_office = models.BooleanField(default=False)                # its machines may open the office's devices

    class Meta:
        ordering = ["bridge"]

    def __str__(self):
        return self.title

    @property
    def net(self):
        return ipaddress.ip_interface(self.cidr).network

    @property
    def gateway(self):
        return str(ipaddress.ip_interface(self.cidr).ip)


class Vm(BaseModel):
    OS = [("linux", "Linux"), ("windows", "Windows"), ("other", "Another system")]
    FIRMWARE = [("bios", "Classic (BIOS)"), ("uefi", "UEFI"), ("secure", "UEFI with Secure Boot")]
    name = models.CharField(max_length=31, unique=True, validators=[VM_NAME])
    title = models.CharField(max_length=80)
    note = models.CharField(max_length=300, blank=True)
    system = models.CharField(max_length=30, blank=True)          # the catalog's key: debian13, windows …
    os = models.CharField(max_length=8, choices=OS, default="linux")
    slot = models.PositiveIntegerField(unique=True)               # its number: screen port, network cards, address
    memory_mb = models.PositiveIntegerField(default=2048)
    cores = models.PositiveIntegerField(default=2)
    firmware = models.CharField(max_length=8, choices=FIRMWARE, default="bios")
    tpm = models.BooleanField(default=False)
    fast = models.BooleanField(default=True)                      # virtio disks and cards; off: ones every system knows
    disks = models.JSONField(default=list)                        # [{"gb": 20}]
    isos = models.JSONField(default=list)
    boot_cd = models.BooleanField(default=False)
    autostart = models.BooleanField(default=True)
    person = models.CharField(max_length=32, blank=True)          # who signs in (made at its first start)
    wanted = models.BooleanField(default=False)                   # its owner wants it on
    made = models.BooleanField(default=False)                     # its disks exist
    busy = models.CharField(max_length=80, blank=True)
    busy_since = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=400, blank=True)
    rescue = models.JSONField(default=dict, blank=True)           # {"task", "notes", "ok", "open", "at"}
    snap_hours = models.PositiveIntegerField(default=0)           # a moment every so many hours (0: only by hand)
    snap_keep = models.PositiveIntegerField(default=6)
    backup_days = models.PositiveIntegerField(default=0)          # a copy every so many days (0: only by hand)
    backup_keep = models.PositiveIntegerField(default=4)
    heal = models.BooleanField(default=True)                      # frozen: restart it
    restarts = models.PositiveIntegerField(default=0)             # as the service counts them
    agent_seen = models.DateTimeField(null=True, blank=True)
    quiet = models.PositiveIntegerField(default=0)                # minutes its agent has not answered
    ips = models.JSONField(default=list, blank=True)
    os_name = models.CharField(max_length=80, blank=True)
    created_by = models.CharField(max_length=150, blank=True)

    class Meta:
        ordering = ["title", "name"]

    def __str__(self):
        return self.title or self.name

    @property
    def icon(self):
        return next((v for k, v in KEYS.items() if self.system.startswith(k)), KEYS["windows"] if self.os == "windows" else KEYS["other"])

    @property
    def disk_gb(self):
        return sum(d.get("gb", 0) for d in self.disks)

    @property
    def address(self):
        n = next((n for n in self.nics.all() if n.ip), None)
        return n.ip if n else (self.ips[0] if self.ips else "")


class VmNic(BaseModel):
    vm = models.ForeignKey(Vm, on_delete=models.CASCADE, related_name="nics")
    network = models.ForeignKey(VmNetwork, null=True, blank=True, on_delete=models.PROTECT, related_name="nics")
    bridge = models.CharField(max_length=15, blank=True)          # or straight onto one of the box's own bridges
    mac = models.CharField(max_length=17, unique=True)
    ip = models.GenericIPAddressField(protocol="IPv4", null=True, blank=True)

    class Meta:
        ordering = ["created"]


class VmPort(BaseModel):
    PROTOS = [("tcp", "TCP"), ("udp", "UDP"), ("both", "TCP + UDP")]
    vm = models.ForeignKey(Vm, on_delete=models.CASCADE, related_name="ports")
    proto = models.CharField(max_length=4, choices=PROTOS, default="tcp")
    ext_port = models.PositiveIntegerField(validators=[MinValueValidator(1), MaxValueValidator(65535)])
    to_port = models.PositiveIntegerField(validators=[MinValueValidator(1), MaxValueValidator(65535)])
    src = models.CharField(max_length=18, blank=True)             # only from this address or network
    note = models.CharField(max_length=60, blank=True)

    class Meta:
        ordering = ["ext_port"]


class VmFile(BaseModel):
    STATUS = [("busy", "On its way"), ("ready", "Ready"), ("failed", "Failed")]
    file = models.CharField(max_length=100, unique=True)
    title = models.CharField(max_length=100)
    key = models.CharField(max_length=30, blank=True)             # the catalog's key
    kind = models.CharField(max_length=6, default="iso", choices=[("cloud", "System"), ("disk", "Disk image"), ("iso", "Disc")])
    status = models.CharField(max_length=8, default="busy", choices=STATUS)
    url = models.CharField(max_length=400, blank=True)
    bytes = models.BigIntegerField(default=0)
    gb = models.PositiveIntegerField(default=0)
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["kind", "title"]


class VmSnapshot(BaseModel):
    vm = models.ForeignKey(Vm, on_delete=models.CASCADE, related_name="snapshots")
    tag = models.CharField(max_length=41)
    label = models.CharField(max_length=100)
    auto = models.BooleanField(default=False)
    memory = models.BooleanField(default=False)
    ndisks = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["-created"]


class VmBackup(BaseModel):
    STATUS = [("busy", "Being made"), ("ready", "Ready"), ("failed", "Failed")]
    DRILL = [("", "Not tried yet"), ("ok", "It starts"), ("look", "Look at its screen"), ("bad", "It did not start")]
    vm = models.ForeignKey(Vm, null=True, on_delete=models.SET_NULL, related_name="backups")
    vm_name = models.CharField(max_length=31)
    title = models.CharField(max_length=80)
    stamp = models.CharField(max_length=15)
    status = models.CharField(max_length=6, default="busy", choices=STATUS)
    auto = models.BooleanField(default=False)
    keep = models.BooleanField(default=False)                     # never cleaned up by itself
    bytes = models.BigIntegerField(default=0)
    quiet = models.BooleanField(default=False)
    spec = models.JSONField(default=dict)
    note = models.CharField(max_length=300, blank=True)
    drill = models.CharField(max_length=5, blank=True, choices=DRILL)
    drill_at = models.DateTimeField(null=True, blank=True)
    drill_note = models.CharField(max_length=200, blank=True)
    drill_png = models.TextField(blank=True)

    class Meta:
        ordering = ["-created"]


class VmEvent(BaseModel):
    vm = models.ForeignKey(Vm, on_delete=models.CASCADE, related_name="events")
    level = models.CharField(max_length=8, default="info")        # info | ok | warning | bad
    text = models.CharField(max_length=300)
    by = models.CharField(max_length=150, blank=True)

    class Meta:
        ordering = ["-created"]
