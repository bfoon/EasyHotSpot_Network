"""The AI pen that somebody holds: "Summarize", "Correct the English", "Suggest notes", "Find actions", "Write it all".

It never writes into the minutes by itself. It lays a draft beside them: the person keeps it, keeps a part, throws it away, or says what should
be different ("make it better", "shorter", any words of their own), and it writes the next one. What was kept can be taken back with one press.
Without an AI the rules do a small part of it: they tidy the words, find promises, and pick the sentences that say most."""
import re
import secrets
from collections import Counter
from urllib.parse import urlparse

from django.core.cache import cache
from django.http import Http404
from django.utils import timezone

from apps.files.services.ops import OpError

from . import crew, plain, room
from . import write as pen
from .models import Meeting, Promise

WHAT = ("summary", "english", "notes", "actions", "all", "one")
HOW = {
    "better": "The person is not happy with it. Write a clearly better one, not the same in other words: more concrete, with the names, numbers and dates that matter, the most important thing first, no empty phrases.",
    "shorter": "Make it much shorter: only what somebody must know.",
    "longer": "Make it longer: who said what, the reasons, and what was weighed against it.",
    "simpler": "Use simple, everyday words and short sentences.",
    "formal": "Make it formal, as in the official minutes of an organisation.",
}
KEEP_S = 6 * 3600
DAY = 150                                                             # drafts of one person in a day
NOISE = re.compile(r"(?:(?<=^)|(?<=[\s,]))(?:u+[hm]+|e+r+m*|h+m+|euh+|mm+)\b[,.]?\s*", re.I)
AGAIN = re.compile(r"\b(\w+(?:'\w+)?)(?:,?\s+\1\b)+", re.I)

ROLE = "You help the secretary of a meeting. Speech recognition wrote down what was said and makes mistakes: understand what was meant. Never make anything up, and leave out what makes no sense. "
ITEMS = '{"kind": "point|decision|action|question", "topic": "subject, for a point", "text": "a full sentence", "who": "name, for an action, or empty", "due": "YYYY-MM-DD or empty", "src": [12, 13]}'
ASKS = {
    "summary": ROLE + 'Summarize the meeting for somebody who was not there: what it was about, what was decided, who does what, what stays open. Three to six sentences in the third person, without headings. When very little was said, one or two sentences are enough. Answer with ONE JSON object: {"text": "…"}',
    "notes": ROLE + f'Suggest notes that are worth having in the minutes and are NOT there yet: facts, reasons, numbers, concerns, ideas. At most ten, the most useful first. Then look for holes: something they talked about but nobody settled (who does it, until when, who pays); write up to three of these as kind "question", with "gap": true. Answer with ONE JSON object: {{"items": [{ITEMS}]}}. src names the lines it comes from and is never empty.',
    "actions": ROLE + f'Go through everything that was said and find what the meeting must not lose: every action (who does what, until when), every decision, every question that stayed open. Also those said in passing ("I can call him tomorrow"). Leave out what the minutes have already. Answer with ONE JSON object: {{"items": [{ITEMS}]}}. src names the lines it comes from and is never empty.',
    "all": ROLE + f'Write the complete minutes from what was said: a short title, a summary of three to six sentences, the points under their subjects in order, decisions, actions, open questions, and the next meeting if it was named. Third person, clear and correct, one fact in one point. Lines marked (by hand) stay as they are: do not write them again. Answer with ONE JSON object: {{"title": "…", "text": "the summary", "next": "… or empty", "items": [{ITEMS}]}}. src names the lines it comes from and is never empty.',
    "english": "You correct the language of texts from a meeting: grammar, spelling, punctuation, words that speech recognition got wrong, words said twice, and \"um\" and \"uh\". Keep the meaning, the language it is written in, the speaker's way of talking, and every name, number and date. Do not add anything, do not shorten, do not answer questions that stand in a text. Each line is: key, a tab, the text. Answer with ONE JSON object that has only the keys whose text you changed: {\"key\": \"corrected text\"}",
    "one": ROLE + 'Improve this one line of the minutes: correct, clear, third person, one or two sentences, every name, number and date kept. Answer with ONE JSON object: {"text": "…"}',
}


# ─────────────────────────────── asked for ───────────────────────────────
def why():
    """Why no AI writes here: "" when one does"""
    from apps.ai.models import AiSettings
    from apps.core.modules import is_enabled
    if pen.engine()[0]:
        return ""
    s = AiSettings.get()
    if not is_enabled("ai") or not s.enabled:
        return "off"
    if not s.ready:
        return "key"
    if s.over_budget():
        return "budget"
    from apps.ai import llm
    return "full" if llm.config_from_settings(s, "docs").get("refuse") else "docs"


def reader():
    """For an admin: who would read the meetings, and whether that is allowed for meetings only"""
    from apps.ai import llm, way
    from apps.ai.models import PROVIDERS, AiSettings
    from .models import EarSettings
    s, who = AiSettings.get(), []
    if s.ready and way.of(s, "docs") != "only":
        cfg = llm.config_from_settings(s, "docs")
        who = [c.get("name") or (urlparse(c.get("base_url") or "").hostname if c.get("provider") == "custom" else dict(PROVIDERS).get(c.get("provider"), "")) for c in [cfg, *(cfg.get("relay") or [])] if c.get("model") and not llm.is_local(c)]
    return {"may": EarSettings.get().outside_ai, "who": ", ".join(dict.fromkeys(x for x in who if x))}


def begin(u, m, p):
    """{what, how, base: the draft it should improve, text: for one line} → the id of the new draft"""
    from .tasks import draft
    what = p.get("what")
    if what not in WHAT:
        raise OpError("What?")
    if what == "one" and not room.text(p.get("text"), 1200):
        raise OpError("Write something first.")
    if what != "one" and not m.lines.filter(gone=False).exclude(text_enc="").exists() and not (m.data.get("topics") or m.data.get("decisions")):
        raise OpError("Nothing was said yet." if not m.data.get("wiped") else "What was said is deleted, so there is nothing to read.")
    day = f"meet:draft:{u.pk}:{timezone.localdate():%Y%m%d}"
    cache.add(day, 0, 90000)
    if cache.incr(day) > DAY:
        raise OpError("That is enough for today. Go on tomorrow.")
    tid = secrets.token_hex(10)
    cache.set(_k(tid), {"u": u.pk, "m": str(m.pk), "what": what, "state": "wait", "cut": m.data.get("cut", 0), "nos": m.nos}, KEEP_S)
    draft.delay(tid, {"what": what, "how": room.text(p.get("how"), 600), "base": str(p.get("base") or "")[:40], "text": room.text(p.get("text"), 1200)})
    return tid


def _k(tid):
    return f"meet:d:{str(tid)[:40]}"


def look(u, m, tid):
    d = cache.get(_k(tid))
    if not d or d["u"] != u.pk or d["m"] != str(m.pk) or d.get("cut", 0) != m.data.get("cut", 0):
        raise Http404("That draft is gone. Ask for a new one.")
    return d


def told(u, m, tid):
    return {k: v for k, v in look(u, m, tid).items() if k not in ("u", "m", "cut", "nos", "mid")}


# ─────────────────────────────── written ───────────────────────────────
def work(tid, p):
    d = cache.get(_k(tid))
    m = Meeting.objects.filter(pk=d["m"]).first() if d else None
    if m is None:
        return

    def put(**k):
        cache.set(_k(tid), {**d, **k}, KEEP_S)
    base = cache.get(_k(p["base"])) if p.get("base") else None
    if base and (base["u"] != d["u"] or base["m"] != d["m"] or base.get("state") != "done"):
        base = None
    size = {"one": "quick", "summary": "quick", "all": "big"}.get(p["what"], "normal")
    try:                                                               # "make it better": a colleague looks at it with fresh eyes
        with crew.lend("draft", m, size, [base["mid"]] if base and base.get("mid") and p.get("how") == "better" else ()) as (cfg, where):
            if cfg:
                x = cfg["agent"].loan
                put(state="wait", who=x.name, fur=x.fur)
                r = {**_ai(m, p, cfg, where, base, lambda a, b: put(state="wait", step=[a, b], who=x.name, fur=x.fur)), "by": "ai"}
                x = cfg["agent"].loan
                r.update(who=x.name, fur=x.fur, mid=x.member)
            else:
                r = {**_rules(m, p), "by": "rules", "why": why()}
    except OpError as e:
        return put(state="bad", error=str(e))
    except Exception as e:                                             # noqa: BLE001 — what went wrong belongs on the screen
        pen.log.warning("draft for %s: %s", d["m"], e)
        if isinstance(e, ValueError):
            return put(state="bad", error="The AI answered with something nobody can read. Press again.")
        return put(state="bad", error=f"The AI did not answer: {str(e)[:200]}")
    put(state="done", how=p.get("how", ""), **r)


def _ai(m, p, cfg, where, base, step):
    what, how = p["what"], HOW.get(p.get("how"), p.get("how") or "")
    if what == "english":
        return {"fixes": _correct(m, cfg, where, how, step)}
    most = 5000 if where == "box" else 120000
    lines = [x for x in m.lines.filter(gone=False) if x.text or x.mark]
    said = pen._said(m, lines)
    if len(said) > most:
        said = f"{said[:most // 3]}\n(a part in the middle is left out here; the minutes have it)\n{said[-most * 2 // 3:]}"
    if what == "one":
        ask = f"{pen._frame(m)}\n=====\n{p['text']}\n====="
    else:
        ask = f"{pen._frame(m)}\n\nThe minutes as they stand:\n{pen._draft(m, 2500 if where == 'box' else 20000) or '(nothing yet)'}\n\n=====\n{said}\n====="
    if base:
        ask += f"\n\nYour answer before:\n{_again(base)}"
    if how:
        ask += f"\n\nWhat the person wants different: {how}" if base else f"\n\nWhat the person wants: {how}"
    a = pen.parse(pen._ask(cfg, ASKS[what], ask, {"all": 2400 if where == "box" else 7000, "summary": 900, "one": 500}.get(what, 2000), .55 if base else .25))
    out = {}
    if what in ("summary", "one", "all"):
        out["text"] = room.text(a.get("text"), 4000)
        if not out["text"] and what != "all":
            raise ValueError("no text")
    if what == "all":
        out["title"], out["next"] = room.words(a.get("title"), 160), room.text(a.get("next"), 400)
    if what in ("notes", "actions", "all"):
        out["items"] = _items(m, a.get("items"), what)
        if what == "all" and not out["items"] and not out["text"]:
            raise ValueError("nothing")
    return out


def _again(b):
    rows = [b["text"]] if b.get("text") else []
    return "\n".join(rows + [f"- {x['kind']}: {x.get('who') + ': ' if x.get('who') else ''}{x['text']}" for x in b.get("items") or []])[:8000]


def _items(m, rows, what):
    """Only what rests on lines of this meeting, and stands nowhere yet"""
    d = m.data
    gone = set(m.lines.filter(gone=True).values_list("no", flat=True))
    have = [] if what == "all" else [x["text"] for t in d.get("topics") or [] for x in t["points"]] + [x["text"] for k in room.LISTS for x in d.get(k) or []] + [x.text for x in m.promises.all()]
    if what == "all":                                                 # only what people wrote themselves
        have = [x["text"] for t in d.get("topics") or [] for x in t["points"] if x.get("hand")] + [x["text"] for k in room.LISTS for x in d.get(k) or [] if x.get("hand")] + [x.text for x in m.promises.all() if x.hand or x.task_id or x.done]
    out, today = [], timezone.localdate(m.began or timezone.now())
    for a in pen._list(rows):
        x = pen._clean(a, m.nos, gone, 900)
        k = a.get("kind") if a.get("kind") in ("point", "decision", "action", "question") else "point"
        if not x or any(pen._same(x["text"], t) for t in have):
            continue
        have.append(x["text"])
        x["kind"] = k
        if k == "point":
            x["topic"] = room.words(a.get("topic"), 160)
        if k == "action":
            x["who"] = room.who(m, a.get("who") if isinstance(a.get("who"), str) else "")[0]
            x["due"] = str(pen.day(a.get("due"), today) or plain.due(x["text"], today) or "")
        if k == "question" and a.get("gap"):
            x["gap"] = True
        out.append(x)
    return out[:80]


def _texts(m):
    """Every text of the meeting with its key: the minutes first, then what was said"""
    d, out = m.data, []
    if d.get("summary"):
        out.append(("s", d["summary"]))
    for t in d.get("topics") or []:
        out += [("i" + x["id"], x["text"]) for x in t["points"]]
    for k in room.LISTS:
        out += [("i" + x["id"], x["text"]) for x in d.get(k) or []]
    out += [("p" + str(x.pk), x.text) for x in m.promises.all()]
    out += [(f"l{x.no}", x.text) for x in m.lines.filter(gone=False) if x.text]
    return out


def _fix(key, old, new):
    return {"key": key, "old": old, "new": new}


def _correct(m, cfg, where, how, step):
    rows, packs, size = _texts(m), [[]], 0
    for k, t in rows:
        t = " ".join(t.split())
        if packs[-1] and size + len(t) > (1400 if where == "box" else 6000):
            packs.append([])
            size = 0
        packs[-1].append((k, t))
        size += len(t) + 12
    packs, out = packs[:12 if where == "box" else 40], []
    for i, pack in enumerate(packs):
        step(i, len(packs))
        names = {str(n): k for n, (k, _t) in enumerate(pack, 1)}
        ask = f"{pen._frame(m)}{chr(10) + 'What the person wants: ' + how if how else ''}\n=====\n" + "\n".join(f"{n}\t{t}" for n, (_k2, t) in enumerate(pack, 1)) + "\n====="
        a = pen.parse(pen._ask(cfg, ASKS["english"], ask, 1600 if where == "box" else 5000, .1))
        old = dict(pack)
        for n, t in a.items():
            k, new = names.get(str(n).strip()), room.text(t, 4000) if isinstance(t, str) else ""
            if k and _honest(old[k], new):
                out.append(_fix(k, old[k], new))
    return out


def _honest(old, new):
    """A correction, not another text: about as long, and with the same numbers"""
    if not new or new == old or len(new) > len(old) * 1.9 + 30:
        return False
    was = tidy(old)
    return len(new) >= len(was) * .45 and sorted(re.findall(r"\d+", old)) == sorted(re.findall(r"\d+", new))


# ─────────────────────────────── without an AI ───────────────────────────────
def tidy(t):
    """Without um and uh, and without words that came out twice"""
    t = NOISE.sub("", t)
    t = AGAIN.sub(lambda m: m[0] if m[1].lower() in ("had", "that", "very", "no", "yes", "ha") or m[1].isdigit() else m[1], t)
    t = re.sub(r"\bi\b(?=[ '’])", "I", re.sub(r"\s+([,.!?])", r"\1", " ".join(t.split())))
    return t.strip(" ,")


def _proper(t):
    t = tidy(t)
    return t[:1].upper() + t[1:] + ("" if not t or t[-1] in ".!?…:" else ".")


def _rules(m, p):
    what, name = p["what"], room.names(m)
    lines = [x for x in m.lines.filter(gone=False) if x.text or x.mark]
    if what == "one":
        return {"text": _proper(p["text"])}
    if what == "english":
        out = []
        for k, t in _texts(m):
            new = tidy(t) if k[0] == "l" else _proper(t)
            if new and new != t:
                out.append(_fix(k, t, new))
        return {"fixes": out}
    typed = [x for x in lines if x.kind == "typed" and not x.mark]
    for x in typed:
        x.kind = "heard"                                               # somebody asks for it now, so what was typed is searched too
    f = pen._plain(m, lines)
    rows = [{"kind": "decision", **x} for x in f["decisions"]] + [{"kind": "action", **x} for x in f["actions"]] + [{"kind": "question", **x} for x in f["questions"]]
    best = _best(lines, 4 if what == "summary" else 8)
    if what in ("notes", "all"):
        used = {n for x in rows for n in x["src"]}
        if what == "all":                                              # nothing that somebody typed gets lost
            best = sorted({x.no: x for x in [*best, *typed]}.values(), key=lambda x: x.no)
        best = [x for x in best if x.no not in used]
        rows += [{"kind": "point", "topic": "", "text": _proper(x.text), "src": [x.no]} for x in best]
    out = {"items": _items(m, [{**x, "text": _proper(x["text"])} for x in rows], what)} if what != "summary" else {}
    if what in ("summary", "all"):
        d = m.data
        first = [x["text"] for x in d.get("decisions") or []][:2]
        many, said, last = len({name(x) for x in lines if name(x)}) > 1, [], ""
        for x in _best(lines, 4):
            who = name(x) if many else ""
            said.append(f"{who}: {_proper(x.text)}" if who and who != last else _proper(x.text))
            last = who
        out["text"] = " ".join(first + said) or "Very little was said."
    return out


def _best(lines, n):
    """The lines that say most: long enough, with the words that come again and again in this meeting"""
    w = {x.no: [y for y in re.findall(r"[^\W\d_]{4,}", tidy(x.text).lower())] for x in lines}
    c = Counter(y for v in w.values() for y in set(v))
    good = [x for x in lines if len(w[x.no]) >= 4 and not x.text.endswith("?")]
    top = sorted(good, key=lambda x: -(sum(c[y] for y in set(w[x.no])) / len(w[x.no]) ** .5 + (2 if x.mark else 0) + (1 if re.search(r"\d", x.text) else 0)))[:n]
    return sorted(top, key=lambda x: x.no)


# ─────────────────────────────── kept, or taken back ───────────────────────────────
MINE = ("summary", "topics", "decisions", "questions", "next", "hand")


def keep(u, m, tid, p):
    """{pick: numbers of what should stay (none: everything), text: the summary as the person changed it}"""
    r = look(u, m, tid)
    if r.get("state") != "done" or r["what"] == "one":
        raise OpError("That draft is not ready.")
    rows = r.get("fixes") if r["what"] == "english" else r.get("items") or []
    pick = p.get("pick")
    if isinstance(pick, list):
        pick = {int(x) for x in pick if str(x).isdigit()}
        rows = [x for i, x in enumerate(rows) if i in pick]
    gone = set(m.lines.filter(gone=True).values_list("no", flat=True))
    rows = [x for x in rows if not x.get("src") or set(x["src"]) - gone]
    with room.change(m.pk) as m:
        d = m.d
        was = {"what": r["what"], "title": m.title, "data": {k: d[k] for k in MINE if k in d}, "lines": {}, "promises": [], "made": []}
        import copy
        was["data"] = copy.deepcopy(was["data"])
        n = 0
        if r["what"] == "english":
            n = _write_fixes(m, rows, was)
        else:
            if r["what"] == "all":
                was["promises"] = [_row(x) for x in m.promises.filter(hand=False, task=None, done=None)]
                _clear(m)
            t = room.text(p.get("text") if isinstance(p.get("text"), str) else r.get("text"), 4000)
            if r["what"] in ("summary", "all") and t and p.get("text") != "":
                d["summary"] = t
                d.setdefault("hand", {})["summary"] = True
                n += 1
            if r["what"] == "all":
                if r.get("title") and p.get("title") is not False and re.match(r"Meeting, ", m.title):        # the name "Begin now" gave it
                    m.title = r["title"]
                if r.get("next"):
                    d["next"] = r["next"]
            n += _write_items(m, rows, was)
            if r["what"] == "all" and r.get("by") == "ai":
                d["by"], d["note"] = "ai", ""
                m.upto = max(m.upto, r.get("nos", 0))
        if not n:
            raise OpError("Choose something first.")
        d["undo"] = was
    return n


def _row(x):
    return {"text": x.text, "who": x.who, "user": x.user_id, "due": str(x.due or ""), "src": x.src, "hand": x.hand}


def _clear(m):
    """What the machine wrote before makes room; what people wrote or passed on stays"""
    d = m.d
    for t in d.get("topics") or []:
        t["points"] = [x for x in t["points"] if x.get("hand")]
    d["topics"] = [t for t in d.get("topics") or [] if t["points"]]
    for k in room.LISTS:
        d[k] = [x for x in d.get(k) or [] if x.get("hand") or x.get("answer")]
    m.promises.filter(hand=False, task=None, done=None).delete()


def _write_items(m, rows, was):
    d = m.d
    for x in rows:
        if x["kind"] == "action":
            y = pen.promise(m, x, x)
            was["made"].append(str(y.pk))
            continue
        row = {"id": room.key(), "text": x["text"], "src": x["src"]}
        if x["kind"] == "point":
            pen._topic(d, x.get("topic") or "Notes")["points"].append(row)
        else:
            d.setdefault({"decision": "decisions", "question": "questions"}[x["kind"]], []).append(row)
    d["topics"] = pen.sort(d)
    return len(rows)


def _write_fixes(m, rows, was):
    d, by, n = m.d, {x["key"]: x for x in rows}, 0
    if "s" in by and d.get("summary") == by["s"]["old"]:
        d["summary"] = by["s"]["new"]
        n += 1
    for x in [x for t in d.get("topics") or [] for x in t["points"]] + [x for k in room.LISTS for x in d.get(k) or []]:
        f = by.get("i" + x["id"])
        if f and " ".join(x["text"].split()) == f["old"]:
            x["text"] = f["new"]
            n += 1
    for x in m.promises.all():
        f = by.get("p" + str(x.pk))
        if f and " ".join(x.text.split()) == f["old"]:
            was["lines"]["p" + str(x.pk)] = x.text
            x.text = f["new"]
            x.save()
            n += 1
    for x in m.lines.filter(no__in=[int(k[1:]) for k in by if k[0] == "l"], gone=False):
        f = by[f"l{x.no}"]
        if " ".join(x.text.split()) == f["old"]:                       # nobody changed it meanwhile
            was["lines"][f"l{x.no}"] = x.text
            x.text, x.rev = f["new"], m.rev
            x.save()
            n += 1
    return n


def undo(m):
    """Called inside change(): as it was before the last draft was kept"""
    was = m.d.pop("undo", None)
    if not was:
        raise OpError("There is nothing to take back.")
    for k in MINE:
        m.d.pop(k, None)
    m.d.update(was["data"])
    m.title = was["title"]
    m.promises.filter(pk__in=was["made"], task=None).delete()
    for x in was["promises"]:
        y = Promise(meeting=m, who=x["who"], user_id=x["user"], due=room._date(x["due"]), src=x["src"], hand=x["hand"])
        y.text = x["text"]
        y.save()
    for x in m.promises.all():
        if "p" + str(x.pk) in was["lines"]:
            x.text = was["lines"]["p" + str(x.pk)]
            x.save()
    for x in m.lines.filter(no__in=[int(k[1:]) for k in was["lines"] if k[0] == "l"], gone=False):
        x.text, x.rev = was["lines"][f"l{x.no}"], m.rev
        x.save()
