"""An uploaded Excel (or OpenDocument, CSV) as rows of text, and Excel files back out."""
import io

from django.http import HttpResponse

MAX_BYTES, MAX_ROWS = 15 * 1024 * 1024, 5000


class TableError(ValueError):
    pass


def from_request(request):
    """``file`` as an upload, or ``fid`` for a spreadsheet that is already in Files → (name, [[cell, …], …])."""
    from apps.office import store, xl
    from apps.office.views import _table_rows
    up = request.FILES.get("file")
    if up:
        ext = up.name.rsplit(".", 1)[-1].lower() if "." in up.name else ""
        if ext == "xls":
            raise TableError("This is an old Excel file (.xls). Open it in Excel and save it as .xlsx.")
        if ext not in ("xlsx", "ods", "csv", "tsv"):
            raise TableError("Choose an Excel file (.xlsx), an OpenDocument sheet or a CSV file.")
        if up.size > MAX_BYTES:
            raise TableError("This file is larger than 15 MB.")
        try:
            book = xl.import_sheet(up.read(), ext)
            sheets = book.get("sheets") or []
            rows = xl.grid(sheets[int(book.get("active") or 0) % len(sheets)]) if sheets else []
        except TableError:
            raise
        except Exception:                                      # noqa: BLE001 — a broken or protected file
            raise TableError("This file cannot be read. Is it protected with a password?") from None
        name = up.name
    elif request.POST.get("fid"):
        try:
            f, _lv = store.get_file(request.user, request.POST["fid"])
            rows, name = _table_rows(f), f.name
        except store.OfficeError as e:
            raise TableError(str(e)) from None
    else:
        raise TableError("Choose a file.")
    rows = [[str("" if c is None else c).strip()[:1000] for c in r[:60]] for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        raise TableError("There is nothing in the first sheet of this file.")
    if len(rows) > MAX_ROWS + 1:
        raise TableError(f"At most {MAX_ROWS:,} rows at a time. This file has {len(rows):,}.")
    return name[:160], rows


def safe(v):
    """Text that Excel must not take for a formula (names and codes come from outside)."""
    return "'" + v if isinstance(v, str) and v[:1] in "=+-@\t\r" else v


def book(head, rows, widths=(), title="Sheet1"):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    ws.append(list(head))
    for c in ws[1]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="0B7A4B")
    for r in rows:
        ws.append([safe(x) for x in r])
    for i, w in enumerate(widths):
        ws.column_dimensions[ws.cell(1, i + 1).column_letter].width = w
    ws.freeze_panes = "A2"
    return wb


def answer(wb, name):
    out = io.BytesIO()
    wb.save(out)
    r = HttpResponse(out.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    r["Content-Disposition"] = f'attachment; filename="{name}"'
    return r
