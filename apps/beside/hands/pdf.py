"""PDF files. What is printed on a page is not rewritten (a PDF is paper); forms are filled in, words are marked, pages are
turned, taken out or numbered — always in a new file beside the old one."""
import html
import io
import os
import re
import shutil
import subprocess
import tempfile

from . import Cant, clip, row, words

HOW = """What you can do with this PDF (it always becomes a new file beside this one; the printed words themselves cannot be rewritten — for that, make a Word document or a document from its text with a newfile block):
{"op":"fill","field":"Name","to":"Awa Jallow"}  a field of the form; for a tick box "to":true
{"op":"mark","find":"words exactly as printed","color":"yellow","note":"why it matters"}  mark words like with a marker pen; "page":3 only there
{"op":"rotate","pages":"2-3","degrees":90}   {"op":"delete","pages":"5"}   {"op":"keep","pages":"1-4,9"}
{"op":"watermark","text":"DRAFT"}   {"op":"page_numbers"}"""


class Pdf:
    HOW = HOW
    unit = "page"
    makes_new = True

    def __init__(self, data):
        from apps.office import pdftools as T
        self.T, self.data = T, data
        try:
            r = T._reader(data)
            self.n = len(r.pages)
            self.meta = r.metadata or {}
            try:
                self.fields = {k: f for k, f in (r.get_fields() or {}).items() if f.get("/FT")}
            except Exception:                                    # noqa: BLE001 - a broken form is no form
                self.fields = {}
        except T.PdfError as e:
            raise Cant(str(e)) from None
        if self.n > 2000:
            raise Cant("This PDF has too many pages to work on here.")
        self._pages = None
        self.todo = []
        self.now = list(range(self.n))                             # pages keep the number they had, whatever is taken out

    @property
    def pages(self):
        if self._pages is None:
            tool, got = shutil.which("pdftotext"), None
            if tool:
                with tempfile.TemporaryDirectory() as t:
                    src = os.path.join(t, "in.pdf")
                    with open(src, "wb") as f:
                        f.write(self.data)
                    try:
                        got = subprocess.run([tool, "-layout", src, "-"], check=True, timeout=240, capture_output=True).stdout.decode("utf-8", "replace").split("\f")
                    except (subprocess.SubprocessError, OSError):
                        got = None
            if got is None:
                got = []
                for p in self.T._reader(self.data).pages:
                    try:
                        got.append(p.extract_text() or "")
                    except Exception:                            # noqa: BLE001 - one page that cannot be read
                        got.append("")
            got = [re.sub(r"[ \t]{3,}", "   ", re.sub(r"\n{3,}", "\n\n", x)).strip("\n") for x in got]
            self._pages = (got + [""] * self.n)[:self.n]
        return self._pages

    @property
    def scanned(self):
        """Pages that are only a picture."""
        return [i + 1 for i, t in enumerate(self.pages) if len(t.strip()) < 12]

    def parts(self, size=2600):
        out = []
        for i, t in enumerate(self.pages):
            if not t.strip():
                continue
            bits, cur = [], ""
            for ln in t.split("\n"):
                if len(cur) + len(ln) > size and cur:
                    bits.append(cur)
                    cur = ""
                cur += ln + "\n"
            bits.append(cur)
            out += [(f"page {i + 1}", f"— page {i + 1} —\n{b}") for b in bits]
        return out

    def outline(self):
        s = self.scanned
        out = [f"{self.n} page{'s' * (self.n != 1)}"]
        if self.meta.get("/Title"):
            out.append(f"Title: {clip(self.meta.get('/Title'), 100)}")
        if s:
            out.append(f"Pages without text (pictures or scans): {', '.join(map(str, s[:30]))}")
        if self.fields:
            out.append("Form fields: " + "; ".join(f"{k} = {clip(self._shown(f), 60) or '(empty)'}{' (one of: ' + ', '.join(self._states(f)) + ')' if self._states(f) else ''}" for k, f in list(self.fields.items())[:120]))
        return "\n".join(out)

    @staticmethod
    def _shown(f):
        v = f.get("/V")
        return "" if v in (None, "/Off") else str(v).lstrip("/")

    @staticmethod
    def _states(f):
        s = f.get("/_States_") or []
        return [str(x[0] if isinstance(x, list) else x).lstrip("/") for x in s][:20]

    def pieces(self):
        return []

    def look_at(self, ref):
        want = self._which(re.sub(r"(?i)pages?|p\.?", "", str(ref)))
        return "\n".join(f"— page {i + 1} —\n{self.pages[i]}" for i in want[:8])

    def _which(self, spec):
        try:
            got = self.T.parse_ranges(str(spec or "").replace(" ", ""), self.n)
        except (self.T.PdfError, ValueError) as e:
            raise Cant(str(e) or "Which pages is not clear.") from None
        flat = []
        for x in got:
            flat += list(x) if isinstance(x, (list, tuple, range)) else [x]
        if not flat:
            raise Cant("Which pages is not clear.")
        return flat

    # -- the work: done one after the other in save()
    def run(self, op):
        fn = getattr(self, "do_" + str(op.get("op") or ""), None)
        if fn is None:
            raise Cant(f"“{clip(op.get('op'), 30)}” is not something I can do in a PDF.")
        return fn(op)

    def do_fill(self, op):
        want = str(op.get("field") or "").strip()
        if not self.fields:
            raise Cant("This PDF has no form fields to fill in.")
        k = next((x for x in self.fields if x == want), None) or next((x for x in self.fields if x.lower() == want.lower() or str(self.fields[x].get("/TU") or "").lower() == want.lower()), None)
        if k is None:
            raise Cant(f"There is no field “{clip(want, 50)}”. The fields are: {clip(', '.join(self.fields), 300)}.")
        f, v = self.fields[k], op.get("to")
        if f.get("/FT") == "/Btn":
            states = [s for s in self._states(f) if s != "Off"]
            if isinstance(v, str) and v in states:
                v = "/" + v
            else:
                v = "/" + (states[0] if states else "Yes") if v in (True, 1, "true", "yes", "Yes", "x", "X") else "/Off"
        else:
            v = words(v, 4000)
        self.todo.append(("fill", k, v))
        return {"say": f"Fill in “{k}”", "rows": [row(k, self._shown(f), str(v).lstrip("/") if v != "/Off" else "(no)")], "more": 0}

    def do_mark(self, op):
        from . import colour
        find = re.sub(r"\s+", " ", words(op.get("find"), 600)).strip()
        if not find:
            raise Cant("The words to mark are missing.")
        only = self._which(op["page"]) if op.get("page") else None
        spots = self._find(find, only)
        if not spots:
            raise Cant(f"“{clip(find, 60)}” is not printed there (or the page is a picture).")
        self.todo.append(("mark", spots, colour(op.get("color") or "yellow"), words(op.get("note"), 1000)))
        ps = sorted({p + 1 for p, _b in spots})
        return {"say": f"Mark “{clip(find, 60)}” on page {', '.join(map(str, ps))}", "rows": [row(f"page {p}", find, "marked" + (f": {clip(op.get('note'), 200)}" if op.get("note") else ""), True) for p in ps[:40]], "more": 0}

    def _boxes(self):
        if not hasattr(self, "_box"):
            tool = shutil.which("pdftotext")
            if not tool:
                raise Cant("Marking words needs poppler-utils on the box.")
            with tempfile.TemporaryDirectory() as t:
                src = os.path.join(t, "in.pdf")
                with open(src, "wb") as f:
                    f.write(self.data)
                try:
                    x = subprocess.run([tool, "-bbox", src, "-"], check=True, timeout=240, capture_output=True).stdout.decode("utf-8", "replace")
                except (subprocess.SubprocessError, OSError):
                    raise Cant("The words of this PDF could not be found.") from None
            self._box = []
            for pg in re.findall(r'<page width="([\d.]+)" height="([\d.]+)">(.*?)</page>', x, re.S):
                self._box.append((float(pg[0]), float(pg[1]), [(float(a), float(b), float(c), float(d), html.unescape(w)) for a, b, c, d, w in
                                                               re.findall(r'<word xMin="([-\d.]+)" yMin="([-\d.]+)" xMax="([-\d.]+)" yMax="([-\d.]+)">(.*?)</word>', pg[2], re.S)]))
        return self._box

    def _find(self, find, only=None):
        """[(page, [boxes, one for each printed line])]"""
        bare = lambda s: re.sub(r"[^\w%$€£.,/-]", "", s).strip(".,").lower()      # noqa: E731
        want, out = [w for w in map(bare, find.split()) if w], []
        if not want:
            return []
        for i, (_w, _h, ws) in enumerate(self._boxes()):
            if only is not None and i not in only:
                continue
            ws = [w for w in ws if bare(w[4])]
            seq = [bare(w[4]) for w in ws]
            for j in range(len(seq) - len(want) + 1):
                if seq[j:j + len(want)] == want:
                    lines = []
                    for x0, y0, x1, y1, _t in ws[j:j + len(want)]:
                        if lines and abs(lines[-1][1] - y0) < (y1 - y0) / 2:
                            lines[-1] = (lines[-1][0], min(lines[-1][1], y0), x1, max(lines[-1][3], y1))
                        else:
                            lines.append((x0, y0, x1, y1))
                    out.append((i, lines))
                    if len(out) >= 200:
                        return out
        return out

    def do_rotate(self, op):
        ps = self._which(op.get("pages") or f"1-{self.n}")
        try:
            d = int(op.get("degrees") or 90)
        except (TypeError, ValueError):
            d = 1
        if d % 90:
            raise Cant("Pages can be turned by 90, 180 or 270 degrees.")
        self.todo.append(("rotate", ps, d))
        return {"say": f"Turn page {clip(op.get('pages') or 'all', 40)} by {d}°", "rows": [row("page " + ", ".join(str(p + 1) for p in ps[:40]), "", f"turned by {d}°")], "more": 0}

    def do_delete(self, op):
        ps = set(self._which(op.get("pages") or op.get("page")))
        left = [p for p in self.now if p not in ps]
        if not left:
            raise Cant("Then no page would be left.")
        self.now = left
        return {"say": f"Take out page {', '.join(str(p + 1) for p in sorted(ps)[:30])}", "rows": [row(f"page {p + 1}", clip(self.pages[p].strip(), 200) or "(a picture)", "(taken out)") for p in sorted(ps)[:60]], "more": 0}

    def do_keep(self, op):
        ps = self._which(op.get("pages") or op.get("page"))
        self.now = [p for p in ps if p in self.now]
        if not self.now:
            raise Cant("Then no page would be left.")
        return {"say": f"Keep only page {clip(op.get('pages'), 60)}", "rows": [row("pages", f"{self.n}", f"{len(self.now)}")], "more": 0}

    def do_watermark(self, op):
        t = words(op.get("text"), 80).strip()
        if not t:
            raise Cant("The words of the watermark are missing.")
        self.todo.append(("watermark", t))
        return {"say": f"Watermark “{t}” on every page", "rows": [row("every page", "", t)], "more": 0}

    def do_page_numbers(self, op):
        self.todo.append(("numbers",))
        return {"say": "Put page numbers at the bottom", "rows": [row("every page", "", "Page 1 of …")], "more": 0}

    def save(self):
        from pypdf import PdfWriter
        from pypdf.generic import NameObject
        w = PdfWriter(clone_from=self.T._reader(self.data))
        fill = {t[1]: t[2] for t in self.todo if t[0] == "fill"}
        if fill:
            for p in w.pages:
                if p.get("/Annots"):
                    w.update_page_form_field_values(p, fill, auto_regenerate=False)
            w.set_need_appearances_writer(True)
        for t in self.todo:
            if t[0] == "mark":
                self._marks(w, *t[1:])
            elif t[0] == "rotate":
                for i in t[1]:
                    w.pages[i].rotate(t[2])
        if self.now != list(range(self.n)):
            gone = set(range(self.n)) - set(self.now)
            if self.now == sorted(self.now):
                for i in sorted(gone, reverse=True):
                    w.remove_page(i)
            else:
                b = io.BytesIO()
                w.write(b)
                w = PdfWriter()
                w.append(io.BytesIO(b.getvalue()), pages=self.now)
        w.add_metadata({"/Producer": "EasyHotSpot"})
        w._root_object.pop(NameObject("/OpenAction"), None)
        b = io.BytesIO()
        w.write(b)
        out = b.getvalue()
        for t in self.todo:
            if t[0] == "watermark":
                out = self.T.watermark(out, t[1])
            elif t[0] == "numbers":
                out = self.T.page_numbers(out)
        return out

    def _marks(self, w, spots, col, note):
        from pypdf.annotations import Highlight
        from pypdf.generic import ArrayObject, FloatObject, NameObject, TextStringObject
        for i, lines in spots:
            pg = w.pages[i]
            _w, h, _ws = self._boxes()[i]
            if (pg.rotation or 0) % 360:
                raise Cant("Marking does not work on turned pages. Turn them first and save, then mark.")
            left, bottom = float(pg.cropbox.left), float(pg.cropbox.bottom)
            q, x0, y0, x1, y1 = [], 1e9, 1e9, -1e9, -1e9
            for a, b, c, d in lines:
                a, c, b, d = a + left, c + left, h - b + bottom, h - d + bottom
                q += [a, b, c, b, a, d, c, d]
                x0, x1, y0, y1 = min(x0, a), max(x1, c), min(y0, d), max(y1, b)
            an = Highlight(rect=(x0, y0, x1, y1), quad_points=ArrayObject([FloatObject(round(v, 2)) for v in q]), highlight_color=col)
            an[NameObject("/T")] = TextStringObject("Easy")
            if note:
                an[NameObject("/Contents")] = TextStringObject(note)
            w.add_annotation(page_number=i, annotation=an)
