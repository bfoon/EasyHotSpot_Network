"""Boxes together — the root side.

* team_vip   the team's own address: the box acting as main carries it as a second address, and says so to the network
             (a gratuitous ARP), so everybody finds the new main at the same address within a second. Only an address
             inside a network this box is already in, never the box's own, and only that one is ever taken off again.
* team_*     web apps with copies on other boxes: their files, images and PostgreSQL databases (apps/team/copies.py)
"""
import contextlib
import errno
import hashlib
import io
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import stat
import struct
import tarfile
import urllib.parse
import zlib

from .docker import CPATH, SVC, VOL, _dry, _ok_app, _ok_image, cmd_docker_image_id, volume

VIP = "/run/easyhotspot/team-vip.json"
DOORS = "/run/easyhotspot/team-doors.json"
SPOOL = re.compile(r"^[a-f0-9]{8}-[a-f0-9]{24}$")
SLOT = re.compile(r"^ehs_[a-f0-9]{8}$")
MAX_FILES = 300000


def _addrs(self):
    rc, out, _e = self.runner.run(["ip", "-j", "-4", "addr", "show"], timeout=10)
    try:
        rows = json.loads(out or "[]") if rc == 0 else []
    except ValueError:
        rows = []
    return [(r.get("ifname", ""), a.get("local", ""), int(a.get("prefixlen") or 0)) for r in rows for a in r.get("addr_info") or []]


def _tell(iface, ip):
    """Gratuitous ARP: "this address is here now", three times."""
    try:
        with open(f"/sys/class/net/{iface}/address") as f:
            mac = bytes.fromhex(f.read().strip().replace(":", ""))
        a = socket.inet_aton(ip)
        s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW)
        with s:
            s.bind((iface, 0))
            for op in (1, 2, 1):
                s.send(b"\xff" * 6 + mac + b"\x08\x06" + struct.pack("!HHBBH", 1, 0x0800, 6, 4, op) + mac + a + b"\xff" * 6 + a)
    except (OSError, ValueError):
        pass                                               # the neighbours find it by asking, a little later


def cmd_team_vip(self, address="", on=False):
    """Carry the team's address, or give it up. → {"on", "iface", "changed"}"""
    try:
        had = json.loads(self.runner.read(VIP) or "{}")
    except ValueError:
        had = {}
    want = str(ipaddress.IPv4Address(address)) if address else ""
    addrs = _addrs(self)
    changed = False
    if had.get("ip") and (not on or had["ip"] != want):
        if re.match(r"^[A-Za-z0-9_.@-]{1,15}$", had.get("iface") or ""):
            self.runner.run(["ip", "addr", "del", f"{had['ip']}/32", "dev", had["iface"]], timeout=10)
        self.runner.remove(VIP)
        changed, had = True, {}
    if not on or not want:
        return {"on": False, "iface": "", "changed": changed}
    if had.get("ip") == want and any(ip == want and dev == had.get("iface") for dev, ip, _p in addrs):
        return {"on": True, "iface": had["iface"], "changed": changed}
    if not had and any(ip == want for _d, ip, _p in addrs):
        raise ValueError(f"{want} is this box's own address: the team needs one that no device uses")
    net = next((dev for dev, ip, plen in addrs if 8 <= plen < 32 and dev != "lo" and not dev.startswith(("docker", "dk-", "br-", "ehs-p", "wg"))
                and ipaddress.IPv4Address(want) in ipaddress.IPv4Interface(f"{ip}/{plen}").network), "")
    if not net:
        if _dry(self):
            return {"on": False, "iface": "", "changed": changed}
        raise ValueError(f"this box is in no network that {want} belongs to")
    rc, _o, err = self.runner.run(["ip", "addr", "add", f"{want}/32", "dev", net], timeout=10)
    if rc != 0 and "exists" not in (err or ""):
        raise RuntimeError((err or "").strip()[-160:] or "the address could not be added")
    self.runner.write(VIP, json.dumps({"ip": want, "iface": net}), 0o644)
    _tell(net, want)
    return {"on": True, "iface": net, "changed": True}


# ─────────────────────────────── web apps with copies on other boxes ───────────────────────────────
# What travels is made here as root and picked up by the web user: a tar or an image in OUT, one file for one box
# (<its first 8>-<24 random>). What arrives is laid down again in IN. Neither ever holds a path of the box itself.

def _dirs():
    base = os.path.join(os.environ.get("EHS_DATA_DIR", "/var/lib/easyhotspot"), "team")
    return f"{base}/out", f"{base}/in"


def _spool(name, where):
    if not SPOOL.match(name or ""):
        raise ValueError("bad file")
    d = _dirs()[where]
    if os.path.islink(d) or not os.path.isdir(d):
        raise ValueError("no such folder")
    return f"{d}/{name}"


def _give(path):
    """The web user may read it."""
    st = os.stat(os.path.dirname(path))
    os.chown(path, st.st_uid, st.st_gid)
    os.chmod(path, 0o600)


def _mount(self, name, vol, make=False):
    v = volume(_ok_app(name), vol) if VOL.match(vol or "") else None
    if not v:
        raise ValueError("bad volume")
    rc, out, _e = self.runner.run(["docker", "volume", "inspect", "--format", "{{.Mountpoint}}", v], timeout=30)
    if rc != 0 and make:
        self.runner.run(["docker", "volume", "create", "--label", f"ehs.app={name}", v], timeout=60)
        rc, out, _e = self.runner.run(["docker", "volume", "inspect", "--format", "{{.Mountpoint}}", v], timeout=30)
    at = (out or "").strip()
    if rc != 0 or not at.startswith("/") or "/volumes/" not in at:
        return ""
    return at


def _room(path, need):
    st = os.statvfs(path)
    if st.f_bavail * st.f_frsize < need + 512 * 1048576:
        raise RuntimeError("the disk is nearly full: there is no room for a copy")


def _is_sqlite(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            return f.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def _walk(root):
    """{relative path: [kind, size, mtime in ns, mode, uid, gid]} — kind f file, s SQLite, d folder, l link. Sockets, pipes
    and devices are never data."""
    out = {}
    for d, dirs, files in os.walk(root):
        rel = os.path.relpath(d, root)
        rel = "" if rel == "." else rel + "/"
        for n in list(dirs) + files:
            p = os.path.join(d, n)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            k = "l" if stat.S_ISLNK(st.st_mode) else "d" if stat.S_ISDIR(st.st_mode) else "f" if stat.S_ISREG(st.st_mode) else ""
            if not k or "\n" in n:
                continue
            m = st.st_mtime_ns
            if k == "f" and (m2 := re.search(r"-(wal|shm|journal)$", n)) and _is_sqlite(p[:-len(m2.group(0))]):
                continue                                       # part of its database: goes with it
            if k == "f" and st.st_size >= 512 and _is_sqlite(p):
                k = "s"
                with contextlib.suppress(OSError):
                    m = max(m, os.lstat(p + "-wal").st_mtime_ns)
            out[rel + n] = [k, st.st_size if k == "f" else 0, m if k in "fs" else 0, stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid]
            if k == "l":
                out[rel + n].append(os.readlink(p))
            if len(out) > MAX_FILES:
                raise RuntimeError(f"more than {MAX_FILES} files in one folder: too many to copy live")
    return out


def _sig(found):
    return hashlib.sha256(json.dumps(found, sort_keys=True).encode()).hexdigest()[:32]


def cmd_team_scan(self, name, vol, to=""):
    """What is in the folder: its fingerprint, and (to) the whole list in the outbox, for the box that has the app."""
    at = _mount(self, name, vol)
    found = _walk(at) if at else {}
    if to:
        path = _spool(to, 0)
        with open(path, "wb") as f:
            f.write(zlib.compress(json.dumps(found).encode(), 1))
        _give(path)
    return {"sig": _sig(found), "files": len(found)}


def cmd_team_pack(self, name, vol, have, to):
    """What changed since the copy last looked (have: its list), in one tar. A SQLite database is taken with SQLite's own
    backup: whole and consistent, while the app writes. → {"files", "gone", "bytes", "sig"}"""
    at = _mount(self, name, vol)
    if not at:
        raise RuntimeError("the app has no such folder yet")
    with open(_spool(have, 1), "rb") as f:
        theirs = json.loads(zlib.decompress(f.read()))
    mine = _walk(at)

    def same(a, b):
        return bool(b) and a[0] in ("s", "f") and b[0] in ("s", "f") and a[2] == b[2] and (a[0] == "s" or a[1] == b[1]) and a[3:6] == b[3:6] or \
            bool(b) and a[0] == b[0] and a[0] in "dl" and a[3:] == b[3:]
    want = [p for p in sorted(mine) if not same(mine[p], theirs.get(p))]
    gone = sorted((p for p in theirs if p not in mine), reverse=True)
    path = _spool(to, 0)
    _room(os.path.dirname(path), sum(mine[p][1] for p in want))
    n, missed = 0, False
    with open(path, "wb") as raw, tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
        meta = json.dumps({"gone": gone, "at": {p: mine[p] for p in want}}).encode()
        ti = tarfile.TarInfo("ehs-meta")
        ti.size = len(meta)
        tar.addfile(ti, io.BytesIO(meta))
        for p in want:
            if mine[p][0] not in "fs":
                continue
            src, tmp = os.path.join(at, p), None
            try:
                if os.path.realpath(src) != os.path.join(os.path.realpath(at), p):
                    continue                                   # a link got in the way: never past the folder
                if mine[p][0] == "s":
                    tmp = f"{path}.db"
                    with contextlib.closing(sqlite3.connect(f"file:{urllib.parse.quote(src)}?mode=rw", uri=True, timeout=20)) as a, \
                            contextlib.closing(sqlite3.connect(tmp)) as b:
                        a.backup(b, pages=2000, sleep=0.01)
                    src = tmp
                fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "rb") as f:
                    ti = tarfile.TarInfo("f/" + p)
                    ti.size = os.fstat(fd).st_size
                    tar.addfile(ti, _Exactly(f, ti.size))
                    n += 1
            except (OSError, sqlite3.Error) as e:
                if isinstance(e, OSError) and e.errno == errno.ENOSPC:
                    raise
                missed = True                                  # gone or busy this moment: the next round takes it
                continue
            finally:
                if tmp:
                    with contextlib.suppress(OSError):
                        os.unlink(tmp)
    _give(path)
    return {"files": n, "gone": len(gone), "bytes": os.path.getsize(path), "sig": "" if missed else _sig(mine)}


class _Exactly:
    """A file that grows or shrinks while it is read still fills its place in the tar."""
    def __init__(self, f, size):
        self.f, self.left = f, size

    def read(self, n=-1):
        n = self.left if n is None or n < 0 else min(n, self.left)
        data = self.f.read(n)
        data += b"\0" * (n - len(data))
        self.left -= n
        return data


def _inside(root, rel):
    """The place of a path in the volume: no "..", and no folder on the way that is a link."""
    parts = rel.split("/")
    if not rel or rel.startswith("/") or any(x in ("", ".", "..") for x in parts):
        raise ValueError("bad path")
    p = root
    for x in parts[:-1]:
        p = f"{p}/{x}"
        try:
            st = os.lstat(p)
            if not stat.S_ISDIR(st.st_mode):
                os.unlink(p)
                os.mkdir(p, 0o755)
        except FileNotFoundError:
            os.mkdir(p, 0o755)
    return f"{root}/{rel}"


def cmd_team_unpack(self, name, vol, archive):
    """Lay down what changed. Every file is written next to its place and then put there in one step."""
    at = _mount(self, name, vol, make=True)
    if not at:
        raise RuntimeError("Docker has no place for the app's files")
    path = _spool(archive, 1)
    _room(at, os.path.getsize(path))
    n = 0
    with tarfile.open(path, "r:") as tar:
        first = tar.next()
        meta = json.loads(tar.extractfile(first).read()) if first is not None and first.name == "ehs-meta" else {}
        info = meta.get("at") or {}
        for rel in meta.get("gone") or []:
            p = _inside(at, rel)
            with contextlib.suppress(OSError):
                os.rmdir(p) if stat.S_ISDIR(os.lstat(p).st_mode) else os.unlink(p)
        for rel, i in info.items():
            if i[0] == "d":
                p = _inside(at, rel + "/x")[:-2]
                os.chown(p, i[4], i[5])
                os.chmod(p, i[3])
        for ti in tar:
            rel = ti.name[2:]
            i = info.get(rel)
            if not ti.isreg() or not ti.name.startswith("f/") or not i:
                continue
            p = _inside(at, rel)
            tmp = f"{os.path.dirname(p)}/.ehs-{secrets.token_hex(6)}"
            with open(tmp, "xb") as f:
                shutil.copyfileobj(tar.extractfile(ti), f, 1 << 20)
                os.fchown(f.fileno(), i[4], i[5])
                os.fchmod(f.fileno(), i[3])
            os.utime(tmp, ns=(i[2], i[2]))
            with contextlib.suppress(OSError):
                if stat.S_ISDIR(os.lstat(p).st_mode):
                    shutil.rmtree(p)
            if i[0] == "s":                                    # what a program here left beside the old one is not for this one
                for tail in ("-wal", "-shm", "-journal"):
                    with contextlib.suppress(OSError):
                        os.unlink(p + tail)
            os.replace(tmp, p)
            n += 1
        for rel, i in info.items():
            if i[0] == "l" and len(i) > 6:
                p = _inside(at, rel)
                with contextlib.suppress(OSError):
                    os.unlink(p)
                with contextlib.suppress(OSError):
                    os.symlink(i[6], p)
                    os.lchown(p, i[4], i[5])
    with contextlib.suppress(OSError):                        # the volume itself: as open as the app needs it (its copy runs as the same user)
        if not os.stat(at).st_mode & 0o002:
            os.chmod(at, 0o1777)
    return {"files": n}


def cmd_team_image(self, what, ref, file=""):
    """An app's image, from one box to the other: save → the outbox, load ← the inbox."""
    _ok_image(ref)
    path = _spool(file, 0 if what == "save" else 1)
    if what == "save":
        size = cmd_docker_image_id(self, ref)["bytes"]
        if not size:
            raise RuntimeError(f"the image {ref} is not on this box")
        _room(os.path.dirname(path), size)
        rc, _o, err = self.runner.run(["docker", "save", "-o", path, ref], timeout=1800)
        if rc == 0:
            _give(path)
    elif what == "load":
        rc, _o, err = self.runner.run(["docker", "load", "-q", "-i", path], timeout=1800)
    else:
        raise ValueError("bad action")
    if rc != 0:
        raise RuntimeError((err or "").strip()[-240:] or "Docker could not do it")
    return cmd_docker_image_id(self, ref)


def _psql(self, ctr, sql, timeout=60):
    """SQL on stdin (a password in it is on no command line), as the database's own administrator, from inside."""
    rc, out, err = self.runner.run(["docker", "exec", "-i", "-u", "postgres", ctr, "sh", "-c",
                                    'exec psql -X -q -A -t -v ON_ERROR_STOP=1 -U "${POSTGRES_USER:-postgres}" -d "${POSTGRES_DB:-${POSTGRES_USER:-postgres}}"'],
                                   input_text=sql, timeout=timeout)
    if rc != 0:
        raise RuntimeError((err or out or "").strip()[-240:] or "the database does not answer")
    return (out or "").strip()


def cmd_team_pg_main(self, name, part, password, slots):
    """The app's database lets its copies follow: a role for that only, one line in pg_hba, and a slot for each copy, so
    nothing it still needs is thrown away (up to 4 GB: a copy that is gone for long starts over instead)."""
    ctr = _pg(name, part)
    if not re.match(r"^[A-Za-z0-9_-]{20,100}$", password or "") or any(not SLOT.match(s) for s in slots or []):
        raise ValueError("bad settings")
    _psql(self, ctr, "DO $x$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='ehs_copy') THEN CREATE ROLE ehs_copy; END IF; END $x$;\n"
                     f"ALTER ROLE ehs_copy WITH LOGIN REPLICATION PASSWORD '{password}';\n")
    want = "host replication ehs_copy all md5"
    hba = _psql(self, ctr, "SHOW hba_file;")
    if not CPATH.match(hba) or ".." in hba:
        raise RuntimeError("the database keeps its rules in an odd place")
    rc, _o, err = self.runner.run(["docker", "exec", "-u", "postgres", ctr, "sh", "-c", 'grep -qxF "$1" "$2" || printf "%s\\n" "$1" >> "$2"', "x", want, hba], timeout=30)
    if rc != 0:
        raise RuntimeError((err or "").strip()[-200:])
    try:
        _psql(self, ctr, "ALTER SYSTEM SET max_slot_wal_keep_size='4GB';")
    except RuntimeError:
        pass                                                   # PostgreSQL 12 and older do not have it
    have = _psql(self, ctr, "SELECT pg_reload_conf(); SELECT slot_name FROM pg_replication_slots WHERE slot_name LIKE 'ehs\\_%';").split()
    for s in slots:
        if s not in have:
            _psql(self, ctr, f"SELECT pg_create_physical_replication_slot('{s}', true);")
    for s in have:
        if SLOT.match(s) and s not in slots:
            with contextlib.suppress(RuntimeError):            # still in use for a moment: next time
                _psql(self, ctr, f"SELECT pg_drop_replication_slot('{s}');")
    return {"ok": True}


def cmd_team_pg_state(self, name, part, copy=False):
    """→ {"there", "copy", "streaming", "lsn", "lag" (seconds), "slots": {slot: lost?}}"""
    ctr = _pg(name, part)
    try:
        out = _psql(self, ctr, "SELECT json_build_object('copy', pg_is_in_recovery(), 'lsn', CASE WHEN pg_is_in_recovery() THEN "
                               "COALESCE(pg_last_wal_replay_lsn(), '0/0') ELSE pg_current_wal_lsn() END - '0/0'::pg_lsn, "
                               "'got', CASE WHEN pg_is_in_recovery() THEN COALESCE(pg_last_wal_receive_lsn(), '0/0') - '0/0'::pg_lsn END, "
                               "'streaming', EXISTS (SELECT FROM pg_stat_wal_receiver WHERE status='streaming'), "
                               "'lag', CASE WHEN pg_is_in_recovery() AND pg_last_wal_receive_lsn() IS DISTINCT FROM pg_last_wal_replay_lsn() "
                               "THEN EXTRACT(EPOCH FROM now()-pg_last_xact_replay_timestamp()) ELSE 0 END, "
                               "'slots', (SELECT json_object_agg(slot_name, COALESCE(to_jsonb(s)->>'wal_status','')) FROM pg_replication_slots s "
                               "WHERE slot_name LIKE 'ehs\\_%'));", timeout=20)
        d = json.loads(out)
    except (RuntimeError, ValueError) as e:
        return {"there": False, "why": str(e)[-200:]}
    return {"there": True, "copy": d["copy"], "streaming": d["streaming"], "lsn": int(d["lsn"] or 0), "got": int(d["got"] or 0),
            "lag": round(float(d["lag"] or 0), 1), "slots": d["slots"] or {}}


def cmd_team_pg_promote(self, name, part):
    """The copy becomes a database of its own. (Once it is, asking again changes nothing.)"""
    ctr = _pg(name, part)
    return {"ok": _psql(self, ctr, "SELECT CASE WHEN pg_is_in_recovery() THEN pg_promote(true, 60) ELSE true END;", timeout=90) == "t"}


def _pg(name, part):
    if not SVC.match(part or ""):
        raise ValueError("bad part")
    return f"ehs-{_ok_app(name)}-{part}"


def cmd_team_aside(self, name, vols, keep=True):
    """The data of an app that lives on another box now: put aside (one earlier set is kept, just in case), so the copy
    starts from what is true. keep=False: the copy is not wanted any more, its data goes."""
    out = []
    for vol in (vols or [])[:20]:
        at = _mount(self, name, vol)
        if not at:
            continue
        root = os.path.dirname(at)                             # …/volumes/<volume>: the aside stands next to _data
        old = f"{root}/ehs-aside"
        if keep and os.listdir(at):
            shutil.rmtree(old, ignore_errors=True)
            os.makedirs(old)
            for e in os.listdir(at):
                os.rename(f"{at}/{e}", f"{old}/{e}")
            out.append(vol)
        elif not keep:
            self.runner.run(["docker", "volume", "rm", "-f", volume(name, vol)], timeout=120)
    return {"aside": out}


def cmd_team_doors(self, doors):
    """Which containers reach which thing of another box (packaging/ehs-doors keeps them open)."""
    rows = []
    for d in (doors or [])[:200]:
        if not re.match(r"^ehs-[a-z0-9-]{2,70}$", str(d.get("container", ""))) or not re.match(r"^/run/ehs-team/[a-z0-9-]{1,80}\.sock$", str(d.get("to", ""))) \
                or d.get("bind") not in ("0.0.0.0", "127.0.0.1") or not 1 <= int(d.get("port") or 0) <= 65535:
            raise ValueError("bad door")
        rows.append({k: d[k] for k in ("container", "port", "bind", "to")})
    text = json.dumps(rows, sort_keys=True)
    if self.runner.read(DOORS) != text:
        self.runner.write(DOORS, text, 0o600)
    rc, out, _e = self.runner.run(["systemctl", "is-active", "ehs-doors"], timeout=10)
    if rows and (out or "").strip() != "active":
        self.runner.run(["systemctl", "reset-failed", "ehs-doors"], timeout=10)
        prog = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "packaging", "ehs-doors")
        rc, _o, err = self.runner.run(["systemd-run", "--unit", "ehs-doors", "--collect", "--quiet", "-p", "Restart=always", "-p", "RestartSec=1",
                                       "/usr/bin/python3", "-I", prog, DOORS], timeout=20)
        if rc != 0:
            raise RuntimeError((err or "").strip()[-200:])
    elif not rows and (out or "").strip() == "active":
        self.runner.run(["systemctl", "stop", "ehs-doors"], timeout=20)
    return {"doors": len(rows)}


def cmd_team_ready(self):
    """The folder of the line's sockets: the web user makes them, only root's doors open them."""
    self.runner.run(["install", "-d", "-o", "ehs", "-g", "ehs", "-m", "0700", "/run/ehs-team"], timeout=10)
    return {"ok": True}


COMMANDS = {k: v for k, v in globals().items() if k.startswith("cmd_team_")}
LOCK_FREE = {"team_vip", "team_scan", "team_pg_state", "team_ready", "team_doors"}
OWN = {k: (lambda args: f"docker-app:{args.get('name', '')}") for k in ("team_pg_promote", "team_aside", "team_unpack", "team_pg_main")}
OWN.update(team_pack="team-pack", team_image="team-image")


def attach(agent_cls):
    for k, fn in COMMANDS.items():
        setattr(agent_cls, k, fn)
