"""Load realistic demo data (for trying the UI or training staff):  ehs_demo  — never run on a production box."""
import datetime
import random

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone


class Command(BaseCommand):
    help = "Populate a demo hotspot business (devices, sessions, sales, metrics)."

    def handle(self, *args, **o):
        from apps.billing.models import PaymentGateway, Reseller, Sale
        from apps.devices.models import Device, DeviceEvent, DevicePing, Site
        from apps.devices.services.discovery import gateway_device
        from apps.hotspot.models import Plan, Session, Voucher
        from apps.hotspot.services.vouchers import create_batch
        from apps.monitoring.models import Alert, MetricSample, WanEvent
        from apps.network.models import Network, WanLink
        from apps.network.services import quick_setup
        from apps.core.models import ApplianceSettings
        random.seed(7)
        User = get_user_model()
        if not User.objects.filter(username="admin").exists():
            User.objects.create_superuser("admin", "", "easyhotspot")
        quick_setup(business="Flash Fast Wi-Fi", wan_ifaces=["enp1s0", "enp2s0"], hotspot_ifaces=["enp3s0", "enp4s0"],
                    lan_ifaces=["enp5s0"], hotspot_cidr="10.20.0.1/22", lan_cidr="10.10.0.1/24")
        WanLink.objects.filter(name="wan1").update(name="fibre", weight=3, down_kbps=50000, up_kbps=20000, last_rtt=18, last_loss=0)
        WanLink.objects.filter(name="wan2").update(name="gamtel-4g", weight=1, down_kbps=20000, up_kbps=8000, last_rtt=41, last_loss=2)
        WanLink.objects.create(name="africell-lte", iface="wwan0", proto="lte", mode="failover", priority=5, down_kbps=10000, up_kbps=4000)
        s = ApplianceSettings.get()
        s.business_phone = "+220 700 0000"
        s.save()
        now = timezone.now()
        plans = list(Plan.objects.all())
        hs_net = Network.objects.get(zone="hotspot")

        # ---- infrastructure: a daisy chain of radios like a real community network
        site_a = Site.objects.create(name="Serrekunda market", latitude=13.4380, longitude=-16.6780)
        site_b = Site.objects.create(name="Bakau tower", latitude=13.4780, longitude=-16.6820)
        gw = gateway_device()
        sw = Device.objects.create(name="Core switch", kind="switch", ip="10.10.0.2", vendor="MikroTik", model="CRS328", parent=gw, status="up", latency_ms=0.4, site=site_a, latitude=13.4381, longitude=-16.6779)
        ptp1 = Device.objects.create(name="PtP → Bakau (A)", kind="ptp", ip="10.10.0.11", vendor="Ubiquiti", model="LiteBeam 5AC", parent=sw, uplink_kind="ethernet", status="up", latency_ms=1.1, site=site_a, latitude=13.4383, longitude=-16.6776)
        ptp2 = Device.objects.create(name="PtP → Bakau (B)", kind="ptp", ip="10.10.0.12", vendor="Ubiquiti", model="LiteBeam 5AC", parent=ptp1, uplink_kind="wireless", status="up", latency_ms=2.4, site=site_b, latitude=13.4779, longitude=-16.6818)
        tower = Device.objects.create(name="Bakau tower router", kind="router", ip="10.10.0.20", vendor="MikroTik", model="hAP ax²", parent=ptp2, status="up", latency_ms=2.9, site=site_b, backup_kind="mikrotik", latitude=13.4781, longitude=-16.6821)
        aps = []
        for i, (name, par, st, lat) in enumerate([("Market AP 1", sw, "up", 0.9), ("Market AP 2", sw, "up", 1.0),
                                                  ("Market AP 3 (roof)", sw, "warn", 4.8), ("Bakau AP north", tower, "up", 3.4),
                                                  ("Bakau AP south", tower, "down", None), ("Bakau AP beach", tower, "up", 3.9)]):
            aps.append(Device.objects.create(name=name, kind="ap", ip=f"10.10.0.{30 + i}", vendor=random.choice(["TP-Link", "Ubiquiti", "Ruijie"]),
                                             model=random.choice(["EAP225-Outdoor", "UniFi U6 Mesh", "RG-RAP2260"]), parent=par,
                                             uplink_kind="ethernet", status=st, latency_ms=lat, clients_now=random.randint(3, 28),
                                             site=par.site, down_since=now - datetime.timedelta(minutes=23) if st == "down" else None,
                                             latitude=(par.latitude or 13.44) + random.uniform(-.003, .003), longitude=(par.longitude or -16.68) + random.uniform(-.003, .003)))
        Device.objects.create(name="NVR cameras", kind="camera", ip="10.10.0.50", vendor="Hikvision", parent=sw, status="up", latency_ms=0.6)
        for d in Device.objects.exclude(kind="gateway"):
            base = d.latency_ms or 3
            DevicePing.objects.bulk_create([DevicePing(device=d, ts=now - datetime.timedelta(minutes=m), loss=0,
                                                       rtt=None if d.status == "down" and m < 23 else round(base + random.uniform(-.3, 1.2) + (6 if 300 < m < 330 else 0), 2))
                                            for m in range(0, 720, 2)])
        DeviceEvent.objects.create(device=aps[4], kind="down", message="Stopped responding")
        Alert.objects.create(level="critical", source="device", title="Bakau AP south is DOWN", message="10.10.0.34 has not answered for 3 checks")
        Alert.objects.create(level="info", source="wan", title="WAN gamtel-4g is back UP", message="Latency 44 ms")
        WanEvent.objects.create(wan="gamtel-4g", state="down", loss=100, rtt=None, at=now - datetime.timedelta(hours=5, minutes=12))
        WanEvent.objects.create(wan="gamtel-4g", state="up", loss=0, rtt=44, at=now - datetime.timedelta(hours=5, minutes=2))

        # ---- money
        r1 = Reseller.objects.create(name="Aja's phone shop", phone="+220 300 1111", location="Westfield", discount_pct=12)
        r2 = Reseller.objects.create(name="Kairaba kiosk", phone="+220 300 2222", location="Kairaba Ave", discount_pct=10, credit_limit=500)
        r1.charge(2000, "topup", reference="WAVE-88231")
        r2.charge(800, "topup", reference="cash")
        from apps.billing.services.sales import reseller_buy_batch
        reseller_buy_batch(r1, plans[1], 40)
        reseller_buy_batch(r2, plans[0], 30)
        PaymentGateway.objects.update(enabled=True)
        for d in range(14):
            day = now - datetime.timedelta(days=d)
            for _ in range(random.randint(25, 60) if d else 31):
                p = random.choices(plans, weights=[40, 35, 10, 4, 11])[0]
                sale = Sale.objects.create(channel=random.choices(["cash", "online", "reseller"], weights=[55, 30, 15])[0], plan=p, amount=p.price)
                Sale.objects.filter(pk=sale.pk).update(created=day.replace(hour=random.randint(7, 22), minute=random.randint(0, 59)))
        create_batch(plan=plans[0], quantity=120, name="Counter stock — 1 hour")
        create_batch(plan=plans[1], quantity=80, name="Counter stock — day pass")

        # ---- people online
        names = ["Tecno", "Samsung", "Apple", "Infinix", "Xiaomi"]
        for i in range(37):
            p = random.choice(plans[:3])
            v = Voucher.objects.filter(plan=p, status="unused").first() or create_batch(plan=p, quantity=1).vouchers.first()
            v.start(now - datetime.timedelta(minutes=random.randint(5, 300)))
            v.used_bytes = random.randint(20, 1800) * 1024 * 1024
            v.save()
            mac = "%02x:%02x:%02x:%02x:%02x:%02x" % tuple([0x5c, 0x0a, 0x5b] + [random.randint(0, 255) for _ in range(3)])
            Session.objects.create(voucher=v, network=hs_net, ip=f"10.20.{i // 200}.{20 + i}", mac=mac,
                                   started_at=now - datetime.timedelta(minutes=random.randint(2, 180)), seconds=random.randint(120, 9000),
                                   bytes_down=int(v.used_bytes * .9), bytes_up=int(v.used_bytes * .1), down_kbps=p.down_kbps, up_kbps=p.up_kbps,
                                   rate_down_bps=random.randint(50_000, 6_000_000), rate_up_bps=random.randint(10_000, 900_000),
                                   throttled=i % 11 == 0)
        # ---- metrics (24h)
        rows = []
        for m in range(0, 1440, 5):
            ts = now - datetime.timedelta(minutes=m)
            h = timezone.localtime(ts).hour
            busy = 0.25 + 0.75 * max(0, __import__("math").sin((h - 6) / 18 * 3.1416))
            rows += [MetricSample(key="cpu", ts=ts, value=8 + 30 * busy + random.uniform(-3, 3)),
                     MetricSample(key="mem", ts=ts, value=31 + 6 * busy),
                     MetricSample(key="sessions", ts=ts, value=int(5 + 60 * busy + random.uniform(-4, 4))),
                     MetricSample(key="wan:fibre:rtt", ts=ts, value=16 + 10 * busy + random.uniform(-2, 4)),
                     MetricSample(key="wan:gamtel-4g:rtt", ts=ts, value=None if 300 < m < 312 else 38 + 25 * busy + random.uniform(-4, 9)),
                     MetricSample(key="if:enp1s0:rx", ts=ts, value=busy * 38e6 + random.uniform(0, 4e6)),
                     MetricSample(key="if:enp2s0:rx", ts=ts, value=busy * 12e6 + random.uniform(0, 2e6))]
        MetricSample.objects.bulk_create([r for r in rows if r.value is not None])
        from django.core.cache import cache
        cache.set("ehs:live", {"cpu": 23, "mem": 37, "disk": 18, "temp": 52, "if:enp1s0:rx": 31e6, "if:enp1s0:tx": 4e6,
                               "if:enp2s0:rx": 9e6, "if:enp2s0:tx": 1.2e6}, 3600)
        self.stdout.write(self.style.SUCCESS("Demo data loaded. Login: admin / easyhotspot"))
