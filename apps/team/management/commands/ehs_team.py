"""The RADIUS team service (systemd ehs-team): heartbeats every 2 seconds, copies, who is main, routers, TapTap."""
import logging

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Run the RADIUS team & partners service (heartbeats, copies, failover)."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="One round, then exit (for testing)")

    def handle(self, *a, **o):
        logging.getLogger("ehs.team").setLevel(logging.INFO)
        from apps.team.engine import serve
        serve(once=o["once"])
