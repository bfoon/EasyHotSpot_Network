"""Django apps on the box: they start through the box's kit (agent/kits/django/ehs_django.py), which serves their CSS and
uploads, keeps a SQLite database, allows their addresses and more — the project itself is never changed. Here: what the
box tells the kit, the check-up of the app's page, and its buttons."""
import ipaddress
import logging
import re
import secrets
import shlex
from urllib.parse import urlparse

from django.core.cache import cache

from ..models import WebApp
from .engine import DockerError, box_networks, call

log = logging.getLogger("ehs.docker")
START = 'P=python; command -v python >/dev/null 2>&1 || P=python3; exec "$P" /ehs/ehs_django.py run "$@"'
WHAT = {"migrate": "Bring the database up to date", "showmigrations": "Show its migrations", "check": "Django's own security check",
        "clearsessions": "Clear old sign-ins", "collectstatic": "Collect the static files again"}


def is_django(app):
    return (app.spec or {}).get("release") == "django"


def opts(app):
    return dict((app.spec or {}).get("django") or {})


def on(app):
    return is_django(app)


def stale(app):
    """A Django app that still runs the way it did before the kit: a restart gives it everything."""
    return on(app) and app.status in ("running", "sleeping", "stopped") and not (app.spec or {}).get("kit")


def older(app):
    """It runs with the kit, but with that of an earlier version of the box."""
    from agent.docker import kit_rev
    return on(app) and bool((app.spec or {}).get("kit")) and app.spec.get("kit_rev") != kit_rev()


def own_command(cmd):
    """The project's own command, without what the box put before it."""
    from .webapps import DJANGO_RELEASE
    if cmd[:2] == ["sh", "-c"] and len(cmd) == 3 and str(cmd[2]).startswith(DJANGO_RELEASE):
        return shlex.split(cmd[2][len(DJANGO_RELEASE):])
    return list(cmd)


def hosts(app):
    """Every name and address the app is opened at."""
    from .webapps import domain, wan_address
    office = app.host(domain())
    names, https = [office], []
    if app.internet:
        ips = [wan_address()]
        for n in box_networks():
            ips += [str(i) for i in _mine(n)]
        names += [i for i in ips if i]
    for u in (app.share_url, app.share_api if app.share != "off" else ""):
        p = urlparse(u or "")
        if p.hostname and not (u == app.share_api and p.hostname in names):
            names.append(p.hostname)
            if p.scheme == "https" and u == app.share_url:
                https.append(p.hostname)
    return {"names": list(dict.fromkeys(names)), "local": [office], "https": https}


def _mine(net):
    """The box's own address in one of its networks."""
    from apps.network.models import Network
    return [i.ip for i in (ipaddress.IPv4Interface(c) for c in Network.objects.values_list("cidr", flat=True)) if i.network == net]


def fit(app, s):
    """The main part's settings for the agent, started through the kit."""
    if not on(app) or not s.get("command"):
        return s
    cmd = own_command(s["command"])
    if not cmd or len(cmd) > 34 or any(len(c) > 500 for c in cmd):
        return s
    o, env = opts(app), dict(s.get("env") or {})
    env["EHS_APP"] = app.name                            # its session cookie is its own
    if o.get("debug") in ("0", "1"):
        env["EHS_DEBUG"] = o["debug"]
    if o.get("key"):
        env["EHS_SECRET_KEY"] = o["key"]
    return {**s, "command": ["sh", "-c", START, "ehs", *cmd], "env": env, "kit": "django", "hosts": hosts(app)}


def beside(app, s, web):
    """A part that runs the same program with another command (Celery's worker, its beat): the same settings, database
    and uploads as the web part. It waits until that one has the database ready."""
    if web.get("kit") != "django" or not s.get("command") or len(s["command"]) > 34 or any(len(c) > 500 for c in s["command"]):
        return s
    return {**s, "command": ["sh", "-c", START.replace("ehs_django.py run", "ehs_django.py side"), "ehs", *s["command"]],
            "kit": "django", "hosts": web["hosts"]}


def before_first(app):
    """The version that runs now kept its SQLite database and uploads inside its container: bring them along, once."""
    if not on(app) or (app.spec or {}).get("kit") or not app.image_tag or app.image_tag.endswith(":none"):
        return []
    got = call("docker_app_rescue", timeout=2400, name=app.name, part=app.main).get("got") or []
    if got:
        log.info("%s: kept from the version before: %s", app.name, ", ".join(got))
    return got


def runs(app):
    """It runs with the kit now."""
    from agent.docker import kit_rev
    cache.delete(_key(app))
    a = WebApp.objects.filter(pk=app.pk).first()
    if a is not None and on(a) and (not a.spec.get("kit") or older(a)):
        a.spec["kit"], a.spec["kit_rev"] = 1, kit_rev()
        WebApp.objects.filter(pk=a.pk).update(spec=a.spec)
        app.spec = a.spec


def sync_hosts():
    """The addresses of every Django app, to its kit. Never in the way of what asked for it."""
    for app in WebApp.objects.exclude(status="new"):
        if on(app) and app.spec.get("kit"):
            try:
                call("docker_app_hosts", name=app.name, hosts=hosts(app), timeout=30)
            except DockerError as e:
                log.warning("%s: its addresses: %s", app.name, e)


# ─────────────────────────────── the check-up ───────────────────────────────

def _key(app):
    return f"docker:django:{app.pk}"


def forget(app):
    cache.delete(_key(app))


def ask(app, what, data=None):
    r = call("docker_django", timeout=300, name=app.name, part=app.main, what=what, data=data or {})
    if r.get("error"):
        raise DockerError(r["error"])
    return r


def report(app, fresh=False):
    got = None if fresh else cache.get(_key(app))
    if got is None:
        got = ask(app, "report")
        cache.set(_key(app), got, 300)
    return got


def rows(app, r):
    """The report as lines: (tone, what, why it matters, the button that settles it or "")."""
    out = []

    def add(tone, title, text="", do=""):
        out.append({"tone": tone, "title": title, "text": text, "do": do})
    public = app.shared == "site" or app.internet
    if r.get("static_ok"):
        add("ok", "CSS and JavaScript are served", "The admin and your pages have their style, with DEBUG on or off."
            + (" collectstatic could not finish, so files keep their plain names: " + r["static_note"] if r.get("static_note") else ""))
    else:
        add("bad", "The admin's CSS was not found", "Is django.contrib.staticfiles in INSTALLED_APPS?")
    if r.get("db_error"):
        add("bad", "Its database does not answer", r["db_error"])
    else:
        db = r.get("db") or {}
        add("ok" if db.get("kept") else "bad", f"Database: {db.get('kind', '?')}",
            "Kept from one version to the next." if db.get("kept") else "It is inside this version: the next one starts empty.")
        if r.get("move_note"):
            add("warn", "Its data is still in SQLite", "The project has a real database now, but the data could not be moved: "
                + r["move_note"] + " The app works on; the next start tries again.")
        if r.get("pending"):
            add("bad", f"{r['pending']} migration{'s' if r['pending'] != 1 else ''} not applied", r.get("migrate_note") or
                "The code expects tables or columns that are not there yet.", "migrate")
        if r.get("unmade"):
            add("warn", f"Models changed without a migration: {', '.join(r['unmade'])}",
                "Run makemigrations in the project and commit the new files: the box never writes them itself.")
        if r.get("admin") and r.get("admins") == 0:
            add("warn", "Nobody can sign in to the admin", "Make an administrator below.")
    m = r.get("media") or {}
    if m.get("set"):
        add("ok" if m.get("kept") else "bad", "Uploads" + (" are kept and shown" if m.get("kept") and m.get("url") else " are kept" if m.get("kept") else
            " go with this version"), "" if m.get("url") else "MEDIA_URL is empty, so they have no address of their own.")
    if r.get("debug"):
        add("bad" if public else "warn", "DEBUG is on", "Errors show your code and settings to "
            + ("everyone who opens it, and it is public now." if public else "whoever opens it.") + " Styles work without it.", "debug_off")
    if r.get("key_public"):
        add("bad" if public else "warn", "Its SECRET_KEY is the one in the code", "Whoever reads the project can forge sign-ins.", "key")
    if r.get("localhost"):
        add("bad" if "DATABASES" in r["localhost"] else "warn", f"{', '.join(r['localhost'])} point{'s' if len(r['localhost']) == 1 else ''} to “localhost”",
            "Inside a container that is the app itself, and nothing listens there. Add the service to docker-compose.yml "
            "and use its name (redis://redis:6379).")
    if r.get("dev_server"):
        add("warn", "It runs Django's development server", "Add gunicorn to requirements.txt: the box uses it by itself then.")
    return out


# ─────────────────────────────── its buttons ───────────────────────────────

def change(app, **kw):
    """Switches of the kit; the app restarts with them (the caller starts it)."""
    a = WebApp.objects.get(pk=app.pk)
    o = {**opts(a), **kw}
    a.spec["django"] = {k: v for k, v in o.items() if v not in ("", None, False)}
    WebApp.objects.filter(pk=a.pk).update(spec=a.spec)
    app.spec = a.spec


def own_key(app):
    change(app, key=secrets.token_urlsafe(50))


def person(app, username, password, email="", create=True):
    username = (username or "").strip()
    if not username or len(username) > 150 or not re.match(r"^[^\x00-\x1f]+$", username):
        raise DockerError("Give a user name.")
    if not password:
        raise DockerError("Give a password.")
    r = ask(app, "person", {"username": username, "password": password[:500], "email": email.strip()[:254], "create": create})
    cache.delete(_key(app))
    return r
