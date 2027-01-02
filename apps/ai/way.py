"""Which way a question goes: to the AI on this box, or to one outside. The owner chooses, once for everything and once
for documents, by pressing a door on /ai/way/ or by just saying it to Easy, in Ask the AI or in the terminal.

* "outside": an outside AI first; the box helps when none of them can.
* "box": the box first; an outside AI helps when the box cannot, or when it would need longer than the owner's patience.
* "only": only the box. Nothing is sent to an outside AI, whatever else is set.
* "": nobody has chosen. The order of the AI team decides, and documents ask the box first (as it always was).

"Only" for everything is AiSettings.local_only. Every place that picks a model asks of(), front() or settle(), so there is
one promise and one place that keeps it. Closing works at once; opening a closed door asks first."""
import re

from django.core.cache import cache

from . import llm, local

BOX = "http://127.0.0.1:11434/v1"
BOSS = ("superadmin", "admin")
SIGNS = 3.6                                                        # characters in a token, more or less
NAMES = {"outside": "an outside AI first", "box": "the box's own AI first", "only": "only the box's own AI"}
# what people ask for: key, name, tokens to read, tokens to write
JOBS = [("answer", "A short answer", 1200, 160), ("letter", "A one-page letter", 700, 480), ("pages", "Five pages, summed up", 3600, 320), ("meeting", "Minutes of a one-hour meeting", 13000, 1100)]


# ------------------------------------------------------------------ the choice
def of(s, job="chat"):
    """→ "outside" | "box" | "only" | "" """
    if s.local_only:
        return "only"
    return (s.docs_first or s.first) if job == "docs" else s.first


def front(s, job="chat", size=None):
    """Who goes first: "outside" | "box" | "only" | "". size: how big the piece is; the box steps back when it would take too long."""
    w = of(s, job)
    if w == "box" and size:
        from .desk import SIZES
        a, b, _all = SIZES[size]
        if slow(s, a, b):
            return "outside"
    return w


def box(s):
    return {"provider": "ollama", "base_url": BOX, "model": s.local_chat_model, "api_key": ""}


def need(read, write, model=""):
    """Seconds the box needs to read and write so many tokens"""
    r = speed(model)
    return read / max(.1, r["read"]) + write / max(.1, r["write"])


def speed(model=""):
    """Tokens a second on this box: as measured, or a guess from its cores and the size of the model."""
    r = local.rates(model)
    if not r["known"] and model:
        k = max(.3, min(2.5, 1.4 / max(.1, (local.info(model) or {}).get("size") or 1.4)))
        r = {**r, "read": r["read"] * k, "write": r["write"] * k}
    return r


def slow(s, read, write):
    """Would the box need longer than the owner wants to wait?"""
    return bool(s.patience) and need(read, write, s.local_chat_model) > s.patience


def opens(cfg, s, job="chat"):
    """The box goes first and may hand over to an outside AI: only when the owner chose that. (When somebody asked for the box by
    name, or nobody chose, what was meant for the box stays there.)"""
    if of(s, job) in ("box", "outside") and not (cfg.get("mine") and llm.is_local(cfg)):
        return {**cfg, "open": True, "patience": s.patience if of(s, job) == "box" else 0}
    return cfg


def settle(cfg, s, job="chat", size="normal"):
    """opens(), and the box steps back at once from a piece it would sit on for too long."""
    cfg = opens(cfg, s, job)
    if cfg.get("open") and llm.is_local(cfg) and front(s, job, size) == "outside":
        cfg = back(cfg)
    return cfg


def back(cfg):
    """The same row, those outside first"""
    row = [{k: v for k, v in cfg.items() if k != "relay"}, *[{**cfg, **x} for x in cfg.get("relay") or []]]
    row.sort(key=llm.is_local)
    return {**row[0], "relay": [{k: v for k, v in x.items() if k != "relay"} for x in row[1:]]}


def late(cfg, crew, system, messages):
    """team.relay: now the real question is known. Too long for the box? Then those outside go first."""
    if not cfg.get("open") or not cfg.get("patience") or not llm.is_local(crew[0]) or all(llm.is_local(c) for c in crew):
        return crew
    n = (len(system) + sum(len(str(m.get("content") or "")) for m in messages)) / SIGNS
    if need(n, min(int(cfg.get("max_tokens") or 500), 500), crew[0].get("model") or "") <= cfg["patience"]:
        return crew
    return sorted(crew, key=llm.is_local)


# ------------------------------------------------------------------ choosing
class Cannot(ValueError):
    """Why this choice makes no sense now, and where to put it right"""
    def __init__(self, text, link=None):
        super().__init__(text)
        self.link = link


def outside(s=None):
    """The outside models that could answer: their names"""
    from .models import Member
    from .team import adopt
    adopt()
    return [m.name for m in Member.objects.filter(on=True) if not llm.is_local({"provider": m.provider, "base_url": m.endpoint}) and (m.api_key_enc or m.provider == "custom")]


def sync(s, old=None):
    """The box is one of the team, at the end of the row, with the model it uses now."""
    from django.db.models import Max

    from .models import Member
    from .team import adopt
    adopt()
    mine = [m for m in Member.objects.filter(provider="ollama") if "127.0.0.1" in m.endpoint or "localhost" in m.endpoint]
    if not s.local_chat_model:
        return
    if not mine:
        if of(s) in ("box", "outside") or of(s, "docs") in ("box", "outside"):
            Member.objects.create(name="The box", provider="ollama", model=s.local_chat_model, order=(Member.objects.aggregate(x=Max("order"))["x"] or 0) + 1, fur="mint")
        return
    for m in mine:
        if m.model == old or not m.model:
            Member.objects.filter(pk=m.pk).update(model=s.local_chat_model)


def now(s, what="all"):
    """What is true today, in one word (also when nobody chose): documents are closed until somebody lets an outside AI read them."""
    if what == "docs":
        return "only" if s.local_only or s.docs_first == "only" or not s.allow_cloud_docs else of(s, "docs") or "box"
    if of(s):
        return of(s)
    from .models import Member
    first = Member.objects.filter(on=True).first()
    return "box" if (llm.is_local({"provider": first.provider, "base_url": first.endpoint}) if first else s.is_local) else "outside"


def risky(s, what, way):
    """Does this open a door that is closed? Then it is asked first."""
    return way != "only" and now(s, what) == "only"


def choose(what, way, who=None):
    """Writes the choice down. → AiSettings, or Cannot"""
    from apps.core.models import audit

    from .models import AiSettings
    s = AiSettings.get()
    if way not in NAMES or what not in ("all", "docs"):
        raise Cannot("There are three ways: outside first, box first, or only the box.")
    if what == "docs" and way != "only" and s.local_only:
        raise Cannot("The whole box is closed to its own AI, so documents are too. Open the box first.")
    check(way, s)
    if what == "docs":
        s.docs_first, s.allow_cloud_docs = way, way != "only"
    elif way == "only":
        s.local_only = True
        s.enabled = s.enabled or bool(s.local_chat_model)
    else:
        s.local_only, s.first = False, way
    s.save()
    sync(s)
    cache.delete_many(["buddy:local", "meet:local", "ide:local"])
    audit(who, "ai-way", s, what=what, way=way)
    return s


# ------------------------------------------------------------------ just say it
AI = r"\b(a\.?i\.?|artificial intelligence|models?|llms?|ollama|assistants?|agents?)\b"
DOCS = r"\b(documents?|docs|files|slides|presentations?|meetings?|minutes|letters|reports|papers|paperwork)\b"
IN = r"\b(local(ly)?|internal|inside|in-house|own|on-?board|offline|private|box'?s|(on|in|inside|within) (the|this|my) box)\b"
OUT = r"\b(external|outside|cloud|online|internet|remote|foreign|outsiders?)\b"
NOT = r"\b(no|not|never|don'?t|do not|stop|without|nothing|block|forbid|ban|avoid|instead of|rather than)\b"
ONLY = r"\b(only|just|exclusively|solely|nothing but|always|lock|close|seal|shut|keep|restrict|limit)\b"
FIRST = r"\b(first|prefer(red)?|before|start with|by default|mainly|priority)\b"
OPEN = r"\b(open|unlock|unseal|re-?open|allow|let|permit|may)\b"
ASK = r"^(which|what|who|where|is|are|am|does|do you|did|how|why|should|shall|could the|tell me|show me|explain)\b"
ADVICE = r"\b(advi[sc]e|recommend(ation)?|suggest|suits?|best|better|should (i|we)|slow(er)?|fast(er)?|quick(er)?|strong enough|too small|powerful enough|speed)\b"
# the words such an order is made of. More than one other word, and it is about something else ("use the local AI to write a letter")
KNOWN = set("""a an the this that my our your its it i we us me you all any every everything box boxs door ai a.i. ais model models llm llms ollama assistant assistants agent agents artificial intelligence engine service services
provider providers document documents docs doc files file slides presentation presentations meeting meetings minutes letters reports papers paperwork questions question for with of to in inside on onto within from at by as into and or then
but else if when first second only just exclusively solely nothing always never no not none don't do stop without block forbid ban avoid instead rather than more anymore local locally internal in-house own on-board onboard offline private
external outside cloud online internet remote foreign outsiders use using used set make sure switch change go back over take try ask send sent sending give keep stay stays leave lock close closed seal shut restrict limit open unlock unseal
re-open reopen allow let permit may can should help helps prefer preferred before start default mainly priority again now please up off away out be is are will work works run runs answer answers read reads reading handle handles see
touch leaves office box's everywhere too also both here""".split())
DOOR = r"(close|lock|seal|open|unlock|re-?open) (the|this|my) (box|door)( (again|up|please|now))*"


def parse(text):
    """What somebody said about this. → {"what": "all"|"docs", "way": "only"|"box"|"outside"|"open"|"state"|"advice"}, or None: it is about something else."""
    t = re.sub(r"\s+", " ", (text or "").lower().replace("’", "'")).strip(" .!")
    t = re.sub(r"^((hey |hi |ok |okay )?easy,? |please |can you |could you |i want (you )?to |i would like (you )?to |i'd like (you )?to |let'?s |you (should|must|can) |from now on,? |now )+", "", t)
    if not t or len(t.split()) > 24:
        return None
    if re.fullmatch(DOOR, t):
        return {"what": "all", "way": "only" if re.match(r"close|lock|seal", t) else "open"}
    if re.fullmatch(r"(which|what) (ai|ai model|model|assistant) (do you|does (the|this|my) box|are you|is (the|this|my) box) (use|using)\??|is (the|this|my) (box|door) (open|closed)\??", t):
        return {"what": "all", "way": "state"}
    if re.fullmatch(r"(the |my |our )?(local|internal|box's|box's own|own) (ai|ai model|model) (is|runs|works|answers|feels) (so |very |too |really |quite )*(slow|slowly)( .{0,60})?", t):
        return {"what": "all", "way": "advice"}
    ai, docs, in_, out = (re.search(r, t) for r in (AI, DOCS, IN, OUT))
    what = "docs" if docs else "all"
    keep = docs and in_ and re.search(r"\b(keep|stay|leave)\b", t) and re.search(r"\b(in|inside|on|within) (the|this|my) box\b", t)
    if not ai and not keep or not (in_ or out or re.search(r"\b(the|this|my) box\b", t)):
        return None
    if re.search(ASK, t) or t.endswith("?"):
        odd = [w for w in re.findall(r"[a-z0-9']+", t) if w not in KNOWN and not re.fullmatch(ADVICE + "|" + ASK[:-2] + r"\b|slow|fast|need|needs|choose|think|thinking|does|so|very|suit|small|big|me|does", w)]
        return {"what": what, "way": "advice" if re.search(ADVICE, t) else "state"} if len(odd) <= 1 and re.search(r"\bai\b", t) else None
    if len([w for w in re.findall(r"[a-z0-9.'-]+", t) if w.strip(".'-") not in KNOWN]) > 1:
        return None
    if re.search(r"\b(don'?t|do not|never) (close|lock|seal|open|unlock|keep)\b", t):
        return None
    no_out = re.search(NOT + r"[^,;]{0,40}?" + OUT, t) or re.search(OUT + r"[^,;]{0,25}?\b(off|away|forbidden|not allowed)\b", t)
    no_in = re.search(NOT + r"[^,;]{0,40}?" + IN, t)
    if re.search(FIRST, t) and (in_ or out) and not (no_out and not no_in):
        if in_ and out:                                            # "outside first, then the box": who is named first goes first; "…before…" says the same
            return {"what": what, "way": "box" if in_.start() < out.start() else "outside"}
        return {"what": what, "way": "box" if in_ else "outside"}
    if keep or no_out and not no_in:
        return {"what": what, "way": "only"}
    if no_in and (out or re.search(ONLY, t)):
        return {"what": what, "way": "outside"}
    if in_ and re.search(ONLY, t) and not out:
        return {"what": what, "way": "only"}
    if re.search(OPEN, t) and (out or re.search(r"\b(the|this|my) box\b", t)):
        return {"what": what, "way": "open"}
    if re.match(r"(use|switch|change|go|set)\b", t) and (in_ or out):
        return {"what": what, "way": "outside" if out and (not in_ or out.start() < in_.start()) else "box"}
    if re.search(ADVICE, t):
        return {"what": what, "way": "advice"}
    return None


YES = re.compile(r"\s*(yes|yep|yeah|ok(ay)?|sure|do it|go ahead|open it)\b[\s,.!]*(please|open it|open|do it|go ahead|i am sure|i'm sure)?[\s.!]*", re.I)


def answer(user, text):
    """One sentence from an admin. → {"text", "mood", "links", "chips", "done"} or None: not about this, or not for this person"""
    from apps.core.models import role_of

    from .models import AiSettings
    key = f"ai:way:ask:{user.pk}"
    wait = cache.get(key)
    if wait and YES.fullmatch(text or ""):
        got, sure = wait, True
    else:
        got, sure = parse(text), False
    if got is None:
        return None
    links = [["The door of the box", "/ai/way/"]]
    if role_of(user) not in BOSS:
        return {"text": "Only an administrator can choose which AI the box uses.", "mood": "calm", "links": [], "chips": []} if got["way"] not in ("state", "advice") else None
    s, what, way = AiSettings.get(), got["what"], got["way"]
    if way == "state":
        return {"text": said(s), "mood": "calm", "links": links, "chips": ["Which AI is best for this box?"]}
    if way == "advice":
        d = advice(s)
        return {"text": f"{d['title']} {d['text']}", "mood": "think", "links": links, "chips": [d["say"]] if d["say"] else []}
    if way == "open" and now(s, what) != "only":
        return {"text": ("It is open already. " if what == "all" else "They are open already. ") + said(s), "mood": "calm", "links": links, "chips": []}
    if way == "open":
        way = (s.docs_first if what == "docs" and s.docs_first != "only" else s.first) or ("outside" if not s.local_chat_model else "box" if what == "docs" else "outside" if outside(s) else "box")
    if what == "docs" and way != "only" and s.local_only:
        return {"text": "The whole box is closed to its own AI, so documents are too. Shall I open the box? Then say it again for the documents.", "mood": "think", "links": links, "chips": ["Open the box again"]}
    if risky(s, what, way) and not sure:
        try:
            check(way, s)
        except Cannot as e:
            return {"text": str(e), "mood": "worried", "links": [e.link] if e.link else links, "chips": []}
        cache.set(key, {"what": what, "way": way}, 600)
        return {"text": warn(s, what, way) + " Shall I?", "mood": "listen", "links": links, "chips": ["Yes, open it"]}
    cache.delete(key)
    try:
        s = choose(what, way, user)
    except Cannot as e:
        return {"text": str(e), "mood": "worried", "links": [e.link] if e.link else links, "chips": []}
    return {"text": done(s, what, way), "mood": "happy" if s.local_chat_model or way == "outside" else "worried", "links": links if s.local_chat_model or way != "only" else [["Put a model on the box", "/ai/local/"]], "done": True,
            "chips": ["Close this box to local AI only" if way != "only" else "Open the box again"] if what == "all" else []}


def check(way, s):
    if way == "outside" and not outside(s):
        raise Cannot("No outside AI is set up yet.", ["Add one to the AI team", "/ai/team/"])
    if way == "box" and not s.local_chat_model:
        raise Cannot("The box has no AI model of its own yet.", ["Put one on it", "/ai/local/"])


def names(s):
    got = outside(s)
    return f"{got[0]} and {len(got) - 1} more" if len(got) > 2 else " and ".join(got) or "an outside AI"


def warn(s, what, way):
    """What opening means, before it is done"""
    if what == "docs":
        return f"Now documents stay with the box's own AI. If I open that door, their words may be sent to {names(s)}" + (" whenever the box cannot, or needs too long." if way == "box" else " each time somebody asks the AI about them.")
    more = " That includes documents, as it was before you closed it." if s.allow_cloud_docs and s.docs_first != "only" else " Documents stay with the box's own AI."
    return f"The box is closed: nothing is sent to an outside AI. If I open it, questions may go to {names(s)}.{more}"


def wait_words(sec):
    return f"{max(1, round(sec))} seconds" if sec < 90 else f"{round(sec / 60)} minutes" if sec < 5400 else f"{sec / 3600:.1f} hours"


def done(s, what, way):
    """What is true now that it is done; and what it costs"""
    it = "Documents" if what == "docs" else "Everything"
    if way == "only":
        t = f"Done, the door is closed. {it} now stay{'s' if what == 'all' else ''} with the box's own AI; nothing {'of them ' if what == 'docs' else ''}is sent to an outside one."
        if not s.local_chat_model:
            return t + " But the box has no model of its own yet, so its AI is silent until you put one on it."
        sec = need(JOBS[2][2], JOBS[2][3], s.local_chat_model)
        if sec > 75:
            t += f" This box is small: five pages take it about {wait_words(sec)}. Long ones are best left for when nobody waits."
        from apps.core.modules import is_enabled
        if is_enabled("ai") and not local.running():
            t += " Its engine is not running just now; switch it on under Local AI engine."
        return t
    who = "documents" if what == "docs" else "questions"
    if way == "box":
        p = f"When it cannot, or would need more than {wait_words(s.patience)}," if s.patience else "When it cannot,"
        return f"Done. The box's own AI takes {who} first. {p} {names(s)} go{'es' if len(outside(s)) == 1 else ''} on." if outside(s) else f"Done. The box's own AI takes {who}. There is no outside AI that could help it."
    t = f"Done. {names(s)} take{'s' if len(outside(s)) == 1 else ''} {who} first" + (", and the box's own AI helps when nobody outside can." if s.local_chat_model else ".")
    return t + (" Documents still stay with the box's own AI; you can open those too." if what == "all" and now(s, "docs") == "only" else "") + (" Easy himself keeps thinking with the box's AI; that is set on his own page." if what == "all" and _easy() == "box" else "")


def _easy():
    from apps.buddy.models import BuddySettings
    return BuddySettings.get().engine


def said(s):
    a, d = now(s), now(s, "docs")
    if s.local_only:
        return "The box is closed: everything goes to its own AI" + (f" ({s.local_chat_model})." if s.local_chat_model else ", but it has no model yet.")
    return f"For questions: {NAMES[a]}. For documents: {NAMES[d]}." + ("" if s.enabled else " But the AI is switched off in AI settings.")


# ------------------------------------------------------------------ what suits this box
def pace(s, hw=None):
    """→ [{"key", "name", "box": seconds, "out": seconds}]"""
    from .models import Member
    model = s.local_chat_model or local.recommend(hw)[0]
    ms = [m.speed for m in Member.objects.filter(on=True) if m.speed and not llm.is_local({"provider": m.provider, "base_url": m.endpoint})]
    base = min(ms) / 1000 if ms else 5.0
    return [{"key": k, "name": n, "box": round(need(a, b, model), 1), "out": round(max(1.5, base * (.5 + a / 9000 + b / 700)), 1)} for k, n, a, b in JOBS]


def advice(s=None, hw=None):
    """What this box can do, in plain words, and which way suits it.
    → {"level", "title", "text", "all", "docs", "say", "hints": [], "known", "pace", "model", "hw"}"""
    from .models import AiSettings
    s = s or AiSettings.get()
    hw = hw or local.hardware()
    fit, _emb, _why = local.recommend(hw)
    model, out = s.local_chat_model or fit, outside(s)
    rows, known = pace(s, hw), local.rates(model)["known"]
    ans, pages = rows[0]["box"], rows[2]["box"]
    mem = next((m["ram"] for m in local.CATALOGUE if m["name"] == model), None)
    big = bool(mem and mem > hw["ram_gb"] + .6)
    level = "none" if not s.local_chat_model else "crawl" if big or ans > 120 else "slow" if ans > 45 or pages > 150 else "steady" if ans > 15 else "quick"
    about = f"{'As measured' if known else 'My guess'}: a short answer takes it about {wait_words(ans)}, five pages about {wait_words(pages)}."
    size = f"{hw['ram_gb']:g} GB of memory and {hw['cores']} core{'s' if hw['cores'] != 1 else ''}"
    if level == "none":
        title, all_, docs = "This box has no AI of its own yet.", "outside" if out else "", ""
        text = f"With {size}, {fit} would fit. " + about + (" Until then an outside AI has to do the work." if out else " Put it on the box, or add an outside AI.")
    elif level == "quick":
        title, all_, docs = "This box can do it alone.", "box", "only"
        text = f"{about} Let it go first, and keep documents at home."
    elif level == "steady":
        title, all_, docs = "This box thinks well, but not fast.", "box" if ans <= (s.patience or 9999) else "outside", "only"
        text = f"{about} Let it go first and keep documents at home; outside help steps in for what would take too long."
    else:
        title, all_, docs = "This box is too small to think fast." if level == "slow" else "This box struggles with its own AI.", "outside", "box"
        text = (f"It has {size}. {about} Let an outside AI go first for questions. For documents let the box begin with the short ones and hand over the long ones. Are they confidential? Then keep them "
                "closed in the box and give the long ones to it in the evening.")
    if not out and level != "none":
        all_, docs = "", ""
        text = about + " No outside AI is set up, so the box thinks alone anyway." + (" One outside AI, for what is not confidential, would help it a lot." if level in ("slow", "crawl") else "")
    hints = []
    if big:
        hints.append(f"{model} wants {mem} GB of memory and this box has {hw['ram_gb']:g}. It works from the disk then, and that is what makes it so slow.")
    a, b = (local.info(model) or {}).get("size") or 0, (local.info(fit) or {}).get("size") or 0
    lighter = fit if a > b * 1.1 else {"qwen3:4b": "qwen3:1.7b", "gemma3:4b": "gemma3:1b", "phi4-mini": "qwen3:1.7b", "llama3.2:3b": "qwen3:1.7b", "qwen3:1.7b": "qwen3:0.6b"}.get(model, "") if level in ("slow", "crawl") else ""
    if lighter and lighter != model:
        k = max(1.3, min(5, a / max(.1, (local.info(lighter) or {}).get("size") or .5)))
        hints.append(f"{lighter} is lighter than {model}: about {k:.0f} times as quick here, with simpler answers.")
    if not s.local_quick_model and level in ("steady", "slow") and hw["ram_gb"] >= 5 and model != "qwen3:0.6b":
        hints.append("A second, tiny model for short things (Local AI engine, “Use for short things”) answers one-liners much sooner.")
    if not hw.get("avx2") and not hw.get("arm"):
        hints.append("This processor lacks AVX2, which AI models lean on. Another box would do more than more memory.")
    elif hw["ram_gb"] < 7.5 and level in ("slow", "crawl", "none"):
        hints.append("With 8 GB of memory and four real cores this box could run a model that writes noticeably better. A quicker processor is what makes it faster.")
    if (why := local.tight()):
        hints.append(f"Just now the box needs its strength elsewhere: {why}.")
    if all_ and all_ == now(s) and docs == now(s, "docs"):
        say = ""
    else:
        say = {"outside": "Use outside AI first", "box": "Use the box's AI first"}.get(all_, "") if all_ and all_ != now(s) else ""
    return {"level": level, "title": title, "text": text, "all": all_, "docs": docs, "say": say, "hints": hints, "known": known, "pace": rows, "model": model, "hw": hw, "fit": fit}


MEASURE = "ai:way:measure"


def measure():
    """In the AI worker: one piece of reading and writing, with a clock."""
    import random

    from .models import AiSettings
    s = AiSettings.get()
    try:
        if not s.local_chat_model:
            raise local.LocalError("the box has no model yet")
        if not local.running():
            raise local.LocalError("the engine is not running")
        old = cache.get(local.RATES_KEY) or {}
        cache.set(local.RATES_KEY, {k: v for k, v in old.items() if k != s.local_chat_model}, 60 * 86400)
        words = "market river school office paper letter harvest boat price road teacher rain shop ferry village morning report garden money water".split()
        text = " ".join(random.choice(words) for _ in range(420))             # (always new: what it still knows it would read in no time)
        local.chat(s.local_chat_model, [{"role": "user", "content": f"Here are some words:\n{text}\n\nWrite a short story of six sentences with some of them."}], options={"num_predict": 90}, timeout=420)
        if not local.rates(s.local_chat_model)["known"]:
            cache.set(local.RATES_KEY, old, 60 * 86400)
            raise local.LocalError("the engine did not say how long it took")
        cache.set(MEASURE, {"state": "done"}, 600)
    except (local.LocalError, ValueError, OSError) as e:
        cache.set(MEASURE, {"state": "failed", "why": str(e)[:200]}, 600)
