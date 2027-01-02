"""The meeting itself: who is in it, what is said, what stands in the minutes. Every change goes through change(): it holds the row, counts
rev up, and the screens of everybody else ask with their last rev for what is new."""
import datetime
import difflib
import re
import secrets
from contextlib import contextmanager

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404
from django.utils import timezone

from apps.files.access import can_use, display_name
from apps.files.services.ops import OpError

from . import plain
from .models import Line, Meeting, Person, Promise

KINDS = {  # key: name, what it starts with
    "team": ("Team meeting", ["What we finished", "What is next", "What stands in the way"]),
    "board": ("Board meeting", ["Welcome and quorum", "Minutes of the last meeting", "Matters arising", "Finance", "Any other business"]),
    "project": ("Project meeting", ["Where we stand", "Risks", "Money and time", "Next steps"]),
    "coord": ("Coordination meeting", ["Updates from each side", "Gaps and overlaps", "What we do together"]),
    "client": ("With a customer", ["What they need", "What we offer", "Price and time", "Next steps"]),
    "site": ("On site", ["What we found", "What is missing", "Safety", "Next visit"]),
    "two": ("The two of us", ["How are you", "What went well", "What should change"]),
    "other": ("Another meeting", []),
}
STYLES = {"full": "Formal minutes", "short": "Short notes", "todo": "Only decisions and promises"}
LISTS = ("decisions", "questions")
BIG = 6000                                                            # lines in one meeting


def key():
    return secrets.token_hex(4)


def words(v, most):
    return " ".join(str(v or "").split())[:most]


def text(v, most=2000):
    return "\n".join(" ".join(x.split()) for x in str(v or "").strip().split("\n"))[:most].strip()


def num(v, lo, hi, other=0):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return other
    return max(lo, min(hi, v)) if v == v else other


def when(v):
    if not v:
        return None
    try:
        t = datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        raise OpError("That is not a date.") from None
    return t if timezone.is_aware(t) else timezone.make_aware(t)


# ─────────────────────────────── who may ───────────────────────────────
def mine(user):
    return Meeting.objects.filter(pk__in=Meeting.objects.filter(Q(owner=user) | Q(people__user=user)).values("pk"))


def level(user, m):
    """own, edit, view or ''. An administrator of the box is not a guest in every meeting."""
    if m.owner_id == user.pk:
        return "own"
    p = m.people.filter(user=user).first()
    return "" if p is None else "view" if p.role == "guest" else "edit"


def get(user, mid, need="view"):
    m = Meeting.objects.filter(pk=mid).first()
    lv = level(user, m) if m else ""
    if not lv:
        raise Http404("That meeting is gone (or you are not in it).")
    if need != "view" and lv == "view" or need == "own" and lv != "own":
        raise PermissionError("You only read along in this meeting." if need != "own" else "Only who made the meeting can do that.")
    return m, lv


@contextmanager
def change(mid, light=False):
    """Hold the meeting, change it, count up. m.d is its data. light: only a line came."""
    with transaction.atomic():
        m = Meeting.objects.select_for_update().filter(pk=mid).first()
        if m is None:
            raise Http404("That meeting is gone.")
        m.rev += 1
        if not light:
            m.mrev = m.rev
        m.d = m.data
        was = repr(m.d)
        yield m
        if repr(m.d) != was:
            m.data = m.d
        m.save()


def clock(m, t=None):
    """Seconds since it began"""
    return max(0.0, ((t or timezone.now()) - m.began).total_seconds()) if m.began else 0.0


# ─────────────────────────────── a meeting begins ───────────────────────────────
def agenda(v):
    """[{t, min}], or plain text: one line each, "Budget 15" or "Budget (15 min)" says how long"""
    out = []
    for x in (v if isinstance(v, list) else str(v or "").split("\n"))[:40]:
        if isinstance(x, dict):
            t, n = words(x.get("t"), 160), int(num(x.get("min"), 0, 600))
            out.append({"id": x["id"] if re.fullmatch(r"[0-9a-f]{8}", str(x.get("id"))) else key(), "t": t, "min": n})
            continue
        x = re.sub(r"^\s*(?:[-•*–]|\d{1,2}[.)])\s*", "", str(x)).strip()
        m = re.search(r"[\s(:,-]+(\d{1,3})\s*(?:min(?:ute)?s?|')?\)?\.?$", x)
        out.append({"id": key(), "t": words(x[:m.start()] if m and 1 <= int(m[1]) <= 240 else x, 160), "min": int(m[1]) if m and 1 <= int(m[1]) <= 240 else 0})
    return [x for x in out if x["t"]]


def new(user, p):
    from django.contrib.auth import get_user_model
    old = None
    if p.get("before"):
        old, _ = get(user, p["before"])
    k = p.get("kind") if p.get("kind") in KINDS else old.kind if old else "team"
    title = words(p.get("title"), 160) or (old.title if old else KINDS[k][0])
    with transaction.atomic():
        m = Meeting(owner=user, title=title, kind=k, starts=when(p.get("starts")), length=int(num(p.get("length"), 5, 1440, 60)), lang=words(p.get("lang"), 8), write=words(p.get("write"), 30), before=old,
                    style=p.get("style") if p.get("style") in STYLES else old.style if old else "full", keep=p.get("keep") if p.get("keep") in dict(Meeting.KEEP) else old.keep if old else "stay")
        m.data = {"agenda": agenda(p.get("agenda")), "place": words(p.get("place"), 120), "about": text(p.get("about"), 1500)}
        m.save()
        Person.objects.create(meeting=m, user=user, name=display_name(user)[:80], role="notes")
        ids = {int(x) for x in (p.get("users") or [])[:200] if str(x).isdigit()} - {user.pk}
        for u in get_user_model().objects.filter(pk__in=ids, is_active=True):
            if can_use(u):
                Person.objects.create(meeting=m, user=u, name=display_name(u)[:80])
        for n in (p.get("names") or [])[:100]:
            if words(n, 80):
                Person.objects.create(meeting=m, name=words(n, 80))
        if old and not p.get("users") and not p.get("names"):
            for x in old.people.exclude(user=user):
                Person.objects.create(meeting=m, user=x.user, name=x.name, role=x.role)
    if p.get("now"):
        start(m.pk)
    return Meeting.objects.get(pk=m.pk)


def start(mid):
    with change(mid) as m:
        if m.state == "done":
            raise OpError("This meeting is over. Open it again first.")
        now = timezone.now()
        if not m.began:
            m.began = now
            a = m.d.get("agenda") or []
            if a:
                _topic(m, a[0]["id"])
        m.state, m.hush = "live", False


def _topic(m, aid):
    """The agenda goes on. How long each point took is counted here."""
    now, was = clock(m), m.d.get("now")
    for a in m.d.get("agenda") or []:
        if a["id"] == was:
            a["spent"] = round(a.get("spent", 0) + now - m.d.get("since", now))
            if aid != was:
                a["done"] = True
        if a["id"] == aid:
            a.pop("done", None)
    m.d["now"], m.d["since"] = aid, now
    m.d.setdefault("track", []).append([int(now * 1000) / 1000, aid])


def point(track, at):
    """What was on the agenda at that second"""
    return next((a for s, a in reversed(track) if s <= at), track[0][1] if track else "")


def finish(mid):
    with change(mid) as m:
        if m.state == "done":
            return
        if m.began:
            _topic(m, "")
        m.state, m.ended, m.hush = "done", timezone.now(), False
        m.began = m.began or m.ended
        m.d["pen"] = "last"                                             # the pen writes the last page
        here = {m.owner_id, *m.lines.exclude(by=None).values_list("by", flat=True).distinct()} if m.nos else set()
        m.people.filter(there="").filter(Q(user__in=here) | Q(pk__in=m.lines.exclude(person=None).values("person"))).update(there="yes")
    from .tasks import close
    transaction.on_commit(lambda: close.delay(str(mid)))


# ─────────────────────────────── lines ───────────────────────────────
def _add(m, said, kind, **k):
    if m.nos >= BIG:
        raise OpError("This meeting is very long. Finish it and begin the next one.")
    m.nos += 1
    x = Line(meeting=m, no=m.nos, rev=m.rev, kind=kind, **k)
    x.text = said
    x.save()
    return x


def say(user, mid, p):
    """Typed, or a button: {text, mark, at, dev, n}"""
    t, mark = text(p.get("text"), 4000), p.get("mark") if p.get("mark") in plain.MARKS else ""
    if not t and not mark:
        raise OpError("Write something first.")
    dev, n = words(p.get("dev"), 24), int(num(p.get("n"), 0, 2e9))
    try:
        with change(mid, light=True) as m:
            if m.state == "plan":
                raise OpError("The meeting has not begun yet.")
            me = m.people.filter(user=user).first()
            heard = bool(p.get("heard"))                               # the browser itself wrote down what was said
            if heard and (m.hush or m.state != "live"):
                return
            x = _add(m, t, "heard" if heard else "typed" if t else "mark", mark=mark, at=num(p.get("at"), 0, 1e6, clock(m)), dur=num(p.get("dur"), 0, 600), by=user, person=None if heard and not p.get("mine") else me, dev=dev if n else "", n=n)
            if heard:
                _told(m, x, t)
    except IntegrityError:
        return                                                         # it came already
    _count(mid, 99 if mark else len(t.split()))


def heard(mid, said, dev="", n=0, at=0.0, dur=0.0, loud=0, voice=0, uid=None, mine_=False):
    """The ears (server.py) understood something. Two phones on one table hear the same words: the louder one counts."""
    said = text(said, 4000)
    if not said:
        return None
    try:
        with change(mid, light=True) as m:
            if m.state not in ("live", "done") or m.state == "done" and m.d.get("pen") != "last":
                return None
            if m.hush:
                c = plain.command(said, hushed=True)
                if not c:
                    return None
                m.hush, m.mrev = False, m.rev
                said = c[1]
                if not said:
                    return None
            who = m.people.filter(user=uid).first() if mine_ and uid else None
            for x in m.lines.filter(kind="heard", gone=False, at__gt=at - 25, at__lt=at + dur + 3):
                near = -1 if x.dev == dev else 2.5                       # one phone never says the same time twice, unless another one's words stand there now
                if x.at + x.dur < at - near or x.at > at + dur + near:
                    continue
                left, hers = _twice(said, x.text), _twice(x.text, said)
                if left == said and hers == x.text:
                    continue                                            # something else, said at the same time
                if (loud > x.loud * 1.15 or who and not x.person_id) and not x.fixed and len(hers.split()) < 3:       # all of it is in here, and this phone heard it better
                    x.text, x.person, x.voice, x.loud, x.rev = said, who or x.person, 0 if who else voice or x.voice, loud, m.rev
                    x.at, x.dur = min(x.at, at), max(x.dur, dur)
                    x.save()
                    return x
                if who and not x.person_id and len(hers.split()) < 3:
                    x.person, x.voice, x.rev = who, 0, m.rev
                    x.save()
                said = left
                if len(said.split()) < 3:
                    return x
            x = _add(m, said, "heard", at=at, dur=dur, loud=loud, voice=0 if who else voice, person=who, by_id=uid, dev=dev if n else "", n=n)
            _told(m, x, said)
    except IntegrityError:
        return None
    _count(mid, len(said.split()))
    return x


def _flat(t):
    return re.sub(r"[^\w ]", "", t.lower())


def _twice(new, old):
    """What is left of new without the part that stands in old already. Two phones cut the same talk at different places."""
    w, a, b = new.split(), _flat(new).split(), _flat(old).split()
    if len(a) != len(w):                                               # a lonely dash: count it as no word
        w = [x for x in w if _flat(x)]
        a = [_flat(x) for x in w]
    hit = [x for x in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks() if x.size >= 2 or x.size and len(a) < 4]
    n = sum(x.size for x in hit)
    if not hit or n < min(5, max(1, len(a) * .62)):
        return new
    lo, hi = hit[0].a, hit[-1].a + hit[-1].size
    if n < .62 * (hi - lo):
        return new
    lo, hi = 0 if lo <= 2 else lo, len(w) if hi >= len(w) - 2 else hi
    return " ".join(w[:lo] + w[hi:])


def _told(m, x, said):
    """Was it said to the box itself?"""
    c = plain.command(said)
    if not c:
        return
    if c[0] == "off":
        m.hush, m.mrev, x.text = True, m.rev, c[1]
        x.gone = not c[1]
    else:
        x.mark, x.text = c
    x.save()


def _count(mid, n):
    k = f"meet:words:{mid}"
    cache.add(k, 0, 86400)
    try:
        cache.incr(k, n)
    except ValueError:
        pass
    nudge(mid)


def nudge(mid):
    """Is there enough new for the pen? Short pieces while people talk, and soon after they stop."""
    n = cache.get(f"meet:words:{mid}") or 0
    if not n:
        return
    from .write import engine
    from .tasks import write
    _cfg, where = engine()
    wait = (datetime.timedelta(seconds=s) for s in ((45, 120) if where == "box" else (14, 40)))
    often, calm = wait
    last = cache.get(f"meet:wrote:{mid}")
    gone = timezone.now() - last if last else calm
    if gone >= (often if n >= (150 if where == "box" else 55) else calm) and cache.add(f"meet:asked:{mid}", 1, 20):
        transaction.on_commit(lambda: write.delay(str(mid)))


def forget(m, seconds):
    """The last minutes never happened: their words go, and what was written from them goes too."""
    t = clock(m) - seconds
    m.d["cut"] = m.d.get("cut", 0) + 1                                 # drafts that read these words are no good any more
    gone = [x.no for x in m.lines.filter(at__gte=t, gone=False)]
    m.lines.filter(no__in=gone).update(text_enc="", gone=True, mark="", rev=m.rev)
    drop(m, set(gone))
    return len(gone)


def drop(m, nos):
    """Take out of the minutes what rests only on these lines, and what the box learned from them."""
    for x in m.lessons.all():
        if nos & set(x.src):
            x.delete()
    def left(x):
        if not x.get("src") or not nos & set(x["src"]):
            return True
        x["src"] = [n for n in x["src"] if n not in nos]
        return bool(x["src"]) or bool(x.get("hand"))
    for t in m.d.get("topics") or []:
        t["points"] = [x for x in t["points"] if left(x)]
    m.d["topics"] = [t for t in m.d.get("topics") or [] if t["points"]]
    for k in LISTS:
        m.d[k] = [x for x in m.d.get(k) or [] if left(x)]
    for x in m.promises.all():
        if x.src and nos & set(x.src):
            x.src = [n for n in x.src if n not in nos]
            x.delete() if not x.src and not x.hand else x.save()


# ─────────────────────────────── what the screens get ───────────────────────────────
def names(m):
    """→ name of who said a line"""
    people = {str(p.pk): p.name for p in m.people.all()}
    v = {int(k): people.get(x, "") for k, x in (m.data.get("voices") or {}).items()}
    return lambda x: people.get(str(x.person_id), "") or v.get(x.voice, "") or (f"Voice {x.voice}" if x.voice else "")


def line_json(x):
    return {"no": x.no, "at": round(x.at, 1), "dur": round(x.dur, 1), "k": x.kind, "mark": x.mark, "v": x.voice, "p": str(x.person_id or ""), "text": x.text, "gone": x.gone, "fixed": x.fixed}


def promise_json(x):
    done = x.done or (x.task.done_at if x.task_id and x.task else None)
    return {"id": str(x.pk), "text": x.text, "who": x.who, "u": x.user_id, "due": str(x.due or ""), "done": done.isoformat() if done else "", "src": x.src, "hand": x.hand, "task": f"/files/planner/{x.task.plan_id}/" if x.task_id and x.task else "", "m": str(x.meeting_id)}


def chain(m):
    """The meetings before this one in the same row"""
    out, seen = [], {m.pk}
    while m.before_id and m.before_id not in seen and len(out) < 30:
        m = Meeting.objects.filter(pk=m.before_id).first()
        if m is None:
            break
        out.append(m)
        seen.add(m.pk)
    return out


def old_promises(m):
    """What was promised in the meetings before and was still open when this one began"""
    ids = [x.pk for x in chain(m)]
    if not ids:
        return []
    q = Promise.objects.filter(meeting__in=ids).select_related("task")
    t = m.began or timezone.now()
    return [x for x in q if (x.done or (x.task.done_at if x.task_id and x.task else None) or timezone.now()) >= t]



def row(m, user, people=None):
    """One line in the list"""
    d = m.data
    return {"id": str(m.pk), "title": m.title, "kind": m.kind, "state": m.state, "starts": m.starts.isoformat() if m.starts else "", "began": m.began.isoformat() if m.began else "", "ended": m.ended.isoformat() if m.ended else "", "length": m.length,
            "sum": (d.get("summary") or d.get("about") or "")[:260], "n": [len(d.get("decisions") or []), len(m.promises.all())], "people": [p.name for p in m.people.all()][:12], "mine": m.owner_id == user.pk,
            "sign": any(p.user_id == user.pk and not p.confirmed and p.role != "guest" for p in m.people.all()) and m.state == "done" and m.owner_id != user.pk, "place": d.get("place", "")}


def head(m, user, lv=None):
    from . import crew
    d = m.data
    people = list(m.people.all())
    return {"id": str(m.pk), "title": m.title, "kind": m.kind, "state": m.state, "lv": lv or level(user, m), "starts": m.starts.isoformat() if m.starts else "", "length": m.length, "began": m.began.isoformat() if m.began else "", "ended": m.ended.isoformat() if m.ended else "",
            "lang": m.lang, "write": m.write, "style": m.style, "keep": m.keep, "hush": m.hush, "code": m.code, "place": d.get("place", ""), "about": d.get("about", ""), "agenda": d.get("agenda") or [], "now": d.get("now", ""), "since": d.get("since", 0), "track": d.get("track") or [],
            "summary": d.get("summary", ""), "topics": d.get("topics") or [], "decisions": d.get("decisions") or [], "questions": d.get("questions") or [], "next": d.get("next", ""), "voices": d.get("voices") or {}, "guess": d.get("guess") or {}, "pen": d.get("pen", ""), "note": d.get("note", ""), "by": d.get("by", ""), "wrote": crew.wrote(m) if d.get("by") == "ai" else [],
            "people": [{"id": str(p.pk), "u": p.user_id, "name": p.name, "role": p.role, "there": p.there, "ok": p.confirmed.isoformat() if p.confirmed else "", "want": p.text, "own": p.user_id == m.owner_id} for p in people], "promises": [promise_json(x) for x in m.promises.select_related("task")],
            "old": [promise_json(x) for x in old_promises(m)], "before": {"id": str(m.before_id), "title": m.before.title} if m.before_id and level(user, m.before) else None, "file": {"id": str(m.file_id), "name": m.file.name} if m.file_id and not m.file.trashed_at else None, "plan": str(m.plan_id or ""), "upto": m.upto, "wiped": bool(d.get("wiped")), "undo": (d.get("undo") or {}).get("what", "")}


def live(m, user, lv, rev):
    """What changed since rev"""
    from . import crew
    out = {"rev": m.rev, "now": timezone.now().isoformat(), "crew": crew.here(m)}
    if rev >= m.rev:
        out["same"] = True
        return out
    if m.mrev > rev:
        out["m"] = head(m, user, lv)
    out["lines"] = [line_json(x) for x in m.lines.filter(rev__gt=rev)[:BIG]]
    return out


def promised(user):
    """Everything this person promised, in all meetings"""
    q = Promise.objects.filter(user=user, done=None).filter(Q(task=None) | Q(task__done_at=None)).select_related("task", "meeting").order_by("due", "created")
    return [{**promise_json(x), "title": x.meeting.title} for x in q[:60]]


# ─────────────────────────────── what somebody does ───────────────────────────────
def who(m, name):
    """A name as it was said → (name, user): "Awa" is Awa Ceesay when only one Awa is here"""
    name = words(name, 80)
    if not name:
        return "", None
    low = name.lower()
    hit = [p for p in m.people.all() if p.name.lower() == low] or [p for p in m.people.all() if low in (w.lower() for w in p.name.split()) or p.name.lower().split()[0] == low.split()[0]]
    return (hit[0].name, hit[0].user_id) if len(hit) == 1 else (name, None)


def _date(v):
    try:
        return datetime.date.fromisoformat(str(v)) if v else None
    except ValueError:
        raise OpError("That is not a date.") from None


def _find(m, iid):
    for t in m.d.get("topics") or []:
        for x in t["points"]:
            if x["id"] == iid:
                return t["points"], x
    for k in LISTS:
        for x in m.d.get(k) or []:
            if x["id"] == iid:
                return m.d[k], x
    raise OpError("That line is gone already.")


def do(user, mid, p):
    """Everything that is not a word of the meeting: {do: …}"""
    act = str(p.get("do") or "")
    own = act in ("delete", "keep")
    m, lv = get(user, mid, "own" if own else "view" if act in ("confirm", "want", "leave") else "edit")
    if act == "start":
        start(mid)
        return
    if act == "finish":
        finish(mid)
        return
    if act == "delete":
        m.delete()
        return
    if act in ("done", "due", "who", "redo", "unpromise"):
        return _promise(user, m, act, p)
    with change(mid) as m:
        d = m.d
        if act == "undo":
            from .draft import undo
            return undo(m)
        if act not in ("topic", "voice", "noguess", "people", "person", "confirm", "want", "leave", "pause", "hush"):
            d.pop("undo", None)                                          # changed by hand since: and what was deleted must not come back
        if act == "pause":
            if m.state == "live":
                m.state = "pause"
        elif act == "open":                                            # it goes on after all
            if m.state == "done":
                m.state, m.ended = "pause", None
                d.pop("pen", None)
                m.people.update(confirmed=None)
        elif act == "hush":
            m.hush = bool(p.get("on"))
        elif act == "forget":
            return {"n": forget(m, num(p.get("s"), 5, 3600, 60))}
        elif act == "set":
            for k, n in (("title", 160), ("lang", 8), ("write", 30)):
                if k in p:
                    setattr(m, k, words(p[k], n) or (m.title if k == "title" else ""))
            if p.get("style") in STYLES:
                m.style = p["style"]
            if p.get("kind") in KINDS:
                m.kind = p["kind"]
            if "starts" in p:
                m.starts = when(p["starts"])
            if "length" in p:
                m.length = int(num(p["length"], 5, 1440, 60))
            for k, n in (("place", 120),):
                if k in p:
                    d[k] = words(p[k], n)
            for k, n in (("about", 1500), ("summary", 4000), ("next", 400)):
                if k in p:
                    d[k] = text(p[k], n)
                    if k != "about":
                        d.setdefault("hand", {})[k] = True
        elif act == "keep":
            if p.get("v") in dict(Meeting.KEEP):
                m.keep = p["v"]
                wipe(m)
        elif act == "agenda":
            was = {a["id"]: a for a in d.get("agenda") or []}
            d["agenda"] = [{**{k: was.get(a["id"], {})[k] for k in ("spent", "done") if k in was.get(a["id"], {})}, **a} for a in agenda(p.get("v"))]
        elif act == "topic":
            if m.began and m.state != "done" and (not p.get("id") or any(a["id"] == p["id"] for a in d.get("agenda") or [])):
                _topic(m, str(p.get("id") or ""))
        elif act == "item":
            _item(m, d, p)
        elif act == "promise":
            x = Promise(meeting=m, hand=True, due=_date(p.get("due")), src=[int(n) for n in (p.get("src") or [])[:8]])
            x.text = text(p.get("text"), 600)
            if not x.text:
                raise OpError("Write what somebody promised.")
            x.who, x.user_id = who(m, p.get("who"))
            x.save()
        elif act == "line":
            x = m.lines.filter(no=int(num(p.get("no"), 0, 1e9)), gone=False).first()
            if x is None:
                raise OpError("That line is gone already.")
            if "text" in p:
                if x.kind == "heard" and p["text"]:
                    from .learn import heard as note
                    note(m, x.text, text(p["text"], 4000))
                x.text, x.fixed = text(p["text"], 4000), True
                x.gone = not x.text
            if "p" in p:
                x.person = m.people.filter(pk=p["p"]).first() if p["p"] else None
            x.rev = m.rev
            x.save()
            if x.gone:
                drop(m, {x.no})
        elif act == "voice":                                           # {v: 2, p: person id | name}
            v = str(int(num(p.get("v"), 1, 99)))
            q = m.people.filter(pk=p["p"]).first() if p.get("p") else None
            if q is None and words(p.get("name"), 80):
                q = m.people.filter(name__iexact=words(p["name"], 80)).first() or Person.objects.create(meeting=m, name=words(p["name"], 80), there="yes")
            vs = d.setdefault("voices", {})
            vs.pop(v, None)
            (d.get("guess") or {}).pop(v, None)
            if q:
                vs[v] = str(q.pk)
                if not q.there:
                    Person.objects.filter(pk=q.pk).update(there="yes")
        elif act == "noguess":
            (d.get("guess") or {}).pop(str(p.get("v")), None)
        elif act == "people":
            _people(m, p)
        elif act == "person":
            q = m.people.filter(pk=p.get("id")).first()
            if q is None:
                raise OpError("They are not in this meeting any more.")
            if p.get("gone"):
                if q.user_id == m.owner_id:
                    raise OpError("Who made the meeting stays in it.")
                q.delete()
            else:
                if p.get("role") in dict(Person.ROLES):
                    if p["role"] == "chair":
                        m.people.filter(role="chair").update(role="member")
                    q.role = p["role"]
                if p.get("there") in dict(Person.THERE):
                    q.there = p["there"]
                if words(p.get("name"), 80) and not q.user_id:
                    q.name = words(p["name"], 80)
                q.save()
        elif act in ("confirm", "want"):
            q = m.people.filter(user=user).first()
            if q is None or m.state != "done":
                raise OpError("The minutes are not ready yet.")
            q.confirmed, q.text = (timezone.now(), "") if act == "confirm" else (None, text(p.get("text"), 1500))
            q.save()
            wipe(m)
        elif act == "leave":
            if m.owner_id == user.pk:
                raise OpError("You made this meeting. You can delete it.")
            m.people.filter(user=user).delete()
        else:
            raise OpError("What?")


def _people(m, p):
    from django.contrib.auth import get_user_model
    have = set(m.people.exclude(user=None).values_list("user_id", flat=True))
    for u in get_user_model().objects.filter(pk__in=[int(x) for x in (p.get("users") or [])[:200] if str(x).isdigit()], is_active=True):
        if u.pk not in have and can_use(u):
            Person.objects.create(meeting=m, user=u, name=display_name(u)[:80])
    low = {x.lower() for x in m.people.values_list("name", flat=True)}
    for n in (p.get("names") or [])[:100]:
        n = words(n, 80)
        if n and n.lower() not in low:
            Person.objects.create(meeting=m, name=n, there="yes" if m.state == "live" else "")
            low.add(n.lower())


def _item(m, d, p):
    """A line of the minutes: changed, moved, added or taken away by a person. From then on the AI leaves it alone."""
    t = text(p.get("text"), 1200)
    if p.get("id"):
        where, x = _find(m, p["id"])
        if p.get("gone"):
            where.remove(x)
            d["no"] = ([*(d.get("no") or []), _flat(x["text"])[:200]])[-60:]       # not written again
            return
        if t:
            x["text"], x["hand"] = t, True
        if "answer" in p:
            x["answer"], x["hand"] = text(p["answer"], 1200), True
        to = p.get("to")
        if to and to != "promise":
            where.remove(x)
            put(d, to, x)
        elif to:
            where.remove(x)
            y = Promise(meeting=m, hand=True, src=x.get("src") or [], due=plain.due(x["text"], timezone.localdate()))
            y.text = x["text"]
            y.who, y.user_id = who(m, plain._name(x["text"]))
            y.save()
        return
    if not t:
        raise OpError("Write something first.")
    have = d.get(p["to"]) or [] if p.get("to") in LISTS else [x for y in d.get("topics") or [] for x in y["points"]]
    if any(_flat(x["text"]) == _flat(t) for x in have):
        raise OpError("That stands in the minutes already.")
    put(d, p.get("to") or "", {"id": key(), "text": t, "src": [int(n) for n in (p.get("src") or [])[:8]], "hand": True})


def put(d, to, x):
    """to: decisions, questions, or the id of a topic"""
    if to in LISTS:
        d.setdefault(to, []).append(x)
        return
    ts = d.setdefault("topics", [])
    t = next((t for t in ts if t["id"] == to), None) or (ts[-1] if ts and not to else None)
    if t is None:
        a = next((a for a in d.get("agenda") or [] if a["id"] == (to or d.get("now"))), None)
        t = next((t for t in ts if a and t.get("ag") == a["id"]), None)
        if t is None:
            t = {"id": key(), "title": a["t"] if a else "Notes", "ag": a["id"] if a else "", "points": []}
            ts.append(t)
    t["points"].append(x)


def _promise(user, m, act, p):
    """Also for promises of the meetings before"""
    x = Promise.objects.filter(pk=p.get("id"), meeting__in=[m.pk, *[c.pk for c in chain(m)]]).select_related("task").first()
    if x is None:
        raise OpError("That promise is gone already.")
    settle(x, act, p, m)
    with change(m.pk):
        pass


def settle(x, act, p, m=None):
    if act == "done":
        x.done = timezone.now() if p.get("on") else None
        if x.task_id and x.task:
            b = x.task.plan.buckets.filter(done=bool(x.done)).order_by("position").first()
            x.task.done_at, x.task.bucket = x.done, b or x.task.bucket
            x.task.save()
    elif act == "due":
        x.due, x.hand = _date(p.get("due")), True
        if x.task_id and x.task:
            x.task.due = x.due
            x.task.save(update_fields=["due", "updated"])
    elif act == "who":
        x.who, x.user_id = who(m or x.meeting, p.get("who"))
        x.hand = True
    elif act == "redo":
        x.text, x.hand = text(p.get("text"), 600) or x.text, True
    elif act == "unpromise":
        with change(x.meeting_id) as y:
            y.d["no"] = ([*(y.d.get("no") or []), _flat(x.text)[:200]])[-60:]
        x.delete()
        return
    x.save()


def wipe(m):
    """What was said goes when its owner wanted that: only the minutes stay. Called inside change()."""
    if m.state != "done" or m.d.get("pen") or m.keep == "stay":
        return
    if m.keep == "check" and m.people.exclude(user=None).exclude(user=m.owner_id).exclude(role="guest").filter(confirmed=None).exists():
        return
    m.lines.all().delete()
    m.d.pop("undo", None)
    m.d["wiped"] = True


def join(user, code):
    m = Meeting.objects.filter(code=re.sub(r"[^A-Z0-9]", "", str(code).upper())[:8]).exclude(state="done").first()
    if m is None:
        raise Http404("There is no meeting with that code now.")
    if not level(user, m):
        with change(m.pk) as x:
            Person.objects.get_or_create(meeting=x, user=user, defaults={"name": display_name(user)[:80], "there": "yes" if x.state == "live" and clock(x) < 600 else "late" if x.state == "live" else ""})
    return m
