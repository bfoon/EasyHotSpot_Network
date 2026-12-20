import ipaddress

from django.conf import settings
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


def suggest_pool(net, avoid=()):
    """A DHCP range for a network the box shares with a router: .100–.199 on a /24 (routers and servers usually
    sit low, printers and fixed devices high), else the middle half — never over the addresses to avoid."""
    hosts = list(net.hosts())
    avoid = {ipaddress.IPv4Address(a) for a in avoid if a}
    if net.prefixlen == 24:
        lo, hi = hosts[99], hosts[198]
    else:
        q = len(hosts) // 4
        lo, hi = hosts[q], hosts[len(hosts) - q - 1]
    while lo in avoid and lo < hi:
        lo += 1
    while hi in avoid and hi > lo:
        hi -= 1
    if any(lo <= a <= hi for a in avoid):          # an avoided address in the middle: take the larger side
        mid = sorted(a for a in avoid if lo <= a <= hi)
        sides = [(lo, mid[0] - 1)] + [(mid[i] + 1, mid[i + 1] - 1) for i in range(len(mid) - 1)] + [(mid[-1] + 1, hi)]
        lo, hi = max(sides, key=lambda s: int(s[1]) - int(s[0]))
    return str(lo), str(hi)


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
    # the network this line shares with the main router (an office/shop LAN behind it): the box can be its
    # DHCP server and its DNS forwarder — only with a fixed, private address
    serve_dhcp = models.BooleanField(default=False, verbose_name="Main DHCP server on this network",
                                     help_text="The box hands out addresses here instead of your router (turn "
                                               "the router's DHCP off)")
    dhcp_start = models.CharField(max_length=15, blank=True, verbose_name="First address handed out")
    dhcp_end = models.CharField(max_length=15, blank=True, verbose_name="Last address handed out")
    dhcp_lease = models.CharField(max_length=10, default="12h", verbose_name="Lease time",
                                  help_text="e.g. 1h, 12h, 1d")
    dhcp_router = models.CharField(max_length=15, blank=True, verbose_name="Gateway handed out",
                                   help_text="Blank = this line's gateway (your main router)")
    DNS_HANDED = [("box", "This box (its DNS forwarder)"), ("router", "The gateway (your main router)"),
                  ("custom", "These servers")]
    dhcp_dns = models.CharField(max_length=10, choices=DNS_HANDED, default="box", verbose_name="DNS handed out")
    dhcp_dns_custom = models.CharField(max_length=60, blank=True, verbose_name="DNS servers handed out",
                                       help_text="Comma separated, e.g. 1.1.1.1,8.8.8.8")
    serve_dns = models.BooleanField(default=False, verbose_name="DNS forwarder for this network",
                                    help_text="Devices here may ask the box for names (cache, block lists, local "
                                              "names); it asks the upstream servers")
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
            itf = ipaddress.IPv4Interface(self.address)
            if self.gateway and ipaddress.IPv4Address(self.gateway) not in itf.network:
                raise ValidationError({"gateway": f"The gateway must be inside {itf.network}"})
            if itf.ip in (itf.network.network_address, itf.network.broadcast_address) and itf.network.prefixlen < 31:
                raise ValidationError({"address": "That is the network's own (first or last) address"})
        if self.gateway:
            validate_ip(self.gateway)
        if self.proto == "pppoe" and not (self.pppoe_parent and self.pppoe_user):
            raise ValidationError("PPPoE needs the parent interface and a username")
        if self.serve_dhcp or self.serve_dns:
            what = "be the DHCP server" if self.serve_dhcp else "answer DNS"
            if self.proto != "static":
                raise ValidationError({"proto": f"To {what} on this network the box needs a fixed address first."})
            if not self.private:
                raise ValidationError({"address": f"{self.address} is a public address: the box won't {what} "
                                                  "towards your internet provider."})
        if self.serve_dhcp:
            net = self.network
            hosts = list(net.hosts())
            if len(hosts) < 8:
                raise ValidationError("This network is too small to hand out addresses.")
            if not (self.dhcp_start and self.dhcp_end):
                self.dhcp_start, self.dhcp_end = suggest_pool(net, [self.ip, self.gateway, self.dhcp_router])
            for f in ("dhcp_start", "dhcp_end"):
                validate_ip(getattr(self, f))
                if ipaddress.IPv4Address(getattr(self, f)) not in net:
                    raise ValidationError({f: f"Must be inside {net}"})
            a, b = ipaddress.IPv4Address(self.dhcp_start), ipaddress.IPv4Address(self.dhcp_end)
            if a > b:
                raise ValidationError({"dhcp_end": "Must come after the first address"})
            for what, ip in (("the box's own address", self.ip), ("the gateway", self.gateway)):
                if ip and a <= ipaddress.IPv4Address(ip) <= b:
                    raise ValidationError({"dhcp_start": f"The range includes {what} ({ip}) — choose a range "
                                                         "without it"})
            if self.dhcp_router:
                validate_ip(self.dhcp_router)
            if self.dhcp_dns == "custom":
                servers = [x.strip() for x in self.dhcp_dns_custom.split(",") if x.strip()]
                if not servers:
                    raise ValidationError({"dhcp_dns_custom": "Give at least one DNS server"})
                for x in servers:
                    validate_ip(x)
            if self.dhcp_dns == "box" and not self.serve_dns:
                self.serve_dns = True          # handing out the box as DNS: it must answer

    @property
    def ip(self):
        try:
            return str(ipaddress.IPv4Interface(self.address).ip) if self.address else ""
        except ValueError:
            return ""

    @property
    def network(self):
        return ipaddress.IPv4Interface(self.address).network

    @property
    def private(self):
        try:
            a = ipaddress.IPv4Interface(self.address).ip
        except ValueError:
            return False
        return a.is_private and not a.is_loopback and not a.is_link_local

    def dns_handed(self):
        if self.dhcp_dns == "router":
            return [self.dhcp_router or self.gateway]
        if self.dhcp_dns == "custom":
            return [x.strip() for x in self.dhcp_dns_custom.split(",") if x.strip()]
        return [self.ip]

    def save(self, *args, **kwargs):
        # a text field the form left out comes as None (PPPoE's port when the line is DHCP); the database wants ""
        # (IntegrityError "null value in column pppoe_parent", adding a DHCP WAN, 18 Dec 2026)
        for f in self._meta.concrete_fields:
            if isinstance(f, models.CharField) and not f.null and getattr(self, f.attname) is None:
                setattr(self, f.attname, f.default if isinstance(f.default, str) else "")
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
    network = models.ForeignKey(Network, on_delete=models.CASCADE, related_name="static_leases", null=True,
                                blank=True)
    wan = models.ForeignKey(WanLink, on_delete=models.CASCADE, related_name="static_leases", null=True, blank=True,
                            verbose_name="Main network (behind the WAN)",
                            help_text="For the network the box serves DHCP on behind a WAN line")
    mac = models.CharField(max_length=17, verbose_name="MAC address")
    ip = models.CharField(max_length=15, validators=[validate_ip], verbose_name="IP address")
    name = models.CharField(max_length=63, blank=True, help_text="Hostname")

    class Meta:
        unique_together = [("network", "mac"), ("wan", "mac")]

    def clean(self):
        if not self.network_id and not self.wan_id:
            raise ValidationError("Choose the network this reservation is for.")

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
    # network doctor & tools
    speedtest_url = models.CharField(max_length=400, blank=True, verbose_name="Speed test download address",
                                     help_text="Blank: Cloudflare's test server. Or a big file near you (your ISP's)")
    speedtest_every = models.PositiveIntegerField(default=0, verbose_name="Test the lines' speed every (hours)",
                                                  help_text="0 = never by itself. Each test downloads data: mind "
                                                            "lines that are paid by the gigabyte")
    speedtest_mb = models.PositiveIntegerField(default=25, verbose_name="Largest download per line test (MB)")

    class Meta:
        verbose_name = "Network settings"


class NetTest(BaseModel):
    """One run of the network doctor or a tool, kept so today can be compared with last week."""
    KINDS = [("doctor", "Network doctor"), ("speed", "Speed test"), ("watch", "Line watch"), ("dns", "DNS speed"),
             ("mtu", "Biggest packet"), ("port", "Port check"), ("path", "Path"), ("device", "Device speed test"),
             ("router", "From a router"), ("capture", "Packet capture"), ("top", "Who uses the internet")]
    kind = models.CharField(max_length=10, choices=KINDS, db_index=True)
    title = models.CharField(max_length=160, blank=True)
    source = models.CharField(max_length=10, default="web", help_text="web · console · cli · task · device")
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    summary = models.JSONField(default=dict, blank=True, help_text="the headline numbers (lists, charts)")
    result = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created"]
        indexes = [models.Index(fields=["kind", "created"])]

    def __str__(self):
        return self.title or self.get_kind_display()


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
