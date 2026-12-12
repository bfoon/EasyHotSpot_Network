"""ZKTeco attendance machines (and other "ADMS push" terminals: Entropia, ZKBio, SpeedFace, uFace, MB/IN/K series…).

The machine calls the box (Comm. › Cloud server setting: server = this box, port 8081 or 80, HTTPS off):
  GET  /iclock/cdata?SN=…&options=all     hello: the box answers with its options (send everything, in real time)
  POST /iclock/cdata?SN=…&table=ATTLOG    punches: PIN, time, status (in / out / break…), verify (finger, face, card)
  POST /iclock/cdata?SN=…&table=OPERLOG   users added on the machine (names learnt), operations
  GET  /iclock/getrequest?SN=…            "anything for me?" — staff to add, reboot, open the door
  POST /iclock/devicecmd?SN=…             results of those commands

Adding one is easy: Sense › Attendance › Add a machine opens a pairing window (10 minutes): the first machines that
call in that time are accepted, with the name and area typed there.  A serial number typed in advance is accepted
whenever it calls.  Any other machine waits under the wizard's "waiting" list until an administrator accepts it.

Machines on the office network are heard by default; machines calling over the internet only when "Accept machines
over the internet" is on (that opens port 8081 on the internet lines), and only from the public addresses listed
there, if any."""
import datetime
import ipaddress
import logging

from django.http import HttpResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from ..catalog import ZK_STATUS, ZK_VERIFY
from ..services import signals
from . import GatewayError

log = logging.getLogger("ehs.iot")


def _txt(s, status=200):
    return HttpResponse(s, content_type="text/plain", status=status)


def gateway():
    """The ZKTeco gateway (made on first contact when none exists: machines then wait to be accepted)."""
    from ..models import Gateway
    gw = Gateway.objects.filter(kind="zkteco", enabled=True).first()
    if gw is None and not Gateway.objects.filter(kind="zkteco").exists():
        gw = Gateway.objects.create(kind="zkteco", name="Attendance machines", status="waiting",
                                    config={"auto_accept": False})
    return gw


def net_of(ip):
    """"lan" for the office side (private, loopback, link-local), "internet" for everything else (CGNAT included:
    a machine behind a mobile router arrives through the internet)."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return "internet"
    if a.is_loopback or a.is_link_local:
        return "lan"
    if a.version == 4 and a in ipaddress.ip_network("100.64.0.0/10"):
        return "internet"
    return "lan" if a.is_private else "internet"


def _in(ip, text):
    nets = [n.strip() for n in (text or "").replace(",", "\n").splitlines() if n.strip()]
    if not nets:
        return True
    try:
        a = ipaddress.ip_address(ip)
        return any(a in ipaddress.ip_network(n, strict=False) for n in nets)
    except ValueError:
        return False


def allowed(gw, ip):
    if not _in(ip, gw.cfg("allow_from")):
        return False
    if net_of(ip) == "internet":
        from ..models import IotSettings
        s = IotSettings.get()
        return s.zk_online and _in(ip, s.zk_online_from)
    return True


def heard(gw, sn, ip, state):
    """Machines that called but are not in use yet (shown in the wizard, to accept with one click)."""
    from ..models import Gateway
    h = dict(Gateway.objects.filter(pk=gw.pk).values_list("heard", flat=True).first() or {})
    old = h.get(sn) or {}
    if old.get("state") == state and old.get("ip") == ip and timezone.now().timestamp() - old.get("at", 0) < 60:
        return
    h[sn] = {"ip": ip, "net": net_of(ip), "state": state, "at": timezone.now().timestamp()}
    if len(h) > 100:
        h = dict(sorted(h.items(), key=lambda kv: -kv[1].get("at", 0))[:100])
    Gateway.objects.filter(pk=gw.pk).update(heard=h)


def pairing():
    """(open?, name, area) of the pairing window."""
    from ..models import IotSettings
    s = IotSettings.get()
    return bool(s.zk_pair_until and s.zk_pair_until > timezone.now()), s.zk_pair_name, s.zk_pair_area


def _paired(t, sn, ip, pname, parea):
    """The machine that called during the pairing window: accepted, named, and the window closes (one machine per
    "Wait for it", so two machines never get each other's name)."""
    from django.core.cache import cache

    from ..models import IotSettings, Thing
    name = pname or t.name
    if pname and Thing.objects.filter(name=name).exclude(pk=t.pk).exists():
        name = f"{pname} {sn[-4:]}"
    Thing.objects.filter(pk=t.pk).update(enabled=True, reviewed=True, name=name[:80], area=(parea or t.area)[:80])
    IotSettings.objects.update(zk_pair_until=None)
    cache.set("iot:zk:paired", {"sn": sn, "name": name, "ip": ip, "at": timezone.now().isoformat()}, 3600)
    log.info("attendance machine %s paired as %s", sn, name)
    t.refresh_from_db()
    return t


def terminal(gw, sn, ip, create=True):
    from ..models import Thing
    t = Thing.objects.filter(gateway=gw, ext_id=f"zk:{sn}").first()
    if t is None:
        t = Thing.objects.filter(ext_id=f"zk:{sn}", kind="attendance", gateway=None).first()   # serial typed first
        if t:
            Thing.objects.filter(pk=t.pk).update(gateway=gw)
            t.gateway = gw
    paired, pname, parea = pairing()
    if t is None and create:
        auto = bool(gw.cfg("auto_accept")) or paired
        t = Thing.objects.create(gateway=gw, ext_id=f"zk:{sn}", name=f"Attendance {sn[-6:]}", kind="attendance",
                                 enabled=auto, reviewed=auto, zone="info",
                                 info={"via": "ZKTeco push", "serial": sn, "ip": ip, "net": net_of(ip)})
        log.info("new attendance machine %s from %s (%s)", sn, ip, "accepted" if auto else "waiting")
        if paired:
            t = _paired(t, sn, ip, pname, parea)
    elif t is not None and not t.enabled and paired and not t.reviewed:
        t = _paired(t, sn, ip, pname, parea)
    if t is not None:
        heard(gw, sn, ip, "in use" if t.enabled else "waiting")
        info = dict(t.info or {}, ip=ip, serial=sn, net=net_of(ip), via="ZKTeco push")
        Thing.objects.filter(pk=t.pk).update(last_seen=timezone.now(), info=info)
        t.info = info
        if t.enabled and (t.state or {}).get("online") is not True:
            signals.set_online(t, True)
    return t


def _stamp(t, key):
    v = (t.config or {}).get(key)
    return str(v) if v not in (None, "") else "None"


def options(t, sn):
    return "\n".join([
        f"GET OPTION FROM: {sn}",
        f"ATTLOGStamp={_stamp(t, 'ATTLOGStamp')}",
        f"OPERLOGStamp={_stamp(t, 'OPERLOGStamp')}",
        "ATTPHOTOStamp=None",
        "ErrorDelay=30",
        "Delay=5",
        "TransTimes=00:00;14:05",
        "TransInterval=1",
        "TransFlag=TransData AttLog OpLog EnrollUser ChgUser",
        f"TimeZone={_tz_hours()}",
        "Realtime=1",
        "Encrypt=None",
        "ServerVer=EasyHotSpot",
    ]) + "\n"


def _tz_hours():
    off = timezone.localtime().utcoffset() or datetime.timedelta()
    return int(off.total_seconds() // 3600)


def _aware(s):
    try:
        d = datetime.datetime.strptime(s.strip(), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return timezone.make_aware(d, timezone.get_current_timezone())


def save_attlog(t, body):
    """Lines of PIN \\t time \\t status \\t verify \\t workcode …  Returns how many were taken."""
    from ..services import attendance
    n = 0
    for line in body.splitlines():
        f = line.split("\t")
        if len(f) < 2 or not f[0].strip():
            continue
        at = _aware(f[1])
        if at is None:
            continue
        status = int(f[2]) if len(f) > 2 and f[2].strip().lstrip("-").isdigit() else 255
        verify = int(f[3]) if len(f) > 3 and f[3].strip().isdigit() else -1
        method = ZK_VERIFY.get(verify, "other")
        attendance.record_punch(pin=f[0].strip(), at=at, thing=t, method=method,
                                direction=ZK_STATUS.get(status, "auto") if getattr(t, "cfg_dir", True) else "auto",
                                raw=line[:300])
        n += 1
    if n:
        signals.update(t, {"access": "granted"})
    return n


def save_operlog(t, gw, body):
    """USER lines teach the box the names typed on the machine (new people are added)."""
    from ..models import Person
    n = 0
    for line in body.splitlines():
        n += 1
        if not line.startswith("USER "):
            continue
        kv = dict(p.split("=", 1) for p in line[5:].split("\t") if "=" in p)
        pin, name, card = kv.get("PIN", "").strip(), kv.get("Name", "").strip(), kv.get("Card", "").strip()
        if not pin or not gw.cfg("import_users", True):
            continue
        p = Person.objects.filter(pin=pin).first()
        if p is None:
            Person.objects.create(name=name or f"User {pin}", pin=pin, card=card if card not in ("0", "[0000000000]") else "")
        elif name and p.name.startswith("User ") and p.name != name:
            Person.objects.filter(pk=p.pk).update(name=name)
    return n


@csrf_exempt
def cdata(request):
    from ..models import Thing
    sn = (request.GET.get("SN") or "").strip()[:40]
    if not sn:
        return _txt("ERROR: no SN", 400)
    gw = gateway()
    if gw is None:
        return _txt("ERROR: attendance machines are turned off", 403)
    ip = getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR", "")
    if not allowed(gw, ip):
        heard(gw, sn, ip, "refused: " + ("internet machines are off" if net_of(ip) == "internet" else
                                        "not an allowed network"))
        return _txt("ERROR: not allowed", 403)
    t = terminal(gw, sn, ip)
    if request.method == "GET":
        return _txt(options(t, sn))
    if not t.enabled:                              # waiting to be accepted: the machine keeps its records and
        return _txt("ERROR: waiting for approval on the box", 403)      # sends them again once accepted
    table = (request.GET.get("table") or "").upper()
    body = request.body.decode("utf-8", "replace") if table != "ATTPHOTO" else ""
    stamp = request.GET.get("Stamp")
    t.cfg_dir = bool(gw.cfg("use_status", True))
    if table == "ATTLOG":
        n = save_attlog(t, body)
        if stamp:
            Thing.objects.filter(pk=t.pk).update(config=dict(t.config or {}, ATTLOGStamp=stamp))
        return _txt(f"OK: {n}")
    if table == "OPERLOG":
        n = save_operlog(t, gw, body)
        if stamp:
            Thing.objects.filter(pk=t.pk).update(config=dict(t.config or {}, OPERLOGStamp=stamp))
        return _txt(f"OK: {n}")
    return _txt("OK")


@csrf_exempt
def getrequest(request):
    from ..models import TerminalCommand, Thing
    sn = (request.GET.get("SN") or "").strip()[:40]
    gw = gateway()
    if not sn or gw is None:
        return _txt("OK")
    ip = getattr(request, "client_ip", None) or request.META.get("REMOTE_ADDR", "")
    if not allowed(gw, ip):
        return _txt("OK")
    t = terminal(gw, sn, ip)
    if request.GET.get("INFO"):
        parts = request.GET["INFO"].split(",")
        keys = ["firmware", "users", "fingers", "punches", "ip", "finger_alg", "face_alg", "faces_needed", "faces"]
        info = dict(t.info or {}, **{k: v for k, v in zip(keys, parts) if v})
        Thing.objects.filter(pk=t.pk).update(info=info)
    if not t.enabled:
        return _txt("OK")
    cmds = list(TerminalCommand.objects.filter(thing=t, sent_at=None)[:20])
    if not cmds:
        return _txt("OK")
    TerminalCommand.objects.filter(pk__in=[c.pk for c in cmds]).update(sent_at=timezone.now())
    return _txt("".join(f"C:{c.pk}:{c.command}\n" for c in cmds))


@csrf_exempt
def devicecmd(request):
    from ..models import TerminalCommand
    body = request.body.decode("utf-8", "replace")
    for line in body.splitlines():
        kv = dict(p.split("=", 1) for p in line.split("&") if "=" in p)
        cid = kv.get("ID", "")
        if cid.isdigit():
            TerminalCommand.objects.filter(pk=int(cid)).update(done_at=timezone.now(),
                                                              result=f"{kv.get('Return', '')} {kv.get('CMD', '')}"[:60])
    return _txt("OK")


@csrf_exempt
def ping(request):
    return _txt("OK")


def command(thing, cmd, value=None):
    from ..models import TerminalCommand
    from ..services import attendance
    if cmd == "sync":
        n = attendance.sync_people(thing)
        return f"{n} people queued for {thing.name}"
    words = {"reboot": "REBOOT", "open": "CONTROL DEVICE 01010105", "unlock": "CONTROL DEVICE 01010105",
             "clear_alarm": "CONTROL DEVICE 02000000", "info": "INFO", "check": "CHECK"}
    if cmd not in words:
        raise GatewayError(f"an attendance machine takes sync, reboot, open — not {cmd}")
    TerminalCommand.objects.create(thing=thing, command=words[cmd])
    return f"{thing.name}: {cmd} (picked up within seconds)"
