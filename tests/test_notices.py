"""Notifications: an alert → who, how; the WhatsApp and SMS accounts; trying again when the line is down."""
import datetime
import json
from unittest import mock

import requests
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from apps.core.services import mail
from apps.monitoring.models import Alert
from apps.monitoring.services import notify
from apps.notices.models import Delivery, Person, ServiceRule, SmsSettings, WhatsAppSettings
from apps.notices.services import phones, rules, sms, whatsapp
from apps.notices.services.net import SendError


def answer(status=200, body=None, text=None):
    r = requests.Response()
    r.status_code = status
    r._content = (text if text is not None else json.dumps(body or {})).encode()
    return r


class Net:
    """Stands in for the internet: keeps what was asked."""
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def __call__(self, method, url, **kw):
        self.asked.append((method, url, kw))
        a = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(a, Exception):
            raise a
        return a


def net(*answers):
    n = Net(*answers)
    return mock.patch("apps.notices.services.net.requests.request", n), n


def sms_phone(**kw):
    s = SmsSettings.get()
    s.provider, s.url, s.account, s.enabled = "phone", "192.168.88.50", "sms", True
    s.secret = "made-up-pw"
    for k, v in kw.items():
        setattr(s, k, v)
    s.save()
    return s


class Numbers(TestCase):
    def test_numbers(self):
        for raw, want in (("300 12 34", "+2203001234"), ("+220 300-1234", "+2203001234"), ("00220 3001234", "+2203001234"), ("2203001234", "+2203001234"),
                          ("0300 1234", "+2203001234"), ("+44 7700 900123", "+447700900123"), ("hello", ""), ("12", ""), ("", "")):
            self.assertEqual(phones.number(raw, "220"), want, raw)

    def test_text_fits_a_text_message(self):
        t = sms.fit("🚨 Shop: The line “fibre” is down — since 5…\nx" + "y" * 400)
        self.assertTrue(t.startswith('Shop: The line "fibre" is down - since 5...'), t)
        self.assertEqual(len(t), 300)


class Rules(TestCase):
    def setUp(self):
        self.boss = Person.objects.create(name="Awa", email="awa@example.com", phone="+2203001234")
        self.tech = Person.objects.create(name="Lamin", phone="+2207001234")
        self.default = ServiceRule.objects.create(source="*", level="warning", channels=["sms"])
        sms_phone()

    def go(self, level="warning", source="wan", title="Line down", message="", ans=None):
        p, n = net(answer(202, {"id": "x"}) if ans is None else ans)
        with p, self.captureOnCommitCallbacks(execute=True):
            notify(level, source, title, message, dedupe_minutes=0)
        return n

    def test_everybody_by_default(self):
        n = self.go()
        self.assertEqual([k["json"]["phoneNumbers"][0] for _m, _u, k in n.asked], ["+2203001234", "+2207001234"])
        self.assertEqual(n.asked[0][1], "http://192.168.88.50:8080/messages")
        self.assertEqual(Delivery.objects.filter(status="sent").count(), 2)
        self.assertEqual(SmsSettings.get().sent, 2)

    def test_level_and_own_choice(self):
        self.assertEqual(self.go("info").asked, [])
        r = ServiceRule.objects.create(source="wan", level="info", channels=["sms"])
        r.people.add(self.tech)
        self.assertEqual(len(self.go("info", title="a").asked), 1)
        # "network" and "wan" are one line of the table
        self.assertEqual(len(self.go("info", "network", title="b").asked), 1)
        r.level = "off"
        r.save()
        self.assertEqual(self.go("critical", title="c").asked, [])

    def test_a_chosen_person_switched_off_is_not_everybody(self):
        r = ServiceRule.objects.create(source="wan", level="info", channels=["sms"])
        r.people.add(self.tech)
        Person.objects.filter(pk=self.tech.pk).update(enabled=False)
        self.assertEqual(self.go().asked, [])

    def test_words(self):
        ServiceRule.objects.create(source="docker", level="info", channels=["sms"], words="easyguard, shop")
        self.assertEqual(self.go(source="docker", title="em stopped").asked, [])
        self.assertEqual(len(self.go(source="docker", title="EasyGuard stopped").asked), 2)

    def test_quiet_hours(self):
        now = timezone.localtime()
        Person.objects.update(quiet_from=(now - datetime.timedelta(hours=1)).time(), quiet_to=(now + datetime.timedelta(hours=1)).time())
        self.assertEqual(self.go().asked, [])
        self.assertEqual(Delivery.objects.filter(status="waiting").count(), 2)
        self.assertEqual(len(self.go("critical", title="Fire").asked), 2)

    def test_quiet_over_midnight(self):
        p = Person(name="x", quiet_from=datetime.time(22), quiet_to=datetime.time(6, 30))
        tz = timezone.get_current_timezone()
        at = lambda *a: datetime.datetime(*a, tzinfo=tz)                       # noqa: E731
        self.assertEqual(rules.quiet_until(p, at(2026, 5, 1, 23)), at(2026, 5, 2, 6, 30))
        self.assertEqual(rules.quiet_until(p, at(2026, 5, 2, 3)), at(2026, 5, 2, 6, 30))
        self.assertIsNone(rules.quiet_until(p, at(2026, 5, 2, 12)))

    def test_no_internet_tries_again(self):
        self.go(ans=requests.ConnectionError("Name or service not known"))
        d = Delivery.objects.first()
        self.assertEqual((d.status, d.tries), ("waiting", 1))
        self.assertGreater(d.next_try, timezone.now())
        Delivery.objects.update(next_try=timezone.now())
        p, n = net(answer(202))
        with p:
            self.assertEqual(rules.send_due(), 2)
            self.assertEqual(rules.send_due(), 0)
        self.assertEqual(Delivery.objects.filter(status="sent").count(), 2)

    def test_gives_up_in_the_end(self):
        self.go(ans=requests.Timeout())
        p, _n = net(requests.Timeout())
        with p:
            for _ in range(8):
                Delivery.objects.filter(status="waiting").update(next_try=timezone.now())
                rules.send_due()
        self.assertEqual(Delivery.objects.filter(status="failed").count(), 2)

    def test_wrong_password_is_no_reason_to_try_again(self):
        self.go(ans=answer(401))
        self.assertEqual(set(Delivery.objects.values_list("status", flat=True)), {"failed"})

    def test_texts_an_hour(self):
        sms_phone(per_hour=1)
        self.assertEqual(len(self.go(title="1").asked), 2)
        self.assertEqual(self.go(title="2").asked, [])
        self.assertEqual(Delivery.objects.filter(status="skipped").count(), 2)
        self.assertEqual(len(self.go("critical", title="3").asked), 2)

    def test_alerts_made_without_notify_count_too(self):
        p, n = net(answer(202))
        with p, self.captureOnCommitCallbacks(execute=True):
            Alert.objects.create(level="critical", source="cctv", title="Motion")
        self.assertEqual(len(n.asked), 2)

    def test_a_broken_rule_never_stops_the_alert(self):
        with mock.patch.object(rules, "plan", side_effect=RuntimeError("x")), self.assertLogs("ehs.notices", "ERROR"):
            self.go()
        self.assertTrue(Alert.objects.filter(title="Line down").exists())

    def test_email_goes_with_the_boxes_account(self):
        self.default.channels = ["email"]
        self.default.save()
        with mock.patch("apps.core.services.mail.send", return_value=(True, "")) as m:
            self.go()
        self.assertEqual(m.call_count, 1)
        self.assertEqual(m.call_args[0][0], "awa@example.com")


class WhatsApp(TestCase):
    def make(self, **kw):
        s = WhatsAppSettings.get()
        s.enabled = True
        s.secret = "made-up-token"
        for k, v in kw.items():
            setattr(s, k, v)
        s.save()
        return s

    def test_meta_template_and_text(self):
        s = self.make(provider="meta", account="12345")
        p, n = net(answer(200, {"messages": [{"id": "wamid"}]}))
        with p:
            whatsapp.send("3001234", "Line down\nsince noon")
            s.template = "ehs_box_alert"
            whatsapp.send("3001234", "Line down\nsince noon", s=s)
        self.assertEqual(n.asked[0][1], "https://graph.facebook.com/12345/messages")
        self.assertEqual(n.asked[0][2]["json"]["text"]["body"], "Line down\nsince noon")
        par = n.asked[1][2]["json"]["template"]["components"][0]["parameters"][0]["text"]
        self.assertEqual(par, "Line down · since noon")           # Meta refuses new lines in a variable

    def test_meta_errors_in_plain_words(self):
        self.make(provider="meta", account="12345")
        for code, word, again in ((190, "token", False), (131047, "template", False), (130429, "refused", True)):
            p, _ = net(answer(400, {"error": {"code": code, "message": "x"}}))
            with p, self.assertRaises(SendError) as e:
                whatsapp.send("3001234", "x")
            self.assertIn(word, str(e.exception))
            self.assertEqual(e.exception.again, again)

    def test_template_is_asked_for_once_then_used(self):
        s = self.make(provider="meta", account="1", business="99")
        p, n = net(answer(200, {"data": []}), answer(200, {"id": "1", "status": "PENDING"}))
        with p:
            self.assertFalse(whatsapp.make_template(s)[0])
        self.assertEqual([a[0] for a in n.asked], ["GET", "POST"])
        p, n = net(answer(200, {"data": [{"name": "ehs_box_alert", "status": "APPROVED", "language": "en"}]}))
        with p:
            self.assertTrue(whatsapp.make_template(s)[0])
        self.assertEqual(WhatsAppSettings.get().template, "ehs_box_alert")

    def test_callmebot_uses_the_persons_key(self):
        self.make(provider="callmebot", secret_enc="")
        p, n = net(answer(200, text="<b>Message queued.</b>"))
        with p:
            whatsapp.send("+2203001234", "hi & bye", key="1111")
            with self.assertRaises(SendError):
                whatsapp.send("+2203001234", "hi")
        self.assertEqual(n.asked[0][2]["params"]["apikey"], "1111")
        p, _ = net(answer(203, text="APIKey is invalid."))
        with p, self.assertRaises(SendError):
            whatsapp.send("+2203001234", "hi", key="1")

    def test_twilio(self):
        sid = "AC" + "0" * 32
        self.make(provider="twilio", account=sid, sender="+14155238886")
        p, n = net(answer(201, {"sid": "SM"}))
        with p:
            whatsapp.send("3001234", "x")
        self.assertEqual(n.asked[0][2]["data"], {"From": "whatsapp:+14155238886", "To": "whatsapp:+2203001234", "Body": "x"})


class Sms(TestCase):
    def test_another_service(self):
        sms_phone(provider="http", url="https://sms.example.com/s?to={number}&t={text}&k={key}")
        p, n = net(answer(200))
        with p:
            sms.send("3001234", "a & b")
        self.assertEqual(n.asked[0][:2], ("GET", "https://sms.example.com/s?to=2203001234&t=a%20%26%20b&k=made-up-pw"))
        sms_phone(provider="http", url="https://sms.example.com/s", body='{"to":"{to}","m":"{text}"}')
        p, n = net(answer(200))
        with p:
            sms.send("3001234", 'say "hi" {to}')
        self.assertEqual(json.loads(n.asked[0][2]["data"]), {"to": "+2203001234", "m": 'say "hi" {to}'})

    def test_the_key_is_not_in_an_error(self):
        sms_phone(provider="http", url="https://sms.example.com/s?k={key}")
        p, _ = net(answer(400, text="bad key made-up-pw"))
        with p, self.assertRaises(SendError) as e:
            sms.send("3001234", "x")
        self.assertNotIn("made-up-pw", str(e.exception))

    def test_africas_talking(self):
        sms_phone(provider="africastalking", account="shop")
        ok = {"SMSMessageData": {"Recipients": [{"statusCode": 101, "status": "Success"}]}}
        p, n = net(answer(200, ok))
        with p:
            sms.send("3001234", "x")
        self.assertEqual(len(n.asked), 1)
        p, n = net(answer(404), answer(201, ok))                  # their newer address
        with p:
            sms.send("3001234", "x")
        self.assertEqual(n.asked[1][2]["json"]["phoneNumbers"], ["+2203001234"])
        p, _ = net(answer(201, {"SMSMessageData": {"Recipients": [{"statusCode": 405, "status": "InsufficientBalance"}]}}))
        with p, self.assertRaisesMessage(SendError, "no credit"):
            sms.send("3001234", "x")

    def test_old_phone_app(self):
        sms_phone()
        p, n = net(answer(404), answer(202))
        with p:
            sms.send("3001234", "x")
        self.assertEqual(n.asked[1][1], "http://192.168.88.50:8080/message")


class Pages(TestCase):
    def setUp(self):
        U = get_user_model()
        self.client.force_login(U.objects.create_superuser("boss", "awa@example.com", "made-up-pw-1"))

    def test_person_rules_and_test(self):
        self.assertContains(self.client.get("/notifications/"), "Start with a person")
        self.client.post("/notifications/", {"a": "person", "name": "Awa", "phone": "300 1234", "email": "awa@example.com", "whatsapp_key": "4711", "enabled": "1", "quiet_from": "22:00", "quiet_to": "06:00"})
        p = Person.objects.get()
        self.assertEqual((p.phone, p.quiet_from, mail.unlock(p.whatsapp_key)), ("+2203001234", datetime.time(22), "4711"))
        self.assertNotIn("4711", p.whatsapp_key)
        self.client.post("/notifications/", {"a": "rules", "source": ["*", "wan", "vm"], "level:*": "critical", "ch:*": ["email", "nonsense"], "own:wan": "1", "level:wan": "info",
                                             "ch:wan": ["sms", "whatsapp"], "who:wan": [str(p.pk)], "level:vm": "off"})
        self.assertEqual({r.source: (r.level, r.channels) for r in ServiceRule.objects.all()}, {"*": ("critical", ["email"]), "wan": ("info", ["sms", "whatsapp"])})
        self.assertEqual(list(ServiceRule.objects.get(source="wan").people.all()), [p])
        self.assertContains(self.client.get("/notifications/"), "Internet lines")
        self.client.post("/notifications/", {"a": "rules", "source": ["wan"]})
        self.assertFalse(ServiceRule.objects.filter(source="wan").exists())
        sms_phone()
        n, net_ = net(answer(202))
        with n:
            self.client.post("/notifications/", {"a": "test", "id": p.pk})
        self.assertEqual(len(net_.asked), 1)
        self.client.post("/notifications/", {"a": "person", "name": "Bad", "phone": "abc"})
        self.assertEqual(Person.objects.count(), 1)

    def test_account_pages(self):
        for kind, model in (("whatsapp", WhatsAppSettings), ("sms", SmsSettings)):
            self.assertContains(self.client.get(f"/system/{kind}/"), "Save and test")
        self.client.post("/system/sms/", {"a": "save", "provider": "phone", "url": "192.168.88.50", "account": "sms", "secret": "made-up-pw", "country": "+220"})
        s = SmsSettings.get()
        self.assertEqual((s.enabled, s.secret, s.country), (False, "made-up-pw", "220"))
        p, _ = net(answer(202))
        with p:                                                       # a test that arrives switches it on
            self.client.post("/system/sms/", {"a": "test", "provider": "phone", "url": "192.168.88.50", "account": "sms", "test_to": "3001234"})
        s = SmsSettings.get()
        self.assertTrue(s.enabled and s.last_test_ok and sms.ready())
        self.assertNotContains(self.client.get("/system/sms/"), "made-up-pw")
        self.client.post("/system/sms/", {"a": "save", "provider": "twilio", "account": "x"})
        self.assertEqual(SmsSettings.get().secret, "")                # another service never gets this one's password

    def test_failed_test_says_why(self):
        p, _ = net(answer(401))
        with p:
            r = self.client.post("/system/sms/", {"a": "test", "provider": "phone", "url": "192.168.88.50", "account": "sms", "test_to": "3001234"}, follow=True)
        self.assertContains(r, "does not accept the user name")
        self.assertFalse(SmsSettings.get().enabled)

    def test_only_admins(self):
        U = get_user_model()
        self.client.force_login(U.objects.create_user("devi", password="made-up-pw-1"))
        for u in ("/notifications/", "/system/whatsapp/", "/system/sms/"):
            self.assertIn(self.client.get(u).status_code, (302, 403), u)
