"""A document out of simple marks: Markdown, and a few boxes that Markdown does not know. What the pen of the AI team and the templates write.

:::cover            the first page in colour        :::note | :::warn | :::ok   a box
:::lead             a larger opening paragraph      :::small                     small print
:::cols … --- …     two columns                     :::numbers                   “- 87%: come back” as big numbers
:::sign             “- Name” lines to sign on       :::center | :::right         lines set there
:::lines            an address: every line its own
[[page]]  a new page      [^ a footnote ]  a note at the foot of the page
"""
import html as H
import re

from .html import _md_in, markdown, sanitize

NOTE = re.compile(r"\[\^\s*([^\]]{1,600}?)\s*\]")


def _paras(lines):
    return [x for x in ("\n".join(lines)).strip().split("\n\n") if x.strip()]


def _line(p):
    return "<br>".join(_md_in(x.strip()) for x in p.strip().split("\n"))


def _box(kind, more, lines):
    body = "\n".join(lines).strip()
    if kind == "cover":
        ht = dress(body)
        ht = re.sub(r"(</h1>)\s*<p>", r'\1<p class="lead">', ht, count=1)
        return f'<div class="cover{" light" if "light" in more else ""}">{ht}</div>'
    if kind in ("note", "warn", "ok", "info", "tip", "warning", "success"):
        k = {"warn": " warn", "warning": " warn", "ok": " ok", "success": " ok"}.get(kind, "")
        return f'<div class="callout{k}">{markdown(body)}</div>'
    if kind in ("lead", "small"):
        return "".join(f'<p class="{kind}">{_line(p)}</p>' for p in _paras(lines))
    if kind in ("lines", "left", "address"):
        return "".join(f"<p>{_line(p)}</p>" for p in _paras(lines))
    if kind in ("center", "right"):
        return re.sub(r"<(p|h[1-4])>", rf'<\1 style="text-align:{kind}">', "".join(markdown(p) if p.lstrip().startswith("#") else f"<p>{_line(p)}</p>" for p in _paras(lines)))
    if kind in ("cols", "columns"):
        parts = re.split(r"(?m)^\s*-{3,}\s*$", body)[:4]
        return '<table class="t-cols"><tbody><tr>' + "".join(f"<td>{dress(x.strip()) or '<p></p>'}</td>" for x in parts) + "</tr></tbody></table>"
    items = [re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", x.strip()) for x in lines if x.strip()]
    if kind in ("numbers", "stats"):
        from .compose import number, part
        cells = []
        for x in items[:5]:
            a, b = part(x)
            if not a or not re.search(r"\d", a):
                a, b = number(x)
            cells.append(f"<td><h2>{H.escape(a or x)}</h2><p>{_md_in(b) if a else ''}</p></td>")
        return f'<table class="t-stats"><tbody><tr>{"".join(cells)}</tr></tbody></table>'
    if kind in ("sign", "signature"):
        cells = []
        for i, x in enumerate(items[:3]):
            a = [q.strip() for q in x.split(";")]
            cells.append("<td>" + "".join(f"<p>{_md_in(q)}</p>" for q in a) + "</td>")
        return '<table class="t-sign"><tbody><tr>' + "<td></td>".join(cells) + "</tr></tbody></table>"
    return markdown(body)


def dress(text):
    """→ HTML that is safe to put into a document"""
    lines, out, run = str(text).replace("\r", "").split("\n"), [], []

    def plain():
        if run:
            out.append(re.sub(r"<tr>(?:<th>\s*</th>)+</tr>", "", markdown("\n".join(run))))
            run.clear()
    i = 0
    while i < len(lines):
        ln = lines[i].strip()
        m = re.match(r"^:{3,}\s*\{?\.?([a-zA-Z]+)\b\s*([^}]*)\}?$", ln)
        if m:
            plain()
            box, deep, i, name = [], 1, i + 1, m.group(1).lower()
            begin = i
            small, closed = name not in ("cover", "cols", "columns"), False
            while i < len(lines):
                t = lines[i].strip()
                if re.fullmatch(r":{3,}", t):
                    deep -= 1
                    if not deep:
                        closed = True
                        break
                elif re.match(r"^:{3,}\s*[a-zA-Z]", t):
                    if m.group(1).lower() not in ("cols", "columns") and not (m.group(1).lower() == "cover" and re.match(r"^:{3,}\s*(small|lead|center|right)\b", t)):         # the box before was never closed
                        i -= 1
                        break
                    deep += 1
                elif small and deep == 1 and re.match(r"^#{1,4}\s", t) and any(x.strip() for x in box):      # a new chapter is never part of a box
                    i, closed = i - 1, True
                    break
                box.append(lines[i])
                i += 1
            if small and not closed:                                  # never closed: the first piece is the box, the rest is the document
                at = next((n for n, x in enumerate(box) if not x.strip() and any(y.strip() for y in box[:n])), len(box))
                box, i = box[:at], begin + at - 1
            out.append(_box(m.group(1).lower(), m.group(2).lower(), box))
        elif re.fullmatch(r"\[\[\s*(?:page|new page|page break)\s*\]\]|\\(?:newpage|pagebreak)", ln, re.I):
            plain()
            out.append('<div class="pb"></div>')
        elif not re.fullmatch(r":{3,}", ln):
            run.append(lines[i])
        i += 1
    plain()
    html, n = "".join(out), 0

    def note(m):
        nonlocal n
        n += 1
        return f'<sup data-note="{H.escape(H.unescape(re.sub("<[^>]+>", "", m.group(1))), quote=True)}">{n}</sup>'
    html = sanitize(NOTE.sub(note, html))
    return re.sub(r'(<div class="(?:cover|cover light|pb)">(?:(?!</div>).)*</div>)\s*<div class="pb"></div>', r"\1", html) if 'class="cover' in html else html
