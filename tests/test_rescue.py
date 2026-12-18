"""EasyHotSpot Rescue (packaging/rescue): the doctor, the repairs and the missions, tried on a fake box disk."""
import json
import os
import shutil
import subprocess
import tempfile

from django.test import SimpleTestCase

R = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "packaging", "rescue")


class RescueTests(SimpleTestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.addCleanup(shutil.rmtree, self.home, True)
        # the stick's /opt/ehs-rescue
        shutil.copytree(os.path.join(R, "missions"), os.path.join(self.home, "missions"))
        for f in ("ehs-rescue-missions", "ehs-rescue-missions.service"):
            shutil.copy(os.path.join(R, "chroot", f), self.home)
        # a box disk
        r = self.root
        for d in ("opt/easyhotspot/easyhotspot", "opt/easyhotspot/packaging", "etc/easyhotspot", "etc/systemd/system",
                  "var/lib/easyhotspot-updates/rollback", "lib/systemd/system", "etc/dnsmasq.d", "var/log"):
            os.makedirs(os.path.join(r, d), exist_ok=True)
        self.w("opt/easyhotspot/manage.py", "#!/usr/bin/env python3\n")
        self.w("opt/easyhotspot/easyhotspot/settings.py", 'VERSION = "1.2.3"\n')
        self.w("opt/easyhotspot/RELEASE.json", json.dumps({"sha": "f5b76b822216aa"}))
        self.w("opt/easyhotspot/packaging/dhcp-event.sh", "#!/bin/sh\n")
        os.chmod(os.path.join(r, "opt/easyhotspot/packaging/dhcp-event.sh"), 0o644)
        self.w("etc/hostname", "easyhotspot\n")
        self.w("etc/easyhotspot/ehs.env", "EHS_SECRET=x\n")
        self.w("var/lib/easyhotspot-updates/status.json", json.dumps({"state": "running", "action": "install"}))
        self.w("var/lib/easyhotspot-updates/.lock", "")
        for u in ("ehs-agent", "ehs-web", "nginx", "dnsmasq", "redis-server", "postgresql"):
            self.w(f"lib/systemd/system/{u}.service", "[Unit]\n")
        os.symlink("/dev/null", os.path.join(r, "etc/systemd/system/ehs-agent.service"))       # masked
        for i, sha in enumerate(("aaaa", "bbbb", "cccc")):
            for ext in (".code.tar.gz", ".db"):
                p = os.path.join(r, f"var/lib/easyhotspot-updates/rollback/{sha}{ext}")
                self.w(p, "x")
                os.utime(p, (1000 + i, 1000 + i))

    def w(self, path, text):
        p = path if path.startswith("/") else os.path.join(self.root, path)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)

    def sh(self, script):
        env = dict(os.environ, EHS_RESCUE_HOME=self.home, EHS_RESCUE_NOCHROOT="1", ROOT=self.root)
        r = subprocess.run(["bash", "-c", f'. "{R}/chroot/rescue-lib.sh"; {script}'], env=env,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        return r.stdout

    def test_the_box_is_recognised(self):
        info = dict(l.split("=", 1) for l in self.sh('rs_info "$ROOT"').splitlines())
        self.assertEqual((info["hostname"], info["version"], info["commit"]), ("easyhotspot", "1.2.3", "f5b76b822216"))
        self.assertTrue(info["update"].startswith("running"))
        self.assertEqual(info["snapshots"], "3")

    def test_the_doctor_finds_what_is_broken_and_the_fixes_repair_it(self):
        rows = {l.split("|")[1]: l.split("|") for l in self.sh('rs_doctor "$ROOT"').splitlines()}
        self.assertEqual(rows["Last update"][0], "BAD")
        self.assertEqual(rows["Last update"][3], "update")
        self.assertIn("ehs-agent(masked)", rows["Services at start"][2])
        self.assertEqual(rows["Script permissions"][3], "perms")
        self.assertEqual(rows["Python environment"][0], "BAD")              # no venv in the fake box
        for k in ("update", "services", "perms", "space"):
            self.sh(f'rs_fix "$ROOT" {k}')
        rows = {l.split("|")[1]: l.split("|") for l in self.sh('rs_doctor "$ROOT"').splitlines()}
        self.assertEqual(rows["Services at start"][0], "OK")
        self.assertEqual(rows["Script permissions"][0], "OK")
        self.assertEqual(rows["Last update"][0], "WARN")                     # failed now — not stuck
        self.assertFalse(os.path.exists(os.path.join(self.root, "var/lib/easyhotspot-updates/.lock")))
        snaps = os.listdir(os.path.join(self.root, "var/lib/easyhotspot-updates/rollback"))
        self.assertEqual(sorted(snaps), ["cccc.code.tar.gz", "cccc.db"])     # the newest stays: rollback still works

    def test_missions_are_left_for_the_box_and_it_carries_them_out(self):
        out = self.sh('rs_mission "$ROOT" reset-admin USER=admin "PASSWORD=Ab3|x&y"; rs_mission "$ROOT" apply')
        files = sorted(os.listdir(os.path.join(self.root, "etc/easyhotspot/rescue/missions")))
        self.assertEqual(files, ["01-reset-admin.sh", "02-apply.sh"])
        text = open(os.path.join(self.root, "etc/easyhotspot/rescue/missions/01-reset-admin.sh")).read()
        self.assertIn("EHS_RESCUE_PW='Ab3|x&y'", text)
        self.assertTrue(os.path.islink(os.path.join(
            self.root, "etc/systemd/system/multi-user.target.wants/ehs-rescue-missions.service")))
        self.assertTrue(os.access(os.path.join(self.root, "usr/local/sbin/ehs-rescue-missions"), os.X_OK))
        self.assertIn("01-reset-admin.sh", out)
        # the box's side, with harmless missions
        mdir = os.path.join(self.root, "etc/easyhotspot/rescue/missions")
        for f in os.listdir(mdir):
            os.remove(os.path.join(mdir, f))
        self.w(os.path.join(mdir, "01-good.sh"), "# what: says hello\necho hello\n")
        self.w(os.path.join(mdir, "02-bad.sh"), "# what: fails\nexit 3\n")
        log = os.path.join(self.root, "rescue.log")
        r = subprocess.run(["bash", os.path.join(self.root, "usr/local/sbin/ehs-rescue-missions")],
                           env=dict(os.environ, EHS_RESCUE_MISSIONS=mdir, EHS_RESCUE_LOG=log),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0)
        self.assertIn("hello", r.stdout)
        self.assertEqual(os.listdir(mdir), [])
        done = sorted(os.listdir(os.path.join(mdir, "..", "done")))
        self.assertTrue(done[0].endswith("good.ok.sh") and done[1].endswith("bad.failed.sh"), done)

    def test_the_report_holds_no_secrets(self):
        out = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, out, True)
        path = self.sh(f'rs_report "$ROOT" {out}').strip().splitlines()[-1]
        names = subprocess.run(["tar", "-tzf", path], capture_output=True, text=True).stdout
        self.assertIn("summary.txt", names)
        self.assertNotIn("ehs.env", names)
        save = self.sh(f'rs_save "$ROOT" {out}').strip().splitlines()[-1]
        self.assertTrue(os.path.exists(os.path.join(save, "settings.tar.gz")))
        self.assertIn("SHA256SUMS", os.listdir(save))

    def test_code_goes_back_without_touching_the_box_data(self):
        src = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, src, True)
        self.w(os.path.join(src, "manage.py"), "new\n")
        self.w(os.path.join(src, "packaging/x.sh"), "#!/bin/sh\n")
        subprocess.run(["tar", "-czf", os.path.join(self.home, "easyhotspot.tar.gz"), "-C", src, "."], check=True)
        self.w("opt/easyhotspot/venv/keep", "venv\n")
        self.sh('rs_fix "$ROOT" code')
        self.assertEqual(open(os.path.join(self.root, "opt/easyhotspot/manage.py")).read(), "new\n")
        self.assertTrue(os.path.exists(os.path.join(self.root, "opt/easyhotspot/venv/keep")))
        self.assertTrue(os.access(os.path.join(self.root, "opt/easyhotspot/packaging/x.sh"), os.X_OK))
        self.assertTrue(any(f.endswith("refresh.sh") for f in os.listdir(
            os.path.join(self.root, "etc/easyhotspot/rescue/missions"))))


class MenuTests(SimpleTestCase):
    def test_boot_menus_get_the_rescue_entries(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("rescue_menu", os.path.join(R, "menu.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        grub = ('set timeout=30\nmenuentry "Live system (amd64)" --hotkey=l {\n\tlinux\t/live/vmlinuz boot=live components quiet\n'
                '\tinitrd\t/live/initrd.img\n}\nmenuentry "Other" {\n}\n')
        g = m.grub(grub)
        self.assertIn('menuentry "EasyHotSpot Rescue"', g)
        self.assertIn("components quiet toram", g)
        self.assertIn("components quiet nomodeset", g)
        self.assertIn("set timeout=10", g)
        self.assertEqual(m.grub(g), g)
        iso = ("label live-amd64\n\tmenu label ^Live system (amd64)\n\tmenu default\n\tlinux /live/vmlinuz\n"
               "\tinitrd /live/initrd.img\n\tappend boot=live components quiet\n\n")
        i = m.isolinux(iso)
        self.assertIn("menu label ^EasyHotSpot Rescue\n", i)
        self.assertIn("append boot=live components quiet toram", i)
        self.assertEqual(i.count("menu default"), 1)
