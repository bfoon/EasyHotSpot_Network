"""
ehs-rosapi — RouterOS-compatible API server (TCP 8728) so TapTap Network, Winbox-API
tools and scripts manage EasyHotSpot like a MikroTik.  One thread per connection.
"""
import binascii
import hashlib
import logging
import os
import re
import socket
import socketserver
import subprocess
import threading

from django.db import close_old_connections
from django.utils import timezone

from .menus import Ctx, menu_for
from .protocol import Command, Reader, Trap, encode_sentence

log = logging.getLogger("ehs.rosapi")
ACTIVE = {}   # thread id -> {"user","peer","since"}


def _authenticate(name, peer, password=None, response=None, challenge=None):
    from ..models import RosApiUser
    u = RosApiUser.objects.filter(name=name, disabled=False).first()
    if not u or not u.allowed(peer):
        return None
    pw = u.password
    if response is not None and challenge is not None:
        want = "00" + hashlib.md5(b"\x00" + pw.encode() + challenge).hexdigest()
        if response.lower() != want:
            return None
    elif password is None or password != pw:
        return None
    u.last_login_at, u.last_login_from = timezone.now(), peer
    u.save(update_fields=["last_login_at", "last_login_from"])
    from ..models import TapTapLink
    link = TapTapLink.get()
    TapTapLink.objects.filter(pk=link.pk).update(last_api_login_at=timezone.now(), last_api_peer=peer)
    return u


def _taptap_fetch():
    """/tool fetch for scripts TapTap runs over the API: only to the TapTap server this box is linked to."""
    from ..link import _fetcher, _session
    from ..models import TapTapLink
    link = TapTapLink.get()
    if not link.base_url:
        return None
    return _fetcher(_session(link), link, {}, [])


class Handler(socketserver.BaseRequestHandler):
    def setup(self):
        self.peer = self.client_address[0]
        self.request.settimeout(600)
        self.reader = Reader(self.request)
        self.user = None
        self.challenge = None
        self.by_taptap = False

    def send(self, *words, tag=None):
        words = list(words)
        if tag is not None:
            words.append(f".tag={tag}")
        self.request.sendall(encode_sentence(words))

    def trap(self, msg, tag):
        self.send("!trap", f"=message={msg}", tag=tag)
        self.send("!done", tag=tag)

    def handle(self):
        try:
            while True:
                words = self.reader.sentence()
                if not words:
                    continue
                close_old_connections()
                cmd = Command(words)
                try:
                    if not self.login_step(cmd):
                        continue
                    if cmd.path + "/" + cmd.verb in ("//quit", "/quit") or words[0] == "/quit":
                        self.send("!fatal", "=message=session terminated on request")
                        return
                    if self.by_taptap:
                        from ..outbox import from_taptap
                        with from_taptap():       # TapTap's own changes are not news to TapTap
                            self.dispatch(cmd)
                    else:
                        self.dispatch(cmd)
                except Trap as t:
                    self.trap(t.message, cmd.tag)
                except Exception as e:  # never crash the connection on one bad command
                    log.exception("rosapi command %s failed", words[:1])
                    self.trap(f"failure: {e}", cmd.tag)
        except (ConnectionError, socket.timeout, OSError):
            pass
        finally:
            ACTIVE.pop(threading.get_ident(), None)
            close_old_connections()

    def login_step(self, cmd):
        if cmd.raw[0] == "/login":
            a = cmd.attrs
            if "name" in a and "password" in a:
                u = _authenticate(a["name"], self.peer, password=a["password"])
            elif "name" in a and "response" in a and self.challenge:
                u = _authenticate(a["name"], self.peer, response=a["response"], challenge=self.challenge)
            else:
                self.challenge = os.urandom(16)
                self.send("!done", f"=ret={binascii.hexlify(self.challenge).decode()}", tag=cmd.tag)
                return False
            if not u:
                log.warning("rosapi login refused for %s from %s", a.get("name"), self.peer)
                try:
                    from apps.security.services.ingest import record
                    record({"source": "api", "severity": 3, "category": "API login failure", "dst_port": 8728,
                            "signature": f"RouterOS API login refused for '{str(a.get('name'))[:40]}'",
                            "src_ip": str(self.peer).split(":")[0] if self.peer else None, "app_proto": "routeros-api"})
                except Exception:
                    pass
                self.trap("invalid user name or password (6)", cmd.tag)
                return False
            self.user = u
            self.by_taptap = _is_taptap(u, self.peer)      # once per login, not per command
            ACTIVE[threading.get_ident()] = {"user": u.name, "peer": self.peer, "since": timezone.now()}
            self.send("!done", tag=cmd.tag)
            return False
        if not self.user:
            self.trap("not logged in", cmd.tag)
            return False
        return True

    # ------------------------------------------------------------ dispatch
    def dispatch(self, cmd):
        ctx = Ctx(self.user, self.peer)
        path, verb, a = cmd.path, cmd.verb, cmd.attrs
        full = cmd.raw[0]
        if full in ("/cancel",):
            self.send("!done", tag=cmd.tag)
            return
        if full in ("/system/reboot", "/system/shutdown"):
            self._need_write()
            from agent import client as agent
            self.send("!done", tag=cmd.tag)
            agent.call("power", action="reboot" if full.endswith("reboot") else "poweroff")
            return
        if full in ("/ping", "/tool/ping"):
            return self._ping(cmd)
        if full == "/system/backup/save":
            self._need_write()
            from apps.backup.services import create_backup
            create_backup(note=f"Requested over API by {self.user.name}")
            self.send("!done", tag=cmd.tag)
            return
        if full in ("/system/script/run", "/execute"):
            self._need_write()
            from apps.hotspot.designs import flash_session

            from .script import Interp, ScriptError, tostr
            # TapTap (through its tunnel) runs the same scripts as over Link — e.g. the Portal Studio install, which
            # downloads the pages from TapTap: /tool fetch may then reach the TapTap server, and nothing else.
            it = Interp(self.user, peer=self.peer, fetch=_taptap_fetch() if self.by_taptap else None)
            try:
                with flash_session(origin="TapTap Tunnel" if self.by_taptap else f"API {self.user.name}"):
                    if full == "/execute":
                        src = a.get("script", "")
                        ret = it.run(src)
                    else:
                        ret = it.run(f'/system script run {a.get(".id") or a.get("number", "")}')
            except ScriptError as e:
                raise Trap(str(e))
            out = tostr(ret)
            if it.logs and not out:
                out = "\n".join(m for _, m in it.logs[-50:])
            if "reboot" in it.after or "shutdown" in it.after:
                from agent import client as agent
                agent.call("power", action="reboot" if "reboot" in it.after else "poweroff")
            self.send("!done", f"=ret={out}", tag=cmd.tag) if out else self.send("!done", tag=cmd.tag)
            return
        if full == "/system/script/environment/remove":
            self.send("!done", tag=cmd.tag)
            return
        if full == "/user/active/print":
            for i, s in enumerate(ACTIVE.values(), 1):
                self._row(cmd, {".id": f"*{i:X}", "name": s["user"], "address": s["peer"], "via": "api",
                                "when": timezone.localtime(s["since"]).strftime("%Y-%m-%d %H:%M:%S")})
            self.send("!done", tag=cmd.tag)
            return
        menu = menu_for(path)
        if verb in ("print", "getall"):
            rows = menu.rows(ctx, filters=_eq_filters(cmd)) if menu.__class__.__name__ == "HotspotUsers" else menu.rows(ctx)
            rows = [r for r in rows if cmd.matches(r)]
            if "count-only" in a:
                self.send("!done", f"=ret={len(rows)}", tag=cmd.tag)
                return
            for r in rows:
                self._row(cmd, r)
            self.send("!done", tag=cmd.tag)
        elif verb == "get":
            rows = menu.rows(ctx)
            target = a.get("number") or a.get(".id")
            row = next((r for r in rows if r.get(".id") == target or r.get("name") == target), rows[0] if rows and not target else None)
            if row is None:
                raise Trap("no such item")
            key = a.get("value-name")
            self.send("!done", f"=ret={row.get(key, '') if key else ''}", tag=cmd.tag)
        elif verb == "add":
            self._need_write()
            rid = menu.add(ctx, {k: v for k, v in a.items()})
            self.send("!done", f"=ret={rid}", tag=cmd.tag)
        elif verb == "set":
            self._need_write()
            rid = a.pop(".id", None) or a.pop("numbers", None)
            if rid is None:
                if hasattr(menu, "verb"):
                    try:
                        menu.verb(ctx, "set", a)
                        self.send("!done", tag=cmd.tag)
                        return
                    except Trap:
                        pass
                raise Trap("no such item")
            menu.set(ctx, rid, a)
            self.send("!done", tag=cmd.tag)
        elif verb == "remove":
            self._need_write()
            rid = a.get(".id") or a.get("numbers")
            if not rid:
                raise Trap("missing .id")
            menu.remove(ctx, rid)
            self.send("!done", tag=cmd.tag)
        elif verb in ("enable", "disable"):
            self._need_write()
            rid = a.get(".id") or a.get("numbers")
            menu.set(ctx, rid, {"disabled": "yes" if verb == "disable" else "no"})
            self.send("!done", tag=cmd.tag)
        elif verb in ("listen", "monitor", "monitor-traffic", "export", "print-follow"):
            raise Trap(f"{verb} is not available on EasyHotSpot")
        else:
            self._need_write()
            ret = menu.verb(ctx, verb, a)
            self.send("!done", *([f"=ret={ret}"] if ret else []), tag=cmd.tag)

    def _need_write(self):
        if not self.user.can_write():
            raise Trap("not enough permissions (9)")

    def _row(self, cmd, row):
        if cmd.proplist:
            row = {k: v for k, v in row.items() if k in cmd.proplist}
        self.send("!re", *[f"={k}={v}" for k, v in row.items()], tag=cmd.tag)

    def _ping(self, cmd):
        a = cmd.attrs
        target = a.get("address", "")
        if not re.match(r"^[A-Za-z0-9.\-:]{1,253}$", target):
            raise Trap("invalid address")
        count = max(1, min(int(a.get("count", 4) or 4), 20))
        try:
            out = subprocess.run(["ping", "-n", "-c", str(count), "-W", "2", target], capture_output=True, text=True,
                                 timeout=count * 3 + 5).stdout
        except subprocess.TimeoutExpired:
            out = ""
        seq, sent, recv = 0, count, 0
        for line in out.splitlines():
            m = re.search(r"icmp_seq=(\d+) ttl=(\d+) time=([\d.]+)", line)
            if m:
                recv += 1
                self.send("!re", f"=seq={int(m.group(1)) - 1}", f"=host={target}", "=size=56", f"=ttl={m.group(2)}",
                          f"=time={m.group(3)}ms", f"=sent={int(m.group(1))}", f"=received={recv}",
                          f"=packet-loss={int(100 * (int(m.group(1)) - recv) / int(m.group(1)))}", tag=cmd.tag)
                seq = int(m.group(1))
        if not recv:
            self.send("!re", "=seq=0", f"=host={target}", "=status=timeout", f"=sent={sent}", "=received=0",
                      "=packet-loss=100", tag=cmd.tag)
        self.send("!done", tag=cmd.tag)


def _is_taptap(user, peer):
    """This API session is TapTap itself: its tunnel login, or TapTap's address in Direct API mode."""
    if user is None:
        return False
    if (user.comment or "") == "TapTap tunnel API":
        return True
    try:
        from ..models import TapTapLink
        link = TapTapLink.get()
        ip = str(peer or "").strip()            # client_address[0]: the bare IP
        allowed = {x.strip() for x in (link.direct_api_from or "").split() if x.strip()}
        return bool(ip) and (ip == link.server_ip or ip in allowed)
    except Exception:
        return False


def _eq_filters(cmd):
    out = {}
    for q in cmd.queries:
        if "=" in q and not q.startswith(("#", "-", "<", ">")):
            k, _, v = q.partition("=")
            out[k] = v
    return out if len(cmd.queries) == 1 else {}


class Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(host="0.0.0.0", port=8728):
    srv = Server((host, port), Handler)
    log.info("RouterOS-compatible API listening on %s:%s", host, port)
    return srv
