"""The AI team talks: who takes what, who cannot any more, who helps whom.

The words are kept (Talk) and played on the pages, where they turn to each other and speak. One of them, the cheapest that is
quick enough, shares out the work with ONE small question (``CHAIR`` tokens); the rules of the desk check it, and do it alone
when that model says nonsense or there is none. Handing over and asking for help cost no tokens at all."""
import json
import re
import time
import uuid

from django.core.cache import cache

from . import desk, llm
from .models import AiSettings, Member, Talk

CHAIR = 900                                   # tokens the one who shares out the work may write
PARTS = 5


def say(text, src=None, dst=None, room="team", kind="say", n=0, to=0, name="", to_name=""):
    """One sentence. src / dst: members (or None); n / to: helpers of a job (or 0)."""
    return Talk.objects.create(room=str(room)[:40], src=str(src.pk) if src else "", dst=str(dst.pk) if dst else "", name=(name or (src.name if src else "Easy"))[:40],
                               to_name=(to_name or (dst.name if dst else ""))[:40], n=n, to=to, kind=kind, text=re.sub(r"\s+", " ", str(text)).strip()[:300])


def rows(since=0, room="", n=40):
    q = Talk.objects.filter(room=room) if room else Talk.objects.exclude(src="")
    out = list((q.filter(pk__gt=since) if since else q).order_by("-pk")[:n])[::-1]
    return [{"id": t.pk, "at": t.created.isoformat(), "src": t.src, "dst": t.dst, "name": t.name, "to_name": t.to_name, "n": t.n, "to": t.to, "kind": t.kind, "text": t.text} for t in out]


def tidy():
    keep = Talk.objects.order_by("-pk").values_list("pk", flat=True)[2000:2001]
    if keep:
        Talk.objects.filter(pk__lte=keep[0]).delete()


def _object(text):
    text = re.sub(r"(?s)<think>.*?</think>", "", text or "")
    for m in re.finditer(r"\{", text):
        try:
            x = json.JSONDecoder().raw_decode(text[m.start():])[0]
        except ValueError:
            continue
        if isinstance(x, dict):
            return x
    return {}


def _size(v):
    return v if isinstance(v, str) and v in desk.SIZES else ""


# ------------------------------------------------------------------ sharing out a job of the agents
DEAL = """You share out work in a team of AI models, so that no model uses up its tokens and nobody waits long. You get the MODELS and the PIECES. Answer with ONE JSON object and nothing else:
{"give": {"1": {"to": "A", "size": "quick" | "normal" | "big"}, …}, "talk": [{"n": 1, "to": 2, "say": "…"}, …]}
give: for every piece the model that fits. Spread the work: a model with little left gets little, a dear model only what needs it, the box's own model only short, simple pieces that may take minutes.
talk: 2 to 5 short, friendly sentences the helpers say to each other about who takes what and why ("n" speaks to "to", both numbers of pieces). At most 18 words each, in the language of the pieces, about the real work, no small talk."""


def deal(o):
    """Before a job begins: each helper gets a model and a limit of its own, and they talk about it. → tokens it cost"""
    from apps.agents.models import Helper
    hs = [h for h in o.helpers.exclude(status__in=("done", "failed", "stopped"))]
    s, used = AiSettings.get(), 0
    if s.local_only or not Member.objects.filter(on=True).exists():
        for h in hs:
            _give(h, None, h.size or desk.size_of(h.task, h.job), o)
        return 0
    table, got = desk.board(s), {}
    if len(hs) > 1 and len(table) > 1 and not o.who:
        cfg = _chair(s)
        if cfg:
            try:
                r = llm.chat({**cfg, "max_tokens": CHAIR}, DEAL, [{"role": "user", "content": "MODELS\n" + "\n".join(f"{t['key']} = {t['text']}" for t in table) + "\n\nPIECES\n" + "\n".join(
                    f"{h.n} = {h.name} ({h.get_job_display().lower()}{', keeps watch, wakes up seldom' if h.job == 'watch' else ''}): {h.task[:350]}" for h in hs)}], timeout=45)
                used = r["usage"]["in"] + r["usage"]["out"]
                got = _object(r["text"])
            except llm.LLMError:
                pass
    keys, load, mine = {t["key"]: t["m"] for t in table}, {}, {}
    give = got.get("give") if isinstance(got.get("give"), dict) else {}
    waited, turned = {n for h in hs for n in h.after}, False       # a piece others wait for must not take minutes
    for h in hs:
        g = give.get(str(h.n)) if isinstance(give.get(str(h.n)), dict) else {}
        size = _size(g.get("size")) or desk.size_of(h.task, h.job)
        m, why = keys.get(str(g.get("to") or "").strip().upper()[:1]), ""
        if o.who:                                                  # the person said who goes first
            m = Member.objects.filter(pk=o.who, on=True).first() or m
        elif m is not None:
            p, why = desk.weigh(m, size, "code" if h.job == "build" else "", h.n in waited, s, load.get(str(m.pk), 0))
            m = m if p is not None and p > -8 else None            # it cannot: the desk knows better
        if m is None:
            turned = turned or bool(g)
            m, why = desk.pick(size, "code" if h.job == "build" else "", h.n in waited, load=load)
        if m is not None:
            load[str(m.pk)] = load.get(str(m.pk), 0) + 1
            desk.give(m)
        _give(h, m, size, o)
        mine[h.n] = (h, m, why)
    if turned:                                                     # what they said is not what happens: say it anew
        got = {}
    lines = [x for x in got.get("talk") or [] if isinstance(x, dict) and isinstance(x.get("n"), int) and x["n"] in mine and str(x.get("say") or "").strip()][:5] if isinstance(got.get("talk"), list) else []
    for x in lines:
        h, m, _w = mine[x["n"]]
        t = mine.get(x.get("to")) if isinstance(x.get("to"), int) and x["to"] != x["n"] else None
        say(x["say"], m, t[1] if t else None, o.pk, "deal", h.n, t[0].n if t else 0, h.name, t[0].name if t else "")
    if not lines and len(hs) > 1:                                  # in plain words, without AI
        order = [mine[h.n] for h in hs if h.n in mine]
        for i, (h, m, why) in enumerate(order[:5]):
            t = order[(i + 1) % len(order)]
            say(f"I take “{_short(h.task)}”" + (f" and think with {m.name}: {why}." if m else ".") + f" At most {h.limit:,} tokens." + (f" Then it is your turn, {t[0].name}." if h.n in t[0].after else ""), m, t[1], o.pk, "deal", h.n, t[0].n, h.name, t[0].name)
    Helper.objects.bulk_update(hs, ["who", "size", "limit"])
    return used


def _give(h, m, size, o):
    h.size, h.who = size, str(m.pk) if m else ""
    n = max(1, o.helpers.count())
    if h.job == "watch":
        h.limit = 0                                                # its day has the limit of the job
    else:
        h.limit = desk.allowance(size, m, max(8_000, o.limit * 2 // (n + 1)) if o.limit else 0, h.limit)


def _short(t, n=70):
    t = re.sub(r"\s+", " ", t).strip()
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def _chair(s):
    """Who shares out: quick and cheap. The box's own only when it is all there is and it is fast."""
    m, _why = desk.pick("quick", "", True)
    return llm.config_from_settings(s, who=str(m.pk)) | {"mine": False} if m else None


def hand_over(h, before, after, why, room):
    """A model could not go on; another one does. → the words, played on the pages"""
    a, b = Member.objects.filter(pk=before).first() if before else None, Member.objects.filter(pk=after).first()
    if b is None or a is None or a.pk == b.pk:
        return
    say(f"{b.name}, please take “{_short(h.task, 50)}” from here: {why}.", a, b, room, "hand", h.n, 0, h.name, b.name)
    say("I have it. I read what was done so far and go on.", b, a, room, "take", 0, h.n, b.name, h.name)


def passed_on(switched, c):
    """The relay went on inside one question (team.relay): they say it to each other, once in a while."""
    if not cache.add(f"ai:huddle:{switched[-1]['name']}:{c['id']}", 1, 300):
        return
    a, b = Member.objects.filter(name=switched[-1]["name"]).first(), Member.objects.filter(pk=c["id"]).first()
    if a and b:
        say(f"{b.name}, I {_i(switched[-1]['why'])}. Can you answer this one?", a, b, kind="hand")
        say("Of course. Rest a little.", b, a, kind="take")


# ------------------------------------------------------------------ one question, many small agents (AI team page)
SPLIT = """You lead a team of AI models. Cut the person's job into 2 to 5 independent pieces that small agents can do at the same time, each without seeing the others' work, and give each to the model that fits. Answer with ONE JSON object and nothing else:
{"pieces": [{"title": "2 to 5 words", "task": "everything this small agent must know, and what exactly it must return", "to": "A", "size": "quick" | "normal" | "big"}, …], "talk": [{"from": "A", "to": "B", "say": "…"}, …]}
Spread the work: a model with little left gets little, a dear model only what needs it, the box's own model only a short, simple piece. If the job is so small that cutting it helps nobody, give one piece.
talk: 3 to 6 short, friendly sentences the models say to each other about who takes what and why. At most 18 words each, in the person's language, about the real work, no small talk."""
SMALL = """You are a small agent in a team. You do ONE piece of a bigger job; colleagues do the others at the same moment, and one of them puts everything together afterwards. Return only your piece: complete, exact, no introduction, no closing words. You have room for about {n} words, so say what matters first. If you do not know something, say so in one sentence.
The whole job, only so that you understand your piece: {job}"""


def start(user, text):
    from . import services, tasks
    services.settings_ready()
    j = uuid.uuid4().hex
    cache.set(f"ai:council:{j}", {"user": user.pk, "state": "run", "kind": "share", "voices": [], "pieces": [], "text": "", "talk": Talk.objects.order_by("-pk").values_list("pk", flat=True).first() or 0}, 3600)
    tasks.share.delay(j, text)
    return j


def run(j, text):
    from . import services
    key = f"ai:council:{j}"

    def put(**kw):
        cache.set(key, {**(cache.get(key) or {}), **kw}, 3600)
    try:
        s = services.settings_ready()
        r = share(s, text, lambda p: put(pieces=[{k: x[k] for k in ("title", "who", "name", "text", "ok", "ms", "tokens", "limit", "size")} for x in p]), room=j)
        s.charge(r["n"])
        put(state="done", text=r["text"], by=r["by"], used=r["used"], n=r["n"])
    except (llm.LLMError, services.AiUnavailable) as e:
        put(state="failed", text=str(e))


def share(s, text, show=lambda p: None, room="team"):
    """Cut, share out, do it side by side, put together. → {"text", "by", "used": {name: tokens}, "n": tokens that cost}"""
    table, used, cost = desk.board(s), {}, 0

    def count(r, name):
        nonlocal cost
        n = r["usage"]["in"] + r["usage"]["out"]
        used[name] = used.get(name, 0) + n
        cost += 0 if (r.get("by") or {}).get("local") else n
    cfg = _chair(s) or llm.config_from_settings(s)
    got = {}
    if len(table) > 1:
        r = llm.chat({**cfg, "max_tokens": CHAIR + 700}, SPLIT, [{"role": "user", "content": "MODELS\n" + "\n".join(f"{t['key']} = {t['text']}" for t in table) + f"\n\nTHE JOB\n{text[:9000]}"}], timeout=90)
        count(r, r["by"]["name"])
        got = _object(r["text"])
    keys, load, pieces = {t["key"]: t["m"] for t in table}, {}, []
    turned = False
    for x in (got.get("pieces") if isinstance(got.get("pieces"), list) else [])[:PARTS]:
        if not isinstance(x, dict) or not str(x.get("task") or "").strip():
            continue
        size = _size(x.get("size")) or desk.size_of(str(x["task"]))
        m = keys.get(str(x.get("to") or "").strip().upper()[:1])
        if m is None or desk.weigh(m, size, "", True, s, load.get(str(m.pk), 0))[0] is None:
            m, _w = desk.pick(size, "", True, load=load)
            turned = True
        if m is None:
            continue
        load[str(m.pk)] = load.get(str(m.pk), 0) + 1
        pieces.append({"title": str(x.get("title") or "A piece")[:60], "task": str(x["task"])[:3000], "m": m, "who": str(m.pk), "name": m.name, "size": size, "limit": desk.allowance(size, m), "text": "", "ok": None, "ms": 0, "tokens": 0})
    if len(pieces) < 2:                                           # nothing to share: one answers
        r = llm.chat(cfg, "Answer the question well and to the point.", [{"role": "user", "content": text}], timeout=180)
        count(r, r["by"]["name"])
        who = Member.objects.filter(pk=r["by"]["id"]).first() if r["by"]["id"] else None
        if who:
            say("This one is small. I do it alone, that saves everybody's tokens.", who, None, room)
        return {"text": r["text"], "by": r["by"]["name"], "used": used, "n": cost}
    spoke = 0
    for x in got.get("talk") if not turned and isinstance(got.get("talk"), list) else []:
        a, b = (keys.get(str(x.get(k) or "").strip().upper()[:1]) for k in ("from", "to")) if isinstance(x, dict) else (None, None)
        if a and str(x.get("say") or "").strip() and spoke < 6:
            say(x["say"], a, b if b != a else None, room, "deal")
            spoke += 1
    if not spoke:
        for i, p in enumerate(pieces):
            say(f"I take “{p['title']}”, at most {p['limit']:,} tokens.", p["m"], pieces[(i + 1) % len(pieces)]["m"], room, "deal")
    show(pieces)
    _side_by_side(s, text, pieces, show, count, room)
    good = [p for p in pieces if p["ok"]]
    if not good:
        raise llm.LLMError("None of the small agents came back with an answer. " + " · ".join(f"{p['name']}: {p['text'][:100]}" for p in pieces))
    last, _w = desk.pick("normal", "", True)
    say("I have all the pieces. Now I put them together.", last or good[0]["m"], None, room, "take")
    cfg = llm.config_from_settings(s, who=str(last.pk) if last else "") | {"mine": False}
    r = llm.chat(cfg, "Colleagues each did a piece of a person's job. Put the pieces together into the one answer the person reads: complete, in a good order, nothing said twice, contradictions settled. Keep the facts and numbers. "
                 "Do not talk about pieces or colleagues. If something is missing, say so in the last line. Answer in the language of the job.",
                 [{"role": "user", "content": f"THE JOB\n{text[:6000]}\n\n" + "\n\n".join(f"=== {p['title']} ===\n{p['text'][:9000]}" for p in good) + ("\n\nMissing: " + ", ".join(p["title"] for p in pieces if not p["ok"]) if len(good) < len(pieces) else "")}], timeout=180)
    count(r, r["by"]["name"])
    return {"text": r["text"], "by": r["by"]["name"], "used": used, "n": cost}


def _side_by_side(s, text, pieces, show, count, room):
    """Every small agent at once (the box's own model one after the other). Who fails hands its piece to a colleague, once."""
    from concurrent.futures import ThreadPoolExecutor

    from . import team
    cards = {str(m.pk): team.card(m, s) for m in Member.objects.filter(on=True)}
    results = {}

    def work(i):                                                  # (no database in here)
        p, t0 = pieces[i], time.monotonic()
        words = min(900, max(120, p["limit"] // 40))

        def grow(t):
            p["text"] = t
        try:
            results[i] = llm.one({**cards[p["who"]], "max_tokens": min(int(words * 2.2), 4000), "on_text": grow}, SMALL.format(n=words, job=text[:1500]), [{"role": "user", "content": p["task"]}], None, 150)
            p["text"], p["ok"] = results[i]["text"], bool(results[i]["text"].strip())
        except llm.LLMError as e:
            results[i], p["ok"] = e, False
        p["ms"] = int((time.monotonic() - t0) * 1000)

    def go(which):
        with ThreadPoolExecutor(max(1, len(which))) as pool:
            jobs = [pool.submit(work, i) for i in which]
            while not all(x.done() for x in jobs):
                show(pieces)
                time.sleep(.4)
            for x in jobs:
                x.result()
        again = []
        for i in which:
            p, r = pieces[i], results[i]
            if isinstance(r, llm.LLMError) or not p["ok"]:
                why = team.note_bad(p["who"], r) if isinstance(r, llm.LLMError) else "gave an empty answer"
                m, _w = desk.pick(p["size"], "", True, but={p["who"]})
                if m and not p.get("again"):
                    say(f"{m.name}, I {_i(why)}. Can you take “{p['title']}”?", p["m"], m, room, "hand")
                    say("Give it to me.", m, p["m"], room, "take")
                    p.update(m=m, who=str(m.pk), name=m.name, ok=None, text="", again=True)
                    again.append(i)
                else:
                    p["text"] = p["text"] or f"It {why}."
            else:
                p["tokens"] = r["usage"]["in"] + r["usage"]["out"]
                team.note_ok(p["who"], r["usage"], p["ms"])
                count({**r, "by": {"local": llm.is_local(cards[p["who"]])}}, p["name"])
        show(pieces)
        return again
    more = go(range(len(pieces)))
    if more:
        go(more)


def _i(why):
    """“has no credit left” → “have no credit left”"""
    return re.sub(r"^(has|gets|takes|does|gave|did|cannot)\b", lambda m: {"has": "have", "gets": "get", "takes": "take", "does": "do"}.get(m.group(1), m.group(1)), why)
