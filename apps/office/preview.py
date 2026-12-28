"""EasyOffice files seen from Files and from share links: what a .ehdoc, .ehsheet or .ehslides holds, in the shapes the
viewer already draws (apps/files/peek.py)."""
import json

ROWS, COLS = 500, 40


def peek(data, ext):
    try:
        content = json.loads(data or b"{}")
    except ValueError:
        return {"type": "none", "why": "This file is damaged (it is not an EasyOffice document)."}
    if not isinstance(content, dict):
        content = {}
    if ext == "ehdoc":
        return _doc(content)
    if ext == "ehsheet":
        from .xl import grid
        sheets = []
        for sh in (content.get("sheets") or [])[:12]:
            rows = grid(sh)
            cut = len(rows) > ROWS or any(len(r) > COLS for r in rows[:ROWS])
            rows = [[str(v) for v in r[:COLS]] for r in rows[:ROWS]]
            width = max((len(r) for r in rows), default=0)
            sheets.append({"name": str(sh.get("name") or ""), "rows": [r + [""] * (width - len(r)) for r in rows], "cut": cut})
        return {"type": "table", "sheets": sheets}
    slides = []
    for s in (content.get("slides") or [])[:200]:
        lines = []
        for e in s.get("els") or []:
            if e.get("type") == "text":
                from .html import tree
                root = tree(str(e.get("html") or ""))
                for n in root.kids:
                    if n.tag in ("ul", "ol"):
                        lines += [li.plain().strip() for li in n.kids if li.tag == "li" and li.plain().strip()]
                    elif n.plain().strip():
                        lines.append(n.plain().strip())
            elif e.get("type") == "shape" and e.get("text"):
                lines.append(str(e["text"]))
            elif e.get("type") == "table":
                lines += [" · ".join(str(v) for v in r) for r in (e.get("rows") or [])[:20]]
            elif e.get("type") == "chart":
                lines.append("[chart] " + str((e.get("chart") or {}).get("title") or ""))
        slides.append({"title": lines[0] if lines else "", "lines": lines[1:60]})
    return {"type": "slides", "slides": slides, "cut": False, "deck": deck(content)}


def deck(content):
    """The slides as the viewer draws them (static/office/slides-render.js), without what only the speaker sees. None: too large"""
    from .views import _public_deck, clean
    c = _public_deck(clean("slides", {**content, "slides": (content.get("slides") or [])[:80]}), "")
    return c if len(json.dumps(c)) < 8_000_000 else None


def _doc(content):
    from .html import tree
    blocks = []

    def walk(n):
        for k in n.kids:
            if len(blocks) >= 4000:
                return
            if k.tag in ("h1", "h2", "h3"):
                blocks.append({"t": k.tag, "text": k.plain().strip()})
            elif k.tag in ("h4", "h5", "h6"):
                blocks.append({"t": "h3", "text": k.plain().strip()})
            elif k.tag in ("ul", "ol"):
                for li in k.kids:
                    if li.tag == "li":
                        blocks.append({"t": "li", "text": li.plain().strip()})
            elif k.tag == "table":
                rows = []
                for tr in _all(k, "tr"):
                    rows.append([c.plain().strip() for c in tr.kids if c.tag in ("td", "th")])
                blocks.append({"t": "table", "rows": rows[:200]})
            elif k.tag in ("p", "blockquote", "pre"):
                text = k.plain().strip()
                if text:
                    blocks.append({"t": "p", "text": text})
            elif k.tag in ("div", "section", "article"):
                walk(k)
            elif k.tag == "#text" and k.text.strip():
                blocks.append({"t": "p", "text": k.text.strip()})
    walk(tree(str(content.get("html") or "")))
    return {"type": "doc", "blocks": [b for b in blocks if b.get("text") or b.get("rows")], "cut": len(blocks) >= 4000}


def _all(n, tag):
    for k in n.kids:
        if k.tag == tag:
            yield k
        elif k.tag != "#text":
            yield from _all(k, tag)


def text_of(data, ext):
    """Plain words of an EasyOffice file (search, insights)."""
    p = peek(data, ext)
    if p["type"] == "doc":
        return "\n".join(b.get("text", "") for b in p["blocks"])
    if p["type"] == "table":
        return "\n".join(" ".join(r) for s in p["sheets"] for r in s["rows"])
    if p["type"] == "slides":
        return "\n".join(s["title"] + "\n" + "\n".join(s["lines"]) for s in p["slides"])
    return ""

