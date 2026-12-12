"""ZKTeco attendance machines (and other "ADMS push" terminals: Entropia, ZKBio, SpeedFace, uFace, MB/IN/K series…).

The machine calls the box (Comm. › Cloud server setting: server = this box, port 8081 or 80, HTTPS off):
  GET  /iclock/cdata?SN=…&options=all     hello: the box answers with its options (send everything, in real time)
  POST /iclock/cdata?SN=…&table=ATTLOG    punches: PIN, time, status (in / out / break…), verify (finger, face, card)
  POST /iclock/cdata?SN=…&table=OPERLOG   users added on the machine (names learnt), operations
  GET  /iclock/getrequest?SN=…            "anything for me?" — staff to add, reboot, open the door
  POST /iclock/devicecmd?SN=…             results of those commands

A machine the box has never seen waits under Sense › Devices until an administrator accepts it (or every machine
is accepted when the gateway says so).  Only machines from the allowed networks are heard."""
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


def allowed(gw, ip):
    nets = [n.strip() for n in (gw.cfg("allow_from") or "").replace(",", "\n").splitlines() if n.strip()]
    if not nets:
        return True
    try:
        a = ipaddress.ip_address(ip)
        return any(a in ipaddress.ip_network(n, strict=False) for n in nets)
    except ValueError:
        return False


def terminal(gw, sn, ip, create=True):
    from ..models import Thing
    t = Thing.objects.filter(gateway=gw, ext_id=f"zk:{sn}").first()
    if t is None and create:
        auto = bool(gw.cfg("auto_accept"))
        t = Thing.objects.create(gateway=gw, ext_id=f"zk:{sn}", name=f"Attendance {sn[-6:]}", kind="attendance",
                                 enabled=auto, reviewed=auto, zone="info",
                                 info={"via": "ZKTeco push", "serial": sn, "ip": ip})
        log.info("new attendance machine %s from %s (%s)", sn, ip, "accepted" if auto else "waiting")
    if t is not None:
        info = dict(t.info or {}, ip=ip, serial=sn)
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
        return _txt("ERROR: not allowed", 403)
    t = terminal(gw, sn, ip)
    if request.method == "GET":
        return _txt(options(t, sn))
    if not t.enabled:
        return _txt("OK: 0")                       # waiting to be accepted: the machine keeps its records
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
