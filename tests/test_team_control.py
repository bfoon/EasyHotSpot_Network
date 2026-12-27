"""Boxes together: one box manages the others, the team's address, who answers RADIUS first."""
import json
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from agent.core import Agent, RecordingRunner
from agent.team import VIP
from apps.core.models import Module, role_of
from apps.core.modules import invalidate
from apps.mikrotik.models import MikroTik
from apps.team import control, engine
from apps.team.models import Peer, TeamEvent, TeamSettings


class Base(TestCase):
    def setUp(self):
        cache.clear()
        Module.objects.update_or_create(key="team", defaults={"enabled": True})
        invalidate()
        t = TeamSettings.get()
        t.mode, t.acting, t.name, t.allow_control, t.radius_address = "failover", True, "A", True, "192.168.88.2"
        t.save()
        self.t = t
        self.p = Peer.objects.create(name="Box B", kind="member", node_id="b" * 32, url="https://192.168.88.3", status="online",
                                     last_seen=timezone.now(), radius_address="192.168.88.3", priority=20)
        self.p.key = "made-up-key"
        self.p.save()

    def me(self, name="boss", boss=True):
        U = get_user_model()
        u = U.objects.create_superuser(name, password="made-up-pw-1") if boss else U.objects.create_user(name, password="made-up-pw-1")
        self.client.force_login(u)
        return u


class Obey(Base):
    def test_only_when_allowed_and_only_members(self):
        TeamSettings.objects.update(allow_control=False)
        r = control.obey(self.p, {"what": "power"})
        self.assertFalse(r["ok"])
        self.assertIn("does not let", r["say"])
        TeamSettings.objects.update(allow_control=True)
        self.p.kind = "partner"
        self.assertFalse(control.obey(self.p, {"what": "ticket", "user": "x", "role": "admin"})["ok"])

    def test_service_from_a_fixed_list(self):
        with mock.patch("agent.client.call", return_value={"rc": 0}) as c:
            self.assertTrue(control.obey(self.p, {"what": "service", "name": "nginx", "by": "awa"})["ok"])
            self.assertFalse(control.obey(self.p, {"what": "service", "name": "ssh"})["ok"])
        self.assertEqual(c.call_count, 1)
        self.assertIn("awa on Box B", TeamEvent.objects.get(kind="control").text)

    def test_unknown(self):
        self.assertIn("update it", control.obey(self.p, {"what": "dance"})["say"])

    def ticket(self, **kw):
        r = control.obey(self.p, {"what": "ticket", "user": "awa", "role": "admin", **kw})
        self.assertTrue(r["ok"], r)
        return r["path"]

    def test_ticket_opens_once(self):
        path = self.ticket()
        self.assertRedirects(self.client.get(path), "/", fetch_redirect_response=False)
        u = get_user_model().objects.get(username="awa@Box-B")
        self.assertEqual((role_of(u), u.has_usable_password(), u.is_superuser), ("admin", False, False))
        self.client.logout()
        self.assertRedirects(self.client.get(path), "/login/", fetch_redirect_response=False)
        self.assertRedirects(self.client.get("/team/enter/?t=wrong"), "/login/", fetch_redirect_response=False)

    def test_ticket_never_gives_more_than_the_person_has_there(self):
        get_user_model().objects.create_superuser("awa", password="made-up-pw-1")          # the owner of this box, by chance
        self.client.get(self.ticket(role="admin"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), get_user_model().objects.get(username="awa@Box-B").pk)
        self.client.logout()
        self.client.get(self.ticket(role="superadmin"))
        self.assertEqual(int(self.client.session["_auth_user_id"]), get_user_model().objects.get(username="awa").pk)

    def test_ticket_dies_with_the_permission(self):
        path = self.ticket()
        TeamSettings.objects.update(allow_control=False)
        self.assertRedirects(self.client.get(path), "/login/", fetch_redirect_response=False)

    def test_pages(self):
        self.p.info = {"control": True, "load": {"cpu": 5, "cores": 4, "mem": 40, "mem_mb": 4000, "disk": 10}, "services": {"nginx": "active"},
                       "apps": [{"name": "shop", "title": "Shop", "icon": "bi-shop", "status": "running", "health": "ok"}]}
        self.p.save()
        self.me()
        r = self.client.get(f"/team/box/{self.p.pk}/")
        self.assertContains(r, "Shop")
        self.assertContains(self.client.get("/team/"), "CPU 5%")
        with mock.patch.object(control.wire, "call", return_value={"ok": True, "path": "/team/enter/?t=abc"}):
            r = self.client.post(f"/team/box/{self.p.pk}/", {"a": "open"})
        self.assertRedirects(r, "https://192.168.88.3/team/enter/?t=abc", fetch_redirect_response=False)
        self.me("devi", boss=False)
        with mock.patch.object(control.wire, "call") as c:
            self.client.post(f"/team/box/{self.p.pk}/", {"a": "reboot"})
        c.assert_not_called()


class Wide(Base):
    def test_travels_and_newest_counts(self):
        control.set_wide(self.t, vip="192.168.88.5")
        info = engine.info(for_peer=self.p)
        self.assertEqual(info["wide"]["vip"], "192.168.88.5")
        json.dumps(info)
        control.take_wide({"wide": {"vip": "192.168.88.9", "rev": 5}})                     # older
        self.assertEqual(TeamSettings.get().wide["vip"], "192.168.88.5")
        control.take_wide({"wide": {"vip": "192.168.88.9", "rev": info["wide"]["rev"] + 1, "x": 1}})
        self.assertEqual(TeamSettings.get().wide, {"vip": "192.168.88.9", "radius": "", "rev": info["wide"]["rev"] + 1})
        control.take_wide({"wide": {"vip": "192.168.88.1", "rev": int(time.time()) + 99999}})
        self.assertEqual(TeamSettings.get().wide["vip"], "192.168.88.9")

    def test_a_radius_box_of_its_own(self):
        mt = MikroTik(name="r1", host="192.168.88.1")
        self.assertEqual([n[1] for n in engine.order_for(mt)], ["A", "Box B"])
        control.set_wide(self.t, radius="b" * 32)
        self.assertEqual([n[1] for n in engine.order_for(mt)], ["Box B", "A"])
        Peer.objects.update(status="offline")
        self.assertEqual([n[1] for n in engine.order_for(mt)], ["A", "Box B"])

    def test_page(self):
        self.me()
        self.client.post("/team/", {"action": "wide", "vip": "192.168.88.3"})
        self.assertFalse(TeamSettings.get().wide)                                         # that is box B
        self.client.post("/team/", {"action": "wide", "vip": "192.168.88.5", "radius": "b" * 32})
        self.assertEqual(TeamSettings.get().wide["radius"], "b" * 32)
        self.assertContains(self.client.get("/team/settings/"), "Box B, always")

    def test_only_the_main_carries_it(self):
        control.set_wide(self.t, vip="192.168.88.5")
        with mock.patch("agent.client.call", return_value={"changed": True}) as c:
            control.carry(self.t)
            self.t.acting = False
            control.carry(self.t)
            control.set_wide(self.t, vip="")
            control.carry(self.t)
            control.carry(self.t)
        self.assertEqual([(k["address"], k["on"]) for _a, k in c.call_args_list], [("192.168.88.5", True), ("192.168.88.5", False), ("", False)])


class Address(TestCase):
    class Runner(RecordingRunner):
        def run(self, cmd, **kw):
            self.commands.append(cmd)
            if cmd[:2] == ["ip", "-j"]:
                rows = [{"ifname": "lan0", "addr_info": [{"local": "192.168.88.2", "prefixlen": 24}] + [{"local": x, "prefixlen": 32} for x in self.extra]}]
                return 0, json.dumps(rows), ""
            if cmd[:3] == ["ip", "addr", "add"]:
                self.extra.append(cmd[3].split("/")[0])
            if cmd[:3] == ["ip", "addr", "del"]:
                self.extra.remove(cmd[3].split("/")[0])
            return 0, "", ""

    def setUp(self):
        self.r = self.Runner()
        self.r.extra = []
        self.a = Agent(runner=self.r, state_file="/dev/null")

    def test_takes_keeps_moves_and_gives_up(self):
        self.assertEqual(self.a.cmd_team_vip("192.168.88.5", True), {"on": True, "iface": "lan0", "changed": True})
        self.assertFalse(self.a.cmd_team_vip("192.168.88.5", True)["changed"])
        self.r.extra.clear()                                                              # the network was configured again
        self.assertTrue(self.a.cmd_team_vip("192.168.88.5", True)["changed"])
        self.a.cmd_team_vip("192.168.88.6", True)
        self.assertEqual(self.r.extra, ["192.168.88.6"])
        self.a.cmd_team_vip("192.168.88.6", False)
        self.assertEqual(self.r.extra, [])
        self.assertIsNone(self.r.read(VIP))
        n = len(self.r.commands)
        self.a.cmd_team_vip("", False)
        self.assertFalse([c for c in self.r.commands[n:] if "del" in c])

    def test_never_its_own_address_and_only_its_networks(self):
        with self.assertRaises(ValueError):
            self.a.cmd_team_vip("192.168.88.2", True)
        with self.assertRaises(ValueError):
            self.a.cmd_team_vip("10.1.2.3", True)
        self.assertEqual(self.r.extra, [])
        with self.assertRaises(ValueError):
            self.a.cmd_team_vip("10.1.2.3; reboot", True)
