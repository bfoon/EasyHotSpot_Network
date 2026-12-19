"""PDF tools: everything works on page lists, so one operation does a lot.

organize(sources, plan) — the heart of it: the pages you want, from one PDF or several, in your order, each turned as
you like, with blank pages where you put them. Removing pages, extracting pages, reordering, rotating, merging,
duplicating and inserting blank pages are all that one call.

Then: split, compress (ghostscript when the box has it), protect and unlock, watermark, page numbers, redact (pages
turned into pictures, so what was under the black box is really gone), pictures to PDF, PDF to pictures (poppler),
text out of a PDF, properties — and Word, Excel, PowerPoint, CSV, Markdown and text to PDF (LibreOffice when the box
has it, else EasyOffice's own renderers).
"""
import io
import os
import re
import shutil
import subprocess
import tempfile
import zipfile

MAX_PAGES = 3000


class PdfError(ValueError):
    pass


def _reader(data, password=""):
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError
    try:
        r = PdfReader(io.BytesIO(data))
        if r.is_encrypted:
            if not r.decrypt(password or ""):
                raise PdfError("This PDF is locked with a password. Unlock it first (PDF tools › Unlock).")
        len(r.pages)
        return r
    except PdfError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as e:
        raise PdfError(f"That PDF could not be read ({e}).")


def _out(w):
    b = io.BytesIO()
    w.write(b)
    return b.getvalue()


def info(data):
    r = _reader(data)
    meta = r.metadata or {}
    pages = []
    for p in r.pages:
        b = p.cropbox
        w, h = float(b.width), float(b.height)
        pages.append({"w": round(w, 1), "h": round(h, 1), "r": (p.rotation or 0) % 360})
    return {"pages": pages, "title": str(meta.get("/Title") or ""), "author": str(meta.get("/Author") or ""),
            "subject": str(meta.get("/Subject") or ""), "encrypted": r.is_encrypted,
            "signed": bool(re.search(rb"/ByteRange\s*\[", data))}


def organize(sources, plan):
    """sources: [bytes, …]; plan: [{"f": source index, "p": page index or "all"}, or {"blank": true}, "r": extra turn]."""
    from pypdf import PdfWriter
    readers = [_reader(d) for d in sources]
    if not plan:
        raise PdfError("Keep at least one page.")
    if len(plan) > MAX_PAGES:
        raise PdfError(f"That is more than {MAX_PAGES} pages.")
    w = PdfWriter()
    last = (595.28, 841.89)
    for step in plan:
        turn = int(step.get("r") or 0) % 360
        if turn % 90:
            raise PdfError("Pages turn by quarters (90°).")
        if step.get("blank"):
            pg = w.add_blank_page(*last)
        elif step.get("p") == "all":                     # every page of a source (a Word file, a picture…)
            try:
                srcs = readers[int(step["f"])].pages
            except (IndexError, ValueError, TypeError):
                raise PdfError("A file in the plan does not exist.")
            for src in srcs:
                pg = w.add_page(src)
                if turn:
                    pg.rotate(turn)
                last = (float(src.mediabox.width), float(src.mediabox.height))
            continue
        else:
            try:
                src = readers[int(step["f"])].pages[int(step["p"])]
            except (KeyError, IndexError, ValueError, TypeError):
                raise PdfError("A page in the plan does not exist.")
            pg = w.add_page(src)
            last = (float(src.mediabox.width), float(src.mediabox.height))
        if turn:
            pg.rotate(turn)
    return _out(w)


def parse_ranges(spec, n):
    """"1-3, 5, 8-" → [[0,1,2],[4],[7..n-1]] (pages counted from 1, as people do)."""
    groups = []
    for part in re.split(r"[,;]\s*", (spec or "").strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d*)\s*-\s*(\d*)|(\d+)", part.strip())
        if not m:
            raise PdfError(f"“{part}” is not a page or a range (like 2, 4-7 or 9-).")
        if m.group(3):
            a = b = int(m.group(3))
        else:
            a = int(m.group(1) or 1)
            b = int(m.group(2) or n)
        if not (1 <= a <= n and 1 <= b <= n and a <= b):
            raise PdfError(f"“{part}” is outside pages 1 to {n}.")
        groups.append(list(range(a - 1, b)))
    if not groups:
        raise PdfError("Say which pages, like 1-3, 5, 8-.")
    return groups


def split(data, mode="ranges", spec="", every=1):
    """→ [(suffix, bytes), …]"""
    r = _reader(data)
    n = len(r.pages)
    if mode == "each":
        groups = [[i] for i in range(n)]
    elif mode == "every":
        k = max(1, int(every or 1))
        groups = [list(range(i, min(i + k, n))) for i in range(0, n, k)]
    else:
        groups = parse_ranges(spec, n)
    if len(groups) > 500:
        raise PdfError("That would make more than 500 files.")
    out = []
    for g in groups:
        b = organize([data], [{"f": 0, "p": i} for i in g])
        out.append((f"p{g[0] + 1}" if len(g) == 1 else f"p{g[0] + 1}-{g[-1] + 1}", b))
    return out


def compress(data, level="ebook"):
    """Smaller PDF. ghostscript (on the box) re-encodes pictures: screen (smallest) · ebook · printer (best)."""
    _reader(data)
    gs = shutil.which("gs")
    if gs and level in ("screen", "ebook", "printer"):
        with tempfile.TemporaryDirectory() as t:
            src, dst = os.path.join(t, "in.pdf"), os.path.join(t, "out.pdf")
            open(src, "wb").write(data)
            try:
                subprocess.run([gs, "-q", "-dNOPAUSE", "-dBATCH", "-dSAFER", "-sDEVICE=pdfwrite",
                                "-dCompatibilityLevel=1.6", f"-dPDFSETTINGS=/{level}", "-dDetectDuplicateImages=true",
                                f"-sOutputFile={dst}", src], check=True, timeout=600, capture_output=True)
                small = open(dst, "rb").read()
                if small and len(small) < len(data):
                    return small
            except (subprocess.SubprocessError, OSError):
                pass
    from pypdf import PdfWriter
    w = PdfWriter(clone_from=_reader(data))
    for p in w.pages:
        try:
            p.compress_content_streams()
        except Exception:                                # noqa: BLE001 — a page that will not compress stays
            pass
        if level in ("screen", "ebook"):
            try:
                for img in p.images:
                    im = img.image
                    if im is None or im.width * im.height < 250_000:
                        continue
                    im = im.convert("RGB")
                    im.thumbnail((1600, 1600) if level == "ebook" else (1000, 1000))
                    img.replace(im, quality=70 if level == "ebook" else 50)
            except Exception:                            # noqa: BLE001 — pictures pypdf cannot re-encode stay
                pass
    out = _out(w)
    return out if len(out) < len(data) else data


def protect(data, password, owner="", allow_print=True, allow_copy=False):
    if len(password or "") < 4:
        raise PdfError("Use a password of at least 4 characters.")
    from pypdf import PdfWriter
    from pypdf.constants import UserAccessPermissions as P
    w = PdfWriter(clone_from=_reader(data))
    perms = P(0)
    if allow_print:
        perms |= P.PRINT | P.PRINT_TO_REPRESENTATION
    if allow_copy:
        perms |= P.EXTRACT | P.EXTRACT_TEXT_AND_GRAPHICS
    w.encrypt(user_password=password, owner_password=owner or None, algorithm="AES-256", permissions_flag=perms)
    return _out(w)


def unlock(data, password):
    from pypdf import PdfReader, PdfWriter
    r = PdfReader(io.BytesIO(data))
    if not r.is_encrypted:
        raise PdfError("This PDF is not locked.")
    if not r.decrypt(password or ""):
        raise PdfError("That password is not right.")
    return _out(PdfWriter(clone_from=r))


def _stamp(data, draw):
    """Draw over every page: draw(canvas, page_no, total, width, height) in the page's own coordinates."""
    from pypdf import PdfReader, PdfWriter
    from reportlab.pdfgen import canvas
    w = PdfWriter(clone_from=_reader(data))
    total = len(w.pages)
    for n, page in enumerate(w.pages, start=1):
        if (page.rotation or 0) % 360:
            page.transfer_rotation_to_content()
        b = page.cropbox
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=(float(b.right), float(b.top)))
        c.translate(float(b.left), float(b.bottom))
        draw(c, n, total, float(b.width), float(b.height))
        c.showPage()
        c.save()
        page.merge_page(PdfReader(io.BytesIO(buf.getvalue())).pages[0])
    return _out(w)


def _font():
    from apps.easysign.pdf import fonts
    return fonts()


def watermark(data, text, opacity=0.18, color="#dc2626", size=0, diagonal=True):
    text = (text or "").strip()[:80]
    if not text:
        raise PdfError("Type the watermark's words.")
    from reportlab.lib.colors import HexColor
    F, B, M = _font()

    def draw(c, n, total, w, h):
        s = size or min(w, h) / max(4, len(text) * 0.55)
        c.saveState()
        c.setFillColor(HexColor(color if re.fullmatch(r"#[0-9a-fA-F]{6}", color or "") else "#dc2626"))
        c.setFillAlpha(max(0.05, min(1.0, float(opacity))))
        c.setFont(B, s)
        c.translate(w / 2, h / 2)
        if diagonal:
            c.rotate(35)
        c.drawCentredString(0, -s / 3, text)
        c.restoreState()
    return _stamp(data, draw)


def page_numbers(data, fmt="Page {n} of {total}", where="bottom-center", start=1, size=10, skip_first=False):
    if "{n}" not in fmt:
        fmt = "{n}"
    F, B, M = _font()

    def draw(c, n, total, w, h):
        if skip_first and n == 1:
            return
        num = n + int(start) - 1
        label = fmt.replace("{n}", str(num)).replace("{total}", str(total + int(start) - 1))
        v, hz = (where.split("-") + ["center"])[:2]
        y = h - 24 if v == "top" else 18
        c.setFont(F, float(size))
        c.setFillGray(0.25)
        if hz == "left":
            c.drawString(36, y, label)
        elif hz == "right":
            c.drawRightString(w - 36, y, label)
        else:
            c.drawCentredString(w / 2, y, label)
    return _stamp(data, draw)


def header_footer(data, header="", footer="", size=9):
    F, B, M = _font()

    def draw(c, n, total, w, h):
        c.setFont(F, float(size))
        c.setFillGray(0.3)
        if header:
            c.drawCentredString(w / 2, h - 22, header.replace("{n}", str(n)).replace("{total}", str(total))[:200])
        if footer:
            c.drawCentredString(w / 2, 14, footer.replace("{n}", str(n)).replace("{total}", str(total))[:200])
    return _stamp(data, draw)


def properties(data, title=None, author=None, subject=None, keywords=None):
    from pypdf import PdfWriter
    w = PdfWriter(clone_from=_reader(data))
    meta = {}
    for k, v in (("/Title", title), ("/Author", author), ("/Subject", subject), ("/Keywords", keywords)):
        if v is not None:
            meta[k] = str(v)[:300]
    w.add_metadata(meta)
    return _out(w)


def to_images(data, dpi=110, fmt="png", first=None, last=None):
    """PDF → one picture per page (poppler's pdftoppm on the box). → [(name, bytes)]"""
    r = _reader(data)
    n = len(r.pages)
    tool = shutil.which("pdftoppm")
    if not tool:
        raise PdfError("This box cannot turn PDF pages into pictures (poppler-utils is missing).")
    dpi = max(36, min(300, int(dpi)))
    with tempfile.TemporaryDirectory() as t:
        src = os.path.join(t, "in.pdf")
        open(src, "wb").write(data)
        args = [tool, "-r", str(dpi), "-jpeg" if fmt == "jpg" else "-png"]
        if first:
            args += ["-f", str(int(first))]
        if last:
            args += ["-l", str(int(last))]
        try:
            subprocess.run(args + [src, os.path.join(t, "p")], check=True, timeout=900, capture_output=True)
        except (subprocess.SubprocessError, OSError) as e:
            raise PdfError(f"The pages could not be turned into pictures ({e}).")
        files = sorted((x for x in os.listdir(t) if x.startswith("p-")), key=lambda x: int(re.findall(r"\d+", x)[0]))
        width = len(str(n))
        ext = "jpg" if fmt == "jpg" else "png"
        return [("page-%0*d.%s" % (width, int(re.findall(r"\d+", x)[0]), ext), open(os.path.join(t, x), "rb").read())
                for x in files]


def images_to_pdf(images, page="fit", margin=0):
    """Pictures (bytes) → one PDF, a page each. page: fit (the page is the picture) · A4 · letter."""
    from PIL import Image, ImageOps
    from reportlab.lib.pagesizes import A4, letter
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    if not images:
        raise PdfError("Choose the pictures.")
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for raw in images:
        try:
            im = ImageOps.exif_transpose(Image.open(io.BytesIO(raw)))
            im.load()
        except Exception:                                # noqa: BLE001
            raise PdfError("One of the files is not a picture this box can read.")
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        iw, ih = im.size
        if page in ("A4", "letter"):
            pw, ph = A4 if page == "A4" else letter
            if iw > ih:
                pw, ph = ph, pw
        else:
            pw, ph = iw * 72 / 150, ih * 72 / 150
        m = float(margin or 0)
        s = min((pw - 2 * m) / iw, (ph - 2 * m) / ih)
        c.setPageSize((pw, ph))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=88)
        c.drawImage(ImageReader(io.BytesIO(out.getvalue())), (pw - iw * s) / 2, (ph - ih * s) / 2, iw * s, ih * s)
        c.showPage()
    c.save()
    return buf.getvalue()


def redact(data, boxes, dpi=150):
    """Black boxes that really hide: the pages with a box become pictures (no text left under the box).
    boxes: [{"p": page index, "x", "y", "w", "h": fractions of the page from its top-left}]"""
    from PIL import Image, ImageDraw
    from pypdf import PdfReader, PdfWriter
    r = _reader(data)
    by_page = {}
    for b in boxes or []:
        try:
            p = int(b["p"])
            box = [max(0.0, min(1.0, float(b[k]))) for k in ("x", "y", "w", "h")]
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= p < len(r.pages) and box[2] > 0 and box[3] > 0:
            by_page.setdefault(p, []).append(box)
    if not by_page:
        raise PdfError("Draw a box over what must be hidden.")
    w = PdfWriter()
    for i, page in enumerate(r.pages):
        if i not in by_page:
            w.add_page(page)
            continue
        img = to_images(organize([data], [{"f": 0, "p": i}]), dpi=dpi)[0][1]
        im = Image.open(io.BytesIO(img)).convert("RGB")
        d = ImageDraw.Draw(im)
        for x, y, bw, bh in by_page[i]:
            d.rectangle([x * im.width, y * im.height, (x + bw) * im.width, (y + bh) * im.height], fill="black")
        b = io.BytesIO()
        im.save(b, "PNG")
        pw, ph = float(page.cropbox.width), float(page.cropbox.height)
        if (page.rotation or 0) % 180:
            pw, ph = ph, pw
        one = PdfReader(io.BytesIO(_image_page(b.getvalue(), pw, ph)))
        w.add_page(one.pages[0])
    return _out(w)


def _image_page(png, pw, ph):
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(pw, ph))
    c.drawImage(ImageReader(io.BytesIO(png)), 0, 0, pw, ph)
    c.showPage()
    c.save()
    return buf.getvalue()


def text(data):
    r = _reader(data)
    tool = shutil.which("pdftotext")
    if tool:
        with tempfile.TemporaryDirectory() as t:
            src = os.path.join(t, "in.pdf")
            open(src, "wb").write(data)
            try:
                out = subprocess.run([tool, "-layout", src, "-"], check=True, timeout=300, capture_output=True).stdout
                return out.decode("utf-8", "replace")
            except (subprocess.SubprocessError, OSError):
                pass
    return "\n\n".join(f"— page {i + 1} —\n{p.extract_text() or ''}" for i, p in enumerate(r.pages))


# ─────────────────────────── to PDF ───────────────────────────
OFFICE_EXT = {"docx", "doc", "odt", "rtf", "xlsx", "xls", "ods", "csv", "pptx", "ppt", "odp", "md", "txt", "html",
              "ehdoc", "ehsheet", "ehslides"}


def soffice():
    return shutil.which("soffice") or shutil.which("libreoffice")


def office_to_pdf(data, ext, title=""):
    """Word, Excel, PowerPoint, OpenDocument, CSV, Markdown, text → PDF. LibreOffice (when the box has it) keeps the
    layout exactly; otherwise EasyOffice reads the file and lays it out itself."""
    ext = ext.lower()
    if ext in ("ehdoc", "ehsheet", "ehslides"):
        import json
        from .views import export_bytes
        return export_bytes({"ehdoc": "doc", "ehsheet": "sheet", "ehslides": "slides"}[ext], json.loads(data), "pdf",
                            title)
    lo = soffice()
    if lo and ext not in ("md", "txt"):
        with tempfile.TemporaryDirectory() as t:
            src = os.path.join(t, f"in.{ext}")
            open(src, "wb").write(data)
            try:
                subprocess.run([lo, "--headless", "--norestore", f"-env:UserInstallation=file://{t}/profile",
                                "--convert-to", "pdf", "--outdir", t, src], check=True, timeout=300,
                               capture_output=True)
                out = os.path.join(t, "in.pdf")
                if os.path.exists(out):
                    return open(out, "rb").read()
            except (subprocess.SubprocessError, OSError):
                pass
    from . import html, xl, deck
    if ext in ("docx", "odt", "rtf", "md", "txt", "html"):
        return html.to_pdf(html.import_doc(data, ext), title)
    if ext in ("xlsx", "ods", "csv", "tsv"):
        return xl.to_pdf(xl.import_sheet(data, ext), title)
    if ext in ("pptx", "odp"):
        return deck.to_pdf(deck.import_deck(data, ext), title)
    raise PdfError(f"{ext.upper()} files can only be turned into PDF on a box with LibreOffice.")


def zip_of(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files:
            z.writestr(name, data)
    return b.getvalue()
