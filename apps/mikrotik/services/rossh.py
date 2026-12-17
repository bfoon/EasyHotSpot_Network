"""
RouterOS over SSH, spoken like its API — so every page that talks to a MikroTik works through either.

Everything in the controller talks to a router with ``conn.get_resource(path).get / add / set / remove / call``
(the RouterOS-api library). ``SSHConn`` gives the same object over SSH: each request becomes one RouterOS command on
the router's own command line, and its answer comes back as the same list of dicts the API gives — ``id``, every
value a string, ``true``/``false``, times like ``1d2h3m4s``.

How the answer is read: RouterOS cannot print JSON on every version, so the box sends a tiny RouterOS script that
walks ``print as-value`` and writes each row on one line, keys and values separated by two control characters
(0x1F between key and value, 0x1E between pairs) that never appear in a router's data. Arrays become "a,b" like the
API, times are marked so the box can write them the API's way.

Errors read like the API's: the command line's "expected end of command (line 1 column 57)" points at the column of
the word the router did not know — the box works out which parameter that was and reports
``unknown parameter <name>``, so the code that falls back on older RouterOS versions works over SSH as well.

Files: ``get_binary_resource("/file").call("read", …)`` reads the file over SFTP (any RouterOS version, any size).
"""
import contextlib
import io
import logging
import re
import socket

log = logging.getLogger("ehs.mikrotik.ssh")
KV, PAIR, ROW, TIME = "\x1f", "\x1e", "@@EHS@@", "\x1d"
SEC = "@@EHSSEC@@"
WRITE_CMDS = {"add", "set", "remove", "enable", "disable", "reset-html", "save", "reboot", "fetch", "unset",
              "move", "reset-counters"}


class SSHError(Exception):
    pass


def q(v):
    """A RouterOS string literal."""
    v = v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v)
    v = v.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("?", "\\?")
    return '"' + v.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t") + '"'


def cli_path(path):
    """"/ip/firewall/filter" → "/ip firewall filter" (both RouterOS 6 and 7 read that)."""
    parts = [p for p in str(path).strip("/").split("/") if p]
    return "/" + " ".join(parts) if parts else ""


def ros_time(v):
    """RouterOS script time "1w2d03:04:05.123" → the API's "1w2d3h4m5s123ms"."""
    m = re.fullmatch(r"(?:(\d+)w)?(?:(\d+)d)?(\d+):(\d+):(\d+)(?:\.(\d+))?", v.strip())
    if not m:
        return v
    w, d, h, mi, s, frac = m.groups()
    out = (f"{int(w)}w" if w else "") + (f"{int(d)}d" if d else "") + (f"{int(h)}h" if int(h) else "") + \
        (f"{int(mi)}m" if int(mi) else "") + (f"{int(s)}s" if int(s) else "")
    if frac:
        ms = int((frac + "000")[:3])
        out += f"{ms}ms" if ms else ""
    return out or "0s"


# the script that writes rows the box can read (the command producing the value goes in {src})
WALK = (':local ehsR [{src}];'
        ':local ehsOut do={{:local o ""; :foreach k,v in=$1 do={{:local t [:typeof $v]; :local s "";'
        ' :if ($t = "array") do={{:foreach x in=$v do={{:if ($s != "") do={{:set s ($s . ",")}}; :set s ($s . [:tostr $x])}}}}'
        ' else={{:set s [:tostr $v]}}; :if ($t = "time") do={{:set s ("\\1D" . $s)}};'
        ' :set o ($o . $k . "\\1F" . $s . "\\1E")}}; :put ("' + ROW + '" . $o)}};'
        ':if ([:typeof $ehsR] = "array") do={{'
        ' :if ([:len $ehsR] > 0 && [:typeof [:pick $ehsR 0]] = "array") do={{:foreach r in=$ehsR do={{$ehsOut $r}}}}'
        ' else={{:if ([:len $ehsR] > 0) do={{$ehsOut $ehsR}}}}}}'
        ' else={{:put ("' + ROW + 'ret\\1F" . [:tostr $ehsR] . "\\1E")}}')


def parse_rows(text):
    rows = []
    for line in text.split("\n"):                      # not splitlines(): it also breaks at 0x1d/0x1e
        i = line.find(ROW)
        if i < 0:
            continue
        row = {}
        for pair in line[i + len(ROW):].split(PAIR):
            if KV not in pair:
                continue
            k, v = pair.split(KV, 1)
            if v.startswith(TIME):
                v = ros_time(v[1:])
            row["id" if k == ".id" else k] = v
        rows.append(row)
    return rows


def router_error(text, cmd=""):
    """The command line's complaint → an exception worded like the API's."""
    t = text.strip()
    m = re.search(r"expected end of command \(line \d+ column (\d+)\)", t)
    if m and cmd:
        col = int(m.group(1))
        head = cmd[:max(0, col - 1)]
        rest = cmd[max(0, col - 1):]
        word = re.match(r"\s*([A-Za-z0-9\-.]+)", rest)
        name = word.group(1) if word else head.split()[-1] if head.split() else "?"
        return SSHError(f'Error "unknown parameter {name}" executing command {cmd[:120]!r}')
    if re.search(r"bad command name|no such item|syntax error|expected command name", t):
        what = "no such command prefix" if "bad command name" in t else t.splitlines()[0][:150]
        return SSHError(f'Error "{what}" executing command {cmd[:120]!r}')
    first = next((l for l in t.splitlines() if l.strip()), t)[:200]
    return SSHError(f'Error "{first.replace("failure: ", "")}" executing command {cmd[:120]!r}')


FAIL = re.compile(r"^(failure:|syntax error|expected end of command|bad command name|no such item|input does not "
                  r"match|invalid value|ambiguous value|value of .* out of range|already have|not enough permissions|"
                  r"interrupted|action timed out|couldn't)", re.I | re.M)


class SSHConn:
    """Looks like a routeros_api connection; talks SSH."""

    def __init__(self, host, port, username, password, timeout=12):
        try:
            import paramiko
        except ImportError:
            raise SSHError("paramiko is not installed") from None
        self.cli = paramiko.SSHClient()
        self.cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self.timeout = timeout
        try:
            self.cli.connect(host, port=port, username=username, password=password, timeout=timeout,
                             banner_timeout=timeout, auth_timeout=timeout, allow_agent=False, look_for_keys=False)
        except paramiko.AuthenticationException:
            raise SSHError("invalid user name or password (SSH)") from None
        except (OSError, paramiko.SSHException) as e:
            raise SSHError(f"no SSH answer at {host}:{port} ({e})") from None
        self.hostkey = ""
        with contextlib.suppress(Exception):
            k = self.cli.get_transport().get_remote_server_key()
            self.hostkey = f"{k.get_name()} {k.get_fingerprint().hex()}"
        self._sftp = None
        self.transport = "ssh"

    # -------------------------------------------------- the routeros_api surface
    def get_resource(self, path):
        return SSHResource(self, path)

    def get_binary_resource(self, path):
        return SSHBinary(self, path)

    def close(self):
        with contextlib.suppress(Exception):
            if self._sftp:
                self._sftp.close()
        with contextlib.suppress(Exception):
            self.cli.close()

    disconnect = close

    # -------------------------------------------------- plumbing
    def run(self, cmd, timeout=None):
        _, out, err = self.cli.exec_command(cmd, timeout=timeout or max(self.timeout, 20))
        text = (out.read() + err.read()).decode("utf-8", "replace").replace("\r", "")
        return text

    def rows(self, src, timeout=None):
        text = self.run(WALK.format(src=src), timeout)
        rows = parse_rows(text)
        if not rows and FAIL.search(text):
            raise router_error(text, src)
        return rows

    def rows_many(self, paths, timeout=None):
        """{path: rows} for many menus in ONE SSH command: each menu walked in its own block, a marker line before
        it; a menu this router does not have answers [] instead of stopping the rest."""
        parts = []
        for p in paths:
            parts.append(f':put "{SEC}{p}"; :do {{ {WALK.format(src=cli_path(p) + " print as-value")} }} '
                         f'on-error={{:put "{SEC}!{p}"}}')
        text = self.run("; ".join(parts), timeout or 120)
        out, cur, buf = {}, None, []
        for line in text.split("\n"):
            i = line.find(SEC)
            if i >= 0:
                if cur is not None:
                    out[cur] = parse_rows("\n".join(buf))
                name = line[i + len(SEC):].strip()
                cur, buf = (None, []) if name.startswith("!") else (name, [])
                if name.startswith("!"):
                    out[name[1:]] = []
                continue
            if cur is not None:
                buf.append(line)
        if cur is not None:
            out[cur] = parse_rows("\n".join(buf))
        missing = [p for p in paths if p not in out]
        if missing and FAIL.search(text):
            raise router_error(text, missing[0])
        for p in missing:
            out[p] = []
        return out

    def sftp(self):
        if self._sftp is None:
            self._sftp = self.cli.open_sftp()
        return self._sftp


def _args(kw):
    parts = []
    for k, v in kw.items():
        k = "numbers" if k == "id" else str(k).replace("_", "-")
        if k.startswith("."):
            k = k[1:]
        if v is None or v == "" and k in ("once", "count-only", "detail", "stats", "without-paging"):
            parts.append(k)
        else:
            parts.append(f"{k}={q(v)}")
    return " ".join(parts)


class SSHResource:
    def __init__(self, conn, path):
        self.conn, self.path = conn, path
        self.cli = cli_path(path)

    def get(self, **query):
        # a name asked for is looked up on the router: printing every row of a menu walks it all (a router with
        # Mikhmon keeps thousands of scripts and schedulers — walking them over SSH took minutes)
        name = query.get("name")
        where = f" where name={q(name)}" if isinstance(name, str) and name else ""
        rows = self.conn.rows(f"{self.cli} print as-value{where}")
        if query:
            want = {("id" if k in ("id", ".id") else k.replace("_", "-")): str(v) for k, v in query.items()}
            rows = [r for r in rows if all(r.get(k) == v for k, v in want.items())]
        return rows

    def add(self, **kw):
        cmd = f"{self.cli} add {_args(kw)}"
        text = self.conn.run(f':put ("{ROW}ret\\1F" . [{cmd}] . "\\1E")')
        rows = parse_rows(text)
        if not rows:
            raise router_error(text, cmd)
        return rows[0].get("ret", "")

    def set(self, **kw):
        return self.call("set", kw)

    def remove(self, **kw):
        return self.call("remove", kw)

    def call(self, cmd, args=None):
        args = dict(args or {})
        if cmd == "print":
            if "count-only" in args:
                return self.conn.rows(f"{self.cli} print count-only")
            return self.get(**{k: v for k, v in args.items() if v not in ("", None)})
        line = f"{self.cli} {cmd} {_args(args)}".strip()
        if cmd in WRITE_CMDS:
            text = self.conn.run(line, timeout=120 if cmd == "fetch" else None)
            if FAIL.search(text):
                raise router_error(text, line)
            return []
        # commands with answers (monitor-traffic, ping, traceroute, monitor…): as-value first, text otherwise
        try:
            return self.conn.rows(f"{line} as-value", timeout=60)
        except SSHError as e:
            if "unknown parameter as-value" not in str(e) and "as-value" not in str(e):
                raise
        text = self.conn.run(line, timeout=60)
        if FAIL.search(text):
            raise router_error(text, line)
        return parse_text(text, cmd)


def parse_text(text, cmd):
    """Old RouterOS without as-value on this command: read the printed table the way the API would answer."""
    rows = []
    if cmd == "ping":
        for line in text.splitlines():
            m = re.match(r"\s*(\d+)\s+(\S+)\s+(\d+)\s+(\d+)\s+(\S+)", line)
            if m:
                rows.append({"seq": m.group(1), "host": m.group(2), "size": m.group(3), "ttl": m.group(4),
                             "time": m.group(5)})
            elif re.match(r"\s*(\d+)\s+(\S+)\s+timeout", line):
                rows.append({"seq": line.split()[0], "host": line.split()[1], "status": "timeout"})
        m = re.search(r"sent=(\d+)\s+received=(\d+)\s+packet-loss=(\S+)", text)
        if m:
            rows.append({"sent": m.group(1), "received": m.group(2), "packet-loss": m.group(3)})
        return rows
    row = {}
    for m in re.finditer(r"^\s*([\w\-]+):\s*(.*?)\s*$", text, re.M):
        row[m.group(1)] = m.group(2)
    return [row] if row else []


class SSHBinary:
    """/file read over SFTP (the API needs RouterOS 7.13+ for files over 4 KB; SFTP has no such limit)."""

    def __init__(self, conn, path):
        self.conn, self.path = conn, path

    def call(self, cmd, args=None):
        if cmd != "read":
            raise SSHError(f'Error "no such command prefix" executing command {cmd!r}')
        args = {(k.decode() if isinstance(k, bytes) else k): (v.decode() if isinstance(v, bytes) else v)
                for k, v in (args or {}).items()}
        f = self.conn.sftp().open(args["file"], "rb")
        try:
            f.seek(int(args.get("offset") or 0))
            data = f.read(int(args.get("chunk-size") or 32768))
        finally:
            f.close()
        return [{"data": data}]


@contextlib.contextmanager
def connect(mt, timeout=12):
    conn = SSHConn(mt.host, mt.ssh_port or 22, mt.username, mt.password, timeout=timeout)
    try:
        yield conn
    finally:
        conn.close()


def probe_ssh(mt, timeout=8):
    """Can the box log in over SSH with the router's own login? → (True, "") or (False, why)."""
    try:
        with connect(mt, timeout=timeout) as c:
            c.run(":put ok", timeout=timeout)
        return True, ""
    except (SSHError, socket.timeout, OSError) as e:
        return False, str(e)


# ───────────────────────────────────────────────────────── fixing the API from SSH
def repair_api(mt, box_ip, timeout=12):
    """The API did not answer but SSH does: find out why on the router and put it right. → (fixed, [what it did])."""
    did = []
    with connect(mt, timeout=timeout) as c:
        svc = {r.get("name"): r for r in c.rows("/ip service print as-value")}
        api_name = "api-ssl" if mt.use_ssl else "api"
        s = svc.get(api_name) or {}
        if not s:
            return False, ["the router has no API service"]
        if s.get("disabled") == "true":
            c.get_resource("/ip/service").call("set", {"numbers": api_name, "disabled": "no"})
            did.append(f"switched {api_name} on")
        port = s.get("port") or ""
        if port and port.isdigit() and int(port) != int(mt.api_port or 0):
            did.append(f"{api_name} listens on port {port} — the box now uses that")
            mt.api_port = int(port)
        key = allowed_key(s)                            # RouterOS 7.24 renamed address → available-from
        allowed = [a for a in (s.get(key) or "").split(",") if a.strip()]
        if allowed and not _allowed(box_ip, allowed):
            new = ",".join(allowed + [f"{box_ip}/32"])
            c.get_resource("/ip/service").call("set", {"numbers": api_name, key: new})
            did.append(f"{api_name} now also lets {box_ip} in (it allowed only {', '.join(allowed)})")
        # the router's own firewall dropping the box: one accept rule for the box, on top
        port_n = str(mt.api_port or (8729 if mt.use_ssl else 8728))
        mine = c.rows(f'/ip firewall filter print as-value where chain=input and src-address="{box_ip}" '
                      f'and dst-port="{port_n}"')
        drops = c.rows('/ip firewall filter print as-value where chain=input and (action=drop or action=reject) '
                       'and disabled=no')
        if drops and not mine:
            first = c.rows("/ip firewall filter print as-value where chain=input")
            place = f" place-before={first[0]['id']}" if first and first[0].get("id") else ""
            c.run(f'/ip firewall filter add chain=input protocol=tcp src-address={box_ip} dst-port={port_n} '
                  f'action=accept comment="EasyHotSpot: API from the box"{place}')
            did.append(f"firewall: accept the box ({box_ip}) on port {port_n}, above the router's drop rules")
    return bool(did), did


def allowed_key(row):
    """The /ip service field that limits who may connect: available-from (RouterOS 7.24+) or address."""
    return "available-from" if "available-from" in (row or {}) else "address"


def _allowed(ip, nets):
    import ipaddress
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for n in nets:
        with contextlib.suppress(ValueError):
            if a in ipaddress.ip_network(n.strip(), strict=False):
                return True
    return False
