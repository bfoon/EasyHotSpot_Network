"""Text and code: exact replacements and whole lines. Letters, line ends and everything else stay as they are."""
import re

from . import Cant, clip, row, words

HOW = """Changes you can make in this text file (L12 is line 12):
{"op":"edit","find":"text exactly as it stands in the file, at least one whole line","to":"the new text"}  "find" must be in the file only once; add lines around it if it is there more often
{"op":"lines","at":"L10-L14","to":"the new lines"}   {"op":"insert","after":"L10","to":"new lines"}  "after":"start" puts them at the top
{"op":"replace","find":"old_name","to":"new_name"}  everywhere
{"op":"delete","at":"L20-L22"}
Keep the indentation. Change as little as possible."""


class Text:
    HOW = HOW
    unit = "line"

    def __init__(self, data, ext=""):
        self.bom, self.enc, self.ext = data.startswith(b"\xef\xbb\xbf"), "utf-8", ext
        if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            self.enc = "utf-16"
        try:
            t = data.decode("utf-8-sig" if self.enc == "utf-8" else self.enc)
        except UnicodeDecodeError:
            t, self.enc = data.decode("cp1252", "replace"), "cp1252"
        if "\0" in t:
            raise Cant("This is not a text file.")
        self.nl = "\r\n" if "\r\n" in t else "\n"
        t = t.replace("\r\n", "\n")
        self.end = t.endswith("\n")
        self.lines = t.split("\n")
        if self.end:
            self.lines.pop()
        self.all = list(range(len(self.lines)))                     # where each line of the beginning stands now; None = gone
        self.first = list(self.lines)

    def _span(self, ref):
        m = re.fullmatch(r"\s*[Ll]?(\d+)(?:\s*[-–:]\s*[Ll]?(\d+))?\s*", str(ref or ""))
        if not m:
            raise Cant(f"“{clip(ref, 30)}” is not a line.")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if not 1 <= a <= b <= len(self.all):
            raise Cant(f"There is no line {b}.")
        now = [self.all[i] for i in range(a - 1, b) if self.all[i] is not None]
        if not now:
            raise Cant("Those lines are already gone.")
        return a, b, min(now), max(now) + 1

    def _swap(self, x, y, new, gone=True):
        """Lines x…y (as they stand now) become ``new``."""
        d = len(new) - (y - x)
        self.lines[x:y] = new
        for i, n in enumerate(self.all):
            if n is None:
                continue
            if x <= n < y:
                self.all[i] = n if n - x < len(new) else None
            elif n >= y:
                self.all[i] = n + d

    def run(self, op):
        fn = getattr(self, "do_" + str(op.get("op") or ""), None)
        if fn is None:
            raise Cant(f"“{clip(op.get('op'), 30)}” is not something I can do in a text file.")
        return fn(op)

    @staticmethod
    def _new(v):
        t = words(v, 400000)
        return t[:-1].split("\n") if t.endswith("\n") else t.split("\n") if t else []

    def do_edit(self, op):
        find, to = words(op.get("find"), 200000), words(op.get("to"), 400000)
        if not find:
            raise Cant("The text to look for is missing.")
        t = "\n".join(self.lines)
        n = t.count(find)
        if not n:                                                    # small models lose spaces at line ends: look again without them
            soft = re.compile(r"\n".join(r"[ \t]*" + re.escape(x.strip()) + r"[ \t]*" for x in find.strip("\n").split("\n")))
            hits = list(soft.finditer(t))
            if len(hits) != 1:
                raise Cant(f"“{clip(find.strip(), 80)}” is not in the file.")
            a, b = hits[0].span()
            lead = re.match(r"[ \t]*", t[a:]).group(0)
            if not re.match(r"[ \t]", find) and lead:
                to = "\n".join(lead + x if x.strip() else x for x in to.strip("\n").split("\n"))
        elif n > 1:
            raise Cant(f"“{clip(find.strip(), 80)}” is there {n} times; I need to know which one.")
        else:
            a = t.index(find)
            b = a + len(find)
        x, y = t.count("\n", 0, a), t.count("\n", 0, b)
        old = "\n".join(self.lines[x:y + 1])
        s = a - (t.rfind("\n", 0, a) + 1)
        e = t.find("\n", b)
        tail = t[b:e if e >= 0 else len(t)]
        new = old[:s] + to + tail
        self._swap(x, y + 1, new.split("\n") if new or to else [])
        return {"say": f"Change line {x + 1}" + (f"–{y + 1}" if y > x else ""), "rows": [row(f"L{x + 1}", clip(old, 1500), clip(new, 1500))], "more": 0}

    def do_lines(self, op):
        a, b, x, y = self._span(op.get("at"))
        old, new = self.lines[x:y], self._new(op.get("to"))
        new = [re.sub(r"^L?\d+ ?\| ?", "", z) for z in new] if new and all(re.match(r"L?\d+ ?\|", z) for z in new) else new
        self._swap(x, y, new)
        return {"say": f"Change line{'s' * (b > a)} {a}" + (f"–{b}" if b > a else ""), "rows": [row(f"L{a}", "\n".join(old), "\n".join(new))], "more": 0}

    def do_insert(self, op):
        new, ref = self._new(op.get("to", op.get("text"))), op.get("after", op.get("at"))
        if not new:
            raise Cant("The new lines are missing.")
        if str(ref).strip().lower() in ("start", "0", "l0", "top"):
            y, name = 0, "the start"
        elif ref in (None, "", "end"):
            y, name = len(self.lines), "the end"
        else:
            _a, b, _x, y = self._span(ref)
            name = f"line {b}"
        self._swap(y, y, new)
        return {"say": f"New lines at {name}" if name[0] == "t" else f"New lines after {name}", "rows": [row(f"L{y}", "", "\n".join(new))], "more": 0}

    def do_delete(self, op):
        a, b, x, y = self._span(op.get("at"))
        old = self.lines[x:y]
        self._swap(x, y, [])
        return {"say": f"Take out line{'s' * (b > a)} {a}" + (f"–{b}" if b > a else ""), "rows": [row(f"L{a}", "\n".join(old), "(taken out)")], "more": 0}

    def do_replace(self, op):
        find, to = words(op.get("find")), words(op.get("to"))
        if not find or "\n" in find:
            raise Cant("Say one word or a few words on one line.")
        rx = re.compile((r"\b" if re.match(r"\w", find) and op.get("whole") else "") + re.escape(find) + (r"\b" if re.search(r"\w$", find) and op.get("whole") else ""), 0 if op.get("case", True) else re.I)
        rows, n = [], 0
        for i, x in enumerate(self.lines):
            new, k = rx.subn(lambda m: to, x)
            if k and new != x:
                n += k
                rows.append(row(f"L{i + 1}", x, new))
                self.lines[i] = new
        if not n:
            raise Cant(f"“{clip(find, 60)}” is not in the file.")
        return {"say": f"Replace “{clip(find, 40)}” with “{clip(to, 40)}” in {n} place{'s' * (n != 1)}", "rows": rows[:200], "more": max(0, len(rows) - 200)}

    # -- reading
    def parts(self, size=1800):
        out, cur, first, n = [], [], 1, 0
        for i, x in enumerate(self.lines):
            t = f"L{i + 1} | {clip(x, 600)}"
            if cur and n + len(t) > size and (not x[:1].isspace() or n > size * 1.6):
                out.append((f"L{first}-L{i}", "\n".join(cur)))
                cur, first, n = [], i + 1, 0
            cur.append(t)
            n += len(t) + 1
        if cur and any(x.strip() for x in self.lines):
            out.append((f"L{first}-L{len(self.lines)}", "\n".join(cur)))
        return out

    def outline(self):
        heads = [(i, x) for i, x in enumerate(self.lines) if re.match(r"\s*(#{1,4} |(async )?def |class |(export )?(async )?function |\[[\w .-]+\]\s*$|<h[1-3]|(CREATE|create) (TABLE|table) |(public|private|static) )", x)]
        return f"{len(self.lines)} lines, {sum(map(len, self.lines))} signs" + ("\nIn it:\n" + "\n".join(f"L{i + 1} {clip(x.strip(), 90)}" for i, x in heads[:90]) if heads else "")

    def pieces(self):
        """Prose only: a code file is not rewritten line by line."""
        if self.ext not in ("txt", "md", "srt", "vtt", "rst", "log", ""):
            return []
        return [(f"L{i + 1}", x) for i, x in enumerate(self.lines) if re.search(r"[^\W\d_]{2}", x)]

    def rewrite(self, ref, new):
        return {"op": "lines", "at": ref, "to": new}

    def look_at(self, ref):
        a, b, _x, _y = self._span(ref)
        return "\n".join(f"L{i + 1} | {self.first[i]}" for i in range(a - 1, min(b, a + 300)))

    def save(self):
        t = self.nl.join(self.lines) + (self.nl if self.end and self.lines else "")
        try:
            return t.encode("utf-8-sig" if self.bom else self.enc)
        except UnicodeEncodeError:
            return t.encode("utf-8")
