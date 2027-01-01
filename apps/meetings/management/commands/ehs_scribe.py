"""ehs-scribe service: speech becomes text for Meeting Notes (systemd: ehs-scribe.service)."""
import logging

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Turn what is said in meetings into text (the ehs-scribe service)."

    def add_arguments(self, p):
        p.add_argument("--port", type=int, default=0)

    def handle(self, *a, **o):
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        from apps.meetings.server import PORT, Scribe
        Scribe().run(o["port"] or PORT)
