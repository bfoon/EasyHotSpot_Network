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

    def test_names_kept_before_are_forgotten(self):
        import importlib
        from django.apps import apps as live
        mig = importlib.import_module("apps.updates.migrations.0004_forget_authors")
        Release.objects.create(sha=NEW, repo="r", title="t", author="Lamin Developer",
                               commits=[{"sha": "bbbbbbbb", "msg": "Faster portal", "author": "Awa Coder", "date": "d"}])
        mig.forget(live, None)
        r = Release.objects.get(sha=NEW)
        self.assertEqual(r.author, "")
        self.assertEqual(r.commits, [{"sha": "bbbbbbbb", "msg": "Faster portal", "date": "d"}])

    def test_classify(self):
        self.assertEqual(U.classify("Fix [urgent] crash")[0], "immediate")
        self.assertEqual(U.classify("[security] CSRF fix")[0], "security")
        self.assertEqual(U.classify("Kernel tweak [reboot]")[1], "reboot")
        self.assertTrue(U.classify("WIP [skip update]")[2])
        self.assertEqual(U.classify("plain", {"urgency": "security", "restart": "reboot"})[:2], ("security", "reboot"))
        self.assertEqual(U._title("Fix crash [urgent]\n\nlong text"), "Fix crash")

    def test_check_normal_update_is_downloaded_and_scheduled_for_4am(self):
        noon = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)   # not inside the 4:00 slot
        with mock.patch.object(U, "gh", side_effect=fake_github()), mock.patch.object(U.agent, "call") as call, \
                mock.patch("django.utils.timezone.now", return_value=noon):
            rel = U.check()
        self.assertEqual((rel.sha, rel.urgency, rel.title), (NEW, "normal", "Faster portal"))
        self.assertEqual(rel.migrations, ["apps/hotspot/migrations/0099_x.py"])
        self.assertEqual(rel.author, "", "who wrote it is never kept")
        self.assertNotIn("bfoon", json.dumps(rel.commits))
        call.assert_called_once()
        self.assertEqual(call.call_args.kwargs["action"], "stage")
        rel.refresh_from_db()
        self.assertEqual(rel.status, "staging")
        w = timezone.localtime(rel.scheduled_for)
        self.assertEqual((w.hour, w.minute), (4, 0))
        self.assertGreater(rel.scheduled_for, noon)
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

    def test_an_updater_that_was_killed_does_not_block_the_box(self):
        """1 Jan 2027: the terminal of `ehs refresh` closed with the restart; "running" stood there, and no update could begin."""
        import subprocess
        from agent.heal import Guard
        from engine import update_state
        rel = Release.objects.create(sha=NEW, repo="bfoon/EasyHotSpot_Network", title="t", status="staged")
        path, log = os.path.join(self.tmp, "status.json"), os.path.join(self.tmp, "logs", "k.log")
        p = subprocess.Popen(["sleep", "60"])
        self._status(action="refresh", state="running", log=log, pid=p.pid, pid_start=update_state.started(p.pid), phases=[{"label": "Restarting", "ok": None}])
        self.assertEqual(U.updater_status()["state"], "running")
        with self.assertRaisesRegex(U.UpdateError, "busy"):
            U.install(rel)
        with mock.patch("agent.heal.UPD_STATUS", path):
            self.assertTrue(Guard.updating(None))
            p.kill()
            p.wait()
            self.assertFalse(Guard.updating(None), "the box heals its services again")
        st = U.sync_status()
        self.assertEqual((st["state"], st["phases"][0]["ok"]), ("failed", False))
        self.assertIn("start the update again", UpdateRun.objects.get(log_path=log).error)
        with mock.patch.object(U.agent, "call") as call:
            U.install(rel)
        self.assertEqual(call.call_args.kwargs["action"], "install")
        # another process with the same number is not the updater
        self._status(action="refresh", state="running", log=log, pid=os.getpid(), pid_start="1")
        self.assertEqual(U.updater_status()["state"], "failed")
        # an updater from before this was repaired wrote no number: 35 quiet minutes tell
        self._status(action="refresh", state="running", log=log)
        self.assertEqual(U.updater_status()["state"], "running")
        for f in (path, log):
            os.utime(f, (1, 1))
        self.assertEqual(U.updater_status()["state"], "failed")
        # finished, or waiting for the restart of the box: not touched
        self._status(action="install", state="rebooting", log=log, pid=1, pid_start="x")
        self.assertEqual(U.updater_status()["state"], "rebooting")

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

    def test_follow_streams_the_new_run_only(self):
        self._status(action="install", state="done", started="old", log=os.path.join(self.tmp, "logs", "old.log"))
        new_log = os.path.join(self.tmp, "logs", "new.log")
        ticks = {"n": 0}

        def sleep(_):                               # the updater starts, writes, finishes — one step per tick
            ticks["n"] += 1
            if ticks["n"] == 1:
                self._status(action="install", state="running", started="new", log=new_log)
            elif ticks["n"] == 3:
                open(new_log, "a").write("== Self-test\n")
                json.dump({"action": "install", "state": "done", "started": "new", "log": new_log},
                          open(os.path.join(self.tmp, "status.json"), "w"))
        lines = []
        with mock.patch("time.sleep", side_effect=sleep):
            st = U.follow("old", out=lines.append)
        self.assertEqual(st["state"], "done")
        self.assertEqual(lines, ["line", "== Self-test"])          # nothing from the old run's log

    def test_update_now_from_the_terminal_installs_and_follows(self):
        import io
        from contextlib import redirect_stdout

        from django.core.management import call_command
        before = "2026-12-08T04:00:00+00:00"
        self._status(action="stage", state="staged", started=before)
        with mock.patch.object(U, "gh", side_effect=fake_github("Fix MikroTik logins")), \
                mock.patch.object(U.agent, "call") as call, \
                mock.patch.object(U, "follow", return_value={"action": "install", "state": "done"}) as follow, \
                redirect_stdout(io.StringIO()) as out:
            call_command("ehs", "update", "now", "--yes")
        self.assertIn("New version", out.getvalue())
        self.assertIn("Fix MikroTik logins", out.getvalue())
        self.assertIn("install finished: done", out.getvalue())
        self.assertEqual(call.call_args_list[-1].kwargs["action"], "install")
        self.assertEqual(follow.call_args.args[0], before)
        with mock.patch.object(U.agent, "call") as call, mock.patch.object(U, "follow", return_value={"state": "done"}), \
                redirect_stdout(io.StringIO()):
            call_command("ehs", "update", "refresh")
        self.assertEqual(call.call_args.kwargs["action"], "refresh")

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
                               urgency="security", author="Lamin Developer",       # as a box that checked before kept it
                               commits=[{"sha": "bbbbbbbb", "msg": "Faster portal", "author": "Awa Coder"}])
        r = self.client.get("/system/updates/")
        self.assertContains(r, "Faster portal")
        for name in ("Lamin Developer", "Awa Coder", "bfoon"):
            self.assertNotContains(r, name)                     # no developer's name on the page
        self.assertContains(r, "Security fix")
        self.assertContains(r, "Install &amp; restart now")
        self.assertContains(r, "Update needs a restart")           # the top-bar pill
        # where updates come from is not on the page, and it is not a setting: a posted repo/branch/token is ignored
        for hidden in ("EasyHotSpot_Network", "github.com", "Straight from", 'name="repo"', 'name="token"', "Developer source"):
            self.assertNotContains(r, hidden)
        self.assertContains(r, "Updates come only from the official EasyHotSpot")
        self.client.post("/system/updates/", {"action": "settings", "mode": "download", "window": "02:30",
                                              "restart": "reboot", "repo": "evil/fork",
                                              "branch": "main", "check_hours": "12", "token": "ghp_x"})
        s = UpdateSettings.get()
        self.assertEqual((s.mode, s.window.hour, s.window.minute, s.restart, s.check_hours),
                         ("download", 2, 30, "reboot", 12))
        self.assertEqual((s.repo, s.branch, s.token), ("bfoon/EasyHotSpot_Network", "master", ""))
        self.assertEqual(U.source()["repo"], "bfoon/EasyHotSpot_Network")
        self.assertNotContains(self.client.get("/system/updates/"), "ghp_x")   # the token is never shown
        rel = Release.objects.get()
        r = self.client.post("/system/updates/", {"action": "install", "release": str(rel.pk)})
        rel.refresh_from_db()
        self.assertEqual(rel.status, "installing")

    def test_developer_source_shows_only_on_that_box(self):
        admin = get_user_model().objects.create_superuser("dev", "", "Str0ng-pass!")
        self.client.force_login(admin)
        with mock.patch.dict(os.environ, {"EHS_UPDATE_REPO": "bfoon/ehs-dev", "EHS_UPDATE_BRANCH": "next"}):
            r = self.client.get("/system/updates/")
            self.assertContains(r, "Developer source")
            self.assertContains(r, "bfoon/ehs-dev")
            self.assertEqual((U.source()["repo"], U.source()["branch"], U.source()["developer"]),
                             ("bfoon/ehs-dev", "next", True))
        self.assertNotContains(self.client.get("/system/updates/"), "Developer source")


class UpdateSourceTests(TransactionTestCase):
    """engine/update_source.py: one source, set in the code; only root's ehs.env changes it (a developer's box)."""

    def test_source_and_overrides(self):
        from engine import update_source as S
        self.assertEqual(S.source({}), {"repo": "bfoon/EasyHotSpot_Network", "branch": "master", "token": "",
                                        "developer": False})
        self.assertTrue(S.source({"EHS_UPDATE_REPO": "bfoon/ehs-dev"})["developer"])
        # garbage in the override falls back to the official source
        for bad in ("../x", "no-slash", "a/b; rm -rf /", "a/b/c"):
            self.assertEqual(S.source({"EHS_UPDATE_REPO": bad})["repo"], S.REPO, bad)
        self.assertEqual(S.source({"EHS_UPDATE_BRANCH": "../../etc"})["branch"], "master")
        self.assertTrue(S.same_repo("bfoon/easyhotspot_network", "bfoon/EasyHotSpot_Network"))

    def test_redact(self):
        from engine import update_source as S
        log = "== Downloading bfoon/EasyHotSpot_Network@bbbb\nunpack bfoon-EasyHotSpot_Network-bbbbbbb/x.py"
        out = S.redact(log, S.source({}))
        self.assertNotIn("EasyHotSpot_Network", out)
        self.assertIn("the official update source", out)
        self.assertEqual(S.redact(log, S.source({"EHS_UPDATE_REPO": "bfoon/ehs-dev"})), log)   # a developer sees all

    def test_log_and_phases_on_the_pages_hide_the_source(self):
        tmp = tempfile.mkdtemp()
        with mock.patch.object(U, "UPD", tmp):
            path = os.path.join(tmp, "x.log")
            open(path, "w").write("== Downloading bfoon/EasyHotSpot_Network@bbbbbbbbbb\n")
            self.assertNotIn("EasyHotSpot_Network", U.log_tail(path))
        st = {"phases": [{"label": "Downloading bfoon/EasyHotSpot_Network@bbbb", "ok": True}]}
        self.assertEqual(U.phases(st)[0]["label"], "Downloading the official update source@bbbb")

    def test_agent_refuses_another_repository(self):
        from agent.core import Agent, RecordingRunner
        a = Agent(runner=RecordingRunner())
        self.assertEqual(a.cmd_update("stage", sha=NEW, repo="bfoon/EasyHotSpot_Network")["action"], "stage")
        self.assertEqual(a.cmd_update("stage", sha=NEW, repo="BFOON/easyhotspot_network")["action"], "stage")
        for repo in ("evil/EasyHotSpot_Network", "bfoon/other"):
            with self.assertRaises(ValueError):
                a.cmd_update("stage", sha=NEW, repo=repo)
            with self.assertRaises(ValueError):
                a.cmd_update("install", sha=NEW, repo=repo)
        with mock.patch.dict(os.environ, {"EHS_UPDATE_REPO": "bfoon/ehs-dev"}):    # root's ehs.env on a dev box
            self.assertEqual(a.cmd_update("stage", sha=NEW, repo="bfoon/ehs-dev")["action"], "stage")
            with self.assertRaises(ValueError):
                a.cmd_update("stage", sha=NEW, repo="bfoon/EasyHotSpot_Network")

    def test_every_action_through_the_real_agent_path(self):
        """2026-12-14: on a real box every Install failed with "internal error: string indices must be integers,
        not 'str'" — the dry-run path returned before the line that broke. This one goes all the way."""
        from agent.core import Agent, ShellRunner

        class Systemd(ShellRunner):             # a real runner as far as the agent can tell; it only records
            def __init__(self):
                self.commands = []

            def run(self, cmd, input_text=None, timeout=60, check=False):
                self.commands.append(cmd)
                return 0, "", ""
        box = Systemd()
        a = Agent(runner=box, state_file="/dev/null")
        with mock.patch("agent.core.shutil.copy2") as copy, mock.patch("agent.core.os.makedirs"), \
                mock.patch("agent.core.os.chmod"), mock.patch("agent.core.os.path.exists", return_value=False):
            for args in ({"action": "stage", "sha": NEW, "repo": "bfoon/EasyHotSpot_Network"},
                         {"action": "install", "sha": NEW, "repo": "bfoon/EasyHotSpot_Network", "trigger": "schedule"},
                         {"action": "install", "sha": NEW, "repo": "bfoon/EasyHotSpot_Network", "reboot": True},
                         {"action": "rollback", "to": OLD}, {"action": "refresh"}, {"action": "verify"}):
                r = a.handle({"cmd": "update", "args": args})
                self.assertTrue(r["ok"], f"{args['action']}: {r.get('error')}")
        copy.assert_called_with("/opt/easyhotspot/packaging/ehs-updater.py", "/run/ehs-updater.py")
        starts = [c for c in box.commands if c.startswith("systemd-run")]
        self.assertIn(f"stage --repo bfoon/EasyHotSpot_Network --sha {NEW}", starts[0])
        self.assertIn(f"install --sha {NEW} --trigger schedule --repo bfoon/EasyHotSpot_Network", starts[1])
        self.assertTrue(starts[2].endswith("--reboot"))
        self.assertIn(f"rollback --to {OLD}", starts[3])

    def test_an_unexpected_agent_error_says_which_command_and_where(self):
        from agent.core import Agent, RecordingRunner
        a = Agent(runner=RecordingRunner(), state_file="/dev/null")
        with mock.patch.object(Agent, "cmd_ping", lambda self: "text"["key"], create=True):
            r = a.handle({"cmd": "ping", "args": {}})
        self.assertFalse(r["ok"])
        self.assertIn("internal error in ping: TypeError:", r["error"])
        self.assertIn("test_updates.py:", r["error"])

    def test_web_app_asks_for_the_official_source(self):
        rel = Release.objects.create(sha=NEW, repo="someone/else", title="t", status="available")
        with mock.patch.object(U.agent, "call") as call:
            U.stage(rel)
        self.assertEqual(call.call_args.kwargs["repo"], "bfoon/EasyHotSpot_Network")
        self.assertNotIn("token", call.call_args.kwargs)

    def test_root_updater_refuses_another_repository(self):
        m = load_updater(tempfile.mkdtemp())
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with mock.patch.object(m, "APP", root), mock.patch.object(m, "ETC", tempfile.mkdtemp()), \
                mock.patch.object(m.os, "geteuid", return_value=0), mock.patch.object(m, "lock") as lock, \
                mock.patch.object(m, "stage") as stage, mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(m.main(["stage", "--repo", "evil/fork", "--sha", NEW]), 2)
            stage.assert_not_called()
            lock.assert_not_called()
            lock.return_value = os.open(os.devnull, os.O_RDONLY)
            self.assertEqual(m.main(["stage", "--repo", "bfoon/EasyHotSpot_Network", "--sha", NEW]), 0)
            stage.assert_called_once_with("bfoon/EasyHotSpot_Network", NEW)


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


class FinishingStepsTests(TransactionTestCase):
    """Hand updates (git pull / git am → `ehs refresh`) and in-app updates finish the same way, RADIUS included."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = load_updater(self.tmp)
        self.app = os.path.join(self.tmp, "app")
        os.makedirs(os.path.join(self.app, "packaging", "systemd"))
        open(os.path.join(self.app, "requirements.txt"), "w").write("Django\n")
        self.cmds = []
        self.wanted = "ehs-radius\n"
        self.radius_up = True

        def sh(cmd, run=None, check=True, **kw):
            c = cmd if isinstance(cmd, str) else " ".join(cmd)
            self.cmds.append(c)
            return 0, ""

        def django(args, run, check=True, **kw):
            self.cmds.append("manage.py " + " ".join(args))
            if args == ["ehs_wanted_services"]:
                return 0, self.wanted
            if args[:2] == ["ehs_radius_check", "--service"]:
                return (0 if self.radius_up else 1), ""
            return 0, ""
        for name, fn in (("sh", sh), ("django", django), ("http_ok", lambda *a, **k: (True, b'"ok": true')),
                         ("agent_ping", lambda: True), ("was_applied", lambda: False), ("nginx_conf", lambda run: None),
                         ("apt_packages", lambda run: None)):
            setattr(self.m, name, fn)
        self.m.time.sleep = lambda s: None

    def tearDown(self):
        for k in ("EHS_UPDATES", "EHS_APP", "EHS_UPDATE_API"):
            os.environ.pop(k, None)

    def no_system_files(self):
        """Keep the refresh away from /usr/local/bin and /etc/systemd on the machine running the tests."""
        import builtins
        import contextlib
        real = builtins.open

        def fake_open(p, *a, **k):
            if str(p).startswith(("/usr/local/bin", "/etc/systemd", "/usr/lib/cups", "/var/spool")):
                return io.StringIO()
            return real(p, *a, **k)
        real_makedirs = os.makedirs

        def fake_makedirs(p, *a, **k):
            if not str(p).startswith(("/var/spool", "/etc", "/usr")):
                real_makedirs(p, *a, **k)
        stack = contextlib.ExitStack()
        for target, kw in (("builtins.open", {"side_effect": fake_open}), ("shutil.copy2", {}), ("shutil.copyfile", {}),
                           ("os.chmod", {}), ("os.makedirs", {"side_effect": fake_makedirs})):
            stack.enter_context(mock.patch(target, **kw))
        return stack

    def test_refresh_enables_restarts_and_checks_radius(self):
        with self.no_system_files():
            self.assertEqual(self.m.refresh(), 0)
        joined = "\n".join(self.cmds)
        self.assertIn("pip install -q -r", joined)                                     # first time: packages
        self.assertIn("systemctl enable ehs-radius", joined)
        self.assertIn("manage.py migrate --noinput", joined)
        restart = next(c for c in self.cmds if c.startswith("systemctl restart ehs-web"))
        self.assertIn("ehs-radius", restart)
        self.assertIn("manage.py ehs_radius_check --service", joined)
        self.assertLess(joined.index("systemctl enable ehs-radius"), joined.index("manage.py migrate"))
        self.cmds.clear()
        with self.no_system_files():
            self.m.refresh()
        self.assertNotIn("pip install", "\n".join(self.cmds))                          # unchanged: skipped

    def test_refresh_by_hand_is_a_job_of_its_own(self):
        """It restarts the service its own terminal may live in."""
        self.assertEqual(self.m.Run("refresh", "x").st["pid"], os.getpid())
        calls = []

        def sh(cmd, *a, **k):
            calls.append(cmd)
            if cmd[0] == "systemd-run":
                run = self.m.Run("refresh", "y")
                run.log("hello")
                run.done("done")
            return 0, ""
        with mock.patch.object(self.m, "sh", sh), mock.patch("os.path.isdir", return_value=True), mock.patch("shutil.which", return_value="x"), mock.patch("shutil.copy2"), mock.patch("os.chmod"), mock.patch("builtins.print") as say:
            self.assertEqual(self.m.refresh_apart(), 0)
        self.assertEqual((calls[0][0], calls[0][-1]), ("systemd-run", "refresh"))
        self.assertTrue(any("hello" in str(c) for c in say.call_args_list), "the person still sees it")
        with mock.patch.object(self.m, "sh", return_value=(1, "no bus")), mock.patch("os.path.isdir", return_value=True), mock.patch("shutil.which", return_value="x"), mock.patch("shutil.copy2"), mock.patch("os.chmod"), mock.patch("builtins.print"):
            self.assertIsNone(self.m.refresh_apart(), "then it runs right here, as before")

    def test_an_update_that_breaks_radius_does_not_pass_its_self_test(self):
        self.radius_up = False
        run = self.m.Run("verify", "x")
        with self.assertRaisesRegex(self.m.Fail, "RADIUS service for MikroTik hotspots does not answer"):
            with mock.patch.object(self.m, "wait", side_effect=lambda fn, secs, why: fn() or (_ for _ in ()).throw(self.m.Fail(why))):
                self.m.selftest(run, ["ehs-web", "ehs-radius"])
        self.radius_up = True
        self.wanted = ""                                                               # MikroTik module off: no check
        self.cmds.clear()
        self.m.selftest(run, ["ehs-web"])
        self.assertFalse(any("ehs_radius_check --service" in c for c in self.cmds))

    def test_installing_an_update_no_longer_checks_customers_are_served(self):
        run = self.m.Run("verify", "x")
        self.cmds.clear()
        self.m.selftest(run, ["ehs-web"])
        joined = "\n".join(self.cmds)
        self.assertNotIn("nft list table", joined)
        self.assertNotIn("is-active --quiet dnsmasq", joined)
        self.assertNotIn("verify", [p["name"] for p in run.st["phases"]])

    def test_git_hooks_finish_a_pull_and_the_last_patch_of_git_am(self):
        import subprocess
        subprocess.run(["git", "init", "-q", self.app], check=True)
        run = self.m.Run("refresh", "x")
        self.m.git_hooks(run)
        hooks = os.path.join(self.app, ".git", "hooks")
        for h in ("post-merge", "post-applypatch"):
            self.assertTrue(os.access(os.path.join(hooks, h), os.X_OK))
        fake = os.path.join(self.tmp, "bin")
        os.makedirs(fake)
        env = dict(os.environ, PATH=f"{fake}:{os.environ['PATH']}")
        hook = open(os.path.join(hooks, "post-applypatch")).read().replace("/usr/local/bin/ehs", f"{fake}/ehs")
        open(os.path.join(fake, "ehs"), "w").write("#!/bin/sh\necho REFRESHED $1\n")
        os.chmod(os.path.join(fake, "ehs"), 0o755)
        open(os.path.join(fake, "hook"), "w").write(hook)
        os.chmod(os.path.join(fake, "hook"), 0o755)
        ra = os.path.join(self.app, ".git", "rebase-apply")
        os.makedirs(ra)
        open(os.path.join(ra, "last"), "w").write("3\n")

        def hook_says(nxt):
            open(os.path.join(ra, "next"), "w").write(f"{nxt}\n")
            return subprocess.run([os.path.join(fake, "hook")], cwd=self.app, env=env, capture_output=True,
                                  text=True).stdout
        self.assertNotIn("REFRESHED", hook_says(1))                                    # patch 1 of 3: not yet
        refreshed_or_asked = hook_says(3)
        self.assertTrue("REFRESHED refresh" in refreshed_or_asked or "ehs refresh" in refreshed_or_asked)
        self.m.git_hooks(run)                                                          # idempotent
        self.assertIn("finish a `git pull`", open(os.path.join(hooks, "post-merge")).read())


class WantedServicesTests(TransactionTestCase):
    def test_wanted_services_and_radius_service_check(self):
        from django.core.management import call_command
        from apps.core.models import Module
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": False})
        out = io.StringIO()
        call_command("ehs_wanted_services", stdout=out)
        self.assertEqual(out.getvalue(), "ehs-worker-fast\n")              # the hotspot's own jobs: always
        Module.objects.filter(key="mikrotik").update(enabled=True)
        out = io.StringIO()
        call_command("ehs_wanted_services", stdout=out)
        self.assertEqual(out.getvalue().split(), ["ehs-worker-fast", "ehs-radius"])
        with mock.patch("apps.mikrotik.services.radius.selftest", return_value={"ok": False, "error": "no answer"}):
            with self.assertRaises(SystemExit) as e:
                call_command("ehs_radius_check", "--service", stdout=io.StringIO(), stderr=io.StringIO())
        self.assertEqual(e.exception.code, 1)


class ConsoleMenuTests(TransactionTestCase):
    def test_update_entry_and_agent_accepts_refresh(self):
        from apps.core import console
        self.assertIn(("18", "Update EasyHotSpot"), [(k, label) for k, label, _ in console.OPTIONS])
        self.assertEqual([o[2]["sub"] for o in console.UPDATE_MENU][:3], ["now", "status", "refresh"])
        from agent.core import Agent, RecordingRunner
        a = Agent(runner=RecordingRunner())
        self.assertEqual(a.cmd_update("refresh")["action"], "refresh")
        with self.assertRaises(ValueError):
            a.cmd_update("rm -rf")


class SlowLineGitHub:
    """A local stand-in for GitHub on a bad line: the file list, raw files, blobs and an archive that always breaks
    off — with files that drop mid-way or arrive damaged the first times they are asked for."""

    def __init__(self, files, sha=NEW, flaky=None, broken=()):
        import http.server
        import threading
        self.files, self.sha, self.hits = files, sha, {}
        self.flaky = dict(flaky or {})            # path → number of times it breaks off before it works
        self.broken = set(broken)                 # paths that never arrive
        gh = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"         # keep-alive, like GitHub

            def log_message(self, *a):
                pass

            def send(self, code, body, ctype="application/octet-stream", cut=None):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body[:cut] if cut is not None else body)
                if cut is not None:
                    self.wfile.flush()
                    self.close_connection = True
                    self.connection.shutdown(2)

            def do_GET(self):
                p = self.path
                gh.hits[p] = gh.hits.get(p, 0) + 1
                if p == f"/repos/o/n/git/trees/{gh.sha}?recursive=1":
                    tree = [{"path": k, "mode": "100755" if v.startswith(b"#!") else "100644", "type": "blob",
                             "sha": blob(v), "size": len(v)} for k, v in gh.files.items()]
                    tree.append({"path": "apps", "mode": "040000", "type": "tree", "sha": "c" * 40})
                    body = json.dumps({"sha": gh.sha, "tree": tree, "truncated": False}).encode()
                    if "gzip" in (self.headers.get("Accept-Encoding") or ""):
                        import gzip
                        self.send_response(200)
                        z = gzip.compress(body)
                        self.send_header("Content-Encoding", "gzip")
                        self.send_header("Content-Length", str(len(z)))
                        self.end_headers()
                        self.wfile.write(z)
                        return
                    return self.send(200, body, "application/json")
                if p.startswith(f"/raw/o/n/{gh.sha}/"):
                    import urllib.parse
                    path = urllib.parse.unquote(p[len(f"/raw/o/n/{gh.sha}/"):])
                    if path not in gh.files:
                        return self.send(404, b"404: Not Found")
                    data = gh.files[path]
                    if path in gh.broken:
                        return self.send(200, data, cut=len(data) // 2)
                    if gh.flaky.get(path):
                        gh.flaky[path] -= 1
                        if gh.flaky[path] % 2:
                            return self.send(200, data, cut=max(1, len(data) // 3))     # the line drops
                        return self.send(200, data[:-1] + b"!")                       # arrives damaged
                    return self.send(200, data)
                if p.startswith("/repos/o/n/git/blobs/"):
                    want = p.rsplit("/", 1)[1]
                    for path, data in gh.files.items():
                        if blob(data) == want and path not in gh.broken:
                            return self.send(200, data)
                    return self.send(404, b"{}", "application/json")
                if p.startswith("/repos/o/n/tarball/"):
                    return self.send(200, b"\x1f\x8b" + b"x" * 5000, cut=1000)
                self.send(404, b"{}", "application/json")

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def raw_hits(self):
        return {p.rsplit("/", 1)[1]: n for p, n in self.hits.items() if p.startswith("/raw/")}

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()


def blob(data):
    import hashlib
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class UpdaterOnlyWhatChangedTests(TransactionTestCase):
    """The box in the field: a 4 MB archive that breaks off at 3.3 MB every time on a ~10 KB/s line. The updater
    fetches the commit's file list, keeps the files it already has, and downloads only the changed ones —
    each checked against its git hash, retried alone, and kept across tries."""

    NEW_FILES = {"manage.py": b"print(1)\n", "easyhotspot/settings.py": b"X = 2\n", "install.sh": b"#!/bin/sh\necho hi\n",
                 "requirements.txt": b"Django\n", "apps/hotspot/views.py": b"A = 1\n" * 200,
                 "apps/hotspot/migrations/0099_x.py": b"Y = 2\n", "static/img/logo.svg": b"<svg/>\n",
                 "docs/manual/new tip.md": b"# Tip\n", ".gitattributes": b"*.bat   text eol=crlf\n",
                 "simulator/lab.bat": b"@echo off\necho lab\n"}

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = load_updater(self.tmp)
        self.m.time.sleep = lambda s: None
        app = os.path.join(self.tmp, "app")
        installed = {"manage.py": b"print(1)\n", "easyhotspot/settings.py": b"X = 1\n",   # settings changed
                     "install.sh": b"#!/bin/sh\necho hi\n", "requirements.txt": b"Django\n",
                     "apps/hotspot/views.py": b"A = 1\n" * 200, "static/img/logo.svg": b"<svg/>\n",
                     "apps/old_gone.py": b"Z = 0\n",                                         # removed upstream
                     ".gitattributes": b"*.bat   text eol=crlf\n",
                     "simulator/lab.bat": b"@echo off\r\necho lab\r\n"}     # checked out with CRLF, stored with LF
        for k, v in installed.items():
            os.makedirs(os.path.dirname(os.path.join(app, k)), exist_ok=True)
            open(os.path.join(app, k), "wb").write(v)

    def tearDown(self):
        for k in ("EHS_UPDATES", "EHS_APP", "EHS_UPDATE_API", "EHS_UPDATE_RAW"):
            os.environ.pop(k, None)
        getattr(self, "gh", None) and self.gh.stop()

    def serve(self, **kw):
        self.gh = SlowLineGitHub(self.NEW_FILES, **kw)
        os.environ.update(EHS_UPDATE_API=self.gh.url, EHS_UPDATE_RAW=self.gh.url + "/raw")
        return self.gh

    def test_only_the_changed_files_travel(self):
        gh = self.serve(flaky={"apps/hotspot/migrations/0099_x.py": 3})     # drops, damaged, drops — then arrives
        dest = self.m.stage("o/n", NEW)
        for k, v in self.NEW_FILES.items():
            want = v.replace(b"\n", b"\r\n") if k.endswith(".bat") else v     # like GitHub's archive (.gitattributes)
            self.assertEqual(open(os.path.join(dest, k), "rb").read(), want, k)
        self.assertFalse(os.path.exists(os.path.join(dest, "apps", "old_gone.py")))
        self.assertTrue(os.access(os.path.join(dest, "install.sh"), os.X_OK))
        self.assertEqual(gh.raw_hits(), {"settings.py": 1, "0099_x.py": 4, "new%20tip.md": 1})
        self.assertFalse([p for p in gh.hits if "tarball" in p], "the archive is never needed")
        st = json.load(open(os.path.join(self.tmp, "upd", "status.json")))
        self.assertEqual(st["state"], "staged")
        self.assertEqual([p["name"] for p in st["phases"]], ["download", "extract", "syntax"])
        self.assertEqual(st["changes"]["migrations"], ["apps/hotspot/migrations/0099_x.py"])
        log = open(st["log"]).read()
        self.assertIn("3 of 10 files are new or changed", log)          # the CRLF .bat is the same file
        self.assertIn("every file checked against its git hash", log)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "upd", "staging", f"{NEW}.parts")))

    def test_a_line_that_keeps_breaking_continues_where_it_stopped(self):
        gh = self.serve(broken={"docs/manual/new tip.md"})
        with self.assertRaises(self.m.Fail) as cm:
            self.m.stage("o/n", NEW)
        self.assertIn("the next try continues from here", str(cm.exception))
        parts = os.path.join(self.tmp, "upd", "staging", f"{NEW}.parts")
        self.assertEqual(sorted(os.listdir(parts)), sorted([blob(b"X = 2\n"), blob(b"Y = 2\n")]))
        gh.broken.clear()                                   # the line is better now
        before = gh.raw_hits()
        self.m.stage("o/n", NEW)
        after = gh.raw_hits()
        self.assertEqual(after["settings.py"], before["settings.py"], "what arrived before is not fetched again")
        self.assertEqual(after["new%20tip.md"], before["new%20tip.md"] + 1)

    def test_no_file_list_falls_back_to_the_archive(self):
        files = {"manage.py": b"print(1)\n", "easyhotspot/settings.py": b"X = 1\n", "install.sh": b"#!/bin/sh\n",
                 "requirements.txt": b"Django\n"}
        api = os.path.join(self.tmp, "api", "repos", "o", "n", "tarball")
        os.makedirs(api)
        open(os.path.join(api, NEW), "wb").write(tarball(files))
        dest = self.m.stage("o/n", NEW)                     # file:// source: no list, the archive is used
        self.assertTrue(os.path.exists(os.path.join(dest, "manage.py")))

    def test_hashes_and_unsafe_lists(self):
        self.assertEqual(self.m.blob_sha(b"hello\n"), "ce013625030ba8dba906f756967f9e9ca394464a")   # = git hash-object
        gh = self.serve()
        gh.files = {"../etc/cron.d/x": b"bad"}
        with self.assertRaises(self.m.Fail):
            self.m.stage("o/n", NEW)


class WantedServicesNeverFailAnUpdate(TransactionTestCase):
    """2026-12-10: `ehs_wanted_services` hung on a busy box, the 120 s timeout raised, and the whole update
    rolled back. It is only a hint, so a timeout must give an empty list and let the update go on."""

    def test_a_timeout_is_not_fatal(self):
        import importlib.util, subprocess
        from pathlib import Path
        spec = importlib.util.spec_from_file_location(
            "ehs_updater_wanted", Path(__file__).resolve().parent.parent / "packaging" / "ehs-updater.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        logged = []
        run = type("R", (), {"log": lambda self, s: logged.append(s)})()

        def hang(*a, **k):
            raise subprocess.TimeoutExpired("manage.py ehs_wanted_services", 45)
        m.django = hang
        self.assertEqual(m.wanted_services(run), [])
        self.assertTrue(any("keeping the ones already enabled" in s for s in logged))


class SystemPackagesTests(TransactionTestCase):
    """2026-12-14, found in the field: the call server (asterisk) never installed. EHS Talk had already written its own
    /etc/asterisk files; dpkg stopped to ask about them, nobody answered, and the log only said "dpkg returned an error
    code (1) (offline?)". The half-installed package then made every later try fail the same way."""
    CONFFILE = ("Configuration file '/etc/asterisk/cdr.conf'\n ==> File on system created by you or by a script.\n"
                "*** cdr.conf (Y/I/N/O/D/Z) [default=N] ? dpkg: error processing package asterisk-config (--configure):\n"
                " end of file on stdin at conffile prompt\nErrors were encountered while processing:\n asterisk-config\n")

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = load_updater(self.tmp)
        os.makedirs(os.path.join(self.tmp, "app", "packaging"))
        open(os.path.join(self.tmp, "app", "packaging", "apt-packages.txt"), "w").write("# calls\nasterisk\ncurl\n")
        self.calls, self.logs, self.status = [], [], {"asterisk": "install ok unpacked", "curl": "install ok installed"}
        self.fail = {}

        def run(cmd, **kw):
            self.calls.append((cmd, kw))
            if cmd[0] == "dpkg-query":
                return mock.Mock(returncode=0, stdout=self.status.get(cmd[-1], ""), stderr="")
            rc, out, err = self.fail.get(cmd[0] if cmd[0] == "dpkg" else cmd[1], (0, "", ""))
            return mock.Mock(returncode=rc, stdout=out, stderr=err)
        self.run = mock.patch.object(self.m.subprocess, "run", side_effect=run)
        self.run.start()
        self.r = mock.Mock(log=self.logs.append)

    def tearDown(self):
        self.run.stop()
        for k in ("EHS_UPDATES", "EHS_APP", "EHS_UPDATE_API"):
            os.environ.pop(k, None)

    def apt_calls(self):
        return [(c, kw) for c, kw in self.calls if c[0] != "dpkg-query"]

    def test_finishes_the_half_installed_package_first_and_keeps_the_box_files(self):
        self.m.apt_packages(self.r)
        (fin, fkw), (upd, _), (inst, ikw) = self.apt_calls()
        self.assertEqual(fin, ["dpkg", "--force-confdef", "--force-confold", "--configure", "-a"])
        self.assertEqual(upd[:2], ["apt-get", "update"])
        self.assertEqual(inst[-1], "asterisk")                       # only what is missing; curl is fine
        self.assertNotIn("curl", inst)
        for opt in ("Dpkg::Options::=--force-confdef", "Dpkg::Options::=--force-confold"):
            self.assertIn(opt, inst)
        for kw in (fkw, ikw):                                     # never waits for an answer nobody gives
            self.assertIs(kw["stdin"], self.m.subprocess.DEVNULL)
            self.assertEqual(kw["env"]["DEBIAN_FRONTEND"], "noninteractive")
        self.assertIn("installed asterisk", self.logs)

    def test_a_refusal_says_why_and_is_not_called_offline(self):
        self.fail["install"] = (100, self.CONFFILE, "E: Sub-process /usr/bin/dpkg returned an error code (1)\n")
        self.m.apt_packages(self.r)
        line = self.logs[-1]
        self.assertIn("could not install asterisk (the package manager refused)", line)
        self.assertIn("end of file on stdin at conffile prompt", line)
        self.assertIn("dpkg: error processing package asterisk-config", line)
        self.assertNotIn("offline", line)

    def test_offline_is_still_called_offline(self):
        self.fail["update"] = (100, "", "E: Failed to fetch http://archive.ubuntu.com/ubuntu/dists/noble/InRelease  "
                                        "Temporary failure resolving 'archive.ubuntu.com'\n")
        self.m.apt_packages(self.r)
        self.assertIn("(offline?)", self.logs[-1])
        self.assertEqual([c[1] for c, _ in self.apt_calls()], ["--force-confdef", "update"])   # stops there

    def test_nothing_missing_touches_nothing(self):
        self.status["asterisk"] = "install ok installed"
        self.m.apt_packages(self.r)
        self.assertEqual(self.apt_calls(), [])
        self.r.phase.assert_not_called()


class RollbackLeftoversTests(TransactionTestCase):
    """2026-12-14, found in the field: Roll back put the database snapshot back with `pg_restore --clean`, which only
    replaces the tables the snapshot has. The tables the rolled-back update had made stayed, django_migrations forgot
    them, and the next install stopped at: relation "taptap_fleetcheckin" already exists."""

    def test_the_next_install_adopts_tables_a_rollback_left_behind(self):
        from django.core.management import call_command
        from django.db import connection
        from django.db.migrations.recorder import MigrationRecorder
        from apps.taptap.models import SupportRequest
        call_command("migrate", "taptap", "0003", verbosity=0)   # the box as it was then (before later migrations)
        call_command("migrate", "healing", "0001", verbosity=0)
        SupportRequest.objects.create(message="calls do not work")
        rec = MigrationRecorder(connection)
        for app, name in (("taptap", "0003_fleet_and_support"), ("healing", "0001_initial")):
            rec.record_unapplied(app, name)                 # what the restored django_migrations says
        call_command("migrate", verbosity=0)               # used to fail: table … already exists
        applied = rec.applied_migrations()
        self.assertIn(("taptap", "0003_fleet_and_support"), applied)
        self.assertIn(("healing", "0001_initial"), applied)
        self.assertEqual(SupportRequest.objects.get().message, "calls do not work")   # adopted, kept

    def test_a_fresh_box_still_gets_the_tables(self):
        from apps.core.migration_ops import CreateModelOrAdopt
        from django.db import connection, models
        from django.db.migrations.state import ModelState, ProjectState
        op = CreateModelOrAdopt("Scratch", [("id", models.AutoField(primary_key=True))])
        new = ProjectState()
        op.state_forwards("taptap", new)
        with connection.schema_editor() as ed:
            op.database_forwards("taptap", ed, ProjectState(), new)
        self.assertIn("taptap_scratch", connection.introspection.table_names())
        with connection.schema_editor() as ed:              # run again: adopts, no error
            op.database_forwards("taptap", ed, ProjectState(), new)
            op.database_backwards("taptap", ed, new, ProjectState())
        self.assertNotIn("taptap_scratch", connection.introspection.table_names())


class RestoreDatabaseTests(TransactionTestCase):
    """The updater's restore drops what the update added before it puts the snapshot back."""
    LISTING = ("; Archive created at 2026-12-14 04:00:01 UTC\n"
               "215; 1259 16404 TABLE public auth_user ehs\n"
               "216; 1259 16410 TABLE public django_migrations ehs\n"
               "4120; 0 16404 TABLE DATA public auth_user ehs\n")

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.m = load_updater(self.tmp)
        self.dump = os.path.join(self.tmp, "x.db")
        open(self.dump, "w").write("dump")
        self.cmds, self.logs, self.listing = [], [], self.LISTING
        self.m._db = lambda: self.m.urllib.parse.urlparse("postgresql://ehs:p%40ss@127.0.0.1:5432/ehs")

        def sh(cmd, run=None, check=True, env=None, **kw):
            self.cmds.append((cmd, env))
            if cmd[:2] == ["pg_restore", "-l"]:
                return (0, self.listing) if self.listing else (1, "pg_restore: error: not a valid archive")
            if cmd[:2] == ["psql", "-AtX"]:
                return 0, "public.auth_user\npublic.django_migrations\npublic.taptap_fleetcheckin\npublic.taptap_supportrequest\n"
            return 0, ""
        self.m.sh = sh
        self.r = mock.Mock(log=self.logs.append)

    def tearDown(self):
        for k in ("EHS_UPDATES", "EHS_APP", "EHS_UPDATE_API"):
            os.environ.pop(k, None)

    def test_tables_the_update_added_go_first(self):
        self.m.restore_db(self.r, self.dump)
        (lst, _), (q, _), (drop, env), (restore, _) = self.cmds
        self.assertIn("DROP TABLE IF EXISTS \"public\".\"taptap_fleetcheckin\", \"public\".\"taptap_supportrequest\" "
                      "CASCADE", drop)
        self.assertNotIn("auth_user", drop[-1])
        self.assertEqual(env["PGPASSWORD"], "p@ss")
        self.assertEqual(restore[:4], ["pg_restore", "--clean", "--if-exists", "--no-owner"])
        self.assertEqual(restore[-3:], ["-d", "ehs", self.dump])
        self.assertIn("tables the update had added, removed with it: taptap_fleetcheckin, taptap_supportrequest",
                      self.logs)

    def test_an_unreadable_snapshot_listing_drops_nothing(self):
        self.listing = ""
        self.m.restore_db(self.r, self.dump)
        self.assertFalse(any("DROP" in " ".join(c) for c, _ in self.cmds))
        self.assertEqual(self.cmds[-1][0][0], "pg_restore")
        self.assertIn("could not compare the tables with the snapshot; restoring what it has", self.logs)


class BusyBoxTests(TransactionTestCase):
    """28 Dec 2026: a box busy with a build did not accept a database connection in 10 s, and the update was undone."""
    def tearDown(self):
        for k in ("EHS_UPDATES", "EHS_APP", "EHS_UPDATE_API"):
            os.environ.pop(k, None)

    def db(self, *answers):
        from django.db import OperationalError
        left = list(answers)

        def connect():
            a = left.pop(0)
            if a:
                raise OperationalError(a)
        return mock.Mock(vendor="postgresql", connection=None, settings_dict={"OPTIONS": {"connect_timeout": 10}}, ensure_connection=mock.Mock(side_effect=connect))

    def wait(self, db, **kw):
        from apps.core.management.commands import migrate as M
        c = M.Command(stdout=io.StringIO())
        with mock.patch.object(M.time, "sleep"):
            c.wait(db, **kw)
        return c.stdout.getvalue()

    def test_migrate_is_ours_and_waits_for_the_database(self):
        from django.core.management import get_commands
        self.assertEqual(get_commands()["migrate"], "apps.core")
        db = self.db("connection timeout expired", "connection timeout expired", None)
        self.assertIn("The database answers", self.wait(db))
        self.assertEqual((db.ensure_connection.call_count, db.settings_dict["OPTIONS"]["connect_timeout"]), (3, 60))
        self.assertEqual(self.wait(self.db(None)), "")

    def test_a_wrong_password_and_a_dead_database_still_fail(self):
        from django.db import OperationalError
        db = self.db("FATAL: password authentication failed for user", None)
        with self.assertRaises(OperationalError):
            self.wait(db)
        with self.assertRaises(OperationalError):
            self.wait(self.db("connection refused", None), patience=0)

    def test_services_stop_together_and_a_stuck_one_is_ended(self):
        import subprocess
        m = load_updater(tempfile.mkdtemp())
        cmds = []

        def sh(cmd, run=None, check=True, timeout=0, **kw):
            cmds.append(cmd)
            if len(cmds) == 1:
                raise subprocess.TimeoutExpired(cmd, timeout)
            return 0, ""
        m.sh = sh
        m.stop(mock.Mock(), ["ehs-web", "ehs-worker"])
        self.assertEqual(cmds[0], ["systemctl", "stop", "ehs-web", "ehs-worker"])
        self.assertIn("SIGKILL", cmds[1])
        self.assertNotIn("ehs-radius", m.REST)
        self.assertNotIn("ehs-worker-fast", m.REST)

    def test_a_build_waits_for_the_end_of_the_update(self):
        import importlib.util
        import subprocess
        import time
        from pathlib import Path
        spec = importlib.util.spec_from_file_location("ehs_pkg_busy", Path(__file__).resolve().parent.parent / "packaging" / "ehs-pkg.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        d = Path(tempfile.mkdtemp())
        (d / "x.sh").write_text('echo "$1 $2" > "$(dirname "$0")/ran"\n')
        m.RECIPES, m.UPDATING, seen = str(d), str(d / "updating"), []
        with mock.patch.object(m, "run", lambda cmd, **k: seen.append(cmd) or (0, "")), mock.patch.object(m, "note_pkg"), mock.patch.object(m, "say"):
            self.assertTrue(m.start_recipe("x", "asterisk", {}, "extra"))
        line = seen[-1][seen[-1].index("/bin/bash"):]
        line[2] = line[2].replace("sleep 30", "sleep 0.1").replace("sleep 120", "true")
        (d / "updating").touch()
        p = subprocess.Popen(line)
        time.sleep(.6)
        self.assertFalse((d / "ran").exists())
        (d / "updating").unlink()
        self.assertEqual(p.wait(10), 0)
        self.assertTrue((d / "ran").read_text().startswith("asterisk "))
