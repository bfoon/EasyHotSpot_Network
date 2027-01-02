"""The agents of the AI team in a meeting. The pen has no model of its own: it asks the desk of the team (apps/ai/desk.py) for somebody,
works with them, and sends them back. One writes along from the first word to the last page, so that the minutes come from one hand; for a
draft, a question or the briefing in the newspaper somebody comes for a moment. Who cannot go on hands over to a colleague.

A Loan says who is where: the meeting shows it, the AI team page too, and the desk counts it, so that nobody gets everything."""
import contextlib
import datetime
import logging

from django.core.cache import cache
from django.utils import timezone

from .models import Loan

log = logging.getLogger("ehs.meetings")
WORDS = {"live": "writes along", "close": "writes the last page", "draft": "writes a draft", "ask": "looks for an answer", "learn": "notes what is worth knowing", "paper": "writes the briefing", "doc": "writes a document", "deck": "makes slides", "dress": "formats a file"}
OFFICE = ("doc", "deck", "dress")
GONE = 20                                                             # minutes without a word: the agent goes back


class Agent:
    """Who is here now. It changes when one hands over."""
    def __init__(self, loan):
        self.loan, self.far = loan, None

    def did(self, n, by, switched):
        x = self.loan
        self.far = not by.get("local", True)                           # who really answered: on the box, or outside
        if by.get("id") and by["id"] != x.member:                      # somebody else answered (team.relay)
            why = (switched or [{}])[0].get("why") or "could not go on"
            new = _card(by["id"])
            if new is not None:
                _say("hand", f"{new.name}, please go on with {'the file' if x.what in OFFICE else 'the meeting'}: {_first(why)}.", x.member, by["id"])
                _say("take", "I have it. I read the minutes and go on.", by["id"], x.member)
                _back(x, why)
                self.loan = x = _take(x.meeting, x.what, new.pk, new.name, new.fur)
        Loan.objects.filter(pk=x.pk).update(tokens=x.tokens + n, updated=timezone.now())
        x.tokens += n


def _first(why):
    return {"has": "I have", "is": "I am", "does": "I do", "gets": "I get", "takes": "it takes me", "did": "I did", "gave": "I gave", "cannot": "I cannot", "could": "I could"}.get(why.split(" ")[0], "I") + why[len(why.split(" ")[0]):]


def _card(pk):
    from apps.ai.models import Member
    return Member.objects.filter(pk=pk).first()


def _say(kind, text, src, dst=""):
    """The team hears it (AI team page). Never what the meeting is about."""
    from apps.ai import huddle
    a = _card(src) if src else None
    if a:
        huddle.say(text, a, _card(dst) if dst else None, kind=kind)


def _take(m, what, pk, name, fur):
    from apps.ai import desk
    x = Loan.objects.create(meeting=m, what=what, member=str(pk or ""), name=name[:40], fur=fur)
    a = _card(pk) if pk else None
    if a:
        desk.give(a)
    return x


def _back(x, note=""):
    """It is free again."""
    from apps.ai import desk
    if Loan.objects.filter(pk=x.pk, ended=None).update(ended=timezone.now(), note=note[:200]) != 1:
        return
    a = _card(x.member) if x.member else None
    if a:
        desk.give(a, -1)
        if x.what in ("live", "close") and not note:
            _say("say", f"I am back from the meeting, with {x.tokens:,} tokens used. I am free again.", x.member)


def choose(cfg, m, size, but=()):
    """→ cfg with the one that should go first. The one that knows this meeting, if it can; else whom the desk sends."""
    from apps.ai import desk, team
    from apps.ai.models import AiSettings, Member
    cards = [{k: v for k, v in cfg.items() if k != "relay"}, *(cfg.get("relay") or [])]
    have = {str(c["id"]): c for c in cards if c.get("id")}
    if not have:
        return cfg, None
    rows = {str(x.pk): x for x in Member.objects.filter(pk__in=have)}
    but = {str(x) for x in but} if set(have) - {str(x) for x in but} else set()
    last = Loan.objects.filter(meeting=m).exclude(member="").order_by("-created").values_list("member", flat=True).first() if m else None
    one = rows.get(last) if last not in but else None
    if one is not None and (team.resting(one) or desk.weigh(one, size, "docs", True, AiSettings.get())[0] is None):
        one = None
    if one is None:
        one, _why = desk.pick(size, "docs", True, but | {str(x) for x in Member.objects.filter(on=True).exclude(pk__in=have).values_list("pk", flat=True)})
    if one is None or str(one.pk) not in have:                         # only the box's slow one is there: better late than nothing
        one = next((rows[i] for i in have if i in rows and i not in but), None)
    if one is None:
        return cfg, None
    k = str(one.pk)
    return {**cards[0], **have[k], "relay": [c for i, c in have.items() if i != k and i not in but], "mine": False, "silent": True}, one


@contextlib.contextmanager
def lend(what, m=None, size="normal", but=(), engine=None):
    """with lend("draft", m) as (cfg, where): … — cfg is None when no agent may come. engine: who may, when it is not about a meeting."""
    from apps.ai import llm

    from . import write as pen
    cfg, where = (engine or pen.engine)()
    if not cfg:
        yield None, ""
        return
    if what in ("live", "close") and m:
        but = {*but, *(cache.get(f"meet:not:{m.pk}") or [])}
    cfg, one = choose(cfg, m, size, but)
    x = Loan.objects.filter(meeting=m, what="live", ended=None).first() if m and what in ("live", "close") else None
    if x is not None and one is not None and x.member != str(one.pk):
        _back(x, "somebody else goes on")
        x = None
    if x is None:
        x = _take(m, what, one.pk if one else "", one.name if one else cfg.get("name") or cfg.get("model") or "The box", one.fur if one else "mint")
        if what == "live":
            _say("say", "I go to a meeting and write along. Call me when you need me.", x.member)
    elif what == "close":
        Loan.objects.filter(pk=x.pk).update(what="close")
        x.what = "close"
    a = Agent(x)
    try:
        yield {**cfg, "agent": a}, "box" if one is not None and llm.is_local(cfg) else where if one is None else "outside"
    finally:
        if what != "live":                                             # who writes along stays until the meeting is over
            _back(a.loan)


def not_this(cfg, m):
    """It answered with nothing anybody can read: another one tries it next time."""
    a = (cfg or {}).get("agent")
    if a and a.loan.member:
        k = f"meet:not:{m.pk}"
        cache.set(k, list({*(cache.get(k) or []), a.loan.member}), 1800)
        _back(a.loan, "gave no useful answer")


def home(m):
    """The meeting is over: nobody stays behind."""
    for x in Loan.objects.filter(meeting=m, what__in=("live", "close"), ended=None):
        _back(x)


def sweep():
    """Nobody is forgotten in an empty room (or after the box went off in the middle)."""
    for x in Loan.objects.filter(ended=None, updated__lt=timezone.now() - datetime.timedelta(minutes=GONE)):
        _back(x, "the room was quiet")
    Loan.objects.filter(created__lt=timezone.now() - datetime.timedelta(days=400)).delete()


def here(m):
    """For the screens: who is in this meeting now"""
    return [{"name": x.name, "fur": x.fur, "say": WORDS.get(x.what, "helps")} for x in Loan.objects.filter(meeting=m, ended=None).order_by("created")[:4]]


def wrote(m):
    """Whose hand the minutes are"""
    return list(dict.fromkeys(Loan.objects.filter(meeting=m, what__in=("live", "close", "draft"), tokens__gt=0).order_by("created").values_list("name", flat=True)))[:5]


def busy():
    """{member: what it does in a meeting} for the AI team page"""
    return {x.member: "Writes the briefing for a newspaper" if x.what == "paper" else f"In Docs and Slides, {WORDS[x.what]}" if x.what in OFFICE else f"In a meeting, {WORDS.get(x.what, 'helps')}" for x in Loan.objects.filter(ended=None).exclude(member="")}
