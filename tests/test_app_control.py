"""TapTap App & site control on the box: TapTap's own script (core/app_control.py link_script) runs on the RouterOS
emulator; site names go into address lists, the rules become the box's app_ctl chain."""
import shutil
import subprocess

from django.test import TransactionTestCase

from apps.firewall.models import AddressList
from apps.taptap import appctl
from apps.taptap.link import run_console

# what TapTap sends for: allow "Banking" · block Facebook 08:00-17:00 mon-fri for customers (QUIC off) · slow YouTube
SCRIPT = r'''
:do { /ip firewall filter remove [find comment~"^TT-APP"] } on-error={}
:do { /ip firewall mangle remove [find comment~"^TT-APP"] } on-error={}
:do { /queue tree remove [find comment~"^TT-APP"] } on-error={}
:do { /queue type remove [find name~"^tt-app-"] } on-error={}
:do { /ip firewall address-list remove [find list~"^TT-APP-"] } on-error={}
:do { /ip firewall address-list add list="TT-APP-LAN" address="10.0.0.0/8" comment="TT-APP" } on-error={}
:do { /ip firewall address-list add list="TT-APP-LAN" address="192.168.0.0/16" comment="TT-APP" } on-error={}
:do { /ip firewall address-list add list="TT-APP-3" address="mybank.gm" comment="TT-APP" } on-error={}
:do { /ip firewall address-list add list="TT-APP-7" address="facebook.com" comment="TT-APP" } on-error={}
:do { /ip firewall address-list add list="TT-APP-7" address="fbcdn.net" comment="TT-APP" } on-error={}
:do { /ip firewall address-list add list="TT-APP-9" address="youtube.com" comment="TT-APP" } on-error={}
/queue type add name="tt-app-9-d" kind="pcq" pcq-rate="2000k" pcq-classifier="dst-address"
/queue type add name="tt-app-9-u" kind="pcq" pcq-rate="512k" pcq-classifier="src-address"
/queue tree add name="tt-app-9-d" parent="global" packet-mark="tt-app-9-d" queue="tt-app-9-d" comment="TT-APP 9"
:global ttf0 [:pick [/ip firewall filter find] 0]
:if ([:len $ttf0] > 0) do={ /ip firewall filter add chain="forward" action="accept" dst-address-list="TT-APP-3" comment="TT-APP 3 Banking" place-before=$ttf0 } else={ /ip firewall filter add chain="forward" action="accept" dst-address-list="TT-APP-3" comment="TT-APP 3 Banking" }
:if ([:len $ttf0] > 0) do={ /ip firewall filter add chain="forward" action="drop" dst-address-list="TT-APP-7" hotspot="auth" time="08:00:00-17:00:00,mon,tue,wed,thu,fri" comment="TT-APP 7 Facebook" place-before=$ttf0 } else={ /ip firewall filter add chain="forward" action="drop" dst-address-list="TT-APP-7" hotspot="auth" time="08:00:00-17:00:00,mon,tue,wed,thu,fri" comment="TT-APP 7 Facebook" }
/ip firewall filter add chain="forward" action="drop" protocol="tcp" tls-host="*.messenger.com" hotspot="auth" time="08:00:00-17:00:00,mon,tue,wed,thu,fri" comment="TT-APP 7 Facebook"
/ip firewall filter add chain="forward" action="drop" protocol="udp" dst-port="443" hotspot="auth" time="08:00:00-17:00:00,mon,tue,wed,thu,fri" comment="TT-APP 7 Facebook (QUIC)"
/ip firewall mangle add chain="forward" action="mark-connection" new-connection-mark="tt-app-9" passthrough="yes" connection-mark="no-mark" dst-address-list="TT-APP-9" comment="TT-APP 9 YouTube"
/ip firewall mangle add chain="forward" action="mark-packet" new-packet-mark="tt-app-9-d" passthrough="no" connection-mark="tt-app-9" dst-address-list="TT-APP-LAN" comment="TT-APP 9 YouTube"
:log info "TapTap app control: 5 rules"
'''


class AppControlTests(TransactionTestCase):
    def test_taptaps_script_runs_and_becomes_the_boxs_rules(self):
        out = run_console(SCRIPT)
        self.assertNotIn("failure", out)
        al = AddressList.objects.get(name="tt_app_7")
        self.assertEqual(al.entry_list(), ["facebook.com", "fbcdn.net"])          # site names: no ValidationError
        self.assertIn("TT-APP-7", run_console('/ip firewall address-list print where list="TT-APP-7"'))

        spec = appctl.build()
        kinds = [(r["kind"], r.get("list")) for r in spec["rules"]]
        self.assertEqual(kinds, [("allow", "tt_app_3"), ("block", "tt_app_7"), ("quic", None), ("slow", "tt_app_9")])
        block = spec["rules"][1]
        self.assertEqual(block["schedule"], {"days": [0, 1, 2, 3, 4], "start": "08:00", "end": "17:00"})
        self.assertTrue(block["auth"])
        self.assertEqual(spec["domains"], {"tt_app_7": ["messenger.com"]})        # server-name rows join the list
        self.assertEqual((spec["rules"][3]["down_kbit"], spec["rules"][3]["up_kbit"]), (2000, 512))

        from apps.core.services.config_builder import build_cfg
        from engine import dnsmasq, nft
        cfg = {**build_cfg(), "wans": [{"name": "w", "iface": "eth0", "mark": 1}],
               "lans": [{"name": "l", "iface": "br-lan", "cidr": "10.10.0.1/24", "zone": "lan"}]}
        text = nft.render(cfg)
        self.assertIn("jump app_ctl", text)
        self.assertIn("ip daddr @al_tt_app_3 return", text)
        self.assertIn('ip daddr @al_tt_app_7 ip saddr @hs_auth meta day { "Monday", "Tuesday", "Wednesday", '
                      '"Thursday", "Friday" } meta hour "08:00"-"17:00" counter drop', text)
        self.assertIn("limit rate over 250 kbytes/second", text)
        self.assertIn("set al_tt_app_lan { type ipv4_addr; flags interval; auto-merge; elements = { 10.0.0.0/8, "
                      "192.168.0.0/16 }; }", text)
        conf = dnsmasq.render(cfg)
        conf = conf if isinstance(conf, str) else "\n".join(conf)
        self.assertIn("nftset=/facebook.com/fbcdn.net/messenger.com/4#inet#ehs#al_tt_app_7", conf)
        if shutil.which("nft") and shutil.which("unshare"):
            r = subprocess.run(["unshare", "-rn", "nft", "-c", "-f", "-"], input=text, capture_output=True, text=True)
            if r.returncode != 0 and "Operation not permitted" not in r.stderr:
                self.fail(r.stderr[-2000:])

        # TapTap replaces everything next time: nothing of the old rules is left
        run_console("\n".join(SCRIPT.strip().splitlines()[:5]))       # the five "remove" lines TapTap starts with
        self.assertEqual(appctl.build()["rules"], [])
        self.assertFalse(AddressList.objects.filter(name="tt_app_7").exists())

    def test_box_rules_stay_read_only_and_bad_entries_are_a_plain_error(self):
        out = run_console('/ip firewall filter add chain=forward action=drop comment="mine"')
        self.assertIn("managed by EasyHotSpot", out)
        out = run_console('/ip firewall address-list add list=x address="not an address!"')
        self.assertIn("failure", out)
        self.assertNotIn("ValidationError", out)

    def test_routeros_time_values(self):
        self.assertIsNone(appctl.schedule(""))
        self.assertEqual(appctl.schedule("mon,sat"), {"days": [0, 5], "start": None, "end": None})
        self.assertEqual(appctl.schedule("22:00:00-23:59:59,sun"), {"days": [6], "start": "22:00", "end": "23:59:59"})
