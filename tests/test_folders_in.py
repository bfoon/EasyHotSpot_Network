"""Whole folders on their way into the file server (apps/files/trees.py)."""
import hashlib
import json

from apps.files.models import File, Folder, FolderAccess, Member
from tests.test_files import API, Base

T = 1_790_000_000


class FoldersIn(Base):
    def root(self, u):
        return self.get(u, "me")["root"]["id"]

    def pack(self, u, files, status=200, cut=0):
        """files: [(folder id, name, bytes, {more})]"""
        head = json.dumps([{"folder": d, "name": n, "size": len(b), "mtime": T, **(m[0] if m else {})} for d, n, b, *m in files]).encode()
        body = len(head).to_bytes(4, "big") + head + b"".join(x[2] for x in files)
        r = self.as_(u).post(API + "uploads/pack", body[:len(body) - cut] if cut else body, content_type="application/octet-stream")
        return self.j(r, status)

    def plan(self, u, to, rows, roots=()):
        return self.post(u, f"folders/{to}/plan", {"files": rows, "roots": list(roots)})

    def bring(self):
        me = self.root(self.awa)
        ids = self.post(self.awa, f"folders/{me}/tree", {"dirs": ["Photos", "Photos/2026/July", "Photos/Empty"]})
        self.pack(self.awa, [(ids["ids"]["Photos/2026/July"], "a.txt", b"first"), (ids["ids"]["Photos"], "b.txt", b"second"), (ids["ids"]["Photos"], "nil.txt", b"")])
        return me, ids

    def test_the_tree_and_its_files(self):
        me, r = self.bring()
        self.assertEqual(len(r["made"]), 1)
        self.assertEqual(sorted(Folder.objects.filter(owner=self.awa).exclude(pk=me).values_list("name", flat=True)), ["2026", "Empty", "July", "Photos"])
        f = File.objects.get(name="a.txt")
        self.assertEqual((f.folder.name, f.folder.parent.name, f.owner, f.size, f.meta["sent"]["t"]), ("July", "2026", self.awa, 5, T))
        r = self.as_(self.awa).get(f"{API}files/{f.pk}/content")
        self.assertEqual(b"".join(r.streaming_content) if r.streaming else r.content, b"first")

    def test_the_same_folder_again(self):
        me, _ = self.bring()
        rows = [["photos/2026/July", "A.txt", 5, T], ["Photos", "b.txt", 6, T + 9], ["Photos", "b2.txt", 6, T], ["Photos", "nil.txt", 0, T], ["Photos/2026/July", "a.txt", 7, T], ["Photos/new", "x.txt", 1, T]]
        r = self.plan(self.awa, me, rows, ["Photos", "Music"])
        self.assertEqual({k: v[1] for k, v in r["here"].items()}, {"0": "same", "1": "look", "3": "same", "4": "other"})
        self.assertEqual(r["here"]["1"][2], hashlib.sha256(b"second").hexdigest())        # another date: only the content can tell
        self.assertEqual(list(r["roots"]), ["Photos"])
        n = Folder.objects.count()
        again = self.post(self.awa, f"folders/{me}/tree", {"dirs": ["Photos/2026/July", "PHOTOS/Empty"]})
        self.assertEqual((Folder.objects.count(), again["made"]), (n, []))
        beside = self.post(self.awa, f"folders/{me}/tree", {"dirs": ["Photos"], "fresh": True})
        self.assertEqual(Folder.objects.get(pk=beside["ids"]["Photos"]).name, "Photos (2)")

    def test_a_changed_file_is_a_new_version(self):
        me, r = self.bring()
        f = File.objects.get(name="b.txt")
        self.pack(self.awa, [(r["ids"]["Photos"], "b.txt", b"SECOND", {"replace": str(f.pk), "mtime": T + 50})])
        f.refresh_from_db()
        self.assertEqual((f.version_no, f.meta["sent"]["t"], File.objects.filter(name__startswith="b").count()), (2, T + 50, 1))
        # changed on the box afterwards, to the same size: the date of the upload says nothing any more
        from apps.files.services import ops
        from apps.files.models import FileVersion
        ops.restore_version(f, FileVersion.objects.get(file=f, no=1), self.awa)
        self.assertEqual(self.plan(self.awa, me, [["Photos", "b.txt", 6, T + 50]])["here"]["0"][1], "look")

    def test_when_only_the_answer_was_lost(self):
        _, r = self.bring()
        d = r["ids"]["Photos"]
        self.pack(self.awa, [(d, "b.txt", b"second", {"again": 1}), (d, "c.txt", b"third", {"again": 1})])
        self.assertEqual(sorted(File.objects.filter(folder=d).values_list("name", flat=True)), ["b.txt", "c.txt", "nil.txt"])
        self.pack(self.awa, [(d, "b.txt", b"second")])
        self.assertTrue(File.objects.filter(folder=d, name="b (2).txt").exists())

    def test_one_bad_file_does_not_stop_the_others(self):
        _, r = self.bring()
        out = self.pack(self.awa, [(r["ids"]["Photos"], "...", b"x"), ("nonsense", "q.txt", b"y"), (r["ids"]["Photos"], "good.txt", b"z")])["files"]
        self.assertEqual(["error" in x for x in out], [True, True, False])
        self.pack(self.awa, [(r["ids"]["Photos"], "cut.txt", b"0123456789")], status=400, cut=3)
        self.assertFalse(File.objects.filter(name="cut.txt").exists())
        for body in (b"", b"\x00\x00\x00\x02[]", b"\xff\xff\xff\xffabc", b"\x00\x00\x00\x05[1,2]"):
            self.assertEqual(self.as_(self.awa).post(API + "uploads/pack", body, content_type="application/octet-stream").status_code, 400)

    def test_names_never_lead_out(self):
        me = self.root(self.awa)
        r = self.post(self.awa, f"folders/{me}/tree", {"dirs": ["../../etc/./x", "a\\b", ".../y"]})
        for i in r["ids"].values():
            d, seen = Folder.objects.get(pk=i), []
            while d.parent_id:
                seen.append(d.name)
                d = d.parent
            self.assertEqual(str(d.pk), me)
            self.assertNotIn("..", seen)
        self.post(self.awa, f"folders/{me}/tree", {"dirs": ["/".join("x" * 1 for _ in range(60))]}, 400)

    def test_rights(self):
        _, r = self.bring()
        d = r["ids"]["Photos"]
        self.post(self.lamin, f"folders/{d}/tree", {"dirs": ["mine"]}, 404)
        self.post(self.lamin, f"folders/{d}/plan", {"files": []}, 404)
        self.assertIn("error", self.pack(self.lamin, [(d, "x.txt", b"x")])["files"][0])
        FolderAccess.objects.create(folder_id=d, user=self.lamin, level="view")
        self.post(self.lamin, f"folders/{d}/tree", {"dirs": ["mine"]}, 403)
        f = File.objects.get(name="b.txt")
        self.assertIn("error", self.pack(self.lamin, [(d, "b.txt", b"evil", {"replace": str(f.pk)})])["files"][0])
        f.refresh_from_db()
        self.assertEqual(f.version_no, 1)
        FolderAccess.objects.filter(folder_id=d).update(level="edit")
        self.assertIn("id", self.pack(self.lamin, [(d, "x.txt", b"x")])["files"][0])

    def test_room(self):
        me = self.root(self.awa)
        Member.objects.filter(user=self.awa).update(quota_gb=1)
        r = self.plan(self.awa, me, [])
        self.assertEqual(r["left"], 1024 ** 3)
        self.post(self.awa, f"folders/{me}/plan", {"files": [["a", "b", 1, 1]] * 4001}, 400)
        self.post(self.awa, f"folders/{me}/plan", {"files": [["a"]]}, 400)

    def test_many_folders_few_questions(self):
        me = self.root(self.awa)
        dirs = [f"Work/{i}/{k}" for i in range(20) for k in range(5)]
        self.post(self.awa, f"folders/{me}/tree", {"dirs": dirs})
        self.assertEqual(Folder.objects.filter(space="personal", owner=self.awa).exclude(pk=me).count(), 121)
        with self.assertNumQueries(self.queries(me, dirs[:5])):
            self.plan(self.awa, me, [[d, "x.txt", 1, T] for d in dirs])

    def queries(self, me, dirs):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        self.plan(self.awa, me, [])
        with CaptureQueriesContext(connection, ) as c:
            self.plan(self.awa, me, [[d, "x.txt", 1, T] for d in dirs])
        return len(c)

    def test_a_visitor_sends_a_folder(self):
        me = self.root(self.awa)
        d = self.post(self.awa, "folders", {"parent": me, "name": "Inbox"})["folder"]
        mine = self.post(self.awa, "folders", {"parent": d["id"], "name": "Plans"})["folder"]
        link = self.post(self.awa, "links", {"folder": d["id"], "days": 3, "upload": True})["link"]
        from django.test import Client
        c = Client()

        def send(path, name, batch="a" * 24, who="Fatou"):
            r = c.post(f"{link['url']}/drop?step=new", json.dumps({"name": name, "size": 2, "from": who, "path": path, "batch": batch}), content_type="application/json")
            if r.status_code != 200:
                return r.status_code
            i = r.json()["id"]
            c.put(f"{link['url']}/drop?id={i}&offset=0", b"hi", content_type="application/octet-stream")
            return c.post(f"{link['url']}/drop?id={i}&step=finish").json()["name"]
        self.assertEqual(send("Plans/old", "a.txt"), "a.txt")
        self.assertEqual(send("Plans", "b.txt"), "b.txt")
        a, b = File.objects.get(name="a.txt"), File.objects.get(name="b.txt")
        self.assertEqual((b.folder.name, a.folder.parent_id, str(b.folder.parent_id)), ("Fatou - Plans", b.folder_id, d["id"]))
        send("Plans", "c.txt", batch="b" * 24, who="")                  # somebody else, without a name: never into the owner's own folder
        self.assertEqual(File.objects.get(name="c.txt").folder.name, "Plans (2)")
        self.assertFalse(File.objects.filter(folder_id=mine["id"]).exists())
        self.assertEqual(send("../../x", "d.txt", batch="c" * 24), "d.txt")
        self.assertEqual(str(File.objects.get(name="d.txt").folder.parent_id), d["id"])
        self.assertEqual(send("a/" * 20, "e.txt"), 400)
        self.assertEqual(send("a", "e.txt", batch="x"), 400)
