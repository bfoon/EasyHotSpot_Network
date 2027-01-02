"""What the box learns from meetings: who is who and does what, what a project is about, standing decisions, habits, and how names are spelled.
It makes the next minutes better, and answers questions.

Three rules. A lesson belongs to the people who were in the meeting it comes from: it helps only in meetings where nobody else sits. It goes when
its meeting goes, or the words it rests on. And everybody sees what was learned with them, and can have it forgotten."""
import logging
import re

from django.db.models import Q

from apps.files.services.ops import OpError

from . import room
from .models import EarSettings, Lesson, Meeting

log = logging.getLogger("ehs.meetings")
KINDS = {"person": "People", "project": "Work and projects", "decision": "Standing decisions", "habit": "How you do things", "word": "Names and words"}
MOST = 400                                                            # of one owner's meetings; the oldest go
LEARN = """A meeting is over. You help the box remember what will still be useful in the NEXT meetings of these people. You get the minutes and what the box knows already, each with an id.
Answer with ONE JSON object and nothing else: {"learn": [{"kind": "person|project|decision|habit|word", "text": "one short, complete sentence", "src": [12, 13]}], "old": ["id of something known that is not true any more"]}
person: the work or responsibility somebody has. project: what something is, who leads it, its name. decision: a rule that stays in force. habit: how these people meet and work. word: the right spelling of a name or a special word.
At most eight, only what will still be true in three months, never what is known already, never single tasks or dates. Never anything about somebody's health, religion, politics, family, money or character. Nothing useful: {"learn": []}."""


def _users(m):
    return {m.owner_id, *(p.user_id for p in m.people.all() if p.user_id)}


def known(m, most=30):
    """What may be used in this meeting: lessons from meetings in which everybody of this one was, too."""
    if not EarSettings.get().learn:
        return []
    us, out = _users(m), []
    ids = room.mine(m.owner).exclude(pk=m.pk).values("pk")
    for x in Lesson.objects.filter(meeting__in=ids).select_related("meeting").prefetch_related("meeting__people").order_by("-created")[:MOST]:
        if us <= _users(x.meeting):
            out.append(x)
            if len(out) >= most:
                break
    return out


def words(m, most=1800):
    """For what the agent reads. "" when there is nothing."""
    out, size = [], 0
    for x in known(m):
        size += len(x.text) + 3
        if size > most:
            break
        out.append(f"- {x.text}")
    return ("What the box learned in earlier meetings of these people (to understand and to spell names; never write it into the minutes unless it was said today):\n" + "\n".join(out)) if out else ""


def heard(m, old, new):
    """Somebody corrected what was heard: a name the box did not know. Kept until the end of the meeting."""
    import difflib
    a, b = old.split(), new.split()
    rows = m.d.setdefault("heard", [])
    for op, i, j, k, n in difflib.SequenceMatcher(None, [w.lower().strip(".,;:!?") for w in a], [w.lower().strip(".,;:!?") for w in b]).get_opcodes():
        if op == "replace" and j - i <= 3 and n - k <= 3:
            x, y = " ".join(a[i:j]).strip(".,;:!?"), " ".join(b[k:n]).strip(".,;:!?")
            if any(w[:1].isupper() or any(c.isupper() for c in w[1:]) for w in y.split()) and not any(c.isdigit() for c in x + y) and x.lower() != y.lower() and [x, y] not in rows:
                rows.append([x[:60], y[:60]])
    m.d["heard"] = rows[-40:]


def learn(m):
    """After the last page. → how many"""
    from . import crew
    from . import write as pen
    if not EarSettings.get().learn or m.keep == "no" or m.state != "done":
        return 0
    m.lessons.all().delete()                                           # the last page was written again: learned anew
    have, n = known(m, 60), 0
    flat = {room._flat(x.text) for x in have}
    for x, y in m.data.get("heard") or []:
        n += _add(m, "word", f"“{y}” is right; the box heard “{x}”.", [], flat)
    body = pen._draft(m, 16000)
    if len(body) < 80:
        return n
    with crew.lend("learn", m, "quick") as (cfg, where):
        if cfg is None:
            return n
        try:
            d = pen.parse(pen._ask(cfg, LEARN, f"{pen._frame(m, False)}\n\nKnown already:\n" + ("\n".join(f"{str(x.pk)[:8]} {x.text}" for x in have[:30]) or "(nothing)") + f"\n\n=====\nSummary: {m.data.get('summary', '')}\n{_lines(m, 5000 if where == 'box' else 16000)}\n=====", 900))
        except Exception as e:                                         # noqa: BLE001 — then nothing is learned today
            log.info("learning from %s: %s", m.pk, e)
            return n
    gone = set(m.lines.filter(gone=True).values_list("no", flat=True))
    for a in pen._list(d.get("learn"))[:8]:
        x = pen._clean(a, m.nos, gone, 300)
        if x and a.get("kind") in KINDS:
            n += _add(m, a["kind"], x["text"], x["src"], flat)
    if isinstance(d.get("old"), list):
        ids = {str(i)[:8] for i in d["old"][:10]}
        Lesson.objects.filter(pk__in=[x.pk for x in have if str(x.pk)[:8] in ids]).delete()
    extra = Lesson.objects.filter(meeting__owner=m.owner_id).order_by("-created").values_list("pk", flat=True)[MOST:]
    Lesson.objects.filter(pk__in=list(extra)).delete()
    return n


def _lines(m, most):
    """The minutes with the numbers of the lines they rest on"""
    d, out = m.data, []
    for t in d.get("topics") or []:
        out += [f"## {t['title']}"] + [f"- {x['text']} {x.get('src') or ''}" for x in t["points"]]
    for k in room.LISTS:
        out += [f"## {k}"] + [f"- {x['text']} {x.get('src') or ''}" for x in d.get(k) or []]
    out += ["## actions"] + [f"- {x.who}: {x.text} {x.src or ''}" for x in m.promises.all()]
    return "\n".join(out)[:most]


def _add(m, kind, t, src, flat):
    k = room._flat(t)
    if not t or k in flat:
        return 0
    flat.add(k)
    x = Lesson(meeting=m, kind=kind, src=src)
    x.text = t
    x.save()
    return 1


# ─────────────────────────────── what people see of it ───────────────────────────────
def listing(u):
    rows = Lesson.objects.filter(meeting__in=room.mine(u).values("pk")).select_related("meeting").order_by("-created")[:300]
    return {"on": EarSettings.get().learn, "kinds": KINDS, "rows": [{"id": str(x.pk), "kind": x.kind, "text": x.text, "m": str(x.meeting_id), "title": x.meeting.title, "at": x.created.isoformat()} for x in rows]}


def forget(u, i):
    x = Lesson.objects.filter(pk=i, meeting__in=room.mine(u).values("pk")).select_related("meeting").first() if re.fullmatch(r"[0-9a-f-]{36}", str(i)) else None
    if x is None:
        raise OpError("That is forgotten already.")
    if room.level(u, x.meeting) == "view":
        raise PermissionError("Only people who take part in that meeting can do this.")
    x.delete()


# ─────────────────────────────── "Ask your box", Easy and the agents find it, too ───────────────────────────────
def items():
    """For the index of what the box knows (apps/ai/knowledge.py): minutes, never what was said word by word. Sealed in the index."""
    import hashlib

    from django.utils import timezone

    from . import write as pen
    if not EarSettings.get().learn:
        return
    for m in Meeting.objects.filter(state="done").prefetch_related("people", "promises", "lessons").order_by("-created")[:2000]:
        if m.data.get("pen"):
            continue

        def read(m=m):
            d = m.data
            more = [x.text for x in m.lessons.all()]
            return "\n".join([f"Minutes of the meeting “{m.title}”, {timezone.localtime(m.began or m.created):%A %d %B %Y}. People: " + ", ".join(p.name for p in m.people.all()) + ".", d.get("summary", ""), pen._draft(m, 60000), f"Next meeting: {d['next']}" if d.get("next") else "", *more])
        sha = hashlib.sha256(f"{m.pk}:{m.mrev}:{m.title}:{m.promises.count()}:{m.lessons.count()}:{max((p.updated.isoformat() for p in m.promises.all()), default='')}".encode()).hexdigest()
        yield f"meet:{m.pk}", f"Meeting: {m.title}", f"/files/meetings/{m.pk}/", sha, read, True


def may_read(u):
    return Q(source="meetings", ref__in=[f"meet:{i}" for i in room.mine(u).values_list("pk", flat=True)])
