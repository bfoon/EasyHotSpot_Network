"""The emergency app on a MikroTik's Wi-Fi, before any voucher (22 Dec 2026: "not connecting even though I am on the
Wi-Fi that allows SOS"). The router routes its customers to the box with their own address (172.16.x.x) — no NAT on
its local side — so the box must know them as that router's customers, let them through its firewall and answer
them back through the router."""
import shutil
import subprocess

from apps.mikrotik.models import MikroTik
from apps.mikrotik.services import locate
from apps.panic.models import SosDevice
from apps.panic.services import core
from engine import routing

from .test_panic import Base, on

VIEW = {"servers": [{"name": "hs", "interface": "bridge-hotspot", "profile": "hsprof", "address-pool": "hs-pool",
                     "disabled": "false"}],
        "profiles": [{"name": "hsprof", "dns-name": "taptap.wifi", "hotspot-address": "172.16.0.1"}],
        "addresses": [{"address": "172.16.0.1/21", "interface": "bridge-hotspot", "disabled": "false"}]}


class RouterCustomerTests(Base):
    def setUp(self):
        super().setUp()
        on("mikrotik")
        core._routers["at"] = 0
        self.mt = MikroTik.objects.create(name="TapTap K", host="10.10.10.1", radius_secret="s", mode="hotspot",
                                          setup={"hotspot_view": VIEW, "addresses": ["10.10.10.1", "172.16.0.1"]})

    def test_a_phone_on_the_routers_wifi_without_a_voucher_gets_in(self):
        r = self.phone("172.16.3.44", "Awa")
        self.assertEqual(r.status_code, 200, r.content)
        me = r.json()["info"]["me"]
        self.assertEqual(me["network"], "TapTap K")
        self.assertFalse(me["signed"])                       # no voucher: still in, that's the point
        d = SosDevice.objects.get()
        self.assertEqual((d.ip, d.network_name), ("172.16.3.44", "TapTap K"))
        t = r.json()["token"]
        self.assertEqual(self.call(t, "/sos/api/feed", method="get", ip="172.16.3.44").status_code, 200)
        self.assertEqual(self.call(t, "/sos/api/panic", {"kind": "help"}, ip="172.16.3.44").status_code, 201)

    def test_elsewhere_is_still_refused_and_says_what_the_box_saw(self):
        r = self.phone("172.16.9.5")                         # just outside the router's 172.16.0.0/21
        self.assertEqual(r.status_code, 403)
        self.assertIn("172.16.9.5", r.json()["error"])
        self.assertEqual(self.phone("203.0.113.9").status_code, 403)
        MikroTik.objects.update(enabled=False)
        core._routers["at"] = 0
        self.assertEqual(self.phone("172.16.3.44").status_code, 403)

    def test_only_private_networks_of_a_sane_size(self):
        self.mt.setup = {"hotspot_view": {"addresses": [{"address": "41.223.1.1/24"}, {"address": "10.0.0.1/8"},
                                                        {"address": "10.70.0.1/23", "disabled": "true"},
                                                        {"address": "100.64.5.1/24"}, {"address": "junk"}]},
                         "cache": {"nets": ["172.16.0.0/21"]}}
        self.assertEqual([str(n) for n in locate.customers_of(self.mt)], ["100.64.5.0/24", "172.16.0.0/21"])

    def test_the_firewall_lets_them_in_and_replies_go_back_through_the_router(self):
        from apps.core.services.config_builder import build_cfg
        from engine import nft
        cfg = build_cfg()
        self.assertEqual(cfg["mikrotik"]["customers"], ["172.16.0.0/21"])
        self.assertEqual(cfg["mikrotik"]["routes"], [{"dst": "172.16.0.0/21", "via": "10.10.10.1"}])
        text = nft.render({**cfg, "wans": [{"name": "w", "iface": "eth0", "mark": 1}],
                           "lans": [{"name": "l", "iface": "br-lan", "cidr": "10.20.0.1/24", "zone": "lan"}]})
        self.assertIn("set mt_hs { type ipv4_addr; flags interval; auto-merge; elements = { 172.16.0.0/21 }; }", text)
        self.assertIn("ip saddr @mt_hs tcp dport { 80, 443 } counter accept", text)
        if shutil.which("nft") and shutil.which("unshare"):
            r = subprocess.run(["unshare", "-rn", "nft", "-c", "-f", "-"], input=text, capture_output=True, text=True)
            if r.returncode != 0 and "Operation not permitted" not in r.stderr:
                self.fail(r.stderr[-1500:])
        cmds = routing.router_route_cmds(cfg["mikrotik"]["routes"])
        self.assertEqual(cmds, ["ip -4 route flush proto 186 2>/dev/null || true",
                                "ip -4 route replace 172.16.0.0/21 via 10.10.10.1 proto 186 metric 450 2>/dev/null || true"])
        # a router customers' network that is one of the box's own is the box's business, not the router's
        self.market.cidr = "172.16.0.1/21"
        self.market.save()
        self.assertEqual((locate.customer_nets(), locate.customer_routes()), ([], []))

    def test_the_agent_refreshes_them_live(self):
        from agent.core import Agent, RecordingRunner

        class Run(RecordingRunner):
            def run(self, cmd, input_text=None, timeout=60, check=False):
                if input_text:
                    self.nft = input_text
                return super().run(cmd, input_text, timeout, check)
        run = Run()
        Agent(runner=run, state_file="/dev/null").cmd_mt_sets(
            nas=["10.10.10.1"], flows=[], cache=[], customers=["172.16.0.0/21"],
            routes=[{"dst": "172.16.0.0/21", "via": "10.10.10.1"}])
        self.assertIn("add element inet ehs mt_hs { 172.16.0.0/21 }", run.nft)
        ran = [c if isinstance(c, str) else " ".join(c) for c in run.commands]
        self.assertTrue(any("route replace 172.16.0.0/21 via 10.10.10.1 proto 186" in c for c in ran), ran)

    def test_watch_only_routers_customers_count_too(self):
        self.mt.mode = "monitor"
        self.mt.save()
        core._routers["at"] = 0
        self.assertEqual(self.phone("172.16.3.44").status_code, 200)
        self.assertEqual(locate.customer_nets(), [])         # but the box changes nothing for a router it only watches
