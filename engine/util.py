"""Small helpers shared by the renderers. Pure functions only — no kernel access."""
import ipaddress
import re

IFNAME_RE = re.compile(r"^[a-zA-Z0-9_.\-@]{1,15}$")
MAC_RE = re.compile(r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$")
DOMAIN_RE = re.compile(r"^(\*\.)?([a-z0-9]([a-z0-9\-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


class ConfigError(ValueError):
    pass


def ifname(name):
    if not name or not IFNAME_RE.match(name):
        raise ConfigError(f"invalid interface name: {name!r}")
    return name


def q(name):
    """Quote an interface name for nft."""
    return '"%s"' % ifname(name)


def ifset(names):
    names = [ifname(n) for n in names if n]
    if not names:
        return None
    if len(names) == 1:
        return q(names[0])
    return "{ " + ", ".join(q(n) for n in names) + " }"


def ip4(value):
    try:
        return str(ipaddress.IPv4Address(str(value).strip()))
    except ValueError as exc:
        raise ConfigError(f"invalid IPv4 address: {value!r}") from exc


def net4(value):
    """Accepts 1.2.3.4, 1.2.3.0/24 or 10.0.0.1-10.0.0.50 ranges."""
    value = str(value).strip()
    if "-" in value:
        a, b = value.split("-", 1)
        return f"{ip4(a)}-{ip4(b)}"
    try:
        return str(ipaddress.IPv4Network(value, strict=False))
    except ValueError as exc:
        raise ConfigError(f"invalid IPv4 network: {value!r}") from exc


def addr_or_domain(value):
    """An address-list entry: ("net", "1.2.3.0/24" / "a-b") or ("domain", "example.com"). Address lists may hold
    names, like a MikroTik's: the box's DNS fills their addresses in as clients look them up (dnsmasq nftset)."""
    v = str(value).strip()
    try:
        return "net", net4(v)
    except ConfigError:
        pass
    try:
        return "domain", domain(v)
    except ConfigError:
        raise ConfigError(f"invalid address-list entry: {value!r}") from None


def split_addrs(entries):
    nets, names = [], []
    for e in entries or []:
        kind, v = addr_or_domain(e)
        (nets if kind == "net" else names).append(v)
    return nets, sorted(set(names))


def mac(value):
    v = str(value).strip().lower().replace("-", ":")
    if not MAC_RE.match(v):
        raise ConfigError(f"invalid MAC address: {value!r}")
    return v


def domain(value):
    v = str(value).strip().lower().rstrip(".")
    if not DOMAIN_RE.match(v):
        raise ConfigError(f"invalid domain: {value!r}")
    return v.lstrip("*.")


def ports(value):
    """'80', '80,443', '8000-8100' -> nft port expression."""
    value = str(value or "").replace(" ", "")
    if not value:
        return None
    parts = []
    for p in value.split(","):
        if "-" in p:
            a, b = p.split("-", 1)
            a, b = int(a), int(b)
            if not (0 < a <= b <= 65535):
                raise ConfigError(f"invalid port range {p}")
            parts.append(f"{a}-{b}")
        else:
            n = int(p)
            if not 0 < n <= 65535:
                raise ConfigError(f"invalid port {p}")
            parts.append(str(n))
    return parts[0] if len(parts) == 1 else "{ " + ", ".join(parts) + " }"


def comment(text):
    text = re.sub(r'[^A-Za-z0-9 _.,:/()\-]', "", str(text or ""))[:120]
    return f' comment "{text}"' if text else ""


def gateway_of(cidr):
    return str(ipaddress.IPv4Interface(cidr).ip)


def network_of(cidr):
    return str(ipaddress.IPv4Interface(cidr).network)
