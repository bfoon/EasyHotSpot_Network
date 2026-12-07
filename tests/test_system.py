import io
import re

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, TransactionTestCase

from apps.backup.services import create_backup, restore_backup, backup_dir
from apps.core.models import ApplianceSettings, ApplyRecord
from apps.core.services.apply import apply_config
from apps.hotspot.models import Plan, Voucher
from apps.hotspot.services.vouchers import create_batch
from apps.network.models import Network, WanLink
from apps.network.services import quick_setup


class SystemTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("admin", "", "pass12345")

    def setup_box(self):
        quick_setup(business="Flash Fast", wan_ifaces=["eth0", "eth1"], hotspot_ifaces=["eth2", "eth3"],
                    lan_ifaces=["eth4"], hotspot_cidr="10.20.0.1/22", lan_cidr="10.10.0.1/24")

    def test_wizard_then_apply(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.setup_box()
        self.assertEqual(WanLink.objects.count(), 2)
        self.assertEqual(sorted(WanLink.objects.values_list("mark", flat=True)), [1, 2])
        self.assertTrue(Plan.objects.exists())
        self.assertTrue(ApplianceSettings.get().config_dirty)
        rec = apply_config(user=self.admin, safe=True)
        self.assertEqual(rec.status, "applied", rec.error)
        self.assertIn("table inet ehs", rec.ruleset)
        from apps.core.services.config_builder import build_bundle
        b = build_bundle()
        self.assertIsNone(b["files"]["/etc/systemd/network/10-ehs-bootstrap.network"])   # boot-time DHCP file retired
        self.assertIn("eth2", b["networkd_ifaces"])                                         # hotspot port reconfigured
        self.assertIn("DNS=", b["files"]["/etc/systemd/resolved.conf.d/easyhotspot.conf"])
        self.assertFalse(ApplianceSettings.get().config_dirty)

    def test_apply_refuses_without_wan(self):
        Network.objects.create(name="lan", iface="br-lan", cidr="10.10.0.1/24")
        rec = apply_config(safe=False)
        self.assertEqual(rec.status, "failed")
        self.assertIn("No WAN", rec.error)

    def test_overlapping_networks_rejected(self):
        from django.core.exceptions import ValidationError
        Network.objects.create(name="a", iface="br-a", cidr="10.0.0.1/16")
        n = Network(name="b", iface="br-b", cidr="10.0.5.1/24")
        with self.assertRaises(ValidationError):
            n.full_clean()

    def test_backup_roundtrip_keeps_vouchers_time(self):
        self.setup_box()
        plan = Plan.objects.first()
        v = create_batch(plan=plan, quantity=3).vouchers.first()
        Voucher.objects.filter(pk=v.pk).update(used_seconds=1234, status="active")
        from apps.backup.models import BackupSettings
        bs = BackupSettings.get()
        bs.passphrase = "correct horse"
        bs.save()
        bf = create_backup(note="test")
        self.assertTrue((backup_dir() / bf.filename).read_bytes().startswith(b"EHSB1"))
        Voucher.objects.all().delete()
        restore_backup(backup_dir() / bf.filename, "correct horse", apply=False)
        self.assertEqual(Voucher.objects.get(code=v.code).used_seconds, 1234)
        with self.assertRaises(ValueError):
            restore_backup(backup_dir() / bf.filename, "wrong", apply=False)

    def test_every_admin_page_renders(self):
        self.setup_box()
        create_batch(plan=Plan.objects.first(), quantity=4)
        self.client.force_login(self.admin)
        pages = ["/", "/setup/", "/account/", "/system/applies/", "/system/modules/", "/system/audit/", "/system/users/",
                 "/system/settings/", "/network/interfaces/", "/network/wans/", "/network/wans/add/", "/network/networks/",
                 "/network/bridges/", "/network/leases/", "/network/routes/", "/network/dns/", "/network/diag/",
                 "/network/blocklists/", "/network/dns-hosts/", "/network/static-leases/",
                 "/firewall/rules/", "/firewall/rules/add/", "/firewall/forwards/", "/firewall/lists/", "/firewall/settings/",
                 "/firewall/ruleset/", "/hotspot/sessions/", "/hotspot/sessions/?format=json", "/hotspot/vouchers/",
                 "/hotspot/plans/", "/hotspot/plans/add/", "/hotspot/members/", "/hotspot/members/add/", "/hotspot/themes/",
                 "/hotspot/themes/add/", "/hotspot/walled/", "/hotspot/macs/", "/hotspot/settings/",
                 "/billing/sales/", "/billing/sales/?format=csv", "/billing/resellers/", "/billing/payments/", "/billing/gateways/",
                 "/devices/", "/devices/add/", "/devices/topology/", "/devices/topology/?format=json", "/devices/topology/?suggest=1",
                 "/devices/map/", "/devices/discover/", "/devices/backups/", "/devices/sites/",
                 "/monitoring/", "/monitoring/live/", "/monitoring/live/?format=json", "/monitoring/channels/",
                 "/monitoring/series/?key=cpu", "/backup/", "/backup/settings/", "/api/v1/stats/", "/api/v1/vouchers/",
                 "/portal/terms/"]
        for p in pages:
            r = self.client.get(p)
            self.assertEqual(r.status_code, 200, f"{p} -> {r.status_code}")
        b = Plan.objects.first().vouchers.first().batch
        for p in [f"/hotspot/batches/{b.pk}/", f"/hotspot/batches/{b.pk}/?format=pdf", f"/hotspot/vouchers/{b.vouchers.first().pk}/",
                  f"/hotspot/plans/{b.plan.pk}/", f"/network/wans/{WanLink.objects.first().pk}/"]:
            self.assertEqual(self.client.get(p).status_code, 200, p)

    def test_crud_create_validates_without_django_forms(self):
        self.client.force_login(self.admin)
        r = self.client.post("/hotspot/plans/add/", {"name": "", "price": "abc", "plan_type": "uptime"})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/hotspot/plans/add/", {"name": "Weekend", "price": "50", "plan_type": "validity", "minutes": "2880",
                                                     "validity_days": "2", "data_mb": "0", "down_kbps": "4096", "up_kbps": "1024",
                                                     "burst_down_kbps": "0", "burst_up_kbps": "0", "fup_mb": "0", "fup_down_kbps": "512",
                                                     "fup_up_kbps": "256", "max_devices": "2", "color": "#123456", "position": "5",
                                                     "active": "on", "sell_online": "on"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(Plan.objects.filter(name="Weekend", max_devices=2).exists())
        r = self.client.post("/firewall/rules/add/", {"position": "10", "chain": "forward", "action": "drop", "proto": "icmp", "dport": "80"})
        self.assertEqual(r.status_code, 400, "ports without tcp/udp must be rejected")

    def test_roles(self):
        from apps.core.models import UserProfile
        op = get_user_model().objects.create_user("shop", password="pass12345")
        UserProfile.objects.filter(user=op).update(role="operator")
        self.client.force_login(op)
        self.assertEqual(self.client.get("/hotspot/vouchers/").status_code, 200)
        self.assertEqual(self.client.get("/firewall/rules/").status_code, 403)
        self.assertEqual(self.client.get("/system/users/").status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get("/").status_code, 302)

    def test_cli(self):
        self.setup_box()
        out = io.StringIO()
        call_command("ehs", "status", stdout=out)
        buf = io.StringIO()
        import contextlib
        with contextlib.redirect_stdout(buf):
            call_command("ehs", "voucher", "gen", "Day Pass", "12")
            call_command("ehs", "wan", "list")
            call_command("ehs", "topology")
            call_command("ehs", "fw", "block", "1.2.3.4")
            call_command("ehs", "apply", "--no-safe")
        text = buf.getvalue()
        self.assertIn("12 × Day Pass", text)
        self.assertIn("Applied", text)
        self.assertEqual(len(re.findall(r"\b\d{8}\b", text)), 12)


class UnappliedBannerTests(TransactionTestCase):
    """The banner means "Apply would change something", not "something was saved"."""

    def setUp(self):
        quick_setup(business="Flash Fast", wan_ifaces=["eth0"], hotspot_ifaces=["eth2"], lan_ifaces=["eth4"],
                    hotspot_cidr="10.20.0.1/22", lan_cidr="10.10.0.1/24")
        rec = apply_config(safe=False)
        self.assertEqual(rec.status, "confirmed", rec.error)
        self.assertFalse(ApplianceSettings.get().config_dirty)

    def dirty(self):
        return ApplianceSettings.get().config_dirty

    def test_background_status_and_no_op_saves_stay_clean(self):
        from apps.core.services.apply import recheck_dirty
        from apps.hotspot.models import HotspotSettings
        from apps.network.models import NetworkSettings
        from apps.taptap.models import TapTapLink
        if True:   # autocommit: each save re-checks on commit
            w = WanLink.objects.first()
            w.is_up = not w.is_up
            w.last_rtt = 42
            w.save(update_fields=["is_up", "last_rtt", "last_loss", "updated"])     # WAN monitor
            w.save()                                                                # full save, nothing changed
            NetworkSettings.get().save()                                            # a form saved unchanged
            HotspotSettings.get().save()
            lk = TapTapLink.get(); lk.polls += 1; lk.save()                         # TapTap heartbeat
        self.assertFalse(self.dirty())
        self.assertFalse(recheck_dirty())

    def test_real_change_lights_it_and_undo_clears_it(self):
        from apps.network.models import NetworkSettings
        ns = NetworkSettings.get()
        old = ns.block_doh
        if True:   # autocommit: each save re-checks on commit
            ns.block_doh = not old
            ns.save()
        self.assertTrue(self.dirty())
        if True:   # autocommit: each save re-checks on commit
            ns.block_doh = old                 # changed back: nothing to apply any more
            ns.save()
        self.assertFalse(self.dirty())

    def test_upgraded_box_adopts_last_apply(self):
        from apps.core.services.apply import recheck_dirty
        ApplianceSettings.objects.update(applied_fingerprint="", config_dirty=True)
        self.assertFalse(recheck_dirty())      # last apply's ruleset matches the config: banner goes away
        self.assertTrue(ApplianceSettings.get().applied_fingerprint)
