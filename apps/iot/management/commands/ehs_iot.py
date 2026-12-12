"""ehs-iot service: the IoT gateways' connections and the automations that wait (systemd: ehs-iot.service)."""
import logging

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Run the IoT gateways and timed automations (the ehs-iot service)."

    def handle(self, *a, **o):
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        from apps.iot.engine import Engine
        Engine().run()
