"""The MikroTik's own console over SSH in this terminal (what MikroTik › Terminal runs in the browser)."""
import sys

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Open a MikroTik's own terminal (RouterOS console over SSH): ehs_rosterm ROUTER [--user NAME]"

    def add_arguments(self, p):
        p.add_argument("router", help="the router's name or id")
        p.add_argument("--user", default="", help="who is typing (versions are recorded under this name)")

    def handle(self, *a, **o):
        from apps.mikrotik.services import rosterm
        sys.exit(rosterm.main(o["router"], o["user"]))
