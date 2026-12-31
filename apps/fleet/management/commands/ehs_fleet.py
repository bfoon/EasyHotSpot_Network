"""ehs-fleet service: where the trackers of the vehicles call in (systemd: ehs-fleet.service)."""
import logging

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Listen for GPS trackers (the ehs-fleet service)."

    def handle(self, *a, **o):
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        from apps.fleet.server import Door
        Door().run()
