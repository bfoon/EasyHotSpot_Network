"""Terminal rules — `every 10m LINE` in the terminal: the box asks the question by itself and does what it says.

    every 10m session list where data > 5GB | kick
    every 1h if session list | count > 40 then alert "Busy: over 40 online"
    every day at 21:00 router Shop users where state = off count

The box looks at them every minute (apps.core.tasks.terminal_rules). A rule only reads lists, and it may only log
people out, switch vouchers and router users off and on, block an address, say and alert (ehs_query.rule_may), on
at most 50 rows a run. It never asks anything, and what it does is in the audit log under its name. They live in
DATA_DIR/term/rules.json.
"""
from __future__ import annotations

import contextvars
import io
import json
import os
import re
import tempfile
from datetime import datetime, timedelta

MIN_EVERY = 60
MAX_EVERY = 7 * 86400
LOG_KEEP = 30


def _path():
    from django.conf import settings
    d = settings.DATA_DIR / "term"
    d.mkdir(parents=True, exist_ok=True)
    return d / "rules.json"


def load():
    try:
        return json.loads(_path().read_text())
    except (OSError, ValueError):
        return []


def save(rules):
    p = _path()
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".rules-")
    with os.fdopen(fd, "w") as fh:
        json.dump(rules, fh, indent=1)
    os.replace(tmp, p)


def _secs_text(secs):
    if secs % 86400 == 0:
        n = secs // 86400
        return "day" if n == 1 else f"{n} days"
    if secs % 3600 == 0:
        n = secs // 3600
        return "hour" if n == 1 else f"{n} hours"
    n = secs // 60
    return "minute" if n == 1 else f"{n} minutes"


def parse_every(text):
    """'10m LINE' · '5 minutes LINE' · 'hour LINE' · 'day at 21:00 LINE' · 'at 07:30 LINE' → a rule (not saved)."""
    from .ehs_query import QueryError, _dur
    t = (text or "").strip()
    m = re.match(r"^(?:day\s+)?at\s+(\d{1,2})[:h.](\d{2})\s+(.+)$", t, re.I)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        if hh > 23 or mm > 59:
            raise QueryError("at HH:MM — e.g. `every day at 21:00 …`.")
        return {"every": None, "at": f"{hh:02d}:{mm:02d}", "every_text": f"day at {hh:02d}:{mm:02d}",
                "line": m.group(3).strip()}
    m = re.match(r"^(minute|hour|day|week)\s+(.+)$", t, re.I)
    if m:
        secs = {"minute": 60, "hour": 3600, "day": 86400, "week": 604800}[m.group(1).lower()]
        return {"every": secs, "at": None, "every_text": _secs_text(secs), "line": m.group(2).strip()}
    m = re.match(r"^(\d+(?:\.\d+)?\s*(?:weeks?|days?|hours?|hrs?|minutes?|mins?|seconds?|secs?|[wdhms]))\s+(.+)$", t, re.I)
    if not m:
        raise QueryError("every TIME LINE — e.g. `every 10m session list where data > 5GB | kick`, "
                         "`every day at 21:00 …`.")
    secs = int(_dur(m.group(1).replace(" ", "")) or 0)
    if secs < MIN_EVERY:
        raise QueryError("A rule runs at most once a minute: every 1m or more.")
    if secs > MAX_EVERY:
        raise QueryError("At most once a week — or `every day at HH:MM`.")
    return {"every": secs, "at": None, "every_text": _secs_text(secs), "line": m.group(2).strip()}


def add(rule, user=""):
    rules = load()
    n = 1 + max([int(r["id"][1:]) for r in rules if re.fullmatch(r"r\d+", r.get("id", ""))] or [0])
    r = {"id": f"r{n}", "on": True, "by": user or "", "made": datetime.now().isoformat(timespec="seconds"),
         "runs": 0, "log": [], **rule}
    rules.append(r)
    save(rules)
    _audit(user, "terminal rule made", rule=r["id"], line=r["line"], every=r["every_text"])
    return r


def get(rid):
    rid = (rid or "").strip().lower()
    for r in load():
        if r["id"] == rid:
            return r
    from .ehs_query import QueryError
    raise QueryError(f"No rule {rid!r} (`rules` lists them).")


def _update(rid, fn):
    rules = load()
    for r in rules:
        if r["id"] == rid:
            fn(r)
            save(rules)
            return r
    from .ehs_query import QueryError
    raise QueryError(f"No rule {rid!r} (`rules` lists them).")


def set_on(rid, on):
    return _update(get(rid)["id"], lambda r: r.update(on=bool(on)))


def delete(rid):
    rid = get(rid)["id"]
    save([r for r in load() if r["id"] != rid])
    _audit("", "terminal rule deleted", rule=rid)


def due(r, now=None):
    now = now or datetime.now()
    if not r.get("on"):
        return False
    last = r.get("last_at")
    last = datetime.fromisoformat(last) if last else None
    if r.get("at"):
        hh, mm = (int(x) for x in r["at"].split(":"))
        today = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if now < today:
            return False
        return last is None or last < today
    if last is None:
        return True
    return now - last >= timedelta(seconds=int(r.get("every") or 600) - 5)


def _known():
    from apps.core.ehs_shell import tree
    from apps.core.management.commands.ehs import Command
    return set(tree(Command()))


_running = contextvars.ContextVar("ehs_rule_running", default=None)


def running():
    """The rule whose line is running now (nobody is at the terminal), else None."""
    return _running.get()


def _default_runner(args):
    from django.core.management import call_command
    call_command("ehs", *args)


def run_one(r, runner=None, known=None, out=None):
    """Run a rule now; what it said goes in its log."""
    from .ehs_query import QueryError, Session, strip_ansi
    buf = io.StringIO()
    sess = Session(runner or _default_runner, known or _known(), user=r.get("by") or "", interactive=False,
                   rule=r, out=buf)
    ok, err, res = True, "", None
    import contextlib
    token = _running.set(r.get("id") or "rule")
    try:
        with contextlib.redirect_stdout(buf):
            res = sess.run(r["line"])
    except QueryError as e:
        ok, err = False, str(e)
    except Exception as e:                       # noqa: BLE001 — a rule must not take the scheduler down
        ok, err = False, f"{type(e).__name__}: {e}"
    finally:
        _running.reset(token)
    text = strip_ansi(buf.getvalue()).strip()
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    from .ehs_query import said as _said
    said = err or _said(res) or (lines[-1] if lines else "nothing to say")
    now = datetime.now().isoformat(timespec="seconds")
    entry = {"at": now, "ok": ok, "said": said[:200], "out": text[-1500:]}

    def note(x):
        x["last_at"] = now
        x["last"] = entry
        x["runs"] = int(x.get("runs") or 0) + 1
        x["log"] = (x.get("log") or [])[-(LOG_KEEP - 1):] + [entry]
    try:
        _update(r["id"], note)
    except QueryError:
        pass                                     # deleted while it ran
    if not ok or " done" in said or "failed" in said or "Alert sent" in text:     # it did something: on record
        _audit(r.get("by") or "", "terminal rule ran", rule=r["id"], ok=ok, said=said[:200])
    if out is not None and text:
        print(text, file=out)
    return entry


def tick(now=None):
    """Every minute: the rules that are due."""
    from django.core.cache import cache
    if not cache.add("ehs:rules:tick", 1, 55):
        return {"skipped": "already running"}
    try:
        ran = []
        for r in load():
            if due(r, now):
                ran.append((r["id"], run_one(r)["ok"]))
        return {"ran": ran}
    finally:
        cache.delete("ehs:rules:tick")


def _audit(user, what, **detail):
    try:
        from apps.core.models import audit
        from django.contrib.auth import get_user_model
        u = get_user_model().objects.filter(username=user).first() if user else None
        audit(u, "terminal", None, command=what, where="terminal rule", **detail)
    except Exception:                            # noqa: BLE001
        pass
