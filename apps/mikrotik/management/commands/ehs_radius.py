import signal
import time

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "RADIUS server (UDP 1812 / 1813) and Traffic Flow collector (UDP 2055) for the MikroTiks this box controls."

    def add_arguments(self, p):
        p.add_argument("--bind", default="0.0.0.0")
        p.add_argument("--auth-port", type=int, default=1812)
        p.add_argument("--acct-port", type=int, default=1813)
        p.add_argument("--flow-port", type=int, default=2055, help="0 = no Traffic Flow collector")

    def handle(self, *a, **o):
        from apps.mikrotik.services.radius import serve
        servers = serve(o["bind"], o["auth_port"], o["acct_port"])
        if o["flow_port"]:
            from apps.mikrotik.services import netflow
            servers.append(netflow.serve(o["bind"], o["flow_port"]))
        self.stdout.write(self.style.SUCCESS(f"EasyHotSpot RADIUS on {o['bind']}:{o['auth_port']}/{o['acct_port']}"))
        stop = []
        signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
        try:
            while not stop:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        for s in servers:
            s.shutdown()
