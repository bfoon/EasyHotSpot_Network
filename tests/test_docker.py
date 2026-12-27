"""Docker apps & build tools: what the root side allows (apps, steps, the nginx sites), the firewall and DNS, the
catalog, web apps (templates, internet, deploy and automatic roll back), pipelines (image:, deploy:, runs_on:
windows, deploys without a file), Windows build PCs, the tools that update on their own, and the pages."""
import io
import json
import shutil
import tempfile
import uuid
import zipfile
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings

from agent import docker as D
from agent.client import dry_agent
from agent.core import RecordingRunner
from apps.core.models import ApplianceSettings, Module, UserProfile
from apps.core.modules import invalidate
from apps.docker.models import AppDeploy, BuildHelper, DockerSettings, HelperJob, ToolPack, WebApp
from apps.docker.services import catalog, helpers, pipeline, webapps

U = get_user_model()


def runner():
    r = RecordingRunner()
    dry_agent().runner = r
    return r


def flat(cmds):
    return [" ".join(c) if isinstance(c, list) else c for c in cmds]


class RootSideTests(TestCase):
    """agent/docker.py: the web app asks, the root side checks."""

    def spec(self, **web):
        return {"services": {"web": {"image": "nginx:1.27-alpine", "port": 80, "host_port": 20000, **web}}}

    def test_an_app_listens_only_on_the_box_and_keeps_its_data_in_its_own_volumes(self):
        doc = D.compose("shop", self.spec(volumes=[{"name": "site", "path": "/usr/share/nginx/html"}], env={"TZ": "Africa/Banjul"}))
        web = doc["services"]["web"]
        self.assertEqual(web["ports"], ["127.0.0.1:20000:80"])
        self.assertEqual(web["volumes"], ["ehs-shop-site:/usr/share/nginx/html"])
        self.assertEqual(doc["volumes"], {"ehs-shop-site": {"name": "ehs-shop-site"}})
        self.assertEqual(web["security_opt"], ["no-new-privileges:true"])
        self.assertEqual(web["labels"], {"ehs.app": "shop", "ehs.part": "web"})
        self.assertEqual(doc["networks"]["default"]["driver_opts"]["com.docker.network.bridge.name"], D.bridge("shop"))
        self.assertTrue(D.bridge("a-very-long-app-name-of-thirty1").startswith("dk-"))
        self.assertLessEqual(len(D.bridge("a-very-long-app-name-of-thirty1")), 15)

    def test_what_an_app_may_never_do(self):
        for bad in ({"privileged": True}, {"network_mode": "host"}, {"devices": ["/dev/sda"]}, {"cap_add": ["NET_ADMIN"]},
                    {"pid": "host"}, {"image": "nginx; rm -rf /"}, {"image": "../etc"}, {"host_port": 22},
                    {"volumes": [{"name": "x", "path": "/../etc"}]}, {"volumes": [{"name": "x", "path": "/"}]},
                    {"env": {"BAD KEY": "1"}}, {"memory_mb": 5}):
            with self.assertRaises(ValueError, msg=bad):
                D.compose("shop", self.spec(**bad))
        with self.assertRaises(ValueError):
            D.compose("Shop!", self.spec())
        two = {"services": {"web": {"image": "nginx", "port": 80, "host_port": 20000},
                            "api": {"image": "node:22", "port": 3000, "host_port": 20001}}}
        with self.assertRaisesRegex(ValueError, "one part"):
            D.compose("shop", two)

    def test_the_nginx_sites(self):
        text = D.proxy_text([{"name": "shop", "port": 20000, "hosts": ["shop.apps.lan"], "allow": ["10.20.0.0/22", "127.0.0.0/8"],
                              "public_port": 8100, "public_allow": ["41.223.1.0/24"]},
                             {"name": "blog", "port": 20001, "hosts": ["blog.apps.lan", "bad host;"], "allow": []}])
        self.assertIn("server_name shop.apps.lan;", text)
        self.assertIn("allow 10.20.0.0/22;", text)
        self.assertIn("listen 8100;", text)
        self.assertIn("allow 41.223.1.0/24;", text)
        self.assertIn("proxy_pass http://127.0.0.1:20000;", text)
        self.assertIn("map $http_upgrade $ehs_app_upgrade", text)
        # the name and port the browser used (http://10.10.10.2:8101) reach the app: Django's CSRF check needs it
        self.assertIn("map $http_host $ehs_app_host { default $http_host; '' $host; }", text)
        self.assertIn("proxy_set_header Host $ehs_app_host;", text)
        self.assertNotIn("proxy_set_header Host $host;", text)
        self.assertIn("proxy_set_header X-Forwarded-Port $server_port;", text)
        self.assertNotIn("bad host", text)
        self.assertEqual(text.count("deny all;"), 2)                    # shop's staff site and its public port
        for bad in ({"name": "x", "port": 80}, {"name": "shop", "port": 20000, "public_port": 443}):
            with self.assertRaises(ValueError):
                D.proxy_text([bad])
        r = runner()
        dry_agent().handle({"cmd": "docker_proxy", "args": {"apps": [{"name": "shop", "port": 20000, "hosts": ["shop.apps.lan"]}]}})
        self.assertIn(D.PROXY, r.files)
        self.assertIn("nginx -t -q", flat(r.commands))

    def test_install_writes_the_settings_and_the_forward_guard(self):
        r = runner()
        r.files["/etc/os-release"] = 'ID=ubuntu\nVERSION_CODENAME=noble\n'
        res = dry_agent().handle({"cmd": "docker_install", "args": {"pool": "10.250.0.0/16"}})
        self.assertTrue(res["ok"], res)
        cfg = json.loads(r.files[D.DAEMON])
        self.assertEqual(cfg["default-address-pools"], [{"base": "10.250.0.0/16", "size": 24}])
        self.assertEqual(cfg["log-opts"], {"max-size": "10m", "max-file": "3"})
        self.assertIn("iptables -P FORWARD ACCEPT", r.files[D.DROPIN])
        self.assertIn("https://download.docker.com/linux/ubuntu noble stable", r.files[D.APT_LIST])
        cmds = flat(r.commands)
        self.assertTrue(any("docker-compose-plugin" in c for c in cmds))
        with self.assertRaises(ValueError):
            D.daemon_config(pool="10.0.0.0/8; rm")
        with self.assertRaises(ValueError):
            D.daemon_config(data_root="/")

    def test_a_missing_program_is_not_installed_not_a_crash(self):
        from agent.core import ShellRunner
        rc, out, err = ShellRunner().run(["ehs-no-such-program-here", "version"], timeout=5)
        self.assertEqual((rc, out), (127, ""))
        self.assertIn("not found", err)
        with self.assertRaisesMessage(RuntimeError, "not installed"):
            ShellRunner().run(["ehs-no-such-program-here"], timeout=5, check=True)

    def test_install_on_a_box_without_docker_or_curl(self):
        """The real failure: `docker` missing made the very first check crash (FileNotFoundError)."""
        from agent.core import Agent
        calls = []

        class Box(RecordingRunner):
            installed = False

            def run(self, cmd, input_text=None, timeout=60, check=False):
                calls.append(cmd)
                head = cmd[0] if isinstance(cmd, list) else cmd
                if head == "docker" and not self.installed:
                    return 127, "", "docker: command not found"
                if cmd == ["sh", "-c", "command -v curl"]:
                    return 1, "", ""
                if head == "apt-get" and "docker-ce" in cmd:
                    self.installed = True
                if head == "docker" and cmd[1] == "version":
                    return 0, json.dumps({"Server": {"Version": "29.1.0", "ApiVersion": "1.52"}}), ""
                if head == "docker" and cmd[1] == "info":
                    return 0, json.dumps({"Containers": 0}), ""
                return 0, "", ""
        box = Box()
        box.files["/etc/os-release"] = 'ID=debian\nVERSION_CODENAME=bookworm\n'
        a = Agent(runner=box, state_file="/dev/null")
        with mock.patch.object(D, "_dry", lambda self: False):
            res = a.handle({"cmd": "docker_install", "args": {"pool": "10.250.0.0/16"}})
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["result"]["version"], "29.1.0")
        self.assertIn(["apt-get", "install", "-y", "-q", "ca-certificates", "curl"], calls)
        self.assertLess(calls.index(["apt-get", "install", "-y", "-q", "ca-certificates", "curl"]),
                        next(i for i, c in enumerate(calls) if c[0] == "curl"))

    def test_install_says_so_when_docker_is_still_missing_after(self):
        from agent.core import Agent

        class Box(RecordingRunner):
            def run(self, cmd, input_text=None, timeout=60, check=False):
                head = cmd[0] if isinstance(cmd, list) else cmd
                if head == "docker" or cmd == ["sh", "-c", "command -v docker"]:
                    return 127, "", "docker: command not found"
                return 0, "", ""
        box = Box()
        box.files["/etc/os-release"] = 'ID=debian\nVERSION_CODENAME=bookworm\n'
        with mock.patch.object(D, "_dry", lambda self: False):
            res = Agent(runner=box, state_file="/dev/null").handle({"cmd": "docker_install", "args": {}})
        self.assertFalse(res["ok"])
        self.assertIn("docker command is still missing", res["error"])

    def test_a_build_step_sees_only_its_folder(self):
        r = runner()
        work = f"/var/lib/easyhotspot/forge/work/p{uuid.uuid4()}-j{uuid.uuid4()}"
        log = "/var/lib/easyhotspot/forge/logs/x.log"
        res = dry_agent().handle({"cmd": "docker_job_start", "args": {
            "unit": f"ehs-ci-{uuid.uuid4()}", "workdir": work, "log": log, "image": "ghcr.io/cirruslabs/flutter:stable",
            "limit": 1800, "memory_mb": 6144, "cpu": 300, "network": False, "cache": "flutter"}})
        self.assertTrue(res["ok"], res)
        cmd = r.commands[-1]
        text = " ".join(cmd)
        self.assertIn("RuntimeMaxSec=1860", text)
        self.assertIn(f"-v {work}:/work", cmd[-1])
        self.assertIn("--cap-drop ALL", cmd[-1])
        self.assertIn("--network none", cmd[-1])
        self.assertIn("ehs-cache-flutter:/cache", cmd[-1])
        self.assertIn("GRADLE_USER_HOME=/cache/gradle", cmd[-1])
        self.assertIn("--memory 6144m", cmd[-1])
        self.assertIn(f"chown -R ehs-ci:ehs {work}", text)
        for bad in ({"workdir": "/etc"}, {"image": "x;y"}, {"cache": "../x"}, {"unit": "sshd"}):
            args = {"unit": "ehs-ci-1", "workdir": work, "log": log, "image": "node:22", **bad}
            self.assertFalse(dry_agent().handle({"cmd": "docker_job_start", "args": args})["ok"], bad)

    def test_pipeline_steps_are_no_longer_refused_by_their_folder_name(self):
        """p<uuid>-j<uuid> is 75 characters: the root side used to accept 40, so every step was refused there."""
        r = runner()
        work = f"/var/lib/easyhotspot/forge/work/p{uuid.uuid4()}-j{uuid.uuid4()}"
        res = dry_agent().handle({"cmd": "forge_job_start", "args": {
            "unit": f"ehs-ci-{uuid.uuid4()}", "workdir": work, "script": work + "/.ehs-run.sh",
            "log": "/var/lib/easyhotspot/forge/logs/x.log"}})
        self.assertTrue(res["ok"], res)
        self.assertTrue(any("systemd-run" in c for c in flat(r.commands)))

    def test_sizes(self):
        self.assertEqual(D._bytes("12.5MiB"), int(12.5 * 1024 ** 2))
        self.assertEqual(D._bytes("1.2kB"), 1200)
        self.assertEqual(D._pair("1.5GiB / 7.6GiB"), (int(1.5 * 1024 ** 3), int(7.6 * 1024 ** 3)))
        self.assertEqual(D._bytes(""), 0)


class FirewallAndDnsTests(TestCase):
    def cfg(self):
        from apps.core.services.config_builder import build_cfg
        return build_cfg()

    def setUp(self):
        Module.objects.update_or_create(key="docker", defaults={"enabled": True})
        invalidate()
        DockerSettings.objects.update_or_create(defaults={"installed": True})
        from apps.network.models import Network, WanLink
        WanLink.objects.create(name="fibre", iface="eth0")
        Network.objects.create(name="office", iface="eth1", cidr="10.20.0.1/22", zone="lan", dhcp_enabled=False)
        Network.objects.create(name="hotspot", iface="br-hs", cidr="172.16.0.1/16", zone="hotspot", dhcp_enabled=False)
        WebApp.objects.create(name="shop", title="Shop", host_port=20000, internet=True, public_port=8100,
                              public_from="41.223.1.0/24\nnot an address", status="running")
        WebApp.objects.create(name="blog", title="Blog", host_port=20001, status="running")

    def test_docker_goes_out_and_one_port_comes_in(self):
        from engine.nft import render
        cfg = self.cfg()
        self.assertEqual(cfg["docker"], {"enabled": True, "public": [{"name": "shop", "port": 8100, "from": ["41.223.1.0/24"]}]})
        rules = render(cfg)
        self.assertIn('iifname "docker0" oifname "eth0" counter accept', rules)
        self.assertIn('iifname "dk-*" oifname "eth0" counter accept', rules)
        self.assertIn('iifname "eth0" ip saddr { 41.223.1.0/24 } tcp dport 8100 counter accept comment "web app shop on the internet"', rules)
        self.assertNotIn("dport 8101", rules)
        self.assertIn('iifname "eth1" tcp dport 8200-8215 accept', rules)      # pages in development: who may open the box's
        self.assertNotIn('iifname "eth0" tcp dport 8200-8215', rules)

    def test_without_the_module_nothing_opens(self):
        from engine.nft import render
        Module.objects.filter(key="docker").update(enabled=False)
        invalidate()
        cfg = self.cfg()
        self.assertEqual(cfg["docker"], {"enabled": False})
        self.assertNotIn("docker0", render(cfg))
        self.assertNotIn("8200-8215", render(cfg))

    def test_the_apps_name(self):
        from engine.dnsmasq import render
        text = render(self.cfg())
        self.assertIn("address=/apps.lan/10.20.0.1", text)


class CatalogTests(TestCase):
    def test_the_box_carries_a_valid_catalog(self):
        doc = catalog.bundled()
        self.assertGreaterEqual(len(doc["tools"]), 10)
        self.assertEqual(catalog._valid(doc)["tools"], [t for t in catalog._valid(doc)["tools"]])
        self.assertEqual(len(catalog._valid(doc)["tools"]), len(doc["tools"]), "every bundled tool passes the checks")
        self.assertEqual(len(catalog._valid(doc)["apps"]), len(doc["apps"]))
        for t in doc["tools"]:
            from apps.forge.services import ci
            ci.parse(t["recipe"])                                  # every recipe is a valid pipeline step
        keys = {t["key"] for t in doc["tools"]}
        self.assertTrue({"flutter", "android", "dotnet", "electron", "mingw", "go", "rust", "innosetup"} <= keys)
        ci.parse(doc["windows_pc"]["recipe"])

    def test_a_catalog_from_the_network_is_checked(self):
        bad = {"version": 9, "tools": [{"key": "evil", "image": "x; rm -rf /", "tags": ["1"]},
                                       {"key": "ok-tool", "image": "golang", "tags": ["1.23"], "recipe": "a:\n  script: [true]\n"}],
               "apps": [{"key": "bad", "services": {"web": {"image": "$(reboot)"}}}]}
        v = catalog._valid(bad)
        self.assertEqual([t["key"] for t in v["tools"]], ["ok-tool"])
        self.assertEqual(v["apps"], [])

    def test_a_newer_catalog_wins(self):
        newer = {**catalog.bundled(), "version": 99}
        DockerSettings.objects.update_or_create(defaults={"catalog": newer})
        self.assertEqual(catalog.current()["version"], 99)
        with mock.patch("requests.get", side_effect=OSError("offline")):
            self.assertIsNone(catalog.refresh())
        self.assertIn("offline", DockerSettings.get().catalog_note)
        self.assertEqual(catalog.current()["version"], 99)

    def test_placeholders(self):
        made = {}
        a = catalog.fill("{{secret:db}}", {}, made)
        self.assertEqual(catalog.fill("pw={{ secret:db }}", {}, made), f"pw={a}")
        self.assertEqual(catalog.fill("{{url}}/x", {"url": "http://blog.apps.lan"}, made), "http://blog.apps.lan/x")


class Base(TestCase):
    def setUp(self):
        cache.clear()
        for k in ("docker", "forge"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        invalidate()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.over = override_settings(DATA_DIR=self.tmp / "var")
        self.over.enable()
        self.addCleanup(self.over.disable)
        DockerSettings.objects.update_or_create(defaults={"installed": True, "version": "27.4.1"})
        self.boss = U.objects.create_user("boss", password="pw-boss-123", email="boss@x.gm")
        UserProfile.objects.update_or_create(user=self.boss, defaults={"role": "superadmin"})
        self.client.force_login(self.boss)
        self.r = runner()
        self.on_commit = mock.patch("django.db.transaction.on_commit", lambda f: f())
        self.on_commit.start()
        self.addCleanup(self.on_commit.stop)


class WebAppTests(Base):
    def test_wordpress_with_its_own_database_password(self):
        with mock.patch("apps.docker.services.webapps.check_health", return_value=True):
            app = webapps.create("blog", template="wordpress", by="boss")
        app.refresh_from_db()
        s = app.spec["services"]
        self.assertEqual(s["web"]["env"]["WORDPRESS_DB_PASSWORD"], s["db"]["env"]["MARIADB_PASSWORD"])
        self.assertGreater(len(s["db"]["env"]["MARIADB_PASSWORD"]), 16)
        self.assertEqual(app.host_port, 20000)
        self.assertEqual(app.status, "running")
        compose = json.loads(self.r.files[f"{D.APPS}/blog/compose.json"])
        self.assertEqual(compose["services"]["web"]["ports"], ["127.0.0.1:20000:80"])
        self.assertNotIn("ports", compose["services"]["db"])
        self.assertEqual(compose["services"]["web"]["mem_limit"], "512m")
        self.assertIn("server_name blog.apps.lan;", self.r.files[D.PROXY])
        with self.assertRaisesRegex(Exception, "already"):
            webapps.create("blog", template="static")
        with self.assertRaisesRegex(Exception, "kept for the box"):
            webapps.create("admin", template="static")
        self.assertEqual(webapps.create("site", template="static", start=False).host_port, 20001)

    def test_on_the_internet_at_the_next_apply(self):
        app = webapps.create("shop", image="nginx:1.27-alpine", start=False)
        WebApp.objects.filter(pk=app.pk).update(status="running")
        ApplianceSettings.objects.update(config_dirty=False)
        webapps.set_internet(app, True, allow="41.223.1.0/24")
        app.refresh_from_db()
        self.assertEqual(app.public_port, 8100)
        self.assertTrue(ApplianceSettings.get().config_dirty)
        self.assertIn("listen 8100;", self.r.files[D.PROXY])
        other = webapps.create("blog", image="nginx:1.27-alpine", start=False)
        with self.assertRaisesRegex(Exception, "free port"):
            webapps.set_internet(other, True, port=8100)

    def test_a_deploy_that_does_not_answer_is_rolled_back(self):
        app = webapps.create("shop", image="nginx:1.27-alpine", start=False)
        with mock.patch("apps.docker.services.webapps.check_health", return_value=True):
            webapps.deploy(app, "nginx:1.26-alpine", sha="a" * 40, message="first")
        app.refresh_from_db()
        self.assertEqual(app.image_tag, "nginx:1.26-alpine")
        with mock.patch("apps.docker.services.webapps.check_health", return_value=False):
            with self.assertRaisesRegex(Exception, "the version before it runs again"):
                webapps.deploy(app, "nginx:1.27-alpine", sha="b" * 40, message="broken")
        app.refresh_from_db()
        self.assertEqual(app.status, "running")
        self.assertIn("Rolled back", app.last_error)
        self.assertEqual(app.image_tag, "nginx:1.26-alpine")
        compose = json.loads(self.r.files[f"{D.APPS}/shop/compose.json"])
        self.assertEqual(compose["services"]["web"]["image"], "nginx:1.26-alpine")     # the one before runs again
        self.assertEqual(list(app.deploys.values_list("status", flat=True)), ["failed", "live"])
        with mock.patch("apps.docker.services.webapps.check_health", return_value=True):
            d = webapps.roll_back(app, app.deploys.get(status="live").pk)
        self.assertEqual(d.image, "nginx:1.26-alpine")

    def test_a_website_from_a_zip(self):
        webapps.create("site", template="static", start=False)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("mysite/index.html", "<h1>hi</h1>")
        from django.core.files.uploadedfile import SimpleUploadedFile
        r = self.client.post("/docker/apps/site/upload/", {"site": SimpleUploadedFile("site.zip", buf.getvalue())})
        self.assertEqual(r.status_code, 302)
        self.assertIn("docker volume inspect --format {{.Mountpoint}} ehs-site-site", flat(self.r.commands))
        self.assertEqual(list((self.tmp / "var" / "docker" / "uploads").glob("*.zip")), [])   # cleaned up

    def test_remove(self):
        app = webapps.create("shop", image="nginx:1.27-alpine", start=False)
        webapps.remove(app, data=True)
        self.assertFalse(WebApp.objects.exists())
        self.assertIn(f"rm -rf --one-file-system {D.APPS}/shop", flat(self.r.commands))
        self.assertTrue(any("down --remove-orphans --volumes" in c for c in flat(self.r.commands)))


class PipelineTests(Base):
    def setUp(self):
        super().setUp()
        from apps.forge.models import Repo
        from apps.forge.services import git as G
        self.repo = Repo.objects.create(name="shop")
        G.init(self.repo)
        self.G = G
        self.sleep = mock.patch("apps.docker.services.pipeline.time.sleep")
        self.sleep.start()
        self.addCleanup(self.sleep.stop)

    def push(self, files, msg="change"):
        from apps.forge.services import ci
        before = self.G.refs(self.repo)
        self.G.commit_files(self.repo, "main", {k: v.encode() for k, v in files.items()}, msg, "dev")
        return ci.after_push(self.repo, before, self.G.refs(self.repo), "dev")

    def test_parse(self):
        from apps.forge.services import ci
        _st, _v, jobs = ci.parse("a:\n  image: flutter\n  script: [flutter build apk]\n"
                                 "b:\n  deploy: shop\n  only: [main]\n"
                                 "c:\n  runs_on: windows\n  needs: [flutter]\n  script: [flutter build windows]\n")
        self.assertEqual([(j["image"], j["deploy"], j["runs_on"]) for j in jobs], [("flutter", "", ""), ("", "shop", ""), ("", "", "windows")])
        self.assertEqual(jobs[1]["environment"], "shop")
        self.assertEqual(jobs[2]["needs"], ["flutter"])
        for bad in ("a:\n  runs_on: mac\n  script: [x]\n", "a:\n  deploy: Bad!\n", "a:\n  runs_on: windows\n  image: node\n  script: [x]\n"):
            with self.assertRaises(ci.CiError):
                ci.parse(bad)

    def test_a_step_in_a_build_tool(self):
        ToolPack.objects.create(key="flutter", image="ghcr.io/cirruslabs/flutter:stable", status="ready")
        with mock.patch("apps.docker.services.pipeline._exit", return_value=(0, "")):
            made = self.push({".ehs-ci.yml": "apk:\n  image: flutter\n  script: [flutter build apk]\n", "README.md": "x"})
        job = made[0].jobs.get()
        self.assertEqual(job.status, "success", job.note)
        start = next(c for c in self.r.commands if isinstance(c, list) and c[0] == "systemd-run")
        self.assertIn("ghcr.io/cirruslabs/flutter:stable", start[-1])
        self.assertIn("ehs-cache-flutter:/cache", start[-1])
        self.assertEqual(ToolPack.objects.get(key="flutter").builds, 1)
        with mock.patch("apps.docker.services.pipeline._exit", return_value=(0, "")):
            self.push({".ehs-ci.yml": "exe:\n  image: go\n  script: [go build]\n"}, "go")
        go = ToolPack.objects.get(key="go")                           # its first build brought it to the box
        self.assertEqual((go.status, go.image, go.builds), ("ready", "golang:1.23", 1))

    def test_cd_inside_the_container(self):
        from apps.forge.services import ci
        seen = {}

        def keep(job, work, script, lp, timeout, network):
            seen["text"] = script.read_text()
            return 0, ""
        with mock.patch("apps.docker.services.pipeline.image_step", side_effect=keep):
            self.push({".ehs-ci.yml": "t:\n  image: node:22-alpine\n  script: [npm test]\n"})
        self.assertIn("cd /work\n", seen["text"])
        self.assertTrue(ci)

    def test_a_push_deploys_a_linked_app_without_a_pipeline_file(self):
        app = webapps.create("shop", repo=self.repo, branch="main", port=3000, start=False)
        with mock.patch("apps.docker.services.pipeline._exit", return_value=(0, "")), \
                mock.patch("apps.docker.services.webapps.check_health", return_value=True):
            made = self.push({"Dockerfile": "FROM node:22-alpine\n", "server.js": "x"}, "first")
        self.assertEqual(app.repo_id, self.repo.pk)
        self.assertEqual(len(made), 1)
        job = made[0].jobs.get()
        self.assertEqual((job.name, job.status), ("deploy shop", "success"))
        app.refresh_from_db()
        self.assertTrue(app.image_tag.startswith("ehs-app-shop:"))
        self.assertEqual(app.status, "running")
        build = next(c for c in self.r.commands if isinstance(c, list) and c[0] == "systemd-run" and "docker build" in c[-1])
        self.assertIn(f"-t {app.image_tag}", build[-1])
        d = AppDeploy.objects.get(app=app)
        self.assertEqual((d.status, d.pipeline_id), ("live", made[0].pk))
        from apps.forge.models import Deployment
        self.assertTrue(Deployment.objects.filter(repo=self.repo, environment="shop").exists())

    def test_the_repository_pipeline_deploys_after_its_tests(self):
        webapps.create("shop", repo=self.repo, branch="main", start=False)
        with mock.patch("apps.docker.services.pipeline._exit", return_value=(0, "")), \
                mock.patch("apps.docker.services.webapps.check_health", return_value=True):
            made = self.push({"Dockerfile": "FROM nginx\n", ".ehs-ci.yml": "tests:\n  stage: test\n  script: [echo ok]\n"
                                                                          "go live:\n  stage: deploy\n  deploy: shop\n"})
        self.assertEqual(len(made), 1, "no second, automatic pipeline: the repository's own deploys the app")
        from apps.forge.services import ci
        first = made[0].jobs.order_by("order").first()
        self.assertEqual([j.status for j in made[0].jobs.order_by("order")], ["success", "success"], (first.note, ci.read_log(first)[0]))

    def test_no_dockerfile(self):
        webapps.create("shop", repo=self.repo, branch="main", start=False)
        made = self.push({"README.md": "x"})
        job = made[0].jobs.get()
        self.assertEqual(job.status, "failed")
        self.assertIn("Dockerfile is not in the commit", job.note)

    def test_recipes_and_dockerfiles_are_commits(self):
        tool = catalog.tool("dotnet")
        with mock.patch("apps.docker.services.pipeline._exit", return_value=(0, "")):
            sha = pipeline.add_recipe(self.repo, "main", tool["recipe"], "boss")
        text = self.G.blob(self.repo, sha, ".ehs-ci.yml")[0].decode()
        self.assertIn("image: dotnet", text)
        with self.assertRaisesRegex(Exception, "already"):
            pipeline.add_recipe(self.repo, "main", tool["recipe"], "boss")
        app = webapps.create("shop", repo=self.repo, branch="main", start=False)
        with mock.patch("apps.docker.services.pipeline._exit", return_value=(0, "")), \
                mock.patch("apps.docker.services.webapps.check_health", return_value=True):
            pipeline.add_dockerfile(app, "node", "boss")
        self.assertIn(b"FROM node:22-alpine", self.G.blob(self.repo, "main", "Dockerfile")[0])
        app.refresh_from_db()
        self.assertEqual(app.port, 3000)


class WindowsPcTests(Base):
    def setUp(self):
        super().setUp()
        from apps.forge.models import PJob, Pipeline, Repo
        self.repo = Repo.objects.create(name="app")
        self.p = Pipeline.objects.create(repo=self.repo, number=1, ref="main", sha="a" * 40, stages=["build"])
        self.job = PJob.objects.create(pipeline=self.p, name="windows app", stage="build",
                                       spec={"runs_on": "windows", "needs": ["flutter"], "script": ["flutter build windows"],
                                             "artifacts": ["build/"]})
        self.helper, self.token = helpers.add("Design PC")
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {self.token}"}
        self.client.logout()

    def poll(self, tools):
        return self.client.post("/api/v1/docker/helper/poll", json.dumps({"tools": tools, "os": "Windows 11", "cpus": 8}),
                                content_type="application/json", **self.auth).json()

    def test_a_step_goes_to_a_pc_with_the_tools_and_its_files_come_back(self):
        from apps.forge.services import ci
        work = ci.data("work") / f"p{self.p.pk}-j{self.job.pk}"
        work.mkdir(parents=True)
        hj = HelperJob.objects.create(pjob=self.job, needs=["flutter"])
        hj.source_path().parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(hj.source_path(), "w") as z:
            z.writestr("pubspec.yaml", "name: app")
        self.assertEqual(self.poll({"dotnet": "8.0"}), {"wait": 10})       # no Flutter on it: not for this PC
        got = self.poll({"flutter": "3.27.1", "dotnet": "8.0"})["job"]
        self.assertEqual((got["script"], got["artifacts"]), (["flutter build windows"], ["build/"]))
        self.assertEqual(got["env"]["CI_JOB_NAME"], "windows app")
        r = self.client.get(f"/api/v1/docker/helper/job/{got['id']}/source", **self.auth)
        self.assertEqual(r.status_code, 200)
        self.client.post(f"/api/v1/docker/helper/job/{got['id']}/log", json.dumps({"text": "Building Windows application...\n"}),
                         content_type="application/json", **self.auth)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("build/windows/x64/runner/Release/app.exe", "MZ")
            z.writestr("../../evil.txt", "no")
        r = self.client.post(f"/api/v1/docker/helper/job/{got['id']}/done?code=0", buf.getvalue(), content_type="application/zip", **self.auth)
        self.assertEqual(r.json(), {"ok": True, "files": 1})
        self.assertTrue((work / "build/windows/x64/runner/Release/app.exe").exists())
        self.assertFalse((work.parent.parent / "evil.txt").exists())
        hj.refresh_from_db()
        self.assertEqual((hj.status, hj.exit_code, hj.helper_id), ("success", 0, self.helper.pk))
        self.assertIn("Building Windows application", ci.read_log(self.job)[0])
        h = BuildHelper.objects.get(pk=self.helper.pk)
        self.assertEqual((h.tools["flutter"], h.os, h.cpus), ("3.27.1", "Windows 11", 8))

    def test_keys(self):
        self.assertEqual(self.client.post("/api/v1/docker/helper/poll", "{}", content_type="application/json",
                                          HTTP_AUTHORIZATION="Bearer nope-nope-nope-nope-nope-nope-nope").status_code, 403)
        hj = HelperJob.objects.create(pjob=self.job, status="running", helper=self.helper)
        other, tok2 = helpers.add("Other PC")
        r = self.client.get(f"/api/v1/docker/helper/job/{hj.pk}/source", HTTP_AUTHORIZATION=f"Bearer {tok2}")
        self.assertEqual(r.status_code, 403, "a PC only gets its own steps")

    def test_no_pc_online_fails_the_step_instead_of_waiting_forever(self):
        from apps.forge.services import ci
        work = ci.data("work") / f"p{self.p.pk}-j{self.job.pk}"
        work.mkdir(parents=True)
        with mock.patch("apps.docker.services.pipeline.NO_PC_WAIT", 0), mock.patch("apps.docker.services.pipeline.time.sleep"):
            code, note = pipeline.windows_step(self.job, work, 60)
        self.assertEqual(code, 1)
        self.assertIn("no Windows build PC", note)

    def test_the_helper_script_carries_the_box_and_the_key(self):
        text = helpers.script("http://10.20.0.1", self.token, "Design PC")
        self.assertIn("$Box = 'http://10.20.0.1'", text)
        self.assertIn(f"$Token = '{self.token}'", text)
        self.assertNotIn("__EHS_", text)
        self.client.force_login(self.boss)
        r = self.client.post("/docker/helpers/", {"a": "add", "name": "Studio"})
        code = r["Location"].split("dl=")[1]
        r = self.client.get(f"/docker/helpers/script/{code}/ehs-build-helper.ps1")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"$Box = 'http://testserver'", r.content)
        self.assertIn(b"\r\n", r.content)


class ToolTests(Base):
    def test_install_and_update_apart_from_the_box(self):
        from apps.docker import tasks
        ids = iter([{"ref": "x", "id": "sha256:aaa", "bytes": 4_000_000_000, "changed": True},
                    {"ref": "x", "id": "sha256:aaa", "bytes": 4_000_000_000, "changed": False},
                    {"ref": "x", "id": "sha256:bbb", "bytes": 4_100_000_000, "changed": True}])
        with mock.patch("apps.docker.services.engine.agent.call", side_effect=lambda cmd, **kw: next(ids)):
            tasks.tool_install("flutter")
            p = ToolPack.objects.get(key="flutter")
            self.assertEqual((p.status, p.image, p.bytes), ("ready", "ghcr.io/cirruslabs/flutter:stable", 4_000_000_000))
            tasks.tool_install("flutter")
            self.assertEqual(ToolPack.objects.get(key="flutter").note, "Up to date.")
            tasks.tool_install("flutter", "3.24.5")
            p = ToolPack.objects.get(key="flutter")
            self.assertEqual((p.image, p.image_id, p.note), ("ghcr.io/cirruslabs/flutter:3.24.5", "sha256:bbb", "A newer build was downloaded."))

    def test_a_tag_not_in_the_catalog_is_refused(self):
        r = self.client.post("/docker/tools/", {"a": "install", "key": "flutter", "tag": "evil;rm"})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(ToolPack.objects.exists())


class PageTests(Base):
    PAGES = ("/docker/", "/docker/apps/", "/docker/tools/", "/docker/helpers/", "/docker/containers/", "/docker/engine/")

    def test_every_page(self):
        webapps.create("shop", image="nginx:1.27-alpine", start=False)
        WebApp.objects.update(status="running")
        for url in self.PAGES + ("/docker/apps/shop/",):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
        snap = self.client.get("/docker/live.json").json()
        self.assertIn("cores", snap["host"])
        self.assertEqual(self.client.get("/docker/history.json").status_code, 200)

    def test_before_docker_an_admin_installs_it(self):
        DockerSettings.objects.update(installed=False)
        with mock.patch("apps.docker.services.engine.status", return_value={"installed": False, "running": False}):
            r = self.client.get("/docker/")
        self.assertContains(r, "Install Docker")
        with mock.patch("apps.docker.tasks.install_engine.delay") as go:
            self.client.post("/docker/engine/", {"a": "install", "source": "docker"})
        go.assert_called_once_with("docker")

    def test_roles(self):
        dev = U.objects.create_user("dev", password="pw-dev-12345")
        UserProfile.objects.update_or_create(user=dev, defaults={"role": "dev"})
        self.client.force_login(dev)
        self.assertEqual(self.client.get("/docker/apps/").status_code, 200)
        self.assertEqual(self.client.post("/docker/engine/", {"a": "stop"}).status_code, 403)
        self.assertEqual(self.client.post("/docker/helpers/", {"a": "add"}).status_code, 403)
        op = U.objects.create_user("op", password="pw-op-123456")
        UserProfile.objects.update_or_create(user=op, defaults={"role": "operator"})
        self.client.force_login(op)
        self.assertEqual(self.client.get("/docker/").status_code, 403)

    def test_module_off(self):
        Module.objects.filter(key="docker").update(enabled=False)
        invalidate()
        self.assertEqual(self.client.get("/docker/").status_code, 404)
        self.assertEqual(self.client.post("/api/v1/docker/helper/poll").status_code, 404)

    def test_new_app_from_the_page(self):
        with mock.patch("apps.docker.tasks.app_start.delay") as go:
            r = self.client.post("/docker/apps/", {"kind": "image", "name": "kuma", "image": "louislam/uptime-kuma:1",
                                                   "port": "3001", "volume_path": "/app/data", "env": "TZ=Africa/Banjul\nnot a line",
                                                   "repo_port": "80"})
        self.assertEqual(r["Location"], "/docker/apps/kuma/")
        app = WebApp.objects.get(name="kuma")
        self.assertEqual((app.port, app.spec["services"]["web"]["env"]), (3001, {"TZ": "Africa/Banjul"}))
        go.assert_called_once()
