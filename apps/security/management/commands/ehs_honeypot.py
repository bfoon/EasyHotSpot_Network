"""ehs-honeypot — EasyHotSpot Shield's decoy services (see apps/security/honeypot/server.py)."""
import signal
import threading

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Run the honeypot decoys (they follow Shield › Honeypot; the firewall sends attackers here)."

    def handle(self, *args, **opts):
        from apps.security.honeypot.server import run
        stop = threading.Event()
        signal.signal(signal.SIGTERM, lambda *a: stop.set())
        signal.signal(signal.SIGINT, lambda *a: stop.set())
        self.stdout.write("honeypot: starting")
        run(stop)
