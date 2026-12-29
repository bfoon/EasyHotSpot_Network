"""/files/qr/ — QR codes and nothing else: one, or one for every row of an Excel list. Drawn in the browser
(static/fvouchers/qr.js); the box reads the spreadsheet and can hand it back with the codes inside."""
import io
import re

from django.http import JsonResponse
from django.shortcuts import render
from django.urls import path
from django.views.decorators.http import require_POST

from . import tables


def home(request):
    return render(request, "fvouchers/qr.html", {})


@require_POST
def rows(request):
    try:
        name, t = tables.from_request(request)
    except tables.TableError as e:
        return JsonResponse({"ok": False, "error": str(e)}, status=400)
    return JsonResponse({"ok": True, "name": name, "rows": t})


def sample(request):
    wb = tables.book(["Name", "Link", "Note"], [["Awa Jallow", "https://example.com/awa", "Table 1"], ["Lamin Ceesay", "https://example.com/lamin", "Table 2"]], (24, 40, 24), "QR codes")
    return tables.answer(wb, "qr-codes-example.xlsx")


@require_POST
def back(request):
    """The same table again, with a QR picture at the end of each row: {file | fid, head, texts: one per line of JSON}"""
    import json

    import qrcode
    from openpyxl.drawing.image import Image
    try:
        name, t = tables.from_request(request)
        texts = [str(x)[:1200] for x in json.loads(request.POST.get("texts") or "[]")]
    except (tables.TableError, ValueError, TypeError) as e:
        return JsonResponse({"ok": False, "error": str(e)}, status=400)
    if len(texts) > 1000:
        return JsonResponse({"ok": False, "error": "An Excel file with pictures takes at most 1,000 rows. Use the ZIP or the print sheet for more."}, status=400)
    head, body = (t[0], t[1:]) if request.POST.get("head") == "1" else ([f"Column {i + 1}" for i in range(len(t[0]))], t)
    wb = tables.book(head + ["QR code"], body, [max(12, min(40, max((len(r[i]) for r in t if i < len(r)), default=8) + 2)) for i in range(len(head))] + [17], "QR codes")
    ws, col = wb.active, len(head) + 1
    letter = ws.cell(1, col).column_letter
    for i, text in enumerate(texts[:len(body)]):
        if not text:
            continue
        b = io.BytesIO()
        qrcode.make(text, border=2, box_size=6).save(b, "PNG")
        b.seek(0)
        im = Image(b)
        im.width = im.height = 108
        ws.add_image(im, f"{letter}{i + 2}")
        ws.row_dimensions[i + 2].height = 84
    return tables.answer(wb, re.sub(r"[^\w .-]", "", name.rsplit(".", 1)[0], flags=re.A).strip()[:60] + " with QR codes.xlsx")


urlpatterns = [path("", home), path("rows/", rows), path("example.xlsx", sample), path("excel/", back)]
