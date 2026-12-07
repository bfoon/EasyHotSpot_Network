import shutil
import subprocess
import sys
from pathlib import Path

from django.test import SimpleTestCase

from agent.core import Agent, RecordingRunner
from engine import dnsmasq, networkd, nft, routing, tc
from engine.util import ConfigError

CFG = {
    "wans": [{"name": "fibre", "iface": "eth0", "gateway": "192.168.1.1", "weight": 3, "mark": 1, "mode": "balance", "up": True, "sqm": True, "up_kbps": 20000},
             {"name": "gamtel", "iface": "eth1", "gateway": "192.168.8.1", "weight": 1, "mark": 2, "mode": "balance", "up": True},
             {"name": "lte", "iface": "wwan0", "weight": 1, "mark": 3, "mode": "failover", "priority": 5}],
    "lb_mode": "host",
    "lans": [{"name": "lan", "iface": "br-lan", "cidr": "10.10.0.1/24", "zone": "lan", "dhcp": {"start": "10.10.0.100", "end": "10.10.0.200"}},
             {"name": "hs", "iface": "br-hs", "cidr": "10.20.0.1/22", "zone": "hotspot", "shaping": True, "total_kbps": 50000,
              "dhcp": {"start": "10.20.0.10", "end": "10.20.3.250", "netmask": "255.255.252.0", "lease": "1h"}}],
    "bridges": [{"name": "br-hs", "ports": ["eth2", "eth3"], "isolate_ports": True}],
    "vlans": [{"name": "vlan30", "parent": "eth4", "vid": 30}],
    "hotspot": {"ifaces": ["br-hs"], "redirect_port": 8880, "walled_nets": ["41.223.0.0/16"], "walled_domains": ["wave.com"],
                "bypass_macs": ["AA:BB:CC:DD:EE:FF"], "blocked_macs": ["11:22:33:44:55:66"]},
    "mgmt": {"zones": ["lan"], "ports": [22, 80, 443], "allow_from": ["203.0.113.5"]},
    "rules": [{"chain": "forward", "src_zone": "hotspot", "dst_zone": "wan", "dst_list": "social", "action": "drop",
               "schedule": {"days": [0, 1, 2, 3, 4], "start": "08:00", "end": "17:00"}, "log": True, "comment": "no social in work hours"},
              {"chain": "input", "proto": "tcp", "dport": "8291", "action": "reject"}],
    "forwards": [{"wan": "fibre", "proto": "both", "ext_port": "8443", "to_ip": "10.10.0.5", "to_port": 443}],
    "address_lists": {"social": ["157.240.0.0/16", "31.13.24.0/21"]},
    "wan_pins": [{"wan": "gamtel", "dst": "196.46.0.0/16"}],
    "protect": {"bruteforce": True, "conn_limit_per_client": 400},
    "dns_hijack": True,
    "dns": {"upstream": ["1.1.1.1"], "safe_search": True, "blocked_domains": ["bad.example.com"]},
    "static_leases": [{"mac": "aa:bb:cc:00:11:22", "ip": "10.10.0.5", "name": "nvr"}],
}


class RendererTests(SimpleTestCase):
    def test_nft_ruleset_is_valid_nftables(self):
        text = nft.render(CFG)
        self.assertIn("set hs_auth", text)
        self.assertIn("jhash ip saddr mod 4 map { 0-2 : 0x1, 3 : 0x2 }", text)  # weighted sticky balancing
        self.assertIn('meta hour "08:00"-"17:00"', text)
        self.assertIn("fib daddr type local return", text)  # portal itself never redirected
        if shutil.which("nft"):
            r = subprocess.run(["nft", "-c", "-f", "-"], input=text, capture_output=True, text=True)
            if "Operation not permitted" not in r.stderr:
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_failover_only_when_balance_links_down(self):
        cfg = {**CFG, "wans": [dict(w, up=False) if w["mode"] == "balance" else w for w in CFG["wans"]]}
        text = nft.render(cfg)
        self.assertIn("ct mark set 0x3", text)  # LTE takes over
        script = routing.default_route_cmds(cfg)[0]
        self.assertIn("ip route replace default via $G3 dev wwan0 onlink", script)   # LTE gateway learnt from its lease

    def _run_with_fake_ip(self, script, tables):
        """Execute a generated routing script against a fake `ip` that knows only DHCP-learnt routes."""
        import os
        import tempfile
        d = tempfile.mkdtemp()
        log = os.path.join(d, "calls")
        fake = os.path.join(d, "ip")
        with open(fake, "w") as fh:
            fh.write("#!/bin/bash\n" f"echo \"$*\" >> {log}\n"
                     'if [ "$1 $2 $3 $4 $5" = "-4 route show table 101" ]; then ' + (f'echo "default via {tables[101]} dev eth0 proto dhcp"' if 101 in tables else "true") + "; fi\n"
                     'if [ "$1 $2 $3 $4 $5" = "-4 route show table 102" ]; then ' + (f'echo "default via {tables[102]} dev eth1 proto dhcp"' if 102 in tables else "true") + "; fi\n"
                     'if [ "$1 $2 $3" = "-4 -o addr" ]; then echo "2: $5 inet 192.168.9.7/24 brd x"; fi\n')
        os.chmod(fake, 0o755)
        r = subprocess.run(["bash", "-c", script], env={"PATH": f"{d}:/usr/bin:/bin"}, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return open(log).read() if os.path.exists(log) else ""

    def test_dhcp_gateways_are_learnt_at_run_time(self):
        cfg = {"wans": [{"name": "a", "iface": "eth0", "mark": 1, "proto": "dhcp", "weight": 3},
                        {"name": "b", "iface": "eth1", "mark": 2, "proto": "dhcp", "weight": 1}]}
        calls = self._run_with_fake_ip(routing.default_route_cmds(cfg)[0], {101: "192.168.1.1", 102: "10.64.0.1"})
        self.assertIn("route replace default nexthop via 192.168.1.1 dev eth0 onlink weight 3 nexthop via 10.64.0.1 dev eth1 onlink weight 1", calls)
        # only one line has a lease yet -> default uses that one alone, never a gateway-less route
        calls = self._run_with_fake_ip(routing.default_route_cmds(cfg)[0], {102: "10.64.0.1"})
        self.assertIn("route replace default nexthop via 10.64.0.1 dev eth1 onlink weight 1", calls)
        self.assertNotIn("dev eth0 weight", calls)
        single = {"wans": [{"name": "a", "iface": "eth0", "mark": 1, "proto": "dhcp"}]}
        calls = self._run_with_fake_ip("\n".join(routing.refresh_cmds(single)), {101: "10.0.2.2"})
        self.assertIn("route replace default via 10.0.2.2 dev eth0 onlink", calls)
        self.assertIn("rule add pref 2001 from 192.168.9.7 lookup 101", calls)
        calls = self._run_with_fake_ip("\n".join(routing.refresh_cmds(single)), {})
        self.assertNotIn("route replace default", calls)          # no lease yet: leave routing alone

    def test_dhcp_wan_keeps_its_gateway_and_dns(self):
        files = networkd.render({"wans": [{"name": "a", "iface": "eth0", "mark": 1, "proto": "dhcp"}], "lans": []})
        body = files["50-ehs-eth0.network"]
        self.assertIn("UseRoutes=yes", body)
        self.assertIn("RouteTable=101", body)
        self.assertIn("UseDNS=yes", body)

    def test_injection_rejected(self):
        bad = {**CFG, "lans": [{"name": "x", "iface": 'eth0"; flush ruleset', "cidr": "10.0.0.1/24", "zone": "lan"}]}
        with self.assertRaises(ConfigError):
            nft.render(bad)
        with self.assertRaises(ConfigError):
            dnsmasq.render({**CFG, "dns": {"blocked_domains": ["evil.com\nconf-file=/etc/shadow"]}})

    def test_dnsmasq_has_captive_option_and_walled_garden(self):
        text = dnsmasq.render(CFG)
        self.assertIn('114,"http://login.hotspot/portal/api/captive"', text)
        self.assertIn("nftset=/wave.com/4#inet#ehs#hs_walled", text)
        self.assertIn("dhcp-host=aa:bb:cc:00:11:22,10.10.0.5,nvr", text)

    def test_networkd_and_tc(self):
        files = networkd.render(CFG)
        self.assertIn("50-ehs-br-hs.netdev", files)
        self.assertIn("Isolated=yes", files["50-ehs-br-hs-port-eth2.network"])
        self.assertIn("50-ehs-vlan30.netdev", files)
        cmds = tc.base_cmds(CFG)
        self.assertTrue(any("cake bandwidth 20000kbit" in c for c in cmds))
        add = tc.client_add_cmds("br-hs", 0x20, "10.20.0.50", 2048, 1024)
        self.assertTrue(any("match ip dst 10.20.0.50/32" in c for c in add))


class AgentSafeApplyTests(SimpleTestCase):
    def test_apply_then_rollback_restores_previous_files(self):
        r = RecordingRunner()
        a = Agent(runner=r, state_file="/dev/null")
        b1 = {"files": {"/etc/easyhotspot/x.conf": "one"}, "nft": "table inet ehs {}", "cmds": []}
        b2 = {"files": {"/etc/easyhotspot/x.conf": "two"}, "nft": "table inet ehs {}", "cmds": []}
        self.assertTrue(a.handle({"cmd": "apply", "args": {"bundle": b1}})["ok"])
        self.assertTrue(a.handle({"cmd": "apply", "args": {"bundle": b2, "confirm_timeout": 60}})["ok"])
        self.assertEqual(r.files["/etc/easyhotspot/x.conf"], "two")
        self.assertTrue(a.pending_confirm)
        a.handle({"cmd": "rollback"})
        self.assertEqual(r.files["/etc/easyhotspot/x.conf"], "one")
        self.assertIsNone(a.pending_confirm)

    def test_refuses_writes_outside_allowed_paths(self):
        a = Agent(runner=RecordingRunner(), state_file="/dev/null")
        res = a.handle({"cmd": "apply", "args": {"bundle": {"files": {"/etc/shadow": "x"}}}})
        self.assertFalse(res["ok"])
        self.assertFalse(a.handle({"cmd": "service", "args": {"name": "sshd; rm -rf /", "action": "restart"}})["ok"])
        self.assertFalse(a.handle({"cmd": "diag", "args": {"kind": "ping", "target": "1.1.1.1;reboot"}})["ok"])

    def test_login_allocates_shaper_and_restores_after_reapply(self):
        r = RecordingRunner()
        a = Agent(runner=r, state_file="/dev/null")
        a.handle({"cmd": "hs_login", "args": {"ip": "10.20.0.9", "iface": "br-hs", "timeout": 3600, "down_kbps": 2048, "up_kbps": 512}})
        self.assertTrue(any("hs_auth { 10.20.0.9 timeout 3600s }" in c for c in r.commands))
        r.commands.clear()
        a.handle({"cmd": "apply", "args": {"bundle": {"files": {}, "nft": "table inet ehs {}", "cmds": []}}})
        self.assertTrue(any("hs_auth { 10.20.0.9" in c for c in r.commands), "client must be re-admitted after reload")
        a.handle({"cmd": "hs_logout", "args": {"ip": "10.20.0.9"}})
        self.assertNotIn("10.20.0.9", a.state["clients"])
