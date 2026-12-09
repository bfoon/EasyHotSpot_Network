"""Search the manual the way people ask: "how do I change the price of a plan", "wifi slow", "forgot pasword".

Questions lose their filler words, words are reduced to a simple stem, everyday words find the manual's words
(wifi → hotspot, ban → block…), small typos are forgiven, and a tip scores by where its words match: title, then
the tip's search words, then its chapter, then its text.  The same search serves the Help panel, the manual page,
`ehs help` and the AI assistant.
"""
import html
import re
from functools import lru_cache

from . import manual as man

STOP = set("""a an the to of in on at by for from with and or but is are was be been do does did i me my we our you your
it its this that these those how what where when why which who can could should would will shall may might must
please want need get there here into about any some just also than then so if not no yes am has have had
box ehs easyhotspot""".split())            # "box" is in every tip: it tells nothing apart
COMPOUND = [(re.compile(r"\bback ?ups?\b"), "backup"), (re.compile(r"\blog ?in\b"), "login"),
            (re.compile(r"\blog ?out\b"), "logout"), (re.compile(r"\bset ?up\b"), "setup"),
            (re.compile(r"\bsign ?in\b"), "signin"), (re.compile(r"\bwi ?-?fi\b"), "wifi")]

SYNONYMS = {
    "wifi": ["hotspot", "wi-fi", "network"], "wi-fi": ["hotspot", "wifi"], "internet": ["wan", "link"],
    "isp": ["wan", "internet"], "price": ["plan", "pricing"], "cost": ["price", "plan"], "package": ["plan"],
    "bundle": ["plan", "data"], "ticket": ["voucher", "code"], "coupon": ["voucher", "code"], "pin": ["code"],
    "code": ["voucher"], "password": ["passwd", "pin", "login"], "forgot": ["reset", "passwd"],
    "ban": ["block"], "blacklist": ["block"], "whitelist": ["bypass", "walled"], "allow": ["bypass", "walled"],
    "slow": ["speed", "bandwidth", "load"], "fast": ["speed"], "speed": ["kbps", "bandwidth", "rate"],
    "bandwidth": ["speed", "kbps"], "user": ["session", "customer", "member"], "users": ["sessions", "customers"],
    "customer": ["session", "voucher"], "client": ["session", "customer", "device"], "online": ["session", "sessions"],
    "kick": ["disconnect", "log"], "disconnect": ["kick"], "money": ["sales", "payment"], "revenue": ["sales"],
    "income": ["sales"], "report": ["sales", "report"], "momo": ["mobile", "money", "payment"],
    "wave": ["mobile", "payment"], "agent": ["reseller"], "shop": ["sell", "counter", "operator"],
    "staff": ["user", "role", "operator"], "employee": ["user", "role", "operator"], "account": ["user", "member"],
    "router": ["mikrotik"], "routeros": ["mikrotik"], "winbox": ["mikrotik"], "ap": ["access", "point"],
    "upgrade": ["update"], "version": ["update"], "backup": ["backup", "restore"], "restore": ["backup"],
    "hack": ["attack", "shield", "security"], "hacker": ["attacker", "shield"], "virus": ["infected", "malware"],
    "attack": ["shield", "ids", "block"], "security": ["shield"], "printer": ["print"], "print": ["printer", "pdf"],
    "phone": ["app", "mobile"], "mobile": ["phone", "app"], "app": ["phone"], "remote": ["tunnel", "phone"],
    "screen": ["console"], "keyboard": ["console"], "locked": ["lock", "console", "passwd"],
    "page": ["portal"], "splash": ["portal", "login"], "captive": ["portal"], "logo": ["portal", "designer"],
    "colour": ["designer"], "color": ["designer", "colour"], "design": ["designer", "portal"],
    "trial": ["free"], "free": ["trial", "bypass"], "ip": ["address"], "mac": ["device", "address"],
    "dns": ["dns", "filter"], "block": ["filter", "block"], "porn": ["adult", "block"], "adult": ["block", "dns"],
    "youtube": ["safesearch"], "taptap": ["taptap"], "radius": ["mikrotik"], "error": ["trouble", "error"],
    "broken": ["trouble"], "problem": ["trouble"], "help": ["manual"], "manual": ["help", "pdf"],
}


def norm(s):
    s = re.sub(r"[^a-z0-9.\-]+", " ", (s or "").lower().replace("’", "'").replace("'", ""))
    for pat, word in COMPOUND:
        s = pat.sub(word, s)
    return s


def stem(w):
    w = w.strip(".-")
    for suf in ("ing", "ies", "ed", "es", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)] + ("y" if suf == "ies" else "")
    return w


def words(s):
    return [stem(w) for w in norm(s).split() if w and w.strip(".-") and w not in STOP]


def _edit1(a, b):
    """True when a and b differ by at most one letter (added, removed or changed)."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la > lb:
        a, b, la, lb = b, a, lb, la
    i = j = diff = 0
    while i < la and j < lb:
        if a[i] != b[j]:
            diff += 1
            if diff > 1:
                return False
            if la == lb:
                i += 1
            j += 1
        else:
            i += 1; j += 1
    return diff + (lb - j) + (la - i) <= 1


class Index:
    FIELDS = (("title", 6.0), ("keys", 4.0), ("chapter", 2.0), ("body", 1.0))

    def __init__(self, m):
        self.manual = m
        self.docs = []
        vocab = set()
        for s in m.sections:
            tw = words(s.title)
            d = {"s": s, "title": set(tw), "lead": tw[0] if tw else "", "keys": set(words(" ".join(s.keys))),
                 "chapter": set(words(s.chapter.title)), "body": set(words(s.text)),
                 "raw": norm(f"{s.title} {s.text}")}
            for f, _ in self.FIELDS:
                vocab |= d[f]
            self.docs.append(d)
        self.vocab = sorted(vocab)

    @lru_cache(maxsize=512)
    def expand(self, w):
        """A query word → [(index word, weight)]: itself, words it starts, synonyms, near-misses."""
        out = {w: 1.0}
        for syn in SYNONYMS.get(w, ()):
            for x in words(syn):
                out.setdefault(x, 0.6)
        if len(w) >= 3:
            for v in self.vocab:
                if v != w and v.startswith(w):
                    out.setdefault(v, 0.75)
        if len(w) >= 4 and not any(v in self.vocab for v in out):
            for v in self.vocab:
                if abs(len(v) - len(w)) <= 1 and _edit1(v, w):
                    out.setdefault(v, 0.5)
        return tuple(out.items())

    def search(self, query, limit=8):
        q = words(query)
        if not q:
            return []
        phrase = norm(query).strip()
        hits = []
        for d in self.docs:
            score, matched = 0.0, set()
            for w in q:
                best = 0.0
                for v, wt in self.expand(w):
                    for f, fw in self.FIELDS:
                        if v in d[f]:
                            best = max(best, fw * wt)
                if best:
                    matched.add(w)
                    score += best
            if not score:
                continue
            score *= 1.0 + len(matched) / len(q)                    # every word found beats one found twice
            if len(phrase) > 4 and phrase in d["raw"]:
                score += 6
            if d["lead"] in q:                                       # the tip is *about* it: "Backups and restoring"
                score += 1.5
            hits.append((score, d, matched))
        hits.sort(key=lambda h: (-h[0], h[1]["s"].chapter.order))
        return [Result(d["s"], sc, self.terms(q)) for sc, d, _ in hits[:limit]]

    def terms(self, q):
        out = set()
        for w in q:
            out.update(v for v, wt in self.expand(w) if wt >= 0.6)
        return out


class Result:
    def __init__(self, section, score, terms):
        self.section, self.score, self.terms = section, round(score, 2), terms

    @property
    def snippet(self):
        return snippet(self.section.text, self.terms)

    def snippet_html(self):
        return highlight(self.snippet, self.terms)

    def as_dict(self):
        s = self.section
        return {"id": s.id, "title": s.title, "chapter": s.chapter.title, "url": s.url, "score": self.score,
                "snippet": self.snippet}


def snippet(text, terms, size=190):
    flat = re.sub(r"(^|\n)\s*(?:-|\d+\.)\s+", " ", text)
    flat = re.sub(r"\s+", " ", flat).strip()
    low = flat.lower()
    pos = -1
    for t in sorted(terms, key=len, reverse=True):
        m = re.search(r"\b" + re.escape(t), low)
        if m:
            pos = m.start() if pos < 0 else min(pos, m.start())
    if pos < 0 or pos < size // 3:
        cut = flat[:size]
        return cut + ("…" if len(flat) > size else "")
    start = max(0, flat.rfind(" ", 0, pos - size // 3) + 1)
    cut = flat[start:start + size]
    return "…" + cut + ("…" if start + size < len(flat) else "")


def highlight(text, terms):
    safe = html.escape(text)
    if not terms:
        return safe
    pat = re.compile(r"\b(" + "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True)) + r")[a-z]*", re.I)
    return pat.sub(lambda m: f"<mark>{m.group(0)}</mark>", safe)


_INDEX = {"fp": None, "index": None}


def index():
    m = man.get()
    if _INDEX["fp"] != m.fingerprint or _INDEX["index"] is None or _INDEX["index"].manual is not m:
        _INDEX["index"], _INDEX["fp"] = Index(m), m.fingerprint
    return _INDEX["index"]


def search(query, limit=8):
    return index().search(query, limit)


# ---------------------------------------------------------------------- help for one page
def _matches(page, path):
    if page == "/":
        return path == "/"
    return path == page or path.startswith(page if page.endswith("/") else page + "/") or path == page.rstrip("/")


def for_page(path, limit=8):
    """The tips for the page at `path`: tips tied to the most specific matching address first, then the chapter's."""
    m = man.get()
    scored = []
    for s in m.sections:
        best = max((len(p) for p in s.pages if _matches(p, path)), default=-1)
        if best >= 0:
            scored.append((best, s))
    scored.sort(key=lambda x: (-x[0], x[1].chapter.order))
    out = [s for _, s in scored]
    if len(out) < 3:
        for c in m.chapters:
            if c.slug != man.CHANGES_SLUG and any(_matches(p, path) for p in c.pages):
                out += [s for s in c.sections if s not in out]
    return out[:limit]
