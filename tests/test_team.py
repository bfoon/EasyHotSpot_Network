"""RADIUS team & partners (apps/team): merging copies, choosing the main, routers, chores, TapTap, the wire.

Two or three real boxes talking over HTTP (pairing, failover, coming back, partner codes, recovery) were checked
end to end with separate databases and servers; these tests keep the rules that make that work."""
import contextlib
import datetime
import ipaddress
import json
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.hotspot.models import Plan, Voucher
from apps.mikrotik.models import MikroTik
from apps.mikrotik.services import routeros
from apps.team import engine, sync, wire
from apps.team.models import Counter, Gone, Peer, TeamEvent, TeamSettings

from .test_mikrotik import FakeConn


@contextlib.contextmanager
def _ctx(c):
    yield c


class Base(TestCase):
    def setUp(self):
        cache.clear()
        for k in ("hotspot", "mikrotik", "team"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        invalidate()
        self.t = TeamSettings.get()
        self.t.name, self.t.mode, self.t.acting, self.t.radius_address = "Box A", "failover", True, "10.0.0.1"
        self.t.save()
        self.plan = Plan.objects.create(name="1 hour", price=10, minutes=60, plan_type="uptime")
        self.v = Voucher.objects.create(code="11112222", plan=self.plan)
        self.b = Peer.objects.create(name="Box B", kind="member", node_id="b" * 32, url="http://10.0.0.2",
                                     radius_address="10.0.0.2", priority=20, status="online", last_seen=timezone.now())
        self.b.key = "k" * 40
        self.b.save()

    def remote(self, v, node, secs, byts=0, **kw):
        """The row another box would send for this voucher, having counted `secs` itself."""
        row = sync._export_one("vouchers", v, self.t)
        mine = row["slots"].pop(self.t.node_id)
        row["slots"][self.t.node_id] = mine
        row["slots"][node] = [secs, byts]
        row.update(kw)
        return row


class UsageMergeTests(Base):
    def test_usage_counted_on_two_boxes_adds_up_and_merging_again_changes_nothing(self):
        self.v.used_seconds, self.v.status = 100, "active"
        self.v.save()
        row = self.remote(self.v, "b" * 32, 50)
        row["slots"][self.t.node_id] = [0, 0]            # B had not heard of our 100 s yet
        self.assertEqual(sync.take("vouchers", [row], self.b).get("changed"), 1)
        self.v.refresh_from_db()
        self.assertEqual(self.v.used_seconds, 150)
        self.assertEqual(sync.take("vouchers", [row], self.b).get("same"), 1)
        self.v.refresh_from_db()
        self.assertEqual(self.v.used_seconds, 150)
        self.v.used_seconds += 10                         # we count on
        self.v.save()
        sync.take("vouchers", [self.remote(self.v, "b" * 32, 70)], self.b)
        self.v.refresh_from_db()
        self.assertEqual(self.v.used_seconds, 180)        # ours 110 + theirs 70

    def test_usage_we_lost_comes_back_from_a_copy(self):
        row = self.remote(self.v, "b" * 32, 0)
        row["slots"][self.t.node_id] = [900, 5000]       # what B knew we had counted, before our old backup
        sync.take("vouchers", [row], self.b)
        self.v.refresh_from_db()
        self.assertEqual((self.v.used_seconds, self.v.used_bytes), (900, 5000))

    def test_ended_anywhere_is_ended_here(self):
        row = self.remote(self.v, "b" * 32, 3600, status="exhausted", ended_reason="time used up",
                          ended_at=timezone.now().isoformat())
        sync.take("vouchers", [row], self.b)
        self.v.refresh_from_db()
        self.assertEqual(self.v.status, "exhausted")
        self.assertTrue(self.v.ended_at)

    def test_given_again_as_new_over_there_starts_again_here(self):
        self.v.used_seconds, self.v.status = 3600, "exhausted"
        self.v.save()
        later = (timezone.now() + datetime.timedelta(minutes=1)).isoformat()
        row = self.remote(self.v, "b" * 32, 0, status="unused", epoch=later, counted_from=later,
                          used_seconds=0, first_used_at=None, expires_at=None, ended_at=None, ended_reason="")
        row["slots"] = {"b" * 32: [0, 0]}
        row["u"] = later
        sync.take("vouchers", [row], self.b)
        self.v.refresh_from_db()
        self.assertEqual((self.v.used_seconds, self.v.status), (0, "unused"))
        self.assertEqual(Counter.objects.get(obj=self.v.pk).epoch, later)

    def test_old_count_from_before_a_renewal_is_ignored(self):
        self.v.counted_from = timezone.now()
        self.v.save()
        row = self.remote(self.v, "b" * 32, 999, epoch="2020-01-01T00:00:00+00:00")
        sync.take("vouchers", [row], self.b)
        self.v.refresh_from_db()
        self.assertEqual(self.v.used_seconds, 0)

    def test_an_admin_change_newer_over_there_wins(self):
        row = self.remote(self.v, "b" * 32, 0, status="disabled", note="lost card",
                          u=(timezone.now() + datetime.timedelta(seconds=5)).isoformat())
        sync.take("vouchers", [row], self.b)
        self.v.refresh_from_db()
        self.assertEqual((self.v.status, self.v.note), ("disabled", "lost card"))

    def test_same_code_as_another_voucher_is_a_conflict_not_an_overwrite(self):
        row = self.remote(self.v, "b" * 32, 0)
        row["id"] = "f" * 32
        self.assertEqual(sync.take("vouchers", [row], self.b).get("conflict"), 1)
        self.assertEqual(Voucher.objects.get(code="11112222").pk, self.v.pk)
        self.assertTrue(TeamEvent.objects.filter(kind="conflict").exists())


class ScopeTests(Base):
    def setUp(self):
        super().setUp()
        self.c = Peer.objects.create(name="Branch C", kind="partner", node_id="c" * 32, site_id="s" * 32, url="http://x")
        self.c.key = "q" * 40
        self.c.save()

    def test_a_partner_gets_only_this_sites_vouchers_and_its_own_never_a_third_sites(self):
        Voucher.objects.create(code="THEIRS01", plan=self.plan, ros_extra={"home": "s" * 32})
        Voucher.objects.create(code="OTHER001", plan=self.plan, ros_extra={"home": "z" * 32})
        rows, _, _ = sync.export("vouchers", sync.EPOCH0, self.c)
        self.assertEqual(sorted(r["code"] for r in rows), ["11112222", "THEIRS01"])
        self.c.share_mine = False
        rows, _, _ = sync.export("vouchers", sync.EPOCH0, self.c)
        self.assertEqual([r["code"] for r in rows], ["THEIRS01"])
        self.assertEqual(sync.kinds_for(self.c), sync.PARTNER_KINDS)

    def test_a_partners_vouchers_are_kept_apart_and_its_plans_are_not_sold_here(self):
        prow = sync._export_one("plans", self.plan, self.t)
        prow.update(id="a" * 32, name="Their day", home="s" * 32, sell_online=True)
        vrow = self.remote(self.v, "c" * 32, 0, id="d" * 32, code="THEIRS02", plan="a" * 32, home="s" * 32)
        sync.take("plans", [prow], self.c)
        sync.take("vouchers", [vrow], self.c)
        p, v = Plan.objects.get(name="Their day"), Voucher.objects.get(code="THEIRS02")
        self.assertFalse(p.sell_online)
        self.assertEqual((v.ros_extra["home"], v.ros_extra["home_name"]), ("s" * 32, "Branch C"))
        self.c.keep_theirs = False
        vrow.update(id="e" * 32, code="THEIRS03")
        self.assertEqual(sync.take("vouchers", [vrow], self.c).get("skipped"), 1)

    def test_member_sessions_travel_but_the_boxs_own_gateway_sessions_do_not(self):
        from apps.hotspot.models import Session
        mt = MikroTik.objects.create(name="R", host="10.1.1.1", password="x")
        Session.objects.create(ip="10.5.50.2", nas=mt, nas_session_id="81")
        Session.objects.create(ip="10.0.5.9")
        rows, _, _ = sync.export("sessions", sync.EPOCH0, self.b)
        self.assertEqual([r["nas_session_id"] for r in rows], ["81"])

    def test_deletions_travel(self):
        p = Peer.objects.get(pk=self.b.pk)
        code = self.v.code
        self.v.delete()
        g = Gone.objects.get(key=code)
        rows, _, _ = sync.export("gone", sync.EPOCH0, p)
        self.assertEqual(rows[0]["obj"], g.obj.hex)
        v2 = Voucher.objects.create(code="DELME001", plan=self.plan)
        row = {"id": 99, "kind": "vouchers", "obj": v2.pk.hex, "key": "DELME001",
               "at": (timezone.now() + datetime.timedelta(seconds=1)).isoformat(), "home": ""}
        sync.take("gone", [row], p)
        self.assertFalse(Voucher.objects.filter(code="DELME001").exists())


class ElectionTests(Base):
    def test_lowest_priority_that_is_ready_and_alive_leads(self):
        self.assertTrue(engine.winner()["me"])
        self.b.priority = 1
        self.b.save()
        self.assertEqual(engine.winner()["name"], "Box B")
        self.b.ready = False                              # still catching up: may not lead yet
        self.b.save()
        self.assertTrue(engine.winner()["me"])
        self.b.ready, self.b.status = True, "offline"
        self.b.save()
        self.assertTrue(engine.winner()["me"])

    def test_without_preempt_whoever_is_main_stays_main(self):
        self.t.preempt, self.t.priority = False, 50
        self.t.save()
        self.assertTrue(engine.winner()["me"])           # we are main (acting) and alive: we stay
        self.t.acting = False
        self.t.save()
        self.assertEqual(engine.winner()["name"], "Box B")

    def test_a_backup_takes_over_when_the_main_goes_quiet_and_says_why(self):
        self.t.acting, self.t.priority = False, 50
        self.t.save()
        self.b.priority, self.b.acting = 1, True
        self.b.save()
        self.assertFalse(engine.elect())
        Peer.objects.filter(pk=self.b.pk).update(last_seen=timezone.now() - datetime.timedelta(seconds=30))
        engine.health(list(Peer.objects.all()))
        with mock.patch.object(engine, "on_role_change") as role:
            self.assertTrue(engine.elect(TeamSettings.get()))
        role.assert_called_once()
        ev = TeamEvent.objects.filter(kind="takeover").first()
        self.assertIn("Box B not answering", ev.text)
        self.assertTrue(TeamEvent.objects.filter(kind="offline").exists())

    def test_a_drill_steps_aside(self):
        self.b.priority = 50
        self.b.save()
        engine.drill(2, by="test")
        self.assertEqual(engine.winner()["name"], "Box B")

    def test_a_box_that_was_away_catches_up_before_leading(self):
        TeamSettings.objects.update(last_tick=timezone.now() - datetime.timedelta(minutes=5))
        self.assertTrue(engine.came_back())
        self.assertFalse(TeamSettings.get().ready)


class RouterTests(Base):
    def setUp(self):
        super().setUp()
        self.mt = MikroTik.objects.create(name="Shop", host="192.168.88.1", password="pw", radius_secret="sec",
                                          box_address="10.0.0.1", setup={"radius": "10.0.0.1"})

    def test_failover_order_main_first_then_the_others(self):
        self.assertEqual(engine.addresses_for(self.mt, "10.0.0.1"), ["10.0.0.1", "10.0.0.2"])
        self.b.priority, self.b.acting = 1, True
        self.b.save()
        self.assertEqual(engine.addresses_for(self.mt, "10.0.0.1"), ["10.0.0.2", "10.0.0.1"])
        self.t.mode = "solo"
        self.t.save()
        self.assertEqual(engine.addresses_for(self.mt, "10.0.0.1"), ["10.0.0.1"])

    def test_load_balancing_spreads_routers_and_chores_follow(self):
        self.t.mode = "balance"
        self.t.save()
        firsts, owners = set(), 0
        for i in range(12):
            mt = MikroTik.objects.create(name=f"R{i}", host=f"192.168.9.{i + 1}", password="x")
            firsts.add(engine.addresses_for(mt, "10.0.0.1")[0])
            owners += engine.owns(mt)
        self.assertEqual(firsts, {"10.0.0.1", "10.0.0.2"})
        self.assertTrue(0 < owners < 12)

    def test_only_the_box_a_router_asks_first_does_its_chores(self):
        self.assertTrue(engine.owns(self.mt))
        self.t.acting = False
        self.t.save()
        self.assertFalse(engine.owns(self.mt))
        from apps.mikrotik import tasks
        self.assertEqual(tasks._mine([self.mt]), [])

    def test_routers_get_every_member_in_order_and_are_re_pointed(self):
        db = {"/radius": [{"id": "*1", "address": "10.0.0.9", "comment": "EasyHotSpot — old"}],
              "/ip/hotspot/walled-garden/ip": []}
        with mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(FakeConn(db))):
            routeros.set_radius_servers(self.mt, ["10.0.0.1", "10.0.0.2"])
            self.assertEqual([r["address"] for r in db["/radius"]], ["10.0.0.1", "10.0.0.2"])
            self.assertEqual(db["/radius"][0]["id"], "*1")                    # changed in place
            self.assertIn("first", db["/radius"][0]["comment"])
            self.assertEqual({w["dst-address"] for w in db["/ip/hotspot/walled-garden/ip"]}, {"10.0.0.1", "10.0.0.2"})
            routeros.set_radius_servers(self.mt, ["10.0.0.2"])
            self.assertEqual([r["address"] for r in db["/radius"]], ["10.0.0.2"])
        with mock.patch.object(routeros, "set_radius_servers") as setr:
            self.assertEqual(engine.repoint(), ["Shop"])
            setr.assert_called_once_with(mock.ANY, ["10.0.0.1", "10.0.0.2"])
            self.assertEqual(engine.repoint(), [])                            # nothing changed: nothing sent
        self.assertTrue(TeamEvent.objects.filter(kind="routers").exists())


class TapTapTests(Base):
    def test_one_face_only_the_main_runs_the_link(self):
        from apps.taptap import tasks
        self.assertTrue(engine.taptap_here())
        self.t.acting = False
        self.t.save()
        self.assertIn("standby", tasks.taptap_heartbeat())
        self.t.taptap_face = "each"
        self.t.save()
        self.assertTrue(engine.taptap_here())

    def test_the_heartbeat_tells_taptap_how_the_team_works(self):
        f = engine.heartbeat_fields()
        self.assertEqual((f["tm"], f["tr"], f["tmn"]), ("failover", "main", "Box A"))
        self.assertIn("Box B:backup:online", f["tp"])
        from apps.taptap import link
        with mock.patch("apps.taptap.link.psutil"):
            self.assertEqual(link._team_fields()["tr"], "main")


class WireTests(Base):
    def signed(self, what, payload, key=None, node=None):
        path = wire.PREFIX + what
        body = wire.fernet(key or self.b.key).encrypt(json.dumps(payload).encode())
        ts = str(int(time.time()))
        return self.client.post(path, data=body, content_type="application/octet-stream",
                                HTTP_X_EHS_NODE=node or self.b.node_id, HTTP_X_EHS_TIME=ts,
                                HTTP_X_EHS_SIGN=wire.sign(key or self.b.key, path, ts, body))

    def test_a_signed_heartbeat_is_answered_and_a_forged_one_refused(self):
        r = self.signed("beat", {"name": "Box B", "priority": 20, "acting": False, "ready": True})
        self.assertEqual(r.status_code, 200)
        ans = json.loads(wire.fernet(self.b.key).decrypt(r.content))
        self.assertEqual((ans["name"], ans["acting"]), ("Box A", True))
        self.assertEqual(self.signed("beat", {}, key="wrong" * 8).status_code, 403)
        self.assertEqual(self.signed("beat", {}, node="z" * 32).status_code, 403)

    def test_changes_are_only_of_kinds_a_peer_may_have(self):
        r = self.signed("changes", {"kind": "vouchers", "cursor": ["", ""]})
        rows = json.loads(wire.fernet(self.b.key).decrypt(r.content))["rows"]
        self.assertEqual([x["code"] for x in rows], ["11112222"])
        r = self.signed("changes", {"kind": "nonsense"})
        self.assertEqual(json.loads(wire.fernet(self.b.key).decrypt(r.content))["rows"], [])

    def test_pairing_code_works_once(self):
        code = wire.invite_code()
        cache.set(f"team:invite:{code}", {"kind": "partner", "by": "t"}, 900)
        body = {"code": code, "node": "n" * 32, "site": "m" * 32, "name": "Branch N", "url": "http://10.9.9.9"}
        r = self.client.post(wire.PREFIX + "pair", data=json.dumps(body), content_type="application/json")
        ans = json.loads(wire.fernet(code).decrypt(r.content))
        p = Peer.objects.get(node_id="n" * 32)
        self.assertEqual((ans["kind"], p.kind, p.site_id, p.key), ("partner", "partner", "m" * 32, ans["key"]))
        r = self.client.post(wire.PREFIX + "pair", data=json.dumps(body), content_type="application/json")
        self.assertEqual(r.status_code, 403)

    def test_invites_parse(self):
        self.assertEqual(wire.parse_invite("ehs-team://192.168.88.2#abcd-efgh-jkmn"), ("https://192.168.88.2", "ABCD-EFGH-JKMN"))
        self.assertEqual(wire.parse_invite("ABCDEFGHJKMN"), ("", "ABCD-EFGH-JKMN"))


class PageTests(Base):
    def test_page_tells_how_they_work_together(self):
        u = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(u)
        html = self.client.get("/team/").content.decode()
        for s in ("How they work together", "Routers ask Box A first", "Box B", "BACKUP", "MAIN", "At a glance"):
            self.assertIn(s, html)
        r = self.client.post("/team/pair/", {"action": "invite", "kind": "member", "next": "/team/pair/"})
        self.assertEqual(r["Location"], "/team/pair/")
        html = self.client.get("/team/pair/").content.decode()
        self.assertIn("ehs-team://", html)
        self.assertIn("Your invite is open", html)

    def test_service_is_wanted_when_the_module_is_on(self):
        from io import StringIO

        from django.core.management import call_command
        out = StringIO()
        call_command("ehs_wanted_services", stdout=out)
        self.assertIn("ehs-team", out.getvalue().split())


class RelayTests(Base):
    """Partners at other sites through a relay, on the team module's own tunnels (apps/team/relay.py) — nothing of
    the phone app. The whole flow (the real ehs-relay, two boxes, pairing through the tunnel, copies both ways,
    unpairing) was run end to end."""

    def setUp(self):
        super().setUp()
        self.t.relay_mode, self.t.relay_url, self.t.relay_tenant = "own", "http://relay.example:51831", "default"
        self.t.relay_secret = "x" * 20
        self.t.save()
        self.alloc = mock.patch("apps.link.services.relayclient.allocate", return_value={
            "host": "relay.example", "ip": "203.0.113.9", "phone_port": 40001, "box_port": 40002, "mode": "own"})
        self.allocated = self.alloc.start()
        self.addCleanup(self.alloc.stop)
        self.agent_calls = []

        def agent(cmd, **kw):
            self.agent_calls.append((cmd, kw))
            if cmd == "link_keypair":
                import base64
                import os
                return {"private_key": base64.b64encode(os.urandom(32)).decode(), "public_key": base64.b64encode(os.urandom(32)).decode()}
            return {}
        ag = mock.patch("agent.client.call", side_effect=agent)
        ag.start()
        self.addCleanup(ag.stop)

    def test_its_own_relay_setting_says_what_to_do(self):
        from apps.team import relay
        self.t.relay_mode = "off"
        self.assertIn("Tunnels & relay", relay.available(self.t)[1])
        self.t.relay_mode = "taptap"
        self.assertIn("Connect this box to TapTap", relay.available(self.t)[1])
        self.t.relay_mode, self.t.relay_url = "own", ""
        self.assertFalse(relay.available(self.t)[0])

    def test_invite_brings_up_this_end_and_is_useless_without_its_code(self):
        from apps.link.models import LinkDevice
        from apps.team import relay
        from apps.team.models import Tunnel
        text, code = relay.invite("boss")
        tun = Tunnel.objects.get()
        self.assertEqual((tun.role, tun.state, tun.endpoint), ("hub", "invite", "203.0.113.9:40002"))
        self.assertTrue(tun.iface.startswith("ehs-p") and len(tun.iface) <= 15)
        self.assertEqual(self.allocated.call_args[0][1].relay_mode, "own")      # the team's relay, not the phone app's
        up = [kw for cmd, kw in self.agent_calls if cmd == "link_partner_up"][0]
        self.assertEqual((up["address"], up["allowed"]), (f"{tun.mine}/32", f"{tun.theirs}/32"))
        self.assertFalse(LinkDevice.objects.exists())                             # nothing on the phone app's page
        with self.assertRaises(wire.WireError):
            relay.parse(text)
        with self.assertRaises(wire.WireError):
            relay.parse(text, "AAAA-BBBB-CCCC")
        data, c = relay.parse(text + "#" + code)
        self.assertEqual((data["a"], data["g"], data["e"], c), (f"{tun.theirs}/32", tun.mine, "203.0.113.9:40001", code))

    def test_the_joiner_brings_up_its_own_end_and_pairs_through_it(self):
        from apps.team import relay
        from apps.team.models import Tunnel
        text, code = relay.invite("boss")
        hub = Tunnel.objects.get()
        Tunnel.objects.all().delete()                                              # the joiner is another box
        self.agent_calls.clear()
        with mock.patch("apps.team.views.pair_with", return_value=self.b) as pw:
            p = relay.join(text, code)
        up = [kw for cmd, kw in self.agent_calls if cmd == "link_partner_up"][0]
        self.assertEqual((up["address"], up["allowed"], up["endpoint"]),
                         (f"{hub.theirs}/32", f"{hub.mine}/32", "203.0.113.9:40001"))
        pw.assert_called_once_with(f"http://{hub.mine}", code, my_url=f"http://{hub.theirs}")
        tun = Tunnel.objects.get()
        self.assertEqual((tun.role, tun.state, tun.peer_id, p.via), ("joiner", "up", self.b.pk, "relay"))
        self.agent_calls.clear()
        relay.teardown(p)
        self.assertEqual([c for c, _ in self.agent_calls], ["link_partner_down"])
        self.assertEqual(Tunnel.objects.get().state, "closed")

    def test_the_hub_takes_the_pairing_through_the_tunnel_and_unpair_frees_the_relay(self):
        from apps.team import relay
        from apps.team.models import Tunnel
        text, code = relay.invite("boss")
        tun = Tunnel.objects.get()
        body = {"code": code, "node": "n" * 32, "site": "m" * 32, "name": "Brikama", "url": f"http://{tun.theirs}"}
        r = self.client.post(wire.PREFIX + "pair", data=json.dumps(body), content_type="application/json")
        self.assertTrue(json.loads(wire.fernet(code).decrypt(r.content))["relay"])
        p = Peer.objects.get(node_id="n" * 32)
        tun.refresh_from_db()
        self.assertEqual((p.via, p.url, tun.state, tun.peer_id), ("relay", f"http://{tun.theirs}", "up", p.pk))
        with mock.patch("apps.link.services.relayclient.release") as rel:
            relay.teardown(p)
        self.assertEqual(rel.call_args[0][0], tun.relay["device"])

    def test_unused_invites_close_after_20_minutes(self):
        from apps.team import relay
        from apps.team.models import Tunnel
        relay.invite("boss")
        Tunnel.objects.update(created=timezone.now() - datetime.timedelta(minutes=30))
        with mock.patch("apps.link.services.relayclient.release") as rel:
            relay.cleanup()
        rel.assert_called_once()
        self.assertFalse(Tunnel.objects.exists())

    def test_each_pair_gets_its_own_addresses(self):
        from apps.team import relay
        from apps.team.models import Tunnel
        for _ in range(5):
            relay.invite("boss")
        nets = {ipaddress.IPv4Network(f"{t.mine}/30", strict=False) for t in Tunnel.objects.all()}
        self.assertEqual(len(nets), 5)
        self.assertTrue(all(n.subnet_of(relay.POOL) for n in nets))

    def test_firewall_closes_partner_links_to_everything_but_the_box_page(self):
        from engine import nft

        from .test_engine import CFG
        rules = nft.render({**CFG, "team": {"enabled": True}})
        self.assertIn('iifname "ehs-p*" tcp dport { 80, 443 } counter accept', rules)
        self.assertIn('iifname "ehs-p*" counter drop comment "partner tunnels: never past the box"', rules)

    def test_agent_tunnel_commands_validate_everything(self):
        from agent.core import Agent, RecordingRunner
        ag = Agent(runner=RecordingRunner(), state_file="/dev/null")
        key = "A" * 43 + "="
        ok = dict(iface="ehs-pa1b2c3", private_key=key, address="10.252.7.2/32", peer_key=key,
                  endpoint="relay.example:40001", allowed="10.252.7.1/32")
        self.assertTrue(ag.cmd_link_partner_up(**ok)["up"])
        for bad in ({"iface": "eth0"}, {"address": "10.252.7.0/24"}, {"allowed": "0.0.0.0/0"},
                    {"endpoint": "x;rm -rf /:1"}, {"private_key": "nope"}):
            with self.assertRaises(ValueError):
                ag.cmd_link_partner_up(**{**ok, **bad})
        self.assertIn("ehs-pa1b2c3", ag.cmd_link_partner_status()["tunnels"])


class PagesTests(Base):
    def test_the_modules_pages(self):
        u = get_user_model().objects.create_superuser("boss2", "b2@x.gm", "pw")
        self.client.force_login(u)
        for url, text in (("/team/", "At a glance"), ("/team/partners/", "How partners work"),
                          ("/team/pair/", "A partner anywhere, through the relay"),
                          ("/team/tunnels/", "The relay for other sites"), ("/team/settings/", "How this box works")):
            r = self.client.get(url)
            self.assertContains(r, text, msg_prefix=url)
            self.assertContains(r, 'class="tm-tabs"', msg_prefix=url)
        r = self.client.post("/team/", {"action": "relay", "relay_mode": "off", "next": "/team/tunnels/"})
        self.assertEqual(r["Location"], "/team/tunnels/")
        self.assertEqual(TeamSettings.get().relay_mode, "off")
