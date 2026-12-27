"""EasyMove: web apps with copies on other boxes of the team.

One box is an app's home. The others follow it: its image, its settings, its files (every half minute, only what
changed), its Git project, and its PostgreSQL database live, change by change. When the home is gone for 20 seconds, the
best box with a complete copy becomes the home: its database copy is promoted, the app starts, and every box of the team
sends visitors there. A box that comes back sees that its app has moved on (a higher epoch), puts its old data aside and
becomes a copy itself. Moving an app on purpose is the same, without losing a single change.

A "shared" copy also answers visitors: it runs the app's program too, with the home's database and Redis through the
team's private line (packaging/ehs-pipe). Pages are read from every box, changes go to the home.

Runs in threads of the team service (engine.serve → start()): round_() every 2 seconds, and at most one job for each app.
"""
import copy as cp
import hashlib
import json
import logging
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.core.cache import cache
from django.db import close_old_connections, transaction

from . import wire
from .models import AppCopy, Peer, TeamSettings

log = logging.getLogger("ehs.team")
PORT = 8092
TAKE = 20                          # seconds a home must be gone before another box takes over
FILES = 5                          # seconds between two looks at the files (a folder that takes long to look at: less often)
SOCKS = "/run/ehs-team"
FAR = range(30000, 31000)          # 127.0.0.1:<port> → the app on another box
NOT_LIVE = re.compile(r"(^|/)(mysql|mariadb|percona|mongo|mongodb|elasticsearch|opensearch|influxdb|cassandra|couchdb|clickhouse[\w-]*|mssql[\w-]*|neo4j|cockroach)\b", re.I)
REDIS = re.compile(r"(^|/)(redis|valkey|keydb|dragonfly)\b", re.I)
REPLICA = ('O="$PGDATA/ehs-$EHS_MARK"; G=gosu; command -v gosu >/dev/null || G=su-exec; while [ ! -e "$O" ]; do mkdir -p "$PGDATA"; '
           'find "$PGDATA" -mindepth 1 -delete; chown postgres "$PGDATA"; chmod 700 "$PGDATA"; '
           '$G postgres pg_basebackup -d "$EHS_FROM" -D "$PGDATA" -R -X stream -S "$EHS_SLOT" && $G postgres touch "$O" || sleep 3; done; '
           'exec docker-entrypoint.sh postgres')
FIELDS = ("name", "title", "template", "icon", "main", "port", "upload_mb", "memory_mb", "cpus", "branch", "dockerfile", "box_dockerfile", "stack",
          "auto_deploy", "image_tag", "internet", "public_port", "public_from", "created_by")


class Stop(Exception):
    """Not possible, in words for the page."""


class Gone(Exception):
    """The other box went away in the middle: no error, just later."""


def me():
    return TeamSettings.get().node_id


def folder():
    return Path(settings.DATA_DIR) / "team"


def _call(cmd, timeout=60, **kw):
    from agent import client
    try:
        return client.call(cmd, timeout=timeout, **kw)
    except client.AgentError as e:
        raise Stop(str(e)[:300]) from None


def on():
    from apps.core.modules import is_enabled
    return is_enabled("team") and is_enabled("docker")


# ------------------------------------------------------------------ what an app is made of
def look(app):
    """→ {"pg": {"part", "image", "vol"} | None, "vols": [...], "doors": {part: port}, "shared": why it can't work along, or ""}.
    Raises Stop when the box cannot copy it at all."""
    from apps.docker.services import appdb, webapps
    spec = webapps.spec_for(app, webapps.image_of(app))["services"]
    pg_part, _s = appdb.part(app)
    pgs = [p for p, s in spec.items() if p != app.main and appdb.IMAGES.search(str(s.get("image", "")).split("@")[0])]
    if len(pgs) > 1:
        raise Stop("It has more than one PostgreSQL database: the box copies apps with one.")
    out = {"pg": None, "vols": [], "doors": {}, "shared": ""}
    for part, s in spec.items():
        image = str(s.get("image", "")).split("@")[0]
        names = [v["name"] for v in s.get("volumes") or [] if not v.get("read_only")]
        if NOT_LIVE.search(image):
            raise Stop(f"Its data is in {image.split('/')[-1].split(':')[0]}. The box copies PostgreSQL, SQLite and files live, not that one.")
        if part == pg_part:
            data = [v for v in s.get("volumes") or [] if str(v.get("path", "")).startswith("/var/lib/postgresql")]
            if not data:
                raise Stop("Its database keeps nothing outside its container (no volume), so there is nothing a copy could follow.")
            out["pg"] = {"part": part, "image": s["image"], "vol": data[0]["name"], "path": data[0]["path"]}
            out["doors"][part] = 5432
            names = [n for n in names if n != data[0]["name"]]
        elif REDIS.search(image):
            out["doors"][part] = 6379
        elif part != app.main and image != str(spec[app.main].get("image", "")).split("@")[0]:
            out["shared"] = f"its part “{part}” runs on one box only"
        if s.get("kit"):
            names.append("django")
        out["vols"] += [n for n in names if n not in out["vols"]]
    main = spec[app.main]
    if not out["pg"]:
        env = main.get("env") or {}
        if app.spec.get("release") == "django" or any("sqlite" in str(v).lower() for v in env.values()):
            out["shared"] = "its database is a SQLite file, which only one box can write"
        elif any(not v.get("read_only") for v in main.get("volumes") or []):
            out["shared"] = "it writes its data in files of its own"
    return out


def snapshot(app):
    """Everything another box needs to run this app. (Sealed with the pair's key on its way, and with the box's at rest.)"""
    from apps.docker.services import webapps
    from apps.forge.models import Secret
    from apps.forge.services.leaks import env_of
    about = look(app)
    full = webapps.spec_for(app, webapps.image_of(app))
    if any(str(s.get("image", "")).endswith(":none") for s in full["services"].values()):
        raise Stop("It has not been built yet: there is nothing to copy.")
    spec = cp.deepcopy(app.spec)
    spec["services"][app.main]["env"] = {**env_of(app.repo), **(spec["services"][app.main].get("env") or {})}
    images = {}
    for s in full["services"].values():
        if s["image"] not in images:
            images[s["image"]] = _call("docker_image_id", ref=s["image"], timeout=40)["id"]
    repo = None
    if app.repo_id:
        from apps.devices.models import decrypt
        r = app.repo
        repo = {"pk": str(r.pk), "name": r.name, "description": r.description, "default_branch": r.default_branch,
                "secrets": [{"name": s.name, "value": decrypt(s.value_enc), "in_env": s.in_env, "path": s.path, "note": s.note,
                             "protected_only": s.protected_only, "was_public": s.was_public} for s in Secret.objects.filter(repo=r)]}
    snap = {"app": {f: getattr(app, f) for f in FIELDS}, "spec": spec, "full": full, "about": about, "images": images, "repo": repo}
    snap["rev"] = hashlib.sha256(json.dumps(snap, sort_keys=True, default=str).encode()).hexdigest()[:16]
    return snap


def can(app):
    """For the page: → {"ok", "why", "shared", "why_shared"}"""
    try:
        about = look(app)
    except Stop as e:
        return {"ok": False, "why": str(e), "shared": False, "why_shared": ""}
    except Exception as e:                                       # noqa: BLE001
        return {"ok": False, "why": str(e)[:200], "shared": False, "why_shared": ""}
    return {"ok": True, "why": "", "shared": not about["shared"], "why_shared": about["shared"]}


def plan(app, nodes, auto=True):
    """The page's choice: which boxes keep a copy, and how. No box: the copies go away."""
    mine = me()
    members = set(Peer.objects.filter(kind="member", enabled=True).values_list("node_id", flat=True))
    nodes = {n: r for n, r in nodes.items() if n in members and r in dict(AppCopy.ROLES)}
    row = AppCopy.objects.filter(pk=app.pk).first()
    if row and row.home != mine:
        raise Stop("It lives on another box now: choose its copies there.")
    c = can(app)
    if nodes and not c["ok"]:
        raise Stop(c["why"])
    if "shared" in nodes.values() and not c["shared"]:
        raise Stop(f"{app} cannot work on two boxes at once: {c['why_shared']}. Keep a copy that is ready to take over instead.")
    if row is None:
        if not nodes:
            return None
        row = AppCopy(pk=app.pk, home=mine, secret=secrets.token_urlsafe(40))
        from apps.docker.services.engine import _needs_apply
        _needs_apply()                                           # the firewall lets the other boxes in
    row.name, row.title, row.icon, row.nodes, row.auto = app.name, app.title, app.icon, nodes, bool(auto)
    row.state = {**row.state, "main_at": 0, "snap_at": 0}
    row.save()
    return row


def guard(app):
    """An app that lives on another box now is not started here: there would be two of it, each with its own data."""
    row = AppCopy.objects.filter(pk=app.pk).first()
    if row is not None and row.home != me():
        from apps.docker.services.engine import DockerError
        raise DockerError(f"{app} lives on {who(row.home)} now, and this box keeps a copy. Open it there, or move it back (Boxes together › Web apps).")


def who(node):
    if node == me():
        return TeamSettings.get().label
    p = Peer.objects.filter(node_id=node).first()
    return p.name if p else "a box that left"


# ------------------------------------------------------------------ what the heartbeat carries
def fields():
    """What this box knows about the apps with copies."""
    if not on():
        return {}
    rows = list(AppCopy.objects.all())
    out = {}
    for r in rows:
        s = r.state or {}
        out[str(r.pk)] = {"name": r.name, "title": r.title, "icon": r.icon, "home": r.home, "epoch": r.epoch, "nodes": r.nodes, "auto": r.auto,
                          "rev": r.rev, "st": {**{k: s.get(k) for k in ("ready", "say", "lag", "files_at", "error", "up", "got")}, "have": r.have.split("|")[0]}}
    d = {"copies": out}
    if rows or cache.get("team:pipe-wanted"):
        d["pipe"] = {"port": PORT, "cert": certificate()[1]}
    return d


KEEP = ("copies", "pipe")


def heard(peer, data):
    """A member's heartbeat: which apps it has, and where they live. The higher epoch is right; of two equal ones (two boxes
    took over in the same moment) the one with the smaller id."""
    copies = data.get("copies")
    if not isinstance(copies, dict) or not on():
        return
    mine = me()
    have = {str(r.pk): r for r in AppCopy.objects.all()}
    for uid, c in list(copies.items())[:200]:
        try:
            uid = str(uuid.UUID(str(uid)))
            home, epoch = str(c["home"])[:32], int(c["epoch"])
            nodes = {str(k)[:32]: v for k, v in dict(c["nodes"]).items() if v in ("standby", "shared")}
        except (ValueError, KeyError, TypeError):
            continue
        r = have.get(uid)
        if r is None:
            if home == peer.node_id and mine in nodes:
                AppCopy.objects.get_or_create(pk=uid, defaults=dict(name=str(c["name"])[:31], title=str(c.get("title") or "")[:80], icon=str(c.get("icon") or "bi-box-seam")[:40],
                                              home=home, epoch=epoch, nodes=nodes, auto=bool(c.get("auto")), rev=str(c.get("rev") or "")[:20]))
                from apps.docker.services.engine import _needs_apply
                _needs_apply()
            continue
        newer = epoch > r.epoch or epoch == r.epoch and r.home != home and home < r.home
        if newer:
            upd = dict(home=home, epoch=epoch, nodes=nodes, auto=bool(c.get("auto")), rev=str(c.get("rev") or "")[:20])
            if r.home == mine and home != mine:
                upd["state"] = {"demote": True, "say": "moving over"}
                upd["wish"], upd["have"] = {}, ""
            elif home != mine:                                   # its database copy starts again, from the new home
                upd["state"], upd["have"] = {k: v for k, v in r.state.items() if k not in ("ready", "up")}, ""
            # two heartbeats may bring it at the same moment: only the first one changes anything
            if AppCopy.objects.filter(pk=r.pk, epoch=r.epoch, home=r.home).update(**upd):
                cache.delete("team:routes")
                if r.home == mine:
                    _event(f"{r} lives on {who(home)} now; this box keeps a copy.", peer)
        elif r.home == home == peer.node_id and epoch == r.epoch:
            upd = {k: v for k, v in dict(nodes=nodes, auto=bool(c.get("auto")), title=str(c.get("title") or "")[:80], rev=str(c.get("rev") or "")[:20]).items()
                   if getattr(r, k) != v}
            if upd:
                AppCopy.objects.filter(pk=r.pk).update(**upd)
    # the home does not know the copy any more (its owner took it away): not wanted here either
    for uid, r in have.items():
        if r.home == peer.node_id and uid not in copies and not r.state.get("leave"):
            AppCopy.objects.filter(pk=r.pk).update(state={**r.state, "leave": True})


def _event(text, peer=None, level=""):
    from .engine import event
    event("app", text, peer)
    if level:
        try:
            from apps.monitoring.services import notify
            notify(level, "team", text[:160], dedupe_minutes=2)
        except Exception:                                        # noqa: BLE001
            log.exception("app alert")


# ------------------------------------------------------------------ the private line
def certificate():
    """This box's own certificate for the line, made once. → (file with key and certificate, the certificate alone)"""
    f = folder() / "pipe.pem"
    if not f.exists():
        import datetime

        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "ehs")])
        now = datetime.datetime.now(datetime.timezone.utc)
        crt = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(now - datetime.timedelta(days=3650)).not_valid_after(now + datetime.timedelta(days=36500))
               .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True).sign(key, hashes.SHA256()))
        f.parent.mkdir(parents=True, exist_ok=True)
        text = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()) + crt.public_bytes(serialization.Encoding.PEM)
        tmp = f.with_name(f"pipe.{secrets.token_hex(4)}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as h:
            h.write(text)
        try:
            os.link(tmp, f)                                      # two processes at once: the first one's counts
        except FileExistsError:
            pass
        os.unlink(tmp)
    text = f.read_text()
    return str(f), text[text.index("-----BEGIN CERTIFICATE"):]


_pipe = {"proc": None}


def pipe_config(t, peers, rows):
    """What the line offers, and what it fetches."""
    ex, im, members = {}, {}, [p for p in peers if p.kind == "member"]
    known = {p.node_id: {"key": p.key, "host": urlsplit(p.url).hostname, "port": int(p.info["pipe"].get("port") or PORT), "cert": p.info["pipe"]["cert"]}
             for p in members if (p.info or {}).get("pipe") and p.url and p.key}
    for r in rows:
        uid = str(r.pk)
        others = [n for n in known if n != t.node_id]
        if r.home == t.node_id:
            app = _web(r)
            if app is not None:
                ex[f"app/{uid}"] = {"to": f"127.0.0.1:{app.host_port}", "nodes": others}
            for part, port in (r.snap.get("about") or {}).get("doors", {}).items():
                ip = _ip(f"ehs-{r.name}-{part}")
                if ip:
                    ex[f"in/{uid}/{part}"] = {"to": f"{ip}:{port}", "nodes": [n for n in r.nodes if n in known]}
        elif r.nodes.get(t.node_id) and r.home in known:
            if r.host_port and (r.state or {}).get("up"):
                ex[f"app/{uid}"] = {"to": f"127.0.0.1:{r.host_port}", "nodes": others}
            for part in (r.snap.get("about") or {}).get("doors", {}):
                im[f"unix:{SOCKS}/{uid[:8]}-{part}.sock"] = {"node": r.home, "name": f"in/{uid}/{part}"}
        for node, port in (r.ports or {}).items():
            if node in known and node != t.node_id:
                im[f"tcp:{port}"] = {"node": node, "name": f"app/{uid}"}
    return {"node": t.node_id, "port": PORT, "bind": getattr(settings, "TEAM_PIPE_BIND", "") or "0.0.0.0", "cert": certificate()[0], "child": True,
            "outbox": str(folder() / "out"), "peers": known, "exports": ex, "imports": im}


def _ip(ctr):
    key = f"team:ip:{ctr}"
    ip = cache.get(key)
    if not ip:
        try:
            ip = _call("docker_ip", name=ctr, timeout=20).get("ip") or ""
        except Stop:
            ip = ""
        cache.set(key, ip, 8)
    return ip


def pipe(cfg):
    """Keep the line running with this configuration."""
    f = folder() / "pipe.json"
    text = json.dumps(cfg, sort_keys=True)
    if not f.exists() or f.read_text() != text:
        tmp = f.with_name("pipe.json.new")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as h:
            h.write(text)
        os.replace(tmp, f)
    p = _pipe["proc"]
    if p is None or p.poll() is not None:
        _pipe["proc"] = subprocess.Popen(_prog(f), stdin=subprocess.DEVNULL)


def _prog(f, *more):
    return [sys.executable, "-I", str(Path(settings.BASE_DIR) / "packaging" / "ehs-pipe"), str(f), *more]


def pipe_stop():
    p = _pipe["proc"]
    if p is not None and p.poll() is None:
        p.terminate()
    _pipe["proc"] = None


def fetch(peer, name, to):
    """One file of the other box. Given up at once when that box goes away."""
    p = subprocess.Popen(_prog(folder() / "pipe.json", "get", peer.node_id, f"file/{name}", str(to)), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    try:
        while p.poll() is None:
            time.sleep(0.1)
            if not Peer.objects.filter(pk=peer.pk, enabled=True, status__in=("online", "late")).exists():
                raise Gone(peer.name)
        if p.returncode:
            err = (p.stderr.read() or "").strip().splitlines()[-1:] or [""]
            raise Stop(f"{peer.name} did not hand over a file on port {PORT}" + (": press Apply once on both boxes, so the firewall lets them talk" if re.search(r"Timeout|refused|unreach|No route", err[0], re.I) else f" ({err[0][:120]})"))
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        p.stderr.close()


def _spool(node):
    return f"{node[:8]}-{secrets.token_hex(12)}"


def tidy():
    for d in ("out", "in"):
        p = folder() / d
        p.mkdir(parents=True, exist_ok=True)
        os.chmod(p, 0o700)
        for f in p.iterdir():
            try:
                if time.time() - f.stat().st_mtime > 3600:
                    f.unlink()
            except OSError:
                pass


# ------------------------------------------------------------------ asked by the other box (web process)
def asked(peer, data):
    """/api/v1/team/app: a copy asks the app's home for something."""
    try:
        r = AppCopy.objects.filter(pk=str(uuid.UUID(str(data.get("uid"))))).first()
    except ValueError:
        r = None
    op = data.get("op")
    try:
        if peer.kind != "member" or r is None:
            raise Stop("This box does not know that app.")
        if op == "take":                                         # the home asks this copy to become the home (a planned move)
            if r.home != peer.node_id or int(data.get("epoch") or 0) != r.epoch + 1:
                raise Stop("That move is out of date.")
            if not r.state.get("ready"):
                raise Stop("The copy here is not complete yet.")
            AppCopy.objects.filter(pk=r.pk).update(wish={"take": r.epoch + 1, "lsn": int(data.get("lsn") or 0), "by": str(data.get("by") or "")[:60], "at": time.time()})
            return {"ok": True}
        if r.home != me() or peer.node_id not in r.nodes:
            raise Stop("That app does not live here.")
        if op == "snapshot":
            return {"ok": True, "snap": r.snap, "rev": r.rev, "secret": r.secret}
        if op == "image":
            return _image_out(peer, r, str(data.get("ref") or ""))
        if op == "files":
            return _files_out(peer, r, str(data.get("vol") or ""), str(data.get("have") or ""))
        if op == "same":
            if data.get("vol") not in (r.snap.get("about") or {}).get("vols", []):
                raise Stop("The app has no such folder.")
            return {"ok": True, "same": _call("team_scan", name=r.name, vol=data["vol"], timeout=55)["sig"] == data.get("sig")}
        if op == "git":
            return _git_out(peer, r, dict(data.get("have") or {}))
        if op == "slot":
            st = _call("team_pg_state", name=r.name, part=r.snap["about"]["pg"]["part"], timeout=40)
            return {"ok": True, "slot": (st.get("slots") or {}).get(slot(peer.node_id))}
        raise Stop("This box does not know that yet: update it.")
    except Stop as e:
        return {"ok": False, "say": str(e)}
    except Exception as e:                                       # noqa: BLE001
        log.exception("asked for %s by %s", op, peer.name)
        return {"ok": False, "say": f"{type(e).__name__}: {str(e)[:160]}"}


def slot(node):
    return f"ehs_{node[:8]}"


def _behind(key, fn):
    """Work that takes longer than an answer may: started once, asked for again. → {"ok", …} or {"wait": True}"""
    got = cache.get(key)
    if got and got != "busy":
        cache.delete(key)
        return got
    if cache.add(key, "busy", 2400):
        def run():
            try:
                out = {"ok": True, **fn()}
            except Exception as e:                               # noqa: BLE001
                out = {"ok": False, "say": str(e)[:300]}
            finally:
                close_old_connections()
            cache.set(key, out, 1200)
        threading.Thread(target=run, daemon=True).start()
    for _ in range(40):                                          # most are done in a moment
        time.sleep(0.05)
        got = cache.get(key)
        if got != "busy":
            cache.delete(key)
            return got or {"wait": True}
    return {"ok": True, "wait": True}


def _image_out(peer, r, ref):
    if ref not in (r.snap.get("images") or {}):
        raise Stop("The app does not use that image.")
    file = _spool(peer.node_id)

    def go():
        _call("team_image", what="save", ref=ref, file=file, timeout=1900)
        return {"file": file}
    return _behind(f"team:img:{peer.node_id[:8]}:{hashlib.sha1(ref.encode()).hexdigest()}", go)


def _files_out(peer, r, vol, have):
    if vol not in (r.snap.get("about") or {}).get("vols", []):
        raise Stop("The app has no such folder.")
    # the list came as a file of theirs; it is fetched like any other
    file = _spool(peer.node_id)

    def go():
        lst = folder() / "in" / _spool(me())
        fetch(peer, have, lst)
        try:
            res = _call("team_pack", name=r.name, vol=vol, have=lst.name, to=file, timeout=3600)
        finally:
            lst.unlink(missing_ok=True)
        return {"file": file, **res}
    return _behind(f"team:files:{peer.node_id[:8]}:{r.pk}:{vol}", go)


def _git_out(peer, r, have):
    from apps.forge.services import git as G
    app = _web(r)
    if app is None or not app.repo_id:
        return {"ok": True, "refs": {}}
    refs = {**{f"refs/heads/{k}": v for k, v in G.refs(app.repo)["heads"].items()}, **{f"refs/tags/{k}": v for k, v in G.refs(app.repo)["tags"].items()}}
    if not refs or refs == have:
        return {"ok": True, "refs": refs}
    file = _spool(peer.node_id)
    known = [v for v in set(have.values()) if re.fullmatch(r"[0-9a-f]{40}", str(v)) and G.git(app.repo, "cat-file", "-e", v + "^{commit}", check=False).returncode == 0]
    try:
        G.git(app.repo, "bundle", "create", str(folder() / "out" / file), *refs, *(["--not", *known] if known else []), timeout=600)
    except G.GitError as e:
        if "empty bundle" not in str(e):
            raise
        return {"ok": True, "refs": refs}                        # only a pointer moved: they have every commit
    return {"ok": True, "refs": refs, "file": file}


def ask(peer, r, op, **kw):
    """Ask the app's home; waits for work that takes long, but not for a box that is gone."""
    t0 = time.time()
    while True:
        a = wire.call(peer, "app", {"uid": str(r.pk), "op": op, **kw}, timeout=(3, 60))
        if not a.get("ok"):
            raise Stop(a.get("say") or f"{peer.name} refused")
        if not a.get("wait"):
            return a
        if time.time() - t0 > 3600:
            raise Stop(f"{peer.name} did not get it ready within an hour")
        if not Peer.objects.filter(pk=peer.pk, status__in=("online", "late"), enabled=True).exists():
            raise Gone(peer.name)
        time.sleep(1)


# ------------------------------------------------------------------ this box is the home
def _web(r):
    from apps.docker.models import WebApp
    return WebApp.objects.select_related("repo").filter(pk=r.pk).first()


def _state(r, **kw):
    """Change a few words of the state, on what is in the database now."""
    with transaction.atomic():
        row = AppCopy.objects.select_for_update().filter(pk=r.pk).first()
        if row is None:
            return
        st = {k: v for k, v in {**(row.state or {}), **kw}.items() if v is not None}
        AppCopy.objects.filter(pk=r.pk).update(state=st)
        r.state = st


def tend(r):
    """The home's side: what the copies need is ready for them."""
    app = _web(r)
    now = time.time()
    if app is None:                                              # it was deleted here: its copies go too
        r.delete()
        return
    st = r.state or {}
    if app.status in ("deploying", "starting"):
        return
    if now - (st.get("snap_at") or 0) > 15 or r.wish.get("move"):
        snap = snapshot(app)
        if snap["rev"] != r.rev or (r.name, r.title, r.icon) != (app.name, app.title, app.icon):
            r.snap, r.rev = snap, snap["rev"]
            AppCopy.objects.filter(pk=r.pk).update(snap_enc=r.snap_enc, rev=r.rev, name=app.name, title=app.title, icon=app.icon)
        _state(r, snap_at=now)
    if r.wish.get("move"):
        return move(r, app, r.wish)
    pg = (r.snap.get("about") or {}).get("pg")
    want = ",".join(sorted(slot(n) for n in r.nodes)) + f"/{r.epoch}"
    if pg and app.status == "running" and (st.get("main_for") != want or now - (st.get("main_at") or 0) > 600):
        _call("team_pg_main", name=r.name, part=pg["part"], password=r.secret, slots=sorted(slot(n) for n in r.nodes), timeout=200)
        _state(r, main_for=want, main_at=now)
    if not r.nodes and (not pg or r.state.get("main_for") == want or app.status != "running"):
        r.delete()
        cache.delete("team:routes")
        return
    _state(r, error=None, say="lives here", up=app.status == "running" and app.health != "down")
    unwell(r, app)


def unwell(r, app):
    """It runs here but gives no answer, for minutes, and starting it again did not help: a copy may do better."""
    st, now = r.state or {}, time.time()
    if app.status != "running" or app.health != "down":
        if st.get("down_since") and app.health == "ok":
            _state(r, down_since=None, tried=None)
        return
    if not st.get("down_since"):
        return _state(r, down_since=now)
    from apps.docker.services import webapps
    if now - st["down_since"] > 60 and not st.get("tried"):
        _state(r, tried=now)
        webapps.action(app, "restart")
        webapps.check_health(app, wait=60)
    elif st.get("tried") and now - st["tried"] > 90 and r.auto and now - (st.get("fled") or 0) > 6 * 3600:
        best = _best(r)
        if best:
            _event(f"{app} does not answer on this box, also not after a restart: moving it to {who(best)}.", level="warning")
            _state(r, fled=now, down_since=None, tried=None)
            AppCopy.objects.filter(pk=r.pk).update(wish={"move": best, "by": "EasyMove"})


def _copies_now(r):
    """{node: its state} of the copies whose box is there."""
    out = {}
    for p in Peer.objects.filter(kind="member", enabled=True, node_id__in=list(r.nodes)):
        c = ((p.info or {}).get("copies") or {}).get(str(r.pk)) or {}
        if p.alive and int(c.get("epoch") or 0) == r.epoch:
            out[p.node_id] = {**(c.get("st") or {}), "prio": (p.priority, p.node_id)}
    return out


def _best(r):
    ready = sorted((s["prio"], n) for n, s in _copies_now(r).items() if s.get("ready"))
    return ready[0][1] if ready else ""


def move(r, app, wish):
    """On purpose: stop it here, let the copy take the last changes, and hand it over. Nothing is lost; if anything goes
    wrong it runs here again."""
    from apps.docker.services import webapps
    to, by = wish["move"], wish.get("by") or "an administrator"
    peer = Peer.objects.filter(node_id=to, kind="member", enabled=True).first()
    c = _copies_now(r).get(to)
    if peer is not None and c is not None and c.get("ready") and c.get("have") != r.rev and time.time() - (r.state.get("move_at") or time.time()) < 1800:
        return _state(r, move_at=r.state.get("move_at") or time.time(), say=f"moves to {peer.name} as soon as the newest version is there")
    AppCopy.objects.filter(pk=r.pk).update(wish={})
    _state(r, move_at=None)
    if peer is None or c is None or not c.get("ready") or c.get("have") != r.rev:
        return _state(r, error=f"{who(to)} has no complete copy of the newest version yet, so {app} stays here.")
    pg = (r.snap.get("about") or {}).get("pg")
    _state(r, say=f"moving to {peer.name}")
    try:
        for part in r.snap["full"]["services"]:
            if not pg or part != pg["part"]:
                _call("docker_container", name=f"ehs-{r.name}-{part}", action="stop", timeout=130)
        lsn = _call("team_pg_state", name=r.name, part=pg["part"], timeout=40).get("lsn", 0) if pg else 0
        ask(peer, r, "take", epoch=r.epoch + 1, lsn=lsn, by=by)
        t0 = time.time()
        while time.time() - t0 < 900:
            time.sleep(1)
            now = AppCopy.objects.get(pk=r.pk)
            if now.home != me():                                 # its heartbeat said so (heard())
                return
            p = Peer.objects.get(pk=peer.pk)
            s = (((p.info or {}).get("copies") or {}).get(str(r.pk)) or {}).get("st") or {}
            if not p.alive or s.get("error"):
                raise Stop(s.get("error") or f"{p.name} went away")
        raise Stop(f"{peer.name} did not take it within 15 minutes")
    except (Stop, wire.WireError) as e:
        if AppCopy.objects.get(pk=r.pk).home == me():
            _call("docker_app_action", name=r.name, action="start", timeout=320)
            webapps.check_health(app, wait=30)
            _state(r, error=f"It stays here: {e}"[:300], say="lives here")


# ------------------------------------------------------------------ this box keeps a copy
def follow(r):
    """The copy's side: bring this box to what the home has."""
    st = r.state or {}
    home = Peer.objects.filter(node_id=r.home, kind="member").first()
    mine = me()
    if st.get("demote"):
        demote(r)
    if home is None or not home.enabled or st.get("leave") or mine not in r.nodes:
        return leave(r)
    if r.wish.get("take") and home.alive:
        return take(r, home)
    if r.wish.get("force"):
        AppCopy.objects.filter(pk=r.pk).update(wish={})
        if not home.alive:
            return promote(r, f"taken over by {r.wish['force']}")
    if not home.alive:
        return _state(r, say=f"{home.name} is quiet")
    role = r.nodes[mine]
    if not (home.info or {}).get("pipe"):
        return _state(r, say="waiting for the first heartbeat")
    if r.have.split("|")[0] != r.rev or r.have.split("|")[1:2] != [role]:
        a = ask(home, r, "snapshot")
        from apps.docker.models import WebApp
        if WebApp.objects.filter(name=a["snap"]["app"]["name"]).exclude(pk=r.pk).exists():
            raise Stop(f"This box has another web app called {a['snap']['app']['name']}: rename or remove one of them.")
        r.snap, r.secret, r.rev = a["snap"], a["secret"], a["rev"]
        AppCopy.objects.filter(pk=r.pk).update(snap_enc=r.snap_enc, secret_enc=r.secret_enc, name=a["snap"]["app"]["name"])
        r.name = a["snap"]["app"]["name"]
        images(r, home)
        _state(r, sigs=None)
        for vol in r.snap["about"]["vols"]:
            files(r, home, vol)
        if r.snap.get("repo"):
            git(r, home)
        port(r)
        up(r, home, role)
        AppCopy.objects.filter(pk=r.pk).update(have=f"{r.rev}|{role}")
        _state(r, files_at=time.time(), error=None, say="copied")
        cache.delete("team:routes")
    else:
        now = time.time()
        if now - (st.get("files_at") or 0) > (st.get("files_every") or FILES):
            changed = [files(r, home, vol) for vol in r.snap["about"]["vols"]]
            took = 0 if any(changed) else time.time() - now      # only to look, with nothing to fetch
            _state(r, files_at=time.time(), files_every=round(min(120, max(FILES, 15 * took))))
        if r.snap.get("repo") and now - (st.get("git_at") or 0) > 120:
            git(r, home)
    check(r, home, role)


def check(r, home, role):
    """Is the copy complete, and how far behind?"""
    pg = r.snap["about"]["pg"]
    new = {"error": None, "say": "follows"}
    if pg:
        s = _call("team_pg_state", name=r.name, part=f"{pg['part']}-copy", timeout=40)
        new.update(lag=s.get("lag", 0), got=s.get("got", 0))
        if s.get("there") and s.get("streaming"):
            new.update(ready=True, quiet_since=None)
        else:
            new["say"] = "its database is being copied" if not r.state.get("ready") else "its database catches up"
            q = r.state.get("quiet_since") or time.time()
            new["quiet_since"] = q
            if s.get("there") and time.time() - q > 90:          # it runs but does not follow: is what it needs still there?
                if ask(home, r, "slot").get("slot") in ("lost", None):
                    _state(r, ready=False, say="starts over: it was away too long", quiet_since=None)
                    _call("docker_app_down", name=r.name, timeout=320)
                    _call("team_aside", name=r.name, vols=[pg["vol"]], keep=False, timeout=600)
                    AppCopy.objects.filter(pk=r.pk).update(have="")
                    return
    else:
        new["ready"] = True
    if role == "shared":
        new["up"] = _answers(r)
    if bool(new.get("up")) != bool(r.state.get("up")):
        cache.delete("team:routes")
    _state(r, **new)


def _answers(r):
    import requests
    try:
        with requests.Session() as s:
            s.trust_env = False
            return s.get(f"http://127.0.0.1:{r.host_port}/", timeout=5, allow_redirects=False, stream=True,
                         headers={"Host": _host(r), "User-Agent": "EasyHotSpot health check"}).status_code < 500
    except requests.RequestException:
        return False


def _host(r):
    from apps.docker.services import webapps
    return f"{r.name}.apps.{webapps.domain()}"


def images(r, home):
    had = dict(r.state.get("images") or {})
    for ref, iid in r.snap["images"].items():
        here = _call("docker_image_id", ref=ref, timeout=40)["id"]
        if here and (here == iid or had.get(ref) == iid):        # (Docker's image stores count ids in two ways)
            continue
        _state(r, say=f"copies {ref}")
        a = ask(home, r, "image", ref=ref)
        f = folder() / "in" / _spool(me())
        try:
            fetch(home, a["file"], f)
            _call("team_image", what="load", ref=ref, file=f.name, timeout=1900)
        finally:
            f.unlink(missing_ok=True)
        had[ref] = iid
        _state(r, images={k: v for k, v in had.items() if k in r.snap["images"]})


def files(r, home, vol):
    """What changed in one folder. Mostly nothing did: then its fingerprint is all that travels."""
    sig = (r.state.get("sigs") or {}).get(vol)
    if sig and ask(home, r, "same", vol=vol, sig=sig).get("same"):
        return {}
    lst, f = _spool(home.node_id), folder() / "in" / _spool(me())
    try:
        _call("team_scan", name=r.name, vol=vol, to=lst, timeout=900)
        a = ask(home, r, "files", vol=vol, have=lst)
        if a.get("files") or a.get("gone") or a.get("bytes", 0) > 10240:
            fetch(home, a["file"], f)
            _call("team_unpack", name=r.name, vol=vol, archive=f.name, timeout=3600)
        _state(r, sigs={**(r.state.get("sigs") or {}), vol: a.get("sig") or ""})
        return a
    finally:
        f.unlink(missing_ok=True)
        (folder() / "out" / lst).unlink(missing_ok=True)


def git(r, home):
    """The project's Git, as the home has it. A commit that only this box has is kept beside (refs/ehs-old/…)."""
    from apps.devices.models import encrypt
    from apps.forge.models import Repo, Secret
    from apps.forge.services import git as G
    d = r.snap["repo"]
    repo = Repo.objects.filter(pk=d["pk"]).first()
    if repo is None:
        if Repo.objects.filter(name=d["name"]).exists():
            return _state(r, git_at=time.time(), git_note=f"This box has another project called {d['name']}: the code is not copied.")
        repo = Repo(pk=d["pk"], name=d["name"], description=(d["description"] or f"Copy of {r}, kept by the team")[:200], default_branch=d["default_branch"])
        G.init(repo)
        repo.save()
    names = set()
    for s in d["secrets"]:
        Secret.objects.update_or_create(repo=repo, name=s["name"], defaults={"value_enc": encrypt(s["value"]), **{k: s[k] for k in ("in_env", "path", "note", "protected_only", "was_public")}})
        names.add(s["name"])
    Secret.objects.filter(repo=repo).exclude(name__in=names).delete()
    now = G.refs(repo)
    have = {**{f"refs/heads/{k}": v for k, v in now["heads"].items()}, **{f"refs/tags/{k}": v for k, v in now["tags"].items()}}
    a = ask(home, r, "git", have=have)
    quiet = {"EHS_FORGE_MERGE": "1"}
    if a.get("file"):
        f = folder() / "in" / _spool(me())
        try:
            fetch(home, a["file"], f)
            G.git(repo, "fetch", "--quiet", "--no-tags", str(f), "+refs/heads/*:refs/ehs-new/heads/*", "+refs/tags/*:refs/ehs-new/tags/*", timeout=600, env=quiet)
        finally:
            f.unlink(missing_ok=True)
    for ref, sha in a["refs"].items():
        old = have.get(ref)
        if old == sha or not re.fullmatch(r"refs/(heads|tags)/[^\s~^:?*\[\\]+", ref) or not re.fullmatch(r"[0-9a-f]{40}", sha):
            continue
        if old and ref.startswith("refs/heads/") and G.git(repo, "merge-base", "--is-ancestor", old, sha, check=False).returncode != 0:
            G.git(repo, "update-ref", f"refs/ehs-old/{int(time.time())}/{ref[11:]}", old, env=quiet)
        G.git(repo, "update-ref", ref, sha, env=quiet)
    for ref, old in have.items():
        if ref not in a["refs"] and a["refs"]:
            G.git(repo, "update-ref", f"refs/ehs-old/{int(time.time())}/{ref.split('/', 2)[2]}", old, env=quiet)
            G.git(repo, "update-ref", "-d", ref, env=quiet)
    for ln in G.git(repo, "for-each-ref", "--format=%(refname)", "refs/ehs-new").splitlines():
        G.git(repo, "update-ref", "-d", ln, env=quiet)
    _state(r, git_at=time.time(), git_note=None)


def port(r):
    """This box's own port for the app: the one it had here before, or a free one."""
    from apps.docker.models import WebApp
    from apps.docker.services import webapps
    w = WebApp.objects.filter(pk=r.pk).first()
    want = w.host_port if w else r.host_port
    if not want:
        with transaction.atomic():
            want = webapps.free_port(webapps.LOCAL, taken())
    if want != r.host_port:
        AppCopy.objects.filter(pk=r.pk).update(host_port=want)
        r.host_port = want


def taken():
    """Ports of this box that belong to an app or to a copy of one."""
    from apps.docker.models import WebApp
    return set(WebApp.objects.values_list("host_port", flat=True)) | set(AppCopy.objects.exclude(host_port=None).values_list("host_port", flat=True))


def spec_copy(r, role):
    """The containers of a copy: the database that follows, and for one that works along the program itself, with a door in
    the place of every part that lives at the home."""
    about, full, out = r.snap["about"], r.snap["full"]["services"], {}
    pg = about["pg"]
    if pg:
        src = full[pg["part"]]
        out[f"{pg['part']}-copy"] = {"image": pg["image"], "volumes": src["volumes"], "command": ["sh", "-c", REPLICA], "env": {
            **{k: v for k, v in (src.get("env") or {}).items() if k.startswith(("POSTGRES_", "PG"))},
            "EHS_SLOT": slot(me()), "EHS_MARK": f"{me()[:8]}-{r.epoch}",
            "EHS_FROM": f"host=127.0.0.1 port=6543 user=ehs_copy password={r.secret} application_name={slot(me())}"}}
    if role == "shared":
        main = r.snap["app"]["main"]
        for part in about["doors"]:
            out[part] = {"image": full[part]["image"], "command": ["sh", "-c", "trap 'exit 0' TERM; while :; do sleep 86400 & wait $!; done"], "memory_mb": 32}
        web = dict(full[main])
        web["host_port"], web["depends_on"] = r.host_port, [p for p in web.get("depends_on") or [] if p in out]
        out[main] = web
    return {"services": out}


def doors(rows):
    """Which containers here reach the home's database."""
    out, mine = [], me()
    for r in rows:
        role = r.nodes.get(mine)
        if r.home == mine or not role or not r.snap_enc:
            continue
        about = r.snap.get("about") or {}
        for part, p in (about.get("doors") or {}).items():
            sock = f"{SOCKS}/{str(r.pk)[:8]}-{part}.sock"
            if about["pg"] and part == about["pg"]["part"]:
                out.append({"container": f"ehs-{r.name}-{part}-copy", "port": 6543, "bind": "127.0.0.1", "to": sock})
            if role == "shared":
                out.append({"container": f"ehs-{r.name}-{part}", "port": p, "bind": "0.0.0.0", "to": sock})
    return out


def up(r, home, role):
    spec = spec_copy(r, role)
    if spec["services"]:
        _state(r, say="starts its copy")
        _call("docker_app_up", name=r.name, spec=spec, timeout=1900)
    else:
        _call("docker_app_down", name=r.name, timeout=320)


def demote(r):
    """It lived here and lives elsewhere now: stop it, and put its data aside, for the copy starts from what is true."""
    from apps.docker.models import WebApp
    _call("docker_app_down", name=r.name, timeout=320)
    about = r.snap.get("about") or {}
    vols = list(about.get("vols") or []) + ([about["pg"]["vol"]] if about.get("pg") else [])
    _call("team_aside", name=r.name, vols=vols, timeout=900)
    WebApp.objects.filter(pk=r.pk).update(status="stopped", health="", last_error="")
    AppCopy.objects.filter(pk=r.pk).update(have="")
    r.have = ""
    _state(r, demote=None, ready=None, sigs=None, files_at=None, up=None, main_for=None, snap_at=None, say="becomes a copy")
    cache.delete("team:routes")


def leave(r):
    """The copy is not wanted any more: its containers and its data go. (When the app once lived here its last data is put
    aside instead, and the app leaves this box's list: started here it would be a second one, with nothing in it.)"""
    from apps.docker.models import WebApp
    if r.snap_enc:
        about = r.snap.get("about") or {}
        _call("docker_app_down", name=r.name, timeout=320)
        _call("team_aside", name=r.name, vols=list(about.get("vols") or []) + ([about["pg"]["vol"]] if about.get("pg") else []), keep=_web(r) is not None, timeout=900)
    if WebApp.objects.filter(pk=r.pk).delete()[0]:
        _event(f"{r} lives on {who(r.home)} only. What this box had of it is put aside.")
    r.delete()
    cache.delete("team:routes")


def take(r, home):
    """A planned move, seen from the box that gets the app: the last changes first."""
    w = r.wish
    AppCopy.objects.filter(pk=r.pk).update(wish={})
    if time.time() - float(w.get("at") or 0) > 600 or int(w["take"]) != r.epoch + 1:
        return
    try:
        for vol in r.snap["about"]["vols"]:
            files(r, home, vol)
        if r.snap.get("repo"):
            git(r, home)
        pg, t0 = r.snap["about"]["pg"], time.time()
        while pg:
            s = _call("team_pg_state", name=r.name, part=f"{pg['part']}-copy", timeout=40)
            if s.get("lsn", 0) >= int(w.get("lsn") or 0):
                break
            if time.time() - t0 > 60:
                raise Stop("its database did not catch up within a minute")
            time.sleep(0.3)
    except (Stop, Gone, wire.WireError) as e:
        return _state(r, error=str(e)[:300])
    promote(r, f"moved here by {w.get('by') or 'an administrator'}", planned=True)


def promote(r, why, planned=False):
    """This box becomes the home."""
    from apps.docker.models import AppDeploy, WebApp
    from apps.docker.services import webapps
    from apps.forge.models import Repo
    t0, mine, old = time.time(), me(), r.home
    snap = r.snap
    pg = snap["about"]["pg"]
    _state(r, say="takes over", error=None)
    if pg and not _call("team_pg_promote", name=r.name, part=f"{pg['part']}-copy", timeout=120)["ok"]:
        raise Stop("its database copy could not be made the main one")
    f = dict(snap["app"])
    name = f.pop("name")
    if f.get("public_port") and WebApp.objects.exclude(pk=r.pk).filter(public_port=f["public_port"]).exists():
        f["public_port"], f["internet"] = None, False
    repo = Repo.objects.filter(pk=snap["repo"]["pk"]).first() if snap.get("repo") else None
    nodes = {k: v for k, v in r.nodes.items() if k != mine}
    if Peer.objects.filter(node_id=old, kind="member", enabled=True).exists():
        nodes[old] = r.nodes.get(mine, "standby")
    with transaction.atomic():
        app, _ = WebApp.objects.update_or_create(pk=r.pk, defaults={**f, "name": name, "spec": snap["spec"], "repo": repo, "host_port": r.host_port, "status": "starting", "health": ""})
        if f.get("image_tag") and not app.deploys.filter(status="live", image=f["image_tag"]).exists():
            app.deploys.filter(status="live").update(status="old")
            AppDeploy.objects.create(app=app, image=f["image_tag"], message=f"came from {who(old)}", status="live")
        AppCopy.objects.filter(pk=r.pk).update(home=mine, epoch=r.epoch + 1, nodes=nodes, have="", wish={}, state={"say": "starting", "took_at": time.time(), "from": old,
                                                                                                                      **({"fled": time.time()} if "EasyMove" in why else {})})
    cache.delete("team:routes")
    r.refresh_from_db()
    try:
        _call("docker_app_down", name=name, timeout=320)
        webapps.start(app)
    except Exception as e:                                       # noqa: BLE001 — it lives here now, whatever its program says
        _state(r, error=f"It moved here, but did not start: {e}"[:300])
        _event(f"{r} lives here now ({why}) but does not start: {e}"[:290], level="critical")
        return
    if app.internet:
        from apps.docker.services.engine import _needs_apply
        _needs_apply()
    _state(r, say="lives here", up=True)
    _event(f"{r} lives on {TeamSettings.get().label} now: {why}. It answered again after {int(time.time() - t0)} s.", level="info" if planned else "critical")


# ------------------------------------------------------------------ the home is gone
def watch(rows, peers):
    """Which apps this box has to take over now."""
    mine, out = me(), []
    by = {p.node_id: p for p in peers}
    t = TeamSettings.get()
    for r in rows:
        home = by.get(r.home)
        if r.home == mine or home is None or not r.auto or mine not in r.nodes or not r.state.get("ready"):
            continue
        ago = home.seen_ago()
        if home.alive or ago is None or ago < TAKE:
            continue
        if home.node_id not in _met:                             # both were off, and this box was first: is its copy the newest?
            _state(r, say=f"{home.name} has not been heard since this box started. If it stays away, press Take over: this copy is as old as shown")
            continue
        cands = [((t.priority, mine), mine)]
        cands += [(s["prio"], n) for n, s in _copies_now(r).items() if s.get("ready")]
        if min(cands)[1] != mine:
            continue
        if any(p.alive and p.node_id != r.home and p.kind == "member" for p in peers) or gateway():
            out.append((r, home))
        else:
            _state(r, say=f"{home.name} is quiet, but this box reaches nobody else either: it waits, in case it is the one cut off")
    return out


def gateway():
    """Does this box reach the way out? One that is cut off itself must not take anything over."""
    got = cache.get("team:gateway")
    if got is None:
        try:
            gw = next((ln.split()[2] for ln in _run("ip", "-4", "route", "show", "default").splitlines() if ln.startswith("default via")), "")
            got = False
            if gw:                                               # many routers answer no ping, but all answer "who has this address?"
                import socket
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.sendto(b"", (gw, 9))
                time.sleep(0.2)
                got = "REACHABLE" in _run("ip", "neigh", "show", gw)
        except (OSError, subprocess.SubprocessError):
            got = False
        cache.set("team:gateway", got, 5)
    return got


def _run(*argv):
    return subprocess.run(argv, capture_output=True, text=True, timeout=5).stdout


# ------------------------------------------------------------------ which box answers (nginx, on every box)
def routes():
    """{name: {"ports": [home first, …], "home", "hosts": …}} for the apps with copies. ports[0] takes every change; the others
    read along. The box's own port when the app is here, else the line to the box that has it."""
    mine, out = me(), {}
    alive = {p.node_id for p in Peer.objects.filter(kind="member", enabled=True) if p.alive}
    for r in AppCopy.objects.all():
        app = _web(r) if r.home == mine else None
        far = dict(r.ports or {})
        for node in [r.home, *r.nodes]:
            if node != mine and node not in far:
                used = {p for x in AppCopy.objects.values_list("ports", flat=True) for p in (x or {}).values()} | set(far.values())
                far[node] = next(p for p in FAR if p not in used)
        if far != (r.ports or {}):
            AppCopy.objects.filter(pk=r.pk).update(ports=far)
        first = (app.host_port if app else None) if r.home == mine else far.get(r.home)
        if not first:
            continue
        ports = [first]
        for node, role in sorted(r.nodes.items()):
            if role != "shared" or node == r.home:
                continue
            if node == mine:
                if r.state.get("up") and r.host_port:
                    ports.insert(1, r.host_port)
            elif node in alive:
                p = Peer.objects.filter(node_id=node).first()
                if ((((p.info or {}).get("copies") or {}).get(str(r.pk)) or {}).get("st") or {}).get("up"):
                    ports.append(far[node])
        out[r.name] = {"ports": ports, "here": r.home == mine, "upload_mb": (r.snap.get("app") or {}).get("upload_mb") or 64, "uid": str(r.pk)}
    return out


def steer():
    """Write nginx again when the answer to "which box" changed."""
    want = json.dumps(routes(), sort_keys=True)
    if cache.get("team:routes") != want:
        from apps.docker.services import webapps
        webapps.sync_proxy()
        cache.set("team:routes", want, 3600)


# ------------------------------------------------------------------ the service
_jobs, _pool, _due = {}, None, {}
_began, _met = time.time(), set()          # homes this service has heard since it started


def _submit(r, fn, *a):
    key = str(r.pk)
    if key in _jobs and not _jobs[key].done():
        return False

    def run():
        close_old_connections()
        try:
            row = AppCopy.objects.filter(pk=r.pk).first()
            if row is not None:
                fn(row, *a)
            _due.pop(key, None)
        except Gone:
            pass
        except (Stop, wire.WireError) as e:
            _state(r, error=str(e)[:300])
            _due[key] = time.time() + 10
        except Exception as e:                                   # noqa: BLE001
            log.exception("app %s", r.name)
            _state(r, error=f"{type(e).__name__}: {str(e)[:200]}")
            _due[key] = time.time() + 30
        finally:
            close_old_connections()
    _jobs[key] = _pool.submit(run)
    return True


def round_():
    global _pool
    _pool = _pool or ThreadPoolExecutor(6, "ehs-app")
    rows = list(AppCopy.objects.all()) if on() else []
    if not rows:
        if _pipe["proc"] is not None:
            pipe_stop()
            _call("team_doors", doors=[])
            steer()
        return
    t = TeamSettings.get()
    peers = list(Peer.objects.filter(enabled=True))
    _met.update(p.node_id for p in peers if p.last_seen and p.last_seen.timestamp() > _began)
    if not cache.get("team:copies-ready") or not os.path.isdir(SOCKS):       # /run is empty after every start of the box
        _call("team_ready")
        tidy()
        cache.set("team:copies-ready", 1, 1800)
    pipe(pipe_config(t, peers, rows))
    _call("team_doors", doors=doors(rows), timeout=40)
    for r, home in watch(rows, peers):
        if _submit(r, promote, f"{home.name} has not answered for {int(home.seen_ago())} s"):
            log.warning("taking over %s from %s", r.name, home.name)
    for r in rows:
        if _due.get(str(r.pk), 0) > time.time() and not r.wish:
            continue
        _submit(r, tend if r.home == t.node_id else follow)
    steer()


def start():
    """A thread of the team service. Its trouble is never the heartbeat's."""
    def loop():
        while True:
            t0 = time.monotonic()
            try:
                close_old_connections()
                round_()
            except Exception as e:                               # noqa: BLE001
                log.warning("app copies: %s", e, exc_info=not isinstance(e, Stop))
            time.sleep(max(0.3, 2 - (time.monotonic() - t0)))
    threading.Thread(target=loop, daemon=True, name="copies").start()


# ------------------------------------------------------------------ the page
def table():
    """Every web app of the team, and which box has what of it."""
    from apps.docker.models import WebApp
    t = TeamSettings.get()
    members = list(Peer.objects.filter(kind="member", enabled=True))
    rows = {str(r.pk): r for r in AppCopy.objects.all()}
    out = []
    for a in WebApp.objects.select_related("repo"):
        r = rows.pop(str(a.pk), None)
        out.append(_line(t, members, a, r))
    for r in rows.values():
        out.append(_line(t, members, None, r))
    return {"members": members, "apps": sorted(out, key=lambda x: x["title"].lower())}


def brief(app):
    """For the app's own page: → {"away": the box it lives on | "", "copies": [names], "team": bool}"""
    r = AppCopy.objects.filter(pk=app.pk).first()
    mine = me()
    return {"away": who(r.home) if r and r.home != mine else "", "copies": [who(n) for n in r.nodes] if r and r.home == mine else [],
            "team": Peer.objects.filter(kind="member", enabled=True).exists()}


def _line(t, members, a, r):
    here = r is None or r.home == t.node_id
    boxes = []
    for node, name, alive, info in [(t.node_id, t.label, True, None)] + [(p.node_id, p.name, p.alive, p.info or {}) for p in members]:
        if r is None:
            st = {}
        elif info is None:
            st = r.state or {}
        else:
            st = ((info.get("copies") or {}).get(str(r.pk)) or {}).get("st") or {}
        role = "home" if (r.home == node if r else node == t.node_id) else (r.nodes.get(node, "") if r else "")
        boxes.append({"node": node, "name": name, "me": info is None, "alive": alive, "role": role, "st": st, "age": int(time.time() - st["files_at"]) if st.get("files_at") else None})
    return {"app": a, "r": r, "uid": str(r.pk if r else a.pk), "title": (a.title if a else r.title) or (a or r).name, "name": (a or r).name, "icon": (a or r).icon,
            "here": here, "home": who(r.home) if r else t.label, "boxes": boxes, "can": can(a) if a and here else None}
