"""Configure a MikroTik from the box: plans with conflicts worked out before anything is sent, applied with the
safety switch; and the router's own terminal in the browser."""
import copy
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.mikrotik.models import ConfigJob, MikroTik
from apps.mikrotik.services import configure as C

# a hAP with RouterOS's own default configuration: ether1 to the modem, ether2-5 in a bridge
DEFAULT = {
    "/interface": [{"name": n, "type": "ether", "running": "true" if n in ("ether1", "ether2") else "false",
                    "disabled": "false", "mac-address": f"48:A9:8A:00:00:0{i}"} for i, n in enumerate(["ether1", "ether2", "ether3", "ether4", "ether5"], 1)]
                  + [{"name": "bridge", "type": "bridge", "running": "true", "disabled": "false"},
                     {"name": "wlan1", "type": "wlan", "running": "true", "disabled": "false"}],
    "/interface/bridge": [{"name": "bridge"}],
    "/interface/bridge/port": [{"bridge": "bridge", "interface": n} for n in ("ether2", "ether3", "ether4", "ether5", "wlan1")],
    "/interface/list": [{"name": "WAN"}, {"name": "LAN"}],
    "/interface/list/member": [{"list": "WAN", "interface": "ether1"}, {"list": "LAN", "interface": "bridge"}],
    "/interface/wireless": [{"name": "wlan1", "ssid": "MikroTik-0A1B2C", "security-profile": "default"}],
    "/ip/address": [{"address": "192.168.88.1/24", "interface": "bridge", "network": "192.168.88.0", "dynamic": "false"},
                    {"address": "41.223.10.6/24", "interface": "ether1", "network": "41.223.10.0", "dynamic": "true"}],
    "/ip/dhcp-client": [{"interface": "ether1", "add-default-route": "yes", "default-route-distance": "1", "disabled": "false", "status": "bound"}],
    "/ip/dhcp-server": [{"name": "defconf", "interface": "bridge", "address-pool": "default-dhcp", "disabled": "false"}],
    "/ip/dhcp-server/network": [{"address": "192.168.88.0/24", "gateway": "192.168.88.1", "dns-server": "192.168.88.1"}],
    "/ip/dhcp-server/lease": [{"address": "192.168.88.20", "mac-address": "AA:BB:CC:00:00:20", "host-name": "recorder", "dynamic": "true"}],
    "/ip/pool": [{"name": "default-dhcp", "ranges": "192.168.88.10-192.168.88.254"}],
    "/ip/route": [{"dst-address": "0.0.0.0/0", "gateway": "41.223.10.1", "distance": "1", "dynamic": "true"}],
    "/ip/firewall/nat": [{"chain": "srcnat", "action": "masquerade", "out-interface-list": "WAN", "disabled": "false"}],
    "/ip/firewall/filter": [{"chain": "input", "action": "accept", "connection-state": "established,related,untracked"},
                            {"chain": "input", "action": "drop", "in-interface-list": "!LAN", "disabled": "false"}],
    "/ip/dns": [{"servers": "", "allow-remote-requests": "true"}],
    "/ip/service": [{"name": n, "port": str(p), "disabled": "false", "address": ""} for n, p in C.SERVICES],
    "/system/identity": [{"name": "MikroTik"}], "/system/clock": [{"time-zone-name": "manual"}],
    "/system/resource": [{"version": "7.16.1", "board-name": "hAP ac²"}],
    "/user": [{"name": "admin", "group": "full"}, {"name": "easyhotspot", "group": "full"}],
    "/user/group": [{"name": "full"}, {"name": "write"}, {"name": "read"}],
    "/queue/simple": [], "/interface/vlan": [], "/interface/pppoe-client": [], "/interface/wifi": [],
    "/system/ntp/client": [{"enabled": "false", "servers": ""}],
}


class Planner(TestCase):
    def setUp(self):
        self.mt = MikroTik.objects.create(name="Shop", host="192.168.88.1", password="pw", status="online",
                                          version="7.16.1", box_address="192.168.88.5")
        self.raw = copy.deepcopy(DEFAULT)

    def st(self):
        return C.State(self.raw, self.mt)

    def plan(self, recipe, **v):
        return C.plan(self.st(), recipe, v)

    def levels(self, p, level):
        return [i["text"] for i in p.issues if i["level"] == level]

    def test_reads_the_ports_jobs_like_winbox_shows_them(self):
        o = C.overview(self.st())
        jobs = {p["port"]: p["kind"] for p in o["ports"]}
        self.assertEqual(jobs, {"ether1": "wan", "ether2": "lan", "ether3": "lan", "ether4": "lan", "ether5": "lan", "wlan1": "lan"})
        self.assertEqual(o["summary"]["mgmt"], "bridge")
        self.assertEqual(o["wans"]["ether1"]["kind"], "dhcp")
        self.assertIn("MikroTik-0A1B2C", next(c["summary"] for c in o["cards"] if c["key"] == "wifi"))

    def test_second_internet_line_without_conflicts(self):
        p = self.plan("port", port="ether5", role="wan", method="dhcp", guard="on", balance="on")
        self.assertFalse(p.blocked, p.issues)
        s = p.script()
        self.assertIn('/interface bridge port remove [find interface="ether5"]', s)    # leaves the bridge first
        self.assertIn('/ip dhcp-client add interface="ether5" add-default-route=yes default-route-distance=2', s)
        self.assertIn('/interface list member add list=WAN interface="ether5"', s)
        self.assertNotIn("masquerade", s)                                           # NAT already covers the WAN list
        self.assertNotIn("/ip firewall filter", s)                                  # the default firewall guards it
        self.assertTrue(any("bridge" in t for t in self.levels(p, "fix")))
        self.assertTrue(any("where the box reaches the router" in t for t in self.levels(p, "warn")))
        self.assertTrue(any("distance 2" in t for t in self.levels(p, "ok")))
        self.assertEqual(p.after[0]["url"], f"/mikrotik/{self.mt.pk}/balance/")

    def test_static_line_conflicts(self):
        p = self.plan("port", port="ether5", role="wan", method="static", address="192.168.88.50/24", gateway="192.168.88.254")
        self.assertTrue(p.blocked)
        self.assertIn("overlaps 192.168.88.0/24 on bridge", self.levels(p, "block")[0])
        p = self.plan("port", port="ether5", role="wan", method="static", address="41.0.0.2/29", gateway="41.0.1.1")
        self.assertIn("must be another address inside 41.0.0.0/29", self.levels(p, "block")[0])
        p = self.plan("port", port="ether5", role="wan", method="static", address="41.0.0.2/29", gateway="41.0.0.1", dns="1.1.1.1")
        self.assertFalse(p.blocked)
        self.assertIn("/ip route add dst-address=0.0.0.0/0 gateway=41.0.0.1 distance=2", p.script())
        self.assertIn("/ip dns set servers=1.1.1.1", p.script())

    def test_a_fresh_router_gets_nat_lists_and_protection(self):
        for k in ("/interface/list", "/interface/list/member", "/ip/firewall/nat", "/ip/firewall/filter", "/ip/dhcp-client"):
            self.raw[k] = []
        p = self.plan("port", port="ether1", role="wan", method="pppoe", user="shop@isp", password="x1", guard="on")
        s = p.script()
        self.assertIn('/interface pppoe-client add name="pppoe-ether1" interface="ether1" user="shop@isp"', s)
        self.assertIn("/interface list add name=WAN", s)
        self.assertIn('/interface list member add list=WAN interface="pppoe-ether1"', s)
        self.assertIn("action=masquerade", s)
        self.assertIn("/ip firewall filter add chain=input src-address=192.168.88.5 action=accept", s)  # the box first
        self.assertLess(s.index("src-address=192.168.88.5"), s.index("action=drop"))

    def test_never_cuts_the_box_off(self):
        self.raw["/ip/address"].append({"address": "10.0.0.2/24", "interface": "ether3", "dynamic": "false"})
        self.mt.host = "10.0.0.2"
        p = self.plan("port", port="ether3", role="wan", method="dhcp")
        self.assertTrue(p.blocked)
        self.assertIn("The box reaches Shop through ether3", self.levels(p, "block")[0])
        self.assertEqual(p.script(), "")

    def test_own_network_with_dhcp(self):
        p = self.plan("port", port="ether4", role="net", net="192.168.20.1/24", dhcp="on")
        self.assertFalse(p.blocked, p.issues)
        s = p.script()
        self.assertIn('/ip address add address=192.168.20.1/24 interface="ether4"', s)
        self.assertIn("/ip pool add name=ehs-ether4 ranges=192.168.20.10-192.168.20.254", s)
        self.assertIn("/ip dhcp-server network add address=192.168.20.0/24 gateway=192.168.20.1 dns-server=192.168.20.1", s)
        p = self.plan("port", port="ether4", role="net", net="192.168.88.200/25")
        self.assertTrue(p.blocked)
        self.assertEqual(C._dhcp_range(C._cidr("10.0.0.254/24")), (C._ip("10.0.0.10"), C._ip("10.0.0.253")))

    def test_lan_from_wan_and_off(self):
        self.raw["/ip/dhcp-client"].append({"interface": "ether4", "disabled": "false", "default-route-distance": "2"})
        self.raw["/interface/bridge/port"] = [b for b in self.raw["/interface/bridge/port"] if b["interface"] != "ether4"]
        p = self.plan("port", port="ether4", role="lan", bridge="bridge")
        s = p.script()
        self.assertIn('/ip dhcp-client remove [find interface="ether4"]', s)
        self.assertIn('/interface bridge port add bridge="bridge" interface="ether4"', s)
        self.assertTrue(any("stops being an internet line" in t for t in self.levels(p, "warn")))
        self.assertIn('/interface set [find name="ether3"] disabled=yes', self.plan("port", port="ether3", role="off").script())

    def test_forward_conflicts(self):
        self.assertIn("winbox listens on 8291", self.levels(self.plan("forward", proto="tcp", ext="8291", to="192.168.88.20"), "block")[0])
        p = self.plan("forward", proto="both", ext="8080", to="192.168.88.20", port="80", name="Recorder")
        self.assertFalse(p.blocked)
        self.assertEqual(p.script().count("action=dst-nat"), 2)
        self.raw["/ip/firewall/nat"].append({"chain": "dstnat", "protocol": "tcp", "dst-port": "8080", "to-addresses": "192.168.88.30",
                                            "comment": "old camera", "disabled": "false"})
        self.assertIn("already forwarded to 192.168.88.30 (old camera)", self.levels(self.plan("forward", proto="tcp", ext="8080", to="192.168.88.20"), "block")[0])
        self.assertTrue(self.levels(self.plan("forward", proto="tcp", ext="9000", to="10.9.9.9"), "warn"))

    def test_services_users_dns_queue_wifi_vlan_reserve_identity(self):
        self.assertTrue(self.plan("services", api="off").blocked)
        s = self.plan("services", telnet="off", winbox="lan").script()
        self.assertIn("/ip service set [find name=telnet] disabled=yes", s)
        self.assertIn("address=192.168.88.0/24,192.168.88.5/32", s)
        self.assertTrue(self.plan("user", name="easyhotspot", group="full", password="0123456789").blocked)
        self.assertIn('/user add name="fatou" group=read', self.plan("user", name="fatou", group="read", password="0123456789").script())
        self.assertTrue(self.plan("user", name="fatou", group="read", password="short").blocked)
        self.raw["/ip/firewall/filter"] = []
        d = self.plan("dns", servers="1.1.1.1,8.8.8.8", remote="on")
        self.assertIn("dst-port=53 action=drop", d.script())
        self.assertTrue(self.plan("dns", servers="one.one", remote="on").blocked)
        q = self.plan("queue", target="192.168.88.20/32", down="10M", up="2M")
        self.assertIn("target=192.168.88.20/32 max-limit=2M/10M", q.script())
        self.raw["/queue/simple"] = [{"name": "rec", "target": "192.168.88.20/32", "max-limit": "1M/1M"}]
        self.assertIn('/queue simple set [find name="rec"] max-limit=2M/10M', self.plan("queue", target="192.168.88.20/32", down="10M", up="2M").script())
        w = self.plan("wifi", iface="wlan1", ssid="Shop guests", password="welcome2026")
        self.assertIn('/interface wireless set [find name="wlan1"] ssid="Shop guests"', w.script())
        self.assertIn('wpa2-pre-shared-key="welcome2026"', w.script())
        self.assertTrue(self.plan("wifi", iface="wlan1", ssid="x", password="short").blocked)
        v = self.plan("vlan", parent="bridge", vid="20", net="192.168.20.1/24", dhcp="on")
        self.assertIn('/interface vlan add interface="bridge" vlan-id=20 name="vlan20"', v.script())
        self.assertTrue(self.levels(v, "warn"))
        self.assertIn("make-static [find address=192.168.88.20 dynamic=yes]", self.plan("reserve", lease="192.168.88.20", name="recorder").script())
        i = self.plan("identity", name="Shop", zone="Africa/Banjul", ntp="pool.ntp.org")
        self.assertIn("/system clock set time-zone-autodetect=no time-zone-name=Africa/Banjul", i.script())
        self.assertIn("/system ntp client set enabled=yes servers=pool.ntp.org", i.script())

    def test_every_recipe_has_a_form_and_survives_an_empty_one(self):
        st = self.st()
        for k, r in C.RECIPES.items():
            fields = r["fields"](st)
            self.assertTrue(fields, k)
            self.assertTrue(all({"name", "label", "type"} <= set(x) for x in fields), k)
            self.assertIsInstance(C.plan(st, k, {}).json(), dict)


class PageTests(TestCase):
    def setUp(self):
        for k in ("mikrotik", "forge"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        invalidate()
        self.mt = MikroTik.objects.create(name="Shop", host="192.168.88.1", password="pw", status="online", version="7.16.1",
                                          box_address="192.168.88.5")
        self.client.force_login(get_user_model().objects.create_superuser("boss", "b@x.gm", "pw"))
        self.url = f"/mikrotik/{self.mt.pk}/configure/"
        p = mock.patch.object(C, "read", lambda mt: C.State(copy.deepcopy(DEFAULT), mt))
        p.start()
        self.addCleanup(p.stop)

    def post(self, **body):
        return self.client.post(self.url, json.dumps(body), content_type="application/json", HTTP_X_REQUESTED_WITH="fetch")

    def test_page_fields_plan_and_apply(self):
        r = self.client.get(self.url)
        self.assertContains(r, 'data-port="ether5"')
        self.assertContains(r, 'class="cf-port lan')
        self.assertContains(r, "MikroTik-0A1B2C")                                    # the Wi-Fi card says what is set
        f = self.client.get(self.url, {"format": "fields", "recipe": "port", "port": "ether1"}).json()
        self.assertEqual({x["name"]: x["value"] for x in f["fields"]}["role"], "wan")
        p = self.post(action="plan", recipe="port", values={"port": "ether5", "role": "wan", "method": "dhcp"}).json()
        self.assertFalse(p["blocked"])
        self.assertIn("default-route-distance=2", p["script"])
        with mock.patch("apps.mikrotik.services.versions.start") as start:
            r = self.post(action="apply", recipe="port", values={"port": "ether5", "role": "wan", "method": "dhcp"})
        job = ConfigJob.objects.get(pk=r.json()["job"])
        self.assertEqual((job.mode, job.by, job.state), ("script", "boss", "queued"))
        self.assertTrue(job.title.startswith("ether5: internet line — Take ether5 out of bridge bridge"))
        self.assertIn('/ip dhcp-client add interface="ether5"', job.script)
        start.assert_called_once()
        self.assertContains(self.client.get(self.url), "ether5: internet line")       # "Changed from here"

    def test_a_blocked_plan_is_never_sent(self):
        with mock.patch("apps.mikrotik.services.versions.start") as start:
            r = self.post(action="apply", recipe="forward", values={"proto": "tcp", "ext": "8291", "to": "192.168.88.20"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("winbox", r.json()["issues"][0]["text"])
        start.assert_not_called()
        self.assertEqual(ConfigJob.objects.count(), 0)

    def test_only_admins(self):
        from apps.core.models import UserProfile
        u = get_user_model().objects.create_user("op", password="pass12345")
        UserProfile.objects.filter(user=u).update(role="operator")
        self.client.force_login(u)
        r = self.post(action="apply", recipe="dns", values={"servers": "1.1.1.1"})
        self.assertIn(r.status_code, (302, 403))
        self.assertIn(self.client.post(f"/mikrotik/{self.mt.pk}/terminal/").status_code, (302, 403))

    def test_terminal_page_and_start(self):
        with mock.patch("apps.core.webterm.start", return_value="20261213-x") as start, \
                mock.patch("apps.core.webterm.sessions", return_value=[
                    {"sid": "old-box", "alive": True, "title": ""}, {"sid": "old-mt", "alive": True, "title": f"mikrotik:{self.mt.pk}"}]):
            page = self.client.get(f"/mikrotik/{self.mt.pk}/terminal/")
            self.assertContains(page, "/ip address print")
            self.assertContains(page, '["old-mt"]')                                # its own sessions come back, not the box's
            self.assertNotContains(page, "old-box")
            r = self.client.post(f"/mikrotik/{self.mt.pk}/terminal/", {"cols": 120, "rows": 40}).json()
            self.assertEqual(r["sid"], "20261213-x")
            cmd = start.call_args.kwargs["cmd"]
            self.assertEqual(cmd[1:], ["manage.py", "ehs_rosterm", str(self.mt.pk), "--user", "boss"])
            self.assertEqual(start.call_args.kwargs["title"], f"mikrotik:{self.mt.pk}")
            box = self.client.get("/system/terminal/")
            self.assertContains(box, '["old-box"]')                                  # the box's terminal skips routers


class ScriptJobTests(TestCase):
    """A Configure-tab job on the fake router: sent with the safety switch, recorded before and after."""

    def test_runs_like_a_rollback(self):
        from tests.test_mikrotik_versions import Base as VBase
        t = VBase("run")
        t.setUp()
        try:
            from apps.mikrotik.services import versions as V
            V.capture(t.mt, by="admin")
            job = ConfigJob.objects.create(router=t.mt, mode="script", by="boss", title="DNS — Use 9.9.9.9",
                                           script="# Use 9.9.9.9\n/ip dns set allow-remote-requests=yes servers=9.9.9.9\n")
            job = V.run(job)
            self.assertEqual(job.state, "done", job.log)
            self.assertIn("/ip dns set allow-remote-requests=yes servers=9.9.9.9", t.fake.lines)
            self.assertEqual(t.fake.schedulers, set())
            self.assertTrue(any("ehs-safety" in c and c.startswith("api add") for c in t.fake.ran))
            self.assertEqual(t.head()["subject"], "DNS — Use 9.9.9.9 — DNS +1 −1")
            self.assertEqual(t.head()["author"], "boss")
        finally:
            t.doCleanups()


class RosTermTests(TestCase):
    """The browser terminal's program: keystrokes to the router's shell, its screen back, then a version."""

    def test_bridges_both_ways_and_records_a_version(self):
        import os
        import socket
        import threading
        from apps.mikrotik.services import rosterm
        mt = MikroTik.objects.create(name="Shop", host="192.168.88.1", password="pw")
        here, router = socket.socketpair()

        class Chan:
            def fileno(self): return here.fileno()
            def get_pty(self, **kw): self.pty = kw
            def invoke_shell(self): pass
            def recv(self, n): return here.recv(n)
            def recv_ready(self): return False
            def sendall(self, d): here.sendall(d)
            def exit_status_ready(self): return False
            def resize_pty(self, *a): pass
            def close(self): here.close()
        chan = Chan()
        client = mock.Mock()
        client.get_transport.return_value.open_session.return_value = chan
        in_r, in_w = os.pipe()
        out_r, out_w = os.pipe()
        seen = []

        def the_router():
            typed = router.recv(100)
            seen.append(typed)
            router.sendall(b"  name: Shop\r\n[admin@Shop] > ")
            router.close()                                            # /quit: the shell ends
        threading.Thread(target=the_router, daemon=True).start()
        os.write(in_w, b"/system identity print\r")
        with mock.patch("apps.mikrotik.services.versions.capture", return_value={"sha": "abcdef1234"}) as cap:
            status = rosterm.run(mt, "fatou", stdin=in_r, stdout=out_w, client=client)
        os.close(out_w)
        screen = b""
        while True:
            d = os.read(out_r, 65536)
            if not d:
                break
            screen += d
        self.assertEqual(status, 0)
        self.assertEqual(seen, [b"/system identity print\r"])
        self.assertIn(b"name: Shop", screen)
        self.assertIn(b"Recorded as version abcdef12", screen)
        self.assertEqual(chan.pty["term"], "xterm-256color")
        self.assertEqual(cap.call_args.kwargs["reason"], "Changed in the box's terminal by fatou")
        self.assertEqual(rosterm.who(mt), "fatou")

    def test_ssh_refused_is_said_plainly(self):
        import os
        from apps.mikrotik.services import rosterm
        mt = MikroTik.objects.create(name="Shop", host="192.168.88.1", password="pw")
        r, w = os.pipe()
        with mock.patch.object(rosterm, "connect", side_effect=ConnectionRefusedError("[Errno 111] Connection refused")):
            self.assertEqual(rosterm.run(mt, "x", stdin=r, stdout=w), 1)
        os.close(w)
        self.assertIn(b"switch on IP \xe2\x80\xba Services \xe2\x80\xba ssh", os.read(r, 4096))

    def test_the_version_watch_names_who_typed(self):
        from django.core.cache import cache
        from apps.mikrotik.services import rosterm
        from apps.mikrotik.services import versions as V
        mt = MikroTik.objects.create(name="Shop", host="192.168.88.1", password="pw", versions={"seen": [], "fp": "x", "sha": "1", "at": "2099-01-01T00:00:00+00:00"})
        cache.set(rosterm.KEY.format(mt.pk), "lamin", 60)
        hist = [{"action": "dns settings changed", "by": "easyhotspot", "time": ""}]
        with mock.patch.object(V, "history", return_value=(hist, "7.16.1")), mock.patch.object(V, "capture", return_value={"sha": "2"}) as cap:
            V.watch(mt)
        self.assertEqual(cap.call_args.kwargs["reason"], "Changed in the box's terminal by lamin")
        self.assertEqual(cap.call_args.kwargs["by"], "lamin")
        self.assertFalse(cap.call_args.kwargs["outside"])
