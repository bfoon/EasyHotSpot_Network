"""
Security posture: a checklist of how well the box is protected, a 0–100 score, and
one-click fixes.  Fixes change EasyHotSpot settings (then need Apply) or ask the root
agent for a narrow, named action — never arbitrary commands.
"""
import datetime
import ipaddress

from django.contrib.auth import get_user_model
from django.utils import timezone

from agent import client as agent

from ..models import Finding, SecuritySettings

WEIGHT = {1: 30, 2: 15, 3: 7, 4: 3, 5: 0}
RISKY_PORTS = {23: "Telnet", 445: "SMB", 3389: "Remote Desktop", 3306: "MySQL", 1433: "MS SQL", 5900: "VNC",
               6379: "Redis", 27017: "MongoDB", 21: "FTP", 135: "MS RPC", 139: "NetBIOS"}


def _ports(spec):
    out = set()
    for part in str(spec).replace(" ", "").split(","):
        if "-" in part:
            a, _, b = part.partition("-")
            if a.isdigit() and b.isdigit() and int(b) - int(a) < 5000:
                out.update(range(int(a), int(b) + 1))
        elif part.isdigit():
            out.add(int(part))
    return out


def checks(facts=None):
    """Yields finding dicts: key, severity, title, detail, fix_label, fix_url, auto_fix, ok."""
    from apps.backup.models import BackupFile
    from apps.firewall.models import FirewallSettings, PortForward
    from apps.monitoring.models import AlertChannel
    from apps.network.models import NetworkSettings
    if facts is None:
        try:
            facts = agent.call("security_probe", timeout=30)
        except agent.AgentError:
            facts = {}
    ss = SecuritySettings.get()
    fs = FirewallSettings.get()
    ns = NetworkSettings.get()
    U = get_user_model()

    factory = [u.username for u in U.objects.filter(is_active=True) if u.check_password("easyhotspot")]
    yield dict(key="factory_password", severity=1, ok=not factory,
               title="An account still uses the factory password",
               detail=f"Accounts: {', '.join(factory)}. Anyone who knows EasyHotSpot can sign in.",
               fix_label="Change password", fix_url="/account/")
    yield dict(key="initial_password_file", severity=3, ok=not facts.get("initial_password_file"),
               title="The first-boot password file is still on disk",
               detail="/etc/easyhotspot/initial-admin-password should be removed after the first login.",
               fix_label="Remove it", auto_fix=True)
    yield dict(key="ids_off", severity=2, ok=ss.mode != "off",
               title="Intrusion detection (IDS/IPS) is off",
               detail="Turn on EasyHotSpot Shield to detect infected clients, scans and attacks on the box.",
               fix_label="Turn on IDS", auto_fix=True)
    stale = not ss.rules_updated_at or ss.rules_updated_at < timezone.now() - datetime.timedelta(days=7)
    yield dict(key="rules_stale", severity=3, ok=ss.mode == "off" or not stale,
               title="Threat rules are missing or older than 7 days",
               detail=("Only EasyHotSpot's built-in detections are loaded. Update to get the Emerging Threats rules "
                       "(about 40 000 signatures) — needs internet."),
               fix_label="Update rules now", auto_fix=True)
    if ss.mode != "off" and facts.get("ids_service") not in (None, "", "active"):
        yield dict(key="ids_not_running", severity=2, ok=False, title="The IDS engine is not running",
                   detail=f"ehs-suricata is {facts.get('ids_service')}. Press Apply, or look at Security › IDS/IPS.",
                   fix_label="Open IDS/IPS", fix_url="/security/ids/")
    else:
        yield dict(key="ids_not_running", severity=2, ok=True, title="The IDS engine is not running")
    yield dict(key="mgmt_from_wan", severity=2, ok=not fs.wan_access,
               title="The web UI and SSH are open to the internet (WAN)",
               detail="Use the TapTap tunnel, WireGuard or 'management allowed from' a fixed IP instead.",
               fix_label="Close WAN management", auto_fix=True)
    wide = []
    for x in (fs.mgmt_allow_from or "").replace(",", "\n").splitlines():
        try:
            n = ipaddress.ip_network(x.strip(), strict=False)
        except ValueError:
            continue
        if n.prefixlen < 8 or (not n.is_private and n.prefixlen < 24):
            wide.append(str(n))
    yield dict(key="mgmt_wide", severity=2, ok=not wide,
               title="Management is allowed from very large networks",
               detail=f"Too wide: {', '.join(wide)}.", fix_label="Remove the wide entries", auto_fix=True)
    yield dict(key="bruteforce_off", severity=3, ok=fs.bruteforce, title="SSH brute-force protection is off",
               detail="Repeated SSH attempts are not rate-limited.", fix_label="Turn it on", auto_fix=True)
    yield dict(key="hotspot_not_isolated", severity=2, ok=fs.isolate_hotspot,
               title="Hotspot users can reach your private LAN",
               detail="Paying users can see office PCs, cameras and printers.", fix_label="Isolate the hotspot",
               auto_fix=True)
    yield dict(key="doh_open", severity=4, ok=ns.block_doh, title="DNS-over-HTTPS bypass is not blocked",
               detail="Clients can bypass the walled garden and DNS filtering with DoH.", fix_label="Block DoH",
               auto_fix=True)
    yield dict(key="no_conn_limit", severity=4, ok=bool(fs.conn_limit_per_client),
               title="No per-client connection limit",
               detail="One infected phone or torrent client can exhaust the connection table.",
               fix_label="Limit to 500", auto_fix=True)
    risky = []
    for pf in PortForward.objects.filter(enabled=True):
        hit = _ports(pf.ext_port) & set(RISKY_PORTS) | ({pf.to_port} & set(RISKY_PORTS) if pf.to_port else set())
        if hit and not pf.src:
            risky.append(f"{pf.ext_port}→{pf.to_ip} ({', '.join(RISKY_PORTS[p] for p in sorted(hit))})")
    yield dict(key="risky_forwards", severity=2, ok=not risky,
               title="Risky services are exposed to the whole internet",
               detail="Port forwards: " + "; ".join(risky[:6]), fix_label="Disable these forwards", auto_fix=True)
    sec_channels = AlertChannel.objects.filter(enabled=True)
    has_sec = any(getattr(c, "scope", "all") in ("all", "security") for c in sec_channels)
    yield dict(key="no_security_alerts", severity=3, ok=has_sec,
               title="Nobody is alerted about security incidents",
               detail="Add an e-mail, Telegram or webhook channel for the security team.",
               fix_label="Add a channel", fix_url="/monitoring/channels/")
    recent = BackupFile.objects.filter(created__gte=timezone.now() - datetime.timedelta(days=7)).exists()
    yield dict(key="no_recent_backup", severity=3, ok=recent, title="No backup in the last 7 days",
               detail="A backup lets you recover from a compromise or a dead disk.", fix_label="Open backups",
               fix_url="/backup/")
    from apps.core.models import ConsoleGuard
    cgd = ConsoleGuard.get()
    yield dict(key="console_no_pin", severity=4, ok=bool(cgd.pin_hash),
               title="The box's own screen has no console PIN",
               detail="The console on the box's screen is locked, but without a PIN only admin logins open it — a "
                      "short PIN is easier at the box, and wrong tries are slowed down and reported.",
               fix_label="Set a PIN", fix_url="/system/console/")
    yield dict(key="boot_menu_open", severity=3, ok=cgd.hardware_locked,
               title="Anyone at the box can edit its boot menu",
               detail="With a keyboard, someone can start the box with init=/bin/bash and get a root shell without "
                      "any password. Lock down the hardware: the boot menu then needs the recovery key.",
               fix_label="Lock down the hardware", fix_url="/system/console/")
    root = facts.get("ssh_permitrootlogin")
    yield dict(key="ssh_root_password", severity=2, ok=root in (None, "no", "prohibit-password", "without-password"),
               title="SSH allows root to log in with a password",
               detail="PermitRootLogin is 'yes'.", fix_label="Harden SSH", auto_fix=True)
    yield dict(key="no_auto_updates", severity=4, ok=facts.get("unattended_upgrades", True),
               title="Automatic security updates are off", detail="Ubuntu security fixes are not installed automatically.",
               fix_label="Turn on", auto_fix=True)
    yield dict(key="clock", severity=4, ok=facts.get("ntp_synced", True), title="The clock is not synchronised",
               detail="Logs and voucher times may be wrong; TLS can fail.", fix_label="Diagnostics",
               fix_url="/network/diag/")
    disk = facts.get("disk_used_pct")
    yield dict(key="disk", severity=3 if (disk or 0) < 95 else 2, ok=(disk or 0) < 88,
               title=f"Disk almost full ({disk}%)", detail="Logs and the database stop when the disk is full.",
               fix_label="Lower log retention", fix_url="/security/settings/")
    try:
        from apps.ai.models import AiSettings
        ai = AiSettings.get()
        yield dict(key="ai_autonomous", severity=4, ok=not (ai.enabled and ai.action_mode == "auto"),
                   title="The AI may act without approval",
                   detail="AI actions run without a human approving them first.",
                   fix_label="Require approval", auto_fix=True)
    except Exception:
        pass
    try:
        from ..models import MalwareSettings
        from . import antimalware as av
        ms = MalwareSettings.get()
        yield dict(key="malware_engine", severity=4, ok=av.engine_ready(),
                   title="The virus engine is not installed",
                   detail="Files coming into the box are only checked by type. ClamAV adds the signatures of known "
                          "viruses, trojans and worms.", fix_label="Malware protection", fix_url="/security/malware/")
        yield dict(key="ransomware_shield", severity=3, ok=ms.ransomware and ms.auto_freeze,
                   title="The ransomware shield does not stop an account",
                   detail="When a PC starts encrypting the files it syncs to the box, the shield should freeze that "
                          "account at once.", fix_label="Malware protection", fix_url="/security/malware/")
    except Exception:                                      # noqa: BLE001
        pass


def scan(facts=None):
    seen, now = set(), timezone.now()
    results = list(checks(facts))
    for r in results:
        seen.add(r["key"])
        f, _ = Finding.objects.get_or_create(key=r["key"], defaults={"title": r["title"]})
        if f.status == "accepted" and not r["ok"]:
            f.checked_at = now
            f.save(update_fields=["checked_at"])
            continue
        f.severity, f.title, f.detail = r["severity"], r["title"], r.get("detail", "")
        f.fix_label, f.fix_url, f.auto_fix = r.get("fix_label", ""), r.get("fix_url", ""), r.get("auto_fix", False)
        f.status = "fixed" if r["ok"] else "open"
        f.checked_at = now
        f.save()
    Finding.objects.exclude(key__in=seen).delete()
    s = score()
    SecuritySettings.get()
    SecuritySettings.objects.update(posture_score=s, last_posture_at=now)
    return s


def score():
    penalty = sum(WEIGHT.get(f.severity, 0) for f in Finding.objects.filter(status="open"))
    return max(0, 100 - penalty)


def grade(s):
    return "A" if s >= 90 else "B" if s >= 75 else "C" if s >= 60 else "D" if s >= 40 else "F"


def fix(key, by="admin"):
    """Run the one-click fix for a finding.  Returns a message; raises ValueError if not fixable."""
    from apps.firewall.models import FirewallSettings, PortForward
    from apps.network.models import NetworkSettings
    needs_apply = True
    if key == "initial_password_file":
        agent.call("security_fix", action="remove_initial_password")
        needs_apply, msg = False, "Removed the first-boot password file."
    elif key == "ids_off":
        ss = SecuritySettings.get()
        ss.mode = "ids"
        ss.save()
        msg = "IDS turned on (detect + active response)."
    elif key == "rules_stale":
        from ..tasks import update_rules
        update_rules.delay()
        needs_apply, msg = False, "Rule update started — it takes a minute or two."
    elif key == "mgmt_from_wan":
        fs = FirewallSettings.get()
        fs.wan_access = False
        fs.save()
        msg = "WAN management closed."
    elif key == "mgmt_wide":
        fs = FirewallSettings.get()
        keep = []
        for x in (fs.mgmt_allow_from or "").replace(",", "\n").splitlines():
            try:
                n = ipaddress.ip_network(x.strip(), strict=False)
            except ValueError:
                continue
            if not (n.prefixlen < 8 or (not n.is_private and n.prefixlen < 24)):
                keep.append(x.strip())
        fs.mgmt_allow_from = "\n".join(keep)
        fs.save()
        msg = "Wide management entries removed."
    elif key == "bruteforce_off":
        _set(FirewallSettings, bruteforce=True)
        msg = "SSH brute-force protection on."
    elif key == "hotspot_not_isolated":
        _set(FirewallSettings, isolate_hotspot=True)
        msg = "Hotspot isolated from the LAN."
    elif key == "doh_open":
        ns = NetworkSettings.get()
        ns.block_doh = True
        ns.save()
        msg = "DNS-over-HTTPS bypass blocked."
    elif key == "no_conn_limit":
        _set(FirewallSettings, conn_limit_per_client=500)
        msg = "Per-client connection limit set to 500."
    elif key == "risky_forwards":
        n = 0
        for pf in PortForward.objects.filter(enabled=True, src=""):
            if _ports(pf.ext_port) & set(RISKY_PORTS) or (pf.to_port in RISKY_PORTS):
                pf.enabled = False
                pf.save()
                n += 1
        msg = f"Disabled {n} risky port forward(s)."
    elif key == "ssh_root_password":
        agent.call("security_fix", action="ssh_harden")
        needs_apply, msg = False, "SSH hardened (root may only use keys)."
    elif key == "no_auto_updates":
        agent.call("security_fix", action="enable_unattended_upgrades")
        needs_apply, msg = False, "Automatic security updates turned on."
    elif key == "ai_autonomous":
        from apps.ai.models import AiSettings
        _set(AiSettings, action_mode="approve")
        needs_apply, msg = False, "AI actions now need approval."
    else:
        raise ValueError("This finding has no automatic fix.")
    if needs_apply:
        from apps.core.models import ApplianceSettings
        from apps.core.services.apply import recheck_dirty
        recheck_dirty()
        msg += " Press Apply to activate." if ApplianceSettings.get().config_dirty else ""
    Finding.objects.filter(key=key).update(status="fixed")
    from .ingest import record
    record({"source": "system" if by != "ai" else "ai", "severity": 5, "category": "Posture",
            "signature": f"Fixed '{key}' ({by}): {msg}"[:255]}, score=False, correlate=False)
    SecuritySettings.objects.update(posture_score=score())
    return msg


def _set(model, **kw):
    obj = model.get()
    for k, v in kw.items():
        setattr(obj, k, v)
    obj.save()
