"""A crash anywhere gets a reference and a traceback admins can read; update actions never show a 500."""
import tempfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.core import errors


class ErrorCaptureTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        u = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(u)
        self.client.raise_request_exception = False

    def test_update_check_failure_becomes_a_message(self):
        with override_settings(DATA_DIR=self.tmp), \
                mock.patch("apps.updates.services.check", side_effect=KeyError("sha")):
            r = self.client.post("/system/updates/", {"action": "check"}, follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "check failed: KeyError")
        with override_settings(DATA_DIR=self.tmp):
            self.assertIn("KeyError", errors.recent()[0]["traceback"])

    def test_crash_page_shows_reference_and_traceback_to_admins(self):
        with override_settings(DATA_DIR=self.tmp, DEBUG=False), \
                mock.patch("apps.core.views.AuditView.get", side_effect=ZeroDivisionError("boom")):
            r = self.client.get("/system/audit/")
            self.assertEqual(r.status_code, 500)
            self.assertContains(r, "ZeroDivisionError: boom", status_code=500)
            ref = errors.recent()[0]["ref"]
            self.assertContains(r, ref, status_code=500)
            self.assertContains(self.client.get("/system/errors/"), ref)


class ScriptBitsTests(TestCase):
    def test_scripts_are_recognised_by_shebang(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("upd", "packaging/ehs-updater.py")
        upd = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(upd)
        self.assertTrue(upd._is_script("packaging/dhcp-event.sh"))
        self.assertTrue(upd._is_script("packaging/cups/ehs-backend"))
        self.assertFalse(upd._is_script("requirements.txt"))
