"""File server & chat: storage, permissions, uploads, sharing, chat, phone backup."""
import datetime
import io
import json
import os
import shutil
import tempfile
import zipfile

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.core.models import Module, UserProfile
from apps.core.modules import invalidate
from apps.files import storage
from apps.files.models import Blob, Drive, File, FilesSettings, Folder, Member, Message

U = get_user_model()
API = "/api/v1/files/"


def png(color=(200, 30, 30), size=(800, 600)):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "PNG")
    return b.getvalue()


class Base(TestCase):
    def setUp(self):
        cache.clear()
        Module.objects.update_or_create(key="files", defaults={"enabled": True})
        invalidate()
        self.tmp = tempfile.mkdtemp(prefix="ehs-files-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.drive = Drive.objects.create(name="Box disk", path=self.tmp, is_default=True, encrypted=True, slug="box")
        storage.ensure_drive_dirs(self.drive)
        self.boss = U.objects.create_superuser("boss", "b@x.gm", "pw")
        self.awa = self.person("awa")
        self.lamin = self.person("lamin")

    def person(self, name):
        u = U.objects.create_user(name, f"{name}@x.gm", "pw-pw-pw-pw", first_name=name.title())
        UserProfile.objects.update_or_create(user=u, defaults={"role": "files"})
        Member.objects.create(user=u)
        return u

    def as_(self, u):
        self.client.force_login(u)
        return self.client

    def j(self, r, status=200):
        self.assertEqual(r.status_code, status, r.content[:400])
        return r.json()

    def get(self, u, url, status=200):
        return self.j(self.as_(u).get(API + url), status)

    def post(self, u, url, data=None, status=200):
        return self.j(self.as_(u).post(API + url, json.dumps(data or {}), content_type="application/json"), status)

    def upload(self, u, folder, name, data, chunk=None, **extra):
        res = self.post(u, "uploads", {"folder": str(folder), "name": name, "size": len(data), **extra})
        if not data:
            return File.objects.get(pk=res["file"]["id"])
        up = res["upload"]
        chunk = chunk or len(data)
        for off in range(0, len(data), chunk):
            r = self.as_(u).put(f"{API}uploads/{up['id']}?offset={off}", data[off:off + chunk],
                                content_type="application/octet-stream")
            self.j(r)
        res = self.post(u, f"uploads/{up['id']}/finish")
        return File.objects.get(pk=res["file"]["id"])

    def root(self, u):
        return self.get(u, "me")["root"]["id"]


class StorageTests(Base):
    def test_chunked_upload_is_encrypted_on_disk_and_reads_back_with_ranges(self):
        data = os.urandom(3 * 1024 * 1024 + 777)
        f = self.upload(self.awa, self.root(self.awa), "report.bin", data, chunk=1024 * 1024)
        self.assertEqual(f.size, len(data))
        raw = storage.blob_path(f.blob).read_bytes()
        self.assertTrue(raw.startswith(storage.MAGIC))
        self.assertNotIn(data[:4096], raw)                              # not readable on the disk
        r = self.as_(self.awa).get(f"{API}files/{f.pk}/content")
        self.assertEqual(b"".join(r.streaming_content), data)
        r = self.as_(self.awa).get(f"{API}files/{f.pk}/content", HTTP_RANGE="bytes=1048570-1048590")
        self.assertEqual(r.status_code, 206)
        self.assertEqual(b"".join(r.streaming_content), data[1048570:1048591])
        self.assertEqual(r["Content-Range"], f"bytes 1048570-1048590/{len(data)}")
        r = self.as_(self.awa).get(f"{API}files/{f.pk}/content", HTTP_RANGE="bytes=-10")
        self.assertEqual(b"".join(r.streaming_content), data[-10:])

    def test_the_box_disk_always_keeps_room_for_the_system(self):
        from unittest import mock
        gb = 1024 ** 3
        with mock.patch("apps.files.storage.disk_usage", return_value={"total": 100 * gb, "used": 88 * gb, "free": 12 * gb}):
            self.assertEqual(storage.reserve_bytes(self.drive), 10 * gb)      # same disk as the database: 10%
            e = self.post(self.awa, "uploads", {"folder": self.root(self.awa), "name": "big.mov", "size": 3 * gb}, status=503)
            self.assertIn("10% free", e["error"])
            self.post(self.awa, "uploads", {"folder": self.root(self.awa), "name": "ok.mov", "size": 1 * gb})
            self.assertEqual(storage.pending_bytes(self.drive), 1 * gb)     # counted until it arrives

    def test_a_dropped_chunk_resumes_and_a_resent_chunk_is_not_doubled(self):
        data = os.urandom(300000)
        up = self.post(self.awa, "uploads", {"folder": self.root(self.awa), "name": "v.mp4", "size": len(data)})["upload"]
        c = self.as_(self.awa)
        self.j(c.put(f"{API}uploads/{up['id']}?offset=0", data[:100000], content_type="application/octet-stream"))
        self.j(c.put(f"{API}uploads/{up['id']}?offset=200000", data[200000:], content_type="application/octet-stream"), 400)
        self.assertEqual(self.get(self.awa, f"uploads/{up['id']}")["upload"]["received"], 100000)
        self.j(c.put(f"{API}uploads/{up['id']}?offset=50000", data[50000:200000], content_type="application/octet-stream"))
        self.j(c.put(f"{API}uploads/{up['id']}?offset=200000", data[200000:], content_type="application/octet-stream"))
        f = File.objects.get(pk=self.post(self.awa, f"uploads/{up['id']}/finish")["file"]["id"])
        self.assertEqual(storage.read_bytes(f.blob), data)

    def test_a_damaged_upload_is_refused_by_checksum(self):
        import hashlib
        data = b"hello world" * 1000
        up = self.post(self.awa, "uploads", {"folder": self.root(self.awa), "name": "a.txt", "size": len(data),
                                             "sha256": hashlib.sha256(b"other").hexdigest()})["upload"]
        self.j(self.as_(self.awa).put(f"{API}uploads/{up['id']}?offset=0", data, content_type="application/octet-stream"))
        self.assertIn("damaged", self.post(self.awa, f"uploads/{up['id']}/finish", status=400)["error"])

    def test_same_content_is_stored_once_and_deleted_with_its_last_file(self):
        data = os.urandom(5000)
        a = self.upload(self.awa, self.root(self.awa), "one.jpg", data)
        b = self.upload(self.lamin, self.root(self.lamin), "two.jpg", data)
        self.assertEqual(a.blob_id, b.blob_id)
        self.assertEqual(Blob.objects.count(), 1)
        path = storage.blob_path(a.blob)
        from apps.files.services.ops import purge_file
        purge_file(a)
        self.assertTrue(path.exists())
        purge_file(b)
        self.assertFalse(path.exists())
        self.assertEqual(Blob.objects.count(), 0)

    def test_tampering_is_detected(self):
        f = self.upload(self.awa, self.root(self.awa), "x.bin", os.urandom(4000))
        p = storage.blob_path(f.blob)
        raw = bytearray(p.read_bytes())
        raw[40] ^= 1
        p.write_bytes(bytes(raw))
        with self.assertRaises(storage.StorageError):
            storage.read_bytes(f.blob)

    def test_names_never_reach_the_disk(self):
        f = self.upload(self.awa, self.root(self.awa), "../../etc/passwd", b"x" * 10)
        self.assertNotIn("/", f.name)
        self.assertTrue(str(storage.blob_path(f.blob)).startswith(self.tmp))
        self.assertEqual(f.name, "_.._etc_passwd")

    def test_same_name_gets_a_number_and_replace_makes_a_version(self):
        root = self.root(self.awa)
        a = self.upload(self.awa, root, "Report.pdf", b"one")
        b = self.upload(self.awa, root, "report.pdf", b"two")
        self.assertEqual(b.name, "report (2).pdf")
        c = self.upload(self.awa, root, "Report.pdf", b"three!", replace=str(a.pk))
        self.assertEqual(c.pk, a.pk)
        c.refresh_from_db()
        self.assertEqual((c.version_no, c.size), (2, 6))
        v1 = c.versions.get(no=1)
        self.assertEqual(b"".join(self.as_(self.awa).get(f"{API}files/{c.pk}/versions/{v1.pk}/content").streaming_content), b"one")
        self.post(self.awa, f"files/{c.pk}/action", {"action": "restore_version", "version": str(v1.pk)})
        c.refresh_from_db()
        self.assertEqual((c.version_no, storage.read_bytes(c.blob)), (3, b"one"))

    def test_photo_previews_keep_the_original(self):
        data = png()
        f = self.upload(self.awa, self.root(self.awa), "beach.png", data)
        f.refresh_from_db()
        self.assertEqual((f.kind, f.width, f.height), ("image", 800, 600))
        self.assertEqual(storage.read_bytes(f.blob), data)                         # byte for byte
        r = self.as_(self.awa).get(f"{API}files/{f.pk}/thumb")
        self.assertEqual((r.status_code, r["Content-Type"]), (200, "image/webp"))
        self.assertIn(b"WEBP", r.content[:16])

    def test_a_photo_whose_camera_wrote_nonsense_still_gets_its_preview(self):
        """A phone without a position writes 0/0 as its GPS: PostgreSQL refuses NaN in JSON, and the whole preview was lost."""
        from PIL import Image
        from PIL.TiffImagePlugin import IFDRational as R
        from apps.files import tasks
        ex = Image.Exif()
        ex[271] = "Made\x00 up"
        ex.get_ifd(0x8769).update({33437: R(18, 10), 37386: R(0, 0), 34855: 640})
        ex.get_ifd(0x8825).update({1: "N", 2: (R(0, 0), R(0, 0), R(0, 0)), 3: "W", 4: (R(0, 0), R(0, 0), R(0, 0))})
        b = io.BytesIO()
        Image.new("RGB", (900, 600), "teal").save(b, "JPEG", exif=ex)
        f = self.upload(self.awa, self.root(self.awa), "nowhere.jpg", b.getvalue())
        f.refresh_from_db()
        self.assertEqual((f.blob.preview, f.width), ("yes", 900))
        m = f.meta["exif"]
        self.assertEqual((m["iso"], m["f"], "lat" in m, "focal" in m, "\x00" in m["make"]), (640, 1.8, False, False, False))
        # one that broke before this was repaired is made again, by itself
        Blob.objects.filter(pk=f.blob_id).update(preview="", meta={}, created=timezone.now() - datetime.timedelta(hours=2))
        File.objects.filter(pk=f.pk).update(width=None, meta={})
        self.assertEqual(tasks.missing_previews(), 1)
        f = File.objects.get(pk=f.pk)
        self.assertEqual((f.blob.preview, f.width), ("yes", 900))
        self.assertEqual(tasks.missing_previews(), 0)

    def test_quota(self):
        Member.objects.filter(user=self.awa).update(quota_gb=0)
        FilesSettings.objects.update_or_create(defaults={"default_quota_gb": 1})
        s = FilesSettings.get()
        s.default_quota_gb = 1
        s.save()
        Member.objects.filter(user=self.awa).update(quota_gb=None)
        e = self.post(self.awa, "uploads", {"folder": self.root(self.awa), "name": "big.iso", "size": 2 * 1024 ** 3},
                      status=400)
        self.assertIn("allowance", e["error"])

    def test_html_is_never_served_inline(self):
        f = self.upload(self.awa, self.root(self.awa), "evil.html", b"<script>alert(1)</script>")
        r = self.as_(self.awa).get(f"{API}files/{f.pk}/content?inline=1")
        self.assertEqual(r["Content-Type"], "application/octet-stream")
        self.assertTrue(r["Content-Disposition"].startswith("attachment"))
        self.assertIn("sandbox", r["Content-Security-Policy"])
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")


class AccessTests(Base):
    def test_my_files_are_private_even_to_administrators(self):
        f = self.upload(self.awa, self.root(self.awa), "diary.txt", b"secret")
        self.get(self.lamin, f"files/{f.pk}", 404)
        self.get(self.boss, f"files/{f.pk}", 404)
        self.get(self.lamin, f"folders/{self.root(self.awa)}", 404)
        s = FilesSettings.get()
        s.admins_see_all = True
        s.save()
        self.get(self.boss, f"files/{f.pk}")

    def test_sharing_a_folder_and_a_file(self):
        root = self.root(self.awa)
        d = self.post(self.awa, "folders", {"parent": root, "name": "Invoices"})["folder"]
        f = self.upload(self.awa, d["id"], "inv-1.pdf", b"%PDF-1.4 hi")
        self.post(self.awa, f"folders/{d['id']}/access", {"user": self.lamin.pk, "level": "view"})
        self.assertEqual(self.get(self.lamin, f"folders/{d['id']}")["files"][0]["name"], "inv-1.pdf")
        self.post(self.lamin, "uploads", {"folder": d["id"], "name": "x.txt", "size": 1}, status=403)
        self.post(self.lamin, f"files/{f.pk}/action", {"action": "trash"}, status=403)
        self.assertEqual(len(self.get(self.lamin, "shared")["folders"]), 1)
        self.post(self.awa, f"folders/{d['id']}/access", {"user": self.lamin.pk, "level": "none"})
        self.get(self.lamin, f"files/{f.pk}", 404)
        g = self.upload(self.awa, root, "photo.jpg", b"jpeg")
        self.post(self.awa, f"files/{g.pk}/action", {"action": "share", "user": self.lamin.pk, "level": "view"})
        self.get(self.lamin, f"files/{g.pk}")
        self.get(self.lamin, f"folders/{root}", 404)          # the file, not the folder around it

    def test_team_folders(self):
        t = self.post(self.boss, "admin/teams", {"name": "Finance", "users": [self.awa.pk]})["folder"]
        self.assertEqual([x["name"] for x in self.get(self.awa, "me")["teams"]], ["Finance"])
        self.upload(self.awa, t["id"], "budget.xlsx", b"PK..")
        self.get(self.lamin, f"folders/{t['id']}", 404)
        self.post(self.awa, "admin/teams", {"name": "Hack"}, status=403)

    def test_files_role_is_kept_to_the_file_server(self):
        Module.objects.update_or_create(key="link", defaults={"enabled": True})
        invalidate()
        c = self.as_(self.awa)
        self.assertEqual(c.get("/").url, "/files/")
        self.assertEqual(c.get("/system/settings/").status_code, 403)
        self.assertEqual(c.get("/files/").status_code, 200)
        self.assertEqual(c.get("/api/v1/m/overview").status_code, 403)
        self.assertEqual(c.get("/api/v1/m/me").status_code, 200)

    def test_not_a_member_no_access(self):
        bob = U.objects.create_user("bob", "", "pw")
        UserProfile.objects.update_or_create(user=bob, defaults={"role": "operator"})
        self.get(bob, "me", 403)
        Member.objects.create(user=bob)
        self.get(bob, "me")

    def test_module_off(self):
        Module.objects.filter(key="files").update(enabled=False)
        invalidate()
        self.assertEqual(self.as_(self.awa).get(API + "me").status_code, 404)

    def test_csrf_is_checked_for_the_web(self):
        from django.test import Client
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.awa)
        r = c.post(API + "folders", json.dumps({"parent": self.root(self.awa), "name": "x"}), content_type="application/json")
        self.assertEqual(r.status_code, 401)

    def test_move_copy_trash_restore(self):
        root = self.root(self.awa)
        a = self.post(self.awa, "folders", {"parent": root, "name": "A"})["folder"]
        b = self.post(self.awa, "folders", {"parent": root, "name": "B"})["folder"]
        f = self.upload(self.awa, a["id"], "doc.txt", b"text")
        self.post(self.awa, "bulk", {"action": "copy", "files": [str(f.pk)], "to": b["id"]})
        self.assertEqual(File.objects.filter(blob=f.blob).count(), 2)
        self.post(self.awa, f"folders/{a['id']}/action", {"action": "move", "to": b["id"]})
        self.post(self.awa, f"folders/{b['id']}/action", {"action": "move", "to": a["id"]}, status=400)
        self.post(self.awa, f"files/{f.pk}/action", {"action": "trash"})
        t = self.get(self.awa, "trash")
        self.assertEqual([x["name"] for x in t["files"]], ["doc.txt"])
        self.post(self.awa, f"files/{f.pk}/action", {"action": "restore"})
        self.assertIsNone(File.objects.get(pk=f.pk).trashed_at)


class ShareLinkTests(Base):
    def test_link_with_password_download_and_zip(self):
        root = self.root(self.awa)
        d = self.post(self.awa, "folders", {"parent": root, "name": "Wedding"})["folder"]
        self.upload(self.awa, d["id"], "a.jpg", png())
        f = self.upload(self.awa, d["id"], "b.txt", b"hello")
        link = self.post(self.awa, "links", {"folder": d["id"], "password": "sesame", "days": 3, "upload": True})["link"]
        from django.test import Client
        anon = Client()
        r = anon.get(link["url"])
        self.assertContains(r, "password")
        for _ in range(5):
            anon.post(link["url"], {"password": "nope"})
        r = anon.post(link["url"], {"password": "sesame"})
        self.assertContains(r, "Too many", status_code=401)
        cache.clear()
        anon.post(link["url"], {"password": "sesame"})
        self.assertContains(anon.get(link["url"]), "b.txt")
        self.assertEqual(b"".join(anon.get(f"{link['url']}/{f.pk}/content").streaming_content), b"hello")
        z = zipfile.ZipFile(io.BytesIO(b"".join(anon.get(f"{link['url']}/zip").streaming_content)))
        self.assertEqual(sorted(z.namelist()), ["a.jpg", "b.txt"])
        other = self.upload(self.awa, root, "private.txt", b"no")
        self.assertEqual(anon.get(f"{link['url']}/{other.pk}/content").status_code, 404)
        # file request: a visitor drops a file in
        r = anon.post(f"{link['url']}/drop?step=new", json.dumps({"name": "gift.txt", "size": 4, "from": "Fatou"}),
                      content_type="application/json")
        up = r.json()["id"]
        anon.put(f"{link['url']}/drop?id={up}&offset=0", b"love", content_type="application/octet-stream")
        self.assertEqual(anon.post(f"{link['url']}/drop?id={up}&step=finish").json()["name"], "Fatou - gift.txt")
        self.post(self.awa, f"links/{link['id']}", {"action": "revoke"})
        self.assertEqual(anon.get(link["url"]).status_code, 404)


class ChatTests(Base):
    def test_direct_chat_with_files_reactions_and_receipts(self):
        c = self.post(self.awa, "chats", {"users": [self.lamin.pk]})["chat"]
        self.assertEqual(self.post(self.lamin, "chats", {"users": [self.awa.pk]})["chat"]["id"], c["id"])
        photo = self.upload(self.awa, self.root(self.awa), "sunset.png", png((250, 120, 0)))
        blobs = Blob.objects.count()
        m = self.post(self.awa, f"chats/{c['id']}", {"text": "Look!", "files": [str(photo.pk)]})["message"]
        self.assertEqual(Blob.objects.count(), blobs)                       # sent without a new copy
        self.assertEqual(m["files"][0]["name"], "sunset.png")
        lam = self.get(self.lamin, "chats")
        self.assertEqual(lam["unread"], 1)
        view = self.get(self.lamin, f"chats/{c['id']}")
        self.assertEqual(view["messages"][0]["text"], "Look!")
        att = view["messages"][0]["files"][0]["id"]
        r = self.as_(self.lamin).get(f"{API}files/{att}/content")
        self.assertEqual(b"".join(r.streaming_content), storage.read_bytes(photo.blob))
        self.post(self.lamin, f"files/{att}/action", {"action": "save"})              # into Lamin's files
        self.assertTrue(File.objects.filter(owner=self.lamin, name="sunset.png", folder__space="personal").exists())
        self.post(self.lamin, f"files/{att}/action", {"action": "trash"}, status=403)  # not his to delete
        self.post(self.lamin, f"messages/{m['id']}", {"action": "react", "emoji": "❤️"})
        self.post(self.lamin, f"chats/{c['id']}/action", {"action": "read"})
        self.assertEqual(self.get(self.lamin, "chats")["unread"], 0)
        self.assertIsNotNone(self.get(self.awa, f"chats/{c['id']}")["read_upto"])
        self.post(self.lamin, f"messages/{m['id']}", {"action": "edit", "text": "mine now"}, status=400)
        self.post(self.awa, f"messages/{m['id']}", {"action": "edit", "text": "Look at this!"})
        self.post(self.awa, f"messages/{m['id']}", {"action": "delete"})
        self.assertEqual(self.get(self.lamin, f"chats/{c['id']}")["messages"][0]["files"], [])
        stored = Message.objects.get(pk=m["id"]).text_enc
        self.assertNotIn("Look", stored)

    def test_text_is_encrypted_at_rest_and_typing(self):
        c = self.post(self.awa, "chats", {"users": [self.lamin.pk]})["chat"]
        self.post(self.awa, f"chats/{c['id']}", {"text": "the safe code is 1234"})
        self.assertNotIn("1234", Message.objects.get().text_enc)
        self.post(self.awa, f"chats/{c['id']}/action", {"action": "typing"})
        self.assertEqual(self.get(self.lamin, f"chats/{c['id']}")["typing"], ["Awa"])
        self.get(self.boss, f"chats/{c['id']}", 404)                        # not a member: not even admins

    def test_groups(self):
        g = self.post(self.awa, "chats", {"users": [self.lamin.pk, self.boss.pk], "title": "Office", "group": True})["chat"]
        self.assertEqual(g["title"], "Office")
        self.post(self.lamin, f"chats/{g['id']}/action", {"action": "remove", "user": self.boss.pk}, status=400)
        self.post(self.awa, f"chats/{g['id']}/action", {"action": "remove", "user": self.boss.pk})
        self.get(self.boss, f"chats/{g['id']}", 404)
        self.post(self.lamin, f"chats/{g['id']}/action", {"action": "leave"})
        self.assertIn("left", self.get(self.awa, f"chats/{g['id']}")["messages"][-1]["text"])


class BackupTests(Base):
    def test_phone_folder_backup_sends_only_what_is_missing(self):
        root = self.root(self.awa)
        bs = self.post(self.awa, "backups", {"name": "Camera", "folder": root, "new_folder": "Phone camera",
                                             "source": "photos"})["backup"]
        self.assertEqual(Folder.objects.get(pk=bs["folder"]).name, "Phone camera")
        items = [{"key": "DCIM/a.jpg", "size": 3, "mtime": 1700000000}, {"key": "DCIM/b.jpg", "size": 4, "mtime": 1700000001}]
        plan = self.post(self.awa, f"backups/{bs['id']}", {"action": "plan", "items": items})
        self.assertEqual(sorted(plan["need"]), ["DCIM/a.jpg", "DCIM/b.jpg"])
        # exactly what the phone sends: the backup set, no folder
        up = self.post(self.awa, "uploads", {"name": "a.jpg", "size": 3, "backup": bs["id"], "key": "DCIM/a.jpg",
                                             "rel": "2026/July", "mtime": 1700000000})["upload"]
        self.j(self.as_(self.awa).put(f"{API}uploads/{up['id']}?offset=0", b"abc", content_type="application/octet-stream"))
        self.post(self.awa, f"uploads/{up['id']}/finish")
        plan = self.post(self.awa, f"backups/{bs['id']}", {"action": "plan", "items": items})
        self.assertEqual(plan["need"], ["DCIM/b.jpg"])
        f = File.objects.get(name="a.jpg")
        self.assertEqual([c["name"] for c in self.get(self.awa, f"files/{f.pk}")["path"]],
                         ["My files", "Phone camera", "2026", "July"])
        items[0]["size"] = 5                                                  # edited on the phone
        self.assertEqual(sorted(self.post(self.awa, f"backups/{bs['id']}", {"action": "plan", "items": items})["need"]),
                         ["DCIM/a.jpg", "DCIM/b.jpg"])
        r = self.post(self.awa, f"backups/{bs['id']}", {"action": "report", "sent": 1})
        self.assertEqual(r["backup"]["files"], 1)
        self.get(self.lamin, f"backups/{bs['id']}", 404)


class DriveAndStatsTests(Base):
    def test_admin_adds_a_folder_drive_and_spill_over(self):
        with self.settings(DATA_DIR=self.tmp):
            d = self.post(self.boss, "admin/drives", {"kind": "local", "name": "Archive"})["drive"]
        self.assertEqual(d["status"], "ok")
        self.assertTrue(d["path"].startswith(self.tmp))
        self.post(self.awa, "admin/drives", {"kind": "local", "name": "x"}, status=403)
        drives = self.get(self.boss, "admin/drives")["drives"]
        self.assertEqual(len(drives), 2)
        self.post(self.boss, f"admin/drives/{d['id']}", {"action": "default"})
        self.assertTrue(Drive.objects.get(pk=d["id"]).is_default)
        f = self.upload(self.awa, self.root(self.awa), "new.txt", b"on the archive")
        self.assertEqual(str(f.blob.drive_id), d["id"])

    def test_a_missing_disk_is_noticed_and_not_written_to(self):
        (self.drive.root / storage.MARKER).unlink()
        from apps.files.services.drives import check
        check(self.drive)
        self.assertEqual(self.drive.status, "missing")
        from apps.monitoring.models import Alert
        self.assertTrue(Alert.objects.filter(source="files").exists())

    def test_moving_a_folder_to_another_drive_keeps_the_files(self):
        other = Drive.objects.create(name="USB", path=tempfile.mkdtemp(dir=self.tmp), encrypted=False, slug="usb")
        storage.ensure_drive_dirs(other)
        root = Folder.objects.get(pk=self.root(self.awa))
        f = self.upload(self.awa, root.pk, "keep.txt", b"precious")
        from apps.files.services.drives import move_folder_to
        self.assertEqual(move_folder_to(root, other), 1)
        f.refresh_from_db()
        self.assertEqual((f.blob.drive_id, storage.read_bytes(f.blob)), (other.pk, b"precious"))
        self.assertFalse(f.blob.encrypted)

    def test_insights(self):
        self.upload(self.awa, self.root(self.awa), "a.png", png())
        self.upload(self.awa, self.root(self.awa), "b.pdf", b"%PDF" * 100)
        s = self.get(self.awa, "stats")
        kinds = {k["kind"]: k["files"] for k in s["kinds"]}
        self.assertEqual((kinds["image"], kinds["pdf"]), (1, 1))
        self.assertEqual(sum(d["count"] for d in s["uploads"]), 2)
        self.assertNotIn("drives", s)
        a = self.get(self.boss, "stats?scope=all")
        self.assertEqual(len(a["drives"]), 1)
        self.assertIn("dedup", a)

    def test_members_and_pairing(self):
        r = self.post(self.boss, "admin/members", {"username": "fatou", "first_name": "Fatou", "quota_gb": "20"})
        self.assertTrue(r["password"])
        self.assertEqual(r["member"]["role"], "files")
        self.assertTrue(self.client.login(username="fatou", password=r["password"]))
        e = self.post(self.boss, f"admin/members/{r['member']['id']}", {"action": "pair"}, status=400)
        self.assertIn("Phone app", e["error"])
        Module.objects.update_or_create(key="link", defaults={"enabled": True})
        invalidate()
        self.assertIn("/link/pair/", self.post(self.boss, f"admin/members/{r['member']['id']}", {"action": "pair"})["pair_url"])

    def test_pages_render(self):
        for url in ("/files/", "/files/chat/", "/files/insights/", "/files/photos/", "/files/drives/", "/files/people/",
                    "/files/settings/"):
            self.assertEqual(self.as_(self.boss).get(url).status_code, 200, url)
        self.assertEqual(self.as_(self.awa).get("/files/drives/").status_code, 403)

    def test_agent_refuses_system_disks(self):
        from agent.core import Agent, RecordingRunner
        a = Agent(runner=RecordingRunner(), state_file="/dev/null")
        lsblk = {"blockdevices": [
            {"name": "sda", "path": "/dev/sda", "size": 500e9, "type": "disk", "rm": "0", "ro": "0",
             "children": [{"name": "sda1", "path": "/dev/sda1", "size": 499e9, "type": "part", "mountpoint": "/"}]},
            {"name": "sdb", "path": "/dev/sdb", "size": 2e12, "type": "disk", "rm": "1", "ro": "0", "model": "USB HDD"}]}
        a.runner.run = lambda cmd, **k: (0, json.dumps(lsblk), "") if cmd[0] == "lsblk" else (0, "", "")
        disks = a.handle({"cmd": "files_disks"})["result"]
        self.assertEqual([(d["path"], d["usable"]) for d in disks], [("/dev/sda", False), ("/dev/sdb", True)])
        self.assertIn("in use", a.handle({"cmd": "files_prepare", "args": {"device": "/dev/sda1", "slug": "x"}})["error"])
        self.assertFalse(a.handle({"cmd": "files_prepare", "args": {"device": "/dev/sdb; rm -rf /", "slug": "x"}})["ok"])
        r = a.handle({"cmd": "files_prepare", "args": {"device": "/dev/sdb", "slug": "big", "format": True}})
        self.assertTrue(r["ok"], r)
        self.assertIn("nofail", a.runner.files["/etc/fstab"])
        bad = a.handle({"cmd": "files_mount_share", "args": {"kind": "smb", "source": "//nas/x;reboot", "slug": "n"}})
        self.assertFalse(bad["ok"])



class ChatOnceTests(Base):
    def test_a_resent_message_is_not_doubled(self):
        c = self.post(self.awa, "chats", {"users": [self.lamin.pk]})["chat"]
        a = self.post(self.awa, f"chats/{c['id']}", {"text": "hello", "client_id": "lx3-abc123"})["message"]
        b = self.post(self.awa, f"chats/{c['id']}", {"text": "hello", "client_id": "lx3-abc123"})["message"]
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(b["client_id"], "lx3-abc123")
        self.assertEqual(Message.objects.count(), 1)
        self.post(self.awa, f"chats/{c['id']}", {"text": "hello"})          # no id: a new message every time
        self.post(self.lamin, f"chats/{c['id']}", {"text": "hello", "client_id": "lx3-abc123"})   # someone else's id space
        self.assertEqual(Message.objects.count(), 3)
