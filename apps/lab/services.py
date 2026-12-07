"""
EasyHotSpot Lab, appliance side: who counts as a lab device, what the lab engine may see, the
built-in engine's on/off switch, and the clean-up that removes every trace of a simulation.
"""
import datetime
import ipaddress
import json
import logging
import os
import time
import urllib.error
import urllib.request

from django.core.cache import cache
from django.db.models import Q, Sum
from django.utils import timezone

from agent import client as agent

from .models import LAB_OUI, LAB_USERNAME, LabRun, LabSettings

log = logging.getLogger("ehs.lab")
ENGINE = "http://127.0.0.1:8090"
LEASES = "/var/lib/misc/easyhotspot.leases"
DRILL_GRACE = datetime.timedelta(minutes=10)     # events that trail a run are still drills


# ------------------------------------------------------------------ identity
def is_lab_mac(mac):
    return bool(mac) and str(mac).lower().startswith(LAB_OUI)


def _lease_macs():
    m = cache.get("lab:lease-macs")
    if m is None:
        m = {}
        try:
            with open(LEASES) as f:
                for line in f:
                    p = line.split()
                    if len(p) >= 3:
                        m[p[2]] = p[1].lower()
        except OSError:
            pass
        cache.set("lab:lease-macs", m, 10)
    return m


def mac_of(ip):
    if not ip:
        return ""
    from apps.hotspot.models import Session
    s = Session.objects.filter(ip=ip, status="active").values_list("mac", flat=True).first()
    return (s or _lease_macs().get(str(ip)) or "").lower()


def drill_window():
    """The run (if any) during which lab devices' alerts are drills.  Outside a run a 02:1a:b0 MAC is
    treated like any other device, so nobody can hide by choosing that prefix."""
    key = "lab:active-run"
    v = cache.get(key)
    if v is None:
        cutoff = timezone.now() - DRILL_GRACE
        run = LabRun.objects.filter(Q(status="running") | Q(finished_at__gte=cutoff)).order_by("-started_at").first()
        if run and run.status == "running" and run.started_at < timezone.now() - datetime.timedelta(hours=12):
            run = None                                 # a run that never reported back does not stay open forever
        v = str(run.pk) if run else ""
        cache.set(key, v, 5)
    return v or None


def is_drill(ip=None, mac=None):
    if not drill_window():
        return False
    try:
        if not LabSettings.get().quiet_drills:
            return False
    except Exception:
        return False
    return is_lab_mac(mac) or is_lab_mac(mac_of(ip))


def lab_user():
    from django.contrib.auth import get_user_model
    from rest_framework.authtoken.models import Token
    U = get_user_model()
    u, made = U.objects.get_or_create(username=LAB_USERNAME, defaults={"is_active": True})
    if made:
        u.set_unusable_password()
        u.save()
    tok, _ = Token.objects.get_or_create(user=u)
    return u, tok.key


def rotate_token():
    from rest_framework.authtoken.models import Token
    u, _ = lab_user()
    Token.objects.filter(user=u).delete()
    return Token.objects.create(user=u).key


# ------------------------------------------------------------------- facts
def _pool(n):
    try:
        return int(ipaddress.IPv4Address(n.dhcp_end)) - int(ipaddress.IPv4Address(n.dhcp_start)) + 1
    except (ValueError, TypeError):
        return 0


def hello():
    from apps.billing.models import PaymentGateway
    from apps.hotspot.models import HotspotSettings, Plan
    from apps.network.models import Network
    from apps.security.models import SecuritySettings
    from apps.firewall.models import FirewallSettings
    hs, ss, fs = HotspotSettings.get(), SecuritySettings.get(), FirewallSettings.get()
    nets = list(Network.objects.filter(zone="hotspot"))
    return {
        "product": "EasyHotSpot", "portal_host": hs.portal_host,
        "hotspot_ifaces": [n.iface for n in nets],
        "networks": [{"name": n.name, "iface": n.iface, "cidr": n.cidr, "pool": _pool(n) if n.dhcp_enabled else 0}
                     for n in nets],
        "pool_size": sum(_pool(n) for n in nets if n.dhcp_enabled),
        "plans": [{"id": str(p.pk), "name": p.name, "price": float(p.price), "down_kbps": p.down_kbps,
                   "up_kbps": p.up_kbps, "max_devices": p.max_devices, "minutes": p.minutes,
                   "sell_online": p.sell_online} for p in Plan.objects.filter(active=True)],
        "gateways": [g.kind for g in PaymentGateway.objects.filter(enabled=True)],
        "trial_enabled": hs.trial_enabled, "max_failed_attempts": hs.max_failed_attempts, "bind_mac": hs.bind_mac,
        "shield": {"mode": ss.mode, "auto_block": ss.auto_block, "quarantine": ss.quarantine_clients},
        "conn_limit_per_client": fs.conn_limit_per_client,
    }


def pick_plan(name=""):
    from apps.hotspot.models import Plan
    qs = Plan.objects.filter(active=True)
    if name:
        p = qs.filter(name__iexact=name).first()
        if p:
            return p
    return (qs.filter(plan_type__in=["validity", "uptime"], minutes__gte=60).order_by("price").first()
            or qs.order_by("price").first())


def issue_vouchers(quantity, plan_name="", run=None):
    from apps.hotspot.services.vouchers import create_batch
    plan = pick_plan(plan_name)
    if not plan:
        raise ValueError("No active plan: create a plan first")
    quantity = max(1, min(int(quantity), 20000))
    b = create_batch(plan=plan, quantity=quantity, name=f"LAB {(run.scenario if run else 'simulation')}"[:80],
                     note="ehs-lab")
    return {"plan": {"id": str(plan.pk), "name": plan.name, "down_kbps": plan.down_kbps, "up_kbps": plan.up_kbps,
                     "max_devices": plan.max_devices},
            "codes": list(b.vouchers.values_list("code", flat=True))}


_cpu = {"t": None}


def vitals():
    """A few numbers about how the box is coping, cheap enough to ask every few seconds."""
    from apps.hotspot.models import Session
    out = {}
    try:
        with open("/proc/stat") as f:
            vals = list(map(int, f.readline().split()[1:8]))
        idle, total = vals[3] + vals[4], sum(vals)
        prev = _cpu.get("t")
        if prev and total > prev[1]:
            out["cpu_pct"] = round(100 * (1 - (idle - prev[0]) / (total - prev[1])))
        _cpu["t"] = (idle, total)
        out["load1"] = round(os.getloadavg()[0], 2)
        with open("/proc/meminfo") as f:
            mi = {ln.split(":")[0]: int(ln.split()[1]) for ln in f if ":" in ln}
        out["mem_pct"] = round(100 * (1 - mi.get("MemAvailable", 0) / max(1, mi.get("MemTotal", 1))))
    except (OSError, ValueError, IndexError):
        pass
    for k, p in (("conntrack", "/proc/sys/net/netfilter/nf_conntrack_count"),
                 ("conntrack_max", "/proc/sys/net/netfilter/nf_conntrack_max")):
        try:
            with open(p) as f:
                out[k] = int(f.read().strip())
        except (OSError, ValueError):
            pass
    out["sessions_active"] = Session.objects.filter(status="active").count()
    out["lab_sessions"] = Session.objects.filter(status="active", mac__istartswith=LAB_OUI).count()
    out["dhcp_leases"] = len(_lease_macs())
    t0 = time.monotonic()
    try:
        agent.call("ping", timeout=5)
        out["agent_ms"] = round((time.monotonic() - t0) * 1000, 1)
    except agent.AgentError:
        out["agent_ms"] = None
    ids = cache.get("security:ids-stats") or {}
    if ids:
        out["ids_drops"] = ids.get("drops")
        out["ids_alerts"] = ids.get("alerts")
    return out


def observe(since):
    """What EasyHotSpot saw of the lab since `since` (epoch): Shield events, blocks, lab sessions, vitals."""
    from apps.hotspot.models import Session
    from apps.security.models import BlockedHost, SecurityEvent
    start = datetime.datetime.fromtimestamp(float(since), tz=datetime.timezone.utc)
    lab_ips = set(Session.objects.filter(mac__istartswith=LAB_OUI, started_at__gte=start - datetime.timedelta(minutes=5))
                  .values_list("ip", flat=True))
    lab_ips |= {ip for ip, m in _lease_macs().items() if is_lab_mac(m)}
    evq = SecurityEvent.objects.filter(ts__gte=start).filter(Q(drill=True) | Q(src_ip__in=list(lab_ips)[:5000]))
    events = [{"ip": e["src_ip"], "signature": e["signature"], "severity": e["severity"], "action": e["action"],
               "t": e["ts"].timestamp(), "count": e["count"], "source": e["source"]}
              for e in evq.order_by("ts").values("src_ip", "signature", "severity", "action", "ts", "count", "source")[:3000]]
    blocks = BlockedHost.objects.filter(active=True)
    sessions = {}
    for row in (Session.objects.filter(mac__istartswith=LAB_OUI, started_at__gte=start)
                .values("ip").annotate(down=Sum("bytes_down"), up=Sum("bytes_up"))):
        sessions[row["ip"]] = {"bytes_down": row["down"] or 0, "bytes_up": row["up"] or 0}
    return {"now": time.time(), "vitals": vitals(), "events": events,
            "blocked": list(blocks.filter(kind="ip").values_list("ip", flat=True)),
            "quarantined": list(blocks.filter(kind="quarantine").values_list("ip", flat=True)),
            "sessions": sessions}


# ------------------------------------------------------------------- runs
def start_run(data, user=None):
    LabRun.objects.filter(status="running", started_at__lt=timezone.now() - datetime.timedelta(hours=12)) \
        .update(status="failed", finished_at=timezone.now())
    run = LabRun.objects.create(scenario=(data.get("scenario") or "Custom")[:80], key=(data.get("key") or "")[:40],
                                mode=data.get("mode") if data.get("mode") in ("builtin", "external") else "external",
                                devices=int(data.get("devices") or 0), mix=data.get("mix") or {},
                                engine_version=(data.get("engine") or "")[:20],
                                started_by=user if getattr(user, "username", "") != LAB_USERNAME else None)
    cache.delete("lab:active-run")
    return run


def finish_run(run, summary, report="", status="done"):
    run.summary = summary or {}
    run.report = report or ""
    g = (summary or {}).get("grade") or {}
    run.grade, run.score = (g.get("letter") or "")[:2], g.get("score")
    run.status = status
    run.finished_at = timezone.now()
    run.save()
    cache.delete("lab:active-run")
    if run.mode == "builtin" and LabSettings.get().auto_cleanup:
        try:
            from .tasks import cleanup_later
            cleanup_later.apply_async(countdown=90)
        except Exception:
            cleanup()
    return run


# ---------------------------------------------------------------- clean-up
def cleanup():
    """Remove every trace of lab devices: sessions (and their kernel entries), lab vouchers and the
    purchases they made, alerts, incidents, blocks, notices, inventory entries and DHCP leases."""
    from apps.billing.models import Payment, Sale
    from apps.hotspot.models import LoginAttempt, Session, TrialUsage, Voucher, VoucherBatch
    from apps.hotspot.services.auth import close_session
    from apps.security.models import BlockedHost, Incident, SecurityEvent, UserNotice
    from apps.security.services.response import unblock
    n = {}
    lab_sessions = Session.objects.filter(mac__istartswith=LAB_OUI)
    lab_ips = set(lab_sessions.values_list("ip", flat=True))
    lab_ips |= set(SecurityEvent.objects.filter(drill=True).exclude(src_ip=None).values_list("src_ip", flat=True))
    for s in lab_sessions.filter(status="active"):
        close_session(s, "lab clean-up")
    pays = Payment.objects.filter(client_mac__istartswith=LAB_OUI)
    pay_vouchers = list(pays.exclude(voucher=None).values_list("voucher_id", flat=True))
    n["sales"] = Sale.objects.filter(Q(payment__in=pays) | Q(voucher_id__in=pay_vouchers)).delete()[0]
    n["payments"] = pays.delete()[0]
    n["sessions"] = lab_sessions.delete()[0]
    batches = VoucherBatch.objects.filter(note="ehs-lab")
    n["vouchers"] = Voucher.objects.filter(Q(batch__in=batches) | Q(pk__in=pay_vouchers)).delete()[0]
    batches.delete()
    n["login_attempts"] = LoginAttempt.objects.filter(Q(mac__istartswith=LAB_OUI) | Q(ip__in=list(lab_ips))).delete()[0]
    TrialUsage.objects.filter(mac__istartswith=LAB_OUI).delete()
    n["unblocked"] = 0
    for bh in BlockedHost.objects.filter(active=True).filter(Q(ip__in=list(lab_ips)) | Q(mac__istartswith=LAB_OUI)):
        try:
            unblock(bh, by="manual")
            n["unblocked"] += 1
        except Exception as exc:
            log.warning("lab unblock %s: %s", bh.ip, exc)
    BlockedHost.objects.filter(Q(ip__in=list(lab_ips)) | Q(mac__istartswith=LAB_OUI), active=False).delete()
    first = LabRun.objects.filter(cleaned_at=None).order_by("started_at").values_list("started_at", flat=True).first()
    trail = SecurityEvent.objects.filter(src_ip__in=list(lab_ips))
    if first:                                  # responses to lab devices (blocks, "not blocked" notes …)
        trail.filter(ts__gte=first).delete()
    n["events"] = SecurityEvent.objects.filter(drill=True).delete()[0]
    n["incidents"] = Incident.objects.filter(drill=True).delete()[0]
    UserNotice.objects.filter(target__in=list(lab_ips)).delete()
    UserNotice.objects.filter(target__istartswith=LAB_OUI).delete()
    for ip in lab_ips:
        cache.delete(f"security:score:{ip}")
        cache.delete(f"security:portal-bf:{ip}")
    try:
        from apps.devices.models import Device
        n["inventory"] = Device.objects.filter(mac__istartswith=LAB_OUI).delete()[0]
    except Exception:
        pass
    try:
        n["leases"] = (agent.call("lab_release_leases", prefix=LAB_OUI, timeout=60) or {}).get("removed", 0)
    except agent.AgentError as exc:
        n["leases_error"] = str(exc)
    cache.delete("lab:lease-macs")
    LabRun.objects.filter(cleaned_at=None).exclude(status="running").update(cleaned_at=timezone.now())
    return n


def leftovers():
    from apps.hotspot.models import Session, VoucherBatch
    from apps.security.models import SecurityEvent
    return {"sessions": Session.objects.filter(mac__istartswith=LAB_OUI).count(),
            "batches": VoucherBatch.objects.filter(note="ehs-lab").count(),
            "events": SecurityEvent.objects.filter(drill=True).count(),
            "leases": sum(1 for m in _lease_macs().values() if is_lab_mac(m))}


# --------------------------------------------------- the built-in engine
class EngineError(Exception):
    pass


def engine_call(method, path, body=None, timeout=10, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(ENGINE + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = r.read()
            return (r.status, r.headers.get("Content-Type", ""), out) if raw else json.loads(out or b"{}")
    except urllib.error.HTTPError as e:
        if raw:
            return e.code, e.headers.get("Content-Type", ""), e.read()
        try:
            raise EngineError(json.loads(e.read()).get("error") or str(e))
        except ValueError:
            raise EngineError(str(e))
    except (urllib.error.URLError, OSError) as e:
        raise EngineError(f"lab engine not running ({getattr(e, 'reason', e)})")


def engine_up():
    try:
        engine_call("GET", "/api/health", timeout=2)
        return True
    except EngineError:
        return False


def engine_service(action):
    if action not in ("start", "stop", "restart"):
        raise ValueError(action)
    return agent.call("service", name="ehs-lab", action=action, timeout=180)


def builtin_connect():
    """What the built-in engine needs: the hotspot bridge, the local API and its token."""
    from apps.network.models import Network
    _, tok = lab_user()
    net = Network.objects.filter(zone="hotspot").first()
    if not net:
        raise ValueError("No hotspot network yet — run the setup wizard first")
    return {"api": "http://127.0.0.1", "token": tok, "iface": net.iface, "internet": "builtin", "mode": "builtin"}
