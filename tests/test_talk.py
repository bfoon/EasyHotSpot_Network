"""EHS Talk: numbers and what each plan may do, the apps' API (sign-in, messages, voice notes, support, broadcast),
partner sites over the team wire, the call log, the agent, Apply and the firewall, the pages — and a real Asterisk
with desk phones (SIPp) registering and calling through the configuration the box writes."""
import json
import shutil
import subprocess
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from apps.core.models import ApplianceSettings, Module
from apps.core.modules import invalidate
from apps.hotspot.models import Member, Plan, Session, Voucher
from apps.network.models import Network
from apps.talk import asterisk, core, messaging
from apps.talk.models import Call, Message, PartnerRoute, TalkSettings, TalkUser, Trunk
from apps.team import wire
from apps.team.models import Peer
from tests import talk_rig


def on(*keys):
    for k in keys:
        Module.objects.update_or_create(key=k, defaults={"enabled": True})
    invalidate()


class Base(TestCase):
    def setUp(self):
        cache.clear()
        on("hotspot", "talk")
        import tempfile
        self.tmp = tempfile.mkdtemp()
        self.media = override_settings(DATA_DIR=__import__("pathlib").Path(self.tmp))
        self.media.enable()
        self.st = TalkSettings.get()
        self.st.site_code = "21"
        self.st.save()
        self.day = Plan.objects.create(name="Day", price=25, talk="onnet")
        self.vip = Plan.objects.create(name="VIP", price=500, talk="world")
        self.basic = Plan.objects.create(name="Basic", price=5, talk="off")
        self.v = Voucher.objects.create(code="55501234", plan=self.day)
        self.agent = mock.patch("agent.client.call", side_effect=self.fake_agent)
        self.calls = []
        self.agent.start()

    def tearDown(self):
        self.agent.stop()
        self.media.disable()
        shutil.rmtree(self.tmp, ignore_errors=True)
        invalidate()

    def fake_agent(self, cmd, **kw):
        self.calls.append((cmd, kw))
        if cmd == "talk_status":
            return {"running": True, "contacts": {}, "calls": []}
        if cmd == "talk_cdr_take":
            return {"text": ""}
        if cmd == "neighbor":
            return {"mac": "aa:bb:cc:00:00:09"}
        return {"written": list(kw.get("files", {}))}

    def signin(self, **d):
        r = self.client.post("/talk/api/signin", json.dumps(d), content_type="application/json")
        return r

    def as_(self, token):
        return {"HTTP_AUTHORIZATION": f"Talk {token}"}


class NumberTests(Base):
    def test_numbers_access_and_dialling(self):
        a = core.for_voucher(self.v, "Awa")
        self.assertTrue(3000 <= int(a.number) <= 9999)
        self.assertEqual(a.access(), "onnet")
        staff = core.for_staff(get_user_model().objects.create_user("lamin", "l@x.gm", "pw"))
        self.assertTrue(1000 <= int(staff.number) <= 1999)
        self.assertTrue(staff.support)
        phone = TalkUser.objects.create(kind="phone", name="Reception")
        self.assertEqual(phone.number, "2000")
        self.assertFalse(phone.webrtc())
        self.v.status = "expired"
        self.v.save()
        self.assertEqual(a.access(), "support")                  # spent: what people without a voucher may
        self.st.guests = "off"
        self.st.save()
        self.assertEqual(TalkUser.objects.get(pk=a.pk).access(), "off")
        m = Member(username="musa", plan=self.basic)
        m.set_password("pw")
        m.save()
        mu = core.for_member(m)
        self.assertEqual(mu.access(), "off")                     # the plan says no calls
        self.st.guests = "support"
        self.st.save()
        self.assertEqual(TalkUser.objects.get(pk=mu.pk).access(), "support")   # never less than a visitor
        # dialling
        self.assertEqual(core.normalize("21 3456"), "3456")      # our own site code is dropped
        self.assertEqual(core.normalize("21100"), "100")
        self.assertEqual(core.normalize("0044 20 7946 0000"), "+442079460000")
        self.assertEqual(core.kind_of("100"), "support")
        self.assertEqual(core.kind_of("7001234"), "outside")
        self.assertIsNone(core.kind_of("343456"))               # no such partner yet
        PartnerRoute.objects.create(peer=Peer.objects.create(name="Branch", node_id="p" * 32, url="http://10.0.0.9"),
                                    site_code="34", address="10.252.0.2")
        self.assertEqual(core.kind_of("343456"), "partner")
        self.assertFalse(core.allowed("onnet", "outside"))
        self.assertFalse(core.allowed("world", "outside"))       # no outside line yet
        t = Trunk.get()
        t.enabled, t.host = True, "sip.example.gm"
        t.save()
        self.assertTrue(core.allowed("world", "outside"))

    def test_the_call_server_files_follow_the_data(self):
        a = core.for_voucher(self.v, "Awa")
        off = core.for_voucher(Voucher.objects.create(code="99990000", plan=self.basic))
        TalkUser.objects.create(kind="phone", name="Desk", support=True,
                                network=Network.objects.create(name="Office", iface="br-lan", cidr="10.10.10.1/24",
                                                               zone="lan", dhcp_enabled=False))
        f = core.files()
        self.assertIn(f"[{a.number}]\ntype=endpoint\ncontext=ehs-onnet", f["pjsip.conf"])
        self.assertIn("webrtc=yes", f["pjsip.conf"])
        self.assertIn(f"[{off.number}]\ntype=endpoint\ncontext=ehs-support", f["pjsip.conf"])   # like a visitor
        self.st.guests = "off"
        self.st.save()
        self.assertNotIn(f"[{off.number}]", core.files()["pjsip.conf"])   # no calls at all: it cannot even sign in
        f = core.files()
        self.assertIn("media_address=10.10.10.1", f["pjsip.conf"])
        self.assertIn("PJSIP_DIAL_CONTACTS(2000)", f["extensions.conf"])
        self.assertIn("SITE=21", f["extensions.conf"])
        core.apply()
        self.assertEqual(self.calls[-1][0], "talk_apply")
        n = len(self.calls)
        core.apply()
        self.assertEqual(len(self.calls), n)                      # nothing changed: nothing sent


class ApiTests(Base):
    def test_sign_in_message_voice_note_and_privacy(self):
        r = self.signin(how="voucher", code="555 01234", name="Awa")
        self.assertEqual(r.status_code, 200)
        awa = r.json()
        self.assertEqual(awa["me"]["access"], "onnet")
        self.assertEqual(awa["me"]["sip"]["ws_path"], "/talk/ws")
        self.assertEqual(self.signin(how="voucher", code="nope").status_code, 403)
        m = Member(username="musa", plan=self.vip)
        m.set_password("secret")
        m.save()
        self.assertEqual(self.signin(how="member", user="musa", password="bad").status_code, 403)
        musa = self.signin(how="member", user="musa", password="secret", name="Musa").json()
        a, b = awa["token"], musa["token"]
        to_musa = musa["me"]["number"]
        r = self.client.post("/talk/api/send", json.dumps({"to": to_musa, "text": "Salaam!"}),
                             content_type="application/json", **self.as_(a))
        self.assertEqual(r.status_code, 200, r.content)
        since = time.time() - 5
        p = self.client.get(f"/talk/api/poll?since={since}", **self.as_(b)).json()
        self.assertTrue(p["news"])
        self.assertEqual(p["chats"][0]["unread"], 1)
        self.assertEqual(p["chats"][0]["name"], "Awa")
        th = self.client.get(f"/talk/api/thread?with={awa['me']['number']}", **self.as_(b)).json()["messages"]
        self.assertEqual(th[0]["text"], "Salaam!")
        th = self.client.get(f"/talk/api/thread?with={to_musa}", **self.as_(a)).json()["messages"]
        self.assertTrue(th[0]["read"])                           # Musa opened it
        note = SimpleUploadedFile("voice.webm", b"\x1aE\xdf\xa3" + b"o" * 2000, content_type="audio/webm")
        r = self.client.post("/talk/api/send", {"to": awa["me"]["number"], "kind": "voice", "seconds": "4", "file": note},
                             **self.as_(b))
        mid = r.json()["message"]["id"]
        self.assertEqual(r.json()["message"]["kind"], "voice")
        self.assertEqual(self.client.get(f"/talk/api/file/{mid}", **self.as_(a)).status_code, 200)
        self.assertEqual(self.client.get(f"/talk/api/file/{mid}?t={a}").status_code, 200)   # <audio src=…>
        eve = self.signin(how="voucher", code=Voucher.objects.create(code="12121212", plan=self.day).code).json()
        self.assertEqual(self.client.get(f"/talk/api/file/{mid}", **self.as_(eve["token"])).status_code, 404)
        bad = SimpleUploadedFile("x.exe", b"MZ" * 100, content_type="application/x-msdownload")
        r = self.client.post("/talk/api/send", {"to": to_musa, "file": bad}, **self.as_(a))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client.get("/talk/api/chats").status_code, 401)

    def test_what_a_plan_allows(self):
        cheap = self.signin(how="voucher", code=Voucher.objects.create(code="30303030", plan=self.basic).code).json()
        self.assertEqual(cheap["me"]["access"], "support")       # visitors may reach support (the default)
        awa = self.signin(how="voucher", code="55501234").json()
        r = self.client.post("/talk/api/send", json.dumps({"to": awa["me"]["number"], "text": "hi"}),
                             content_type="application/json", **self.as_(cheap["token"]))
        self.assertEqual(r.status_code, 400)
        self.assertIn("reach Support only", r.json()["error"])
        r = self.client.post("/talk/api/send", json.dumps({"to": "100", "text": "How do I buy more time?"}),
                             content_type="application/json", **self.as_(cheap["token"]))
        self.assertEqual(r.status_code, 200)
        r = self.client.post("/talk/api/send", json.dumps({"to": "7001234", "text": "x"}),
                             content_type="application/json", **self.as_(awa["token"]))
        self.assertIn("phone numbers", r.json()["error"])
        r = self.client.post("/talk/api/send", json.dumps({"to": "9999", "text": "x"}),
                             content_type="application/json", **self.as_(awa["token"]))
        self.assertIn("no such number", r.json()["error"])

    def test_visitors_staff_support_inbox_and_broadcast(self):
        r = self.signin(how="guest", name="Visitor Fatou")
        self.assertEqual(r.status_code, 200)
        fatou = r.json()
        self.assertEqual(TalkUser.objects.get(number=fatou["me"]["number"]).mac, "aa:bb:cc:00:00:09")
        self.client.post("/talk/api/send", json.dumps({"to": "100", "text": "Is the Wi-Fi free?"}),
                         content_type="application/json", **self.as_(fatou["token"]))
        boss = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(boss)
        staff = self.signin(how="staff").json()
        self.assertEqual(staff["me"]["kind"], "staff")
        self.assertEqual(staff["me"]["access"], "world")
        chats = self.client.get("/talk/api/chats", **self.as_(staff["token"])).json()["chats"]
        sup = [c for c in chats if c["support"]]
        self.assertEqual(sup[0]["with"], fatou["me"]["number"])
        self.assertEqual(sup[0]["unread"], 1)
        page = self.client.get(f"/talk/support/?with={fatou['me']['number']}").content.decode()
        self.assertIn("Is the Wi-Fi free?", page)
        self.client.post("/talk/support/", {"action": "reply", "to": fatou["me"]["number"],
                                            "text": "Yes — 1 hour free with the trial!"})
        th = self.client.get("/talk/api/thread?with=100", **self.as_(fatou["token"])).json()["messages"]
        self.assertEqual(th[-1]["text"], "Yes — 1 hour free with the trial!")
        self.assertEqual(th[-1]["from"], "100")
        self.assertEqual(th[-1]["from_name"], "Support")
        awa = self.signin(how="voucher", code="55501234").json()
        Session.objects.create(voucher=self.v, ip="10.5.50.7", mac="aa:bb:cc:00:00:01")
        r = self.client.post("/talk/api/broadcast", json.dumps({"text": "Double data tonight!", "to": "online"}),
                             content_type="application/json", **self.as_(staff["token"]))
        self.assertEqual(r.json()["sent"], 1)                     # only Awa is online
        th = self.client.get("/talk/api/thread?with=100", **self.as_(awa["token"])).json()["messages"]
        self.assertEqual(th[-1]["text"], "Double data tonight!")
        r = self.client.post("/talk/api/broadcast", json.dumps({"text": "x"}), content_type="application/json",
                             **self.as_(awa["token"]))
        self.assertEqual(r.status_code, 403)
        online = self.client.get("/talk/api/online", **self.as_(staff["token"])).json()["online"]
        self.assertEqual(online[0]["number"], awa["me"]["number"])
        self.st.guests = "off"
        self.st.save()
        self.client.logout()
        self.assertEqual(self.signin(how="guest").status_code, 403)

    def test_the_ehs_app_signs_staff_in_with_its_tunnel_token(self):
        from apps.link.models import LinkDevice
        user = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        d = LinkDevice.objects.create(name="Galaxy", user=user, ip="10.250.1.5",
                                      token_hash=LinkDevice.hash("tok-123"), public_key="k" * 44)
        r = self.client.post("/talk/api/signin", json.dumps({"how": "staff"}), content_type="application/json",
                             HTTP_AUTHORIZATION="Link tok-123", REMOTE_ADDR=d.ip)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["me"]["kind"], "staff")
        r = self.client.post("/talk/api/signin", json.dumps({"how": "staff"}), content_type="application/json",
                             HTTP_AUTHORIZATION="Link tok-123", REMOTE_ADDR="10.250.1.99")
        self.assertEqual(r.status_code, 403)                     # the token only works through its own tunnel

    def test_directory_shows_only_who_chose_to_be_found(self):
        awa = self.signin(how="voucher", code="55501234", name="Awa").json()
        other = self.signin(how="voucher", code=Voucher.objects.create(code="40404040", plan=self.day).code,
                            name="Ousman").json()
        TalkUser.objects.create(kind="phone", name="Reception")
        d = self.client.get("/talk/api/directory?q=", **self.as_(awa["token"])).json()
        self.assertEqual([p["name"] for p in d["people"]], ["Reception"])
        self.client.post("/talk/api/me", json.dumps({"discoverable": True}), content_type="application/json",
                         **self.as_(other["token"]))
        d = self.client.get("/talk/api/directory?q=ous", **self.as_(awa["token"])).json()
        self.assertEqual([p["name"] for p in d["people"]], ["Ousman"])


class PartnerTests(Base):
    def setUp(self):
        super().setUp()
        on("team")
        self.peer = Peer.objects.create(name="Serrekunda branch", kind="partner", node_id="p" * 32,
                                        url="http://10.0.0.9", status="online", last_seen=timezone.now())
        self.peer.key = "k" * 40
        self.peer.save()

    def signed(self, what, payload):
        path = wire.PREFIX + what
        body = wire.fernet(self.peer.key).encrypt(json.dumps(payload).encode())
        ts = str(int(time.time()))
        r = self.client.post(path, data=body, content_type="application/octet-stream", HTTP_X_EHS_NODE=self.peer.node_id,
                             HTTP_X_EHS_TIME=ts, HTTP_X_EHS_SIGN=wire.sign(self.peer.key, path, ts, body))
        return r.status_code, (json.loads(wire.fernet(self.peer.key).decrypt(r.content)) if r.status_code == 200 else None)

    def test_hello_routes_and_messages_both_ways(self):
        code, ans = self.signed("talk/hello", {"site": "34", "numbers": 12})
        self.assertEqual(code, 200)
        self.assertEqual(ans["site"], "21")
        r = PartnerRoute.objects.get(peer=self.peer)
        self.assertEqual((r.site_code, r.address), ("34", "10.0.0.9"))
        self.assertIn("exten => _34XXXX", core.files()["extensions.conf"])
        self.assertIn("match=10.0.0.9", core.files()["pjsip.conf"])
        awa = self.signin(how="voucher", code="55501234", name="Awa").json()
        n = awa["me"]["number"]
        # from the partner to Awa
        code, ans = self.signed("talk/msg", {"sender": "342005", "name": "Lamin", "to": n, "text": "Hello from 34!"})
        self.assertEqual(ans, {"ok": True})
        chats = self.client.get("/talk/api/chats", **self.as_(awa["token"])).json()["chats"]
        self.assertEqual((chats[0]["with"], chats[0]["name"], chats[0]["partner"]), ("342005", "Lamin", True))
        code, ans = self.signed("talk/msg", {"sender": "992005", "to": n, "text": "spoofed site"})
        self.assertFalse(ans["ok"])                                # a partner speaks only for its own site
        # from Awa to the partner: passed over the wire
        sent = []
        with mock.patch("apps.team.wire.call", side_effect=lambda peer, what, payload, **kw: sent.append(
                (what, payload)) or {"ok": True}):
            r = self.client.post("/talk/api/send", json.dumps({"to": "34 2005", "text": "Hi Lamin"}),
                                 content_type="application/json", **self.as_(awa["token"]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(sent[0][0], "talk/msg")
        self.assertEqual((sent[0][1]["sender"], sent[0][1]["to"], sent[0][1]["name"]), (f"21{n}", "2005", "Awa"))
        self.assertTrue(Message.objects.get(text="Hi Lamin").relayed)
        # the partner is away: the message waits, then goes
        with mock.patch("apps.team.wire.call", side_effect=wire.WireError("away")):
            self.client.post("/talk/api/send", json.dumps({"to": "342005", "text": "Later"}),
                             content_type="application/json", **self.as_(awa["token"]))
        m = Message.objects.get(text="Later")
        self.assertFalse(m.relayed)
        self.assertEqual(m.tries, 1)
        with mock.patch("apps.team.wire.call", return_value={"ok": True}):
            self.assertEqual(messaging.retry_waiting(), 1)
        self.assertTrue(Message.objects.get(text="Later").relayed)

    def test_refresh_says_hello_and_flags_a_clash(self):
        with mock.patch("apps.team.wire.call", return_value={"enabled": True, "site": "21", "numbers": 3}):
            from apps.talk import partners
            out = partners.refresh()
        self.assertEqual(out["clash"], ["Serrekunda branch"])
        self.assertNotIn("partner-21", core.files()["pjsip.conf"])  # never route to our own code
        boss = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(boss)
        self.assertContains(self.client.get("/talk/sites/"), "uses the same site code")


class CallLogAndAgentTests(Base):
    def test_call_log_import_keeps_one_row_per_call_with_its_cost(self):
        t = Trunk.get()
        t.enabled, t.host, t.price_per_min = True, "sip.example.gm", 2.5
        t.save()
        text = ('"1797207902.0","2026-12-14 00:25:02","3456","""Awa"" <3456>","2005","NO ANSWER",32,0,"local"\n'
                '"1797207902.0","2026-12-14 00:25:34","3456","""Awa"" <3456>","2005","ANSWERED",40,35,"local"\n'
                '"1797207999.4","2026-12-14 00:30:00","1000","""Boss"" <1000>","+2207001234","ANSWERED",70,61,'
                '"outside"\n')
        self.assertEqual(core.import_calls(text), 2)
        local = Call.objects.get(uid="1797207902.0")
        self.assertEqual((local.seconds, local.status, local.caller_name), (35, "answered", "Awa"))
        out = Call.objects.get(kind="outside")
        self.assertEqual(float(out.cost), 5.0)                     # 61 s → 2 minutes
        self.assertEqual(core.import_calls(text), 2)
        self.assertEqual(Call.objects.count(), 2)

    def test_agent_writes_only_talk_files(self):
        from agent.core import Agent, RecordingRunner
        ag = Agent(runner=RecordingRunner())
        with self.assertRaises(ValueError):
            ag.cmd_talk_apply(files={"../../etc/passwd": "x"})
        with self.assertRaises(ValueError):
            ag.cmd_talk_apply(files={"modules.conf": "x"})
        self.assertEqual(ag.cmd_talk_apply(files={"pjsip.conf": "[global]\n"})["written"], ["pjsip.conf"])
        self.assertTrue(ag.cmd_talk_status()["running"])


class ApplyAndFirewallTests(Base):
    def test_apply_writes_the_call_server_and_opens_its_ports(self):
        from apps.core.services.config_builder import build_bundle, build_cfg
        from apps.network.models import WanLink
        WanLink.objects.create(name="fibre", iface="eth0", proto="dhcp")
        Network.objects.create(name="Hotspot", iface="br-hs", cidr="10.5.50.1/24", zone="hotspot", dhcp_enabled=False)
        core.for_voucher(self.v, "Awa")
        t = Trunk.get()
        t.enabled, t.host = True, "127.0.0.7"
        t.save()
        cfg = build_cfg()
        self.assertEqual(cfg["talk"]["ifaces"], ["br-hs"])
        self.assertEqual(cfg["talk"]["trunk_ips"], ["127.0.0.7"])
        b = build_bundle(cfg)
        self.assertIn("/etc/asterisk/pjsip.conf", b["files"])
        self.assertIn("systemctl enable --now asterisk", " ".join(b["cmds"]))
        self.assertIn('iifname "br-hs" meta l4proto { tcp, udp } th dport 5060 counter accept', b["nft"])
        self.assertIn("ip saddr { 127.0.0.7 } udp dport { 5060, 10000-10999 }", b["nft"])
        if shutil.which("nft"):
            r = subprocess.run(["nft", "-c", "-f", "-"], input=b["nft"], capture_output=True, text=True)
            if "Operation not permitted" not in r.stderr:
                self.assertEqual(r.returncode, 0, r.stderr)
        from agent.core import SAFE_PATH_PREFIXES, Agent, RecordingRunner
        from agent.talk import OWNED
        self.assertEqual({p for p in b["files"] if p.startswith("/etc/asterisk/")},
                         {f"/etc/asterisk/{n}" for n in OWNED})
        for path in b["files"]:                                   # the agent accepts every file Apply sends
            self.assertTrue(path.startswith(SAFE_PATH_PREFIXES), path)
        self.assertFalse("/etc/asterisk/modules.conf".startswith(SAFE_PATH_PREFIXES))
        Agent(runner=RecordingRunner()).cmd_apply(b)              # the real check, as on the box
        Module.objects.filter(key="talk").update(enabled=False)
        invalidate()
        b = build_bundle(build_cfg())
        self.assertIn("systemctl disable --now asterisk", " ".join(b["cmds"]))
        self.assertNotIn("calls:", b["nft"])

    def test_wanted_service(self):
        from io import StringIO

        from django.core.management import call_command
        out = StringIO()
        call_command("ehs_wanted_services", stdout=out)
        self.assertIn("asterisk", out.getvalue().split())


class PageTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(get_user_model().objects.create_superuser("boss", "b@x.gm", "pw"))

    def test_every_page_opens_and_settings_drive_the_plans(self):
        core.for_voucher(self.v, "Awa")
        for url, text in (("/talk/", "Customers get the app"), ("/talk/people/", "Awa"),
                          ("/talk/phones/", "Add a desk phone"), ("/talk/support/", "Message everyone"),
                          ("/talk/calls/", "Call log"), ("/talk/sites/", "Boxes together"),
                          ("/talk/trunk/", "SIP trunk"), ("/talk/settings/", "What each plan may do")):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertContains(r, text, msg_prefix=url)
        ApplianceSettings.objects.update(config_dirty=False)
        net = Network.objects.create(name="Office", iface="br-lan", cidr="10.10.10.1/24", zone="lan", dhcp_enabled=False)
        self.client.post("/talk/settings/", {"action": "settings", "guests": "onnet", "staff_access": "world",
                                             f"plan_{self.basic.pk}": "support", f"plan_{self.day.pk}": "world",
                                             "site_code": "45", "networks": [str(net.pk)], "support_name": "Help desk",
                                             "support_ring": "20", "max_file_mb": "8", "keep_days": "30"})
        self.assertEqual(Plan.objects.get(pk=self.basic.pk).talk, "support")
        self.assertEqual(Plan.objects.get(pk=self.day.pk).talk, "world")
        st = TalkSettings.get()
        self.assertEqual((st.site_code, st.guests, st.support_name, st.networks), ("45", "onnet", "Help desk",
                                                                                   [str(net.pk)]))
        self.assertTrue(ApplianceSettings.get().config_dirty)

    def test_desk_phone_setup_card_and_the_web_app(self):
        net = Network.objects.create(name="Office", iface="br-lan", cidr="10.10.10.1/24", zone="lan", dhcp_enabled=False)
        r = self.client.post("/talk/phones/", {"action": "phone_add", "name": "Reception", "network": net.pk,
                                               "support": "on"}, follow=True)
        p = TalkUser.objects.get(kind="phone")
        self.assertContains(r, p.sip_secret)
        self.assertContains(r, "10.10.10.1")
        self.assertTrue(p.support)
        self.client.logout()
        r = self.client.get("/talk/app/")
        self.assertContains(r, "EHS Talk")
        self.assertContains(r, "jssip.min.js")
        self.assertEqual(self.client.get("/talk/app/manifest.webmanifest").json()["scope"], "/talk/app/")
        self.assertIn(b"caches", self.client.get("/talk/app/sw.js").content)
        Module.objects.filter(key="talk").update(enabled=False)
        invalidate()
        self.assertEqual(self.client.get("/talk/app/").status_code, 404)
        self.assertEqual(self.client.get("/talk/api/chats").status_code, 404)


class AsteriskTests(SimpleTestCase):
    """The configuration the box writes, loaded by a real Asterisk, with desk phones (SIPp) calling through it."""

    def setUp(self):
        if not talk_rig.available():
            self.skipTest("Asterisk and SIPp are not installed here")

    def state(self, site, bind, users, partners=(), support=()):
        return {"qualify": 0, "site": site, "bind": bind, "ws_port": 18088 + int(site), "rtp": (20000 + 100 * int(site),
                                                                                              20099 + 100 * int(site)),
                "support": {"number": "100", "ring": 8, "members": list(support)}, "echo": "600",
                "users": [{"number": n, "name": nm, "secret": s, "access": acc, "webrtc": False} for n, nm, s, acc in users],
                "partners": list(partners)}

    def test_calls_on_one_box_support_line_and_who_may_call_what(self):
        users = [("2001", "Front desk", "aaa111", "onnet"), ("2002", "Back office", "bbb222", "onnet"),
                 ("2003", "Visitor", "ccc333", "support")]
        a = talk_rig.Box("a", "127.0.0.2").start(asterisk.render(self.state("21", "127.0.0.2", users, support=["2002"])))
        try:
            callee = talk_rig.Phone(a, "2002", "bbb222").answer()
            self.assertTrue(callee.registered, callee.errors())
            self.assertEqual(talk_rig.Phone(a, "2001", "aaa111").call("2002"), 0)
            self.assertEqual(callee.wait(20), 0)
            callee = talk_rig.Phone(a, "2002", "bbb222").answer()
            self.assertEqual(talk_rig.Phone(a, "2003", "ccc333").call("100"), 0)       # a visitor reaches support
            self.assertEqual(callee.wait(20), 0)
            self.assertNotEqual(talk_rig.Phone(a, "2003", "ccc333").call("2001", timeout=8), 0)   # but no one else
            self.assertEqual(talk_rig.Phone(a, "2001", "aaa111").call("600"), 0)       # the sound test answers
            self.assertNotEqual(talk_rig.Phone(a, "2001", "wrong").call("2002", timeout=8), 0)
            rows = asterisk.parse_cdr(a.cdr())
            kinds = {r["kind"] for r in rows if r["status"] == "ANSWERED"}
            self.assertEqual(kinds, {"local", "support"})
        finally:
            a.stop()

    def test_two_boxes_call_each_other_by_site_code(self):
        a = talk_rig.Box("a", "127.0.0.2").start(asterisk.render(self.state(
            "21", "127.0.0.2", [("2001", "Awa at A", "aaa111", "onnet")],
            partners=[{"site": "34", "address": "127.0.0.3", "my_address": "127.0.0.2"}])))
        b = talk_rig.Box("b", "127.0.0.3").start(asterisk.render(self.state(
            "34", "127.0.0.3", [("2005", "Lamin at B", "bbb555", "onnet")],
            partners=[{"site": "21", "address": "127.0.0.2", "my_address": "127.0.0.3"}], support=["2005"])))
        try:
            callee = talk_rig.Phone(b, "2005", "bbb555").answer()
            self.assertEqual(talk_rig.Phone(a, "2001", "aaa111").call("342005"), 0)
            self.assertEqual(callee.wait(20), 0)
            self.assertIn('"212001"', b.cdr())                   # B sees who called, with A's site code to call back
            callee = talk_rig.Phone(b, "2005", "bbb555").answer()
            self.assertEqual(talk_rig.Phone(a, "2001", "aaa111").call("34100"), 0)     # B's support line
            self.assertEqual(callee.wait(20), 0)
        finally:
            a.stop()
            b.stop()


class BrowserCallTests(__import__("django.contrib.staticfiles.testing", fromlist=["x"]).StaticLiveServerTestCase):
    """Two Chromium phones open the Talk web app, sign in with voucher codes, and call each other through a real
    Asterisk running the configuration the box wrote: it rings with the caller's name, is answered, sound flows
    both ways (WebRTC, through the box), and hangs up — and a message and the call show up in the apps."""

    def setUp(self):
        try:
            from playwright.sync_api import sync_playwright  # noqa: F401
        except ImportError:
            self.skipTest("Playwright is not installed here")
        if not talk_rig.available():
            self.skipTest("Asterisk and SIPp are not installed here")
        import os
        import tempfile
        self._env = mock.patch.dict(os.environ, {"DJANGO_ALLOW_ASYNC_UNSAFE": "1"})
        self._env.start()
        self.tmp = tempfile.mkdtemp()
        self.media = override_settings(DATA_DIR=__import__("pathlib").Path(self.tmp))
        self.media.enable()
        cache.clear()
        on("hotspot", "talk")
        plan = Plan.objects.create(name="Day", price=25, talk="onnet")
        Voucher.objects.create(code="11110001", plan=plan)
        Voucher.objects.create(code="11110002", plan=plan)
        self.box = talk_rig.Box("web", "127.0.0.5")
        self.box.start(self.render())
        self.agent = mock.patch("agent.client.call", side_effect=self.fake_agent)
        self.agent.start()
        from tests.talk_browser import FrontDoor
        self.front = FrontDoor(self.server_thread.port, 18999)

    def tearDown(self):
        self.agent.stop()
        self.box.stop()
        self.media.disable()
        self._env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)
        invalidate()

    def render(self):
        st = core.state()
        st.update({"bind": "127.0.0.5", "ws_port": 18999, "qualify": 0})
        return asterisk.render(st)

    def fake_agent(self, cmd, **kw):
        if cmd == "talk_apply":                       # the box gives the call server its new configuration
            self.box.reload(self.render())
            return {"written": list(kw["files"])}
        if cmd == "talk_cdr_take":
            return {"text": ""}
        return {"running": True, "contacts": {}, "calls": []}

    def test_two_browsers_call_and_message_each_other(self):
        from playwright.sync_api import sync_playwright

        from tests.talk_browser import CHROME_ARGS
        base = f"http://localhost:{self.front.port}"
        with sync_playwright() as pw:
            br = pw.chromium.launch(args=CHROME_ARGS)
            try:
                a, b = br.new_context().new_page(), br.new_context().new_page()

                def signin(pg, code, name):
                    pg.goto(base + "/talk/app/")
                    pg.fill("input[name=code]", code)
                    pg.fill("input[name=name]", name)
                    pg.click("#signinForm button[type=submit]")
                    pg.wait_for_selector("#main:not([hidden])", timeout=15000)
                    pg.wait_for_selector("#regState.on", timeout=20000)      # signed in to the call server
                    return pg.text_content("#meNum").split(" ")[0]
                signin(a, "11110001", "Awa")
                nb = signin(b, "11110002", "Bakary")
                # a message first
                a.click("#newChat")
                a.fill("#sheetBody input", nb)
                a.click("#sheetBody .btn.primary")
                a.fill("#msgText", "Are you at the shop?")
                a.click("#sendBtn")
                b.wait_for_selector("#chatList .row", timeout=10000)
                self.assertIn("Are you at the shop?", b.text_content("#chatList"))
                self.assertIn("Awa", b.text_content("#chatList"))
                # then a call, from the chat
                a.click("#chatCall")
                b.wait_for_selector("#call:not([hidden]) #answerBtn:not([hidden])", timeout=15000)
                self.assertEqual(b.text_content("#callName"), "Awa")
                b.click("#answerBtn")
                a.wait_for_function("/\\d+:\\d\\d/.test(document.getElementById('callState').textContent)",
                                    timeout=15000)
                time.sleep(2.5)
                sa = a.evaluate("EHSTalk.callStats()")
                sb = b.evaluate("EHSTalk.callStats()")
                self.assertGreater(sa["rx"], 5000, sa)               # sound reached A …
                self.assertGreater(sb["rx"], 5000, sb)               # … and B
                self.assertIn("Up", self.box.cli("core show channels"))
                a.click("#hangBtn")
                b.wait_for_function("document.getElementById('call').hidden", timeout=10000)
                self.assertNotIn("Up ", self.box.cli("core show channels"))
            finally:
                br.close()
