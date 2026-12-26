"""An app that runs but does not answer: the box finds out why from the running program and repairs what it can, for any
framework; one that is only slow goes live by itself; and the version before never gets what was tried for a new one."""
import json
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase

from agent import docker as D
from agent.core import Agent, RecordingRunner
from apps.core.models import Module
from apps.core.modules import invalidate
from apps.docker import tasks
from apps.docker.models import AppDeploy, DockerSettings, WebApp
from apps.docker.services import doctor, webapps
from apps.docker.services.engine import DockerError

TCP = "  sl  local_address rem_address   st\n"


class LookInsideTests(SimpleTestCase):
    def test_what_a_program_opened(self):
        t = TCP + "   0: 00000000:1F40 00000000:0000 0A\n   1: 0100007F:0BB8 00000000:0000 0A\n   2: 0B00007F:C1B2 00000000:0000 0A\n   3: 00000000:1F41 0100007F:0050 01\n"
        self.assertEqual(D._listening(t), {(8000, "any"), (3000, "loop"), (49586, "loop")})
        t6 = TCP + "   0: 00000000000000000000000000000000:0050 0:0 0A\n   1: 00000000000000000000000001000000:0051 0:0 0A\n   2: 0000000000000000FFFF00000100007F:0052 0:0 0A\n"
        self.assertEqual(D._listening(t6, True), {(80, "any"), (81, "loop"), (82, "loop")})

    def test_bad_questions(self):
        a = Agent(runner=RecordingRunner(), state_file="/tmp/none.json")
        for bad in (("../x", "web", 80, 20001, ""), ("shop", "a b", 80, 20001, ""), ("shop", "web", 0, 20001, ""), ("shop", "web", 80, 22, ""),
                    ("shop", "web", 80, 20001, "x\r\nHost: y")):
            with self.assertRaises(ValueError, msg=bad):
                a.cmd_docker_app_reach(*bad)


class JudgeTests(SimpleTestCase):
    def j(self, port=80, spec=None, **r):
        return doctor.judge(WebApp(name="x", port=port, main="web", spec={"services": {"web": spec or {}}}), {"there": True, "running": True, "ip": "10.250.1.2", **r})

    def test_each_reason(self):
        any_ = lambda *p: [{"port": x, "reach": "any"} for x in p]                  # noqa: E731
        f = self.j(listens=any_(8000), direct={"8000": 302}, box="closed")
        self.assertEqual((f["kind"], f["fix"], f["port"]), ("port", "port", 8000))
        f = self.j(listens=any_(5432, 9000, 3000), direct={"5432": "closed", "9000": "other", "3000": 200}, box="closed")
        self.assertEqual(f["port"], 3000)
        self.assertEqual(self.j(listens=any_(5432), direct={"5432": "closed"}, box="closed")["fix"], "", "a database is no website")
        self.assertEqual(self.j(8000, listens=any_(8000), direct={"8000": 200}, box="closed", route="vmn1", bridge="dk-1")["fix"], "way")
        self.assertIn("vmn1", self.j(8000, listens=any_(8000), direct={"8000": 200}, box="closed", route="vmn1", bridge="dk-1")["say"])
        self.assertEqual(self.j(8000, listens=any_(8000), direct={"8000": "no way"}, box="closed")["fix"], "way")
        for kind, d in (("error", 500), ("https", "https"), ("silent", "silent")):
            f = self.j(8000, listens=any_(8000), direct={"8000": d}, box=d)
            self.assertEqual((f["kind"], f["fix"]), (kind, ""))
        self.assertEqual(self.j(listens=[], box="closed")["kind"], "quiet")
        self.assertEqual(self.j(8000, listens=any_(8000), direct={"8000": 200}, box=200)["kind"], "ok")
        self.assertEqual(doctor.judge(WebApp(name="x", spec={}), {"there": False})["fix"], "")

    def test_one_that_listens_for_itself_only(self):
        loop = [{"port": 8000, "reach": "loop"}]
        for cmd, want in ((["gunicorn", "x.wsgi", "--bind", "127.0.0.1:8000"], ["gunicorn", "x.wsgi", "--bind", "0.0.0.0:8000"]),
                          (["python", "manage.py", "runserver", "localhost:8000"], ["python", "manage.py", "runserver", "0.0.0.0:8000"]),
                          (["uvicorn", "a:b", "--host=127.0.0.1", "--db", "127.0.0.1:5432"], ["uvicorn", "a:b", "--host=0.0.0.0", "--db", "127.0.0.1:5432"]),
                          (["sh", "-c", "DB=127.0.0.1 flask run --host 127.0.0.1"], ["sh", "-c", "DB=127.0.0.1 flask run --host 0.0.0.0"])):
            f = self.j(spec={"command": cmd}, listens=loop, direct={}, box="closed")
            self.assertEqual(f["fix"], "loop", cmd)
            app = WebApp(name="x", main="web", spec={"services": {"web": {"command": cmd}}})
            self.assertEqual(doctor._open_command(app, {}), want)
        f = self.j(spec={"command": ["python", "app.py"]}, listens=loop, direct={}, box="closed")
        self.assertEqual(f["fix"], "", "in its code: only its owner can change that")
        self.assertIn("0.0.0.0", f["say"])


class DeployBoot(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        Module.objects.update_or_create(key="docker", defaults={"enabled": True})
        invalidate()
        DockerSettings.objects.update_or_create(defaults={"installed": True, "version": "27"})
        self.app = WebApp.objects.create(name="shop", title="Shop", template="image", port=80, host_port=20001, spec={"services": {"web": {"image": "shop:1"}}})
        self.calls, self.facts, self.answers, self.said, self.logs = [], {}, lambda: False, [], ""
        t = [1000.0]
        clock = mock.Mock(time=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s))
        self.t = t
        for p in (mock.patch.object(webapps, "time", clock), mock.patch.object(webapps, "call", self.agent), mock.patch.object(doctor, "call", self.agent),
                  mock.patch.object(webapps, "_ask", lambda app: (self.answers(), "")), mock.patch.object(webapps.djangokit, "call", self.agent)):
            p.start()
            self.addCleanup(p.stop)

    def agent(self, cmd, **a):
        self.calls.append((cmd, a))
        if cmd == "docker_app_reach":
            return self.facts() if callable(self.facts) else self.facts
        if cmd == "docker_app_pulse":
            return {"there": True, "running": True, "restarts": 0, "exit": 0, "oom": False, "restarting": False, "cpu_ms": 5, "last": "x"}
        return {"text": self.logs} if cmd == "docker_logs" else {}

    def did(self, cmd):
        return [a for c, a in self.calls if c == cmd]

    def port(self):
        return self.did("docker_app_up")[-1]["spec"]["services"]["web"]["port"]


class DeployTests(DeployBoot):
    LISTENS = {"there": True, "running": True, "ip": "10.250.1.2", "listens": [{"port": 8000, "reach": "any"}], "direct": {"8000": 302}, "box": "closed"}

    def test_the_wrong_port_is_put_right_within_half_a_minute(self):
        self.facts, self.answers = self.LISTENS, lambda: self.port() == 8000
        d = webapps.deploy(self.app, "shop:2", wait=240, say=self.said.append)
        self.app.refresh_from_db()
        self.assertEqual((self.app.port, self.app.status, d.status), (8000, "running", "live"))
        self.assertLess(self.t[0] - 1000, 45, "not after four minutes")
        self.assertIn("port is 8000, not 80", self.app.spec["learned"][0]["said"])
        self.assertTrue(any("answers on port 8000" in s for s in self.said))

    def test_a_broken_way_gets_a_new_network(self):
        self.app.port = 8000
        self.app.save()
        self.facts, self.answers = {**self.LISTENS, "route": "vmn1", "bridge": "dk-1"}, lambda: bool(self.did("docker_app_renet"))
        webapps.deploy(self.app, "shop:2", wait=240)
        self.assertEqual(len(self.did("docker_app_renet")), 1)

    def test_what_did_not_help_is_not_tried_twice_nor_left_for_the_version_before(self):
        WebApp.objects.filter(pk=self.app.pk).update(image_tag="shop:1", status="running")
        self.app.refresh_from_db()
        self.facts = self.LISTENS
        with self.assertRaises(DockerError) as e:
            webapps.deploy(self.app, "shop:2", wait=60)
        self.app.refresh_from_db()
        self.assertEqual((self.app.port, self.app.image_tag, self.app.status), (80, "shop:1", "running"))
        self.assertEqual(self.port(), 80)
        self.assertNotIn("learned", self.app.spec)
        self.assertIn("the version before it runs again", str(e.exception))
        self.assertFalse(e.exception.waits)

    def test_one_that_is_only_slow_goes_live_by_itself(self):
        self.facts = {"there": True, "running": True, "listens": [], "box": "closed"}
        with self.assertRaises(DockerError) as e:
            webapps.deploy(self.app, "shop:2", wait=60)
        self.assertTrue(e.exception.waits)
        self.assertIn("has not opened a port yet", str(e.exception))
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, "failed")
        tasks.health_round()
        self.assertEqual(AppDeploy.objects.get().status, "failed")
        self.answers = lambda: True
        tasks.health_round()
        self.app.refresh_from_db()
        self.assertEqual((self.app.status, self.app.image_tag, self.app.last_error, AppDeploy.objects.get().status), ("running", "shop:2", "", "live"))
        self.assertNotIn("left_running", self.app.spec)

    def test_it_came_up_the_very_moment_the_box_gave_up(self):
        self.facts = {"there": True, "running": True, "listens": [], "box": "closed"}
        seen = []

        def facts():
            seen.append(1)
            if self.t[0] >= 1055:
                self.answers = lambda: True
                return {**self.LISTENS, "box": 302}
            return {"there": True, "running": True, "listens": [], "box": "closed"}
        self.facts = facts
        self.assertEqual(webapps.deploy(self.app, "shop:2", wait=60).status, "live")

    def test_an_app_of_before_this_version_that_was_given_up_on(self):
        AppDeploy.objects.create(app=self.app, image="shop:2", status="failed")
        WebApp.objects.filter(pk=self.app.pk).update(status="failed", last_error="the new version did not answer within 242 s")
        self.answers = lambda: True
        tasks.health_round()
        self.app.refresh_from_db()
        self.assertEqual((self.app.status, self.app.image_tag, self.app.last_error), ("running", "shop:2", ""))


    def test_the_button_repairs_one_that_was_given_up_on_with_its_own_image(self):
        from django.contrib.auth import get_user_model

        from apps.core.models import UserProfile
        u = get_user_model().objects.create_user("boss", password="pw-boss-123")
        UserProfile.objects.update_or_create(user=u, defaults={"role": "superadmin"})
        self.client.force_login(u)
        AppDeploy.objects.create(app=self.app, image="ehs-app-shop:abc-4", status="failed")
        WebApp.objects.filter(pk=self.app.pk).update(status="failed", health="down", template="repo", image_tag="",
                                                     last_error="the new version did not answer within 242 s")
        self.facts, self.answers = lambda: {**DeployTests.LISTENS, "box": 302 if self.answers() else "closed"}, lambda: bool(self.did("docker_app_up"))
        self.assertContains(self.client.get("/docker/apps/shop/"), "Find out why, and repair it")
        with mock.patch("apps.docker.tasks.app_heal.delay", side_effect=tasks.app_heal):
            r = self.client.post("/docker/apps/shop/", {"a": "why"}, follow=True)
        self.assertContains(r, "it answers on port 8000")
        self.app.refresh_from_db()
        self.assertEqual((self.did("docker_app_up")[-1]["spec"]["services"]["web"]["image"], self.port()), ("ehs-app-shop:abc-4", 8000))
        self.assertEqual((self.app.status, self.app.image_tag), ("running", "ehs-app-shop:abc-4"))
        self.assertContains(self.client.get("/docker/apps/shop/"), "What the box put right for this app")


class ClockTests(DeployBoot):
    def test_a_running_app_that_went_quiet_is_repaired_once_an_hour(self):
        WebApp.objects.filter(pk=self.app.pk).update(status="running", image_tag="shop:1", health="ok", port=8000)
        self.facts = {**DeployTests.LISTENS, "direct": {"8000": 200}}
        tasks.health_round()
        self.assertFalse(self.did("docker_app_renet"), "one missed answer is not a fault")
        for _ in range(4):
            tasks.health_round()
        self.assertEqual(len(self.did("docker_app_renet")), 1)

    def test_an_error_of_its_own_is_left_alone(self):
        WebApp.objects.filter(pk=self.app.pk).update(status="running", health="down", port=8000)
        self.facts = {**DeployTests.LISTENS, "direct": {"8000": 500}, "box": 500}
        tasks.health_round()
        self.assertEqual({c for c, _ in self.calls} & {"docker_app_up", "docker_app_renet"}, set())

    def test_the_box_s_own_proxy_is_not_used(self):
        import inspect
        self.assertIn("trust_env = False", inspect.getsource(webapps).split("def _ask")[1].split("def ")[0])
        self.assertTrue(json.dumps(self.app.spec))
