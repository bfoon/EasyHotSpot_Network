"""Automatic updates: GitHub checks, urgency, the 4 AM window, following the root updater, and the
updater's own download / safety / change detection."""
import base64
import datetime
import importlib.util
import io
import json
import os
import tarfile
import tempfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.updates import services as U
from apps.updates.models import Release, UpdateRun, UpdateSettings

OLD, NEW = "a" * 40, "b" * 40


def fake_github(message="Faster portal", manifest=None, files=("apps/hotspot/portal.py",
                                                                 "apps/hotspot/migrations/0099_x.py")):
    def gh(path, s=None, timeout=20):
        if "/commits?" in path:
            return [{"sha": NEW, "commit": {"message": message, "author": {"name": "bfoon", "date": "2026-12-07T01:00:00Z"}}}]
        if "/contents/update.json" in path:
            if manifest is None:
                raise U.UpdateError("not found")
            return {"content": base64.b64encode(json.dumps(manifest).encode()).decode()}
        if "/compare/" in path:
            return {"commits": [{"sha": NEW, "commit": {"message": message, "author": {"name": "bfoon", "date": ""}}}],
                    "files": [{"filename": f} for f in files]}
        raise AssertionError(path)
    return gh


class UpdateServiceTests(TransactionTestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.p_upd = mock.patch.object(U, "UPD", self.tmp)
        self.p_upd.start()
        self.p_inst = mock.patch.object(U, "installed", return_value={"sha": OLD})
        self.p_inst.start()
        self.notify = mock.patch("apps.monitoring.services.notify").start()

    def tearDown(self):
        mock.patch.stopall()

    def test_classify(self):
        self.assertEqual(U.classify("Fix [urgent] crash")[0], "immediate")
        self.assertEqual(U.classify("[security] CSRF fix")[0], "security")
        self.assertEqual(U.classify("Kernel tweak [reboot]")[1], "reboot")
        self.assertTrue(U.classify("WIP [skip update]")[2])
        self.assertEqual(U.classify("plain", {"urgency": "security", "restart": "reboot"})[:2], ("security", "reboot"))
        self.assertEqual(U._title("Fix crash [urgent]\n\nlong text"), "Fix crash")

    def test_check_normal_update_is_downloaded_and_scheduled_for_4am(self):
        with mock.patch.object(U, "gh", side_effect=fake_github()), mock.patch.object(U.agent, "call") as call:
            rel = U.check()
        self.assertEqual((rel.sha, rel.urgency, rel.title), (NEW, "normal", "Faster portal"))
        self.assertEqual(rel.migrations, ["apps/hotspot/migrations/0099_x.py"])
        call.assert_called_once()
        self.assertEqual(call.call_args.kwargs["action"], "stage")
        rel.refresh_from_db()
        self.assertEqual(rel.status, "staging")
        w = timezone.localtime(rel.scheduled_for)
        self.assertEqual((w.hour, w.minute), (4, 0))
        self.assertGreater(rel.scheduled_for, timezone.now())
        self.notify.assert_not_called()                         # normal updates go quietly in auto mode

    def test_urgent_update_tells_the_admin(self):
        with mock.patch.object(U, "gh", side_effect=fake_github("Fix login loop [urgent]")), \
                mock.patch.object(U.agent, "call"):
            rel = U.check()
        self.assertEqual(rel.urgency, "immediate")
        self.assertIn("Urgent update ready", self.notify.call_args.args[2])

    def test_up_to_date_and_skip(self):
        with mock.patch.object(U, "installed", return_value={"sha": NEW}), mock.patch.object(U, "gh", side_effect=fake_github()):
            self.assertIsNone(U.check())
        with mock.patch.object(U, "gh", side_effect=fake_github("half done [skip update]")):
            self.assertIsNone(U.check())
        self.assertFalse(Release.objects.exists())

    def test_notify_mode_does_not_download(self):
        s = UpdateSettings.get()
        s.mode = "notify"
        s.save()
        with mock.patch.object(U, "gh", side_effect=fake_github()), mock.patch.object(U.agent, "call") as call:
            U.check()
        call.assert_not_called()
        self.assertIn("Update available", self.notify.call_args.args[2])

    def _status(self, **st):
        st.setdefault("log", os.path.join(self.tmp, "logs", "x.log"))
        os.makedirs(os.path.join(self.tmp, "logs"), exist_ok=True)
        open(st["log"], "a").write("line\n")
        json.dump(st, open(os.path.join(self.tmp, "status.json"), "w"))

    def test_follow_the_updater(self):
        rel = Release.objects.create(sha=NEW, repo="bfoon/EasyHotSpot_Network", title="t", status="staging")
        self._status(action="stage", state="staged", sha=NEW, changes={"migrations": ["x"]})
        U.sync_status()
        rel.refresh_from_db()
        self.assertEqual(rel.status, "staged")
        self._status(action="install", state="running", sha=NEW, from_sha=OLD, trigger="schedule",
                     log=os.path.join(self.tmp, "logs", "i.log"), phases=[{"label": "Installing", "ok": None}])
        self.assertEqual(U.banner()["kind"], "installing")
        self._status(action="install", state="rolled_back", sha=NEW, from_sha=OLD, error="portal does not answer", trigger="schedule",
                     log=os.path.join(self.tmp, "logs", "i.log"))
        U.sync_status()
        rel.refresh_from_db()
        self.assertEqual(rel.status, "rolled_back")
        self.assertIn("rolled back", self.notify.call_args.args[2])
        run = UpdateRun.objects.get(log_path__endswith="i.log")
        self.assertEqual((run.status, run.from_sha, run.trigger), ("rolled_back", OLD, "schedule"))

    def test_window(self):
        rel = Release.objects.create(sha=NEW, repo="r/n", title="t", status="staged")
        s = UpdateSettings.get()
        s.last_check = timezone.now()
        s.save()
        tz = timezone.get_current_timezone()
        at = lambda h, m: datetime.datetime(2026, 12, 8, h, m, tzinfo=tz)
        with mock.patch.object(U, "install") as inst:
            self.assertEqual(U.tick(now=at(3, 55)), "scheduled")
            inst.assert_not_called()
            self.assertEqual(U.tick(now=at(4, 5)), "installing")
            inst.assert_called_once_with(rel, trigger="schedule")
            s.hold_until = at(23, 0)
            s.save()
            self.assertEqual(U.tick(now=at(4, 5)), "on hold")
        self.assertEqual(U.banner()["kind"], "ready")


@override_settings(DRY_RUN=True)
class UpdatePageTests(TransactionTestCase):
    def test_page_and_settings(self):
        admin = get_user_model().objects.create_superuser("owner", "", "Str0ng-pass!")
        self.client.force_login(admin)
        Release.objects.create(sha=NEW, repo="bfoon/EasyHotSpot_Network", title="Faster portal", status="staged",
                               urgency="security", commits=[{"sha": "bbbbbbbb", "msg": "Faster portal", "author": "x"}])
        r = self.client.get("/system/updates/")
        self.assertContains(r, "Faster portal")
        self.assertContains(r, "Security fix")
        self.assertContains(r, "Install &amp; restart now")
        self.assertContains(r, "Update needs a restart")           # the top-bar pill
        self.client.post("/system/updates/", {"action": "settings", "mode": "download", "window": "02:30",
                                              "restart": "reboot", "repo": "bfoon/EasyHotSpot_Network",
                                              "branch": "main", "check_hours": "12", "token": "ghp_x"})
        s = UpdateSettings.get()
        self.assertEqual((s.mode, s.window.hour, s.window.minute, s.restart, s.branch, s.check_hours, s.token),
                         ("download", 2, 30, "reboot", "main", 12, "ghp_x"))
        self.assertNotContains(self.client.get("/system/updates/"), "ghp_x")   # the token is never shown
        rel = Release.objects.get()
        r = self.client.post("/system/updates/", {"action": "install", "release": str(rel.pk)})
        rel.refresh_from_db()
        self.assertEqual(rel.status, "installing")


def load_updater(tmp):
    os.environ.update(EHS_UPDATES=os.path.join(tmp, "upd"), EHS_APP=os.path.join(tmp, "app"),
                      EHS_UPDATE_API="file://" + os.path.join(tmp, "api"))
    spec = importlib.util.spec_from_file_location(
        "ehs_updater", os.path.join(os.path.dirname(os.path.dirname(__file__)), "packaging", "ehs-updater.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def tarball(files, top="bfoon-EasyHotSpot_Network-bbbbbbb"):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, data in files.items():
            ti = tarfile.TarInfo(name if name.startswith("/") or name.startswith("..") else f"{top}/{name}")
            ti.size = len(data)
            t.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


class UpdaterScriptTests(TransactionTestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = load_updater(self.tmp)
        os.makedirs(os.path.join(self.tmp, "app", "apps", "hotspot", "migrations"))
        open(os.path.join(self.tmp, "app", "requirements.txt"), "w").write("Django\n")

    def tearDown(self):
        for k in ("EHS_UPDATES", "EHS_APP", "EHS_UPDATE_API"):
            os.environ.pop(k, None)

    def test_stage_downloads_checks_and_describes(self):
        files = {"manage.py": b"print(1)\n", "easyhotspot/settings.py": b"X = 1\n", "install.sh": b"#!/bin/sh\n",
                 "requirements.txt": b"Django\nrequests\n", "apps/hotspot/migrations/0099_x.py": b"Y = 2\n",
                 "engine/nft.py": b"Z = 3\n"}
        api = os.path.join(self.tmp, "api", "repos", "bfoon", "EasyHotSpot_Network", "tarball")
        os.makedirs(api)
        open(os.path.join(api, NEW), "wb").write(tarball(files))
        dest = self.m.stage("bfoon/EasyHotSpot_Network", NEW)
        self.assertTrue(os.path.exists(os.path.join(dest, "manage.py")))
        st = json.load(open(os.path.join(self.tmp, "upd", "status.json")))
        self.assertEqual(st["state"], "staged")
        ch = st["changes"]
        self.assertEqual(ch["migrations"], ["apps/hotspot/migrations/0099_x.py"])
        self.assertTrue(ch["requirements"] and ch["needs_apply"])
        self.assertEqual([p["name"] for p in st["phases"]], ["download", "extract", "syntax"])

    def test_broken_code_never_stages(self):
        files = {"manage.py": b"print(1)\n", "easyhotspot/settings.py": b"def broken(:\n", "install.sh": b"",
                 "requirements.txt": b""}
        api = os.path.join(self.tmp, "api", "repos", "o", "n", "tarball")
        os.makedirs(api)
        open(os.path.join(api, NEW), "wb").write(tarball(files))
        with self.assertRaises(self.m.Fail):
            self.m.stage("o/n", NEW)
        self.assertEqual(json.load(open(os.path.join(self.tmp, "upd", "status.json")))["state"], "failed")

    def test_unsafe_archives_are_refused(self):
        evil = os.path.join(self.tmp, "evil.tar.gz")
        open(evil, "wb").write(tarball({"x/../../../etc/cron.d/pwn": b"bad"}))
        with self.assertRaises(self.m.Fail):
            self.m.safe_extract(evil, os.path.join(self.tmp, "out"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "etc")))
