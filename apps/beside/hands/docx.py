"""Word files. Only the words that differ are touched, so the look of everything stays — and with ``track`` Word shows each
change as a suggestion by Easy that can be accepted or refused there."""
import copy
import re

from . import Cant
from .ooxml import OD, Package, el, weave, word_edits
from .prose import Prose, lines_of, runs_of

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
N = f"{{{W}}}"
SPACE = "{http://www.w3.org/XML/1998/namespace}space"
PPR = ("pStyle keepNext keepLines pageBreakBefore framePr widowControl numPr suppressLineNumbers pBdr shd tabs suppressAutoHyphens kinsoku wordWrap overflowPunct topLinePunct autoSpaceDE autoSpaceDN bidi adjustRightInd "
       "snapToGrid spacing ind contextualSpacing mirrorIndents suppressOverlap jc textDirection textAlignment textboxTightWrap outlineLvl divId cnfStyle rPr sectPr pPrChange").split()
RPR = ("rStyle rFonts b bCs i iCs caps smallCaps strike dstrike outline shadow emboss imprint noProof snapToGrid vanish webHidden color spacing w kern position sz szCs highlight u effect bdr shd fitText vertAlign rtl cs em lang "
       "eastAsianLayout specVanish oMath rPrChange").split()


def _place(parent, kid, order):
    """Word wants the parts of a style in a fixed order."""
    old = parent.find(kid.tag)
    if old is not None:
        parent.replace(old, kid)
        return
    i = order.index(kid.tag[len(N):])
    for x in parent:
        t = x.tag[len(N):] if isinstance(x.tag, str) and x.tag.startswith(N) else ""
        if t in order and order.index(t) > i:
            x.addprevious(kid)
            return
    parent.append(kid)


class Docx(Prose):
    def __init__(self, data, track=False):
        self.p = Package(data)
        self.main = next((t for k, t, _e in self.p.rels("").values() if k == "officeDocument"), "word/document.xml")
        self.body = self.p.tree(self.main).find(N + "body")
        if self.body is None:
            raise Cant("This Word file is in the “strict” format. Save it as a normal .docx once, then I can work on it.")
        self.track, self.n = track, 0
        st = next((t for k, t, _e in self.p.rels(self.main).values() if k == "styles"), None)
        self.styles, self.byname = {}, {}
        for s in self.p.tree(st).iter(N + "style") if st else ():
            if s.get(N + "type") == "paragraph":
                nm = s.find(N + "name")
                nm = (nm.get(N + "val") if nm is not None else "").lower()
                o = s.find(f"{N}pPr/{N}outlineLvl")
                self.styles[s.get(N + "styleId")] = int(o.get(N + "val")) + 1 if o is not None else int(nm[-1]) if re.fullmatch(r"heading [1-9]", nm) else 1 if nm == "title" else 0
                self.byname[nm] = s.get(N + "styleId")
        self.all = [p for p in self.body.iter(N + "p") if not self._inside(p)]

    def _inside(self, p):
        """Text in a drawing stands twice in the file (for old and new Word): it is left alone."""
        for a in p.iterancestors():
            if a.tag == N + "body":
                return False
            if a.tag == N + "txbxContent":
                return True
        return True

    def everywhere(self):
        out = [p for p in self.all if p is not None]
        for k, t, _e in self.p.rels(self.main).values():
            if k in ("header", "footer", "footnotes") and self.p.has(t):
                out += [p for p in self.p.tree(t).iter(N + "p")]
        return out

    def name(self, p):
        x = super().name(p)
        return x if x != "new" or self._part(p) == self.main else "header/footer"

    def _part(self, p):
        root = p.getroottree().getroot()
        return next((n for n, t in self.p.trees.items() if t is root), self.main)

    def last(self):
        return next((p for p in reversed(self.all) if p is not None), None)

    # -- the texts of a paragraph
    def _bits(self, p):
        """[(element, its text)]: words, tabs and line breaks in their order; what is struck out is not there."""
        out = []
        for r in p.iter(N + "r"):
            up = [a.tag for a in r.iterancestors() if a.tag != N + "p"][:6]
            if N + "del" in up or N + "moveFrom" in up or self._near(r) is not p:
                continue
            for x in r:
                if x.tag == N + "t":
                    out.append((x, x.text or ""))
                elif x.tag == N + "tab":
                    out.append((x, "\t"))
                elif x.tag in (N + "br", N + "cr"):
                    if x.get(N + "type") in (None, "textWrapping"):
                        out.append((x, "\n"))
                elif x.tag == N + "noBreakHyphen":
                    out.append((x, "-"))
        return out

    def _near(self, x):
        return next((a for a in x.iterancestors(N + "p")), None)

    def text_of(self, p):
        return "".join(t for _x, t in self._bits(p))

    def _style(self, p):
        s = p.find(f"{N}pPr/{N}pStyle")
        return s.get(N + "val") if s is not None else ""

    def level_of(self, p):
        return min(6, self.styles.get(self._style(p), 0))

    def where_of(self, p):
        cell = next((a for a in p.iterancestors(N + "tc")), None)
        if cell is not None:
            r = cell.getparent()
            t = next(r.iterancestors(N + "tbl"), None)
            if t is not None:
                rows = [x for x in t.iter(N + "tr") if next(x.iterancestors(N + "tbl")) is t]
                return f"table row {rows.index(r) + 1 if r in rows else '?'}, cell {[x for x in r if x.tag == N + 'tc'].index(cell) + 1}" if r.tag == N + "tr" else "table"
        return "point" if p.find(f"{N}pPr/{N}numPr") is not None else ""

    # -- changing words
    def _mark(self, tag):
        from django.utils import timezone
        self.n += 1
        return el(N + tag, {N + "id": 90000 + self.n, N + "author": "Easy", N + "date": timezone.now().strftime("%Y-%m-%dT%H:%M:%SZ")})

    def set_text(self, p, new):
        self.p.touch(self._part(p))
        bits = self._bits(p)
        if not bits:
            r = el(N + "r")
            self._write(r, new)
            if self.track:
                m = self._mark("ins")
                m.append(r)
                r = m
            p.append(r)
            return
        edits = word_edits("".join(t for _x, t in bits), new)
        if self.track:
            for a, b, w in edits:
                self._suggest(self._bits(p), a, b, w)
            return
        for (x, old), t in zip(bits, weave([t for _x, t in bits], edits)):
            if t == old:
                continue
            if x.tag == N + "t" and "\t" not in t and "\n" not in t:
                x.text = t
                x.set(SPACE, "preserve")
                continue
            r = x.getparent()
            at = r.index(x)
            r.remove(x)
            for y in self._pieces(t):
                r.insert(at, y)
                at += 1

    def _pieces(self, text, tag="t"):
        out = []
        for bit in re.split(r"([\t\n])", text):
            if bit == "\t":
                out.append(el(N + "tab"))
            elif bit == "\n":
                out.append(el(N + "br"))
            elif bit:
                t = el(N + tag, text=bit)
                t.set(SPACE, "preserve")
                out.append(t)
        return out

    def _write(self, r, text, tag="t"):
        for x in self._pieces(text, tag):
            r.append(x)

    def _split(self, x, at):
        """Cut a run in two inside its text x, so that the second half begins at ``at``. → the run of the second half"""
        r = x.getparent()
        if at <= 0 and r.index(x) == (1 if r.find(N + "rPr") is not None else 0):
            return r
        r2 = el(N + "r", dict(r.attrib))
        rp = r.find(N + "rPr")
        if rp is not None:
            r2.append(copy.deepcopy(rp))
        rest = list(r)[r.index(x) + 1:]
        if at <= 0:
            rest = [x] + rest
        elif x.tag == N + "t" and at < len(x.text or ""):
            t = el(N + "t", text=x.text[at:])
            t.set(SPACE, "preserve")
            r2.append(t)
            x.text = x.text[:at]
            x.set(SPACE, "preserve")
        for y in rest:
            r2.append(y)
        r.addnext(r2)
        return r2

    def _suggest(self, bits, a, b, new):
        """Strike out a…b and put ``new`` behind it, both as suggestions."""
        pos, first, look = 0, None, None
        for x, t in bits:
            lo, hi = max(a, pos), min(b, pos + len(t))
            if hi > lo:
                r = self._split(x, lo - pos)
                y = next(k for k in r if k.tag != N + "rPr")
                if hi < pos + len(t):
                    self._split(y, hi - lo)
                elif r.index(y) + 1 < len(r):
                    self._split(r[r.index(y) + 1], 0)
                look = look if look is not None else r.find(N + "rPr")
                mine = r.getparent() if r.getparent().tag == N + "ins" and r.getparent().get(N + "author") == "Easy" else None
                if mine is not None:                              # my own words of a moment ago: just gone
                    mine.remove(r)
                    first = first if first is not None else mine
                else:
                    d = self._mark("del")
                    r.addprevious(d)
                    d.append(r)
                    for k in list(r):
                        if k.tag == N + "t":
                            q = el(N + "delText", text=k.text)
                            q.set(SPACE, "preserve")
                            r.replace(k, q)
                    first = d
            elif a == b and first is None and pos <= a <= pos + len(t) and (a > pos or pos == 0):
                look = x.getparent().find(N + "rPr")
                if a == 0:
                    r = self._split(x, 0)
                    first = ("before", r)
                else:
                    self._split(x, a - pos)
                    first = x.getparent()
            pos += len(t)
        if new:
            m, r = self._mark("ins"), el(N + "r")
            if look is not None:
                r.append(copy.deepcopy(look))
            self._write(r, new)
            m.append(r)
            if isinstance(first, tuple):
                first[1].addprevious(m)
            else:
                up = first
                while up.getparent().tag == N + "ins":           # a suggestion may not stand in a suggestion
                    up = up.getparent()
                up.addnext(m)

    # -- new paragraphs
    def _new(self, kind, text, like=None):
        p = el(N + "p")
        pp = el(N + "pPr")
        if like is not None and kind == "p":
            old = like.find(N + "pPr")
            if old is not None:
                pp = copy.deepcopy(old)
                for x in pp.findall(N + "sectPr") + pp.findall(N + "pPrChange"):
                    pp.remove(x)
        elif kind[0] == "h":
            sid = self.byname.get(f"heading {kind[1]}")
            if sid:
                pp.append(el(N + "pStyle", {N + "val": sid}))
            else:
                pp.append(el(N + "spacing", {N + "before": 240, N + "after": 80}))
                pp.append(el(N + "outlineLvl", {N + "val": int(kind[1]) - 1}))
        elif kind in ("li", "ol"):
            self._point(pp, kind)
        if self.track:
            rp = pp.find(N + "rPr")
            rp = rp if rp is not None else el(N + "rPr")
            rp.insert(0, self._mark("ins"))
            _place(pp, rp, PPR)
        if len(pp):
            p.append(pp)
        base = next((x for x in like.iter(N + "rPr") if x.getparent().tag == N + "r"), None) if like is not None and kind == "p" else None
        for w, b, i in runs_of(text):
            r, rp = el(N + "r"), copy.deepcopy(base) if base is not None else el(N + "rPr")
            if b:
                _place(rp, el(N + "b"), RPR)
            if i:
                _place(rp, el(N + "i"), RPR)
            if kind[0] == "h" and not self.byname.get(f"heading {kind[1]}"):
                _place(rp, el(N + "b"), RPR)
                _place(rp, el(N + "sz", {N + "val": {"1": 36, "2": 30, "3": 26}.get(kind[1], 24)}), RPR)
            if len(rp):
                r.append(rp)
            self._write(r, w)
            if self.track:
                m = self._mark("ins")
                m.append(r)
                r = m
            p.append(r)
        return p

    def _point(self, pp, kind):
        """A point looks like the points this document already has; else like Word's own; else a dot is drawn."""
        fmt = "bullet" if kind == "li" else "decimal"
        nn = next((t for k, t, _e in self.p.rels(self.main).values() if k == "numbering"), None)
        kinds = {}
        if nn:
            t = self.p.tree(nn)
            ab = {a.get(N + "abstractNumId"): next((f.get(N + "val") for f in a.iter(N + "numFmt")), "") for a in t.iter(N + "abstractNum")}
            for x in t.iter(N + "num"):
                a = x.find(N + "abstractNumId")
                kinds[x.get(N + "numId")] = ab.get(a.get(N + "val")) if a is not None else ""
        for q in self.all:
            np = q.find(f"{N}pPr/{N}numPr") if q is not None else None
            if np is not None and np.find(N + "numId") is not None and kinds.get(np.find(N + "numId").get(N + "val")) == fmt:
                for k in ("pStyle", "numPr", "spacing", "ind"):
                    x = q.find(f"{N}pPr/{N}{k}")
                    if x is not None:
                        _place(pp, copy.deepcopy(x), PPR)
                return
        sid = self.byname.get("list bullet" if kind == "li" else "list number")
        if sid:
            pp.append(el(N + "pStyle", {N + "val": sid}))
            return
        num = next((k for k, v in kinds.items() if v == fmt), None) or self._numbering(nn, fmt)
        pp.append(el(N + "numPr", {}, el(N + "ilvl", {N + "val": 0}), el(N + "numId", {N + "val": num})))

    def _numbering(self, nn, fmt):
        if nn is None:
            nn = "word/numbering.xml"
            self.p.add(nn, f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:numbering xmlns:w="{W}"/>'.encode(), "application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml")
            self.p.relate(self.main, "numbering", nn)
        t = self.p.touch(nn)
        a = max([0] + [int(x.get(N + "abstractNumId")) for x in t.iter(N + "abstractNum")]) + 1
        n = max([0] + [int(x.get(N + "numId")) for x in t.iter(N + "num")]) + 1
        ab = el(N + "abstractNum", {N + "abstractNumId": a}, el(N + "multiLevelType", {N + "val": "hybridMultilevel"}),
                el(N + "lvl", {N + "ilvl": 0}, el(N + "start", {N + "val": 1}), el(N + "numFmt", {N + "val": fmt}), el(N + "lvlText", {N + "val": "•" if fmt == "bullet" else "%1."}), el(N + "lvlJc", {N + "val": "left"}),
                   el(N + "pPr", {}, el(N + "ind", {N + "left": 720, N + "hanging": 360}))))
        olds = t.findall(N + "abstractNum")
        (olds[-1].addnext(ab) if olds else t.insert(0, ab))
        nu = el(N + "num", {N + "numId": n}, el(N + "abstractNumId", {N + "val": a}))
        news = t.findall(N + "num")
        (news[-1].addnext(nu) if news else ab.addnext(nu))
        return n

    def _behind(self, p):
        """What a new block is put behind: the paragraph; for one in a table that is asked from outside, still the paragraph."""
        return p

    def _put(self, p, items):
        self.p.touch(self.main)
        if p is None:
            for x in reversed(items):
                self.body.insert(0, x)
            return
        at = self._behind(p)
        for x in items:
            at.addnext(x)
            at = x

    def put_after(self, p, text, like=None):
        items = [self._new(k, t, like) for k, t in lines_of(text)]
        if p is not None and p.find(f"{N}pPr/{N}sectPr") is not None and items:           # the end of a section stays the end
            sect = p.find(f"{N}pPr/{N}sectPr")
            pp = items[-1].find(N + "pPr")
            if pp is None:
                pp = el(N + "pPr")
                items[-1].insert(0, pp)
            _place(pp, sect, PPR)
        self._put(p, items)

    def table_after(self, p, rows):
        t = el(N + "tbl", {}, el(N + "tblPr", {}, el(N + "tblW", {N + "w": 5000, N + "type": "pct"}), el(N + "tblBorders", {}, *[el(N + s, {N + "val": "single", N + "sz": 4, N + "space": 0, N + "color": "BFC5CC"}) for s in ("top", "left", "bottom", "right", "insideH", "insideV")])),
               el(N + "tblGrid", {}, *[el(N + "gridCol", {N + "w": 9000 // len(rows[0])}) for _ in rows[0]]))
        for i, line in enumerate(rows):
            r = el(N + "tr")
            tp = el(N + "trPr")
            if i == 0:
                tp.append(el(N + "tblHeader"))
            if self.track:
                tp.append(self._mark("ins"))
            if len(tp):
                r.append(tp)
            for c in line:
                cp = el(N + "tcPr", {}, el(N + "tcW", {N + "w": 0, N + "type": "auto"}))
                if i == 0:
                    cp.append(el(N + "shd", {N + "val": "clear", N + "color": "auto", N + "fill": "E7F5EE"}))
                r.append(el(N + "tc", {}, cp, self._new("p", f"**{c}**" if i == 0 and c and "*" not in c else c)))
            t.append(r)
        self._put(self._outside(p), [t, el(N + "p")])

    def _outside(self, p):
        return p

    def remove(self, p):
        self.p.touch(self._part(p))
        if self.track:
            n = len(self.text_of(p))
            if n:
                self._suggest(self._bits(p), 0, n, "")
            pp = p.find(N + "pPr")
            if pp is None:
                pp = el(N + "pPr")
                p.insert(0, pp)
            rp = pp.find(N + "rPr")
            if rp is None:
                rp = el(N + "rPr")
                _place(pp, rp, PPR)
            rp.insert(0, self._mark("del"))
            self._forget(p)
            return
        box = p.getparent()
        only = box.tag == N + "tc" and len([x for x in box if x.tag == N + "p"]) == 1
        if only or p.find(f"{N}pPr/{N}sectPr") is not None:           # a cell needs a paragraph; a section needs its end
            for x in list(p):
                if x.tag != N + "pPr":
                    p.remove(x)
            tr = box.getparent() if only else None
            if tr is not None and tr.tag == N + "tr" and not "".join(tr.itertext()).strip() and not any(x.tag == N + "drawing" for x in tr.iter()):
                t = tr.getparent()
                t.remove(tr)
                if not t.findall(N + "tr"):
                    t.getparent().remove(t)
        else:
            box.remove(p)
        self._forget(p)

    def _forget(self, p):
        self.all = [None if x is p else x for x in self.all]

    def move(self, ps, to):
        if self.track or any(p.getparent() is not self.body for p in ps):
            raise Cant("Moving works for paragraphs outside tables, and not as a suggestion. I can take it out here and write it there instead.")
        self.p.touch(self.main)
        for p in ps:
            self.body.remove(p)
        self._put(to, ps)

    # -- the look
    def style(self, p, s):
        self.p.touch(self._part(p))
        if "align" in s:
            pp = p.find(N + "pPr")
            if pp is None:
                pp = el(N + "pPr")
                p.insert(0, pp)
            _place(pp, el(N + "jc", {N + "val": "both" if s["align"] == "justify" else s["align"]}), PPR)
        for r in p.iter(N + "r"):
            rp = r.find(N + "rPr")
            if rp is None:
                rp = el(N + "rPr")
                r.insert(0, rp)
            for k, tag in (("bold", "b"), ("italic", "i")):
                if k in s:
                    _place(rp, el(N + tag, {} if s[k] else {N + "val": 0}), RPR)
            if "underline" in s:
                _place(rp, el(N + "u", {N + "val": "single" if s["underline"] else "none"}), RPR)
            if "color" in s:
                _place(rp, el(N + "color", {N + "val": s["color"]}), RPR)
            if "size" in s:
                _place(rp, el(N + "sz", {N + "val": round(s["size"] * 2)}), RPR)

    def heading(self, p, lv):
        self.p.touch(self._part(p))
        pp = p.find(N + "pPr")
        if pp is None:
            pp = el(N + "pPr")
            p.insert(0, pp)
        for k in ("pStyle", "outlineLvl", "numPr"):
            x = pp.find(N + k)
            if x is not None:
                pp.remove(x)
        if lv:
            sid = self.byname.get(f"heading {lv}")
            if sid:
                _place(pp, el(N + "pStyle", {N + "val": sid}), PPR)
            else:
                _place(pp, el(N + "outlineLvl", {N + "val": lv - 1}), PPR)
                self.style(p, {"bold": True, "size": {1: 18, 2: 15, 3: 13}.get(lv, 12)})

    def save(self):
        st = next((t for k, t, _e in self.p.rels(self.main).values() if k == "settings"), None)
        if st:
            d = self.p.tree(st).find(N + "documentProtection")
            if d is not None and d.get(N + "enforcement") in ("1", "true", "on") and d.get(N + "edit") != "trackedChanges":
                raise Cant("This document is protected against changes in Word. Take the protection away first.")
        return self.p.save()


__all__ = ["Docx", "OD"]
