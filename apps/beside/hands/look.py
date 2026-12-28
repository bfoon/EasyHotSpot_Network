"""Files that can be read but not changed in place (OpenDocument, RTF, archives …): a new file can still be made from them."""
from . import Cant, clip


class Looker:
    HOW = ""
    unit = "part"

    def __init__(self, d):
        """d: what the preview found inside (apps/files/peek.py)"""
        self.d = d
        if d.get("type") == "none":
            raise Cant(d.get("why") or "There is nothing to read in this file.")

    def run(self, op):
        raise Cant("This kind of file cannot be changed here. I can make a new file from it.")

    def _lines(self):
        d, t = self.d, self.d.get("type")
        if t in ("text", "markdown"):
            return d["text"].split("\n")
        if t == "doc":
            return [" | ".join(" ; ".join(map(str, r)) for r in b["rows"]) if b["t"] == "table" else b["text"] for b in d["blocks"]]
        if t == "table":
            return [x for s in d["sheets"] for x in [f"Sheet “{s.get('name')}”"] + [" | ".join(map(str, r)) for r in s["rows"]]]
        if t == "slides":
            return [x for i, s in enumerate(d["slides"]) for x in [f"— slide {i + 1}: {s.get('title') or ''}"] + list(s.get("lines") or [])]
        if t == "list":
            return [f"{e[0]}{'' if e[2] else f' ({e[1]} bytes)'}" for e in d["entries"]]
        return []

    def parts(self, size=1600):
        out, cur, first, n = [], [], 1, 0
        ls = self._lines()
        for i, x in enumerate(ls):
            t = f"{i + 1} | {clip(x, 800)}"
            if cur and n + len(t) > size:
                out.append((f"{first}-{i}", "\n".join(cur)))
                cur, first, n = [], i + 1, 0
            if x.strip():
                cur.append(t)
                n += len(t)
        if cur:
            out.append((f"{first}-{len(ls)}", "\n".join(cur)))
        return out

    def outline(self):
        d = self.d
        if d.get("type") == "list":
            return f"An archive with {d['total']} items, {d['bytes']} bytes unpacked. Only the names can be read, not what is in the files."
        return f"{len(self._lines())} lines of text" + (" (only the beginning could be read)" if d.get("cut") else "")

    def pieces(self):
        return []

    def look_at(self, ref):
        import re
        m = re.match(r"\s*(\d+)(?:\s*[-–]\s*(\d+))?", str(ref))
        if not m:
            raise Cant("There is no such place.")
        ls, a = self._lines(), int(m.group(1))
        return "\n".join(f"{i + 1} | {ls[i]}" for i in range(max(0, a - 1), min(len(ls), int(m.group(2) or a), a + 200)))
