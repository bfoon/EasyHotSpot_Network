"""What PowerPoint files and EasyOffice Slides have in common: numbered slides with numbered paragraphs, and the changes
one can make to them."""
import re

from . import Cant, clip, colour, row, words

HOW = """Changes you can make in this presentation (S3 is slide 3, S3.2 is the second text on it, as you see them in front of each text):
{"op":"text","at":"S3.2","to":"the whole new text of this line"}  only the words that differ are changed, their look stays
{"op":"replace","find":"2025","to":"2026"}  on every slide
{"op":"insert","after":"S3.2","lines":["One more point","And another"]}
{"op":"delete","at":"S3.4"}   {"op":"delete","at":"S7"} takes out the whole slide
{"op":"slide","after":"S3","title":"Our prices","lines":["Rice 1,200","Oil 90"],"notes":"What to say"}  a new slide; "after":"start" puts it first
{"op":"move","at":"S7","after":"S2"}
{"op":"notes","at":"S3","to":"What the speaker says"}
{"op":"style","at":"S3.1","bold":true,"color":"#0b7a4b","size":32}
Slides are for looking at, not for reading: a short title, at most 5 lines of at most 9 words, the rest goes in the notes."""


class Deck:
    """Below: slides (a list of slide objects), lines(s), text_of(x), set_text(x, t), lines_after, drop_line, style, notes, set_notes,
    new_slide(after, title, lines), drop, move, title(s)."""
    HOW = HOW
    unit = "slide"

    def ready(self):
        self.all = [(s, list(self.lines(s))) for s in self.slides]

    def _s(self, ref):
        m = re.match(r"\s*[Ss]?(\d+)", str(ref or ""))
        i = int(m.group(1)) - 1 if m else -1
        if not 0 <= i < len(self.all) or self.all[i] is None:
            raise Cant(f"There is no slide “{clip(ref, 30)}”.")
        return i

    def _x(self, ref):
        m = re.fullmatch(r"\s*[Ss]?(\d+)[.,](\d+)\s*", str(ref or ""))
        if not m:
            raise Cant(f"“{clip(ref, 30)}” is not a text on a slide (like S3.2).")
        i, j = self._s(m.group(1)), int(m.group(2)) - 1
        xs = self.all[i][1]
        if not 0 <= j < len(xs) or xs[j] is None:
            raise Cant(f"There is no text “{clip(ref, 30)}”.")
        return i, j, xs[j]

    def name(self, i):
        return "the start" if i is None else f"S{i + 1}"

    def run(self, op):
        fn = getattr(self, "do_" + str(op.get("op") or ""), None)
        if fn is None:
            raise Cant(f"“{clip(op.get('op'), 30)}” is not something I can do in a presentation.")
        return fn(op)

    def do_text(self, op):
        i, j, x = self._x(op.get("at"))
        new = re.sub(r"^\s*S\d+\.\d+\s*[:|]\s*", "", words(op.get("to"), 4000)).strip("\n")
        if not new.strip():
            return self.do_delete(op)
        old = self.text_of(x)
        if old == new:
            raise Cant("This text already says that.")
        first, *more = new.split("\n") if "\n" not in old else [new]
        self.set_text(x, first)
        if any(t.strip() for t in more):
            self.lines_after(self.all[i][0], x, [t for t in more if t.strip()])
        return {"say": f"Change {self.name(i)}.{j + 1}", "rows": [row(f"S{i + 1}.{j + 1}", old, new)], "more": 0}

    def do_replace(self, op):
        find, to = words(op.get("find"), 2000), words(op.get("to"), 2000)
        if not find.strip():
            raise Cant("The words to look for are missing.")
        rx, rows, n = re.compile(re.escape(find), 0 if op.get("case", True) else re.I), [], 0
        for i, it in enumerate(self.all):
            if it is None:
                continue
            for j, x in enumerate(it[1]):
                old = self.text_of(x) if x is not None else ""
                if rx.search(old):
                    new, k = rx.subn(lambda m: to, old)
                    if new != old:
                        self.set_text(x, new)
                        n += k
                        rows.append(row(f"S{i + 1}.{j + 1}", old, new))
            old = self.notes(it[0])
            if rx.search(old):
                new, k = rx.subn(lambda m: to, old)
                if new != old:
                    self.set_notes(it[0], new)
                    n += k
                    rows.append(row(f"S{i + 1} notes", old, new))
        if not n:
            raise Cant(f"“{clip(find, 60)}” is not in the presentation.")
        return {"say": f"Replace “{clip(find, 40)}” with “{clip(to, 40)}” in {n} place{'s' * (n != 1)}", "rows": rows[:200], "more": max(0, len(rows) - 200)}

    def _lines(self, op):
        v = op.get("lines", op.get("text", op.get("to")))
        v = v if isinstance(v, list) else words(v).split("\n") if v else []
        return [t for t in (re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", words(x, 2000)).strip() for x in v) if t][:40]

    def do_insert(self, op):
        ls, ref = self._lines(op), op.get("after", op.get("at"))
        if not ls:
            raise Cant("The new text is missing.")
        if re.fullmatch(r"\s*[Ss]?\d+\s*", str(ref or "")):
            i = self._s(ref)
            xs = [x for x in self.all[i][1] if x is not None]
            if not xs:
                raise Cant("There is no text on that slide to put it under.")
            j = None
            x = xs[-1]
        else:
            i, j, x = self._x(ref)
        self.lines_after(self.all[i][0], x, ls)
        return {"say": f"New text on {self.name(i)}", "rows": [row(f"after S{i + 1}" + (f".{j + 1}" if j is not None else ""), "", "\n".join(ls))], "more": 0}

    def do_delete(self, op):
        ref = str(op.get("at") or "")
        if "." in ref:
            i, j, x = self._x(ref)
            old = self.text_of(x)
            self.drop_line(x)
            self.all[i][1][j] = None
            return {"say": f"Take out S{i + 1}.{j + 1}", "rows": [row(f"S{i + 1}.{j + 1}", old, "(taken out)")], "more": 0}
        i = self._s(ref)
        if sum(1 for x in self.all if x is not None) + self.more < 2:
            raise Cant("A presentation needs at least one slide.")
        said = " / ".join(self.text_of(x) for x in self.all[i][1] if x is not None)
        self.drop(self.all[i][0])
        self.all[i] = None
        return {"say": f"Take out slide {i + 1}", "rows": [row(f"S{i + 1}", said, "(the slide is taken out)")], "more": 0}

    more = 0
    also = ()                                                    # looks only our own slides have

    def do_slide(self, op):
        title, ls = words(op.get("title"), 300).strip(), self._lines(op)
        if not title and not ls:
            raise Cant("The new slide has no words.")
        ref = op.get("after", op.get("at"))
        i = None if str(ref).strip().lower() in ("start", "0", "s0", "top") else self._s(ref) if ref not in (None, "", "end") else max((k for k, x in enumerate(self.all) if x is not None), default=None)
        s = self.new_slide(self.all[i][0] if i is not None else None, title, ls)
        self.more += 1
        if op.get("notes"):
            self.set_notes(s, words(op["notes"], 5000))
        if i is not None:                                        # the next new one after the same slide comes behind this one
            self.behind[id(self.all[i][0])] = s
        return {"say": f"New slide after {self.name(i)}: {clip(title, 60)}", "rows": [row(f"after {self.name(i)}", "", "\n".join([title] + ["• " + x for x in ls]))], "more": 0}

    def do_move(self, op):
        i, ref = self._s(op.get("at")), op.get("after")
        to = None if str(ref).strip().lower() in ("start", "0", "s0", "top") else self._s(ref)
        if to == i:
            raise Cant("It cannot go behind itself.")
        self.move(self.all[i][0], self.all[to][0] if to is not None else None)
        return {"say": f"Move slide {i + 1} after {self.name(to)}", "rows": [row(f"S{i + 1}", self.title(self.all[i][0]), f"after {self.name(to)}", True)], "more": 0}

    def do_notes(self, op):
        i = self._s(op.get("at"))
        old, new = self.notes(self.all[i][0]), words(op.get("to", op.get("notes")), 5000)
        self.set_notes(self.all[i][0], new)
        return {"say": f"Speaker notes of slide {i + 1}", "rows": [row(f"S{i + 1} notes", old, new)], "more": 0}

    def do_style(self, op):
        s = {k: bool(op[k]) for k in ("bold", "italic", *self.also) if k in op}
        if self.also and op.get("align") in ("left", "center", "right"):
            s["align"] = op["align"]
        if self.also and op.get("font") and re.fullmatch(r"[\w \-]{1,60}", str(op["font"])):
            s["font"] = str(op["font"])
        if op.get("color"):
            s["color"] = colour(op["color"])
        if op.get("size"):
            try:
                s["size"] = max(8, min(120, float(op["size"])))
            except (TypeError, ValueError):
                raise Cant("The size has to be a number.") from None
        if not s:
            raise Cant("How it should look is missing.")
        rows = []
        for ref in op["at"] if isinstance(op.get("at"), list) else [op.get("at")]:
            i, j, x = self._x(ref)
            self.style(x, s)
            rows.append(row(f"S{i + 1}.{j + 1}", self.text_of(x), ", ".join(k if v is True else f"not {k}" if v is False else f"{k} {'#' if k == 'color' else ''}{v:g}" if k == "size" else f"{k} #{v}" if k == "color" else f"{k} {v}" for k, v in s.items()), True))
        return {"say": f"Format {rows[0]['at']}", "rows": rows, "more": 0}

    # -- reading
    def parts(self):
        out = []
        for i, it in enumerate(self.all):
            if it is None:
                continue
            t = [f"S{i + 1}.{j + 1} | {self.text_of(x)}" for j, x in enumerate(it[1]) if x is not None and self.text_of(x).strip()]
            n = self.notes(it[0]).strip()
            out.append((f"S{i + 1}", f"— slide {i + 1} —\n" + "\n".join(t or ["(no text, only pictures)"]) + (f"\nS{i + 1} notes | {n}" if n else "")))
        return out

    def outline(self):
        live = [(i, it) for i, it in enumerate(self.all) if it is not None]
        return f"{len(live)} slides:\n" + "\n".join(f"S{i + 1} {clip(self.title(it[0]) or '(no title)', 90)}" for i, it in live[:120])

    def pieces(self):
        return [(f"S{i + 1}.{j + 1}", self.text_of(x)) for i, it in enumerate(self.all) if it for j, x in enumerate(it[1]) if x is not None and re.search(r"[^\W\d_]{2}", self.text_of(x))] + \
            [(f"S{i + 1} notes", self.notes(it[0])) for i, it in enumerate(self.all) if it and self.notes(it[0]).strip()]

    def rewrite(self, ref, new):
        return {"op": "notes", "at": ref.split()[0], "to": new} if ref.endswith("notes") else {"op": "text", "at": ref, "to": new}

    def look_at(self, ref):
        want, out = set(), []
        for bit in re.split(r"\s*,\s*", str(ref)):
            m = re.match(r"\s*[Ss]?(\d+)(?:\.\d+)?(?:\s*[-–]\s*[Ss]?(\d+))?", bit)
            if m:
                want |= set(range(int(m.group(1)), min(int(m.group(2) or m.group(1)), int(m.group(1)) + 40) + 1))
        for r, t in self.parts():
            if int(r[1:]) in want:
                out.append(t)
        if not out:
            raise Cant("There is no such slide.")
        return "\n".join(out)
