"""Who does what: gives each piece of work to the member of the AI team it suits, so that nobody burns all their tokens.

No AI in here, only what the box knows: what a member has left today, what it costs, how fast it answers, whether it rests,
how much it carries already. The box's own model is free and private but slow, so it gets what is small and nobody waits for,
as long as its measured speed (local.rates) says it will be done in time."""
import re

from django.core.cache import cache
from django.utils import timezone

from . import llm, local
from .models import AiSettings, Member

# size of a piece: (tokens it reads, tokens it writes, what a small agent may use for it in all)
SIZES = {"quick": (1200, 300, 6_000), "normal": (5_000, 900, 40_000), "big": (20_000, 3_000, 150_000)}
PATIENCE = {"quick": 90, "normal": 420, "big": 900}               # seconds the box may take when nobody waits
CARRY = "ai:desk:carry"                                           # {member: pieces it was given lately}


def seconds(m, size):
    """How long this member would take for a piece of this size, more or less."""
    a, b, _all = SIZES[size]
    if _local(m):
        r = local.rates()
        return a / r["read"] + b / r["write"]
    return max(2.0, (m.speed or 6000) / 1000 * {"quick": .6, "normal": 1.4, "big": 4}[size])


def _local(m):
    return llm.is_local({"provider": m.provider, "base_url": m.endpoint})


def left(m, s=None):
    """What a member still has today, 0 … 1. Without a limit of its own: its fair part of the box's budget."""
    if _local(m):
        return 1.0
    today = m.tokens_today if m.day == timezone.localdate() else 0
    if m.day_limit:
        return max(0.0, 1 - today / m.day_limit)
    s = s or AiSettings.get()
    if not s.daily_token_budget:
        return max(.35, 1 - today / 2_000_000)
    n = max(1, Member.objects.filter(on=True).exclude(provider="ollama").count())
    return max(.05, 1 - today / (s.daily_token_budget / n))


def left_words(m, s=None):
    return "free, as much as you like" if _local(m) else f"{round(100 * left(m, s))}% of today's tokens left"


def carry():
    return cache.get(CARRY) or {}


def give(m, k=1):
    c = carry()
    c[str(m.pk)] = max(0, c.get(str(m.pk), 0) + k)
    cache.set(CARRY, c, 1800)


def weigh(m, size, job="", waits=False, s=None, load=None):
    """→ (points, why in a few words) or (None, why not)"""
    from . import team
    if team.full(m):
        return None, "has used its share of today"
    from . import way
    sec, box, have = seconds(m, size), _local(m), left(m, s)
    side = way.front(s or AiSettings.get(), job, size)
    if box and side == "box":                                      # the owner wants it first, and it is quick enough for him
        if local.tight():
            return None, "the box has no strength to spare now"
    elif box:
        if waits and sec > 25:
            return None, f"would need about {_time(sec)}, and somebody waits"
        if sec > PATIENCE[size]:
            return None, f"would need about {_time(sec)}"
        if local.tight():
            return None, "the box has no strength to spare now"
    points = 3 * have
    if have < .1:
        points -= 4                                                # keep the last drop for something that needs it
    price = m.price_in + m.price_out
    points -= min(2.0, price / 10) * {"quick": 1.6, "normal": 1, "big": .4}[size]      # a dear one is not for small things
    if box:
        points += {"quick": 1.8, "normal": .5, "big": -2}[size] if not waits else -.5
    if side in ("box", "outside"):
        points += 20 if box == (side == "box") else 0
    if job and job in (m.good or []):
        points += 2.2
    points -= min(3, sec / 60 if waits else sec / 240)
    points -= 1.1 * (load if load is not None else carry().get(str(m.pk), 0))
    if team.resting(m):
        points -= 12
    points -= m.order * .05
    why = ("free and private, and nobody has to wait" if box else f"made for {dict(Member.JOBS)[job].lower()}" if job and job in (m.good or []) else
           f"cheap, and {left_words(m, s)}" if price and price < 3 else left_words(m, s))
    return points, why


def _time(sec):
    return f"{round(sec)} seconds" if sec < 90 else f"{round(sec / 60)} minutes"


def pick(size="normal", job="", waits=False, but=(), load=None):
    """The best member for a piece of work. → (Member | None, why)"""
    s, best = AiSettings.get(), (None, None, "")
    from . import way
    if way.of(s, job) == "only":
        return None, "everything stays in the box"
    for m in Member.objects.filter(on=True):
        if str(m.pk) in but:
            continue
        p, why = weigh(m, size, job, waits, s, None if load is None else load.get(str(m.pk), 0))
        if p is not None and (best[0] is None or p > best[0]):
            best = (p, m, why)
    return best[1], best[2]


def allowance(size, m=None, most=0, asked=0):
    """How many tokens a small agent gets: what this size needs, never more than half of what its model has left."""
    n = min(int(asked), SIZES["big"][2]) if asked and asked > 0 else SIZES[size][2]
    n = max(2_000, n)
    if m is not None and not _local(m) and m.day_limit:
        today = m.tokens_today if m.day == timezone.localdate() else 0
        n = min(n, max(2_000, (m.day_limit - today) // 2))
    return min(n, most) if most else n


BIG = re.compile(r"\b(build|program|code|website|refactor|whole|entire|complete|all files|report on everything|compare .* and .* and|research|analy[sz]e|plan for)\b", re.I)
SMALL = re.compile(r"\b(title|name|list|short|one sentence|count|check|sort|translate|summar\w+|date|format|spell\w*)\b", re.I)


def size_of(text, job="work"):
    """From the words of a task, when nobody said how big it is."""
    if job == "build" or len(text) > 1500 or BIG.search(text):
        return "big"
    return "quick" if len(text) < 260 and SMALL.search(text) else "normal"


def board(s=None):
    """What the team knows of itself, for the one who shares out the work: [{"key": "A", "m": Member, "text": …}]"""
    s, out = s or AiSettings.get(), []
    from . import team
    for i, m in enumerate(x for x in Member.objects.filter(on=True) if not team.full(x) and not team.resting(x)):
        if i >= 8:
            break
        box = _local(m)
        t = f"{left_words(m, s)}, answers in about {_time(seconds(m, 'normal'))}"
        if box:
            t += ". It is the box's own model: free and private, small and SLOW; only for short, simple pieces nobody waits for"
        elif m.price_in + m.price_out:
            t += f", ${m.price_in:g} / ${m.price_out:g} for a million tokens"
        if m.good:
            t += ", best at " + ", ".join(dict(Member.JOBS)[g].lower() for g in m.good if g in dict(Member.JOBS))
        out.append({"key": "ABCDEFGH"[i], "m": m, "text": f"{m.name}: {t}"})
    return out
