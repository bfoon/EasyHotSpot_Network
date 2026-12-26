"""The machines' networks: each a bridge of its own on the box, which gives addresses and names there, lets machines out
to the internet, and opens them to the office only where their owner says so. Everything goes through the box's normal
Apply (config_builder → engine), so it is in the history and comes back with a roll back."""
import ipaddress
import logging
import secrets

from ..models import Vm, VmNetwork, VmNic, VmPort
from .host import VmError

log = logging.getLogger("ehs.vm")
POOLS = ["10.77.0.0/16", "10.177.0.0/16", "172.30.0.0/16", "192.168.176.0/20"]
BOX_PORTS = {22, 25, 53, 67, 80, 123, 443, 1883, 3128, 5060, 5678, 8081, 8555, 8728, 8880, 51820}


def cfg():
    """For the config builder: the networks with their machines, and the ports opened to the internet."""
    from apps.core.modules import is_enabled
    if not is_enabled("vm"):
        return {"enabled": False}
    nets = []
    for n in VmNetwork.objects.all():
        nets.append({"bridge": n.bridge, "cidr": n.cidr, "kind": n.kind, "to_office": n.to_office,
                     "hosts": [{"mac": c.mac, "ip": c.ip, "name": c.vm.name} for c in n.nics.select_related("vm").order_by("ip") if c.ip]})
    ports = []
    for p in VmPort.objects.select_related("vm").order_by("ext_port", "proto"):
        ip = next((c.ip for c in p.vm.nics.all() if c.ip and c.network_id), None)
        if ip:
            ports.append({"wan": "any", "proto": p.proto, "ext_port": str(p.ext_port), "to_ip": ip, "to_port": p.to_port, "src": p.src,
                          "comment": f"virtual machine {p.vm.name}"})
    return {"enabled": bool(nets), "networks": nets, "forwards": ports}


def taken():
    from apps.docker.services.engine import box_networks
    nets = list(box_networks())
    try:
        from apps.docker.models import DockerSettings
        pool = DockerSettings.get().pool
        if pool:
            nets.append(ipaddress.ip_network(pool))
    except Exception:                                    # noqa: BLE001
        pass
    try:
        from apps.link.models import LinkSettings
        nets.append(ipaddress.ip_network(LinkSettings.get().subnet, strict=False))
    except Exception:                                    # noqa: BLE001
        pass
    return nets + [n.net for n in VmNetwork.objects.all()]


def free_cidr():
    used = taken()
    for pool in POOLS:
        for sub in ipaddress.ip_network(pool).subnets(new_prefix=24):
            if not any(sub.overlaps(u) for u in used):
                return f"{sub.network_address + 1}/24"
    raise VmError("No free network addresses are left.")


def make(title, kind, cidr="", to_office=False):
    if kind not in dict(VmNetwork.KINDS):
        raise VmError("Choose what the network may reach.")
    title = (title or "").strip()[:60]
    if not title:
        raise VmError("Give the network a name.")
    if cidr:
        try:
            i = ipaddress.IPv4Interface(cidr.strip())
        except ValueError:
            raise VmError("Write the box's address on it like 10.77.5.1/24.") from None
        if not i.network.is_private or not 16 <= i.network.prefixlen <= 28 or i.ip in (i.network.network_address, i.network.broadcast_address):
            raise VmError("Use a private network of size /16 to /28, like 10.77.5.1/24.")
        if any(i.network.overlaps(u) for u in taken()):
            raise VmError(f"{i.network} is used on this box already.")
        cidr = str(i)
    used = set(VmNetwork.objects.values_list("bridge", flat=True))
    bridge = next(f"vmn{i}" for i in range(1, 1000) if f"vmn{i}" not in used)
    return VmNetwork.objects.create(title=title, kind=kind, cidr=cidr or free_cidr(), bridge=bridge, to_office=bool(to_office and kind != "isolated"))


def first_networks():
    if not VmNetwork.objects.exists():
        make("Open to the office", "office")
        make("Internet only", "private")


def lan_bridges():
    """The box's own networks that sit on a bridge: a machine can be plugged straight into one."""
    from apps.network.models import Bridge, Network
    names = set(Bridge.objects.values_list("name", flat=True))
    return [{"bridge": n.iface, "title": f"{n.name} ({n.cidr})"} for n in Network.objects.exclude(zone="hotspot") if n.iface in names]


def new_mac():
    while True:
        m = "52:54:00:" + ":".join(f"{b:02x}" for b in secrets.token_bytes(3))
        if not VmNic.objects.filter(mac=m).exists():
            return m


def address_for(network, vm):
    """Its own fixed address: the first free one from .10 up."""
    used = set(network.nics.exclude(vm=vm).values_list("ip", flat=True)) | {network.gateway}
    hosts = list(network.net.hosts())
    for h in hosts[9:] + hosts[:9]:
        if str(h) not in used:
            return str(h)
    raise VmError(f"No free address is left on {network.title}.")


def plug(vm, where):
    """where: a network's id, ``lan:<bridge>``, or "" (no cable)."""
    old = vm.nics.first()
    mac = old.mac if old else new_mac()
    vm.nics.all().delete()
    if not where:
        return None
    if where.startswith("lan:"):
        b = where[4:]
        if b not in {x["bridge"] for x in lan_bridges()}:
            raise VmError("That network is not on a bridge.")
        return VmNic.objects.create(vm=vm, bridge=b, mac=mac)
    try:
        n = VmNetwork.objects.filter(pk=where).first()
    except Exception:                                    # noqa: BLE001 — not an id
        n = None
    if n is None:
        raise VmError("Choose one of the networks.")
    return VmNic.objects.create(vm=vm, network=n, mac=mac, ip=address_for(n, vm))


def open_port(vm, ext, to, proto="tcp", src="", note=""):
    from apps.firewall.models import PortForward
    try:
        ext, to = int(ext), int(to or ext)
    except (TypeError, ValueError):
        raise VmError("A port is a number from 1 to 65535.") from None
    if not (1 <= ext <= 65535 and 1 <= to <= 65535) or proto not in dict(VmPort.PROTOS):
        raise VmError("A port is a number from 1 to 65535.")
    if not vm.nics.filter(network__isnull=False).exists():
        raise VmError("The machine needs a cable to one of the machines' networks for this.")
    if vm.nics.filter(network__kind="isolated").exists():
        raise VmError("Its network is closed off: move the machine to another one first.")
    if ext in BOX_PORTS or 8100 <= ext <= 8199 or 10000 <= ext <= 10999 or 42000 <= ext <= 42999:
        raise VmError(f"The box uses port {ext} itself. Choose another one for the internet side, 2222 or 33890 for example.")
    src = (src or "").strip()
    if src:
        try:
            src = str(ipaddress.IPv4Network(src, strict=False))
        except ValueError:
            raise VmError("“Only from” is an address or a network, like 41.223.1.7 or 41.223.1.0/24.") from None
    def clash(a, b):
        return a == b or "both" in (a, b)
    if any(clash(p.proto, proto) for p in VmPort.objects.filter(ext_port=ext)):
        raise VmError(f"Port {ext} is given to a machine already.")
    for f in PortForward.objects.filter(enabled=True):
        for part in f.ext_port.replace(" ", "").split(","):
            a, _, b = part.partition("-")
            if a.isdigit() and int(a) <= ext <= int(b or a) and clash(f.proto, proto):
                raise VmError(f"Port {ext} is forwarded already (Security › Port forwarding).")
    return VmPort.objects.create(vm=vm, ext_port=ext, to_port=to, proto=proto, src=src, note=(note or "")[:60])


def clean_before():
    """Ask before a change: is everything applied?"""
    from apps.core.services.apply import recheck_dirty
    try:
        return not recheck_dirty()
    except Exception:                                    # noqa: BLE001
        return False


def settle(clean, user=None):
    """After a change: apply it when nothing else was waiting. → True: it works now; False: press Apply."""
    from apps.core.services.apply import apply_config, recheck_dirty
    if not recheck_dirty():
        return True
    if not clean:
        return False
    rec = apply_config(user=user, safe=False)
    if rec.status == "failed":
        raise VmError(f"The networks could not be applied: {rec.error[:200]}")
    return True


def machines_on(network):
    return Vm.objects.filter(nics__network=network).distinct()
