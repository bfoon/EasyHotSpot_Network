"""The stable installer ISO (packaging/iso): what it promises, checked in its files."""
import os
import re
import subprocess

from django.test import SimpleTestCase

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ISO = os.path.join(ROOT, "packaging", "iso")


def read(*p):
    with open(os.path.join(ROOT, *p)) as f:
        return f.read()


class InstallerIsoTests(SimpleTestCase):
    def test_scripts_parse(self):
        for f in ("build-iso.sh", "ehs-iso-firstboot.sh"):
            r = subprocess.run(["bash", "-n", os.path.join(ISO, f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(subprocess.run(["bash", "-n", os.path.join(ROOT, "install.sh")]).returncode, 0)

    def test_grub_entries_do_not_take_grubs_own_keys(self):
        keys = re.findall(r"--hotkey=(\w)", read("packaging", "iso", "build-iso.sh"))
        self.assertTrue(keys)
        self.assertFalse(set(keys) & {"e", "c"})          # e = edit the entry, c = GRUB command line

    def test_the_iso_is_named_stable_and_built_only_after_the_tests(self):
        self.assertIn("-stable-", read("packaging", "iso", "build-iso.sh"))
        wf = read(".github", "workflows", "iso.yml")
        self.assertIn("uses: ./.github/workflows/tests.yml", wf)
        self.assertIn("needs: tests", wf)
        self.assertIn("workflow_call", read(".github", "workflows", "tests.yml"))

    def test_first_start_reaches_taptap_and_takes_the_newest_update(self):
        fb = read("packaging", "iso", "ehs-iso-firstboot.sh")
        self.assertIn("taptapnetwork.com", fb)
        self.assertIn("fleet.checkin(force=True)", fb)
        self.assertIn("ehs update now --yes --wait", fb)
        self.assertLess(fb.index("own_name\nif taptap_ok"), fb.index('bash "$SRC/install.sh" --image'))

    def test_the_console_shell_gets_a_password_once(self):
        sh = read("install.sh")
        self.assertIn("console_password", sh)
        self.assertIn('"$st" = "L" ] || [ "$st" = "NP" ]', sh)        # never overwrites a password someone set
        self.assertIn("usermod -a -G sudo ehsconsole", sh)
        self.assertIn("Africa/Banjul", read("packaging", "iso", "preseed.cfg"))
