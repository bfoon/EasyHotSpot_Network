"""EasyHotSpot Shield: IDS/IPS config, ingestion of real Suricata output, scoring, active response,
guardrails, posture and the web pages.  tests/fixtures/eve_sample.json is real Suricata 7.0.3
output for the attack pcap built by tests/fixtures/make_ids_pcap.py."""
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TransactionTestCase

from agent import client as agent
from apps.hotspot.models import Plan, Session, Voucher
from apps.network.models import Network, WanLink
from apps.security.models import BlockedHost, Finding, Incident, SecurityEvent, SecuritySettings, Suppression, UserNotice
from apps.security.services import posture
from apps.security.services.ingest import from_ssh_journal, ingest_eve_line, record
from apps.security.services.response import BlockRefused, block, note_admin_ip, protected_reason, unblock
from engine import nft, suricata

EVE = (Path(__file__).parent / "fixtures" / "eve_sample.json").read_text().splitlines()


def cfg(mode="ids", policy="balanced"):
    return {"ids": {"mode": mode, "policy": policy, "suppress": [{"sid": 9000005, "ip": "10.20.0.9"}]},
            "lans": [{"name": "hs", "iface": "br-hs", "cidr": "10.20.0.1/22", "zone": "hotspot"},
                     {"name": "lan", "iface": "br-lan", "cidr": "10.10.0.1/24", "zone": "lan"}],
            "wans": [{"name": "wan1", "iface": "eth0", "address": "192.168.1.125/24", "enabled": True, "mark": 1,
                      "proto": "dhcp", "snat_ip": None}],
            "hotspot": {"ifaces": ["br-hs"]}, "mgmt": {"ssh_port": 22}}


class EngineTests(TransactionTestCase):
    def test_render_modes(self):
        off = suricata.render(cfg("off"))
        self.assertTrue(all(v is None for v in off.values()))                 # turning off removes the files
        on = suricata.render(cfg("ids"))
        y = on["/etc/easyhotspot/suricata/suricata.yaml"]
        self.assertIn('HOME_NET: "[10.20.0.0/22,10.10.0.0/24]"', y)
        self.assertIn("interface: br-hs", y)
        self.assertIn("interface: eth0", y)                                  # WAN watched too
        self.assertIn("--af-packet", on["/etc/easyhotspot/suricata/mode.env"])
        self.assertIn("suppress gen_id 1, sig_id 9000005, track by_src, ip 10.20.0.9",
                      on["/etc/easyhotspot/suricata/threshold.config"])
        rules = on["/etc/easyhotspot/suricata/easyhotspot.rules"]
        self.assertNotIn("\ndrop ", rules)                                    # IDS: alert only
        ips = suricata.render(cfg("ips", "balanced"))
        self.assertIn("-q 0 -q 1", ips["/etc/easyhotspot/suricata/mode.env"])
        r = ips["/etc/easyhotspot/suricata/easyhotspot.rules"]
        self.assertIn("drop tcp $HOME_NET any -> $EXTERNAL_NET any (msg:\"EHS Crypto-mining", r)
        self.assertIn("alert tcp $HOME_NET any -> $EHS_GATEWAYS", r)            # recon stays alert in balanced
        self.assertIn("re:classtype:trojan-activity", ips["/etc/easyhotspot/suricata/drop.conf"])
        self.assertEqual(suricata.render(cfg("ips", "monitor"))["/etc/easyhotspot/suricata/drop.conf"].count("re:"), 0)

    def test_nft_sets_and_ips_chain(self):
        base = {**cfg("ids"), "rules": [], "forwards": [], "protect": {}, "dns": {}}
        rs = nft.render(base)
        self.assertIn("set ids_block { type ipv4_addr; flags timeout; counter; }", rs)
        self.assertIn("ip saddr @ids_block counter drop", rs)
        self.assertIn("ip saddr @ids_quarantine counter drop", rs)
        self.assertNotIn("queue flags", rs)
        rs = nft.render({**base, "ids": {"mode": "ips"}})
        self.assertIn("type filter hook forward priority 10; policy accept;", rs)
        self.assertIn('iifname { "br-hs", "br-lan" } counter queue flags bypass,fanout to 0-1', rs)

    def test_agent_block_survives_reapply(self):
        a = agent.dry_agent()
        a.state["ids"] = {}
        a.runner.commands.clear()
        a.handle({"cmd": "ids_block", "args": {"ip": "203.0.113.9", "seconds": 600}})
        self.assertIn("nft add element inet ehs ids_block { 203.0.113.9 timeout 600s }", a.runner.commands)
        a.runner.commands.clear()
        a._restore_clients()                                                  # after an Apply recreated the sets
        self.assertTrue(any("ids_block { 203.0.113.9 timeout" in c for c in a.runner.commands))
        a.handle({"cmd": "ids_sync", "args": {"items": [{"ip": "198.51.100.1", "seconds": 60}]}})
        self.assertEqual(set(a.state["ids"]), {"198.51.100.1"})


class ShieldTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.hs = Network.objects.create(name="Hotspot", iface="br-hs", cidr="10.20.0.1/22", zone="hotspot",
                                         dhcp_start="10.20.0.10", dhcp_end="10.20.3.250")
        Network.objects.create(name="Office", iface="br-lan", cidr="10.10.0.1/24", zone="mgmt",
                               dhcp_start="10.10.0.100", dhcp_end="10.10.0.200")
        WanLink.objects.create(name="wan1", iface="eth0", proto="dhcp", gateway="192.168.1.1", address="192.168.1.125/24")
        plan = Plan.objects.create(name="Day", price=10, minutes=1440)
        self.v = Voucher.objects.create(code="INFECT1", plan=plan, status="active")
        self.sess = Session.objects.create(voucher=self.v, ip="10.20.0.50", mac="02:00:00:00:00:50",
                                           network=self.hs, down_kbps=4000, up_kbps=1000)

    def ingest_all(self):
        for line in EVE:
            ingest_eve_line(line)

    def test_real_suricata_alerts_become_incidents_and_response(self):
        self.ingest_all()
        sigs = set(SecurityEvent.objects.filter(source="ids").values_list("signature", flat=True))
        self.assertEqual(sigs, {"EHS Rogue DHCP server answering on the network",
                                "EHS Client scanning Telnet (IoT botnet behaviour)",
                                "EHS Crypto-mining (stratum) from a client",
                                "EHS Web scanner probing the box", "EHS SSH brute force against the box"})
        mine = SecurityEvent.objects.get(sid=9000004)
        self.assertEqual((mine.direction, mine.severity, mine.who), ("outbound", 2, "INFECT1"))
        # one incident per attacker
        self.assertEqual(Incident.objects.filter(attacker="203.0.113.66").count(), 1)
        inc = Incident.objects.get(attacker="10.20.0.50")
        self.assertEqual(inc.event_count, 2)
        self.assertTrue(inc.title.startswith("Infected client?"))
        # 2 high events = 100 points → the infected hotspot client is quarantined, not just IP-blocked
        bh = BlockedHost.objects.get(ip="10.20.0.50", active=True)
        self.assertEqual((bh.kind, bh.by, bh.mac), ("quarantine", "auto", "02:00:00:00:00:50"))
        self.sess.refresh_from_db()
        self.assertEqual(self.sess.status, "ended")
        self.assertTrue(UserNotice.for_client(ip="10.20.0.50").exists())
        # …and it cannot log in again until released
        from apps.hotspot.services.auth import LoginError, login_voucher
        with self.assertRaisesRegex(LoginError, "paused by the network's security system"):
            login_voucher("INFECT1", "10.20.0.50", "02:00:00:00:00:50")
        # the internet scanner has only 30 points: watched, not blocked
        self.assertFalse(BlockedHost.objects.filter(ip="203.0.113.66").exists())
        unblock("10.20.0.50")
        self.assertFalse(BlockedHost.objects.filter(ip="10.20.0.50", active=True).exists())
        self.assertFalse(UserNotice.for_client(ip="10.20.0.50").exists())

    def test_ips_drop_record_not_double_counted(self):
        import json
        alert = json.loads(EVE[0])
        alert["alert"]["action"] = "blocked"
        drop = dict(alert, event_type="drop")
        ingest_eve_line(json.dumps(alert))
        ingest_eve_line(json.dumps(drop))
        e = SecurityEvent.objects.get(sid=9000001)
        self.assertEqual((e.action, e.count), ("dropped", 1))

    def test_repeats_aggregate(self):
        for _ in range(5):
            ingest_eve_line(EVE[0])
        e = SecurityEvent.objects.get(sid=9000001)
        self.assertEqual(e.count, 5)

    def test_guardrails(self):
        for ip, why in (("10.20.0.1", "gateway"), ("10.10.0.77", "management network"), ("192.168.1.1", "WAN"),
                        ("1.1.1.1", "DNS"), ("255.255.255.255", "broadcast")):
            with self.assertRaises(BlockRefused, msg=ip) as e:
                block(ip, "test")
            self.assertIn(why, str(e.exception))
        note_admin_ip("198.51.100.7")
        self.assertIn("administrator", protected_reason("198.51.100.7"))
        ss = SecuritySettings.get()
        ss.whitelist = "203.0.113.0/24"
        ss.save()
        self.assertIn("whitelist", protected_reason("203.0.113.5"))
        bh = block("198.51.100.99", "manual test", by="manual", minutes=30)
        self.assertEqual(bh.kind, "ip")
        self.assertIn("nft add element inet ehs ids_block { 198.51.100.99 timeout 1800s }",
                      agent.dry_agent().runner.commands)

    def test_repeat_offender_doubles(self):
        b1 = block("198.51.100.20", "x", by="auto")
        unblock(b1)
        b2 = block("198.51.100.20", "x", by="auto")
        self.assertEqual(b2.strikes, 2)
        self.assertAlmostEqual((b2.until - b2.created).total_seconds() / 60, 120, delta=1)

    def test_suppression(self):
        Suppression.objects.create(sid=9000001, reason="our second DHCP server")
        cache.delete("security:suppressions")
        self.assertIsNone(ingest_eve_line(EVE[0]))
        self.assertFalse(SecurityEvent.objects.filter(sid=9000001).exists())
        self.assertEqual(Suppression.objects.get().hits, 1)

    def test_ssh_and_admin_logins(self):
        ev = from_ssh_journal({"MESSAGE": "Failed password for invalid user admin from 203.0.113.80 port 51234 ssh2"})
        self.assertEqual((ev["src_ip"], ev["severity"]), ("203.0.113.80", 4))
        ok = from_ssh_journal({"MESSAGE": "Accepted publickey for root from 10.10.0.5 port 4242 ssh2"})
        self.assertEqual(ok["severity"], 5)
        record(ev)
        self.assertTrue(SecurityEvent.objects.filter(source="ssh", src_ip="203.0.113.80").exists())
        self.client.post("/login/", {"username": "nobody", "password": "x"}, REMOTE_ADDR="203.0.113.81")
        self.assertTrue(SecurityEvent.objects.filter(source="admin", signature__contains="nobody").exists())

    def test_portal_guessing_event(self):
        from apps.hotspot.services.auth import LoginError, login_voucher
        for i in range(10):
            try:
                login_voucher(f"WRONG{i}", "10.20.0.60", "02:00:00:00:00:60")
            except LoginError:
                pass
        e = SecurityEvent.objects.get(source="portal")
        self.assertIn("Voucher code guessing", e.signature)

    def test_posture_scan_and_fix(self):
        from apps.firewall.models import FirewallSettings
        p = mock.patch("apps.security.services.antimalware.engine_ready", return_value=True)   # this box has ClamAV
        p.start()
        self.addCleanup(p.stop)
        fs = FirewallSettings.get()
        fs.isolate_hotspot, fs.wan_access = False, True
        fs.save()
        get_user_model().objects.create_superuser("owner", "", "easyhotspot")
        s = posture.scan(facts={"ssh_permitrootlogin": "yes", "ntp_synced": True, "disk_used_pct": 40,
                                "unattended_upgrades": True})
        open_keys = set(Finding.objects.filter(status="open").values_list("key", flat=True))
        for k in ("factory_password", "hotspot_not_isolated", "mgmt_from_wan", "ids_off", "ssh_root_password"):
            self.assertIn(k, open_keys)
        msg = posture.fix("hotspot_not_isolated")
        self.assertIn("Isolated", msg.replace("isolated", "Isolated"))
        self.assertTrue(FirewallSettings.get().isolate_hotspot)
        s2 = posture.scan(facts={"ssh_permitrootlogin": "yes"})
        self.assertGreater(s2, s)
        with self.assertRaises(ValueError):
            posture.fix("factory_password")                                   # needs a human

    def test_pages(self):
        self.ingest_all()
        u = get_user_model().objects.create_superuser("adm", "", "Str0ng-pass!")
        self.client.force_login(u)
        for url in ("/security/", "/security/events/", "/security/events/?q=crypto&severity=2", "/security/incidents/",
                    "/security/blocked/", "/security/posture/", "/security/ids/", "/security/settings/",
                    "/security/suppressions/", "/security/notices/", "/security/suppressions/add/?sid=9000001",
                    "/security/score.json", "/security/?format=json"):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
        inc = Incident.objects.first()
        self.assertEqual(self.client.get(f"/security/incidents/{inc.pk}/").status_code, 200)
        csv = self.client.get("/security/events/?format=csv").content.decode()
        self.assertIn("EHS Crypto-mining", csv)
        r = self.client.post("/security/blocked/", {"action": "block", "ip": "10.20.0.1", "minutes": "60"})
        self.assertFalse(BlockedHost.objects.filter(ip="10.20.0.1").exists())    # refused, explained
        r = self.client.post(f"/security/incidents/{inc.pk}/", {"action": "status", "status": "false_positive"})
        self.assertTrue(Suppression.objects.exists())

    def test_apply_bundle_has_engine(self):
        from apps.core.services.config_builder import build_bundle, build_cfg
        ss = SecuritySettings.get()
        ss.mode = "ips"
        ss.save()
        b = build_bundle(build_cfg())
        self.assertIn("/etc/easyhotspot/suricata/suricata.yaml", b["files"])
        self.assertIn("queue flags bypass", b["nft"])
        self.assertTrue(any("systemctl enable ehs-suricata" in c for c in b["cmds"]))
        self.assertIn("/etc/easyhotspot/suricata/suricata.yaml", b["restart_if_changed"]["ehs-suricata"])
