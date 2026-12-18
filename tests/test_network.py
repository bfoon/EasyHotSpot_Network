"""Small fixes found on a real box (18 Dec 2026): saving a WAN, turning modules on from the terminal."""
from django.core.management import call_command
from django.test import TestCase


class WanTextFieldsTests(TestCase):
    def test_a_field_the_form_left_out_is_saved_empty(self):
        """Adding a DHCP WAN crashed: pppoe_parent came as None (null value in column "pppoe_parent")."""
        from apps.network.models import WanLink
        w = WanLink(name="backup link", iface="wlp2s0", proto="dhcp")
        w.pppoe_parent = None
        w.save()
        w.refresh_from_db()
        self.assertEqual(w.pppoe_parent, "")


class ModuleCommandTests(TestCase):
    def test_on_all_and_a_list(self):
        from apps.core.models import Module
        from apps.core.modules import MODULES
        call_command("ehs", "module", "on", "mikrotik,files")
        self.assertTrue(Module.objects.get(key="mikrotik").enabled and Module.objects.get(key="files").enabled)
        call_command("ehs", "module", "on", "all")
        self.assertEqual(Module.objects.filter(enabled=True).count(), len(MODULES))
