import asyncio
import tempfile
import time
import unittest
from unittest.mock import patch

from agent.core import Agent, RecordingRunner
from agent.heal import Guard
from agent.wanmon import WanMonitor
from apps.proxy.engine.cache import Store
from apps.proxy.engine.http1 import Headers
from apps.proxy.engine.server import Engine, _valid_slice
from engine import nft


class GatewayChecks(unittest.TestCase):
    def setUp(self):
        self.runner = RecordingRunner()
        self.agent = Agent(self.runner, "/dev/null")
        self.ip = "10.0.0.20"
        self.mac = "02:11:22:33:44:55"

    def test_replaced_session_gets_new_expiry_even_at_same_rate(self):
        self.agent.cmd_hs_login(self.ip, "br-hs", self.mac, session_id="before")
        self.agent.cmd_hs_sync([dict(ip=self.ip, mac=self.mac, iface="br-hs", session="after",
                                     timeout=60, down_kbps=0, up_kbps=0)])
        active = self.agent.state["clients"][self.ip]
        self.assertEqual(active["session"], "after")
        self.assertGreater(active["expires"], time.time())
        self.assertTrue(any("hs_auth" in c and "timeout 60s" in c for c in self.runner.commands))

    def test_restore_expiry_boundary(self):
        self.agent.cmd_hs_login(self.ip, "br-hs", self.mac, timeout=10)
        expiry = self.agent.state["clients"][self.ip]["expires"]
        self.runner.commands.clear()
        with patch("agent.core.time.time", return_value=expiry - 0.2):
            self.agent._restore_clients()
        self.assertTrue(any("hs_auth" in c and "timeout 1s" in c for c in self.runner.commands))
        with patch("agent.core.time.time", return_value=expiry):
            self.agent._restore_clients()
        self.assertNotIn(self.ip, self.agent.state["clients"])

    def test_forward_gate_is_before_established_accept(self):
        rules = nft.render({"hotspot": {"ifaces": ["br-hs"]}}).split("chain forward {")[1]
        before = rules.split("ct state established,related accept")[0]
        self.assertIn("ip saddr @hs_metered ip saddr != @hs_auth", before)
        self.assertIn("ip daddr @hs_metered ip daddr != @hs_auth", before)
        self.assertIn("@hs_blocked_mac", before)

    def test_release_exact_lease_only(self):
        self.runner.files["/var/lib/misc/easyhotspot.leases"] = f"1900000000 {self.mac} {self.ip} phone 01:02"
        with self.assertRaises(ValueError):
            self.agent.cmd_release_lease("10.0.0.21", self.mac, "br-hs")
        self.agent.cmd_release_lease(self.ip, self.mac, "br-hs")
        self.assertEqual(self.runner.commands[-1], ["/usr/bin/dhcp_release", "br-hs", self.ip, self.mac, "01:02"])

    def test_transient_service_not_healed(self):
        guard = Guard(self.agent)
        guard.uptime = lambda: 999
        guard.updating = lambda: False
        def step(state, now):
            output = f"Id=nginx.service\nLoadState=loaded\nUnitFileState=enabled\nActiveState={state}"
            guard.run = lambda *a, **kw: (0, output, "")
            guard.heal_units(now)
        step("failed", 100)
        step("failed", 160)
        step("activating", 220)
        unit = guard.st["units"]["nginx"]
        self.assertEqual(unit["tries"], [160])
        self.assertNotIn("healed", unit)
        step("active", 280)
        self.assertEqual(unit["healed"], 1)

    def test_wan_change_does_not_flush_healthy_connections(self):
        cfg = {"wans": [dict(name="a", iface="eth0", mark=1), dict(name="b", iface="eth1", mark=2)]}
        mon = WanMonitor(self.agent)
        self.assertTrue(mon.reroute(cfg, {"a": {"up": False}, "b": {"up": True}}))
        commands = [c for c in self.runner.commands if c.startswith("conntrack")]
        self.assertEqual(len(commands), 1)
        self.assertIn("--mark 1/255", commands[0])

    def test_private_or_misaligned_range_rejected(self):
        h = Headers([("Content-Range", "bytes 1-3/5")])
        self.assertFalse(_valid_slice(h, b"abc", 0, 2, 5))
        self.assertTrue(_valid_slice(h, b"abc", 1, 3, 5))
        h.set("Cache-Control", "private")
        self.assertFalse(_valid_slice(h, b"abc", 1, 3, 5))

    def test_simultaneous_updates_share_one_fetch(self):
        async def run(root):
            proxy = Engine(store=Store(root, 1 << 20))
            ctx = {"h": Headers([]), "host": "dl.delivery.mp.microsoft.com", "port": 80,
                   "path": "/update.cab", "keep": False}
            async def fetch(*args):
                await asyncio.sleep(0.02)
                return 206, "", Headers([("Content-Range", "bytes 0-2/3")]), b"abc", None
            with patch.object(proxy, "_fetch_range", side_effect=fetch) as download, \
                    patch.object(proxy, "_stream_update", return_value=True):
                await asyncio.gather(*(proxy.serve_download(None, None, ctx, "windows") for _ in range(8)))
                self.assertEqual(download.await_count, 1)
        with tempfile.TemporaryDirectory() as root:
            asyncio.run(run(root))
