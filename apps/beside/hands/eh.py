"""EasyOffice's own documents and presentations (.ehdoc, .ehslides)."""
import json
import re

from . import Cant, clip, colour, row, words
from .deck import HOW as DECK
from .deck import Deck
from .ooxml import weave, word_edits
from .prose import HOW as PROSE
from .prose import Prose, lines_of, runs_of

PARA = {"p", "h1", "h2", "h3", "h4", "li", "td", "th", "blockquote", "pre", "div"}


def _load(data):
    try:
        d = json.loads(data or b"{}")
    except ValueError:
        raise Cant("This file is damaged.") from None
    return d if isinstance(d, dict) else {}


def fragment(html):
    from lxml import html as lh
    return lh.fragment_fromstring(html or "<p></p>", create_parent="div")


def text_nodes(p):
    """[(element, 'text' or 'tail', words)] of one paragraph; what belongs to a paragraph inside it is not its own."""
    out = []

    def walk(e, own):
        if own and e.tag != "br":
            out.append((e, "text", e.text or ""))
        for k in e:
            if not isinstance(k.tag, str):
                continue
            inner = own and k.tag not in PARA and k.tag not in ("ul", "ol", "table", "tbody", "tr")
            if inner and k.tag == "br":
                out.append((k, "br", "\n"))
            elif inner:
                walk(k, True)
            if own:
                out.append((k, "tail", k.tail or ""))
    walk(p, True)
    return out


def text_of(p):
    return re.sub(r"[ \t\r]*\n?[ \t]+", " ", "".join(t for _e, k, t in text_nodes(p))) if p.tag != "pre" else "".join(t for _e, _k, t in text_nodes(p))


def set_text(p, new):
    from lxml import etree
    bits = text_nodes(p)
    old = "".join(t for _e, _k, t in bits)
    if old.strip() != old:                                       # spaces around the words in the file are not words
        new = old[:len(old) - len(old.lstrip())] + new + old[len(old.rstrip()):]
    for (e, k, t), n in reversed(list(zip(bits, weave([t for _e, _k, t in bits], word_edits(old, new))))):
        if n == t:
            continue
        if k == "br":
            b = e.getprevious()
            tail = n + (e.tail or "")
            if b is not None:
                b.tail = (b.tail or "") + tail
            else:
                e.getparent().text = (e.getparent().text or "") + tail
            e.tail = None
            e.getparent().remove(e)
            continue
        first, *more = n.split("\n") if p.tag != "pre" else [n]
        if k == "text":
            e.text = first
            for i, m in enumerate(more):
                b = etree.Element("br")
                b.tail = m
                e.insert(i, b)
        else:
            e.tail = first
            at = e
            for m in more:
                b = etree.Element("br")
                at_tail, at.tail = at.tail, None
                at.addnext(b)
                at.tail = at_tail
                b.tail = m
                at = b


def html_of(kind, text):
    import html as H
    body = "".join(f"{'<strong>' * b}{'<em>' * i}{H.escape(w)}{'</em>' * i}{'</strong>' * b}" for w, b, i in runs_of(text))
    return f"<li>{body}</li>" if kind in ("li", "ol") else f"<{kind}>{body}</{kind}>"


def blocks(text):
    """Simple markdown → html blocks"""
    out, lst = [], None
    for k, t in lines_of(text):
        want = {"li": "ul", "ol": "ol"}.get(k)
        if lst and want != lst:
            out.append(f"</{lst}>")
        if want and want != lst:
            out.append(f"<{want}>")
        lst = want
        out.append(html_of(k, t))
    return "".join(out) + (f"</{lst}>" if lst else "")


def css(e, name, value):
    st = dict(x.split(":", 1) for x in (e.get("style") or "").split(";") if ":" in x)
    st = {k.strip(): v.strip() for k, v in st.items()}
    if value is None:
        st.pop(name, None)
    else:
        st[name] = value
    if st:
        e.set("style", ";".join(f"{k}:{v}" for k, v in st.items()))
    else:
        e.attrib.pop("style", None)


DOC_MORE = """
"style" also takes "highlight" (a colour behind the words), "strike", "font" ("Georgia"), and "words": "exact words in the paragraph" when only these words should look different.
{"op":"list","at":"P3-P6","kind":"points"}  kind: points, numbers, check or none
{"op":"quote","at":"P4"}  a quotation; "off": true makes it normal text again"""
FONT = re.compile(r"[\w \-]{1,60}")


class EhDoc(Prose):
    HOW = PROSE.replace("\nChange as little", DOC_MORE + "\nChange as little")

    def do_style(self, op):
        s = {}
        if op.get("highlight"):
            s["highlight"] = colour(op["highlight"])
        if "strike" in op:
            s["strike"] = bool(op["strike"])
        if op.get("font"):
            if not FONT.fullmatch(str(op["font"])):
                raise Cant("I do not know that font.")
            s["font"] = str(op["font"])
        for k in ("bold", "italic", "underline"):
            if k in op:
                s[k] = bool(op[k])
        if op.get("color"):
            s["color"] = colour(op["color"])
        only = str(op.get("words") or "").strip()
        if not only and not {"highlight", "strike", "font"} & set(s):
            return super().do_style(op)
        if op.get("size"):
            try:
                s["size"] = max(6, min(96, float(op["size"])))
            except (TypeError, ValueError):
                raise Cant("The size has to be a number.") from None
        if not s:
            raise Cant("How it should look is missing.")
        ps, rows = self._span(op.get("at")), []
        for p in ps:
            if only and not self._mark(p, only, s):
                continue
            if not only:
                self.style(p, {**s, **({"align": op["align"]} if op.get("align") in ("left", "center", "right", "justify") else {})})
            rows.append(row(self.name(p), only or self.text_of(p), ", ".join(k if v is True else f"not {k}" if v is False else f"{k} {v}" for k, v in s.items()), True))
        if not rows:
            raise Cant(f"“{clip(only, 60)}” is not in there.")
        return {"say": f"Format {f'“{clip(only, 40)}”' if only else self.name(ps[0])}", "rows": rows[:50], "more": max(0, len(rows) - 50)}

    def _mark(self, p, only, s):
        """Only these words of a paragraph, wherever they stand in it (also when they run over bold and normal text)."""
        bits = text_nodes(p)
        full, at, spans = "".join(t for _e, _k, t in bits), 0, []
        rx = re.compile(r"\s+".join(re.escape(w) for w in only.split()))
        for m in rx.finditer(full):
            spans.append(m.span())
        if not spans:
            return False
        todo = []
        for e, k, t in bits:
            here = [(max(a, at) - at, min(b, at + len(t)) - at) for a, b in spans if a < at + len(t) and b > at]
            if here and k != "br":
                todo.append((e, k, t, here))
            at += len(t)
        for e, k, t, here in reversed(todo):
            new, last = [], 0
            for a, b in here:
                box = self._box(e, s)
                inner = box
                while len(inner):
                    inner = inner[0]
                inner.text = t[a:b]
                new.append((t[last:a], box))
                last = b
            rest = t[last:]
            if k == "text":
                e.text = new[0][0]
                spot = 0
                for i, (_x, box) in enumerate(new):
                    box.tail = new[i + 1][0] if i + 1 < len(new) else rest
                    e.insert(spot, box)
                    spot += 1
            else:
                e.tail = new[0][0]
                up, spot = e.getparent(), e.getparent().index(e) + 1
                for i, (_x, box) in enumerate(new):
                    box.tail = new[i + 1][0] if i + 1 < len(new) else rest
                    up.insert(spot, box)
                    spot += 1
        return True

    @staticmethod
    def _box(e, s):
        """The wrapping for a look: <strong><span style=…>"""
        out = []
        for k, tag in (("bold", "strong"), ("italic", "em"), ("underline", "u"), ("strike", "s")):
            if s.get(k):
                out.append(e.makeelement(tag))
        st = [f"{n}:{v}" for n, v in (("color", "#" + s["color"].lower() if "color" in s else ""), ("background-color", "#" + s["highlight"].lower() if "highlight" in s else ""),
                                      ("font-size", f"{s['size']:g}pt" if "size" in s else ""), ("font-family", s.get("font", "")), ("font-weight", "normal" if s.get("bold") is False else ""), ("font-style", "normal" if s.get("italic") is False else "")) if v]
        if st or not out:
            out.append(e.makeelement("span", {"style": ";".join(st)} if st else {}))
        for a, b in zip(out, out[1:]):
            a.append(b)
        return out[0]

    def do_list(self, op):
        ps, kind = self._span(op.get("at")), str(op.get("kind") or "points").lower()
        if kind not in ("points", "numbers", "check", "none"):
            raise Cant("A list has points, numbers or boxes to tick.")
        if any(p.tag in ("td", "th") for p in ps):
            raise Cant("Cells of a table cannot become a list.")
        rows = [row(self.name(p), self.text_of(p), kind if kind != "none" else "normal text", True) for p in ps]
        if kind == "none":
            for p in ps:
                self._out_of_list(p)
            return {"say": f"Make {self.name(ps[0])} normal text", "rows": rows, "more": 0}
        lst = self.root.makeelement("ol" if kind == "numbers" else "ul", {"data-type": "check"} if kind == "check" else {})
        for p in ps:
            self._out_of_list(p)
        ps[0].addprevious(lst)
        for p in ps:
            p.tail = None
            p.tag = "li"
            if kind == "check":
                p.set("data-checked", "false")
            lst.append(p)
        return {"say": f"Make {'numbers' if kind == 'numbers' else 'boxes to tick' if kind == 'check' else 'points'} of {len(ps)} paragraph{'s' * (len(ps) != 1)}", "rows": rows, "more": 0}

    def _out_of_list(self, p):
        if p.tag != "li":
            p.tag = "p"
            return
        lst = p.getparent()
        if lst.getparent() is not self.root:
            raise Cant("A list inside a list I leave as it is.")
        rest = lst.makeelement(lst.tag, dict(lst.attrib))
        for li in list(p.itersiblings()):
            rest.append(li)
        p.tail = None
        lst.addnext(p)
        p.tag = "p"
        p.attrib.pop("data-checked", None)
        if len(rest):
            p.addnext(rest)
        if not len(lst):
            self.root.remove(lst)

    def do_quote(self, op):
        ps = self._span(op.get("at"))
        if any(p.tag in ("td", "th", "li") for p in ps):
            raise Cant("A point or a cell cannot become a quotation.")
        for p in ps:
            p.tag = "p" if op.get("off") else "blockquote"
        return {"say": f"Make {self.name(ps[0])} {'normal text' if op.get('off') else 'a quotation'}", "rows": [row(self.name(p), self.text_of(p), "normal text" if op.get("off") else "quotation", True) for p in ps], "more": 0}

    def __init__(self, data):
        self.doc = _load(data)
        self.root = fragment(self.doc.get("html") or "<p></p>")
        if self.root.text and self.root.text.strip():
            from lxml import etree
            p = etree.Element("p")
            p.text, self.root.text = self.root.text, None
            self.root.insert(0, p)
        self.all = [e for e in self.root.iterdescendants() if isinstance(e.tag, str) and e.tag in PARA and self._own(e)]

    @staticmethod
    def _own(e):
        kids = [k for k in e if isinstance(k.tag, str)]
        return any(t.strip() for _e, _k, t in text_nodes(e)) or not any(k.tag in PARA or k.tag in ("ul", "ol", "table") for k in kids)

    def everywhere(self):
        return [p for p in self.all if p is not None]

    def last(self):
        return next((p for p in reversed(self.all) if p is not None), None)

    def text_of(self, p):
        return text_of(p).strip()

    def level_of(self, p):
        return int(p.tag[1]) if re.fullmatch("h[1-6]", p.tag) else 0

    def where_of(self, p):
        c = p if p.tag in ("td", "th") else next((a for a in p.iterancestors("td", "th")), None)
        if c is not None:
            tr = c.getparent()
            t = next(tr.iterancestors("table"), None)
            rows = list(t.iter("tr")) if t is not None else [tr]
            return f"table row {rows.index(tr) + 1}, cell {list(tr).index(c) + 1}"
        return "point" if p.tag == "li" or p.getparent().tag == "li" else ""

    def set_text(self, p, new):
        set_text(p, new)

    def _top(self, p):
        """The block at the top level that p stands in."""
        while p.getparent() is not self.root:
            p = p.getparent()
        return p

    def _put(self, p, html):
        els = list(fragment(html))
        for e in els:
            e.tail = None
        if p is None:
            for e in reversed(els):
                self.root.insert(0, e)
            return
        if p.tag == "li" and len(els) == 1 and els[0].tag == p.getparent().tag:      # points join the list they stand behind
            at = p
            for li in list(els[0]):
                at.addnext(li)
                at = li
            return
        if p.tag in ("td", "th"):
            for e in els:
                p.append(e)
            return
        at = p if p.getparent() is self.root or p.getparent().tag in ("td", "th", "blockquote") else self._top(p)
        if p.tag == "li" and p.getnext() is not None and p.getparent().getparent() is self.root:       # in the middle of a list: the list is cut in two
            lst = p.getparent()
            rest = lst.makeelement(lst.tag, dict(lst.attrib))
            for li in list(p.itersiblings()):
                rest.append(li)
            lst.addnext(rest)
            at = lst
        for e in els:
            at.addnext(e)
            at = e

    def put_after(self, p, text, like=None):
        self._put(p, blocks(text))

    def table_after(self, p, rows):
        import html as H
        self._put(self._top(p) if p is not None else None, "<table><tbody>" + "".join("<tr>" + "".join(f"<{'td' if i else 'th'}>{H.escape(c)}</{'td' if i else 'th'}>" for c in r) + "</tr>" for i, r in enumerate(rows)) + "</tbody></table><p></p>")

    def remove(self, p):
        if p.tag in ("td", "th"):
            for k in list(p):
                p.remove(k)
            p.text = None
            tr = p.getparent()
            if not "".join(tr.itertext()).strip():
                t = tr.getparent()
                t.remove(tr)
                if not "".join(t.itertext()).strip():
                    t = t if t.tag == "table" else t.getparent()
                    t.getparent().remove(t)
        else:
            up = p.getparent()
            p.tail = None
            up.remove(p)
            while up is not self.root and up.tag in ("ul", "ol", "blockquote") and not len(up) and not (up.text or "").strip():
                p, up = up, up.getparent()
                up.remove(p)
        self.all = [None if x is p or x is not None and x.getparent() is None else x for x in self.all]

    def move(self, ps, to):
        if any(p.getparent() is not self.root for p in ps):
            raise Cant("Moving works for whole paragraphs, not for points or cells.")
        for p in ps:
            p.tail = None
            self.root.remove(p)
        at = self._top(to) if to is not None else None
        for i, p in enumerate(ps):
            if at is None:
                self.root.insert(i, p)
            else:
                at.addnext(p)
                at = p

    def style(self, p, s):
        for k, tag in (("bold", "strong"), ("italic", "em"), ("underline", "u"), ("strike", "s")):
            if k not in s:
                continue
            for e in list(p.iter(tag, {"strong": "b", "em": "i"}.get(tag, "u"))):
                if e is not p:
                    e.drop_tag()
            if s[k]:
                self._wrap(p, p.makeelement(tag))
        inner = [k for k in ("color", "size", "highlight", "font") if k in s]
        if inner:
            sp = p.makeelement("span")
            if "color" in s:
                css(sp, "color", "#" + s["color"].lower())
            if "size" in s:
                css(sp, "font-size", f"{s['size']:g}pt")
            if "highlight" in s:
                css(sp, "background-color", "#" + s["highlight"].lower())
            if "font" in s:
                css(sp, "font-family", s["font"])
            self._wrap(p, sp)
        if "align" in s:
            css(p, "text-align", s["align"])

    @staticmethod
    def _wrap(p, box):
        box.text, p.text = p.text, None
        for k in list(p):
            if k.tag in PARA or k.tag in ("ul", "ol", "table"):
                break
            box.append(k)
        p.insert(0, box)

    def heading(self, p, lv):
        if p.tag in ("td", "th", "li"):
            raise Cant("A point or a cell cannot become a heading.")
        p.tag = f"h{lv}" if lv else "p"

    def save(self):
        from lxml import etree
        self.doc["html"] = (self.root.text or "") + "".join(etree.tostring(e, encoding="unicode", method="html") for e in self.root)
        from apps.office.views import clean
        return json.dumps(clean("doc", self.doc), ensure_ascii=False, separators=(",", ":")).encode()


SLIDES_MORE = """
Every slide is 960 wide and 540 high. S2#ab12 names one thing (a text box, shape, table, picture) on slide 2 by its sign, as it stands in what is marked.
"style" also takes "underline", "align", "font", and "at": ["S1.1","S2.1"] for several texts.
{"op":"background","at":"S3","color":"#0b7a4b"}  or "at":"all"
{"op":"shape","at":"S3","kind":"rect","x":60,"y":420,"w":300,"h":80,"fill":"#dcfce7","text":"Free Wi-Fi"}  kind: rect, round, ellipse, triangle, arrow, star
{"op":"place","at":"S2#ab12","x":60,"y":120,"w":400,"h":200}  move or size one thing
{"op":"paint","at":"S2#ab12","fill":"#0b7a4b","line":"#14532d"}
{"op":"remove","at":"S2#ab12"}
{"op":"grid","at":"S3","rows":[["Plan","Price"],["1 day","50"]],"x":80,"y":150,"w":800,"h":300}  a table on that slide
{"op":"chart","at":"S3","type":"column","title":"Sales","cats":["Jan","Feb"],"series":[{"name":"GMD","values":[10,14]}],"x":120,"y":130,"w":720,"h":360}  column, bar, line, pie, doughnut, area"""
SHAPES = {"rect": "rect", "rectangle": "rect", "round": "round", "rounded": "round", "ellipse": "ellipse", "circle": "ellipse", "oval": "ellipse", "triangle": "triangle", "arrow": "arrow", "star": "star"}


class EhSlides(Deck):
    HOW = DECK.replace("\nSlides are for", SLIDES_MORE + "\nSlides are for")

    also = ("underline", "strike")

    def _one(self, ref):
        m = re.fullmatch(r"\s*[Ss]?(\d+)#([\w-]{1,24})\s*", str(ref or ""))
        if not m:
            raise Cant(f"“{clip(ref, 30)}” does not name one thing on a slide.")
        i = self._s(m[1])
        s = self.all[i][0]
        e = next((e for e in s.get("els") or [] if isinstance(e, dict) and str(e.get("id")) == m[2]), None)
        if e is None:
            raise Cant("That is not on the slide any more.")
        return i, s, e

    @staticmethod
    def _box_of(op, old, least=8):
        out = {}
        for k, top in (("x", 960), ("y", 540), ("w", 1200), ("h", 800)):
            v = op.get(k, old.get(k))
            try:
                out[k] = round(max(-200 if k in "xy" else least, min(top, float(v))), 1)
            except (TypeError, ValueError):
                raise Cant("Where it stands and how large it is are numbers.") from None
        return out

    @staticmethod
    def _call(e):
        from lxml import html as lh
        t = str(e.get("text") or "") or (lh.fragment_fromstring(e["html"], create_parent="div").text_content() if e.get("html") else "")
        return clip(re.sub(r"\s+", " ", t).strip() or {"image": "the picture", "chart": "the chart", "table": "the table", "shape": "the shape"}.get(e.get("type"), "this"), 80)

    @staticmethod
    def _ink(e):
        """Words on a light shape are dark (they are white when nobody chose a colour)."""
        f = str(e.get("fill") or "")
        if e.get("text") and re.fullmatch(r"#[0-9a-fA-F]{6}", f) and sum(int(f[i:i + 2], 16) * k for i, k in ((1, .299), (3, .587), (5, .114))) >= 140 and not (e.get("style") or {}).get("color"):
            e.setdefault("style", {})["color"] = "#111827"

    def _new_id(self, s):
        import uuid
        return "z" + uuid.uuid4().hex[:7]

    def do_background(self, op):
        c, ref = "#" + colour(op.get("color")).lower(), str(op.get("at") or "all").strip().lower()
        which = [i for i, x in enumerate(self.all) if x is not None] if ref in ("all", "*", "every") else [self._s(r) for r in (op["at"] if isinstance(op.get("at"), list) else [op.get("at")])]
        for i in which:
            self.all[i][0]["bg"] = c
            self.all[i][0].pop("bgi", None)
        return {"say": f"Background of {'every slide' if len(which) > 1 else self.name(which[0])}", "rows": [row(self.name(i), "", f"background {c}", True) for i in which[:40]], "more": 0}

    def do_shape(self, op):
        i = self._s(op.get("at"))
        kind = SHAPES.get(str(op.get("kind") or "rect").lower())
        if not kind:
            raise Cant(f"I do not know the shape “{clip(op.get('kind'), 30)}”.")
        s = self.all[i][0]
        e = {"id": self._new_id(s), "type": "shape", "shape": kind, **self._box_of(op, {"x": 360, "y": 200, "w": 240, "h": 140}), "fill": "#" + colour(op["fill"]).lower() if op.get("fill") else ""}
        if op.get("text"):
            e["text"] = words(op["text"], 200)
            self._ink(e)
        s.setdefault("els", []).append(e)
        return {"say": f"A new shape on {self.name(i)}", "rows": [row(self.name(i), "", f"{kind} {e.get('text', '')}".strip(), True)], "more": 0}

    def do_place(self, op):
        i, _s, e = self._one(op.get("at"))
        was, new = {k: e.get(k) for k in "xywh"}, self._box_of(op, e)
        e.update(new)
        say = lambda b: f"{b['w']:g} × {b['h']:g} at {b['x']:g}, {b['y']:g}"      # noqa: E731
        return {"say": f"Move “{self._call(e)}” on {self.name(i)}", "rows": [row(self.name(i), say(was), say(new))], "more": 0}

    def do_paint(self, op):
        i, _s, e = self._one(op.get("at"))
        if e.get("type") not in ("shape", "text"):
            raise Cant("Only texts and shapes have a fill.")
        said = []
        if op.get("fill"):
            c = "none" if str(op["fill"]).lower() == "none" else "#" + colour(op["fill"]).lower()
            if e["type"] == "shape":
                e["fill"] = c
                self._ink(e)
            elif c == "none":
                (e.get("style") or {}).pop("bg", None)
            else:
                e.setdefault("style", {})["bg"] = c
            said.append(f"fill {c}")
        if op.get("line") and e["type"] == "shape":
            e["stroke"] = "#" + colour(op["line"]).lower()
            e["sw"] = e.get("sw") or 3
            said.append(f"line {e['stroke']}")
        if not said:
            raise Cant("The colour is missing.")
        return {"say": f"Paint “{self._call(e)}” on {self.name(i)}", "rows": [row(self.name(i), "", ", ".join(said), True)], "more": 0}

    def do_remove(self, op):
        i, s, e = self._one(op.get("at"))
        said = self._call(e)
        s["els"] = [x for x in s["els"] if x is not e]
        self.all[i][1][:] = [None if x is not None and x[1] is e else x for x in self.all[i][1]]
        return {"say": f"Take “{said}” off {self.name(i)}", "rows": [row(self.name(i), said, "(taken out)")], "more": 0}

    def do_grid(self, op):
        i, rows = self._s(op.get("at")), op.get("rows")
        if not isinstance(rows, list) or not rows or not all(isinstance(r, list) and r for r in rows):
            raise Cant("The rows of the table are missing.")
        rows = [[words(c, 300) for c in r[:12]] for r in rows[:30]]
        w = max(map(len, rows))
        s = self.all[i][0]
        s.setdefault("els", []).append({"id": self._new_id(s), "type": "table", **self._box_of(op, {"x": 80, "y": 150, "w": 800, "h": 300}), "rows": [r + [""] * (w - len(r)) for r in rows]})
        return {"say": f"A table on {self.name(i)}", "rows": [row(self.name(i), "", "\n".join(" | ".join(r) for r in rows[:12]))], "more": 0}

    def do_chart(self, op):
        i, kind = self._s(op.get("at")), str(op.get("type") or "column").lower()
        if kind not in ("column", "bar", "line", "pie", "doughnut", "area"):
            raise Cant("I can draw columns, bars, lines, areas and pies.")
        cats = [words(c, 60) for c in op.get("cats") or []][:60] if isinstance(op.get("cats"), list) else []
        series = []
        for x in (op.get("series") or [])[:8] if isinstance(op.get("series"), list) else []:
            v = [float(n) if isinstance(n, (int, float)) and not isinstance(n, bool) else None for n in (x.get("values") or [])[:60]] if isinstance(x, dict) else []
            if v:
                series.append({"name": words(x.get("name"), 60), "values": v})
        if not cats or not series or any(len(x["values"]) != len(cats) for x in series):
            raise Cant("A chart needs names, and a number for each of them.")
        s = self.all[i][0]
        s.setdefault("els", []).append({"id": self._new_id(s), "type": "chart", **self._box_of(op, {"x": 120, "y": 130, "w": 720, "h": 360}), "chart": {"type": kind, "title": words(op.get("title"), 80), "cats": cats, "series": series}})
        return {"say": f"A chart on {self.name(i)}", "rows": [row(self.name(i), "", f"{kind} chart: " + "; ".join(f"{x['name']}: " + ", ".join(f"{c} {v:g}" for c, v in zip(cats, x["values"]) if v is not None) for x in series))], "more": 0}

    def __init__(self, data):
        self.doc = _load(data)
        self.slides = self.doc.setdefault("slides", [])
        self.trees = {}
        self.behind = {}
        self.ready()

    def lines(self, s):
        els = sorted((e for e in s.get("els") or [] if isinstance(e, dict)), key=lambda e: (((e.get("style") or {}).get("role") or "") != "title", float(e.get("y") or 0), float(e.get("x") or 0)))
        for e in els:
            if e.get("type") == "text":
                t = self.trees[id(e)] = fragment(e.get("html"))
                if t.text and t.text.strip():
                    p = t.makeelement("p")
                    p.text, t.text = t.text, None
                    t.insert(0, p)
                for p in t.iterdescendants():
                    if isinstance(p.tag, str) and p.tag in PARA and EhDoc._own(p):
                        yield ("html", e, p)
            elif e.get("type") == "shape" and e.get("text"):
                yield ("shape", e, None)
            elif e.get("type") == "table":
                for i, r in enumerate(e.get("rows") or []):
                    for j in range(len(r)):
                        yield ("cell", e, (i, j))

    def text_of(self, x):
        k, e, p = x
        return text_of(p).strip() if k == "html" else str(e.get("text") or "") if k == "shape" else str(e["rows"][p[0]][p[1]])

    def _keep(self, e):
        from lxml import etree
        t = self.trees[id(e)]
        e["html"] = "".join(etree.tostring(k, encoding="unicode", method="html") for k in t)

    def set_text(self, x, new):
        k, e, p = x
        if k == "html":
            set_text(p, new)
            self._keep(e)
        elif k == "shape":
            e["text"] = new[:200]
        else:
            e["rows"][p[0]][p[1]] = new

    def lines_after(self, s, x, ls):
        k, e, p = x
        if k != "html":
            raise Cant("New lines go into a text, not into a shape or a table.")
        at = p
        for t in ls:
            q = p.makeelement(p.tag, dict(p.attrib))
            q.text = t
            at.addnext(q)
            at = q
        self._keep(e)

    def drop_line(self, x):
        k, e, p = x
        if k == "html":
            p.tail = None
            up = p.getparent()
            up.remove(p)
            if up.tag in ("ul", "ol") and not len(up):
                up.getparent().remove(up)
            self._keep(e)
        elif k == "shape":
            e["text"] = ""
        else:
            e["rows"][p[0]][p[1]] = ""

    def style(self, x, s):
        k, e, p = x
        if k != "html":
            raise Cant("I can format texts, not shapes and tables.")
        if "size" in s:
            e.setdefault("style", {})["size"] = s["size"]
        rest = {a: v for a, v in s.items() if a not in ("size", "align")}
        if "align" in s:
            e.setdefault("style", {})["align"] = s["align"]
        if rest:
            EhDoc.style(EhDoc.__new__(EhDoc), p, rest)
        self._keep(e)

    def title(self, s):
        xs = list(self.lines(s)) if not any(it and it[0] is s for it in self.all) else [x for it in self.all if it and it[0] is s for x in it[1] if x is not None]
        return next((t for x in xs if (t := self.text_of(x))), "")

    def notes(self, s):
        return str(s.get("notes") or "")

    def set_notes(self, s, t):
        s["notes"] = t[:5000]

    def _at(self, s):
        for _ in range(200):
            n = self.behind.get(id(s))
            if n is None or not any(x is n for x in self.slides):
                break
            s = n
        return next(i for i, x in enumerate(self.slides) if x is s)

    def new_slide(self, after, title, ls):
        import uuid

        from apps.office.templates_lib import _bullets
        s = _bullets("s" + uuid.uuid4().hex[:8], title, ls)
        if not ls:
            s["els"] = [e for e in s["els"] if e["id"] != "b"]
        self.slides.insert(self._at(after) + 1 if after is not None else 0, s)
        return s

    def drop(self, s):
        self.slides[:] = [x for x in self.slides if x is not s]

    def move(self, s, to):
        self.drop(s)
        self.slides.insert(self._at(to) + 1 if to is not None else 0, s)

    def save(self):
        from apps.office.views import clean
        return json.dumps(clean("slides", self.doc), ensure_ascii=False, separators=(",", ":")).encode()
