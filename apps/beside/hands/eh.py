"""EasyOffice's own documents and presentations (.ehdoc, .ehslides)."""
import json
import re

from . import Cant
from .deck import Deck
from .ooxml import weave, word_edits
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


class EhDoc(Prose):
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
        for k, tag in (("bold", "strong"), ("italic", "em"), ("underline", "u")):
            if k not in s:
                continue
            for e in list(p.iter(tag, {"strong": "b", "em": "i"}.get(tag, "u"))):
                if e is not p:
                    e.drop_tag()
            if s[k]:
                self._wrap(p, p.makeelement(tag))
        inner = [k for k in ("color", "size") if k in s]
        if inner:
            sp = p.makeelement("span")
            if "color" in s:
                css(sp, "color", "#" + s["color"].lower())
            if "size" in s:
                css(sp, "font-size", f"{s['size']:g}pt")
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


class EhSlides(Deck):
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
        rest = {a: v for a, v in s.items() if a != "size"}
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
