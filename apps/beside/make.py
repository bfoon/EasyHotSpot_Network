"""New files out of what Easy writes: simple text in, a finished Word, Excel, PowerPoint, PDF or EasyOffice file out."""
import re

from .hands import Cant, clip, iso_day, words

KINDS = {"document": ("ehdoc", "Document"), "word": ("docx", "Word"), "pdf": ("pdf", "PDF"), "spreadsheet": ("ehsheet", "Spreadsheet"), "excel": ("xlsx", "Excel"), "csv": ("csv", "CSV"), "slides": ("ehslides", "Presentation"),
         "powerpoint": ("pptx", "PowerPoint"), "text": ("txt", "Text"), "markdown": ("md", "Markdown"), "html": ("html", "Web page")}
ALSO = {"doc": "document", "docx": "word", "ehdoc": "document", "sheet": "spreadsheet", "table": "spreadsheet", "ehsheet": "spreadsheet", "xlsx": "excel", "xls": "excel", "presentation": "slides", "ehslides": "slides", "pptx": "powerpoint",
        "ppt": "powerpoint", "txt": "text", "md": "markdown", "code": "text"}
HOW = """To make a NEW file from this one (a summary as Word, slides from a report, an Excel table from a PDF …) write one block:
```newfile
{"kind": "word", "name": "Summary of the lease"}
# Title
The text in simple Markdown (# headings, - points, **bold**, | tables |)
```
kind: document, word, pdf, spreadsheet, excel, csv, slides, powerpoint, text, markdown, html.
For spreadsheet, excel and csv: a Markdown table with a heading row; "## Name" before it starts another sheet; formulas like =SUM(B2:B9) are allowed.
For slides and powerpoint: "# Title" begins each slide, "- " its points (at most 5, short), "> " what the speaker says."""


def kind_of(v):
    k = str(v or "document").strip().lower().lstrip(".")
    k = ALSO.get(k, k)
    if k not in KINDS:
        raise Cant(f"I cannot make a “{clip(v, 20)}” file.")
    return k


def slides_of(text):
    """[(title, [points], notes)]"""
    out = []
    for ln in text.split("\n"):
        s = ln.strip()
        m = re.match(r"#{1,3}\s+(.*)", s)
        if m or not out and s:
            out.append([re.sub(r"^(slide|Slide) \d+\s*[:.–-]\s*", "", (m.group(1) if m else s).replace("**", "")), [], []])
        elif s.startswith(">"):
            out[-1][2].append(s.lstrip("> "))
        elif s and not re.fullmatch(r"[-*_]{3,}", s):
            out[-1][1].append(re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", s).replace("**", ""))
    return [(t, p[:12], "\n".join(n)) for t, p, n in out[:80]]


def tables_of(text):
    """[(name, rows)] from Markdown tables (or lines with commas)"""
    out, name = [], ""
    for ln in text.split("\n"):
        s = ln.strip()
        m = re.match(r"#{1,4}\s+(.*)", s)
        if m:
            name = m.group(1).strip()
            out.append((name, []))
        elif s.startswith("|"):
            if re.fullmatch(r"[|:\-\s]+", s) and "-" in s:
                continue
            if not out:
                out.append(("", []))
            out[-1][1].append([c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", s.strip().strip("|"))])
    out = [(n, r) for n, r in out if r]
    if not out:
        import csv
        import io
        rows = [r for r in csv.reader(io.StringIO(text.strip())) if r]
        if rows and max(map(len, rows)) > 1:
            out = [("", rows)]
    if not out:
        raise Cant("There is no table in what I wrote. Ask me once more, please.")
    return out[:20]


def _value(s):
    s = s.replace("**", "").strip()
    if re.fullmatch(r"-?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?", s) and not re.match(r"-?0\d", s):
        x = float(s.replace(",", ""))
        return int(x) if x == int(x) and abs(x) < 1e15 else x
    if s.startswith("="):
        return s
    return s


def book_of(text):
    """The tables as an EasyOffice book, with results of the formulas."""
    import json

    from .hands.sheets import EhSheet
    b = EhSheet(b"{}")
    first = True
    for name, rows in tables_of(text):
        rows = [[_value(c) for c in r] for r in rows]
        if first:
            b.book["sheets"] = []
            first = False
        try:
            b.run({"op": "sheet", "name": name or "Table", "rows": rows})
        except Cant:                                             # a formula that does not work stays as text
            b.run({"op": "sheet", "name": name or "Table", "rows": [["'" + c if isinstance(c, str) and c.startswith("=") else c for c in r] for r in rows]})
    return json.loads(b.save())


def build(kind, name, text, user=None):
    """→ (file name, bytes, mime)"""
    import json

    from apps.files import media
    from apps.office import html
    from apps.office.views import MIMES, clean, export_bytes
    kind = kind_of(kind)
    ext = KINDS[kind][0]
    text = words(text, 2_000_000).strip("\n")
    if not text.strip():
        raise Cant("The new file would be empty.")
    title = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", " ", str(name or "")).strip(" .")[:120] or "New from Easy"
    title = re.sub(rf"\.{ext}$", "", title, flags=re.I)
    if kind in ("text", "markdown", "html"):
        if kind == "html" and "<" not in text[:400]:
            text = html.to_html_file(html.blank_doc(html.sanitize(html.markdown(text))), title)
            text = text.decode() if isinstance(text, bytes) else text
        data = text.encode() + b"\n"
    elif kind in ("document", "word", "pdf"):
        c = clean("doc", html.blank_doc(html.markdown(text)))
        with html.as_user(user):
            data = json.dumps(c, ensure_ascii=False).encode() if kind == "document" else export_bytes("doc", c, ext, title)
    elif kind in ("spreadsheet", "excel", "csv"):
        c = clean("sheet", book_of(text))
        data = json.dumps(c, ensure_ascii=False).encode() if kind == "spreadsheet" else export_bytes("sheet", c, ext, title)
    else:
        from apps.office.deck import blank_deck, title_slide
        from apps.office.templates_lib import _bullets
        d = blank_deck()
        d["slides"] = []
        for i, (t, points, notes) in enumerate(slides_of(text), 1):
            s = title_slide(t, points[0] if points else "", f"s{i}") if i == 1 and len(points) < 2 else _bullets(f"s{i}", t, points)
            s["els"] = [e for e in s["els"] if not (e["id"] in ("t2", "b") and not points)]
            s["notes"] = notes
            d["slides"].append(s)
        c = clean("slides", d)
        data = json.dumps(c, ensure_ascii=False).encode() if kind == "slides" else export_bytes("slides", c, ext, title)
    name = f"{title}.{ext}"
    return name, data if isinstance(data, bytes) else data.encode(), MIMES.get(ext) or media.mime_of(name, "application/json" if ext.startswith("eh") else "")


__all__ = ["build", "iso_day"]
