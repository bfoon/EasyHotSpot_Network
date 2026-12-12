"""The box's gateways against the EHS Device Lab's simulators, end to end over real sockets: ZKTeco machines on the
network (TCP 4370, Comm Key, staff, punches, live punches, door, clock) and pushing to /iclock/ (pairing, serials,
internet machines), Hikvision and Dahua event streams with digest login, Zigbee2MQTT / Tasmota / ESPHome through
the lab's MQTT broker and paho, Shelly over HTTP, Tuya through a signed test cloud, Modbus meters — plus the
"Add a machine" wizard API, the lab page and downloads, and the firewall for machines over the internet."""
import io
import json
import sys
import time
import zipfile
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import LiveServerTestCase, TestCase, TransactionTestCase
from django.utils import timezone

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.iot.gateways import worker_for, zkteco
from apps.iot.models import Gateway, IotSettings, Person, Punch, TerminalCommand, Thing
from apps.iot.services import pool, rules

LAB = Path(settings.BASE_DIR) / "tools" / "devicelab"
if str(LAB) not in sys.path:
    sys.path.insert(0, str(LAB))

from devicelab import zkproto as LZ  # noqa: E402
from devicelab.lab import Lab  # noqa: E402

U = get_user_model()


def wait(cond, secs=10.0, step=0.1):
    end = time.time() + secs
    while time.time() < end:
        try:
            if cond():
                return True
        except Exception:
            pass
        time.sleep(step)
    return False


class Mixin:
    def setUp(self):
        cache.clear()
        rules._mem["v"] = None
        pool.SYNC = True
        Module.objects.update_or_create(key="iot", defaults={"enabled": True})
        Module.objects.update_or_create(key="cctv", defaults={"enabled": False})
        invalidate()
        self.lab = Lab({"bind": "127.0.0.1", "box": "127.0.0.1", "advertise": "127.0.0.1", "mqtt_host": "127.0.0.1"})
        self.workers = []

    def tearDown(self):
        for w in self.workers:
            w.stop()
        self.lab.stop_all()
        pool.SYNC = False

    def lablog(self):
        from devicelab import bus
        return "\n".join(f"[{h['src']}] {h['msg']}" for h in list(bus.history)[-15:])

    def run_gateway(self, gw):
        w = worker_for(gw)
        w.start()
        self.workers.append(w)
        return w


class Protocol(TestCase):
    def test_box_and_lab_speak_the_same_zk_protocol(self):
        box = (Path(settings.BASE_DIR) / "apps/iot/gateways/zkproto.py").read_text()
        self.assertEqual(box, (LAB / "devicelab/zkproto.py").read_text())
        d = timezone.localtime().replace(tzinfo=None, microsecond=0)
        self.assertEqual(LZ.decode_time(LZ.encode_time(d)), d)
        self.assertEqual(LZ.parse_time6(LZ.time6(d)), d)
        self.assertEqual(len(LZ.commkey(1234, 777)), 4)
        u = {"uid": 3, "pin": "17", "name": "Awa Jallow", "card": 1234567}
        self.assertEqual(LZ.parse_users(len(LZ.user_record(u)).to_bytes(4, "little") + LZ.user_record(u))[0]["name"],
                         "Awa Jallow")
        ev = LZ.parse_events(LZ.event_record({"pin": "17", "verify": 15, "state": 1, "at": d}))
        self.assertEqual((ev[0]["pin"], ev[0]["verify"], ev[0]["at"]), ("17", 15, d))


# ------------------------------------------------------------------ ZKTeco on the network (TCP 4370)
class ZkLan(Mixin, TransactionTestCase):
    def test_machine_on_the_network(self):
        m = self.lab.add("zk", model="MB460", mode="lan", lan_port=0, comm_key=4321, name="Front desk")
        m.start()
        old = timezone.localtime().replace(tzinfo=None, microsecond=0) - timezone.timedelta(minutes=5)
        m.punch(pin="1", method="finger", at=old)
        gw = Gateway(kind="zklan", name="Front desk terminal", host="127.0.0.1", port=m.cfg["lan_port"],
                     config={"area": "Reception"})
        gw.set_password("4321")
        gw.save()
        self.run_gateway(gw)
        self.assertTrue(wait(lambda: Punch.objects.count() == 1), Gateway.objects.get(pk=gw.pk).status_note)
        t = Thing.objects.get(kind="attendance")
        self.assertEqual((t.name, t.area, t.info["serial"], t.info["model"]), ("Front desk terminal", "Reception",
                                                                                 m.sn, "MB460"))
        self.assertEqual(Person.objects.count(), 8)                    # staff learnt from the machine
        p = Punch.objects.get()
        self.assertEqual((p.person.pin, p.method, p.thing), ("1", "finger", t))
        self.assertEqual(Gateway.objects.get(pk=gw.pk).status, "ok")
        m.punch(pin="2", method="face")                                 # live
        self.assertTrue(wait(lambda: Punch.objects.count() == 2))
        self.assertEqual(Punch.objects.get(person__pin="2").method, "face")
        Person.objects.create(name="New Staff", pin="44", card="999")
        from apps.iot.gateways import command
        command(t, "sync")
        command(t, "open")
        self.assertTrue(wait(lambda: m.user("44") is not None))
        self.assertEqual(m.user("44")["name"], "New Staff")
        self.assertTrue(wait(lambda: not TerminalCommand.objects.filter(done_at=None).exists()))
        self.assertTrue(any("DOOR UNLOCKED" in h["msg"] for h in __import__("devicelab.bus").bus.history))

    def test_wrong_comm_key_is_said(self):
        m = self.lab.add("zk", mode="lan", lan_port=0, comm_key=55)
        m.start()
        gw = Gateway.objects.create(kind="zklan", name="Locked", host="127.0.0.1", port=m.cfg["lan_port"])
        self.run_gateway(gw)
        self.assertTrue(wait(lambda: "Comm Key" in Gateway.objects.get(pk=gw.pk).status_note))


# ------------------------------------------------------------------ ZKTeco pushing to the box (/iclock/)
class ZkPush(Mixin, LiveServerTestCase):
    host = "127.0.0.1"                      # not "localhost": no IPv6 detour that can stall the first call

    def setUp(self):
        super().setUp()
        host, port = self.live_server_url.split("//")[1].split(":")
        self.lab.settings.update(box=host, zk_port=int(port))

    def test_pairing_window_names_the_machine(self):
        IotSettings.get()
        IotSettings.objects.update(zk_pair_until=timezone.now() + timezone.timedelta(minutes=10),
                                   zk_pair_name="Branch terminal", zk_pair_area="Branch office")
        m = self.lab.add("zk", model="SpeedFace-V5L", mode="push")
        m.start()
        for pin in ("1", "2", "3"):              # three people (one person twice within a minute counts once)
            m.punch(pin=pin)
        self.assertTrue(wait(lambda: Punch.objects.count() == 3, 15), self.lablog())
        t = Thing.objects.get(kind="attendance")
        self.assertEqual((t.name, t.area, t.enabled, t.info["net"]), ("Branch terminal", "Branch office", True, "lan"))
        self.assertTrue(wait(lambda: Person.objects.count() == 8, 15), f"{Person.objects.count()} people\n" + self.lablog())   # the machine's staff list
        self.assertEqual(cache.get("iot:zk:paired")["sn"], m.sn)
        Person.objects.create(name="From the box", pin="77")
        from apps.iot.services.attendance import sync_people
        sync_people(t)
        self.assertTrue(wait(lambda: m.user("77") is not None, 20))

    def test_unknown_machine_waits_then_serial_accepted(self):
        m = self.lab.add("zk", mode="push")
        m.start()
        m.punch()
        gw_ok = wait(lambda: Gateway.objects.filter(kind="zkteco").exists() and
                     m.sn in (Gateway.objects.get(kind="zkteco").heard or {}), 15)
        self.assertTrue(gw_ok)
        self.assertEqual(Gateway.objects.get(kind="zkteco").heard[m.sn]["state"], "waiting")
        self.assertFalse(Punch.objects.exists())
        Thing.objects.filter(ext_id=f"zk:{m.sn}").update(enabled=True, reviewed=True)
        m.wake.set()
        self.assertTrue(wait(lambda: Punch.objects.count() >= 1, 25))


class ZkInternet(Mixin, TestCase):
    def test_internet_machines_need_the_switch(self):
        c = self.client
        r = c.get("/iclock/cdata?SN=NET123", REMOTE_ADDR="41.223.10.5")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(Gateway.objects.get(kind="zkteco").heard["NET123"]["state"],
                         "refused: internet machines are off")
        IotSettings.objects.update(zk_online=True, zk_online_from="197.0.0.0/8")
        self.assertEqual(c.get("/iclock/cdata?SN=NET123", REMOTE_ADDR="41.223.10.5").status_code, 403)
        IotSettings.objects.update(zk_online_from="")
        self.assertEqual(c.get("/iclock/cdata?SN=NET123", REMOTE_ADDR="41.223.10.5").status_code, 200)
        t = Thing.objects.get(ext_id="zk:NET123")
        self.assertEqual((t.enabled, t.info["net"]), (False, "internet"))
        self.assertEqual(zkteco.net_of("100.72.1.1"), "internet")      # carrier NAT
        self.assertEqual(zkteco.net_of("10.1.2.3"), "lan")

    def test_wizard_api_and_firewall(self):
        boss = U.objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(boss)
        post = lambda b: self.client.post("/api/v1/iot/zk", json.dumps(b), content_type="application/json")  # noqa
        st = self.client.get("/api/v1/iot/zk").json()
        self.assertEqual(st["port"], 8081)
        r = post({"action": "serial", "serial": "CQZ7-1234 56", "name": "Gate terminal", "area": "Main gate"}).json()
        m = next(x for x in r["machines"] if x["serial"] == "CQZ7123456")
        self.assertTrue(m["enabled"])
        r = post({"action": "pair", "minutes": 10, "name": "Next one", "area": "Store"}).json()
        self.assertTrue(r["pairing"]["open"])
        self.client.get("/iclock/cdata?SN=PAIR999")
        self.assertEqual(Thing.objects.get(ext_id="zk:PAIR999").name, "Next one")
        self.assertEqual(post({"action": "probe", "host": "127.0.0.1", "port": 1}).status_code, 400)
        r = post({"action": "settings", "online": True, "public_host": "box.example.gm",
                  "online_from": "41.223.0.0/16"}).json()
        self.assertTrue(r["online"])
        from apps.core.services import config_builder as cb
        from apps.network.models import Network, WanLink
        WanLink.objects.create(name="fibre", iface="eth0", proto="dhcp")
        Network.objects.create(name="Office", iface="br-lan", cidr="192.168.10.1/24", zone="lan", dhcp_enabled=False)
        nft = cb.build_bundle(cb.build_cfg())["nft"]
        self.assertIn('ip saddr { 41.223.0.0/16 } tcp dport 8081 counter accept comment "Sense attendance machines '
                      'over the internet"', nft)
        self.assertEqual(self.client.get("/api/v1/iot/zk").json()["lan"][0]["ip"], "192.168.10.1")

    def test_lab_page_and_downloads(self):
        boss = U.objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(boss)
        self.assertContains(self.client.get("/iot/lab/"), "iot/iot.js")
        z = zipfile.ZipFile(io.BytesIO(self.client.get("/iot/lab/ehs-devicelab.zip").content))
        names = z.namelist()
        self.assertIn("ehs-devicelab/ehs_devicelab.py", names)
        self.assertIn("ehs-devicelab/devicelab/zk.py", names)
        self.assertFalse([n for n in names if "__pycache__" in n])
        j = json.loads(self.client.get("/iot/lab/ehs-devicelab-box.json?demo=1").content)
        hook = Gateway.objects.get(kind="webhook")
        self.assertEqual((j["settings"]["hook_token"], j["settings"]["mqtt_pass"], j["demo"]),
                         (hook.token, IotSettings.get().broker_password(), True))
        p = Path(self.tmpfile())
        p.write_text(json.dumps(j))
        lab = Lab.load(str(p))
        self.assertEqual(len(lab.devices), 11)
        self.assertEqual(lab.settings["hook_token"], hook.token)
        guard = U.objects.create_user("g", password="pw")
        from apps.core.models import UserProfile
        UserProfile.objects.update_or_create(user=guard, defaults={"role": "cctv"})
        self.client.force_login(guard)
        self.assertEqual(self.client.get("/iot/lab/ehs-devicelab-box.json").status_code, 403)

    def tmpfile(self):
        import tempfile
        f = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
        f.close()
        self.addCleanup(lambda: Path(f.name).unlink(missing_ok=True))
        return f.name


# ------------------------------------------------------------------ door controllers, MQTT, HTTP, cloud, Modbus
class Gateways(Mixin, TransactionTestCase):
    def test_hikvision_and_dahua_streams_with_digest(self):
        Person.objects.create(name="Awa", pin="1")
        hk = self.lab.add("hikvision", model="DS-K1T671M", port=0, people=[{"pin": "1", "name": "Awa", "card": 5}])
        dh = self.lab.add("dahua", model="ASC1202C-D", port=0, people=[{"pin": "1", "name": "Awa", "card": 5}])
        hk.start()
        dh.start()
        g1 = Gateway(kind="hikvision", name="Main door", host="127.0.0.1", port=hk.cfg["port"], username="admin")
        g1.set_password("Lab12345")
        g1.save()
        g2 = Gateway(kind="dahua", name="Store", host="127.0.0.1", port=dh.cfg["port"], username="admin")
        g2.set_password("Lab12345")
        g2.save()
        self.run_gateway(g1)
        self.run_gateway(g2)
        self.assertTrue(wait(lambda: hk.stream.listeners and dh.stream.listeners))
        hk.act("face:ok", pin="1")
        dh.act("door2:forced")
        hk.act("input1:on")
        self.assertTrue(wait(lambda: Punch.objects.filter(method="face").exists()), self.lablog())
        self.assertTrue(wait(lambda: Thing.objects.filter(ext_id="dahua:127.0.0.1:door2", state__door="forced").exists()))
        self.assertTrue(wait(lambda: Thing.objects.filter(ext_id="hik:127.0.0.1:in1", state__input=True).exists()))
        from apps.iot.gateways import command
        command(Thing.objects.get(ext_id="hik:127.0.0.1:door1"), "open")     # remote open, digest-authenticated
        self.assertTrue(wait(lambda: hk.door_state.get(1) == "open", 3))
        bad = Gateway(kind="dahua", name="Wrong", host="127.0.0.1", port=dh.cfg["port"], username="admin")
        bad.set_password("nope")
        bad.save()
        self.run_gateway(bad)
        self.assertTrue(wait(lambda: "password" in Gateway.objects.get(pk=bad.pk).status_note))

    def test_zigbee_tasmota_esphome_through_the_lab_broker(self):
        b = self.lab.add("broker", port=0, user="ehs", password="pw")
        b.start()
        self.lab.settings.update(mqtt_port=b.cfg["port"], mqtt_user="ehs", mqtt_pass="pw")
        z = self.lab.add("z2m")
        ta = self.lab.add("tasmota", model="Sonoff S31")
        es = self.lab.add("esphome")
        for d in (z, ta, es):
            d.start()
        gw = Gateway(kind="mqtt", name="Lab broker", host="127.0.0.1", port=b.cfg["port"], username="ehs")
        gw.set_password("pw")
        gw.save()
        self.run_gateway(gw)
        self.assertTrue(wait(lambda: Thing.objects.filter(ext_id="z2m:Front door").exists(), 15))
        self.assertEqual(Thing.objects.get(ext_id="z2m:Front door").info["model"], "MCCGQ11LM")
        z.act("Front door|open")
        self.assertTrue(wait(lambda: Thing.objects.get(ext_id="z2m:Front door").state.get("contact") == "open"))
        z.act("Reception panic|press")
        self.assertTrue(wait(lambda: Thing.objects.get(ext_id="z2m:Reception panic").state.get("panic") is True))
        self.assertTrue(wait(lambda: Thing.objects.filter(ext_id=f"tas:{ta.topic}").exists()))
        self.assertTrue(wait(lambda: Thing.objects.filter(ext_id=f"ha:{es.node}", state__has_key="temperature").exists()))
        from apps.iot.gateways import command, mqtt as box_mqtt
        light = Thing.objects.get(ext_id="z2m:Outside lights")
        with self.settings():
            orig = box_mqtt.connect_args
            box_mqtt.connect_args = lambda g: ("127.0.0.1", b.cfg["port"], "ehs", "pw")
            try:
                command(light, "on")
                command(Thing.objects.get(ext_id=f"ha:{es.node}"), "on")
            finally:
                box_mqtt.connect_args = orig
        self.assertTrue(wait(lambda: z.state["Outside lights"]["state"] == "ON"))
        self.assertTrue(wait(lambda: es.vals["relay"] == "ON"))

    def test_shelly_tuya_modbus(self):
        sh = self.lab.add("shelly", port=0, mqtt=False)
        tu = self.lab.add("tuya", port=0)
        mb = self.lab.add("modbus", port=0, model="Eastron SDM120", name="Main meter")
        for d in (sh, tu, mb):
            d.start()
        g_sh = Gateway.objects.create(kind="shelly", name="Shellys", config={"hosts": f"127.0.0.1:{sh.cfg['port']}",
                                                                             "interval": 2})
        g_tu = Gateway(kind="tuya", name="Smart Life", config={"region": "custom", "access_id": "lab-tuya-id",
                                                               "base_url": f"http://127.0.0.1:{tu.cfg['port']}",
                                                               "interval": 10})
        g_tu.set_password("lab-tuya-secret")
        g_tu.save()
        from apps.iot.catalog import MODBUS_PRESETS
        regs = [dict(r, thing="Main meter") for r in MODBUS_PRESETS["Eastron SDM120"]]
        g_mb = Gateway.objects.create(kind="modbus", name="Meter", host="127.0.0.1", port=mb.cfg["port"],
                                      config={"registers": regs, "interval": 2})
        for g in (g_sh, g_tu, g_mb):
            self.run_gateway(g)
        self.assertTrue(wait(lambda: Thing.objects.filter(gateway=g_sh).exists()))
        from apps.iot.gateways import command
        command(Thing.objects.get(gateway=g_sh), "on")
        self.assertTrue(sh.output)
        self.assertTrue(wait(lambda: Thing.objects.filter(gateway=g_tu).count() == 6, 15),
                        Gateway.objects.get(pk=g_tu.pk).status_note)
        door = Thing.objects.get(gateway=g_tu, name="Main door sensor")
        self.assertEqual(door.kind, "door")
        plug = Thing.objects.get(gateway=g_tu, name="Office plug")
        command(plug, "off")
        self.assertIs(next(s for s in tu.devs if s["name"] == "Office plug")["status"][0]["value"], False)
        self.assertTrue(wait(lambda: 180 < (Thing.objects.filter(gateway=g_mb).first().state.get("voltage") or 0) < 250))
        bad = Gateway(kind="tuya", name="Bad", config={"region": "custom", "access_id": "lab-tuya-id",
                                                       "base_url": f"http://127.0.0.1:{tu.cfg['port']}"})
        bad.set_password("wrong")
        bad.save()
        self.run_gateway(bad)
        self.assertTrue(wait(lambda: "sign invalid" in Gateway.objects.get(pk=bad.pk).status_note))

    def test_scan_finds_machines(self):
        m1 = self.lab.add("zk", mode="lan", lan_port=0)
        m2 = self.lab.add("zk", mode="lan", lan_port=0, comm_key=9)
        m1.start()
        m2.start()
        from apps.iot.gateways import zklan
        r = zklan.scan("127.0.0.1", port=m1.cfg["lan_port"])
        self.assertEqual(r["machines"][0]["serial"], m1.sn)
        r = zklan.scan("127.0.0.1", port=m2.cfg["lan_port"])
        self.assertTrue(r["machines"][0]["locked"])
        r = zklan.scan("127.0.0.1", port=m2.cfg["lan_port"], key=9)
        self.assertEqual(r["machines"][0]["serial"], m2.sn)
