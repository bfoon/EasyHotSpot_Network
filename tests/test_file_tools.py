"""File tools, link rules (devices, networks, openings, editing), viewers and the Studio's designs."""
import base64
import datetime
import io
import json
import os
import re
import sqlite3
import tarfile
import tempfile
import zipfile
from unittest import mock

from django.core import mail as outbox
from django.test import Client, override_settings
from django.utils import timezone

from apps.files import storage
from apps.files.models import File, FileJob, FilesSettings, Folder, LinkVisit, LinkVisitor, ShareLink
from apps.files.services import archives, devices, ops

from .test_files import API, Base, png

CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
PHONE = "Mozilla/5.0 (Linux; Android 15; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36"


class ToolBase(Base):
    def tool(self, u, path, data=None, status=200):
        return self.post(u, "tools/" + path, data, status)

    def job(self, u, path, data=None, state="done"):
        j = self.tool(u, path, data)["job"]
        self.assertEqual(j["state"], state, j)
        return j

    def bytes_of(self, f):
        return storage.read_bytes(File.objects.get(pk=getattr(f, "pk", f)).blob)

    def tree(self):
        """My files / Work / 2026 / plan.txt, and two files beside it"""
        r = self.root(self.awa)
        work = self.post(self.awa, "folders", {"parent": r, "name": "Work"})["folder"]["id"]
        y = self.post(self.awa, "folders", {"parent": work, "name": "2026"})["folder"]["id"]
        self.post(self.awa, "folders", {"parent": work, "name": "Empty"})
        self.plan = self.upload(self.awa, y, "plan.txt", b"line one\nline two\n" * 200)
        self.pic = self.upload(self.awa, work, "photo.png", png())
        return r, work, y

    def link(self, u=None, **p):
        return self.post(u or self.awa, "links", p)["link"]


class ZipTests(ToolBase):
    def test_folders_at_any_level_go_into_a_zip_and_come_back(self):
        r, work, y = self.tree()
        j = self.job(self.awa, "zip", {"folders": [work], "to": r})
        z = zipfile.ZipFile(io.BytesIO(self.bytes_of(j["result"]["files"][0])))
        self.assertIsNone(z.testzip())
        self.assertEqual(set(z.namelist()), {"Work/photo.png", "Work/2026/plan.txt", "Work/Empty/"})
        inner = self.job(self.awa, "zip", {"folders": [y]})                      # a zip deep inside goes beside its folder
        self.assertEqual(File.objects.get(pk=inner["result"]["files"][0]).folder_id, Folder.objects.get(pk=work).pk)
        out = self.job(self.awa, f"zip/{j['result']['files'][0]}/extract", {})
        top = Folder.objects.get(pk=out["result"]["folder"])
        self.assertEqual(top.name, "Work (2)")
        plan = File.objects.get(name="plan.txt", folder__parent__parent=top)
        self.assertEqual(self.bytes_of(plan), self.bytes_of(self.plan))
        self.assertTrue(Folder.objects.filter(name="Empty", parent__parent=top).exists())

    def test_a_password_locks_it_and_other_programs_can_open_it(self):
        import pyzipper
        r, *_ = self.tree()
        j = self.job(self.awa, "zip", {"files": [str(self.plan.pk)], "password": "s3cret ñ", "name": "locked", "to": r})
        fid, raw = j["result"]["files"][0], self.bytes_of(j["result"]["files"][0])
        self.assertNotIn(b"line one", raw)
        with pyzipper.AESZipFile(io.BytesIO(raw)) as z:
            z.setpassword("s3cret ñ".encode())
            self.assertEqual(z.read("plan.txt"), self.bytes_of(self.plan))
        self.assertNotIn("s3cret", json.dumps(list(FileJob.objects.values("params")), default=str))
        self.assertNotIn("password_enc", FileJob.objects.get(pk=j["id"]).params)
        self.assertTrue(self.tool(self.awa, f"zip/{fid}")["locked"])
        self.assertTrue(self.job(self.awa, f"zip/{fid}/extract", {}, "failed")["result"]["password"])
        self.assertTrue(self.job(self.awa, f"zip/{fid}/extract", {"password": "wrong"}, "failed")["result"]["password"])
        self.assertFalse(Folder.objects.filter(name="locked").exists())          # nothing half unpacked stays
        self.job(self.awa, f"zip/{fid}/extract", {"password": "s3cret ñ"})
        # taking something out of a locked zip keeps it locked
        self.job(self.awa, f"zip/{fid}/change", {"files": [str(self.pic.pk)], "password": "s3cret ñ"})
        with pyzipper.AESZipFile(io.BytesIO(self.bytes_of(fid))) as z:
            self.assertEqual(sorted(z.namelist()), ["photo.png", "plan.txt"])
            self.assertTrue(all(i.flag_bits & 1 for i in z.infolist()))

    def _zip(self, entries, name="a.zip"):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
            for p, d in entries:
                z.writestr(p, d)
        return self.upload(self.awa, self.root(self.awa), name, b.getvalue())

    def test_a_zip_in_a_zip_look_take_out_and_change(self):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("deep/note.md", "# Hello")
        f = self._zip([("x/inner.zip", b.getvalue()), ("x/a.txt", "A"), ("y/b.csv", "n,v\n1,2")])
        got = self.tool(self.awa, f"zip/{f.pk}", {"inner": "x/inner.zip"})
        self.assertEqual([e["path"] for e in got["entries"]], ["deep/note.md"])
        self.assertEqual(self.tool(self.awa, f"zip/{f.pk}/entry", {"inner": "x/inner.zip", "path": "deep/note.md", "how": "peek"})["type"], "markdown")
        self.assertEqual(self.tool(self.awa, f"zip/{f.pk}/entry", {"path": "y/b.csv", "how": "peek"})["type"], "table")
        r = self.as_(self.awa).post(f"{API}tools/zip/{f.pk}/entry", json.dumps({"path": "x/a.txt"}), content_type="application/json")
        self.assertEqual((r.content, r["Content-Type"]), (b"A", "application/octet-stream"))
        j = self.job(self.awa, f"zip/{f.pk}/extract", {"only": ["x/a.txt"], "own_folder": False})
        self.assertEqual(j["result"]["n"], 1)
        self.assertTrue(File.objects.filter(name="a.txt", folder=f.folder).exists())       # where it is seen, not in x/
        self.job(self.awa, f"zip/{f.pk}/change", {"drop": ["x"], "files": [str(File.objects.get(name="a.txt").pk)], "at": "new/place"})
        f.refresh_from_db()
        self.assertEqual(f.version_no, 2)
        self.assertEqual(sorted(zipfile.ZipFile(io.BytesIO(self.bytes_of(f))).namelist()), ["new/place/a.txt", "y/b.csv"])

    def test_names_cannot_leave_the_folder_and_bombs_are_stopped(self):
        f = self._zip([("../../etc/passwd", "x"), ("/abs/c.txt", "y"), ("C:\\win\\d.txt", "z"), ("ok.txt", "k")], "evil.zip")
        j = self.job(self.awa, f"zip/{f.pk}/extract", {})
        top = Folder.objects.get(pk=j["result"]["folder"])
        inside = set(ops.folder_tree_ids(top))
        self.assertEqual(j["result"]["n"], 4)
        for x in File.objects.filter(pk__in=j["result"]["files"]):
            self.assertIn(x.folder_id, inside)
        with mock.patch.object(archives.Budget, "__init__", lambda s, p: s.__dict__.update(max=1000, n=0)):
            bomb = self._zip([("big.bin", b"\0" * 50000)], "bomb.zip")
            self.assertIn("more than is normal", self.job(self.awa, f"zip/{bomb.pk}/extract", {}, "failed")["message"])
        self.assertFalse(File.objects.filter(name="big.bin").exists())
        self.assertEqual(list((self.drive.root / "tmp").glob("tool-*")), [])

    def test_a_tar_gives_its_files_and_never_its_links(self):
        b = io.BytesIO()
        with tarfile.open(fileobj=b, mode="w:gz") as t:
            i = tarfile.TarInfo("d/a.txt")
            i.size = 3
            t.addfile(i, io.BytesIO(b"abc"))
            s = tarfile.TarInfo("d/link")
            s.type, s.linkname = tarfile.SYMTYPE, "/etc/passwd"
            t.addfile(s)
        f = self.upload(self.awa, self.root(self.awa), "x.tar.gz", b.getvalue())
        self.assertEqual([e["path"] for e in self.tool(self.awa, f"zip/{f.pk}")["entries"]], ["d/a.txt"])
        self.assertEqual(self.job(self.awa, f"zip/{f.pk}/extract", {})["result"]["n"], 1)

    def test_only_with_rights(self):
        _r, work, _y = self.tree()
        self.tool(self.lamin, "zip", {"folders": [work]}, 404)
        self.tool(self.lamin, "zip", {"files": [str(self.plan.pk)]}, 404)
        z = self._zip([("a.txt", "A")])
        self.tool(self.lamin, f"zip/{z.pk}", {}, 404)
        self.post(self.awa, f"files/{z.pk}/action", {"action": "share", "user": self.lamin.pk, "level": "view"})
        self.assertFalse(self.tool(self.lamin, f"zip/{z.pk}")["can_edit"])
        self.tool(self.lamin, f"zip/{z.pk}/change", {"drop": ["a.txt"]}, 403)
        j = self.job(self.lamin, f"zip/{z.pk}/extract", {})                       # looking is enough to unpack for oneself
        self.assertEqual(Folder.objects.get(pk=j["result"]["folder"]).parent.owner, self.lamin)
        self.get(self.awa, "tools/jobs/" + j["id"], 404)                         # a job is seen by the one who started it
        self.tool(self.lamin, "zip", {"files": [str(z.pk)], "to": work}, 404)

    def test_the_allowance_counts(self):
        r, *_ = self.tree()
        big = self._zip([(f"{i}.bin", os.urandom(1000)) for i in range(3)])
        with mock.patch("apps.files.services.archives.quota_bytes", return_value=10):
            self.assertIn("space", self.job(self.awa, f"zip/{big.pk}/extract", {}, "failed")["message"])
            self.assertIn("allowance", self.job(self.awa, "zip", {"files": [str(self.pic.pk)], "to": r}, "failed")["message"])


class OtherToolTests(ToolBase):
    def test_pictures_get_smaller_and_lose_what_they_hide(self):
        from PIL import Image
        ex = Image.Exif()
        ex[0x010F] = "Kamera"
        ex.get_ifd(0x8825)[1] = "N"
        b = io.BytesIO()
        Image.new("RGB", (2000, 1000), (9, 90, 200)).save(b, "JPEG", exif=ex)
        f = self.upload(self.awa, self.root(self.awa), "a.jpg", b.getvalue())
        j = self.job(self.awa, "pictures", {"files": [str(f.pk)], "size": 800, "clean": True, "mark": "© Awa"})
        n = File.objects.get(pk=j["result"]["files"][0])
        self.assertEqual(n.name, "a (edited).jpg")
        im = Image.open(io.BytesIO(self.bytes_of(n)))
        self.assertEqual((im.size, len(im.getexif())), ((800, 400), 0))
        self.job(self.awa, "pictures", {"files": [str(f.pk)], "rotate": 90, "how": "version"})
        f.refresh_from_db()
        im = Image.open(io.BytesIO(self.bytes_of(f)))
        self.assertEqual((f.version_no, im.size, im.getexif().get(0x010F)), (2, (1000, 2000), "Kamera"))
        j = self.job(self.awa, "pictures", {"files": [str(f.pk)], "format": "webp"})
        self.assertTrue(File.objects.get(pk=j["result"]["files"][0]).name.endswith("a.webp"))
        t = self.upload(self.awa, self.root(self.awa), "bad.png", b"not a picture")
        self.job(self.awa, "pictures", {"files": [str(t.pk)]}, "failed")

    def test_rename_sort_cleanup_compare_parts_fingerprint(self):
        r = self.root(self.awa)
        fs = [self.upload(self.awa, r, n, d) for n, d in (("IMG_1.txt", b"a\nb\nc"), ("IMG_2.txt", b"a\nX\nc\nd"), ("copy.txt", b"a\nb\nc"))]
        ids = [str(f.pk) for f in fs]
        p = {"files": ids[:2], "find": "img_", "replace": "Trip ", "pattern": "{name} no {n}", "digits": 3}
        self.assertEqual(self.tool(self.awa, "rename", p)["names"][0], ["IMG_1.txt", "Trip 1 no 001.txt"])
        self.assertTrue(File.objects.filter(name="IMG_1.txt").exists())          # only looked at so far
        self.assertEqual(self.tool(self.awa, "rename", {**p, "apply": True})["done"], 2)
        self.tool(self.lamin, "rename", {**p, "apply": True}, 400)
        c = self.tool(self.awa, "compare", {"a": ids[0], "b": ids[1]})
        self.assertEqual((c["same"], c["added"], c["changed"]), (False, 1, 1))
        self.assertTrue(self.tool(self.awa, "compare", {"a": ids[0], "b": ids[2]})["exact"])
        d = self.get(self.awa, "tools/cleanup")["doubles"]
        self.assertEqual([f["name"] for f in d[0]["files"]], ["Trip 1 no 001.txt", "copy.txt"])
        import hashlib
        self.assertTrue(self.tool(self.awa, f"fingerprint/{ids[0]}", {"check": hashlib.md5(b"a\nb\nc").hexdigest().upper()})["same"])
        self.assertFalse(self.tool(self.awa, f"fingerprint/{ids[0]}", {"check": "0" * 64})["same"])
        self.assertEqual(self.tool(self.awa, "sort", {"folder": r, "by": "kind"})["folders"], ["Text and code"])
        data = os.urandom(2_500_000)
        big = self.upload(self.awa, r, "film.bin", data)
        j = self.job(self.awa, "split", {"file": str(big.pk), "mb": 1})
        self.assertEqual(j["result"]["n"], 3)
        self.post(self.awa, f"files/{big.pk}/action", {"action": "trash"})
        k = self.job(self.awa, "join", {"files": j["result"]["files"][::-1]})
        self.assertEqual(self.bytes_of(k["result"]["files"][0]), data)
        self.assertIn("missing", self.job(self.awa, "join", {"files": j["result"]["files"][1:]}, "failed")["message"])

    def test_text_files_keep_their_encoding_and_do_not_overwrite_others(self):
        f = self.upload(self.awa, self.root(self.awa), "a.txt", "é\r\nzwei\r\n".encode("cp1252"))
        d = self.get(self.awa, f"tools/text/{f.pk}")
        self.assertEqual(d["text"], "é\nzwei\n")
        rev = self.tool(self.awa, f"text/{f.pk}", {"text": "é\ndrei\n", "rev": d["rev"]})["rev"]
        self.assertEqual(self.bytes_of(f), "é\r\ndrei\r\n".encode("cp1252"))
        self.assertEqual(self.tool(self.awa, f"text/{f.pk}", {"text": "é\nvier\n", "rev": rev})["rev"], rev)      # one sitting
        self.tool(self.awa, f"text/{f.pk}", {"text": "old", "rev": 1}, 400)
        self.assertEqual(self.tool(self.awa, "text", {"folder": self.root(self.awa), "name": "List"})["file"]["name"], "List.txt")

    def test_viewers(self):
        r = self.root(self.awa)
        fd, p = tempfile.mkstemp()
        os.close(fd)
        con = sqlite3.connect(p)
        con.execute("create table people(name text, n int)")
        con.execute("insert into people values('Awa', 3)")
        con.commit()
        con.close()
        db = open(p, "rb").read()
        os.unlink(p)
        eml = b"From: a@x.gm\r\nTo: b@x.gm\r\nSubject: Hi\r\nMIME-Version: 1.0\r\nContent-Type: text/html\r\n\r\n<script>x()</script><p>Hello &amp; bye</p>"
        cases = {"m.eml": (eml, "email"), "c.vcf": (b"BEGIN:VCARD\nFN:Awa\nTEL:+220\nEND:VCARD", "table"), "d.sqlite": (db, "table"), "e.ics": (b"BEGIN:VEVENT\nSUMMARY:Party\nDTSTART:20270101T100000Z\nEND:VEVENT", "table"),
                 "t.gpx": (b'<gpx xmlns="x"><trk><trkseg><trkpt lat="13.4" lon="-16.6"/><trkpt lat="13.5" lon="-16.7"/></trkseg></trk></gpx>', "map"), "g.geojson": (b'{"type":"Point","coordinates":[-16.6,13.4]}', "map"),
                 "f.ttf": (b"\0\1", "font"), "s.stl": (b"solid", "model"), "u.bin": (b"MZ\0\1" * 9, "hex"), "n.ipynb": (b'{"cells":[{"cell_type":"code","source":["1+1"]}]}', "markdown"), "bad.gpx": (b"<gpx", "none")}
        for name, (data, kind) in cases.items():
            f = self.upload(self.awa, r, name, data)
            got = self.get(self.awa, f"files/{f.pk}/peek")
            self.assertEqual(got["type"], kind, (name, got))
            if name == "m.eml":
                self.assertEqual(got["text"], "Hello & bye")
            if name == "d.sqlite":
                self.assertEqual(got["sheets"][0]["rows"], [["name", "n"], ["Awa", "3"]])
            if name == "t.gpx":
                self.assertEqual(got["lines"][0][0], [13.4, -16.6])


class LinkRuleTests(ToolBase):
    def setUp(self):
        super().setUp()
        self.f = self.upload(self.awa, self.root(self.awa), "offer.txt", b"price 100\n")

    def visitor(self, ua=CHROME, ip="41.223.1.5"):
        return Client(HTTP_USER_AGENT=ua, REMOTE_ADDR=ip)

    def test_time_limits(self):
        x = self.link(file=str(self.f.pk), minutes=60)
        left = ShareLink.objects.get(pk=x["id"]).expires_at - timezone.now()
        self.assertTrue(datetime.timedelta(minutes=59) < left <= datetime.timedelta(minutes=60))
        until = (timezone.now() + datetime.timedelta(days=2)).isoformat()
        self.post(self.awa, "links/" + x["id"], {"action": "update", "until": until})
        self.assertEqual(ShareLink.objects.get(pk=x["id"]).expires_at.isoformat(), until)
        self.post(self.awa, "links", {"file": str(self.f.pk), "until": "2020-01-01T00:00"}, 400)
        self.post(self.awa, "links/" + x["id"], {"action": "update", "minutes": 10 ** 7})            # never past the longest allowed
        self.assertLess(ShareLink.objects.get(pk=x["id"]).expires_at, timezone.now() + datetime.timedelta(days=31))
        self.post(self.lamin, "links/" + x["id"], {"action": "update", "minutes": 5}, 404)
        ShareLink.objects.filter(pk=x["id"]).update(expires_at=timezone.now())
        self.assertEqual(self.visitor().get(x["url"]).status_code, 404)

    def test_look_only(self):
        x = self.link(file=str(self.f.pk), mode="view", watermark=True)
        c = self.visitor()
        page = c.get(x["url"])
        self.assertContains(page, "41.223.1.5")
        self.assertNotContains(page, "Download</a>")
        u = f"{x['url']}/{self.f.pk}"
        self.assertEqual(c.get(u + "/content").status_code, 404)
        self.assertEqual(c.get(u + "/content?inline=1", HTTP_SEC_FETCH_DEST="document").status_code, 404)
        self.assertEqual(c.get(u + "/content?inline=1").status_code, 200)
        self.assertEqual(c.get(u + "/edit").status_code, 404)
        self.assertEqual(c.post(u + "/save", "{}", content_type="application/json").status_code, 404)
        self.assertEqual(c.post(x["url"] + f"/drop?step=new&replace={self.f.pk}", "{}", content_type="application/json").status_code, 404)

    def test_one_device_only(self):
        x = self.link(file=str(self.f.pk), max_devices=1)
        bot = Client(HTTP_USER_AGENT="WhatsApp/2.23.20.0")
        self.assertNotContains(bot.get(x["url"]), "offer.txt")                 # the messenger's preview takes no place
        a, b = self.visitor(), self.visitor(PHONE, "102.140.2.2")
        self.assertContains(a.get(x["url"]), "one device only")
        self.assertEqual(a.get(f"{x['url']}/{self.f.pk}/content").status_code, 403)
        self.assertEqual(LinkVisitor.objects.count(), 0)
        self.assertRedirects(a.post(x["url"], {"take": "1"}), x["url"])
        self.assertContains(a.get(x["url"]), "offer.txt")
        self.assertEqual(b"".join(a.get(f"{x['url']}/{self.f.pk}/content").streaming_content), b"price 100\n")
        self.assertContains(b.get(x["url"]), "another device", status_code=403)
        self.assertEqual(b.post(x["url"], {"take": "1"}).status_code, 403)
        self.assertEqual(b.get(f"{x['url']}/{self.f.pk}/content").status_code, 403)
        b.cookies[devices.COOKIE] = a.cookies[devices.COOKIE].value            # the cookie copied to a phone
        self.assertContains(b.get(x["url"]), "belongs to another device", status_code=403)
        w = self.get(self.awa, f"links/{x['id']}/visitors")
        self.assertEqual([(v["browser"], v["os"], v["ip"], v["bound"], v["downloads"]) for v in w["devices"]], [("Chrome 140", "Windows 10/11", "41.223.1.5", True, 1)])
        self.assertIn("refused", [e["action"] for e in w["visits"]])
        self.get(self.lamin, f"links/{x['id']}/visitors", 404)
        self.post(self.awa, f"links/{x['id']}/visitors", {"visitor": w["devices"][0]["id"], "action": "release"})
        del b.cookies[devices.COOKIE]
        self.assertEqual(b.post(x["url"], {"take": "1"}).status_code, 302)
        self.assertEqual(a.get(x["url"]).status_code, 403)

    def test_cookie_is_not_readable_by_scripts_and_a_block_holds(self):
        x = self.link(file=str(self.f.pk))
        a = self.visitor()
        r = a.get(x["url"])
        self.assertTrue(r.cookies[devices.COOKIE]["httponly"])
        self.assertNotIn(r.cookies[devices.COOKIE].value, json.dumps(self.get(self.awa, f"links/{x['id']}/visitors")))
        a.post(x["url"] + "/hello", json.dumps({"tz": "Africa/Banjul", "name": "Lamin <b>", "evil": "x" * 999}), content_type="application/json")
        v = LinkVisitor.objects.get()
        self.assertEqual((v.info, v.name), ({"tz": "Africa/Banjul"}, "Lamin <b>"))
        self.assertContains(a.get(x["url"]), "Lamin &lt;b&gt;")
        self.post(self.awa, f"links/{x['id']}/visitors", {"visitor": str(v.pk), "action": "block"})
        self.assertEqual(a.get(x["url"]).status_code, 403)
        self.assertEqual(self.visitor().get(x["url"]).status_code, 403)          # cookies cleared: same address and browser
        self.assertEqual(self.visitor(PHONE).get(x["url"]).status_code, 200)

    def test_networks_and_openings(self):
        x = self.link(file=str(self.f.pk), networks="local 41.223.0.0/16")
        self.assertEqual(x["networks"], "local, 41.223.0.0/16")
        self.assertEqual(self.visitor(ip="192.168.1.9").get(x["url"]).status_code, 200)
        self.assertEqual(self.visitor(ip="41.223.7.7").get(x["url"]).status_code, 200)
        self.assertEqual(self.visitor(ip="8.8.8.8").get(x["url"]).status_code, 403)
        self.post(self.awa, "links", {"file": str(self.f.pk), "networks": "banjul"}, 400)
        y = self.link(file=str(self.f.pk), max_views=1)
        a, b = self.visitor(), self.visitor(PHONE)
        self.assertEqual(b.get(f"{y['url']}/{self.f.pk}/content").status_code, 403)       # not around the page
        self.assertEqual([a.get(y["url"]).status_code for _ in range(3)], [200, 200, 200])   # a reload is the same opening
        self.assertEqual(a.get(f"{y['url']}/{self.f.pk}/content").status_code, 200)
        self.assertEqual(b.get(y["url"]).status_code, 403)
        LinkVisitor.objects.filter(link_id=y["id"]).update(last_at=timezone.now() - datetime.timedelta(hours=2))
        self.assertEqual(a.get(y["url"]).status_code, 403)

    def test_changing_text_through_a_link(self):
        x = self.link(file=str(self.f.pk), mode="edit")
        c = Client(HTTP_USER_AGENT=CHROME, enforce_csrf_checks=True)
        u = f"{x['url']}/{self.f.pk}"
        page = c.get(u + "/edit")
        self.assertContains(page, "price 100")
        self.assertEqual(c.post(u + "/save", json.dumps({"text": "x", "rev": 1}), content_type="application/json").status_code, 403)
        tok = {"HTTP_X_CSRFTOKEN": re.search(r'csrfmiddlewaretoken" value="([^"]+)', page.content.decode())[1]}
        r = c.post(u + "/save", json.dumps({"text": "price 90\n", "rev": 1}), content_type="application/json", **tok)
        self.assertEqual(r.json(), {"ok": True, "rev": 2})
        self.assertEqual(self.bytes_of(self.f), b"price 90\n")
        self.assertEqual(c.post(u + "/save", json.dumps({"text": "x", "rev": 1}), content_type="application/json", **tok).status_code, 409)
        self.assertIn("by link", self.get(self.awa, f"files/{self.f.pk}")["versions"][0]["note"])
        n = c.post(f"{x['url']}/drop?step=new&replace={self.f.pk}", json.dumps({"name": "evil.exe", "size": 3}), content_type="application/json").json()
        c.put(f"{x['url']}/drop?id={n['id']}&offset=0&replace={self.f.pk}", b"new", content_type="application/octet-stream")
        self.assertTrue(c.post(f"{x['url']}/drop?id={n['id']}&step=finish&replace={self.f.pk}").json()["ok"])
        self.f.refresh_from_db()
        self.assertEqual((self.f.name, self.bytes_of(self.f), self.f.version_no), ("offer.txt", b"new", 3))
        self.assertEqual(set(LinkVisit.objects.values_list("action", flat=True)) - {"open"}, {"edit"})

    def test_an_edit_link_reaches_only_its_own_files(self):
        r = self.root(self.awa)
        d = self.post(self.awa, "folders", {"parent": r, "name": "Out"})["folder"]["id"]
        a = self.upload(self.awa, d, "a.txt", b"a")
        x = self.link(folder=d, mode="edit")
        c = self.visitor()
        self.assertContains(c.get(x["url"]), f"/{a.pk}/edit")
        for path in ("edit", "save", "view", "content", "peek"):
            self.assertEqual(c.get(f"{x['url']}/{self.f.pk}/{path}").status_code, 404, path)
        self.assertEqual(c.post(f"{x['url']}/drop?step=new&replace={self.f.pk}", "{}", content_type="application/json").status_code, 404)
        self.assertEqual(c.post(f"{x['url']}/drop?step=new", json.dumps({"name": "n", "size": 1}), content_type="application/json").status_code, 404)

    def test_office_through_a_link_never_shows_another_file(self):
        from apps.office import store
        pic, secret = self.upload(self.awa, self.root(self.awa), "logo.png", png(size=(9, 9))), self.upload(self.awa, self.root(self.awa), "secret.png", png((1, 2, 3), (7, 7)))
        ref = "/api/v1/files/files/{}/content?inline=1"
        doc = store.new_office(self.awa, ops.ensure_path(self.f.folder, "", self.awa), "doc", "Letter", {"v": 1, "html": f'<p>Hi</p><img src="{ref.format(pic.pk)}">'})
        x = self.link(file=str(doc.pk), mode="edit")
        c = self.visitor()
        page = c.get(f"{x['url']}/{doc.pk}/edit")
        self.assertContains(page, "data:image/png;base64")
        self.assertNotContains(page, str(pic.pk))
        got = c.get(f"{x['url']}/{doc.pk}/save").json()["content"]["html"]
        body = {"rev": 1, "content": {"v": 1, "html": got.replace("Hi", "Hello") + f'<img src="{ref.format(secret.pk)}"><script>x()</script>'}}
        self.assertTrue(c.post(f"{x['url']}/{doc.pk}/save", json.dumps(body), content_type="application/json").json()["ok"])
        html = store.load(File.objects.get(pk=doc.pk))["html"]
        self.assertIn(ref.format(pic.pk), html)
        self.assertNotIn("data:", html)
        self.assertNotIn(str(secret.pk), html)
        self.assertNotIn("script", html)
        for kind in ("sheet", "slides"):
            from apps.office import templates_lib
            g = store.new_office(self.awa, self.f.folder, kind, "T", templates_lib.make(kind, "blank", self.awa)[0])
            y = self.link(file=str(g.pk), mode="edit")
            self.assertEqual(c.get(f"{y['url']}/{g.pk}/edit").status_code, 200, kind)

    def test_a_shared_link_by_email_is_one_link_per_person(self):
        x = self.link(file=str(self.f.pk), mode="view", password="pw12", max_devices=1)
        with override_settings(EMAIL_HOST="mail.x.gm", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            r = self.post(self.awa, "links/" + x["id"], {"action": "send", "to": "a@x.gm, b@x.gm a@x.gm", "message": "Look <here>"})
            self.assertEqual(r["sent"], ["a@x.gm", "b@x.gm"])
            self.assertEqual([m.to for m in outbox.outbox], [["a@x.gm"], ["b@x.gm"]])
            self.assertIn("&lt;here&gt;", outbox.outbox[0].alternatives[0][0])
            self.assertNotIn("pw12", outbox.outbox[0].body)
            one = ShareLink.objects.get(recipient="b@x.gm")
            self.assertIn("/f/" + one.token, outbox.outbox[1].body)
            self.assertEqual((one.max_devices, one.allow_download, bool(one.password), one.token != x["token"]), (1, False, True, True))
            self.post(self.awa, "links/" + x["id"], {"action": "send", "to": "nobody"}, 400)
            self.post(self.lamin, "links/" + x["id"], {"action": "send", "to": "a@x.gm"}, 404)
            FilesSettings.objects.update(public_url="files.example.gm")
            y = self.link(file=str(self.f.pk), notify=True)
            self.assertTrue(y["public_url"].startswith("https://files.example.gm/f/"))
            with self.captureOnCommitCallbacks(execute=True):
                self.visitor(PHONE).get(y["url"])
            self.assertIn("Android 15", outbox.outbox[-1].body)
        self.post(self.awa, "links/" + x["id"], {"action": "send", "to": "a@x.gm"}, 400)              # no mail account: says so

    def test_a_new_password_asks_everyone_again(self):
        x = self.link(file=str(self.f.pk), password="one-1")
        c = self.visitor()
        c.post(x["url"], {"password": "one-1"})
        self.assertContains(c.get(x["url"]), "offer.txt")
        self.post(self.awa, "links/" + x["id"], {"action": "update", "password": "two-2"})
        self.assertContains(c.get(x["url"]), "protected")
        self.assertEqual(c.get(f"{x['url']}/{self.f.pk}/content").status_code, 401)


class DesignTests(ToolBase):
    PIC = "data:image/png;base64," + base64.b64encode(png(size=(4, 4))).decode()

    def new(self):
        r = self.as_(self.awa).post("/files/office/api/new/", json.dumps({"kind": "design", "w": 1080, "h": 1080}), content_type="application/json").json()
        return r["file"]["id"]

    def save(self, fid, content, rev, u=None, **more):
        return self.as_(u or self.awa).post(f"/files/office/api/{fid}/", json.dumps({"content": content, "rev": rev, **more}), content_type="application/json")

    def test_only_what_is_known_is_kept(self):
        fid = self.new()
        bad = '"><script>alert(1)</script>'
        els = [{"id": bad, "t": "text", "text": bad, "font": bad, "color": bad, "x": "NaN", "y": 5, "w": 1e99, "h": 3, "effect": {"k": bad, "c": bad}, "onload": "x()"},
               {"id": "a", "t": "draw", "d": "M0 0L" + bad}, {"id": "c", "t": "image", "m": "p1", "mask": bad, "x": 0, "y": 0, "w": 10, "h": 10},
               {"id": "d", "t": "script"}, {"id": "e", "t": "shape", "s": bad, "fill": {"g": ["#fff", bad, "#000"], "a": 9999}}]
        c = {"w": 500, "h": 1e9, "pages": [{"id": bad, "bg": {"k": "color", "c": "url(x)"}, "els": els}], "media": {"p1": self.PIC, "p2": "data:image/svg+xml;base64,PHN2Zz4=", "p3": self.PIC, bad: self.PIC}}
        r = self.save(fid, c, 1, thumb=self.PIC)
        self.assertEqual(r.status_code, 200, r.content)
        d = self.as_(self.awa).get(f"/files/office/api/{fid}/").json()["content"]
        text = json.dumps({**d, "pages": [{**p, "els": [{k: v for k, v in e.items() if k != "text"} for e in p["els"]]} for p in d["pages"]]})
        self.assertNotIn("script", text)
        self.assertNotIn("onload", text)
        self.assertEqual([e["t"] for e in d["pages"][0]["els"]], ["text", "image", "shape"])
        self.assertEqual(list(d["media"]), ["p1"])                              # an SVG, a stray name, and one nobody uses are gone
        self.assertEqual(d["pages"][0]["els"][2]["fill"], {"g": ["#fff", "#000"], "a": 360})
        f = File.objects.get(pk=fid)
        self.assertEqual((f.kind, f.blob.preview), ("design", "yes"))
        self.assertEqual(self.as_(self.awa).get(f"{API}files/{fid}/thumb").status_code, 200)
        page = self.as_(self.awa).get(f"/files/office/design/{fid}/")
        self.assertNotContains(page, "<script>alert(1)")
        self.assertEqual(self.get(self.awa, f"files/{fid}/peek")["type"], "design")

    def test_pictures_are_sent_once(self):
        fid = self.new()
        el = {"id": "c", "t": "image", "m": "p1", "x": 0, "y": 0, "w": 10, "h": 10}
        rev = self.save(fid, {"w": 100, "h": 100, "pages": [{"id": "p", "els": [el]}], "media": {"p1": self.PIC}}, 1).json()["rev"]
        r = self.save(fid, {"w": 200, "h": 100, "pages": [{"id": "p", "els": [el]}], "media": {}}, rev)
        self.assertEqual(r.status_code, 200)
        d = self.as_(self.awa).get(f"/files/office/api/{fid}/").json()["content"]
        self.assertEqual((d["w"], d["media"]["p1"]), (200, self.PIC))
        r = self.save(fid, {"w": 1, "h": 1, "pages": [{"id": "p", "els": [{**el, "m": "p9"}]}]}, r.json()["rev"])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.save(fid, {"pages": []}, 1).status_code, 409)
        self.assertEqual(self.save(fid, {"pages": []}, 1, self.lamin).status_code, 400)

    def test_a_visitor_changes_a_design(self):
        fid = self.new()
        x = self.link(file=fid, mode="edit")
        c = Client(HTTP_USER_AGENT=CHROME)
        self.assertContains(c.get(f"{x['url']}/{fid}/edit"), "/save")
        r = c.post(f"{x['url']}/{fid}/save", json.dumps({"rev": 1, "content": {"w": 100, "h": 100, "pages": [{"id": "p", "els": [{"t": "text", "text": "Hi"}]}]}}), content_type="application/json")
        self.assertTrue(r.json()["ok"], r.content)
        self.assertEqual(c.get(f"/files/office/api/{fid}/").status_code, 302)     # the link opens this one door only

    def test_studio_pages_brand_rows_and_exports(self):
        c = self.as_(self.awa)
        self.assertContains(c.get("/files/office/studio/"), "What will you design?")
        self.assertContains(c.get("/files/tools/"), "File tools")
        b = c.post("/files/office/studio/brand/", json.dumps({"colors": ["#0b7a4b", "red"], "logos": [self.PIC, "x"], "name": "Kunda"}), content_type="application/json").json()["brand"]
        self.assertEqual((b["colors"], b["logos"], b["name"]), (["#0b7a4b"], [self.PIC], "Kunda"))
        s = self.upload(self.awa, self.root(self.awa), "list.csv", b"Name,ID\nAwa,1\n\nLamin,2\n")
        self.assertEqual(c.get(f"/files/office/studio/rows/?file={s.pk}").json()["rows"], [["Name", "ID"], ["Awa", "1"], ["Lamin", "2"]])
        p = self.upload(self.awa, self.root(self.awa), "p.png", png(size=(5, 5)))
        self.assertTrue(c.post("/files/office/studio/picture/", json.dumps({"file": str(p.pk)}), content_type="application/json").json()["data"].startswith("data:image/png"))
        self.assertEqual(self.as_(self.lamin).post("/files/office/studio/picture/", json.dumps({"file": str(p.pk)}), content_type="application/json").status_code, 400)
        from django.core.files.uploadedfile import SimpleUploadedFile
        fid = self.new()
        r = self.as_(self.awa).post("/files/office/studio/export/", {"design": fid, "file": SimpleUploadedFile("a.png", png(size=(3, 3)))})
        self.assertEqual(r.json()["file"]["name"], "a.png")
        self.assertEqual(self.client.post("/files/office/studio/export/", {"design": fid, "file": SimpleUploadedFile("a.html", b"x")}).status_code, 400)
