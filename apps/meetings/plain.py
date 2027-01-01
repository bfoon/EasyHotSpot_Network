"""What can be understood without any AI: a decision, a promise, a question, a date, and words said to the box itself.
English and French. The AI (write.py) does it better; this works on every box, also when the AI is off, out of budget or away."""
import datetime
import re

DAYS = {n: i for i, v in enumerate((("monday", "lundi"), ("tuesday", "mardi"), ("wednesday", "mercredi"), ("thursday", "jeudi"), ("friday", "vendredi"), ("saturday", "samedi"), ("sunday", "dimanche"))) for n in v}
MONTHS = {n: i + 1 for i, v in enumerate((("january", "janvier"), ("february", "février", "fevrier"), ("march", "mars"), ("april", "avril"), ("may", "mai"), ("june", "juin"), ("july", "juillet"), ("august", "août", "aout"), ("september", "septembre"), ("october", "octobre"), ("november", "novembre"), ("december", "décembre", "decembre"))) for n in v}
NUM = {"one": 1, "a": 1, "an": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "ten": 10, "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5}
_D, _M = "|".join(DAYS), "|".join(MONTHS)
MARKS = ("decision", "action", "question", "star")

OFF = re.compile(r"\b(?:this (?:is|stays)|(?:let'?s|we) go|going|please go|now|strictly)?\s*off the record\b|\b(?:entre nous|hors (?:procès[- ]verbal|micro))\b", re.I)
ON = re.compile(r"\b(?:back )?on the record(?: again)?\b|\bon reprend (?:le procès[- ]verbal|les notes)\b", re.I)
SAID = [("decision", re.compile(r"^\W*(?:note (?:this|the|a) )?(?:decision|décision)\s*[:,.]\s*(.{4,})", re.I | re.S)),
        ("action", re.compile(r"^\W*(?:note (?:this|the|an) )?(?:action(?: point| item)?|à faire|todo|to do)\s*[:,.]\s*(.{4,})", re.I | re.S)),
        ("star", re.compile(r"^\W*(?:please )?(?:note|minute|write down|notez|notons) (?:that |que |this[:,.]? )(.{4,})", re.I | re.S)),
        ("star", re.compile(r"^\W*(?:for the record|pour le procès[- ]verbal)\s*[:,.]?\s*(.{4,})", re.I | re.S))]

DECIDED = re.compile(r"\b(?:we(?:'ve| have)? (?:all )?(?:agreed|decided|resolved|approved|settled on)|it (?:was|is|has been) (?:agreed|decided|resolved|approved)|(?:so )?we(?:'ll| will| are going to) go (?:with|ahead)|(?:the )?(?:decision|motion) is|motion (?:is )?carried|nous avons (?:décidé|convenu|approuvé)|on a décidé|il est (?:décidé|convenu)|c'est (?:décidé|approuvé|adopté))\b", re.I)
NAME = r"[A-ZÀ-Þ][\w'’-]+(?: [A-ZÀ-Þ][\w'’-]+)?"
I_WILL = re.compile(r"\b(?:I(?:'ll| will| am going to|'m going to| can| promise to)|let me|je vais|je m'occupe|je me charge)\s+(?!be\b|say\b|see\b|think\b|just say|not\b|ask you|dire\b)(\w+)", re.I)
THEY = re.compile(rf"\b(?P<w>{NAME})(?:,? (?:will|is going to|has to|needs to|must|should|please|can you|could you|to)|,? (?:va|doit|devra|peux-tu|pouvez-vous))\s+(?!be (?:good|great|fine)\b)\w+")
WE = re.compile(r"\b(?:we (?:need to|must|have to|should)|(?:somebody|someone) (?:has|needs) to|il faut|nous devons|on doit)\s+\w+", re.I)
NOT_NAMES = {"I", "We", "It", "This", "That", "They", "He", "She", "You", "There", "The", "What", "Who", "Everybody", "Everyone", "Somebody", "Someone", "And", "But", "So", "If", "Then", "Nobody", "Il", "Elle", "On", "Nous", "Vous", "Ils", "Ce", "Cela", "Ça", "Yes", "No", "Ok", "Okay", "Which", "How", "When", "Today", "Tomorrow", *[d.title() for d in DAYS], *[m.title() for m in MONTHS]}


def due(text, today):
    """The day something is promised for, or None. A day that is over already is next week's, or next year's."""
    t = " " + re.sub(r"\s+", " ", text.lower()) + " "
    m = re.search(r"\b(\d{4})-(\d\d)-(\d\d)\b", t)
    if m:
        return _day(int(m[1]), int(m[2]), int(m[3]))
    m = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th|er)?(?: of)? ({_M})(?:,? (\d{{4}}))?\b", t) or re.search(rf"\b(?P<mo>{_M}) (?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?:,? (?P<y>\d{{4}}))?\b", t)
    if m:
        g = m.groupdict()
        d, mo, y = (g["d"], g["mo"], g["y"]) if g else m.groups()
        r = _day(int(y or today.year), MONTHS[mo], int(d))
        return _day(r.year + 1, r.month, r.day) if r and not y and r < today - datetime.timedelta(days=30) else r
    if re.search(r"\b(?:today|tonight|this (?:afternoon|evening)|aujourd'hui|ce soir|end of (?:the )?day)\b", t):
        return today
    if re.search(r"\b(?:day after tomorrow|après-demain)\b", t):
        return today + datetime.timedelta(days=2)
    if re.search(r"\b(?:tomorrow|demain)\b", t):
        return today + datetime.timedelta(days=1)
    m = re.search(r"\b(?:in|within|dans|d'ici) (\d{1,3}|" + "|".join(NUM) + r") (day|week|month|jour|semaine|mois)", t)
    if m:
        n = int(m[1]) if m[1].isdigit() else NUM[m[1]]
        return today + datetime.timedelta(days=n * {"d": 1, "j": 1, "w": 7, "s": 7}.get(m[2][0], 30))
    if re.search(r"\b(?:end of (?:the |this )?month|fin du mois|month[- ]end)\b", t):
        return (today.replace(day=28) + datetime.timedelta(days=4)).replace(day=1) - datetime.timedelta(days=1)
    friday = today + datetime.timedelta(days=(4 - today.weekday()) % 7)
    if re.search(r"\b(?:end of (?:the |this )?week|this week|fin de (?:la )?semaine|cette semaine)\b", t):
        return friday
    m = re.search(rf"\b(next |on |by |before |until |till |this |avant |pour |d'ici )?({_D})( prochain)?\b", t)
    if m:
        d = (DAYS[m[2]] - today.weekday()) % 7 or 7
        return today + datetime.timedelta(days=d + (7 if (m[1] or "") == "next " and d + today.weekday() < 7 else 0))
    if re.search(r"\b(?:next week|semaine prochaine)\b", t):
        return friday + datetime.timedelta(days=7)
    if re.search(r"\b(?:next month|mois prochain)\b", t):
        return (today.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    return None


def _day(y, m, d):
    try:
        return datetime.date(y, m, d)
    except ValueError:
        return None


def command(text, hushed=False):
    """Words said to the box: → ("off"|"on"|mark, what follows) or None. While off the record only "on the record" is heard."""
    if hushed:
        m = ON.search(text)
        return ("on", text[m.end():].strip(" .,;:!")) if m else None
    for k, rx in SAID:
        m = rx.match(text)
        if m:
            return k, m[1].strip()
    m = OFF.search(text)
    if m and not re.search(r"\b(?:not|never|nothing|n't)\b[^.]{0,20}$", text[:m.start()], re.I):
        return "off", text[:m.start()].strip(" ,;")
    return None


def sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?…])\s+(?=[A-ZÀ-Þ0-9\"“'])", text) if s.strip()]


def find(rows, today):
    """rows: [{no, text, who, mark, kind}] → a patch for the minutes, in the same form as the AI gives it."""
    out = {"points": [], "decisions": [], "actions": [], "questions": []}
    last = []
    for r in rows:
        if r["kind"] == "typed" or r["mark"]:
            k = {"decision": "decisions", "action": "actions", "question": "questions"}.get(r["mark"], "points")
            text, src = r["text"], [r["no"]]
            if not text and last:                                        # a button pressed while somebody talked: what was just said
                at = [last[-1]["no"]]
                if r["mark"] == "star" and any(x["src"] == at for a in out.values() for x in a):
                    continue                                             # it stands there already
                text, src = last[-1]["text"], [*at, r["no"]]
                for a in out.values():
                    a[:] = [x for x in a if x["src"] != at]
            if text:
                out[k].append(_action(text, src, "" if r["kind"] == "typed" else r["who"], today) if k == "actions" else {"text": text, "src": src})
            continue
        last = (last + [r])[-3:]
        for s in sentences(r["text"]):
            if DECIDED.search(s) and not s.endswith("?"):
                out["decisions"].append({"text": s, "src": [r["no"]]})
            elif _name(s) or I_WILL.search(s) and (due(s, today) or len(s) > 28):
                out["actions"].append(_action(s, [r["no"]], r["who"], today))
            elif WE.search(s) and due(s, today):
                out["actions"].append(_action(s, [r["no"]], "", today))
            elif s.endswith("?") and len(s) > 34:
                out["questions"].append({"text": s, "src": [r["no"]]})
    return out


def _name(s):
    for m in THEY.finditer(s):
        if m["w"].split()[0] not in NOT_NAMES:
            return m["w"]
        rest = m["w"].split()[1:]
        if rest and rest[0] not in NOT_NAMES:
            return " ".join(rest)
    return ""


def _action(s, src, speaker, today):
    return {"text": s, "src": src, "who": _name(s) or (speaker if I_WILL.search(s) else ""), "due": str(due(s, today) or "")}
