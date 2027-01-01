"""ehs-line service: the phones' open line for EHS Chat (systemd: ehs-line.service)."""
import asyncio
import logging

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Hold the open connections of EHS Chat (the ehs-line service)."

    def add_arguments(self, p):
        p.add_argument("--port", type=int, default=0)

    def handle(self, *a, **o):
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        from apps.chat import line
        from apps.chat.server import Line
        asyncio.run(Line().run(o["port"] or line.PORT))
