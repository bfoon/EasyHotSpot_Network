from django.core.management.base import BaseCommand

from apps.taptap.ros.server import serve


class Command(BaseCommand):
    help = "Run the RouterOS-compatible API (TCP 8728) used by TapTap Network."

    def add_arguments(self, p):
        p.add_argument("--host", default="0.0.0.0")
        p.add_argument("--port", type=int, default=8728)

    def handle(self, *a, **o):
        srv = serve(o["host"], o["port"])
        self.stdout.write(f"ehs-rosapi listening on {o['host']}:{o['port']}")
        srv.serve_forever()
