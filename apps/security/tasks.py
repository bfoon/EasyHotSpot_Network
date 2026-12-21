import logging

from celery import shared_task
from django.utils import timezone

log = logging.getLogger("ehs.security")


@shared_task
def posture_scan():
    from .services.posture import scan
    return scan()


@shared_task
def expire_blocks():
    from .services.response import expire
    return expire()


@shared_task
def sync_blocks():
    from .services.response import sync_kernel
    return sync_kernel()


@shared_task
def geo_tick():
    """Country blocking: timed blocks end, the counters are added up, the firewall kept in step (every minute)."""
    from .services.geoblock import tick
    return tick()


@shared_task
def update_rules():
    """Download / refresh the Emerging Threats rules and hot-reload the engine."""
    from agent import client as agent
    from .models import SecuritySettings
    from .services.ingest import record
    try:
        res = agent.call("ids_update_rules", timeout=700)
    except agent.AgentError as e:
        record({"source": "system", "severity": 4, "category": "IDS rules", "signature": f"Rule update failed: {e}"[:255]},
               score=False, correlate=False)
        return {"ok": False, "error": str(e)}
    if res.get("ok"):
        SecuritySettings.objects.update(rules_updated_at=timezone.now(), rules_count=res.get("rules", 0))
    record({"source": "system", "severity": 5 if res.get("ok") else 4, "category": "IDS rules",
            "signature": (f"Threat rules updated: {res.get('rules', 0)} rules" if res.get("ok")
                          else "Rule update failed (is the box online?)"), "raw": {"log": res.get("log", "")[-1500:]}},
           score=False, correlate=False)
    return res


@shared_task
def sentinel():
    """EasyHotSpot's own analytics: ARP / IP theft and duplicate-MAC detection on the hotspot."""
    from django.core.cache import cache
    from agent import client as agent
    from .services.ingest import record
    try:
        neigh = agent.call("neighbors", timeout=15)
    except Exception:
        return 0
    rows = neigh if isinstance(neigh, list) else neigh.get("neighbors", []) if isinstance(neigh, dict) else []
    seen = cache.get("security:sentinel:ipmac") or {}
    found = 0
    from apps.network.models import Network
    import ipaddress
    gws = {}
    for n in Network.objects.all():
        try:
            gws[str(ipaddress.ip_interface(n.cidr).ip)] = n.name
        except ValueError:
            pass
    for r in rows:
        ip, mac = r.get("dst") or r.get("ip"), (r.get("lladdr") or r.get("mac") or "").lower()
        if not ip or not mac or ":" in ip:
            continue
        prev = seen.get(ip)
        if prev and prev["mac"] != mac and (timezone.now().timestamp() - prev["at"]) < 300:
            sev = 2 if ip in gws else 3
            # Normal on a hotspot: a phone leaves and DHCP hands its address to the next one.  Only suspicious
            # while the old device still holds a live session or lease on that IP — and then the *newcomer*
            # is the suspect, so the IP (still the paying customer's) must not collect threat points.
            from apps.hotspot.models import Session
            owner = Session.objects.filter(ip=ip, status="active").values_list("mac", flat=True).first()
            if ip not in gws and owner and owner.lower() != prev["mac"]:
                seen[ip] = {"mac": mac, "at": timezone.now().timestamp()}
                continue
            if ip not in gws and not owner and not _lease_is(ip, prev["mac"]):
                seen[ip] = {"mac": mac, "at": timezone.now().timestamp()}
                continue
            record({"source": "sentinel", "severity": sev, "category": "ARP / IP conflict",
                    "signature": (f"Device {mac} is claiming the gateway address {ip} (ARP spoofing)" if ip in gws
                                  else f"IP {ip} of {prev['mac']} is being used by another device {mac} (IP theft or spoofing)"),
                    "src_ip": ip, "mac": mac}, score=ip in gws)
            found += 1
        seen[ip] = {"mac": mac, "at": timezone.now().timestamp()}
    cache.set("security:sentinel:ipmac", seen, 3600)
    return found


def _lease_is(ip, mac):
    try:
        with open("/var/lib/misc/easyhotspot.leases") as f:
            return any(p[1].lower() == mac and p[2] == ip for p in (ln.split() for ln in f) if len(p) >= 3)
    except OSError:
        return False


@shared_task
def prune():
    import datetime
    from .models import BlockedHost, Incident, SecurityEvent, SecuritySettings, UserNotice
    ss = SecuritySettings.get()
    cut = timezone.now() - datetime.timedelta(days=ss.retention_days or 30)
    n = SecurityEvent.objects.filter(ts__lt=cut).delete()[0]
    Incident.objects.filter(last_seen__lt=cut, status__in=["resolved", "false_positive", "contained"]).delete()
    BlockedHost.objects.filter(active=False, updated__lt=cut).delete()
    UserNotice.objects.filter(until__lt=timezone.now() - datetime.timedelta(days=1)).delete()
    from .honeypot.store import prune as hp_prune
    n += hp_prune()
    return n


@shared_task
def advisor_scan():
    """Every 30 minutes: the advisor's notes and warnings follow what the box sees."""
    from .services.advisor import scan
    return scan()


# ---------------------------------------------------------------------- malware protection
def _malware_on(flag=None):
    from apps.core.modules import is_enabled
    if not is_enabled("security"):
        return False
    from .models import MalwareSettings
    return getattr(MalwareSettings.get(), flag) if flag else True


@shared_task
def malware_rescan(force=False, budget=1200):
    """Every stored file again with the newest signatures (a weekly round, in nightly portions)."""
    if not force and not _malware_on("weekly_rescan"):
        return {"skipped": "off"}
    from .services.antimalware import rescan
    return rescan(budget=budget, force=force)


@shared_task
def malware_system_scan(force=False):
    if not force and not _malware_on("system_scan"):
        return {"skipped": "off"}
    from .services.antimalware import engine_ready
    if not engine_ready():
        return {"skipped": "the virus engine is not running"}
    from .services.integrity import system_scan
    return system_scan()


@shared_task
def malware_hunt(force=False):
    if not force and not _malware_on("integrity"):
        return {"skipped": "off"}
    from .services.integrity import hunt
    return hunt()


@shared_task
def av_install():
    """apt install clamav… can take minutes: the page shows the progress from the cache."""
    from django.core.cache import cache

    from agent import client as agent
    cache.set("ehs:av:install", {"state": "running", "at": timezone.now().isoformat()}, 3600)
    try:
        st = agent.call("av_install", timeout=3000)
        cache.set("ehs:av:install", {"state": "done", "at": timezone.now().isoformat()}, 600)
    except Exception as e:                                 # noqa: BLE001
        cache.set("ehs:av:install", {"state": "failed", "error": str(e)[:300]}, 3600)
        return {"ok": False, "error": str(e)}
    cache.delete("ehs:av:status")
    return st


@shared_task
def av_update():
    from django.core.cache import cache

    from agent import client as agent
    out = agent.call("av_update", timeout=1300)
    cache.delete("ehs:av:status")
    return out
