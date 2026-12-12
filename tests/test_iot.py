"""Sense (IoT, access, attendance): gateways' parsers (Zigbee2MQTT, Tasmota, Shelly, Home Assistant discovery,
Hikvision, Dahua, ZKTeco push, Tuya, Modbus, webhooks), alarm-panel zones and incidents with the cameras that watch
a sensor (floor-plan geometry), automations (triggers, conditions, waits, "for N seconds", buttons, camera events,
box alerts), attendance (punches, late, the day sheet, Wi-Fi presence), the API, pages and the firewall / broker."""
import datetime
import json
import shutil
import tempfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.cctv import storage
from apps.cctv.models import Camera, CctvSettings, Event, FloorPlan, PlanCamera, Storage
from apps.core.models import Module, UserProfile
from apps.core.modules import invalidate
from apps.iot import catalog
from apps.iot.gateways import dahua, hikvision, modbus, mqtt, shelly, tuya, zkteco
from apps.iot.models import (Gateway, Incident, IotSettings, PendingStep, Person, Punch, Rule, RuleRun, Shift,
                             TerminalCommand, Thing)
from apps.iot.services import arming, attendance, incidents, pool, recipes, rules, signals

U = get_user_model()
API = "/api/v1/iot/"
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 200 + b"\xff\xd9"


class Base(TestCase):
    def setUp(self):
        cache.clear()
        rules._mem["v"] = None
        pool.SYNC = True
        for k in ("iot", "cctv"):
            Module.objects.update_or_create(key=k, defaults={"enabled": True})
        invalidate()
        self.tmp = tempfile.mkdtemp(prefix="ehs-iot-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.st = Storage.objects.create(name="Box disk", path=self.tmp, is_default=True, slug="box")
        storage.ensure_dirs(self.st)
        self.boss = U.objects.create_superuser("boss", "b@x.gm", "pw")
        self.gate = Camera.objects.create(name="Gate cam", location="Main gate", host="10.0.0.20", main_url="rtsp://x/1")
        self.hall = Camera.objects.create(name="Hall cam", location="Hall", host="10.0.0.21", main_url="rtsp://x/2")
        p = mock.patch("apps.iot.services.incidents.picture", return_value=JPEG)
        p.start()
        self.addCleanup(p.stop)
        self.mqtt_gw = Gateway.objects.create(name="Broker", kind="mqtt")
        self.router = mqtt.Router(self.mqtt_gw)

    def tearDown(self):
        pool.SYNC = False

    def door(self, name="Front door", area="Main gate", zone="entry"):
        return Thing.objects.create(gateway=self.mqtt_gw, ext_id=f"z2m:{name}", name=name, kind="door", zone=zone,
                                    area=area, state={"contact": "closed"})

    def as_(self, u=None):
        self.client.force_login(u or self.boss)
        return self.client

    def j(self, r, status=200):
        self.assertEqual(r.status_code, status, r.content[:600])
        return r.json()

    def post(self, url, body, status=200, u=None):
        return self.j(self.as_(u).post(API + url, json.dumps(body), content_type="application/json"), status)


# ------------------------------------------------------------------ gateways' parsers
class Parsers(Base):
    def test_zigbee2mqtt_devices_and_contact(self):
        devs = [{"type": "Coordinator", "friendly_name": "Coordinator"},
                {"type": "EndDevice", "friendly_name": "Back door", "ieee_address": "0x00158d",
                 "definition": {"vendor": "Aqara", "model": "MCCGQ11LM", "description": "Door sensor",
                                "exposes": [{"property": "contact"}, {"property": "battery"}]}},
                {"type": "EndDevice", "friendly_name": "Kitchen smoke",
                 "definition": {"vendor": "Heiman", "model": "HS1SA", "exposes": [{"property": "smoke"}]}}]
        self.assertEqual(self.router.handle("zigbee2mqtt/bridge/devices", json.dumps(devs)), "z2m-devices:2")
        t = Thing.objects.get(ext_id="z2m:Back door")
        self.assertEqual((t.kind, t.reviewed, t.zone, t.info["maker"]), ("door", False, "info", "Aqara"))
        self.assertEqual(Thing.objects.get(ext_id="z2m:Kitchen smoke").kind, "smoke")
        self.router.handle("zigbee2mqtt/Back door", json.dumps({"contact": False, "battery": 97, "linkquality": 80}))
        t.refresh_from_db()
        self.assertEqual(t.state, {"contact": "open", "battery": 97})          # contact false = magnet away = open
        self.router.handle("zigbee2mqtt/Back door/availability", json.dumps({"state": "offline"}))
        t.refresh_from_db()
        self.assertIs(t.state["online"], False)
        self.assertIsNone(self.router.handle("zigbee2mqtt/Back door/set", "{}"))

    def test_tasmota_and_shelly(self):
        self.router.handle("tele/plug1/SENSOR", json.dumps({"ENERGY": {"Power": 42, "Total": 1.5, "Voltage": 230}}))
        self.router.handle("stat/plug1/POWER", "ON")
        t = Thing.objects.get(ext_id="tas:plug1")
        self.assertEqual((t.state["power"], t.state["state"], t.state["voltage"]), (42, "on", 230))
        self.router.handle("shellyplus1pm-a1/events/rpc", json.dumps(
            {"method": "NotifyStatus", "params": {"switch:0": {"output": True, "apower": 12.5}}}))
        s = Thing.objects.get(ext_id="shelly:shellyplus1pm-a1")
        self.assertEqual((s.state["state"], s.state["power"]), ("on", 12.5))
        self.assertEqual(mqtt.command_message(s, "off")[1]["params"], {"id": 0, "on": False})
        self.router.handle("shellies/shellydw2-B1/sensor/state", "open")
        self.assertEqual(Thing.objects.get(ext_id="shelly:shellydw2-B1").state["contact"], "open")
        z = self.door("Garage")
        self.assertEqual(mqtt.command_message(Thing.objects.get(pk=z.pk), "on"), ("zigbee2mqtt/Garage/set", {"state": "ON"}))

    def test_home_assistant_discovery(self):
        cfg = {"~": "esp/gate", "name": "Gate contact", "uniq_id": "esp-gate-c", "dev_cla": "door",
               "stat_t": "~/state", "pl_on": "OPEN", "pl_off": "SHUT",
               "dev": {"ids": ["esp-gate"], "name": "Gate ESP", "mf": "Espressif"}}
        self.router.handle("homeassistant/binary_sensor/esp-gate/contact/config", json.dumps(cfg))
        self.router.handle("homeassistant/switch/esp-gate/relay/config", json.dumps(
            {"name": "Gate relay", "uniq_id": "esp-gate-r", "stat_t": "esp/gate/relay", "cmd_t": "esp/gate/relay/set",
             "dev": {"ids": ["esp-gate"], "name": "Gate ESP"}}))
        self.router.handle("homeassistant/sensor/esp-gate/t/config", json.dumps(
            {"name": "T", "uniq_id": "esp-gate-t", "dev_cla": "temperature", "stat_t": "esp/gate/sensor",
             "val_tpl": "{{ value_json.temp | float }}", "dev": {"ids": ["esp-gate"]}}))
        self.router.handle("esp/gate/state", "OPEN")
        self.router.handle("esp/gate/relay", "ON")
        self.router.handle("esp/gate/sensor", json.dumps({"temp": "31.5"}))
        t = Thing.objects.get(ext_id="ha:esp-gate")
        self.assertEqual(t.state, {"contact": "open", "state": "on", "temperature": 31.5})
        self.assertEqual(mqtt.command_message(t, "off"), ("esp/gate/relay/set", "OFF"))
        self.assertEqual(mqtt.template("{{ value_json['a']['b'] }}", '{"a": {"b": 3}}'), 3)

    def test_generic_json_and_heard_topics(self):
        self.router.handle("office/sensor1", json.dumps({"temperature": 22, "humidity": 50}))
        self.assertEqual(Thing.objects.get(ext_id="mqtt:office/sensor1").state["temperature"], 22)
        self.router.handle("factory/line1/count", "1234")
        self.router.flush_heard()
        self.mqtt_gw.refresh_from_db()
        self.assertIn("factory/line1/count", self.mqtt_gw.heard)
        self.assertIn("#", mqtt.subscriptions(self.mqtt_gw))

    def test_hikvision_stream(self):
        Person.objects.create(name="Awa Jallow", pin="17")
        gw = Gateway.objects.create(name="Main door", kind="hikvision", host="10.0.0.50")
        ev = {"ipAddress": "10.0.0.50", "dateTime": timezone.now().isoformat(), "eventType": "AccessControllerEvent",
              "AccessControllerEvent": {"majorEventType": 5, "subEventType": 75, "name": "Awa", "employeeNoString": "17",
                                        "doorNo": 1, "currentVerifyMode": "face", "attendanceStatus": "checkIn"}}
        xml = (b'<EventNotificationAlert version="2.0" xmlns="http://www.isapi.org/ver20/XMLSchema"><ipAddress>10.0.0.50'
               b'</ipAddress><eventType>IO</eventType><eventState>active</eventState><inputIOPortID>2</inputIOPortID>'
               b'</EventNotificationAlert>')
        body = json.dumps(ev).encode()
        stream = (b"--MIME_boundary\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(body) + body +
                  b"\r\n--MIME_boundary\r\nContent-Type: application/xml; charset=UTF-8\r\nContent-Length: %d\r\n\r\n" % len(xml)
                  + xml + b"\r\n--MIME_boundary\r\n")
        chunks = [stream[i:i + 37] for i in range(0, len(stream), 37)]               # arrives in pieces
        got = [hikvision.handle_event(gw, h, b) for h, b in hikvision.parts(chunks)]
        self.assertEqual(got, ["access", "io"])
        p = Punch.objects.get()
        self.assertEqual((p.person.name, p.method, p.direction, p.granted), ("Awa Jallow", "face", "in", True))
        self.assertEqual(Thing.objects.get(ext_id="hik:10.0.0.50:door1").state["access"], "granted")
        self.assertIs(Thing.objects.get(ext_id="hik:10.0.0.50:in2").state["input"], True)
        forced = dict(ev, AccessControllerEvent={"majorEventType": 5, "subEventType": 23, "doorNo": 1})
        hikvision.handle_event(gw, {"content-type": "application/json"}, json.dumps(forced).encode())
        self.assertEqual(Thing.objects.get(ext_id="hik:10.0.0.50:door1").state["door"], "forced")

    def test_dahua_lines(self):
        gw = Gateway.objects.create(name="Back door", kind="dahua", host="10.0.0.60")
        self.assertEqual(dahua.handle_event(gw, 'Code=AccessControl;action=Pulse;index=0;data={"UserID":"9",'
                                                '"CardName":"Musa","Method":15,"Status":0,"Type":"Entry"}'), "access")
        p = Punch.objects.get()
        self.assertEqual((p.granted, p.method, p.pin), (False, "face", "9"))
        dahua.handle_event(gw, "Code=AlarmLocal;action=Start;index=1")
        self.assertIs(Thing.objects.get(ext_id="dahua:10.0.0.60:in2").state["input"], True)
        dahua.handle_event(gw, 'Code=DoorStatus;action=Pulse;index=0;data={"Status":"Open"}')
        self.assertEqual(Thing.objects.get(ext_id="dahua:10.0.0.60:door1").state["door"], "open")

    def test_tuya_signature_and_mapping(self):
        a = tuya.sign("secret", "cid", "1700000000000", "n", "GET", "/v1.0/token?grant_type=1")
        self.assertEqual(a, tuya.sign("secret", "cid", "1700000000000", "n", "GET", "/v1.0/token?grant_type=1"))
        self.assertEqual(len(a), 64)
        self.assertEqual(a, a.upper())
        p = tuya.props_of([{"code": "doorcontact_state", "value": True}, {"code": "battery_percentage", "value": 80},
                           {"code": "va_temperature", "value": 254}, {"code": "pir", "value": "pir"},
                           {"code": "cur_power", "value": 1234}])
        self.assertEqual(p, {"contact": "open", "battery": 80, "temperature": 25.4, "occupancy": True, "power": 123.4})

    def test_shelly_modbus(self):
        self.assertEqual(shelly.props_gen1({"relays": [{"ison": True}], "meters": [{"power": 5}]}),
                         {"state": True, "power": 5})
        self.assertEqual(shelly.props_gen2({"switch:0": {"output": False, "apower": 0, "aenergy": {"total": 1500}}}),
                         {"state": False, "power": 0, "energy": 1.5})
        self.assertEqual(modbus.decode([0x4148, 0x0000], "f32"), 12.5)
        self.assertEqual(modbus.decode([0xFFFF], "s16", 0.1), -0.1)

    def test_webhook(self):
        gw = Gateway.objects.create(name="Hooks", kind="webhook")
        r = self.client.get(f"/iot/hook/{gw.token}/?device=gate&contact=open&area=Main+gate")
        self.assertEqual(r.json(), {"ok": True, "things": 1})
        t = Thing.objects.get(ext_id="hook:gate")
        self.assertEqual((t.state["contact"], t.area, t.kind), ("open", "Main gate", "door"))
        r = self.client.post(f"/iot/hook/{gw.token}/", json.dumps({"readings": [{"device": "tank", "temperature": 30},
                                                                                {"device": "pump", "state": "on"}]}),
                             content_type="application/json")
        self.assertEqual(r.json()["things"], 2)
        self.assertEqual(self.client.get("/iot/hook/nope/?device=x&contact=open").status_code, 404)


# ------------------------------------------------------------------ ZKTeco push
class Zkteco(Base):
    def test_handshake_accept_punches_users_commands(self):
        c = self.client
        r = c.get("/iclock/cdata?SN=ABC123456&options=all&pushver=2.4.1")
        self.assertIn("GET OPTION FROM: ABC123456", r.content.decode())
        self.assertIn("ATTLOGStamp=None", r.content.decode())
        t = Thing.objects.get(ext_id="zk:ABC123456")
        self.assertFalse(t.enabled)                                     # waits to be accepted
        line = f"5\t{timezone.localtime():%Y-%m-%d %H:%M:%S}\t0\t1\t0\t0"
        self.assertEqual(c.post("/iclock/cdata?SN=ABC123456&table=ATTLOG&Stamp=9", line,
                                content_type="text/plain").status_code, 403)     # kept on the machine for now
        self.assertFalse(Punch.objects.exists())
        Thing.objects.filter(pk=t.pk).update(enabled=True, reviewed=True)
        ops = "USER PIN=5\tName=Fatou Ceesay\tPri=0\tPasswd=\tCard=12345\tGrp=1\nOPLOG 4\t0\t2024-01-01 08:00:00\t0"
        c.post("/iclock/cdata?SN=ABC123456&table=OPERLOG&Stamp=3", ops, content_type="text/plain")
        self.assertEqual(Person.objects.get(pin="5").name, "Fatou Ceesay")
        r = c.post("/iclock/cdata?SN=ABC123456&table=ATTLOG&Stamp=10", line + "\n" + line, content_type="text/plain")
        self.assertEqual(r.content, b"OK: 2")
        p = Punch.objects.get()                                          # the same punch twice: kept once
        self.assertEqual((p.person.name, p.method, p.direction), ("Fatou Ceesay", "finger", "in"))
        self.assertEqual(Thing.objects.get(pk=t.pk).config["ATTLOGStamp"], "10")
        self.assertIn("ATTLOGStamp=10", c.get("/iclock/cdata?SN=ABC123456").content.decode())
        n = attendance.sync_people()
        self.assertEqual(n, 1)
        body = c.get("/iclock/getrequest?SN=ABC123456&INFO=Ver 8.0,3,2,100,10.0.0.9").content.decode()
        cmd = TerminalCommand.objects.get()
        self.assertEqual(body, f"C:{cmd.pk}:DATA UPDATE USERINFO PIN=5\tName=Fatou Ceesay\tPri=0\tPasswd=\tCard=12345\t"
                               f"Grp=1\tTZ=0000000100000000\n")
        self.assertEqual(c.get("/iclock/getrequest?SN=ABC123456").content, b"OK")
        c.post("/iclock/devicecmd?SN=ABC123456", f"ID={cmd.pk}&Return=0&CMD=DATA", content_type="text/plain")
        self.assertIsNotNone(TerminalCommand.objects.get().done_at)
        self.assertEqual(Thing.objects.get(pk=t.pk).info["firmware"], "Ver 8.0")

    def test_allowed_networks(self):
        gw = zkteco.gateway()
        gw.config = {"allow_from": "192.168.50.0/24"}
        gw.save()
        self.assertEqual(self.client.get("/iclock/cdata?SN=X1").status_code, 403)

    def test_old_records_do_not_start_automations(self):
        Person.objects.create(name="Old", pin="1")
        r = Rule.objects.create(name="any punch", graph={"nodes": [{"id": "a", "type": "when.punch", "cfg": {}},
                                                                   {"id": "b", "type": "do.notify", "cfg": {"text": "x"}}],
                                                         "edges": [{"from": "a", "to": "b"}]})
        rules.bump()
        attendance.record_punch(pin="1", at=timezone.now() - datetime.timedelta(days=2))
        self.assertEqual(RuleRun.objects.filter(rule=r).count(), 0)
        attendance.record_punch(pin="1")
        self.assertEqual(RuleRun.objects.filter(rule=r).count(), 1)


# ------------------------------------------------------------------ zones, incidents, cameras
class Alarms(Base):
    def test_door_alarms_only_when_armed_and_brings_its_cameras(self):
        t = self.door()
        signals.update(t, {"contact": "open"})
        self.assertFalse(Incident.objects.exists())                       # disarmed: an entry door does not alarm
        signals.update(t, {"contact": "closed"})
        arming.set_mode("away", "test")
        self.assertEqual(CctvSettings.get().arm_mode, "away")            # one arm mode with the CCTV
        signals.update(Thing.objects.get(pk=t.pk), {"contact": "open"})
        inc = Incident.objects.get()
        self.assertEqual(inc.title, "Front door: open")
        self.assertEqual([c.name for c in inc.cameras.all()], ["Gate cam"])      # same area as the camera group
        ev = Event.objects.get(pk=inc.cctv_events[0])
        self.assertEqual((ev.camera, ev.alarm, ev.attrs["iot"]), (self.gate, True, str(inc.pk)))
        self.assertTrue((self.st.root / ev.snapshot).exists())
        self.assertTrue(Thing.objects.get(pk=t.pk).alarm_active)
        signals.update(Thing.objects.get(pk=t.pk), {"contact": "closed"})
        signals.update(Thing.objects.get(pk=t.pk), {"contact": "open"})
        self.assertEqual(Incident.objects.count(), 1)                    # cool-down
        incidents.acknowledge(inc, "guard")
        self.assertIsNotNone(Event.objects.get(pk=ev.pk).acknowledged_at)

    def test_24h_and_bypass(self):
        smoke = Thing.objects.create(gateway=self.mqtt_gw, ext_id="s", name="Smoke", kind="smoke", zone="24h")
        signals.update(smoke, {"smoke": True})
        self.assertEqual(Incident.objects.get().title, "Smoke: SMOKE")  # whatever the arm mode
        arming.set_mode("away")
        w = Thing.objects.create(gateway=self.mqtt_gw, ext_id="w", name="Window", kind="door", zone="perimeter",
                                 bypass_until=timezone.now() + datetime.timedelta(hours=1))
        signals.update(w, {"contact": "open"})
        self.assertEqual(Incident.objects.count(), 1)

    def test_floor_plan_finds_the_camera_that_sees_it(self):
        plan = FloorPlan.objects.create(name="Ground", width=1000, height=500)
        PlanCamera.objects.create(plan=plan, camera=self.hall, x=0.1, y=0.5, angle=0, fov=60, range=0.5)     # looks right
        PlanCamera.objects.create(plan=plan, camera=self.gate, x=0.9, y=0.9, angle=180, fov=20, range=0.2)
        t = self.door(area="")
        t.plan, t.plan_x, t.plan_y = plan, 0.4, 0.5
        t.save()
        self.assertEqual(incidents.cameras_for(t), [self.hall])
        t.cameras.set([self.gate])                                        # linked by hand wins
        self.assertEqual(incidents.cameras_for(t), [self.gate])


# ------------------------------------------------------------------ automations
class Automations(Base):
    def make(self, graph, **kw):
        r = Rule.objects.create(name=kw.pop("name", "r"), graph=graph, cooldown=kw.pop("cooldown", 0), **kw)
        rules.bump()
        return r

    def test_recipe_door_armed_both_branches(self):
        g = recipes.BY_KEY["door_armed"]["graph"]
        self.assertEqual(rules.validate(g), [])
        r = self.make(json.loads(json.dumps(g)))
        t = self.door(zone="info")                                      # only the automation reacts
        with mock.patch("apps.monitoring.services.notify") as n:
            signals.update(t, {"contact": "open"})
        self.assertEqual(n.call_args[0][2], "Front door opened (Main gate) — the box is disarmed")
        arming.set_mode("night")
        signals.update(Thing.objects.get(pk=t.pk), {"contact": "closed"})
        signals.update(Thing.objects.get(pk=t.pk), {"contact": "open"})
        inc = Incident.objects.get()
        self.assertEqual((inc.title, inc.rule, list(inc.cameras.all())), ("Front door opened", r, [self.gate]))
        run = RuleRun.objects.filter(rule=r).first()
        self.assertTrue(run.ok, run.trace)
        self.assertEqual([x["note"].split(" ")[0] for x in run.trace[1:]], ["yes", "incident"])

    def test_for_seconds_and_wait(self):
        t = self.door()
        sw = Thing.objects.create(gateway=self.mqtt_gw, ext_id="z2m:Siren", name="Siren", kind="siren")
        r = self.make({"nodes": [
            {"id": "a", "type": "when.thing", "cfg": {"thing": str(t.pk), "prop": "contact", "op": "is", "value": "open",
                                                      "for_seconds": 120}},
            {"id": "b", "type": "do.wait", "cfg": {"seconds": 300}},
            {"id": "c", "type": "if.state", "cfg": {"prop": "contact", "op": "is", "value": "open"}},
            {"id": "d", "type": "do.thing", "cfg": {"thing": str(sw.pk), "command": "on"}}],
            "edges": [{"from": "a", "to": "b"}, {"from": "b", "to": "c"}, {"from": "c", "port": "yes", "to": "d"}]})
        signals.update(t, {"contact": "open"})
        p = PendingStep.objects.get()
        self.assertTrue(p.confirm)
        self.assertEqual(rules.run_due(timezone.now()), 0)               # not yet
        signals.update(Thing.objects.get(pk=t.pk), {"contact": "closed"})
        rules.run_due(timezone.now() + datetime.timedelta(seconds=130))
        self.assertFalse(PendingStep.objects.exists())
        self.assertFalse(RuleRun.objects.exists())                       # it closed again: nothing
        signals.update(Thing.objects.get(pk=t.pk), {"contact": "open"})
        rules.run_due(timezone.now() + datetime.timedelta(seconds=130))
        self.assertEqual(RuleRun.objects.get().trace[-1]["note"], "waiting 300 s")
        with mock.patch("apps.iot.gateways.mqtt.publish") as pub:
            rules.run_due(timezone.now() + datetime.timedelta(seconds=500))
        pub.assert_called_once()
        self.assertEqual(pub.call_args[0][1:], ("zigbee2mqtt/Siren/set",
                                                {"warning": {"mode": "burglar", "level": "very_high", "strobe": True,
                                                             "duration": 60}}))
        self.assertEqual(Thing.objects.get(pk=sw.pk).state["state"], "on")

    def test_crossing_a_line_not_every_reading(self):
        t = Thing.objects.create(gateway=self.mqtt_gw, ext_id="t", name="Server room", kind="climate")
        r = self.make({"nodes": [{"id": "a", "type": "when.thing", "cfg": {"kind": "climate", "prop": "temperature",
                                                                           "op": "above", "value": "30"}},
                                 {"id": "b", "type": "do.notify", "cfg": {"text": "{thing_name}: {value}"}}],
                       "edges": [{"from": "a", "to": "b"}]})
        with mock.patch("apps.monitoring.services.notify") as n:
            for v in (25, 31, 32, 29, 33):
                signals.update(Thing.objects.get(pk=t.pk), {"temperature": v})
        self.assertEqual([c[0][2] for c in n.call_args_list], ["Server room: 31 °C", "Server room: 33 °C"])
        self.assertEqual(r.history.count(), 2)

    def test_camera_events_box_alerts_buttons_time(self):
        r1 = self.make({"nodes": [{"id": "a", "type": "when.camera", "cfg": {"kinds": ["person"]}},
                                  {"id": "b", "type": "do.camera", "cfg": {"op": "bookmark", "note": "seen {what}"}}],
                        "edges": [{"from": "a", "to": "b"}]}, name="cam")
        e = Event.objects.create(camera=self.gate, kind="person", label="Person in red", storage=self.st)
        from apps.cctv.services import alarms
        alarms.after_event(str(e.pk))
        bm = Event.objects.get(kind="bookmark")
        self.assertEqual((bm.camera, bm.label), (self.gate, "seen Person in red"))
        self.assertEqual(r1.history.count(), 1)                           # the bookmark did not start it again
        r2 = self.make({"nodes": [{"id": "a", "type": "when.box", "cfg": {"contains": "fibre"}},
                                  {"id": "b", "type": "do.arm", "cfg": {"mode": "home"}}],
                        "edges": [{"from": "a", "to": "b"}]}, name="box")
        from apps.monitoring.services import notify
        notify("critical", "network", "WAN fibre is down", dedupe_minutes=0)
        self.assertEqual(arming.mode(), "home")
        self.assertEqual(r2.history.count(), 1)
        r3 = self.make({"nodes": [{"id": "a", "type": "when.button", "cfg": {"label": "Open gate"}},
                                  {"id": "b", "type": "do.show", "cfg": {"title": "Gate opened by {by}", "level": "info",
                                                                        "cameras": [str(self.gate.pk)]}}],
                        "edges": [{"from": "a", "to": "b"}]}, name="btn")
        d = self.j(self.as_().get(API + "desk"))
        self.assertIn({"rule": str(r3.pk), "node": "a", "label": "Open gate", "icon": "bi-hand-index"}, d["buttons"])
        self.post("press", {"rule": str(r3.pk), "node": "a"})
        self.assertEqual(Incident.objects.get().title, "Gate opened by boss")
        r4 = self.make({"nodes": [{"id": "a", "type": "when.time", "cfg": {"at": "07:30"}},
                                  {"id": "b", "type": "do.arm", "cfg": {"mode": "disarmed"}}],
                        "edges": [{"from": "a", "to": "b"}]}, name="time")
        at = timezone.localtime().replace(hour=7, minute=30)
        rules.tick_time(at)
        rules.tick_time(at)                                              # once per minute
        self.assertEqual(r4.history.count(), 1)
        self.assertEqual(arming.mode(), "disarmed")

    def test_editor_api_save_test_validate(self):
        r = self.post("rules", {"recipe": "late"})["rule"]
        self.assertFalse(r["enabled"])
        g = r["graph"]
        out = self.post(f"rules/{r['id']}", {"enabled": True, "graph": {"nodes": g["nodes"][:1], "edges": []}})
        self.assertFalse(out["rule"]["enabled"])                          # incomplete flows stay off
        out = self.post(f"rules/{r['id']}", {"enabled": True, "graph": g})
        self.assertTrue(out["rule"]["enabled"])
        with mock.patch("apps.monitoring.services.notify") as n:
            res = self.post(f"rules/{r['id']}", {"action": "test"})
        self.assertTrue(res["run"]["ok"], res)
        self.assertIn("Test person arrived 12 min late", n.call_args[0][2])
        lst = self.j(self.as_().get(API + "rules"))
        self.assertTrue({"when.thing", "do.show", "if.armed"} <= {p["type"] for p in lst["palette"]})
        self.assertEqual(len(lst["recipes"]), len(recipes.RECIPES))
        for rec in recipes.RECIPES:
            self.assertFalse([p for p in rules.validate(rec["graph"]) if "Unknown" in p or "gone" in p], rec["key"])


# ------------------------------------------------------------------ attendance
class Attendance(Base):
    def setUp(self):
        super().setUp()
        self.shift = Shift.objects.create(name="Day", start=datetime.time(8, 0), end=datetime.time(17, 0),
                                          grace_minutes=10, days=list(range(7)), is_default=True)
        self.awa = Person.objects.create(name="Awa", pin="1", department="IT")
        self.musa = Person.objects.create(name="Musa", pin="2", department="IT", phones="AA:BB:CC:DD:EE:01")
        self.lamin = Person.objects.create(name="Lamin", pin="3")

    def at(self, h, m):
        return timezone.make_aware(datetime.datetime.combine(timezone.localdate(), datetime.time(h, m)))

    def test_day_sheet(self):
        attendance.record_punch(pin="1", at=self.at(7, 55), method="finger")
        attendance.record_punch(pin="1", at=self.at(12, 0))
        attendance.record_punch(pin="1", at=self.at(13, 0))
        attendance.record_punch(pin="2", at=self.at(8, 40), method="face")
        rows = {r["person"].name: r for r in attendance.day_sheet()}
        self.assertEqual((rows["Awa"]["status"], rows["Awa"]["late"]), ("present", 0))
        self.assertEqual([p.direction for p in rows["Awa"]["punches"]], ["in", "out", "in"])
        self.assertEqual((rows["Musa"]["status"], rows["Musa"]["late"]), ("late", 40))
        self.assertIn(rows["Lamin"]["status"], ("absent", "expected"))
        self.assertEqual(attendance.minutes_late(self.awa, self.at(8, 9)), 0)
        csv = attendance.month_csv(timezone.localdate().year, timezone.localdate().month)
        self.assertIn(",Musa,IT,late,08:40,", csv)
        text = attendance.report_text()
        self.assertIn("Musa (40 min)", text)

    def test_late_and_refused_start_automations_with_photo(self):
        term = Thing.objects.create(name="Front terminal", kind="attendance", area="Main gate", ext_id="zk:1")
        Rule.objects.create(name="late", cooldown=0, graph=recipes.BY_KEY["late"]["graph"])
        Rule.objects.create(name="refused", cooldown=0, graph=recipes.BY_KEY["refused"]["graph"])
        rules.bump()
        late = timezone.now() - datetime.timedelta(minutes=1)
        with mock.patch("apps.iot.services.attendance.minutes_late", return_value=25), \
                mock.patch("apps.monitoring.services.notify") as n:
            p = attendance.record_punch(pin="2", at=late, thing=term, method="finger")
        self.assertIn("Musa arrived 25 min late (Front terminal)", n.call_args[0][2])
        p.refresh_from_db()
        self.assertEqual(p.camera, self.gate)                             # the camera that watches the terminal
        self.assertTrue(Event.objects.filter(pk=p.cctv_event, kind="bookmark").exists())
        attendance.record_punch(pin="99", thing=term, method="card", granted=False)
        inc = Incident.objects.get()
        self.assertEqual(inc.title, "Refused at Front terminal: Unknown #99")

    def test_wifi_presence(self):
        Rule.objects.create(name="auto arm", cooldown=0, graph=recipes.BY_KEY["auto_arm"]["graph"])
        rules.bump()
        arming.set_mode("away")
        here = [{"ip": "10.0.0.9", "mac": "aa:bb:cc:dd:ee:01", "state": ["REACHABLE"]}]
        with mock.patch("apps.iot.services.rules.timezone.localtime", return_value=self.at(9, 0)):
            out = attendance.presence_tick(here)
        self.assertEqual(out["events"], [("Musa", "arrived")])
        self.assertEqual(Punch.objects.get().method, "wifi")
        self.assertEqual(arming.mode(), "disarmed")                       # first in, during the day
        attendance.presence_tick([{"mac": "aa:bb:cc:dd:ee:01", "state": ["STALE"]}])
        self.assertTrue(Person.objects.get(pk=self.musa.pk).present)      # not gone yet
        Punch.objects.update(at=timezone.now() - datetime.timedelta(hours=3))
        Person.objects.filter(pk=self.musa.pk).update(last_seen=timezone.now() - datetime.timedelta(hours=1))
        out = attendance.presence_tick([])
        self.assertEqual(out["events"], [("Musa", "left")])
        self.assertEqual(arming.mode(), "away")                           # last out
        self.assertEqual(list(Punch.objects.order_by("at").values_list("direction", flat=True)), ["in", "out"])


# ------------------------------------------------------------------ API, pages, roles, the box's config
class ApiPages(Base):
    def test_pages_and_roles(self):
        for p in ("desk", "incidents", "devices", "automations", "attendance", "people", "gateways", "settings"):
            r = self.as_().get(f"/iot/{p}/")
            self.assertEqual(r.status_code, 200, p)
            self.assertContains(r, "iot/iot.js")
        self.assertContains(self.as_().get("/"), "iot/iot-watch.js")
        rid = self.post("rules", {})["rule"]["id"]
        self.assertContains(self.as_().get(f"/iot/automations/{rid}/"), "iot/iot-flow.js")
        guard = U.objects.create_user("guard", password="pw")
        UserProfile.objects.update_or_create(user=guard, defaults={"role": "cctv"})
        self.assertEqual(self.as_(guard).get("/iot/desk/").status_code, 200)
        self.assertEqual(self.as_(guard).get("/iot/gateways/").status_code, 403)
        self.j(self.as_(guard).get(API + "gateways"), 403)
        self.post("arm", {"mode": "away"}, u=guard)
        Module.objects.filter(key="iot").update(enabled=False)
        invalidate()
        self.assertEqual(self.as_().get("/iot/desk/").status_code, 404)
        self.assertNotContains(self.as_().get("/"), "iot/iot-watch.js")

    def test_things_gateways_watch(self):
        t = self.door()
        out = self.post(f"things/{t.pk}", {"area": "Back yard", "zone": "perimeter", "cameras": [str(self.hall.pk)],
                                           "arm_modes": ["night"]})["thing"]
        self.assertEqual((out["area"], out["modes"], out["watched_by"][0]["name"]), ("Back yard", ["night"], "Hall cam"))
        with mock.patch("apps.iot.gateways.mqtt.publish") as pub:
            Thing.objects.filter(pk=t.pk).update(kind="lock")
            self.post(f"things/{t.pk}/command", {"command": "unlock"})
        self.assertEqual(pub.call_args[0][1:], ("zigbee2mqtt/Front door/set", {"state": "UNLOCK"}))
        g = self.post("gateways", {"kind": "tuya", "name": "Smart Life", "config": {"region": "eu", "access_id": "id",
                                                                                   "access_secret": "s3cret"}})["gateway"]
        gw = Gateway.objects.get(pk=g["id"])
        self.assertEqual((gw.get_password(), "access_secret" in gw.config), ("s3cret", False))
        self.router.handle("x/y", "hello")
        self.router.flush_heard()
        t2 = self.post(f"gateways/{self.mqtt_gw.pk}", {"action": "adopt", "topic": "x/y", "prop": "state",
                                                      "kind": "switch", "map": {"hello": "on"}})["thing"]
        self.assertEqual(mqtt.Router(self.mqtt_gw).handle("x/y", "hello"), "claimed")
        self.assertEqual(Thing.objects.get(pk=t2["id"]).state, {"state": "on"})
        since = timezone.now() - datetime.timedelta(seconds=5)
        inc = incidents.open_incident("Test", cameras=[str(self.gate.pk)], level="warning")
        w = self.j(self.as_().get(API + f"watch?since={since.isoformat()}"))
        self.assertEqual([(i["id"], i["cameras"][0]["name"]) for i in w["new"]], [(str(inc.pk), "Gate cam")])
        self.assertEqual(w["open"], 1)
        d = self.j(self.as_().get(API + "incidents/" + str(inc.pk)))
        self.assertEqual(d["incident"]["pictures"][0]["camera"], "Gate cam")
        self.post(f"incidents/{inc.pk}", {"action": "ack", "note": "cat"})
        self.assertEqual(Incident.objects.get().acknowledged_by, "boss")

    def test_attendance_api_and_settings(self):
        p = self.post("people", {"name": "Isatou", "pin": "44", "phones": "aa:bb:cc:00:11:22"})["person"]
        self.post("people", {"name": "Other", "pin": "44"}, status=400)
        self.post("punches", {"person": p["id"], "at": timezone.now().isoformat(), "direction": "in", "note": "card lost"})
        s = self.j(self.as_().get(API + "attendance"))
        self.assertEqual(s["rows"][0]["punches"][0]["method"], "manual")
        r = self.as_().get(API + "attendance/month.csv")
        self.assertEqual(r["Content-Type"], "text/csv")
        out = self.post("settings", {"broker": True, "takeover": True, "incident_cooldown": 30})["settings"]
        self.assertTrue(out["takeover"])
        self.assertTrue(out["broker_password"])

    def test_box_config_broker_and_firewall(self):
        from apps.core.services import config_builder as cb
        from apps.network.models import Network
        Network.objects.create(name="Office", iface="br-lan", cidr="192.168.10.1/24", zone="lan", dhcp_enabled=False)
        cfg = cb.build_cfg()
        self.assertTrue(cfg["iot"]["enabled"])
        self.assertNotIn(IotSettings.get().broker_password(), json.dumps(cfg, default=str))   # only the hash
        b = cb.build_bundle(cfg)
        self.assertIn("listener 1883", b["files"]["/etc/easyhotspot/mosquitto.conf"])
        line = b["files"]["/etc/easyhotspot/mosquitto-secret-passwd"]
        import base64
        import hashlib
        user, rest = line.strip().split(":", 1)
        _, seven, it, salt, dk = rest.split("$")
        self.assertEqual((user, seven), ("ehs", "7"))
        self.assertEqual(base64.b64decode(dk), hashlib.pbkdf2_hmac("sha512", IotSettings.get().broker_password().encode(),
                                                                   base64.b64decode(salt), int(it), 64))
        self.assertEqual(cb.build_bundle(cb.build_cfg())["files"]["/etc/easyhotspot/mosquitto-secret-passwd"], line)
        self.assertTrue(any("ehs-iot" in c for c in b["cmds"]))
        self.assertIn('tcp dport 1883 counter accept comment "Sense MQTT broker"', b["nft"])
        self.assertIn("tcp dport 8081", b["nft"])
        Module.objects.filter(key="iot").update(enabled=False)
        invalidate()
        b = cb.build_bundle(cb.build_cfg())
        self.assertNotIn("dport 1883", b["nft"])
        self.assertIsNone(b["files"]["/etc/easyhotspot/mosquitto.conf"])
        self.assertTrue(any("disable --now ehs-iot" in c for c in b["cmds"]))

    def test_catalog_words(self):
        self.assertEqual(catalog.say("temperature", 24.56), "24.6 °C")
        self.assertEqual(catalog.say("contact", "open"), "open")
        self.assertEqual(catalog.guess_kind({"water_leak": 1, "battery": 3}), "water")
        self.assertEqual(signals.normalize({"contact": "OPEN", "smoke": "alarm", "state": "ON", "temperature": "21.5",
                                            "linkquality": 9}),
                         {"contact": "open", "smoke": True, "state": "on", "temperature": 21.5})
