"""The starter configuration for a new MikroTik: one script, the ports and networks in a SETTINGS block, checked."""
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.mikrotik.services import starter


class StarterTests(TestCase):
    def test_defaults_are_taptap_k(self):
        s = starter.render()
        for line in (':local wan1Port "ether1"', ':local wan2Port "ether3"', ':local boxPort "ether5"',
                     ':local hsNet "172.16.0.0/16"', ':local boxNet "10.10.10.0/29"', ':local adminGw "192.168.88.1"'):
            self.assertIn(line, s)
        self.assertEqual(s.count("{"), s.count("}"))
        self.assertEqual(s.count("["), s.count("]"))
        self.assertIn("hotspot=auth", s)                                       # fix 13: never before login
        self.assertIn("ehs-session-keeper", s)
        self.assertNotIn("password=", s.split("# ---------- nothing")[0])     # no password in the settings
        for line in s.split("# ---------- nothing")[0].splitlines():
            if line.startswith(":local "):
                self.assertRegex(line, r'^:local \w+ "[^"$\[\]]*"$')

    def test_ports_change(self):
        s = starter.render({"wan1Port": "ether2", "hsPorts": "ether3, ether1", "adminPort": "", "wan2Port": "sfp1"})
        self.assertIn(':local hsPorts "ether3,ether1"', s)
        self.assertIn(':local adminPort ""', s)
        self.assertIn(':local wan2Port "sfp1"', s)

    def test_mistakes_are_refused(self):
        bad = [({"wan2Port": "ether1"}, "used twice"),
               ({"hsAddr": "192.168.88.5/24"}, "overlap"),
               ({"hsPool": "172.16.0.1-172.16.0.50"}, "router's own address"),
               ({"hsPool": "10.0.0.1-10.0.0.9"}, "inside"),
               ({"wan2Gw": "192.168.1.1"}, "same gateway"),
               ({"wan1Gw": "172.16.5.1"}, "inside one of your own networks"),
               ({"ssid": 'free"; /system reset'}, "without quotes"),
               ({"hsPorts": "ether2;/x"}, "Customer ports"),
               ({"hsPorts": "", "wifi": "no"}, "no way in")]
        for vals, msg in bad:
            with self.assertRaisesMessage(starter.StarterError, msg):
                starter.render(vals)

    def test_one_line(self):
        s = starter.render({"wan2Port": "", "wan2Gw": ""})
        self.assertIn("Line sharing: no", s)

    def test_page(self):
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        self.client.force_login(get_user_model().objects.create_superuser("b", "b@x.gm", "pw"))
        r = self.client.get("/mikrotik/starter/")
        self.assertContains(r, "Make the script")
        self.assertContains(r, "run-after-reset=ehs-starter.rsc")
        r = self.client.get("/mikrotik/starter/?wan1Port=ether6&download=rsc")
        self.assertEqual(r["Content-Disposition"], 'attachment; filename="ehs-starter.rsc"')
        self.assertIn(b':local wan1Port "ether6"', r.content)
        r = self.client.get("/mikrotik/starter/?wan2Port=ether1")
        self.assertContains(r, "used twice")
