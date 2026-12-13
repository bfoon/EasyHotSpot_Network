"""The box's built-in manual: docs/manual/*.md read into chapters and tips.

A chapter is one file (`NN-name.md`, ordered by NN; `changes.md` is "What's new"). Every `## heading` in it is a
tip: what search finds, what "Help for this page" shows and what the PDF lists in its contents.  The format is
described in docs/manual/README.md.  The text is turned into HTML (pages), plain text (search, `ehs help`, the AI)
and reportlab markup (the PDF) by the same parser, so the three never disagree.

The files ship with every update; the parsed manual is cached per process and re-read when a file changes.
"""
import hashlib
import html
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings

MANUAL_DIR = Path(settings.BASE_DIR) / "docs" / "manual"
CHANGES = "changes"                     # changes.md → the "What's new" chapter
CHANGES_SLUG = "whats-new"

FRONT = re.compile(r"\A---\n(.*?)\n---\n", re.S)
HEADING = re.compile(r"^##\s+(.*?)\s*(?:\{#([a-z0-9][a-z0-9-]*)\})?\s*$")
LIST_ITEM = re.compile(r"^(\s*)([-*]|\d+\.)\s+(.*)$")
TABLE_RULE = re.compile(r"^\|?\s*:?-{2,}")
CODE_SPAN = re.compile(r"`([^`]+)`")
MENU_PATH = re.compile(r"\[\[(.+?)\]\]")
LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
BOLD = re.compile(r"\*\*(.+?)\*\*")
ITALIC = re.compile(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])")
CALLOUTS = {"tip": "Tip", "note": "Note", "careful": "Careful"}
CALLOUT_RE = re.compile(r"^\*\*(Tip|Note|Careful):\*\*\s*", re.I)
SEP = " › "


@dataclass
class Section:
    id: str
    title: str
    chapter: "Chapter" = None
    pages: list = field(default_factory=list)
    keys: list = field(default_factory=list)
    blocks: list = field(default_factory=list)
    text: str = ""          # plain text of the body (search, terminal, AI)
    hash: str = ""

    @property
    def url(self):
        return f"/help/{self.chapter.slug}/#{self.id}"


@dataclass
class Chapter:
    slug: str
    order: int
    title: str
    icon: str = "bi-book"
    summary: str = ""
    pages: list = field(default_factory=list)
    intro: list = field(default_factory=list)
    sections: list = field(default_factory=list)

    @property
    def url(self):
        return f"/help/{self.slug}/"


class Manual:
    def __init__(self, chapters):
        self.chapters = sorted(chapters, key=lambda c: (c.order, c.slug))
        self.sections = [s for c in self.chapters for s in c.sections]
        self.by_id = {}
        self.problems = []
        for s in self.sections:
            if s.id in self.by_id:
                self.problems.append(f"{s.chapter.slug}: the tip id {s.id!r} is used twice")
            self.by_id[s.id] = s
        self.by_slug = {c.slug: c for c in self.chapters}
        self.menu = _menu_index()
        for s in self.sections:                       # plain text needs the whole manual (links between tips)
            s.text = blocks_text(s.blocks, self)
            s.hash = hashlib.sha1(f"{s.title}\n{s.text}".encode()).hexdigest()[:12]
        self.fingerprint = hashlib.sha1("|".join(f"{s.id}:{s.hash}" for s in self.sections).encode()).hexdigest()
        self._check_links()

    def chapter(self, slug):
        return self.by_slug.get(slug)

    def section(self, sid):
        return self.by_id.get(sid)

    def _check_links(self):
        for c in self.chapters:
            for blocks, where in [(c.intro, c.slug)] + [(s.blocks, f"{c.slug}#{s.id}") for s in c.sections]:
                for t in _all_text(blocks):
                    for m in MENU_PATH.finditer(t):
                        label, url, _ = self.resolve_menu(m.group(1))
                        if not url:
                            self.problems.append(f"{where}: the menu path [[{m.group(1)}]] is not in the sidebar")
                    for m in LINK.finditer(t):
                        href = m.group(2)
                        if href.startswith("help:") and href[5:] not in self.by_id:
                            self.problems.append(f"{where}: no tip {href[5:]!r} for the link {m.group(0)}")

    # ------------------------------------------------------------------ menu paths
    def resolve_menu(self, inner):
        """'Hotspot business › Vouchers' → (labels, url, icon). 'Some › Path|/url/' gives its own url."""
        inner = html.unescape(inner)
        label, _, url = inner.partition("|")
        parts = [p.strip() for p in re.split(r"\s*(?:›|>)\s*", label) if p.strip()]
        if url:
            hit = self.menu.get(_norm(SEP.join(parts[-2:])))
            return parts, url.strip(), hit[1] if hit else "bi-box-arrow-up-right"
        for n in (len(parts), 2, 1):
            hit = self.menu.get(_norm(SEP.join(parts[:n]))) if n <= len(parts) else None
            if hit:
                return parts, hit[0], hit[1]
        return parts, "", ""


def _norm(s):
    return re.sub(r"\s+", " ", s.replace(">", "›")).strip().lower()


def _menu_index():
    from apps.core.menu import MENU
    idx, seen = {}, {}
    for group, _mod, items in MENU:
        for label, icon, url, _m in items:
            idx[_norm(f"{group}{SEP}{label}")] = (url, icon)
            seen.setdefault(_norm(label), []).append((url, icon))
    for label, hits in seen.items():                 # a label alone works when it is unique
        if len(hits) == 1:
            idx.setdefault(label, hits[0])
    return idx


# ---------------------------------------------------------------------- parsing
def parse_file(path):
    raw = Path(path).read_text("utf-8").replace("\r\n", "\n")
    meta, body = {}, raw
    m = FRONT.match(raw)
    if m:
        body = raw[m.end():]
        for line in m.group(1).splitlines():
            k, _, v = line.partition(":")
            if k.strip():
                meta[k.strip()] = v.strip()
    stem = Path(path).stem
    nm = re.match(r"(\d+)-(.+)", stem)
    if nm:
        order, slug = int(nm.group(1)), nm.group(2)
    else:
        order, slug = 0, CHANGES_SLUG if stem == CHANGES else stem
    ch = Chapter(slug=slug, order=order, title=meta.get("title") or slug.replace("-", " ").title(),
                 icon=meta.get("icon") or "bi-book", summary=meta.get("summary", ""),
                 pages=meta.get("pages", "").split())
    lines = body.split("\n")
    starts = [i for i, ln in enumerate(lines) if ln.startswith("## ")]
    ch.intro = parse_blocks(lines[:starts[0]] if starts else lines)
    for k, start in enumerate(starts):
        end = starts[k + 1] if k + 1 < len(starts) else len(lines)
        hm = HEADING.match(lines[start])
        title = hm.group(1) if hm else lines[start][3:].strip()
        sid = (hm.group(2) if hm and hm.group(2) else None) or slugify(title)
        sec = Section(id=sid, title=title, chapter=ch)
        rest = lines[start + 1:end]
        if rest and rest[0].strip().startswith("<!--"):
            sec.pages, sec.keys = _meta_comment(rest[0])
        sec.blocks = parse_blocks(rest)
        ch.sections.append(sec)
    return ch


def _meta_comment(line):
    inner = line.strip()[4:]
    inner = inner[:-3] if inner.endswith("-->") else inner
    pages, keys = [], []
    for part in re.split(r"\s+·\s+", inner.strip()):
        k, _, v = part.partition(":")
        if k.strip() == "pages":
            pages = v.split()
        elif k.strip() == "keys":
            keys = v.split()
    return pages, keys


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60] or "tip"


def parse_blocks(lines):
    out, para, i, n = [], [], 0, len(lines)

    def flush():
        if para:
            out.append(("p", " ".join(x.strip() for x in para)))
            para.clear()

    while i < n:
        ln = lines[i]
        s = ln.strip()
        if not s:
            flush(); i += 1; continue
        if s.startswith("```"):
            flush(); lang = s[3:].strip(); i += 1; buf = []
            while i < n and not lines[i].strip().startswith("```"):
                buf.append(lines[i]); i += 1
            out.append(("code", lang, "\n".join(buf).strip("\n"))); i += 1; continue
        if s == "{{ways}}":
            flush(); out.append(("ways",)); i += 1; continue
        if s.startswith("<!--"):
            flush()
            while i < n and "-->" not in lines[i]:
                i += 1
            i += 1; continue
        if s.startswith("### "):
            flush(); out.append(("h3", s[4:].strip())); i += 1; continue
        if s.startswith("|"):
            flush(); rows = []
            while i < n and lines[i].strip().startswith("|"):
                rows.append(lines[i].strip()); i += 1
            out.append(_table(rows)); continue
        if s.startswith(">"):
            flush(); buf = []
            while i < n and lines[i].strip().startswith(">"):
                buf.append(lines[i].strip()[1:].strip()); i += 1
            text = " ".join(b for b in buf if b)
            m = CALLOUT_RE.match(text)
            out.append(("callout", m.group(1).lower() if m else "note", text[m.end():] if m else text)); continue
        if LIST_ITEM.match(ln):
            flush(); block, i = _list(lines, i); out.append(block); continue
        para.append(ln); i += 1
    flush()
    return out


def _cells(row):
    row = row.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|"):
        row = row[:-1]
    return [c.strip() for c in row.split("|")]


def _table(rows):
    head, body = _cells(rows[0]), []
    for r in rows[1:]:
        if TABLE_RULE.match(r):
            continue
        body.append(_cells(r))
    return ("table", head, body)


def _list(lines, i):
    n = len(lines)
    m = LIST_ITEM.match(lines[i])
    base, ordered = len(m.group(1)), m.group(2)[0].isdigit()
    items = []
    while i < n:
        ln = lines[i]
        if not ln.strip():
            j = i + 1
            while j < n and not lines[j].strip():
                j += 1
            nm = LIST_ITEM.match(lines[j]) if j < n else None
            if nm and len(nm.group(1)) >= base and items:
                i = j; continue
            break
        m = LIST_ITEM.match(ln)
        if m:
            ind = len(m.group(1))
            if ind < base:
                break
            if ind > base and items:
                sub, i = _list(lines, i)
                items[-1]["sub"].append(sub); continue
            if m.group(2)[0].isdigit() != ordered:
                break
            items.append({"text": m.group(3).strip(), "sub": []}); i += 1; continue
        if items and len(ln) - len(ln.lstrip()) > base:
            items[-1]["text"] += " " + ln.strip(); i += 1; continue
        break
    return ("ol" if ordered else "ul", items), i


def _all_text(blocks):
    for b in blocks:
        k = b[0]
        if k in ("p", "h3"):
            yield b[1]
        elif k == "callout":
            yield b[2]
        elif k in ("ul", "ol"):
            for it in b[1]:
                yield it["text"]
                yield from _all_text(it["sub"])
        elif k == "table":
            yield from b[1]
            for r in b[2]:
                yield from r


# ---------------------------------------------------------------------- output: plain text
def inline_text(t, manual=None):
    def menu(m):
        if manual:
            parts, _, _ = manual.resolve_menu(m.group(1))
            return SEP.join(parts)
        return m.group(1).split("|")[0]
    t = MENU_PATH.sub(menu, t)
    t = LINK.sub(lambda m: m.group(1), t)
    t = BOLD.sub(r"\1", t)
    t = ITALIC.sub(r"\1", t)
    return CODE_SPAN.sub(r"\1", t)


def blocks_text(blocks, manual=None, width=None):
    out = []
    for b in blocks:
        k = b[0]
        if k in ("p", "h3"):
            out.append(inline_text(b[1], manual))
        elif k == "code":
            out.append(b[2])
        elif k == "callout":
            out.append(f"{CALLOUTS.get(b[1], 'Note')}: {inline_text(b[2], manual)}")
        elif k in ("ul", "ol"):
            out.append(_list_text(b, manual, ""))
        elif k == "table":
            out.append("\n".join(" | ".join(inline_text(c, manual) for c in row) for row in [b[1]] + b[2]))
        elif k == "ways":
            out.append("The ways to use the box: the gateway, the brain of your MikroTiks, watching your MikroTiks, "
                       "and TapTap on top.")
    return "\n\n".join(out)


def _list_text(b, manual, indent):
    lines = []
    for n, it in enumerate(b[1], 1):
        mark = f"{n}." if b[0] == "ol" else "-"
        lines.append(f"{indent}{mark} {inline_text(it['text'], manual)}")
        for sub in it["sub"]:
            lines.append(_list_text(sub, manual, indent + "   "))
    return "\n".join(lines)


# ---------------------------------------------------------------------- output: HTML
def esc(s):
    return html.escape(s, quote=True)


def protect_code(t, render, fmt):
    """Format text whose `code` spans may sit inside **bold** or a [link](…): the spans are set aside first, so
    the emphasis around them still pairs up, and put back already rendered."""
    codes = []

    def keep(m):
        codes.append(render(m.group(1)))
        return f"\x00{len(codes) - 1}\x00"
    out = fmt(CODE_SPAN.sub(keep, t))
    return re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], out)


def inline_html(t, manual):
    return protect_code(t, lambda c: f"<code>{esc(c)}</code>", lambda s: _fmt_html(esc(s), manual))


def _safe_href(href, manual):
    href = html.unescape(href)
    if href.startswith("help:"):
        s = manual.section(href[5:])
        return (s.url if s else "/help/"), False
    if href.startswith(("http://", "https://")):
        return href, True
    if href.startswith(("/", "#", "mailto:")):
        return href, False
    return "#", False


def _fmt_html(t, manual):
    def menu(m):
        parts, url, icon = manual.resolve_menu(m.group(1))
        inner = '<span class="sep">›</span>'.join(f"<span>{esc(p)}</span>" for p in parts)
        ic = f'<i class="bi {esc(icon)}"></i>' if icon else ""
        if url:
            return f'<a class="ehs-crumb" href="{esc(url)}" title="Open this page">{ic}{inner}</a>'
        return f'<span class="ehs-crumb">{inner}</span>'

    def link(m):
        href, ext = _safe_href(m.group(2), manual)
        extra = ' target="_blank" rel="noopener"' if ext else ""
        return f'<a href="{esc(href)}"{extra}>{m.group(1)}</a>'

    t = MENU_PATH.sub(menu, t)
    t = LINK.sub(link, t)
    t = BOLD.sub(r"<b>\1</b>", t)
    return ITALIC.sub(r"<i>\1</i>", t)


def blocks_html(blocks, manual, ways_html=""):
    out = []
    for b in blocks:
        k = b[0]
        if k == "p":
            out.append(f"<p>{inline_html(b[1], manual)}</p>")
        elif k == "h3":
            out.append(f"<h4>{inline_html(b[1], manual)}</h4>")
        elif k == "code":
            out.append(f'<div class="ehs-code"><pre><code>{esc(b[2])}</code></pre>'
                       f'<button type="button" class="btn btn-sm ehs-copy" title="Copy"><i class="bi bi-clipboard"></i></button></div>')
        elif k == "callout":
            icon = {"tip": "bi-lightbulb", "note": "bi-info-circle", "careful": "bi-exclamation-triangle"}.get(b[1], "bi-info-circle")
            out.append(f'<div class="ehs-callout {b[1]}"><i class="bi {icon}"></i><div><b>{CALLOUTS.get(b[1], "Note")}</b> '
                       f'{inline_html(b[2], manual)}</div></div>')
        elif k in ("ul", "ol"):
            out.append(_list_html(b, manual))
        elif k == "table":
            head = "".join(f"<th>{inline_html(c, manual)}</th>" for c in b[1])
            rows = "".join("<tr>" + "".join(f"<td>{inline_html(c, manual)}</td>" for c in r) + "</tr>" for r in b[2])
            out.append(f'<div class="table-responsive"><table class="table table-sm ehs-mtable"><thead><tr>{head}</tr>'
                       f'</thead><tbody>{rows}</tbody></table></div>')
        elif k == "ways":
            out.append(ways_html)
    return "\n".join(out)


def _list_html(b, manual):
    tag = b[0]
    cls = ' class="ehs-steps"' if tag == "ol" else ""
    items = []
    for it in b[1]:
        sub = "".join(_list_html(s, manual) for s in it["sub"])
        items.append(f"<li>{inline_html(it['text'], manual)}{sub}</li>")
    return f"<{tag}{cls}>{''.join(items)}</{tag}>"


# ---------------------------------------------------------------------- loading (cached)
_LOCK = threading.Lock()
_CACHE = {"sig": None, "manual": None, "checked": 0.0}
CHECK_EVERY = 5.0


def files():
    return sorted(p for p in MANUAL_DIR.glob("*.md") if p.name != "README.md")


def _signature():
    sig = []
    for p in files():
        try:
            st = p.stat()
            sig.append((p.name, st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    return tuple(sig)


def get(force=False):
    """The parsed manual; re-read when a file changed (checked at most every few seconds)."""
    now = time.monotonic()
    with _LOCK:
        if not force and _CACHE["manual"] is not None and now - _CACHE["checked"] < CHECK_EVERY:
            return _CACHE["manual"]
        sig = _signature()
        _CACHE["checked"] = now
        if force or sig != _CACHE["sig"] or _CACHE["manual"] is None:
            _CACHE["manual"] = Manual([parse_file(p) for p in files()])
            _CACHE["sig"] = sig
        return _CACHE["manual"]


# ---------------------------------------------------------------------- words for the menu search
_NAV = {"fp": None, "index": None}
_STOP = {"a", "an", "and", "the", "of", "to", "for", "in", "on", "or", "it", "its", "is", "your", "you", "with", "from",
         "how", "do", "i", "my", "by", "at", "be", "can", "what", "when", "why", "this", "that", "one", "all", "get"}


def nav_index():
    """For every sidebar page: the words people may type to find it (the keys and titles of the manual's tips about
    that page) and its best tips. The sidebar's search uses it, so "port forward" finds Firewall › Port forwards."""
    from apps.core.menu import MENU
    m = get()
    if _NAV["fp"] == m.fingerprint:
        return _NAV["index"]
    urls = [i[2] for _g, _m, items in MENU for i in items]

    def owners(page):
        # a tip about /mikrotik/3/configure/ belongs to the menu's /mikrotik/; "/" only to the dashboard itself
        hits = [u for u in urls if page == u or (u != "/" and page.startswith(u))]
        return [max(hits, key=len)] if hits else []

    out = {u: {"w": [], "t": []} for u in urls}
    for c in m.chapters:
        if c.slug == CHANGES_SLUG:               # release notes: dates and "what changed", not what a page is for
            continue
        for p in c.pages:
            for u in owners(p):
                out[u]["w"] += re.findall(r"[a-z0-9]+", c.title.lower())
        for s in c.sections:
            for p in s.pages:
                for u in owners(p):
                    out[u]["w"] += [k.lower() for k in s.keys] + re.findall(r"[a-z0-9]+", s.title.lower())
                    if len(out[u]["t"]) < 4 and p == u:
                        out[u]["t"].append([s.title, s.url])
    index = {}
    for u, v in out.items():
        words = []
        for w in v["w"]:
            w = w.strip("-_.,")
            if len(w) > 1 and not w.isdigit() and w not in _STOP and w not in words:
                words.append(w)
        index[u] = {"w": " ".join(words[:60]), "t": v["t"]}
    _NAV.update(fp=m.fingerprint, index=index)
    return index
