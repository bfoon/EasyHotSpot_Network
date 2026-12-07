import ipaddress

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models

from apps.core.models import BaseModel, SingletonModel

ifname_validator = RegexValidator(r"^[a-zA-Z0-9_.\-]{1,15}$", "1–15 letters, digits, . _ -")


def validate_cidr(value):
    try:
        ipaddress.IPv4Interface(value)
        if "/" not in value:
            raise ValueError
    except ValueError:
        raise ValidationError("Use address/prefix, e.g. 10.20.0.1/22")


def validate_ip(value):
    try:
        ipaddress.IPv4Address(value)
    except ValueError:
        raise ValidationError("Not a valid IPv4 address")


class Interface(BaseModel):
    """Physical / virtual NICs as detected on the box."""
    ROLES = [("unused", "Unused"), ("wan", "WAN"), ("lan", "LAN"), ("bridge-port", "Bridge port"),
             ("trunk", "VLAN trunk"), ("mgmt", "Management")]
    name = models.CharField(max_length=15, unique=True, validators=[ifname_validator])
    mac = models.CharField(max_length=17, blank=True)
    driver = models.CharField(max_length=60, blank=True)
    speed_mbps = models.IntegerField(default=0)
    role = models.CharField(max_length=20, choices=ROLES, default="unused")
    description = models.CharField(max_length=120, blank=True)
    present = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Bridge(BaseModel):
    name = models.CharField(max_length=15, unique=True, validators=[ifname_validator], help_text="e.g. br-hs")
    ports = models.CharField(max_length=200, blank=True, help_text="Comma-separated member interfaces, e.g. eth2,eth3")
    stp = models.BooleanField(default=False, verbose_name="Spanning tree (STP)")
    isolate_ports = models.BooleanField(default=False, help_text="Clients on different ports cannot talk to each other")

    def __str__(self):
        return self.name

    def port_list(self):
        return [p.strip() for p in self.ports.split(",") if p.strip()]


class Vlan(BaseModel):
    name = models.CharField(max_length=15, unique=True, validators=[ifname_validator], help_text="e.g. vlan20")
    parent = models.CharField(max_length=15, validators=[ifname_validator], help_text="Trunk interface, e.g. eth1")
    vid = models.PositiveIntegerField(verbose_name="VLAN ID")

    def clean(self):
        if not 1 <= (self.vid or 0) <= 4094:
            raise ValidationError({"vid": "VLAN ID must be 1–4094"})

    def __str__(self):
        return f"{self.name} ({self.parent}.{self.vid})"


class WanLink(BaseModel):
    PROTO = [("dhcp", "DHCP"), ("static", "Static IP"), ("pppoe", "PPPoE"), ("lte", "LTE / USB modem")]
    MODES = [("balance", "Load-balance"), ("failover", "Failover / backup only")]
    name = models.CharField(max_length=20, unique=True, help_text="Short name, e.g. fibre, gamtel, lte")
    iface = models.CharField(max_length=15, validators=[ifname_validator], verbose_name="Interface",
                             help_text="For PPPoE, the ppp device name to create, e.g. ppp0")
    proto = models.CharField(max_length=10, choices=PROTO, default="dhcp", verbose_name="Connection type")
    address = models.CharField(max_length=43, blank=True, help_text="Static only: 41.223.1.10/29")
    gateway = models.CharField(max_length=15, blank=True, help_text="Static: required. DHCP: learnt automatically")
    pppoe_parent = models.CharField(max_length=15, blank=True, verbose_name="PPPoE over interface")
    pppoe_user = models.CharField(max_length=120, blank=True, verbose_name="PPPoE username")
    pppoe_password = models.CharField(max_length=120, blank=True, verbose_name="PPPoE password")
    mode = models.CharField(max_length=10, choices=MODES, default="balance")
    weight = models.PositiveIntegerField(default=1, help_text="Share of new connections in load-balance mode")
    priority = models.PositiveIntegerField(default=1, help_text="Failover order — lower is preferred")
    down_kbps = models.PositiveIntegerField(default=0, verbose_name="Download speed (kbps)")
    up_kbps = models.PositiveIntegerField(default=0, verbose_name="Upload speed (kbps)")
    sqm = models.BooleanField(default=True, verbose_name="Smart queue (anti-bufferbloat)",
                              help_text="Uses CAKE with the upload speed above. Big latency win under load.")
    health_targets = models.CharField(max_length=120, default="1.1.1.1,8.8.8.8",
                                      help_text="Comma-separated IPs pinged through this WAN")
    max_loss = models.PositiveIntegerField(default=60, verbose_name="Max loss %")
    max_rtt = models.PositiveIntegerField(default=1500, verbose_name="Max latency (ms)")
    mtu = models.PositiveIntegerField(null=True, blank=True)
    mac_clone = models.CharField(max_length=17, blank=True, verbose_name="MAC clone")
    snat_ip = models.CharField(max_length=15, blank=True, verbose_name="SNAT address",
                               help_text="Leave blank to masquerade")
    mark = models.PositiveIntegerField(default=0, editable=False)
    enabled = models.BooleanField(default=True)
    # live state (written by monitoring)
    is_up = models.BooleanField(default=True, editable=False)
    last_rtt = models.FloatField(null=True, blank=True, editable=False)
    last_loss = models.FloatField(null=True, blank=True, editable=False)
    public_ip = models.CharField(max_length=45, blank=True, editable=False)

    class Meta:
        ordering = ["priority", "name"]
        verbose_name = "WAN link"

    def clean(self):
        if self.proto == "static":
            validate_cidr(self.address or "")
            if not self.gateway:
                raise ValidationError({"gateway": "Static WAN needs a gateway"})
        if self.gateway:
            validate_ip(self.gateway)
        if self.proto == "pppoe" and not (self.pppoe_parent and self.pppoe_user):
            raise ValidationError("PPPoE needs the parent interface and a username")

    def save(self, *args, **kwargs):
        if not self.mark:
            used = set(WanLink.objects.exclude(pk=self.pk).values_list("mark", flat=True))
            self.mark = next(i for i in range(1, 200) if i not in used)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Network(BaseModel):
    ZONES = [("lan", "Private LAN"), ("hotspot", "Hotspot (captive portal)"), ("guest", "Guest (open, isolated)"),
             ("mgmt", "Management")]
    name = models.CharField(max_length=40, unique=True)
    iface = models.CharField(max_length=15, validators=[ifname_validator], verbose_name="Interface",
                             help_text="Physical, bridge (br-hs) or VLAN (vlan20)")
    cidr = models.CharField(max_length=18, validators=[validate_cidr], verbose_name="Gateway address",
                            help_text="Address of this box on the network, e.g. 10.20.0.1/22")
    zone = models.CharField(max_length=10, choices=ZONES, default="lan")
    dhcp_enabled = models.BooleanField(default=True, verbose_name="DHCP server")
    dhcp_start = models.CharField(max_length=15, blank=True)
    dhcp_end = models.CharField(max_length=15, blank=True)
    lease_time = models.CharField(max_length=10, default="12h", help_text="e.g. 30m, 1h, 12h")
    total_kbps = models.PositiveIntegerField(default=0, verbose_name="Total shaped bandwidth (kbps)",
                                             help_text="Hotspot only. 0 = sum of WAN download speeds")
    description = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["zone", "name"]

    def clean(self):
        if self.cidr and self.dhcp_enabled:
            net = ipaddress.IPv4Interface(self.cidr).network
            if not (self.dhcp_start and self.dhcp_end):
                hosts = list(net.hosts())
                if len(hosts) < 4:
                    raise ValidationError("Network too small for DHCP")
                self.dhcp_start = self.dhcp_start or str(hosts[min(9, len(hosts) - 2)])
                self.dhcp_end = self.dhcp_end or str(hosts[-1])
            for f in ("dhcp_start", "dhcp_end"):
                validate_ip(getattr(self, f))
                if ipaddress.IPv4Address(getattr(self, f)) not in net:
                    raise ValidationError({f: f"Must be inside {net}"})
        clash = Network.objects.exclude(pk=self.pk)
        if self.cidr:
            mine = ipaddress.IPv4Interface(self.cidr).network
            for other in clash:
                if ipaddress.IPv4Interface(other.cidr).network.overlaps(mine):
                    raise ValidationError({"cidr": f"Overlaps network {other.name} ({other.cidr})"})

    @property
    def gateway_ip(self):
        return str(ipaddress.IPv4Interface(self.cidr).ip)

    @property
    def netmask(self):
        return str(ipaddress.IPv4Interface(self.cidr).network.netmask)

    def __str__(self):
        return f"{self.name} ({self.cidr})"


class StaticLease(BaseModel):
    network = models.ForeignKey(Network, on_delete=models.CASCADE, related_name="static_leases")
    mac = models.CharField(max_length=17, verbose_name="MAC address")
    ip = models.CharField(max_length=15, validators=[validate_ip], verbose_name="IP address")
    name = models.CharField(max_length=63, blank=True, help_text="Hostname")

    class Meta:
        unique_together = [("network", "mac")]

    def __str__(self):
        return f"{self.name or self.mac} → {self.ip}"


class StaticRoute(BaseModel):
    dst = models.CharField(max_length=18, verbose_name="Destination", help_text="e.g. 192.168.50.0/24")
    gateway = models.CharField(max_length=15, blank=True)
    iface = models.CharField(max_length=15, blank=True, verbose_name="Interface")
    metric = models.PositiveIntegerField(null=True, blank=True)
    comment = models.CharField(max_length=120, blank=True)
    enabled = models.BooleanField(default=True)

    def clean(self):
        try:
            ipaddress.IPv4Network(self.dst, strict=False)
        except ValueError:
            raise ValidationError({"dst": "Use network/prefix"})

    def __str__(self):
        return f"{self.dst} via {self.gateway or self.iface}"


class WanPin(BaseModel):
    """Policy routing: send a client or destination out of a specific WAN."""
    wan = models.ForeignKey(WanLink, on_delete=models.CASCADE)
    src = models.CharField(max_length=33, blank=True, verbose_name="Source (client) address/net")
    dst = models.CharField(max_length=33, blank=True, verbose_name="Destination address/net")
    comment = models.CharField(max_length=120, blank=True)
    enabled = models.BooleanField(default=True)

    class Meta:
        verbose_name = "WAN pin (policy route)"

    def clean(self):
        if bool(self.src) == bool(self.dst):
            raise ValidationError("Set either a source or a destination")

    def __str__(self):
        return f"{self.src or self.dst} → {self.wan}"


class NetworkSettings(SingletonModel):
    LB = [("connection", "Per connection (fastest, some sites may log you out)"),
          ("host", "Per client (sticky — banking & video calls stay on one WAN)")]
    lb_mode = models.CharField(max_length=12, choices=LB, default="host", verbose_name="Load-balance method")
    dns_upstream = models.CharField(max_length=200, default="1.1.1.1,8.8.8.8", verbose_name="Upstream DNS")
    dns_cache_size = models.PositiveIntegerField(default=10000)
    dns_log_queries = models.BooleanField(default=False, verbose_name="Log DNS queries")
    dns_hijack = models.BooleanField(default=True, verbose_name="Force all LAN DNS through this box")
    safe_search = models.BooleanField(default=False, verbose_name="Force SafeSearch (Google/Bing/YouTube)")
    block_doh = models.BooleanField(default=True, verbose_name="Block DNS-over-HTTPS bypass")
    local_domain = models.CharField(max_length=40, default="lan")
    blocked_domains = models.TextField(blank=True, help_text="One domain per line — blocked for everyone")

    class Meta:
        verbose_name = "Network settings"


class DnsHost(BaseModel):
    name = models.CharField(max_length=253)
    ip = models.CharField(max_length=15, validators=[validate_ip])

    def __str__(self):
        return f"{self.name} → {self.ip}"


class Blocklist(BaseModel):
    """Downloadable DNS block lists (ads, malware, adult, gambling, social…)."""
    name = models.CharField(max_length=60)
    category = models.CharField(max_length=30, default="ads", choices=[
        ("ads", "Ads & trackers"), ("malware", "Malware & phishing"), ("adult", "Adult"),
        ("gambling", "Gambling"), ("social", "Social media"), ("custom", "Custom")])
    url = models.URLField(max_length=400, help_text="hosts-format or one-domain-per-line list")
    enabled = models.BooleanField(default=False)
    domain_count = models.PositiveIntegerField(default=0, editable=False)
    last_updated = models.DateTimeField(null=True, blank=True, editable=False)

    def __str__(self):
        return self.name
