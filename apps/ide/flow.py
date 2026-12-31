"""The live stream: when the code is whole and nobody has touched it for some seconds, it is committed and sent by itself.

Every change of a file moves the moment (files.snap calls touch). When it comes, go() looks: is Easy still working, is
something broken or half typed, is a password on the way, did somebody else send something? Then it sends, or it holds the
water back and says why. The page may be closed; where no worker counts the seconds, the open page does."""
import logging
import re
import time

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from apps.ai import llm
from apps.core.models import role_of
from apps.forge.githttp import WRITE_ROLES
from apps.forge.services import ci
from apps.forge.services import git as G

from . import files as F
from . import gitty, mind, whole
from .models import Stream

log = logging.getLogger("ehs.ide")
WAITS = (3, 5, 8, 15, 30, 60, 120)
MANY = 400                                         # new files at once: that is no small piece any more


class Hold(Exception):
    def __init__(self, why, marks=(), kind="look"):
        super().__init__(why)
        self.marks, self.kind = list(marks), kind


def of(d):
    return Stream.objects.get_or_create(desk=d)[0]


def _run(pk):
    return f"ide:flow:run:{pk}"


def _asked(pk):
    return f"ide:flow:asked:{pk}"


# ------------------------------------------------------------------ the clock
def touch(d):
    """A file changed: the seconds start again."""
    s = Stream.objects.filter(desk_id=d.pk, on=True).only("pk", "wait").first()
    if s is None:
        return
    Stream.objects.filter(pk=s.pk).update(due=timezone.now() + timezone.timedelta(seconds=s.wait), state="wait", why="", kind="", marks=[], force=False)
    call(s.pk, s.wait)


def call(pk, seconds):
    """Ask the worker to look at that time. One question at a time is enough: it asks again itself when it comes too early."""
    if settings.CELERY_TASK_ALWAYS_EAGER or not cache.add(_asked(pk), 1, int(seconds) + 90):
        return
    from . import tasks
    transaction.on_commit(lambda: tasks.flow.apply_async((str(pk),), countdown=max(1, seconds + .3)))


def tick(pk):
    """The worker's turn."""
    cache.delete(_asked(pk))
    s = Stream.objects.filter(pk=pk, on=True).first()
    if s is None or s.due is None:
        return
    more = (s.due - timezone.now()).total_seconds()
    if more > 0:
        return call(pk, more)
    go(s)


def nudge(s):
    """From the open page: is it time, and did nobody come?"""
    if not s.on or s.due is None or cache.get(_run(s.pk)):
        return
    late = (timezone.now() - s.due).total_seconds()
    if late < 0:
        return
    if settings.CELERY_TASK_ALWAYS_EAGER:
        go(s)
    elif late > 6:                                               # the worker was restarted, or the question got lost
        cache.delete(_asked(s.pk))
        call(s.pk, 0)


# ------------------------------------------------------------------ the work
def _say(s, state, **kw):
    for k, v in {"state": state, "why": "", "kind": "", "marks": [], **kw}.items():
        setattr(s, k, v)
    s.save(update_fields=["state", "why", "kind", "marks", "left", "rows", "updated"])


def _finish(s, due, state, **kw):
    """The end, unless a file changed meanwhile: then that comes next."""
    if Stream.objects.filter(pk=s.pk, due=due).update(due=None, force=False):
        s.due = None
        _say(s, state, **kw)
    else:
        s.due = Stream.objects.values_list("due", flat=True).get(pk=s.pk)
        _say(s, "wait")
    return s.state


def go(s, now=False):
    """Look, then send or hold back. → the state it ended in"""
    if not cache.add(_run(s.pk), 1, 900):
        return "busy"
    try:
        s.refresh_from_db()
        if not (s.on or now):
            return s.state
        due = s.due
        try:
            out = _go(s, now)
        except Hold as e:
            out = ("held", {"why": str(e)[:400], "marks": e.marks, "kind": e.kind})
        except (F.FileError, G.GitError) as e:
            out = ("held", _plain(str(e)))
        except Exception:                                         # noqa: BLE001 — said on the page, written in the log
            log.exception("live stream")
            out = ("held", {"why": "Something went wrong inside the box. It tries again with the next change.", "kind": "look"})
        return _finish(s, due, *(out[:1] if out else ("wait",)), **(out[1] if out else {}))
    finally:
        cache.delete(_run(s.pk))


def _plain(text):
    """What git or the container said, as a reason."""
    t = text.strip()
    if re.search(r"not running|no workspace|no code|sleep", t, re.I):
        return {"why": "The project's container sleeps. The stream goes on when it is awake and something changes.", "kind": "sleep"}
    if re.search(r"CONFLICT|conflict|both modified|changed the same files", t):
        return {"why": "You and somebody else changed the same lines. " + (t if t.startswith("You and") else "Open the files marked U, choose what stays, then it flows again."), "kind": "clash"}
    if re.search(r"protected", t, re.I):
        return {"why": t[:380], "kind": "branch"}
    return {"why": t[:380] or "Git gave no answer.", "kind": "look"}


def _still(s):
    """Nobody has typed since we began?"""
    return Stream.objects.filter(pk=s.pk, due=s.due).exists()


def _go(s, now):
    d, r, began = s.desk, s.desk.ws.repo, time.monotonic()
    who = d.ws.user
    if not who.is_active or role_of(who) not in WRITE_ROLES:
        s.on = False
        Stream.objects.filter(pk=s.pk).update(on=False)
        raise Hold("This person may not write to projects any more.", kind="off")
    t = d.turns.filter(status__in=("run", "wait")).first()
    if t is not None:
        raise Hold("Easy waits for your yes. After that it flows on." if t.status == "wait" else "Easy is still working. When he is done, it goes out in one piece.", kind="easy")
    _say(s, "check")
    F.sync(d)
    if not _still(s):                                             # a command in the terminal had changed files
        return None
    st = gitty.status(d)
    if st["clash"]:
        raise Hold("Two versions of the same lines wait for you in the files marked U.", kind="clash")
    if st["protected"]:
        raise Hold(f"“{st['branch']}” is protected: nothing is sent there without a merge request. Make a branch, and the stream goes there.", kind="branch")
    take, s.left = whole.pick(d, st)
    if not take and not st["ahead"]:
        return "idle", {}
    paths = [f["path"] for f in take]
    if len(take) > MANY and not s.force:
        raise Hold(f"{len(take)} files at once: look whether all of them belong in the project. A .gitignore keeps the others out.", kind="many")
    here = [f["path"] for f in take if f["s"] != "D"]
    marks = whole.secrets(d, here)
    if marks:
        raise Hold("There is a password or a key in the code. It stays here: put it into the environment (.env) and read it from there.", marks, "secret")
    if not s.force:
        marks = whole.broken(d, here)
        if marks:
            raise Hold("The code is not complete yet.", marks, "broken")
        if s.gate and F.boxed(d) and take:
            _say(s, "test")
            x = F.run(d, s.gate, 600, 30_000)
            if x["rc"] != 0:
                from .build import plain
                out = mind.clean(plain(x["out"]), mind.hidden(d)).strip()
                raise Hold(f"{s.gate}: it did not pass.", [{"path": "", "line": 0, "msg": out[-900:]}], "test")
            F.sync(d)
            if not _still(s):
                return None
    text = words(d, s, take) if take else ""
    if not _still(s):
        return None
    _say(s, "send")
    if not F.boxed(d) and st["behind"]:
        gitty.fetch(d)
    sha = gitty.commit(d, text, [x for f in take for x in (f["path"], f["from"]) if x], who.get_full_name() or who.get_username(), who.email) if take else ""
    if F.boxed(d):
        _push(d)
        sha = sha or gitty.history(d, 1)[0]["sha"]
        text = text or gitty.history(d, 1)[0]["text"]
    row = {"sha": sha, "text": text.split("\n")[0][:120], "files": paths[:12], "n": len(paths), "at": timezone.now().isoformat(), "s": round(time.monotonic() - began, 1), "branch": st["branch"]}
    s.rows = [row, *(s.rows or [])][:40]
    s.count += 1
    s.save(update_fields=["count"])
    from . import craft
    craft.point(d, 1)
    return "sent", {}


def _push(d):
    """Send; when somebody was faster, bring theirs first and send again."""
    for again in (False, True):
        try:
            return gitty.send(d)
        except gitty.GitProblem as e:
            if again or not re.search(r"fetch first|non-fast-forward|rejected|behind", str(e)):
                raise
            try:
                gitty.fetch(d)
            except gitty.GitProblem:
                if gitty.status(d)["clash"]:
                    raise Hold("You and somebody else changed the same lines. Open the files marked U, choose what stays, then it flows again.", kind="clash") from None
                raise


# ------------------------------------------------------------------ what it was
NAMES = re.compile(r"^\+\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:def|class|function|func|fn)\s+(\w+)", re.M)


def words(d, s, take):
    """The message of the commit: what you asked Easy for, or Easy's words, or the plain facts."""
    hide, paths = mind.hidden(d), [f["path"] for f in take]
    since = s.rows[0]["at"] if s.rows else None
    qs = d.turns.filter(status="done", mode="build", undone=False)
    t = (qs.filter(updated__gt=since) if since else qs).first()
    if t is not None and len(set(t.snaps.values_list("path", flat=True)) & set(paths)) * 2 >= len(paths):
        first = re.sub(r"\s+", " ", mind.clean(t.prompt, hide)).strip()
        first = re.split(r"(?<=[.!?])\s", first)[0].rstrip(".")
        if len(first) >= 6:
            return first[:1].upper() + (first[1:70] if len(first) <= 70 else first[1:70].rsplit(" ", 1)[0] + " …")
    if s.words:
        cfg, _where, _why = mind.engine()
        if cfg is not None:
            try:
                x = mind.chat({**cfg, "max_tokens": 400}, mind.COMMIT, [{"role": "user", "content": mind.clean(gitty.diff(d, paths, 16_000), hide)}], timeout=60)["text"].strip().strip("`").strip()
                if x:
                    return x[:600]
            except llm.LLMError:
                pass
    names = list(dict.fromkeys(NAMES.findall(gitty.diff(d, paths, 40_000)))) if len(paths) <= 6 else []
    kinds = {f["s"] for f in take}
    verb = "Add" if kinds <= {"?", "A"} else "Delete" if kinds == {"D"} else "Move" if kinds == {"R"} else "Update"
    base = [p.rsplit("/", 1)[-1] for p in paths]
    what = ", ".join(base[:2]) + (f" and {len(base) - 2} more file{'s' if len(base) > 3 else ''}" if len(base) > 2 else "")
    return f"{verb} {what}" + (f": {', '.join(names[:3])}" if names else "")


# ------------------------------------------------------------------ and back again
def back(d, s, who, email=""):
    """Take back the last thing it sent, with a new commit: nothing is rewritten, and others can still fetch."""
    row = (s.rows or [None])[0]
    if not row or row.get("back"):
        raise F.FileError("There is nothing to take back.")
    if not cache.add(_run(s.pk), 1, 300):
        raise F.FileError("It is sending just now. Try again in a moment.")
    try:
        st, r = gitty.status(d), d.ws.repo
        mine = {f["path"] for f in st["files"]}
        if F.boxed(d):
            if gitty._git(d, "rev-parse HEAD").strip()[:len(row["sha"])] != row["sha"]:
                raise F.FileError("There are newer commits. Take this one back in Commits.")
            if mine:
                raise F.FileError("You have changes that are not sent yet. Send them first, or take them back.")
            gitty._git(d, "revert --no-edit HEAD")
            _push(d)
            F.sync(d)
        else:
            if d.base[:len(row["sha"])] != row["sha"] or (G.resolve(r, d.branch or r.default_branch) or "") != d.base:
                raise F.FileError("There are newer commits. Take this one back in Commits.")
            up = G.git(r, "rev-parse", "--verify", "--quiet", d.base + "^1", check=False).stdout.strip()
            a, b = gitty.leaks.files_at(r, up) if up else {}, gitty.leaks.files_at(r, d.base)
            names = {p for p in set(a) | set(b) if a.get(p) != b.get(p)}
            if names & mine:
                raise F.FileError("You changed these files again since then. Send that first, or take it back.")
            old = {p: G.blob(r, up, p, 20_000_000)[0] if p in a else None for p in names}
            with F.alone(d):
                before = G.refs(r)
                new = G.commit_files(r, d.branch or r.default_branch, old, f"Take back: {row['text']}", who, email)
                if new:
                    d.base = new
                    d.save(update_fields=["base", "updated"])
                    ci.after_push(r, before, G.refs(r), who)
            for p, data in old.items():
                F.remove(d, p) if data is None else F.write(d, p, data)
        s.rows = [{**row, "back": True}, *s.rows[1:]]
        s.due = None
        Stream.objects.filter(pk=s.pk).update(due=None)
        _say(s, "idle")
    finally:
        cache.delete(_run(s.pk))


# ------------------------------------------------------------------ for the page
def show(d, s=None):
    s = s or Stream.objects.filter(desk=d).first() or Stream(desk=d)
    r = d.ws.repo
    left = max(0, round((s.due - timezone.now()).total_seconds(), 1)) if s.due else None
    busy = bool(s.pk and cache.get(_run(s.pk)))
    return {"on": s.on, "wait": s.wait, "waits": WAITS, "state": s.state if s.on or busy else "off", "left": left, "why": s.why, "kind": s.kind, "marks": s.marks, "out": s.left, "words": s.words, "gate": s.gate,
            "rows": s.rows[:12], "count": s.count, "github": ("auto" if r.link_push_auto else "hand") if r.mirror_mode == "link" else ""}


def apps(d, branch):
    """The web apps that go live with every push of this branch."""
    try:
        from apps.core.modules import is_enabled
        if not is_enabled("docker"):
            return []
        from . import live
        return [str(a) for a in live.of(d.ws.repo) if a.auto_deploy and a.branch == branch]
    except Exception:                                             # noqa: BLE001 — a note, no more
        return []
