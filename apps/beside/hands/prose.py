"""What Word documents and EasyOffice documents have in common: numbered paragraphs, and the changes one can make to them."""
import re

from . import Cant, clip, colour, row, words

HOW = """Changes you can make in this document (paragraphs are named P1, P2 … as you see them in front of each text):
{"op":"text","at":"P12","to":"the whole new text of this paragraph"}  only the words that differ are changed, their look stays
{"op":"replace","find":"Mr Jallow","to":"Mrs Jallow"}  everywhere, exactly as written
{"op":"insert","after":"P12","text":"## A heading\\nA paragraph\\n- a point\\n- another point"}  "after":"start" puts it at the top; # ## ### are headings, - are points, 1. are numbered points
{"op":"delete","at":"P7-P9"}
{"op":"style","at":"P3","bold":true,"italic":false,"color":"#0b7a4b","size":14,"align":"center"}
{"op":"heading","at":"P3","level":2}  0 makes it a normal paragraph
{"op":"table","after":"P12","rows":[["Item","Price"],["Rice","1200"]]}  a new table, the first row is the heading
{"op":"move","at":"P7-P9","after":"P2"}
Change as little as possible, and never repeat a paragraph that stays as it is."""


class Prose:
    """Below: paras (a list), text_of(p), level_of(p), where_of(p), set_text, put_after, remove, style, heading, table_after."""
    HOW = HOW
    unit = "paragraph"

    def _p(self, ref):
        m = re.fullmatch(r"\s*[Pp]?(\d+)\s*", str(ref or ""))
        i = int(m.group(1)) - 1 if m else -1
        if not m or not 0 <= i < len(self.all) or self.all[i] is None:
            raise Cant(f"There is no paragraph “{clip(ref, 30)}”.")
        return self.all[i]

    def _span(self, ref):
        out = []
        for bit in (ref if isinstance(ref, list) else re.split(r"\s*,\s*", str(ref or ""))):
            m = re.fullmatch(r"\s*[Pp]?(\d+)\s*[-–:]\s*[Pp]?(\d+)\s*", str(bit))
            if m:
                a, b = int(m.group(1)), int(m.group(2))
                got = [self.all[i - 1] for i in range(a, min(b, len(self.all)) + 1) if i >= 1 and self.all[i - 1] is not None]
                if not got:
                    raise Cant(f"There is no paragraph “{clip(bit, 30)}”.")
                out += got
            else:
                out.append(self._p(bit))
        return out

    def name(self, p):
        return next((f"P{i + 1}" for i, x in enumerate(self.all) if x is p), "new")

    def run(self, op):
        fn = getattr(self, "do_" + str(op.get("op") or ""), None)
        if fn is None:
            raise Cant(f"“{clip(op.get('op'), 30)}” is not something I can do in a document.")
        return fn(op)

    def do_text(self, op):
        p, new = self._p(op.get("at")), words(op.get("to"))
        new = re.sub(r"^\s*(\[?P\d+\]?\s*[:|]\s*)", "", new)           # a model that repeats the number
        if not new.strip():
            return self.do_delete(op)
        old = self.text_of(p)
        first, *more = [x for x in new.split("\n")] if "\n" not in old else [new]
        if first == old and not more:
            raise Cant("This paragraph already says that.")
        self.set_text(p, first)
        rows = [row(self.name(p), old, new)]
        if more and any(x.strip() for x in more):
            self.put_after(p, "\n".join(more), like=p)
        return {"say": f"Change {self.name(p)}", "rows": rows, "more": 0}

    def do_replace(self, op):
        find, to = words(op.get("find")), words(op.get("to"))
        if not find.strip():
            raise Cant("The words to look for are missing.")
        rx, rows, n = re.compile(re.escape(find), 0 if op.get("case", True) else re.I), [], 0
        for p in self.everywhere():
            old = self.text_of(p)
            if rx.search(old):
                new, k = rx.subn(lambda m: to, old)
                if new != old:
                    self.set_text(p, new)
                    n += k
                    rows.append(row(self.name(p), old, new))
        if not n:
            raise Cant(f"“{clip(find, 60)}” is not in the document.")
        return {"say": f"Replace “{clip(find, 40)}” with “{clip(to, 40)}” in {n} place{'s' * (n != 1)}", "rows": rows[:200], "more": max(0, len(rows) - 200)}

    def do_insert(self, op):
        text = words(op.get("text") or op.get("to"))
        if not text.strip():
            raise Cant("The new text is missing.")
        where = op.get("after", op.get("at"))
        p = None if str(where).strip().lower() in ("start", "top", "0", "p0") else self._p(where) if where not in (None, "", "end") else self.last()
        self.put_after(p, text)
        return {"say": f"New text {'at the start' if p is None else 'after ' + self.name(p)}", "rows": [row(f"after {self.name(p)}" if p is not None else "start", "", text)], "more": 0}

    def do_delete(self, op):
        ps = self._span(op.get("at"))
        rows = [row(self.name(p), self.text_of(p), "(taken out)") for p in ps]
        for p in ps:
            self.remove(p)
        return {"say": f"Take out {len(ps)} paragraph{'s' * (len(ps) != 1)}", "rows": rows[:200], "more": max(0, len(rows) - 200)}

    def do_style(self, op):
        ps, s = self._span(op.get("at")), {}
        for k in ("bold", "italic", "underline"):
            if k in op:
                s[k] = bool(op[k])
        if op.get("color"):
            s["color"] = colour(op["color"])
        if op.get("size"):
            try:
                s["size"] = max(6, min(96, float(op["size"])))
            except (TypeError, ValueError):
                raise Cant("The size has to be a number.") from None
        if op.get("align") in ("left", "center", "right", "justify"):
            s["align"] = op["align"]
        if not s:
            raise Cant("How it should look is missing.")
        for p in ps:
            self.style(p, s)
        said = ", ".join(f"{k} {v:g}" if k == "size" else k if v is True else f"not {k}" if v is False else f"{'#' if k == 'color' else ''}{v}" for k, v in s.items())
        return {"say": f"Format {self.name(ps[0])}{'–' + self.name(ps[-1]) if len(ps) > 1 else ''}: {said}", "rows": [row(self.name(p), self.text_of(p), said, True) for p in ps[:50]], "more": 0}

    def do_heading(self, op):
        ps = self._span(op.get("at"))
        try:
            lv = max(0, min(4, int(op.get("level", 1))))
        except (TypeError, ValueError):
            raise Cant("The level has to be 0, 1, 2 or 3.") from None
        for p in ps:
            self.heading(p, lv)
        return {"say": f"Make {self.name(ps[0])} {'a heading of level ' + str(lv) if lv else 'normal text'}", "rows": [row(self.name(p), self.text_of(p), f"heading {lv}" if lv else "normal text", True) for p in ps], "more": 0}

    def do_table(self, op):
        rows = op.get("rows")
        if not isinstance(rows, list) or not rows or not all(isinstance(r, list) and r for r in rows):
            raise Cant("The rows of the table are missing.")
        rows = [[words(c, 2000) for c in r[:20]] for r in rows[:300]]
        w = max(map(len, rows))
        rows = [r + [""] * (w - len(r)) for r in rows]
        where = op.get("after", op.get("at"))
        p = self._p(where) if where not in (None, "", "end") else self.last()
        self.table_after(p, rows)
        return {"say": f"New table after {self.name(p)}", "rows": [row(f"after {self.name(p)}", "", "\n".join(" | ".join(r) for r in rows[:12]))], "more": 0}

    def do_move(self, op):
        ps = self._span(op.get("at"))
        to = op.get("after")
        p = None if str(to).strip().lower() in ("start", "top", "0") else self._p(to)
        if any(x is p for x in ps):
            raise Cant("It cannot go behind itself.")
        self.move(ps, p)
        return {"say": f"Move {self.name(ps[0])}{'–' + self.name(ps[-1]) if len(ps) > 1 else ''} {'to the start' if p is None else 'after ' + self.name(p)}", "rows": [row(self.name(x), self.text_of(x), "(moved)") for x in ps[:20]], "more": 0}

    # -- reading
    def parts(self, size=1400):
        out, cur, first, n, last = [], [], None, 0, None
        for i, p in enumerate(self.all):
            if p is None:
                continue
            t = self.text_of(p)
            if not t.strip():
                continue
            lv, wh = self.level_of(p), self.where_of(p)
            line = f"P{i + 1}{' [' + wh + ']' if wh else ''} | {'#' * lv + ' ' if lv else ''}{t}"
            if cur and (n + len(line) > size or lv and n > size / 3):
                out.append((f"P{first}-P{last}", "\n".join(cur)))
                cur, n, first = [], 0, None
            first = first or i + 1
            last = i + 1
            cur.append(line)
            n += len(line)
        if cur:
            out.append((f"P{first}-P{last}", "\n".join(cur)))
        return out

    def outline(self):
        out, n = [], 0
        for i, p in enumerate(self.all):
            if p is None:
                continue
            n += len(self.text_of(p).split())
            lv = self.level_of(p)
            if lv and self.text_of(p).strip() and len(out) < 80:
                out.append(f"{'  ' * (lv - 1)}P{i + 1} {clip(self.text_of(p), 100)}")
        return f"{sum(1 for p in self.all if p is not None and self.text_of(p).strip())} paragraphs, {n} words" + ("\nHeadings:\n" + "\n".join(out) if out else "")

    def pieces(self):
        return [(f"P{i + 1}", self.text_of(p)) for i, p in enumerate(self.all) if p is not None and re.search(r"[^\W\d_]{2}", self.text_of(p))]

    def rewrite(self, ref, new):
        return {"op": "text", "at": ref, "to": new}

    def look_at(self, ref):
        ps = self._span(ref)
        return "\n".join(f"{self.name(p)} | {self.text_of(p)}" for p in ps[:80])


def lines_of(text):
    """Simple markdown → [(kind, words)]: h1…h4, li, ol, p"""
    out = []
    for ln in text.split("\n"):
        s = ln.strip()
        if not s or re.fullmatch(r"[-*_]{3,}", s):
            continue
        m = re.match(r"(#{1,6})\s+(.*)", s)
        if m:
            out.append((f"h{min(4, len(m.group(1)))}", m.group(2).strip("# ")))
            continue
        m = re.match(r"([-*•]|\d+[.)])\s+(.*)", s)
        out.append(("ol" if m.group(1)[0].isdigit() else "li", m.group(2)) if m else ("p", s))
    return out


def runs_of(s):
    """**bold** and *italic* → [(words, bold, italic)]"""
    out = []
    for t in re.split(r"(\*\*[^*]+\*\*|(?<!\w)\*[^*\s][^*]*\*(?!\w)|(?<!\w)_[^_\s][^_]*_(?!\w))", s):
        if not t:
            continue
        if t.startswith("**") and t.endswith("**") and len(t) > 4:
            out.append((t[2:-2], True, False))
        elif len(t) > 2 and t[0] in "*_" and t[-1] == t[0]:
            out.append((t[1:-1], False, True))
        else:
            out.append((t, False, False))
    return out or [("", False, False)]
