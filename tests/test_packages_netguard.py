"""The box's own upkeep: the package engine (packaging/ehs-pkg.py) and its TapTap hotfixes, Net Guard's NetworkManager
hand-over, and finding MikroTiks on the LAN like WinBox (MNDP, MikroTik MACs) to add them with their SSH login."""
import hashlib
import importlib.util
import json
import os
import struct
import tempfile
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.test import SimpleTestCase, TestCase

ROOT = Path(__file__).resolve().parent.parent


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


PKG = load("ehs_pkg", "packaging/ehs-pkg.py")
NG = load("ehs_netguard", "packaging/ehs-netguard.py")


class PackageEngineTests(SimpleTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.patches = [mock.patch.object(PKG, "PUBKEY", str(d / "pub")), mock.patch.object(PKG, "REPORT", str(d / "r.json")),
                        mock.patch.object(PKG, "LIFELINE_TOKEN", str(d / "tok"))]
        for p in self.patches:
            p.start()
        self.key = Ed25519PrivateKey.generate()
        (d / "pub").write_text(self.key.public_key().public_bytes_raw().hex())

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def signed(self, **kw):
        hf = {"id": "HF-ABCDEFGH", "kind": "pkg", "aid": "EHS-AAAA", "title": "t", "issued": 1,
              "expires": 4102444800, "ops": [{"op": "retry", "packages": "failed"}]}
        hf.update(kw)
        hf["sig"] = self.key.sign(hashlib.sha256(PKG.canonical({k: v for k, v in hf.items() if k != "sig"})).digest()).hex()
        return hf

    def test_manifest_is_complete_and_parses(self):
        items = {i["pkg"]: i for i in PKG.manifest()}
        for core in ("python3", "postgresql", "redis-server", "nginx", "dnsmasq", "nftables", "systemd-resolved"):
            self.assertEqual(items[core]["tier"], "core", core)
        self.assertEqual((items["asterisk"]["recipe"], items["asterisk"]["backports"]), ("asterisk-source", True))
        old = [l.strip() for l in open(ROOT / "packaging/apt-packages.txt") if l.strip() and not l.startswith("#")]
        self.assertFalse(set(old) - set(items), "apt-packages.txt has packages the manifest lacks")
        self.assertTrue((ROOT / "packaging/recipes/asterisk-source.sh").exists())

    def test_hotfix_must_be_signed_for_this_box_and_fresh(self):
        self.assertEqual(PKG.check_hotfix(self.signed(), "EHS-AAAA"), (True, ""))
        self.assertFalse(PKG.check_hotfix(self.signed(), "EHS-BBBB")[0])
        self.assertFalse(PKG.check_hotfix(self.signed(expires=10), "EHS-AAAA")[0])
        bad = self.signed()
        bad["ops"] = [{"op": "retry", "packages": ["openssh-server"]}]            # changed after signing
        self.assertEqual(PKG.check_hotfix(bad, "EHS-AAAA"), (False, "signature does not match TapTap's key"))
        evil = self.signed(ops=[{"op": "deb", "package": "x", "url": "http://plain/x.deb", "sha256": "a" * 64}])
        self.assertFalse(PKG.check_hotfix(evil, "EHS-AAAA")[0])
        shell = self.signed(ops=[{"op": "shell", "cmd": "id"}])
        self.assertIn("unknown operation", PKG.check_hotfix(shell, "EHS-AAAA")[1])

    def test_failures_are_classified(self):
        self.assertEqual(PKG.classify("E: Package 'asterisk' has no installation candidate"), "no_candidate")
        self.assertEqual(PKG.classify("dpkg: error processing archive … end of file on stdin at conffile prompt"),
                         "conffile")
        self.assertEqual(PKG.classify("Temporary failure resolving 'deb.debian.org'"), "offline")

    def test_report_for_taptap_keeps_only_trouble(self):
        r = {"packages": {"asterisk": {"state": "failed", "tier": "feature", "reason": "no_candidate",
                                       "detail": "x" * 2000}},
             "hotfixes": {"HF-1": {"state": "applied", "reported": True}, "HF-2": {"state": "failed"}},
             "failed": ["asterisk"], "repos": {}}
        out = PKG._report_for_taptap(r)
        self.assertEqual(len(out["packages"]["asterisk"]["detail"]), 600)
        self.assertEqual(list(out["hotfixes"]), ["HF-2"])

    def test_acked_state_marks_reported(self):
        PKG.write_json(PKG.REPORT, {"hotfixes": {"HF-ABCDEFGH": {"state": "applied"}}})
        PKG.cmd_reported(mock.Mock(ids=["HF-ABCDEFGH:applying"]))                 # an older state: keep sending
        self.assertNotIn("reported", PKG.report()["hotfixes"]["HF-ABCDEFGH"])
        PKG.cmd_reported(mock.Mock(ids=["HF-ABCDEFGH:applied"]))
        self.assertTrue(PKG.report()["hotfixes"]["HF-ABCDEFGH"]["reported"])


class NetGuardTests(SimpleTestCase):
    def test_networkmanager_wifi_uplink_is_copied(self):
        with tempfile.TemporaryDirectory() as d:
            con = Path(d) / "Home.nmconnection"
            con.write_text("[connection]\nid=Home\ntype=wifi\ninterface-name=wlan0\n\n[wifi]\nssid=IEEE\n\n"
                           "[wifi-security]\nkey-mgmt=wpa-psk\npsk=password\n\n[ipv4]\nmethod=auto\n")
            boot, wpa = Path(d) / "10-ehs-bootstrap.network", Path(d) / "wpa"
            real_open = open

            def fake_open(path, *a, **k):
                p = str(path)
                if p.startswith("/etc/wpa_supplicant/"):
                    p = str(wpa / Path(p).name)
                return real_open(p, *a, **k)
            wpa.mkdir()
            with mock.patch.object(NG, "BOOTSTRAP", str(boot)), \
                    mock.patch.object(NG.glob, "glob", return_value=[str(con)]), \
                    mock.patch.object(NG, "default_route", return_value="wlan0"), \
                    mock.patch.object(NG, "sh", return_value=(0, "Home:wlan0:802-11-wireless\n")), \
                    mock.patch.object(NG.os, "makedirs"), mock.patch.object(NG.os, "chmod"), \
                    mock.patch("builtins.open", fake_open):
                NG.cmd_migrate_nm()
            self.assertIn("DHCP=ipv4", boot.read_text())
            conf = (wpa / "wpa_supplicant-wlan0.conf").read_text()
            self.assertIn("ssid=49454545", conf)                                    # "IEEE" as hex
            # IEEE 802.11i test vector: the passphrase is kept only as its hash
            self.assertIn("psk=f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e", conf)
            self.assertNotIn("password", conf)

    def test_hotspot_ports_never_get_a_dhcp_client(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "50-ehs-br-port-eth1.network").write_text("[Match]\nName=eth1\n\n[Network]\nBridge=br-hs\n")
            (Path(d) / "50-ehs-eth0.network").write_text("[Match]\nName=eth0\n\n[Network]\nDHCP=ipv4\n")
            (Path(d) / "50-ehs-eth2.network").write_text("[Match]\nName=eth2\n\n[Network]\nAddress=10.10.0.1/24\n")
            with mock.patch.object(NG, "NETWORKD", d):
                self.assertEqual(NG.candidates({"eth0": {}, "eth1": {}, "eth2": {}, "eth3": {}}), ["eth0", "eth3"])


def mndp_packet(mac, identity, ip, iface="ether2", version="7.16", board="hAP ac2", uptime=3600):
    def tlv(t, v):
        return struct.pack("!HH", t, len(v)) + v
    return (b"\0\0\0\0" + tlv(1, bytes.fromhex(mac.replace(":", ""))) + tlv(5, identity.encode())
            + tlv(7, version.encode()) + tlv(10, struct.pack("<I", uptime)) + tlv(12, board.encode())
            + tlv(16, iface.encode()) + (tlv(17, bytes(int(x) for x in ip.split("."))) if ip else b""))


class MikroTikFindTests(TestCase):
    def test_mndp_fields(self):
        from apps.mikrotik.services import locate
        nb = locate.parse_mndp(mndp_packet("4c:5e:0c:11:22:33", "Shop", "192.168.88.1"), "192.168.88.1")
        self.assertEqual((nb["identity"], nb["version"], nb["board"], nb["uptime"], nb["iface"], nb["ip"]),
                         ("Shop", "7.16", "hAP ac2", 3600, "ether2", "192.168.88.1"))

    def test_scan_says_how_the_box_reaches_each_router(self):
        import ipaddress

        from apps.mikrotik.services import adopt
        found = {"4c:5e:0c:00:00:01": {"mac": "4c:5e:0c:00:00:01", "identity": "OnLan", "ip": "10.20.0.9", "port": "br-hs"},
                 "4c:5e:0c:00:00:02": {"mac": "4c:5e:0c:00:00:02", "identity": "Factory", "ip": "192.168.88.1",
                                       "port": "eth2", "iface": "ether1"},
                 "4c:5e:0c:00:00:03": {"mac": "4c:5e:0c:00:00:03", "identity": "NoIP", "ip": "", "port": "eth3"}}
        nets = [("br-hs", ipaddress.IPv4Interface("10.20.0.1/22"))]
        with mock.patch.object(adopt, "_mndp_with_ports", return_value=found), \
                mock.patch.object(adopt, "box_networks", return_value=nets), \
                mock.patch("agent.client.call", return_value=[]), \
                mock.patch("apps.network.services.read_leases", return_value=[]):
            rows = {r["identity"]: r for r in adopt.scan(wait=0)}
        self.assertEqual(rows["OnLan"]["how"], "lan")
        self.assertEqual(rows["OnLan"]["box_ip"], "10.20.0.1")
        self.assertEqual((rows["Factory"]["how"], rows["Factory"]["router_port"]), ("borrow", "ether1"))
        self.assertEqual(rows["NoIP"]["how"], "ipv6")
        self.assertEqual(rows["NoIP"]["ipv6"], "fe80::4e5e:cff:fe00:3")              # EUI-64 from its MAC

    def test_mikrotik_macs_from_the_neighbour_table(self):
        from apps.mikrotik.services import adopt
        self.assertTrue(adopt.is_mikrotik_mac("4C:5E:0C:AA:BB:CC"))
        self.assertFalse(adopt.is_mikrotik_mac("00:11:22:33:44:55"))

    def test_firewall_lets_discovery_answers_in_off_the_internet(self):
        from engine import nft
        from tests.test_engine import CFG
        text = nft.render(CFG)
        wans = [w["iface"] for w in CFG["wans"] if w.get("enabled", True)]
        line = next(l for l in text.splitlines() if "MikroTik discovery" in l)
        self.assertIn("iifname != ", line)
        for w in wans:
            self.assertIn(f'"{w}"', line)


class BoxOpsTests(SimpleTestCase):
    def test_hotfix_handed_to_the_engine_not_run_by_the_web_app(self):
        from agent import boxops
        from agent.core import Agent, RecordingRunner
        a = Agent(runner=RecordingRunner(), state_file="/dev/null")
        self.assertEqual(a.cmd_pkg_hotfix({"id": "HF-ABCDEFGH", "ops": []}), {"started": False, "dry": True})
        with self.assertRaises(ValueError):
            a.cmd_pkg_hotfix({"id": "../../etc/passwd"})
        with self.assertRaises(ValueError):
            a.cmd_mt_reach_add("eth0;reboot", "192.168.88.1")
        self.assertIn("pkg_hotfix", boxops.OWN)


class NetworkManagerBesideTests(SimpleTestCase):
    """NetworkManager runs beside EasyHotSpot (default): Net Guard starts it again when it stops and tells it which
    cards are EasyHotSpot's; with `nm off` it is stopped as before."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        (d / "net").mkdir()
        (d / "net" / "50-ehs-br-hs.netdev").write_text("[NetDev]\nName=br-hs\nKind=bridge\n")
        (d / "net" / "50-ehs-br-hs-port-eth1.network").write_text("[Match]\nName=eth1\n\n[Network]\nBridge=br-hs\n")
        (d / "net" / "50-ehs-eth0.network").write_text("[Match]\nName=eth0\n\n[Network]\nDHCP=ipv4\n")
        self.patches = [mock.patch.object(NG, "NETWORKD", str(d / "net")),
                        mock.patch.object(NG, "NM_CONF", str(d / "nm.conf")),
                        mock.patch.object(NG, "NM_POLICY", str(d / "policy")),
                        mock.patch.object(NG, "BOOTSTRAP", str(d / "net" / "10-ehs-bootstrap.network")),
                        mock.patch.object(NG, "fix_resolv")]
        for p in self.patches:
            p.start()
        self.sent = []
        self.state = {"NetworkManager": "inactive", "systemd-resolved": "active", "systemd-networkd": "active"}

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def fake_sh(self, cmd, timeout=30):
        self.sent.append(cmd)
        if cmd[:2] == ["systemctl", "show"]:
            st = self.state.get(cmd[2])
            if st is None:
                return 0, "LoadState=not-found\n"
            return 0, f"ActiveState={st}\nUnitFileState=enabled\nLoadState=loaded\n"
        if cmd[:2] == ["systemctl", "start"]:
            self.state[cmd[2]] = "active"
        if cmd[:2] == ["systemctl", "stop"]:
            self.state[cmd[2]] = "inactive"
        return 0, ""

    def test_keep_restarts_it_and_gives_it_only_the_other_cards(self):
        with mock.patch.object(NG, "sh", self.fake_sh):
            self.assertEqual(NG.nm_policy(), "keep")                # installed and nobody chose: it stays
            NG.ensure_stack({})
        self.assertEqual(self.state["NetworkManager"], "active")     # someone stopped it: started again
        conf = Path(NG.NM_CONF).read_text()
        for n in ("br-hs", "eth1", "eth0"):
            self.assertIn(f"interface-name:{n}", conf)
        self.assertIn("dns=systemd-resolved", conf)
        self.assertNotIn(["systemctl", "stop", "NetworkManager"], self.sent)

    def test_off_keeps_it_off(self):
        Path(NG.NM_POLICY).write_text("off\n")
        self.state["NetworkManager"] = "active"
        with mock.patch.object(NG, "sh", self.fake_sh):
            NG.ensure_stack({})
        self.assertEqual(self.state["NetworkManager"], "inactive")

    def test_the_boot_uplink_goes_back_to_networkmanager_or_stays(self):
        boot = Path(NG.BOOTSTRAP)
        boot.write_text("[Match]\nName=enp3s0\n\n[Network]\nDHCP=ipv4\n")
        with mock.patch.object(NG, "sh", self.fake_sh), mock.patch.object(NG, "busy", return_value=""), \
                mock.patch.object(NG.time, "sleep"), mock.patch.object(NG, "reach", return_value=(True, True)):
            NG.hand_uplink_to_nm({})
        self.assertFalse(boot.exists())
        self.assertIn(["nmcli", "device", "connect", "enp3s0"], self.sent)
        boot.write_text("[Match]\nName=enp3s0\n\n[Network]\nDHCP=ipv4\n")
        with mock.patch.object(NG, "sh", self.fake_sh), mock.patch.object(NG, "busy", return_value=""), \
                mock.patch.object(NG.time, "sleep"), mock.patch.object(NG, "reach", return_value=(False, False)):
            NG.hand_uplink_to_nm({})
        self.assertTrue(boot.exists())                               # no internet through NetworkManager: put back
        self.assertTrue(Path(str(boot) + ".keep").exists())          # and never tried again


class NoAutoStartTests(SimpleTestCase):
    """Packages do not start their own services while EasyHotSpot installs them ([FAILED] suricata.service at first
    start); someone else's policy-rc.d is never touched."""

    def test_written_while_installing_then_gone(self):
        with tempfile.TemporaryDirectory() as d:
            pol = os.path.join(d, "policy-rc.d")
            with mock.patch.object(PKG, "POLICY_RC", pol):
                with PKG.NoAutoStart():
                    self.assertIn("exit 101", open(pol).read())
                    self.assertTrue(os.access(pol, os.X_OK))
                self.assertFalse(os.path.exists(pol))
                open(pol, "w").write("#!/bin/sh\nexit 0\n")              # the owner's own
                with PKG.NoAutoStart():
                    pass
                self.assertEqual(open(pol).read(), "#!/bin/sh\nexit 0\n")
