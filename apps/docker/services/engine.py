"""The Docker engine as the pages see it: every call goes to the root agent (agent/docker.py)."""
import ipaddress
import logging

from django.core.cache import cache
from django.utils import timezone

from agent import client as agent

from ..models import DockerSettings

log = logging.getLogger("ehs.docker")
STATUS_KEY = "docker:status"
PROGRESS_KEY = "docker:install"
POOLS = ("10.250.0.0/16", "172.31.0.0/16", "10.254.0.0/16", "192.168.240.0/20", "10.199.0.0/16")


class DockerError(RuntimeError):
    pass


def call(cmd, timeout=60, **args):
    """timeout: how long to wait for the agent's answer (never passed on: the agent's own limits are named limit)."""
    try:
        return agent.call(cmd, timeout=timeout, **args)
    except agent.AgentError as e:
        raise DockerError(str(e).replace("internal error in ", "")) from None


def box_networks():
    """Every network the box uses: its LANs, the hotspot, its WANs' addresses, the phone tunnel."""
    nets = []
    try:
        from apps.network.models import Network, WanLink
        for n in Network.objects.all():
            nets.append(ipaddress.IPv4Interface(n.cidr).network)
        for w in WanLink.objects.all():
            for f in ("static_ip", "address", "cidr"):
                v = getattr(w, f, "") or ""
                if "/" in v:
                    nets.append(ipaddress.IPv4Interface(v).network)
    except Exception:                                    # noqa: BLE001
        pass
    try:
        from apps.vm.models import VmNetwork
        nets += [n.net for n in VmNetwork.objects.all()]
    except Exception:                                    # noqa: BLE001
        pass
    return nets


def free_pool():
    """The first of POOLS that overlaps none of the box's networks (Docker's default 172.17/16 might)."""
    taken = box_networks()
    for p in POOLS:
        net = ipaddress.ip_network(p)
        if not any(net.overlaps(t) for t in taken):
            return p
    return POOLS[0]


def status(fresh=False):
    """The engine's state; cached 20 s (pages ask often)."""
    st = None if fresh else cache.get(STATUS_KEY)
    if st is None:
        try:
            st = call("docker_status", timeout=40)
        except DockerError as e:
            st = {"installed": False, "running": False, "error": str(e)}
        cache.set(STATUS_KEY, st, 20)
        s = DockerSettings.get()
        if st.get("installed") and (not s.installed or s.version != st.get("version", "")):
            DockerSettings.objects.filter(pk=s.pk).update(installed=True, version=st.get("version", "")[:40])
    return st


def progress():
    return cache.get(PROGRESS_KEY) or {}


def say(state, text, **kw):
    cache.set(PROGRESS_KEY, {"state": state, "text": text, "at": timezone.now().isoformat(), **kw}, 3600)


def install(source="docker"):
    """Install the engine (a Celery task runs this: it takes minutes)."""
    s = DockerSettings.get()
    s.pool = s.pool or free_pool()
    s.save(update_fields=["pool", "updated"])
    say("running", "Downloading and installing Docker (a few minutes)…")
    try:
        st = call("docker_install", timeout=3600, pool=s.pool, data_root=s.data_root, mirror=s.mirror, source=source)
    except DockerError as e:
        DockerSettings.objects.filter(pk=s.pk).update(last_error=str(e)[:300])
        say("failed", f"Docker could not be installed: {e}")
        return False
    DockerSettings.objects.filter(pk=s.pk).update(installed=True, version=(st.get("version") or "")[:40],
                                                  source=st.get("source", source), last_error="")
    cache.delete(STATUS_KEY)
    _needs_apply()
    say("done", f"Docker {st.get('version', '')} is running. Press Apply once so the apps can reach the internet.",
        version=st.get("version", ""))
    return True


def engine(action):
    st = call("docker_engine", timeout=1900 if action == "update" else 200, action=action)
    cache.delete(STATUS_KEY)
    if action == "update":
        DockerSettings.objects.update(version=(st.get("version") or "")[:40])
    return st


def save_settings(restart=True):
    s = DockerSettings.get()
    st = call("docker_settings", timeout=240, pool=s.pool or free_pool(), data_root=s.data_root, mirror=s.mirror,
              restart=restart)
    cache.delete(STATUS_KEY)
    return st


def _needs_apply():
    """The firewall lets Docker out, and opens the apps' internet ports, at the next Apply."""
    from apps.core.models import ApplianceSettings
    ApplianceSettings.objects.update(config_dirty=True)
