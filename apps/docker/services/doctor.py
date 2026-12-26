"""An app runs but nobody gets an answer: why, and what the box can do about it itself. The same for every framework,
because it looks at the running program instead of guessing from the project: which ports it opened, whether it answers
at its own address, and where the way from the box to it breaks.

    look(app)        → {"kind", "say", "fix"}      "fix" "": only its owner can change it
    heal(app, found) → what was done, in words

What it found out is kept in app.spec["learned"], so the next version starts right, and shown on the app's page."""
import logging
import re

from django.core.cache import cache
from django.utils import timezone

from ..models import WebApp
from .engine import DockerError, call

log = logging.getLogger("ehs.docker")
ODD = {5432, 3306, 6379, 5672, 9000, 11211, 27017, 9229, 5555}         # a database, a queue, PHP-FPM, a debugger: not a website
LOOP = re.compile(r"(?<![\w.])(127\.0\.0\.1|localhost|\[::1\])(?=$|[:\s\"',])")


def _answers(v):
    return isinstance(v, int) and v < 500


def look(app):
    from .webapps import domain
    try:
        r = call("docker_app_reach", name=app.name, part=app.main, port=app.port, host_port=app.host_port, host=app.host(domain()), timeout=60)
    except DockerError as e:
        return {"kind": "unknown", "say": f"the box could not look into it: {str(e)[:120]}", "fix": ""}
    return {**judge(app, r), "facts": r}


def judge(app, r):
    """The facts of the agent, as one finding."""
    def f(kind, say, fix="", **kw):
        return {"kind": kind, "say": say, "fix": fix, **kw}
    if not r.get("there"):
        return f("gone", "its container is not there")
    if not r.get("running"):
        return f("stopped", "its program stopped")
    direct = {int(p): v for p, v in (r.get("direct") or {}).items()}
    box, listens = r.get("box"), r.get("listens") or []
    if _answers(box):
        return f("ok", "it answers now")
    if not listens:
        return f("quiet", "its program runs but has not opened a port yet")
    mine = direct.get(app.port)
    if mine is None:                                         # nothing reachable on the port the box asks
        good = [p for p, v in direct.items() if _answers(v)] or [p for p, v in direct.items() if isinstance(v, int)]
        good = [p for p in good if p not in ODD] or good
        if good:
            return f("port", f"it answers on port {good[0]}, and the box asked port {app.port}", "port", port=good[0])
        loop = sorted({x["port"] for x in listens if x["reach"] == "loop"}, key=lambda p: (p != app.port, p in ODD, p))
        if loop:
            return f("loop", f"it listens on port {loop[0]} for itself only (127.0.0.1), so nobody outside its container gets in; it must listen on "
                     "0.0.0.0", "loop" if _open_command(app, r) else "", port=loop[0])
        return f("other", f"it opened port {', '.join(str(p) for p in direct)[:60]}, where no website answers")
    if _answers(mine):                                       # it is fine: the way to it is not
        why = f"the way to its network leads to {r.get('route')}" if r.get("route") and r.get("bridge") and r["route"] != r["bridge"] else \
              "the box's port does not lead to it"
        return f("way", f"it answers inside, but {why}", "way")
    if isinstance(mine, int):
        return f("error", f"it answers with an error (HTTP {mine})")
    if mine == "https":
        return f("https", f"it speaks https on port {app.port}; behind the box it has to speak plain http (the box does the https)")
    if mine == "silent":
        return f("silent", "it takes the call but never answers: it is busy, or waits for something else")
    if mine == "no way" or (r.get("route") and r.get("bridge") and r["route"] != r["bridge"]):
        return f("way", f"the box does not reach its network ({r.get('ip')}): something else uses the same addresses", "way")
    return f("other", f"on port {app.port} answers something that is not a website")


def _open_command(app, r):
    """The command with every 127.0.0.1 / localhost that says where to listen as 0.0.0.0, or None."""
    web = (app.spec.get("services") or {}).get(app.main) or {}
    cmd = [str(x) for x in web.get("command") or r.get("command") or []]
    out = []
    for i, x in enumerate(cmd):
        # only what tells a server where to listen: a database address stays as it is
        flag = x.startswith(("--host", "--bind", "-b", "--address", "--listen", "--http", "--hostname")) or (i and cmd[i - 1] in ("--host", "--bind", "-b", "-H",
               "--address", "--listen", "--http", "--hostname", "runserver", "-S")) or (i and i == len(cmd) - 1 and not cmd[i - 1].startswith("-") and x.startswith(("127.0.0.1:", "localhost:")))
        if " " in x:                                         # sh -c "…"
            out.append(re.sub(r"((?:--(?:host|bind|address|listen|http|hostname)|-b|-H|-S|runserver)[ =])(127\.0\.0\.1|localhost)", r"\g<1>0.0.0.0", x))
        else:
            out.append(LOOP.sub("0.0.0.0", x) if flag else x)
    return out if out != cmd and cmd else None


def learn(app, what, said):
    app.refresh_from_db()
    spec = dict(app.spec or {})
    rows = [x for x in spec.get("learned") or [] if x.get("what") != what]
    spec["learned"] = [{"what": what, "said": said[:200], "at": timezone.now().isoformat()}, *rows][:6]
    WebApp.objects.filter(pk=app.pk).update(spec=spec)
    app.spec = spec


def heal(app, found, image=None):
    """Do what the finding asks for, start the app again, and say it in words. Its data is never touched."""
    from .webapps import image_of, spec_for
    fix = found.get("fix")
    if fix == "port":
        old, app.port = app.port, int(found["port"])
        WebApp.objects.filter(pk=app.pk).update(port=app.port)
        said = f"its port is {app.port}, not {old}: the box asks there now"
    elif fix == "loop":
        cmd = _open_command(app, found.get("facts") or {})
        spec = dict(app.spec)
        spec["services"] = {**spec["services"], app.main: {**spec["services"][app.main], "command": cmd}}
        app.spec, app.port = spec, int(found["port"])
        WebApp.objects.filter(pk=app.pk).update(spec=spec, port=app.port)
        said = "it listened for itself only: the box starts it on 0.0.0.0 now"
    elif fix == "way":
        call("docker_app_renet", name=app.name, timeout=1300)
        learn(app, fix, "the way between the box and the app was broken: it got a new network")
        return "the way between the box and the app was broken: it got a new network"
    else:
        return ""
    call("docker_app_up", timeout=1900, name=app.name, spec=spec_for(app, image or image_of(app)))
    learn(app, fix, said)
    return said


def heal_running(app):
    """For the clock: an app that ran and does not answer any more. At most one try an hour. → what was done, or "" """
    found = look(app)
    if not found["fix"] or not cache.add(f"docker:heal:{app.pk}", 1, 3600):
        return ""
    return heal(app, found)
