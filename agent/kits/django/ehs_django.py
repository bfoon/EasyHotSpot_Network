"""What a Django project needs to run well behind the box, added from outside: the project itself is never changed.

The box mounts this folder read-only at /ehs in the app's container and starts the app with
``python /ehs/ehs_django.py run <the project's own command>``. That
  * keeps a SQLite database and the uploads in /ehs-data (a volume), so a new version does not lose them,
  * brings the database up to date, makes the first administrator, then becomes the project's own server,
  * and lets Django read ehs_settings: the project's settings, plus CSS / JavaScript / uploads served without
    DEBUG or WhiteNoise, the app's addresses allowed, https known behind the box, and the switches of the app's page.

It runs inside other people's projects: Python 3.6+, Django 2.2+, no other package. Each step is on its own: one that
fails says so in the log and the app starts anyway."""
import gzip
import importlib
import ipaddress
import json
import mimetypes
import os
import posixpath
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
KEEP = os.environ.get("EHS_KEEP", "/ehs-data")
TMP = os.environ.get("EHS_TMP", "/tmp/ehs-django")
STATE = os.path.join(TMP, "state.json")
HOSTS = os.environ.get("EHS_HOSTS_FILE", os.path.join(HERE, "hosts.json"))
MARK = "@@ehs-django@@"
# the box put changed files into this container while it runs: PAGES is touched for pages and styles, SIGUSR2 is sent for code.
# PAGES_OK and CODE_OK tell the box that the server which runs now can do that
PAGES, PAGES_OK, CODE_OK = (os.path.join(TMP, n) for n in ("pages", "pages-ok", "code-ok"))
WAITING = re.compile(r"could not connect|connection refused|could not translate host|failed to resolve host|name or service not known|can't connect|"
                     r"starting up|not yet accepting|server has gone away|temporary failure in name|no route to host|timed? ?out", re.I)


def say(text):
    print("[box] " + text, flush=True)


def read_json(path):
    try:
        with open(path) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def remember(**kw):
    st = read_json(STATE)
    st.update(kw)
    try:
        os.makedirs(TMP, exist_ok=True)
        with open(STATE + ".new", "w") as f:
            json.dump(st, f)
        os.replace(STATE + ".new", STATE)
    except OSError as e:
        say("could not write %s: %s" % (STATE, e))
    return st


# ─────────────────────────────── the project ───────────────────────────────

def _text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def project_settings():
    """The settings its web server uses: the environment's, wsgi.py's, asgi.py's, then manage.py's."""
    for k in ("EHS_PROJECT_SETTINGS", "DJANGO_SETTINGS_MODULE"):
        v = os.environ.get(k, "")
        if v and v != "ehs_settings":
            return v
    dirs = sorted(d for d in os.listdir(".") if os.path.isdir(d) and not d.startswith((".", "_")))
    for f in [os.path.join(d, n) for n in ("wsgi.py", "asgi.py") for d in dirs] + ["wsgi.py", "manage.py"]:
        m = re.search(r"""DJANGO_SETTINGS_MODULE['"]\s*(?:,|\]\s*=)\s*['"]([\w.]+)['"]""", _text(f))
        if m:
            return m.group(1)
    return ""


def enter():
    """The environment of everything started from here. → is there a Django project?"""
    name = project_settings() if os.path.isfile("manage.py") else ""
    if not name:
        return False
    cwd = os.getcwd()
    os.environ["EHS_PROJECT_SETTINGS"] = name
    os.environ.setdefault("XDG_CACHE_HOME", os.path.join(TMP, "cache"))    # WeasyPrint, matplotlib: a place to write
    os.environ["DJANGO_SETTINGS_MODULE"] = "ehs_settings"
    if not os.access(os.path.expanduser("~"), os.W_OK):
        os.environ["HOME"] = TMP
        os.makedirs(TMP, exist_ok=True)
    old = [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p and p not in (HERE, cwd)]
    os.environ["PYTHONPATH"] = os.pathsep.join([HERE, cwd] + old)
    for p in (cwd, HERE):
        if p not in sys.path:
            sys.path.insert(0, p)
    return True


def mounted(path):
    """Is it in a volume (kept), or in the container (gone with the next version)?"""
    path = os.path.realpath(path)
    best = "/"
    for line in _text("/proc/self/mounts").splitlines():
        at = (line.split(" ") + [""])[1].replace("\\040", " ")
        if (path == at or path.startswith(at.rstrip("/") + "/")) and len(at) > len(best):
            best = at
    return best != "/"


def can_write(folder):
    try:
        os.makedirs(folder, exist_ok=True)
        probe = os.path.join(folder, ".ehs-probe")
        with open(probe, "w"):
            pass
        os.unlink(probe)
        return True
    except OSError:
        return False


def to_keep(mod):
    """What the project writes inside the container: {"db": {alias: [path now, path under the kept folder]}, "media": …}"""
    out = {"db": {}, "media": None}
    for alias, d in (getattr(mod, "DATABASES", None) or {}).items():
        name = str((d or {}).get("NAME") or "")
        if "sqlite" not in str((d or {}).get("ENGINE", "")) and "spatialite" not in str((d or {}).get("ENGINE", "")):
            continue
        if name and name != ":memory:" and not name.startswith("file:"):
            path = os.path.abspath(name)
            if not mounted(path):
                out["db"][alias] = [path, "db/%s.sqlite3" % re.sub(r"[^A-Za-z0-9_-]", "-", str(alias))]
    root = str(getattr(mod, "MEDIA_ROOT", "") or "")
    if root:
        root = os.path.abspath(root)
        if not mounted(root) and not os.path.exists(os.path.join(root, "manage.py")) and root != "/":
            out["media"] = [root, "media"]
    return out


def copy_db(src, dst):
    """A whole copy, also while the app writes to it."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    part = dst + ".part"
    if os.path.exists(part):
        os.unlink(part)
    a = sqlite3.connect(src, timeout=20)
    b = sqlite3.connect(part)
    try:
        a.backup(b)
    except AttributeError:                                  # Python 3.6
        b.close()
        shutil.copyfile(src, part)
    finally:
        a.close()
        b.close()
    os.replace(part, dst)


def copy_missing(src, dst):
    n = 0
    for root, _dirs, files in os.walk(src):
        to = os.path.join(dst, os.path.relpath(root, src))
        os.makedirs(to, exist_ok=True)
        for f in files:
            if not os.path.exists(os.path.join(to, f)) and os.path.isfile(os.path.join(root, f)):
                shutil.copyfile(os.path.join(root, f), os.path.join(to, f))
                n += 1
    return n


def pack():
    """Inside a version that ran without the kept folder: its database and uploads into TMP/keep, for the box to bring
    along to the next version."""
    out = os.path.join(TMP, "keep")
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    got = []
    plan = to_keep(importlib.import_module(os.environ["EHS_PROJECT_SETTINGS"]))
    for src, rel in plan["db"].values():
        if os.path.isfile(src):
            copy_db(src, os.path.join(out, rel))
            got.append(os.path.basename(src))
    if plan["media"] and os.path.isdir(plan["media"][0]):
        n = copy_missing(plan["media"][0], os.path.join(out, "media"))
        got += ["%d uploads" % n] if n else []
    return {"got": got, "at": out}


def keep(mod, copy=True):
    """Database and uploads that would go with the container: into the volume, once. copy=False (a worker): only look
    where they are. → is everything there?"""
    if not mounted(KEEP) and "EHS_KEEP" not in os.environ:
        return True
    plan = to_keep(mod)
    if not (plan["db"] or plan["media"]):
        return True
    if not copy:
        dbs = {a: os.path.join(KEEP, rel) for a, (_src, rel) in plan["db"].items()}
        remember(db=dbs, media=os.path.join(KEEP, "media") if plan["media"] else "")
        return all(os.path.exists(p) for p in dbs.values())
    if not can_write(KEEP):
        say("the kept folder can't be written: the database and uploads stay inside this version")
        return True
    dbs = {}
    for alias, (src, rel) in plan["db"].items():
        dst = os.path.join(KEEP, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if not os.path.exists(dst) and os.path.isfile(src) and os.path.getsize(src):
            copy_db(src, dst)
            say("%s is kept from one version to the next now" % os.path.basename(src))
        dbs[alias] = dst
    media = ""
    if plan["media"]:
        src, media = plan["media"][0], os.path.join(KEEP, "media")
        os.makedirs(media, exist_ok=True)
        if os.path.isdir(src):
            copy_missing(src, media)
        try:                                                # code that writes to the old path directly still gets there
            if os.path.isdir(src) and not os.path.islink(src):
                os.rename(src, src + ".of-the-image")
            if not os.path.lexists(src):
                os.symlink(media, src)
        except OSError:
            pass
    remember(db=dbs, media=media)
    return True


# ─────────────────────────────── from SQLite to the project's real database ───────────────────────────────
OLD = os.path.join(KEEP, "db", "default.sqlite3")
MOVE = os.path.join(KEEP, "moving.json")


def moves(mod):
    """The project uses PostgreSQL / MySQL now, and the app's data is still in the SQLite file it ran with before."""
    engine = str(((getattr(mod, "DATABASES", None) or {}).get("default") or {}).get("ENGINE", ""))
    return bool(engine) and "sqlite" not in engine and "spatialite" not in engine and os.path.isfile(OLD)


def _move_state(text):
    with open(MOVE + ".new", "w") as f:
        json.dump({"state": text}, f)
    os.replace(MOVE + ".new", MOVE)


def move_data():
    """Everything from the SQLite file into the new database, in one go or not at all. If it can't, the app stays on the
    SQLite file (nobody's data disappears) and the next start tries again."""
    env = dict(os.environ, EHS_MOVE="1")
    work = os.path.join(TMP, "old.sqlite3")
    dump = os.path.join(TMP, "data.json")
    _move_state("moving")
    try:
        say("the project has a real database now: moving the data from SQLite into it")
        migrate(env)
        rc, out = kit("rows", "default", env=env)
        if rc or '"users": 0' not in out:
            raise RuntimeError(_last(out) if rc else "the new database has users already")
        copy_db(OLD, work)
        env2 = dict(env, EHS_FROM=work)
        for args in (("migrate", "--noinput", "--database", "ehs_old"),
                     ("dumpdata", "--database", "ehs_old", "--natural-foreign", "--natural-primary", "-e", "contenttypes", "-e", "auth.permission",
                      "-e", "admin.logentry", "-e", "sessions", "-o", dump)):
            rc, out = manage(*args, env=env2)
            if rc and "sessions" in out and "-e" in args:
                rc, out = manage(*args[:-4], "-o", dump, env=env2)
            if rc:
                raise RuntimeError(_last(out))
        rc, out = kit("load", dump, env=env)
        if rc:
            raise RuntimeError(_last(out))
        os.rename(OLD, OLD + ".before-%d" % time.time())
        os.unlink(MOVE)
        say("the data is in the new database; the SQLite file is kept beside it")
    except Exception as e:
        _move_state("stay")
        remember(move_note=str(e)[:300])
        say("the data could not be moved (%s): the app stays on its SQLite database" % str(e)[:300])
    finally:
        for p in (work, dump):
            if os.path.exists(p):
                os.unlink(p)


def load(path):
    """loaddata without the project's own signals: they would make a second profile for every user that has one."""
    import django
    django.setup()
    from django.core.management import call_command
    from django.db.models import signals
    for s in (signals.pre_save, signals.post_save, signals.m2m_changed):
        s.receivers = []
        s.sender_receivers_cache.clear()
    call_command("loaddata", path, verbosity=0)



# ─────────────────────────────── its settings, made to fit ───────────────────────────────

def static_backend(ns):
    st = ns.get("STORAGES")
    if isinstance(st, dict) and isinstance(st.get("staticfiles"), dict):
        return str(st["staticfiles"].get("BACKEND") or "")
    return str(ns.get("STATICFILES_STORAGE") or "")


def needs_collect(ns):
    """Storages that name files by their content (style.4f3a….css) read a list that collectstatic makes."""
    name = static_backend(ns)
    if not name:
        return False
    if "Manifest" in name:
        return True
    try:
        mod, _, cls = name.rpartition(".")
        return hasattr(getattr(importlib.import_module(mod), cls), "manifest_name")
    except Exception:
        return False


def _files_middleware(ns):
    have = list(ns.get("MIDDLEWARE") or [])
    me = "ehs_django.Files"
    if me not in have:
        # in front of everything, so files need no session or sign-in; a project's own WhiteNoise goes first
        wn = [i for i, m in enumerate(have) if "whitenoise" in str(m).lower()]
        have.insert(wn[-1] + 1 if wn else 0, me)
        if wn:
            have.insert(0, "ehs_django.Front")
    ns["MIDDLEWARE"] = have


def apply(ns):
    mod = importlib.import_module(os.environ.get("EHS_PROJECT_SETTINGS") or project_settings())
    for k in dir(mod):
        if k.isupper():
            ns[k] = getattr(mod, k)
    st = read_json(STATE)
    if os.environ.get("EHS_DEBUG") in ("0", "1"):
        ns["DEBUG"] = os.environ["EHS_DEBUG"] == "1"
    if os.environ.get("EHS_SECRET_KEY"):
        ns["SECRET_KEY"] = os.environ["EHS_SECRET_KEY"]

    if not ns.get("STATIC_URL"):
        ns["STATIC_URL"] = "/static/"
    if st.get("static_root") or not ns.get("STATIC_ROOT"):
        ns["STATIC_ROOT"] = st.get("static_root") or os.path.join(TMP, "static")
    if st.get("plain_static"):
        plain = "django.contrib.staticfiles.storage.StaticFilesStorage"
        if isinstance(ns.get("STORAGES"), dict) and "staticfiles" in ns["STORAGES"]:
            ns["STORAGES"] = dict(ns["STORAGES"], staticfiles={"BACKEND": plain})
        else:
            ns["STATICFILES_STORAGE"] = plain

    dbs = dict(ns.get("DATABASES") or {})
    if os.environ.get("EHS_FROM"):
        dbs["ehs_old"] = {"ENGINE": "django.db.backends.sqlite3", "NAME": os.environ["EHS_FROM"]}
    elif not os.environ.get("EHS_MOVE") and moves(mod) and read_json(MOVE).get("state") == "stay":
        dbs["default"] = {"ENGINE": "django.db.backends.sqlite3", "NAME": OLD}
    for alias, path in (st.get("db") or {}).items():
        if alias in dbs:
            dbs[alias] = dict(dbs[alias], NAME=path)
    if dbs:
        ns["DATABASES"] = dbs
    if st.get("media"):
        ns["MEDIA_ROOT"] = st["media"]

    ns["ALLOWED_HOSTS"] = list(ns.get("ALLOWED_HOSTS") or [])
    if ns.get("SECURE_PROXY_SSL_HEADER") is None:          # the box's own web server always sets it
        ns["SECURE_PROXY_SSL_HEADER"] = ("HTTP_X_FORWARDED_PROTO", "https")
    if ns.get("SECURE_SSL_REDIRECT"):                      # done by Files, only for the addresses that have https
        ns["SECURE_SSL_REDIRECT"] = False
        ns["EHS_SSL_REDIRECT"] = True
    own_cookie(ns)
    patient_channels(ns)
    _files_middleware(ns)


def own_cookie(ns):
    """Apps opened at one address on different ports share their cookies (a browser does not look at the port), and all
    Django projects call theirs "sessionid": opening one signed you out of the other. Each app gets its own name for it.
    One that has chosen a name keeps it."""
    app = re.sub(r"[^a-z0-9]+", "_", os.environ.get("EHS_APP", "").lower()).strip("_")
    if app and ns.get("SESSION_COOKIE_NAME", "sessionid") == "sessionid":
        ns["SESSION_COOKIE_NAME"] = "sessionid_" + app


def patient_channels(ns):
    """Live pages (Channels) wait 5 seconds at a time for a message in Redis. redis-py 8 gives up reading after the same 5
    seconds, so every connection broke as soon as nothing happened. A limit of the project's own stays."""
    layers = ns.get("CHANNEL_LAYERS")
    if not isinstance(layers, dict):
        return
    out = {}
    for name, layer in layers.items():
        conf = layer.get("CONFIG") if isinstance(layer, dict) else None
        if isinstance(conf, dict) and str(layer.get("BACKEND", "")).startswith("channels_redis.") and isinstance(conf.get("hosts"), (list, tuple)):
            hosts = []
            for h in conf["hosts"]:
                if isinstance(h, (list, tuple)) and len(h) == 2:
                    h = {"host": h[0], "port": h[1]}
                elif isinstance(h, (str, bytes)):
                    h = {"address": h}
                hosts.append(dict({"socket_timeout": 30}, **h) if isinstance(h, dict) else h)
            layer = dict(layer, CONFIG=dict(conf, hosts=hosts))
        out[name] = layer
    ns["CHANNEL_LAYERS"] = out


# ─────────────────────────────── CSS, JavaScript, uploads ───────────────────────────────
for _ext, _type in ((".css", "text/css"), (".js", "text/javascript"), (".mjs", "text/javascript"), (".svg", "image/svg+xml"),
                    (".woff", "font/woff"), (".woff2", "font/woff2"), (".webp", "image/webp"), (".avif", "image/avif"),
                    (".json", "application/json"), (".map", "application/json"), (".wasm", "application/wasm"),
                    (".webmanifest", "application/manifest+json"), (".mp4", "video/mp4")):
    mimetypes.add_type(_type, _ext)
SQUEEZE = re.compile(r"^(text/|application/(json|javascript|manifest\+json|wasm)|image/svg)")
NAMED = re.compile(r"\.[0-9a-f]{8,32}\.")                   # style.4f3a21c09b7e.css: never changes
RUNS = re.compile(r"html|xml|svg", re.I)                    # an upload the browser would run as a page of the app


def _inside(root, rel):
    """root/rel when that is a file really inside root, else None."""
    if not root or not rel or "\x00" in rel:
        return None
    root = os.path.realpath(str(root))
    path = os.path.realpath(os.path.join(root, *[p for p in rel.split("/") if p]))
    return path if path.startswith(root + os.sep) and os.path.isfile(path) else None


def _rel(url, path):
    """What comes after STATIC_URL / MEDIA_URL in the address, or None. (None too when they are on another server.)"""
    url = str(url or "")
    if not url or "//" in url:
        return None
    url = "/" + url.strip("/") + "/"
    if url == "//" or not path.startswith(url):
        return None
    rel = path[len(url):]
    if not rel or rel.endswith("/") or ".." in rel.split("/") or posixpath.normpath(rel).startswith("/"):
        return None
    return rel


class _Slice(object):
    """Part of a file, for videos (Range: bytes=…)."""
    def __init__(self, path, start, length):
        self.f, self.left = open(path, "rb"), length
        self.f.seek(start)

    def __iter__(self):
        while self.left > 0:
            b = self.f.read(min(65536, self.left))
            if not b:
                break
            self.left -= len(b)
            yield b

    def close(self):
        self.f.close()


_small = {}


def send(request, path, cache, upload=False):
    from django.http import FileResponse, HttpResponse, StreamingHttpResponse
    from django.utils.http import http_date
    st = os.stat(path)
    kind = mimetypes.guess_type(path)[0] or "application/octet-stream"
    tag = '"%x-%x"' % (st.st_mtime_ns, st.st_size)
    asked = request.META.get("HTTP_RANGE", "")
    squeeze = bool(SQUEEZE.match(kind)) and 512 < st.st_size <= 3000000
    if request.META.get("HTTP_IF_NONE_MATCH", "").replace("W/", "") == tag:
        r = HttpResponse(status=304)
        del r["Content-Type"]
    elif squeeze and not asked and "gzip" in request.META.get("HTTP_ACCEPT_ENCODING", ""):
        key = (path, tag)
        body = _small.get(key)
        if body is None:
            with open(path, "rb") as f:
                body = gzip.compress(f.read(), 6)
            if len(_small) >= 80:
                _small.clear()
            if len(body) <= 400000:
                _small[key] = body
        r = HttpResponse(body, content_type=kind)
        r["Content-Encoding"] = "gzip"
        r["Content-Length"] = str(len(body))
    else:
        m = re.match(r"^bytes=(\d*)-(\d*)$", asked)
        if m and (m.group(1) or m.group(2)) and st.st_size:
            if m.group(1):
                a, b = int(m.group(1)), min(int(m.group(2) or st.st_size), st.st_size - 1)
            else:
                a, b = max(0, st.st_size - int(m.group(2))), st.st_size - 1
            if a > b:
                r = HttpResponse(status=416)
                r["Content-Range"] = "bytes */%d" % st.st_size
                return r
            part = _Slice(path, a, b - a + 1)
            r = StreamingHttpResponse(iter(part), status=206, content_type=kind)
            r._resource_closers.append(part.close) if hasattr(r, "_resource_closers") else r._closable_objects.append(part)
            r["Content-Range"] = "bytes %d-%d/%d" % (a, b, st.st_size)
            r["Content-Length"] = str(b - a + 1)
        else:
            r = FileResponse(open(path, "rb"), content_type=kind)
            r["Content-Length"] = str(st.st_size)
        r["Accept-Ranges"] = "bytes"
    r["ETag"], r["Last-Modified"], r["Cache-Control"] = tag, http_date(st.st_mtime), cache
    r["X-Content-Type-Options"] = "nosniff"
    if squeeze:
        r["Vary"] = "Accept-Encoding"
    if upload and RUNS.search(kind):                        # somebody's upload never acts as the app in a browser
        r["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"
    return r


_hosts = {"at": 0.0, "mtime": None, "got": {}}


def hosts():
    """The app's addresses, written by the box; read again when they change (made public, renamed…): no restart."""
    now = time.monotonic()
    if now - _hosts["at"] > 3 or not _hosts["at"]:
        _hosts["at"] = now
        try:
            m = os.stat(HOSTS).st_mtime_ns
        except OSError:
            m = None
        if m != _hosts["mtime"]:
            _hosts["mtime"], _hosts["got"] = m, read_json(HOSTS)
        allow_hosts()
    return _hosts["got"]


def allow_hosts():
    from django.conf import settings
    names = [str(x) for x in _hosts["got"].get("names") or []]
    if names and isinstance(settings.ALLOWED_HOSTS, list) and "*" not in settings.ALLOWED_HOSTS:
        for n in names + ["localhost", "127.0.0.1", "[::1]"]:
            if n not in settings.ALLOWED_HOSTS:
                settings.ALLOWED_HOSTS.append(n)


def _name(request):
    h = request.META.get("HTTP_HOST", "").lower()
    return h.split("]")[0].strip("[") if h.startswith("[") else h.rsplit(":", 1)[0]


def at_home(name):
    """An address of the office side: the app's own name there, or a private address."""
    if name in (_hosts["got"].get("local") or []) or name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_private
    except ValueError:
        return False


_seen = {"files": []}


def _stamp():
    try:
        return os.stat(PAGES).st_mtime
    except OSError:
        return 0


def fresh():
    """Django keeps its pages in memory; when the box changed some, they are read again."""
    at = _stamp()
    if at == _seen.get("pages", 0):
        return
    _seen["pages"] = at
    for f in _seen["files"]:
        f.found.clear()
    try:
        from django.template.autoreload import reset_loaders
        reset_loaders()
    except ImportError:                                     # Django before 3.2
        from django.template import engines
        for b in engines.all():
            for ld in getattr(getattr(b, "engine", None), "template_loaders", []):
                ld.reset()
    try:
        from django.contrib.staticfiles.storage import staticfiles_storage
        if hasattr(staticfiles_storage, "load_manifest"):   # its list of file names (style.1a2b3c.css) is read again
            got = staticfiles_storage.load_manifest()
            if isinstance(got, tuple):
                staticfiles_storage.hashed_files, staticfiles_storage.manifest_hash = got
            else:                                           # Django before 4.2
                staticfiles_storage.hashed_files = got
    except Exception:
        pass


def _start_again(*_a):
    """The same server, in the same place, with the code as it is now: a second or two instead of a new container."""
    try:
        os.unlink(CODE_OK)
    except OSError:
        pass
    argv = list(getattr(sys, "orig_argv", None) or _text("/proc/self/cmdline").rstrip("\0").split("\0"))
    say("the box changed some code: starting again with it")
    sys.stdout.flush()
    os.execv(sys.executable, argv)


def ready_for_changes():
    """Told to the box by the process that answers people."""
    _seen["pages"] = _stamp()
    try:
        os.makedirs(TMP, exist_ok=True)
        with open(PAGES_OK, "w") as f:
            f.write("1")
        # one single Python process, started by the container itself; gunicorn has its own way (SIGHUP)
        if os.getpid() == 1 and "gunicorn" not in sys.modules and os.path.basename(sys.executable or "").startswith("python"):
            signal.signal(signal.SIGUSR2, _start_again)
            with open(CODE_OK, "w") as f:
                f.write("1")
    except (OSError, ValueError):                           # not the main thread: then the box starts the container again
        pass


class Front(object):
    """Addresses and cookies."""
    def __init__(self, get_response):
        self.get_response = get_response
        ready_for_changes()

    def __call__(self, request):
        fresh()
        from django.conf import settings
        from django.http import HttpResponseRedirect
        known = hosts()
        name = _name(request)
        if getattr(settings, "EHS_SSL_REDIRECT", False) and name in (known.get("https") or []) and not request.is_secure():
            return HttpResponseRedirect("https://%s%s" % (name, request.get_full_path()))
        r = self.answer(request)
        if r.cookies and at_home(name) and not request.is_secure():
            # SESSION_COOKIE_SECURE on http://…: the browser drops the cookie and nobody can sign in. At the office only.
            for c in r.cookies.values():
                if c["secure"]:
                    c["secure"] = ""
                    if str(c["samesite"]).lower() == "none":
                        c["samesite"] = "Lax"
        return r

    def answer(self, request):
        return self.get_response(request)


class Files(Front):
    """STATIC_URL and MEDIA_URL, as a web server in front of Django would."""
    def __init__(self, get_response):
        super(Files, self).__init__(get_response)
        self.found = {}
        _seen["files"].append(self)

    def answer(self, request):
        if request.method in ("GET", "HEAD"):
            try:
                r = self.static(request) or self.media(request)
            except (OSError, ValueError):
                r = None
            if r is not None:
                return r
        return self.get_response(request)

    def static(self, request):
        from django.conf import settings
        rel = _rel(settings.STATIC_URL, request.path_info)
        if rel is None:
            return None
        path = self.found.get(rel)
        if not path or not os.path.isfile(path):
            path = find_static(rel)
            if not path:
                return None
            if not settings.DEBUG and len(self.found) < 5000:
                self.found[rel] = path
        return send(request, path, "public, max-age=31536000, immutable" if NAMED.search(rel) else "public, max-age=300")

    def media(self, request):
        from django.conf import settings
        from django.urls import Resolver404, resolve
        rel = _rel(settings.MEDIA_URL, request.path_info) if os.environ.get("EHS_MEDIA") != "off" else None
        if rel is None or not settings.MEDIA_ROOT:
            return None
        try:
            resolve(request.path_info)
            return None                                     # the project answers it itself (its own rules)
        except Resolver404:
            path = _inside(settings.MEDIA_ROOT, rel)
        return send(request, path, "private, max-age=300", upload=True) if path else None


def find_static(rel):
    from django.conf import settings
    from django.contrib.staticfiles import finders
    from django.core.exceptions import SuspiciousOperation

    def of_apps():
        try:
            got = finders.find(rel)
        except (SuspiciousOperation, Exception):            # noqa: B014 — a finder of the project may do anything
            return None
        return got if isinstance(got, str) and os.path.isfile(got) else None

    def of_root():
        return _inside(settings.STATIC_ROOT, rel)
    return (of_root() or of_apps()) if NAMED.search(rel) else (of_apps() or of_root())


# ─────────────────────────────── starting it ───────────────────────────────

def manage(*args, **kw):
    p = subprocess.run([sys.executable, "manage.py"] + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       universal_newlines=True, **kw)
    return p.returncode, p.stdout or ""


def kit(*args, **kw):
    p = subprocess.run([sys.executable, os.path.join(HERE, "ehs_django.py")] + list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       universal_newlines=True, **kw)
    return p.returncode, p.stdout or ""


def _last(text):
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    return lines[-1][:300] if lines else ""


def static_ready():
    """A storage that needs collectstatic: run it when its list is missing. When the project's own files can't pass
    (a stylesheet that names an image that isn't there), plain file names are used instead of an error on every page."""
    ns = {}
    apply(ns)
    if not needs_collect(ns):
        return
    root = str(ns["STATIC_ROOT"])
    if os.path.isfile(os.path.join(root, "staticfiles.json")):
        return
    if not can_write(root):
        remember(static_root=os.path.join(TMP, "static"))
    say("collectstatic…")
    rc, out = manage("collectstatic", "--noinput")
    if rc:
        remember(plain_static=True, static_note=_last(out))
        say("collectstatic failed (%s): the files are served with their plain names" % _last(out))


def set_aside_leftover():
    """A db.sqlite3 committed with the project long ago, made by other migrations. When it doesn't even have the table of
    the project's users, the app can never have worked with it: put aside (not deleted), and a good one is made."""
    path = (read_json(STATE).get("db") or {}).get("default")
    if not path or not os.path.isfile(path):
        return False
    _rc, out = manage("shell", "-c", "from django.contrib.auth import get_user_model as g; print('@@users ' + g()._meta.db_table)")
    m = re.search(r"@@users (\S+)", out)
    c = sqlite3.connect(path)
    try:
        if not m or c.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (m.group(1),)).fetchone():
            return False
    finally:
        c.close()
    os.rename(path, "%s.leftover-%d" % (path, time.time()))
    say("the project's db.sqlite3 does not fit its migrations and has no users table: it is put aside, a new one is made")
    return True


def migrate(env=None):
    for i in range(30):
        rc, out = manage("migrate", "--noinput", env=env)
        if i == 0 and "InconsistentMigrationHistory" in out and set_aside_leftover():
            continue
        if rc == 0 or not WAITING.search(out) or i == 29:
            break
        if i == 0:
            say("waiting for its database…")
        time.sleep(2)
    print(out.rstrip(), flush=True)
    remember(migrate_note="" if rc == 0 else _last(out))
    if rc:
        say("its migrations failed: %s" % _last(out))
    elif os.environ.get("DJANGO_SUPERUSER_USERNAME") and env is None:
        rc, out = manage("createsuperuser", "--noinput")
        if rc and "already" not in out:
            say("no first administrator (%s): make one on the app's page" % _last(out))


def has(module):
    try:
        import importlib.util
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


RUNSERVER = re.compile(r"(?:\S*python[\d.]*\s+)?(?:\./)?manage\.py\s+runserver((?:\s+(?:--\S+|[\w.:\[\]]*\d+))*)")


def server(cmd):
    """The project's command: its development server becomes gunicorn, and gunicorn answers several people at once."""
    text = cmd[-1] if len(cmd) >= 3 and cmd[1] in ("-c", "-lc") else " ".join(shlex.quote(c) for c in cmd)
    m = RUNSERVER.search(text)
    ns = {}
    try:
        apply(ns)
    except Exception:                                       # Django will say it better in the log
        return cmd
    if m:
        at = next((a for a in m.group(1).split() if not a.startswith("--")), "8000")
        at = at if ":" in at else "0.0.0.0:" + at
        app = str(ns.get("WSGI_APPLICATION") or "")
        if has("gunicorn") and app and not ns.get("ASGI_APPLICATION"):
            mod, _, var = app.rpartition(".")
            new = "gunicorn %s:%s --bind %s" % (mod, var, at)
            say("gunicorn instead of the development server")
        else:
            new = "%s manage.py runserver %s --noreload" % (shlex.quote(sys.executable), at)
            say("this is Django's development server: add gunicorn to requirements.txt")
            remember(dev_server=True)
        text = text[:m.start()] + new + text[m.end():]
        cmd = cmd[:-1] + [text] if len(cmd) >= 3 and cmd[1] in ("-c", "-lc") else shlex.split(text)
    if re.search(r"\bgunicorn\b", text) and not os.environ.get("GUNICORN_CMD_ARGS") and not os.path.exists("gunicorn.conf.py") \
            and not re.search(r"\s(-c|--config)\b", re.sub(r"^\s*\S*sh\s+-c", "", text)):
        args = "" if re.search(r"\s(-w|--workers)\b", text) or os.environ.get("WEB_CONCURRENCY") else "--workers 2 "
        if not re.search(r"\s(-k|--worker-class|--threads)\b", text):
            args += "--threads 4"
        if args.strip():
            os.environ["GUNICORN_CMD_ARGS"] = args.strip()
    return cmd


def run(cmd):
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    for f in (PAGES_OK, CODE_OK):
        try:
            os.unlink(f)
        except OSError:
            pass
    if enter():
        try:
            if moves(importlib.import_module(os.environ["EHS_PROJECT_SETTINGS"])):
                move_data()
        except Exception as e:
            say("its data: %s: %s" % (type(e).__name__, str(e)[:300]))
        for what, step in (("keeping its data", lambda: keep(importlib.import_module(os.environ["EHS_PROJECT_SETTINGS"]))),
                           ("its static files", static_ready), ("its database", migrate)):
            try:
                step()
            except Exception as e:
                say("%s: %s: %s" % (what, type(e).__name__, str(e)[:300]))
        cmd = server(cmd)
    else:
        say("no manage.py with settings in %s: the app starts as it is" % os.getcwd())
    sys.stdout.flush()
    os.execvp(cmd[0], cmd)


def side(cmd):
    """A worker or scheduler of the same project: it starts when the web part has the database ready."""
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    if enter():
        for i in range(180):
            why = ""
            try:
                mod = importlib.import_module(os.environ["EHS_PROJECT_SETTINGS"])
                if moves(mod) and read_json(MOVE).get("state") != "stay":
                    why = "its data to be moved"
                elif not keep(mod, copy=False):
                    why = "the database"
                else:
                    rc, out = manage("migrate", "--check")
                    if rc and "unrecognized arguments" not in out:
                        why = "the database: " + (_last(out) if WAITING.search(out) else "its tables are being made")
            except Exception as e:
                why = "%s: %s" % (type(e).__name__, str(e)[:200])
            if not why:
                break
            if i % 12 == 0:
                say("waiting for " + why)
            time.sleep(5)
        try:
            static_ready()
        except Exception as e:
            say("its static files: %s" % str(e)[:300])
    sys.stdout.flush()
    os.execvp(cmd[0], cmd)


# ─────────────────────────────── what the app's page asks ───────────────────────────────

def _local(v):
    return bool(re.search(r"(^|[/@'\"\s(])(localhost|127\.0\.0\.1)([:/'\",)]|$)", str(v)))


def report():
    import django
    django.setup()
    from django.conf import settings
    from django.db import connections
    st = read_json(STATE)
    project = importlib.import_module(os.environ["EHS_PROJECT_SETTINGS"])
    out = {"django": django.get_version(), "python": "%d.%d.%d" % sys.version_info[:3], "settings": os.environ["EHS_PROJECT_SETTINGS"],
           "debug": bool(settings.DEBUG), "debug_project": bool(getattr(project, "DEBUG", False)),
           "own_key": bool(os.environ.get("EHS_SECRET_KEY")),
           "key_public": not os.environ.get("EHS_SECRET_KEY") and (str(settings.SECRET_KEY).startswith("django-insecure-")
                                                                   or len(str(settings.SECRET_KEY)) < 32),
           "any_host": "*" in (getattr(project, "ALLOWED_HOSTS", None) or []),
           "whitenoise": any("whitenoise" in str(m).lower() for m in settings.MIDDLEWARE),
           "dev_server": bool(st.get("dev_server")), "static_note": st.get("static_note", ""),
           "migrate_note": st.get("migrate_note", ""), "move_note": st.get("move_note", "")}
    admin = "django.contrib.admin" in settings.INSTALLED_APPS
    out["admin"] = admin
    out["static_ok"] = bool(find_static("admin/css/base.css")) if admin else True
    db = settings.DATABASES.get("default") or {}
    lite = "sqlite" in str(db.get("ENGINE", ""))
    out["db"] = {"kind": str(db.get("ENGINE", "")).rsplit(".", 1)[-1], "kept": mounted(str(db.get("NAME"))) if lite else True}
    root = str(settings.MEDIA_ROOT or "")
    out["media"] = {"set": bool(root), "kept": bool(root) and mounted(root), "url": str(settings.MEDIA_URL or "")}
    try:
        from django.db.migrations.executor import MigrationExecutor
        ex = MigrationExecutor(connections["default"])
        out["pending"] = len(ex.migration_plan(ex.loader.graph.leaf_nodes()))
        from django.apps import apps
        from django.db.migrations.autodetector import MigrationAutodetector
        from django.db.migrations.state import ProjectState
        diff = MigrationAutodetector(ex.loader.project_state(), ProjectState.from_apps(apps)).changes(graph=ex.loader.graph)
        out["unmade"] = sorted(diff)[:12]
        from django.contrib.auth import get_user_model
        users = get_user_model()._default_manager
        out["users"], out["admins"] = users.count(), users.filter(is_superuser=True).count()
    except Exception as e:
        out["db_error"] = "%s: %s" % (type(e).__name__, str(e).strip()[:200])
    # its cache, queue or channels at "localhost": inside a container that is the app itself, where nothing listens
    out["localhost"] = [k for k in ("CELERY_BROKER_URL", "BROKER_URL", "CELERY_RESULT_BACKEND", "CACHES", "CHANNEL_LAYERS", "REDIS_URL")
                        if _local(getattr(settings, k, ""))]
    if any(_local(d.get("HOST")) for d in settings.DATABASES.values()):
        out["localhost"].insert(0, "DATABASES")
    return out


def person():
    """An administrator made, or a password changed; the details come on stdin, never on the command line."""
    ask = json.loads(sys.stdin.read() or "{}")
    import django
    django.setup()
    from django.contrib.auth import get_user_model
    from django.contrib.auth.password_validation import validate_password
    from django.core.exceptions import ValidationError
    User = get_user_model()
    name, new = str(ask.get("username") or ""), False
    u = User._default_manager.filter(**{User.USERNAME_FIELD: name}).first()
    if u is None and not ask.get("create"):
        return {"error": "There is no user “%s”." % name}
    if u is None:
        new = True
        u = User(**{User.USERNAME_FIELD: name})
        mail = getattr(User, "EMAIL_FIELD", "email")
        if ask.get("email") and mail != User.USERNAME_FIELD and hasattr(u, mail):
            setattr(u, mail, ask["email"])
    try:
        validate_password(ask.get("password") or "", u)
    except ValidationError as e:
        return {"error": " ".join(e.messages)}
    u.set_password(ask["password"])
    if ask.get("create"):
        for k in ("is_staff", "is_superuser", "is_active"):
            if hasattr(u, k):
                setattr(u, k, True)
    u.save()
    return {"ok": True, "new": new}


RUN = {"migrate": ["migrate", "--noinput"], "showmigrations": ["showmigrations"], "check": ["check", "--deploy"],
       "clearsessions": ["clearsessions"], "collectstatic": ["collectstatic", "--noinput"]}


def main(argv):
    what = argv[0] if argv else ""
    if what == "run":
        run(argv[1:])
        return 1
    if what == "side":
        side(argv[1:])
        return 1
    if what in ("load", "rows"):                            # steps of move_data()
        enter()
        if what == "load":
            load(argv[1])
        else:
            import django
            django.setup()
            from django.contrib.auth import get_user_model
            print(json.dumps({"users": get_user_model()._default_manager.using(argv[1]).count()}))
        return 0
    if what not in ("report", "pack", "person", "manage"):
        print("run | report | pack | person | manage <%s>" % "|".join(sorted(RUN)))
        return 2
    if not enter():
        out = {"error": "There is no manage.py with settings in %s." % os.getcwd()}
    else:
        try:
            if what == "manage":
                rc, text = manage(*RUN[argv[1]])
                out = {"ok": rc == 0, "text": text[-20000:]}
            else:
                out = {"report": report, "pack": pack, "person": person}[what]()
        except Exception as e:
            out = {"error": "%s: %s" % (type(e).__name__, str(e).strip()[:400])}
    print("\n" + MARK + json.dumps(out), flush=True)
    return 0


if __name__ == "__main__":
    sys.modules.setdefault("ehs_django", sys.modules["__main__"])
    sys.exit(main(sys.argv[1:]))
