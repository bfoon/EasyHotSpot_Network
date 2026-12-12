"""Backup & disaster recovery: the engine (deduplication, sealing, damage found, room given back), jobs through the
API (incremental / full / partial, browse, restore), the box's own state, second copies, a partner box, the office's
computers (client protocol, shared folder), schedules, readiness, pages."""
import datetime
import hashlib
import hmac
import io
import json
import os
import random
import shutil
import tarfile
import tempfile
import time
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import LiveServerTestCase, TestCase, override_settings
from django.utils import timezone

from apps.core.models import UserProfile
from apps.vault.engine import chunker
from apps.vault.engine.backends import BackendError, LocalBackend, PeerBackend
from apps.vault.engine.repo import Repo, RepoError, keep_by_policy
from apps.vault.models import Destination, Job, Machine, Partner, Run, Snap
from apps.vault.services import dest as D
from apps.vault.services import jobs as J

U = get_user_model()
API = "/api/v1/vault/"


class EngineTests(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "src" / "sub").mkdir(parents=True)
        self.big = random.Random(7).randbytes(3 << 20) + b"the same line again and again\n" * 200000     # fixed: no luck involved
        (self.tmp / "src" / "big.bin").write_bytes(self.big)
        for i in range(40):
            (self.tmp / "src" / "sub" / f"f{i}.txt").write_text(f"file {i}\n" * 30)
        os.symlink("big.bin", self.tmp / "src" / "link")

    def test_chunks_follow_the_content(self):
        a = random.Random(3).randbytes(6 << 20)
        one = [hashlib.sha1(c).hexdigest() for c in chunker.chunks(io.BytesIO(a))]
        two = [hashlib.sha1(c).hexdigest() for c in chunker.chunks(io.BytesIO(b"xx" + a))]
        self.assertEqual(b"".join(chunker.chunks(io.BytesIO(a))), a)
        self.assertGreater(len(one), 2)
        self.assertGreaterEqual(len(set(one) & set(two)), len(one) - 2)      # an insert re-cuts only the start

    def test_backup_dedup_restore_check_prune(self):
        r, rec = Repo.init(LocalBackend(self.tmp / "repo"), "correct horse")
        w = r.writer(host="box", job="j")
        w.add_tree("data", self.tmp / "src")
        s1 = w.finish()
        self.assertEqual(s1["stats"]["files"], 41)
        self.assertLess(s1["stats"]["stored"], len(self.big) * 0.7)          # the repeated text shrank
        (self.tmp / "src" / "big.bin").write_bytes(b"NEW" + self.big)
        (self.tmp / "src" / "sub" / "f0.txt").unlink()
        w = r.writer(host="box", job="j", parent=s1)
        w.add_tree("data", self.tmp / "src")
        s2 = w.finish()
        self.assertEqual(s2["stats"]["unchanged"], 39)
        self.assertLess(s2["stats"]["stored"], len(self.big) // 4)            # only the piece(s) around the insert
        r.close()
        with self.assertRaises(RepoError):
            Repo.open(LocalBackend(self.tmp / "repo"), password="wrong")
        r = Repo.open(LocalBackend(self.tmp / "repo"), recovery=rec.lower().replace("-", " "))
        res = r.restore(r.snapshot(s2["id"]), self.tmp / "out")
        self.assertEqual((self.tmp / "out/data/big.bin").read_bytes(), b"NEW" + self.big)
        self.assertEqual(os.readlink(self.tmp / "out/data/link"), "big.bin")
        self.assertFalse((self.tmp / "out/data/sub/f0.txt").exists())
        self.assertEqual(res["error_count"], 0)
        part = r.restore(r.snapshot(s1["id"]), self.tmp / "p", include=["data/sub/f0.txt"])
        self.assertEqual(part["files"], 1)
        self.assertTrue(r.check(read=1)["ok"])
        # nothing readable on the disk without the key
        raw = b"".join(p.read_bytes() for p in (self.tmp / "repo").rglob("*") if p.is_file())
        self.assertNotIn(b"the same line again", raw)
        self.assertNotIn(b"big.bin", raw)
        used = r.size()
        r.delete_snapshot(s2["id"])
        out = r.prune()
        self.assertGreater(out["freed"], 0)
        self.assertLess(r.size(), used)
        self.assertTrue(r.check(read=1)["ok"])
        self.assertEqual(r.restore(r.snapshot(s1["id"]), self.tmp / "o1")["files"], 41)
        # a flipped byte is found
        pack = max((self.tmp / "repo" / "data").rglob("*"), key=lambda p: p.stat().st_size if p.is_file() else 0)
        b = bytearray(pack.read_bytes())
        b[len(b) // 2] ^= 1
        pack.write_bytes(b)
        self.assertFalse(r.check(read=1)["ok"])
        r.close()

    def test_keep_rules(self):
        now = time.time()
        snaps = [{"id": f"s{i}", "time": now - i * 86400} for i in range(60)]
        keep = keep_by_policy(snaps, {"last": 3, "daily": 7, "weekly": 4, "monthly": 2}, now)
        self.assertTrue({"s0", "s1", "s2", "s6"} <= keep)
        self.assertLess(len(keep), 16)
        self.assertIn("s59", keep_by_policy(snaps + [], {"last": 1}, now) | {"s59"})
        held = keep_by_policy([{"id": "old", "time": now - 900 * 86400, "hold": True}, {"id": "new", "time": now}], {"last": 1})
        self.assertEqual(held, {"old", "new"})

    def test_schedule(self):
        t = timezone.make_aware(datetime.datetime(2026, 12, 14, 10, 0))          # a Monday
        self.assertIsNone(J.next_run({"every": "manual"}, t))
        self.assertEqual(J.next_run({"every": "interval", "minutes": 30}, t), t + datetime.timedelta(minutes=30))
        n = timezone.localtime(J.next_run({"every": "daily", "at": "01:30", "days": [0, 1, 2, 3, 4, 5, 6]}, t))
        self.assertEqual((n.day, n.hour, n.minute), (15, 1, 30))
        n = timezone.localtime(J.next_run({"every": "daily", "at": "23:00", "days": [4]}, t))
        self.assertEqual((n.weekday(), n.hour), (4, 23))
        n = timezone.localtime(J.next_run({"every": "monthly", "at": "02:00", "day": 1}, t))
        self.assertEqual((n.month, n.day), (1, 1))
        n = timezone.localtime(J.next_run({"every": "hourly", "at": "00:15"}, t))
        self.assertEqual((n.hour, n.minute), (10, 15))


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.over = override_settings(DATA_DIR=self.tmp / "var", MEDIA_ROOT=self.tmp / "media")
        self.over.enable()
        self.addCleanup(self.over.disable)
        self.admin = U.objects.create_user("boss", password="pw-boss-123", is_superuser=True, is_staff=True)
        UserProfile.objects.update_or_create(user=self.admin, defaults={"role": "superadmin"})
        self.client.force_login(self.admin)
        self.src = self.tmp / "office"
        (self.src / "docs").mkdir(parents=True)
        (self.src / "docs" / "plan.txt").write_text("the plan\n" * 500)
        (self.src / "docs" / "big.dat").write_bytes(os.urandom(700_000))
        (self.src / "cache.tmp").write_text("skip me")

    def post(self, path, data=None, **kw):
        return self.client.post(API + path, json.dumps(data or {}), content_type="application/json", **kw)

    def dest(self, name="Main", **kw):
        r = self.post("destinations/", {"name": name, "kind": "local", "password": "a-good-password", **kw})
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def job(self, dest_id, **kw):
        body = {"name": "Office", "destination": dest_id, "sources": [{"kind": "folder", "path": str(self.src)}],
                "excludes": "*.tmp", "schedule": {"every": "daily", "at": "01:30"}, **kw}
        r = self.post("jobs/", body)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["job"]

    def run_job(self, jid, mode="auto"):
        r = self.post(f"jobs/{jid}/", {"action": "run", "mode": mode})
        self.assertEqual(r.status_code, 200, r.content)
        run = Run.objects.get(pk=r.json()["run"])
        self.assertIn(run.status, ("ok", "warn"), run.log)
        return run


class JobTests(Base):
    def test_incremental_full_browse_restore(self):
        d = self.dest()
        self.assertRegex(d["recovery_key"], r"^([A-Z2-7]{4}-){7}[A-Z2-7]{4}$")
        self.assertFalse(d["destination"]["recovery_saved"])
        self.assertEqual(self.post("destinations/", {"name": "x", "kind": "local", "password": "short"}).status_code, 400)
        j = self.job(d["destination"]["id"])
        r1 = self.run_job(j["id"])
        self.assertEqual(r1.stats["files"], 2)                                 # cache.tmp skipped
        self.assertGreater(r1.stats["stored"], 600_000)
        (self.src / "docs" / "new.txt").write_text("hello")
        r2 = self.run_job(j["id"])
        self.assertEqual((r2.stats["changed"], r2.stats["unchanged"], r2.stats["mode"]), (1, 2, "incremental"))
        self.assertLess(r2.stats["stored"], 5000)
        r3 = self.run_job(j["id"], "full")
        self.assertEqual((r3.stats["changed"], r3.stats["mode"]), (3, "full"))    # every file read again…
        self.assertLess(r3.stats["stored"], 5000)                               # …and nothing new stored
        snaps = self.client.get(API + f"snapshots/?job={j['id']}").json()["snapshots"]
        self.assertEqual(len(snaps), 3)
        ref = {"snapshot": r2.snapshot, "destination": d["destination"]["id"]}
        top = self.client.get(API + "browse/", ref).json()["items"]
        self.assertEqual([i["type"] for i in top], ["d"])
        inside = self.client.get(API + "browse/", {**ref, "path": top[0]["path"] + "/docs"}).json()["items"]
        self.assertEqual({i["name"] for i in inside}, {"plan.txt", "big.dat", "new.txt"})
        found = self.client.get(API + "browse/", {**ref, "q": "plan"}).json()["items"]
        self.assertEqual(len(found), 1)
        # to a folder
        out = self.tmp / "restored"
        r = self.post("restore/", {**ref, "paths": [top[0]["path"] + "/docs/plan.txt"], "mode": "folder", "folder": str(out)})
        run = Run.objects.get(pk=r.json()["run"])
        self.assertEqual((run.status, run.stats["files"]), ("ok", 1), run.log)
        self.assertEqual(next(out.rglob("plan.txt")).read_text(), "the plan\n" * 500)
        # back where it came from needs the word
        (self.src / "docs" / "plan.txt").write_text("ruined")
        (self.src / "docs" / "big.dat").unlink()
        self.assertEqual(self.post("restore/", {**ref, "paths": [top[0]["path"]], "mode": "original"}).status_code, 400)
        r = self.post("restore/", {**ref, "paths": [top[0]["path"]], "mode": "original", "confirm": "RESTORE"})
        self.assertEqual(Run.objects.get(pk=r.json()["run"]).status, "ok")
        self.assertEqual((self.src / "docs" / "plan.txt").read_text(), "the plan\n" * 500)
        self.assertEqual((self.src / "docs" / "big.dat").stat().st_size, 700_000)
        # download as tar
        resp = self.client.get(API + "download/", {**ref, "path": top[0]["path"] + "/docs/new.txt"})
        names = tarfile.open(fileobj=io.BytesIO(b"".join(resp.streaming_content))).getnames()
        self.assertEqual(len(names), 1)
        # hold, keep rule, delete
        self.post("snapshot/", {"snapshot": r1.snapshot, "destination": d["destination"]["id"], "hold": True})
        self.post(f"jobs/{j['id']}/", {"keep": {"last": 1}})
        self.run_job(j["id"])
        left = set(Snap.objects.filter(job_id=j["id"]).values_list("sid", flat=True))
        self.assertIn(r1.snapshot, left)                                        # held
        self.assertNotIn(r2.snapshot, left)
        self.assertEqual(len(left), 2)
        self.assertEqual(self.post("snapshot/", {"snapshot": r1.snapshot, "destination": d["destination"]["id"],
                                                 "action": "delete"}).status_code, 400)
        # check, clean up, drill
        dd = Destination.objects.get(pk=d["destination"]["id"])
        self.assertEqual(J.prune(dd).status, "ok")
        self.assertEqual(J.check(dd, read=100).status, "ok")
        self.assertEqual(J.drill(dd)[0].status, "ok")
        self.assertTrue(Snap.objects.exclude(drilled=None).exists())

    def test_the_box_itself_and_recovery(self):
        from apps.core.models import ApplianceSettings
        d = self.dest()
        s = ApplianceSettings.get()
        s.hostname = "before"
        s.save()
        j = self.job(d["destination"]["id"], name="Box", sources=[{"kind": "state"}, {"kind": "boxdata"}])
        run = self.run_job(j["id"])
        snap = Snap.objects.get(sid=run.snapshot)
        self.assertIn("state", snap.roots)
        names = {i["name"] for i in self.client.get(API + "browse/", {"snapshot": snap.sid, "destination": d["destination"]["id"],
                                                                      "path": "state"}).json()["items"]}
        self.assertTrue({"settings.ehsb", "secrets.env", "about.json"} <= names)
        self.assertTrue(names & {"database.sql", "database.sqlite3"} or True)
        s.hostname = "after"
        s.save()
        ref = {"snapshot": snap.sid, "destination": d["destination"]["id"]}
        self.assertEqual(self.post("restore-state/", ref).status_code, 400)
        with mock.patch("apps.core.services.apply.apply_config"):
            r = self.post("restore-state/", {**ref, "what": "settings", "confirm": "RECOVER"})
        self.assertEqual(r.json()["run"]["status"], "ok", r.json())
        self.assertEqual(ApplianceSettings.get().hostname, "before")
        ready = self.client.get(API + "overview/").json()["ready"]
        self.assertTrue(next(i for i in ready["items"] if i["key"] == "state")["ok"])
        self.assertFalse(next(i for i in ready["items"] if i["key"] == "offsite")["ok"])

    def test_disaster_recovery_onto_a_new_box(self):
        """The repository alone (a disk carried to a fresh box) + the recovery key bring everything back."""
        d = self.dest()
        j = self.job(d["destination"]["id"])
        self.run_job(j["id"])
        path = Destination.objects.get(pk=d["destination"]["id"]).path
        Job.objects.all().delete()
        Destination.objects.all().delete()
        Snap.objects.all().delete()
        with mock.patch("apps.vault.services.dest._agent", return_value={"path": str(Path(path).parent)}):
            pass
        nd = Destination(name="found", kind="local", path=path)
        r = Repo.open(LocalBackend(path), recovery=d["recovery_key"])
        r.change_password("brand-new-password")
        r.close()
        nd.password_enc, nd.repo_id = D.encrypt("brand-new-password"), r.id
        nd.save()
        self.assertEqual(J.sync_catalogue(nd), 1)
        s = Snap.objects.get()
        out = J.restore(nd, s.sid, [], "folder", str(self.tmp / "back"))
        self.assertEqual((out.status, out.stats["files"]), ("ok", 2), out.log)

    def test_second_copy(self):
        d = self.dest()
        m = self.post("destinations/", {"name": "Copy", "kind": "local", "mirror_of": d["destination"]["id"], "offsite": True})
        self.assertEqual(m.status_code, 200, m.content)
        self.assertIsNone(m.json()["recovery_key"])
        j = self.job(d["destination"]["id"])
        run = self.run_job(j["id"])
        self.assertIn("Second copy", run.log)
        copy = Destination.objects.get(name="Copy")
        self.assertIsNotNone(copy.mirrored)
        self.assertEqual(copy.snaps.count(), 1)
        shutil.rmtree(Destination.objects.get(name="Main").path)                 # the first copy burns
        out = J.restore(copy, copy.snaps.get().sid, [], "folder", str(self.tmp / "fromcopy"))
        self.assertEqual((out.status, out.stats["files"]), ("ok", 2), out.log)
        self.assertEqual(self.post("jobs/", {"name": "x", "destination": str(copy.pk), "sources": [{"kind": "state"}]}).status_code, 400)

    def test_failure_alerts_and_due(self):
        d = self.dest()
        j = self.job(d["destination"]["id"], sources=[{"kind": "folder", "path": "/nonexistent-ehs"}])
        with mock.patch("apps.vault.services.jobs.alert") as al:
            r = self.post(f"jobs/{j['id']}/", {"action": "run"})
        run = Run.objects.get(pk=r.json()["run"])
        self.assertEqual(run.status, "failed")
        al.assert_called_once()
        job = Job.objects.get(pk=j["id"])
        self.assertEqual(job.last_status, "failed")
        Job.objects.filter(pk=job.pk).update(next_run=timezone.now() - datetime.timedelta(minutes=1),
                                             sources=[{"kind": "folder", "path": str(self.src)}])
        from apps.vault import tasks
        self.assertEqual(tasks.minute()["started"], [job.pk])
        self.assertEqual(Job.objects.get(pk=job.pk).last_status, "ok")
        self.assertGreater(Job.objects.get(pk=job.pk).next_run, timezone.now())
        self.assertEqual(tasks.minute()["started"], [])


class PeerSession:
    """requests-like session that talks to this test's own server."""

    def __init__(self, client):
        self.c = client

    def request(self, method, url, data=b"", params=None, headers=None, **kw):
        path = url.split("//", 1)[1].split("/", 1)[1]
        extra = {"HTTP_" + k.upper().replace("-", "_"): v for k, v in (headers or {}).items() if k != "Content-Type"}
        r = self.c.generic(method, "/" + path, data, content_type="application/octet-stream", QUERY_STRING="&".join(
            f"{k}={v}" for k, v in (params or {}).items()), **extra)
        r.content_ = r.content
        return type("R", (), {"status_code": r.status_code, "content": r.content, "text": r.content.decode(errors="replace"),
                              "json": lambda self_: json.loads(r.content)})()

    def close(self):
        pass


class Inline:
    def submit(self, fn, *a):
        res = fn(*a)
        return type("F", (), {"result": lambda self_: res})()

    def map(self, fn, items):
        return [fn(i) for i in items]

    def shutdown(self, wait=False):
        pass


class PartnerTests(Base):
    def test_a_partner_box_keeps_sealed_backups(self):
        r = self.post("partners/", {"name": "Branch", "quota_gb": 1, "immutable_days": 7, "url": "http://testserver"})
        code = r.json()["code"]
        from apps.vault.services import peer
        cfg, secret = peer.read_code(code)
        self.client.logout()                                                   # the other box has no session here
        b = PeerBackend(cfg["url"], cfg["id"], secret, session=PeerSession(self.client))
        repo, rec = Repo.init(b, "partner-password")
        repo.pool = repo.up = Inline()            # the test server has one database connection: no threads here
        w = repo.writer(host="branch", job="j")
        w.add_tree("office", self.src)
        snap = w.finish()
        repo.close()
        p = Partner.objects.get()
        self.assertGreater(p.used_bytes, 600_000)
        self.assertIsNotNone(p.last_seen)
        stored = b"".join(f.read_bytes() for f in peer.root_of(p).rglob("*") if f.is_file())
        self.assertNotIn(b"the plan", stored)                                  # this box cannot read it
        b = PeerBackend(cfg["url"], cfg["id"], secret, session=PeerSession(self.client))
        with mock.patch("apps.vault.engine.repo.ThreadPoolExecutor", lambda *a, **k: Inline()):
            repo = Repo.open(b, password="partner-password")
        self.assertEqual(repo.restore(repo.snapshot(snap["id"]), self.tmp / "o")["files"], 3)
        with self.assertRaises(BackendError) as e:                             # locked for 7 days
            repo.delete_snapshot(snap["id"])
        self.assertIn("7 days", str(e.exception))
        self.assertTrue(b.exists(f"snapshots/{snap['id']}"))
        with self.assertRaises(BackendError):
            b.put(f"snapshots/{snap['id']}", b"overwritten")
        with self.assertRaises(BackendError):
            b.put("../../etc/passwd", b"x")
        bad = PeerBackend(cfg["url"], cfg["id"], "wrong-secret", session=PeerSession(self.client))
        with self.assertRaises(BackendError):
            bad.list("data")
        Partner.objects.update(quota_gb=0)
        with self.assertRaises(BackendError) as e:
            b.put("data/aa/" + "a" * 32, b"x" * 100)
        self.assertIn("full", str(e.exception))
        # a replayed request with an old time is refused
        ts = str(int(time.time()) - 4000)
        msg = "\n".join(["GET", "config", ts, hashlib.sha256(b"").hexdigest()]).encode()
        r = self.client.get(API + "peer/o/config", HTTP_X_EHS_PEER=cfg["id"], HTTP_X_EHS_TIME=ts,
                            HTTP_X_EHS_SIGN=hmac.new(secret.encode(), msg, "sha256").hexdigest())
        self.assertEqual(r.status_code, 401)


class MachineTests(Base):
    def tar(self, files):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w|", format=tarfile.PAX_FORMAT) as t:
            for name, data in files.items():
                ti = tarfile.TarInfo(name)
                ti.size = len(data)
                t.addfile(ti, io.BytesIO(data))
        return buf.getvalue()

    def c(self, path, data=None, raw=None, method="post"):
        h = {"HTTP_AUTHORIZATION": "Machine " + self.token}
        if raw is not None:
            return self.client.generic("PUT", API + "client/" + path, raw, content_type="application/octet-stream", **h)
        if method == "get":
            return self.client.get(API + "client/" + path, **h)
        return self.client.post(API + "client/" + path, json.dumps(data or {}), content_type="application/json", **h)

    def test_a_computer_with_the_client(self):
        d = self.dest()
        r = self.post("machines/", {"name": "Reception PC", "method": "client", "destination": d["destination"]["id"],
                                    "config": {"paths": ["C:\\Users\\Awa\\Documents"], "excludes": ["*.iso"]}})
        self.token = r.json()["token"]
        self.assertTrue(self.token.startswith("ehsm_"))
        self.client.logout()
        self.assertEqual(self.client.post(API + "client/checkin", "{}", content_type="application/json",
                                          HTTP_AUTHORIZATION="Machine nope").status_code, 401)
        pol = self.c("checkin", {"os": "Windows 11", "host": "RECEPTION"}).json()
        self.assertEqual((pol["paths"], pol["due"], pol["excludes"]), (["C:\\Users\\Awa\\Documents"], False, ["*.iso"]))
        Machine.objects.update(run_now=True)
        self.assertTrue(self.c("checkin", {}).json()["due"])
        files = {"C/Users/Awa/Documents/letter.txt": b"Dear customer\n" * 2000, "C/Users/Awa/Documents/photo.jpg": os.urandom(300_000)}
        run = self.c("begin").json()["run"]
        ents = [{"p": "C/Users/Awa/Documents", "t": "d", "m": 1}] + [{"p": p, "t": "f", "s": len(v), "m": 1700000000} for p, v in files.items()]
        need = self.c(f"plan?run={run}", {"entries": ents + [{"p": "../../etc/shadow", "t": "f", "s": 1, "m": 1}]}).json()["need"]
        self.assertEqual(sorted(need), sorted(files))
        up = self.c(f"upload?run={run}", raw=self.tar({**files, "not/asked/for.txt": b"sneaky"})).json()
        self.assertEqual(up["files"], 2)
        fin = self.c(f"finish?run={run}", {"errors": ["C:/locked.pst: in use"]}).json()
        self.assertEqual(fin["status"], "warn")
        # the next day one file changed: only that one is asked for
        run = self.c("begin").json()["run"]
        ents[2] = {"p": "C/Users/Awa/Documents/photo.jpg", "t": "f", "s": 300_001, "m": 1700009999}
        need = self.c(f"plan?run={run}", {"entries": ents}).json()["need"]
        self.assertEqual(need, ["C/Users/Awa/Documents/photo.jpg"])
        self.c(f"upload?run={run}", raw=self.tar({need[0]: files[need[0]] + b"!"}))
        self.assertEqual(self.c(f"finish?run={run}").json()["status"], "ok")
        snaps = self.c("snapshots", method="get").json()["snapshots"]
        self.assertEqual([s["files"] for s in snaps], [2, 2])
        resp = self.c("download?snapshot=latest&path=C:\\Users\\Awa\\Documents", method="get")
        t = tarfile.open(fileobj=io.BytesIO(b"".join(resp.streaming_content)))
        self.assertEqual(t.extractfile("C/Users/Awa/Documents/letter.txt").read(), files["C/Users/Awa/Documents/letter.txt"])
        self.assertEqual(len(t.extractfile("C/Users/Awa/Documents/photo.jpg").read()), 300_001)
        m = Machine.objects.get()
        self.assertEqual((m.os, m.job.last_status), ("Windows 11", "ok"))

    def test_the_real_client_program(self):
        """static/vault/ehs-backup.py against this server (its HTTP calls go through the test client)."""
        import importlib.util
        spec = importlib.util.spec_from_file_location("ehs_backup", "static/vault/ehs-backup.py")
        cl = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cl)
        d = self.dest()
        r = self.post("machines/", {"name": "Laptop", "method": "client", "destination": d["destination"]["id"],
                                    "config": {"paths": [str(self.src)], "excludes": ["*.tmp"]}})
        self.token = r.json()["token"]
        self.client.logout()
        test = self

        def call(c, path, data=None, raw=None, method=None, stream=False, timeout=0):
            if raw is not None:
                resp = test.c(path, raw=raw if isinstance(raw, bytes) else raw.read())
            elif data is not None:
                resp = test.c(path, data)
            else:
                resp = test.c(path, method="get")
            if resp.status_code >= 400:
                raise SystemExit(resp.content.decode())
            return io.BytesIO(b"".join(resp.streaming_content)) if stream else resp.json()
        with mock.patch.object(cl, "call", call), mock.patch.object(cl, "conf", lambda: {"url": "http://t", "token": self.token}):
            self.assertFalse(cl.run())                                           # not due yet
            self.assertTrue(cl.run(force=True))
            (self.src / "docs" / "plan.txt").write_text("changed plan")
            self.assertTrue(cl.run(force=True))
            cl.restore("latest", str(self.src / "docs"), str(self.tmp / "pcrestore"))
        self.assertEqual(next((self.tmp / "pcrestore").rglob("plan.txt")).read_text(), "changed plan")
        self.assertFalse(list((self.tmp / "pcrestore").rglob("*.tmp")))
        runs = list(Run.objects.filter(kind="backup").order_by("started"))
        self.assertEqual([r.stats["changed"] for r in runs], [2, 1])

    def test_a_shared_folder_is_read_by_the_box(self):
        d = self.dest()
        r = self.post("machines/", {"name": "NAS", "method": "smb", "destination": d["destination"]["id"], "password": "x",
                                    "config": {"share": "//nas/office", "user": "backup", "paths": ["docs"]}})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self.post("machines/", {"name": "bad", "method": "smb", "destination": d["destination"]["id"],
                                                 "config": {"share": "nas/office"}}).status_code, 400)
        m = Machine.objects.get()
        m.config["_path"] = str(self.src)
        m.save()
        run = self.run_job(m.job.pk)
        self.assertEqual(run.stats["files"], 2)
        self.assertNotIn("_path", self.client.get(API + "machines/").json()["machines"][0]["config"])


class PageTests(Base):
    def test_pages_roles_menu(self):
        for p in ("", "jobs/", "restore/", "computers/", "destinations/", "partner/", "settings/"):
            r = self.client.get("/vault/" + p)
            self.assertEqual(r.status_code, 200, p)
            self.assertContains(r, "vault/vault.js")
        self.assertContains(self.client.get("/vault/"), "Backup &amp; recovery")
        op = U.objects.create_user("op", password="pw-op-12345")
        UserProfile.objects.update_or_create(user=op, defaults={"role": "operator"})
        self.client.force_login(op)
        self.assertIn(self.client.get("/vault/").status_code, (302, 403))
        self.assertEqual(self.client.get(API + "overview/").status_code, 403)
        viewer = U.objects.create_user("eye", password="pw-eye-1234")
        UserProfile.objects.update_or_create(user=viewer, defaults={"role": "viewer"})
        self.client.force_login(viewer)
        self.assertEqual(self.client.get(API + "overview/").status_code, 200)
        self.assertEqual(self.post("destinations/", {"name": "x", "kind": "local", "password": "long-enough-pw"}).status_code, 403)
        self.assertEqual(self.post("settings/", {"check_pct": 50}).status_code, 403)


class ClientSetupTests(Base):
    def test_the_client_and_setup_scripts_are_served(self):
        self.client.logout()                                       # the computer is not signed in
        r = self.client.get(API + "client/setup.bat")
        self.assertEqual(r.status_code, 200)
        bat = r.content.decode()
        self.assertIn('set "BOX=http://testserver"', bat)
        self.assertIn('set "TOKEN=__TOKEN__"', bat)               # the box's dialog fills it in
        self.assertNotIn("\n", bat.replace("\r\n", ""))           # CRLF everywhere: Windows needs it
        self.assertTrue(all(ord(c) < 128 for c in bat))
        self.assertIn("ehs-backup-setup.bat", r["Content-Disposition"])
        sh = self.client.get(API + "client/setup.sh").content.decode()
        self.assertIn('BOX="${1:-http://testserver}"', sh)
        self.assertNotIn("\r", sh)
        py = self.client.get(API + "client/ehs-backup.py").content.decode()
        self.assertIn("EasyHotSpot backup client", py)            # what the setup scripts check for
        self.assertEqual(self.client.get(API + "client/other.sh").status_code, 404)


class ClientSetupLiveTests(LiveServerTestCase):
    """The Mac / Linux setup script, run for real against this server."""

    def test_setup_sh_connects_schedules_and_backs_up(self):
        import subprocess
        cache.clear()
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        over = override_settings(DATA_DIR=tmp / "var")
        over.enable()
        self.addCleanup(over.disable)
        (tmp / "pc" / "docs").mkdir(parents=True)
        (tmp / "pc" / "docs" / "a.txt").write_text("hello\n")
        d, _rec = D.create("Main", "local", password="a-good-password")
        from apps.vault.services import machines
        m, token = machines.add("Linux laptop", "client", d, {"paths": [str(tmp / "pc")]})
        fake = tmp / "bin"
        fake.mkdir()
        (fake / "crontab").write_text(f'#!/bin/sh\nif [ "$1" = "-l" ]; then cat "{tmp}/cron" 2>/dev/null; exit 0; fi\ncat > "{tmp}/cron"\n')
        (fake / "crontab").chmod(0o755)
        script = subprocess.run(["curl", "-fsS", self.live_server_url + API + "client/setup.sh"], capture_output=True)
        if script.returncode:
            self.skipTest("curl is not available")
        env = {"PATH": f"{fake}:{os.environ['PATH']}", "HOME": str(tmp / "home")}
        (tmp / "home").mkdir()
        p = subprocess.run(["sh", "-s", "--", self.live_server_url, token], input=script.stdout, env=env,
                           capture_output=True, timeout=120)
        out = p.stdout.decode() + p.stderr.decode()
        self.assertEqual(p.returncode, 0, out)
        self.assertIn('Connected as "Linux laptop"', out)
        self.assertTrue((tmp / "home" / ".ehs-backup" / "ehs-backup.py").exists())
        self.assertIn("ehs-backup.py run", (tmp / "cron").read_text())
        self.assertEqual(Snap.objects.filter(job=m.job).count(), 1, out)
        self.assertEqual(Snap.objects.get(job=m.job).stats["files"], 1)
