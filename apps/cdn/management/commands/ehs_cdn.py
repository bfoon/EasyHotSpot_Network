"""The TapTap CDN service (systemd ehs-cdn): serves other boxes and this box's customers, syncs, fills when quiet."""
import logging

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Run the TapTap CDN service (port 7480 for other boxes, 127.0.0.1:7481 for customers)."

    def add_arguments(self, parser):
        parser.add_argument("--host", default="0.0.0.0", help="Where other boxes reach it")
        parser.add_argument("--local", default="127.0.0.1:7481", help="Where the box's web server reaches it")
        parser.add_argument("--once", action="store_true", help="One round, then stop (testing)")

    def handle(self, *a, **o):
        logging.getLogger("ehs.cdn").setLevel(logging.INFO)
        from apps.cdn.service import Service
        host, _, port = o["local"].rpartition(":")
        Service(o["host"], (host or "127.0.0.1", int(port or 7481))).run(once=o["once"])
