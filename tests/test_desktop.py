"""EHS Connect (the desktop app): hello, sign-in with a one-time ticket, discovery, the firewall."""
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase


class DesktopTests(TestCase):
    def setUp(self):
        cache.clear()
        self.u = get_user_model().objects.create_superuser("admin", "a@x.gm", "Str0ng-pass!")

    def test_hello_says_who_without_secrets(self):
        with mock.patch("apps.core.desktop.cert_fingerprint", return_value="ab" * 32):
            d = self.client.get("/api/v1/desktop/hello").json()
        self.assertEqual((d["app"], d["fp"], d["https"]), ("easyhotspot", "ab" * 32, True))
        self.assertNotIn("password", json.dumps(d).lower())

    def test_login_ticket_once_then_signed_in(self):
        r = self.client.post("/api/v1/desktop/login", json.dumps({"username": "admin", "password": "Str0ng-pass!"}),
                             content_type="application/json")
        self.assertEqual(r.status_code, 200)
        t = r.json()["ticket"]
        self.assertEqual(r.json()["user"]["role"], "superadmin")
        r = self.client.get(f"/desktop/enter/{t}/?next=/network/")
        self.assertEqual(r["Location"], "/network/")
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.u.pk)
        other = self.client_class()
        self.assertTrue(other.get(f"/desktop/enter/{t}/")["Location"].startswith("/login/"))   # once only
        r = self.client.get(f"/desktop/enter/x/?next=https://evil.example/")
        self.assertTrue(r["Location"].startswith("/login/?next=/"))

    def test_wrong_passwords_wait(self):
        for _ in range(10):
            r = self.client.post("/api/v1/desktop/login", json.dumps({"username": "admin", "password": "no"}),
                                 content_type="application/json")
            self.assertEqual(r.status_code, 401)
        r = self.client.post("/api/v1/desktop/login", json.dumps({"username": "admin", "password": "Str0ng-pass!"}),
                             content_type="application/json")
        self.assertEqual(r.status_code, 429)

    def test_discovery_message_and_firewall(self):
        from apps.core.management.commands import ehs_discover as D
        nets = [("enp0s31f6", "10.10.10.2", "10.10.10.7", "48:4d:7e:d8:ef:2b", "10.10.10.0/29")]
        m = D._message(nets)
        self.assertEqual((m["ehs"], m["addrs"][0]["ip"]), ("here", "10.10.10.2"))
        from apps.core.services.config_builder import build_cfg
        from engine import nft
        cfg = build_cfg()
        cfg.setdefault("hotspot", {})["ifaces"] = ["br-hs"]
        rules = nft.render(cfg)
        self.assertIn('iifname != "br-hs" ip saddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 } udp dport 5680 accept', rules)
