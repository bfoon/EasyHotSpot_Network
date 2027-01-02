"""What somebody should know from their meetings: Easy says it, the bell rings, and every new newspaper opens with it when there is something.

Dates, names and who does what come from the minutes as they stand, never from an AI. An agent only writes the few sentences above them."""
import datetime
import json

from django.utils import timezone

from . import room
from .models import Promise

BRIEF = """You write the short briefing at the top of somebody's personal newspaper, from the minutes of their own meetings. You speak to them ("you"). Answer with ONE JSON object and nothing else:
{"title": "a real headline, at most nine words", "text": "50 to 110 words: what came out of the meetings that matters to them, what waits for them today, and what to prepare. Plain sentences, no list"}
Use only what stands there, with names, dates and amounts exactly as they are. No greeting, no praise, nothing made up. Write in the language of the minutes."""


def open_(u):
    from apps.files import access, parts
    return access.can_use(u) and parts.open_to("meetings", u)


def promises(u):
    """What this person promised and has not done → {"late", "today", "soon" (7 days), "more"}"""
    out, t = {"late": [], "today": [], "soon": [], "more": []}, timezone.localdate()
    for x in Promise.objects.filter(user=u, done=None, meeting__in=room.mine(u).values("pk")).select_related("task", "meeting").order_by("due", "created")[:200]:
        if x.task_id and x.task and x.task.done_at:
            continue
        k = "more" if x.due is None or x.due > t + datetime.timedelta(days=7) else "late" if x.due < t else "today" if x.due == t else "soon"
        out[k].append(x)
    return out


def _day(d):
    n = (d - timezone.localdate()).days
    return "today" if n == 0 else "tomorrow" if n == 1 else f"{d:%A}" if 1 < n < 7 else f"{d.day} {d:%B}"


def _cut(t, n=90):
    t = " ".join(t.split()).rstrip(".")
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def _n(n, a):
    return f"{n} {a}{'' if n == 1 else 's'}"


# ─────────────────────────────── Easy ───────────────────────────────
def first_words(u):
    """One piece of his first sentence in the morning, or "" """
    if not open_(u):
        return ""
    p = promises(u)
    return " and ".join(x for x in (f"{_n(len(p['today']), 'promise')} from your meetings {'is' if len(p['today']) == 1 else 'are'} for today" if p["today"] else "", f"{_n(len(p['late']), 'promise')} {'is' if len(p['late']) == 1 else 'are'} late" if p["late"] else "") if x)


def pulse(u, once):
    """What he says by himself: new minutes with what you promised in them, and in the morning what is for today."""
    if not open_(u):
        return []
    out, now = [], timezone.now()
    for m in room.mine(u).filter(state="done", ended__gt=now - datetime.timedelta(hours=18)).order_by("-ended")[:4]:
        if m.data.get("pen") or not m.nos or not once(f"meet:{m.pk}", 3 * 86400):
            continue
        mine = [x for x in m.promises.filter(user=u, done=None)][:3]
        out.append({"text": f"The minutes of “{_cut(m.title, 50)}” are ready. " + (f"You promised: {'; '.join(_cut(x.text, 70) + (f' ({_day(x.due)})' if x.due else '') for x in mine)}." if mine else "Nothing waits for you in them."),
                    "mood": "proud", "act": "wave", "links": [["Read them", f"/files/meetings/{m.pk}/"]]})
    if not out and 6 <= timezone.localtime().hour < 20:
        p = promises(u)
        rows = [*p["today"], *p["late"]]
        if rows and once(f"promised:{timezone.localdate()}"):
            x = rows[0]
            out.append({"text": (f"For today, from “{_cut(x.meeting.title, 40)}”: " if x in p["today"] else f"This is late, from “{_cut(x.meeting.title, 40)}”: ") + _cut(x.text) + "." + (f" And {len(rows) - 1} more." if len(rows) > 1 else ""),
                        "mood": "listen", "act": "wave", "links": [["My promises", "/files/meetings/"], ["The meeting", f"/files/meetings/{x.meeting_id}/"]]})
    return out


def say(u):
    """The answer to "what did I promise?" """
    if not open_(u):
        return {"text": "Meeting Notes is not open for your account.", "mood": "calm", "links": []}
    p, bits = promises(u), []
    for k, a in (("late", "Late"), ("today", "For today"), ("soon", "In the next days"), ("more", "Without a near day")):
        if p[k]:
            bits.append(f"{a}: " + "; ".join(_cut(x.text, 80) + (f" ({_day(x.due)})" if x.due and k != "today" else "") for x in p[k][:4]) + (f", and {len(p[k]) - 4} more" if len(p[k]) > 4 else "") + ".")
    m = room.mine(u).filter(state="done").order_by("-ended").first()
    last = f"Your last meeting was “{_cut(m.title, 50)}”. {_cut(m.data.get('summary', ''), 240)}".rstrip() if m else "You had no meeting yet."
    return {"text": (" ".join(bits) if bits else "You have no open promises from your meetings.") + (" " + last if last else ""), "mood": "worried" if p["late"] else "happy",
            "links": [["Meeting Notes", "/files/meetings/"]] + ([["The last one", f"/files/meetings/{m.pk}/"]] if m else [])}


def ready(m):
    """The last page is written: the bell of everybody who was in it. Who promised something reads what."""
    from apps.core.background import notify
    for p in m.people.exclude(user=None).select_related("user"):
        if not p.user.is_active or not open_(p.user):
            continue
        mine = [x for x in m.promises.filter(user=p.user, done=None)][:4]
        notify(p.user_id, f"Minutes ready: {m.title}"[:120], True, ("You promised: " + "; ".join(_cut(x.text, 110) + (f" ({_day(x.due)})" if x.due else "") for x in mine) + ".") if mine else "Nothing waits for you in them.", f"/files/meetings/{m.pk}/", "Read", job=f"meet-{m.pk}")


# ─────────────────────────────── the newspaper ───────────────────────────────
def _news(u, since):
    """The facts: [{title, say}] in the order of the paper, and the same as text for the agent"""
    now, p, rows = timezone.now(), promises(u), []
    new = [m for m in room.mine(u).filter(state="done", ended__gt=since).order_by("-ended")[:8] if not m.data.get("pen") and (m.data.get("summary") or m.data.get("decisions"))]
    wait = [(x, f"late since {_day(x.due)}") for x in p["late"]] + [(x, "today") for x in p["today"]] + [(x, _day(x.due)) for x in p["soon"]]
    fresh = {m.pk for m in new}
    wait += [(x, "no day set") for x in p["more"] if x.meeting_id in fresh and x.due is None]
    if wait:
        rows.append({"title": "Waits for you", "say": " ".join(f"{_cut(x.text, 130)} ({d})." for x, d in wait[:6]) + (f" And {len(wait) - 6} more." if len(wait) > 6 else "")})
    t = timezone.localtime(now)
    for m in room.mine(u).filter(state="plan", starts__gte=t.replace(hour=0, minute=0, second=0, microsecond=0), starts__lt=t.replace(hour=0, minute=0, second=0, microsecond=0) + datetime.timedelta(days=1)).order_by("starts")[:4]:
        ag = ", ".join(a["t"] for a in (m.data.get("agenda") or [])[:5])
        rows.append({"title": f"{timezone.localtime(m.starts):%H:%M} {m.title}", "say": (f"On the agenda: {ag}." if ag else "No agenda yet.") + (f" {m.data['place']}." if m.data.get("place") else "")})
    for m in new[:5]:
        d = m.data
        got, left = [x["text"].rstrip(".") for x in d.get("decisions") or []][:4], [x["text"].rstrip(".") for x in d.get("questions") or [] if not x.get("answer")][:2]
        rows.append({"title": m.title, "say": (" ".join(f"{_cut(x, 150)}." for x in got) if got else _cut(d.get("summary", ""), 320) + ".") + (" Still open: " + " ".join(x if x.endswith("?") else x + "." for x in left) if left else "")})
    text = "\n\n".join(f"Meeting “{m.title}”, {timezone.localtime(m.began or m.created):%A %d %B}:\n{m.data.get('summary', '')}\n" + "\n".join(f"Decided: {x['text']}" for x in (m.data.get("decisions") or [])[:8]) for m in new)
    return rows, text


def anything(u):
    return open_(u) and bool(_news(u, timezone.now() - datetime.timedelta(days=2))[0])


def for_paper(u, before=None):
    """The block "From your meetings" of a new edition, or [] when there is nothing to tell."""
    from . import crew
    from . import write as pen
    if not open_(u):
        return []
    now = timezone.now()
    since = min(max(before or now - datetime.timedelta(days=2), now - datetime.timedelta(days=7)), now - datetime.timedelta(hours=20))
    rows, text = _news(u, since)
    if not rows or not text:                                           # only dates: they speak for themselves
        return rows
    with crew.lend("paper", None, "quick") as (cfg, where):
        if cfg:
            try:
                d = pen.parse(pen._ask(cfg, BRIEF, f"Today is {timezone.localdate():%A %Y-%m-%d}. You write for {room.display_name(u)}.\n=====\n{text[:4000 if where == 'box' else 14000]}\n\n" + "\n".join(f"{r['title']}: {r['say']}" for r in rows) + "\n=====", 500, timeout=150 if where == "box" else 60))
                a, b = room.words(d.get("title"), 90), room.text(d.get("text"), 1100)
                if a and len(b) > 40:
                    rows.insert(0, {"title": a, "say": b})
            except Exception as e:                                     # noqa: BLE001 — the facts are enough
                pen.log.info("briefing: %s", e)
    return rows


def seal(rows):
    from apps.chat.models import _close
    return _close(json.dumps(rows))


def unseal(t):
    from apps.chat.models import _open
    try:
        return json.loads(_open(t) or "[]")
    except ValueError:
        return []
