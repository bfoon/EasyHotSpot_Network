"""PowerPoint files, changed in their own XML: the design, the pictures and the movements stay."""
import copy
import posixpath
import re

from . import Cant
from .deck import Deck
from .ooxml import OD, Package, el, weave, word_edits, xml

A = "http://schemas.openxmlformats.org/drawingml/2006/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
AN, PN, R = f"{{{A}}}", f"{{{P}}}", f"{{{OD}}}"
NS = f'xmlns:a="{A}" xmlns:r="{OD}" xmlns:p="{P}"'
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
CTP = "application/vnd.openxmlformats-officedocument.presentationml."
RP = "ln noFill solidFill gradFill blipFill pattFill grpFill effectLst effectDag highlight uLnTx uLn uFillTx uFill latin ea cs sym hlinkClick hlinkMouseOver rtl extLst".split()


class Pptx(Deck):
    def __init__(self, data):
        self.p = Package(data)
        self.main = next((t for k, t, _e in self.p.rels("").values() if k == "officeDocument"), "ppt/presentation.xml")
        root = self.p.tree(self.main)
        if root.tag != PN + "presentation":
            raise Cant("This PowerPoint file is in the “strict” format. Save it as a normal .pptx once, then I can work on it.")
        rels = self.p.rels(self.main)
        self.ids = root.find(PN + "sldIdLst")
        self.slides = []
        for s in self.ids if self.ids is not None else ():
            t = rels.get(s.get(R + "id"))
            if t and self.p.has(t[1]):
                self.slides.append({"el": s, "part": t[1], "rid": s.get(R + "id")})
        self.behind = {}
        self.ready()

    def _live(self, s):
        for _ in range(200):
            nxt = self.behind.get(id(s))
            if nxt is None or nxt["el"].getparent() is None:
                return s
            s = nxt
        return s

    def _all(self, s):
        return [x for x in self.p.tree(s["part"]).iter(AN + "p") if not any(a.tag == "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback" for a in x.iterancestors())]

    def lines(self, s):
        return [(s, x) for x in self._all(s) if not self._field(x)]

    @staticmethod
    def _field(p):
        """Slide number, date, footer: not a text of this slide."""
        sp = next(p.iterancestors(PN + "sp"), None)
        ph = sp.find(f".//{PN}ph") if sp is not None else None
        return ph is not None and ph.get("type") in ("sldNum", "dt", "ftr")

    def _bits(self, p):
        out = []
        for x in p:
            if x.tag in (AN + "r", AN + "fld"):
                t = x.find(AN + "t")
                if t is not None:
                    out.append((t, t.text or "", x))
            elif x.tag == AN + "br":
                out.append((x, "\n", x))
        return out

    def text_of(self, x):
        return "".join(t for _e, t, _r in self._bits(x[1]))

    def _set(self, p, new):
        bits = self._bits(p)
        words_ = [(t, s, r) for t, s, r in bits]
        if not any(t.tag == AN + "t" for t, _s, _r in words_):
            r = el(AN + "r")
            end = p.find(AN + "endParaRPr")
            if end is not None:
                rp = copy.deepcopy(end)
                rp.tag = AN + "rPr"
                r.append(rp)
            r.append(el(AN + "t", text=new))
            (end.addprevious(r) if end is not None else p.append(r))
            return
        texts = weave([s for _t, s, _r in words_], word_edits("".join(s for _t, s, _r in words_), new))
        for (t, s, r), n in zip(words_, texts):
            if n == s:
                continue
            if t.tag == AN + "br":
                if n == "":
                    p.remove(t)
                    continue
                near = next((q for _t, _s, q in words_ if q.tag == AN + "r"), None)
                q = copy.deepcopy(near)
                q.find(AN + "t").text = n
                p.replace(t, q)
                continue
            if n == "" and r.tag == AN + "r":
                p.remove(r)
                continue
            first, *more = n.split("\n")
            t.text = first
            at = r
            for m in more:
                b = el(AN + "br")
                rp = r.find(AN + "rPr")
                if rp is not None:
                    b.append(copy.deepcopy(rp))
                q = copy.deepcopy(r)
                q.find(AN + "t").text = m
                at.addnext(b)
                b.addnext(q)
                at = q

    def set_text(self, x, new):
        self.p.touch(x[0]["part"])
        self._set(x[1], new)

    def lines_after(self, s, x, ls):
        self.p.touch(x[0]["part"])
        at = x[1]
        for t in ls:
            q = copy.deepcopy(x[1])
            for f in q.findall(AN + "fld"):
                q.remove(f)
            self._set(q, t)
            at.addnext(q)
            at = q

    def drop_line(self, x):
        self.p.touch(x[0]["part"])
        self._still(x[0])
        box = x[1].getparent()
        if len(box.findall(AN + "p")) > 1:
            box.remove(x[1])
        else:
            for k in list(x[1]):
                if k.tag in (AN + "r", AN + "br", AN + "fld"):
                    x[1].remove(k)

    def _still(self, s):
        """Movements that point at single paragraphs would point at the wrong ones: they go."""
        t = self.p.tree(s["part"])
        tm = t.find(PN + "timing")
        if tm is not None and next(tm.iter(PN + "pRg"), None) is not None:
            t.remove(tm)

    def style(self, x, s):
        self.p.touch(x[0]["part"])
        for r in x[1].findall(AN + "r"):
            rp = r.find(AN + "rPr")
            if rp is None:
                rp = el(AN + "rPr")
                r.insert(0, rp)
            for k, a in (("bold", "b"), ("italic", "i")):
                if k in s:
                    rp.set(a, "1" if s[k] else "0")
            if "size" in s:
                rp.set("sz", str(round(s["size"] * 100)))
            if "color" in s:
                for o in [y for y in rp if y.tag[len(AN):] in RP[1:7]]:
                    rp.remove(o)
                f = el(AN + "solidFill", {}, el(AN + "srgbClr", {"val": s["color"]}))
                nxt = next((y for y in rp if isinstance(y.tag, str) and y.tag != AN + "ln"), None)
                (rp.append(f) if nxt is None else nxt.addprevious(f))

    def title(self, s):
        for sp in self.p.tree(s["part"]).iter(PN + "sp"):
            ph = sp.find(f"{PN}nvSpPr/{PN}nvPr/{PN}ph")
            if ph is not None and ph.get("type") in ("title", "ctrTitle"):
                return " ".join("".join(t for _e, t, _r in self._bits(p)) for p in sp.iter(AN + "p")).strip()
        return next((t for p in self._all(s) if (t := "".join(t for _e, t, _r in self._bits(p)).strip())), "")

    # -- notes
    def _notes_box(self, s):
        n = next((t for k, t, _e in self.p.rels(s["part"]).values() if k == "notesSlide"), None)
        if not n or not self.p.has(n):
            return None, None
        for sp in self.p.tree(n).iter(PN + "sp"):
            ph = sp.find(f"{PN}nvSpPr/{PN}nvPr/{PN}ph")
            if ph is not None and ph.get("type") == "body":
                return n, sp.find(PN + "txBody")
        return n, None

    def notes(self, s):
        _n, b = self._notes_box(s)
        return "\n".join("".join(t for _e, t, _r in self._bits(p)) for p in b.findall(AN + "p")) if b is not None else ""

    def set_notes(self, s, text):
        n, b = self._notes_box(s)
        if b is None:
            if n:
                raise Cant("The notes of this slide have an unusual form; change them in PowerPoint.")
            n = self._new_notes(s)
            _n, b = self._notes_box(s)
        self.p.touch(n)
        for p in b.findall(AN + "p"):
            b.remove(p)
        for t in text.split("\n"):
            b.append(el(AN + "p", {}, el(AN + "r", {}, el(AN + "rPr", {"lang": "en-GB"}), el(AN + "t", text=t))) if t else el(AN + "p"))

    def _new_notes(self, s):
        root = posixpath.dirname(self.main)
        nm = next((t for k, t, _e in self.p.rels(self.main).values() if k == "notesMaster"), None)
        if nm is None:                                           # the first notes of this file: the page they stand on comes with them
            nm, th = posixpath.join(root, "notesMasters/notesMaster1.xml"), self.p.free(posixpath.join(root, "theme/theme{}.xml"))
            old = next((t for k, t, _e in self.p.rels(self.main).values() if k == "theme"), None) or next((n for n in self.p.names if re.search(r"/theme/theme\d+\.xml$", n)), None)
            if old is None:
                raise Cant("This file has no design; I cannot add notes to it.")
            self.p.add(th, self.p.read(old), "application/vnd.openxmlformats-officedocument.theme+xml")
            box = lambda i, name, ph, x, y, w, h, body: (f'<p:sp><p:nvSpPr><p:cNvPr id="{i}" name="{name}"/><p:cNvSpPr><a:spLocks noGrp="1"{" noRot=" + chr(34) + "1" + chr(34) + " noChangeAspect=" + chr(34) + "1" + chr(34) if ph == "sldImg" else ""}/></p:cNvSpPr><p:nvPr>'      # noqa: E731
                                                         f'<p:ph type="{ph}" idx="{i}"/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>{body}</p:sp>')
            self.p.add(nm, (f'{HEAD}<p:notesMaster {NS}><p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
                            + box(2, "Slide", "sldImg", 685800, 1143000, 5486400, 3086100, "") + box(3, "Notes", "body", 685800, 4400550, 5486400, 3600450, "<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang='en-GB'/><a:t>Notes</a:t></a:r></a:p></p:txBody>")
                            + '</p:spTree></p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
                              '<p:notesStyle><a:lvl1pPr><a:defRPr sz="1200"/></a:lvl1pPr></p:notesStyle></p:notesMaster>').encode(), CTP + "notesMaster+xml")
            self.p.relate(nm, "theme", th)
            rid = self.p.relate(self.main, "notesMaster", nm)
            root_ = self.p.touch(self.main)
            m = el(PN + "notesMasterId")
            m.set(R + "id", rid)
            root_.find(PN + "sldMasterIdLst").addnext(el(PN + "notesMasterIdLst", {}, m))
        n = self.p.free(posixpath.join(root, "notesSlides/notesSlide{}.xml"))
        self.p.add(n, (f'{HEAD}<p:notes {NS}><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/><p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide"/><p:cNvSpPr><a:spLocks noGrp="1" noRot="1" noChangeAspect="1"/></p:cNvSpPr>'
                       '<p:nvPr><p:ph type="sldImg"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp><p:sp><p:nvSpPr><p:cNvPr id="3" name="Notes"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/>'
                       '<p:txBody><a:bodyPr/><a:lstStyle/><a:p/></p:txBody></p:sp></p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>').encode(), CTP + "notesSlide+xml")
        self.p.relate(n, "notesMaster", nm)
        self.p.relate(n, "slide", s["part"])
        self.p.relate(s["part"], "notesSlide", n)
        return n

    # -- slides
    def _layouts(self):
        """[(part, the kinds of places it has)] in the order PowerPoint offers them"""
        out = []
        for k, m, _e in self.p.rels(self.main).values():
            if k == "slideMaster":
                for kk, t, _x in sorted((v for v in self.p.rels(m).values() if v[0] == "slideLayout"), key=lambda v: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", v[1])]):
                    ph = [(x.get("type") or "body", x.get("idx")) for x in self.p.tree(t).iter(PN + "ph")]
                    out.append((t, [p for p in ph if p[0] not in ("sldNum", "dt", "ftr")]))
        return out

    def new_slide(self, after, title, ls):
        after = self._live(after) if after is not None else None
        lay = self._layouts()
        near = next((t for k, t, _e in self.p.rels(after["part"]).values() if k == "slideLayout"), None) if after else None
        good = lambda ph: any(k in ("title", "ctrTitle") for k, _i in ph) and (not ls or sum(k in ("body", "obj", "subTitle") for k, _i in ph) >= 1)      # noqa: E731
        exact = lambda ph: good(ph) and len(ph) == (2 if ls else 1) and not any(k == "ctrTitle" for k, _i in ph)      # noqa: E731
        pick = next(((t, ph) for t, ph in lay if t == near and exact(ph)), None) or next(((t, ph) for t, ph in lay if exact(ph)), None) or next(((t, ph) for t, ph in lay if good(ph)), None) or (lay[0] if lay else None)
        if pick is None:
            raise Cant("This presentation has no design to make a slide from.")
        part, ph = pick
        tp = next(((k, i) for k, i in ph if k in ("title", "ctrTitle")), None)
        bp = next(((k, i) for k, i in ph if k in ("body", "obj", "subTitle")), None)
        esc = lambda v: re.sub(r"[&<>]", lambda m: {"&": "&amp;", "<": "&lt;", ">": "&gt;"}[m.group(0)], v)      # noqa: E731
        para = lambda t: f'<a:p><a:r><a:rPr lang="en-GB"/><a:t>{esc(t)}</a:t></a:r></a:p>'      # noqa: E731
        w, h = self._wide()

        def box(i, name, p, texts, place):
            spot = f'<p:ph{"" if p[0] == "body" and p[1] else f" type={chr(34)}{p[0]}{chr(34)}"}{f" idx={chr(34)}{p[1]}{chr(34)}" if p[1] else ""}/>' if p else ""
            x, y, ww, hh = place
            pr = "<p:spPr/>" if p else f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{ww}" cy="{hh}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
            return (f'<p:sp><p:nvSpPr><p:cNvPr id="{i}" name="{name}"/><p:cNvSpPr{"" if p else " txBox=" + chr(34) + "1" + chr(34)}>{"<a:spLocks noGrp=" + chr(34) + "1" + chr(34) + "/>" if p else ""}</p:cNvSpPr><p:nvPr>{spot}</p:nvPr></p:nvSpPr>{pr}'
                    f'<p:txBody><a:bodyPr>{"<a:normAutofit/>" if p else "<a:spAutoFit/>"}</a:bodyPr><a:lstStyle/>{"".join(map(para, texts)) or "<a:p/>"}</p:txBody></p:sp>')
        body = box(2, "Title", tp, [title] if title else [], (w // 16, h // 14, w * 7 // 8, h // 7)) + (box(3, "Text", bp, ls, (w // 16, h // 4, w * 7 // 8, h // 2)) if ls else "")
        n = self.p.free(posixpath.join(posixpath.dirname(self.main), "slides/slide{}.xml"))
        self.p.add(n, (f'{HEAD}<p:sld {NS}><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>{body}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>').encode(), CTP + "slide+xml")
        self.p.relate(n, "slideLayout", part)
        rid = self.p.relate(self.main, "slide", n)
        root = self.p.touch(self.main)
        if self.ids is None:
            self.ids = el(PN + "sldIdLst")
            (root.find(PN + "notesMasterIdLst") if root.find(PN + "notesMasterIdLst") is not None else root.find(PN + "sldMasterIdLst")).addnext(self.ids)
        e = el(PN + "sldId", {"id": max([255] + [int(x.get("id")) for x in self.ids]) + 1})
        e.set(R + "id", rid)
        (after["el"].addnext(e) if after else self.ids.insert(0, e))
        s = {"el": e, "part": n, "rid": rid}
        self._section(e, after["el"] if after else None)
        return s

    def _wide(self):
        z = self.p.tree(self.main).find(PN + "sldSz")
        return (int(z.get("cx")), int(z.get("cy"))) if z is not None else (12192000, 6858000)

    def _section(self, e, near):
        """PowerPoint's sections list every slide: a new one goes where its neighbour is."""
        P14 = "{http://schemas.microsoft.com/office/powerpoint/2010/main}"
        ls = [x for x in self.p.tree(self.main).iter(P14 + "sldId")]
        if not ls:
            return
        x = next((y for y in ls if near is not None and y.get("id") == near.get("id")), None)
        n = el(P14 + "sldId", {"id": e.get("id")})
        (x.addnext(n) if x is not None else ls[0].addprevious(n))

    def drop(self, s):
        root = self.p.touch(self.main)
        for x in list(root.iter("{http://schemas.microsoft.com/office/powerpoint/2010/main}sldId")):
            if x.get("id") == s["el"].get("id"):
                x.getparent().remove(x)
        for lst in root.iter(PN + "custShow"):
            for x in list(lst.iter(PN + "sld")):
                if x.get(R + "id") == s["rid"]:
                    x.getparent().remove(x)
        self.ids.remove(s["el"])
        self.p.unrelate(self.main, s["rid"])
        n = next((t for k, t, _e in self.p.rels(s["part"]).values() if k == "notesSlide"), None)
        for t in (n, s["part"]):
            if t and self.p.has(t):
                self.p.drop(t)
        for x in [y for y in list(self.p.names) + list(self.p.new) if re.search(r"/slides/_rels/[^/]+\.rels$", y) and self.p.has(y)]:         # links on other slides to this one
            part = x.replace("_rels/", "")[:-5]
            for rid, (k, t, ext) in self.p.rels(part).items():
                if k == "slide" and t == s["part"] and not ext and self.p.has(part):
                    tr = self.p.touch(part)
                    for h in [h for h in tr.iter(AN + "hlinkClick", AN + "hlinkHover") if h.get(R + "id") == rid]:
                        h.getparent().remove(h)
                    self.p.unrelate(part, rid)

    def move(self, s, to):
        self.p.touch(self.main)
        self.ids.remove(s["el"])
        (self._live(to)["el"].addnext(s["el"]) if to is not None else self.ids.insert(0, s["el"]))
        P14 = "{http://schemas.microsoft.com/office/powerpoint/2010/main}"
        for x in list(self.p.tree(self.main).iter(P14 + "sldId")):
            if x.get("id") == s["el"].get("id"):
                x.getparent().remove(x)
                self._section(s["el"], to["el"] if to is not None else None)

    def save(self):
        return self.p.save()


__all__ = ["Pptx", "xml"]
