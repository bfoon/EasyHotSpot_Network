"""ZKTeco attendance machines on the network, reached by the box itself (TCP 4370 — the protocol ZKTime, ZKAccess
and most attendance software use).  Nothing to set on the machine except, at most, its Comm Key: the box finds it
(scan), reads its staff and every punch, keeps a live connection for punches as they happen, sets its clock, sends
staff to it and opens its door.

Works over a VPN too (a branch office reached through the box's link), and for machines whose firmware has no
"cloud server" (push) menu."""
import concurrent.futures
import datetime
import ipaddress
import logging
import socket
import time

from django.utils import timezone

from ..services import signals
from . import GatewayError, Worker
from . import zkproto as Z

log = logging.getLogger("ehs.iot")
RESYNC = 300                      # read every record again every 5 minutes (catches anything missed)


def aware(d):
    return timezone.make_aware(d, timezone.get_current_timezone()) if timezone.is_naive(d) else d


def _terminal(gw, info):
    sn = info.get("serial") or gw.host
    t = signals.thing_for(gw, f"zk:{sn}", name=gw.name, kind="attendance",
                          info={"via": "ZKTeco network (TCP 4370)", "net": "lan"})
    from ..models import Thing
    new_info = dict(t.info or {})
    new_info.update({k: v for k, v in info.items() if v not in (None, "")})
    new_info.update(ip=gw.host, via="ZKTeco network (TCP 4370)", net="lan", serial=sn)
    upd = {"info": new_info, "reviewed": True, "last_seen": timezone.now()}
    if not t.area and gw.cfg("area"):
        upd["area"] = gw.cfg("area")[:80]
    Thing.objects.filter(pk=t.pk).update(**upd)
    t.refresh_from_db()
    return t


def import_users(gw, users):
    from ..models import Person
    n = 0
    for u in users:
        pin, name = str(u.get("pin") or "").strip(), (u.get("name") or "").strip()
        if not pin:
            continue
        p = Person.objects.filter(pin=pin).first()
        if p is None:
            Person.objects.create(name=name or f"User {pin}", pin=pin, card=str(u.get("card") or "") if u.get("card")
                                  else "")
            n += 1
        elif name and p.name.startswith("User ") and p.name != name:
            Person.objects.filter(pk=p.pk).update(name=name)
    return n


def save_records(gw, t, recs, use_state=False):
    """Punches newer than the last one kept.  Returns how many."""
    from ..models import Gateway
    from ..services import attendance
    last = gw.cfg("last_at") or ""
    newest, n = last, 0
    for r in sorted(recs, key=lambda x: x["at"]):
        at = aware(r["at"])
        iso = at.isoformat()
        if last and iso <= last:
            continue
        attendance.record_punch(pin=r["pin"], at=at, thing=t, method=Z.VERIFY.get(r.get("verify"), "other"),
                                direction=Z.STATES.get(r.get("state"), "auto") if use_state else "auto",
                                raw=f"zk4370 verify={r.get('verify')} state={r.get('state')}")
        newest = max(newest, iso)
        n += 1
    if newest != last:
        cfg = dict(Gateway.objects.get(pk=gw.pk).config or {}, last_at=newest)
        Gateway.objects.filter(pk=gw.pk).update(config=cfg)
        gw.config = cfg
    return n


class ZkLanWorker(Worker):
    def work(self):
        gw = self.gw
        if not gw.host:
            raise GatewayError("no address")
        key = int(gw.get_password() or gw.cfg("comm_key") or 0)
        try:
            c = Z.Client(gw.host, gw.port or 4370, key, timeout=10).connect()
        except Z.ZKError as e:
            raise GatewayError(str(e)) from None
        t = None
        try:
            info = c.info()
            t = _terminal(gw, info)
            signals.set_online(t, True)
            users = c.users()
            if gw.cfg("import_users", True):
                import_users(gw, users)
            self.uids = {str(u["pin"]): u["uid"] for u in users}
            if gw.cfg("set_clock", True):
                mt = c.get_time()
                now = timezone.localtime().replace(tzinfo=None, microsecond=0)
                if mt and abs((mt - now).total_seconds()) > 60:
                    c.set_time(now)
                    log.info("%s: clock was %s, set to %s", gw.name, mt, now)
            n = save_records(gw, t, c.attendance(), gw.cfg("use_state", False))
            c.live(True)
            note = (f"{info.get('model') or 'ZKTeco'} {info.get('serial', '')} · {len(users)} staff · "
                    f"{info.get('records', '?')} records")
            self.status("ok", note + (f" · {n} new punch(es)" if n else ""))
            last_sync = time.time()
            while not self.stopped.is_set():
                ev = c.events(2.0)
                if ev:
                    save_records(gw, t, ev, gw.cfg("use_state", False))
                if self._commands(c, t):
                    break                                   # rebooting
                if time.time() - last_sync > RESYNC:
                    c.live(False)
                    save_records(gw, t, c.attendance(), gw.cfg("use_state", False))
                    c.live(True)
                    last_sync = time.time()
                    from ..models import Thing
                    Thing.objects.filter(pk=t.pk).update(last_seen=timezone.now())
                    self.status("ok", note)
        except (Z.ZKError, OSError, socket.timeout) as e:
            if t:
                signals.set_online(t, False)
            raise GatewayError(f"connection lost ({e})") from None
        finally:
            c.close()

    def _commands(self, c, t):
        from ..models import TerminalCommand
        for cmd in TerminalCommand.objects.filter(thing=t, sent_at=None)[:20]:
            TerminalCommand.objects.filter(pk=cmd.pk).update(sent_at=timezone.now())
            word, _, rest = cmd.command.partition(" ")
            ok, reboot = True, False
            try:
                if word == "UNLOCK":
                    ok = c.unlock(int(rest or 5))
                elif word == "USER":
                    pin, name, card = (rest.split("\t") + ["", "", ""])[:3]
                    uid = self.uids.get(pin) or (int(pin) if pin.isdigit() and int(pin) < 65000 else
                                                 max(list(self.uids.values()) + [0]) + 1)
                    c.set_user(uid, pin, name[:24], int(card) if card.isdigit() else 0)
                    self.uids[pin] = uid
                elif word == "DELUSER":
                    if rest in self.uids:
                        ok = c.delete_user(self.uids.pop(rest))
                elif word == "REBOOT":
                    c.restart()
                    reboot = True
                elif word == "CLOCK":
                    ok = c.set_time(timezone.localtime().replace(tzinfo=None, microsecond=0))
                elif word == "RESYNC":
                    c.live(False)
                    from ..models import Gateway
                    g = Gateway.objects.get(pk=self.gw_id)
                    g.config = dict(g.config or {}, last_at="")
                    Gateway.objects.filter(pk=g.pk).update(config=g.config)
                    self.gw.config = g.config
                    save_records(self.gw, t, c.attendance(), self.gw.cfg("use_state", False))
                    c.live(True)
                else:
                    ok = False
            except Z.ZKError as e:
                ok = False
                log.info("%s: %s failed: %s", t.name, word, e)
            TerminalCommand.objects.filter(pk=cmd.pk).update(done_at=timezone.now(), result="0" if ok else "-1")
            if reboot:
                return True
        return False


def command(thing, cmd, value=None):
    from ..models import TerminalCommand
    from ..services import attendance
    if cmd == "sync":
        return f"{attendance.sync_people(thing)} people queued for {thing.name}"
    words = {"open": f"UNLOCK {int(value or 5)}", "unlock": f"UNLOCK {int(value or 5)}", "reboot": "REBOOT",
             "clock": "CLOCK", "check": "RESYNC"}
    if cmd not in words:
        raise GatewayError(f"an attendance machine takes open, sync, reboot, clock — not {cmd}")
    TerminalCommand.objects.create(thing=thing, command=words[cmd])
    return f"{thing.name}: {cmd} (within seconds)"


# ------------------------------------------------------------------ finding machines
def lan_networks():
    """The box's office networks (and what the admin types: a range, a network or one address)."""
    out = []
    try:
        from apps.network.models import Network
        for n in Network.objects.exclude(cidr=""):
            out.append(ipaddress.IPv4Interface(n.cidr).network)
    except Exception:
        pass
    return out


def candidates(extra=""):
    ips = []
    for part in (extra or "").replace(",", " ").split():
        try:
            if "-" in part:
                a, b = part.split("-", 1)
                a = ipaddress.IPv4Address(a)
                b = ipaddress.IPv4Address(b if "." in b else ".".join(str(a).split(".")[:3] + [b]))
                ips += [str(ipaddress.IPv4Address(i)) for i in range(int(a), min(int(b), int(a) + 1024) + 1)]
            elif "/" in part:
                ips += [str(h) for h in list(ipaddress.IPv4Network(part, strict=False).hosts())[:1024]]
            else:
                ips.append(str(ipaddress.IPv4Address(part.split(":")[0])))
        except ValueError:
            continue
    if not extra:
        try:
            from apps.cctv.discovery import neighbours
            ips += [n["ip"] for n in neighbours() if n.get("ip") and ":" not in n["ip"]]
        except Exception:
            pass
        for net in lan_networks():
            if net.num_addresses <= 1024:
                ips += [str(h) for h in net.hosts()]
    seen, out = set(), []
    for ip in ips:
        if ip not in seen:
            seen.add(ip)
            out.append(ip)
    return out[:2048]


def port_open(ip, port, timeout=0.4):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def scan(extra="", port=4370, key=0, timeout=0.4):
    """Machines answering on TCP 4370: their serial, model, staff and records (or "locked": a Comm Key is set)."""
    from ..models import Gateway
    ips = candidates(extra)
    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
        open_ = [ip for ip, ok in zip(ips, ex.map(lambda i: port_open(i, port, timeout), ips)) if ok]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        found = [f for f in ex.map(lambda i: Z.probe(i, port, key, timeout=3), open_) if f]
    added = {(g.host, g.port or 4370) for g in Gateway.objects.filter(kind="zklan")}
    for f in found:
        f["added"] = (f["host"], f["port"]) in added
    return {"scanned": len(ips), "open": len(open_), "machines": found}
