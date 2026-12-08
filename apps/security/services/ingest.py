"""
Turns raw signals (Suricata eve.json, sshd, admin / portal / API logins, Sentinel analytics)
into SecurityEvents, then scores attackers, correlates incidents, alerts the security team
and triggers active response.
"""
import datetime
import ipaddress
import json
import logging

from django.core.cache import cache
from django.db.models import F
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..models import SEV_NAME, Incident, SecurityEvent, SecuritySettings, Suppression

log = logging.getLogger("ehs.security")
POINTS = {1: 100, 2: 50, 3: 15, 4: 3, 5: 0}
SCORE_WINDOW = 600
AGG_SECONDS = 120
INCIDENT_WINDOW = datetime.timedelta(hours=6)
SURI_SEV = {1: 2, 2: 3, 3: 4, 4: 5}


# --------------------------------------------------------------- parsing
def from_eve(obj):
    """One eve.json record -> event dict, or None (stats are cached, flows ignored)."""
    et = obj.get("event_type")
    if et == "stats":
        st = obj.get("stats", {})
        cache.set("security:ids-stats", {
            "at": obj.get("timestamp"), "uptime": st.get("uptime"),
            "packets": (st.get("capture", {}) or {}).get("kernel_packets") or st.get("decoder", {}).get("pkts"),
            "drops": (st.get("capture", {}) or {}).get("kernel_drops"),
            "alerts": (st.get("detect", {}) or {}).get("alert"),
            "flows": (st.get("flow", {}) or {}).get("total") if isinstance(st.get("flow"), dict) else None,
            "ips_blocked": (st.get("ips", {}) or {}).get("blocked") if isinstance(st.get("ips"), dict) else None,
        }, 600)
        return None
    if et in ("dns", "tls", "http"):
        _count_domain(obj)
        return None
    base = {
        "ts": parse_datetime(obj.get("timestamp", "")) or timezone.now(),
        "src_ip": obj.get("src_ip"), "src_port": obj.get("src_port"),
        "dst_ip": obj.get("dest_ip"), "dst_port": obj.get("dest_port"),
        "proto": (obj.get("proto") or "")[:10], "app_proto": (obj.get("app_proto") or "")[:20],
        "mac": ((obj.get("ether") or {}).get("src_mac") or "")[:17],
        "hostname": _host_of(obj), "raw": _slim(obj), "source": "ids",
    }
    if et == "alert":      # IPS drops arrive as alerts with action "blocked" (drop records would double-count)
        a = obj.get("alert") or {}
        sev = SURI_SEV.get(int(a.get("severity") or 3), 4)
        md = a.get("metadata") or {}
        try:
            sev = int((md.get("ehs_severity") or [sev])[0])
        except (TypeError, ValueError):
            pass
        if (a.get("signature") or "").startswith("SURICATA ") or 2200000 <= int(a.get("signature_id") or 0) < 2300000:
            # Suricata's own decoder / stream / app-layer anomalies (out-of-window FIN, bad TCP timestamps …).
            # Lossy Wi-Fi and busy links produce them all the time: shown, never scored.  Found with
            # EasyHotSpot Lab — before this, ordinary customers on a busy hotspot got quarantined.
            sev = 5
        act = a.get("action", "allowed")
        base.update(severity=sev, signature=(a.get("signature") or "Unknown alert")[:255], sid=a.get("signature_id"),
                    category=(a.get("category") or "")[:80],
                    action="dropped" if act == "blocked" else "alert")
        return base
    if et == "anomaly":
        an = obj.get("anomaly") or {}
        if an.get("type") != "applayer":
            return None
        base.update(severity=5, signature=f"Protocol anomaly: {an.get('event', 'unknown')}"[:255],
                    category=f"Anomaly ({an.get('app_proto') or base['app_proto'] or 'app'})"[:80])
        return base
    return None


def _host_of(obj):
    for path in (("http", "hostname"), ("tls", "sni")):
        v = (obj.get(path[0]) or {}).get(path[1])
        if v:
            return str(v)[:255]
    d = obj.get("dns") or {}
    q = d.get("rrname") or ((d.get("queries") or [{}])[0] or {}).get("rrname")
    return str(q)[:255] if q else ""


def _slim(obj):
    keep = {k: obj[k] for k in ("timestamp", "flow_id", "in_iface", "event_type", "src_ip", "src_port", "dest_ip",
                                "dest_port", "proto", "app_proto", "alert", "http", "tls", "dns", "anomaly", "flow",
                                "direction") if k in obj}
    s = json.dumps(keep, default=str)
    return keep if len(s) < 6000 else {k: keep[k] for k in keep if k not in ("http", "flow")}


def _count_domain(obj):
    host = _host_of(obj).lower().rstrip(".")
    if not host:
        return
    day = timezone.now().strftime("%Y%m%d")
    key = f"security:domains:{day}"
    d = cache.get(key) or {}
    if len(d) < 20000 or host in d:
        d[host] = d.get(host, 0) + 1
        cache.set(key, d, 3 * 86400)


def top_domains(days=1, limit=20):
    out = {}
    for i in range(days):
        day = (timezone.now() - datetime.timedelta(days=i)).strftime("%Y%m%d")
        for k, v in (cache.get(f"security:domains:{day}") or {}).items():
            out[k] = out.get(k, 0) + v
    return sorted(out.items(), key=lambda kv: -kv[1])[:limit]


# --------------------------------------------------------------- record
def _suppressions():
    sup = cache.get("security:suppressions")
    if sup is None:
        now = timezone.now()
        sup = [(s.pk, s.sid, s.signature, s.ip) for s in Suppression.objects.all() if not s.until or s.until > now]
        cache.set("security:suppressions", sup, 60)
    return sup


def _suppressed(ev):
    for pk, sid, sig, ip in _suppressions():
        if sid and ev.get("sid") != sid:
            continue
        if sig and sig.lower() not in (ev.get("signature") or "").lower():
            continue
        if ip and ev.get("src_ip") != ip:
            continue
        if sid or sig or ip:
            Suppression.objects.filter(pk=pk).update(hits=F("hits") + 1)
            return True
    return False


def _local_nets():
    nets = cache.get("security:local-nets")
    if nets is None:
        from apps.network.models import Network
        nets = []
        for n in Network.objects.all():
            try:
                nets.append((str(ipaddress.ip_interface(n.cidr).network), n.zone))
            except ValueError:
                pass
        cache.set("security:local-nets", nets, 120)
    return nets


def _zone(ip):
    try:
        a = ipaddress.ip_address(str(ip))
    except ValueError:
        return None
    for net, zone in _local_nets():
        if a in ipaddress.ip_network(net):
            return zone
    return None


def _enrich(ev):
    sz, dz = _zone(ev.get("src_ip")), _zone(ev.get("dst_ip"))
    ev.setdefault("direction", "internal" if sz and dz else "outbound" if sz else "inbound" if dz else "")
    if sz == "hotspot" and not ev.get("drill"):
        try:     # EasyHotSpot Lab: a simulated device during a run — a drill, not a real attack
            from apps.lab.services import is_drill
            ev["drill"] = is_drill(ev.get("src_ip"), ev.get("mac"))
        except Exception:
            ev["drill"] = False
    if sz == "hotspot" and not ev.get("who"):
        from apps.hotspot.models import Session
        s = Session.objects.filter(ip=ev["src_ip"], status="active").select_related("voucher", "member").first()
        if s:
            ev["who"], ev["mac"] = s.label[:120], ev.get("mac") or (s.mac or "")
    return ev


def record(ev, score=True, correlate=True):
    """Store one event (aggregating repeats), then score / correlate.  Returns the SecurityEvent or None."""
    if not ev.get("signature"):
        return None
    if _suppressed(ev):
        return None
    ev = _enrich(dict(ev))
    sev = int(ev.get("severity") or 3)
    now = timezone.now()
    import hashlib
    agg_key = "security:agg:" + hashlib.sha1(
        f"{ev.get('sid') or ev['signature'][:80]}|{ev.get('src_ip')}|{ev.get('dst_ip') if sev > 3 else ''}".encode()).hexdigest()
    pk = cache.get(agg_key)
    obj = None
    if pk:
        n = SecurityEvent.objects.filter(pk=pk).update(count=F("count") + 1, last_seen=now)
        obj = SecurityEvent.objects.filter(pk=pk).first() if n else None
    if obj is None:
        fields = {f.name for f in SecurityEvent._meta.get_fields()}
        data = {k: v for k, v in ev.items() if k in fields and v not in (None, "")}
        data.setdefault("severity", sev)
        obj = SecurityEvent.objects.create(**data)
        cache.set(agg_key, str(obj.pk), AGG_SECONDS)
    src = ev.get("src_ip")
    if correlate and sev <= 3 and src:
        _correlate(obj, src)
    if score and src and sev <= 4:
        total = add_points(src, POINTS.get(sev, 0))
        ss = SecuritySettings.get()
        if ss.auto_block and total >= ss.block_score:
            _auto_respond(src, obj, total)
    return obj


def add_points(ip, pts):
    key = f"security:score:{ip}"
    now = timezone.now().timestamp()
    hist = [(t, p) for t, p in (cache.get(key) or []) if now - t < SCORE_WINDOW]
    if pts:
        hist.append((now, pts))
    cache.set(key, hist, SCORE_WINDOW)
    return sum(p for _, p in hist)


def score_of(ip):
    return add_points(ip, 0)


def _auto_respond(ip, ev, total):
    from ..models import BlockedHost
    from .response import BlockRefused, block
    if BlockedHost.objects.filter(ip=ip, active=True).exists():
        return
    if cache.get(f"security:refused:{ip}"):
        return
    try:
        inc = ev.incident if ev.incident_id else None
        block(ip, f"threat score {total} — last: {ev.signature}", by="auto", incident=inc)
        cache.delete(f"security:score:{ip}")
    except BlockRefused as e:
        cache.set(f"security:refused:{ip}", 1, 3600)
        log.info("auto-block skipped: %s", e)
        SecurityEvent.objects.create(source="response", severity=4, category="Active response", action="allowed",
                                     signature=f"Not blocked: {e}"[:255], src_ip=ip)


def _correlate(ev, src):
    since = timezone.now() - INCIDENT_WINDOW
    key = f"{'lab' if ev.drill else 'src'}:{src}"
    inc = Incident.objects.filter(key=key, last_seen__gte=since).exclude(
        status__in=["resolved", "false_positive"]).first()
    pts = POINTS.get(ev.severity, 0)
    if inc is None:
        role = {"outbound": "Infected client?", "internal": "Internal threat", "inbound": "Attack"}.get(ev.direction,
                                                                                                         "Threat")
        who = f" ({ev.who})" if ev.who else ""
        inc = Incident.objects.create(
            key=key, attacker=src, severity=ev.severity, drill=ev.drill,
            title=((f"[Lab drill] " if ev.drill else "") + f"{role}: {ev.signature[:120]} — {src}{who}")[:200],
            first_seen=ev.ts, last_seen=timezone.now(), event_count=1, score=pts,
            summary=f"First seen {timezone.localtime(ev.ts):%d %b %H:%M}: {ev.signature}")
    else:
        inc.event_count += 1
        inc.score += pts
        inc.last_seen = timezone.now()
        if ev.severity < inc.severity:
            inc.severity = ev.severity
            inc.title = f"{inc.title.split(':')[0]}: {ev.signature[:120]} — {src}"[:200]
            inc.notified = False
        sigs = inc.summary.count("\n") < 12 and ev.signature not in inc.summary
        if sigs:
            inc.summary += f"\nAlso: {ev.signature}"
        inc.save()
    SecurityEvent.objects.filter(pk=ev.pk).update(incident=inc)
    ev.incident = inc
    ss = SecuritySettings.get()
    if inc.drill:
        return                       # lab simulation: shown in the security log, never sent to the team
    if not inc.notified and inc.severity <= ss.alert_min_severity:
        alert_team(inc)


def alert_team(inc):
    from apps.monitoring.services import notify
    level = "critical" if inc.severity <= 1 else "warning" if inc.severity <= 3 else "info"
    msg = (f"Severity: {SEV_NAME.get(inc.severity)} · {inc.event_count} event(s) · score {inc.score}\n"
           f"Attacker: {inc.attacker}\n{inc.summary[:800]}\n\nOpen: /security/incidents/{inc.pk}/")
    notify(level, "security", f"Security incident: {inc.title}"[:160], msg, dedupe_minutes=30)
    Incident.objects.filter(pk=inc.pk).update(notified=True)


# ------------------------------------------------------------ other feeds
def from_ssh_journal(entry):
    """journalctl -o json record from sshd -> event dict or None."""
    msg = entry.get("MESSAGE") or ""
    if isinstance(msg, list):
        msg = bytes(msg).decode(errors="replace")
    import re
    m = re.search(r"Failed (password|publickey) for (invalid user )?(\S+) from (\S+) port (\d+)", msg)
    if m:
        return {"source": "ssh", "severity": 4, "category": "SSH login failure",
                "signature": f"SSH login failed for {'unknown user ' if m.group(2) else ''}{m.group(3)}"[:255],
                "src_ip": m.group(4), "src_port": int(m.group(5)), "dst_port": 22, "proto": "TCP", "app_proto": "ssh",
                "raw": {"message": msg[:500]}}
    m = re.search(r"Invalid user (\S*) from (\S+)", msg)
    if m:
        return {"source": "ssh", "severity": 4, "category": "SSH login failure",
                "signature": "SSH login attempt with an unknown user name", "src_ip": m.group(2),
                "app_proto": "ssh", "raw": {"message": msg[:500]}}
    m = re.search(r"Accepted (\S+) for (\S+) from (\S+) port (\d+)", msg)
    if m:
        from .response import note_admin_ip
        note_admin_ip(m.group(3))
        return {"source": "ssh", "severity": 5, "category": "SSH login",
                "signature": f"SSH login as {m.group(2)} ({m.group(1)})", "src_ip": m.group(3), "app_proto": "ssh",
                "action": "allowed", "raw": {"message": msg[:500]}}
    return None


def from_usb_journal(entry):
    """`logger -t ehs-usb` line written by the Console Guard udev rule -> event dict or None."""
    import re
    msg = entry.get("MESSAGE") or ""
    if isinstance(msg, list):
        msg = bytes(msg).decode(errors="replace")
    m = re.search(r"usb-add vendor=(\S*) product=(\S*) interfaces=(\S*) name=(.*)$", msg)
    if not m:
        return None
    vendor, product, ifaces, name = m.group(1), m.group(2), m.group(3), m.group(4).strip().replace("_", " ")
    kind, sev = "USB device", 4
    if re.search(r":0301", ifaces):           # HID boot keyboard: the tool of "type commands in 2 seconds" attacks
        kind, sev = "keyboard", 3
    elif re.search(r":08", ifaces):
        kind, sev = "USB drive", 3
    elif re.search(r":(02|0a|e0|ef)", ifaces):
        kind = "network adapter or modem"
    return {"source": "system", "severity": sev, "category": "Console USB",
            "signature": f"A {kind} was plugged into the box: {name or 'unknown'} ({vendor}:{product})"[:255],
            "app_proto": "usb", "direction": "internal", "raw": {"message": msg[:500]}}


def from_journal(entry):
    """One journal record followed by ehs-secd: sshd, or a USB device plugged into the box."""
    if entry.get("SYSLOG_IDENTIFIER") == "ehs-usb":
        return from_usb_journal(entry)
    return from_ssh_journal(entry)


def handle_journal(entry):
    """Parse, record, and for a keyboard or a USB drive plugged into the box, alert at once."""
    ev = from_journal(entry)
    if not ev:
        return None
    out = record(ev)
    if ev.get("category") == "Console USB" and ev["severity"] <= 3:
        from apps.monitoring.services import notify
        notify("warning", "security", ev["signature"][:160],
               "Someone plugged this into the box. If it was not you or your staff, check the box: a USB keyboard can "
               "type commands, a USB drive can carry files.", dedupe_minutes=5)
    return out


def ingest_eve_line(line):
    line = line.strip()
    if not line:
        return None
    try:
        obj = json.loads(line)
    except ValueError:
        return None
    ev = from_eve(obj)
    return record(ev) if ev else None
