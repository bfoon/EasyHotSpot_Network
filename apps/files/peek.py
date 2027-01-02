"""A look inside a file, for the viewer: what a document says, what a spreadsheet holds, what a zip contains.

Nothing here runs or renders what is inside: Word, Excel, PowerPoint and OpenDocument files are zips of XML, read for
their words and cells only; text is returned as text; the browser draws it all with textContent. Big files are read
only so far, zips only by their table of contents, and a member that claims to unpack to more than a few MB is not
opened (zip bombs). What was seen is kept a day in the cache, by the file's fingerprint.

peek(blob, name) → one of
    {"type": "text", "lang": "json", "text": "...", "cut": bool}
    {"type": "markdown", "text": "...", "cut": bool}
    {"type": "doc", "blocks": [{"t": "h1|h2|h3|p|li|table", "text": "...", "rows": [[...]]}], "cut": bool}
    {"type": "table", "sheets": [{"name": "...", "rows": [[...]], "cut": bool}]}
    {"type": "slides", "slides": [{"title": "...", "lines": [...]}]}
    {"type": "list", "entries": [[path, size, is_dir]], "total": n, "bytes": n, "cut": bool}
    {"type": "none", "why": "..."}
and those of viewers.py: "email", "map", "font", "model", "design", "hex"
"""
import csv
import datetime
import hashlib
import io
import json
import re
import tarfile
import zipfile
import xml.etree.ElementTree as ET

from django.core.cache import cache

from . import storage

TEXT_MAX = 512 * 1024             # characters of a text file shown
FILE_MAX = 60 * 1024 * 1024       # an office file larger than this is not opened
MEMBER_MAX = 24 * 1024 * 1024     # an XML part that unpacks to more than this is not read
TAR_MAX = 400 * 1024 * 1024       # a tar is listed by reading it through: not when larger
ROWS, COLS, BLOCKS, ENTRIES, SLIDES = 500, 40, 4000, 3000, 200
VERSION = 4
DECK_MAX = 25 * 1024 * 1024        # a presentation up to this size is drawn, a larger one is listed

TEXT_EXT = {"txt", "log", "json", "xml", "yml", "yaml", "ini", "conf", "cfg", "py", "js", "ts", "html", "css", "sh",
            "sql", "java", "kt", "dart", "c", "cpp", "h", "go", "rs", "php", "rb", "csv", "tsv", "md", "svg", "env",
            "toml", "srt", "vtt"}

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"
OT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
OTB = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
OD = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"
OO = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"


class Nope(Exception):
    pass


class Mem:
    """A file that is only in memory (one from inside a zip), for the same viewers."""
    meta = {}

    def __init__(self, raw):
        self.raw, self.size, self.sha256 = raw, len(raw), hashlib.sha256(raw).hexdigest()


def ext_of(name):
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def can_peek(name, kind=""):
    from .viewers import EXT as MORE
    e = ext_of(name)
    return e in MORE or e in TEXT_EXT or e in {"docx", "xlsx", "pptx", "odt", "ods", "odp", "rtf", "zip", "apk", "jar", "epub",
                                  "tar", "tgz", "gz"} or kind == "code"


def peek(blob, name, kind=""):
    out = _cached(blob, name, kind)
    if out["type"] == "design":
        from apps.core.templatetags.ehs import asset
        out = {**out, "tools": [asset("studio/fonts.css"), *(asset(f"studio/{n}.js") for n in ("render", "art", "sound", "motion"))]}
    if out.get("deck"):                                      # what draws it, as it is today (not when this was cached)
        from apps.core.templatetags.ehs import asset
        out = {**out, "tools": [asset("studio/fonts.css"), *(asset(f"office/{n}") for n in ("fonts.css", "slides.css", "charts.js", "looks.js", "slides-render.js", "slides-native.js"))]}
    return out


def _cached(blob, name, kind):
    key = f"ehs:files:peek:{VERSION}:{blob.sha256}:{ext_of(name)}"
    hit = cache.get(key)
    if hit is not None:
        return hit
    try:
        out = _peek(blob, name, kind)
    except Nope as e:
        out = {"type": "none", "why": str(e)}
    except (zipfile.BadZipFile, tarfile.TarError, ET.ParseError, KeyError, ValueError, EOFError, OSError) as e:
        out = {"type": "none", "why": f"This file could not be read ({type(e).__name__})."}
    except storage.StorageError as e:
        return {"type": "none", "why": str(e)}
    cache.set(key, out, 86400)
    return out


def _open(blob):
    if hasattr(blob, "raw"):
        return io.BytesIO(blob.raw)
    return io.BufferedReader(storage.open_blob(blob), 1 << 16)


def _peek(blob, name, kind):
    e = ext_of(name)
    if e in {"ehdoc", "ehsheet", "ehslides"}:            # EasyOffice documents (JSON)
        if blob.size > FILE_MAX:
            raise Nope("This file is too large to preview. Open it in EasyOffice.")
        from apps.office.preview import peek as office_peek
        with _open(blob) as f:
            return office_peek(f.read(), e)
    from . import viewers
    more = viewers.show(blob, name, e)
    if more is not None:
        return more
    if e in {"docx", "xlsx", "pptx", "odt", "ods", "odp"}:
        if blob.size > FILE_MAX:
            raise Nope("This file is too large to preview. Download it to open it.")
        if e == "pptx" and blob.size < DECK_MAX:
            with _open(blob) as f:
                raw = f.read()
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                out = _pptx(z)
            try:
                from apps.office.deck import import_deck
                from apps.office.preview import deck
                out["deck"] = deck(import_deck(raw, "pptx"))     # drawn as it looks; the words above stay for search and as the plain way
            except Exception:                                    # noqa: BLE001
                pass
            return out
        with _open(blob) as f, zipfile.ZipFile(f) as z:
            return {"docx": _docx, "xlsx": _xlsx, "pptx": _pptx, "odt": _odt, "ods": _ods, "odp": _odp}[e](z)
    if e in {"zip", "apk", "jar", "cbz"}:
        with _open(blob) as f, zipfile.ZipFile(f) as z:
            return _zip_list(z)
    if e in {"tar", "tgz", "gz", "tbz2", "txz"} or name.lower().endswith((".tar.gz", ".tar.bz2", ".tar.xz")):
        if blob.size > TAR_MAX:                          # a tar is read from the start to list it
            raise Nope("This archive is too large to list here. Download it to open it.")
        with _open(blob) as f, tarfile.open(fileobj=f, mode="r|*") as t:
            return _tar_list(t)
    if e == "rtf":
        return {"type": "text", "lang": "txt", **_text(_rtf(_read_text(blob, TEXT_MAX * 4)[0]))}
    if e in TEXT_EXT or kind == "code":
        text, cut = _read_text(blob, TEXT_MAX)
        if e in {"csv", "tsv"}:
            return _csv(text, e, cut)
        if e == "md":
            return {"type": "markdown", "text": text, "cut": cut}
        if e == "json" and not cut:
            try:
                text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
            except ValueError:
                pass
        return {"type": "text", "lang": e or "txt", "text": text, "cut": cut}
    if kind in ("other", "") or e in viewers.EXT:
        return viewers.hexdump(blob, name)
    raise Nope("No preview for this kind of file.")


def _read_text(blob, limit):
    with _open(blob) as r:
        raw = r.read(limit * 2 + 4)
    if b"\x00" in raw[:8192] and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise Nope("This looks like a binary file, not text.")
    for enc in ("utf-8-sig", "utf-16") if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", "replace")
    cut = len(text) > limit or blob.size > len(raw)
    return text[:limit], cut


def _text(text):
    return {"text": text[:TEXT_MAX], "cut": len(text) > TEXT_MAX}


def _xml(z, member):
    info = z.getinfo(member)
    if info.file_size > MEMBER_MAX:
        raise Nope("This file is too large inside to preview. Download it to open it.")
    return ET.fromstring(z.read(info))


def _clean(s):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s or "")


# ─────────────────────────── Word ───────────────────────────
def _w_text(node):
    out = []
    for el in node.iter():
        if el.tag == W + "t":
            out.append(el.text or "")
        elif el.tag == W + "tab":
            out.append("\t")
        elif el.tag in (W + "br", W + "cr"):
            out.append("\n")
    return _clean("".join(out))


def _docx(z):
    root = _xml(z, "word/document.xml")
    body = root.find(W + "body")
    blocks = []
    for el in list(body if body is not None else []):
        if len(blocks) >= BLOCKS:
            return {"type": "doc", "blocks": blocks, "cut": True}
        if el.tag == W + "p":
            text = _w_text(el)
            ppr = el.find(W + "pPr")
            style = ""
            if ppr is not None:
                ps = ppr.find(W + "pStyle")
                style = (ps.get(W + "val") or "").lower() if ps is not None else ""
                is_li = ppr.find(W + "numPr") is not None
            else:
                is_li = False
            m = re.match(r"(?:heading|titre|überschrift)\s*(\d)", style)
            is_li = is_li or style.startswith(("list", "liste"))
            t = "h1" if style in ("title", "titel") else (f"h{min(3, int(m.group(1)))}" if m else ("li" if is_li else "p"))
            if text.strip() or t == "p":
                blocks.append({"t": t, "text": text})
        elif el.tag == W + "tbl":
            rows = []
            for tr in el.iter(W + "tr"):
                rows.append([_w_text(tc)[:500] for tc in tr.findall(W + "tc")][:COLS])
                if len(rows) >= ROWS:
                    break
            blocks.append({"t": "table", "rows": rows})
    # squeeze runs of empty paragraphs
    out = []
    for b in blocks:
        if b["t"] == "p" and not b["text"].strip() and out and out[-1]["t"] == "p" and not out[-1]["text"].strip():
            continue
        out.append(b)
    return {"type": "doc", "blocks": out, "cut": False}


# ─────────────────────────── Excel ───────────────────────────
def _col(ref):
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def _dates(z):
    """Which looks of cells show a number as a date or a time: {number of the look: "d" | "t" | "dt"}."""
    if "xl/styles.xml" not in z.namelist():
        return {}
    root, own, out = _xml(z, "xl/styles.xml"), {}, {}
    for f in root.iter(S + "numFmt"):
        own[f.get("numFmtId")] = f.get("formatCode") or ""
    xfs = root.find(S + "cellXfs")
    for i, x in enumerate(xfs.findall(S + "xf") if xfs is not None else []):
        n = x.get("numFmtId") or "0"
        code = own.get(n) or ("yyyy-mm-dd" if n in ("14", "15", "16", "17") else "hh:mm" if n in ("18", "19", "20", "21", "45", "46", "47") else "yyyy-mm-dd hh:mm" if n == "22" else "")
        code = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]|_.|\*.', "", code.split(";")[0]).lower()
        day, clock = bool(re.search(r"[yd]", code)) or "mmm" in code, bool(re.search(r"[hs]", code))
        if (day or clock) and "general" not in code:
            out[str(i)] = ("d" if day else "") + ("t" if clock else "")
    return out


def _when(v, how, base):
    try:
        n = float(v)
        t = base + datetime.timedelta(seconds=round(n * 86400))
    except (ValueError, OverflowError):
        return v
    if not 0 <= n < 2958466:
        return v
    return t.strftime({"d": "%Y-%m-%d", "t": "%H:%M", "dt": "%Y-%m-%d %H:%M"}[how])


def _xlsx(z):
    shared, dates = [], _dates(z)
    if "xl/sharedStrings.xml" in z.namelist():
        for si in _xml(z, "xl/sharedStrings.xml").findall(S + "si"):
            shared.append(_clean("".join(t.text or "" for t in si.iter(S + "t"))))
    wb = _xml(z, "xl/workbook.xml")
    pr = wb.find(S + "workbookPr")
    base = datetime.datetime(1904, 1, 1) if pr is not None and pr.get("date1904") in ("1", "true") else datetime.datetime(1899, 12, 30)
    rels = {}
    if "xl/_rels/workbook.xml.rels" in z.namelist():
        for r in _xml(z, "xl/_rels/workbook.xml.rels").findall(PR + "Relationship"):
            rels[r.get("Id")] = r.get("Target", "")
    sheets = []
    for sh in wb.iter(S + "sheet"):
        if len(sheets) >= 12:
            break
        target = rels.get(sh.get(R + "id"), "")
        path = target.lstrip("/") if target.startswith("/") else "xl/" + target
        if path not in z.namelist():
            continue
        rows, cut = [], False
        for row in _xml(z, path).iter(S + "row"):
            if len(rows) >= ROWS:
                cut = True
                break
            vals = {}
            for c in row.findall(S + "c"):
                ref = c.get("r") or ""
                try:
                    i = _col(ref) if ref else len(vals)
                except AttributeError:
                    i = len(vals)
                if i >= COLS:
                    cut = True
                    continue
                t = c.get("t")
                v = c.find(S + "v")
                if t == "s" and v is not None:
                    try:
                        val = shared[int(v.text)]
                    except (ValueError, IndexError, TypeError):
                        val = ""
                elif t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(S + "t"))
                elif t == "b" and v is not None:
                    val = "TRUE" if v.text == "1" else "FALSE"
                else:
                    val = (v.text or "") if v is not None else ""
                    if val and t in (None, "n") and c.get("s") in dates:
                        val = _when(val, dates[c.get("s")], base)
                    elif re.fullmatch(r"-?\d+\.\d{6,}", val):
                        val = f"{float(val):.6g}"
                vals[i] = _clean(val)[:300]
            if vals:
                width = max(vals) + 1
                rows.append([vals.get(i, "") for i in range(width)])
            else:
                rows.append([])
        sheets.append({"name": _clean(sh.get("name") or f"Sheet {len(sheets) + 1}"), "rows": _square(rows), "cut": cut})
    return {"type": "table", "sheets": sheets}


def _square(rows):
    while rows and not any(rows[-1]):
        rows.pop()
    w = max((len(r) for r in rows), default=0)
    return [r + [""] * (w - len(r)) for r in rows]


def _csv(text, e, cut):
    try:
        dialect = csv.Sniffer().sniff(text[:20000], delimiters=",;\t|") if e == "csv" else csv.excel_tab
    except csv.Error:
        dialect = csv.excel
    rows = []
    for row in csv.reader(io.StringIO(text), dialect):
        if len(rows) >= ROWS:
            cut = True
            break
        rows.append([c[:300] for c in row[:COLS]])
    return {"type": "table", "sheets": [{"name": "", "rows": _square(rows), "cut": cut}]}


# ─────────────────────────── PowerPoint ───────────────────────────
def _pptx(z):
    names = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                   key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)))
    slides = []
    for n in names[:SLIDES]:
        lines = []
        for p in _xml(z, n).iter(A + "p"):
            t = _clean("".join(x.text or "" for x in p.iter(A + "t"))).strip()
            if t:
                lines.append(t[:500])
        slides.append({"title": lines[0] if lines else "", "lines": lines[1:60]})
    return {"type": "slides", "slides": slides, "cut": len(names) > SLIDES}


# ─────────────────────────── OpenDocument ───────────────────────────
def _o_text(el):
    out = []

    def walk(n):
        if n.text:
            out.append(n.text)
        for ch in n:
            if ch.tag == OT + "s":
                out.append(" " * int(ch.get(OT + "c", "1") or 1))
            elif ch.tag == OT + "tab":
                out.append("\t")
            elif ch.tag == OT + "line-break":
                out.append("\n")
            else:
                walk(ch)
            if ch.tail:
                out.append(ch.tail)
    walk(el)
    return _clean("".join(out))


def _odt(z):
    body = _xml(z, "content.xml").find(f"{OO}body/{OO}text")
    blocks = []
    for el in (body.iter() if body is not None else []):
        if len(blocks) >= BLOCKS:
            break
        if el.tag == OT + "h":
            lvl = min(3, int(el.get(OT + "outline-level", "1") or 1))
            blocks.append({"t": f"h{lvl}", "text": _o_text(el)})
        elif el.tag == OT + "p":
            blocks.append({"t": "p", "text": _o_text(el)})
    return {"type": "doc", "blocks": blocks, "cut": len(blocks) >= BLOCKS}


def _ods(z):
    body = _xml(z, "content.xml").find(f"{OO}body/{OO}spreadsheet")
    sheets = []
    for tb in (body.findall(OTB + "table") if body is not None else [])[:12]:
        rows, cut = [], False
        for tr in tb.iter(OTB + "table-row"):
            if len(rows) >= ROWS:
                cut = True
                break
            rep = min(int(tr.get(OTB + "number-rows-repeated", "1") or 1), 50)
            row = []
            for tc in tr:
                if tc.tag not in (OTB + "table-cell", OTB + "covered-table-cell"):
                    continue
                n = min(int(tc.get(OTB + "number-columns-repeated", "1") or 1), COLS)
                v = " ".join(_o_text(p) for p in tc.findall(OT + "p"))
                row.extend([v[:300]] * n)
                if len(row) >= COLS:
                    break
            while row and not row[-1]:
                row.pop()
            rows.extend([row[:COLS]] * (rep if row else min(rep, 1)))
        sheets.append({"name": tb.get(OTB + "name") or "", "rows": _square(rows[:ROWS]), "cut": cut})
    return {"type": "table", "sheets": sheets}


def _odp(z):
    body = _xml(z, "content.xml").find(f"{OO}body/{OO}presentation")
    slides = []
    for pg in (body.findall(OD + "page") if body is not None else [])[:SLIDES]:
        lines = [t for t in (_o_text(p).strip() for p in pg.iter(OT + "p")) if t]
        slides.append({"title": lines[0] if lines else pg.get(OD + "name", ""), "lines": lines[1:60]})
    return {"type": "slides", "slides": slides}


# ─────────────────────────── archives ───────────────────────────
def _zip_list(z):
    infos = z.infolist()
    entries = [[_clean(i.filename), i.file_size, i.is_dir()] for i in infos[:ENTRIES]]
    return {"type": "list", "entries": entries, "total": len(infos), "bytes": sum(i.file_size for i in infos),
            "cut": len(infos) > ENTRIES}


def _tar_list(t):
    entries, total, size = [], 0, 0
    for m in t:
        total += 1
        size += m.size if m.isfile() else 0
        if len(entries) < ENTRIES:
            entries.append([_clean(m.name), m.size if m.isfile() else 0, m.isdir()])
        elif total > ENTRIES * 4:
            break
    return {"type": "list", "entries": entries, "total": total, "bytes": size, "cut": total > len(entries)}


# ─────────────────────────── RTF ───────────────────────────
def _rtf(s):
    """Rich text → plain text (the words; layout is dropped)."""
    s = re.sub(r"\\'([0-9a-fA-F]{2})", lambda m: bytes([int(m.group(1), 16)]).decode("cp1252", "replace"), s)
    s = re.sub(r"\\u(-?\d+)\??", lambda m: chr(int(m.group(1)) % 65536), s)
    s = re.sub(r"\{\\\*[^{}]*\}", "", s)
    for grp in ("fonttbl", "colortbl", "stylesheet", "info", "pict", "header", "footer"):
        s = re.sub(r"\{\\" + grp + r"(?:[^{}]|\{[^{}]*\})*\}", "", s)
    s = re.sub(r"\\(par|line)\b ?", "\n", s)
    s = re.sub(r"\\tab\b ?", "\t", s)
    s = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", s)
    s = s.replace("\\{", "{").replace("\\}", "}").replace("\\\\", "\\")
    s = re.sub(r"[{}]", "", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()
