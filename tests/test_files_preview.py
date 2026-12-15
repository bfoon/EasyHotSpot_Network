"""Previews: what is inside documents, spreadsheets, presentations, text and archives (peek), PDFs on share links,
and the pages that show them."""
import io
import tarfile
import zipfile

from django.core.cache import cache

from apps.files import peek
from apps.files.models import File, ShareLink
from apps.files.services import ops
from tests.test_files import API, Base

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'


def ooxml(parts):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in parts.items():
            z.writestr(name, text)
    return b.getvalue()


def docx():
    return ooxml({"word/document.xml": f'''<w:document {W}><w:body>
      <w:p><w:pPr><w:pStyle w:val="Title"/></w:pPr><w:r><w:t>Price list</w:t></w:r></w:p>
      <w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>Daily</w:t></w:r></w:p>
      <w:p><w:pPr><w:pStyle w:val="ListBullet"/></w:pPr><w:r><w:t>1 hour: GMD 10</w:t></w:r></w:p>
      <w:p><w:r><w:t xml:space="preserve">Pay by </w:t></w:r><w:r><w:rPr><w:b/></w:rPr><w:t>Wave</w:t></w:r></w:p>
      <w:tbl><w:tr><w:tc><w:p><w:r><w:t>Plan</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Price</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
      <w:p><w:r><w:t>&lt;script&gt;alert(1)&lt;/script&gt;</w:t></w:r></w:p></w:body></w:document>'''})


def xlsx():
    return ooxml({
        "xl/workbook.xml": f'<workbook {S} {R}><sheets><sheet name="Sales" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                      '<Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="x"/></Relationships>',
        "xl/sharedStrings.xml": f'<sst {S}><si><t>Plan</t></si><si><t>1 day</t></si></sst>',
        "xl/worksheets/sheet1.xml": f'''<worksheet {S}><sheetData>
          <row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="inlineStr"><is><t>GMD</t></is></c></row>
          <row r="2"><c r="A2" t="s"><v>1</v></c><c r="C2"><v>25.123456789</v></c></row></sheetData></worksheet>'''})


def pptx():
    def slide(*lines):
        ps = "".join(f"<a:p><a:r><a:t>{t}</a:t></a:r></a:p>" for t in lines)
        return f'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" {A}><p:cSld><p:spTree>' \
               f'<p:sp><p:txBody>{ps}</p:txBody></p:sp></p:spTree></p:cSld></p:sld>'
    return ooxml({"ppt/slides/slide1.xml": slide("Year one", "In numbers"),
                  "ppt/slides/slide10.xml": slide("Last"), "ppt/slides/slide2.xml": slide("Next", "Serrekunda")})


class PeekTests(Base):
    def file(self, name, data, u=None):
        u = u or self.awa
        return self.upload(u, self.root(u), name, data)

    def look(self, f, u=None, status=200):
        cache.clear()
        return self.get(u or self.awa, f"files/{f.id}/peek", status)

    def test_word(self):
        d = self.look(self.file("price.docx", docx()))
        self.assertEqual(d["type"], "doc")
        kinds = [(b["t"], b.get("text") or b.get("rows")) for b in d["blocks"]]
        self.assertEqual(kinds[:4], [("h1", "Price list"), ("h2", "Daily"), ("li", "1 hour: GMD 10"), ("p", "Pay by Wave")])
        self.assertIn(("table", [["Plan", "Price"]]), kinds)
        self.assertIn(("p", "<script>alert(1)</script>"), kinds)          # text, drawn as text by the browser

    def test_excel_csv(self):
        d = self.look(self.file("sales.xlsx", xlsx()))
        self.assertEqual(d["sheets"][0]["name"], "Sales")
        self.assertEqual(d["sheets"][0]["rows"], [["Plan", "", "GMD"], ["1 day", "", "25.1235"]])
        d = self.look(self.file("people.csv", "Name;Phone\nAwa;+220 1\nLamin;+220 2\n".encode()))
        self.assertEqual(d["sheets"][0]["rows"], [["Name", "Phone"], ["Awa", "+220 1"], ["Lamin", "+220 2"]])

    def test_slides_in_order(self):
        d = self.look(self.file("year.pptx", pptx()))
        self.assertEqual([(s["title"], s["lines"]) for s in d["slides"]],
                         [("Year one", ["In numbers"]), ("Next", ["Serrekunda"]), ("Last", [])])

    def test_text_markdown_json(self):
        d = self.look(self.file("config.json", b'{"ssid":"Market","plans":[1,2]}'))
        self.assertEqual((d["type"], d["lang"]), ("text", "json"))
        self.assertIn('\n  "ssid": "Market"', d["text"])
        d = self.look(self.file("notes.md", "# Notes\n**bold**".encode()))
        self.assertEqual(d["type"], "markdown")
        d = self.look(self.file("page.html", b"<script>alert(1)</script>"))
        self.assertEqual((d["type"], d["text"]), ("text", "<script>alert(1)</script>"))
        d = self.look(self.file("old.rtf", rb"{\rtf1\ansi{\fonttbl{\f0 Arial;}}\f0 Hello \b world\b0\par Caf\'e9}"))
        self.assertEqual(d["text"], "Hello world\nCafé")
        d = self.look(self.file("bin.txt", b"\x00\x01\x02" * 100))
        self.assertEqual(d["type"], "none")

    def test_archives(self):
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w") as zz:
            zz.writestr("photos/2026/a.jpg", b"x" * 100)
            zz.writestr("readme.txt", b"hi")
        d = self.look(self.file("backup.zip", z.getvalue()))
        self.assertEqual((d["type"], d["total"], d["bytes"]), ("list", 2, 102))
        self.assertEqual(d["entries"][0][:2], ["photos/2026/a.jpg", 100])
        t = io.BytesIO()
        with tarfile.open(fileobj=t, mode="w:gz") as tt:
            info = tarfile.TarInfo("site/index.html")
            info.size = 5
            tt.addfile(info, io.BytesIO(b"hello"))
        d = self.look(self.file("site.tar.gz", t.getvalue()))
        self.assertEqual(d["entries"], [["site/index.html", 5, False]])

    def test_zip_bombs_and_broken_files_are_not_opened(self):
        big = io.BytesIO()
        with zipfile.ZipFile(big, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("word/document.xml", b"<a>" + b" " * (peek.MEMBER_MAX + 10) + b"</a>")
        d = self.look(self.file("bomb.docx", big.getvalue()))
        self.assertEqual(d["type"], "none")
        self.assertIn("too large", d["why"])
        d = self.look(self.file("broken.xlsx", b"not a zip at all"))
        self.assertEqual(d["type"], "none")
        d = self.look(self.file("movie.mkv", b"\x1aE\xdf\xa3" + b"\x00" * 50))
        self.assertEqual(d["type"], "none")

    def test_only_who_may_see_it(self):
        f = self.file("price.docx", docx())
        self.look(f, u=self.lamin, status=404)

    def test_looking_at_a_pdf_is_not_a_download(self):
        f = self.file("lease.pdf", b"%PDF-1.4\n%%EOF\n")
        self.as_(self.awa).get(f"{API}files/{f.id}/content?inline=1")
        self.assertEqual(File.objects.get(pk=f.pk).downloads, 0)
        self.as_(self.awa).get(f"{API}files/{f.id}/content")
        self.assertEqual(File.objects.get(pk=f.pk).downloads, 1)


class LinkPreviewTests(Base):
    def setUp(self):
        super().setUp()
        root = self.root(self.awa)
        self.pdf = self.upload(self.awa, root, "lease.pdf", b"%PDF-1.4\n%%EOF\n")
        self.doc = self.upload(self.awa, root, "price.docx", docx())
        self.exe = self.upload(self.awa, root, "setup.exe", b"MZ\x90\x00")
        self.folder_link = ops.make_link(self.awa, folder=self.pdf.folder)

    def test_a_shared_pdf_is_shown_by_the_box_not_a_frame(self):
        x = ops.make_link(self.awa, f=self.pdf, allow_download=False)
        self.client.logout()
        page = self.client.get(f"/f/{x.token}")
        self.assertNotContains(page, "<iframe")
        self.assertContains(page, f'data-pdf="/f/{x.token}/{self.pdf.id}/content?inline=1"')
        self.assertContains(page, "view only")
        self.assertNotContains(page, f'href="/f/{x.token}/{self.pdf.id}/content"')      # no download button
        self.assertEqual(self.client.get(f"/f/{x.token}/{self.pdf.id}/content?inline=1").status_code, 200)
        self.assertEqual(self.client.get(f"/f/{x.token}/{self.pdf.id}/content").status_code, 404)

    def test_files_of_a_shared_folder_open_on_their_own_page(self):
        t = self.folder_link.token
        self.client.logout()
        folder = self.client.get(f"/f/{t}")
        self.assertContains(folder, f'href="/f/{t}/{self.pdf.id}/view"')
        self.assertContains(folder, f'href="/f/{t}/{self.doc.id}/view"')
        self.assertNotContains(folder, f'href="/f/{t}/{self.exe.id}/view"')            # nothing to show: download only
        page = self.client.get(f"/f/{t}/{self.doc.id}/view")
        self.assertContains(page, f'data-peek="/f/{t}/{self.doc.id}/peek"')
        self.assertContains(page, self.pdf.folder.name)                                    # the way back
        d = self.client.get(f"/f/{t}/{self.doc.id}/peek").json()
        self.assertEqual(d["blocks"][0]["text"], "Price list")
        other = self.upload(self.lamin, self.root(self.lamin), "secret.docx", docx())
        self.assertEqual(self.client.get(f"/f/{t}/{other.id}/view").status_code, 404)
        self.assertEqual(self.client.get(f"/f/{t}/{other.id}/peek").status_code, 404)

    def test_a_password_link_asks_on_the_file_page_too(self):
        x = ops.make_link(self.awa, folder=self.pdf.folder, password="4821")
        self.client.logout()
        page = self.client.get(f"/f/{x.token}/{self.doc.id}/view")
        self.assertContains(page, 'name="password"')
        self.assertEqual(self.client.get(f"/f/{x.token}/{self.doc.id}/peek").status_code, 401)
        self.assertTrue(ShareLink.objects.filter(pk=x.pk).exists())

    def test_the_viewer_scripts_are_on_the_pages(self):
        page = self.as_(self.awa).get("/files/")
        self.assertContains(page, "files/preview.js")
        self.assertContains(page, "files/preview.css")
        self.client.logout()
        self.assertContains(self.client.get(f"/f/{self.folder_link.token}/{self.pdf.id}/view"), "files/preview.js")
        self.assertTrue(peek.can_peek("a.DOCX"))
