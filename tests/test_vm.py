"""Virtual machines: what QEMU is started with, what is refused, the networks and firewall, making / going back /
backups / rescue through the pages, who may see a screen, and the clock that looks after them. QEMU itself is not
started here."""
import json
import re
import shutil
import tempfile
import time
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from agent import client
from agent import vm as V
from agent.core import Agent, RecordingRunner
from apps.core.models import ApplianceSettings, ApplyRecord, Module, UserProfile
from apps.core.modules import invalidate
from apps.vm import tasks
from apps.vm.models import Vm, VmBackup, VmFile, VmNetwork, VmPort, VmSettings, VmSnapshot
from apps.vm.services import catalog, host, machines, net
from apps.vm.services.host import VmError

U = get_user_model()
GOOD = {"arch": "x86_64", "cpu": "Test CPU", "cores": 8, "virt_flag": True, "vendor": "intel", "kvm": True, "emulate": False, "inside": "",
        "mem_mb": 16000, "mem_free_mb": 12000, "disk_free": 200 * 1024 ** 3, "disk_total": 400 * 1024 ** 3, "root": "/var/lib/ehs-vm",
        "backups": "/var/lib/ehs-vm/backups", "qemu": "10.0.2", "installed": True, "vhost": True, "uefi": True, "secure": True, "tpm": True}
SPEC = {"name": "shop", "slot": 3, "os": "linux", "memory_mb": 2048, "cores": 2, "disks": [{"gb": 20}], "nics": [{"mac": "52:54:00:aa:bb:01", "bridge": "vmn1"}]}
FACTS = {"kvm": True, "vhost": True, "direct": True, "iso": "/var/lib/ehs-vm/iso"}


class CommandLineTests(SimpleTestCase):
    def line(self, **kw):
        return " ".join(V.argv(V.clean({**SPEC, **kw}), "/h", FACTS))

    def test_linux(self):
        a = self.line()
        for part in ("accel=kvm", "-cpu host", "-m 2048M", "virtio-blk-pci,drive=disk0", "ifname=vmt3n0", "vhost=on", "-vnc 127.0.0.1:3,websocket=5703,password-secret=vnc0",
                     "-sandbox on", "i6300esb", "org.qemu.guest_agent.0"):
            self.assertIn(part, a)
        self.assertNotIn("0.0.0.0", a)

    def test_windows_without_drivers_with_chip(self):
        a = self.line(os="windows", firmware="secure", tpm=True, fast=False, isos=["win11.iso", "virtio-win.iso"], boot_cd=True)
        for part in ("smm=on", "OVMF_CODE_4M.ms.fd", "tpm-crb", "ide-hd,bus=ide.0", "ide-cd,bus=ide.1,drive=cd0,bootindex=1", "ide-cd,bus=ide.2,drive=cd1", "e1000e", "hv_time"):
            self.assertIn(part, a)

    def test_rescue_starts_alone(self):
        a = self.line(rescue=True)
        self.assertIn("node-name=rescue", a)
        self.assertNotIn("disk0.qcow2", a, "two disks from one image have the same ids: plugged in later")

    def test_the_service(self):
        t = V.unit_text(V.clean(SPEC), "/var/lib/ehs-vm/m/shop", FACTS, ["/var/lib/ehs-vm/m/shop"])
        for part in ("User=ehs-vm", "Slice=system-ehsvm.slice", "Restart=on-failure", "ProtectSystem=strict", "NoNewPrivileges=yes", "ip link set vmt3n0 master vmn1 up",
                     "vmstop.py /run/ehs-vm/shop/ops"):
            self.assertIn(part, t)
        self.assertEqual(V._q('a"b%c$d'), '"a\\"b%%c$$d"')

    def test_refused(self):
        for bad in ({"name": "../x"}, {"name": "new"}, {"slot": 0}, {"memory_mb": 1}, {"cores": 200}, {"disks": []}, {"isos": ["../../etc/x.iso"]}, {"isos": ["a,b.iso"]},
                    {"nics": [{"mac": "52:54:00:aa:bb:01", "bridge": "a b"}]}, {"nics": [{"mac": "aa:54:00:aa:bb:01", "bridge": "vmn1"}]}):
            with self.assertRaises(ValueError, msg=bad):
                V.clean({**SPEC, **bad})

    def test_first_start(self):
        doc = json.loads(V.cloud_config({"user": "awa", "password": "x" * 9, "hash": "$6$h", "recipe": "docker", "script": "echo hi"}).split("\n", 1)[1])
        self.assertEqual(doc["users"][0]["passwd"], "$6$h")
        self.assertIn("docker.io", doc["packages"])
        self.assertNotIn("x" * 9, json.dumps(doc), "the password itself is never written")
        for bad in ({"user": "root", "password": "x"}, {"user": "a b", "password": "x"}, {"user": "awa"}, {"user": "awa", "ssh_keys": "not a key"}):
            with self.assertRaises(ValueError):
                V.cloud_config(bad)


class AgentTests(SimpleTestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.r = RecordingRunner()
        self.a = Agent(runner=self.r, state_file=self.tmp / "s.json")

    def test_a_machine_from_an_image(self):
        self.a.cmd_vm_create("shop", SPEC, image="debian-13.qcow2", login={"user": "awa", "password": "Sunu-Gaal-7"})
        cmds = [" ".join(c) if isinstance(c, list) else c for c in self.r.commands]
        self.assertTrue(any(c.startswith("qemu-img convert") and "debian-13.qcow2" in c for c in cmds))
        self.assertTrue(any("genisoimage" in c for c in cmds))
        self.assertFalse(any("Sunu-Gaal-7" in c for c in cmds), "no password on a command line")
        self.assertIn("/etc/systemd/system/ehs-vm-shop.service", self.r.files)

    def test_downloads(self):
        for url in ("file:///etc/shadow", "https://a.b/x y", "https://u:p@a.b/x.iso", ""):
            with self.assertRaises(ValueError, msg=url):
                self.a.cmd_vm_fetch("a.iso", url)
        for f in ("../a.iso", "a.sh", "A.iso"):
            with self.assertRaises(ValueError):
                self.a.cmd_vm_fetch(f, "https://a.b/x.iso")

    def test_an_image_that_names_other_files_is_refused(self):
        for info in ({"format": "qcow2", "backing-filename": "/etc/shadow"}, {"format": "qcow2", "format-specific": {"data": {"data-file": "/dev/sda"}}},
                     {"format": "vmdk", "format-specific": {"data": {"extents": [{}, {}]}}}, {"format": "luks"}):
            self.r.run = lambda c, info=info, **k: (0, json.dumps(info), "")
            with self.assertRaises(RuntimeError, msg=info):
                V._take(self.a, "/x/vm-uploads/a.part", "a.qcow2")

    def test_paths(self):
        with self.assertRaises(ValueError):
            self.a.cmd_vm_import("/etc/shadow", "a.iso")
        with self.assertRaises(ValueError):
            self.a.cmd_vm_import("/d/vm-uploads/../../etc/aaaaaaaaaaaaaaaaaaaa.part", "a.iso")
        for p in ("/etc", "/mnt/../etc/x", "relative", "/mnt/a;b"):
            with self.assertRaises(ValueError):
                self.a.cmd_vm_settings(root=p)
        for item in ("../m/shop", "shop", "shop.20261226-101010/../../m"):
            with self.assertRaises(ValueError):
                self.a.cmd_vm_trash("empty", item=item)

    def test_queues(self):
        from agent.core import OWN_LOCK
        f = OWN_LOCK["vm_power"]
        self.assertEqual(f({"name": "a", "action": "stop"}), OWN_LOCK["vm_backup"]({"name": "a"}))
        self.assertNotEqual(f({"name": "a", "action": "kill"}), f({"name": "a", "action": "stop"}), "the plug never waits behind a slow shutdown")
        self.assertNotEqual(OWN_LOCK["vm_backup"]({"name": "a"}), OWN_LOCK["vm_backup"]({"name": "b"}))


class HostTests(SimpleTestCase):
    def test_why_not(self):
        self.assertTrue(host.verdict(GOOD)["ok"])
        for kw, word in (({"kvm": False}, "KVM"), ({"kvm": False, "virt_flag": False}, "VT-x"), ({"kvm": False, "virt_flag": False, "vendor": "amd"}, "SVM"),
                         ({"kvm": False, "virt_flag": False, "inside": "vmware"}, "nested"), ({"mem_mb": 2000}, "memory"), ({"cores": 1}, "core"),
                         ({"disk_free": 10 ** 9}, "disk"), ({"arch": "aarch64"}, "64-bit")):
            v = host.verdict({**GOOD, **kw})
            self.assertFalse(v["ok"], kw)
            self.assertIn(word, v["why"])
        self.assertFalse(host.verdict({"error": "no agent"})["ok"])


class Boot(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        Module.objects.update_or_create(key="vm", defaults={"enabled": True})
        invalidate()
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        over = override_settings(DATA_DIR=self.tmp, CELERY_TASK_ALWAYS_EAGER=True)
        over.enable()
        self.addCleanup(over.disable)
        VmSettings.objects.update_or_create(defaults={"installed": True, "version": "10.0.2"})
        from apps.network.models import Network, WanLink
        WanLink.objects.create(name="fibre", iface="eth0")
        Network.objects.create(name="office", iface="eth1", cidr="10.77.0.1/24", zone="lan", dhcp_enabled=False)
        Network.objects.create(name="hotspot", iface="br-hs", cidr="172.16.0.1/16", zone="hotspot", dhcp_enabled=False)
        self.boss = U.objects.create_user("boss", password="pw-boss-123")
        UserProfile.objects.update_or_create(user=self.boss, defaults={"role": "superadmin"})
        self.client.force_login(self.boss)
        self.calls, self.power, self.broken = [], {}, {}
        p = mock.patch("apps.vm.services.host.agent.call", side_effect=self.agent)
        p.start()
        self.addCleanup(p.stop)

        from apps.core.services.apply import apply_config
        self.assertEqual(apply_config(safe=False).status, "confirmed")

    def agent(self, cmd, timeout=0, **a):
        self.calls.append((cmd, a))
        if cmd in self.broken:
            raise client.AgentError(self.broken[cmd])
        if cmd == "vm_check":
            return dict(GOOD)
        if cmd == "vm_state":
            return {"machines": {n: self.power.get(n, {"power": "off"}) for n in a["names"]}, "mem_mb": 16000, "mem_free_mb": 12000, "reserve_mb": 2000, "uptime": 9999}
        if cmd == "vm_create":
            return {"spec": V.clean(a["spec"])}
        if cmd == "vm_power" and a["action"] in ("start", "stop", "kill", "restart"):
            self.power[a["name"]] = {"power": "running" if a["action"] in ("start", "restart") else "off", "since": 10}
        if cmd == "vm_backup":
            return {"bytes": 5000, "quiet": True, "spec": V.clean({**SPEC, "name": a["name"]})}
        if cmd == "vm_restore":
            return {"spec": a["spec"], "old": "x"}
        return {"vm_fetch": {"bytes": 3 * 10 ** 8, "gb": 3}, "vm_import": {"bytes": 1000, "gb": 4}, "vm_agent": {"ok": True, "ips": ["10.0.0.5"], "os": "Debian 13"},
                "vm_drill": {"ok": True, "how": "agent", "seconds": 31, "png": "iVBORw0KGgo="}, "vm_snap": {"memory": True}, "vm_trash": {"items": []},
                "vm_screen": {"png": "iVBORw0KGgo=", "password": "abcd1234"}, "vm_rescue": {"ok": True, "open": False, "notes": ["/dev/sda1 (ext4): repaired"]},
                "vm_disk": {"disks": [{"gb": 40}]}, "vm_settings": {"root": a.get("root"), "backups": a.get("backups")}}.get(cmd, {})

    def did(self, cmd):
        return [a for c, a in self.calls if c == cmd]

    def make(self, **kw):
        d = {"title": "Shop server", "system": "debian13", "size": "small", "user": "awa", "password": "Sunu-Gaal-7", "password2": "Sunu-Gaal-7", "autostart": "1",
             "where": str(VmNetwork.objects.first().pk) if VmNetwork.objects.exists() else ""}
        if not VmNetwork.objects.exists():
            from apps.core.services.apply import apply_config
            net.first_networks()
            apply_config(safe=False)
        d["where"] = d["where"] or str(VmNetwork.objects.get(kind="office").pk)
        r = self.client.post("/vm/new/", {**d, **kw})
        return r, Vm.objects.order_by("-created").first()


class PageTests(Boot):
    def test_all_pages_open(self):
        _, vm = self.make()
        machines.snap(vm, "Before the update")
        machines.backup(vm)
        for u in ("/vm/", "/vm/new/", "/vm/media/", "/vm/networks/", "/vm/backups/", "/vm/settings/", f"/vm/m/{vm.name}/", f"/vm/m/{vm.name}/console/", "/vm/live.json",
                  f"/vm/live.json?m={vm.name}", "/vm/media/live.json", f"/vm/m/{vm.name}/logs.json"):
            self.assertEqual(self.client.get(u).status_code, 200, u)
        self.assertEqual(self.client.get(f"/vm/m/{vm.name}/screen.png")["Content-Type"], "image/png")

    def test_only_administrators(self):
        _, vm = self.make()
        for role in ("operator", "dev", "cctv", "files"):
            u = U.objects.create_user(role, password="pw-12345678")
            UserProfile.objects.update_or_create(user=u, defaults={"role": role})
            c = self.client_class()
            c.force_login(u)
            for path in ("/vm/", f"/vm/m/{vm.name}/", f"/vm/m/{vm.name}/screen.png"):
                self.assertNotEqual(c.get(path).status_code, 200, f"{role} {path}")
            self.assertEqual(c.get("/vm/ws-auth/", HTTP_X_ORIGINAL_URI=f"/vm/ws/{vm.name}").status_code, 401)
        self.assertEqual(self.client_class().get("/vm/ws-auth/", HTTP_X_ORIGINAL_URI=f"/vm/ws/{vm.name}").status_code, 401)
        r = self.client.get("/vm/ws-auth/", HTTP_X_ORIGINAL_URI=f"/vm/ws/{vm.name}")
        self.assertEqual((r.status_code, r["X-VM-Port"]), (204, str(5700 + vm.slot)))
        for uri in ("/vm/ws/other", "/vm/ws/../x", ""):
            self.assertIn(self.client.get("/vm/ws-auth/", HTTP_X_ORIGINAL_URI=uri).status_code, (401, 403))

    def test_the_module_goes_on_only_where_it_can(self):
        Module.objects.filter(key="vm").update(enabled=False)
        invalidate()
        with mock.patch("apps.vm.services.host.check", return_value={**GOOD, "kvm": False, "virt_flag": False}):
            r = self.client.post("/system/modules/", {"single": "vm", "enabled": "1"}, follow=True)
            self.assertContains(r, "Intel VT-x")
            self.assertFalse(Module.objects.get(key="vm").enabled)
        self.client.post("/system/modules/", {"single": "vm", "enabled": "1"})
        self.assertTrue(Module.objects.get(key="vm").enabled)


class MakingTests(Boot):
    def test_a_linux_from_start_to_finish(self):
        r, vm = self.make()
        self.assertRedirects(r, "/vm/m/shop-server/", fetch_redirect_response=False)
        vm.refresh_from_db()
        self.assertTrue(vm.made and vm.wanted)
        self.assertEqual((vm.busy, vm.last_error, vm.person), ("", "", "awa"))
        self.assertEqual(self.did("vm_fetch")[0]["sums"], catalog.BY_KEY["debian13"]["sums"])
        c = self.did("vm_create")[0]
        self.assertEqual((c["image"], c["login"]["user"]), ("debian-13.qcow2", "awa"))
        self.assertEqual(self.did("vm_power")[-1]["action"], "start")
        self.assertEqual(ApplyRecord.objects.count() > 0, True)
        dump = json.dumps(list(Vm.objects.values_list("title", "note", "rescue"))) + json.dumps([e.text for e in vm.events.all()])
        self.assertNotIn("Sunu-Gaal-7", dump)
        self.make(title="Second")
        self.assertEqual(len(self.did("vm_fetch")), 1, "a system is downloaded once")

    def test_bad_wishes(self):
        for kw, word in (({"password2": "other"}, "not the same"), ({"password": "short", "password2": "short"}, "8 signs"), ({"password": "", "password2": ""}, "password"),
                         ({"user": "root"}, "not root"), ({"title": ""}, "name"), ({"size": "own", "memory_mb": "999999", "cores": "1", "gb": "10"}, "memory"),
                         ({"size": "own", "memory_mb": "1024", "cores": "99", "gb": "10"}, "cores"), ({"system": "windows"}, "disc"), ({"system": "x"}, "starts from"),
                         ({"where": "lan:eth1"}, "bridge"), ({"where": "nothing"}, "networks")):
            r, _ = self.make(**kw)
            self.assertContains(r, word, msg_prefix=str(kw))
        self.assertEqual(Vm.objects.count(), 0)

    def test_windows_and_a_copy(self):
        VmFile.objects.create(file="win11.iso", title="Windows 11", kind="iso", status="ready")
        VmFile.objects.create(file="virtio-win.iso", title="Drivers", key="virtio", kind="iso", status="ready")
        _, w = self.make(title="Accounts", system="windows", iso="win11.iso")
        self.assertEqual((w.os, w.firmware, w.tpm, w.fast, w.isos, w.boot_cd, w.disk_gb), ("windows", "secure", True, False, ["win11.iso", "virtio-win.iso"], True, 64))
        r, _ = self.make(title="Copy", system="copy", copy_of=w.name)
        self.assertContains(r, "Shut Accounts down first")
        machines.turn(w, "stop")
        _, c = self.make(title="Copy", system="copy", copy_of=w.name)
        self.assertEqual((c.os, self.did("vm_create")[-1]["copy_of"], c.wanted), ("windows", w.name, False))
        self.assertNotEqual(c.nics.first().mac, w.nics.first().mac)

    def test_a_failed_download_is_told(self):
        self.broken["vm_fetch"] = "the file is not the one its publisher signed for: thrown away"
        _, vm = self.make()
        self.assertFalse(vm.made)
        self.assertIn("publisher", vm.last_error)
        self.assertEqual(vm.busy, "")
        self.assertContains(self.client.get(f"/vm/m/{vm.name}/"), "Delete it below")
        self.client.post(f"/vm/m/{vm.name}/", {"a": "delete", "name": vm.name})
        self.assertFalse(Vm.objects.exists())
        self.assertFalse(self.did("vm_delete"), "nothing was made")

    def test_other_changes_waiting(self):
        net.first_networks()
        ApplianceSettings.get()
        ApplianceSettings.objects.update(applied_fingerprint="something else", config_dirty=True)
        n = ApplyRecord.objects.count()
        _, vm = self.make()
        self.assertEqual(ApplyRecord.objects.count(), n, "the owner's half-made changes are never applied for them")
        self.assertTrue(vm.made)
        self.assertFalse(vm.wanted)

    def test_upload_in_pieces(self):
        up = self.client.post("/vm/media/upload/", {"a": "begin", "size": 10}).json()["up"]
        self.assertEqual(self.client.post("/vm/media/upload/", {"up": up, "at": 0, "piece": SimpleUploadedFile("x", b"12345")}).json(), {"ok": True, "have": 5})
        again = self.client.post("/vm/media/upload/", {"up": up, "at": 0, "piece": SimpleUploadedFile("x", b"12345")}).json()
        self.assertEqual(again["have"], 5, "a piece sent twice is not written twice")
        self.assertFalse(self.client.post("/vm/media/upload/", {"a": "end", "up": up, "size": 10, "title": "Win"}).json()["ok"])
        self.client.post("/vm/media/upload/", {"up": up, "at": 5, "piece": SimpleUploadedFile("x", b"67890")})
        self.assertTrue(self.client.post("/vm/media/upload/", {"a": "end", "up": up, "size": 10, "title": "Win 11", "kind": "iso"}).json()["ok"])
        self.assertEqual((VmFile.objects.get().file, VmFile.objects.get().status), ("win-11.iso", "ready"))
        for bad in ("../../x", "a" * 31, ""):
            self.assertFalse(self.client.post("/vm/media/upload/", {"up": bad, "at": 0, "piece": SimpleUploadedFile("x", b"1")}).json()["ok"])


class WayBackTests(Boot):
    def setUp(self):
        super().setUp()
        _, self.vm = self.make()
        self.vm.refresh_from_db()
        self.url = f"/vm/m/{self.vm.name}/"

    def do(self, a, **kw):
        r = self.client.post(self.url, {"a": a, **kw}, follow=True)
        self.vm.refresh_from_db()
        return r

    def test_going_back_can_be_undone(self):
        self.do("snap", label="Before the update")
        s = VmSnapshot.objects.get()
        self.do("back", id=s.pk)
        self.assertEqual([x["action"] for x in self.did("vm_snap")], ["make", "make", "restore"])
        self.assertEqual(self.did("vm_snap")[-1]["tag"], s.tag)
        self.assertTrue(VmSnapshot.objects.filter(label="Before going back").exists())

    def test_backup_restore_and_as_a_new_machine(self):
        self.do("backup")
        b = VmBackup.objects.get()
        self.assertEqual((b.status, b.quiet), ("ready", True))
        self.do("restore", id=b.pk)
        self.assertEqual(self.did("vm_restore")[-1]["name"], self.vm.name)
        self.assertTrue(self.vm.wanted, "it was on, it is on again")
        self.client.post("/vm/backups/", {"a": "revive", "id": b.pk, "title": "From yesterday"})
        n = Vm.objects.get(title="From yesterday")
        self.assertTrue(n.made)
        self.assertEqual((self.did("vm_restore")[-1]["source"], self.did("vm_restore")[-1]["name"]), (self.vm.name, n.name))
        self.assertNotEqual(n.slot, self.vm.slot)

    def test_backups_are_proved_at_night_and_kept_by_the_plan(self):
        self.vm.backup_keep = 2
        self.vm.save()
        for _ in range(4):
            machines.backup(self.vm, auto=True)
        self.assertEqual(self.vm.backups.count(), 2)
        self.assertEqual(len(self.did("vm_backup_rm")), 2)
        tasks.nightly()
        b = self.vm.backups.first()
        self.assertEqual((b.drill, "31 s" in b.drill_note), ("ok", True))
        tasks.nightly()
        self.assertEqual(len(self.did("vm_drill")), 1, "each copy once")

    def test_a_failed_backup_is_told_and_stays_out_of_the_way(self):
        self.broken["vm_backup"] = "not enough disk space: 1 GB are free, and the box keeps 3 GB for itself"
        r = self.do("backup")
        self.assertContains(r, "not enough disk space")
        self.assertEqual(self.vm.busy, "")

    def test_rescue(self):
        self.assertTrue(catalog.rescue_file())
        self.do("rescue", task="password", user="awa", password="New-pass-99")
        r = self.did("vm_rescue")[-1]
        self.assertEqual((r["task"], r["user"], r["image"]), ("password", "awa", "debian-13.qcow2"))
        self.assertTrue(self.vm.wanted, "it was on: started again")
        self.assertNotIn("New-pass-99", " ".join(e.text for e in self.vm.events.all()))
        n = len(self.did("vm_rescue"))
        for kw in ({"task": "password", "user": "awa", "password": "x"}, {"task": "password", "user": "a;b", "password": "New-pass-99"}, {"task": "rm"}):
            self.do("rescue", **kw)
        self.assertEqual(len(self.did("vm_rescue")), n)

    def test_one_thing_at_a_time_but_the_plug_always_works(self):
        Vm.objects.filter(pk=self.vm.pk).update(busy="Backing up", busy_since=timezone.now())
        self.assertContains(self.do("snap"), "is busy")
        self.do("kill")
        self.assertEqual(self.did("vm_power")[-1]["action"], "kill")

    def test_delete_and_bring_back(self):
        self.do("backup")
        self.do("delete", name="wrong")
        self.assertTrue(Vm.objects.exists())
        self.client.post(self.url, {"a": "delete", "name": self.vm.name})
        self.assertFalse(Vm.objects.exists())
        self.assertEqual(VmBackup.objects.count(), 1, "backups stay")
        spec = V.clean({**SPEC, "name": self.vm.name})
        with mock.patch("apps.vm.services.host.agent.call", side_effect=lambda c, **a: {"spec": spec} if c == "vm_trash" else self.agent(c, **a)):
            self.client.post("/vm/backups/", {"a": "back", "item": f"{self.vm.name}.20261226-101010"})
        vm = Vm.objects.get()
        self.assertTrue(vm.made and vm.nics.exists())
        self.assertEqual(vm.backups.count(), 1)

    def test_hardware_disk_password(self):
        self.do("hardware", title="Shop", memory_mb="4096", cores="4", fast="1")
        self.assertEqual((self.vm.memory_mb, self.did("vm_define")[-1]["spec"]["cores"], self.vm.autostart), (4096, 4, False))
        self.do("hardware", title="Shop", memory_mb="64000", cores="4")
        self.assertEqual(self.vm.memory_mb, 4096)
        self.do("disk", disk="0", gb="40")
        self.assertEqual(self.vm.disk_gb, 40)
        self.do("password", user="awa", password="Another-1")
        self.assertEqual(self.did("vm_password")[-1]["password"], "Another-1")


class NetworkTests(Boot):
    def cfg(self):
        from apps.core.services.config_builder import build_cfg
        return build_cfg()

    def test_addresses_avoid_the_office(self):
        net.first_networks()
        self.assertEqual({n.cidr for n in VmNetwork.objects.all()}, {"10.77.1.1/24", "10.77.2.1/24"})
        for bad in ("8.8.8.1/24", "10.77.0.1/24", "10.77.9.0/24", "x", "10.0.0.1/8"):
            with self.assertRaises(VmError, msg=bad):
                net.make("X", "private", bad)

    def test_firewall_dns_and_bridge(self):
        from engine import dnsmasq, networkd, nft
        _, vm = self.make()
        self.client.post("/vm/networks/", {"a": "add", "title": "Lab", "kind": "isolated"})
        net.open_port(vm, 2222, 22, src="41.223.1.0/24")
        cfg = self.cfg()
        rules = nft.render(cfg)
        fwd = rules.split("chain forward {")[1].split("chain srcnat")[0]
        ip = vm.nics.first().ip
        self.assertIn(f'tcp dport 2222 counter dnat ip to {ip}:22', rules)
        self.assertIn('iifname "eth1" oifname "vmn1" counter accept', fwd)
        self.assertNotIn('oifname "vmn2" counter accept', fwd.replace('iifname "vmn2" oifname "vmn2"', ""), "internet only: the office does not get in")
        self.assertNotIn('iifname "vmn3" oifname "eth0"', fwd, "closed off")
        stop = fwd.index('oifname { "vmn1", "vmn2", "vmn3" } counter drop')
        self.assertLess(stop, fwd.index("@hs_auth accept"), "a hotspot customer who is logged in never reaches a machine")
        inp = rules.split("chain input {")[1].split("chain forward")[0]
        self.assertLess(inp.index('iifname "vmn1" counter drop'), inp.index("tcp dport { 22, 80, 443 }") if "tcp dport { 22, 80, 443 }" in inp else len(inp))
        dns = dnsmasq.render(cfg)
        self.assertIn(f"dhcp-host={vm.nics.first().mac},{ip},shop-server", dns)
        self.assertIn(f"address=/shop-server.vm.lan/{ip}", dns)
        self.assertIn("dhcp-option=tag:vmn3,option:router\n", dns)
        files = networkd.render(cfg)
        self.assertIn("Kind=bridge", files["50-ehs-vmn1.netdev"])
        self.assertIn("Address=10.77.1.1/24", files["50-ehs-vmn1.network"])
        if shutil.which("nft"):
            import subprocess
            r = subprocess.run(["nft", "-c", "-f", "-"], input=rules, capture_output=True, text=True)
            self.assertTrue(r.returncode == 0 or "Operation not permitted" in r.stderr, r.stderr[:600])

    def test_a_box_without_machines_keeps_its_settings(self):
        from apps.core.services.config_builder import fingerprint
        Module.objects.filter(key="vm").update(enabled=False)
        invalidate()
        off = fingerprint(self.cfg())
        self.assertNotIn("vm", self.cfg())
        Module.objects.filter(key="vm").update(enabled=True)
        invalidate()
        self.assertEqual(fingerprint(self.cfg()), off, "on, but no network yet")

    def test_ports(self):
        from apps.firewall.models import PortForward
        _, vm = self.make()
        PortForward.objects.create(ext_port="9000-9010", to_ip="10.77.0.5", proto="tcp")
        for ext in (80, 443, 22, 8150, 9005, 0, 70000, "x"):
            with self.assertRaises(VmError, msg=ext):
                net.open_port(vm, ext, 80)
        net.open_port(vm, 9005, 53, "udp")
        net.open_port(vm, 2222, 22)
        with self.assertRaises(VmError):
            net.open_port(vm, 2222, 22, "both")
        with self.assertRaises(VmError):
            net.open_port(vm, 2223, 22, src="everyone")
        self.client.post(f"/vm/m/{vm.name}/", {"a": "network", "where": ""})
        self.assertTrue(vm.nics.exists(), "its open ports need the cable")
        n = VmNetwork.objects.get(bridge="vmn1")
        self.client.post("/vm/networks/", {"a": "save", "id": n.pk, "title": n.title, "kind": "isolated"})
        n.refresh_from_db()
        self.assertEqual(n.kind, "office")
        self.client.post("/vm/networks/", {"a": "rm", "id": n.pk})
        self.assertTrue(VmNetwork.objects.filter(pk=n.pk).exists(), "a machine is on it")
        self.client.post(f"/vm/m/{vm.name}/", {"a": "port_rm", "id": VmPort.objects.first().pk})
        self.assertEqual(VmPort.objects.count(), 1)

    def test_its_address_stays(self):
        _, a = self.make()
        _, b = self.make(title="Second")
        self.assertEqual([x.nics.first().ip for x in (a, b)], ["10.77.1.10", "10.77.1.11"])
        mac = a.nics.first().mac
        net.plug(a, str(VmNetwork.objects.get(kind="private").pk))
        self.assertEqual((a.nics.first().ip, a.nics.first().mac), ("10.77.2.10", mac))


class ClockTests(Boot):
    def setUp(self):
        super().setUp()
        _, self.vm = self.make()
        self.vm.refresh_from_db()
        self.n = self.vm.name

    def tick(self, **state):
        self.power[self.n] = {"power": "running", "cpu_ns": 0, "since": 10, **state}
        cache.delete(machines.STATE)
        cache.delete(machines.OLD)
        tasks.minute()
        self.vm.refresh_from_db()

    def said(self):
        return " | ".join(e.text for e in self.vm.events.all())

    def test_crashes(self):
        self.tick(restarts=1)
        self.assertIn("started it again", self.said())
        self.tick(power="crashed", restarts=4)
        self.assertFalse(self.vm.wanted)
        from apps.monitoring.models import Alert
        self.assertTrue(Alert.objects.filter(level="critical", source="vm").exists())

    def test_shut_down_from_inside_is_no_crash(self):
        self.tick(power="off")
        self.assertFalse(self.vm.wanted)
        self.assertIn("from inside", self.said())

    def test_frozen(self):
        self.tick()
        self.assertEqual((self.vm.ips, self.vm.os_name, self.vm.quiet), (["10.0.0.5"], "Debian 13", 0))
        with mock.patch("apps.vm.services.host.agent.call", side_effect=lambda c, **a: {"ok": False, "ips": []} if c == "vm_agent" else self.agent(c, **a)):
            for i in range(4):
                self.tick()
            self.assertFalse([x for x in self.did("vm_power") if x["action"] == "reset"])
            self.tick()
            self.assertEqual(len([x for x in self.did("vm_power") if x["action"] == "reset"]), 1)
            for i in range(7):
                self.tick()
        self.assertEqual(len([x for x in self.did("vm_power") if x["action"] == "reset"]), 1, "it is given time to come back")
        self.assertIn("frozen", self.said())

    def test_moments_and_backups_by_plan(self):
        self.vm.snap_hours, self.vm.snap_keep, self.vm.backup_days = 1, 2, 1
        self.vm.save()
        VmSettings.objects.update(backup_hour=(timezone.localtime().hour + 5) % 24)
        for i in range(4):
            VmSnapshot.objects.update(created=timezone.now() - timedelta(hours=2))
            self.tick()
            self.tick()
        self.assertEqual(self.vm.snapshots.count(), 2)
        self.assertEqual(self.vm.backups.count(), 0, "not its hour")
        VmSettings.objects.update(backup_hour=timezone.localtime().hour)
        for i in range(3):
            self.tick()
        self.assertEqual(self.vm.backups.count(), 1)

    def test_off_module_does_nothing(self):
        Module.objects.filter(key="vm").update(enabled=False)
        invalidate()
        self.calls.clear()
        tasks.minute()
        self.assertEqual(self.calls, [])


class WebServerTests(SimpleTestCase):
    def test_the_screen_goes_through_the_box(self):
        text = Path("packaging/nginx/easyhotspot.conf").read_text()
        block = text.split("location ~ ^/vm/ws/")[1].split("}")[0]
        self.assertIn("auth_request /vm/_auth", block)
        self.assertIn("proxy_pass http://127.0.0.1:$vm_port/;", block)
        self.assertTrue(re.search(r"location = /vm/_auth \{\s+internal;", text))

    def test_stopper_survives_a_dead_socket(self):
        from agent import vmstop
        t = time.monotonic()
        self.assertEqual(vmstop.main("/tmp/no-such-socket", 5), 0)
        self.assertLess(time.monotonic() - t, 2)
