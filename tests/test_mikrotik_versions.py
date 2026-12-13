"""MikroTik configuration versions: every change becomes a commit on the box's git service, and any version can be
put back (only what differs, exactly from the router's backup, or reset + load) or pushed to another router.

FakeROS stands in for a router reached over SSH: it keeps its configuration as terse lines, answers /export, saves
and loads backups, runs the scripts the box sends (:do {…} on-error, remove [find], add, set) and the safety switch."""
import contextlib
import json
import re
import shutil
import tempfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.forge.models import Repo
from apps.forge.services import git as G
from apps.mikrotik.models import ConfigJob, MikroTik, RouterChange
from apps.mikrotik.services import versions as V

BASE = """/interface bridge add name=bridge1
/interface bridge port add bridge=bridge1 interface=ether2
/interface bridge port add bridge=bridge1 interface=ether3
/ip address add address=192.168.88.1/24 interface=bridge1 network=192.168.88.0
/ip dns set allow-remote-requests=yes servers=1.1.1.1
/ip firewall filter add action=accept chain=input comment="established" connection-state=established,related
/ip firewall filter add action=drop chain=input in-interface=ether1
/ip firewall nat add action=masquerade chain=srcnat out-interface=ether1
/ip service set telnet disabled=yes
/system identity set name={name}
"""


class FakeROS:
    def __init__(self, name="Shop", version="7.16.1", interfaces=("ether1", "ether2", "ether3", "ether4", "ether5")):
        self.version, self.interfaces = version, list(interfaces)
        self.lines = BASE.format(name=name).strip().splitlines()
        self.files, self.scripts, self.schedulers, self.users = {}, {}, set(), {}
        self.history, self.up, self.ran, self.reboots = [], True, [], 0

    # ------------------------------------------------------------ the SSH link
    def export(self):
        return (f"# 2026-12-12 21:{len(self.ran) % 60:02d}:00 by RouterOS {self.version}\n# software id = ABCD-1234\n#\n"
                + "\n".join(self.lines) + "\n")

    def run(self, cmd, timeout=60):
        self.ran.append(cmd)
        if cmd.startswith("/export"):
            return self.export()
        if cmd.startswith("/file print"):
            return ""
        if cmd.startswith("/system routerboard print"):
            return "routerboard: yes\nmodel: RB5009UG+S+\nserial-number: HEX0042\ncurrent-firmware: 7.16.1\n"
        m = re.match(r"/system backup save name=(\S+)", cmd)
        if m:
            self.files[m.group(1) + ".backup"] = json.dumps(self.lines).encode()
            return ""
        m = re.match(r'/file remove "(.+)"', cmd)
        if m:
            self.files.pop(m.group(1), None)
            return ""
        m = re.match(r'/system script remove \[find name="(.+)"\]', cmd)
        if m:
            self.scripts.pop(m.group(1), None)
            return ""
        m = re.match(r'/system script add name="([^"]+)" source="(.*)"$', cmd)
        if m:
            self.scripts[m.group(1)] = m.group(2).replace('\\"', '"')
            return ""
        m = re.match(r'/system script print terse where name="(.+)"', cmd)
        if m:
            return f" 0 name={m.group(1)}\n" if m.group(1) in self.scripts else ""
        m = re.match(r'/system scheduler remove \[find name="(.+)"\]', cmd)
        if m:
            self.schedulers.discard(m.group(1))
            return ""
        m = re.match(r'/system scheduler add name="([^"]+)"', cmd)
        if m:
            self.schedulers.add(m.group(1))
            return ""
        m = re.match(r'/system scheduler print terse where name="(.+)"', cmd)
        if m:
            return f" 0 name={m.group(1)}\n" if m.group(1) in self.schedulers else ""
        m = re.match(r':execute script="/import file-name=(\S+)', cmd)
        if m:
            self.interpret(self.files[m.group(1)].decode())
            return ""
        if cmd.startswith("/log print"):
            return ""
        m = re.match(r"/system script run (\S+)", cmd)
        if m:
            src = self.scripts[m.group(1)]
            b = re.match(r"/system backup load name=(\S+)", src)
            if b:
                self.lines = json.loads(self.files[b.group(1)])
            r = re.search(r"run-after-reset=(\S+)", src)
            if r:
                self.lines = []
                self.interpret(self.files[r.group(1)].decode())
            self.reboots += 1
            self.scripts.pop(m.group(1), None)
            return ""
        return ""

    def interpret(self, script):
        for raw in script.splitlines():
            m = re.match(r":do \{ (.*) \} on-error=\{.*\}$", raw)
            line = m.group(1) if m else raw
            if not line or line.startswith(("#", ":delay")):
                continue
            if line.startswith(":if ("):
                u = re.search(r'/user add name="([^"]+)" password="([^"]*)"', line)
                if u:
                    self.users[u.group(1)] = u.group(2)
                continue
            if line.startswith("/user set") or line.startswith("/ip service set [find"):
                continue
            mm = re.match(r'/system script add name="([^"]+)"', line)
            if mm:
                self.scripts[mm.group(1)] = ""
                continue
            p, verb = V.path_of(line), V.verb_of(line)
            if verb == "remove":
                self.lines = [x for x in self.lines if not (V.path_of(x) == p and V.verb_of(x) == "add")]
            elif verb == "add":
                idx = [i for i, x in enumerate(self.lines) if V.path_of(x) == p]
                self.lines.insert(idx[-1] + 1 if idx else len(self.lines), line)
            elif verb == "set":
                key = line.split("=")[0].rsplit(" ", 1)[0]
                idx = [i for i, x in enumerate(self.lines) if x.split("=")[0].rsplit(" ", 1)[0] == key]
                if idx:
                    self.lines[idx[0]] = line
                else:
                    self.lines.append(line)

    def put(self, name, data):
        self.files[name] = data if isinstance(data, bytes) else data.encode()

    def get(self, name):
        return self.files[name]

    def close(self):
        pass

    # ------------------------------------------------------------ the API side (how changes are sent)
    def api(self):
        return FakeApi(self)

    # ------------------------------------------------------------ helpers for the tests
    def change(self, line, by="admin", action="filter rule added"):
        self.interpret(line)
        self.history.insert(0, {"action": action, "by": by, "time": "dec/12 21:05"})


class FakeRes:
    def __init__(self, ros, path):
        self.ros, self.path = ros, path

    def rows(self):
        r = self.ros
        if self.path == "/system/script":
            return [{"id": f"*s-{n}", "name": n, "source": src} for n, src in r.scripts.items()]
        if self.path == "/system/scheduler":
            return [{"id": f"*c-{n}", "name": n} for n in sorted(r.schedulers)]
        if self.path == "/file":
            return [{"id": f"*f-{n}", "name": n} for n in r.files]
        if self.path == "/log":
            return list(getattr(r, "log", []))
        return []

    def get(self, **q):
        return [x for x in self.rows() if all(x.get(k) == v for k, v in q.items())]

    def add(self, **kw):
        r = self.ros
        r.ran.append(f"api add {self.path} {json.dumps(kw, sort_keys=True)}")
        if self.path == "/system/script":
            r.scripts[kw["name"]] = kw.get("source", "")
        elif self.path == "/system/scheduler":
            r.schedulers.add(kw["name"])
            if kw["name"] == V.RUNNER:                      # the router runs it a second later: here, at once
                r.schedulers.discard(V.RUNNER)
                r.interpret(r.scripts[V.RUN_SCRIPT])

    def remove(self, id):
        r = self.ros
        kind, name = id[1], id[3:]
        {"s": lambda: r.scripts.pop(name, None), "c": lambda: r.schedulers.discard(name),
         "f": lambda: r.files.pop(name, None)}[kind]()

    def call(self, cmd, args=None):
        self.ros.ran.append(f"api call {self.path} {cmd} {json.dumps(args or {}, sort_keys=True)}")
        if self.path == "/system/backup" and cmd == "save":
            self.ros.files[args["name"] + ".backup"] = json.dumps(self.ros.lines).encode()


class FakeApi:
    def __init__(self, ros):
        self.ros = ros

    def get_resource(self, path):
        return FakeRes(self.ros, path)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.data = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.data, True)
        self.s = override_settings(DATA_DIR=__import__("pathlib").Path(self.data))
        self.s.enable()
        self.addCleanup(self.s.disable)
        for k in ("mikrotik", "forge"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        invalidate()
        self.mt = MikroTik.objects.create(name="Shop", host="192.168.88.1", password="pw", status="online",
                                          version="7.16.1", identity="Shop")
        self.fakes = {self.mt.pk: FakeROS("Shop")}
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.object(V, "link", self._link))
        stack.enter_context(mock.patch.object(V, "reachable", lambda mt: self.fakes[mt.pk].up))
        stack.enter_context(mock.patch.object(V.routeros, "api", self._api))
        stack.enter_context(mock.patch.object(V, "history", lambda mt: (list(self.fakes[mt.pk].history),
                                                                         self.fakes[mt.pk].version)))
        stack.enter_context(mock.patch.object(V.time, "sleep", lambda s: None))
        stack.enter_context(mock.patch.object(V, "APPLY_WAIT", 1))

    @contextlib.contextmanager
    def _link(self, mt):
        f = self.fakes[mt.pk]
        if not f.up:
            raise V.VersionError("Cannot reach it over SSH")
        yield f

    @contextlib.contextmanager
    def _api(self, mt, timeout=8):
        f = self.fakes[mt.pk]
        if not f.up:
            raise V.routeros.RouterError(f"No answer from {mt.host}")
        yield f.api()

    @property
    def fake(self):
        return self.fakes[self.mt.pk]

    def repo(self, mt=None):
        mt = MikroTik.objects.get(pk=(mt or self.mt).pk)
        return Repo.objects.get(name=mt.versions["repo"])

    def head(self, mt=None):
        r = self.repo(mt)
        return G.log(r, r.default_branch, 1)[0]


class ExportTests(TestCase):
    def test_normalize_drops_the_date_wrapping_volatile_and_classic_format(self):
        t = ("# 2026-12-12 21:00:00 by RouterOS 7.16.1\r\n# software id = ABCD\r\n/ip firewall filter\r\n"
             "add action=accept chain=input comment=\\\r\n    \"long one\"\r\n/ip hotspot user\r\nadd name=48213977 comment=\"EHS:abc 1 hour\"\r\n"
             "add name=staff password=x\r\n/ip firewall address-list add address=1.2.3.4 list=x comment=\"EHS Shield\"\r\n")
        n = V.normalize(t)
        self.assertEqual(n, '# RouterOS 7.16.1\n# software id = ABCD\n/ip firewall filter add action=accept chain=input '
                            'comment="long one"\n/ip hotspot user add name=staff password=x\n')
        self.assertEqual(list(V.sections(n)), ["/ip firewall filter", "/ip hotspot user"])

    def test_summary_and_plan(self):
        a = V.normalize(BASE.format(name="A"))
        b = a.replace("servers=1.1.1.1", "servers=8.8.8.8") + "/ip firewall filter add action=drop chain=forward\n"
        s = V.summary(a, b)
        self.assertEqual([(x["label"], x["added"], x["removed"]) for x in s], [("DNS", 1, 1), ("firewall rules", 1, 0)])
        self.assertEqual(V.summary_text(s), "DNS +1 −1, firewall rules +1")
        script, touched = V.plan(a, b)
        self.assertEqual(touched, ["/ip dns", "/ip firewall filter"])
        self.assertIn(':do { /ip firewall filter remove [find dynamic=no] } on-error=', script)
        self.assertIn("/ip dns set allow-remote-requests=yes servers=8.8.8.8", script)
        self.assertNotIn("/ip address", script)
        self.assertEqual(V.plan(a, a), ("", []))
        # pushing to another router never sends what makes a router itself
        self.assertNotIn("/system identity", V.plan(V.normalize(BASE.format(name="B")), a, skip_own=True)[0])

    def test_interfaces(self):
        t = V.normalize(BASE.format(name="A"))
        self.assertEqual(V.interfaces_in(t), ["bridge1", "ether1", "ether2", "ether3"])
        r = V.rename_interfaces(t, {"ether1": "ether5", "ether2": "sfp1"})
        self.assertIn("in-interface=ether5", r)
        self.assertIn("out-interface=ether5", r)
        self.assertIn("bridge=bridge1 interface=sfp1", r)
        self.assertNotIn("ether1", r)


class CaptureTests(Base):
    def test_first_version_then_only_real_changes(self):
        r = V.capture(self.mt, by="admin")
        self.assertTrue(r["sha"])
        repo = self.repo()
        self.assertTrue(repo.is_config)
        self.assertEqual(repo.name, "mikrotik-shop")
        files = {t["path"] for t in G.tree(repo, "main")} | {t["path"] for t in G.tree(repo, "main", "sections")}
        self.assertTrue({"export.rsc", "router.json", "router.backup", "README.md", "sections/ip-firewall-filter.rsc"} <= files)
        meta = json.loads(G.blob(repo, "main", "router.json")[0])
        self.assertEqual((meta["serial_number"], meta["version"]), ("HEX0042", "7.16.1"))
        self.assertEqual(self.head()["subject"], "First version")
        self.assertIsNone(V.capture(self.mt)["sha"])                     # only the date line differs: no version
        self.assertEqual(len(G.log(repo, "main")), 1)
        self.fake.files.clear()
        self.assertEqual([f for f in self.fake.files if f.endswith(".backup")], [])   # the router keeps no copy

    def test_watch_records_changes_made_elsewhere_with_who_and_what(self):
        V.watch(self.mt)                                                # the first version
        self.mt.refresh_from_db()
        self.assertIsNone(V.watch(self.mt))                             # nothing moved: not even an export
        exports = sum(c.startswith("/export") for c in self.fake.ran)
        self.fake.change("/ip firewall filter add action=drop chain=input src-address=203.0.113.9", by="admin")
        self.mt.refresh_from_db()
        res = V.watch(self.mt)
        self.assertTrue(res["sha"])
        h = self.head()
        self.assertEqual(h["subject"], "Changed on the router by admin — firewall rules +1")
        self.assertIn("• filter rule added — admin (dec/12 21:05)", h["body"])
        self.assertEqual(sum(c.startswith("/export") for c in self.fake.ran), exports + 1)
        from apps.monitoring.models import Alert
        self.assertTrue(Alert.objects.filter(title__contains="configuration changed on the router").exists())

    def test_routeros_update_is_tagged(self):
        V.watch(self.mt)
        self.fake.version = "7.17"
        self.mt.refresh_from_db()
        V.watch(self.mt)
        self.assertEqual(self.head()["subject"], "RouterOS updated 7.16.1 → 7.17")
        self.assertIn("routeros-7.17", [t["name"] for t in G.tags(self.repo())])
        self.assertEqual(V.listing(self.mt)[1][0]["tags"], ["routeros-7.17"])     # shown on that version

    def test_a_menu_that_goes_away_takes_its_file_with_it(self):
        V.capture(self.mt)
        self.fake.lines = [x for x in self.fake.lines if not x.startswith("/ip firewall nat")]
        self.assertTrue(V.capture(self.mt)["sha"])
        self.assertNotIn("sections/ip-firewall-nat.rsc", {t["path"] for t in G.tree(self.repo(), "main", "sections")})

    def test_voucher_copies_never_make_a_version(self):
        V.capture(self.mt)
        self.fake.interpret('/ip hotspot user add name=48213977 profile=default comment="EHS:abc 1 hour"')
        self.assertIsNone(V.capture(self.mt)["sha"])

    def test_ssh_refused_is_said_plainly_and_retried_later(self):
        self.fake.up = False
        self.fake.history = [{"action": "x", "by": "a", "time": ""}]
        res = V.watch(self.mt)
        self.assertIn("error", res)
        self.mt.refresh_from_db()
        self.assertIn("Cannot reach", self.mt.versions["error"])
        self.assertIsNone(V.watch(self.mt))                             # not again for ten minutes

    @override_settings(CELERY_TASK_ALWAYS_EAGER=False)
    def test_a_change_by_the_box_is_recorded_with_who_asked(self):
        with mock.patch("apps.mikrotik.tasks.capture_config.apply_async") as later, \
                self.captureOnCommitCallbacks(execute=True):
            RouterChange.objects.create(router=self.mt, key="x", title="Close the API to the internet", by="fatou")
        args = later.call_args.kwargs["args"]
        self.assertEqual(args[1:], ["Close the API to the internet (by the box, asked by fatou)", "fatou"])


class PutBackTests(Base):
    def versions(self):
        V.capture(self.mt, by="admin")
        first = self.head()["sha"]
        self.fake.change("/ip firewall filter add action=drop chain=input src-address=203.0.113.9")
        self.fake.interpret("/ip dns set allow-remote-requests=yes servers=9.9.9.9")
        self.mt.refresh_from_db()
        V.capture(self.mt, reason="Changed")
        return first

    def job(self, sha, mode="apply", mt=None, **kw):
        mt = mt or self.mt
        return ConfigJob.objects.create(router=mt, repo=self.repo().name, sha=sha, mode=mode, by="admin", **kw)

    def test_apply_puts_back_only_what_differs_and_switches_the_safety_off(self):
        first = self.versions()
        want = list(self.fake.lines)
        want = [x for x in want if "203.0.113.9" not in x]
        job = V.run(self.job(first))
        self.assertEqual(job.state, "done", job.log)
        self.assertNotIn("203.0.113.9", "\n".join(self.fake.lines))
        self.assertIn("servers=1.1.1.1", "\n".join(self.fake.lines))
        self.assertEqual(self.fake.schedulers, set())                   # the safety switch is off
        self.assertNotIn("ehs-apply-done", self.fake.scripts)
        self.assertEqual([f for f in self.fake.files if f.startswith("ehs-")], [])
        safety = json.loads(next(c for c in self.fake.ran if c.startswith("api add /system/scheduler") and "ehs-safety" in c).split(" ", 3)[3])
        self.assertEqual((safety["interval"], safety["policy"]), ("5m", V.POL))
        self.assertIn('/system backup load name=ehs-before.backup password=""', safety["on-event"])
        self.assertTrue(any('api call /system/backup save {"dont-encrypt": "yes", "name": "ehs-before"}' == c for c in self.fake.ran))
        self.assertFalse(any(c.startswith((":execute", "/import")) for c in self.fake.ran))     # no SSH, no SFTP upload
        self.assertNotIn("ehs-apply", self.fake.scripts)
        self.assertTrue(self.head()["subject"].startswith(f"Put back version {first[:8]} — DNS +1 −1, firewall rules"))
        subjects = [c["subject"] for c in G.log(self.repo(), "main")]
        self.assertEqual(len(subjects), 3)                               # first, changed, put back (nothing new before)
        self.assertEqual(self.fake.reboots, 0)

    def test_cut_off_after_the_change_the_safety_switch_puts_it_back(self):
        first = self.versions()
        orig = self.fake.interpret

        def cut(script):                                                # the change takes the router off the network
            orig(script)
            self.fake.up = False
        self.fake.interpret = cut
        job = V.run(self.job(first))
        self.assertEqual(job.state, "watching")
        self.assertIn("safety switch puts the old configuration back", job.log)
        self.fake.up = True                                             # … 5 minutes later the router fired it:
        self.fake.schedulers.clear()
        self.fake.interpret = orig
        ConfigJob.objects.filter(pk=job.pk).update(updated=job.updated)
        job = V.follow_up(ConfigJob.objects.get(pk=job.pk))
        self.assertEqual(job.state, "reverted")
        self.assertIn("Safety switch put the configuration back", self.head()["subject"])

    def test_exact_from_the_routers_own_backup(self):
        first = self.versions()
        job = V.run(self.job(first, "exact"))
        self.assertEqual(job.state, "done", job.log)
        self.assertEqual(self.fake.reboots, 1)
        self.assertNotIn("203.0.113.9", "\n".join(self.fake.lines))

    def test_reset_and_load_keeps_the_box_able_to_reach_it(self):
        first = self.versions()
        job = V.run(self.job(first, "load"))
        self.assertEqual(job.state, "done", job.log)
        self.assertEqual(self.fake.reboots, 1)
        self.assertEqual(self.fake.users, {"easyhotspot": "pw"})
        self.assertIn("/system identity set name=Shop", self.fake.lines)
        self.assertNotIn("203.0.113.9", "\n".join(self.fake.lines))
        self.assertIn(":delay 15s", job.script)

    def test_push_to_another_router_with_interface_names(self):
        V.capture(self.mt, by="admin")
        self.fake.change("/ip firewall filter add action=drop chain=forward in-interface=ether1 comment=\"no guests\"")
        V.capture(self.mt, reason="More rules")
        sha = self.head()["sha"]
        other = MikroTik.objects.create(name="Branch", host="192.168.89.1", password="pw2", status="online", version="7.16.1")
        self.fakes[other.pk] = FakeROS("Branch", interfaces=("sfp1", "ether2", "ether3"))
        job = V.run(self.job(sha, mt=other, source=self.mt, sections=["/ip firewall filter", "/ip firewall nat"],
                             mapping={"ether1": "sfp1"}))
        self.assertEqual(job.state, "done", job.log)
        lines = "\n".join(self.fakes[other.pk].lines)
        self.assertIn('/ip firewall filter add action=drop chain=forward in-interface=sfp1 comment="no guests"', lines)
        self.assertIn("/ip firewall nat add action=masquerade chain=srcnat out-interface=sfp1", lines)
        self.assertIn("/system identity set name=Branch", lines)       # still itself
        self.assertIn("Pushed version", self.head(other)["subject"])
        with self.assertRaisesRegex(Exception, "same router"):
            V._exact(self.job(sha, "exact", mt=other, source=self.mt), other, "", "x")

    def test_a_router_that_refuses_says_which_rights_are_missing(self):
        first = self.versions()
        with mock.patch.object(FakeRes, "add", side_effect=Exception('Error "not enough permissions (9)" executing command')):
            job = V.run(self.job(first))
        self.assertEqual(job.state, "failed")
        self.assertIn("not enough permissions (9). The box's login needs the read, write, test, reboot, sensitive and ftp rights", job.log)
        self.assertEqual(self.fake.schedulers, set())                          # nothing half-armed

    def test_sftp_refused_is_said_plainly(self):
        ln = V.SSHLink.__new__(V.SSHLink)
        ln.mt, ln._sftp, ln.cli = self.mt, None, mock.Mock(**{"open_sftp.side_effect": Exception("Channel closed.")})
        with self.assertRaisesRegex(V.VersionError, "refused to exchange files over SFTP .Channel closed.*ftp right"):
            ln.put("x", b"y")

    def test_a_router_busy_with_another_job(self):
        first = self.versions()
        V._lock(self.mt)
        job = V.run(self.job(first))
        self.assertEqual(job.state, "failed")
        self.assertIn("try again in a minute", job.log)


class PageTests(Base):
    def setUp(self):
        super().setUp()
        self.admin = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(self.admin)
        self.url = f"/mikrotik/{self.mt.pk}/versions/"
        p = mock.patch.object(V, "start", lambda job: V.run(job))
        p.start()
        self.addCleanup(p.stop)

    def two(self):
        V.capture(self.mt, by="admin")
        a = self.head()["sha"]
        self.fake.change("/ip firewall filter add action=drop chain=forward in-interface=ether1")
        self.mt.refresh_from_db()
        V.capture(self.mt, reason="Changed on the router by admin")
        return a, self.head()["sha"]

    def test_page_record_compare_and_download(self):
        r = self.client.get(self.url)
        self.assertContains(r, "No version yet")
        self.assertContains(r, 'href="/mikrotik/%s/versions/"' % self.mt.pk)          # the tab
        self.client.post(self.url, {"action": "snapshot"})
        self.assertEqual(self.head()["author"], "boss")
        a = self.head()["sha"]
        self.fake.change("/ip firewall filter add action=drop chain=forward in-interface=ether1")
        self.mt.refresh_from_db()
        V.capture(self.mt, reason="Changed on the router by admin")
        b = self.head()["sha"]
        page = self.client.get(self.url)
        self.assertContains(page, "Changed on the router by admin")
        self.assertContains(page, "cv-chip bk")                          # each version carries the router's backup
        c = self.client.get(self.url, {"format": "compare", "a": a, "b": b}).json()
        self.assertEqual([(x["label"], x["added"]) for x in c["summary"]], [("firewall rules", 1)])
        self.assertIn("+/ip firewall filter add action=drop chain=forward", c["patch"])
        now = self.client.get(self.url, {"format": "compare", "a": b, "b": "now"}).json()
        self.assertTrue(now["same"])
        rsc = self.client.get(f"{self.url}{b}.rsc")
        self.assertEqual(rsc["Content-Disposition"], f'attachment; filename="shop-{b[:8]}.rsc"')
        self.assertIn(b"chain=forward", rsc.content)
        self.assertEqual(self.client.get(f"{self.url}latest.backup").status_code, 200)
        z = self.client.get(f"{self.url}{a}.zip")
        self.assertEqual(z.content[:2], b"PK")
        bundle = self.client.get(f"{self.url}history.bundle")
        self.assertTrue(bundle.content.startswith(b"# v2 git bundle") or bundle.content.startswith(b"# v3 git bundle"))
        self.client.post(self.url, {"action": "good", "sha": a})
        self.assertContains(self.client.get(self.url), "known good")
        keys = re.findall(r'data-live="([^"]+)"', page.content.decode())
        live = self.client.get(self.url, HTTP_X_EHS_LIVE=",".join(keys)).content.decode()
        self.assertEqual(sorted(set(re.findall(r'data-live="([^"]+)"', live))), sorted(set(keys)))

    def test_put_back_from_the_page(self):
        a, b = self.two()
        r = self.client.post(self.url, {"action": "preview", "sha": a, "mode": "apply"}, HTTP_X_REQUESTED_WITH="fetch").json()
        self.assertEqual([t["label"] for t in r["touched"]], ["firewall rules"])
        self.assertIn("remove [find dynamic=no]", r["script"])
        bad = self.client.post(self.url, {"action": "rollback", "sha": a, "mode": "load"}, HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(bad.status_code, 400)                          # a restart must be typed for
        r = self.client.post(self.url, {"action": "rollback", "sha": a, "mode": "apply"}, HTTP_X_REQUESTED_WITH="fetch").json()
        job = ConfigJob.objects.get(pk=r["jobs"][0]["id"])
        self.assertEqual((job.state, job.by), ("done", "boss"))
        self.assertNotIn("chain=forward", "\n".join(self.fake.lines))
        j = self.client.get(self.url, {"format": "job", "id": job.pk}).json()
        self.assertEqual(j["state"], "done")
        self.assertContains(self.client.get(self.url), "Put back")

    def test_push_with_mapping_from_the_page(self):
        a, b = self.two()
        other = MikroTik.objects.create(name="Branch", host="192.168.89.1", password="pw2", status="online")
        self.fakes[other.pk] = FakeROS("Branch", interfaces=("sfp1", "ether2"))
        with mock.patch.object(V, "router_interfaces", lambda mt: self.fakes[mt.pk].interfaces):
            p = self.client.get(self.url, {"format": "push", "sha": b, "target": other.pk}).json()
        self.assertEqual(p["missing"], ["ether1", "ether3"])            # bridge1 is made by the configuration itself
        menus = {m["path"]: m for m in p["menus"]}
        self.assertTrue(menus["/ip firewall filter"]["share"])
        self.assertTrue(menus["/system identity"]["own"])
        data = {"action": "push", "sha": b, "targets": [str(other.pk)], "mode": "apply",
                "sections": ["/ip firewall filter"], "mapping": json.dumps({str(other.pk): {"ether1": "sfp1"}})}
        prev = self.client.post(self.url, {**data, "action": "preview"}, HTTP_X_REQUESTED_WITH="fetch").json()
        self.assertIn("in-interface=sfp1", prev["script"])
        self.assertNotIn("/ip firewall nat", prev["script"])
        r = self.client.post(self.url, data, HTTP_X_REQUESTED_WITH="fetch").json()
        self.assertEqual(r["jobs"][0]["router"], "Branch")
        self.assertIn("chain=forward in-interface=sfp1", "\n".join(self.fakes[other.pk].lines))
        self.assertContains(self.client.get(self.url), "Pushed")

    def test_only_admins_change_or_download(self):
        a, b = self.two()
        from apps.core.models import UserProfile
        u = get_user_model().objects.create_user("op", password="pass12345")
        UserProfile.objects.filter(user=u).update(role="operator")
        self.client.force_login(u)
        r = self.client.post(self.url, {"action": "rollback", "sha": a}, HTTP_X_REQUESTED_WITH="fetch")
        self.assertIn(r.status_code, (302, 403))
        self.assertIn(self.client.get(f"{self.url}{a}.rsc").status_code, (302, 403, 404))
        self.assertEqual(ConfigJob.objects.count(), 0)

    def test_router_list_shows_the_versions(self):
        self.two()
        self.assertContains(self.client.get("/mikrotik/"), "2 versions")


class TerminalTests(Base):
    def test_ehs_mikrotik(self):
        from io import StringIO

        from django.core.management import call_command
        out = StringIO()
        call_command("ehs", "mikrotik", "snapshot", "shop", stdout=out)
        self.assertIn("recorded", out.getvalue())
        first = self.head()["sha"]
        self.fake.change("/ip firewall filter add action=drop chain=forward")
        out = StringIO()
        call_command("ehs", "mikrotik", "diff", "Shop", first, stdout=out)
        self.assertIn("+/ip firewall filter add action=drop chain=forward", out.getvalue())
        out = StringIO()
        call_command("ehs", "mikrotik", "rollback", "Shop", first[:8], stdout=out)
        self.assertIn("Done", out.getvalue())
        self.assertNotIn("chain=forward", "\n".join(self.fake.lines))
        out = StringIO()
        call_command("ehs", "mikrotik", "versions", "Shop", stdout=out)
        self.assertIn("Put back version", out.getvalue())
        out = StringIO()
        call_command("ehs", "mikrotik", stdout=out)
        self.assertRegex(out.getvalue(), r"Shop .* on +\d+ versions")
