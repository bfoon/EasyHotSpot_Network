"""TapTap's changes to a MikroTik the box is the brain of go through the box: applied with a version before and after,
held for the owner, or refused — and the answer goes back to TapTap. Changes made outside the box can be undone."""
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.core.models import Module
from apps.core.modules import invalidate
from apps.mikrotik.models import ConfigJob, MikroTik
from apps.mikrotik.services import routeros, versions
from apps.taptap import handoff as H
from apps.taptap.models import TapTapHandoff

from .test_mikrotik import _ctx
from .test_mikrotik_shield import Conn


class HandoffTests(TestCase):
    def setUp(self):
        Module.objects.update_or_create(key="mikrotik", defaults={"enabled": True})
        invalidate()
        self.mt = MikroTik.objects.create(name="TapTap K", host="10.10.10.1", password="pw", username="easyhotspot")
        self.db = {"/system/script": []}
        p = mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(Conn(self.db)))
        p.start()
        self.addCleanup(p.stop)
        self.cap = mock.patch.object(versions, "capture", side_effect=[{"sha": "a" * 40}, {"sha": "b" * 40}] * 10)
        self.capture = self.cap.start()
        self.addCleanup(self.cap.stop)

    def give(self, ref=7, body='/ip hotspot user profile set [find name="Gold"] rate-limit=3M/6M', **kw):
        return H.take([{"id": ref, "brain": self.mt.pk.hex, "kind": "hotspot_profile_set", "label": "Gold: 6M",
                        "body": body, "by": "Awa", **kw}])

    def test_applied_with_a_version_before_and_after_and_answered(self):
        self.assertEqual(self.give(), 1)
        self.assertEqual(self.give(), 0)                                    # each once
        self.assertEqual(H.process(), {7: "done"})
        h = TapTapHandoff.objects.get(ref=7)
        self.assertEqual((h.version_before, h.version_after), ("a" * 40, "b" * 40))
        run = [c for c in self.db["calls"] if c[1] == "run"]
        self.assertEqual(run[0][2], {"number": "ehs-taptap-7"})
        self.assertEqual(self.db["/system/script"], [])                     # the script is gone again
        self.assertIn("TapTap: Gold: 6M (through the box, asked by Awa)", self.capture.call_args_list[1].kwargs["reason"])
        sent = H.report()
        self.assertEqual(sent, [{"id": 7, "status": "done", "result": h.result}])
        H.acknowledged([7], sent)
        self.assertEqual(H.report(), [])

    def test_ask_me_first_and_dangerous_ones_wait(self):
        self.mt.setup = {"taptap_gate": "ask"}
        self.mt.save()
        self.give()
        H.process()
        h = TapTapHandoff.objects.get(ref=7)
        self.assertEqual(h.status, "held")
        self.assertEqual(H.report()[0]["status"], "held")
        u = get_user_model().objects.create_superuser("boss", "b@x.gm", "pw")
        self.client.force_login(u)
        page = self.client.get(f"/mikrotik/{self.mt.pk}/taptap/")
        self.assertContains(page, "Gold: 6M")
        self.assertContains(page, "waiting for you")
        self.client.post(f"/mikrotik/{self.mt.pk}/taptap/", {"action": "approve", "handoff": h.pk})
        h.refresh_from_db()
        self.assertEqual((h.status, h.decided_by), ("done", "boss"))
        self.mt.setup = {"taptap_gate": "apply"}                          # apply… but never this
        self.mt.save()
        self.give(8, body="/user remove [find name=easyhotspot]")
        self.give(9, body="/system reset-configuration no-defaults=yes")
        H.process()
        self.assertEqual(TapTapHandoff.objects.get(ref=8).status, "held")
        self.assertIn("the box's own login", TapTapHandoff.objects.get(ref=8).why)
        self.assertEqual(TapTapHandoff.objects.get(ref=9).status, "held")
        self.client.post(f"/mikrotik/{self.mt.pk}/taptap/", {"action": "refuse", "handoff": TapTapHandoff.objects.get(ref=9).pk})
        self.assertEqual(TapTapHandoff.objects.get(ref=9).status, "refused")

    def test_refused_watch_only_and_unknown_routers(self):
        self.mt.setup = {"taptap_gate": "refuse"}
        self.mt.save()
        self.give()
        H.take([{"id": 11, "brain": "f" * 32, "kind": "reboot", "label": "Restart", "body": "/system reboot"}])
        H.process()
        self.assertEqual(TapTapHandoff.objects.get(ref=7).status, "refused")
        self.assertEqual(TapTapHandoff.objects.get(ref=11).status, "refused")
        self.mt.setup, self.mt.mode = {}, "monitor"
        self.mt.save()
        self.give(12)
        H.process()
        self.assertIn("Watch only", TapTapHandoff.objects.get(ref=12).result)
        self.assertEqual(self.db.get("calls", []), [])                      # nothing ran on the router

    def test_a_router_error_is_the_answer(self):
        class Fails(Conn):
            def get_resource(self, path):
                r = super().get_resource(path)
                if path == "/system/script":
                    orig = r.call

                    def call(cmd, args=None):
                        if cmd == "run":
                            raise Exception('Error "no such item" executing command')
                        return orig(cmd, args)
                    r.call = call
                return r
        with mock.patch.object(routeros, "api", lambda mt, timeout=8: _ctx(Fails(self.db))):
            self.give()
            H.process()
        h = TapTapHandoff.objects.get(ref=7)
        self.assertEqual(h.status, "failed")
        self.assertIn("no such item", h.result)
        self.assertEqual(self.db["/system/script"], [])

    def test_the_checkin_carries_the_answers_and_takes_new_ones(self):
        from apps.taptap import fleet
        self.give()
        H.process()

        class R:
            status_code, content = 200, b"{}"

            def json(self):
                return {"ok": True, "next": 60, "acked": {"handoff": [7]},
                        "handoffs": [{"id": 8, "brain": HandoffTests.brain, "kind": "port_restart", "label": "ether2",
                                      "body": "/interface ethernet disable ether2; /interface ethernet enable ether2"}]}
        HandoffTests.brain = self.mt.pk.hex
        seen = {}

        def post(url, data=None, **kw):
            import json
            seen["body"] = json.loads(data)
            return R()
        with mock.patch.object(fleet.requests, "post", side_effect=post), \
                mock.patch.object(fleet, "sign", return_value="x" * 128), mock.patch.object(fleet, "_take_hotfixes"):
            fleet.checkin(force=True)
        self.assertEqual(seen["body"]["handoffs"][0]["id"], 7)
        self.assertEqual(TapTapHandoff.objects.get(ref=7).reported, "done")
        self.assertEqual(TapTapHandoff.objects.get(ref=8).status, "done")   # run at once (eager tasks in tests)


class OutsideChangeTests(TestCase):
    def test_noted_and_undone(self):
        mt = MikroTik.objects.create(name="K", host="10.10.10.1", password="pw")
        res = {"sha": "c" * 40, "changed": True,
               "summary": [{"path": "/ip hotspot user", "label": "vouchers", "added": 3, "removed": 0},
                           {"path": "/ip firewall mangle", "label": "mangle", "added": 2, "removed": 0}]}
        rec = versions.note_outside(mt, "d" * 40, res, "taptap")
        self.assertEqual(rec["paths"], ["/ip firewall mangle"])
        self.assertIsNone(versions.note_outside(mt, "d" * 40, {"sha": "e" * 40, "summary": res["summary"][:1]}, "x"))
        with mock.patch.object(versions, "repo_for", return_value=type("R", (), {"name": "mikrotik-k"})()), \
                mock.patch.object(versions, "start") as started:
            job = versions.undo_outside(mt, "c" * 40, "boss")
        self.assertEqual((job.sha, job.mode, job.sections), ("d" * 40, "apply", ["/ip firewall mangle"]))
        started.assert_called_once()
        mt.refresh_from_db()
        self.assertTrue(mt.setup["outside"][0]["undone"])
        with self.assertRaises(versions.VersionError):
            versions.undo_outside(mt, "c" * 40, "boss")
        self.assertEqual(ConfigJob.objects.count(), 1)
