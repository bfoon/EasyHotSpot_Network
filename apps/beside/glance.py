"""“At a glance”: what Easy sees in a file before anybody asks — counted here, in a moment, without AI. What stands out
becomes a button that asks the right question."""
import re

from .hands import Cant, clip

DAY = re.compile(r"\b(\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{4}-\d\d-\d\d|\d{1,2}(?:st|nd|rd|th)?\s+(?:January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\.?(?:,?\s+\d{4})?)\b", re.I)
MONEY = re.compile(r"(?:\b(?:GMD|USD|EUR|GBP|XOF|CFA|NGN|GHS|D)\s?|[$€£])\d[\d,. ]*\d|\b\d[\d,.]*\d\s?(?:GMD|USD|EUR|GBP|CFA|XOF|dalasis?|euros?|dollars?)\b")
MAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"(?<![\w.,])\+?\d[\d ()-]{6,16}\d(?![\w,])")


def _n(n, one, many=None):
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def _facts_text(t):
    out = []
    ws = len(re.findall(r"\w+", t))
    out.append(["bi-fonts", _n(ws, "word")])
    if ws > 150:
        out.append(["bi-clock", f"{max(1, round(ws / 200))} min to read"])
    for icon, rx, one in (("bi-calendar3", DAY, "date"), ("bi-cash-coin", MONEY, "amount"), ("bi-envelope", MAIL, "address")):
        got = list(dict.fromkeys(m.group(0).strip() for m in rx.finditer(t)))
        if got:
            out.append([icon, _n(len(got), one), ", ".join(clip(x, 40) for x in got[:8])])
    return out


def _table(h, facts, finds):
    names = h.names
    cells = blank = numtext = spaces = errors = nores = 0
    places = {"blank": [], "text": [], "err": [], "space": []}
    doubles = []
    formulas = 0
    for si in range(min(len(names), 12)):
        w, hh = h.size(si)
        if not hh or w * hh > 400000:
            continue
        head, cols = h.profile(si)
        ks = h.cells(si)
        cells += len(ks)
        for c, r in ks:
            f = h.formula(si, c, r)
            formulas += f is not None
            v = h.value(si, c, r)
            if isinstance(v, str) and v.startswith("#") and f is not None:
                errors += 1
                places["err"].append(h.at(si, c, r))
            elif isinstance(v, str) and f is None and r > head:
                if v != v.strip() or "  " in v:
                    spaces += 1
                    places["space"].append(h.at(si, c, r))
        for k in cols:
            if k["kind"] == "number":
                t = [r for r in range(head + 1, min(hh, 20000)) if isinstance(h.raw(si, k["c"], r), str) and h.formula(si, k["c"], r) is None and re.fullmatch(r"\s*[-+]?\d[\d,.]*\s*", h.raw(si, k["c"], r))]
                numtext += len(t)
                places["text"] += [h.at(si, k["c"], r) for r in t[:3]]
            if k["full"] > 4 and 0 < k["empty"] <= k["full"] * .5:
                blank += k["empty"]
                places["blank"].append(f"“{clip(k['name'], 30)}”")
        if len(cols) > 1 and hh - head > 3:
            seen, n = set(), 0
            for r in range(head + 1, min(hh, 20000)):
                line = tuple(h.show(si, k["c"], r).strip().lower() for k in cols)
                if any(line):
                    n += line in seen
                    seen.add(line)
            if n:
                doubles.append((names[si], n))
    big = max(range(len(names)), key=lambda i: h.size(i)[1]) if names else 0
    facts.append(["bi-layers", _n(len(names), "sheet"), ", ".join(names[:12])])
    facts.append(["bi-table", f"{_n(h.size(big)[1], 'row')} × {_n(h.size(big)[0], 'column')}", f"“{names[big]}”"])
    if formulas:
        facts.append(["bi-calculator", _n(formulas, "formula")])
    if errors:
        finds.append({"bad": True, "text": f"{_n(errors, 'formula')} show{'s' * (errors == 1)} an error", "at": places["err"][:6], "ask": f"The formulas in {', '.join(places['err'][:6])} show an error. Say why, and repair them."})
    if numtext:
        finds.append({"text": f"{_n(numtext, 'number')} {'is' if numtext == 1 else 'are'} stored as text, so {'it is' if numtext == 1 else 'they are'} not counted", "at": places["text"][:4], "ask": "Some numbers are stored as text. Turn them into real numbers."})
    for name, n in doubles[:2]:
        finds.append({"text": f"{_n(n, 'row')} of “{clip(name, 30)}” {'is' if n == 1 else 'are'} there twice", "at": [], "ask": f"Show me the double rows on the sheet “{name}”, and take the extra ones out."})
    if blank:
        finds.append({"text": f"{_n(blank, 'empty cell')} in {', '.join(places['blank'][:3])}", "at": [], "ask": f"Which rows have empty cells in {', '.join(places['blank'][:3])}? What is missing?"})
    if spaces:
        finds.append({"text": f"{_n(spaces, 'text')} with extra spaces", "at": places["space"][:4], "ask": "Clean the extra spaces out of the texts."})


def _doc(h, facts, finds):
    t = "\n".join(h.text_of(p) for p in h.all if p is not None)
    facts += _facts_text(t)
    holes = re.findall(r"\[[^\]\n]{2,40}\]|_{4,}|\bTODO\b|\bXXX+\b|\bTBD\b|lorem ipsum", t, re.I)
    if holes:
        finds.append({"text": f"{_n(len(holes), 'place')} still to fill in", "at": list(dict.fromkeys(x[:30] for x in holes))[:4], "ask": "Which places in this document are still to be filled in? Ask me what belongs there."})
    twice = re.findall(r"\b([^\W\d_]{2,}) \1\b", t, re.I)
    if twice:
        finds.append({"text": f"{_n(len(twice), 'word')} written twice", "at": twice[:4], "ask": "Some words are written twice in a row. Correct that."})
    long_ = [p for p in h.all if p is not None and len(h.text_of(p).split()) > 170]
    if long_:
        finds.append({"text": f"{_n(len(long_), 'very long paragraph')}", "at": [h.name(p) for p in long_[:4]], "ask": f"Split the very long paragraph {h.name(long_[0])} into shorter ones, without changing what it says."})
    if len(t.split()) > 700 and not any(h.level_of(p) for p in h.all if p is not None):
        finds.append({"text": "A long text without headings", "at": [], "ask": "Put fitting headings into this document."})


def _deck(h, facts, finds):
    live = [(i, it) for i, it in enumerate(h.all) if it]
    facts.append(["bi-easel", _n(len(live), "slide")])
    full, bare, quiet = [], [], []
    for i, it in live:
        n = sum(len(h.text_of(x).split()) for x in it[1] if x is not None)
        if n > 60:
            full.append(f"S{i + 1}")
        if not h.title(it[0]):
            bare.append(f"S{i + 1}")
        if not h.notes(it[0]).strip():
            quiet.append(f"S{i + 1}")
    facts.append(["bi-clock", f"about {max(1, round(len(live) * 1.5))} min to present"])
    if full:
        finds.append({"text": f"Too much text on {_n(len(full), 'slide')}", "at": full[:8], "ask": f"There is too much text on {', '.join(full[:8])}. Make it short, and put the rest into the speaker notes."})
    if bare:
        finds.append({"text": f"No title on {_n(len(bare), 'slide')}", "at": bare[:8], "ask": f"The slides {', '.join(bare[:8])} have no title. What could they be called?"})
    if quiet and len(live) > 1:
        finds.append({"text": f"{_n(len(quiet), 'slide')} without speaker notes", "at": quiet[:8], "ask": "Write speaker notes for every slide that has none: what I should say, in simple words."})


CHIPS = {
    "table": ["What does this table tell me?", "Make a new sheet with the totals and a chart", "What is unusual here?", "Explain the formulas in simple words", "Clean it up: spaces, doubles, numbers as text", "Write a Word report about it"],
    "doc": ["Explain it in five lines", "What do I have to do, and until when?", "Correct spelling and grammar", "What is missing or not clear?", "Make slides from it", "Ask me five questions to see if I understood it"],
    "deck": ["Tell me the story of it in five lines", "Correct spelling and grammar", "Which questions will people ask me?", "Make the texts shorter", "Make a handout from it as Word"],
    "pdf": ["What is this, and what do I have to do?", "Mark the most important places", "List all dates and amounts", "Is there a catch? What should I look at twice?", "Make a Word document from it that I can change"],
    "code": ["Explain what it does, simply", "Look for mistakes and repair them", "Write comments where they help", "What could go wrong with it?"],
    "text": ["Explain it in five lines", "Correct spelling and grammar", "Make a proper Word document from it", "What do I have to do?"],
    "log": ["What went wrong here?", "What should I do first?"],
    "image": ["What is in this picture?", "Read the text in it", "Make it small enough to send", "Take out the place and other hidden data"],
    "list": ["What is this archive for?", "Is there anything I should be careful with?"],
    "media": [],
    "other": ["What is in it?"],
}


def glance(f, h, why=""):
    """f: the File, h: its hand (or None). → {"what", "facts": [[icon, text, more]], "finds": [...], "chips": [...], "why"}"""
    facts, finds, kind = [], [], "other"
    from .hands.table import Table
    if h is None:
        kind = "media" if f.kind in ("video", "audio") else "other"
        if f.duration:
            m, s = divmod(int(f.duration), 60)
            facts.append(["bi-stopwatch", f"{m // 60}:{m % 60:02d}:{s:02d}" if m >= 60 else f"{m}:{s:02d}"])
        if f.width and f.height:
            facts.append(["bi-aspect-ratio", f"{f.width} × {f.height}"])
        if kind == "media":
            why = why or "I cannot watch or hear it. I can tell you what stands above."
    elif isinstance(h, Table):
        kind = "table"
        _table(h, facts, finds)
    elif hasattr(h, "level_of"):
        kind = "doc"
        _doc(h, facts, finds)
    elif hasattr(h, "new_slide"):
        kind = "deck"
        _deck(h, facts, finds)
    elif h.unit == "page":
        kind = "pdf"
        facts.append(["bi-file-earmark-pdf", _n(h.n, "page")])
        s = h.scanned
        if len(s) < h.n:
            facts += _facts_text("\n".join(h.pages))
        if s:
            finds.append({"text": "It is a scan: a picture of the pages, without text" if len(s) == h.n else f"{_n(len(s), 'page')} without text (a picture or a scan)", "at": [f"page {x}" for x in s[:6]], "ask": "Read the text on the scanned pages."})
        if h.fields:
            empty = [k for k, x in h.fields.items() if not h._shown(x)]
            finds.append({"text": f"A form with {_n(len(h.fields), 'field')}, {len(empty)} still empty", "at": [clip(k, 30) for k in empty[:4]], "ask": "Help me fill in this form. Ask me for what you need, all in one list."})
        if re.search(rb"/ByteRange\s*\[", h.data):
            facts.append(["bi-patch-check", "signed"])
    elif h.unit == "picture":
        kind = "image"
        w, hh = h.im.size
        facts.append(["bi-aspect-ratio", f"{w} × {hh}"])
        if f.taken_at:
            facts.append(["bi-camera", f.taken_at.strftime("%d %b %Y, %H:%M")])
        if h.gps:
            finds.append({"text": "The place where it was taken is hidden in it", "at": [], "ask": "Take out the place and all other hidden data."})
        if f.size > 4_000_000:
            finds.append({"text": f"It is large: {f.size / 1e6:.0f} MB", "at": [], "ask": "Make it 1600 pixels wide, so that it is easy to send."})
    elif h.unit == "line":
        code = f.kind == "code" and h.ext not in ("txt", "md", "log", "csv", "srt", "vtt", "rst")
        kind = "log" if h.ext == "log" else "code" if code else "text"
        facts.append(["bi-list-ol", _n(len(h.lines), "line")])
        t = "\n".join(h.lines)
        if not code:
            facts += _facts_text(t)
        todo = [i + 1 for i, x in enumerate(h.lines) if re.search(r"\b(TODO|FIXME|XXX|HACK)\b", x)]
        if todo:
            finds.append({"text": _n(len(todo), "TODO"), "at": [f"L{i}" for i in todo[:6]], "ask": "What is still to be done in this file (the TODOs)? Start with the most important."})
        bad = [i + 1 for i, x in enumerate(h.lines) if re.search(r"\b(ERROR|CRITICAL|FATAL|Traceback|Exception)\b", x)] if kind == "log" else []
        if bad:
            finds.append({"bad": True, "text": _n(len(bad), "line") + " with an error", "at": [f"L{i}" for i in bad[:6]], "ask": "What do the errors in this log mean, and what should I do?"})
        if code and re.search(r"(?i)(password|passwd|secret|api[_-]?key|token)\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']", t):
            finds.append({"bad": True, "text": "A password or key seems to stand in it", "at": [], "ask": "There seems to be a password or a key in this file. Where is it (do not repeat it), and how do I get it out of the code?"})
    else:
        kind = "list" if h.d.get("type") == "list" else "doc" if h.d.get("type") in ("text", "doc", "markdown") else "other"
        if kind == "list":
            facts.append(["bi-file-zip", _n(h.d["total"], "item")])
        else:
            facts += _facts_text("\n".join(h._lines()))
    return {"kind": kind, "facts": facts[:7], "finds": finds[:5], "chips": CHIPS.get(kind, []), "why": why}


def plan(f):
    h, finds = f.hand(), []
    from django.utils import timezone
    today = timezone.localdate().isoformat()
    ts = [(i, t) for i, t in enumerate(h.tasks) if t]
    late = [f"T{i + 1}" for i, t in ts if not t["done"] and t["due"] and t["due"] < today]
    nobody = [f"T{i + 1}" for i, t in ts if not t["done"] and not t["assignees"]]
    if late:
        finds.append({"text": f"{_n(len(late), 'task')} late", "at": late[:4], "ask": "Which tasks are late? Propose a new day for each, spread over the next days, and change them.", "bad": True})
    if nobody and len(h.people) > 1:
        finds.append({"text": f"{_n(len(nobody), 'task')} without a person", "at": nobody[:4], "ask": "Which open tasks have nobody? Propose who does them, so that the work is shared fairly.", "bad": False})
    done = sum(1 for _i, t in ts if t["done"])
    return {"kind": "plan", "facts": [["bi-list-check", _n(len(ts), "task")], ["bi-check2-circle", f"{done} done"], ["bi-people", _n(len(h.people), "person", "people")]], "finds": finds,
            "chips": ["What should we do first this week?", "Write a short report of where we stand", "Break the largest open task into steps", "Plan the open tasks over the next two weeks"], "why": ""}


def of(f):
    """The look at a file, kept for a day by its fingerprint."""
    if f.kind == "plan":
        return plan(f)
    from django.core.cache import cache

    from .mind import hand
    key = f"beside:look:3:{f.blob.sha256}:{f.name.rsplit('.', 1)[-1].lower()[:10]}"
    g = cache.get(key)
    if g is None:
        h, why = None, ""
        if f.size > 8_000_000 and f.kind != "image":             # (a page waits for this look)
            why = "This file is large. I look into it when you ask me something."
        else:
            try:
                h = hand(f, 25)
            except Cant as e:
                why = str(e)
        try:
            g = glance(f, h, why)
        except Exception:                                        # noqa: BLE001 - a strange file: no look, but the panel opens
            import logging
            logging.getLogger("ehs.beside").exception("a look at %s", f.pk)
            g = {"kind": "other", "facts": [], "finds": [], "chips": CHIPS["other"], "why": ""}
        cache.set(key, g, 86400)
    return g
